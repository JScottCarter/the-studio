"""qa_predict.py: faults found before the video is made, and nothing passed that was not measured.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import copy
from pathlib import Path
import sys

import numpy as np
import pytest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent / "engines" / "takeeditor"), str(TESTS / "reference")]
import planted_faults as bench  # noqa: E402
import qa_predict as q  # noqa: E402

FS = 48000


def codes(items): return [p["code"] for p in items]


def tone(seconds, level, hz=997): return 10 ** (level / 20) * np.sin(2 * np.pi * hz * np.arange(round(seconds * FS)) / FS)


def test_loudness_is_the_standard_one():
    # ITU-R BS.1770: a full 997 Hz tone in one channel is -3.01 LUFS, in both 0.0
    assert q.loudness(tone(5, 0), FS) == pytest.approx(-3.01, abs=.05)
    assert q.loudness(np.stack([tone(5, -20)] * 2, 1), FS) == pytest.approx(-20, abs=.05)
    # silence is left out, so a long pause does not make a voice quieter
    assert q.loudness(np.concatenate([tone(5, -20), np.zeros(5 * FS)]), FS) == pytest.approx(-23, abs=.2)


def sound(gap, click):
    r = np.random.default_rng(1)
    talk = lambda s: r.normal(0, .1, round(s * FS))
    quiet = r.normal(0, .0005, round(gap * FS))
    for t in np.arange(.5, gap - .3, .5):
        i = round(t * FS)
        quiet[i:i + round(click * FS)] += r.normal(0, .1, round(click * FS))
    return q.dead_air(q.silences(q.levels(np.concatenate([talk(3), quiet, talk(3)]), FS))[0])


def test_a_click_does_not_hide_a_long_pause_but_a_word_does():
    [found] = sound(2.4, .03)
    assert found["t0"] == pytest.approx(3, abs=.1) and found["measured"] == pytest.approx(2.4, abs=.15)
    assert not sound(2.4, .2)


@pytest.fixture(scope="module")
def two_cameras(): return bench.Edit(1)


@pytest.fixture(scope="module")
def read_again(): return bench.Edit(2)


def test_what_only_the_finished_video_shows_is_never_a_pass(two_cameras):
    r = two_cameras.check()
    assert not bench.bad(r) and {"black", "camera_light"} <= set(codes(r["not_measured"]))


def test_what_the_plan_could_not_measure_is_said(two_cameras):
    e = copy.deepcopy(two_cameras)
    e.plan["not_measured"] = [dict(code="jump", why="the picture around this cut could not be read")]
    assert "The picture around this cut could not be read." in [u["why"] for u in e.check()["not_measured"]]


@pytest.mark.parametrize("missing, code", [("words", "caption_words"), ("faces", "head_edge")])
def test_a_missing_analysis_is_not_measured(two_cameras, tmp_path, missing, code):
    S, plan, edit = two_cameras.save(tmp_path)
    for f in Path(edit).rglob("words.json" if missing == "words" else "face.json"): f.unlink()
    r = q.predict(S, plan, edit, "Talk_take_01")
    assert code in codes(r["not_measured"]) and code not in codes(r["problems"])


@pytest.mark.parametrize("kind, name", [("cam2", "second camera"), ("pick_", "line read again")])
def test_a_face_that_was_not_followed_is_said_for_each_recording(two_cameras, read_again, tmp_path, kind, name):
    S, plan, edit = (two_cameras if kind == "cam2" else read_again).save(tmp_path)
    [f] = [f for f in Path(edit).rglob("face.json") if f.parent.name.startswith(kind)]; f.unlink()
    [u] = [u for u in q.predict(S, plan, edit, "Talk_take_01")["not_measured"] if u["code"] == "head_edge"]
    assert name in u["why"]


def test_what_the_finished_video_cannot_show_is_marked(read_again):
    e = copy.deepcopy(read_again)
    e.plan["not_measured"] = [dict(code="other", why="very quiet speech could not be looked for")]
    e.plan["pickups"][0]["match"] = dict(gain_db=0, eq=[], color=[1, 1, 1], poor=["the background is not lit as in the take"], not_measured=[])
    r = e.check()
    assert [p["code"] for p in r["problems"] if p["data"].get("paper_only")] == ["pickup_color"]
    assert [u["code"] for u in r["not_measured"] if u.get("paper_only")] == ["other"] and "black" in codes(r["not_measured"])


def shots(look, scale=1.0):
    part = lambda rec, at, s: dict(kind="take", rec=rec, n=150, size="wide", scale=s, cx=960, cy=540, **{"in": at})
    S = dict(fps=30, parts=[part(0, 0, 1.0), part(150, 400, scale)], segs=[], soft=[])
    return q.jumps(q.shots_of(S, dict(shots=[dict(), dict(join_look=look)])))


def test_a_cut_whose_frames_match_is_no_jump_and_one_left_open_is():
    assert shots("cut") == []
    [open_] = shots("left")
    assert open_["code"] == "jump" and open_["level"] == "WARN"
    [plain] = shots(None)
    assert plain["level"] == "FAIL" and shots("cut", 1.02)[0]["code"] == "jump"      # matched, but then framed otherwise


def test_a_second_camera_whose_clock_runs_apart_is_judged_shot_by_shot(two_cameras):
    e = copy.deepcopy(two_cameras)
    e.plan["shots"] = [dict(lag=.4) if p["kind"] == "cam2" else dict() for p in e.parts]
    e.plan["cam2"]["lag"] = .2                                    # at the start of the take; the shots carry their own
    assert "lip_sync" not in codes(e.check()["problems"])
    next(s for s in e.plan["shots"] if s)["lag"] = .1
    [p] = [p for p in e.check()["problems"] if p["code"] == "lip_sync"]
    assert p["data"]["camera"] == 2 and abs(p["measured"]) == pytest.approx(.3, abs=.04)


def test_a_line_read_again_that_could_not_be_matched_is_said(read_again):
    assert "pickup_color" in codes(read_again.check()["not_measured"])                # nobody compared them
    e = copy.deepcopy(read_again)
    e.plan["pickups"][0]["match"] = dict(gain_db=0, eq=[], color=[1, 1, 1], poor=["the color is still 8 apart", "the tone is still 5 dB apart"], not_measured=[])
    r = e.check()
    assert {p["code"]: p["level"] for p in bench.bad(r)} == dict(pickup_color="WARN", pickup_level="WARN") and "pickup_color" not in codes(r["not_measured"])
    e.plan["pickups"][0]["match"] = dict(gain_db=0, eq=[], color=[1.2, 1, 1], poor=[], not_measured=["color: no face was found"])
    whys = " ".join(u["why"] for u in e.check()["not_measured"] if u["code"] == "pickup_color")
    assert "no face was found" in whys and "color correction" in whys                 # the description does not hold it


def test_every_kind_of_fault_is_found_and_good_edits_are_left_alone():
    # a small run of the bench; the whole one is `python tests/reference/planted_faults.py --edits 30`
    r = bench.run(1, first=3)                  # a tall edit with a second camera and a line read again
    assert not r["alarms"]
    planted, found = sum(x[2] for x in r["rows"]), sum(x[3] for x in r["rows"])
    assert planted > 45 and found / planted >= .95
    assert len({x[0] for x in r["rows"] if x[2]}) >= 10


def test_the_finished_video_is_judged_by_the_same_rules():
    text = (Path(q.__file__).with_name("qa_edit.py")).read_text(encoding="utf-8")
    for rule in ("captions", "bare_speech", "dead_air", "short_shots", "jumps", "head_problem", "clipping", "pick_sound", "caption_words", "drift"):
        assert "rules.%s(" % rule in text, rule
    for file in ("qa_predict.py", "repair.py"):
        assert "\u2014" not in Path(q.__file__).with_name(file).read_text(encoding="utf-8")


def test_wording_you_typed_yourself_is_not_a_fault(tmp_path):
    (tmp_path / "_build/a take").mkdir(parents=True)
    (tmp_path / "review_fixes.json").write_text('{"captions": [{"t": 9, "lines": ["only broken anew"]}]}')
    (tmp_path / "_build/a take/given_fixes.json").write_text('{"captions": [{"t": 3.5, "lines": ["mine"], "words": true}]}')
    assert q.own_wording(str(tmp_path)) == [3.5]


def test_black_and_softness_name_their_cause():
    assert "the look adds the rest" in q.dark_cause(.27, .20) and "recorded this dark" in q.dark_cause(.27, .26) and "the look does this" in q.dark_cause(.42, .20)
    assert q.softer_face(5.0, 4.0, 5.0, 4.0) == ("PASS", "")
    level, text = q.softer_face(5.0, 2.8, 4.0, 2.8); assert level == "WARN" and "camera 2" in text and "cannot mend" in text and "next recording" in text
    assert q.softer_face(2.0, 5.0, 2.0, 4.0)[0] == "FAIL" and "camera 1" in q.softer_face(2.0, 5.0, 2.0, 4.0)[1] and q.softer_face(0, 0, 0, 0)[0] == "PASS"


def test_a_dark_face_is_the_recordings_own_only_when_no_shot_was_made_darker():
    assert q.edits_own([.33, .34, .35], .34, -1) == 0 and q.edits_own([.20, .22], .45, -1) == 2           # two shots of ten made too dark
    assert q.edits_own([.20, .22, .33, .34, .35], .35, -1) == 2, "two dark shots among faces that were dark already"
    assert q.edits_own([.64], .63, 1) == 0 and q.edits_own([.75], .63, 1) == 1 and q.edits_own([], .4, 1) == 0 and q.edits_own([.3], None, -1) == 1
