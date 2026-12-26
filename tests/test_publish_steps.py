"""The Publish page: where the video is and how to post it. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.rooms import upload_steps  # noqa: E402
from studio.shell import services  # noqa: E402


def test_the_caption_step_fits_the_export():
    assert "a.srt" in upload_steps.caption_step("separate", "a.srt")
    assert "separate SRT" in upload_steps.caption_step("embedded")
    assert [upload_steps.caption_step(m) for m in ("separate", "burned", "none", "unknown")] == [""] * 4
    assert upload_steps.steps(upload_steps.SHORTS, "embedded") == upload_steps.SHORTS.steps


def test_every_link_is_a_secure_page_of_the_site_and_only_those_open():
    places = [p for shape in upload_steps.PLACES.values() for p in shape]
    assert len({p.key for p in places}) == len(places) == 4
    for p in places:
        for address in (p.site, p.help):
            assert re.match(r"https://(studio\.youtube|support\.google|www\.tiktok|www\.instagram|www\.facebook)\.com/", address), address
    svc = services.Services.__new__(services.Services)
    svc.opened = []
    for address in ("http://example.org/", "file:///C:/x.exe", "x.exe"): assert svc._open_link(address) is False
    assert svc.opened == []


def test_the_publish_page(tmp_path):
    """In a process of its own: other tests make a Qt app that cannot have windows."""
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(tmp_path / "home"),
               QT_QPA_PLATFORM="offscreen", QT_OPENGL="software")
    proc = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=60, env=env, text=True, errors="replace")
    assert proc.returncode == 0 and "page passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


def _walk(root):
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton

    from studio.project.store import Project
    from studio.shell.window import MainWindow

    app = QApplication([])
    if "SystemRoot" in os.environ:
        for name in ("segoeui.ttf", "segoeuib.ttf"): QFontDatabase.addApplicationFont(str(Path(os.environ["SystemRoot"]) / "Fonts" / name))
    svc = services.default(speed=0)
    svc._projects_dir = str(root)
    links = []
    svc.open_link = lambda address: links.append(address) or True
    project = Project.create("Post me", str(root))
    folder = Path(project.folder, "finished"); folder.mkdir(exist_ok=True)
    wide_file, tall_file, srt = folder / "YouTube - Post me.mp4", folder / "Shorts, Reels, TikTok - Post me.mp4", folder / "YouTube - Post me.srt"
    for file in (wide_file, tall_file, srt): file.write_bytes(b"x")
    project.data["finished"] = {
        "16x9": {"file": "finished/" + wide_file.name, "from": "edit_v001/x.mp4", "caption_mode": "separate", "captions": "finished/" + srt.name},
        "9x16": {"file": "finished/" + tall_file.name, "from": "edit_v001/x.mp4", "caption_mode": "burned"}}

    win = MainWindow(svc, show_first_run=False)
    win.resize(1120, 760); win.show()
    win.set_project(project, "publish")
    app.processEvents()
    publish = win.rooms["publish"]
    wide, tall = publish.parts["16x9"], publish.parts["9x16"]

    def words(part):
        return "\n".join(x.text() for x in part["how"].findChildren(QLabel) if x.isVisibleTo(part["how"]))

    assert wide["name"].text() == wide_file.name and os.path.normpath(str(folder)) in os.path.normpath(wide["where"].text())
    said = words(wide)
    assert "Post it on YouTube" in said and "1. Open YouTube Studio" in said and "6. For captions" in said
    assert "Select " + srt.name in said and "TikTok" not in said
    said = words(tall)
    assert all("Post it on " + name in said for name in ("YouTube Shorts", "TikTok", "Instagram Reels")) and "For captions" not in said
    assert links == []                                            # nothing opens by itself
    for part, name in ((wide, "site_youtube"), (tall, "site_tiktok"), (tall, "help_reels")): part["how"].findChild(QPushButton, name).click()
    assert links == [upload_steps.YOUTUBE.site, upload_steps.TIKTOK.site, upload_steps.REELS.help]
    publish.copy_location("16x9")
    assert QGuiApplication.clipboard().text() == os.path.normpath(str(wide_file))
    app.processEvents()
    assert win.grab().save(str(root / "publish.png"))

    svc.open_link = lambda address: False                         # no browser: the address is said
    publish.open_page(upload_steps.TIKTOK.site)
    assert upload_steps.TIKTOK.site in win.notice_text.text()

    project.edit = lambda name: {"stand_in": True}                # the preview's own files are not videos to post
    publish.refresh()
    assert not wide["how"].isVisibleTo(publish) and wide["where"].isVisibleTo(publish)
    del project.edit
    publish.refresh()
    assert wide["how"].isVisibleTo(publish)
    srt.rename(folder / "moved.srt"); publish.refresh()
    assert "For captions" not in words(wide)
    for file in (wide_file, tall_file): file.rename(file.with_suffix(".moved"))
    publish.refresh()
    for part in (wide, tall):
        assert not any(part[key].isVisibleTo(publish) for key in ("how", "where", "copy", "show"))

    record = win.rooms["record"]                                  # the message that ffmpeg is missing goes when the parts are here
    record.no_media = "This needs FFmpeg"; win.say(record.no_media, "bad")
    win._parts_changed()
    assert win.notice_text.text() == "This needs FFmpeg"
    svc.parts_here = lambda: True
    win._parts_changed()
    assert not win.notice_text.text() and not record.no_media
    win.close()


if __name__ == "__main__":
    _walk(Path(sys.argv[1]))
    print("page passed")
