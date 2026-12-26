"""The jobs interface of amendments 3 and 4, as the fake gives it. SPDX-License-Identifier: GPL-3.0-or-later"""
import dataclasses
import json
import os
import shutil
import tempfile
import time
import unittest

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("PySide6 is not installed")

from studio.core.fakes import fake_runner as fr

_app = QApplication.instance() or QApplication([])
PROJECT = os.path.join(os.path.abspath(os.sep), "nowhere", "My video")      # absolute, and not there: nothing is written
MAKE = {"take": "takes/My_take_03.mp4", "out": "edit_v002", "shapes": ["16x9", "9x16"], "look": "none", "source": "teleprompter"}
PARAMS = {
    "make_video": MAKE, "check": {"video": "edit_v002/My_take_03_16x9.mp4"},
    "hand_off": {"edit": "edit_v002", "shape": "16x9", "program": "resolve"},
    "review": {"edit": "edit_v002"}, "broll_find": {"edit": "edit_v002", "video": "My_take_03_16x9.mp4"},
    "broll_apply": {"edit": "edit_v002", "shapes": ["16x9", "9x16"]}, "music_find": {"edit": "edit_v002", "video": "My_take_03_16x9.mp4"},
    "music_apply": {"edit": "edit_v002", "shapes": ["16x9"], "pictures": True},
    "broll_search": {"edit": "edit_v002", "video": "My_take_03_16x9", "t0": 6.0, "t1": 9.0, "line": "our fathers", "words": ["old map"], "libraries": ["nasa"]},
    "music_list": {"edit": "edit_v002"}, "music_preview": {"edit": "edit_v002", "video": "My_take_03_16x9", "t0": 2.0, "t1": 9.0},
    "podcast": {"out": "podcast/v001", "episode": {"parts": [{"take": "takes/My_take_03.mp4"}]}},
}
NAMES = ("started", "step", "sub", "eta", "note", "ask", "artifact", "result", "not_answering", "finished")


def _watch(r, on_ask=None):
    """Record every signal as (name, *args). on_ask(job_id, ask_id, question) may answer."""
    seen = []
    for name in NAMES:
        getattr(r.signals, name).connect(lambda *a, _n=name: seen.append((_n,) + a))
    if on_ask: r.signals.ask.connect(on_ask)
    return seen


def _pump(r, job_id, seconds=10.0):
    end = time.time() + seconds
    while r.info(job_id).state == "running" and time.time() < end:
        _app.processEvents(); time.sleep(0.001)
    _app.processEvents()


def _run(kind, params, on_ask=None, speed=0, **kw):
    r = fr.FakeRunner(speed=speed, **kw)
    seen = _watch(r, (lambda j, a, q: on_ask(r, j, a, q)) if on_ask else None)
    job = r.start(PROJECT, kind, params)
    _pump(r, job)
    return r, job, seen


def _of(seen, name):
    return [e for e in seen if e[0] == name]


YES = lambda r, j, a, q: r.answer(j, a, "yes")
NO = lambda r, j, a, q: r.answer(j, a, "no")


def test_the_module_has_exactly_the_contracts_calls_and_types():
    for name in ("start", "answer", "cancel", "current", "info", "interrupted", "signals"):
        assert callable(getattr(fr, name)), name
    assert [f.name for f in dataclasses.fields(fr.JobInfo)] == [
        "id", "kind", "project", "params", "state", "reason", "result", "artifacts", "notes", "step", "eta", "ask_id",
        "question", "not_answering", "started", "ended"]
    assert fr.STATES == ("running", "done", "failed", "cancelled", "interrupted")
    assert all(hasattr(fr.Signals, n) for n in NAMES)
    assert fr.signals() is fr.signals() and fr.current() is None
    assert sorted(fr.PARAMS) == sorted(fr.KINDS)


