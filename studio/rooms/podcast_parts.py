"""The recordings a podcast is made of: hear them, choose them, order them. SPDX-License-Identifier: GPL-3.0-or-later

Every recording gets a sound mark. It is measured beside the window with ffmpeg and kept until the Studio closes. Without
ffmpeg there is no mark, and everything else works.
"""
import json
import os
import subprocess
import threading
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, QUrl, Qt, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QSizePolicy, QSlider, QWidget

from studio.shell import widgets as w

from . import podcast_plan as plan

MARKS = {"good": ("Good sound", "ok"), "quiet": ("Quiet", "warn"), "loud": ("Too loud in places", "warn"), "silent": ("Silent", "bad")}
ABOUT = {"good": "Your voice has a good level.",
         "quiet": "Your voice is quiet. It can be lifted, but sitting closer to the microphone sounds cleaner.",
         "loud": "The sound distorts in places. Sit back a little, or turn the microphone down.",
         "silent": "The microphone picked up nothing here."}


# ---------------------------------------------------------------- one sound at a time
class Sound(QObject):
    """The page's one player, so two sounds never play over each other. `key` says which button it plays for."""
    changed, moved, failed = Signal(), Signal(float), Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.player, self.path, self.key, self.wanted = None, "", None, None

    def _make(self):
        self.player = p = QMediaPlayer(self)
        self.out = QAudioOutput(self); p.setAudioOutput(self.out)
        p.positionChanged.connect(lambda ms: self.moved.emit(ms / 1000) if self.wanted is None else None)
        p.playingChanged.connect(lambda _: self.changed.emit())
        p.durationChanged.connect(lambda _: self.changed.emit())
        p.mediaStatusChanged.connect(self._status)
        p.errorOccurred.connect(self._error)

    def _status(self, status):
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) and self.wanted is not None:
            (at, play), self.wanted = self.wanted, None
            self.player.setPosition(round(at * 1000))
            if play: self.player.play()
            self.moved.emit(at); self.changed.emit()

    def _error(self, _, message):
        self.stop()
        self.failed.emit("This sound could not be played. " + message)

    def load(self, path, at=0.0, key=None, play=False):
        """Open a file at a moment. The one that is open already is not read again."""
        if self.player is None: self._make()
        self.key = key
        if path == self.path and self.player.mediaStatus() in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia, QMediaPlayer.EndOfMedia,
                                                               QMediaPlayer.BufferingMedia):
            self.seek(at)
            if play: self.player.play()
        else:
            self.path = path                             # first: stopping says "0:00", which is not the place in the file that was open
            self.player.stop()
            self.wanted = max(0.0, at), play             # last: stopping says "loaded" too, and means the old file
            self.player.setSource(QUrl.fromLocalFile(path))
        self.changed.emit()

    def play(self, path, at=0.0, key=None): self.load(path, at, key, True)

    def on(self, key=None):
        """Playing, or about to; with a key: for that button."""
        playing = self.player is not None and (self.player.isPlaying() or bool(self.wanted and self.wanted[1]))
        return playing and (key is None or key == self.key)

    def seek(self, seconds):
        if self.player is None: return
        if self.wanted is not None: self.wanted = (max(0.0, seconds), self.wanted[1]); return
        self.player.setPosition(round(max(0.0, seconds) * 1000))

    def pause(self):
        if self.wanted: self.wanted = (self.wanted[0], False)
        if self.player is not None: self.player.pause()
        self.changed.emit()

    def stop(self):
        """Lets go of the file too: on Windows an open file cannot be moved or deleted."""
        was, self.key, self.path, self.wanted = self.player, None, "", None
        if was is not None and not was.source().isEmpty(): was.stop(); was.setSource(QUrl())
        self.changed.emit()

    def position(self):
        if self.wanted is not None: return self.wanted[0]
        return self.player.position() / 1000 if self.player is not None else 0.0

    def seconds(self): return self.player.duration() / 1000 if self.player is not None else 0.0


