"""A local, explicit camera check and recording session. SPDX-License-Identifier: GPL-3.0-or-later"""
from types import SimpleNamespace
import threading
import time

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, QLockFile
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtMultimedia import (QAudioBuffer, QAudioBufferInput, QAudioFormat, QAudioSource,
                                  QCamera, QMediaCaptureSession, QMediaDevices,
                                  QMediaFormat, QMediaRecorder, QVideoSink)
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget

from studio.camera2.after import after
from studio.camera2.panel import SecondCamera
from studio.light.kit import LightKit
from studio.shell import widgets as w
from studio.core import atomic
from . import camera_choice, mic_settings, take_files
from .countdown import Count, Overlay
from .mic_check import MicCheck
from .prompter import delay, phrases, previous
from .prompt_settings import StripSettings
from .prompt_window import PromptStrip
from .record_options import Options, OptionsWindow
from .sound_writer import SoundWriter
from .take_card import TakeCard
from .take_clock import ClockLog
from .take_sound import measure_take
from .voice import Voice, VoicePanel
from .voice_tracks import VoiceTracks, apply_level


def picture_check(image):
    import numpy as np
    from studio.faces.track_face import make_detector, detect_raw
    rgb = image.convertToFormat(QImage.Format_RGB888)
    raw = np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
    bgr = raw[:, :rgb.width()*3].reshape(rgb.height(), rgb.width(), 3)[:, :, ::-1].copy()
    face = detect_raw(make_detector(), bgr)
    if not face:
        return "No face found."
    x, y, width, height, _ = face
    if min(x, y) < 2 or x + width >= rgb.width()-2 or y + height >= rgb.height()-2:
        return "Your face is near the edge."
    if not .12 <= height / rgb.height() <= .62:
        return "Move closer or farther from the camera."
    light = bgr[int(y):int(y+height), int(x):int(x+width)].mean()
    if not 45 < light < 225:
        return "Check the light on your face."
    return ""


class AudioBlocks:
    """Keep partial and refused samples until Qt accepts a whole frame."""
    def __init__(self, fmt, send):
        self.fmt = fmt
        self.send = send
        self.pending = bytearray()
        self.samples = 0
        self.caught_up = False                  # Qt has taken all there was, once

    def push(self, data, starting=False):
        self.pending.extend(data)
        stride = self.fmt.bytesPerFrame()
        length = 1024 * stride
        while len(self.pending) >= length:
            stamp = self.samples * 1000000 // self.fmt.sampleRate()
            if not self.send(QAudioBuffer(bytes(self.pending[:length]), self.fmt, stamp)):
                break
            del self.pending[:length]
            self.samples += 1024
        self.caught_up = self.caught_up or self.samples and len(self.pending) < length
        # Qt takes no sound before the first picture is through the encoder, and a slow computer needs its time for that.
        # What waited goes in bit by bit, so the first block taken does not end this time.
        if len(self.pending) > (2 if self.caught_up and not starting else 13) * self.fmt.sampleRate() * stride:
            raise BufferError("Recorder is not accepting microphone audio.")


RUNNING = ("countdown", "recording", "tail")     # the recorder runs
BUSY = ("starting", *RUNNING, "stopping")
STALL = 2.5                                      # seconds between two looks, half a one apart: the computer stood still, not the devices
STUTTER, ONE_PAUSE = 30, 10                      # again and again: seconds forgiven in a row, and the most one pause counts


class Choice(QComboBox):
    """Scrolling the window over it must not change the choice."""

    def wheelEvent(self, event):
        event.ignore()


class Pace(QSpinBox):
    """Takes the keys that write a number. All others go to the window: M, Space and End matter in a take."""
    KEYS = (Qt.Key_Backspace, Qt.Key_Delete, Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter)

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride and event.key() not in self.KEYS and not event.text().isdigit() \
                and not event.modifiers() & Qt.ControlModifier:
            event.ignore()
            return False
        return super().event(event)

    def wheelEvent(self, event):
        event.ignore()


class Devices:
    late = False                                # something was plugged in or out in a take
    twins = {}                                  # the ids of others with the same name, seen beside the chosen camera and "mic"

    def __init__(self, dialog):
        self.dialog = dialog
        self.audio = self.stream = self.camera = None
        self.used = {}                          # what was chosen here, before the person kept a choice
        self.devices = QMediaDevices(dialog)
        self.devices.videoInputsChanged.connect(self.changed)
        self.devices.audioInputsChanged.connect(self.changed)
        self.list()

    def list(self):
        """Show what is connected. A chosen device that is missing stays chosen, so no take is made with another one unasked."""
        d, options = self.dialog, self.dialog.options
        camera_choice.fill(d.cameras, self.devices.videoInputs(), options["camera"] or self.used.get("camera"),
                           self.devices.defaultVideoInput(), self.twins.get("camera", ()))
        camera_choice.fill(d.mics, self.devices.audioInputs(), options["mic"] or self.used.get("mic"),
                           self.devices.defaultAudioInput(), self.twins.get("mic", ()))

    def changed(self):
        d = self.dialog
        if d.phase in (*BUSY, "checking file"):
            self.late = True                    # the lists follow when the take is saved
            if d.phase in ("starting", *RUNNING):
                self.check()
            return
        if d.phase in ("failed", "closed"):
            return
        before = d.cameras.currentData(), d.mics.currentData()
        for name, box, device in zip(("camera", "mic"), (d.cameras, d.mics), before):
            if device is not None:
                kept = self.used[name] = camera_choice.name_of(device)
                known = [camera_choice.name_of(box.itemData(i)) for i in range(box.count()) if box.itemData(i) is not None]
                self.twins = {**self.twins, name: {k["id"] for k in known if k["name"] == kept["name"] and k["id"] != kept["id"]}}
        self.list()
        for box, old, lost in ((d.cameras, before[0], d.camera_lost), (d.mics, before[1], d.microphone_lost)):
            new = box.currentData()
            if old is not None and (new is None or new.id() != old.id()):      # found again under another id: what ran with it is over too
                lost(box.currentText())
            if new is not None and (old is None or new.id() != old.id()):
                d.device_back(box.currentText())
        d.mics_changed()
        d.light.show_box()

    def check(self):
        d = self.dialog
        needs_camera = not d.sound_only and (d.phase != "rehearsing" or getattr(d, "preview_started", False))
        if needs_camera and not self.here(d.cameras, self.devices.videoInputs()):
            d.camera_failed(f"{d.cameras.currentText()}. Plug it in, or choose another camera." if d.cameras.currentText() else
                   "No camera was found on this computer. Connect one, and it appears in the list.")
            return False
        if not self.here(d.mics, self.devices.audioInputs()):
            d.microphone_error(f"{d.mics.currentText()}. Plug it in, or choose another microphone." if d.mics.currentText() else
                               "No microphone was found on this computer. Connect one, and it appears in the list.")
            return False
        return True

    @staticmethod
    def here(box, devices):
        return bool(box.currentData()) and box.currentData().id() in [dev.id() for dev in devices]

    def preview(self):
        if self.check():
            d = self.dialog
            device = d.cameras.currentData()
            self.camera = QCamera(device, d)
            self.format = camera_choice.best_format(device.videoFormats(), d.options["height"])
            if self.format is not None:
                self.camera.setCameraFormat(self.format)
            self.camera.errorOccurred.connect(lambda _, msg: d.camera_failed(msg or "Camera error."))
            d.session.setCamera(self.camera)
            self.camera.start()

    def stop_preview(self):
        if getattr(self, "camera", None) is not None:
            self.camera.stop()
            self.dialog.session.setCamera(None)
            self.camera.deleteLater()
            self.camera = None

    def attach_audio(self):
        if not self.check():
            return False
        d = self.dialog
        device = d.mics.currentData()
        fmt = QAudioFormat()
        fmt.setSampleFormat(QAudioFormat.Int16)
        fmt.setSampleRate(48000)
        for channels in (1, 2):
            fmt.setChannelCount(channels)
            if device.isFormatSupported(fmt):
                break
        else:
            d.microphone_error("Choose a microphone supporting 48 kHz mono or stereo PCM.")
            return False
        self.channels = fmt.channelCount()
        d.panel.level.setText("Mic starting")
        if d.phase != "rehearsing":
            if d.sound_only:
                self.blocks = SoundWriter(d.staged / "capture.wav", fmt.sampleRate(), self.channels)
            else:
                self.input = QAudioBufferInput(fmt, d)
                d.session.setAudioBufferInput(self.input)
                self.blocks = AudioBlocks(fmt, self.input.sendAudioBuffer)
        self.frame_bytes, self.rate = fmt.bytesPerFrame(), fmt.sampleRate()
        self.audio = QAudioSource(device, fmt, d)
        self.audio.setBufferSize(2 * fmt.sampleRate() * fmt.bytesPerFrame())
        self.stream = self.audio.start()
        if self.stream is None:
            d.microphone_error("Could not open the selected microphone. Check access or try another input.")
            return False
        self.last_audio = time.monotonic()
        self.first_audio = None
        self.clock_gap = 0
        self.bytes_read = 0
        self.stream.readyRead.connect(self.read_audio)
        return True

    def read_audio(self):
        d = self.dialog
        if self.stream is None or d.phase not in ("rehearsing", "starting", *RUNNING):
            return
        data = bytes(self.stream.readAll())
        if not data:
            return
        arrival = time.perf_counter_ns()
        self.last_audio = time.monotonic()
        d.panel.measure(data)
        if d.phase == "rehearsing":
            if d.voice:
                d.voice.feed(data, self.channels)
            return
        self.bytes_read += len(data)
        samples = self.bytes_read // self.frame_bytes
        d.clock.sound(samples, arrival)
        seconds = samples / self.rate
        if self.first_audio is None:
            self.first_audio = self.last_audio - seconds
        self.clock_gap = self.last_audio - self.first_audio - seconds
        try:
            self.blocks.push(data, starting=d.phase == "starting")
        except BufferError as exc:
            d.fail(str(exc))
            return
        except OSError as exc:
            d.fail(f"The recording could not be written. {exc}")
            return
        if d.voice and d.phase == "recording":
            d.voice.feed(data, self.channels)

    def stop_audio(self):
        if self.stream is not None:
            self.stream.readyRead.disconnect(self.read_audio)
            self.stream = None
        if self.audio is not None:
            self.audio.stop()
            self.audio.deleteLater()
            self.audio = None

    def end_take(self):
        """The microphone closes. The camera stays on for the next take."""
        self.stop_audio()
        if getattr(self, "input", None) is not None:
            self.dialog.session.setAudioBufferInput(None)
            self.input.deleteLater()
            self.input = None
        if isinstance(getattr(self, "blocks", None), SoundWriter):
            self.blocks.close()

    def close(self):
        self.end_take()
        self.stop_preview()
        self.dialog.session.setCamera(None)


