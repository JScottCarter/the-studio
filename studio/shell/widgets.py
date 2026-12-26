"""Small building blocks every screen uses. SPDX-License-Identifier: GPL-3.0-or-later

They carry style names (properties) that shell/theme.py turns into colours, so a screen never names a colour.
"""
import html
import re

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, QSize, Qt, QThread, Signal
from PySide6.QtGui import QPainter
from PySide6.QtGui import Qt as Gui
from PySide6.QtWidgets import (QApplication, QBoxLayout, QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
                                QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)


def restyle(w):
    """Apply the style sheet again after a property changed."""
    w.style().unpolish(w); w.style().polish(w); w.update()


def label(text="", h=None, tone=None, size=None, wrap=True):
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    lab.setTextFormat(Qt.PlainText)
    if h: lab.setProperty("h", str(h))
    if tone: lab.setProperty("tone", tone)
    if size: lab.setProperty("size", size)
    if wrap: lab.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return lab


class OneLine(QLabel):
    """A line that ends in "…" where there is no room for all of it. The whole text shows under the mouse."""

    def __init__(self, text=""):
        super().__init__(text); self.setTextFormat(Qt.PlainText)

    def minimumSizeHint(self): return QSize(48, super().minimumSizeHint().height())

    def shown(self): return self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.contentsRect().width())

    def paintEvent(self, event):
        text = self.shown(); self.setToolTip(plain_tip(self.text()) if text != self.text() else "")
        paint = QPainter(self); paint.setPen(self.palette().color(self.foregroundRole()))
        paint.drawText(self.contentsRect(), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, text)


def plain_tip(text):
    """Words from a file, a script or a person, for a tooltip or a question box: Qt reads those as HTML when they look like it."""
    return "<span>" + html.escape(text) + "</span>" if Gui.mightBeRichText(text) else text


def path_words(path):
    """A path as a label shows it. Qt does not go on to a new line inside C:\\one\\two, so one long folder made the whole
    page too wide. An unseen mark after each slash and underscore lets it. Only for showing: never hand this text to a file."""
    return re.sub(r"([\\/_])(?=.)", "\\1\u200b", str(path))


def button(text, kind=None, on=None, small=False, name=None):
    b = QPushButton(text)
    if kind: b.setProperty("kind", kind)
    if small: b.setProperty("small", "true")
    if name: b.setObjectName(name)
    if on: b.clicked.connect(lambda _=False: on())
    b.setCursor(Qt.PointingHandCursor)
    b.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return b


def set_kind(b, kind):
    b.setProperty("kind", kind or ""); restyle(b)


class Pill(QLabel):
    """A state: a word plus a colour. kind: plain (idle), work, ok (finished), warn (needs you), bad (failed)."""

    def __init__(self, text="", kind="plain"):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.set(text, kind)

    def set(self, text, kind="plain"):
        self.word = text
        self.setText("●  " + text)
        self.setProperty("pill", kind); restyle(self)


def row(*items, spacing=8, margins=(0, 0, 0, 0)):
    """A row of widgets. The text "stretch" puts the spare room there."""
    w = QWidget(); lay = QHBoxLayout(w)
    lay.setContentsMargins(*margins); lay.setSpacing(spacing)
    for it in items:
        if it == "stretch": lay.addStretch(1)
        elif isinstance(it, tuple): lay.addWidget(it[0], it[1])
        else: lay.addWidget(it)
    return w


def col(*items, spacing=8, margins=(0, 0, 0, 0)):
    w = QWidget(); lay = QVBoxLayout(w)
    lay.setContentsMargins(*margins); lay.setSpacing(spacing)
    for it in items:
        if it == "stretch": lay.addStretch(1)
        else: lay.addWidget(it)
    return w


