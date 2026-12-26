"""First run on a new, small or slow PC. SPDX-License-Identifier: GPL-3.0-or-later

Seen on a new Windows 11 PC on Dec 24, 2026: blank extra windows during the download, and a window larger than its screen.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QApplication

from studio.shell.window import fit

ROOM = 1 if os.name == "nt" else .75        # Windows draws letters up to a third wider than the other systems do


def test_the_window_during_a_download():
    # A process of its own: the other tests here hold a Qt application that has no windows.
    # Its own folder is a short one: pytest's leaves no room for a project within the 100 letters the Studio allows.
    with tempfile.TemporaryDirectory(prefix="st_", ignore_cleanup_errors=True) as home:
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), STUDIO_HOME=home, QT_QPA_PLATFORM="offscreen")
        if os.name == "nt": env.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))   # without it there are none
        done = subprocess.run([sys.executable, "-B", __file__], env=env, capture_output=True, text=True, errors="replace", timeout=60)
        assert done.returncode == 0 and "windows passed" in done.stdout, done.stdout + done.stderr


def _a_list_rebuilt_quickly_leaves_no_window_of_its_own(app):
    from studio.shell import widgets as w
    box = w.Box("card"); box.show(); app.processEvents()
    before = {x for x in app.topLevelWidgets() if x.isVisible()}
    for _ in range(3):                                   # progress arrives faster than Qt gets to show the rows
        box.clear()
        box.add(w.label("406 MB, from blender.org."), w.row(w.label("Blender"), w.Pill("To fetch", "plain")))
    app.processEvents()
    stray = {x for x in app.topLevelWidgets() if x.isVisible()} - before
    box.close()
    assert not stray


def _the_download_list_is_not_rebuilt_for_every_step_of_progress():
    from studio.shell import services
    from studio.shell.download import Downloader
    from studio.shell.first_run import FirstRun
    s = services.default(speed=0)
    first = FirstRun(s, Downloader(s))
    rows = [first.packs.lay.itemAt(i).widget() for i in range(first.packs.lay.count())]
    first.dl.changed.emit()
    assert [first.packs.lay.itemAt(i).widget() for i in range(first.packs.lay.count())] == rows


def test_the_window_fits_its_screen():
    assert fit(QSize(1920, 1040)) == (QSize(1280, 820), QSize(900, 600), False)
    size, least, full = fit(QSize(1024, 728))
    assert full and size.width() <= 1024 and size.height() <= 728
    size, least, full = fit(QSize(1092, 566))            # a 1366 x 768 laptop at 125 %
    assert full and least.height() <= size.height() <= 566


def test_one_step_of_progress_reads_the_disk_once(tmp_path):
    """On that PC the window stopped answering: each step read every part's state 18 times, thousands of file names each."""
    app = QApplication.instance() or QApplication(["test"])
    from studio.setup import api
    setup = api.Setup(machine="windows_cpu", home=str(tmp_path), env={"STUDIO_HOME": str(tmp_path)}, settings={})
    work, reads, seen = setup._work, [], []
    pack = work.manifest.pack("engine_site")
    work._write_receipt(pack, pack.build_for("windows_cpu"), [["a.py", 1, "0" * 64]])
    real = work.status
    work.status = lambda: reads.append(1) or real()
    setup._install = object()
    setup.signals().progress.connect(lambda p: seen.extend(setup.status() for _ in range(5)))
    for step in range(3):
        setup._last_progress = 0
        setup._receive(None, api.Progress("blender", "downloading", step, 9, step, 9, 5, ""))
        app.processEvents()
    assert len(seen) == 15 and len(reads) == 3
    assert work._receipt("engine_site") is work._receipt("engine_site")          # not read again while unchanged
    work._write_receipt(pack, pack.build_for("windows_cpu"), [], broken=["a.py"])
    assert work._receipt("engine_site")["broken"] == ["a.py"]


def test_a_backlog_of_progress_becomes_one_step(tmp_path):
    """The window kept showing a download that had stopped 25 minutes before, one old step after another."""
    import time
    app = QApplication.instance() or QApplication(["test"])
    from studio.setup import api
    setup = api.Setup(machine="windows_cpu", home=str(tmp_path), env={"STUDIO_HOME": str(tmp_path)}, settings={})
    drawn = []
    setup.signals().progress.connect(lambda p: (drawn.append(p.done_bytes), time.sleep(.3)))      # a slow window
    for step in range(200): setup._update.emit(None, api.Progress("blender", "downloading", step, 999, step, 999, 5, ""))
    end = time.monotonic() + 3
    while time.monotonic() < end and (not drawn or drawn[-1] != 199): app.processEvents(); time.sleep(.01)
    assert drawn[-1] == 199 and len(drawn) <= 3, drawn


