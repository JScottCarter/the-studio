"""The talk as words to pick from, by mouse or by keyboard. SPDX-License-Identifier: GPL-3.0-or-later

One read-only text, not a button for each word: an hour is about nine thousand words, and a screen reader can read a text.
"""
from bisect import bisect_right

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextEdit

from studio.shell import theme, widgets as w

NEW_LINE_AFTER = 1.5                        # seconds of silence that start a new paragraph
LONGEST = 60                                # words in a paragraph before the next sentence starts a new one


class WordView(QTextEdit):
    picked = Signal(int, int)               # first and last row; -1, -1 for none
    pressed_enter = Signal()
    pressed_space = Signal()

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setTabChangesFocus(True)
        self.setUndoRedoEnabled(False)
        self.setAccessibleName("The words of your video")
        self.setAccessibleDescription("Left and Right move by one word. Hold Shift to pick several. Enter cuts them or puts them back. "
                                      "Space plays them.")
        self.rows, self.looks, self.starts, self.ends = [], [], [], []
        self.anchor = self.focus_at = -1
        self.theme = "dark"
        self._own = False                   # the cursor is being moved by this class, not by the person

    # ---- what is shown
    def show_words(self, rows, looks, when=None):
        """`looks`: one set for each row, of "cut", "new", "back", "again" and "unsure". `when(row)`: the second to print."""
        self.when = when or (lambda row: row.t0)
        self.rows, self.looks, self.starts, self.ends = list(rows), list(looks), [], []
        self._own = True
        self.clear()
        c = QTextCursor(self.document())
        c.beginEditBlock()
        block = QTextBlockFormat(); block.setBottomMargin(8); block.setLineHeight(130, QTextBlockFormat.ProportionalHeight.value)
        c.setBlockFormat(block)
        formats, count = {}, 0
        for i, row in enumerate(self.rows):
            before = self.rows[i - 1] if i else None
            if before is None or row.t0 - before.t1 >= NEW_LINE_AFTER or (count >= LONGEST and before.text.rstrip("\"'”’").endswith((".", "!", "?"))):
                if i: c.insertBlock(block)
                c.insertText(w.clock(int(self.when(row))) + "  ", self._stamp())
                count = 0
            else:
                same = self.looks[i] == self.looks[i - 1]      # a line through several words runs on between them
                c.insertText(" ", self._format(formats, looks[i] if same else frozenset()))
            self.starts.append(c.position())
            c.insertText(row.text, self._format(formats, looks[i]))
            self.ends.append(c.position())
            count += 1
        c.endEditBlock()
        self._own = False
        self.anchor = self.focus_at = -1

    def restyle_words(self, looks):
        """New marks on the same words. The place on the page and what is picked stay."""
        changed = [i for i, (a, b) in enumerate(zip(self.looks, looks)) if a != b]
        self.looks = list(looks)
        if not changed: return
        self._own, formats = True, {}
        c = QTextCursor(self.document())
        c.beginEditBlock()
        for i in sorted({j for i in changed for j in (i, i + 1) if j < len(self.rows)}):
            if i and self.starts[i] - self.ends[i - 1] == 1:
                c.setPosition(self.ends[i - 1]); c.setPosition(self.starts[i], QTextCursor.KeepAnchor)
                c.setCharFormat(self._format(formats, looks[i] if looks[i] == looks[i - 1] else frozenset()))
            c.setPosition(self.starts[i]); c.setPosition(self.ends[i], QTextCursor.KeepAnchor)
            c.setCharFormat(self._format(formats, looks[i]))
        c.endEditBlock()
        self._own = False

    def _color(self, name):
        return QColor(theme.THEMES.get(self.theme, theme.DARK)[name])

    def _stamp(self):
        f = QTextCharFormat(); f.setForeground(self._color("dim")); f.setProperty(QTextCharFormat.FontPixelSize, 13)
        return f

    def _format(self, made, look):
        look = frozenset(look)
        if look in made: return made[look]
        f = QTextCharFormat(); f.setForeground(self._color("text"))
        if "unsure" in look: f.setUnderlineStyle(QTextCharFormat.DotLine); f.setUnderlineColor(self._color("warn"))
        if "cut" in look: f.setFontStrikeOut(True); f.setForeground(self._color("dim"))
        if "new" in look: f.setFontStrikeOut(True); f.setForeground(self._color("bad")); f.setBackground(self._soft("bad"))
        if "back" in look: f.setForeground(self._color("ok")); f.setBackground(self._soft("ok"))
        if "again" in look: f.setForeground(self._color("ok")); f.setUnderlineStyle(QTextCharFormat.SingleUnderline)
        made[look] = f
        return f

    def _soft(self, name):
        color = self._color(name); color.setAlphaF(.16)
        return color

    def set_theme(self, name):
        if name == self.theme: return
        self.theme = name
        if self.rows:
            pick = self.anchor, self.focus_at
            self.show_words(self.rows, self.looks, self.when)
            if pick[0] >= 0: self.pick(*pick)

    # ---- picking
    def picks(self):
        return (min(self.anchor, self.focus_at), max(self.anchor, self.focus_at)) if self.anchor >= 0 else (-1, -1)

    def pick(self, first, last=None):
        """Pick words by row. The second one is where the keyboard goes on from."""
        if not self.rows: return
        last = first if last is None else last
        top = len(self.rows) - 1
        self.anchor, self.focus_at = min(max(first, 0), top), min(max(last, 0), top)
        a, b = self.picks()
        c = self.textCursor()
        self._own = True
        ahead = self.focus_at >= self.anchor
        c.setPosition(self.starts[a] if ahead else self.ends[b])
        c.setPosition(self.ends[b] if ahead else self.starts[a], QTextCursor.KeepAnchor)
        self.setTextCursor(c)
        self._own = False
        self.ensureCursorVisible()
        self.picked.emit(a, b)

    def _row_at(self, position):
        i = bisect_right(self.starts, position) - 1
        return max(i, 0)

    def _from_cursor(self):
        """The person dragged or clicked: whole words, whatever part of them was touched."""
        if self._own or not self.rows: return
        c = self.textCursor()
        a, b = c.selectionStart(), c.selectionEnd()
        first = self._row_at(a)
        if b > a:
            if self.ends[first] <= a and first + 1 < len(self.rows): first += 1
            last = max(first, self._row_at(b - 1))
        else: last = first
        if c.position() < c.anchor(): first, last = last, first
        self.pick(first, last)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton: self._from_cursor()

    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)
        self._from_cursor()

    def keyPressEvent(self, event):
        key, more = event.key(), bool(event.modifiers() & Qt.ShiftModifier)
        if not self.rows or event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            super().keyPressEvent(event)
            if event.matches(QKeySequence.SelectAll): self.pick(0, len(self.rows) - 1)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter): self.pressed_enter.emit(); return
        if key == Qt.Key_Space: self.pressed_space.emit(); return
        at = self.focus_at if self.focus_at >= 0 else 0
        if key == Qt.Key_Left: to = at - 1 if self.focus_at >= 0 else 0
        elif key == Qt.Key_Right: to = at + 1 if self.focus_at >= 0 else 0
        elif key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown): to = self._line(at, key)
        elif key == Qt.Key_Home: to = 0
        elif key == Qt.Key_End: to = len(self.rows) - 1
        else: super().keyPressEvent(event); return
        self.pick(self.anchor if more and self.anchor >= 0 else to, to)

    def _line(self, at, key):
        """The word above or below, at about the same place on the line."""
        c = QTextCursor(self.document()); c.setPosition(self.starts[at])
        rect = self.cursorRect(c)
        step = max(rect.height(), 1) * (1 if key in (Qt.Key_Up, Qt.Key_Down) else 8)
        way = -1 if key in (Qt.Key_Up, Qt.Key_PageUp) else 1
        for n in range(1, 4):                                       # the gap between paragraphs can swallow one step
            point = rect.center(); point.setY(point.y() + way * step * n)
            to = self._row_at(self._position_at(point))
            if to != at: return to
        return 0 if way < 0 else len(self.rows) - 1

    def _position_at(self, point):
        bar = self.verticalScrollBar()
        point.setY(point.y() + bar.value())
        return max(0, self.document().documentLayout().hitTest(point.toPointF(), Qt.FuzzyHit))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self.anchor < 0 and self.rows and event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.OtherFocusReason): self.pick(0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange: self.viewport().update()