class Picture(QLabel):
    """The camera's picture takes the room that is left, whatever its own size, and never less than this."""

    def __init__(self, text):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumSize(260, 96)

    def sizeHint(self):
        return self.minimumSize()


class Pair(w.SideBySide):
    """One row of controls, or two on a small screen. `share` is the second half's share of the room that is left."""

    def __init__(self, left, right, share):
        super().__init__(left, right, spacing=8)
        self.lay.setStretch(0, 2 if share else 1)
        self.lay.setStretch(1, share)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)


class Capture(QDialog):
    def __init__(self, parent, project, tools, source=None):
        super().__init__(parent, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.project, self.tools = project, tools
        self.options = Options(parent.services.settings)
        self.saved = self.problem = None
        self.edit_take = None                   # the take that is to be edited when the window closes
        self.takes_done, self.jobs, self.job = [], [], None
        self.batch = []                         # (number, take or None, problem) of the takes saved together
        self.camera_gone = self.voice_lost = self.go_on = False
        self.clock = self.ended = None          # this take's times, and why it ended early
        self.again = self.take_bad = self.practicing = False
        self.markers = 0
        self.notice = ""                        # to be said again after the takes before it are saved
        self.tracks = None                      # the extra voice recordings of this take
        self.lock = None
        self.waiting_for_stop = False
        self.last_checkpoint = self.last_prompt = -1
        self.flusher = None
        self.prompt_warning = ""
        self.phase = "setup"
        self.voice = None
        self.checking_mic = False
        self.last_frame = self.started = self.looked = time.monotonic()
        self.stood = 0                          # seconds of standstill, one after the other
        self.phrase_chars = StripSettings(parent.services.settings)["phrase_chars"]
        self.next_picture = 0
        self.rows = phrases(take_files.read_script(project), self.phrase_chars)
        self.count_words()
        self.index, self.paused, self.top_row = 0, False, 0
        self.first = 0                          # the row the strip starts at: another one when a line is read again
        self.words_at = self.paused_at = None
        self.paused_for = 0
        self.events = []
        self.setWindowTitle("Studio | Move this window under your camera")
        self.setObjectName("page")              # the theme's own background: without it dark's light text is on a light window
        area = self.screen().availableGeometry()
        self.resize(min(1060, area.width() - 32), min(740, area.height() - 64))
        self.session = QMediaCaptureSession(self)
        self.sink = QVideoSink(self)
        self.session.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self.frame)
        self.rec = QMediaRecorder(self)
        self.session.setRecorder(self.rec)
        fmt = QMediaFormat(QMediaFormat.Matroska)
        fmt.setVideoCodec(QMediaFormat.VideoCodec.H264)
        # Lossless while recording: Qt's AAC in this container begins the picture a second late. The take itself gets AAC.
        codecs = fmt.supportedAudioCodecs(QMediaFormat.Encode)
        fmt.setAudioCodec(next((c for c in (QMediaFormat.AudioCodec.FLAC, QMediaFormat.AudioCodec.AAC) if c in codecs),
                               QMediaFormat.AudioCodec.AAC))
        self.rec.setMediaFormat(fmt)
        self.rec.setQuality(QMediaRecorder.HighQuality)
        self.rec.recorderStateChanged.connect(self.state)
        self.rec.errorOccurred.connect(lambda _, msg: self.fail(msg or "Recorder error."))
        self.cameras, self.mics, self.sizes, self.kind = Choice(), Choice(), Choice(), Choice()
        for box in (self.cameras, self.mics):
            box.setMinimumContentsLength(12)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for height, text in camera_choice.SIZES:
            self.sizes.addItem(text, height)
        self.sizes.setCurrentIndex(max(0, self.sizes.findData(self.options["height"])))
        self.sizes.setAccessibleName("Picture size")
        self.kind.addItems(["Picture and sound", "Sound only"])
        self.kind.setToolTip("Sound only records the microphone without a camera, for a podcast.")
        self.mode = Choice()
        self.mode.addItems(["Steady", "Manual", "Voice (local)"])
        self.pace = Pace()
        self.pace.setRange(60, 260)
        self.pace.setValue(self.options["pace"])
        self.pace.setSuffix(" words/min")
        self.prompt = PromptStrip(self)
        self.pause, self.next = self.prompt.pause, self.prompt.next
        self.overlay = Overlay(self.prompt.screen_area)
        self.count = Count(self.overlay, self)
        self.dock_prompt = w.button("Dock prompt here", on=self.prompt.window_box.close)
        self.dock_prompt.hide()
        self.picture = Picture("Select your camera and microphone, then check the picture.")
        self.picture.setAlignment(Qt.AlignCenter)
        self.status = w.label("Camera and microphone off.")
        self.length = w.label("", tone="dim", size="small", wrap=False)
        self.length.setToolTip("How long the take is so far, how long it will probably be, and how much of the script is read.")
        self.panel = VoicePanel(self)
        self.panel.rewind.toggled.connect(self.realign_voice)
        self.check = w.button("Check picture", on=self.preview)
        self.check_mic = w.button("Check microphone", on=self.toggle_mic_check, name="check_mic")
        self.check_mic.setToolTip("About 13 seconds. Listens for a weak level, distortion, room noise and echo.")
        self.mic_note = w.label("", size="small")
        self.mic_note.setObjectName("mic_note")
        self.mic_note.hide()
        self.practice = w.button("Practice", on=self.toggle_practice, name="practice")
        self.practice.setToolTip("The countdown and the words as in a take. Nothing is recorded.")
        self.more = w.button("Options", on=self.open_options, name="record_options")
        self.start = w.button("Record", "primary", on=self.record)
        self.stop = w.button("Stop", "primary", on=self.press_stop, name="stop_take")
        self.stop.setToolTip("Esc. Records a little longer, so the video can end calmly. Press again to stop at once.")
        self.mark = w.button("Marker", on=self.drop_marker, name="marker")
        self.mark.setToolTip("M. Remembers this moment of the take.")
        self.bad = w.button("Bad take", on=self.toggle_bad, name="bad_take")
        self.bad.setToolTip("B. The take is saved, and marked as bad.")
        self.over = w.button("Start over", on=self.start_over, name="start_over")
        self.over.setToolTip("Home. Saves this take and begins a new one from the top.")
        self.back = w.button("Previous sentence", small=True, on=self.restart)
        self.forward = w.button("Next sentence", small=True, on=lambda: self.prompt.sentence(1))
        self.start.setEnabled(False)
        self.stop.setEnabled(False)
        self.tick = QTimer(self, singleShot=True)
        self.tick.timeout.connect(self.advance)
        self.watch = QTimer(self, interval=500)
        self.watch.timeout.connect(self.monitor)
        self.second = SecondCamera(self, parent.services.settings)
        self.card = None                        # made when the first take is shown: it opens a player
        # On a small screen, or with large words, what is above the status line scrolls. The status and the buttons always stay.
        self.outer, body = QVBoxLayout(self), QWidget()
        self.area = QScrollArea(widgetResizable=True)
        self.area.setFocusPolicy(Qt.NoFocus)
        body.setObjectName("page")
        self.area.setWidget(body)
        self.upper = layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        self.outer.addWidget(self.area, 1)
        layout.addWidget(self.prompt)
        layout.addWidget(self.dock_prompt)
        self.words_row = Pair(w.row(self.back, self.forward, self.length, "stretch"), w.row(self.mode, self.pace, "stretch"), 0)
        self.camera_name = w.label("Camera", wrap=False)
        self.camera_row = Pair(w.row(self.kind, self.camera_name, (self.cameras, 1), self.sizes),
                               w.row(w.label("Mic", wrap=False), (self.mics, 1)), 1)
        self.close_button = w.button("Close", on=self.reject)
        for box in (self.cameras, self.mics):
            box.setMinimumWidth(120)            # Windows draws letters a third wider: the row must not push the window off a small screen
        self.status.setMinimumHeight(20)
        strip_keys = self.findChildren(QShortcut)       # they move the words, which nobody sees beside a saved take
        self.strip_keys = lambda on: [key.setEnabled(on) for key in strip_keys]
        self.light = LightKit(self, parent.services.settings, self.sink, self.cameras.currentData, self.prompt.window)
        self.light.add_key(self.prompt.window_box)
        self.light.picture = lambda: self.phase == "ready"
        self.light.needs_picture.connect(self.check.click)
        self.buttons = w.flow(self.check, self.light.button, self.light.box, self.light.uncover, self.check_mic, self.practice, self.more, self.start, self.stop, self.over,
                              self.mark, self.bad, self.close_button)
        self.buttons.setMinimumHeight(40)       # their own least height is the one of a narrow window, too much for a small screen
        layout.addWidget(self.words_row)
        layout.addWidget(self.picture, 1)
        layout.addWidget(self.camera_row)
        layout.addWidget(self.second)
        layout.addWidget(self.panel)
        layout.addWidget(self.mic_note)
        self.outer.addWidget(self.status)
        self.outer.addWidget(self.buttons)
        for button in self.findChildren(type(self.start)):
            button.setAutoDefault(False)
        for window in (self, self.prompt.window_box):
            for key, action in (("M", self.drop_marker), ("B", self.press_bad), ("F5", self.record_or_pause),
                                ("End", self.press_stop), ("Esc", lambda box=window: self.escape(box))):
                shortcut = QShortcut(QKeySequence(key), window)
                shortcut.setAutoRepeat(False)
                shortcut.activated.connect(action)
        self.source = (source or Devices)(self)
        self.mode.setCurrentIndex(self.options["mode"] if self.options["mode"] < self.mode.count() else 0)
        self.kind.setCurrentIndex(int(self.options["sound_only"]))
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.pace.valueChanged.connect(lambda value: self.options.__setitem__("pace", value))
        self.mics.currentIndexChanged.connect(self.mic_chosen)
        self.cameras.currentIndexChanged.connect(self.camera_chosen)
        self.sizes.currentIndexChanged.connect(self.size_chosen)
        self.kind.currentIndexChanged.connect(self.kind_changed)
        self.mics_changed(self.prefer_checked_mic())
        self.kind_changed()
        self.show_words(reset=True)
        self.finished.connect(self.cleanup)

    def layout(self):
        """Where the strip docks and Edit adds its line: the part that scrolls, not the whole window."""
        return self.upper

    # ---- choices

    @property
    def sound_only(self):
        return self.kind.currentIndex() == 1

    @property
    def carded(self):
        """A saved take is being shown."""
        return self.card is not None and not self.card.isHidden()

    def count_words(self):
        # Counts in the displayed script (hidden notes omitted, visible marks included).
        # Keep event positions interpretable even if line breaking changes in future.
        self.cue_word_counts = [len(row.split()) for row in self.rows]

    def set_rows(self, rows, index=0):
        """Other line breaks for the same script. Refused while a take runs."""
        if self.phase in BUSY:
            return False
        self.rows, self.index = list(rows), min(max(0, index), max(0, len(rows) - 1))
        self.count_words()
        return True

    def mics_changed(self, why=""):
        """Another microphone is selected: say what its sound check saved, and set its level now, never silently at Record."""
        kept = self.mic_choice()
        self.choice_note = " ".join(filter(None, (why or self.better_mic(), self.saved_settings(), kept and apply_level(kept))))
        self.tell_mic(self.choice_note)

    def mic_ids(self):
        ids = []
        for i in range(self.mics.count()):
            try:
                ids.append(bytes(self.mics.itemData(i).id()).decode())
            except (AttributeError, TypeError, ValueError):
                ids.append("")
        return ids

    def prefer_checked_mic(self):
        """Without a choice of the person's own, the connected microphone of the newest sound check. Returns what to say."""
        ids = self.mic_ids()
        best = mic_settings.newest(ids)
        if self.options["mic"] or best is None or ids.index(best) == self.mics.currentIndex():
            return ""
        self.mics.blockSignals(True)
        self.mics.setCurrentIndex(ids.index(best))
        self.mics.blockSignals(False)
        return "This microphone is selected because your last saved sound check chose it."

    def better_mic(self):
        """The person's own choice stays. When the newest sound check chose another microphone, that is only said."""
        ids = self.mic_ids()
        best = mic_settings.newest(ids)
        if best is None or ids.index(best) == self.mics.currentIndex() or not self.options["mic"]:
            return ""
        return f"Your last saved sound check chose another microphone: {self.mics.itemText(ids.index(best))}."

    def mic_chosen(self, _=0):
        if self.mics.currentData() is not None:
            self.options["mic"] = camera_choice.name_of(self.mics.currentData())
        self.mics_changed()

    def camera_chosen(self, _=0):
        if self.cameras.currentData() is not None:
            self.options["camera"] = camera_choice.name_of(self.cameras.currentData())
        self.light.show_box()
        self.preview_again()

    def size_chosen(self, _=0):
        self.options["height"] = self.sizes.currentData()
        self.preview_again()

    def preview_again(self):
        """Another camera or size: the picture is checked again when it was on."""
        if self.phase != "ready" or self.sound_only:
            return
        self.close_preview("Checking the new picture.")
        if self.cameras.currentData() is not None:
            self.preview()

    def close_preview(self, message):
        self.light.camera_off()                 # the camera gets its own settings back while it is still here
        self.second.main_camera(None)
        self.source.stop_preview()
        self.preview_started = False
        self.phase = "setup"
        self.watch.stop()
        self.picture.setPixmap(QPixmap())
        self.picture.setText("The camera is off.")
        self.status.setText(message)
        self.show_controls()

    def kind_changed(self, _=0):
        """With sound only no camera is opened, and the microphone alone makes the window ready."""
        self.options["sound_only"] = self.sound_only
        if self.sound_only:
            self.close_preview("Ready to record sound. The camera stays off.")
            self.phase = "ready"
        elif self.phase == "ready":
            self.close_preview("Camera and microphone off.")
        self.mode_changed()

    def open_options(self):
        window = OptionsWindow(self, self.options)
        window.exec()
        window.deleteLater()
        self.show_length()

    def show_controls(self):
        """Only the buttons that do something now."""
        taking, busy = self.phase in BUSY, self.phase in (*BUSY, "checking file")
        testing, idle = self.phase == "rehearsing", self.phase in ("setup", "ready")
        carded = self.carded
        docked = self.prompt.window() is self
        self.strip_keys(not carded)
        for item in (self.area, self.words_row, self.picture, self.buttons):
            item.setVisible(not carded)
        self.picture.setVisible(not carded and not self.sound_only)
        if docked:
            self.prompt.setVisible(not carded)
        self.camera_row.setVisible(not carded and not taking)
        self.second.beside(self.cameras.currentData(), shown=not carded and not self.sound_only)
        for item in (self.camera_name, self.cameras, self.sizes):
            item.setVisible(not self.sound_only)
            item.setEnabled(idle)
        self.kind.setEnabled(idle)
        self.mics.setEnabled(idle)
        self.mode.setEnabled(not busy)
        self.check.setVisible(not taking and not self.sound_only)
        self.check.setEnabled(idle)
        for button in (self.light.button, self.light.box):
            button.setVisible(not taking and not self.sound_only)
            button.setEnabled(idle and not carded and not self.sound_only)
        self.light.show_box()                   # another camera or screen may not have been tested
        self.check_mic.setVisible(not taking)
        self.check_mic.setEnabled(idle or testing and self.checking_mic)
        self.practice.setVisible(not taking and bool(self.rows))
        self.practice.setEnabled(idle or self.practicing)
        self.practice.setText("Stop practice" if self.practicing else "Practice")
        self.more.setVisible(not taking)
        self.more.setEnabled(idle)
        self.start.setVisible(not taking)
        self.start.setEnabled(self.phase == "ready" or testing and self.before_test[0] == "ready" and not self.practicing)
        self.stop.setVisible(taking)
        self.stop.setEnabled(self.phase in RUNNING)
        self.stop.setText("Stop now" if self.phase == "tail" else "Stop")
        for item in (self.over, self.mark, self.bad):
            item.setVisible(taking)
            item.setEnabled(self.phase in RUNNING)
        self.bad.setText("Not a bad take" if self.take_bad else "Bad take")
        self.close_button.setVisible(not taking)
        self.close_button.setEnabled(self.phase != "checking file")
        self.pause.setEnabled(self.phase in RUNNING or testing and not self.checking_mic)
        self.pause.setText("Skip countdown" if self.phase == "countdown" or self.practicing and self.count.running else
                           "Keep recording" if self.phase == "tail" else "Resume words" if self.paused else "Pause words")
        if self.phase in ("checking file", "failed"):
            self.panel.hide()

    def mode_changed(self, _=0):
        if self.phase == "rehearsing":
            self.stop_rehearsal()
        if not self.voice_lost:                 # a voice that fails in a take changes no choice
            self.options["mode"] = self.mode.currentIndex()
        voice_mode = self.mode.currentIndex() == 2
        self.pace.setVisible(self.mode.currentIndex() == 0)
        self.panel.setVisible(voice_mode or self.phase in BUSY)
        self.panel.test.setVisible(voice_mode and self.phase in ("setup", "checking", "ready"))
        self.panel.test.setEnabled(bool(self.rows) and self.phase != "checking")
        self.panel.show_heard.setVisible(voice_mode and bool(self.rows))
        self.panel.rewind.setVisible(voice_mode and bool(self.rows))
        self.panel.note.setVisible(voice_mode)
        self.panel.note.setText("Test voice to rehearse locally without recording." if self.rows else
                                "Add a script to follow your voice.")
        self.show_controls()
        self.show_length()

    # ---- tests that record nothing: the voice, the microphone, a practice

    def toggle_rehearsal(self):
        if self.phase == "rehearsing":
            self.stop_rehearsal()
            return
        if self.phase not in ("setup", "ready") or self.mode.currentIndex() != 2 or not self.rows:
            return
        self.panel.test.setText("Stop test")
        self.open_test()
        self.rehearsal_status()
        self.listen(Voice)

    def open_test(self):
        """The microphone may open, and nothing is recorded: a voice test, a microphone check or a practice."""
        self.before_test = self.phase, self.status.text()
        self.before_row = self.index
        self.phase = "rehearsing"
        if not self.checking_mic:
            self.words_in_sight()
        self.index = self.first
        self.show_words(reset=True)
        self.show_controls()

    def listen(self, listener):
        try:
            if self.source.attach_audio():
                self.keep_watch()
                self.voice = listener(self)
                self.voice.begin()
                self.prompt.update_state()
        except (OSError, ValueError, RuntimeError) as exc:
            self.microphone_error(str(exc))

    def toggle_practice(self):
        """The countdown and the words as in a take. No file, and the microphone opens only to follow the voice."""
        if self.practicing:
            self.stop_rehearsal("Practice stopped. Nothing was recorded.")
            return
        if self.phase not in ("setup", "ready") or not self.rows:
            return
        self.practicing = True
        self.panel.test.setEnabled(False)
        self.start_clock()
        self.open_test()
        self.rehearsal_status()
        if self.mode.currentIndex() == 2:
            self.listen(Voice)
            if not self.practicing:             # the microphone did not open
                return
        self.keep_watch()
        self.count.start(self.options["countdown"], self.words_start, wait=self.voice_wait)
        self.show_controls()

    def toggle_mic_check(self):
        if self.checking_mic:
            self.stop_rehearsal("Check stopped. Microphone off.")
            return
        if self.phase not in ("setup", "ready"):
            return
        self.checking_mic = True
        self.status.setText(self.status.text().removesuffix(" The microphone has not been checked."))
        self.check_mic.setText("Stop check")
        self.panel.test.setEnabled(False)
        self.panel.show()                       # its meter
        self.open_test()
        self.status.setText("Microphone check only. Nothing is being recorded or kept.")
        self.listen(lambda d: MicCheck(d, self.mic_checked))
        QTimer.singleShot(0, self, lambda: self.checking_mic and self.in_sight(self.panel))

    def words_in_sight(self):
        self.area.verticalScrollBar().setValue(0)

    def in_sight(self, item):
        self.area.ensureVisible(0, item.geometry().bottom(), 0, 8)

    def tell_mic(self, text):
        self.mic_note.setText(text)
        self.mic_note.setVisible(bool(text))
        if text and self.isVisible():
            QTimer.singleShot(0, self, lambda: self.phase in ("setup", "ready") and self.in_sight(self.mic_note))

    def mic_choice(self):
        """The settings a sound check saved for the chosen microphone, or None."""
        try:
            return mic_settings.load(bytes(self.mics.currentData().id()).decode())
        except (AttributeError, TypeError, ValueError, OSError):
            return None

    def saved_settings(self):
        kept = self.mic_choice()
        if not kept:
            return ""
        second = kept["blend"] and kept["blend"].get("mic", "another one")
        if second and kept["blend"]["mic_id"] not in self.mic_ids():
            return ("Your sound check settings are used. The second microphone, %s, is not connected. Connect it before you record, "
                    "or the take goes without it." % second)
        return "Your sound check settings are used%s." % (", with %s as a second microphone" % second if second else "")

    def mic_checked(self, result):
        # The microphone's own signal brought us here: let it return before the microphone is closed.
        QTimer.singleShot(0, self, lambda: self.stop_rehearsal(result)
                          if self.checking_mic and self.phase == "rehearsing" else None)

    def rehearsal_status(self):
        what = "Practice" if self.practicing else "Voice test only"
        self.status.setText(f"Words paused. {what}." + ("" if self.practicing and not self.voice else " Microphone still on.")
                            if self.paused else f"{what}. Nothing is being recorded. Esc ends it.")

    def close_voice(self):
        if self.voice:
            self.voice.close()
            self.voice = None
        self.panel.reset()

    def stop_rehearsal(self, message=""):
        practice, self.practicing = self.practicing, False
        self.phase, prior_status = self.before_test
        self.count.stop()
        self.tick.stop()
        self.source.stop_audio()
        self.close_voice()
        if self.phase == "setup" or self.sound_only:
            self.watch.stop()
        self.paused = False
        self.index = min(self.before_row, max(0, len(self.rows) - 1))
        self.show_words(reset=True)
        self.status.setText(prior_status)
        self.panel.test.setEnabled(bool(self.rows))
        if self.checking_mic:
            self.checking_mic = False
            self.check_mic.setText("Check microphone")
            self.panel.setVisible(self.mode.currentIndex() == 2)
            self.tell_mic(message or "Check stopped. Microphone off.")
        elif practice:
            self.words_at = None
            self.show_length()
            self.status.setText((message or "Practice finished. Nothing was recorded.") + " " + prior_status)
        else:
            self.panel.test.setText("Test voice")
            self.panel.note.setText(message or "Test stopped. Microphone off. Script reset to the beginning.")
        self.show_controls()

    def microphone_error(self, message):
        if self.phase == "rehearsing":
            self.stop_rehearsal(message)
        else:
            self.fail(message)

    def camera_failed(self, message):
        self.camera_gone = True                 # it is opened again before the next take, even when it comes back
        self.fail(message)

    def camera_lost(self, name):
        if self.sound_only:
            return
        if self.phase == "rehearsing":
            self.stop_rehearsal()
        if self.phase in ("ready", "checking"):
            self.close_preview("")
        self.status.setText(f"{name}. Plug it in, or choose another camera.")

    def microphone_lost(self, name):
        if self.phase == "rehearsing":
            self.stop_rehearsal("The microphone was disconnected.")
        self.status.setText(f"{name}. Plug it in, or choose another microphone.")

    def device_back(self, name):
        self.status.setText(f"{name} is connected again."
                            + ("" if self.phase == "ready" else " Press Check picture when you are ready."))

    def voice_failed(self, message):
        if self.phase == "rehearsing":
            self.stop_rehearsal(message)
        elif self.phase in RUNNING:
            self.voice.close()
            self.voice, self.voice_lost = None, True
            self.mode.setCurrentIndex(1)
            self.panel.transcript()
            self.panel.note.show()
            self.panel.note.setText(message + " Still recording. Use Next.")
            self.show_words()

    # ---- the picture

    def preview(self):
        if self.phase not in ("setup", "ready") or self.sound_only:
            return
        self.phase = "checking"
        self.mode_changed()
        self.status.setText("Checking picture. Microphone off.")
        self.last_frame = time.monotonic()
        self.camera_gone = False
        self.keep_watch()
        if not getattr(self, "preview_started", False):
            self.preview_started = True
            self.source.preview()
            if self.preview_started and self.phase == "checking":       # a camera that failed at once is off again
                self.second.main_camera(self.cameras.currentData())

    def frame(self, frame):
        if not frame.isValid() or self.phase not in ("checking", "ready", "rehearsing", "checking file", *BUSY):
            return
        arrival = time.perf_counter_ns()
        self.second.main_frame(frame, arrival)
        self.last_frame = time.monotonic()
        if self.phase in BUSY and self.clock:
            self.clock.camera(frame.startTime(), arrival)
        if self.phase != "checking":
            if self.last_frame < self.next_picture:     # the file gets every picture. The window needs fewer
                return
            self.next_picture = self.last_frame + .08
        if self.picture.isHidden():
            return
        if self.phase in BUSY and self.light.covered:
            self.picture.setText("The picture is off so that it does not light your face.")
            return
        image = frame.toImage()
        if image.isNull():
            return
        self.picture.setPixmap(QPixmap.fromImage(image.scaled(min(480, self.picture.width()),
                                                              min(270, self.picture.height()), Qt.KeepAspectRatio)))
        if self.phase == "checking":
            self.phase = "ready"
            try:
                warning = picture_check(image)
            except Exception as exc:
                warning = f"Picture check unavailable. {exc}"
            size = camera_choice.describe(getattr(self.source, "format", None))
            self.status.setText((warning or "Face and light look good. Ready to record.") + (f" {size}." if size else "")
                                + (" " + self.light.note()).rstrip()
                                + ("" if self.mic_note.text() != self.choice_note else " The microphone has not been checked."))
            self.start.setText("Record anyway" if warning else "Record")
            self.mode_changed()
            QTimer.singleShot(0, self, self.light.ready)

    # ---- a take

    def record(self):
        if self.phase == "rehearsing" and self.before_test[0] == "ready":
            self.stop_rehearsal()
        if self.phase != "ready":
            return
        if not self.sound_only and (self.camera_gone or time.monotonic() - self.last_frame > 3):
            self.close_preview("The camera gives no picture now. Press Check picture to try again.")
            self.save_waiting("The camera gives no picture now.")
            return
        self.setFocus()                         # the keys belong to the take now
        self.words_in_sight()
        self.staged = None
        self.problem = self.ended = self.clock = self.tracks = self.lock = None
        self.take_bad = self.again = self.paused = False
        self.events, self.markers, self.prompt_warning = [], 0, ""
        self.logged_row = None
        self.go_on = False
        self.top_row = self.index
        self.start_clock()
        if self.card:
            self.card.hide()
        try:
            self.media = take_files.media_tools(self.tools, self.parent().services.settings.get("folders.ffmpeg"))
            if not take_files.space_ok(self.project.folder, 330_000_000):
                raise ValueError("Make more space before recording.")
            if not self.same_script():
                raise ValueError("The script changed. Close and reopen Record.")
            self.staged, self.target, _ = take_files.prepare(self.project, self.sound_only)
            self.lock = QLockFile(str(self.staged / "capture.lock"))
            self.lock.setStaleLockTime(0)
            if not self.lock.tryLock(0):
                raise ValueError("Could not reserve the recording folder.")
            self.clock = ClockLog(self.staged / "clock.jsonl")
            for name, box in (("camera", self.cameras), ("mic", self.mics)):
                if box.currentData() is not None and not (name == "camera" and self.sound_only):
                    self.options[name] = camera_choice.name_of(box.currentData())      # next time this one is waited for
            if not self.sound_only:
                self.light.take(True)
            self.phase = "starting"
            self.started = time.monotonic()
            self.mode_changed()
            if self.mode.currentIndex() == 2 and self.rows:
                self.panel.note.setText("Voice will start when the recorder is ready.")
            self.status.setText("Starting recorder...")
            self.prompt.update_state()
            kept = self.mic_choice()
            self.tracks = VoiceTracks(self.staged, kept) if kept else None
            if not self.source.attach_audio() or self.problem:
                return
            if self.tracks:
                self.tracks.start()
            self.keep_watch()
            self.clock.event("record", time.perf_counter_ns())
            if self.sound_only:
                after().hold(True)
                self.recorder_runs()
                return
            self.second.record(self.staged)
            self.rec.setOutputLocation(QUrl.fromLocalFile(str(self.staged / "capture.mkv")))
            self.rec.record()
        except (OSError, ValueError, RuntimeError) as exc:
            if self.phase == "ready":           # nothing was opened for this take
                self.unlock()
                self.status.setText(str(exc))
                self.save_waiting(str(exc))
            else:
                self.fail(str(exc))

    def same_script(self):
        return phrases(take_files.read_script(self.project), self.phrase_chars) == self.rows

    def state(self, state):
        if state == QMediaRecorder.StoppedState and self.waiting_for_stop:
            self.waiting_for_stop = False
            if self.phase == "closed":
                self.unlock()
                self.deleteLater()
            return
        if state == QMediaRecorder.RecordingState and self.phase == "starting":
            self.recorder_runs()
        elif state == QMediaRecorder.StoppedState and self.phase in BUSY:
            if self.phase != "stopping":
                self.ended = self.ended or "The recorder stopped unexpectedly."
            self.recorder_stopped()

    def recorder_runs(self):
        self.phase = "countdown"
        self.started = time.monotonic()
        if self.mode.currentIndex() == 2 and self.rows:
            self.voice = Voice(self)
            self.voice.begin()
        if self.phase != "countdown":           # the voice failed at once, and that ended more
            return
        self.show_words(reset=True)
        self.checkpoint()
        self.count.start(self.options["countdown"], self.words_start, wait=self.voice_wait)
        self.show_controls()

    def voice_wait(self):
        """The countdown waits for the speech recognition, so that nobody reads to a strip that does not listen yet."""
        waiting = (self.options["countdown"] and self.voice and not self.voice.ready and not self.checking_mic
                   and time.monotonic() - self.started < 40)
        return "Getting ready to follow your voice" if waiting else ""

    def start_clock(self):
        self.started = time.monotonic()
        self.words_at = self.paused_at = None
        self.paused_for = 0

    def words_start(self):
        """The countdown is over. The edit leaves out what came before."""
        self.words_at = time.monotonic()
        if self.phase == "countdown":
            self.phase = "recording"
            self.clock.event("text", time.perf_counter_ns())
        self.show_words()
        self.show_controls()

    def words_done(self):
        """The last word is read: the strip or the voice follower says so."""
        if self.practicing:
            self.stop_rehearsal()
        elif self.phase == "recording" and self.options["stop_at_end"] and self.rows and not self.go_on:
            self.begin_tail()

    def begin_tail(self):
        if self.phase != "recording":
            return
        if not self.options["tail"]:
            self.stop_recording()
            return
        self.phase = "tail"
        self.tick.stop()
        self.prompt.screen_area.stop()
        self.count.start(self.options["tail"], self.stop_recording, "Hold still   %d")
        self.prompt.update_state()
        self.show_controls()

    def press_stop(self):
        if self.practicing:
            self.toggle_practice()
        elif self.phase == "recording":
            self.begin_tail()
        elif self.phase in ("countdown", "tail"):
            self.stop_recording()

    def record_or_pause(self):
        if self.carded:
            self.record_again()
        elif self.phase == "ready":
            self.record()
        else:
            self.toggle()

    def escape(self, window):
        if self.phase in RUNNING or self.practicing:
            self.press_stop()
        elif self.phase == "rehearsing":        # on a small screen its own button may be out of sight
            self.toggle_mic_check() if self.checking_mic else self.toggle_rehearsal()
        elif self.carded:
            self.card.close_take()
            self.close_card()
        elif window is self:
            self.reject()
        else:
            window.close()

    def start_over(self):
        """In a take: save it and begin a new one at once. The camera stays on."""
        if self.phase in RUNNING:
            self.again = True
            self.stop_recording()
        elif self.practicing:
            self.stop_rehearsal()
            self.toggle_practice()
        elif self.phase not in BUSY:
            self.seek(0)

    def drop_marker(self):
        if self.phase not in RUNNING:
            return
        self.clock.event("marker", time.perf_counter_ns())
        self.markers += 1
        self.mark.setText(f"Marker {self.markers}")

    def press_bad(self):
        if self.phase in RUNNING:
            self.toggle_bad()
        elif self.carded:
            self.card.bad_button.click()

    def toggle_bad(self):
        if self.phase in RUNNING:
            self.take_bad = not self.take_bad
            self.clock.event("bad", time.perf_counter_ns())
            self.show_controls()

    def details(self):
        return dict(read_percent=round(100 * (self.index+1)/len(self.rows)) if self.rows else 0,
                    cue_word_counts=self.cue_word_counts,
                    events=self.events, prompt=self.mode.currentText(),
                    prompt_warning=self.prompt_warning,
                    sound_only=self.sound_only, light=None if self.sound_only else self.light.details(), ended_early=self.ended or "",
                    audio_clock_gap=getattr(self.source, "clock_gap", None))

    @staticmethod
    def flush_clock(clock):
        try:
            clock.flush()
        except OSError:
            pass                                # the next one, or the one at the end, writes it again and says so

    def checkpoint(self, now=True):
        """Once a second not `now`: a slow disk must not make the words stutter."""
        self.last_checkpoint = time.monotonic()
        try:
            if now or self.last_checkpoint - self.last_prompt > 10:
                self.last_prompt = self.last_checkpoint
                atomic.write_json(self.staged / "prompt.json", self.details())
            if now:
                self.clock.flush()
            elif not (self.flusher and self.flusher.is_alive()):
                self.flusher = threading.Thread(target=self.flush_clock, args=(self.clock,), daemon=True)
                self.flusher.start()
            if self.sound_only and self.phase in RUNNING:
                self.source.blocks.flush()
        except OSError as exc:
            self.prompt_warning = f"Prompt backup failed. Picture and sound still need checking. {exc}"
            self.status.setText(self.prompt_warning)
            self.prompt.update_state()

    def keep_watch(self):
        self.looked, self.stood = time.monotonic(), 0
        self.watch.start()

    def stood_still(self, now):
        """The computer slept or was held up since the last look. That time counts against no device: what came meanwhile is
        still waiting to be read."""
        held, self.looked = now - self.looked, now
        if held <= STALL:
            self.stood = 0
        if held <= STALL or self.stood >= STUTTER:
            return False
        self.stood += min(held, ONE_PAUSE)
        self.last_frame = min(now, self.last_frame + held)
        if getattr(self.source, "last_audio", None):
            self.source.last_audio = min(now, self.source.last_audio + held)
        if self.phase == "stopping":
            self.stopping = min(now, self.stopping + held)
        elif self.phase == "starting":          # later it is the take's own length
            self.started = min(now, self.started + held)
        return True

    def monitor(self):
        now = time.monotonic()
        self.show_length()
        if self.stood_still(now):
            return
        if self.phase == "rehearsing":
            if self.voice and now - self.source.last_audio > 4:
                self.stop_rehearsal("No microphone data. Check the input and try again.")
            elif self.before_test[0] == "ready" and not self.sound_only and now - self.last_frame > 12:
                self.camera_failed("No new pictures from the camera.")
            return
        if self.phase == "stopping":
            if now - self.stopping > 15:
                self.waiting_for_stop = self.rec.recorderState() != QMediaRecorder.StoppedState
                self.phase = "failed"
                self.again = False
                self.problem = "Stop timed out. Close this window and check recovery from Record."
                self.status.setText("Take unverified. " + self.problem)
                self.release()
                self.show_controls()
                self.next_job()                 # a take from before Start over is whole
            return
        if self.phase == "starting" and now - self.started > 12:
            self.fail("The recorder did not start.")
        elif not self.sound_only and self.phase != "checking file" and now - self.last_frame > 12:
            self.camera_failed("No new pictures from the camera.")
        elif self.phase in RUNNING:
            if now - self.last_checkpoint > 1:
                self.checkpoint(now=False)
            if now - getattr(self.source, "last_audio", now) > 4:
                self.fail("The microphone stopped delivering sound.")
                return
            try:
                files = [take_files.captured(folder) for folder in [self.staged, *(job.staged for job in self.jobs)]]
                size = sum(file.stat().st_size for file in files if file)
                # Each take is saved as a second file. That must still fit when this one has ended.
                if not take_files.space_ok(self.staged, size + 300_000_000):
                    self.fail("The disk is nearly full.")
                    return
            except OSError as exc:
                self.fail(str(exc))
                return
            self.progress()
            if not self.sound_only and now - self.last_frame > 3:
                self.status.setText("Picture stalled. Still recording while waiting for the camera.")
            elif abs(getattr(self.source, "clock_gap", 0)) > .25:
                self.status.setText("Some sound was lost. The timing is corrected when the take is saved. Still recording.")

    def fail(self, reason):
        """Something broke. What a running take has so far is saved like any other take."""
        if self.phase in ("failed", "closed", "stopping", "checking file"):
            return
        if self.phase == "rehearsing":
            self.stop_rehearsal()
        if self.phase in RUNNING:
            self.ended = self.ended or reason
            self.again = False
            self.stop_recording()
            return
        if self.phase == "starting":
            self.problem = self.problem or reason
            self.phase = "failed"               # the recorder's own signal must not take this for a take
            self.rec.stop()
            self.end_take()
            self.unlock()
            if take_files.captured(self.staged):
                reason += " What was recorded is kept. You find it in Record, under Unverified recording."
        if self.sound_only:
            self.phase = "ready"
            self.status.setText(reason)
        else:
            self.close_preview(reason + " Press Check picture to try again.")
        self.mode_changed()
        self.save_waiting(reason)

    def save_waiting(self, reason):
        """Start over could not begin its new take. The one before it is still to be saved."""
        if self.jobs:
            self.notice = reason
            self.phase = "checking file"
            self.show_controls()
            self.next_job()

    def stop_recording(self):
        if self.phase not in RUNNING:
            return
        self.count.stop()
        self.clock.event("stop", time.perf_counter_ns())
        self.checkpoint()
        self.phase = "stopping"
        self.stopping = time.monotonic()
        self.tick.stop()
        self.prompt.screen_area.stop()
        self.status.setText("Finishing the recording...")
        self.prompt.update_state()
        self.show_controls()
        if self.sound_only:
            self.recorder_stopped()
            return
        self.rec.stop()
        self.second.stop()
        if self.phase == "stopping" and self.rec.recorderState() == QMediaRecorder.StoppedState:
            self.recorder_stopped()

    def end_take(self):
        """Close what belongs to one take. The camera stays on."""
        self.light.take(False)
        self.count.stop()
        self.tick.stop()
        self.prompt.screen_area.stop()
        self.close_voice()
        self.second.stop()
        if self.tracks:
            self.tracks.stop()
        try:
            self.source.end_take()
            if self.clock:
                self.clock.close()
        except OSError as exc:
            self.prompt_warning = self.prompt_warning or f"Prompt backup failed. {exc}"

    def recorder_stopped(self):
        """The file is closed. It is checked and named now, or after the next take when that begins at once."""
        error = "" if self.sound_only or self.rec.error() == QMediaRecorder.NoError else self.rec.errorString()
        self.phase = "checking file"
        self.end_take()
        if error:
            self.ended = self.ended or error
        self.jobs.append(SimpleNamespace(staged=self.staged, target=self.target, details=self.details(), tracks=self.tracks,
                                         media=self.media, lock=self.lock, voice_lost=self.voice_lost))
        self.restore_mode()
        self.lock = self.tracks = None
        self.paused, self.index = False, self.top_row
        self.words_at = None
        self.mark.setText("Marker")
        self.show_words(reset=True)
        self.prompt.update_state()
        if self.again:
            self.phase = "ready"
            QTimer.singleShot(0, self, self.record)     # Qt's recorder is still inside its own signal
            return
        self.status.setText("Checking the picture and sound tracks...")
        self.show_controls()
        QTimer.singleShot(0, self, self.next_job)

    def restore_mode(self):
        if self.voice_lost:
            self.voice_lost = False
            self.mode.setCurrentIndex(2)

    def next_job(self):
        if self.job or not self.jobs or self.phase not in ("checking file", "failed"):
            return
        self.job = job = self.jobs.pop(0)

        def work():
            info = self.finish(job)
            return info, measure_take(str(job.target), job.media)
        self.worker = w.Work(work, self)
        self.worker.done.connect(self.checked)
        self.worker.start()

    @staticmethod
    def finish(job):
        if job.tracks:
            job.tracks.wait()                   # their files are complete before they get the take's name
        return take_files.finish(job.staged, job.target, job.details, job.media)

    def checked(self, result, problem):
        self.worker.wait()
        job, self.job = self.job, None
        entry = None
        if not problem:
            info, sound = result
            try:
                rel = take_files.register(self.project, job.target, job.staged, info)
                self.saved = rel
                entry = SimpleNamespace(file=rel, number=int(job.target.stem.rsplit("_", 1)[1]), info=info, sound=sound,
                                        bad=bool(info.get("marked_bad")), path=str(job.target), staged=job.staged)
                self.takes_done.append(entry)
                if job.voice_lost:
                    info["voice_lost"] = True
            except Exception as exc:            # whatever it is, the window must not stay in "checking file"
                problem = f"Could not index {job.target}. {exc}"
        if entry:
            after().look(self.project, job.media)
        if job.lock and job.lock.isLocked():
            job.lock.unlock()
        if self.phase == "closed":
            return
        number = int(job.target.stem.rsplit("_", 1)[1])
        self.batch.append((number, entry, problem))
        if problem:
            self.problem = problem
        if self.jobs:
            self.next_job()
            return
        batch, self.batch = self.batch, []
        lost = [f"Take {n} is not verified. {why} The recording is kept. You find it in Record, under Unverified recording."
                for n, _, why in batch if why]
        if self.phase == "failed":
            saved = [f"Take {n} is saved." for n, good, _ in batch if good]
            self.status.setText(" ".join([self.status.text(), *saved, *lost]))
            return
        self.phase = "ready"
        if self.source.late:
            self.source.late = False
            self.source.changed()
        if self.phase == "ready" and not self.sound_only and (self.camera_gone or not getattr(self, "preview_started", False) or time.monotonic() - self.last_frame > 3):
            self.close_preview("The camera is off. Press Check picture before the next take.")
        self.mode_changed()
        if entry:
            self.show_saved(entry, lost)
        else:
            self.status.setText(" ".join(lost + [f"Take {n} is saved." for n, good, _ in batch if good]))
        if self.notice:
            self.status.setText((self.status.text() + " The next take did not begin. " + self.notice).strip())
            self.notice = ""

    # ---- the saved take

    def show_saved(self, entry, lost=()):
        info, seconds = entry.info, entry.info["seconds"]
        warnings = list(info.get("capture_warnings") or []) + list(info.get("timing_notes") or [])
        if info.get("timing_repaired") and info.get("timing_notes"):
            warnings.append("The timing was corrected.")
        if info.get("ended_early"):
            warnings.insert(0, "The take ended early. " + info["ended_early"])
        if info.get("prompt_warning"):
            warnings.append("Prompt backup failed. Check the recorded cues.")
        if info.get("log_problem"):
            warnings.append(info["log_problem"])
        if info.get("voice_lost"):
            warnings.append("The words stopped following your voice in this take.")
        second = "" if self.sound_only else self.second.trouble_in(entry.staged)
        if second:
            warnings.append(second)
        warnings.extend(lost)
        if info.get("voice_note"):
            warnings.append(info["voice_note"])
        if self.light.warning and not self.sound_only:
            warnings.append(self.light.warning)
        heading = f"Take {entry.number} is saved, {w.clock(seconds)}"
        if not self.options["review"]:
            self.status.setText(" ".join([heading + ".", entry.sound["verdict"], *warnings]))
            return
        if self.card is None:
            self.card = TakeCard(self)
            self.card.keep.connect(self.close_card)
            self.card.again.connect(self.record_again)
            self.card.bad.connect(self.mark_saved)
            self.card.edit.connect(self.edit_saved)
            self.card.show_after.connect(lambda on: self.options.__setitem__("review", on))
            self.outer.insertWidget(self.outer.indexOf(self.status), self.card, 1)
        facts = dict(entry.sound, markers=info.get("markers"), text_starts=info.get("text_starts"))
        self.card.show()
        self.show_controls()
        self.card.edit_button.setVisible(not self.sound_only)
        self.card.player.screen.setVisible(not self.sound_only)
        self.card.show_take(entry.path, heading, facts, entry.bad, warnings, True)
        self.status.setText("")
        self.panel.hide()
        self.mic_note.hide()
        self.card.keep_button.setFocus()

    def close_card(self):
        self.card.hide()
        self.mode_changed()
        self.tell_mic(self.choice_note)
        ready = self.phase == "ready"
        self.status.setText("Press Check picture before the next take." if not ready else "Ready for the next take."
                            + ("" if self.sound_only else " " + self.light.note()).rstrip())

    def record_again(self):
        self.card.close_take()
        self.close_card()
        if self.phase == "ready":
            self.record()

    def mark_saved(self, bad):
        entry = self.takes_done[-1]
        try:
            take_files.mark_bad(self.project, entry.file, bad)
            entry.bad = bad
        except OSError as exc:
            self.card.set_bad(not bad)
            self.card.say(f"The mark could not be saved. {exc}", "bad")

    def edit_saved(self):
        self.edit_take = self.takes_done[-1].file
        self.accept()

    def release(self):
        if getattr(self, "released", False):
            return
        self.released = True
        if self.checking_mic:                   # the window closes in the middle of a check
            self.checking_mic = False
            self.check_mic.setText("Check microphone")
            self.tell_mic("")
        self.practicing = False
        if self.card:
            self.card.close_take()
        self.end_take()
        self.prompt.close()                     # first, so that a floating strip floats again next time
        if self.prompt.window_box.isVisible():
            self.prompt.window_box.close()
        self.watch.stop()
        self.panel.hide()
        self.light.close()
        self.second.close()
        self.source.close()

    def unlock(self):
        if self.lock and self.lock.isLocked():
            self.lock.unlock()

    def cleanup(self, *_):
        self.phase = "closed"
        self.release()
        if not self.waiting_for_stop:
            self.unlock()
        for job in self.jobs:                   # not looked at any more. Record can recover them
            if job.lock and job.lock.isLocked():
                job.lock.unlock()
        self.jobs = []

    def reject(self):
        if self.phase in RUNNING:
            self.press_stop()
        elif self.phase not in ("starting", "stopping", "checking file") and not self.job:
            super().reject()

    # ---- the words

    def progress(self):
        text = {"countdown": "Recording, countdown", "tail": "Recording the last seconds"}.get(
            self.phase, "Words paused, still recording" if self.paused else "Recording")
        self.status.setText(f"{text}   {w.clock(time.monotonic() - self.started)}   {self.prompt_warning}"
                            + (" The words no longer follow your voice. Use Next." if self.voice_lost else "")
                            + (self.tracks.look() if self.tracks else ""))

    def expected(self):
        """(seconds read so far, probable length, share read)."""
        total = sum(self.cue_word_counts)
        if not total:
            return self.spoken(), None, None
        done, spoken = sum(self.cue_word_counts[:self.index]), self.spoken()
        steady = self.mode.currentIndex() == 0
        rate = self.pace.value() / 60 if steady or spoken < 8 or done < 10 else done / spoken
        return spoken, spoken + (total - done) / max(.5, rate), done / total

    def spoken(self):
        if self.words_at is None:
            return 0
        return (self.paused_at or time.monotonic()) - self.words_at - self.paused_for

    def show_length(self):
        spoken, total, share = self.expected()
        text = w.clock(spoken) if spoken else ""
        if total is not None:
            text += (" of about " if text else "About ") + w.clock(total) + (f", {round(share * 100)}% read" if spoken else "")
        limit = self.options["warn_seconds"]
        long = bool(limit and (total if total is not None else spoken) > limit)
        self.length.setText(text + (f". Longer than {w.clock(limit)}" if long else ""))
        tone = "warn" if long else "dim"
        if self.length.property("tone") != tone:
            self.length.setProperty("tone", tone)
            w.restyle(self.length)

    @property
    def current(self):
        return self.prompt.screen_area.cue(self.index)

    @property
    def upcoming(self):
        return self.prompt.screen_area.cue(self.index + 1)

    def show_words(self, *, reset=False):
        self.tick.stop()
        if self.index + 1 < len(self.rows):
            self.go_on = False
        self.prompt.display(reset=reset)
        if self.phase in RUNNING and self.rows and self.index != self.logged_row:
            self.clock.event("cue", time.perf_counter_ns(), self.index)
            self.logged_row = self.index
        if self.phase in RUNNING:
            self.progress()
        moving = self.phase == "recording" or self.practicing and not self.count.running
        if moving and not self.paused and self.mode.currentIndex() == 0 and self.rows and (
                self.index + 1 < len(self.rows) or self.practicing or self.options["stop_at_end"] and not self.go_on):
            self.tick.start(delay(self.rows[self.index], self.pace.value()))

    def toggle(self):
        if self.count.running and (self.phase == "countdown" or self.practicing):
            self.count.skip()
            return
        if self.phase == "tail":                # not finished after all
            self.count.stop()
            self.phase = "recording"
            self.go_on = True                   # the last word was read already, and must not end the take again by itself
            self.show_words()
            self.show_controls()
            return
        if self.phase not in ("rehearsing", "recording") or self.checking_mic:
            return
        self.paused = not self.paused
        now = time.monotonic()
        if self.paused:
            self.paused_at = now
        elif self.paused_at:
            self.paused_for, self.paused_at = self.paused_for + now - self.paused_at, None
        self.realign_voice()
        self.show_controls()
        if self.phase == "rehearsing":
            self.rehearsal_status()
        else:
            self.events.append([self.rec.duration(), "pause" if self.paused else "resume"])
            self.clock.event("pause" if self.paused else "resume", time.perf_counter_ns())
            self.checkpoint()
        self.show_words()

    def advance(self):
        if self.index + 1 < len(self.rows):
            self.index += 1
            self.show_words()
        elif self.phase == "recording" or self.practicing:
            self.words_done()

    def restart(self):
        self.seek(previous(self.rows, self.index), "restart")

    def realign_voice(self):
        if self.voice:
            self.voice.realign()

    def seek(self, target, action="seek"):
        if self.carded or self.phase not in ("setup", "checking", "ready", "rehearsing", *RUNNING):
            return
        if not 0 <= target < len(self.rows) or target == self.index:
            return
        self.index = target
        self.realign_voice()
        if self.phase in RUNNING:
            self.events.append([self.rec.duration(), action, self.index])
            self.checkpoint()
        # A deliberate long seek should not race through intervening sentences.
        self.show_words(reset=target == 0 or abs(target - self.prompt.screen_area.position) > 3)
