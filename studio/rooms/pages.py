"""Several pages in one place, one in sight. SPDX-License-Identifier: GPL-3.0-or-later"""
from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget


class _Column(QVBoxLayout):
    """A page may be narrower than the room. Its height is the one at its own width, or its last lines are cut off."""

    def heightForWidth(self, width):
        page = self.parentWidget().currentWidget()
        return super().heightForWidth(min(width, page.maximumWidth()) if page else width)


class Pages(QWidget):
    """What a QStackedWidget does, but as tall as the page in front. That one takes the height of its tallest page, so a
    short page got stretched or scrolled on into nothing."""
    currentChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.pages, self.at = [], -1
        lay = _Column(self); lay.setContentsMargins(0, 0, 0, 0)

    def addWidget(self, page):
        self.pages.append(page); self.layout().addWidget(page)
        page.setVisible(self.at < 0)
        self.at = max(self.at, 0)

    def minimumSizeHint(self):
        return QSize(super().minimumSizeHint().width(), 0)          # no height: see widgets.SideBySide

    def count(self): return len(self.pages)
    def widget(self, i): return self.pages[i]
    def currentWidget(self): return self.pages[self.at] if self.pages else None

    def setCurrentWidget(self, page):
        i = self.pages.index(page)
        if i == self.at: return
        # Hidden first: with both in sight for a moment, the room would grow and shrink again.
        self.pages[self.at].hide()
        self.at = i
        page.show()
        self.currentChanged.emit(i)