def test_start_returns_an_id_at_once_and_started_comes_first():
    r = fr.FakeRunner(speed=0)
    seen = _watch(r)
    job = r.start(PROJECT, "make_video", MAKE)
    assert isinstance(job, str) and job.endswith("-make_video") and len(job) == len("20261219-153100-make_video")
    assert seen == [("started", job, "make_video", PROJECT)] and r.current() == job          # nothing else yet: it did not block
    i = r.info(job)
    assert (i.state, i.kind, i.project, i.params, i.result, i.step, i.eta, i.ended) == ("running", "make_video", PROJECT, MAKE, None, (0, 0, ""), -1, "")
    assert i.started.endswith("Z") and len(i.started) == 20
    i.params["take"] = "changed"                                 # a copy
    assert r.info(job).params == MAKE
    _pump(r, job)
    assert r.current() is None


def test_make_video_plays_the_contracts_lines_in_order():
    r, job, seen = _run("make_video", MAKE)
    assert all(e[1] == job for e in seen)                        # every signal carries the job id first
    steps = _of(seen, "step")
    assert [e[2:4] for e in steps] == [(1, 6), (2, 6), (3, 6), (4, 6), (5, 6), (6, 6)]
    assert [e[4] for e in steps] == ["Looking at your recording", "Planning the cuts", "Making the wide video",
                                     "Making the tall video", "Checking the wide video", "Checking the tall video"]
    etas = [e[2] for e in _of(seen, "eta")]
    assert len(etas) == 6 and etas == sorted(etas, reverse=True) and etas[-1] > 0
    assert {e[2] for e in _of(seen, "note")} == {"info", "warn"} and _of(seen, "sub")
    arts = _of(seen, "artifact")
    roles = [e[2] for e in arts]
    assert roles.count("video_16x9") == 1 and roles.count("video_9x16") == 1 and "captions" in roles and "log" in roles
    assert all(os.path.isabs(e[3]) and e[3].startswith(PROJECT) for e in arts)               # amendment 4: absolute in the signal
    assert ("artifact", job, "video_16x9", os.path.join(PROJECT, "edit_v002", "My_take_03_16x9.mp4")) in arts
    results = _of(seen, "result")
    assert len(results) == 1 and seen[-2] is results[0] and seen[-1] == ("finished", job, "done", "")
    result = results[0][2]
    assert result["edit"] == "edit_v002" and sorted(result["videos"]) == ["16x9", "9x16"] and result["fake"] is True
    assert result["videos"]["16x9"]["file"] == "edit_v002/My_take_03_16x9.mp4"               # amendment 4: relative, forward slashes
    i = r.info(job)
    assert (i.state, i.reason, i.result, i.step[:2]) == ("done", "", result, (6, 6)) and i.ended and len(i.artifacts) == len(arts)
    lines = [line for way, line in r.log(job) if way == "<"]
    assert "ARTIFACT video_16x9 edit_v002/My_take_03_16x9.mp4" in lines            # on the wire: relative, forward slashes
    assert lines[0] == "HELLO 1 " + job and lines[-1] == "DONE" and lines[-2].startswith("RESULT ")
    assert sum(1 for x in lines if x.split(" ")[0] in fr.FINAL) == 1


def test_a_look_adds_a_step_and_one_shape_drops_two():
    _, _, seen = _run("make_video", dict(MAKE, shapes=["9x16"], look="style:dramatic"))
    assert [e[4] for e in _of(seen, "step")] == ["Looking at your recording", "Planning the cuts", "Fitting the look",
                                                 "Making the tall video", "Checking the tall video"]


def test_one_job_at_a_time_a_second_is_refused_not_queued():
    r = fr.FakeRunner(speed=0)
    job = r.start(PROJECT, "check", PARAMS["check"])
    try:
        r.start(PROJECT, "check", PARAMS["check"]); assert False, "should be busy"
    except fr.Busy as e:
        assert str(e) == "busy"
    _pump(r, job)
    second = r.start(PROJECT, "check", PARAMS["check"])          # free again once the first has ended
    assert second != job                                         # in the same second it gets "-2"; a slow run may tick over
    assert second.endswith("-check") or second.startswith(job[:15])
    _pump(r, second)
    try:
        r.info("no-such-job"); assert False
    except KeyError:
        pass


