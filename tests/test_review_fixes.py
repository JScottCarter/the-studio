"""Saved review to Edit, with no AI calls or real recording. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from studio.jobs import analysis_cache, review_fixes
from studio.jobs.adapters import replay


def put(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf8")


def fixture(root):
    take = root / "takes/sample.mp4"
    old = root / "edit_v005"
    work = old / "_build/sample"
    rnd = old / "review/round_1"
    params = dict(take="takes/sample.mp4", source="outside", shapes=["16x9"], look="style:dramatic",
                  beauty=20, noisy_room=False, out=old.name)
    put(take, "synthetic source")
    put(root / "sample.txt", "script")
    put(root / "jobs/base/job.json", dict(params=params, kind="make_video", status="done"))
    put(root / "jobs/base/analysis_inputs.json", analysis_cache.inputs(take))
    put(work / "source/sample_QA.json", dict(results=[["PASS", "ok"]]))
    put(work / "words.json", dict(words=[dict(w="test", t0=0, t1=1)]))
    put(work / "face.json", [])
    put(work / "plan_written.json", dict(asked="[]", sha="original"))
    put(old / "sample_edit.json", dict(take=str(take), fps=30, start=1, end=7, cuts=[[3, 4]],
        shots=[dict(t0=1, t1=3, face=[1, 2, 3], size="wide"), dict(t0=4, t1=7, face=[1, 2, 3], size="wide")]))
    put(old / "sample_16x9.mp4", "reviewed video")
    put(old / "sample_16x9_QA.json", dict(fails=0, warns=0, results=[]))
    put(old / "_build/sample_16x9_segs.json", dict(segs=[
        ["take", 1, 3, None, None, 0], ["take", 4, 7, None, None, 2]]))
    srt = "1\n00:00:02,503 --> 00:00:04,000\nKeep all\nthe words.\n"
    (old / "sample_16x9.srt").write_text(srt, encoding="utf8")
    (old / "sample.srt").write_text(srt, encoding="utf8")
    put(rnd / "facts.json", {"video": "sample_16x9.mp4"})
    put(rnd / "findings.json", {"findings": [
        dict(group="auto", action=dict(type="voice_gaps", db=3), what="Room tone"),
        dict(group="person", action=dict(type="none"), what="Check the join"),
        dict(group="lane", action=dict(type="voice_gaps", db=-6), what="Set aside"),
        dict(group="auto", action=dict(type="caption_break", t=2.5, text="Keep\nall the words."), what="Wrap"),
        dict(group="yes", action=dict(type="caption_text", t=2.5, text="Replace words"), what="New words"),
    ]})
    entry = dict(folder=old.name, status="done", take=params["take"], job="base",
                 videos={"16x9": {"file": old.name + "/sample_16x9.mp4"}},
                 reviews=[dict(round="edit_v005/review/round_1")])
    put(root / "project.json", dict(kept_edit=old.name, edits=[entry]))
    return entry


def snapshot(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("ids", [[0], [3], [0, 3]])
def test_selected_changes_reach_normal_edit_job(tmp_path, ids):
    from studio.jobs import api
    review = review_fixes.load(tmp_path, fixture(tmp_path))
    assert list(review.choices) == [0, 3]
    params = review.request(ids, "edit_v006")
    api._validate(str(tmp_path), "make_video", params)
    assert params["beauty"] == 20 and params["look"] == "style:dramatic"
    source = snapshot(tmp_path)
    job = dict(project=str(tmp_path), kind="make_video", id="next", params=params)
    put(tmp_path / "jobs/next/job.json", job)
    dest = tmp_path / params["out"]

    class Render(replay.ReplayIO):
        def engine(self, argv, on_line, stdin=False):
            assert "--yes" not in argv and "review_run.py" not in str(argv)
            path = Path(argv[argv.index("--fixes") + 1])
            assert path == dest / "review_fixes.json"
            fixes = analysis_cache.read(path)
            assert fixes["polish"] == ({"gaps": 3} if 0 in ids else {})
            assert fixes["captions"] == ([dict(t=4.55, lines=["Keep", "all the words."])] if 3 in ids else [])
            log = "PLAN keeping the plan you changed by hand\n"
            caption = "Keep all\nthe words."
            if 0 in ids:
                log += "EDIT POLISH gaps 3\n"
                (dest / "_build/sample_16x9_voice_polished.wav").write_bytes(b"x"*64)
            if 3 in ids:
                caption = "Keep\nall the words."
            (dest / "_build/sample_log.txt").write_text(log, encoding="utf8")
            (dest / "sample_16x9.srt").write_text("1\n00:00:02,503 --> 00:00:04,000\n" + caption + "\n")
            on_line(f"EDIT wrote {dest / 'sample_16x9.mp4'} 1 MB", "out")
            return 0

    from studio.jobs.adapters import make
    io = Render([])
    make(job, io).run()
    assert io.out[-1] == "DONE", io.out
    assert not io.questions and not io.chats
    assert all(p.read_bytes() == content for p, content in source.items())


@pytest.mark.parametrize("change", ["review", "kept", "script", "take", "already_exists", "injected", "missing_output"])
def test_refuses_stale_or_unverified_fixes(tmp_path, change):
    entry = fixture(tmp_path)
    params = review_fixes.load(tmp_path, entry).request([0, 3], "edit_v006")
    if change == "review": put(tmp_path / entry["reviews"][0]["round"] / "findings.json", {"findings": []})
    if change == "kept": put(tmp_path / "project.json", dict(kept_edit="edit_v004", edits=[entry]))
    if change == "script": put(tmp_path / "sample.txt", "new draft")
    if change == "take":
        file = tmp_path / params["take"]; put(file, "a different take")
        os.utime(file, (file.stat().st_atime, file.stat().st_mtime + 1))         # Windows' clock may not have moved since the first one
    if change == "already_exists": put(tmp_path / "edit_v006/existing", "keep this")
    if change == "injected": params["review_selection"]["selected"] = [4]
    put(tmp_path / "jobs/next/job.json", {})
    source = snapshot(tmp_path)
    passes = [(["EDIT wrote sample_16x9.mp4 1 MB"], 0)] if change == "missing_output" else []
    lines, io = replay.run(dict(project=str(tmp_path), kind="make_video", id="next", params=params), passes)
    assert lines[-1].startswith("FAILED ") and not io.questions
    assert all(p.read_bytes() == content for p, content in source.items())


@pytest.mark.parametrize("error", ["polish", "moved", "changed", "new_plan"])
def test_no_false_success_after_partial_processing(tmp_path, error):
    review = review_fixes.load(tmp_path, fixture(tmp_path))
    new = tmp_path / "edit_v006"
    build = new / "_build"
    build.mkdir(parents=True)
    (build / "sample_16x9_voice_polished.wav").write_bytes(b"x" * 100)
    log = "EDIT POLISH gaps 3\n"
    if error != "new_plan": log += "PLAN keeping the plan you changed by hand\n"
    if error == "polish": log += "EDIT the mastering orders were NOT put on the voice\n"
    (build / "sample_log.txt").write_text(log, encoding="utf8")
    cap = (tmp_path / "edit_v005/sample_16x9.srt").read_text()
    if error == "moved": cap = cap.replace("02,503", "02,602")
    if error == "changed": cap = cap.replace("all", "some")
    (new / "sample_16x9.srt").write_text(cap)
    with pytest.raises(ValueError):
        review_fixes.verify(new, review, [review.choices[0]])


def test_no_rewrites_and_no_invalid_levels(tmp_path):
    entry = fixture(tmp_path)
    actions = [dict(type="caption_break", t=2.5, text="Changed words."), dict(type="voice_gaps", db=-6),
               dict(type="voice_gaps", db=99), dict(type="caption_break", t=100, text="Keep\nall the words."),
               dict(type="cut", t=3)]
    put(tmp_path / entry["reviews"][0]["round"] / "findings.json",
        {"findings": [dict(group="auto", action=a) for a in actions]})
    assert not review_fixes.load(tmp_path, entry).choices


def test_saved_review_window(tmp_path):
    home = str(tmp_path / "Studio")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_OPENGL="software", STUDIO_HOME=home,
               HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home, PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    r = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "window passed" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication, QPushButton, QLabel
    from studio.project.store import Project
    from studio.shell import services
    from studio.shell.window import MainWindow

    app = QApplication([])
    root = Path(sys.argv[1])
    entry = fixture(root)
    rnd = root / entry["reviews"][0]["round"]
    found = json.loads((rnd / "findings.json").read_text(encoding="utf8"))
    found["findings"][1]["by"] = ["colorist", "qa"]
    put(rnd / "findings.json", found)
    put(rnd / "models.json", {"colorist": "Opus", "copy-editor": "Haiku"})
    p = Project(str(root), dict(name="Synthetic", stem="sample", options={}, takes=[], edits=[entry],
                                 kept_edit=entry["folder"], source="outside", reviewed=None, finished={}))
    p.refresh()
    svc = services.default(speed=0)
    svc._projects_dir = str(root)
    svc.parts_ready = lambda: True
    svc.fake = False
    svc.jobs.interrupted = lambda folder: []
    calls = []

    def start(kind, params, project):
        calls.append((kind, params))
        return services.RoomJob(svc, "standin")

    svc.start_job = start
    win = MainWindow(svc, show_first_run=False)
    win.show()
    win.set_project(p, "review")
    room, editor = win.rooms["review"], win.rooms["edit"]
    app.processEvents()
    room.findChild(QPushButton, "review_details").click()
    assert any(label.text() == "Check the join" and label.isVisible() for label in room.findChildren(QLabel))
    shown = {label.text() for label in room.findChildren(QLabel)}
    assert any(t.startswith("Colorist: ") for t in shown) and "2. For you to check · colorist (Opus), final checker" in shown
    # a review that was stopped: what came is shown, and who is missing
    put(rnd / "unfinished.json", {"missing": ["qa", "showrunner"]})
    room.reviewed_folder = entry["folder"]
    room._review_ended("cancelled", "", {"round": entry["reviews"][0]["round"], "findings": 2, "unfinished": ["qa", "showrunner"]})
    app.processEvents()
    shown = {label.text() for label in room.findChildren(QLabel) if label.isVisible()}
    assert any("stopped" in t and "Still missing: showrunner, final checker." in t for t in shown) and not room.view.end.isVisible()
    room._review_ended("cancelled", "", None)
    (rnd / "unfinished.json").unlink(); room.refresh(); app.processEvents()
    room.findChild(QPushButton, "send_to_edit").click()
    assert not calls and win.view == "edit" and editor.stack.currentWidget() == editor.review_page
    assert {label.text() for label in editor.review_page.findChildren(QLabel)} >= {
        "Current", "Proposed", "Keep all\nthe words.", "Keep\nall the words."}
    assert not editor.make_revision.isEnabled() and set(editor.fix_boxes) == {0, 3}
    editor.fix_boxes[0].click()
    editor.findChild(QPushButton, "back_to_review").click()
    assert win.view == "review" and not calls
    room.findChild(QPushButton, "send_to_edit").click()
    assert not editor.make_revision.isEnabled()
    editor.fix_boxes[3].click()
    assert not calls and editor.make_revision.isEnabled()
    editor.make_revision.click()
    assert len(calls) == 1 and calls[0][0] == "make_video"
    assert calls[0][1]["review_selection"]["selected"] == [3]
    assert calls[0][1]["out"] == "edit_v006" and p.data["kept_edit"] == "edit_v005"
    editor.job.finished.emit("failed", "Synthetic failure", None)
    assert p.data["kept_edit"] == "edit_v005"
    editor.view.back_btn.click()
    assert editor.stack.currentWidget() == editor.review_page and editor.fix_boxes[3].isChecked()
    win.close()
    print("window passed")


@pytest.mark.parametrize("look, taken", [("saved:Büro (früh) 50%", True), ("saved:a\nb", False), ("../x", False)])
def test_a_video_with_a_look_of_ones_own_can_be_fixed(tmp_path, look, taken):
    entry = fixture(tmp_path)
    job = tmp_path / "jobs/base/job.json"
    saved = json.loads(job.read_text()); saved["params"].update(look=look, look_version=2, look_settings={"Contrast": 5})
    put(job, saved)
    if not taken:
        with pytest.raises(review_fixes.INVALID): review_fixes.load(tmp_path, entry)
        return
    params = review_fixes.load(tmp_path, entry).request([0], "edit_v006")
    assert params["look"] == look and params["look_settings"] == {"Contrast": 5}


def test_a_moved_caption_is_named_by_where_it_was_said():
    """Its phrase came over from the caption before, so it shows 0.6 s before the second the engine knows it by."""
    from types import SimpleNamespace
    account = SimpleNamespace(cues=[dict(t0=2, t1=4, lines=["a b c"], take=12), dict(t0=4, t1=6, lines=["d e f"], take=14.6)])
    cues, segments = [(c["t0"], c["t1"], c["lines"]) for c in account.cues], [("take", 10, 20, None, None, 0)]
    at = lambda t, text: review_fixes._choice(dict(type="caption_break", t=t, text=text), cues, segments, account).caption["t"]
    assert at(4, "d e / f") == 14.6 and at(2, "a / b c") == 12.05
    assert review_fixes._caption_at(None, 4, 14.05) == 14.05