class PlayerBar(w.Box):
    """Listen to one file: play and pause, a slider, the time, and a step back."""

    def __init__(self, sound):
        super().__init__("card")
        self.sound, self.path = sound, ""
        self.button = w.button("Listen", "primary", on=self.toggle, name="listen")
        self.back = w.button("Back 5 s", on=lambda: self.go(max(0.0, self.at() - 5)), name="back_5")
        self.slider = QSlider(Qt.Horizontal); self.slider.setRange(0, 0); self.slider.setAccessibleName("Place in the podcast")
        self.slider.sliderMoved.connect(lambda ms: self.go(ms / 1000))
        self.slider.actionTriggered.connect(lambda _: QTimer.singleShot(0, self, lambda: self.go(self.slider.value() / 1000)) if not self.slider.isSliderDown() else None)
        self.time = w.label("", wrap=False)
        self.said = w.label("", tone="bad", size="small"); self.said.hide()
        self.add(w.row(self.button, self.back, (self.slider, 1), self.time, spacing=12), self.said)
        self.place, self.length = 0.0, 0.0
        sound.moved.connect(self._moved); sound.changed.connect(self._show); sound.failed.connect(self._failed)

    def show_file(self, path, seconds):
        self.path, self.place, self.length = path, 0.0, seconds
        self.said.hide()
        self._show()

    def mine(self): return bool(self.path) and self.sound.path == self.path
    def at(self): return self.sound.position() if self.mine() else self.place

    def toggle(self):
        self.said.hide()
        if self.mine() and self.sound.on(): self.sound.pause(); return
        at = self.at()
        self.sound.play(self.path, 0.0 if at >= self.length - 0.3 else at, "podcast")

    def go(self, seconds):
        """Move to a moment without starting or stopping."""
        self.place = min(seconds, self.length)
        if self.mine(): self.sound.seek(self.place)
        self._show()

    def play_at(self, seconds, key="podcast"):
        self.said.hide(); self.place = seconds
        self.sound.play(self.path, seconds, key)

    def _moved(self, at):
        if self.mine(): self.place = at; self._show()

    def _failed(self, text):
        if self.isVisible(): self.said.setText(text); self.said.show()

    def _show(self):
        self.button.setText("Pause" if self.mine() and self.sound.on() else "Listen")
        self.slider.setRange(0, round(self.length * 1000))
        if not self.slider.isSliderDown(): self.slider.setValue(round(self.place * 1000))
        self.time.setText("%s / %s" % (plan.clock(self.place), plan.clock(self.length)))


# ---------------------------------------------------------------- the sound marks
def judge(peak, clipped, power):
    """peak: 0 to 1. clipped: samples at the very top. power: the mean square of each 50 ms."""
    speech = power[power > 10 ** (-45 / 10)]
    if peak < 10 ** (-50 / 20) or len(speech) < 0.02 * max(1, len(power)): return "silent"
    if clipped >= 100: return "loud"
    return "quiet" if 10 * np.log10(speech.mean()) < -38 else "good"


