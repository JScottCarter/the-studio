"""Pictures over the talk: a page inside the Edit room. SPDX-License-Identifier: GPL-3.0-or-later

docs/PICTURES_AND_MUSIC.md is the shared description. The person picks a moment by its caption lines, searches the free
libraries or takes a picture of their own, sees about how it will look, and makes the video. No AI is needed.
What was chosen is in picture_choices.py and is written at once, so leaving or a failed job loses nothing.
"""
import os

from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QLineEdit, QListWidget, QListWidgetItem,
                               QScrollArea, QVBoxLayout, QWidget)

from studio.jobs.adapters.broll import up_to_date
from studio.project import states, versions
from studio.shell import theme, widgets as w

from . import music_choices as mc, picture_choices as pc
from .base import SHAPE_SHORT
from .job_view import JobView
from .not_yet import NotYet

READS = (b"jpeg", b"png", b"webp", b"tiff", b"gif", b"bmp")     # never svg or pdf: those are programs more than pictures
LONG = 10.0                     # seconds from which a moment is long for one still picture
PAGE = 9                        # result cards at a time


def read_picture(path, most=1200):
    """(the picture, no larger than `most`, its full width, its full height). ValueError when it cannot be read.
    For a worker thread: a large file takes seconds."""
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True); reader.setAutoTransform(True)
    if bytes(reader.format()) not in READS: raise ValueError("This file could not be opened as a picture.")
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > most: reader.setScaledSize(size.scaled(most, most, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull(): raise ValueError("This picture could not be opened. It may be damaged, or too large for this computer.")
    if not size.isValid(): size = image.size()
    if (image.width() > image.height()) != (size.width() > size.height()): size = size.transposed()          # turned by the camera's note
    if max(image.width(), image.height()) > most: image = image.scaled(most, most, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return image, size.width(), size.height()


class _Read(QRunnable):
    def __init__(self, loader, path, stamp):
        super().__init__(); self.loader, self.path, self.stamp = loader, path, stamp

    def run(self):
        try: image = read_picture(self.path)[0]
        except Exception: image = None                 # a broken picture is a grey place, never a broken page
        try: self.loader.read.emit(self.path, self.stamp, image)
        except RuntimeError: pass                      # the window is gone


def stamp_of(path):
    """Tells a file from another one that took its name, or None when it is not there."""
    try: s = os.stat(path)
    except (OSError, ValueError): return None
    return s.st_size, s.st_mtime_ns


class Loader(QObject):
    """Pictures read off the window's thread, each once while its file stays the same. One that failed is read again when it
    is asked for again: the file may have been busy. `read` comes from the worker; `loaded` is given on in the window's
    thread, so a card that asks between the two still hears of it."""
    read = Signal(str, object, object)
    loaded = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.images, self.waiting = {}, set()                # {path: (its stamp, the picture)}
        self.pool = QThreadPool(self); self.pool.setMaxThreadCount(2)
        self.read.connect(self._keep, Qt.QueuedConnection)

    def ask(self, path):
        """The picture when it is here, None without a path, or "wait": `loaded` comes later, with None if it cannot be shown."""
        if not path: return None
        stamp, (was, image) = stamp_of(path), self.images.get(path, (None, None))
        if image is not None and was == stamp: return image
        if path not in self.waiting: self.waiting.add(path); self.pool.start(_Read(self, path, stamp))
        return "wait"

    def _keep(self, path, stamp, image):
        self.waiting.discard(path); self.images.pop(path, None)
        while len(self.images) > 80: self.images.pop(next(iter(self.images)))
        if image is not None: self.images[path] = stamp, image
        self.loaded.emit(path, image)


class Colors:
    """The theme's colors for the few things that are painted by hand."""

    def __init__(self, win): self.win = win
    def __call__(self, name): return QColor(theme.THEMES.get(getattr(self.win, "theme", "dark"), theme.DARK)[name])


def fitted(size, box, cover=False):
    """A rectangle of this size's shape in the middle of `box`, whole inside it or covering it."""
    if size.width() <= 0 or size.height() <= 0: return QRectF(box)
    k = (max if cover else min)(box.width() / size.width(), box.height() / size.height())
    wide, high = size.width() * k, size.height() * k
    return QRectF(box.center().x() - wide / 2, box.center().y() - high / 2, wide, high)


class Picture(QWidget):
    """One picture, whole, or a line that says why there is none."""

    def __init__(self, loader, colors, path=None, height=140, name=""):
        super().__init__()
        self.loader, self.colors, self.path, self.image = loader, colors, None, None
        self.pixmap, self.words = None, ""
        self.setFixedHeight(height); self.setMinimumWidth(120)
        self.setAccessibleName(name)
        loader.loaded.connect(self._got)
        self.show_file(path)

    def show_file(self, path):
        self.path = path
        got = self.loader.ask(path)
        self._set(None if got == "wait" else got, "Loading the picture" if got == "wait" else "No preview of this picture")

    def _got(self, path, image):
        if path == self.path: self._set(image, "This picture cannot be shown here" if image is None else "")

    def _set(self, image, words):
        self.image, self.words, self.pixmap = image, words, None
        self.update()

    def place(self):
        return fitted(self.image.size(), QRectF(self.rect())) if self.image is not None else QRectF(self.rect())

    def paintEvent(self, _event):
        p = QPainter(self); p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), self.colors("ph2"))
        if self.image is None:
            p.setPen(self.colors("dim")); p.drawText(self.rect().adjusted(8, 8, -8, -8), Qt.AlignCenter | Qt.TextWordWrap, self.words); return
        box = self.place()
        if self.pixmap is None or self.pixmap.width() != round(box.width()):
            self.pixmap = QPixmap.fromImage(self.image.scaled(max(1, round(box.width())), max(1, round(box.height())), Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        p.drawPixmap(box.topLeft(), self.pixmap)


class FocusPicker(Picture):
    """Click the spot the movement goes to. The arrow keys move it too."""
    moved = Signal(float, float)

    def __init__(self, loader, colors):
        super().__init__(loader, colors, height=150)
        self.focus = [0.5, 0.5]
        self.setFocusPolicy(Qt.StrongFocus); self.setCursor(Qt.CrossCursor)
        self.set_focus_point([0.5, 0.5])

    def set_focus_point(self, focus):
        self.focus = list(focus)
        self.setAccessibleName("The spot the movement goes to: %d percent across, %d percent down. Move it with the arrow keys."
                               % (round(focus[0] * 100), round(focus[1] * 100)))
        self.update()

    def _move(self, x, y):
        focus = [round(min(1.0, max(0.0, v)), 3) for v in (x, y)]
        if focus != self.focus: self.set_focus_point(focus); self.moved.emit(*focus)

    def mousePressEvent(self, event):
        if self.image is None or event.button() != Qt.LeftButton: return
        self.setFocus(); box = self.place()
        self._move((event.position().x() - box.x()) / box.width(), (event.position().y() - box.y()) / box.height())

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: (-.05, 0), Qt.Key_Right: (.05, 0), Qt.Key_Up: (0, -.05), Qt.Key_Down: (0, .05)}.get(event.key())
        if step is None or self.image is None: super().keyPressEvent(event)
        else: self._move(self.focus[0] + step[0], self.focus[1] + step[1])

    def focusInEvent(self, event): super().focusInEvent(event); self.update()
    def focusOutEvent(self, event): super().focusOutEvent(event); self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        if self.image is not None and self.isEnabled():
            box = self.place()
            at = QPointF(box.x() + self.focus[0] * box.width(), box.y() + self.focus[1] * box.height())
            for color, width in ((QColor("black"), 5), (self.colors("accent"), 3)):
                p.setPen(QPen(color, width)); p.drawEllipse(at, 11, 11)
            p.setBrush(self.colors("accent")); p.setPen(Qt.NoPen); p.drawEllipse(at, 3, 3)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush); p.setPen(QPen(self.colors("accent"), 2)); p.drawRect(self.rect().adjusted(1, 1, -1, -1))


class Preview(QWidget):
    """About how the moment will look, with the slow move. Drawn here, so it costs nothing: the video itself is made
    by the engine (the sizes are those of broll_apply.py), which finds the face; this takes the middle of the frame for it."""

    def __init__(self, colors):
        super().__init__()
        self.colors, self.picture, self.frame, self.soft = colors, None, None, None
        self.layout_, self.motion, self.focus, self.corner, self.tall, self.seconds = "circle", "in", [0.5, 0.5], "right", False, 4.0
        self.at = 0.0
        self.setFixedHeight(270); self.setMinimumWidth(200)
        self.timer = QTimer(self); self.timer.setInterval(40); self.timer.timeout.connect(self._tick)
        self.playing = True

    def show_look(self, layout, motion, focus, corner, tall, seconds):
        self.layout_, self.motion, self.focus, self.corner, self.tall, self.seconds = layout, motion, focus, corner, tall, max(1.0, seconds)
        self.setAccessibleName("About how it will look: %s, %s" % (dict(pc.LAYOUTS)[layout].lower(), dict(pc.MOTIONS)[motion].lower()))
        self._run(); self.update()

    def set_picture(self, image):
        self.picture = QPixmap.fromImage(image) if image is not None else None
        # Made very small and drawn large again: a soft, dark copy that fills the frame behind the whole picture.
        self.soft = QPixmap.fromImage(image.scaled(24, 24, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)) if image is not None else None
        self.at = 0.0; self.update()

    def set_frame(self, image):
        if image is not None and image.width() > 1000: image = image.scaledToWidth(1000, Qt.SmoothTransformation)
        self.frame = QPixmap.fromImage(image) if image is not None else None
        self.update()

    def set_playing(self, on):
        self.playing = on; self._run()

    def _run(self):
        if self.playing and self.motion != "still" and self.isVisible(): self.timer.start()
        else: self.timer.stop()

    def showEvent(self, event): super().showEvent(event); self._run()
    def hideEvent(self, event): super().hideEvent(event); self.timer.stop()

    def _tick(self):
        self.at += self.timer.interval() / 1000
        if self.at > min(self.seconds, 8.0) + 0.6: self.at = 0.0
        self.update()

    def zoom(self):
        """At most 7 percent, and under 1 percent a second, as the engine moves it."""
        if self.motion == "still": return 1.0
        done, most = min(1.0, self.at / min(self.seconds, 8.0)), min(0.07, 0.009 * self.seconds)
        return 1.0 + most * (done if self.motion == "in" else 1.0 - done)

    def frame_box(self):
        return fitted(QSize(9, 16) if self.tall else QSize(16, 9), QRectF(self.rect()))

    def _talk(self, p, box, source=None):
        if self.frame is not None:
            source = source or QRectF(self.frame.rect())
            p.drawPixmap(box, self.frame, source); return
        p.fillRect(box, self.colors("ph")); p.setPen(Qt.NoPen); p.setBrush(self.colors("dim"))
        c, h = box.center().x(), box.height()                 # a plain head and shoulders
        k = 1.7 if source is not None else 0.6 if self.tall else 1.0
        p.drawEllipse(QPointF(c, box.top() + .40 * h), .10 * h * k, .13 * h * k)
        p.drawChord(QRectF(c - .24 * h * k, box.top() + (.40 + .16 * k) * h, .48 * h * k, .9 * h * k), 0, 180 * 16)

    def _circle(self, box):
        """Where the speaker's circle is. In the tall video it stays clear of the buttons an app draws there."""
        W, H = box.width(), box.height(); D, margin = .30 * min(W, H), .045 * min(W, H)
        x = box.right() - (.13 * W if self.tall else margin) - D if self.corner == "right" else box.left() + margin
        return QRectF(x, box.bottom() - (.25 * H if self.tall else margin) - D, D, D)

    def _laid(self, p, box, circle=None):
        """The picture in `box`: whole, over a soft copy of itself, beside or above the circle where there is room,
        moving to or from the spot."""
        p.save(); p.setClipRect(box, Qt.IntersectClip)
        size = self.picture.size()
        whole, cover = fitted(size, box), fitted(size, box, cover=True)
        if cover.width() / max(1.0, whole.width()) > 1.12:
            p.drawPixmap(cover, self.soft, QRectF(self.soft.rect())); p.fillRect(box, QColor(0, 0, 0, 140))
            if self.tall and self.layout_ != "corner":
                free = (box.top() + .08 * box.height(), circle.top() if circle else box.bottom())
                whole.moveTop(min(max(sum(free) / 2 - whole.height() / 2, box.top()), box.bottom() - whole.height()))
            elif circle:
                gap = .03 * box.height()
                if self.corner == "right" and circle.left() - gap - whole.width() >= box.left(): whole.moveLeft(min(whole.left(), circle.left() - gap - whole.width()))
                if self.corner == "left" and circle.right() + gap + whole.width() <= box.right(): whole.moveLeft(max(whole.left(), circle.right() + gap))
        else: whole = cover
        k = self.zoom()
        x, y = whole.x() + self.focus[0] * whole.width(), whole.y() + self.focus[1] * whole.height()
        p.drawPixmap(QRectF(x - (x - whole.x()) * k, y - (y - whole.y()) * k, whole.width() * k, whole.height() * k), self.picture, QRectF(self.picture.rect()))
        p.restore()

    def paintEvent(self, _event):
        p = QPainter(self); p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        box = self.frame_box(); W, H = box.width(), box.height()
        p.setClipRect(box)
        if self.picture is None or self.layout_ == "corner": self._talk(p, box)
        else: self._laid(p, box, self._circle(box) if self.layout_ == "circle" else None)
        if self.picture is None:
            p.setPen(self.colors("text")); p.drawText(box.adjusted(8, 0, -8, -10), Qt.AlignHCenter | Qt.AlignBottom | Qt.TextWordWrap, "The picture cannot be shown here")
            return
        margin = .045 * min(W, H)
        if self.layout_ == "circle":
            round_ = self._circle(box); path = QPainterPath(); path.addEllipse(round_)
            p.save(); p.setClipPath(path, Qt.IntersectClip)
            source = None
            if self.frame is not None:
                fw, fh = self.frame.width(), self.frame.height(); s = min((.36 if self.tall else .54) * fh, fw)
                source = QRectF(fw / 2 - s / 2, max(0.0, (.36 if self.tall else .40) * fh - s / 2), s, s)
            self._talk(p, round_, source or QRectF(0, 0, 1, 1)); p.restore()
            p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(255, 255, 255, 235), max(1.5, round_.width() / 50))); p.drawEllipse(round_)
        elif self.layout_ == "corner":
            small = fitted(self.picture.size(), QRectF(0, 0, (.62 if self.tall else .36) * W, (.25 if self.tall else .46) * H))
            x = box.right() - (.13 * W if self.tall else margin) - small.width() if self.corner == "right" else box.left() + margin
            small.moveTo(x, box.top() + (.10 * H if self.tall else margin))
            self._laid(p, small)
            p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(255, 255, 255, 235), 1.5)); p.drawRect(small)


