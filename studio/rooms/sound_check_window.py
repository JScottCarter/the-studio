"""The full sound check: read one text on every microphone at once, hear the best one, keep its settings.
SPDX-License-Identifier: GPL-3.0-or-later

The window only shows and asks. mics.py records, sound_check_run.py measures, mic_settings.py keeps the choice; they are
imported where they are used, so that this file loads on a computer where one of them cannot.
A check is recorded and measured in a folder of its own and takes the last one's place only when it has a result: a
check that was stopped or that failed never costs the person the one before.
"""
import json
import math
import os
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QLocale, QLockFile, QSize, Qt, QTimer, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import QCheckBox, QDialog, QProgressBar, QPushButton, QSlider, QStackedWidget, QVBoxLayout, QWidget

from studio.core import paths
from studio.shell import widgets as w

from .version_player import clock

PASSAGE = ("Thanks for listening. Today I want to talk about something simple that most people skip. Six small steps, taken "
           "every single day, beat one big push that burns you out by Friday. Pick the part that matters, put your phone in "
           "another room, and begin before you feel ready. That is the whole secret, and it still surprises people.")
STYLES = [("natural", "Natural", "Just the correction this mic and room need"),
          ("warm", "Warm", "More chest, softer top"),
          ("bright", "Bright", "Crisper and more open"),
          ("professional", "Professional", "Clear, even and controlled, like an audiobook"),
          ("jazz", "Jazz", "Late-night radio: deep, smooth, soft top"),
          ("blues", "Blues", "Forward mids and a little grit")]
STYLE_NAME = {key: title for key, title, _ in STYLES}
QUIET, LEAST, MOST = 3.5, 8.0, 35.0         # seconds: silence first, then reading
OPENING, NO_SOUND = 6.0, 8.0                # seconds: for a slow microphone to join in, and before the check gives up
FLOOR = 60                                  # dB the level bars show
LOUD, SILENT = -3, -66                      # dBFS: about to distort, and as good as nothing
ECHO = {"low": "little echo", "uncertain": "echo unclear", "likely": "some echo", "severe": "a lot of echo"}
PRIVATE = "Only the last check is kept, on this computer. Nothing is sent anywhere."
PAUSE = .6                                  # seconds the buttons below rest after a change: a double click means one press
TRIES, AGAIN = 12, 250                      # how often, and after how many ms, a finished check is put in its place
HELD = ("Your sound check is ready and you can use it. Another program is still using its files, so the Studio puts them in "
        "their place when you close this window.")
HEARD = "session.json"                      # which microphone made which recording: result.json knows only their names


def mode_words(mode):
    return "without Windows' own voice processing" if mode == "raw" else "with the computer's usual sound processing"


def sentence(problem):
    """A reason as a person reads it. The parts give plain sentences; anything else stays out of the window."""
    text = str(problem or "").strip()
    return text if text and text[-1] in ".!?" and "\n" not in text and "Traceback" not in text else ""


def parts_problem(services):
    """Why recordings cannot be measured now, or "". It needs Python and the editing tools, not Blender or FFmpeg."""
    states = {part.name: part.state for part in services.setup.status()}
    if services.setup.tools().get("python") and states.get("engine_site") == "ready": return ""
    if services.setup.busy():
        return "The Studio is still fetching the parts that measure a recording. Close this window and try again when they are here."
    return ('The Studio needs its editing parts to measure a recording. Close this window, press "Get the parts" at the '
            "top of the Studio, and come back.")


def short_names(mics):
    """{id: name}, each name once and without the two signs that separate things in the engine's own list."""
    out = {}
    for mic in mics:
        name = base = re.sub(r"[~|\s]+", " ", mic.name).strip() or "Microphone"
        n = 2
        while name in out.values(): name, n = "%s (%d)" % (base, n), n + 1
        out[mic.id] = name
    return out


