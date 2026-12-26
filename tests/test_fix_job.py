"""The jobs around the one build path: params, steps, reuse of the analysis, the hand-off, and the kinds that are gone.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import hashlib
import json
import math
import os
from pathlib import Path

import pytest

from studio.jobs import adapters, analysis_cache as cache, api, studio_edit, timings
from studio.jobs.adapters import replay
from studio.project import versions
from test_style_edits import put, setup_edit

MAKE = dict(take="takes/a_take_01.mp4", out="edit_v001", shapes=["16x9"], look="none", source="outside")


# ---- params
@pytest.mark.parametrize("good", [
    dict(pauses="keep"), dict(pauses="tighter", fix=True), dict(cuts=["3-4.5", "0 - 2"], pickups=["5-6=takes/b.mp4", "8-9=takes/c.mp4@1.5-2"]),
    dict(caption_words=[{"t": 3, "lines": ["It's café", "time: now"]}]), dict(voice="edit_v001/handoff/voice.wav"), dict(cuts=[], pickups=[], caption_words=[]),
    dict(caption_fixes=[{"t": 3, "lines": ["a", "b"]}, {"t": 9, "lines": ["c"], "t0": 8.9, "t1": 10}])])
def test_good_changes_are_taken(tmp_path, good):
    api._validate(str(tmp_path), "make_video", dict(MAKE, **good))


@pytest.mark.parametrize("bad", [
    dict(pauses="short"), dict(pauses=None), dict(fix=1), dict(fix="yes"),
    dict(cuts="3-4"), dict(cuts=["4-3"]), dict(cuts=["3-3"]), dict(cuts=["nan-4"]), dict(cuts=["1-inf"]), dict(cuts=["1-1e3"]), dict(cuts=[[1, 2]]),
    dict(cuts=["1-3", "2-4"]), dict(cuts=["1-2,5-6"]), dict(cuts=["1-99999999"]), dict(cuts=["%d-%d.5" % (n, n) for n in range(501)]), dict(cuts=["-1-2"]),
    dict(pickups=["5-6"]), dict(pickups=["6-5=takes/b.mp4"]), dict(pickups=["5-6=../b.mp4"]), dict(pickups=["5-6=C:/b.mp4"]), dict(pickups=["5-6=takes/b.mp4@3-2"]),
    dict(pickups=["5-7=takes/b.mp4", "6-8=takes/b.mp4"]), dict(cuts=["1-6"], pickups=["5-7=takes/b.mp4"]), dict(pickups=[7]),
    dict(caption_words=[{"t": math.nan, "lines": ["a"]}]), dict(caption_words=[{"t": True, "lines": ["a"]}]), dict(caption_words=[{"t": -1, "lines": ["a"]}]),
    dict(caption_words=[{"t": 1, "lines": []}]), dict(caption_words=[{"t": 1, "lines": [" "]}]), dict(caption_words=[{"t": 1, "lines": ["a\nb"]}]),
    dict(caption_words=[{"t": 1, "lines": ["00:01 --> 00:02"]}]), dict(caption_words=[{"t": 1, "lines": ["x" * 81]}]), dict(caption_words=[{"t": 1, "lines": ["a"], "words": True}]),
    dict(caption_words=[{"t": 1, "lines": ["a"]}, {"t": 1.001, "lines": ["b"]}]), dict(caption_words=["a"]), dict(voice="../voice.wav"), dict(voice=3),
    dict(caption_fixes=3), dict(caption_fixes=[{"t": 1, "lines": ["a"], "words": False}]), dict(caption_fixes=[{"t": 1, "lines": ["a"], "t0": 1}]),
    dict(caption_fixes=[{"t": 1, "lines": ["a"], "t0": 3, "t1": 2}]), dict(caption_fixes=[{"t": 1, "lines": []}])])
def test_bad_changes_are_refused_before_anything_starts(tmp_path, bad):
    with pytest.raises(ValueError):
        api._validate(str(tmp_path), "make_video", dict(MAKE, **bad))


@pytest.mark.parametrize("out", ["edit_v001", "takes", ".", "jobs", "edit_v2/x", "edit_v\u0662"])
def test_a_new_version_gets_a_new_folder(tmp_path, out):
    (tmp_path / "edit_v001").mkdir()
    api._validate(str(tmp_path), "make_video", dict(MAKE, out="edit_v002"))
    with pytest.raises(ValueError, match="new folder"): api._validate(str(tmp_path), "make_video", dict(MAKE, out=out))


@pytest.mark.parametrize("bad", [dict(program="word"), dict(shape="4x3"), dict(raw=1), dict(copy_clips="no"), dict(edit="../x"), dict(program=["resolve"])])
def test_a_hand_off_is_checked(tmp_path, bad):
    good = dict(edit="edit_v001", shape="16x9", program="resolve")
    api._validate(str(tmp_path), "hand_off", dict(good, raw=True, copy_clips=False))
    with pytest.raises((ValueError, TypeError)):
        api._validate(str(tmp_path), "hand_off", dict(good, **bad))


@pytest.mark.parametrize("kind", ["fix", "make_fix_review", "apply_review"])
def test_the_old_loop_is_refused_and_its_saved_jobs_still_open(tmp_path, kind):
    with pytest.raises(ValueError, match="not made any more"):
        api._validate(str(tmp_path), kind, dict(take="takes/a.mp4", out="edit_v001", shapes=["16x9"], rounds=3, make=MAKE))
    assert kind not in adapters.KINDS and kind not in adapters.AI_KINDS
    folder = tmp_path / "jobs" / ("20261220-101010-" + kind)
    put(folder / "job.json", dict(id=folder.name, kind=kind, status="running", params=dict(rounds=3)))
    found = api.interrupted(str(tmp_path))
    assert [(j.kind, j.state, j.params) for j in found] == [(kind, "interrupted", {"rounds": 3})]


# ---- the command and the steps
def play(folder, lines, look="none", reused=False, **params):
    take = folder / "takes" / "a_take_01.mp4"
    take.parent.mkdir(exist_ok=True); take.write_bytes(b"x")
    job = dict(id="j", kind="make_video", project=str(folder), tools=dict(python="python", engines="E"),
               params=dict(MAKE, look=look, shapes=["16x9", "9x16"], **params))
    return replay.run(job, [(lines, 0)])


def both(folder, end="", problem=""):
    out = []
    for shape in ("16x9", "9x16"):
        out += ["EDIT %s..." % shape, "EDIT wrote %s 1 MB" % (folder / "edit_v001" / ("a_take_01_%s.mp4" % shape))]
    for shape in ("16x9", "9x16"):
        out += ["QA checking a_take_01_%s.mp4..." % shape] + (["QA   WARN  " + problem] if problem else [])
    return out


def steps(output): return [line[5:] for line in output if line.startswith("STEP ")]


def result(output): return json.loads(next(line for line in output if line.startswith("RESULT "))[7:])


def test_the_options_reach_the_engine(tmp_path):
    _, io = play(tmp_path, both(tmp_path), pauses="tighter", fix=True, cuts=["3-4"], pickups=["5-6=takes/b.mp4"], voice="v.wav",
                 caption_words=[{"t": 3.5, "lines": [" Four score ", "and seven"]}])
    cmd = io.commands[0]
    after = lambda option: cmd[cmd.index(option) + 1]
    assert after("--pauses") == "tighter" and "--fix" in cmd and after("--cut") == "3-4" and after("--voice") == str(tmp_path / "v.wav")
    assert after("--pickup") == "5-6=" + str(tmp_path / "takes" / "b.mp4")
    assert json.loads(Path(after("--fixes")).read_text(encoding="utf-8")) == {"captions": [{"t": 3.5, "lines": ["Four score", "and seven"], "words": True}]}


def test_an_older_job_gets_the_command_it_always_had(tmp_path):
    output, io = play(tmp_path, both(tmp_path))
    assert not {"--pauses", "--fix", "--fixes", "--repairs"} & set(io.commands[0])
    assert "fixes" not in result(output) and "Looking for faults" not in " ".join(steps(output))


def test_words_go_before_what_a_review_changed(tmp_path):
    from studio.jobs.adapters.make_video import MakeVideo
    one = MakeVideo(dict(project=str(tmp_path), params=dict(caption_words=[{"t": 1, "lines": ["mine"]}])), None)
    one.out = str(tmp_path / "edit_v002")
    fixes = tmp_path / "review_fixes.json"
    put(fixes, dict(polish={"gaps": 6}, captions=[{"t": 1, "lines": ["mi", "ne"]}]))
    got = json.loads(one.words_too(fixes, tmp_path / "a_take_01.mp4").read_text(encoding="utf-8"))
    assert got["polish"] == {"gaps": 6} and [c.get("words") for c in got["captions"]] == [True, None]
    assert "words" not in json.loads(fixes.read_text())["captions"][0]      # the review's own file stays as it was


def test_the_caption_fixes_go_in_the_order_they_were_chosen(tmp_path):
    from studio.jobs.adapters.make_video import MakeVideo
    old, mine, new = {"t": 5, "lines": ["a", "b"]}, {"t": 1, "lines": ["mine"], "words": True}, {"t": 5, "lines": ["a b"]}
    one = MakeVideo(dict(project=str(tmp_path), params=dict(caption_words=[{"t": 1, "lines": ["mine"]}], caption_fixes=[old, mine])), None)
    one.out = str(tmp_path / "edit_v002"); fixes = tmp_path / "review_fixes.json"
    put(fixes, dict(polish={}, captions=[new]))
    got = json.loads(one.words_too(fixes, tmp_path / "a_take_01.mp4").read_text(encoding="utf-8"))["captions"]
    assert got == [dict(old, kept=True), dict(mine, kept=True), new]
    one.params.update(caption_fixes=[]); assert one.words_too(None, tmp_path / "a_take_01.mp4") is None


@pytest.mark.parametrize("breaks", [[], [{"t": 5, "lines": ["a", "b"]}]])
def test_the_job_says_which_caption_fixes_are_still_wanted(tmp_path, breaks):
    take, params, work = fixed_edit(tmp_path)
    put(tmp_path / "edit_v001/review_fixes.json", dict(polish={"gaps": 6}, captions=[{"t": 5, "lines": ["a", "b"]}]))
    assert cache.seed(tmp_path, dict(params, caption_fixes=breaks), cache.inputs(take)) == "edit_v001"
    assert (tmp_path / "edit_v002" / (take.stem + "_edit.json")).is_file(), "the plan holds"
    assert json.loads((tmp_path / "edit_v002/review_fixes.json").read_text(encoding="utf8")) == {"polish": {"gaps": 6}, "captions": []}


BEFORE = ["EVALUATE looking at the recording as it came", "PLAN 1 shots, 60 s", "FIX looking for faults before the video is made..."]


def test_one_video_when_the_plan_was_enough(tmp_path):
    put(tmp_path / "edit_v001/fixes.json", {})
    output, _ = play(tmp_path, BEFORE + ["FIX fixing the plan before the video is made...", "PLAN 1 shots, 58 s"] + both(tmp_path) + ["DONE a_take_01 in 9 s  (log: x)"], fix=True)
    assert steps(output) == ["1/7 Looking at your recording", "2/7 Planning the cuts", "3/7 Looking for faults before the video is made", "4/8 Fixing the plan",
                             "5/8 Making the wide video", "6/8 Making the tall video", "7/8 Checking the wide video", "8/8 Checking the tall video"]
    assert result(output)["fixes"] == "edit_v001/fixes.json"


AGAIN = ["FIX fixing what the check found...", "FIX making the video once more...", "GRADE reusing x.mp4"]


def test_a_second_video_adds_its_steps_when_it_starts(tmp_path):
    output, _ = play(tmp_path, BEFORE + both(tmp_path, problem="too loud") + AGAIN + both(tmp_path) + ["FIX the video made again is better, and is kept"], fix=True)
    told = steps(output)
    assert told[-5:] == ["8/8 Fixing what the check found", "9/12 Making the wide video once more", "10/12 Making the tall video once more",
                         "11/12 Checking the wide video once more", "12/12 Checking the tall video once more"]
    done = [int(s.split("/")[0]) for s in told]
    assert done == sorted(done)                                             # never backwards
    assert result(output)["warnings"] == []                                 # the fault belonged to the first video
    assert len([line for line in output if line.startswith("ARTIFACT video_16x9")]) == 1


def test_when_the_first_video_is_kept_its_faults_are_said(tmp_path):
    output, _ = play(tmp_path, BEFORE + both(tmp_path, problem="too loud") + AGAIN + both(tmp_path, problem="far worse") + ["FIX the first video is kept: no better"], fix=True)
    assert result(output)["warnings"] == ["too loud"]


def test_the_picture_style_of_a_second_video_is_a_step_only_when_it_is_put_on_again(tmp_path):
    first = BEFORE + ["DEPTH finding depth", "GRADE applying the look 'x' to the 60 s of the take"] + both(tmp_path)
    again = AGAIN[:2] + ["GRADE applying the look 'x' to the 60 s of the take"] + both(tmp_path)
    output, _ = play(tmp_path, first + again, look="office", fix=True)
    assert "11/15 Applying the picture style once more" in steps(output)
    output, _ = play(tmp_path, first + AGAIN + both(tmp_path), look="office", fix=True)
    assert "picture style once more" not in " ".join(steps(output))


def test_a_second_video_is_timed_like_the_first():
    clock = timings.Clock("make_video", minutes=1, history={"steps": {"make_video/render_16x9": {"per_minute": 80}}}, now=lambda: 0)
    clock.start("again_render_16x9", ["again_check_16x9"])
    assert clock.left() == 95


def test_a_look_that_is_drawn_already_is_not_counted_as_drawing(tmp_path, monkeypatch):
    """A video was stopped because of a long time left, though its look was drawn for an earlier version already."""
    put(tmp_path / "edit_v001/a_take_01_graded_office.mp4", "drawn")
    lines = ["PLAN 1 shots, 60 s", "GRADE reusing x.mp4"] + both(tmp_path); started = []
    monkeypatch.setattr(replay.ReplayIO, "step_started", lambda self, key, later: started.append(key))
    output, _ = play(tmp_path, lines, look="office")
    assert [s for s in steps(output) if "picture style" in s] == ["2/6 Applying the picture style"], steps(output)
    assert "cached_look" in started and "grade" not in started
    play(tmp_path, lines[:1] + ["GRADE reusing x.mp4", "GRADE applying the look 'x' to the 60 s of the take"] + lines[2:], look="office")
    assert "grade" in started                             # one camera of two had to be drawn: that is timed
    rate = {"per_minute": 60}; history = {"steps": {"make_video/" + k: rate for k in ("predict", "style", "render_16x9")}}
    clock = timings.Clock("make_video", minutes=1, history=history, now=lambda: 0)
    clock.start("predict", ["style", "render_16x9"]); drawing = clock.left()
    clock.start("predict", ["cached_look", "render_16x9"]); assert (drawing, clock.left()) == (180, 120)


# ---- the analysis is used again
def fixed_edit(root, **more):
    """An earlier version with everything the engine leaves behind."""
    take, params = setup_edit(root)
    params["look"] = "office"
    work = root / "edit_v001/_build" / take.stem
    for name in ("prep.txt", "frames/0001.jpg", "audio16k.wav", "sync.json", "voice.json", "before_fix/000.json", "pick_b/words.json", "pick_c/words.json"):
        put(work / name, name)
    plan = root / "edit_v001" / (take.stem + "_edit.json")
    put(work / "plan_written.json", dict(asked="[]", sha=hashlib.sha1(plan.read_bytes()).hexdigest()))
    put(work / "repairs.json", dict(version=1, args=dict(late_add="1=0.05", look_tweak="Exposure=0.2", cam2_lift=1.1)))
    before = json.loads((root / "jobs/earlier/job.json").read_text())
    before["params"].update(more)
    put(root / "jobs/earlier/job.json", before)
    return take, params, Path("edit_v002/_build") / take.stem


@pytest.mark.parametrize("change", [dict(cuts=["3-8"]), dict(pauses="tighter"), dict(pauses="keep", fix=True), dict(cuts=["3-8"], look="none")])
def test_new_cuts_keep_the_analysis_and_never_the_old_plan(tmp_path, change):
    take, params, work = fixed_edit(tmp_path)
    file = tmp_path / "edit_v001/_build" / take.stem / "words.json"
    file.write_text(json.dumps(dict(json.loads(file.read_text(encoding="utf8")), counted=True)), encoding="utf8")
    assert cache.seed(tmp_path, dict(params, **change), cache.inputs(take)) == "edit_v001"
    have = {str(f.relative_to(tmp_path / work)) .replace(os.sep, "/") for f in (tmp_path / work).rglob("*") if f.is_file()}
    assert {"face.json", "words.json", "prep.txt", "frames/0001.jpg", "audio16k.wav", "sync.json", "voice.json"} <= have
    assert not {"plan_written.json", "repairs.json", "before_fix/000.json"} & have
    assert (tmp_path / "edit_v002" / (take.stem + ".srt")).is_file() and not (tmp_path / "edit_v002" / (take.stem + "_edit.json")).exists()


def test_words_from_before_doubled_words_were_counted_are_heard_again(tmp_path):
    take, params, work = fixed_edit(tmp_path)
    assert cache.seed(tmp_path, dict(params, cuts=["3-8"]), cache.inputs(take)) == "edit_v001"
    assert not (tmp_path / work / "words.json").exists() and not (tmp_path / "edit_v002" / (take.stem + ".srt")).exists()
    assert (tmp_path / work / "face.json").is_file() and (tmp_path / work / "audio16k.wav").is_file()


@pytest.mark.parametrize("change", [dict(caption_words=[{"t": 1, "lines": ["a"]}]), dict(voice="v.wav"), dict(fix=True), dict(cuts=[])])
def test_what_comes_after_the_cuts_keeps_the_plan(tmp_path, change):
    take, params, work = fixed_edit(tmp_path)
    assert cache.seed(tmp_path, dict(params, **change), cache.inputs(take)) == "edit_v001"
    plan = tmp_path / "edit_v002" / (take.stem + "_edit.json")
    stamp = json.loads((tmp_path / work / "plan_written.json").read_text())
    assert stamp["carried"] == hashlib.sha1(plan.read_bytes()).hexdigest() != stamp["sha"]
    assert json.loads((tmp_path / work / "repairs.json").read_text())["args"]["look_tweak"] == "Exposure=0.2"


def test_a_version_from_a_reviewed_one_has_all_of_the_review_or_says_so(tmp_path):
    words = lambda t, text: dict(t=t, lines=[text])
    take, params, work = fixed_edit(tmp_path, cuts=["3-8"], caption_words=[words(1, "a"), words(5, "b")])
    old = tmp_path / "edit_v001"
    put(old / "_build" / take.stem / "plan_written.json", dict(asked=json.dumps(["", "3-8", None]), sha="before the review"))
    put(old / "_build" / take.stem / "repairs.json", dict(version=1, args=dict(cut="3-8,20-21", pick_gain="1=+2.0")))
    put(old / "cuts_now.json", ["9.000-9.500"])
    put(old / "review_fixes.json", dict(polish=dict(gaps=3), captions=[words(1, "a\nbroken"), dict(words(5, "b"), words=True)]))
    given = dict(params, cuts=["9.000-9.500"], caption_words=[words(1, "a"), words(5, "new")])
    assert cache.seed(tmp_path, given, cache.inputs(take)) == "edit_v001"
    assert json.loads((tmp_path / "edit_v002/review_fixes.json").read_text()) == dict(
        polish=dict(gaps=3), captions=[words(1, "a\nbroken"), dict(words(5, "new"), words=True)])       # the newest wording is last
    assert json.loads(json.loads((tmp_path / work / "plan_written.json").read_text())["asked"]) == ["", "9.000-9.500", None]
    assert json.loads((tmp_path / work / "repairs.json").read_text())["args"] == {"pick_gain": "1=+2.0"}
    assert not cache.review_left_out(tmp_path, given)
    put(old / "cuts_now.json", [])                                                                # the only cut was put back
    assert cache.seed(tmp_path, dict(given, cuts=[], out="edit_v005"), cache.inputs(take))
    assert json.loads(json.loads((tmp_path / "edit_v005/_build" / take.stem / "plan_written.json").read_text())["asked"])[1] is None      # as the engine has it
    put(old / "cuts_now.json", ["9.000-9.500"])
    voice = dict(given, out="edit_v003", voice="v.wav")
    assert cache.seed(tmp_path, voice, cache.inputs(take))
    assert json.loads((tmp_path / "edit_v003/review_fixes.json").read_text())["polish"] == {}      # a finished voice is not worked on
    again = dict(given, out="edit_v004", cuts=["3-8"])                                            # the cut the review put back is asked for again
    assert cache.seed(tmp_path, again, cache.inputs(take)) and not (tmp_path / "edit_v004" / (take.stem + "_edit.json")).exists()
    project = json.loads((tmp_path / "project.json").read_text()); project["edits"][0]["take"] = params["take"]; put(tmp_path / "project.json", project)
    assert cache.review_left_out(tmp_path, again) and not cache.review_left_out(tmp_path, dict(again, take="takes/other.mp4"))


def test_what_a_review_changed_reaches_the_engine_with_a_kept_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "prepare", lambda job: "edit_v001")
    put(tmp_path / "edit_v001/a_take_01_edit.json", dict(start=0, end=60)); put(tmp_path / "edit_v001/review_fixes.json", dict(polish={}, captions=[]))
    lines = ["EVALUATE good sound", "PLAN keeping the plan"] + both(tmp_path)
    output, io = play(tmp_path, lines)
    assert io.commands[0][io.commands[0].index("--fixes") + 1] == str(tmp_path / "edit_v001/review_fixes.json")
    monkeypatch.setattr(cache, "review_left_out", lambda project, params: True)
    assert any("not in this version" in line for line in play(tmp_path, lines)[0])


def test_repairs_of_the_light_do_not_follow_into_another_style(tmp_path):
    take, params, work = fixed_edit(tmp_path)
    assert cache.seed(tmp_path, dict(params, look="style:natural"), cache.inputs(take))
    assert json.loads((tmp_path / work / "repairs.json").read_text())["args"] == {"late_add": "1=0.05"}


def test_a_plan_changed_by_hand_is_carried_as_one(tmp_path):
    take, params, work = fixed_edit(tmp_path)
    put(tmp_path / work.parent.parent.parent / "edit_v001/_build" / take.stem / "plan_written.json", dict(asked="[]", sha="another"))
    assert cache.seed(tmp_path, params, cache.inputs(take))
    assert "carried" not in json.loads((tmp_path / work / "plan_written.json").read_text())


def test_a_plan_that_cannot_be_carried_over_is_known_before(tmp_path):
    take, params, work = fixed_edit(tmp_path)
    assert cache.plan_holds(tmp_path, dict(params, fix=True)) and not cache.plan_holds(tmp_path, dict(params, cuts=["3-8"]))
    words = tmp_path / "edit_v001/_build" / take.stem / "words.json"; new = words.read_text()
    put(words, dict(json.loads(new), version=1)); assert not cache.plan_holds(tmp_path, params)
    words.write_text(new); take.write_bytes(b"another recording"); assert not cache.plan_holds(tmp_path, params)


def drawn(root, *names):
    for n in names: put(root / "edit_v001" / n, "picture " + n); put(root / "edit_v001" / (n + ".json"), dict(of=n))


@pytest.mark.parametrize("change", [{}, dict(caption_words=[{"t": 1, "lines": ["a"]}]), dict(cuts=["3-8"])])
@pytest.mark.parametrize("links", [True, False])
def test_the_drawn_pictures_go_along_and_the_older_version_keeps_its_own(tmp_path, monkeypatch, change, links):
    take, params, _ = fixed_edit(tmp_path)
    names = [take.stem + "_graded_office.mp4", take.stem + "_cam2_graded_office.mp4"]
    drawn(tmp_path, *names); put(tmp_path / "edit_v001" / (take.stem + "_graded_half.mp4"), "no account beside it")
    if not links: monkeypatch.setattr(cache.os, "link", lambda *a: (_ for _ in ()).throw(OSError("not on this disk")))
    assert cache.seed(tmp_path, dict(params, **change), cache.inputs(take)) == "edit_v001"
    old, new = tmp_path / "edit_v001", tmp_path / "edit_v002"
    assert sorted(f.name for f in new.glob("*_graded_*.mp4")) == sorted(names)
    for n in names:
        assert (new / n).read_bytes() == (old / n).read_bytes() and os.path.samefile(new / n, old / n) is links
        assert json.loads((new / (n + ".json")).read_text()) == dict(of=n) and not os.path.samefile(new / (n + ".json"), old / (n + ".json"))
    # as make_edit.py does when the picture does not fit: a new file takes the place, and its account is written over
    put(new / "made.mp4", "another"); os.replace(new / "made.mp4", new / names[0]); (new / (names[0] + ".json")).write_text("{}")
    (new / names[1]).unlink()
    assert (old / names[0]).read_text() == json.dumps("picture " + names[0]) and json.loads((old / (names[0] + ".json")).read_text()) == dict(of=names[0])
    assert (old / names[1]).is_file()


def test_pictures_of_another_style_stay_behind(tmp_path):
    take, params, _ = fixed_edit(tmp_path); drawn(tmp_path, take.stem + "_graded_office.mp4"); assert cache.plan_holds(tmp_path, params)
    # and so does one that was drawn without its blur
    side = tmp_path / "edit_v001" / (take.stem + "_graded_office.mp4.json"); whole = side.read_text(); put(side, dict(less=True))
    assert cache.seed(tmp_path, dict(params, out="edit_v003"), cache.inputs(take)) and not list((tmp_path / "edit_v003").glob("*_graded_*")); side.write_text(whole)
    assert cache.seed(tmp_path, dict(params, look="style:natural"), cache.inputs(take))
    assert not list((tmp_path / "edit_v002").glob("*_graded_*"))


def test_turning_the_fixing_off_plans_again(tmp_path):
    take, params, _ = fixed_edit(tmp_path, fix=True)
    assert cache.seed(tmp_path, params, cache.inputs(take)) and not (tmp_path / "edit_v002" / (take.stem + "_edit.json")).exists()


def test_a_line_read_again_is_part_of_what_must_not_change(tmp_path):
    b, c = tmp_path / "takes/b.mp4", tmp_path / "takes/c.mp4"
    put(b, "b"); put(c, "c")
    given = ["5-6=takes/b.mp4", "8-9=takes/c.mp4@1-2"]
    take, params, work = fixed_edit(tmp_path, pickups=given)
    params["pickups"] = given
    files = [tmp_path / f for f in cache.pickup_files(params)]
    assert files == [b, c]
    put(tmp_path / "jobs/earlier/analysis_inputs.json", cache.inputs(take, files))
    plan = tmp_path / "edit_v001" / (take.stem + "_edit.json")
    put(plan, dict(json.loads(plan.read_text()), pickups=[1, 2]))
    put(c, "another recording")
    assert cache.seed(tmp_path, params, cache.inputs(take, files)) == "edit_v001"
    assert not (tmp_path / "edit_v002" / (take.stem + "_edit.json")).exists()                  # one file changed: planned again
    assert (tmp_path / work / "pick_b/words.json").is_file() and not (tmp_path / work / "pick_c").exists()


def test_a_line_read_again_keeps_its_older_clock_beside_a_kept_plan(tmp_path):
    """its words tell the engine that they were timed before clock.txt was written"""
    line = tmp_path / "takes/b.mp4"; put(line, "line"); given = ["5-6=takes/b.mp4"]
    take, params, work = fixed_edit(tmp_path, pickups=given)
    params.update(pickups=given, fix=False); signature = cache.inputs(take, [line])
    put(tmp_path / "jobs/earlier/analysis_inputs.json", signature)
    plan = tmp_path / "edit_v001" / (take.stem + "_edit.json"); put(plan, dict(json.loads(plan.read_text()), pickups=[1]))
    put(work / "pick_b/words.json", dict(version=2, words=["line"]))
    assert cache.seed(tmp_path, params, signature)
    assert (tmp_path / params["out"] / "_build" / take.stem / "pick_b/words.json").is_file()


def test_the_first_video_waits_until_the_job_is_written_down(monkeypatch, tmp_path):
    """job.json held by another program: what brings the first video back must stay for the next opening"""
    from types import SimpleNamespace
    from studio.jobs import runner
    put(tmp_path / "job.json", dict(status="running")); job = SimpleNamespace(folder=str(tmp_path), id="x")
    assert runner.Job._update_json(job, status="done") is True
    monkeypatch.setattr(runner.atomic, "write_json", lambda *a, **k: (_ for _ in ()).throw(PermissionError("held")))
    assert runner.Job._update_json(job, status="done") is False


def test_a_second_camera_is_covered(tmp_path):
    camera = tmp_path / "takes/cam2/speech_take_01.mp4"
    put(camera, "camera")
    take, params, work = fixed_edit(tmp_path)
    plan = tmp_path / "edit_v001" / (take.stem + "_edit.json")
    put(plan, dict(json.loads(plan.read_text()), cam2={"file": str(camera)}))
    assert cache.seed(tmp_path, params, cache.inputs(take)) == "edit_v001"
    assert json.loads((tmp_path / "edit_v002" / plan.name).read_text())["cam2"]
    put(tmp_path / "takes/cam2/speech_take_01.json", {"spans": [[1, 2]]})
    assert not cache.seed(tmp_path, dict(params, out="edit_v003"), cache.inputs(take))


def test_the_steps_say_what_was_used_again(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "prepare", lambda job: "edit_v001")
    output, io = play(tmp_path, ["EVALUATE good sound", "PLAN 1 shots, 60 s"] + both(tmp_path), cuts=["3-4"])
    assert steps(output)[:2] == ["1/6 Using the previous recording check", "2/6 Planning the cuts"]
    work = tmp_path / "edit_v001/_build/a_take_01"
    put(tmp_path / "edit_v001/a_take_01_edit.json", dict(start=0, end=60)); put(work / "repairs.json", {})
    output, io = play(tmp_path, ["EVALUATE good sound", "PLAN keeping the plan"] + both(tmp_path), fix=True)
    assert steps(output)[1].endswith("Keeping the previous cuts") and io.commands[0][io.commands[0].index("--repairs") + 1] == str(work / "repairs.json")


# ---- the Studio's own steps
def test_a_hook_that_repairs_captions_says_so(monkeypatch, capsys):
    monkeypatch.setattr(studio_edit.caption_repair, "repair", lambda *a: 3)
    studio_edit.Hooks("py").after_plan("edit", "take", {})
    assert "Removed 3 repeated caption words" in capsys.readouterr().out


@pytest.mark.parametrize("reflection, portrait", [(False, None), (True, None), (False, (20, True, False)), (True, (0, False, True))])
def test_the_picture_goes_through_the_steps_that_were_asked(tmp_path, monkeypatch, reflection, portrait):
    order = []
    monkeypatch.setattr(studio_edit.grade_timing, "prepare", lambda *a: order.append("timing") or ("on_clock.mp4", "maps", (30, 90)))
    monkeypatch.setattr(studio_edit.grade_timing, "verify", lambda path, clock: order.append(("checked", path, clock)))
    monkeypatch.setattr(studio_edit, "grade_depth", lambda raw, *a: order.append("depth") or ("soft", "Focus Depth=80"))
    monkeypatch.setattr(studio_edit, "grade_source", lambda take, root, stamp: order.append("reflection") or stamp.update(studio_reflection="k") or "clean.mp4")
    from studio.jobs import portrait as module
    monkeypatch.setattr(module, "prepare", lambda source, work, root, stamp, *how: order.append(("portrait", source, how)) or "face.mp4")
    got = studio_edit.Hooks("py", reflection, portrait).main_picture("t.mp4", "work", "depths", 30, True, {}, None, "engine", {})
    before = "clean.mp4" if reflection else "on_clock.mp4"
    last = "face.mp4" if portrait else before
    assert order == (["timing", "depth"] + (["reflection"] if reflection else []) + ([("portrait", before, portrait)] if portrait else [])
                     + [("checked", last, (30, 90))])
    assert got["take"] == last and got["depth"] == "soft" and got["stamp"]["studio_timeline"] == [30, 90] and got["stamp"]["studio_mask"] == 1


# ---- the hand-off
def hand(folder, lines, code=0, **params):
    job = dict(id="j", kind="hand_off", project=str(folder), tools=dict(python="python", engines="E"),
               params=dict(edit="edit_v001", shape="16x9", program="resolve", **params))
    return replay.run(job, [(lines, code)])


def test_a_hand_off_names_its_file_and_what_is_lost(tmp_path):
    put(tmp_path / "edit_v001/_build/a_take_01_16x9_segs.json", {}); put(tmp_path / "edit_v001/a_take_01_16x9.mp4", "")
    file = tmp_path / "edit_v001/handoff/a.xml"
    put(file, "")
    output, io = hand(tmp_path, ["EXPORT note The captions are a file of their own.", "EXPORT file %s" % file], raw=True)
    assert result(output) == {"folder": "edit_v001/handoff", "file": "edit_v001/handoff/a.xml", "notes": ["The captions are a file of their own."]}
    assert io.commands[0][2:] == [os.path.join("E", "export_timeline.py"), str(tmp_path / "edit_v001"), "--take", "a_take_01", "--shape", "16x9", "--program", "resolve", "--raw"]
    assert output[-1] == "DONE" and "STEP 1/1 Getting your edit ready for DaVinci Resolve" in output
    output, _ = hand(tmp_path, ["EXPORT this edit was built before the hand-off was added"], 1)
    assert output[-1] == "FAILED This edit was built before the hand-off was added"
    output, _ = hand(tmp_path, ["EXPORT note Something."])
    assert output[-1].startswith("FAILED ")                                 # no file named: never DONE


def test_a_hand_off_needs_a_finished_video(tmp_path):
    put(tmp_path / "edit_v001/_build/a_take_01_16x9_segs.json", {})
    output, io = hand(tmp_path, [])
    assert io.commands == [] and "Make the video first" in output[-1]


# ---- what a version says it changed
def test_a_version_names_the_persons_changes():
    said = versions._asked({}, dict(pauses="tighter", fix=True, cuts=["1-2"], voice="v.wav"))
    assert said == ["Pauses tidy → tighter.", "Automatic fixing off → on.", "Your cuts 0 → 1.", "The voice from another program is used."]
    assert versions._asked({}, dict(pauses="tidy", fix=False, cuts=[])) == []


def test_a_stop_while_the_video_is_made_once_more_keeps_the_first(tmp_path, monkeypatch):
    from studio.jobs import first_video
    from studio.jobs.adapters import base
    from studio.jobs.adapters.make_video import MakeVideo
    asked = []

    class Stopped(replay.ReplayIO):
        def engine(self, argv, on_line, stdin=False, limit=None):
            super().engine(argv, on_line, stdin, limit)
            raise base.Cancelled()
    monkeypatch.setattr(first_video, "bring_back", lambda out: asked.append(str(out)) or True)
    take = tmp_path / "takes/a_take_01.mp4"; take.parent.mkdir(); take.write_bytes(b"x")
    job = dict(id="j", kind="make_video", project=str(tmp_path), tools=dict(python="python", engines="E"),
               params=dict(MAKE, look="none", shapes=["16x9", "9x16"], fix=True))
    io = Stopped([(BEFORE + both(tmp_path) + AGAIN[:2], 0)])
    MakeVideo(job, io).run()
    assert io.out[-1] == "DONE" and any("The first video is kept" in line for line in io.out)
    assert asked[0].endswith("edit_v001")
    monkeypatch.setattr(first_video, "bring_back", lambda *a: False)
    with pytest.raises(base.Cancelled): MakeVideo(job, Stopped([(BEFORE, 0)])).run()


# ---- a finished video that was put aside, brought back by the Studio itself
def put_aside(folder, rows=None, status="running"):
    edit, there = folder / "edit_v001", folder / "edit_v001/_build/a_take_01/first_video"
    there.mkdir(parents=True)
    (edit / "a_16x9.mp4").write_text("half made"); (edit / "a_16x9_QA.txt").write_text("new"); (there / "0").write_text("the first")
    put(there / "names.json", {"files": [["a_16x9.mp4", "0", False], ["a_16x9_QA.txt", None, False]] if rows is None else rows})
    params = dict(take="takes/a_take_01.mp4", out="edit_v001", shapes=["16x9"], fix=True, cuts=["1-2"])
    put(folder / "jobs/20261225-101010-make_video/job.json", dict(id="20261225-101010-make_video", kind="make_video", status=status, params=params))
    return edit, there


@pytest.mark.parametrize("status", ["running", "cancelled", "interrupted"])
def test_opening_the_project_brings_the_first_video_back(tmp_path, status):
    edit, there = put_aside(tmp_path, status=status)
    [job] = api.interrupted(str(tmp_path))
    assert job.state == "done" and job.params["cuts"] == ["1-2"]
    assert (edit / "a_16x9.mp4").read_text() == "the first" and not (edit / "a_16x9_QA.txt").exists() and not there.exists()
    assert api.interrupted(str(tmp_path)) == []


def test_a_held_file_is_tried_again_the_next_time(tmp_path, monkeypatch):
    from studio.jobs import first_video
    edit, there = put_aside(tmp_path); real = first_video.os.replace

    def held(a, b):
        if str(b).endswith("a_16x9.mp4"): raise PermissionError("held")
        return real(a, b)
    monkeypatch.setattr(first_video.os, "replace", held)
    assert [j.state for j in api.interrupted(str(tmp_path))] == ["interrupted"] and (there / "0").exists()
    monkeypatch.setattr(first_video.os, "replace", real)
    assert [j.state for j in api.interrupted(str(tmp_path))] == ["done"] and (edit / "a_16x9.mp4").read_text() == "the first"


@pytest.mark.parametrize("row", [["../mine.txt", "0", False], ["../mine.txt", None, False], ["a_16x9.mp4", "../../../../mine.txt", False], ["", None, False], [".", None, False], ["_build", None, False],
                                 ["a_16x9.mp4", "..", False], [5, None, False], "x"])
def test_a_list_from_elsewhere_touches_nothing_outside_its_version(tmp_path, row):
    from studio.jobs import first_video
    (tmp_path / "mine.txt").write_text("mine")
    edit, there = put_aside(tmp_path, [row])
    assert not first_video.bring_back(edit, seconds=0)
    assert (tmp_path / "mine.txt").read_text() == "mine" and (edit / "a_16x9.mp4").read_text() == "half made" and (there / "0").exists()


def test_a_folder_used_again_belongs_to_its_last_job(tmp_path):
    edit, there = put_aside(tmp_path, status="cancelled")
    last = tmp_path / "jobs/20261225-111111-make_video"
    put(last / "job.json", dict(id=last.name, kind="make_video", status="failed", params=dict(out="edit_v001", cuts=["5-6"])))
    assert [(j.id, j.state) for j in api.interrupted(str(tmp_path))] == [(last.name, "done")]


def test_the_job_is_finished_even_when_it_could_not_be_written_down_at_once(tmp_path, monkeypatch):
    from studio.jobs import runner
    put_aside(tmp_path); real = runner.atomic.write_json

    def held(*a, **k): raise PermissionError("held")
    monkeypatch.setattr(runner.atomic, "write_json", held)
    assert api.interrupted(str(tmp_path)) == []
    monkeypatch.setattr(runner.atomic, "write_json", real)
    assert [j.state for j in api.interrupted(str(tmp_path))] == ["done"] and api.interrupted(str(tmp_path)) == []


def test_a_shot_list_changed_by_hand_is_kept_beside(tmp_path):
    edit, there = put_aside(tmp_path, [["a_edit.json", "0", True]])
    (edit / "a_edit.json").write_text("my own shots")
    assert [j.state for j in api.interrupted(str(tmp_path))] == ["done"] and (edit / "a_edit.json").read_text() == "the first"
    [mine] = (edit / "_build/a_take_01").glob("a_edit_set_aside_*.json"); assert mine.read_text() == "my own shots"


def test_a_shape_that_was_not_made_is_not_a_finished_job(tmp_path):
    """The engine once ended well after Blender had stopped in the middle of the tall video."""
    half = both(tmp_path)[:2]; put(tmp_path / "edit_v001/a_take_01_16x9.mp4", {})
    output, _ = play(tmp_path, half)
    assert not [line for line in output if line.startswith("RESULT ")]
    assert "did not" in output[-1] or "without making every video" in " ".join(output)
    assert "Finished before that: edit_v001/a_take_01_16x9.mp4" in " ".join(output)


def test_a_script_that_stops_in_blender_ends_with_an_error():
    import re
    for name in ("make_edit.py", "plan_edit.py", "depth_take.py"):
        text = (Path(__file__).resolve().parents[1] / "engines/takeeditor" / name).read_text(encoding="utf-8")
        assert not re.search(r'"--factory-startup", "-P"', text) and '"--python-exit-code", "1", "-P"' in text


@pytest.mark.parametrize("more, frames", [({}, True), ({"short": False}, False)])
def test_the_second_cameras_face_and_what_its_colors_need_go_along(tmp_path, more, frames):
    take, params, work = fixed_edit(tmp_path)
    put(tmp_path / "takes/cam2" / take.name, "x")
    old = tmp_path / "edit_v001/_build" / take.stem; plan = tmp_path / "edit_v001" / (take.stem + "_edit.json")
    put(plan, dict(json.loads(plan.read_text()), cam2=dict(gain=[1, 1, .5], **more)))
    for name in ("cam2/face.json", "cam2/frames/0001.jpg"): put(old / name, "x")
    put(tmp_path / "jobs/earlier/analysis_inputs.json", cache.inputs(take))
    params = dict(params, caption_words=[{"t": 1, "lines": ["a"]}])
    assert cache.seed(tmp_path, params, cache.inputs(take)) == "edit_v001"
    new = tmp_path / work
    assert (new / "cam2/face.json").is_file() and (new / "cam2/frames/0001.jpg").is_file() is frames and (new / "frames/0001.jpg").is_file() is frames
    assert "review" not in json.loads((new / "plan_written.json").read_text())