def measure(path, tools, started=lambda process: None):
    """(seconds, mark) of any sound or video file. None when it cannot be read."""
    ff, probe = tools
    quiet = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0), "stdin": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    try:
        found = json.loads(subprocess.run([probe, "-v", "error", "-show_entries", "stream=codec_type,channels,sample_rate:format=duration", "-of", "json", path],
                                          stdout=subprocess.PIPE, timeout=60, **quiet).stdout)
        seconds = float((found.get("format") or {}).get("duration") or 0)
        track = next((s for s in found.get("streams") or [] if s.get("codec_type") == "audio"), None)
        if track is None: return (seconds, "silent") if seconds else None
        across, rate = int(track["channels"]), int(track["sample_rate"])
        window = max(1, rate // 20)
        process = subprocess.Popen([ff, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-f", "s16le", "-c:a", "pcm_s16le", "-"],
                                   stdout=subprocess.PIPE, **quiet)
    except (OSError, ValueError, KeyError, AttributeError, subprocess.SubprocessError):
        return None
    started(process)
    peak, clipped, power, frames = 0.0, 0, [], 0
    with process:
        while block := process.stdout.read(window * across * 2 * 200):                   # ten seconds at a time
            x = np.frombuffer(block[:len(block) // (2 * across) * 2 * across], dtype="<i2").reshape(-1, across).astype(np.float32) / 32768
            frames += len(x)
            clipped += int((np.abs(x) >= 0.999).any(axis=1).sum())
            one = x.mean(axis=1)
            if len(one): peak = max(peak, float(np.abs(one).max()))
            whole = len(one) // window
            power.append((one[:whole * window].reshape(whole, window) ** 2).mean(axis=1))
    if process.returncode or not frames: return None
    return seconds or frames / rate, judge(peak, clipped, np.concatenate(power))


class Marks(QObject):
    """Measures files one after the other on a thread of its own. `found` carries (path, (seconds, mark))."""
    found = Signal(str, object)
    known = {}                               # for as long as the Studio is open: {(path, changed, size): (seconds, mark) or (None, None)}

    def __init__(self, parent):
        super().__init__(parent)
        self.thread_, self.process, self.doing, self.stopped = None, None, set(), threading.Event()

    @staticmethod
    def key(path):
        s = os.stat(path)
        return path, s.st_mtime_ns, s.st_size

    def get(self, path):
        try: return self.known.get(self.key(path))
        except OSError: return None

    def start(self, paths, tools):
        todo = [p for p in paths if self.get(p) is None]
        if not self.stopped.is_set() and self.thread_ is not None and self.thread_.is_alive() and self.doing.issuperset(todo): return
        self.stop()
        if not todo: return
        self.doing = set(todo)
        stopped = self.stopped = threading.Event()

        def started(process):
            self.process = process
            if stopped.is_set(): process.kill()

        def work():
            for path in todo:
                try: key = self.key(path)
                except OSError: continue
                got = measure(path, tools, started)
                if stopped.is_set(): return
                self.known[key] = got = got or (None, None)        # one that cannot be read is not tried again each time
                try: self.found.emit(path, got)
                except RuntimeError: return                        # the window is gone
        self.thread_ = threading.Thread(target=work, daemon=True, name="sound marks")
        self.thread_.start()

    def stop(self):
        self.stopped.set()
        if self.process is not None and self.process.poll() is None: self.process.kill()
        self.process = None


# ---------------------------------------------------------------- the list
class Name(QLabel):
    """A file name that ticks its box, as the words beside a box do everywhere else."""

    def __init__(self, take, tick):
        super().__init__(w.path_words(os.path.basename(take)))
        self.tick = tick
        self.setWordWrap(True); self.setTextFormat(Qt.PlainText); self.setToolTip(w.plain_tip(os.path.basename(take)))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

    def mouseReleaseEvent(self, event):
        if self.rect().contains(event.position().toPoint()): self.tick.click()


class Row(QWidget):
    def __init__(self, card, take, path, starts):
        super().__init__()
        self.card, self.take, self.path, self.starts = card, take, path, starts
        self.seconds, self.mark, self.start, self.end, self.added = None, None, None, None, False
        name = os.path.basename(take)
        self.tick = QCheckBox(); self.tick.setObjectName("tick"); self.tick.setAccessibleName("Use " + name)
        self.tick.clicked.connect(lambda _=False: card.ticked(self))
        self.info = w.label("", tone="dim", size="small")
        self.pill = w.Pill(); self.pill.hide()
        self.play = w.button("Listen", small=True, on=lambda: card.toggle(self), name="play")
        self.first = w.button("Start here", small=True, on=lambda: card.cut(self, "start"), name="start_here")
        self.last = w.button("End here", small=True, on=lambda: card.cut(self, "end"), name="end_here")
        self.up = w.button("↑", small=True, on=lambda: card.move_row(self, -1), name="earlier")
        self.down = w.button("↓", small=True, on=lambda: card.move_row(self, 1), name="later")
        self.whole = w.button("Bring the cuts back", small=True, on=lambda: card.uncut(self), name="bring_back")
        self.up.setToolTip("Play earlier"); self.down.setToolTip("Play later")
        self.first.setToolTip("Cut off a false start: the podcast uses this recording from the moment you hear now")
        self.last.setToolTip("Leave out what comes after the moment you hear now")
        for b, words in ((self.play, "Listen to "), (self.up, "Play earlier: "), (self.down, "Play later: ")): b.setAccessibleName(words + name)
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 4, 0, 4); lay.setSpacing(12)
        lay.addWidget(self.tick, 0, Qt.AlignTop)
        self.edges = w.flow(self.first, self.last, self.whole)
        lay.addWidget(w.col(Name(take, self.tick), w.row(self.pill, (self.info, 1), spacing=12), self.edges, spacing=4), 1)
        lay.addWidget(w.row(self.play, self.up, self.down, spacing=4), 0, Qt.AlignTop)
        self.when = ""
        try: self.when = time.strftime("%a %d %b, %H:%M", time.localtime(os.path.getmtime(path)))
        except OSError: pass

    def show_state(self):
        playing = self.card.sound.on(self.take)
        long = plan.clock(self.seconds) if self.seconds else ""
        cuts = len(self.card.cuts.get(self.take) or [])
        if playing: words = [plan.clock(self.card.sound.position()) + (" of " + long if long else "")]
        else:
            words = ["from %s" % plan.clock(self.start)] if self.start is not None else []
            if self.end is not None: words.append("to %s" % plan.clock(self.end))
            words = [" ".join(words) + (" of " if words and long else "") + long if words or long else "", self.when,
                     "Very short" if self.seconds and self.seconds < plan.SHORT else "",
                     "%d slip%s left out" % (cuts, "" if cuts == 1 else "s") if cuts else ""]
        self.info.setText("   ".join(x for x in words if x))
        self.play.setText("Stop" if playing else "Listen")
        self.first.setText("Start here" if playing else "From the top"); self.first.setVisible(playing or self.start is not None)
        self.last.setText("End here" if playing else "To the end"); self.last.setVisible(playing or self.end is not None)
        self.whole.setVisible(bool(cuts))
        self.edges.setVisible(playing or self.start is not None or self.end is not None or bool(cuts))
        self.pill.setVisible(self.mark is not None)
        if self.mark and self.pill.word != MARKS[self.mark][0]:
            self.pill.set(*MARKS[self.mark]); self.pill.setToolTip(ABOUT[self.mark])


class PartsCard(w.Box):
    changed = Signal()                       # a choice was made: the room keeps it

    def __init__(self, sound, add):
        super().__init__("card")
        self.sound, self.rows, self.cuts = sound, [], {}
        self.touched = self.ordered = False
        self.add_button = w.button("Add recordings from somewhere else", on=add, name="add_recordings")
        self.said = w.label("", tone="warn", size="small"); self.said.hide()
        self.none = w.label("There is no recording in this video yet. Record one, or add a video or a sound file.", tone="dim", size="small")
        self.list = w.col(spacing=0)
        self.add(w.label("Parts", h=3),
                 w.label("Tick one recording for each part, in the order they should play. Listen first. While one plays, “Start here” "
                         "cuts off a false start.", tone="dim", size="small"),
                 self.said, self.none, self.list,
                 w.flow(self.add_button), w.label("Files you add are copied. Yours stay where they are.", tone="dim", size="tiny"))
        self.marks = Marks(self); self.marks.found.connect(self._found)
        sound.changed.connect(self.show_rows); sound.moved.connect(lambda _: self.show_rows())

    def say(self, text):
        self.said.setText(text); self.said.setVisible(bool(text))

    # ---- filling and reading
    def fill(self, project, choices):
        """The recordings that are there now, with what was chosen for them before. Returns the chosen ones that are gone."""
        self.touched, self.ordered, self.cuts = choices["touched"], choices["ordered"], choices["cuts"]
        had = {p["take"]: (i, p) for i, p in enumerate(choices["parts"])}
        old = {r.take: r for r in self.rows}
        rows = []
        for take, seconds, starts in plan.recordings(project):
            r = old.get(take) or Row(self, take, project.path(take), starts)
            r.starts = starts
            r.seconds = r.seconds or seconds
            self._know(r)
            if take in had:
                p = had[take][1]
                r.start, r.end = p["start"], p["end"]
                r.tick.setChecked(p["on"])
            rows.append(r)
        if self.ordered: rows.sort(key=lambda r: had[r.take][0] if r.take in had else len(had))
        there = {r.take for r in rows}
        for r in self.rows:
            if r.take not in there: r.hide(); r.setParent(None); r.deleteLater()
        self.rows = rows
        self._lay_out()
        self.pick()
        return [p["take"] for p in choices["parts"] if p["on"] and p["take"] not in there]

    def empty(self):
        self.marks.stop()
        for r in self.rows: r.hide(); r.setParent(None); r.deleteLater()
        self.rows = []
        self.say("")

    def measure(self, tools):
        self.marks.start([r.path for r in self.rows], tools)

    def values(self):
        return [{"take": r.take, "on": r.tick.isChecked(), "start": r.start, "end": r.end} for r in self.rows]

    def starts(self): return {r.take: r.starts for r in self.rows}
    def count(self): return sum(r.tick.isChecked() for r in self.rows)

    def _lay_out(self):
        for r in self.rows: self.list.layout().removeWidget(r)
        for r in self.rows: self.list.layout().addWidget(r); r.show()
        self.none.setVisible(not self.rows); self.list.setVisible(bool(self.rows))
        for i, r in enumerate(self.rows): r.up.setEnabled(i > 0); r.down.setEnabled(i < len(self.rows) - 1)
        self.show_rows()

    def show_rows(self):
        for r in self.rows: r.show_state()

    # ---- the marks and the first ticks
    def _know(self, r):
        got = self.marks.get(r.path)
        if got: r.seconds, r.mark = got[0] or r.seconds, got[1]

    def _found(self, path, got):
        r = next((r for r in self.rows if r.path == path), None)
        if r is None: return
        r.seconds, r.mark = got[0] or r.seconds, got[1]
        if r.mark == "silent" and r.added and r.tick.isChecked():
            r.added = False
            r.tick.setChecked(False)
            self.say("“%s” has no sound, so it is not used." % os.path.basename(r.take))
        self.pick()
        r.show_state()
        self.changed.emit()

    def pick(self):
        """Tick the newest good recording of each script, until the person ticks for themselves."""
        if self.touched: return
        best = plan.first_picks([(r.take, r.seconds, r.mark) for r in self.rows])
        for r in self.rows: r.tick.setChecked(r.take in best)

    def use(self, takes):
        """Recordings the person just added: used, unless they turn out to be silent."""
        for r in self.rows:
            if r.take in takes: r.added = True; r.tick.setChecked(r.mark != "silent"); self.touched = True
        self.changed.emit()

    # ---- buttons
    def ticked(self, r):
        self.touched, r.added = True, False
        self.changed.emit()

    def toggle(self, r):
        if self.sound.on(r.take): self.sound.stop()
        else: self.sound.play(r.path, r.start or 0.0, r.take)

    def cut(self, r, side):
        """While it plays: here. While it does not: the button takes that back."""
        if not self.sound.on(r.take): setattr(r, side, None)
        elif side == "start":
            at = self.sound.position() - 0.25
            r.start = round(at, 2) if at >= 0.5 else None
            if r.end is not None and r.start is not None and r.end <= r.start: r.end = None
        else:
            at = self.sound.position() + 0.25
            if at <= (r.start or 0.0) + 0.5: return
            r.end = None if r.seconds and at >= r.seconds else round(at, 2)
        r.show_state()
        self.changed.emit()

    def uncut(self, r):
        self.cuts.pop(r.take, None)
        r.show_state()
        self.changed.emit()

    def move_row(self, r, by):
        i = self.rows.index(r); j = i + by
        if not 0 <= j < len(self.rows): return
        self.rows.insert(j, self.rows.pop(i))
        self.ordered = True
        self._lay_out()
        self.changed.emit()
