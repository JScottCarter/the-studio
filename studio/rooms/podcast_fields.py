"""The podcast page's number, list and text fields. SPDX-License-Identifier: GPL-3.0-or-later"""
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QTextCursor, QValidator
from PySide6.QtWidgets import QPlainTextEdit, QSpinBox


class Calm(QObject):
    """The wheel scrolls the page. A number or a list it passes over keeps its value until it is clicked."""

    def eventFilter(self, thing, event):
        if event.type() == QEvent.Wheel and not thing.hasFocus():
            event.ignore()
            return True
        return False


def calm(*controls):
    for c in controls:
        c.setFocusPolicy(Qt.StrongFocus)
        c.installEventFilter(Calm(c))
    return controls[0] if controls else None


class Hundredths(QSpinBox):
    """Seconds with two decimals, kept as a whole number so that it looks and steps like the other numbers here."""

    def __init__(self, high, name):
        super().__init__()
        self.setRange(0, high); self.setSingleStep(5); self.setSuffix(" s"); self.setObjectName(name); self.setMinimumWidth(120)
        calm(self)

    def textFromValue(self, v): return "%.2f" % (v / 100)

    def valueFromText(self, text):
        try: return round(float(text.replace("s", "").replace(",", ".").strip()) * 100)
        except ValueError: return self.value()

    def validate(self, text, at):
        left = text.replace("s", "").replace(",", ".").strip()
        if left.strip(".") == "": return QValidator.Intermediate, text, at
        try: return (QValidator.Acceptable if 0 <= float(left) * 100 <= self.maximum() else QValidator.Invalid), text, at
        except ValueError: return QValidator.Invalid, text, at


class Words(QPlainTextEdit):
    """Several lines of text that say when the person has gone on to something else."""
    editingFinished = Signal()
    MOST = 20000                                          # letters: as many as the job takes

    def __init__(self):
        super().__init__(); self.textChanged.connect(self._cut)

    def _cut(self):
        if len(self.toPlainText()) > self.MOST: self.setPlainText(self.toPlainText()[:self.MOST]); self.moveCursor(QTextCursor.End)

    def focusOutEvent(self, event):
        super().focusOutEvent(event); self.editingFinished.emit()
