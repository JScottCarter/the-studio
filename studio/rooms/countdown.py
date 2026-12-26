"""Large words over the prompt: the countdown before a take and the wait after it. SPDX-License-Identifier: GPL-3.0-or-later"""
import math
import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QLabel


class Overlay(QLabel):
    """Covers the widget it belongs to, wherever that is moved to."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self._fit()
        return False

    def _fit(self):
        area = self.parentWidget().rect()
        self.setGeometry(area)
        number = len(self.text()) < 3
        size = max(20, min(int(area.height() * (.6 if number else .2)), 130 if number else 40))
        # The strip is dark in both looks, so its covering is too.
        self.setStyleSheet("background: rgba(16, 18, 22, 225); color: #ffbf70; border-radius: 10px;"
                           "font-weight: 700; font-size: %dpx;" % size)

    def say(self, text):
        if text != self.text() or self.isHidden():
            self.setText(text)
            self._fit()
            self.show()
            self.raise_()


class Count:
    """Counts whole seconds down over the prompt, then calls `done` once."""

    def __init__(self, overlay, owner):
        self.overlay, self.timer = overlay, QTimer(owner, interval=50)
        self.timer.timeout.connect(self._beat)
        self.done = None

    @property
    def running(self):
        return self.done is not None

    def start(self, seconds, done, words="%d", wait=None):
        """wait() gives a sentence as long as the count must not go on, or ""."""
        self.words, self.done, self.wait, self.seconds = words, done, wait, seconds
        self.end = time.monotonic() + seconds
        self.timer.start()
        self._beat()

    def skip(self):
        if self.done:
            done = self.done
            self.stop()
            done()

    def stop(self):
        self.timer.stop()
        self.done = None
        self.overlay.hide()

    def _beat(self):
        now, waiting = time.monotonic(), self.wait() if self.wait else ""
        if waiting:
            self.end = now + self.seconds
            self.overlay.say(waiting)
        elif now >= self.end:
            self.skip()
        else:
            self.overlay.say(self.words % math.ceil(self.end - now))
