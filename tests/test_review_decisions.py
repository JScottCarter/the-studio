"""Grouped decisions and a real, offscreen synthetic comparison. No camera, microphone or AI."""
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Event

import pytest

from studio.jobs import analysis_cache, review_fixes, review_picture
from test_review_fixes import fixture, put, snapshot


def timeline():
    base = dict(kind="take", size="wide", scale=1.5, cx=640, cy=360, W=1280, H=720)
    return dict(fps=30, frame=[1920, 1080], soft=[{"rec": 60, "in": 90, "n": 5}],
                parts=[dict(base, rec=0, n=60, **{"in": 30}), dict(base, rec=60, n=180, **{"in": 120})],
                segs=[["take", 1, 3, None, None, 0], ["take", 4, 10, None, None, 2]])


def generated(root):
    entry = fixture(root)
    folder = root / entry["folder"]
    source = root / "takes/sample.mp4"
    ff = shutil.which("ffmpeg")
    assert ff
    # The fixture uses dummy bytes. Replace only our placeholders in this fresh directory.
    assert source.read_bytes() == b'"synthetic source"'
    subprocess.run([ff, "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=10.5",
                    "-f", "lavfi", "-i", "sine=f=440:r=48000:d=10.5",
                    "-af", "volume=if(lt(mod(t\\,1)\\,0.65)\\,1\\,0.032):eval=frame",
                    "-ac", "2", "-threads", "3",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "29", "-c:a", "aac",
                    str(root / "pattern.mp4")], check=True, timeout=60)
    shutil.copyfile(root / "pattern.mp4", source)
    shutil.copyfile(source, folder / "sample_16x9.mp4")
    return setup_review(root, entry)


def setup_review(root, entry):
    folder = root / entry["folder"]
    work = folder / "_build/sample"
    rnd = folder / "review/round_1"
    take = root / "takes/sample.mp4"
    plan = analysis_cache.read(folder / "sample_edit.json")
    plan.update(end=10, srt_start=1, size=[1280, 720], picture=[0, 0, 1280, 720], picture_late=0, cut_why=["pause"])
    for shot in plan["shots"]:
        shot["face"] = [640, 288, 216]
    plan["shots"][1].update(t1=10, join=True)
    put(folder / "sample_edit.json", plan)
    put(folder / "_build/sample_16x9_segs.json", timeline())
    stamps = [4.5, 4.8, 5.0, 5.3, 5.7, 5.9, 6.1, 6.5, 6.8, 7.15, 7.35, 7.55]
    text = "Today we can see how the engine fits together, piece by piece."
    (root / "sample.txt").write_text(text, encoding="utf8")
    put(work / "words.json", dict(version=2, words=[dict(w=t, t0=s, t1=round(s+.15, 3)) for s, t in zip(stamps, text.split())],
                                  start=1, end=10))
    put(work / "face.json", [])
    put(work / "source/sample_QA.json", dict(results=[["PASS", "synthetic"]]))
    asked = [None, None, None, None, 8., 20., 14., .35, .9, .6, 4., True, False, [], "", "", "", ""]
    put(work / "plan_written.json", dict(asked=json.dumps(asked), sha="edited"))
    for suffix, shift in (("", 1), ("_16x9", 0)):
        (folder / f"sample{suffix}.srt").write_text(
            f"1\n00:00:0{2+shift},500 --> 00:00:0{4+shift},460\nToday we can see\nhow the engine\n\n"
            f"2\n00:00:0{4+shift},500 --> 00:00:0{6+shift},800\nfits together, piece by piece.\n", encoding="utf8")
    put(root / "jobs/base/analysis_inputs.json", analysis_cache.inputs(take))
    put(root / "jobs/base/job.json", dict(kind="make_video", status="done",
        params=dict(take=entry["take"], out=entry["folder"], source="outside", shapes=["16x9"], look="none", noisy_room=False)))
    put(rnd / "facts.json", dict(video="sample_16x9.mp4", check=dict(lines=[["PASS", "loudness -14.1 LUFS"]]),
                                sound=dict(lufs=-17.1)))
    put(rnd / "findings.json", dict(findings=[
        dict(group="auto", action=dict(type="voice_gaps", db=3), what="Lower room noise"),
        dict(group="person", action=dict(type="none"), what="Inconsistent loudness"),
        *[dict(group="person", action=dict(type="none"), t0=2, t1=2, what="Same framing at the cut", by=[role])
          for role in ("qa", "colorist", "picture-editor")],
        dict(group="lane", action=dict(type="voice_gaps", db=-6)),
        dict(group="auto", action=dict(type="caption_break", t=2.5, text="Today we can\nsee how the engine"))]))
    return entry