def test_start_refuses_what_the_contract_does_not_allow():
    r = fr.FakeRunner(speed=0)
    bad = [("upload", {}), ("make_video", {"take": "takes/a.mp4"}), ("make_video", dict(MAKE, colour="red")),
           ("make_video", dict(MAKE, take="C:\\Users\\ann\\a.mp4")), ("check", {"video": "edit_v001\\a.mp4"})]
    for kind, params in bad:
        try:
            r.start(PROJECT, kind, params); assert False, (kind, params)
        except ValueError:
            pass
    try:
        r.start("My video", "make_video", MAKE); assert False
    except ValueError:
        pass
    assert r.current() is None


def test_a_job_that_fails_gives_one_sentence_and_no_result():
    r, job, seen = _run("make_video", dict(MAKE, _fake="fail"))
    name, _, state, reason = seen[-1]
    assert (name, state) == ("finished", "failed") and "made up" in reason and "\n" not in reason
    assert not _of(seen, "result") and r.info(job).result is None and r.info(job).reason == reason
    assert 0 < len(_of(seen, "step")) < 6 and _of(seen, "artifact")[-1][2] == "log"


def test_a_host_that_dies_is_reported_as_the_contract_says():
    _, job, seen = _run("make_video", dict(MAKE, _fake="no_result"))
    assert seen[-1] == ("finished", job, "failed", "the job stopped without a result") and len(_of(seen, "finished")) == 1


def test_cancel_returns_at_once_and_ends_it_cancelled():
    r = fr.FakeRunner(speed=50)                                  # with pauses, so there is a middle to stop in
    seen = _watch(r)
    job = r.start(PROJECT, "make_video", MAKE)
    r.signals.step.connect(lambda j, n, t, text: (r.cancel(j), r.cancel(j)) if n == 2 else None)
    _pump(r, job)
    assert seen[-1] == ("finished", job, "cancelled", "") and [e[2] for e in _of(seen, "step")] == [1, 2]
    assert r.current() is None and r.info(job).state == "cancelled"
    log = r.log(job)
    assert log[-1] == ("<", "CANCELLED") and [w for w, l in log if l == "CANCEL"] == [">"]       # asked twice, sent once
    r.cancel(job); r.cancel("no-such-job")                       # after the end, or for nobody: nothing happens


def test_a_send_question_waits_for_answer_and_yes_carries_on():
    r = fr.FakeRunner(speed=0)
    seen = _watch(r)
    job = r.start(PROJECT, "review", PARAMS["review"])
    _pump(r, job, seconds=0.3)                                   # nobody answers: it waits
    i = r.info(job)
    assert i.state == "running" and i.ask_id == "q1" and not _of(seen, "finished")
    _, _, ask_id, q = _of(seen, "ask")[0]
    assert ask_id == "q1" and q == i.question and q["kind"] == "send" and q["default"] == "no"
    assert q["not_sent"] == ["the video", "the sound"] and q["to"] == "Claude Code CLI" and q["what"]
    assert q["billing"] == "plan" and q["most_cost_usd"] is None and q["size"]                 # amendment 6
    assert q["cost_basis"] == "Nothing from the Studio. It uses your plan's allowance."
    assert r.answer(job, "q9", "yes") is False and r.answer("no-such-job", "q1", "yes") is False
    assert r.info(job).state == "running"
    assert r.answer(job, "q1", "yes") is True and r.info(job).ask_id is None
    _pump(r, job)
    assert seen[-1] == ("finished", job, "done", "") and _of(seen, "result")[0][2]["sent"] is True
    assert _of(seen, "step")[-1][2:4] == (3, 3) and len(_of(seen, "sub")) == 6
    assert (">", "ANSWER q1 yes") in r.log(job)
    assert r.answer(job, "q1", "yes") is False                   # the question is closed


