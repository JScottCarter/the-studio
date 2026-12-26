"""The card shown after a take: watch it, see in plain words whether its sound is usable, then keep it or record again.

Waveform draws the sound, TakePlayer plays one file, TakeCard adds the decisions. They only ask by signals; the screen
that shows them does the work. SPDX-License-Identifier: GPL-3.0-or-later
"""
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QCheckBox, QSizePolicy, QToolTip, QVBoxLayout, QWidget
import shiboken6

from studio.shell import theme, widgets as w
from .take_sound import Stop, measure_take

STEP = 5                                    # seconds, for the arrow keys
TONES = "ok", "warn", "bad"                 # by grade
_measuring = set()                          # a thread must outlive the card that asked for it


def _colours(widget):
    """The theme in use, known by the text colour the style sheet gave this widget."""
    text = widget.palette().color(QPalette.WindowText)
    return next((t for t in theme.THEMES.values() if QColor(t["text"]) == text), theme.DARK)


def _list(value):
    return [] if value is None else [value] if isinstance(value, (int, float)) else list(value)


class Waveform(QWidget):
    """The take as a row of bars. What has been played is bright."""
    seek = Signal(float)                    # 0..1: click, drag or arrow key
    picked = Signal()                       # the mouse button came up again

    def __init__(self, parent=None):
        super().__init__(parent)
        self.envelope, self.progress, self.seconds, self.ticks = [], 0.0, 0.0, []
        self.setFixedHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Sound of the take")
        self._describe()

    def sizeHint(self): return QSize(480, 64)
    def minimumSizeHint(self): return QSize(120, 64)

    def set_envelope(self, values):
        self.envelope = list(values or ()); self.update()

    def set_progress(self, fraction, seconds=None):
        self.progress = max(0.0, min(1.0, fraction))
        if seconds is not None: self.seconds = seconds
        self._describe(); self.update()

    def set_ticks(self, ticks):
        """ticks: (fraction, tooltip) or (fraction, tooltip, "marker" or "text")"""
        self.ticks = [(t[0], t[1], t[2] if len(t) > 2 else "marker") for t in ticks if 0 <= t[0] <= 1]
        self._describe(); self.update()

    def _describe(self):
        words = "At %s of %s. " % (w.clock(self.progress * self.seconds), w.clock(self.seconds)) if self.seconds else ""
        if self.ticks: words += "Marked places: %s. " % ", ".join(t[1] for t in self.ticks)
        words += "Click to play from a place. The Left and Right keys move %d seconds." % STEP
        if words != self.accessibleDescription(): self.setAccessibleDescription(words)

    def _ask(self, fraction):
        self.seek.emit(max(0.0, min(1.0, fraction)))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton: self._ask(event.position().x() / max(1, self.width()))

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton: self._ask(event.position().x() / max(1, self.width()))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton: self.picked.emit()

    def keyPressEvent(self, event):
        way = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if way is None or event.modifiers() & ~Qt.KeypadModifier: super().keyPressEvent(event)
        elif self.seconds: self._ask(self.progress + way * STEP / self.seconds)

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            near = min(self.ticks, key=lambda t: abs(t[0] * self.width() - event.pos().x()), default=None)
            hit = near and abs(near[0] * self.width() - event.pos().x()) <= 7
            QToolTip.showText(event.globalPos(), near[1] if hit else "Click to play from here", self)
            return True
        return super().event(event)

    def paintEvent(self, event):
        ink = {k: QColor(v) for k, v in _colours(self).items() if isinstance(v, str)}
        ahead = QColor(ink["dim"]); ahead.setAlpha(120)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        wide, high = self.width(), self.height()
        p.setPen(QPen(ink["accent"] if self.hasFocus() else ink["line"], 1)); p.setBrush(ink["bg"])
        p.drawRoundedRect(QRectF(.5, .5, wide - 1, high - 1), 8, 8)
        p.setRenderHint(QPainter.Antialiasing, False)
        env, n = self.envelope, len(self.envelope)
        top = max(max(env, default=0), .05)                         # a quiet take still fills the height
        columns = max(1, wide // 3)
        for x in range(columns):
            a = x * n // columns
            loud = max(env[a:max(a + 1, (x + 1) * n // columns)], default=0)
            bar = max(2, round(loud / top * (high - 20)))
            p.fillRect(x * 3, (high - bar) // 2, 2, bar, ink["text"] if (x + .5) / columns <= self.progress else ahead)
        for place, _, kind in self.ticks:
            x = min(wide - 3, max(0, round(place * wide) - 1))
            p.fillRect(x, 1 if kind == "marker" else high - 9, 3, 8, ink["warn" if kind == "marker" else "ok"])
        p.fillRect(min(wide - 2, max(0, round(self.progress * wide) - 1)), 1, 2, high - 2, ink["accent"])


class Picture(QVideoWidget):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.setMinimumSize(240, 135)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to play or pause")
        self.setAccessibleName("Picture of the take")

    def sizeHint(self): return QSize(640, 360)                      # its own is the size of the video

    def mousePressEvent(self, event): event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()): self.clicked.emit()


class TakePlayer(QWidget):
    """Plays one take. A window that wants the Play button among its own buttons may move `play` there.
    `player` is another QMediaPlayer after a stop() during opening, so ask for it each time.
    tools: (ffmpeg, ffprobe), to measure a take that comes without its sound facts. audio: an output, or None for no sound."""
    measured = Signal(str, object)          # path and the facts, when it had to measure the take itself

    def __init__(self, parent=None, tools=None, audio=True):
        super().__init__(parent)
        self.tools, self.path, self.info = tools, "", {}
        self.opening = self.ready = self.want_play = False
        self.failed, self.turn, self.stopper, self.work = False, 0, None, None
        self.audio = QAudioOutput(self) if audio is True else audio
        self.screen = Picture()
        self.screen.clicked.connect(self.toggle)
        self.wave = Waveform()
        self.wave.seek.connect(self.seek)
        self.wave.picked.connect(self._picked)
        self.verdict = w.label("", size="small")
        self.time = w.label("", tone="dim", size="small", wrap=False)
        self.play = w.button("Play", on=self.toggle, name="take_play")
        self.play.setAutoDefault(False)
        self.play.setMinimumWidth(96)                               # its neighbours stay put when it says Pause
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        lay.addWidget(self.screen, 1); lay.addWidget(self.wave)
        lay.addWidget(w.row((self.verdict, 1), self.time, spacing=16)); lay.addWidget(self.play)
        self.player = None
        self._new_player()
        QCoreApplication.instance().aboutToQuit.connect(self.stop)

    # ---- what a window calls

    def load(self, path, info=None):
        """Open a take, paused on its first picture. info: what measure_take gave, and maybe markers and text_starts in seconds."""
        self.stop()
        self.path, self.info = str(path), dict(info or {})
        self._show_info()
        if not self._open(False) or self.info.get("envelope") or not self.tools: return
        self._say("Checking the sound…", "dim")
        turn, stop, tools, file = self.turn, Stop(), self.tools, self.path
        self.stopper, self.work = stop, w.Work(lambda: (turn, measure_take(file, tools, stop=stop)))
        work = self.work
        _measuring.add(work)
        work.done.connect(self._answer)
        work.finished.connect(lambda: _measuring.discard(work))
        work.start()

    def from_start(self):
        if self.ready: self._go(0)
        self._start()

    def stop(self):
        """Stop, and let go of the file, so it can be renamed or deleted. Pressing Play opens it again."""
        self.turn += 1                                              # an answer still on its way is for nobody
        half_open, self.opening = self.opening, False
        self.ready = self.want_play = False
        if self.stopper:
            self.stopper()
            self.work.wait(2000)
            self.stopper = self.work = None
        if half_open: self._new_player()                            # Qt keeps a file it is still opening until later
        else:
            self.player.stop()
            self.player.setSource(QUrl())
        self._moved(0)

    def toggle(self):
        if self.player.isPlaying(): self.player.pause()
        elif self.want_play and not self.ready and not self.failed: self.want_play = False           # pressed twice while it opens
        else: self._start()

    def seek(self, fraction):
        if not self.ready: return
        if self.player.playbackState() == QMediaPlayer.StoppedState: self.player.pause()          # after the end: show the picture there
        self._go(min(round(fraction * self.player.duration()), max(0, self.player.duration() - 100)))

    # ---- inside

    def _new_player(self):
        if self.player: shiboken6.delete(self.player)
        self.player = p = QMediaPlayer(self)
        if self.audio: p.setAudioOutput(self.audio)
        p.setVideoOutput(self.screen)
        p.positionChanged.connect(self._moved)
        p.durationChanged.connect(lambda _: self._moved(p.position()))
        p.playingChanged.connect(lambda on: self.play.setText("Pause" if on else "Play"))
        p.mediaStatusChanged.connect(self._status)
        p.errorOccurred.connect(self._error)

    def _open(self, play):
        self.failed, self.want_play = False, play
        if not self.path: return False
        if not Path(self.path).is_file():
            self.failed = True
            self._say("The file is gone: " + w.path_words(self.path), "bad")
            return False
        self.opening = True
        self.player.setSource(QUrl.fromLocalFile(str(Path(self.path).absolute())))
        return True

    def _start(self):
        p = self.player
        if self.ready:
            if p.mediaStatus() == QMediaPlayer.EndOfMedia: self._go(0)
            p.play()
        elif self.failed or p.source().isEmpty():
            was = self.failed
            if self._open(True) and was: self._show_info()
        else: self.want_play = True

    def _picked(self):
        if self.ready and not self.player.isPlaying(): self.player.play()

    def _go(self, ms):
        self.player.setPosition(ms); self._moved(ms)

    def _status(self, status):
        # Qt says "loaded" again when a take is stopped. Only the first time after opening counts.
        if status != QMediaPlayer.LoadedMedia or not self.opening: return
        self.opening, self.ready = False, True
        self._show_ticks()
        if self.want_play: self.player.play()
        else: self.player.pause()                                   # shows the first picture

    def _error(self, _, message):
        self.failed, self.opening, self.ready = True, False, False
        self._say("Could not play it here: " + (message or "the file cannot be read."), "bad")

    def _seconds(self):
        return self.player.duration() / 1000 or self.info.get("seconds") or 0

    def _moved(self, ms):
        seconds = self._seconds()
        self.wave.set_progress(ms / 1000 / seconds if seconds else 0, seconds)
        self.time.setText("%s / %s" % (w.clock(ms / 1000), w.clock(seconds)) if seconds else "")

    def _say(self, text, tone):
        self.verdict.setText(text)
        self.verdict.setProperty("tone", tone); w.restyle(self.verdict)

    def _show_info(self):
        info = self.info
        self.wave.set_envelope(info.get("envelope"))
        self._show_ticks()
        if info.get("verdict"): self._say(info["verdict"], TONES[info.get("grade", 1)])
        else: self._say("Press Play, or click the picture, to watch it here.", "dim")
        self._moved(self.player.position())

    def _show_ticks(self):
        seconds = self._seconds()
        if not seconds: self.wave.set_ticks([]); return
        self.wave.set_ticks([(t / seconds, "Marker %d, %s" % (i, w.clock(t)), "marker") for i, t in enumerate(_list(self.info.get("markers")), 1)] +
                            [(t / seconds, "The text starts, " + w.clock(t), "text") for t in _list(self.info.get("text_starts"))])

    def _answer(self, answer, error):
        if error or answer[0] != self.turn: return
        self.stopper = self.work = None
        self.info.update(answer[1])
        said, tone = self.verdict.text(), self.verdict.property("tone")
        self._show_info()
        if self.failed: self._say(said, tone)                       # that it does not play matters more
        self.measured.emit(self.path, answer[1])


class TakeCard(QWidget):
    """One saved take and what to do with it. "Keep", "Record again" and "Edit this take" let go of the file before they ask."""
    keep = Signal()
    again = Signal()
    bad = Signal(bool)
    edit = Signal()
    show_after = Signal(bool)

    def __init__(self, parent=None, tools=None, audio=True):
        super().__init__(parent)
        self.is_bad = False
        self.heading = w.label("", h=2)
        self.pill = w.Pill("Bad take", "bad"); self.pill.hide()
        self.player = TakePlayer(tools=tools, audio=audio)
        self.message = w.label("", tone="dim", size="small")
        self.warnings = w.label("", tone="warn", size="small")
        self.keep_button = w.button("Keep", "primary", on=lambda: self._leave(self.keep), name="card_keep")
        self.again_button = w.button("Record again", on=lambda: self._leave(self.again), name="card_again")
        self.bad_button = w.button("Bad take", on=self._turn_bad, name="card_bad")
        self.edit_button = w.button("Edit this take", on=lambda: self._leave(self.edit), name="card_edit")
        buttons = self.keep_button, self.again_button, self.bad_button, self.edit_button
        for b in buttons: b.setAutoDefault(False)
        self.show_box = QCheckBox("Show this after every take"); self.show_box.setObjectName("card_show_after")
        self.show_box.clicked.connect(lambda on: self.show_after.emit(on))
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        lay.addWidget(w.row((self.heading, 1), self.pill))
        lay.addWidget(self.player, 1)
        for line in (self.message, self.warnings): line.hide(); lay.addWidget(line)
        lay.addWidget(w.flow(self.player.play, *buttons))
        lay.addWidget(self.show_box)

    def minimumSizeHint(self):
        return QSize(self.layout().minimumSize().width(), 0)        # no height: see SideBySide in widgets

    def show_take(self, path, heading, info=None, bad=False, warnings=(), show_after=True):
        self.heading.setText(heading); self.setAccessibleName(heading)
        text = warnings if isinstance(warnings, str) else " ".join(warnings or ())
        self.warnings.setText(text); self.warnings.setVisible(bool(text))
        self.set_bad(bad)
        if not bad: self.say("")
        self.show_box.setChecked(show_after)
        self.player.load(path, info)

    def say(self, text, tone="dim"):
        self.message.setText(text); self.message.setVisible(bool(text))
        self.message.setProperty("tone", tone); w.restyle(self.message)

    def set_bad(self, bad):
        """Show the take as bad, or not. Only a press on the button sends the signal."""
        self.is_bad = bool(bad)
        self.pill.setVisible(self.is_bad)
        self.bad_button.setText("Not a bad take" if bad else "Bad take")
        self.say('This take is marked as bad. The recording is still there. Press "Not a bad take" to undo this.' if bad
                 else "This take is no longer marked as bad.")

    def close_take(self):
        self.player.stop()

    def _turn_bad(self):
        self.set_bad(not self.is_bad)
        self.bad.emit(self.is_bad)

    def _leave(self, signal):
        self.close_take()
        signal.emit()