def test_a_folder_in_use_for_a_moment_is_moved_after_all(tmp_path, monkeypatch):
    """Windows refuses to rename a folder while a program, such as a virus scanner, reads a file in it."""
    import pytest
    from studio.setup import verify
    real, tries = os.replace, []

    def refuse(src, dst, times=3):
        tries.append(src)
        if len(tries) <= times: raise PermissionError(13, "in use")
        real(src, dst)
    monkeypatch.setattr(verify, "MOVE_WAITS", (0, 0, 0, 0)); monkeypatch.setattr(verify.os, "replace", refuse)
    (tmp_path / "a.staging").mkdir()
    verify.move(str(tmp_path / "a.staging"), str(tmp_path / "a"))
    assert (tmp_path / "a").is_dir() and len(tries) == 4
    tries.clear(); monkeypatch.setattr(verify, "MOVE_WAITS", (0,))
    with pytest.raises(PermissionError): verify.move(str(tmp_path / "a"), str(tmp_path / "b"))


def _the_bar_says_when_it_unpacks(app):
    import time
    from studio.setup.api import Progress
    from studio.shell import services
    from studio.shell.download import Downloader
    from studio.shell.first_run import DownloadBar
    s = services.default(speed=0)
    dl = Downloader(s); bar = DownloadBar(dl)
    s.setup.busy = lambda: True
    dl._still.setInterval(20)
    step = lambda state: dl._progress(Progress("engine_site", state, 5, 9, 5, 99, 60, ""))
    step("checking"); step("downloading")
    assert "Fetching" in bar.text.text()                 # one small file's check changes nothing on the screen
    step("checking")
    end = time.monotonic() + 2
    while time.monotonic() < end and not dl.unpacking: app.processEvents()
    assert "unpacking" in bar.text.text() and "stand still" in bar.note.text() and dl.seconds_left() == -1
    step("downloading")
    assert "Fetching" in bar.text.text() and "stand still" not in bar.note.text()


def _pause_while_unpacking_says_what_happens():
    from studio.setup.api import Progress
    from studio.shell import services
    from studio.shell.download import Downloader
    from studio.shell.first_run import DownloadBar
    s = services.default(speed=0)
    dl = Downloader(s); bar = DownloadBar(dl)
    asked = []
    s.setup.busy = lambda: True
    s.setup.pause, s.setup.resume = lambda: asked.append("pause"), lambda: asked.append("resume")
    dl._unpacks(True)
    bar.press()
    assert asked == ["pause"] and "Pausing" in bar.text.text() and "is done" in bar.note.text() and bar.btn.text() == "Do not pause"
    bar.press()
    assert asked == ["pause", "resume"] and "unpacking" in bar.text.text() and bar.btn.text() == "Pause"
    bar.press()
    s.setup._set("engine_site", "paused")
    dl._progress(Progress("engine_site", "paused", 5, 9, 5, 99, -1, ""))
    assert "Paused" in bar.text.text() and "Carry on while" not in bar.note.text() and bar.btn.text() == "Carry on"


def _the_welcome_page_fits_what_is_here():
    from studio.shell import services
    from studio.shell.download import Downloader
    from studio.shell.first_run import FirstRun
    s = services.default(speed=0)
    for name in [p.name for p in s.setup.status()]: s.setup._set(name, "ready")
    first = FirstRun(s, Downloader(s))
    assert "has its parts" in first.welcome.text() and "button above" not in first.how.text()
    s.setup._set("blender", "missing"); first.dl.changed.emit()
    assert "needs its parts" in first.welcome.text() and "button above" in first.how.text()
    need = s.setup.need()
    s.setup.need = lambda: type(need)(0, 0, need.room_needed_bytes, need.free_bytes, True)       # the last part is being unpacked
    first.dl.changed.emit()
    assert "Everything is fetched" in first.size_line.text() and "0 MB" not in first.size_line.text()


def test_the_part_check_does_not_wait_for_what_a_video_can_do_without():
    from types import SimpleNamespace as Row
    from studio.setup import load_check, packs
    rows = [Row(name=n, version="1", state="ready") for n in ("engine_site", "blender")]
    new = [Row(name=n, version="1", state="missing") for n in packs.OPTIONAL]
    setup = lambda r: Row(status=lambda: r, tools=lambda: {})
    assert packs.ready(rows + new) and packs.extras(rows + new) == new and not packs.ready([Row(name="blender", state="missing")])
    assert load_check._signature(setup(rows), {}) == load_check._signature(setup(rows + new), {})      # so an update is not checked again
    listed = [p.name for p in packs.load().packs]
    assert listed[-len(packs.OPTIONAL):] == list(packs.OPTIONAL)          # fetched last: when one fails, the rest is here