def test_grouping_includes_all_findings_and_no_duplicate_selections(tmp_path):
    rev = review_fixes.load(tmp_path, setup_review(tmp_path, fixture(tmp_path)))
    assert [d.rows for d in rev.decisions] == [[0, 5], [1], [2, 3, 4], [6]]
    assert "5-frame dissolve" in rev.decisions[2].detail
    assert "-14.1" in rev.decisions[1].detail and "-17.1" in rev.decisions[1].detail
    assert rev.decisions[1].loudness and not rev.decisions[1].options
    assert rev.decisions[0].options == [0]
    for bad in ([1], [2], [5], [], rev.decisions[2].options, rev.decisions[3].options):
        with pytest.raises(ValueError):
            rev.request(bad, "edit_v006")
    pair = rev.choices[rev.decisions[3].options[-1]].pair
    assert pair.proposed == [(2.5, 3.66, ["Today we can see"]), (3.7, 6.8, ["how the engine fits together, piece by piece."])]
    assert pair.commands[1]["t0"] == 5.7


@pytest.mark.parametrize("issue", ["cut", "unmatched", "no_clock", "no_frame_map", "changed", "duplicate", "tight"])
def test_optional_alternatives_fail_closed(tmp_path, issue):
    entry = setup_review(tmp_path, fixture(tmp_path))
    rev = review_fixes.load(tmp_path, entry)
    folder = tmp_path / "edit_v005"
    file = folder / "_build/sample/words.json"
    words = analysis_cache.read(file)["words"]
    timeline_file = folder / "_build/sample_16x9_segs.json"
    data = timeline()
    if issue == "cut": data["segs"][1][2] = 8
    if issue == "unmatched": words[3]["w"] = "different"
    if issue == "no_clock": words = []
    if issue == "no_frame_map": data.pop("parts")
    if issue == "changed": data["parts"][1]["rec"] = 64
    if issue == "duplicate": words += words
    if issue == "tight": data["parts"][1]["scale"] = 1.75
    put(file, dict(words=words))
    put(timeline_file, data)
    now = review_fixes.load(tmp_path, entry)
    assert now.decisions[0].options == [0]
    if issue == "tight": assert len(now.decisions[2].options) == 1
    elif issue in ("no_frame_map", "changed"): assert not now.decisions[2].options
    else: assert now.decisions[-1].options == [6]
    with pytest.raises(ValueError):
        review_fixes.resolve(tmp_path, rev.request([0], "edit_v006"))


def test_applies_to_new_plan_only_and_refuses_missed_changes(tmp_path):
    entry = setup_review(tmp_path, fixture(tmp_path))
    rev = review_fixes.load(tmp_path, entry)
    params = rev.request([rev.decisions[2].options[-1], rev.decisions[3].options[-1]], "edit_v006")
    original = snapshot(tmp_path)
    rev, choices = review_fixes.resolve(tmp_path, params)
    assert analysis_cache.seed(tmp_path, params, analysis_cache.inputs(rev.take)) == "edit_v005"
    dest = tmp_path / "edit_v006"
    fixes = analysis_cache.read(review_fixes.write(dest, rev, choices))
    assert not fixes["polish"] and len(fixes["captions"]) == 2
    plan = analysis_cache.read(dest / "sample_edit.json")
    assert plan["shots"][1]["size"] == "medium" and not plan["shots"][1].get("join")
    assert plan["cuts"] == [[3, 4]] and plan["picture_late"] == 0
    assert all(p.read_bytes() == b for p, b in original.items())
    (dest / "_build/sample_log.txt").write_text("PLAN keeping the plan you changed by hand\n")
    data = timeline()
    file = dest / "_build/sample_16x9_segs.json"
    put(file, data)
    with pytest.raises(ValueError, match="framing"):
        review_fixes.verify(dest, rev, choices)
    data["soft"] = []
    data["parts"][1].update(vars(choices[0].join.proposed))
    put(file, data)
    shutil.copyfile(rev.export.with_suffix(".srt"), dest / "sample_16x9.srt")
    with pytest.raises(ValueError, match="captions"):
        review_fixes.verify(dest, rev, choices)


