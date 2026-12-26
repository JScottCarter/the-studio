"""Offscreen rehearsal with synthetic input. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import struct
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

from studio.rooms.prompt_settings import FONT
from studio.rooms.prompter import VoiceCursor, follow
from studio.rooms.speech_worker import BLOCK_BYTES, CONTEXT_BYTES, speech_windows


def test_end_of_speech_survives_silence():
    quiet = bytes(BLOCK_BYTES)
    first = struct.pack("<h", 5000) * (BLOCK_BYTES // 2)
    last = struct.pack("<h", 3500) * (BLOCK_BYTES // 2)
    assert not list(speech_windows([quiet] * 20))
    assert list(speech_windows([first, quiet])) == [first + quiet]
    # A pause is told once. The words before it are not decoded again and again.
    windows = list(speech_windows([first] + [quiet] * 40))
    assert windows == [first + quiet, first + quiet * 2, first + quiet * 3, None]
    # The consumer might still be decoding the first window at the end of the sentence.
    windows = list(speech_windows([first, last] + [quiet] * 20))
    assert windows[0] == first + last and windows[-2:] == [first + last + quiet * 3, None]
    assert max(map(len, speech_windows([first] * 70))) == CONTEXT_BYTES
    # A weak microphone in a quiet room: about -54 dB is speech there.
    hiss, weak = struct.pack("<h", 6) * (BLOCK_BYTES // 2), struct.pack("<h", 65) * (BLOCK_BYTES // 2)
    assert not list(speech_windows([hiss] * 20))
    assert len(list(speech_windows([hiss] * 20 + [weak] * 5))) == 4


def test_short_cue():
    rows = ["Hello.", "Today I want to", "share a story.", "Goodbye."]
    assert follow(rows, 0, " Hello! ") == 1
    assert follow(rows, 0, "Hello. Today I want to") == 2
    assert follow(rows, 0, "well hello") == 0
    assert follow(rows, 0, "Today") == 0
    assert follow(rows, 0, "goodbye") == 0
    assert follow(rows, 1, "today") == 1
    assert follow(rows, 3, "goodbye") == 3
    assert follow(["I", "agree"], 0, "I") == 0
    assert follow(["{smile}", "Next"], 0, "smile") == 0
    cursor = VoiceCursor()
    assert cursor.update(["Hi.", "Hi.", "Next."], 0, "hi") == 1
    assert cursor.update(["Hi.", "Hi.", "Next."], 1, "Hi!") == 1


def test_voice_session(tmp_path):
    # Keep QApplication separate from tests which create QCoreApplication.
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(root),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1")
    for key in ("TEMP", "TMP", "HOME", "APPDATA", "LOCALAPPDATA", "STUDIO_HOME", "USERPROFILE"):
        env[key] = str(tmp_path)
    child = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], env=env,
                           cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert child.returncode == 0 and "voice checks passed" in child.stdout, child.stdout + child.stderr


def exercise(work):
    import numpy as np
    from PySide6.QtCore import QObject, QProcess, Signal, Qt
    from PySide6.QtGui import QFontMetricsF, QImage
    from PySide6.QtMultimedia import QMediaRecorder
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    from studio.project.store import Project
    from studio.rooms import capture, take_files, voice
    from studio.shell import theme

    app = QApplication([])
    app.setStyleSheet(theme.qss("dark"))
    app.setQuitOnLastWindowClosed(False)
    errors = []
    def report(kind, value, tb):
        errors.append(value)
        sys.__excepthook__(kind, value, tb)
    sys.excepthook = report
    parent = QWidget()
    parent.services = SimpleNamespace(settings={"record.countdown": 0, "record.tail": 0})
    project = Project.create("Practice", str(work))
    take_files.save_script(project, "Hello.\nToday I want to\nshare a story.\nGoodbye.")
    folder = Path(project.folder)

    def snapshot():
        return {f.relative_to(folder): f.read_bytes() if f.is_file() else None for f in folder.rglob("*")}

    before = snapshot()

    def forbidden(*args, **kwargs):
        raise AssertionError("Physical media access forbidden")

    capture.QCamera = capture.QMediaDevices = capture.QAudioSource = forbidden
    capture.picture_check = lambda image: ""
    sources = []

    class Input(QObject):
        readyRead = Signal()
        refuse = False

        def __init__(self, device, fmt, owner):
            super().__init__(owner)
            assert fmt.channelCount() == 2 and fmt.sampleRate() == 48000
            assert all(s.stopped for s in sources)
            self.stopped = False
            sources.append(self)

        def setBufferSize(self, size):
            pass

        def start(self):
            return None if self.refuse else self

        def readAll(self):
            return self.data

        def push(self, data):
            self.data = data
            self.readyRead.emit()

        def stop(self):
            self.stopped = True

    class Synthetic(capture.Devices):
        def __init__(self, d):
            self.dialog = d
            self.audio = self.stream = None
            mic = SimpleNamespace(id=lambda: 42, description=lambda: "Test array", isFormatSupported=lambda fmt: fmt.channelCount() == 2)
            camera = SimpleNamespace(id=lambda: 43, description=lambda: "Synthetic image")
            self.devices = SimpleNamespace(videoInputs=lambda: [camera], audioInputs=lambda: [mic])
            d.mics.addItem("Test array", mic)
            d.cameras.addItem("Synthetic image", camera)

        def preview(self):
            assert self.check()
            image = QImage(320, 180, QImage.Format_RGB888)
            image.fill(0)
            self.dialog.frame(SimpleNamespace(isValid=lambda: True, toImage=lambda: image))

    class Speech(QProcess):
        def start(self, program, args):
            env = self.processEnvironment()
            assert program == "fake-python" and args[-1].endswith("speech_worker.py")
            assert env.value("HF_HUB_OFFLINE") == env.value("TRANSFORMERS_OFFLINE") == "1"
            self.data = bytearray()
            self.lines = []
            self.running = True

        def state(self):
            return QProcess.Running if self.running else QProcess.NotRunning

        def write(self, data):
            self.data.extend(data)

        def say(self, line, generation=None):
            if line.startswith("heard "):
                if generation is None:
                    generation = self.parent().voice.generation
                line = f"heard {generation} " + line[6:]
            self.lines.append(line.encode() + b"\n")
            self.readyReadStandardOutput.emit()

        def canReadLine(self):
            return bool(self.lines)

        def readLine(self):
            return self.lines.pop(0)

        def kill(self):
            self.running = False
            self.errorOccurred.emit(QProcess.Crashed)

        def waitForFinished(self, timeout):
            return True

    capture.QAudioSource = Input
    voice.QProcess = Speech

    def window(p=project):
        d = capture.Capture(parent, p, dict(python="fake-python", hf_home=str(work)), Synthetic)
        # The session's real recorder is never started. Intercept the user's Record click.
        d.rec = Mock()
        d.rec.duration.return_value = 0
        d.rec.recorderState.return_value = QMediaRecorder.StoppedState
        d.setModal(True)
        d.show()
        d.mode.setCurrentText("Voice (local)")
        app.processEvents()
        assert d.panel.test.isVisible() and d.panel.test.isEnabled()
        return d

    def key(window, code):
        window.activateWindow()
        app.processEvents()
        assert app.activeWindow() is window
        QTest.keyClick(window.focusWidget() or window, code)
        app.processEvents()

    def visible(area):
        return {index: (y, emphasis) for index, y, emphasis in area.visible_cues()}

    def painted_text_top(area, index):
        # Inspect just this offscreen widget in memory. The two eye-line marks
        # stay put while the same cue's first painted pixels move upward.
        image = area.grab().toImage().scaled(area.size()).convertToFormat(QImage.Format_RGBA8888)
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(area.height(), area.width(), 4)
        mid = area.reading_y + area.line_height // 2
        for x in (10, area.width() - 11):
            red, green, blue, _ = pixels[mid, x]
            assert red > green > blue and red > 200
        y = round(visible(area)[index][0])
        band = pixels[y:y + area.line_height, area.margin:-area.margin, 1]
        ink = np.flatnonzero((band > 100).any(axis=1))
        assert ink.size, (index, y)
        return y + int(ink[0])

    def check_read_ahead(area):
        cues = visible(area)
        assert cues[0] == (area.reading_y, 1.)
        assert 0 < area.reading_y < area.height()
        bottom = 0
        for index in range(3):
            y, emphasis = cues[index]
            layout = area.cue(index)
            assert layout.lineCount() >= 1 and layout.boundingRect().height() > 0
            assert y >= bottom and (index == 0 or emphasis < 1)
            bottom = y + layout.boundingRect().height()
            assert bottom <= area.height(), (layout.text(), bottom, area.height())
            for i in range(layout.lineCount()):
                assert layout.lineAt(i).naturalTextWidth() <= area.width() - 2 * area.margin + 1

    d = window()
    assert not sources and d.phase == "setup"
    d.panel.test.click()
    assert not d.start.isEnabled() and not hasattr(d, "preview_started")
    assert d.phase == "rehearsing" and "Loading" in d.panel.note.text()
    assert d.panel.level.text() == "Mic starting"
    assert "Nothing is being recorded" in d.status.text()
    assert d.session.audioBufferInput() is None
    proc = d.voice.process
    mic = sources[-1]
    signal = struct.pack("<hh", 16000, 8000) * 12000
    mic.push(signal)
    assert d.panel.meter.value() > 0 and not proc.data
    proc.say("ready")
    assert "Listening" in d.panel.note.text()
    assert not d.panel.rewind.isChecked() and not d.voice.cursor.allow_restart
    strip = d.prompt
    assert [label.text() for label in strip.labels] == ["Hello.", "Today I want to", "share a story."]
    area = strip.screen_area
    assert strip.font_px > 32 and area.typeface.pixelSize() == strip.font_px
    check_read_ahead(area)
    area.set_font_size(strip.font_px)                       # with the font of the Studio's style, which came after the strip was made
    original_height, original = area.line_height, strip.font_px
    strip.larger.click()
    assert strip.font_px == original + 4 and area.line_height > original_height
    strip.smaller.click()
    assert strip.font_px == original and area.line_height == original_height
    key(d, Qt.Key_PageDown)
    assert d.index == area.target == 1
    # A real timer tick, with the event loop running and no audio or camera.
    for _ in range(25):
        if area.position:
            break
        QTest.qWait(10)
    assert 0 < area.position < 1 and area.timer.isActive()
    key(d, Qt.Key_PageUp)
    assert d.index == area.position == 0 and not area.timer.isActive()
    key(d, Qt.Key_Space)
    assert d.paused
    key(d, Qt.Key_Space)
    assert not d.paused
    old = d.voice.generation
    mic.push(signal[:14])
    strip.next.click()
    proc.say("heard Today I want to", generation=old)
    assert d.index == area.target == 1 and not d.voice.tail
    strip.detach.click()
    box = strip.window_box
    app.processEvents()
    assert box.isVisible() and strip.window() is box and d.isVisible()
    assert box.windowFlags() & Qt.WindowStaysOnTopHint
    assert "No recording" in strip.state.text() and d.index == 1
    key(box, Qt.Key_PageDown)
    assert d.index == area.target == 3 and not d.upcoming.text()
    key(box, Qt.Key_PageUp)
    assert d.index == 1
    key(d, Qt.Key_PageDown)
    assert d.index == 3
    key(d, Qt.Key_PageUp)
    assert d.index == 1
    key(d, Qt.Key_Space)
    assert d.paused and box.isVisible()
    key(d, Qt.Key_Space)
    assert not d.paused
    key(box, Qt.Key_Space)
    assert d.paused and "paused" in strip.state.text()
    key(box, Qt.Key_Down)
    assert d.index == area.position == 2 and d.paused and not area.timer.isActive()
    key(box, Qt.Key_Up)
    assert d.index == 1
    key(box, Qt.Key_Home)
    assert d.index == area.position == 0 and not area.timer.isActive()
    key(box, Qt.Key_Space)
    assert not d.paused
    box.close()
    app.processEvents()
    assert strip.window() is d and d.phase == "rehearsing" and not mic.stopped
    assert not d.events and snapshot() == before
    d.pause.click()
    proc.say("heard Hello.")
    assert d.paused and not d.events and d.index == 0 and "Microphone still on" in d.status.text()
    d.pause.click()
    assert not d.paused and not d.events
    mic.push(signal[:14])
    mic.push(signal[14:])
    block = struct.pack("<h", 12000) * (BLOCK_BYTES // 2)
    assert proc.data == (d.voice.generation.to_bytes(4, "little") + block) * 2
    proc.say("heard Off script")
    assert d.index == 0 and not d.panel.heard.text() and "Speech detected" in d.panel.note.text()
    d.panel.show_heard.click()
    proc.say("heard Hello.")
    assert d.current.text() == "Today I want to" and d.panel.heard.text().endswith("Hello.")
    assert "Following" in d.panel.note.text()
    assert area.position == 0 and area.target == 1 and area.timer.isActive()
    # Step the visual clock deterministically between overlapping speech results.
    initial_y = visible(area)[1][0]
    ink_start = painted_text_top(area, 1)
    area._advance(.04)
    first_y, emphasis = visible(area)[1]
    assert 0 < area.position < 1 and area.reading_y < first_y < initial_y and 0 < emphasis < 1
    proc.say("heard Hello.")
    proc.say("heard Today")
    assert area.target == d.index == 1
    motion = (area.position, area.velocity, visible(area))
    proc.say("heard Hello. Today I want to")
    assert d.current.text() == "share a story." and d.index == area.target == 2
    assert (area.position, area.velocity, visible(area)) == motion
    area._advance(.04)
    assert motion[0] < area.position < 1 and visible(area)[1][0] < first_y
    assert area.reading_y < painted_text_top(area, 1) < ink_start
    d.pause.click()
    frozen = area.position
    assert d.paused and not area.timer.isActive()
    strip.detach.click()
    box.resize(900, 400)
    strip.larger.click()
    app.processEvents()
    assert strip.window() is box and area.position == frozen and area.target == 2
    assert painted_text_top(area, 1) > area.reading_y
    box.close()
    strip.smaller.click()
    app.processEvents()
    assert strip.window() is d and area.position == frozen and not area.timer.isActive()
    before_resume = painted_text_top(area, 2)
    d.pause.click()
    assert area.timer.isActive()
    for _ in range(80):
        old_y = visible(area)[2][0]
        prior = area.position
        area._advance(.016)
        assert prior < area.position <= 2 and visible(area)[2][0] < old_y
        if not area.timer.isActive():
            break
    assert area.position == 2 and area.velocity == 0 and not area.timer.isActive()
    assert visible(area)[2] == (area.reading_y, 1.) and visible(area)[1][0] < area.reading_y
    assert area.reading_y <= painted_text_top(area, 2) < before_resume
    strip.prev.click()
    area._advance(.05)
    assert 1 < area.position < 2 and area.velocity < 0 and d.index == 1
    turn = area.position
    strip.next.click()
    assert area.position == turn and area.target == 2
    area._advance(.05)
    assert turn < area.position < 2 and area.velocity > 0
    key(d, Qt.Key_Home)
    assert d.index == area.position == 0 and not area.timer.isActive()
    assert not d.events and snapshot() == before
    d.panel.show_heard.click()
    assert not d.panel.heard.text()
    d.pause.click()
    d.panel.test.click()
    assert d.phase == "setup" and d.index == 0 and mic.stopped and not proc.running
    assert not d.paused and not d.pause.isEnabled() and d.panel.level.text() == "Mic off"
    assert d.panel.meter.value() == 0 and not d.watch.isActive()
    proc.say("heard Hello.", generation=0)
    assert not d.index and not d.events
    d.rec.record.assert_not_called()

    Input.refuse = True
    d.panel.test.click()
    assert d.phase == "setup" and sources[-1].stopped and "Could not open" in d.panel.note.text()
    Input.refuse = False
    d.panel.test.click()
    d.voice.timeout.timeout.emit()
    assert d.phase == "setup" and sources[-1].stopped and "too long" in d.panel.note.text()
    d.panel.test.click()
    d.voice.process.errorOccurred.emit(QProcess.FailedToStart)
    assert d.phase == "setup" and sources[-1].stopped and "Could not start" in d.panel.note.text()
    d.panel.test.click()
    sources[-1].push(bytes(4800))
    assert d.panel.level.text() == "Mic quiet"
    d.source.last_audio -= 5
    d.monitor()
    assert d.phase == "setup" and sources[-1].stopped and "No microphone data" in d.panel.note.text()
    d.panel.test.click()
    d.mode.setCurrentText("Manual")
    assert sources[-1].stopped and d.voice is None and d.panel.isHidden()
    d.mode.setCurrentText("Voice (local)")
    d.panel.test.click()
    d.reject()
    assert sources[-1].stopped and d.voice is None

    d = window()
    count = len(sources)
    d.check.click()
    assert d.phase == "ready" and d.start.isEnabled() and len(sources) == count
    prior = d.status.text()
    d.panel.test.click()
    d.voice.process.finished.emit(1, QProcess.NormalExit)
    assert d.phase == "ready" and sources[-1].stopped and "parts for speech" in d.panel.note.text()
    assert d.start.isEnabled() and d.watch.isActive() and d.status.text() == prior
    d.panel.test.click()
    d.voice.process.say("ready")
    d.voice.process.say("heard Hello.")
    d.panel.test.click()
    assert d.phase == "ready" and d.index == 0 and d.mics.isEnabled()
    assert sources[-1].stopped and d.start.isEnabled() and d.status.text() == prior
    d.panel.test.click()
    first = d.voice.process
    first.say("ready")
    first.say("heard Hello.")
    assert d.index == 1 and d.session.audioBufferInput() is None
    assert snapshot() == before and not d.events and not hasattr(d, "staged")
    old_mic = sources[-1]
    with patch.object(take_files, "media_tools", return_value=("unused", "unused")), \
            patch.object(take_files, "space_ok", return_value=True):
        d.start.click()
    d.rec.record.assert_called_once()
    assert d.phase == "starting" and old_mic.stopped and not first.running
    assert d.index == 0 and d.source.blocks.samples == 0 and not d.source.blocks.pending
    assert d.session.audioBufferInput() is not None and d.panel.test.isHidden()
    d.state(QMediaRecorder.RecordingState)
    active = d.voice.process
    assert active is not first and not active.data and not d.events
    active.say("ready")
    first.say("heard Hello.")
    assert d.index == 0
    d.source.blocks.send = lambda buf: True
    sources[-1].push(signal)
    assert d.source.blocks.samples == 11264 and active.data == (bytes(4) + block) * 2
    d.prompt.detach.click()
    box = d.prompt.window_box
    app.processEvents()
    box.move(60, 55)
    box.resize(760, 330)
    key(box, Qt.Key_PageDown)
    assert d.index == 1
    key(box, Qt.Key_Space)
    assert "still recording" in d.prompt.state.text() and d.paused
    checkpoint = d.staged / "prompt.json"
    import json
    info = json.loads(checkpoint.read_text())
    assert info["events"] == [[0, "seek", 1], [0, "pause"]]
    assert info["cue_word_counts"] == [1, 4, 3, 1] and info["read_percent"] == 50
    box.close()
    app.processEvents()
    assert d.phase == "recording" and d.paused and d.prompt.window() is d
    assert json.loads(checkpoint.read_text()) == info and not sources[-1].stopped
    d.last_checkpoint = -1
    d.monitor()
    assert d.last_checkpoint > 0 and d.phase == "recording"
    d.rec.stop.assert_not_called()
    key(d, Qt.Key_PageUp)
    key(d, Qt.Key_Space)
    assert not d.paused and d.index == 0
    active.say("heard Hello.", generation=0)
    assert d.index == 0
    d.pause.click()
    active.say("heard Hello.")
    assert d.index == 0 and "still recording" in d.status.text()
    d.pause.click()
    d.panel.show_heard.click()
    active.say("heard Hello.")
    assert d.index == 1 and d.panel.heard.text()
    d.checkpoint()
    assert "Hello" not in (d.staged / "prompt.json").read_text()
    active.finished.emit(1, QProcess.CrashExit)
    assert d.phase == "recording" and d.mode.currentText() == "Manual"
    assert d.voice is None and not sources[-1].stopped and "Still recording" in d.panel.note.text()
    assert not d.panel.heard.text()
    d.next.click()
    assert d.index == 2
    d.rec.stop.assert_not_called()
    d.cleanup()
    d.hide()
    assert sources[-1].stopped and not d.prompt.screen_area.timer.isActive()
    wide = Project.create("Wide", str(work))
    lines = ["Once the recording is ready for review.", "Review gives us a moment to check the cut.",
             "The point is to keep a natural rhythm."]
    take_files.save_script(wide, " ".join(lines))
    parent.services.settings = {"prompt": {"phrase_chars": 44}, "record.countdown": 0, "record.tail": 0}
    d = window(wide)
    assert d.rows == lines and [label.text() for label in d.prompt.labels] == lines
    d.prompt.detach.click()
    box = d.prompt.window_box
    box.resize(770, 380)
    app.processEvents()
    area = d.prompt.screen_area
    # The offscreen font may be fixed-width. Exercise both layouts using the
    # measured text width rather than assuming a particular desktop font.
    for _ in range(8):
        if any(layout.lineCount() > 1 for layout in d.prompt.labels):
            break
        area.set_font_size(d.prompt.font_px + 4)            # larger than the strip itself would choose
        app.processEvents()
    check_read_ahead(area)
    assert any(layout.lineCount() > 1 for layout in d.prompt.labels)
    metrics = QFontMetricsF(area.typeface)
    longest = max(metrics.horizontalAdvance(line) for line in lines)
    total_padding = box.width() - area.width() + 2 * area.margin
    box.resize(int(longest) + total_padding + 20, 450)
    app.processEvents()
    check_read_ahead(area)
    assert all(layout.lineCount() == 1 for layout in d.prompt.labels)
    d.next.click()
    area._advance(.05)
    halfway = area.position
    assert 0 < halfway < 1
    box.resize(770, 380)
    assert area.position == halfway and area.target == d.index == 1
    app.processEvents()
    # Smaller words, no broken lines, unless a wide stand-in font does not fit at the smallest size either.
    assert all(area.cue(i).lineCount() == 1 for i in range(3)) or d.prompt.font_px == FONT[0] and area.largest_font(FONT[1], 1) < FONT[0]
    assert halfway <= area.position <= 1
    d.dock_prompt.click()
    assert d.prompt.window() is d and area.target == d.index == 1
    key(d, Qt.Key_Home)
    assert d.index == area.position == 0 and not area.timer.isActive()
    d.mode.setCurrentText("Steady")
    d.check.click()
    with patch.object(take_files, "media_tools", return_value=("unused", "unused")), \
            patch.object(take_files, "space_ok", return_value=True):
        d.start.click()
    d.state(QMediaRecorder.RecordingState)
    assert d.voice is None and d.tick.isActive() and d.tick.interval() == 3200
    d.tick.timeout.emit()
    assert d.index == area.target == 1 and d.tick.isActive() and area.timer.isActive()
    d.pause.click()
    assert not d.tick.isActive() and d.paused
    d.cleanup()
    d.hide()
    # The microphone check: opened by its own button, kept nowhere, and it ends by itself.
    before = snapshot()
    d = window()
    d.mode.setCurrentText("Steady")
    d.check.click()
    assert d.phase == "ready" and "not been checked" in d.status.text() and d.mic_note.isHidden() and d.panel.isHidden()
    d.check_mic.click()
    assert d.phase == "rehearsing" and "Stay quiet" in d.mic_note.text() and not d.mics.isEnabled()
    d.toggle()
    assert not d.paused and d.panel.isVisible() and "Microphone check" in d.prompt.state.text()
    second = np.zeros((48000, 2), "<i2").tobytes()
    for i in range(12):
        sources[-1].push(second)
    assert "Now talk" in d.mic_note.text()
    sources[-1].push(second)
    app.processEvents()
    assert "not been checked" not in d.status.text()
    assert "could hardly hear" in d.mic_note.text() and sources[-1].stopped
    assert d.phase == "ready" and d.voice is None and d.start.isEnabled() and d.check_mic.isEnabled() and d.panel.isHidden()
    d.check_mic.click()
    d.check_mic.click()
    assert "stopped" in d.mic_note.text() and d.phase == "ready" and snapshot() == before
    d.check_mic.click()
    d.source.last_audio -= 5
    d.monitor()
    assert "No microphone data" in d.mic_note.text() and d.check_mic.text() == "Check microphone"
    d.check_mic.click()                                     # the camera fails just as the check ends
    d.mic_checked("late")
    d.fail("Camera unavailable.")
    app.processEvents()
    assert d.phase == "setup" and not d.checking_mic and d.check.isEnabled() and not d.start.isEnabled()
    assert "Camera unavailable." in d.status.text() and sources[-1].stopped
    d.cleanup()
    d.hide()
    empty = Project.create("Empty", str(work))
    d = capture.Capture(parent, empty, {}, Synthetic)
    d.show()
    d.mode.setCurrentText("Voice (local)")
    assert not d.panel.test.isEnabled() and "Add a script" in d.panel.note.text()
    assert d.voice is None and d.current.text() == "Speak freely"
    d.resize(992, 500)                                      # a small screen: the buttons stay, and what was heard can be seen
    d.tell_mic("Too quiet.\n" * 6)
    for _ in range(5): app.processEvents()
    inside = lambda child, area: area.rect().contains(child.mapTo(area, child.rect().bottomLeft()))
    assert d.height() == 500 and inside(d.check_mic, d) and inside(d.status, d) and inside(d.mic_note, d.area.viewport())
    least = d.minimumSizeHint().height()
    d.prompt.toggle_window(); app.processEvents()
    d.prompt.toggle_window(); app.processEvents()
    assert d.area.isAncestorOf(d.prompt) and d.minimumSizeHint().height() == least      # floated and docked again
    assert not d.prompt.screen_area.timer.isActive()
    d.reject()
    recorded_with_a_sound_check(app, capture, take_files, window, Synthetic, work)
    if errors:
        raise errors[0]
    print("voice checks passed")


def recorded_with_a_sound_check(app, capture, take_files, window, Synthetic, work):
    """A whole take with a microphone that has saved settings: said in one line, kept beside the take, and one failing track."""
    import types
    from PySide6.QtMultimedia import QMediaRecorder
    from PySide6.QtTest import QTest
    import studio.rooms
    from studio.project.store import Project
    from studio.rooms import mic_settings, voice_tracks
    mic_settings.save("mic", dict(mic="Headset", mode="raw", level=60, profile={"noise": 1},
                                  blend=dict(mic="Laptop", mic_id="two", profile={}, info={})))
    done, order = [], []

    class Recorder:
        def __init__(self, items): self.items, self.errors = items, {}
        def start(self):
            order.append("start")
            Path(self.items[0][2]).write_bytes(b"raw")
        def stop(self): done.append(self)

    mics = types.ModuleType("studio.rooms.mics")
    mics.Recorder, mics.can_raw, mics.level = Recorder, lambda mic: False, lambda mic: 30
    mics.set_level = lambda mic, value: order.append((mic, value)) or True
    sys.modules["studio.rooms.mics"] = studio.rooms.mics = mics
    take_files.media_tools = lambda *_: ("ffmpeg", "ffprobe")
    take_files.run = lambda *args: Path(args[-1]).write_bytes(b"checked")
    take_files.validate = lambda *args, **kw: dict(seconds=3)
    take_files.take_repair = SimpleNamespace(
        probe=lambda file, tools: ([i / 25 for i in range(75)], 144000, 48000, 1),
        save=lambda source, movie, timing, tools: Path(movie).write_bytes(b"checked") and {"repaired": False})
    capture.measure_take = lambda *args: dict(verdict="Good sound.", grade=0, envelope=[.5])
    made = Synthetic.__init__
    def with_a_real_id(self, d):
        made(self, d)
        first, = self.devices.audioInputs()
        first.id = lambda: b"mic"
        for other in others: d.mics.addItem(other, Mock(id=lambda i=other: i.encode()))
    Synthetic.__init__, others = with_a_real_id, ["two"]
    p = Project.create("Checked", str(work))
    take_files.save_script(p, "Hello.")
    d = window(p)
    said = "Your sound check settings are used, with Laptop as a second microphone. Its level is now 60, as in your sound check."
    assert d.mic_note.text() == said and d.mic_note.isVisible() and order == [("mic", 60)]
    order.append("before Record")
    d.mode.setCurrentText("Manual")
    d.rec.error.return_value = QMediaRecorder.NoError
    d.check.click()
    assert d.phase == "ready" and "has not been checked" in d.status.text()
    d.start.click()
    assert d.phase == "starting" and order == [("mic", 60), "before Record", "start"], (d.phase, d.status.text(), order)
    (d.staged / "capture.mkv").write_bytes(b"original")
    d.state(QMediaRecorder.RecordingState)
    d.progress()
    assert voice_tracks.PROBLEM not in d.status.text()
    d.tracks.recorder.errors[1] = "This microphone was unplugged."
    d.progress()
    assert d.phase == "recording" and voice_tracks.PROBLEM in d.status.text()
    d.stop_recording()
    for _ in range(200):
        if d.saved or d.problem: break
        QTest.qWait(10)
    assert d.saved == "takes/Checked_take_01.mp4" and len(done) == 1, d.problem
    take = Path(p.path(d.saved))
    assert list(voice_tracks.track_files(take)) == ["raw"] and mic_settings.for_take(take)["level"] == 60
    d.hide()
    # The microphone of the newest sound check is selected, and it is said. A second one that is not there is not promised.
    mic_settings.save("three", dict(mic="Desk", mode="default", level=None, profile={}, saved="2999-01-01T00:00:00",
                                    blend=dict(mic="Lamp", mic_id="gone", profile={}, info={})))
    others.append("three")
    d = window(p)
    assert d.mics.currentText() == "three" and d.mic_note.text().startswith("This microphone is selected because")
    assert "Lamp, is not connected" in d.mic_note.text() and "level" not in d.mic_note.text()
    d.mics.setCurrentIndex(1)               # the person's own choice stays. The other one is only mentioned
    assert d.mic_note.text() == "Your last saved sound check chose another microphone: three."
    d.reject()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
