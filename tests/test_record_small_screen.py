"""The recording window on a small Windows screen: large letters, and a long advice about the microphone.

SPDX-License-Identifier: GPL-3.0-or-later
"""
import re
import types

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from studio.project.store import Project
from studio.rooms import capture, take_files
from studio.shell import theme

ADVICE = ("Your microphone is quiet: move it closer, about a hand's width from your mouth, or raise its level in Windows. There is "
          "a steady noise in the room, perhaps a fan or an air conditioner: turn it off before you record. The room echoes: "
          "curtains, a carpet or a blanket behind the camera help a lot, more than any clean-up afterwards.")


class Nothing:
    """No camera and no microphone."""
    def __init__(self, dialog): self.audio = None
    def stop_audio(self): pass
    def close(self): pass
    def __getattr__(self, name): return lambda *a, **k: None


def test_the_buttons_never_leave_a_small_screen(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    # Windows draws letters about a third wider than this computer
    large = re.sub(r"font-size: (\d+)px", lambda m: "font-size: %dpx" % round(int(m[1]) * 1.33), theme.qss("dark"))
    parent = QWidget()
    parent.services = types.SimpleNamespace(settings={})
    project = Project.create("Demo", tmp_path)
    take_files.save_script(project, "Today I want to share a story about a very small farm near the river. It begins at home.")
    d = capture.Capture(parent, project, {}, source=Nothing)
    d.setStyleSheet(large)
    try:
        d.resize(992, 656)
        d.show()
        for mode in (0, 2):
            d.mode.setCurrentIndex(mode)
            d.tell_mic(ADVICE)
            QTest.qWait(60)
            assert (d.width(), d.height()) == (992, 656), "the window grew past the screen"
            assert d.area.horizontalScrollBar().maximum() == 0
            for button in d.buttons.findChildren(QPushButton):
                assert not button.isVisible() or d.rect().contains(button.mapTo(d, button.rect().bottomRight())), button.text()
            assert d.mic_note.mapTo(d.area.viewport(), QPoint(0, d.mic_note.height())).y() <= d.area.viewport().height() + 1
            assert d.prompt.height() >= d.prompt.minimumSizeHint().height()         # the words are not squeezed together
        assert d.area.verticalScrollBar().value() > 0
        d.words_in_sight()                                                          # as when a take or a practice begins
        assert d.prompt.mapTo(d.area.viewport(), QPoint(0, 0)).y() == 0
        d.resize(787, 510)                                                          # 1024 x 768 at 125 percent
        d.area.verticalScrollBar().setValue(200)
        for box in (d.kind, d.sizes, d.mode, d.pace):                                # the wheel moves the page, not the choice
            before = box.value() if box is d.pace else box.currentIndex()
            at = QPointF(box.rect().center())
            app.sendEvent(box, QWheelEvent(at, QPointF(box.mapToGlobal(box.rect().center())), QPoint(), QPoint(0, -120),
                                           Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
            assert (box.value() if box is d.pace else box.currentIndex()) == before
        d.phase = "ready"
        d.tell_mic(ADVICE)
        d.phase = "starting"                                                        # Record again: the advice, then at once a take
        d.words_in_sight()
        QTest.qWait(60)
        assert d.area.verticalScrollBar().value() == 0
        d.phase = "setup"
        d.mode.setCurrentIndex(0)
        d.tell_mic("")
        QTest.qWait(60)
        for item in d.buttons.findChildren(QPushButton) + [d.words_row, d.camera_row]:
            assert item.minimumSizeHint().width() < 750, item
        for item in d.buttons.findChildren(QPushButton):
            assert not item.isVisible() or item.mapTo(d, item.rect().bottomRight()).x() < 787, item
        assert d.rect().contains(d.close_button.mapTo(d, d.close_button.rect().bottomRight()))
        d.prompt.toggle_window(); d.prompt.dock()                                   # floats, and comes back to its place
        assert d.layout().indexOf(d.prompt) == 0
    finally:
        d.reject()
        parent.deleteLater()