def test_missing_audio_step_tells_owner_what_failed(tmp_path):
    from studio.jobs.adapters import make, replay
    entry = setup_review(tmp_path, fixture(tmp_path))
    rev = review_fixes.load(tmp_path, entry)
    params = rev.request([0], "edit_v006")
    put(tmp_path / "jobs/next/job.json", {})
    dest = tmp_path / "edit_v006"

    class Incomplete(replay.ReplayIO):
        def engine(self, argv, on_line, stdin=False):
            (dest / "_build/sample_log.txt").write_text(
                "PLAN keeping the plan you changed by hand\nEDIT the mastering orders were NOT put on the voice\n")
            on_line(f"EDIT wrote {dest / 'sample_16x9.mp4'} 1 MB", "out")
            return 0

    io = Incomplete([])
    make(dict(project=str(tmp_path), kind="make_video", id="next", params=params), io).run()
    assert io.out[-1].startswith("FAILED ") and "room noise adjustment" in io.out[-1]
    assert analysis_cache.read(tmp_path / "project.json")["kept_edit"] == "edit_v005"


def test_broken_optional_metadata_does_not_hide_review(tmp_path):
    entry = setup_review(tmp_path, fixture(tmp_path))
    put(tmp_path / "edit_v005/_build/sample/words.json", {"words": [{"w": "only"}]})
    put(tmp_path / "edit_v005/_build/sample_16x9_segs.json", dict(timeline(), parts=[{}, {}]))
    review = review_fixes.load(tmp_path, entry)
    assert len(review.decisions) == 4 and set(review.choices) == {0, 6}


def test_later_review_carries_caption_timing_and_keeps_current_join(tmp_path):
    entry = setup_review(tmp_path, fixture(tmp_path))
    rev = review_fixes.load(tmp_path, entry)
    pair = rev.choices[rev.decisions[3].options[-1]].pair
    rev.previous = {"captions": pair.commands, "polish": {}}
    dest = tmp_path / "edit_v006"
    dest.mkdir()
    stored = analysis_cache.read(review_fixes.write(dest, rev, [rev.choices[0]]))
    assert stored == {"polish": {"gaps": 3}, "captions": pair.commands}
    assert analysis_cache.read(tmp_path / "edit_v005/sample_edit.json")["shots"][1]["join"]


def test_can_offer_dissolve_on_matching_straight_cut(tmp_path):
    entry = setup_review(tmp_path, fixture(tmp_path))
    dest = tmp_path / entry["folder"]
    file = dest / "sample_edit.json"
    plan = analysis_cache.read(file)
    plan["shots"][1].pop("join")
    put(file, plan)
    data = timeline()
    data["soft"] = []
    put(dest / "_build/sample_16x9_segs.json", data)
    review = review_fixes.load(tmp_path, entry)
    join = review.choices[review.decisions[2].options[0]].join
    assert join.proposed.dissolve == 5
    join.apply(plan)
    assert plan["shots"][1]["join"] and plan["shots"][1]["size"] == "wide"
    join.verify(timeline())


def test_synthetic_window_and_measurement(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("Need local FFmpeg")           # the build machines have none
    home = str(tmp_path / "Studio")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_OPENGL="software", STUDIO_HOME=home,
               HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home, PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    r = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], env=env,
                       capture_output=True, text=True, timeout=100)
    assert r.returncode == 0 and "preview passed" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr


