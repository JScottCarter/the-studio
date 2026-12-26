"""How much later one camera sees than the other: the screen goes light and dark, and both watch it.

SPDX-License-Identifier: GPL-3.0-or-later

A clock cannot see how long a picture stays inside a camera. Both cameras see the same screen, so the screen's own delay
is the same for both and drops out. Only the difference between them is measured.
"""
import time

import numpy as np

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QWidget

# Seconds between changes. Uneven, so that only one position fits. Never more than 1.3 flashes a second: three a second
# is where flashing begins to be a risk for people with photosensitive epilepsy (WCAG 2.3.1).
STEPS = (.9, .5, .7, .45, .8, .4, .65, .5, .9, .4, .7, .55, .8, .45)
WARNING = ("The whole screen turns white and black for about ten seconds, about once a second. Skip this if flashing light "
           "can harm you.")
GRID = .004                                     # seconds
MOST = .9                                       # no camera is later than this
SURE = .55                                      # how alike the two curves must be
AGREE = .035                                    # seconds: the two halves must say the same


def _changes(series, grid):
    at = np.array([s[0] for s in series], dtype=np.int64)
    level = np.array([s[1] for s in series], dtype=float)
    keep = np.concatenate([[True], np.diff(at) > 0])
    seconds, level = (at[keep] - grid[0]) / 1e9, level[keep]
    curve = np.interp(grid[1], seconds, level)
    width = max(3, round(.05 / GRID))
    smooth = np.convolve(curve, np.ones(width) / width, "same")
    out = np.gradient(smooth)
    out[:width] = out[-width:] = 0                  # the smoothing's own edges
    return out


def _offset(a, b):
    """(seconds b is after a, how alike 0-1)"""
    reach = round(MOST / GRID)
    best = (0, -1.)
    for shift in range(-reach, reach + 1):
        x, y = (a[:len(a) - shift], b[shift:]) if shift >= 0 else (a[-shift:], b[:shift])
        size = np.sqrt((x * x).sum() * (y * y).sum())
        alike = float((x * y).sum() / size) if size > 0 else -1.
        if alike > best[1]:
            best = shift, alike
    return best[0] * GRID, best[1]


def compare(main, second):
    """{"after_main": seconds, "spread": seconds} from two series of [ns, brightness], or None: not clear enough."""
    if min(len(main), len(second)) < 40:
        return None
    start, stop = max(main[0][0], second[0][0]), min(main[-1][0], second[-1][0])
    if stop - start < 5e9:
        return None
    for series in (main, second):
        levels = [s[1] for s in series]
        if np.percentile(levels, 90) - np.percentile(levels, 10) < 3:
            return None                                             # the screen hardly lights what it sees
    grid = start, np.arange(0, (stop - start) / 1e9, GRID)
    a, b = _changes(main, grid), _changes(second, grid)
    whole, alike = _offset(a, b)
    half = len(a) // 2
    (one, alike1), (two, alike2) = _offset(a[:half], b[:half]), _offset(a[half:], b[half:])
    if min(alike, alike1, alike2) < SURE or abs(one - two) > AGREE or abs(whole) > MOST - .05:
        return None
    return {"after_main": round(whole, 3), "spread": round(abs(one - two), 3)}


class Flash(QWidget):
    """The screen under the cameras, white and black in turn. Any key or click ends it."""
    done = Signal(bool)                             # True when it ran to its end

    def __init__(self, parent):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setCursor(Qt.BlankCursor)
        self.setAutoFillBackground(True)
        self.step, self.over = -1, False
        self.timer = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.change)

    def begin(self, screen):
        self.setGeometry(screen.geometry())
        self.paint_it(False)
        self.showFullScreen()
        self.activateWindow()
        self.timer.start(700)                       # both cameras settle on the dark first

    def paint_it(self, white):
        colors = self.palette()
        colors.setColor(self.backgroundRole(), Qt.white if white else Qt.black)
        self.setPalette(colors)

    def change(self):
        self.step += 1
        if self.step >= len(STEPS):
            self.end(True)
            return
        self.paint_it(self.step % 2 == 0)
        self.timer.start(round(STEPS[self.step] * 1000))

    def end(self, whole):
        if self.over:
            return
        self.over = True
        self.timer.stop()
        self.hide()
        self.done.emit(whole)

    def keyPressEvent(self, event):
        self.end(False)

    def mousePressEvent(self, event):
        self.end(False)

    def closeEvent(self, event):
        self.end(False)
        super().closeEvent(event)


def now():
    return time.perf_counter_ns()