def test_no_means_nothing_is_sent_and_the_job_still_ends_done():
    for kind in fr.ASKING_KINDS:
        r, job, seen = _run(kind, PARAMS[kind], on_ask=NO)
        assert seen[-1] == ("finished", job, "done", ""), kind
        assert _of(seen, "result")[0][2]["sent"] is False, kind
        assert not [e for e in _of(seen, "step") if "review" in e[4].lower() or "Looking for" in e[4]], kind


def test_the_picture_search_names_the_other_places():
    _, _, seen = _run("broll_find", PARAMS["broll_find"], on_ask=YES)
    ai, search = [e[3] for e in _of(seen, "ask")]                # two questions: the captions to the AI, then the words to the libraries
    assert "also" not in ai and "Wikimedia Commons" in search["to"] and '"old coast map"' in search["what"]
    assert _of(seen, "result")[0][2]["pictures"] == 8


def test_every_kind_runs_to_done_with_one_result():
    for kind in fr.KINDS:
        _, job, seen = _run(kind, PARAMS[kind], on_ask=YES)
        assert seen[0][0] == "started" and seen[-1] == ("finished", job, "done", ""), kind
        assert len(_of(seen, "result")) == 1 and isinstance(_of(seen, "result")[0][2], dict), kind
        steps = _of(seen, "step")
        assert steps and all(1 <= e[2] <= e[3] for e in steps), kind
        assert all(os.path.isabs(e[3]) for e in _of(seen, "artifact")), kind


def test_a_job_that_stops_talking_shows_not_answering_and_can_be_stopped():
    r = fr.FakeRunner(speed=0)
    seen = _watch(r)
    job = r.start(PROJECT, "make_video", dict(MAKE, _fake="stall"))
    _pump(r, job, seconds=0.3)
    assert ("not_answering", job, True) in seen and r.info(job).state == "running" and r.info(job).not_answering
    r.cancel(job)
    _pump(r, job)
    assert seen[-1] == ("finished", job, "cancelled", "") and ("not_answering", job, False) in seen


def test_interrupted_jobs_are_found_when_a_project_is_opened():
    project = tempfile.mkdtemp(prefix="project_", dir=os.environ.get("STUDIO_TEST_TMP"))
    try:
        r = fr.FakeRunner(speed=0)
        assert r.interrupted(project) == []
        for name, status in (("20261218-100000-make_video", "running"), ("20261218-110000-check", "done")):
            os.makedirs(os.path.join(project, "jobs", name))
            with open(os.path.join(project, "jobs", name, "job.json"), "w", encoding="utf-8") as f:
                json.dump({"protocol": 1, "id": name, "kind": name.split("-", 2)[2], "params": {"out": "edit_v004"},
                           "status": status, "started": "2026-12-18T15:00:00Z"}, f)
        found = r.interrupted(project)
        assert len(found) == 1
        i = found[0]
        assert (i.id, i.kind, i.state, i.project, i.params, i.started) == (
            "20261218-100000-make_video", "make_video", "interrupted", project, {"out": "edit_v004"}, "2026-12-18T15:00:00Z") and i.ended
        on_disk = json.load(open(os.path.join(project, "jobs", i.id, "job.json"), encoding="utf-8"))
        assert on_disk["status"] == "interrupted" and on_disk["ended"] == i.ended
        assert r.interrupted(project) == []                      # told once
    finally:
        shutil.rmtree(project, ignore_errors=True)