def _a_studio_from_before_the_optional_parts_is_not_stopped(app):
    """Its new parts are missing after an update, or their download failed: videos are made as before, and Settings offers them."""
    from studio.setup import packs
    from studio.shell import services
    from studio.shell.download import DONE, Downloader
    from studio.shell.settings_page import SettingsPage
    s = services.default(speed=0)
    for part in s.setup.status(): s.setup._set(part.name, "missing" if part.name in packs.OPTIONAL else "ready")
    dl, page = Downloader(s), SettingsPage(s)
    page.refresh()
    assert s.parts_ready() and s.parts_sentence() == "" and dl.state == DONE
    assert not page.get_extras.isHidden() and "without them" in page.extras.text() and page.get_extras.text() == "Get them"
    assert "Voice cleaner, " in page.extras.text() and "Following your voice, " in page.extras.text()
    dl.problem, dl._failed = "It broke.", True
    assert dl.state == DONE
    page._show_parts(False, "The server did not answer.")
    assert page.extras.text().startswith("The server did not answer.") and page.get_extras.isEnabled()
    page.refresh()
    assert page.extras.text().startswith("The server did not answer.")
    page.get_extras.click()
    assert s.setup.busy() and not page.get_extras.isEnabled() and s.parts_sentence() == ""
    s.setup.pause()
    assert "paused" in page.extras.text() and page.get_extras.isEnabled()
    page.get_extras.click()
    for _ in range(200):
        app.processEvents()
        if not s.setup.busy(): break
    page.refresh()
    assert not s.extras_missing(packs.OPTIONAL) and page.get_extras.isHidden() and page.parts.text() == "All here."


def _the_voice_follower_alone_is_offered(app):
    """A computer that has all but this newest part: Settings offers it, and taking out echo stays on offer."""
    from studio.shell import services
    from studio.shell.settings_page import SettingsPage
    s = services.default(speed=0)
    for part in s.setup.status(): s.setup._set(part.name, "missing" if part.name == "model_moonshine" else "ready")
    page = SettingsPage(s); page.refresh()
    assert s.parts_ready() and s.extras_missing() == [] and s.setup.tools()["hf_home"]
    said = page.extras.text()
    assert not page.get_extras.isHidden() and page.get_extras.text() == "Get it"
    assert said.startswith("Following your voice, ") and "faster on a computer without a graphics card" in said
    assert "cleaner" not in said and said.endswith("without it.")
    page.get_extras.click()
    assert "following your voice" in page.extras.text() and "cleaner" not in page.extras.text()
    for _ in range(200):
        app.processEvents()
        if not s.setup.busy(): break
    page.refresh()
    assert page.get_extras.isHidden() and page.parts.text() == "All here."


def _settings_says_when_the_part_check_has_ended(app):
    from PySide6.QtCore import QObject, Signal
    from studio.shell import services
    from studio.shell.settings_page import SettingsPage
    class Check(QObject):
        changed, state, problem = Signal(), "checking", ""
    s = services.default(speed=0)
    for part in s.setup.status(): s.setup._set(part.name, "ready")
    s.check = Check()
    page = SettingsPage(s); page.refresh()
    assert "is checking that its parts work" in page.parts.text()
    s.check.state = "passed"; s.check.changed.emit()                # the page is still open
    assert page.parts.text() == "All here."


def _the_real_window_fits_a_small_screen(app):
    from studio.shell import services
    from studio.shell.window import MainWindow
    screen = app.primaryScreen().availableGeometry()
    assert screen.width() < 1280                         # Qt's screen for tests is 800 x 800
    win = MainWindow(services.default(speed=0)); win.show(); app.processEvents()
    assert win.isMaximized() and win.minimumWidth() <= screen.width() and win.minimumHeight() <= screen.height()
    assert win.width() <= screen.width() and win.height() <= screen.height(), win.size()
    win.close()