class FrameReader(QObject):
    """One frame of a finished video, read by Qt itself. No answer is fine: the preview then shows a plain stand-in."""
    got = Signal(object, object)            # (the key asked for, a QImage or None)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.kept, self.player, self.key = {}, None, None
        self.limit = QTimer(self); self.limit.setSingleShot(True); self.limit.setInterval(6000); self.limit.timeout.connect(lambda: self._done(None))

    def ask(self, path, seconds):
        key = (path, round(seconds, 1))
        if key in self.kept: self.stop(); self.got.emit(key, self.kept[key]); return key
        if key == self.key: return key
        self.stop()
        from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
        self.key, ms = key, int(seconds * 1000)
        self.player, self.sink = QMediaPlayer(self), QVideoSink(self)
        player = self.player
        player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(lambda frame: self._frame(player, frame, ms))
        player.mediaStatusChanged.connect(lambda s: self._loaded(player, ms) if s == QMediaPlayer.LoadedMedia else None)
        player.errorOccurred.connect(lambda *_: QTimer.singleShot(0, self, lambda: self._done(None) if self.player is player else None))
        self.limit.start()
        player.setSource(QUrl.fromLocalFile(path))
        return key

    def _loaded(self, player, ms):
        if self.player is player: player.setPosition(max(0, min(ms, player.duration() - 100))); player.pause()

    def _frame(self, player, frame, ms):
        if self.player is not player or not frame.isValid(): return
        if frame.startTime() >= 0 and frame.startTime() / 1000 < ms - 1500: return          # the first frame, before the jump
        image = frame.toImage()
        if not image.isNull(): QTimer.singleShot(0, self, lambda: self._done(image) if self.player is player else None)

    def _done(self, image):
        key = self.key
        self.stop()
        if key is None: return
        if image is not None and image.width() > 1000: image = image.scaledToWidth(1000, Qt.SmoothTransformation)
        if len(self.kept) > 20: self.kept.clear()
        self.kept[key] = image
        self.got.emit(key, image)

    def stop(self):
        self.limit.stop(); self.key = None
        player, self.player = self.player, None
        if player is not None:
            player.stop(); player.setVideoSink(None); player.setSource(QUrl()); player.deleteLater(); self.sink.deleteLater()