class CheckFolder:
    """The last check, and beside it the one being made. `at` is where the last good one is: usually `last`, but `new` when
    another program (a virus scanner on Windows) kept it from its place."""
    move = staticmethod(os.replace)         # one try. Who calls tries again later, so that the window never waits

    def __init__(self, last):
        self.last = self.at = Path(last)
        self.new = self.last.with_name(self.last.name + "_new")
        self.old = self.last.with_name(self.last.name + "_old")
        self.lock = QLockFile(str(self.last.with_name(self.last.name + ".lock")))
        self.lock.setStaleLockTime(0)

    def open(self):
        """False when another Studio window has it. Tidies up after a check that a crash or a power cut ended."""
        self.last.parent.mkdir(parents=True, exist_ok=True)
        if not self.lock.tryLock(0): return False
        self.at = self.new                  # HEARD is written last, so with it the new check is whole
        if (self.new / HEARD).is_file() and self.read(): self.settle()
        else: self.at = self.last
        self.drop()
        return True

    def drop(self):
        """Nothing half made stays, and never the only good check goes."""
        if self.old.is_dir() and not self.last.exists():
            try: self.move(self.old, self.last)
            except OSError: pass
        if self.at != self.new: shutil.rmtree(self.new, ignore_errors=True)
        if self.last.exists(): shutil.rmtree(self.old, ignore_errors=True)

    def begin(self, copy_recordings=False):
        self.drop()
        self.new.mkdir(parents=True, exist_ok=True)
        if copy_recordings:
            for file in self.last.glob("chk_*.wav"): shutil.copyfile(file, self.new / file.name)

    def keep(self):
        """The new check takes the last one's place, or the last one stays whole."""
        if self.last.exists():
            shutil.rmtree(self.old, ignore_errors=True)
            self.move(self.last, self.old)
        try:
            self.move(self.new, self.last)
        except OSError:
            if self.old.exists(): self.move(self.old, self.last)
            raise
        self.at = self.last
        shutil.rmtree(self.old, ignore_errors=True)

    def settle(self):
        """True when no finished check waits for its place any more."""
        if self.at == self.new:
            try: self.keep()
            except OSError: return False
        return True

    def read(self):
        """(result, session) of the last check, or None when there is none that can be read."""
        try:
            result = json.loads((self.at / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            session = json.loads((self.at / HEARD).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            session = {}
        return (result, session) if usable(result, self.at) else None


def usable(result, folder):
    try:
        return (any(c["n"] == result["pick"] for c in result["candidates"]) and bool(result["mic"])
                and all(result["profiles"][key] for key, *_ in STYLES) and isinstance(result["advice"], list)
                and all((Path(folder) / ("after_%s.wav" % key)).is_file() for key, *_ in STYLES)
                and (Path(folder) / "before.wav").is_file())
    except (LookupError, TypeError, AttributeError):
        return False


class Stopping:
    """Ends a recorder. With a driver that hangs that can take 5 seconds, so on Windows it runs beside the window. Elsewhere the
    recorder lives in Qt's event loop and must be stopped from here."""
    latest = None                           # also for a window that is opened again at once: the files have the same names

    def __init__(self, recorder, folder, given_up=False):
        self.recorder, self.folder, self.given_up, self.problem = recorder, folder, given_up, False
        self.thread = threading.Thread(target=self.run, daemon=True)
        Stopping.latest = self
        if paths.current_system() == paths.WINDOWS: self.thread.start()
        else: self.run()

    def run(self):
        try: self.recorder.stop()
        except Exception: self.problem = True
        if self.given_up: shutil.rmtree(self.folder, ignore_errors=True)       # Windows deletes no file that is still open

    def busy(self):
        return self.thread.is_alive()


class Page(QWidget):
    """A column that tells its scroll area how high it is at the width it gets. Qt's own answer is the height at the least
    width, and it left a scroll bar beside a page that fits."""

    def __init__(self, *widgets, spacing):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0); self.lay.setSpacing(spacing)
        for widget in widgets: self.lay.addWidget(widget)
        self.lay.addStretch(1)

    def minimumSizeHint(self):
        return QSize(self.lay.minimumSize().width(), 0)


class SoundPlayer(QWidget):
    """Plays one of several versions of the same reading. Changing the version keeps the place in the sound."""

    def __init__(self):
        super().__init__()
        self.pending = None                 # (place, playing) while a file opens
        self.file = None
        self.audio = QAudioOutput(self)
        self.player = None
        self.play = w.button("Play", on=self.toggle, name="play")
        self.first = w.button("From start", on=self.restart)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setAccessibleName("Place in the recording")
        self.seek.setSingleStep(1000); self.seek.setPageStep(5000)
        self.time = w.label("0:00 / 0:00", wrap=False)
        self.status = w.label("", tone="warn", size="small")
        self.status.hide()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(w.row(self.play, self.first, (self.seek, 1), self.time))
        lay.addWidget(self.status)
        self.seek.actionTriggered.connect(lambda _: self.move_to(self.seek.sliderPosition()))      # keys as well as the mouse
        self.fresh()

    def fresh(self):
        """A new player for each file. One that is told to open a second file while the first still opens reports the
        first one's end as an error, and the place in the sound was lost."""
        old, self.player = self.player, QMediaPlayer(self)
        if old:
            old.stop()
            old.setAudioOutput(None)
            old.setSource(QUrl())           # lets go of the file: Windows cannot move or delete one that is open
            old.deleteLater()
        p = self.player
        if self.audio: p.setAudioOutput(self.audio)

        def mine(what):
            return lambda *a: what(*a) if self.player is p else None
        p.positionChanged.connect(mine(self.position))
        p.durationChanged.connect(mine(lambda ms: self.seek.setRange(0, ms)))
        p.playingChanged.connect(mine(lambda on: self.play.setText("Pause" if on or self.wants_play() else "Play")))
        p.mediaStatusChanged.connect(mine(self.loaded))
        p.errorOccurred.connect(mine(self.broken))

    def wants_play(self):
        return bool(self.pending and self.pending[1])

    def open(self, path, play=None):
        """play: True or False, or None to go on as before."""
        place, playing = self.pending or (self.player.position(), self.player.isPlaying())
        if self.player.mediaStatus() == QMediaPlayer.EndOfMedia: place = 0
        playing = playing if play is None else play
        path = Path(path)
        if path == self.file and not self.pending:
            if playing: self.player.play()
            return
        self.file, self.pending = path, (place, playing)
        self.status.hide()
        self.play.setText("Pause" if playing else "Play")
        self.fresh()
        self.player.setSource(QUrl.fromLocalFile(str(path)))

    def loaded(self, status):
        if status != QMediaPlayer.LoadedMedia or not self.pending: return
        (place, playing), self.pending = self.pending, None
        length = self.player.duration()
        self.seek.setRange(0, length)
        self.move_to(place if place < length - 200 else 0)
        if playing: self.player.play()
        else: self.player.pause()

    def broken(self, *_):
        self.pending = None
        self.play.setText("Play")
        self.status.setText("This sound could not be played. Check your speakers or headphones, then press Play again.")
        self.status.show()
        self.file = None                    # the same version can be tried again

    def position(self, ms):
        if self.pending: return
        if not self.seek.isSliderDown(): self.seek.setValue(ms)
        self.time.setText(clock(ms) + " / " + clock(self.player.duration()))

    def move_to(self, ms):
        if self.pending: self.pending = (ms, self.pending[1]); return
        self.player.setPosition(ms)
        self.position(ms)

    def toggle(self):
        if self.pending:
            self.pending = (self.pending[0], not self.pending[1])
            self.play.setText("Pause" if self.pending[1] else "Play")
        elif self.player.isPlaying(): self.player.pause()
        else:
            if self.player.mediaStatus() == QMediaPlayer.EndOfMedia: self.move_to(0)
            self.player.play()

    def restart(self):
        if self.pending: self.pending = (0, True); return
        self.move_to(0)
        self.player.play()

    def release(self):
        """Stop, and let go of the file."""
        self.pending = self.file = None
        self.fresh()
        self.play.setText("Play")


class LevelBars(QWidget):
    """One live bar for each microphone that records."""

    def __init__(self):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0); self.lay.setSpacing(6)
        self.rows = {}

    def fill(self, names):
        w.clear_layout(self.lay)
        self.rows = {}
        for mic_id, name in names.items():
            bar = QProgressBar()
            bar.setRange(0, FLOOR); bar.setValue(0); bar.setTextVisible(False)
            bar.setAccessibleName("Sound level of " + name)
            said = w.label("", size="small", wrap=False)
            said.setMinimumWidth(84)
            title = w.label(name, size="small")
            self.lay.addWidget(w.row((title, 2), (bar, 3), said))
            self.rows[mic_id] = bar, said

    def show_level(self, mic_id, peak, note=None):
        bar, said = self.rows[mic_id]
        up = 0 if not math.isfinite(peak) else round(max(0, min(FLOOR, peak + FLOOR)))
        bar.setValue(max(up, bar.value() - 4))          # falls slowly enough to be seen
        said.setText(note if note is not None else "Too loud" if peak > LOUD else "")


class SoundCheck(QDialog):
    close_text = "Finish or close the sound check before closing Studio."

    def __init__(self, parent, services, now=time.monotonic):
        super().__init__(parent)
        from . import mic_settings
        self.services, self.now = services, now
        self.stage = "choose"               # choose, quiet, reading, measuring, result, closed
        self.recorder = self.measure = self.ending = None
        self.rest_until = 0                 # the buttons below do nothing before this
        self.level_moved = False
        self.items, self.names, self.ticks = [], {}, {}
        self.result = self.session = None
        self.taste, self.saved_for, self.last_word = "natural", "", ""
        self.setObjectName("page")
        self.setWindowTitle("Studio | Sound check")
        self.setStyleSheet("QCheckBox:focus { text-decoration: underline; }")       # where the keyboard is
        w.fit_dialog(self, 1000, 760)
        self.folder = CheckFolder(mic_settings.last_folder())

        self.title = w.label("Sound check", h=1)
        self.note = w.label("")
        self.note_box = w.banner("plain", self.note)
        self.note_box.hide()
        self.pages = QStackedWidget()
        self.page = {}
        for name, build in (("choose", self.choose_page), ("read", self.read_page), ("measuring", self.measuring_page),
                            ("result", self.result_page)):
            self.page[name] = area = w.scroll_page(build())
            area.widget().layout().setContentsMargins(0, 0, 8, 0)
            area.setFocusPolicy(Qt.NoFocus)
            self.pages.addWidget(area)

        def calm(press):
            return lambda: press() if self.now() >= self.rest_until else None
        self.start = w.button("Start the sound check", "primary", on=calm(self.start_ticked), name="start_check")
        self.open_last = w.button("Open my last sound check", on=calm(self.show_last), name="open_last")
        self.done_reading = w.button("Done reading", "primary", on=calm(self.finish_reading), name="done_reading")
        self.cancel = w.button("Cancel", on=calm(self.cancel_run), name="cancel_check")
        self.use = w.button("Use these settings", "primary", on=calm(self.use_settings), name="use_settings")
        self.again = w.button("Check again", on=calm(self.check_again), name="check_again")
        self.shut = w.button("Close", on=calm(self.reject), name="close_check")
        self.foot = {"choose": (self.start, self.open_last, self.shut), "quiet": (self.done_reading, self.cancel),
                     "reading": (self.done_reading, self.cancel), "measuring": (self.cancel,),
                     "result": (self.use, self.again, self.shut)}
        buttons = (self.start, self.done_reading, self.use, self.again, self.open_last, self.shut)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16); lay.setSpacing(12)
        lay.addWidget(self.title)
        lay.addWidget(self.note_box)
        lay.addWidget(self.pages, 1)
        lay.addWidget(w.row((w.flow(*buttons), 1), self.cancel))      # Cancel is never where another button was
        for b in self.findChildren(type(self.start)): b.setAutoDefault(False)

        self.tick = QTimer(self, interval=80)
        self.tick.timeout.connect(self.listen)
        self.wait = QTimer(self, interval=50, singleShot=True)
        self.wait.timeout.connect(self.files_ready)
        self.retry = QTimer(self, interval=AGAIN, singleShot=True)
        self.retry.timeout.connect(self.put_in_place)
        self.devices = QMediaDevices(self)
        self.devices.audioInputsChanged.connect(self.devices_changed)
        self.blocked = ""                   # why no check can start at all in this window
        self.mine = False
        try:
            self.mine = self.folder.open()
            if not self.mine: self.blocked = "A sound check is already open in another Studio window. Close that one first."
        except OSError:
            self.blocked = "The Studio could not make its folder for the sound check. Check that the disk is not full."
        self.blocked = self.blocked or parts_problem(services)
        self.fill_mics()
        self.go("choose")
        if self.blocked: self.say(self.blocked, "warn")

    # ---------------------------------------------------------------- pages
    def choose_page(self):
        self.mic_box = w.Box("card", spacing=4)
        self.none_ticked = w.label("Tick at least one microphone.", tone="warn")
        return Page(
            w.label("Read one short text aloud. Every microphone you tick records it at the same moment. The Studio then finds "
                    "the best one, says what to improve, and lets you hear yourself in six styles. It takes about two minutes."),
            self.mic_box, self.none_ticked,
            w.label("First close other programs that use the microphone, such as a video call. They can keep it for "
                    "themselves or change its sound."),
            w.card(w.label("The text you will read", h=3), w.label(PASSAGE, tone="dim")),
            w.label(PRIVATE, tone="dim", size="small"), spacing=12)

    def read_page(self):
        self.lead = w.label("")
        self.lead.setFocusPolicy(Qt.TabFocus)           # a screen reader reads it when the stage begins
        self.passage = w.label(PASSAGE)
        self.passage.setStyleSheet("font-size: 28px;")
        self.line = QProgressBar()
        self.line.setRange(0, round(MOST * 10)); self.line.setTextVisible(False)
        self.line.setAccessibleName("Reading time")
        self.line_text = w.label("", size="small")
        self.bars = LevelBars()
        return Page(self.lead, w.card(self.passage), self.line, self.line_text, self.bars, spacing=12)

    def measuring_page(self):
        self.busy = QProgressBar()
        self.busy.setRange(0, 0); self.busy.setTextVisible(False)
        self.busy.setAccessibleName("Measuring")
        self.doing = w.label("")
        self.doing.setFocusPolicy(Qt.TabFocus)
        return Page(self.doing, self.busy, w.label("This can take a minute or two. " + PRIVATE, tone="dim", size="small"),
                             spacing=12)

    def result_page(self):
        self.winner = w.label("", h=2)
        self.how = w.label("", tone="dim")
        self.advice = w.label("")
        self.level_text = w.label("")
        self.set_level = w.button("Set the level", on=self.change_level, name="set_level")
        self.level_box = w.banner("warn", self.level_text, w.flow(self.set_level))
        self.player = SoundPlayer()
        self.hear = w.ChoiceGroup([("before", "Before", "As it was recorded, only made as loud")] + STYLES, columns=4)
        for value, _, sub in [("before", "", "As it was recorded, only made as loud")] + STYLES:
            self.hear.buttons[value].setAccessibleDescription(sub)
        self.hear.changed.connect(self.pick_style)
        self.with_second = QCheckBox("With the second microphone")
        self.with_second.clicked.connect(lambda _: self.sound(None))
        self.second_text = w.label("", tone="dim", size="small")
        self.keeping = w.label("", size="small")
        self.more = w.button("Show details", small=True, on=self.fold, name="details")
        self.details = w.Box("card")
        return Page(
            self.winner, self.how, self.level_box, self.advice,
            w.label("Hear the difference. Change the style while it plays, and it goes on at the same place.", size="small"),
            self.hear, self.player, w.col(self.with_second, self.second_text, spacing=2), self.keeping,
            w.flow(self.more), self.details, spacing=10)

    def go(self, stage):
        self.stage = stage
        self.title.setText({"choose": "Sound check", "quiet": "Stay quiet", "reading": "Now read this aloud",
                            "measuring": "Listening to your recordings", "result": "Your sound check"}[stage])
        self.pages.setCurrentWidget(self.page["read" if stage in ("quiet", "reading") else stage])
        main = None
        for b in (self.start, self.open_last, self.done_reading, self.cancel, self.use, self.again, self.shut):
            b.setVisible(b in self.foot[stage])
        if stage == "choose":
            self.open_last.setVisible(self.mine and self.folder.read() is not None)
            self.ticks_changed()
            main = self.start if self.start.isEnabled() else self.open_last if not self.open_last.isHidden() else self.shut
        elif stage == "quiet":
            self.done_reading.setEnabled(False)
            main = self.lead                # not Cancel: a second Space would stop the check
        elif stage == "measuring": main = self.doing
        elif stage == "result": main = self.again if self.wants_again() else self.use
        if main: main.setFocus()            # a screen reader says where it is, and Space presses it
        self.rest()

    def rest(self):
        """After every change the buttons below wait a moment, or a second press lands on what has come there."""
        self.rest_until = self.now() + PAUSE

    def keyPressEvent(self, event):
        """Enter presses the button that has the keyboard, as Space does. Held down it presses once."""
        if event.key() not in (Qt.Key_Return, Qt.Key_Enter): return super().keyPressEvent(event)
        if isinstance(self.focusWidget(), QPushButton) and not event.isAutoRepeat(): self.focusWidget().click()

    def say(self, text="", kind="plain"):
        self.note.setText(text)
        self.note_box.set_style("banner", kind)
        self.note_box.setVisible(bool(text))

    # ---------------------------------------------------------------- choosing
    def fill_mics(self):
        from . import mics
        try:
            found = mics.list_mics()
        except Exception:                   # whatever the sound system says, the person needs one sentence
            found = []
        self.mics = {m.id: m for m in found}
        self.names = short_names(found)
        w.clear_layout(self.mic_box.lay)
        self.boxes = {}
        self.mic_box.add(w.label("Microphones to compare", h=3))
        for mic in found:
            box = QCheckBox(self.names[mic.id])
            box.setChecked(self.ticks.get(mic.id, not mic.headset))
            box.toggled.connect(lambda on, i=mic.id: self.tick_mic(i, on))
            box.setMinimumHeight(28)
            self.boxes[mic.id] = box
            why = " ".join(filter(None, ("Your computer uses this one now." if mic.default else "",
                                         "A headset sounds like a telephone while it records, so it starts unticked." if mic.headset else "")))
            self.mic_box.add(box)
            if why:
                box.setAccessibleDescription(why)
                under = w.label(why, tone="dim", size="small")
                under.setContentsMargins(28, 0, 0, 4)
                self.mic_box.add(under)
        if not found:
            self.mic_box.add(w.label("No microphone was found. Connect one, and check that your computer lets programs use the "
                                     "microphone. It appears here by itself."),
                             w.flow(w.button("Look again", small=True, on=self.devices_changed, name="look_again")))
        self.ticks_changed()

    def tick_mic(self, mic_id, on):
        self.ticks[mic_id] = on
        self.ticks_changed()

    def ticks_changed(self):
        any_on = any(b.isChecked() for b in self.boxes.values())
        self.none_ticked.setVisible(bool(self.boxes) and not any_on)
        if hasattr(self, "start"): self.start.setEnabled(any_on and not self.blocked)

    def devices_changed(self):
        if self.stage == "choose": self.fill_mics()

    # ---------------------------------------------------------------- recording
    def start_ticked(self):
        self.record([i for i, box in self.boxes.items() if box.isChecked()])

    def check_again(self):
        """The same microphones once more. After an old check was opened, those of that check which are still connected."""
        self.fill_mics()
        self.record(list(dict.fromkeys(i["mic_id"] for i in self.session["items"] if i["mic_id"] in self.mics)))

    def record(self, mic_ids):
        if self.stage not in ("choose", "result") or self.blocked or not self.mine: return      # a second press, or nothing to measure with
        if not self.files_free(): return
        self.back = "result" if self.stage == "result" else "choose"
        if not mic_ids:
            self.back = "choose"
            return self.stopped("The microphone of that check is not connected. Connect it, or tick another one.", "warn")
        from . import mics
        self.items = []
        try:
            self.folder.begin()
            for mic_id in mic_ids:
                level = mics.level(mic_id)
                for mode in (("raw", "default") if mics.can_raw(mic_id) else ("default",)):
                    self.items.append(dict(n=len(self.items) + 1, mic_id=mic_id, mic=self.names[mic_id], mode=mode, level=level))
            self.recorder = mics.Recorder([(i["mic_id"], i["mode"], str(self.folder.new / ("chk_%d.wav" % i["n"]))) for i in self.items])
            self.recorder.start()
        except Exception as exc:
            return self.stopped(sentence(exc) if isinstance(exc, (ValueError, RuntimeError)) else "", "bad",
                                "The recording could not start. Check that no other program is using the microphone, then try again.")
        self.say()
        self.bars.fill({i: self.names[i] for i in mic_ids})
        self.heard = {i: False for i in mic_ids}
        self.opened, self.begun, self.read_from = self.now(), None, None
        self.lead.setText("The Studio listens to your room first. Do not read yet.")
        self.passage.setEnabled(False); self.passage.setProperty("tone", "dim"); w.restyle(self.passage)
        self.line.setValue(0)
        self.line_text.setText("Opening the microphones...")
        self.go("quiet")
        self.tick.start()

    def files_free(self):
        """Lets go of the last check's files. False, with a sentence, while something else still uses them."""
        self.player.release()
        closing = Stopping.latest is not None and Stopping.latest.busy()
        if not closing and self.folder.settle(): return True
        if self.stage == "result": self.sound(False)
        self.say("The microphones are still closing. Wait a few seconds, then try again." if closing else
                 "Another program is still using the files of your sound check. Wait a moment, then try again.", "warn")
        return False

    def lost(self):
        """{mic_id: why} for each microphone that delivers nothing any more in any of its ways."""
        errors, out = self.recorder.errors, {}
        for mic_id in self.heard:
            mine = [k for k, i in enumerate(self.items) if i["mic_id"] == mic_id]
            if all(k in errors for k in mine): out[mic_id] = sentence(errors[mine[0]]) or "It stopped delivering sound."
        return out

    def listen(self):
        """Every 80 ms while the microphones are open: the bars, the countdown and what ends the recording."""
        if self.stage not in ("quiet", "reading"): return
        now, rec = self.now(), self.recorder
        lost = self.lost()
        peaks = rec.peaks()
        for mic_id in self.heard:
            peak = max((p for p, i in zip(peaks, self.items) if i["mic_id"] == mic_id), default=-math.inf)
            self.heard[mic_id] = self.heard[mic_id] or peak > SILENT
            quiet_long = self.stage == "reading" and now - self.read_from > 4 and not self.heard[mic_id]
            self.bars.show_level(mic_id, peak, "Stopped" if mic_id in lost else "No sound" if quiet_long else None)
        if len(lost) == len(self.heard):
            return self.stopped("%s: %s" % (self.names[next(iter(lost))], next(iter(lost.values()))) if len(lost) == 1 else
                                "No microphone is recording any more. Check their cables, then try again.", "bad")
        if lost: self.say(" ".join("%s: %s" % (self.names[i], why) for i, why in lost.items()) + " The others go on.", "warn")
        if self.begun is None:
            started = [t for k, t in enumerate(rec.started) if k not in rec.errors]
            if any(t is None for t in started) and now - self.opened < OPENING: return
            if all(t is None for t in started):
                if now - self.opened > NO_SOUND:
                    self.stopped("No sound arrived from the microphone. Check that it is switched on and that your computer "
                                 "lets programs use it, then try again.", "bad")
                return
            self.begun = max(t for t in started if t is not None)       # the last one to open still gets the whole silence
        if self.stage == "quiet":
            left = QUIET - (now - self.begun)
            if left > 0:
                self.line_text.setText("Quiet for %d more second%s" % (math.ceil(left), "" if left <= 1 else "s"))
                return
            self.read_from = self.begun + QUIET
            self.stage = "reading"
            self.title.setText("Now read this aloud")
            self.lead.setText("Read it the way you talk in a video. A slip does not matter.")
            self.passage.setEnabled(True); self.passage.setProperty("tone", ""); w.restyle(self.passage)
        spent = now - self.read_from
        self.line.setValue(round(min(spent, MOST) * 10))
        self.line_text.setText("%s of %s at most. %s" % (w.clock(int(spent)), w.clock(MOST),
                               'Press "Done reading" when you have read it all.' if spent >= LEAST else ""))
        if spent >= LEAST and not self.done_reading.isEnabled():
            self.done_reading.setEnabled(True)
            self.done_reading.setFocus()
        if spent >= MOST: self.finish_reading()

    def finish_reading(self):
        if self.stage != "reading" or self.now() - self.read_from < LEAST: return
        self.tick.stop()
        recorder, self.recorder = self.recorder, None
        self.ending = Stopping(recorder, self.folder.new)
        if self.ending.busy():
            self.say()
            self.doing.setText("Finishing the recordings...")
            self.go("measuring")
        self.files_ready()

    def files_ready(self):
        """The recordings are complete, or this looks again in a moment. halt() ends the waiting."""
        if self.ending.busy(): return self.wait.start()
        ending, self.ending = self.ending, None
        if ending.problem:
            return self.stopped("The recording could not be finished. Check that the disk is not full, then try again.", "bad")
        whole = [i for k, i in enumerate(self.items) if k not in ending.recorder.errors]
        if not whole:
            return self.stopped("No recording was complete. Check the microphone's cable, then try again.", "bad")
        self.items = whole
        self.session = dict(items=whole, when=datetime.now().isoformat(timespec="seconds"), chosen=False)
        self.start_measuring()

    # ---------------------------------------------------------------- measuring
    def start_measuring(self, pick=None):
        self.say()
        self.doing.setText("Comparing the recordings...")
        self.go("measuring")
        # A level that cannot be read stays None: the engine then says where to change it, and names no number.
        items = [(i["n"], i["mic"], i["mode"], i["level"]) for i in self.session["items"]]
        fixed = all(i["level"] is None for i in self.session["items"])
        try:
            from .sound_check_run import Measure
            self.measure = m = Measure(self.services.setup.tools(), self)
            # A measurement that was stopped may still have a signal under way: only the present one counts.
            m.progress.connect(lambda text: self.doing.setText(text) if self.measure is m else None)
            m.done.connect(lambda result: self.measured(result) if self.measure is m else None)
            m.failed.connect(lambda why: self.stopped(sentence(why), "bad", self.no_measure) if self.measure is m else None)
            m.start(str(self.folder.new), items, pick=pick, fixed_level=fixed)
        except Exception:
            self.stopped("", "bad", self.no_measure)

    no_measure = "The recordings could not be measured. Please try the sound check once more."

    def use_other(self, n):
        """Another recording of the same check: the sounds are made again from it."""
        if self.stage != "result" or self.blocked: return
        if not self.files_free(): return
        self.back = "result"
        try:
            self.folder.begin(copy_recordings=True)
        except OSError:
            return self.stopped("The recordings could not be copied. Check that the disk is not full.", "bad")
        self.session = dict(self.session, chosen=True)
        self.start_measuring(pick=n)

    def measured(self, result):
        self.end_measure()
        if not usable(result, self.folder.new): return self.stopped("", "bad", self.no_measure)
        try: (self.folder.new / HEARD).write_text(json.dumps(self.session), encoding="utf-8")
        except OSError:
            return self.stopped("The sound check could not be saved. Check that the disk is not full, then try again.", "bad")
        self.doing.setText("Saving your sound check...")
        self.fresh, self.tries = result, TRIES
        self.put_in_place()

    def put_in_place(self):
        """On Windows a virus scanner can hold the folder for a moment. In the end the result is shown from where it is."""
        try: self.folder.keep()
        except OSError:
            self.tries -= 1
            if self.tries: return self.retry.start()
            self.folder.at = self.folder.new
        self.show_result(self.fresh, self.session)
        if self.folder.at == self.folder.new: self.say(HELD, "warn")

    def end_measure(self):
        measure, self.measure = self.measure, None
        if measure: measure.deleteLater()

    # ---------------------------------------------------------------- stopping
    def halt(self):
        """Nothing records or measures after this, and nothing half made stays. True when something was running."""
        ran = self.stage in ("quiet", "reading", "measuring")
        for timer in (self.tick, self.wait, self.retry): timer.stop()
        recorder, self.recorder = self.recorder, None
        ending, self.ending = self.ending, None
        if ending: ending.given_up = True
        if recorder: Stopping(recorder, self.folder.new, given_up=True)
        if self.measure:
            try: self.measure.stop()
            except Exception: pass              # it is given up either way
        self.end_measure()
        if self.mine: self.folder.drop()
        return ran

    def stopped(self, why, kind="plain", otherwise=""):
        """A check ended without a result: say why, and go back to where the person was."""
        self.halt()
        found = self.folder.read() if self.back == "result" else None
        if not (found and self.could_show(*found)):
            self.stage = "choose"
            self.fill_mics()
            self.go("choose")
        self.say(why or otherwise, kind)

    def cancel_run(self):
        if self.stage in ("quiet", "reading", "measuring"):
            self.stopped("The sound check was stopped. Nothing from it was kept.")

    def reject(self):
        """Escape stops a running check first and closes the window the second time."""
        if self.stage in ("quiet", "reading", "measuring"): self.cancel_run()
        else: super().reject()

    def closeEvent(self, event):
        self.leave()
        super().closeEvent(event)

    def done(self, code):
        self.leave()
        super().done(code)

    def leave(self):
        if self.stage == "closed": return
        if self.halt(): self.last_word = "The sound check was closed before it finished. Nothing from it was kept."
        elif self.stage == "result" and not self.saved_for:
            self.last_word = ("Only the microphone's level was changed. No other settings were saved." if self.level_moved else
                              "No settings were changed.")
        self.stage = "closed"
        self.player.release()
        if self.mine:
            self.folder.settle()                # nothing here plays the files any more
            self.folder.lock.unlock()

    # ---------------------------------------------------------------- the result
    def show_last(self):
        if self.stage != "choose": return
        found = self.folder.read()
        if not (found and self.could_show(*found)):
            self.go("choose")
            self.say("The last sound check could not be opened. Please make a new one.", "warn")

    def could_show(self, result, session):
        """False for a check that an older Studio wrote, or that was damaged."""
        try: self.show_result(result, session)
        except (LookupError, TypeError, ValueError, AttributeError):
            self.player.release()
            self.result = self.session = None
            return False
        return True

    def show_result(self, result, session):
        items = session.get("items")
        if not items:                           # an old check without its list: find the microphones by their names
            ids = {name: mic_id for mic_id, name in self.names.items()}
            items = [dict(n=c["n"], mic_id=ids.get(c["mic"]), mic=c["mic"], mode=c["mode"], level=c["level"]) for c in result["candidates"]]
        self.result, self.session = result, dict(session, items=items)
        self.item = next((i for i in items if i["n"] == result["pick"]), items[0])
        # The level that would be kept. One that was wrong is not: it would come back every time the microphone is chosen.
        self.level_now = None if self.wants_again() else self.item["level"]
        many = len({i["mic"] for i in items}) > 1
        self.winner.setText(("You chose %s." if session.get("chosen") else "%s sounds best." if many else "This is how %s sounds.") % result["mic"])
        when = QLocale(QLocale.English).toString(datetime.fromisoformat(session["when"]).date(), "d MMMM yyyy") if session.get("when") else ""
        self.how.setText(("Recorded %s." % mode_words(result["mode"])) + (" Checked on %s." % when if when else ""))
        self.show_level_advice()
        advice = self.advice_list()
        self.advice.setText("\n".join("•  " + a for a in advice[:2]))
        self.advice.setVisible(bool(advice))
        kept = self.kept_settings()
        self.taste = kept.get("taste") if kept.get("taste") in STYLE_NAME else "natural"
        blend = result.get("blend")
        self.with_second.setVisible(bool(blend)); self.second_text.setVisible(bool(blend))
        self.with_second.setChecked(bool(blend) and (kept.get("blend") or {}).get("mic") == blend["mic"])
        if blend:
            self.with_second.setText("With the second microphone")
            self.with_second.setAccessibleDescription(blend.get("line") or blend["mic"])
            self.second_text.setText((blend.get("line") or blend["mic"]) + ".")
        self.hear.set(self.taste)
        self.fill_details()
        self.details.hide(); self.more.setText("Show details")
        self.say()
        self.sound(False)
        self.go("result")
        self.page["result"].verticalScrollBar().setValue(0)

    def kept_settings(self):
        """What the person chose for this microphone the last time, or {}."""
        from . import mic_settings
        try: return self.item["mic_id"] and mic_settings.load(self.item["mic_id"]) or {}
        except Exception: return {}             # settings that cannot be read are no reason to hide a result

    def advice_list(self):
        """The engine puts the level first; that has its own box here. What only new hardware can mend comes last."""
        advice = self.result["advice"][1 if self.result.get("again") else 0:]
        return sorted(advice, key=lambda a: "(hardware)" in a)

    def wants_again(self):
        return bool(self.result and self.result.get("again"))

    def show_level_advice(self):
        """A level that was wrong. The Studio changes it only on a press of the button that says so."""
        again, r = self.wants_again(), self.result
        self.level_box.setVisible(again)
        w.set_kind(self.again, "primary" if again else "")
        w.set_kind(self.use, "" if again else "primary")
        if not again: return
        self.level_box.set_style("banner", "warn")
        from . import mics
        if r["level"] == self.item["level"]:    # no level to change here: only the engine knows which way it was wrong
            self.set_level.hide()
            return self.level_text.setText(r["advice"][0])
        wrong, turn = ("too quiet", "up") if r["level"] > self.item["level"] else ("too loud", "down")
        try: now = mics.level(self.item["mic_id"]) if self.item["mic_id"] else None
        except Exception: now = None
        if now is None:
            self.set_level.hide()
            self.level_text.setText("Your microphone was %s. Turn it %s in your computer's sound settings, then check again." % (wrong, turn))
        elif abs(now - r["level"]) <= 3:        # some microphones have only a few steps. Changed a moment ago, or since that check
            self.level_changed()
        else:
            self.set_level.setText("Set the level to %d" % r["level"])
            self.set_level.show()
            self.level_text.setText("Your microphone was %s. Its level should go from %d to %d. Then check again, to hear it at the new level."
                                    % (wrong, now, r["level"]))

    def level_changed(self):
        self.level_now = self.result["level"]
        self.set_level.hide()
        self.level_box.set_style("banner", "ok")
        self.level_text.setText("The microphone's level is now %d. It was %d in this recording. Check again, to hear the difference."
                                % (self.result["level"], self.item["level"]))

    def change_level(self):
        from . import mics
        try: done = mics.set_level(self.item["mic_id"], self.result["level"])
        except Exception: done = False
        if done:
            self.level_moved = True
            self.level_changed()
            self.touched()                      # settings saved before this hold the old level
        else:
            self.set_level.hide()
            self.level_text.setText("The Studio could not change the level. Set it to %d in your computer's sound settings, then check again."
                                    % self.result["level"])
        self.again.setFocus()
        self.rest()

    def fill_details(self):
        r, box = self.result, self.details
        box.clear()
        rest = self.advice_list()[2:]
        if rest: box.add(w.label("Also good to know", h=3), *[w.label("•  " + a, size="small") for a in rest])
        box.add(w.label("What the Natural style corrects", h=3), *[w.label("•  " + s, size="small") for s in r.get("settings") or []])
        box.add(w.label("Every recording, the best first", h=3))
        for c in r["candidates"]:
            facts = ["voice %.0f dB above the room" % c["snr"], "reaches %.0f kHz" % (c["reach"] / 1000), ECHO.get(c["echo"], "")]
            if c.get("clipped", 0) > 20: facts.append("distorts")
            spoken = c["seconds"] >= 4
            text = w.label("%s, %s\n%s" % (c["mic"], mode_words(c["mode"]), "Score %.0f: %s." % (c["score"], ", ".join(filter(None, facts)))
                                           if spoken else "Hardly any speech was heard."), size="small")
            if c["n"] == r["pick"]: side = w.Pill("Used here", "ok")
            else:
                side = w.button("Use this one instead", small=True, on=lambda n=c["n"]: self.use_other(n), name="use_%d" % c["n"])
                side.setAutoDefault(False)
                side.setAccessibleName("Use %s, %s, instead" % (c["mic"], mode_words(c["mode"])))
                side.setEnabled(spoken and not self.blocked)
            box.add(w.row((text, 1), side))
        box.add(w.label(PRIVATE + " The folder: " + w.path_words(self.folder.at), tone="dim", size="small"))

    def fold(self):
        show = self.details.isHidden()
        self.details.setVisible(show)
        self.more.setText("Hide details" if show else "Show details")
        if show: QTimer.singleShot(50, self, self.show_details)

    def show_details(self, tries=5):
        bar, top = self.page["result"].verticalScrollBar(), self.more.parentWidget().y()
        bar.setValue(top)
        if bar.value() < top and tries: QTimer.singleShot(50, self, lambda: self.show_details(tries - 1))      # a slow computer: it has no height yet

    def pick_style(self, style):
        if style != "before": self.taste = style
        self.sound(True)

    def sound(self, play):
        """The version that is chosen now. play: see SoundPlayer.open."""
        style = self.hear.value()
        if style == "before": name = "before.wav"
        else: name = ("blend_%s.wav" if self.blending() else "after_%s.wav") % style
        self.player.open(self.folder.at / name, play)
        self.touched()

    def blending(self):
        return bool(self.result.get("blend")) and self.with_second.isChecked()

    def touched(self):
        """What would be kept now, in words. After a change the button wakes again."""
        self.keeping.setText("Style that will be kept: %s%s." % (STYLE_NAME[self.taste], ", with the second microphone" if self.blending() else ""))
        self.use.setText("Use these settings")
        self.use.setEnabled(True)
        self.again.setEnabled(not self.blocked)

    def use_settings(self):
        from . import mic_settings
        r, item = self.result, self.item
        if not item["mic_id"]:
            return self.say("%s is not connected, so its settings cannot be kept. Connect it and open this check again." % r["mic"], "warn")
        second = None
        if self.blending():
            b = r["blend"]
            other = next((i for i in self.session["items"] if i["mic"] == b["mic"] and i["mic_id"]), None)
            if not other:
                return self.say("%s is not connected. Connect it, or untick the second microphone." % b["mic"], "warn")
            second = dict(mic=b["mic"], mic_id=other["mic_id"], mode=b.get("mode") or "default", profile=b["profiles"][self.taste], info=b.get("info"))
        try:
            mic_settings.save(item["mic_id"], dict(
                mic=r["mic"], mic_id=item["mic_id"], mode=r["mode"], level=self.level_now, taste=self.taste,
                saved=datetime.now().isoformat(timespec="seconds"), profile=r["profiles"][self.taste],
                measured=(r.get("measured") or {}).get("before"), advice=r["advice"], blend=second))
        except (OSError, ValueError, TypeError):
            return self.say("The settings could not be saved. Check that the disk is not full, then try again.", "bad")
        self.saved_for = ("Every new take with %s is now recorded this way and gets the %s sound. The recording window selects this microphone for you."
                          % (r["mic"], STYLE_NAME[self.taste]))
        self.use.setText("Saved")
        self.use.setEnabled(False)
        self.say(self.saved_for, "ok")
        self.shut.setFocus()
        self.rest()