def _no_page_is_wider_than_a_small_screen(app, tmp):
    """On a 1024 x 768 screen the button "Bring in a video" was cut off at the edge, with no way to reach it."""
    from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea, QWidget
    from studio.shell import services, widgets as w
    from studio.shell.window import MainWindow
    s = services.default(speed=0); s._projects_dir = str(tmp / "videos")
    win = MainWindow(s, show_first_run=False)
    win.setWindowState(Qt.WindowState.WindowNoState); win.setMinimumSize(300, 300); win.resize(1024, 690); win.show()
    win.new_project("My first video")
    (tmp / "A_long_file_name_from_a_camera_or_a_phone_2026-12-24.mp4").write_bytes(b"0" * 2000)
    win.project.bring_in(str(tmp / "A_long_file_name_from_a_camera_or_a_phone_2026-12-24.mp4"))
    for name, page in win.pages.items():
        win.go(name); app.processEvents()
        for area in page.findChildren(QScrollArea):
            wide, room = area.widget().minimumSizeHint().width(), area.viewport().width()
            widest = [(type(x).__name__, x.objectName(), x.text()[:60] if hasattr(x, "text") else "", x.minimumSizeHint().width())
                      for x in area.widget().findChildren(QWidget) if x.isVisible() and x.minimumSizeHint().width() > 200]      # it failed now and then: this says why
            assert wide <= room * ROOM, (name, wide, room, widest)
    win.go("ai"); page, area = win.pages["ai"], win.pages["ai"].findChild(QScrollArea)
    for choice in list(page.first.buttons):
        page.pick(choice); app.processEvents(); app.processEvents()
        wide, room = area.widget().minimumSizeHint().width(), area.viewport().width()
        assert wide <= room * ROOM, (choice, wide, room)
    pair = page.findChild(w.SideBySide)
    assert pair is not None and pair.isAncestorOf(page.panel)
    review = win.rooms["review"]; review.round_rel = "reviews/long"
    os.makedirs(win.project.path(review.round_rel))
    caption = "a caption with a good many words in it that goes on to a second line"
    Path(win.project.path(review.round_rel + "/findings.json")).write_text(json.dumps(
        {"findings": [{"group": "yes", "action": {"type": "caption_text", "t": 12.5, "text": caption}}]}), encoding="utf-8")
    review._tick_boxes()
    assert review.ai_result.minimumSizeHint().width() <= 600, review.ai_result.minimumSizeHint().width()
    assert caption in [x.text() for x in review.ai_result.findChildren(QLabel)]
    win.project.mark_reviewed = lambda *a: None              # it has no finished edit here
    review.boxes[0][0].setChecked(True); review.save_answers()
    saved = json.loads(Path(win.project.path(review.round_rel + "/decisions.json")).read_text(encoding="utf-8"))
    assert saved["decisions"][0]["ask"].endswith(caption) and saved["decisions"][0]["answer"] == "yes"
    for name, wanted in (("script", "bring_in"), ("record", "bring_in"), ("record", "check_camera")):
        win.go(name); app.processEvents()
        button = win.pages[name].findChild(QPushButton, wanted)
        right = button.mapTo(win, button.rect().bottomRight())
        assert right.x() < win.width() and right.y() < win.height(), (name, wanted, right)
    bar = win.library.findChild(QScrollArea).verticalScrollBar()
    for i in range(4):                                       # with more videos My videos opened with its heading hidden
        win.go("library"); win.library.ask_name(); app.processEvents()
        win.new_project("Video %d" % i); app.processEvents(); win.go("library")
        for _ in range(5): app.processEvents()
    assert bar.maximum() > 0 and bar.value() == 0
    area = win.library.findChild(QScrollArea)
    assert area.widget().minimumSizeHint().width() <= area.viewport().width() * ROOM      # five videos: fewer to a row
    win.library.grid_w.resize(1100, 600); assert win.library.grid_w.across == 3
    win.library.grid_w.resize(500, 600); assert win.library.grid_w.across == 2
    win.go("settings"); app.processEvents(); app.processEvents()
    page = win.pages["settings"].findChild(QScrollArea).widget()
    last = max(x.mapTo(page, x.rect().bottomLeft()).y() for x in page.findChildren(QLabel) if x.isVisible())
    assert page.height() - last < 150, (page.height(), last)                             # no empty screen under the last card
    win.go("library"); app.processEvents()
    bar.setValue(20); win.go("edit"); app.processEvents(); win.go("library"); app.processEvents()
    assert bar.value() == 20                                 # and it stays where the person left it
    win.close()


def _the_last_page_of_the_tour_shows_the_way_on():
    from studio.shell import services
    from studio.shell.download import Downloader
    from studio.shell.first_run import STEPS, FirstRun
    s = services.default(speed=0)
    first, went = FirstRun(s, Downloader(s)), []
    first.finished.connect(went.append)
    for _ in range(STEPS - 1): first.next.click()
    assert went == [] and not first.next.isHidden() and first.next.text() == "Go to My videos"
    first.next.click()
    assert went == []                                    # a double click on the Next before
    first.moved.stop(); first.next.click()
    assert went == ["library"]
    first.back.click()
    assert first.next.text() == "Next"