def test_replay_of_given_lines_and_unknown_words_are_ignored():
    text = ("# a case written by hand\nHELLO 1 x\n+0 STEP 1/2 One\nWHATEVER a newer host might say\nSUB 0/0 moving\n"
            "ETA -1\nSTEP 2/2 Two\nNOTE warn careful\nARTIFACT captions edit v1/a b.srt\nARTIFACT log C:\\outside\\x.txt\n"
            "ARTIFACT log ../other project/x.txt\nRESULT {\"n\": 1}\nDONE\n")
    assert fr.parse_replay(text)[1] == (0.0, "STEP 1/2 One")
    r = fr.FakeRunner(speed=0)
    seen = _watch(r)
    job = r.replay(PROJECT, text); _pump(r, job)
    assert [e[0] for e in seen] == ["started", "step", "sub", "eta", "step", "note", "artifact", "result", "finished"]
    assert seen[2] == ("sub", job, 0, 0, "moving") and seen[3] == ("eta", job, -1)
    assert seen[6] == ("artifact", job, "captions", os.path.join(PROJECT, "edit v1", "a b.srt")) and seen[7] == ("result", job, {"n": 1})
    seen.clear()
    r.signals.ask.connect(lambda j, a, q: r.answer(j, a, "a"))
    job = r.replay(PROJECT, ["STEP 1/1 Only", "ASK q7 {\"kind\":\"choose\",\"options\":[{\"id\":\"a\",\"label\":\"A\"}]}", "DONE"]); _pump(r, job)
    assert _of(seen, "ask")[0][2] == "q7" and seen[-1][2] == "done"
    job = r.replay(PROJECT, ["STEP 1/1 Only"]); _pump(r, job)    # lines that just stop: no final line
    assert seen[-1] == ("finished", job, "failed", fr.NO_RESULT)


def test_pauses_are_real_and_speed_divides_them():
    r = fr.FakeRunner(speed=1.0)
    t0 = time.time()
    job = r.replay(PROJECT, [(0.15, "STEP 1/1 Only"), (0.15, "DONE")]); _pump(r, job)
    took = time.time() - t0
    assert r.info(job).state == "done" and 0.25 < took < 2.0, took
    total = sum(p for p, _ in fr.script(PROJECT, "make_video", MAKE) if p != "ASK")
    assert 15 < total < 40                                       # a demo make_video is about half a minute


def test_stand_in_files_land_in_a_project_folder_that_exists():
    project = tempfile.mkdtemp(prefix="project_", dir=os.environ.get("STUDIO_TEST_TMP"))
    try:
        r = fr.FakeRunner(speed=0)
        seen = _watch(r)
        job = r.start(project, "make_video", dict(MAKE, take="takes/My_take_01.mp4", out="edit_v001")); _pump(r, job)
        video = os.path.join(project, "edit_v001", "My_take_01_16x9.mp4")
        assert ("artifact", job, "video_16x9", video) in seen
        assert "not a video" in open(video, encoding="utf-8").read()
        qa = json.load(open(os.path.join(project, "edit_v001", "My_take_01_16x9_QA.json"), encoding="utf-8"))
        assert qa["fails"] == 0 and qa["warns"] == 1 and qa["results"] and qa["fake"] is True
        assert os.path.isfile(os.path.join(project, "edit_v001", "My_take_01_9x16.mp4"))
        assert os.path.isfile(os.path.join(project, "edit_v001", "My_take_01_16x9.srt"))
        job = r.start(project, "make_video", dict(MAKE, out="edit_v002", _fake="stall"))
        _pump(r, job, seconds=0.2); r.cancel(job); _pump(r, job)
        assert os.listdir(os.path.join(project, "edit_v002")) == ["CANCELLED.txt"]
        r2 = fr.FakeRunner(speed=0, write_files=False)
        job = r2.start(project, "make_video", dict(MAKE, out="edit_v003")); _pump(r2, job)
        assert not os.path.exists(os.path.join(project, "edit_v003"))
    finally:
        shutil.rmtree(project, ignore_errors=True)