if __name__ == "__main__":
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QPushButton, QLabel
    from studio.project.store import Project
    from studio.rooms.review_preview import Comparison, measure
    from studio.shell import services
    from studio.shell.window import MainWindow

    app = QApplication([])
    root = Path(sys.argv[1]) / "project"
    root.mkdir()
    entry = generated(root)
    review = review_fixes.load(root, entry)
    assert -25 < measure(shutil.which("ffmpeg"), review.export) < -12
    join = review.choices[review.decisions[2].options[-1]].join
    frames = review_picture.preview(review.take, join, Event(), shutil.which("ffmpeg"))
    assert len(frames) == 48
    assert (frames[0][:, :448] == frames[0][:, 448:]).all()
    assert (frames[-1][:, :448] != frames[-1][:, 448:]).any()
    # On a straight cut of the same size only the five dissolve frames should differ.
    straight = review.choices[review.decisions[2].options[0]].join
    loop = review_picture.preview(review.take, straight, Event(), shutil.which("ffmpeg"))
    different = [i for i, frame in enumerate(loop) if (frame[:, :448] != frame[:, 448:]).any()]
    assert different == list(range(24, 29)), different
    svc = services.default(speed=0)
    svc._projects_dir = str(root.parent)
    svc.fake = False
    svc.parts_ready = lambda: True
    svc.jobs.interrupted = lambda folder: []
    svc.setup.tools = lambda: {"ffmpeg": shutil.which("ffmpeg")}
    calls = []
    svc.start_job = lambda *args: calls.append(args)
    win = MainWindow(svc, show_first_run=False)
    p = Project(str(root), dict(name="Synthetic", stem="sample", options={}, takes=[], edits=[entry],
                                 kept_edit=entry["folder"], source="outside", reviewed=None, finished={}))
    p.refresh()
    win.show()
    win.set_project(p, "review")
    app.processEvents()
    room, edit = win.rooms["review"], win.rooms["edit"]
    assert any("4 decisions from 7 findings" in lab.text() for lab in room.findChildren(QLabel))
    seen = []
    def inspect():
        dlg = app.activeModalWidget()
        if not isinstance(dlg, Comparison):
            return
        if dlg.worker:
            QTimer.singleShot(50, inspect)
            return
        seen.append(dlg.status.text())
        if dlg.join:
            assert dlg.timer.isActive() and dlg.frames and not dlg.screen.pixmap().isNull()
            dlg.pause.click()
            assert not dlg.timer.isActive()
        dlg.reject()
    QTimer.singleShot(100, inspect)
    room.findChild(QPushButton, "check_loudness").click()
    assert "LUFS integrated" in seen[0], seen
    room.findChild(QPushButton, "send_to_edit").click()
    assert not edit.make_revision.isEnabled() and len(edit.fix_menus) == 2
    shot, caption = edit.fix_menus
    assert shot.currentData() is None and caption.currentData() is None
    shot.setCurrentIndex(2)
    QTimer.singleShot(100, inspect)
    edit.findChild(QPushButton, "preview_join_2").click()
    assert "Silent loop" in seen[-1], seen
    caption.setCurrentIndex(2)
    edit.fix_boxes[0].click()
    assert edit._selection_changed()["review_selection"]["selected"] == [0, shot.currentData(), caption.currentData()]
    assert not calls and p.data["kept_edit"] == "edit_v005"
    win.close()
    # what is wrong stands above what to watch, whichever video it is in
    kept, folder = p.kept(), root / entry["folder"]
    kept["videos"] = {s: dict(file="%s/order_%s.mp4" % (entry["folder"], s)) for s in ("16x9", "9x16")}
    put(folder / "order_16x9_QA.json", dict(results=[["WARN", "watch the wide one"], ["PASS", "fine"], ["FAIL", "a jump, wide"]]))
    put(folder / "order_9x16_QA.json", dict(results=[["WARN", "watch the tall one"], ["FAIL", "a jump, tall"]]))
    p.kept = lambda: kept
    kept["options"] = dict(kept.get("options") or {}, fix=True)
    room.refresh()
    assert room.mend.isHidden()                                   # it was tried already
    kept["options"]["review_selection"] = dict(selected=[0])
    room.refresh()
    assert not room.mend.isHidden() and "only what you picked" in room.mend_words.text()
    # "Stays the same" was chosen in Edit, and "Mend these" made a version that came closer all the same
    assert room.mend_btn.text().startswith("Mend these in") and room.new_btn.isHidden(), room.mend_words.text()
    options = p.data["options"]; was = dict(options)
    kept["options"].update(one_size=False, look="style:dramatic", pauses="tidy", shapes=["16x9"])
    options.update(one_size=True, look="style:dramatic", pauses="tidy", shapes=["16x9"]); room.refresh()
    assert not room.new_btn.isHidden() and "the picture stays the same size." in room.mend_words.text(), room.mend_words.text()
    assert room.mend_btn.text().startswith("Keep the settings of") and room.new_btn.property("kind") == "primary" != room.mend_btn.property("kind")
    asked = []; edit._start_video = lambda params, message, dropped=False: asked.append(params)
    room.new_btn.click(); del edit._start_video
    assert [(a["one_size"], a["fix"], "review_selection" in a) for a in asked] == [(True, True, False)], edit.make_msg.text()
    options["one_size"] = False; room.refresh(); assert room.new_btn.isHidden()
    options["pauses"] = "keep"; room.refresh(); assert "other pauses" in room.mend_words.text()
    options["pauses"] = "tidy"
    # only a new video listens to the words again, and only when its cuts are planned anew
    words = folder / "_build/sample/words.json"; heard = words.read_text(); again = lambda: "listens to the words again" in room.mend_words.text()
    room.refresh(); assert not again()
    options["one_size"] = True; room.refresh(); assert again() and "Only mending" in room.mend_words.text(), room.mend_words.text()
    put(words, dict(json.loads(heard), counted=True)); room.refresh(); assert not again() and not room.new_btn.isHidden()
    words.write_text(heard); options["one_size"] = False
    # another style keeps the cuts and the picks; other pauses do not
    job = root / "jobs" / entry["job"] / "job.json"; before = job.read_text(); saved = json.loads(before)
    put(job, dict(saved, params=dict(saved["params"], pauses="tidy", one_size=False)))
    options["look"] = "none"; room.refresh(); assert "another picture style" in room.mend_words.text() and "keeps the cuts and what you picked" in room.mend_words.text()
    options.update(look="style:dramatic", pauses="keep"); room.refresh(); assert "plans the cuts anew" in room.mend_words.text()
    options["changes"] = {kept["folder"]: dict(pauses="keep", items=[])}; room.refresh(); assert "Cuts and captions" not in room.mend_words.text()
    options["pauses"] = "tidy"; room.refresh(); assert "(pauses) is left out" in room.mend_words.text()
    # damaged settings are no reason for Review not to open
    put(job, dict(saved, params=dict(saved["params"], pickups=5))); room.refresh(); assert room.mend_btn.isHidden() and not room.new_btn.isHidden()
    job.write_text(before); del options["changes"]
    # what waits on Cuts and captions is in neither video; cuts are in every new one
    options["changes"] = {kept["folder"]: dict(pauses="tidy", items=[dict(kind="cut", t0=1, t1=2)])}; room.refresh()
    assert "Cuts and captions" not in room.mend_words.text()
    options["changes"][kept["folder"]] = dict(pauses="keep", items=[dict(kind="caption", t=1, lines=["x"]), dict(kind="pickup")]); room.refresh()
    assert "(captions, a line read again and pauses) is left out" in room.mend_words.text(), room.mend_words.text()
    del options["changes"]
    # the script was changed since: the mend would be refused, so it is not offered
    script = root / "sample.txt"; text = script.read_text(encoding="utf8"); stat = script.stat()
    script.write_text(text + " More.", encoding="utf8"); room.refresh()
    assert room.mend_btn.isHidden() and not room.new_btn.isHidden() and "cannot be mended" in room.mend_words.text() and again(), room.mend_words.text()
    script.write_text(text, encoding="utf8"); os.utime(script, ns=(stat.st_atime_ns, stat.st_mtime_ns)); room.refresh()
    assert not room.mend_btn.isHidden() and room.new_btn.isHidden()
    options.clear(); options.update(was); win.go("review"); room.refresh()
    job = root / "jobs" / entry["job"] / "job.json"; before = job.read_text(); saved = json.loads(before)
    put(job, dict(saved, params=dict(saved["params"], review_selection=dict(selected=[0]), fix=False)))
    put(folder / "cuts_now.json", ["1.000-1.500"])
    started = []
    edit._start_video = lambda params, message: started.append(params)
    holds = analysis_cache.plan_holds
    analysis_cache.plan_holds = lambda *a: False; room.mend_btn.click(); assert not started
    analysis_cache.plan_holds = lambda *a: True; room.mend_btn.click(); analysis_cache.plan_holds = holds
    job.write_text(before); (folder / "cuts_now.json").unlink(); del edit._start_video
    assert started == [dict(saved["params"], fix=True, cuts=["1.000-1.500"], caption_fixes=started[0]["caption_fixes"], out=p.next_edit_folder())]
    kept["options"] = dict(fix=False); room.refresh(); assert "without" in room.mend_words.text() and not room.mend.isHidden()
    cards = [room.findings.layout().itemAt(i).widget() for i in range(room.findings.layout().count())]
    said = [next(lab.text() for lab in c.findChildren(QLabel) if lab.text().startswith(("watch", "a jump"))) for c in cards if c]
    assert (said, room.total) == (["a jump, wide", "a jump, tall", "watch the wide one", "watch the tall one"], 4), said
    del p.kept
    print("preview passed")