class _Flow(QLayout):
    """Left to right, and on to the next line when the room is used up."""

    def __init__(self, parent, spacing):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(0, 0, 0, 0); self.setSpacing(spacing)

    def addItem(self, item): self._items.append(item)
    def count(self): return len(self._items)
    def itemAt(self, i): return self._items[i] if 0 <= i < len(self._items) else None
    def takeAt(self, i): return self._items.pop(i) if 0 <= i < len(self._items) else None
    def expandingDirections(self): return Qt.Orientation(0)
    def hasHeightForWidth(self): return True
    def heightForWidth(self, width): return self._place(QRect(0, 0, width, 0), False)
    def setGeometry(self, rect): super().setGeometry(rect); self._place(rect, True)
    def minimumSize(self): return max((i.minimumSize() for i in self._items), key=lambda s: s.width(), default=QSize())
    def sizeHint(self): return self.minimumSize()

    def _place(self, rect, move):
        x, y, high = rect.x(), rect.y(), 0
        for item in self._items:
            if item.isEmpty(): continue                               # hidden
            size = item.sizeHint()
            if x > rect.x() and x + size.width() > rect.right() + 1: x, y, high = rect.x(), y + high + self.spacing(), 0
            if move: item.setGeometry(QRect(QPoint(x, y), size))
            x, high = x + size.width() + self.spacing(), max(high, size.height())
        return y + high - rect.y()