LINE_EDGE = 52                               # what a line of the talk needs beside its words: the mark, the padding and Qt's own margins


class TalkList(QListWidget):
    """The caption lines. One click takes one line; Shift, with the mouse or the arrows, takes neighbors too."""

    def __init__(self, win):
        super().__init__()
        self.win, self._style = win, None
        self.setSelectionMode(QAbstractItemView.ContiguousSelection)
        self.setWordWrap(True); self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel); self.setResizeMode(QListWidget.Adjust)
        self.setMinimumHeight(300); self.setMinimumWidth(240)
        self.setAccessibleName("The talk, line by line")
        self._dress()

    def _dress(self):
        """theme.py has no rule for a list yet. The colors are the theme's own, taken again when it changes."""
        t = theme.tokens(getattr(self.win, "theme", "dark"))
        style = ("QListWidget { background: %(bg)s; border: 1px solid %(line)s; border-radius: 10px; padding: 4px; outline: none; }"
                 "QListWidget:focus { border-color: %(accent)s; }"
                 "QListWidget::item { padding: 7px 8px; border-radius: 6px; border: 1px solid transparent; }"
                 "QListWidget::item:hover { background: %(raised)s; }"
                 "QListWidget::item:selected { background: %(accent_soft)s; color: %(text)s; }"
                 "QListWidget::item:selected:focus { border-color: %(accent)s; }") % t
        if style != self._style: self._style = style; self.setStyleSheet(style)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange: self._dress()

    def fit(self):
        """Every line gets the height its words need. Qt forgets the padding of the style when it measures, and then a
        line that nearly fits is cut with dots instead of wrapped."""
        room = self.viewport().width()
        for i in range(self.count()):
            item = self.item(i)
            box = self.fontMetrics().boundingRect(0, 0, max(60, room - LINE_EDGE), 10000, Qt.TextWordWrap, item.text())
            size = QSize(1, max(box.height(), 16) + 18)      # the list stretches each line to its own width
            if item.sizeHint() != size: item.setSizeHint(size)

    def resizeEvent(self, event): super().resizeEvent(event); self.fit()

    def chosen(self):
        rows = sorted(i.row() for i in self.selectedIndexes())
        return (rows[0], rows[-1]) if rows else None

    def choose(self, first, last):
        self.blockSignals(True)
        self.setCurrentRow(first, QItemSelectionModel.ClearAndSelect)
        for i in range(first, last + 1): self.item(i).setSelected(True)
        self.blockSignals(False)
        self.scrollToItem(self.item(last)); self.scrollToItem(self.item(first))


