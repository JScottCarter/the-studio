"""Real offscreen room, local decoding, no audio output, device inputs or AI. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_version_window(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Need local FFmpeg and ffprobe")
    home = tmp_path / "Studio"
    home.mkdir()
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
               PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(home), STUDIO_REFERENCE_MEDIA=str(home / "absent"),
               USERPROFILE=str(home), HOME=str(home), LOCALAPPDATA=str(home), APPDATA=str(home),
               QT_QPA_PLATFORM="offscreen", QT_OPENGL="software", QT_FFMPEG_DECODING_HW_DEVICE_TYPES=",")
    proc = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True,
                          timeout=60, env=env, text=True, errors="replace")
    assert proc.returncode == 0 and "window passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


if __name__ == "__main__":
    from time import monotonic
    import traceback

    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QScrollArea

    from studio.rooms import version_player as player
    from studio.shell import services, theme
    from studio.shell.window import MainWindow
    from test_version_exports import create

    root = Path(sys.argv[1])
    p = create(root)
    app = QApplication([])
    if "SystemRoot" in os.environ:
        for name in ("segoeui.ttf", "segoeuib.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["SystemRoot"]) / "Fonts" / name))
    svc = services.default(speed=0)
    svc.fake = False
    svc._projects_dir = str(root)
    svc.parts_ready = lambda: True
    svc.setup.tools = lambda: {"ffmpeg": shutil.which("ffmpeg")}
    svc.jobs.interrupted = lambda folder: []
    svc.providers.ai_on = lambda: True
    svc.settings.set("app.chime", False)
    calls = []

    def stub(kind, params, project):
        calls.append((kind, params, project))
        return services.RoomJob(svc, "stub")

    svc.start_job = stub
    player.QAudioOutput = lambda *_: None
    win = MainWindow(svc, show_first_run=False)
    win.resize(1120, 760)
    win.show()
    win.set_project(p, "edit")
    app.processEvents()
    edit, review, publish = [win.rooms[r] for r in ("edit", "review", "publish")]
    edit.show_done("edit_v008")
    app.processEvents()
    row = edit.shape_rows["16x9"]
    assert "Version 8" in edit.done_title.text() and "Version 8" in row["watch"].text()
    assert "Version 7" in row["changes"].text() and "from 4 to 7 dB" in row["changes"].text()
    assert "V008" in row["saved"].text() and row["mode"].count() == 3
    assert row["watch"].isVisible()
    assert 60 < row["one"].mapTo(win, QPoint(0, 0)).y() < win.height() - row["one"].height()
    assert edit.done_banner.height() < 110
    size = win.size(); least = win.minimumSize()              # on a 1024 x 768 screen this page got a sideways scroll bar
    win.setMinimumSize(300, 300); win.resize(1024, 690); app.processEvents(); app.processEvents()
    for area in win.pages["edit"].findChildren(QScrollArea):
        wide, room = area.widget().minimumSizeHint().width(), area.viewport().width()
        assert wide <= room * (1 if os.name == "nt" else .75), (wide, room)      # Windows draws letters up to a third wider
    win.setMinimumSize(least); win.resize(size); app.processEvents()
    for name in ("dark", "light"):                            # the text of a message was pale on a nearly white window
        win.set_theme(name); line = QLineEdit("x")
        for box in (QMessageBox(QMessageBox.Warning, "Studio", "Choose another folder."), line.createStandardContextMenu()):
            box.show(); app.processEvents()
            ground = box.grab().toImage().pixelColor(4, 4).name()
            assert ground in (theme.THEMES[name]["bg"], theme.THEMES[name]["surface"]), (name, type(box), ground)
            box.close()
    win.set_theme("dark")
    assert app.testAttribute(Qt.ApplicationAttribute.AA_DontShowIconsInMenus)
    assert any("v008/\u200b" in x.text() for x in edit.done_cards.findChildren(QLabel))      # a long file name can wrap
    assert win.grab().save(str(root / "edit.png"))

    def until(predicate):
        end = monotonic() + 6
        while not predicate() and monotonic() < end:
            QTest.qWait(20)
        assert predicate()

    def inspect(button, check):
        errors, seen = [], []

        def run():
            dlg = app.activeModalWidget()
            try:
                assert isinstance(dlg, player.VersionPlayer)
                assert dlg.audio is None and dlg.player.audioOutput() is None
                until(lambda: dlg.pending is None and dlg.player.isPlaying() and dlg.player.position() > 70)
                assert dlg.player.duration() == 4000
                until(lambda: dlg.screen.videoSink().videoFrame().isValid())
                frame = dlg.screen.videoSink().videoFrame().toImage()
                assert frame.width() == 480 and frame.height() == 270
                assert frame.pixelColor(120, 80).red() < 15
                check(dlg)
                seen.append(True)
            except Exception:
                errors.append(traceback.format_exc())
            finally:
                if dlg:
                    dlg.reject()

        QTimer.singleShot(120, run)
        button.click()
        app.processEvents()
        assert seen and not errors, errors

    def compare(d):
        assert d.which.count() == 3 and "Version 8" in d.title.text()
        d.play.click()
        d.seek_to(850)
        until(lambda: "Version 8" in d.caption.text())
        assert d.cc.isChecked() and d.cc.isVisible()
        d.cc.click()
        assert not d.caption.text()
        d.cc.click()
        assert d.caption.text() == "Version 8"
        assert d.grab().save(str(root / "player.png"))
        d.which.setCurrentIndex(1)
        until(lambda: d.pending is None and "Version 7" in d.caption.text())
        assert not d.player.isPlaying() and abs(d.player.position() - 850) <= 50
        until(lambda: d.screen.videoSink().videoFrame().isValid())
        assert abs(d.screen.videoSink().videoFrame().startTime()/1000 - 850) <= 60
        assert "Version 7" in d.title.text() and "edit_v007" in d.info.text()
        d.seek_to(2000)
        assert not d.caption.text()
        d.seek_to(2500)
        assert d.caption.text() == "Same caption"
        d.play.click()
        d.which.setCurrentIndex(0)
        until(lambda: d.pending is None and d.player.isPlaying() and d.player.position() >= 2500)
        assert d.caption.text() == "Same caption" and "Version 8" in d.title.text()

    inspect(row["watch"], compare)
    assert p.data["kept_edit"] == "edit_v008" and not calls and not svc.opened
    row["mode"].setCurrentIndex(row["mode"].findData("embedded"))
    row["one"].click()
    assert p.data["finished"]["16x9"]["caption_mode"] == "embedded"
    assert not row["one"].isEnabled()
    row["mode"].setCurrentIndex(row["mode"].findData("burned"))
    assert row["one"].isEnabled()
    edit.check_over.click()
    app.processEvents()
    assert review.ai_btn.text() == "Review Version 8 with my AI" and "v008/" in review.source.text()
    assert "Version 7" in review.history.text() and "No AI review saved" in review.history.text()
    assert win.grab().save(str(root / "review.png"))
    inspect(review.watch, compare)
    review.export.click()
    assert win.view == "edit" and edit.shown_edit == "edit_v008"
    assert edit.stack.currentWidget() is edit.done and not calls
    assert edit.shape_rows["16x9"]["mode"].currentData() == "embedded"
    edit.check_over.click()
    p.keep("edit_v007")
    review.ai_btn.click()
    assert not calls and "Version 7" in review.ai_btn.text()
    win.go("publish")
    assert "Version 8" in publish.parts["16x9"]["watch"].text()
    assert "Version 7" in publish.parts["16x9"]["note"].text()

    def check_embedded(d):
        assert "Export" in d.title.text() and "Version 8" in d.title.text()
        assert d.clip.path.parent.name == "finished" and "V008" in d.clip.path.name
        assert d.embedded and d.cc.isChecked() and d.player.activeSubtitleTrack() == 0
        until(lambda: "Version 8" in d.screen.videoSink().subtitleText())
        d.cc.click()
        assert d.player.activeSubtitleTrack() == -1
        d.cc.click()
        assert d.player.activeSubtitleTrack() == 0

    inspect(publish.parts["16x9"]["watch"], check_embedded)
    assert p.data["kept_edit"] == "edit_v007"
    app.processEvents()
    assert win.grab().save(str(root / "publish.png"))
    win.go("edit")
    edit.use_version("edit_v008")
    edit.check_over.click()
    review.ai_btn.click()
    assert calls == [("review", {"edit": "edit_v008", "take": "Sample_take_01", "shape": "16x9"}, p.folder)]
    win.go("edit")
    review.job.finished.emit("done", "", {"sent": False})
    assert "Review ended for Version 8" in win.notice_text.text() and "No new video" in win.notice_text.text()
    assert not p.kept()["reviews"]
    edit.show_setup()
    edit.shapes.set(["16x9"])
    edit.make.click()
    assert calls[-1][0] == "make_video" and calls[-1][1]["out"] == "edit_v009"
    win.go("review")
    assert "Version 8" in review.heading.text()
    # Synthetic job completion while another room is on screen.
    shutil.copytree(p.path("edit_v008"), p.path("edit_v009"))
    edit.job.finished.emit("done", "", {"edit": "edit_v009"})
    assert "Version 9 is ready" in win.notice_text.text()
    assert "Version 9" in review.heading.text() and "v009/" in review.source.text()
    assert "Version 9" in review.ai_btn.text()
    assert p.data["kept_edit"] == "edit_v009" and p.data["finished"]["16x9"]["from"].startswith("edit_v008/")
    assert not svc.opened and win.close()
    print("window passed")