def _settings_has_two_columns_only_where_they_fit(app):
    from PySide6.QtWidgets import QBoxLayout, QScrollArea
    from studio.shell import services, widgets as w
    from studio.shell.settings_page import SettingsPage
    s = services.default(speed=0)
    long = "C:\\Users\\" + "\\".join("Folder%d" % i for i in range(20))
    for path in ("folders.projects", "music.folder", "folders.blender"): s.settings.set(path, long)
    page = SettingsPage(s); page.show()
    shown = page.controls["folders.projects"].shown.text()
    assert shown != long and shown.replace("\u200b", "") == long == s.settings.get("folders.projects")
    for wide, way in ((1700, QBoxLayout.LeftToRight), (760, QBoxLayout.TopToBottom), (1700, QBoxLayout.LeftToRight)):
        page.resize(wide, 700); app.processEvents()
        assert page.findChild(w.SideBySide).lay.direction() == way, wide
    pair = w.SideBySide(w.button("Left"), w.button("Right")); pair.setFixedWidth(660); pair.show(); app.processEvents()
    assert pair.lay.direction() == QBoxLayout.LeftToRight
    pair.pair[0].setText("A long button " * 8); app.processEvents(); app.processEvents()
    assert pair.lay.direction() == QBoxLayout.TopToBottom            # one side needs more room, in the same window
    pair.close()
    assert page.findChild(QScrollArea).horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    page.close()


def _a_dialog_is_no_larger_than_the_screen(app):
    from PySide6.QtWidgets import QDialog
    from studio.shell import widgets as w
    room, dialog = app.primaryScreen().availableGeometry(), QDialog()
    w.fit_dialog(dialog, 5000, 5000)
    assert room.contains(dialog.geometry()) and dialog.height() <= room.height() - 40         # and Windows' title bar
    w.fit_dialog(dialog, 300, 200)
    assert (dialog.width(), dialog.height()) == (300, 200)


def _a_video_is_looked_for_in_the_videos_folder(tmp):
    from PySide6.QtCore import QStandardPaths
    from PySide6.QtWidgets import QFileDialog
    from studio.shell import services
    folder, asked = tmp / "Videos", []
    folder.mkdir()
    where, ask = QStandardPaths.writableLocation, QFileDialog.getOpenFileName
    QStandardPaths.writableLocation = lambda _kind: str(folder)
    QFileDialog.getOpenFileName = lambda *said: asked.append(said[2]) or ("", "")
    try: services.default(speed=0)._pick_file()
    finally: QStandardPaths.writableLocation, QFileDialog.getOpenFileName = where, ask
    assert asked == [str(folder)]


def _buttons_go_on_to_a_second_line(app):
    from studio.shell import widgets as w
    row = w.flow(*[w.button("A button with some words") for _ in range(3)])
    row.resize(5000, 400); row.show(); app.processEvents()
    assert len({b.y() for b in row.findChildren(type(w.button("x")))}) == 1
    row.resize(row.minimumSizeHint().width() + 10, 400); app.processEvents()
    assert len({b.y() for b in row.findChildren(type(w.button("x")))}) == 3
    row.close()


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    the_app = QApplication(["test"])
    _a_list_rebuilt_quickly_leaves_no_window_of_its_own(the_app)
    _the_download_list_is_not_rebuilt_for_every_step_of_progress()
    _the_bar_says_when_it_unpacks(the_app)
    _pause_while_unpacking_says_what_happens()
    _the_welcome_page_fits_what_is_here()
    _a_studio_from_before_the_optional_parts_is_not_stopped(the_app)
    _the_voice_follower_alone_is_offered(the_app)
    _settings_says_when_the_part_check_has_ended(the_app)
    _the_last_page_of_the_tour_shows_the_way_on()
    _buttons_go_on_to_a_second_line(the_app)
    _settings_has_two_columns_only_where_they_fit(the_app)
    _a_dialog_is_no_larger_than_the_screen(the_app)
    _a_video_is_looked_for_in_the_videos_folder(Path(os.environ["STUDIO_HOME"]))
    _no_page_is_wider_than_a_small_screen(the_app, Path(os.environ["STUDIO_HOME"]))
    _the_real_window_fits_a_small_screen(the_app)
    print("windows passed")