class CardGrid(QWidget):
    """Cards in rows of `most`, or fewer where the window has no room for that many."""

    def __init__(self, most=3, spacing=16):
        super().__init__()
        self.most, self.cards, self.across = most, [], 0
        self.lay = QGridLayout(self); self.lay.setContentsMargins(0, 0, 0, 0); self.lay.setSpacing(spacing)

    def fill(self, cards):
        clear_layout(self.lay)
        self.cards, self.across = list(cards), 0
        self._lay_out()

    def minimumSizeHint(self):
        # A card's own least width counts too, which its hint does not know of: without it the cards lay over each other.
        return QSize(max((max(c.minimumWidth(), c.minimumSizeHint().width()) for c in self.cards), default=0), 0)     # no height: see SideBySide

    def resizeEvent(self, event):
        self._lay_out(); super().resizeEvent(event)

    def _lay_out(self):
        gap = self.lay.spacing()
        each = self.minimumSizeHint().width() + gap
        across = max(1, min(self.most, (self.width() + gap) // each))
        if across == self.across: return
        self.across = across
        for card in self.cards: self.lay.removeWidget(card)
        for i, card in enumerate(self.cards): self.lay.addWidget(card, i // across, i % across)
        for c in range(self.most): self.lay.setColumnStretch(c, 1 if c < across else 0)


def flow(*items, spacing=8):
    """A row of buttons that goes on to a second line on a small screen, where row() would be cut off at the edge."""
    w = QWidget(); lay = _Flow(w, spacing)
    for it in items: lay.addWidget(it)
    policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum); policy.setHeightForWidth(True)
    w.setSizePolicy(policy)
    return w


def narrow(box, letters=12):
    """A list of choices that may be narrower than its longest one: a file's name there made the whole page too wide."""
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon); box.setMinimumContentsLength(letters)
    return box


class SideBySide(QWidget):
    """Two columns, or one under the other when there is no room for both."""

    def __init__(self, left, right, spacing=16):
        super().__init__()
        self.pair = left, right
        self.lay = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.lay.setContentsMargins(0, 0, 0, 0); self.lay.setSpacing(spacing)
        self.lay.addWidget(left, 1); self.lay.addWidget(right, 1)

    def minimumSizeHint(self):
        # No height: Qt asks heightForWidth() for that. Its own least height is the one at the least width, which left
        # a screen of empty space under Settings.
        return QSize(max(x.minimumSizeHint().width() for x in self.pair), 0)

    def resizeEvent(self, event):
        self._turn(); super().resizeEvent(event)

    def event(self, event):
        if event.type() == QEvent.LayoutRequest: self._turn()       # what is inside changed: it may need more room now
        return super().event(event)

    def _turn(self):
        need = sum(x.minimumSizeHint().width() for x in self.pair) + self.lay.spacing()
        way = QBoxLayout.LeftToRight if self.width() >= need else QBoxLayout.TopToBottom
        if way != self.lay.direction(): self.lay.setDirection(way)


def fit_dialog(dialog, width, height):
    """Open at this size, or at what the screen has room for beside its taskbar and the window's own frame."""
    room = (dialog.screen() or QApplication.primaryScreen()).availableGeometry()
    width, height = min(width, room.width() - 32), min(height, room.height() - 64)
    dialog.resize(width, height)
    dialog.move(room.x() + (room.width() - width) // 2, room.y() + max(0, (room.height() - height - 40) // 2))


class Box(QFrame):
    """A framed area with a column inside: a card, a banner, a yes box or a picture place."""

    def __init__(self, style="card", value="true", spacing=8, pad=16):
        super().__init__()
        self.setProperty(style, value)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(pad, pad, pad, pad); self.lay.setSpacing(spacing)

    def add(self, *widgets):
        for w in widgets: self.lay.addWidget(w)
        return widgets[0] if widgets else None

    def set_style(self, style, value):
        self.setProperty(style, value); restyle(self)

    def clear(self):
        clear_layout(self.lay)


def card(*widgets, spacing=8):
    c = Box("card", spacing=spacing); c.add(*widgets); return c


def banner(kind="plain", *widgets):
    b = Box("banner", kind, pad=12); b.add(*widgets); return b


def picture_place(text, height=150):
    """Where a picture or a player will be. Says what it is, in words."""
    p = Box("ph", pad=8)
    lab = label(text); lab.setAlignment(Qt.AlignCenter)
    p.add(lab); p.setMinimumHeight(height)
    return p


def rule():
    r = QFrame(); r.setProperty("rule", "true"); return r


def clear_layout(lay):
    """Take everything out. Each widget is hidden first: Qt shows a newly added one a moment later, and one that has
    lost its parent by then would open as a window of its own."""
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None: w.hide(); w.setParent(None); w.deleteLater()
        elif item.layout() is not None: clear_layout(item.layout())


class Choice(QPushButton):
    """A big pick: a bold line and a quiet line under it. Checkable; put several in a ChoiceGroup."""

    def __init__(self, title, sub="", value=None):
        super().__init__()
        self.value = value
        self.setProperty("choice", "true"); self.setCheckable(True); self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self); lay.setContentsMargins(12, 12, 12, 12); lay.setSpacing(2)
        self.title = label(title, h=3); self.sub = label(sub, tone="dim", size="small")
        for lab in (self.title, self.sub):
            lab.setAttribute(Qt.WA_TransparentForMouseEvents); lay.addWidget(lab)
        lay.addStretch(1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.setAccessibleName(title)

    def set_text(self, title=None, sub=None):
        if title is not None: self.title.setText(title); self.setAccessibleName(title)
        if sub is not None: self.sub.setText(sub)
        self.updateGeometry()

    def sizeHint(self):
        return self.layout().sizeHint().expandedTo(self.minimumSize())

    def minimumSizeHint(self):
        return self.layout().minimumSize()

    def hasHeightForWidth(self): return True
    def heightForWidth(self, w): return self.layout().heightForWidth(w) if self.layout().hasHeightForWidth() else self.sizeHint().height()


class ChoiceGroup(QWidget):
    """Choices side by side. One at a time, or any number (exclusive=False)."""
    changed = Signal(object)

    def __init__(self, options, exclusive=True, columns=3):
        super().__init__()
        lay = QGridLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(12)
        self.group = QButtonGroup(self); self.group.setExclusive(exclusive)
        self.buttons = {}
        for i, (value, title, sub) in enumerate(options):
            b = Choice(title, sub, value)
            self.group.addButton(b); self.buttons[value] = b
            lay.addWidget(b, i // columns, i % columns)
            b.clicked.connect(lambda _=False, v=value: self.changed.emit(v))
        for c in range(min(columns, max(1, len(options)))): lay.setColumnStretch(c, 1)

    def value(self):
        for v, b in self.buttons.items():
            if b.isChecked(): return v
        return None

    def values(self):
        return [v for v, b in self.buttons.items() if b.isChecked()]

    def set(self, value):
        many = value if isinstance(value, (list, tuple, set)) else [value]
        old = self.group.exclusive()
        self.group.setExclusive(False)
        for v, b in self.buttons.items(): b.setChecked(v in many)
        self.group.setExclusive(old)


class Seg(QWidget):
    """A few short options in one strip, one of them on (Yes / No, Dark / Light)."""
    changed = Signal(object)

    def __init__(self, options, value=None, tabs=False):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        self.group = QButtonGroup(self); self.group.setExclusive(True)
        self.buttons = {}
        for v, text in options:
            b = QPushButton(text); b.setCheckable(True); b.setProperty("seg", "true"); b.setCursor(Qt.PointingHandCursor)
            if tabs: b.setProperty("tab", "true")
            b.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            self.group.addButton(b); self.buttons[v] = b; lay.addWidget(b)
            b.clicked.connect(lambda _=False, v=v: self.changed.emit(v))
        lay.addStretch(1)
        if value is not None or options: self.set(value if value in self.buttons else options[0][0])

    def value(self):
        for v, b in self.buttons.items():
            if b.isChecked(): return v
        return None

    def set(self, value):
        if value in self.buttons: self.buttons[value].setChecked(True)


def turning_setrow(text, sub, control):
    """The same for a wide control: it goes under the words when there is no room beside them."""
    pair = SideBySide(setrow(text, sub, col()), control); pair.lay.setStretch(1, 0)
    return pair


def setrow(text, sub, control):
    """One setting: what it is on the left, its control on the right."""
    left = col(label(text), spacing=2) if not sub else col(label(text), label(sub, tone="dim", size="small"), spacing=2)
    w = row((left, 1), control, spacing=16, margins=(0, 8, 0, 8))
    w.control = control
    return w


def scroll_page(inner, max_width=1180):
    """A page that scrolls when the window is short. `inner` keeps to the mockup's width."""
    inner.setMaximumWidth(max_width)
    holder = QWidget(); holder.setObjectName("page")
    lay = QHBoxLayout(holder); lay.setContentsMargins(24, 24, 24, 24)
    lay.addWidget(inner, 1); lay.addStretch(0)
    area = QScrollArea(); area.setWidgetResizable(True); area.setWidget(holder)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)     # never cut a button off without a way to reach it
    area.setFrameShape(QFrame.NoFrame)
    return area


def page_column(*widgets, spacing=16):
    w = QWidget(); lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(spacing)
    for it in widgets:
        if it == "stretch": lay.addStretch(1)
        else: lay.addWidget(it)
    return w


def clock(seconds):
    seconds = int(round(seconds or 0))
    return "%d:%02d" % (seconds // 60, seconds % 60)


def time_left(seconds):
    """"about 6 minutes left". Never a promise: always "about"."""
    if seconds is None or seconds < 0: return ""
    if seconds < 50: return "Less than a minute left"
    minutes = max(1, round(seconds / 60))
    return "About %d minute%s left" % (minutes, "" if minutes == 1 else "s")


def size_words(n_bytes):
    gb = n_bytes / 1000 ** 3
    return "%.1f GB" % gb if gb >= 1 else "%d MB" % round(n_bytes / 1000 ** 2)


class Work(QThread):
    """Run one function off the window's thread. `done` carries (result, error sentence or "")."""
    done = Signal(object, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def wait_at_quit(self, most=10000):
        """For short work that nothing else waits for: a thread that still runs when the window goes ends the Studio with a fault."""
        self._most = most
        QCoreApplication.instance().aboutToQuit.connect(self._see_out)
        return self

    def _see_out(self): self.wait(self._most)

    def run(self):
        try: self.done.emit(self._fn(), "")
        except Exception as e: self.done.emit(None, str(e) or e.__class__.__name__)
