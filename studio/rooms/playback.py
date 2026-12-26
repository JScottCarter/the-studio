"""Local take review. SPDX-License-Identifier: GPL-3.0-or-later"""
from PySide6.QtMultimedia import QAudioOutput
from PySide6.QtWidgets import QDialog, QVBoxLayout

from studio.shell import widgets as w
from .take_card import TakePlayer


class Playback(QDialog):
    """Watch one take. Accepted means: use it in Edit. info and tools: see TakePlayer; without them it only plays."""

    def __init__(self, parent, path, info=None, tools=None):
        super().__init__(parent)
        self.setWindowTitle("Review take")
        self.setObjectName("page")
        w.fit_dialog(self, 840, 640)
        self.take = TakePlayer(tools=tools, audio=QAudioOutput(self))       # a test puts its own QAudioOutput into this file
        self.audio = self.take.audio
        self.message = w.label("Watch and listen before choosing this take.")
        layout = QVBoxLayout(self)
        layout.addWidget(self.take, 1)
        layout.addWidget(self.message)
        buttons = (self.take.play, w.button("From start", on=self.restart), w.button("Back to takes", on=self.reject),
                   w.button("Use this take in Edit", "primary", on=self.accept, name="use_take"))
        for b in buttons: b.setAutoDefault(False)
        layout.addWidget(w.flow(*buttons))
        self.finished.connect(lambda _: self.take.stop())
        self.take.load(path, info)
        if not info and not tools and not self.take.failed: self.take.verdict.clear()      # the line below says enough
        self.restart()

    @property
    def player(self):
        return self.take.player

    def restart(self):
        self.take.from_start()
