"""Windows that cover whole screens: black, or lit. SPDX-License-Identifier: GPL-3.0-or-later

A bright monitor lights a face from below and shows up in glass behind the person. During a take the screens go black, or
become a soft light. The windows lie under the words and the recording window and never
take the keyboard. A click on them does nothing: it must not reach a program that nobody can see.
"""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from . import screen_light as light

WHITE = (light.WHITE,) * light.COUNT


class Cover(QWidget):
    """One screen. With `stop`, it is on top of everything for a test: Esc or a click calls it."""

    def __init__(self, screen, stop=None, parent=None):
        flags = Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        if stop is None: flags |= Qt.Tool | Qt.WindowDoesNotAcceptFocus
        super().__init__(parent, flags)
        self.stop = stop
        self.levels, self.tints, self.message = light.BLACK, WHITE, ""
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        if stop is None: self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.BlankCursor)
        self.setWindowTitle("Studio | Light")
        self.setScreen(screen)
        self.setGeometry(screen.geometry())

    def set(self, levels, tints=WHITE, message=""):
        new = tuple(levels), tuple(tints), message
        if new == (self.levels, self.tints, self.message): return
        self.levels, self.tints, self.message = new
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        w, h = self.width(), self.height()
        for i, level in enumerate(self.levels):
            if not level: continue
            row, column = divmod(i, light.COLUMNS)
            x, y = column * w // light.COLUMNS, row * h // light.ROWS
            p.fillRect(x, y, (column + 1) * w // light.COLUMNS - x, (row + 1) * h // light.ROWS - y,
                       QColor(*light.color_of(level, self.tints[i])))
        if self.message:
            font = p.font(); font.setPixelSize(22); p.setFont(font)
            area = self.rect().adjusted(24, 24, -24, -24)
            box = p.boundingRect(area, Qt.AlignTop | Qt.AlignHCenter | Qt.TextWordWrap, self.message).adjusted(-16, -8, 16, 8)
            p.fillRect(box, QColor(24, 24, 24))                          # small and dark: it must not light the face
            p.setPen(QColor(150, 150, 150))
            p.drawText(area, Qt.AlignTop | Qt.AlignHCenter | Qt.TextWordWrap, self.message)

    def keyPressEvent(self, event):
        if self.stop and event.key() == Qt.Key_Escape: self.stop()
        else: super().keyPressEvent(event)

    def mousePressEvent(self, _):
        if self.stop: self.stop()

    def closeEvent(self, event):
        if self.stop: event.ignore(); self.stop()                       # Alt+F4 ends the test, which then puts it away
        else: super().closeEvent(event)


class Backdrop(QObject):
    """Shows and takes away the covers of a take."""
    screens_changed = Signal()                                          # one came or went

    def __init__(self, parent=None):
        super().__init__(parent)
        self.covers, self.shown = [], None
        app = QGuiApplication.instance()
        for signal in (app.screenAdded, app.screenRemoved): signal.connect(self._screens)
        self.keep = ()

    def _screens(self, _): self.screens_changed.emit()                  # a method, so that Qt lets go of it with this object

    def show(self, places, keep=()):
        """`places` is [(screen, (its six levels, their colors))]. `keep` stays above."""
        self.keep, wanted = keep, self._shape([s for s, _ in places])
        if wanted != self.shown:
            # A cover whose screen is as it was stays, or that screen would flash up in the middle of a take.
            old = dict(zip(self.shown or [], self.covers))
            self.covers = [old.pop(shape, None) or Cover(s) for shape, (s, _) in zip(wanted, places)]
            for cover in old.values(): cover.hide(); cover.deleteLater()
            self.shown = wanted
            for cover, (_, light_of) in zip(self.covers, places): cover.set(*light_of)
            active = QApplication.activeWindow()
            for cover in self.covers: cover.show()
            # The keys of a take must keep working. A system may hand a cover the keyboard, and only tells us later,
            # so ask for it back every time.
            if active is not None: active.activateWindow()
        else:
            for cover, (_, light_of) in zip(self.covers, places): cover.set(*light_of, cover.message)
        for window in keep:
            if window is not None and window.isVisible(): window.raise_()

    @staticmethod
    def _shape(screens): return [(s.name(), tuple(s.geometry().getRect()), s.devicePixelRatio()) for s in screens]

    def stale(self, screens, words=None):
        """Other screens have to be covered, or one changed its size, or the words have another window than before."""
        return bool(self.covers) and (self._shape(screens) != self.shown
                                      or words is not None and not any(words is window for window in self.keep))

    def say(self, text):
        for cover in self.covers: cover.set(cover.levels, cover.tints, text)

    def _drop(self):
        for cover in self.covers: cover.hide(); cover.deleteLater()
        self.covers, self.shown = [], None

    def hide(self):
        self.keep = ()
        self._drop()
