"""The Pictures and Music pages where the Edit room has them, with the real store and a stand-in for the jobs.
SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


def test_extras_in_edit(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(root), str(root / "tests")]), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(tmp_path / "home"), HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               LOCALAPPDATA=str(tmp_path), APPDATA=str(tmp_path), QT_QPA_PLATFORM="offscreen", QT_OPENGL="software", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=120, env=env, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0 and "extras passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


def main(root):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel
    from test_pictures_page import picture, project, put
    from studio.rooms import version_player
    from studio.shell import services, widgets as w
    from studio.shell.window import MainWindow

    class Job(QObject):
        step = Signal(int, int, str); sub = Signal(int, int, str); eta = Signal(int); note = Signal(str, str); ask = Signal(str, object)
        artifact = Signal(str, str); not_answering = Signal(bool); finished = Signal(str, str, object)
        id = "stub"
        def answer(self, _id, value): pass
        def cancel(self): self.finished.emit("cancelled", "", None)

    app = QApplication([]); p = project(root / "projects")
    svc = services.default(speed=0); jobs = []
    svc._projects_dir, svc.parts_ready = str(root / "projects"), lambda: True
    svc.job_busy = lambda: bool(jobs) and jobs[-1][1] is not None
    svc.jobs.interrupted = lambda folder: []; svc.settings.set("app.chime", False)
    def start(kind, params, folder): jobs.append([params, Job(), kind]); return jobs[-1][1]
    svc.start_job = start
    def end(status="done", result=None): job, jobs[-1][1] = jobs[-1][1], None; job.finished.emit(status, "", result); QTest.qWait(20)

    win = MainWindow(svc, show_first_run=False); win.show(); win.set_project(p, "edit"); room = win.rooms["edit"]; page = room.stack.currentWidget
    put(p.path("edit_v001/broll/approved.json"), {"version": 2, "video": "Talk_take_01_16x9", "corner": "right", "approved": [
        {"t0": 6.0, "t1": 9.0, "take0": None, "take1": None, "line": "x", "layout": "full", "motion": "in", "focus": [.5, .5], "candidate": picture(1)}]})
    room.show_done("edit_v001"); assert room.to_pictures.isEnabled() and room.added_card.isHidden()
    room.to_pictures.click(); assert page() is room.pictures

    # the job runs while the person is elsewhere: its end is told in its own words, and Edit shows what it said
    room.pictures.make.click(); assert jobs[-1][2] == "broll_apply" and room.pictures.running()
    win.go("record"); room.refresh(); assert page() is room.pictures; win.go("record")
    for shape in ("16x9", "9x16"): put(p.path("edit_v001/Talk_take_01_%s_broll.mp4" % shape), "with pictures")
    said = []; say = win.say; win.say = lambda text, *a: (said.append(text), say(text, *a))
    end(result={"videos": {s: "edit_v001/Talk_take_01_%s_broll.mp4" % s for s in ("16x9", "9x16")}, "variant": "broll", "warnings": ["One picture was left out."]})
    assert said == ["Version 1 with pictures is ready. Open Edit to watch or export it."], said
    win.go("edit"); assert page() is room.done and room.added_words.text() == "One picture was left out." and not room.added_card.isHidden()
    assert p.edit("edit_v001")["accepted"] == {"16x9": "broll", "9x16": "broll"}
    assert version_player.render_clip(p, p.edit("edit_v001"), "16x9").path.name == "Talk_take_01_16x9_broll.mp4"          # what is watched is what is exported
    os.remove(p.path("edit_v001/Talk_take_01_16x9_broll.mp4"))
    assert version_player.render_clip(p, p.edit("edit_v001"), "16x9").path.name == "Talk_take_01_16x9.mp4"

    room.show_done("edit_v001"); words = room.findChild(QLabel, "source_16x9").text()
    assert "is not there any more" in words and "_broll" not in words, words

    # another room's job ends: the buttons of the page in sight come back
    room.to_pictures.click(); jobs.append([{}, Job(), "review"]); room.pictures.refresh(); assert not room.pictures.make.isEnabled()
    win.job_started(win.rooms["review"], jobs[-1][1]); win.rooms["review"].reviewed_folder = "edit_v001"
    jobs[-1][1] = None; win.job_ended(win.rooms["review"], None, "cancelled"); assert room.pictures.make.isEnabled()
    # a question brings its own page back
    room.pictures.make.click(); room.stack.setCurrentWidget(room.done); jobs[-1][1].ask.emit("a", {"kind": "send", "title": "?"}); assert page() is room.pictures
    room.stack.setCurrentWidget(room.done); room.show_extras(room.pictures); assert page() is room.pictures; end("cancelled")
    # the window waits for a picture that is being copied
    gate = threading.Event(); room.pictures.work = w.Work(gate.wait); room.pictures.work.finished.connect(room.pictures._copied); room.pictures.work.start()
    win.close(); assert win.isVisible(); closed = []; win._resume_close = lambda: closed.append(1); gate.set()
    for _ in range(300):                                     # short waits: the copy's thread needs its turn
        if closed: break
        QTest.qWait(10); time.sleep(.005)
    assert closed == [1] and room.copies() == []; win._closing = False
    room.pictures._view_away(); room.show_done("edit_v001")

    # Music, and back to the same version; another room and back keeps the page
    svc.settings.set("music.folder", str(root / "music")); (root / "music").mkdir()
    room.to_music.click(); assert page() is room.music
    if jobs[-1][1] is not None:
        win.go("record"); end("failed"); assert said[-1] == "The music folder could not be read. Open Edit to see why.", said
    win.go("record"); win.go("edit"); assert page() is room.music
    room.music._go_back(); assert page() is room.done and room.shown_edit == "edit_v001"
    room.to_pictures.click(); room.pictures.use_without(); assert page() is room.done and room.added_card.isHidden() and p.edit("edit_v001")["accepted"]["9x16"] == "plain"
    # a new version takes the pictures over by itself, and its video is made with them
    for shape in ("16x9", "9x16"): put(p.path("edit_v001/Talk_take_01_%s_broll.mp4" % shape), "with pictures"); p.accept("edit_v001", shape, "broll")
    put(p.path("edit_v001/broll/media/commons_1.bin"), "the original"); put(p.path("edit_v001/broll/media/commons_1.json"), picture(1))
    def new(folder, **more):
        from test_pictures_page import describe
        for shape in ("16x9", "9x16"): put(p.path("%s/Talk_take_01_%s.mp4" % (folder, shape)), "made up"); put(p.path("%s/_build/Talk_take_01_%s_segs.json" % (folder, shape)), describe(range(8)))
        room.job_base = more.get("base") or p.data["kept_edit"]; room.view.stopping = False; before = len(jobs); room.came_from = room.setup; room.other, room.then_review = None, more.get("review", False)
        room.job, room.job_edit, room.job_take, room.job_options, room.job_decided = Job(), folder, "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"]}, {"source": None, "dropped": False}
        room._job_ended("done", "", {"edit": folder}); QTest.qWait(30); return jobs[before:]
    room.show_done("edit_v001"); (job,) = new("edit_v002", review=True); asked = []; room._review_now = lambda q, f: asked.append(f)
    assert job[2] == "broll_apply" and job[0] == {"edit": "edit_v002", "shapes": ["16x9", "9x16"]} and page() is room.pictures and asked == []
    for shape in ("16x9", "9x16"): put(p.path("edit_v002/Talk_take_01_%s_broll.mp4" % shape), "with pictures")
    end(result={"videos": {s: "edit_v002/Talk_take_01_%s_broll.mp4" % s for s in ("16x9", "9x16")}, "variant": "broll"})
    assert page() is room.done and room.carried_words.text() == "Taken over: 1 picture from Version 1." and asked == ["edit_v002"] and p.edit("edit_v002")["accepted"]["16x9"] == "broll"
    # one choice leaves them out, and brings them back
    room.carried_btn.click(); assert set(p.edit("edit_v002")["accepted"].values()) == {"plain"} and "left out" in room.carried_words.text()
    assert new("edit_v003") == [] and "not in this video yet" in room.carried_words.text() and room.carried_btn.isHidden()          # left out stays left out, and nothing is lost
    room.show_done("edit_v002"); room.carried_btn.click(); assert set(p.edit("edit_v002")["accepted"].values()) == {"broll"} and room.carried_btn.text().endswith("without them")
    # stopped: the plain video stays, and no review starts by itself later
    p.keep("edit_v002"); del asked[:]; (job,) = new("edit_v004", review=True); end("cancelled"); assert room.laying is None and asked == [] and not p.edit("edit_v004").get("accepted")
    # made from the cuts of an older version: that one counts. A shape without pictures stays so
    p.keep("edit_v002"); p.accept("edit_v001", "16x9", "broll"); p.accept("edit_v001", "9x16", "plain")
    (job,) = new("edit_v005", base="edit_v001"); assert p.edit("edit_v005")["carried"]["from"] == "edit_v001" and job[0]["shapes"] == ["16x9"]
    # the video cannot be switched to: nothing waits any longer
    room.laying = (*room.laying[:2], True); end(result={"videos": {"16x9": "x"}, "variant": "broll"}); assert room.laying is None and asked == []
    # one shape's file is gone: the other comes back, and the card says what is so
    e = p.edit("edit_v002"); room.pictures._view_away(); room.show_done("edit_v002"); room.carried_btn.click(); os.remove(p.path("edit_v002/Talk_take_01_9x16_broll.mp4"))
    room.show_done("edit_v002"); room.carried_btn.click(); assert e["accepted"] == {"16x9": "broll", "9x16": "plain"} and "left out" not in room.carried_words.text() and "without" in room.carried_btn.text()
    # a save that fails half way loses no way back
    put(p.path("edit_v002/Talk_take_01_9x16_broll.mp4"), "x"); p.accept("edit_v002", "9x16", "broll"); room.show_done("edit_v002"); accept = p.accept
    def half(folder, shape, v): return accept(folder, shape, v) if shape == "16x9" else (_ for _ in ()).throw(OSError("full"))
    p.accept = half; room.carried_btn.click(); p.accept = accept; assert e["accepted"] == {"16x9": "plain", "9x16": "broll"}
    room.carried_btn.click(); room.carried_btn.click(); assert e["accepted"] == {"16x9": "broll", "9x16": "broll"}
    # what the person added to it stays; what is chosen and not in it is said
    e["carried"]["what"] = ["broll"]; e["accepted"] = {"16x9": "broll_music", "9x16": "broll"}; from studio.rooms import edit as edit_room
    put(p.path("edit_v002/Talk_take_01_16x9_music.mp4"), "x"); was, edit_room.up_to_date = edit_room.up_to_date, lambda *_: True
    room.show_done("edit_v002"); room.carried_btn.click(); assert e["accepted"] == {"16x9": "music", "9x16": "plain"}; edit_room.up_to_date = was
    e["carried"].update(what=["broll", "music"], left_out={}); put(p.path("edit_v002/music/approved.json"), {"version": 2, "approved": [{"x": 1}]}); e["accepted"] = {"16x9": "broll", "9x16": "broll"}
    room.show_done("edit_v002"); assert "The music is chosen, but not in this video yet" in room.carried_words.text() and "pictures are" not in room.carried_words.text()
    room.leaving_app(); print("extras passed")


if __name__ == "__main__": main(Path(sys.argv[1]))
