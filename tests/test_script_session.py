"""Isolated Qt regressions for draft recovery and closing. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch


def test_script_close_and_recovery():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir=os.getenv("STUDIO_TEST_TMP")) as workspace:
        env = dict(os.environ, PYTHONPATH=str(root), QT_QPA_PLATFORM="offscreen",
                   STUDIO_HOME=workspace, TEMP=workspace, TMP=workspace,
                   APPDATA=workspace, LOCALAPPDATA=workspace, HOME=workspace, USERPROFILE=workspace)
        child = subprocess.run([sys.executable, "-B", __file__, workspace], env=env,
                               cwd=root, capture_output=True, text=True, timeout=20)
        assert child.returncode == 0 and "close checks passed" in child.stdout, child.stdout + child.stderr


if __name__ == "__main__":
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton, QVBoxLayout
    from studio.project.store import Project
    from studio.rooms import take_files
    from studio.shell import services
    from studio.shell.window import MainWindow

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    svc = services.default(speed=0)
    svc._projects_dir = sys.argv[1]
    win = MainWindow(svc, show_first_run=False)
    win.show()
    app.processEvents()
    p = win.new_project("Draft")
    words = win.rooms["script"].words
    QTest.keyClicks(words, "Original words.")
    win.rail["record"].click()
    original = take_files.script_path(p)
    assert original.read_text() == "Original words."

    staged, _, _ = take_files.prepare(p)
    partial = staged / "capture.mkv"
    partial.write_bytes(b"synthetic partial")
    win.rail["library"].click()
    card = win.library.cards[os.path.normcase(p.folder)]
    assert card.open_btn.text() == "Review recording"
    card.open_btn.click()
    record = win.rooms["record"]
    assert win.view == "record" and record.findChild(QPushButton, "recover_take").isVisible()
    record.dialog = QDialog(record)
    QVBoxLayout(record.dialog)
    record.dialog.phase = "recording"
    record.dialog.show()
    assert not win.close() and record.dialog.close_notice.isVisible()
    assert "Press Stop" in record.dialog.close_notice.text()
    record.dialog.reject()
    record.dialog = None
    assert partial.read_bytes() == b"synthetic partial"

    win.rail["script"].click()
    words.selectAll()
    QTest.keyClicks(words, "Draft in memory.")
    original.write_text("External changes.", encoding="utf8")

    def choose(text):
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QMessageBox)
        assert dialog.defaultButton().text() == "Keep editing"
        next(b for b in dialog.buttons() if b.text() == text).click()

    QTimer.singleShot(0, lambda: choose("Keep editing"))
    assert not win.close() and win.isVisible()
    assert words.toPlainText() == "Draft in memory." and words.document().isModified()
    assert original.read_text() == "External changes."
    QTimer.singleShot(0, lambda: choose("Save as new version"))
    with patch.object(QMessageBox, "information") as message:
        assert win.close()
        message.assert_called_once()
        notice = message.call_args.args[2]
        assert original.name in notice and take_files.script_path(p).name in notice
        assert "separate" in notice and original != take_files.script_path(p)
    assert take_files.read_script(Project.open(p.folder)) == "Draft in memory."
    assert original.read_text() == "External changes."
    assert (staged / "script.txt").read_text() == "Original words."
    assert partial.read_bytes() == b"synthetic partial"

    win.show()
    # A later interruption should not remove the usual action for a prior take.
    previous = Path(p.folder, "takes", "Draft_take_09.mp4")
    previous.write_bytes(b"prior take")
    p.refresh()
    p.save()
    win.rail["library"].click()
    card = win.library.cards[os.path.normcase(p.folder)]
    assert card.open_btn.text() == "Carry on"
    recovery = card.findChild(QPushButton, "review_unfinished")
    assert recovery and recovery.isVisible()
    recovery.click()
    assert win.view == "record" and record.findChild(QPushButton, "recover_take")
    assert previous.read_bytes() == b"prior take" and partial.read_bytes() == b"synthetic partial"
    with patch.object(Path, "glob", side_effect=PermissionError("simulated unavailable folder")):
        win.rail["library"].click()
        card = win.library.cards[os.path.normcase(p.folder)]
        assert card.open_btn.isVisible() and card.findChild(QPushButton, "review_unfinished") is None

    p = win.new_project("Busy")
    QTest.keyClicks(words, "Unsaved during work.")
    with patch("studio.rooms.script.save_script", side_effect=OSError("synthetic disk error")):
        QTimer.singleShot(0, lambda: choose("Keep editing"))
        assert not win.close() and words.document().isModified()
        assert "synthetic disk error" in win.notice_text.text()
    win.job_room = win.rooms["edit"]
    with patch.object(win.job_room, "leaving_app") as stop:
        assert not win.close()
        stop.assert_called_once()
        assert words.document().isModified() and not take_files.script_path(p).exists()
        win.job_ended(win.job_room, None, "cancelled")
        app.processEvents()
    assert not win.isVisible() and not win._closing
    assert take_files.read_script(Project.open(p.folder)) == "Unsaved during work."
    win.show()
    words.selectAll()
    QTest.keyClicks(words, "Explicitly abandoned test draft.")
    with patch("studio.rooms.script.save_script", side_effect=OSError("synthetic disk error")):
        QTimer.singleShot(0, lambda: choose("Close without saving"))
        assert win.close()
    assert take_files.read_script(Project.open(p.folder)) == "Unsaved during work."
    print("close checks passed")
