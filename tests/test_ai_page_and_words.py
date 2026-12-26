"""What the pages say is true: the AI that is in use, what is made and not exported, and where a missing part comes from.
SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LONG = "My_morning_routine_and_why_it_works_go"            # 38 letters


def test_the_ai_page_and_the_words_of_the_rooms(tmp_path):
    """In a process of its own: other tests make a Qt app that cannot have windows."""
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(tmp_path / "home"),
               QT_QPA_PLATFORM="offscreen", QT_OPENGL="software")
    proc = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=60, env=env, text=True, errors="replace")
    assert proc.returncode == 0 and "words passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


def _the_ai_page_shows_the_ai_in_use(app, services, w):
    from studio.shell.window import MainWindow
    svc = services.default(speed=0)
    win = MainWindow(svc); win.show(); app.processEvents()
    main, tour = win.pages["ai"], win.first.ai
    ticked = lambda page: [v for v, b in page.first.buttons.items() if b.isChecked()]
    assert ticked(main) == ["none"]
    tour.pick("claude_code"); tour.use_btn.click()               # the tour has a page of its own
    assert svc.providers.current().id == "claude_code"
    win.end_first_run("library"); win.go("ai"); app.processEvents()
    assert ticked(main) == ["claude_code"] and any(x.text().startswith("Using Claude Code CLI.") for x in main.panel.findChildren(w.QLabel))
    main.pick("codex"); win.go("ai")                             # looking at another one, and the rail pressed again
    svc.provider_signals.choices_changed.emit(); svc.settings.set("app.chime", False)
    assert ticked(main) == ["codex"] and svc.providers.current().id == "claude_code"
    win.go("library"); win.go("ai")                              # left without choosing it
    assert ticked(main) == ["claude_code"]
    main.pick("codex"); tour.pick("none"); tour.use_btn.click()  # changed elsewhere
    assert ticked(main) == ["none"]
    said = " ".join(x.text() for x in main.panel.findChildren(w.QLabel))
    assert "ever sent anywhere" not in said and "your search words" in said
    main.pick("local"); main.local_url.setText("http://localhost:11434/v1"); main.local_model.setText("llava"); main.use_btn.click()
    assert svc.providers.current().id == "local" and ticked(main) == [] and main.note.text().startswith("Local AI selected")
    win.close()


def main(root):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QLabel, QScrollArea
    from studio.project.store import Project
    from studio.shell import services, widgets as w
    from studio.shell.window import MainWindow

    app = QApplication([])
    w.QLabel = QLabel
    _the_ai_page_shows_the_ai_in_use(app, services, w)

    class Job(QObject):
        step = Signal(int, int, str); sub = Signal(int, int, str); eta = Signal(int); note = Signal(str, str); ask = Signal(str, object)
        artifact = Signal(str, str); not_answering = Signal(bool); finished = Signal(str, str, object)
        id = "stub"

    svc = services.default(speed=0); svc.fake, svc._projects_dir = False, str(root)
    svc.jobs.interrupted = lambda folder: []; svc.settings.set("app.chime", False)
    svc.providers.choose("none")                                  # the first part left another one
    p = Project.create("Morning", str(root))
    take = Path(p.path("takes/" + LONG + ".mp4")); take.parent.mkdir(exist_ok=True); take.write_bytes(b"x"); p.refresh()
    folder = Path(p.path("edit_v001")); folder.mkdir()
    (folder / (LONG + "_16x9.mp4")).write_bytes(b"x"); (folder / (LONG + "_16x9_QA.json")).write_text('{"fails": 0, "warns": 0, "results": []}')
    p.record_edit("edit_v001", "job", "done", "takes/" + take.name, {"shapes": ["16x9"]}, {"videos": {"16x9": {"file": "edit_v001/" + LONG + "_16x9.mp4"}}})
    win = MainWindow(svc, show_first_run=False); win.setMinimumSize(300, 300); win.resize(822, 594); win.show()
    win.set_project(p, "review")
    edit, review, publish, podcast = (win.rooms[r] for r in ("edit", "review", "publish", "podcast"))

    def fits(room, what):
        app.processEvents(); app.processEvents()
        for area in room.findChildren(QScrollArea):
            assert not area.isVisible() or area.horizontalScrollBar().maximum() == 0, (what, area.horizontalScrollBar().maximum())
    fits(review, "review")
    shown = review.source.text().replace("\u200b", "")
    assert shown == "Wide video · edit_v001/" + LONG + "_16x9.mp4", shown
    assert not review.history.isVisible(), review.history.text()                         # no AI: not a word about its reviews
    win.grab().save(str(root / "review.png"))

    svc.providers.choose("claude_code"); jobs = []
    svc.start_job = lambda *a: jobs.append(Job()) or jobs[-1]
    review.refresh()
    assert review.history.text() == "No saved AI reviews." and review.history.isVisible()
    for status in ("failed", "cancelled"):
        review.review_with_my_ai()
        assert review.view.title.isVisible() and "Your AI is reviewing Version 1" in review.view.title.text()
        jobs[-1].finished.emit(status, "The plan is used up.", None)
        assert not review.view.title.isVisible() and review.view.end.isVisible(), status

    win.go("publish"); fits(publish, "publish")
    wide, tall = publish.parts["16x9"], publish.parts["9x16"]
    assert (wide["pill"].word, wide["note"].text()) == ("Not exported yet", "Choose Export in Edit.") and wide["go"].isVisible()
    assert tall["pill"].word == "Not made"

    win.go("edit"); edit.show_done("edit_v001"); fits(edit, "edit")
    assert edit.shape_rows["16x9"]["one"].text() == "Export Version 1"
    edit.show_setup()
    said = " ".join(x.text() for x in edit.setup.findChildren(QLabel))
    assert "press Pictures or Music" in said and "later version" not in said
    from studio.setup import packs
    for main_parts, place in ((False, 'It comes with "Get the parts"'), (True, "You can get it in Settings")):
        for part in svc.setup.status(): svc.setup._set(part.name, "ready" if main_parts and part.name not in packs.OPTIONAL else "missing")
        for name, room in (("edit", edit), ("podcast", podcast)):
            win.go(name)
            assert place in room.echo_note.text(), (name, room.echo_note.text())
        win.go("settings"); assert win.pages["settings"].get_extras.isVisible() == main_parts
    page = win.pages["settings"]
    assert page.reviewer_boxes["qa"].text() == "Final checker" and not page.facts.isVisible()
    page.s.set("migrated_from", "C:/old")
    page.refresh(); assert page.facts.text().replace("\u200b", "") == "Your settings were brought over from the old tools: C:/old"
    fits(page, "settings")
    win.job_room = None; win.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
    print("words passed")