class PicturesPage(QWidget):
    back = Signal()
    stopped = Signal()
    made = Signal(str)

    def __init__(self, room):
        super().__init__()
        self.room, self.win, self.services = room, room.win, room.services
        self.project = self.folder = self.entry = self.choices = None
        self.edit, self.video, self.lines, self.pieces, self.found = "", "", [], [], []
        self.moment, self.row, self.another = None, None, False           # (t0, t1), the chosen picture there, "choose another"
        self.typed, self.own_path, self.shown, self.drafts = False, "", PAGE, {}
        self.job, self.doing, self.work, self.made_warnings = None, {}, None, []
        self.licences = {}
        self.colors, self.loader, self.frames = Colors(self.win), Loader(self), FrameReader(self)
        self.frames.got.connect(self._frame_here); self.loader.loaded.connect(self._picture_here)
        self.pick_picture = self._pick_picture        # () -> path or ""; a test puts its own here
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(16)
        self.title = w.label("Pictures over your talk", h=1)
        self.back_btn = w.button("Back", on=self.back.emit, name="pictures_back")
        lay.addWidget(w.row((self.title, 1), self.back_btn))
        self.note = w.label(""); self.note_box = w.banner("plain", self.note); self.note_box.hide(); lay.addWidget(self.note_box)
        self.not_yet = NotYet(room); lay.addWidget(self.not_yet)
        self.view = JobView("Looking for pictures", ""); self.view.title.setProperty("h", "2")
        self.view.ended.connect(self._ended); self.view.try_again.connect(self._again); self.view.back.connect(self._view_away)
        self.view.hide(); lay.addWidget(self.view)
        self.content = w.page_column(); lay.addWidget(self.content)
        self._build_talk(); self._build_find(); self._build_own(); self._build_look(); self._build_rest()
        lay.addStretch(1)

    # ---------------------------------------------------------------- the page
    def _build_talk(self):
        self.intro = w.label("Show a picture while you keep talking. Choose the words it belongs to, find a picture, and pick how it looks. "
                             "Your finished video is not changed: a new one is made beside it.", tone="dim")
        self.ai = w.button("Suggest with my AI", on=self.suggest, name="suggest")
        self.bring = w.col(spacing=8)
        self.talk = TalkList(self.win); self.talk.setObjectName("talk")
        self.talk.itemSelectionChanged.connect(self._lines_chosen)
        self.no_lines = w.label("This video has no captions, so there are no lines to choose from. Make the video again with captions first.", tone="warn")
        self.moment_text = w.label("", h=3)
        self.moment_note = w.label("", tone="dim", size="small")
        self.dot_note = w.label("A dot marks a line that has a picture.", tone="dim", size="small")
        self.ideas = w.col(spacing=4)
        self.talk_card = w.card(w.label("1. Choose the moment", h=2),
                                w.label("Click a line. To choose more, hold Shift and click another one, or press Shift and an arrow key.", tone="dim", size="small"),
                                self.talk, self.no_lines, self.dot_note, self.moment_text, self.moment_note, self.ideas)
        self.talk_card.lay.addStretch(1)
        self.content.layout().addWidget(self.intro)
        self.helpers = w.flow(self.ai); self.content.layout().addWidget(self.helpers)

    def _build_find(self):
        self.words = QLineEdit(); self.words.setObjectName("words"); self.words.setPlaceholderText("What should the picture show?")
        self.words.setAccessibleName("Search words"); self.words.setMaxLength(400)
        self.words.textEdited.connect(self._typed); self.words.returnPressed.connect(self.search)
        self.starter_hint = w.label("Said near this moment. Press one to add it:", tone="dim", size="small")
        self.starters = w.col(spacing=0)
        self.boxes = {}
        for key, name in pc.LIBRARIES:
            box = QCheckBox(name); box.setObjectName("library_" + key); box.setChecked(True); box.toggled.connect(self._update); self.boxes[key] = box
        self.credit = QCheckBox("Also offer pictures that need a credit line"); self.credit.setObjectName("with_credit")
        self.share = QCheckBox("Also offer share-alike pictures"); self.share.setObjectName("share_alike")
        self.share_note = w.label(pc.SHARE_ALIKE, tone="warn", size="small"); self.share_note.hide()
        self.share.toggled.connect(self.share_note.setVisible)
        self.search_btn = w.button("Search", "primary", on=self.search, name="search")
        self.search_msg = w.label("", tone="dim", size="small")
        self.search_box = w.col(self.words, self.starter_hint, self.starters, w.label("Where to look", h=3), w.flow(*self.boxes.values(), spacing=16),
                                self.credit, self.share, self.share_note,
                                w.label("The Studio asks before anything is sent. Only the search words go out, with the web address of the Studio project. "
                                        "When you make the video, the pictures you chose are downloaded from their libraries.", tone="dim", size="small"),
                                w.row((self.search_msg, 1), self.search_btn), spacing=10)

    def _build_own(self):
        self.pick_btn = w.button("Pick a picture", on=self.choose_own, name="pick_own")
        self.own_name = w.label("A .jpg, .png, .webp or .tif file.", tone="dim", size="small")
        self.own_picture = Picture(self.loader, self.colors, None, 130, "The picture you picked"); self.own_picture.hide()
        self.own_by = QLineEdit(); self.own_by.setObjectName("own_by"); self.own_by.setPlaceholderText("Who made it"); self.own_by.setAccessibleName("Who made it")
        self.answer = QComboBox(); self.answer.setObjectName("own_answer"); self.answer.setAccessibleName("How may you use this picture?")
        self.answer.addItem("Choose one", None)
        for key, words in pc.OWN_ANSWERS: self.answer.addItem(words, key)
        self.licence = QComboBox(); self.licence.setObjectName("own_license"); self.licence.setAccessibleName("License of this picture")
        self.licence_note = w.label(pc.SHARE_ALIKE, tone="warn", size="small")
        self.own_credit = QLineEdit(); self.own_credit.setObjectName("own_credit"); self.own_credit.setPlaceholderText("Credit line, if you want one")
        self.own_credit.setAccessibleName("Credit line, not needed")
        self.own_use = w.button("Use this picture", "primary", on=self.use_own, name="use_own")
        self.own_msg = w.label("", tone="dim", size="small")
        for box in (self.answer, self.licence): box.currentIndexChanged.connect(self._update)
        self.own_by.textChanged.connect(self._update)
        self.own_box = w.col(w.row(self.pick_btn, (self.own_name, 1)), self.own_picture, self.own_by, w.label("How may you use this picture?", h=3),
                             self.answer, self.licence, self.licence_note, self.own_credit, w.row((self.own_msg, 1), self.own_use), spacing=10)

    def _build_look(self):
        self.look_title = w.label("", h=3)
        self.look_from = w.label("", tone="dim", size="small")
        self.look_warn = w.label("", tone="warn", size="small")
        self.preview = Preview(self.colors)
        self.play = w.button("Stop the movement", small=True, on=self._play_or_stop, name="play")
        self.shape = w.Seg([("16x9", "Wide"), ("9x16", "Tall")]); self.shape.changed.connect(lambda _: self._show_look())
        self.layout_seg = w.Seg(pc.LAYOUTS); self.layout_seg.changed.connect(lambda v: self._look(layout=v))
        self.motion_seg = w.Seg(pc.MOTIONS); self.motion_seg.changed.connect(lambda v: self._look(motion=v))
        self.focus = FocusPicker(self.loader, self.colors); self.focus.moved.connect(lambda x, y: self._look(focus=[x, y]))
        self.focus_note = w.label("", tone="dim", size="small")
        self.edges = {}
        for edge, way, words in (("start", "earlier", "Start earlier"), ("start", "later", "Start later"), ("end", "earlier", "End earlier"), ("end", "later", "End later")):
            self.edges[edge, way] = w.button(words, small=True, on=lambda e=edge, v=way: self.move_edge(e, v), name="%s_%s" % (edge, way))
        self.look_times = w.label("", size="small")
        self.stay = QDoubleSpinBox(); self.stay.setObjectName("stay"); self.stay.setAccessibleName("How many seconds the picture stays")
        self.stay.setDecimals(1); self.stay.setSingleStep(0.5); self.stay.setSuffix(" seconds"); self.stay.setKeyboardTracking(False); self.stay.setMinimumWidth(130); self.stay.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.shorter = w.button("− 0.5 s", small=True, on=lambda: self.set_seconds(self.stay.value() - 0.5), name="stay_less"); self.shorter.setAccessibleName("Half a second shorter")
        self.longer = w.button("+ 0.5 s", small=True, on=lambda: self.set_seconds(self.stay.value() + 0.5), name="stay_more"); self.longer.setAccessibleName("Half a second longer")
        self.stay.setFocusPolicy(Qt.StrongFocus); self.stay.installEventFilter(self); self.stay.valueChanged.connect(self.set_seconds)
        self.stay_most = w.label("", tone="dim", size="small")
        self.look_box = w.col(self.look_title, self.look_from, self.look_warn, self.preview,
                              w.flow(w.label("About how it will look.", tone="dim", size="small", wrap=False), self.play, self.shape),
                              w.label("How long it stays", h=3), w.flow(self.shorter, self.stay, self.longer), self.look_times, self.stay_most,
                              w.label("Or move it by whole lines of your talk:", tone="dim", size="small"), w.flow(*self.edges.values()),
                              w.label("How it sits", h=3), self.layout_seg, w.label("Movement", h=3), self.motion_seg, self.focus_note, self.focus,
                              w.flow(w.button("Choose another picture", on=self.choose_another, name="another"),
                                     w.button("Remove this picture", on=lambda: self.remove(self.row), name="remove")), spacing=10)

    def eventFilter(self, thing, event):
        """Scrolling the page must not change the seconds that happen to be under the pointer."""
        if thing is self.stay and event.type() == QEvent.Wheel: event.ignore(); return True
        return super().eventFilter(thing, event)

    def _build_rest(self):
        self.find_title = w.label("2. Find a picture", h=2)
        self.no_moment = w.label("Choose a line of your talk first.", tone="dim")
        self.tab = w.Seg([("search", "Free libraries"), ("own", "My own picture")]); self.tab.changed.connect(lambda _: self._show_right())
        self.keep_btn = w.button("Keep the picture I have", small=True, on=self._keep_it, name="keep")
        self.right = w.card(self.find_title, self.no_moment, self.tab, self.keep_btn, self.search_box, self.own_box, self.look_box, spacing=12)
        self.right.lay.addStretch(1)
        self.content.layout().addWidget(w.SideBySide(self.talk_card, self.right))

        self.results_title = w.label("", h=2)
        self.results_note = w.label("", tone="dim", size="small")
        self.problems = w.col(spacing=4); self.problem_box = w.banner("warn", self.problems)
        self.grid = w.CardGrid(most=3)
        self.more = w.button("Show more", on=self._more, name="more")
        self.results = w.card(self.results_title, self.results_note, self.problem_box, self.grid, w.row("stretch", self.more, "stretch"), spacing=12)
        self.content.layout().addWidget(self.results)

        self.list_rows = w.col(spacing=4)
        self.put_back_btn = w.button("Put back", small=True, on=self.put_back, name="put_back")
        self.put_back_text = w.label("", tone="dim", size="small")
        self.put_back_row = w.row((self.put_back_text, 1), self.put_back_btn)
        self.list_title = w.label("Your pictures", h=2)
        self.corner = w.Seg([("right", "On the right"), ("left", "On the left")]); self.corner.changed.connect(self._corner)
        self.corner_row = w.row(w.label("Your circle, or the small picture, sits", wrap=False), self.corner, "stretch")
        self.make = w.button("Make the video with pictures", "primary", on=self.make_video, name="make_pictures")
        self.make_note = w.label("", tone="dim", size="small")
        self.with_music = QCheckBox("Include my music"); self.with_music.setObjectName("with_music")
        self.without = w.button("Use the video without pictures", on=self.use_without, name="without")
        self.content.layout().addWidget(w.card(self.list_title, self.list_rows, self.put_back_row, self.corner_row, w.rule(), self.with_music, self.make_note,
                                               w.flow(self.make, self.without), spacing=12))

    # ---------------------------------------------------------------- coming and going
    def open(self, folder):
        """Show an edit folder. The words that were typed and the chosen moment are there again."""
        folder = os.path.basename(os.path.normpath(folder))
        if self.view.running(): self._reveal(self.view); return
        self._stash()
        self.project, self.folder = self.room.project, folder
        self.entry = self.project.edit(folder) or {}
        self.edit = self.project.path(folder)
        self.video, shape = pc.video_of(self.entry)
        self.title.setText("Pictures over " + versions.label(folder))
        self._view_away(); self._say("")
        self.not_yet.show_for(self.project if self.video else None, folder)
        self.content.setVisible(bool(self.video))
        if not self.video: self._say("This version has no finished video, so there is nothing to lay pictures on.", "warn"); return
        desc = pc.account(self.edit, self.video)
        self.lines, self.pieces = pc.caption_lines(self.edit, self.video, desc), pc.pieces(desc)
        self.licences = pc.licences()
        self.choices = pc.Choices(self.edit, self.video)
        self._load_found()
        self.moment, self.row, self.another, self.typed, self.shown = None, None, False, False, PAGE
        shapes = list(self.entry.get("videos") or {})
        self.shape.setVisible(len(shapes) > 1); self.shape.set(shape)
        self._fill_licences(); self._fill_talk(); self._fill_bring()
        self.ai.setVisible(bool(self.services.providers.ai_on()))
        self.helpers.setVisible(not self.ai.isHidden() or self.bring_count > 0)
        self.corner.set(self.choices.corner)
        music = mc.has_music(self.edit)
        self.with_music.setVisible(music); self.with_music.setChecked(music and mc.included(self.entry, "music"))
        self._unstash()
        if self.choices.notes: self._say(" ".join(self.choices.notes), "warn")
        self._everything()

    def leaving(self):
        """The person goes elsewhere. Choices are on the disk already; the rest is kept for when they come back."""
        self._stash()
        self.frames.stop()
        if self.choices is not None and not self.choices.saved: self._try(self.choices.save)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and getattr(self, "choices", None) is not None: self._marks()      # the dots, in the other theme's color

    def running(self): return self.view.running()

    def refresh(self):
        self.not_yet.show_for(self.project if self.video else None, self.folder); self._update()

    def copies(self): return [self.work] if self.work is not None else []

    # ---------------------------------------------------------------- what the Edit room asks of this page
    def info_folder(self): return self.folder

    def said(self): return list(self.made_warnings)

    def away_words(self, job, status):
        if job is not self.job or not self.doing: return None
        title = versions.label(self.doing["folder"])
        if self.doing["kind"] == "broll_apply":
            return "%s with pictures is ready. Open Edit to watch or export it." % title if status == "done" else "The pictures could not be added to %s. Open Edit to see why." % title
        return "The search for pictures ended. Open Edit to see it." if status == "done" else "The search for pictures did not work. Open Edit to see why."

    def leaving_app(self):
        if self.view.running(): self.view.cancel()
        self.frames.stop()
        if self.work is not None: self.work.wait(10000)

    def _key(self): return (self.project.folder, self.folder) if self.project is not None and self.video else None

    def _stash(self):
        if self._key() is None or self.choices is None: return
        self.drafts[self._key()] = {"moment": self.moment, "words": self.words.text() if self.typed else None, "tab": self.tab.value(),
                                    "boxes": [k for k, b in self.boxes.items() if b.isChecked()], "credit": self.credit.isChecked(), "share": self.share.isChecked(),
                                    "removed": self.choices.removed, "own": (self.own_path, self.own_by.text(), self.answer.currentData(), self.licence.currentData(), self.own_credit.text())}

    def _unstash(self):
        d = self.drafts.get(self._key()) or {}
        for k, b in self.boxes.items(): b.setChecked(k in d.get("boxes", self.boxes))
        self.credit.setChecked(d.get("credit", bool(self.services.settings.get("broll.with_credit"))))
        self.share.setChecked(d.get("share", False))
        self.tab.set(d.get("tab", "search"))
        path, by, answer, licence, credit = d.get("own") or ("", "", None, None, "")
        self.own_by.setText(by); self.own_credit.setText(credit)
        self.answer.setCurrentIndex(max(0, self.answer.findData(answer))); self.licence.setCurrentIndex(max(0, self.licence.findData(licence)))
        self._own_file(path)
        self.choices.removed = d.get("removed") or []
        self.words.setText("")
        if d.get("moment"): self._go_to(*d["moment"], quiet=True)
        if d.get("words") is not None: self.words.setText(d["words"]); self.typed = True

    # ---------------------------------------------------------------- small helps
    def _say(self, text, kind="plain"):
        self.note.setText(text); self.note_box.set_style("banner", kind); self.note_box.setVisible(bool(text))
        if text: self._reveal(self.note_box)

    def _reveal(self, widget):
        def go():
            area = self.parentWidget()
            while area is not None and not isinstance(area, QScrollArea): area = area.parentWidget()
            if area is not None and widget.isVisible():
                y = widget.mapTo(area.widget(), widget.rect().topLeft()).y()
                bar, page = area.verticalScrollBar(), area.viewport().height()
                if y < bar.value() or y + min(widget.height(), page // 2) > bar.value() + page: bar.setValue(max(0, y - 24))
        QTimer.singleShot(0, self, go)

    def _try(self, change, *args, **named):
        """Make one change to the choices. (done, what it gave)"""
        try: got = change(*args, **named)
        except pc.NotSaved as e: self._say(str(e), "bad"); return False, None
        if self.note_box.property("banner") == "bad": self._say("")
        return True, got

    def _busy(self):
        if self.services.job_busy(): return "The Studio is busy with another job. Wait for it, or stop it first."
        if not self.services.parts_ready(): return self.services.parts_sentence()
        return ""

    def _everything(self):
        self._marks(); self._show_moment(); self._show_right(); self._fill_results(); self._fill_list()

    # ---------------------------------------------------------------- 1. the moment
    def _fill_talk(self):
        self.talk.blockSignals(True); self.talk.clear()
        for _ in self.lines: self.talk.addItem(QListWidgetItem())
        self.talk.blockSignals(False)
        self.talk.setVisible(bool(self.lines)); self.no_lines.setVisible(not self.lines)

    def _marks(self):
        """A dot on each line that has a picture, and the same in words for a screen reader."""
        dot = QPixmap(12, 12); dot.fill(Qt.transparent)
        p = QPainter(dot); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen); p.setBrush(self.colors("accent")); p.drawEllipse(1, 1, 10, 10); p.end()
        empty = QPixmap(12, 12); empty.fill(Qt.transparent)
        icons = QIcon(dot), QIcon(empty)
        for icon, look in zip(icons, (dot, empty)): icon.addPixmap(look, QIcon.Selected)          # else Qt tints the dot
        self.dot_note.setVisible(bool(self.choices.approved))
        for i, line in enumerate(self.lines):
            has = self.choices.clash(line.t0 + pc.NEAR, line.t1 - pc.NEAR) if line.t1 - line.t0 > 0.2 else self.choices.clash(line.t0, line.t1)
            item = self.talk.item(i)
            item.setIcon(icons[0] if has else icons[1])
            item.setText("%s   %s" % (pc.clock(line.t0), line.text))
            item.setData(Qt.AccessibleTextRole, "%s, %s%s" % (pc.clock(line.t0), line.text, ", has a picture" if has else ""))
        self.talk.fit()

    def _lines_chosen(self):
        got = self.talk.chosen()
        self.another = False
        if got is None: self.moment = self.row = None
        else:
            t0, t1 = self.lines[got[0]].t0, self.lines[got[1]].t1
            row = self.choices.clash(t0, t1)
            inside = row is not None and t0 >= row["t0"] - pc.NEAR and t1 <= row["t1"] + pc.NEAR
            if row is not None and not inside and got[0] == got[1]:                  # a picture whose seconds were set can end in the middle of a line
                over = min(t1, row["t1"]) - max(t0, row["t0"])
                if over >= min(t1 - t0, row["t1"] - row["t0"]) / 2: inside = True
                elif row["t0"] <= t0: t0 = row["t1"]                                  # the rest of the line is free for another one
                else: t1 = row["t0"]
            self.row = row if inside else None
            self.moment = (row["t0"], row["t1"]) if inside else (t0, t1)
        self._moment_changed()

    def _moment_changed(self):
        self.shown = PAGE
        if not self.typed:
            old = self._found_here()
            self.words.setText(", ".join(old["queries"]) if old else "")
        self._show_moment(); self._show_right(); self._fill_results()

    def _go_to(self, t0, t1, quiet=False):
        """Show this moment, chosen from a list instead of a click on its lines."""
        self.moment, self.row, self.another = (t0, t1), self.choices.at(t0, t1), False
        rows = self._rows_of(t0, t1)
        if rows: self.talk.choose(rows[0], rows[-1])
        self._moment_changed()
        if not quiet: self._reveal(self.right)

    def _rows_of(self, t0, t1):
        return [i for i, x in enumerate(self.lines) if x.t0 < t1 - pc.NEAR and x.t1 > t0 + pc.NEAR]

    def _moment_problem(self):
        if self.moment is None: return "Choose a line of your talk first."
        t0, t1 = self.moment
        if t1 - t0 < pc.LEAST - 1e-6: return "This is under 1 second. Choose one more line."
        other = self.choices.clash(t0, t1, but=self.row)
        if other: return "There is already a picture at %s. Choose other lines, or remove that one first." % pc.span(other["t0"], other["t1"])
        return ""

    def _show_moment(self):
        self.moment_text.setVisible(self.moment is not None); self.moment_note.setVisible(self.moment is not None)
        if self.moment is not None:
            t0, t1 = self.moment
            self.moment_text.setText("%s, %s long" % (pc.span(t0, t1), pc.long_words(t1 - t0)))
            problem = self._moment_problem()
            self.moment_note.setText(problem or ("That is long for one picture. You can choose fewer lines." if t1 - t0 > LONG else "The picture shows during these words."))
            self.moment_note.setProperty("tone", "warn" if problem else "dim"); w.restyle(self.moment_note)
        w.clear_layout(self.starters.layout())
        rows = self._rows_of(*self.moment) if self.moment else []
        names = pc.starters(self.lines, rows[0], rows[-1]) if rows else []
        self.starter_hint.setVisible(bool(names)); self.starters.setVisible(bool(names))
        if names: self.starters.layout().addWidget(w.flow(*[w.button(n, small=True, on=lambda n=n: self.add_word(n)) for n in names]))

    # ---------------------------------------------------------------- 2. finding a picture
    def _show_right(self):
        look = self.row is not None and not self.another
        self.find_title.setText("2. How it looks" if look else "2. Find a picture")
        ready = self.moment is not None
        self.no_moment.setVisible(not ready); self.look_box.setVisible(look)
        for part in (self.tab, self.search_box, self.own_box): part.setVisible(ready and not look)
        self.keep_btn.setVisible(ready and self.another)
        if ready and not look: (self.search_box if self.tab.value() == "own" else self.own_box).hide()
        self._update()
        if look: self._show_look()

    def _typed(self, _text=""):
        self.typed = True; self._update()

    def add_word(self, word):
        now = pc.split_words(self.words.text())
        if word.lower() not in [x.lower() for x in now]: self.words.setText(", ".join(now + [word]))
        self._typed(); self.words.setFocus()

    def _search_problem(self):
        words = pc.split_words(self.words.text())
        if self._moment_problem(): return self._moment_problem()
        if not words: return "Type what the picture should show."
        if len(words) > pc.MOST_WORDS: return "At most %d searches at once. Take out a comma or a word." % pc.MOST_WORDS
        if not any(b.isChecked() for b in self.boxes.values()): return "Tick at least one library."
        return self._busy()

    def _own_problem(self):
        answer, licence = self.answer.currentData(), self.licences.get(self.licence.currentData())
        if self._moment_problem(): return self._moment_problem()
        if self.work is not None: return "Copying your picture."
        if not self.own_path: return "Pick a picture first."
        if self.own_picture.image is None: return "" if self.own_path in self.loader.waiting else "This file could not be opened as a picture. Pick another one."
        if answer is None: return "Say how you may use it. Without an answer it is not used."
        if answer == "free" and not licence: return "Pick its license. If it is not on this list, the picture is not used."
        if not self.own_by.text().strip() and (answer == "permission" or (licence or {}).get("credit") and answer == "free"): return "Say who made it."
        return ""

    def _update(self, *_):
        """What can be pressed now, and why not."""
        self.back_btn.setEnabled(not self.view.running())            # its question and Stop are here
        if self.choices is None: return
        why = self._search_problem()
        self.search_btn.setEnabled(not why)
        self.search_msg.setText(why or "Put a comma between two searches.")
        free = self.answer.currentData() == "free"
        self.licence.setVisible(free); self.licence_note.setVisible(free and bool((self.licences.get(self.licence.currentData()) or {}).get("share_alike")))
        why = self._own_problem()
        self.own_use.setEnabled(not why); self.own_msg.setText(why)
        why = self._make_problem()
        self.make.setEnabled(not why); self.make_note.setText(why or self.choices.downloads())
        self.ai.setEnabled(bool(self.lines) and not self._busy())

    def search(self):
        self._update()
        if not self.search_btn.isEnabled(): return
        t0, t1 = self.moment
        line = " ".join(self.lines[i].text for i in self._rows_of(t0, t1))[:2000]          # the most a job takes
        self._start("broll_search", {"edit": self.folder, "video": self.video, "t0": round(t0, 3), "t1": round(t1, 3), "line": line,
                                     "words": pc.split_words(self.words.text()), "libraries": [k for k, b in self.boxes.items() if b.isChecked()],
                                     "with_credit": self.credit.isChecked(), "share_alike": self.share.isChecked()}, "Looking for pictures")

    def suggest(self):
        if self._busy(): self._say(self._busy(), "warn"); return
        self._start("broll_find", {"edit": self.folder, "video": self.video, "with_credit": self.credit.isChecked(), "share_alike": self.share.isChecked()},
                    "Asking your AI where pictures would help")

    # ---------------------------------------------------------------- what was found
    def _load_found(self):
        self.found, old = pc.found(self.edit)
        w.clear_layout(self.ideas.layout())
        waiting = [m for m in self.found if m["candidates"] or m["queries"]]
        if not waiting: return
        self.ideas.layout().addWidget(w.label("Moments of an older list. Open one and search again:" if old else
                                              "Moments with pictures to look at. Nothing is used until you pick it:", tone="dim", size="small"))
        buttons = []
        for m in waiting[:24]:
            n = len(m["candidates"])
            b = w.button("%s  (%s)" % (pc.span(m["t0"], m["t1"]), n if n else "none"), small=True, on=lambda m=m: self._go_to(m["t0"], m["t1"]))
            b.setAccessibleName("%s, %d picture%s found. %s" % (pc.span(m["t0"], m["t1"]), n, "" if n == 1 else "s", m["show"] or m["line"]))
            b.setToolTip(""); buttons.append(b)
        self.idea_buttons = buttons
        self.ideas.layout().addWidget(w.flow(*buttons))

    def _found_here(self):
        return next((m for m in self.found if pc.same_moment(m, *self.moment)), None) if self.moment else None

    def _fill_results(self):
        m = self._found_here()
        self.results.setVisible(m is not None and (self.row is None or self.another))
        w.clear_layout(self.problems.layout())
        if m is None or self.results.isHidden(): self.grid.fill([]); return
        n = len(m["candidates"])
        self.results_title.setText("3. Pick one of %d pictures" % n if n > 1 else "3. One picture was found" if n else "No pictures to show")
        asked = "Searched for: %s." % ", ".join(m["queries"]) if m["queries"] else ""
        idea = "Idea: %s." % m["show"].rstrip(".") if m["show"] else ""
        if not n and not m["problems"]: asked += " Nothing was found. Try fewer words, other words or another library."
        self.results_note.setText(" ".join(x for x in (idea, asked, *m.get("notes", ())) if x)); self.results_note.setVisible(bool(self.results_note.text()))
        for x in m["problems"]: self.problems.layout().addWidget(w.label(x))
        if m["problems"] and not n: self.problems.layout().addWidget(w.label("So this does not mean that there are no pictures. You can search again.", size="small"))
        self.problem_box.setVisible(bool(m["problems"]))
        self.grid.fill([self._card(c) for c in m["candidates"][:self.shown]])
        self.more.setVisible(n > self.shown)

    def _more(self):
        self.shown += PAGE; self._fill_results()

    def _card(self, c):
        meaning, name = pc.licence_words(c, self.licences)
        title = c["title"] if len(c["title"]) <= 110 else c["title"][:107].rstrip() + "..."
        card = w.Box("card", pad=12, spacing=6)
        card.add(Picture(self.loader, self.colors, pc.picture_file(self.edit, c), 150, "Preview of " + title),
                 w.label(title, h=3), w.label("%s. %s" % ("By " + c["by"] if c["by"] else "Maker not named", pc.LIBRARY_NAMES[c["source"]]), tone="dim", size="small"),
                 w.label("%s (%s)" % (meaning, name), size="small"))
        for x in c["warnings"]: card.add(w.label(x, tone="warn", size="small"))
        why = pc.not_usable(c, self.licences)
        if why: card.add(w.label(why, tone="warn", size="small"))
        card.lay.addStretch(1)
        use = w.button("Use this picture", small=True, on=lambda: self.use(c)); use.setAccessibleName("Use this picture: " + title); use.setEnabled(not why)
        page = w.button("Open its page", "quiet", small=True, on=lambda: self.services.open_link(c["page"])); page.setAccessibleName("Open the page of " + title)
        if not c["page"]: page.hide()
        card.add(w.flow(use, page, spacing=4)); card.setMinimumWidth(230)
        card.candidate, card.use, card.page = c, use, page
        return card

    # ---------------------------------------------------------------- choosing one
    def use(self, c, moment=None):
        moment = moment or self.moment
        if moment is None: return False
        t0, t1 = moment
        take = pc.to_take(self.pieces, t0), pc.to_take(self.pieces, t1, end=True)
        done, row = self._try(self.choices.add, t0, t1, " ".join(self.lines[i].text for i in self._rows_of(t0, t1)), c, take)
        row = row or self.choices.at(t0, t1)
        if row is None or row["candidate"]["id"] != c["id"]: return False
        self.typed = False
        self.moment, self.row, self.another = (t0, t1), row, False
        self._everything(); self._reveal(self.right)
        return done

    def choose_another(self):
        self.another = True; self._show_right(); self._fill_results(); self.words.setFocus()

    def _keep_it(self):
        self.another = False; self._show_right(); self._fill_results()

    def _pick_picture(self):
        return QFileDialog.getOpenFileName(self, "Pick a picture", "", "Pictures (*.jpg *.jpeg *.png *.webp *.tif *.tiff)")[0]

    def choose_own(self):
        path = self.pick_picture()
        if path: self._own_file(path)

    def _own_file(self, path):
        self.own_path = path
        self.own_name.setText(os.path.basename(path) if path else "A .jpg, .png, .webp or .tif file.")
        self.own_picture.setVisible(bool(path)); self.own_picture.show_file(path)
        self._update()

    def _fill_licences(self):
        self.licence.blockSignals(True); self.licence.clear(); self.licence.addItem("Choose its license", None)
        for key, x in self.licences.items():
            if x.get("pictures") and key not in ("own", "permission"):
                self.licence.addItem(pc.text(x.get("name")) + (" (share-alike)" if x.get("share_alike") else ""), key)
        self.licence.blockSignals(False)

    def use_own(self):
        self._update()
        if not self.own_use.isEnabled(): return
        path, moment, choices, edit = self.own_path, self.moment, self.choices, self.edit
        answer, by, credit = self.answer.currentData(), self.own_by.text(), self.own_credit.text()
        licence = self.licences.get(self.licence.currentData()) if answer == "free" else None
        line, take = " ".join(self.lines[i].text for i in self._rows_of(*moment)), (pc.to_take(self.pieces, moment[0]), pc.to_take(self.pieces, moment[1], end=True))

        def copy():
            _, wide, high = read_picture(path)
            return pc.own_picture(edit, path, (wide, high), answer, by, credit, licence)

        def done(c, problem):
            if problem: self._say(problem, "bad"); return
            if edit != self.edit:                                        # another version is open now: it still goes where it was meant
                self._try(choices.add, *moment, line, c, take); return
            if self.use(c, moment): self._own_file(""); self.answer.setCurrentIndex(0); self.own_credit.clear()
        self.work = w.Work(copy, self)
        self.work.done.connect(done); self.work.finished.connect(self._copied)
        self.work.start(); self._update()

    def _copied(self):
        work, self.work = self.work, None
        if work is not None: work.deleteLater()
        self._update()

    # ---------------------------------------------------------------- how it looks
    def _look(self, **what):
        if self.row is None: return
        self._try(self.choices.change, self.row, **what)
        self._show_look(); self._fill_list()

    def _show_look(self):
        row = self.row
        if row is None: return
        c, shape = row["candidate"], self.shape.value()
        meaning, name = pc.licence_words(c, self.licences)
        self.look_title.setText(c["title"])
        self.look_from.setText("%s%s. %s (%s)" % ("By %s. " % c["by"] if c["by"] else "", pc.LIBRARY_NAMES[c["source"]], meaning, name))
        self.look_warn.setText(" ".join(c["warnings"])); self.look_warn.setVisible(bool(c["warnings"]))
        self.layout_seg.set(row["layout"]); self.motion_seg.set(row["motion"])
        path = pc.picture_file(self.edit, c)
        if self.focus.path != path or self.preview.picture is None:
            self.focus.show_file(path); self.preview.set_picture(self.focus.image)
        self.focus.set_focus_point(row["focus"])
        moves = row["motion"] != "still"
        self.focus.setEnabled(moves); self.play.setEnabled(moves)
        self.focus_note.setText("Click the spot in the picture that the movement goes %s." % ("to" if row["motion"] == "in" else "out from") if moves else
                                "Nothing moves, so there is no spot to choose.")
        self.preview.show_look(row["layout"], row["motion"], row["focus"], self.choices.corner, shape == "9x16", row["t1"] - row["t0"])
        self.look_times.setText("%s." % pc.span(row["t0"], row["t1"]))
        stop, after = self.choices.room(row, pc.end_of(self.lines, self.pieces)); long = row["t1"] - row["t0"]
        most = max(long, int((stop - row["t0"]) * 10 + 1e-6) / 10)
        self.stay.blockSignals(True); self.stay.setRange(pc.LEAST, most); self.stay.setValue(long); self.stay.blockSignals(False)
        self.shorter.setEnabled(long > pc.LEAST + 0.01); self.longer.setEnabled(long < most - 0.01)
        self.stay_most.setText("From %g to %.1f seconds, %s." % (pc.LEAST, most, "until the next picture" if after else "until the end of the video"))
        for (edge, way), b in self.edges.items(): b.setEnabled(self.choices.moved(row, self.lines, edge, way) is not None)
        self._ask_frame()

    def _ask_frame(self):
        file = ((self.entry.get("videos") or {}).get(self.shape.value()) or {}).get("file")
        path = self.project.path(file) if file else ""
        if self.services.fake or self.entry.get("stand_in") or not os.path.isfile(path): self.frame_key = None; self.preview.set_frame(None); return
        key = (path, round(self.row["t0"], 1))
        if key == getattr(self, "frame_key", None): return
        self.frame_key = key; self.preview.set_frame(None)
        self.frames.ask(path, self.row["t0"])

    def _frame_here(self, key, image):
        if key == getattr(self, "frame_key", None): self.preview.set_frame(image)

    def _picture_here(self, path, image):
        if self.row is not None and path == self.focus.path: self.preview.set_picture(image)
        if path == self.own_path: QTimer.singleShot(0, self, self._update)

    def _play_or_stop(self):
        self.preview.set_playing(not self.preview.playing)
        self.play.setText("Stop the movement" if self.preview.playing else "Play the movement")

    def move_edge(self, edge, way):
        spot = self.choices.moved(self.row, self.lines, edge, way) if self.row else None
        if spot is None: return
        self._retime(*spot, **({"seconds_set": False} if edge == "end" else {}))

    def set_seconds(self, seconds):
        """From the same start, so many seconds. The words need not end with it."""
        if self.row is None: return
        stop, _ = self.choices.room(self.row, pc.end_of(self.lines, self.pieces))
        self._retime(self.row["t0"], min(self.row["t0"] + max(pc.LEAST, seconds), stop), seconds_set=True)

    def _retime(self, t0, t1, **more):
        self._try(self.choices.change, self.row, **more, t0=round(t0, 3), t1=round(t1, 3), take0=pc.to_take(self.pieces, t0), take1=pc.to_take(self.pieces, t1, end=True),
                  line=" ".join(self.lines[i].text for i in self._rows_of(t0, t1)))
        self.moment = self.row["t0"], self.row["t1"]
        rows = self._rows_of(t0, t1)
        if rows: self.talk.choose(rows[0], rows[-1])
        self._marks(); self._show_moment(); self._show_look(); self._fill_list(); self._update()

    # ---------------------------------------------------------------- all that was chosen
    def _fill_list(self):
        rows = self.choices.approved
        w.clear_layout(self.list_rows.layout())
        self.list_title.setText("Your pictures" + (" (%d)" % len(rows) if rows else ""))
        if not rows: self.list_rows.layout().addWidget(w.label("None yet. Pictures you choose are listed here.", tone="dim", size="small"))
        for row in rows:
            what = "%s, %s" % (dict(pc.LAYOUTS)[row["layout"]], dict(pc.MOTIONS)[row["motion"]].lower())
            title = row["candidate"]["title"]
            change = w.button("Change look or time", small=True, on=lambda r=row: self._go_to(r["t0"], r["t1"])); change.setAccessibleName("Change look or time: " + title)
            remove = w.button("Remove", small=True, on=lambda r=row: self.remove(r)); remove.setAccessibleName("Remove " + title)
            self.list_rows.layout().addWidget(w.row((w.col(w.label(title), w.label("%s, %s. %s" % (pc.span(row["t0"], row["t1"]), pc.long_words(row["t1"] - row["t0"]), what), tone="dim", size="small"), spacing=0), 1),
                                                    change, remove))
        gone = self.choices.removed
        self.put_back_row.setVisible(bool(gone))
        if gone: self.put_back_text.setText('You removed "%s" at %s.' % (gone[-1]["candidate"]["title"], pc.span(gone[-1]["t0"], gone[-1]["t1"])))
        self.corner_row.setVisible(any(r["layout"] != "full" for r in rows))
        self.without.setVisible(self._with_pictures())
        self._update()

    def _corner(self, side):
        self._try(self.choices.set_corner, side)
        if self.row is not None: self._show_look()

    def remove(self, row):
        if row is None: return
        self._try(self.choices.remove, row)
        if row is self.row: self.row, self.another = None, False
        self._everything()

    def put_back(self):
        done, row = self._try(self.choices.put_back)
        if row is not None: self._go_to(row["t0"], row["t1"])
        self._everything()

    # ---------------------------------------------------------------- from another version
    def _fill_bring(self):
        for b in getattr(self, "bring_buttons", []): b.hide(); self.helpers.layout().removeWidget(b); b.deleteLater()
        self.bring_buttons = []
        for e in pc.versions_with_pictures(self.project, self.folder)[:3]:
            b = w.button("Bring over from " + versions.label(e["folder"]), on=lambda e=e: self.bring_over(e), name="bring_" + e["folder"])
            self.helpers.layout().addWidget(b); b.show(); self.bring_buttons.append(b)
        self.bring_count = len(self.bring_buttons)

    def bring_over(self, source):
        done, got = self._try(pc.bring_over, self.choices, self.project, source)
        self.row = self.moment = None; self.another = False
        self.talk.blockSignals(True); self.talk.clearSelection(); self.talk.blockSignals(False)
        self.corner.set(self.choices.corner)
        self._everything()
        if not done: return
        placed, left = got
        words = "%s from %s %s in place." % ("1 picture" if placed == 1 else "%d pictures" % placed, versions.label(source["folder"]), "is" if placed == 1 else "are")
        if left: words += "\nNot placed:\n" + "\n".join(left)
        self._say(words, "warn" if left else "ok")

    # ---------------------------------------------------------------- the video
    def _make_problem(self):
        return self._busy() if self.choices.approved else "Choose at least one picture first."

    def make_video(self, shapes=None):
        self._update()
        if not self.make.isEnabled() or not self._try(self.choices.save)[0]: return
        params = {"edit": self.folder, "shapes": [s for s in self.entry["videos"] if not shapes or s in shapes]}
        if self.with_music.isChecked() and mc.has_music(self.edit): params["music"] = True
        self._start("broll_apply", params, "Making %s with pictures" % versions.label(self.folder))

    def _with_pictures(self):
        return any(str(v).startswith("broll") for v in (self.entry.get("accepted") or {}).values())

    def use_without(self):
        """Back to the video without pictures. One that had music too goes to music alone, when that video was made from
        the choices of now; a shape that has no pictures stays as it is."""
        plain, self.made_warnings = [], []
        try:
            for shape, v in (self.entry.get("videos") or {}).items():
                was = str((self.entry.get("accepted") or {}).get(shape) or "")
                if not was.startswith("broll"): continue
                music = was == "broll_music" and up_to_date(self.edit, os.path.splitext(os.path.basename(v["file"]))[0], "music")
                if was == "broll_music" and not music: plain.append(SHAPE_SHORT.get(shape, shape))
                self.project.accept(self.folder, shape, "music" if music else "plain")
        except Exception as e:
            self._say("The video could not be switched. %s" % e, "bad"); return
        self.entry = self.project.edit(self.folder) or self.entry
        if plain: self.win.say("There is no video yet with your music alone. Open Music to make it.", "warn")
        self.made.emit(self.folder)

    # ---------------------------------------------------------------- jobs
    def _start(self, kind, params, title):
        try: job = self.services.start_job(kind, params, self.project.folder)
        except Exception as e: self._say("Could not start this job. %s" % e, "warn"); return
        self.job, self.doing = job, {"kind": kind, "params": params, "title": title, "project": self.project, "folder": self.folder,
                               "moment": self.moment, "words": self.words.text()}
        self._say("")
        self.view.title.setText(title); self.view.show(); self.view.watch(job)
        self.content.setVisible(kind != "broll_apply")           # what is being laid cannot be changed under way
        self.frames.stop()
        self.win.job_started(self.room, job)
        self._update(); self._reveal(self.view)

    def _again(self):
        d = self.doing
        if d.get("kind") == "broll_apply": self.make_video(d["params"]["shapes"])
        elif d: self._start(d["kind"], d["params"], d["title"])

    def _view_away(self):
        self.view.reset(); self.view.hide()
        self.content.setVisible(bool(self.video)); self._update()

    def _ended(self, status, _reason, result):
        d, job, result = self.doing, self.job, result or {}
        d["project"].record_job(job.id, d["kind"], status)
        self.win.job_ended(self.room, job, status)
        if status != "done":
            self.stopped.emit()
            self.content.setVisible(True); self._update()
            self.view.kept_text.setText("Your choices and your finished video are as they were.")
            if status == "cancelled": self.view.end_text.setText("Your choices are kept.")
            self._reveal(self.view); return
        warned = self.view.warnings()
        self._view_away()
        if d["kind"] == "broll_apply": self._video_made(d, result, warned)
        else: self._searched(d, result)

    def _searched(self, d, result):
        if result.get("sent") is False:
            self._say("Your captions were sent to your AI. The search words were not sent, so nothing was searched." if result.get("captions_sent") else
                      "Nothing was sent, so nothing was looked for."); return
        self._load_found()
        words = self.words.text() != d["words"]                  # typed while the search ran: they stay
        if d["kind"] == "broll_search" and self.moment != d["moment"]:
            self._fill_results()
            m = next((m for m in self.found if pc.same_moment(m, d["params"]["t0"], d["params"]["t1"])), None)
            when = pc.span(d["params"]["t0"], d["params"]["t1"])
            self._say("The search ended without a list. Search again." if m is None else "The search for %s ended without pictures." % when if not m["candidates"] else
                      "The pictures for %s are here. Press %s under your talk to see them." % (when, when), "ok" if m and m["candidates"] else "warn"); return
        self.typed = self.typed and words
        if d["kind"] == "broll_search":
            self._go_to(d["params"]["t0"], d["params"]["t1"], quiet=True)
            self.another = self.row is not None
            self._show_right(); self._fill_results()
            if self._found_here() is None: self._say("The search ended without a list. Search again.", "warn")
            else: self._reveal(self.results)
            return
        n = sum(1 for m in self.found if m["candidates"])
        self._say("Your AI had no idea for this talk that could be used." if not self.found else
                  "%s with pictures to look at. Nothing is used until you pick it." % ("There is 1 moment" if n == 1 else "There are %d moments" % n), "ok" if n else "warn")
        self._everything()
        first = next((m for m in self.found if m["candidates"] and self.choices.clash(m["t0"], m["t1"]) is None), None)
        if first and not words and self.moment == d["moment"]: self._go_to(first["t0"], first["t1"], quiet=True)

    def _video_made(self, d, result, warned):
        videos, variant, each = result.get("videos") or {}, result.get("variant") or "broll", result.get("variants") or {}
        self.made_warnings = warned + [x for x in map(pc.text, result.get("warnings") or []) if x and x not in warned]
        try:
            for shape in videos: d["project"].accept(d["folder"], shape, each.get(shape) or variant)
        except Exception as e:
            self._say("The video was made, but the Studio could not switch to it. %s" % e, "bad"); self.stopped.emit(); return
        self.entry = d["project"].edit(d["folder"]) or self.entry
        self._fill_list()
        self.made.emit(d["folder"])
