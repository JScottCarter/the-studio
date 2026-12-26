"""What was chosen after a version was made is said on its pages, with the button for the video that has it.
Offscreen, made-up talk, no AI. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

import words_stand_in
from studio.rooms import changes as ch, not_yet
from test_decided_cuts import OTHER, TAKE, version

HERE = Path(__file__).resolve().parent


def test_the_line_names_what_the_version_does_not_have(tmp_path):
    p = words_stand_in.project(tmp_path, video=False)
    p.data["edits"], p.data["kept_edit"] = [], None
    p.set_option("decided", None); p.choose_take(TAKE)
    since = []
    words = Path(p.path("edit_v001/_build/Wooden_boat_take_01/words.json")); had = words.read_bytes() if words.is_file() else None
    words.parent.mkdir(parents=True, exist_ok=True); words.write_bytes(had or json.dumps({"version": 1, "words": [{"w": "a", "t0": 1, "t1": 1.2}]}).encode())
    look = lambda n=1, more=lambda p, e: since: not_yet.look(p, "edit_v%03d" % n, more)
    one = version(p, 1, ["4.000-5.000"]); ch.version_made(p, one)
    assert look() is None and look(9) is None and not_yet.look(p, None, None) is None
    ch.remember(p, TAKE, [(4, 5), (60, 61)], [])
    got = look(); assert got["way"] == "cuts"
    assert got["text"] == "Your cut at 1:00 of the recording is not in Version 1 yet. Make the video to use it."
    since.append("another picture style"); assert "(another picture style) comes only with Make the video in Edit" in look()["text"]; since.clear()
    ch.remember(p, TAKE, [(4, 5), (70, 71), (80, 81)], [])
    assert look()["text"] == "2 cuts you chose are not in Version 1 yet. Make the video to use them."
    # a piece that was put back in another version: only Edit's video has that
    ch.remember(p, TAKE, [], [(4, 5)]); got = look()
    assert got["text"].startswith("The words you put back are not in") and got["way"] == "edit"
    p.choose_take(OTHER); assert look()["way"] == "" and "another recording" in look()["text"]; p.choose_take(TAKE)
    # settings alone; and those of another recording are not this one's
    ch.remember(p, TAKE, [(4, 5)], []); since[:] = ["other pauses", "other cuts"]
    got = look(); assert got["way"] == "edit" and "(other pauses) is not in Version 1 yet" in got["text"]
    since[:] = ["another recording", "other pauses"]; assert look() is None; since.clear()
    # captions wait on Cuts and captions
    p.set_option("changes", {"edit_v001": {"pauses": "tidy", "items": [{"kind": "caption", "t": 1.0, "lines": ["x"], "text": "x"}]}})
    got = look(); assert got["way"] == "cuts" and "What you changed (captions) is not in" in got["text"]
    # read again meanwhile: the cut in that line cannot come along
    reading = p.path("takes/new.mp4"); Path(reading).write_bytes(b"x"); ch.remember(p, TAKE, [(4, 5), (70, 71)], [])
    p.set_option("changes", {"edit_v001": {"pauses": "tidy", "items": [{"kind": "pickup", "t0": 69, "t1": 72, "text": "x", "file": "takes/new.mp4"}]}})
    assert "What you changed (a line read again) is not" in look()["text"]
    # put back here, and the version selected now never had it: only this page knows
    p.set_option("changes", {"edit_v001": {"pauses": "tighter", "items": [{"kind": "back", "t0": 4, "t1": 5, "text": "x"}]}}); ch.remember(p, TAKE, [], [])
    p.set_option("pauses", "tighter"); since[:] = ["other pauses"]
    got = look(); assert got["way"] == "cuts" and "(1 piece put back and pauses) is not in" in got["text"] and "comes only" not in got["text"]
    since.clear(); p.set_option("pauses", None)
    # the words cannot be read, so Cuts and captions cannot take the cut up
    p.set_option("changes", None); ch.remember(p, TAKE, [(4, 5), (70, 71)], []); kept = words.read_bytes(); words.unlink()
    assert look()["way"] == "edit"; words.write_bytes(kept); assert look()["way"] == "cuts"
    assert look(1, lambda p, e: sorted(None))["way"] == "cuts", "damaged options stop nothing"
    # a finished voice fits its own cuts only, so the page would leave the new cut out
    p.set_option("changes", None); one["options"]["voice"] = "voice/x.wav"; ch.remember(p, TAKE, [(4, 5), (70, 71)], [])
    got = look(); assert got["way"] == "edit" and "voice track is left out" in got["text"]
    ch.remember(p, TAKE, [(4, 5)], []); since[:] = ["another picture style"]; assert "voice track is left out" in look()["text"]; since.clear()
    ch.remember(p, TAKE, [(4, 5), (70, 71)], []); del one["options"]["voice"]
    # a stopped version has nothing; a finished one has it
    two = version(p, 2, ["4.000-5.000", "70.000-71.000"]); two["status"] = "cancelled"; assert look()["way"] == "cuts"
    two["status"] = "done"; got = look()
    assert got["text"].endswith("is in Version 2, not in Version 1.") and got["way"] == "" and look(2) is None


def test_the_three_pages_say_it(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"): pytest.skip("Need local FFmpeg and ffprobe")
    home = tmp_path / "S"; home.mkdir()
    env = dict(os.environ, PYTHONPATH=str(HERE.parent), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(home), USERPROFILE=str(home), HOME=str(home),
               LOCALAPPDATA=str(home), APPDATA=str(home), QT_QPA_PLATFORM="offscreen", QT_FFMPEG_DECODING_HW_DEVICE_TYPES=",")
    done = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=110, env=env, text=True, errors="replace")
    assert done.returncode == 0 and "window passed" in done.stdout and "Traceback" not in done.stderr, done.stdout + done.stderr


def main(root):
    from time import monotonic

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from studio.shell import services
    from studio.shell.window import MainWindow

    words_stand_in.use()
    app = QApplication([])
    svc = services.default(speed=0)
    svc.fake, svc._projects_dir = False, str(root)
    svc.parts_ready, svc.style_problem = lambda: True, lambda look: ""
    svc.setup.tools = lambda: {"ffmpeg": shutil.which("ffmpeg")}
    svc.jobs.interrupted, svc.providers.ai_on = lambda folder: [], lambda: False
    svc.settings.set("app.chime", False)
    calls, running = [], []

    def start(kind, params, project):
        calls.append((kind, params)); running.append(services.RoomJob(svc, "stub"))
        return running[-1]
    svc.start_job = start
    end = lambda status, reason="", result=None: (running[-1].finished.emit(status, reason, result), app.processEvents())

    def until(test):
        limit = monotonic() + 15
        while not test() and monotonic() < limit: QTest.qWait(10)
        assert test(), c.note.text() + c.not_yet.words.text()

    win = MainWindow(svc, show_first_run=False)
    win.setWindowState(Qt.WindowNoState); win.resize(1366, 728); win.show()
    room = win.rooms["edit"]; c = room.cuts
    p = words_stand_in.project(root); p.refresh = lambda: None; p.choose_take(TAKE)
    win.set_project(p, "edit")
    # what Edit has is what this version was made with
    options = p.edit("edit_v001")["options"]; options["one_size"] = True
    p.data["options"] = {k: options[k] for k in ("pauses", "look", "beauty", "shapes", "one_size") if k in options}
    pages = (("cuts", room.to_cuts, c), ("pictures", room.to_pictures, room.pictures), ("music", room.to_music, room.music))

    def lines(folder="edit_v001"):
        out = []
        for _, button, page in pages:
            room.show_done(folder); button.click()
            if page is c: until(lambda: c.talk is not None)
            assert room.stack.currentWidget() is page
            out.append(page.not_yet.words.text() if page.not_yet.isVisible() else "")
        return out
    assert lines() == ["", "", ""], lines()

    # ---- the repeat is cut, and the next two versions are stopped
    room.show_cuts("edit_v001"); until(lambda: c.talk is not None)
    c.view.pick(5, 5); QTest.qWait(20); c.cut.click()
    word = c.draft.of("cut")[0]["text"].strip(",. ")
    want = "Your cut of “%s” is not in Version 1 yet. Make the video to use it." % word
    assert c.not_yet.isVisible() and c.not_yet.words.text() == want
    c.make.click(); end("cancelled")
    room.show_setup(); room.make.click(); end("cancelled")
    assert lines() == [want] * 3, lines()
    assert c.draft is not None and calls[0][1]["cuts"] == calls[1][1]["cuts"], "and Make the video in Edit has the cut too"

    # ---- the same video from each page: the one that Cuts and captions makes
    for _, button, page in pages:
        room.show_done("edit_v001"); button.click()
        if page is c: until(lambda: c.talk is not None)
        before = len(calls); assert page.not_yet.button.isEnabled() and page.not_yet.button.text() == c.make.text()
        page.not_yet.button.click(); until(lambda: len(calls) > before)
        assert len(calls) == before + 1 and calls[-1] == calls[0], (calls[-1], calls[0])
        room.show_done("edit_v001"); assert not c.not_yet.button.isEnabled() or not svc.job_busy()
        end("cancelled")

    # ---- only a setting: Make the video in Edit, from each page
    c.draft = None; p.set_option("changes", None); p.set_option("decided", None)
    room.show_setup(); room.pauses.buttons["tighter"].click()
    for _, button, page in pages:
        room.show_done("edit_v001"); button.click()
        if page is c: until(lambda: c.talk is not None)
        assert "(other pauses)" in page.not_yet.words.text(), page.not_yet.words.text()
        page.not_yet.button.click(); assert calls[-1][1]["pauses"] == "tighter" and len(calls[-1][1].get("cuts", [])) == len(options.get("cuts", [])), (calls[-1], options); end("cancelled")

    # ---- pressed on another page, and then away and back while the words are read: it still starts once. A no for Edit does not count here
    ch.remember(p, TAKE, [(4, 4.5)], []); c.draft = None; room.show_done("edit_v001"); room.to_music.click(); before = len(calls)
    room.music.not_yet.button.click(); win.go("library"); win.go("edit"); until(lambda: len(calls) > before)
    QTest.qWait(200); assert len(calls) == before + 1 and "4.000-4.500" in calls[-1][1]["cuts"]; end("cancelled")
    ch.remember(p, TAKE, [], []); c.draft = None; room.show_setup(); room.keep_changes.setChecked(False); room.dropped = "edit_v001"
    room.show_done("edit_v001"); room.to_music.click(); room.music.not_yet.button.click()
    assert len(calls[-1][1]["cuts"]) == len(options["cuts"]) and not room.job_decided["dropped"]; end("cancelled"); room.dropped = None
    p.set_option("voice_cleanup", True); p.set_option("remove_echo", True); was = p.edit("edit_v001")["options"]; p.data["source"] = "teleprompter"
    svc.extras_missing = lambda: ["x"]; assert "another voice clean-up" not in room.chosen_since(p, dict(p.edit("edit_v001"), options=dict(was, voice_cleanup=True, remove_echo=False)))
    p.set_option("voice_cleanup", None); p.set_option("remove_echo", None)

    # ---- a small window: nothing sideways, and the page's own button stays in sight
    from PySide6.QtCore import QPoint
    win.resize(853, 480)
    for _, button, page in pages:
        room.show_done("edit_v001"); button.click(); QTest.qWait(80)
        assert "What you chose in Edit since then" in page.not_yet.words.text() and page.not_yet.isVisible() and room.scroll.horizontalScrollBar().maximum() == 0
    room.show_cuts("edit_v001"); QTest.qWait(80)
    in_sight = lambda: c.make.mapTo(win, QPoint(0, c.make.height())).y() <= win.height()
    assert in_sight()
    until(lambda: c.talk is not None); c.view.pick(5, 5); QTest.qWait(20); c.cut.click(); QTest.qWait(80)
    assert in_sight() and c.not_yet.isHidden() and c.msg.text().startswith(want.split(" yet.")[0]) and c.make.isEnabled(), "beside the page's own button"
    win.resize(1366, 728); QTest.qWait(80); assert c.not_yet.isVisible() and "not in" not in c.msg.text()
    if len(sys.argv) > 2:
        win.grab().save(sys.argv[2] + "/cuts.png"); room.show_done("edit_v001"); room.to_music.click(); QTest.qWait(100); win.grab().save(sys.argv[2] + "/music.png")
    c.sound.close(); win.close()
    print("window passed")


if __name__ == "__main__": main(Path(sys.argv[1]))
