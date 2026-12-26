"""A continuous reading surface. The recorder owns the cue index. SPDX-License-Identifier: GPL-3.0-or-later"""
import math
import re
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QTextLayout, QTextOption
from PySide6.QtWidgets import QWidget

from studio.camera2.marks import shown

CUE, CUE_LINES, CUE_LEAST = .7, 2, 22       # a private cue: its size beside the words, the lines it may take, and its smallest text


class ReadingArea(QWidget):
    """Scroll measured cues past one reading line, independently of speech and recording time."""

    margin = 24
    gap = 7

    def __init__(self, rows):
        super().__init__()
        self.rows = rows or ["Speak freely"]
        self.lines = 3                  # that always fit: the one being read and those after it
        self.on_top = False             # the line being read is the topmost, nearest to the lens
        self.mirror, self.centre = False, True
        self.back = 1.0                 # how solid the background is. The words always are
        self.target = 0
        self.position = self.velocity = 0.0
        self.timer = QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self._layouts = {}
        self.setAccessibleName("Teleprompter")
        self.set_font_size(40)

    def set_font_size(self, pixels):
        self.typeface = QFont(self.font())
        self.typeface.setPixelSize(pixels)
        self.typeface.setWeight(QFont.DemiBold)
        self.line_height = math.ceil(QFontMetricsF(self.typeface).height())
        self._reflow()

    def set_look(self, **look):
        """Any of lines, on_top, mirror, centre and back."""
        for name, value in look.items():
            setattr(self, name, value)
        self._reflow()

    def largest_font(self, most, least):
        """The largest text with which every line fits this width. Private cues may be long, and are broken instead."""
        return int(max(least, min(most, 100 * (self.width() - 2 * self.margin) / self._widest())))

    def width_for(self, pixels):
        """The width in which every line fits with text of this size."""
        return math.ceil(self._widest() * pixels / 100) + 2 * self.margin + 2

    def _widest(self):
        face = QFont(self.typeface)
        face.setPixelSize(100)
        return max([1.] + [QFontMetricsF(face).horizontalAdvance(self._shown(row)) for row in self.rows if not self.small(row)])

    @staticmethod
    def private(row):
        """A cue for the reader alone, such as {smile}."""
        return re.fullmatch(r"\{[^}]*\}[^\w{]*", row) is not None

    @classmethod
    def small(cls, row):
        """Private cues are smaller than the words, but not the one that says where to look."""
        return cls.private(row) and shown(row) == row

    @classmethod
    def _shown(cls, row):
        row = shown(row)                                        # {camera 2} says "Look at camera 2"
        return (re.sub(r"\{(.*)\}", r"(\1)", row) if cls.private(row) else row).replace("//", "‖")

    def resizeEvent(self, event):
        if event.size().width() != event.oldSize().width():
            self._reflow()
        super().resizeEvent(event)

    def _reflow(self):
        # The fractional position survives a width, font or window change.
        self._layouts.clear()
        self.reading_y = self.gap if self.on_top else self.line_height + self.gap
        self._fit()
        self.update()

    def cue(self, index):
        if index not in self._layouts:
            text = self.rows[index] if 0 <= index < len(self.rows) else ""
            face = QFont(self.typeface)
            width = max(1, self.width() - 2 * self.margin)
            if self.small(text):
                size = round(CUE * face.pixelSize())
                face.setPixelSize(size)
                face.setItalic(True)
                # A long direction must not push the words themselves out of sight.
                long = QFontMetricsF(face).horizontalAdvance(self._shown(text)) / (.9 * CUE_LINES * width)
                if long > 1:
                    face.setPixelSize(max(min(size, CUE_LEAST), int(size / long)))
            layout = QTextLayout(self._shown(text), face)
            option = QTextOption(Qt.AlignHCenter if self.centre else Qt.AlignLeft)
            option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(option)
            layout.setCacheEnabled(True)
            layout.beginLayout()
            y = 0
            while (line := layout.createLine()).isValid():
                line.setLineWidth(width)
                line.setPosition(QPointF(0, y))
                y += math.ceil(line.height())
            layout.endLayout()
            self._layouts[index] = layout
        return self._layouts[index]

    def _span(self, index):
        return max(self.line_height, math.ceil(self.cue(index).boundingRect().height())) + self.gap

    def _fit(self):
        # Leave room for the current cue and the complete upcoming ones, even when wrapped.
        self.setMinimumHeight(self.reading_y + sum(self._span(self.target + j) for j in range(self.lines)))

    def follow(self, index, paused=False, reset=False):
        changed = index != self.target
        self.target = index
        if changed or reset:
            self._fit()
            self.setAccessibleDescription(self.rows[index])
        if reset or (paused and changed):
            self.position = float(index)
        if paused or self.position == index:
            self.stop()
        else:
            if (index - self.position) * self.velocity < 0:
                self.velocity = 0.0
            if not self.timer.isActive():
                self._last = time.monotonic()
                self.timer.start()
        self.update()

    def stop(self):
        self.timer.stop()
        self.velocity = 0.0

    def _tick(self):
        now = time.monotonic()
        # A busy event loop should not turn a missed frame into a big jump.
        dt = min(.05, now - self._last)
        self._last = now
        self._advance(dt)

    def _advance(self, dt):
        # Exact critically damped motion: keep the current velocity when a second
        # result arrives, without overshoot or a queue of per-cue animations.
        rate = 8.0
        distance = self.target - self.position
        slope = rate * distance - self.velocity
        decay = math.exp(-rate * dt)
        delta = (distance + slope * dt) * decay
        self.velocity = (self.velocity + rate * slope * dt) * decay
        if abs(delta) < .004 or distance * delta <= 0:
            self.position = float(self.target)
            self.stop()
        else:
            self.position = self.target - delta
        self.update()

    def visible_cues(self):
        """Yield script index, top and emphasis using the same layout for every visual role."""
        row = int(self.position)
        y = self.reading_y - (self.position - row) * self._span(row)
        if row:
            row -= 1
            y -= self._span(row)
        while row < len(self.rows) and y < self.height():
            height = self._span(row)
            if y + height > 0:
                yield row, y, max(0., 1. - abs(row - self.position))
            y += height
            row += 1

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(16, 18, 22, round(255 * self.back)))
        painter.drawRoundedRect(QRectF(self.rect()), 10, 10)
        painter.save()
        if self.mirror:                         # for a sheet of glass in front of the lens
            painter.translate(self.width(), 0)
            painter.scale(-1, 1)
        # Fixed eye-line marks. The text moves behind them and changes emphasis
        # continuously, without rewrapping when a future cue becomes current.
        mid = self.reading_y + self.line_height / 2
        painter.setBrush(QColor("#ffbf70"))
        for x in (8, self.width() - 13):
            painter.drawRoundedRect(QRectF(x, mid - 11, 5, 22), 2.5, 2.5)
        for index, y, emphasis in self.visible_cues():
            dim = (145, 153, 166) if index < self.position else (202, 210, 222)
            bright = (255, 160, 140) if self.private(self.rows[index]) else (255, 226, 160)
            rgb = [round(a + (b - a) * emphasis) for a, b in zip(dim, bright)]
            scale = .84 + .16 * emphasis
            painter.save()
            painter.setPen(QColor(*rgb))
            middle = self.width() / 2 if self.centre else self.margin
            painter.translate(middle, y)
            painter.scale(scale, scale)
            self.cue(index).draw(painter, QPointF(self.margin - middle, 0))
            painter.restore()
        painter.restore()
        if self.on_top:
            return
        fade = QLinearGradient(0, 0, 0, self.reading_y)
        fade.setColorAt(0, QColor(16, 18, 22, 195))
        fade.setColorAt(1, QColor(16, 18, 22, 0))
        painter.fillRect(1, 1, self.width() - 2, self.reading_y, fade)
