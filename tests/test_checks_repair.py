"""repair.py: what is mended, what is left, and that a spoken word is never touched.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

ENGINE = Path(__file__).resolve().parents[1] / "engines" / "takeeditor"
sys.path.insert(0, str(ENGINE))
import qa_predict  # noqa: E402
import repair  # noqa: E402

FPS = 30


def edit(cuts, shots, end=60.0, start=0.0):
    """a plan and its description from cuts [(t0, t1, why)] and shots [(t0, t1, size, camera)], in take seconds"""
    plan = {"start": start, "end": end, "cuts": [list(c[:2]) for c in cuts], "cut_why": [c[2] for c in cuts],
            "shots": [dict({"t0": a, "t1": b, "size": z, "cam": cam}, **(more[0] if more else {})) for a, b, z, cam, *more in shots]}
    at, segs, last = 0.0, [], start
    for a, b, _ in [*cuts, (end, end, "")]:
        segs.append(["take", last, a, None, None, at])
        at += a - last
        last = b
    rec, parts = 0, []
    for a, b, z, cam, *more in shots:
        n = round((b - a) * FPS)
        parts.append({"kind": "cam2" if cam == 2 else "take", "rec": rec, "n": n, "in": round(a * FPS), "size": z, "scale": {"wide": 1.0, "medium": 1.38, "close": 1.7}[z], "cx": 960, "cy": 540})
        rec += n
    return plan, {"fps": FPS, "frame": [1920, 1080], "parts": parts, "segs": segs}


def fault(code, level="FAIL", t0=None, t1=None, measured=None, **data):
    return qa_predict.problem(code, level, code + " text", t0, t1, measured, **data)


def spoken(*spans, **more): return [dict({"w": "word%d." % i, "t0": a, "t1": b}, **more) for i, (a, b) in enumerate(spans)]


def cuts(r): return repair.read_args(r["args"])["cut"]


ONE = edit([], [(0, 60, "wide", 1)])


def test_a_long_pause_is_cut_inside_its_silence_and_away_from_the_words():
    words = spoken((1, 20), (24, 58))
    r = repair.propose([fault("dead_air", t0=20, t1=24)], *ONE, words)
    [(a, b)] = cuts(r)
    assert (a, b) == pytest.approx((20.30, 23.65), abs=.03)
    assert r["fixed"][0]["code"] == "dead_air" and r["fixed"][0]["t"] == 20 and not r["left"]


@pytest.mark.parametrize("edge", [{"cut_ok": False}, {"edge_ok": [True, False]}, {"from": "script"}])
def test_an_unsure_word_keeps_more_room(edge):
    # the word runs on past where the level says the silence starts
    words = [dict(spoken((1, 20.4))[0], **edge), *spoken((24, 58))]
    r = repair.propose([fault("dead_air", t0=20, t1=24)], *ONE, words)
    assert cuts(r)[0][0] == pytest.approx(20.55, abs=.01)


def test_no_word_is_ever_in_a_cut():
    # a word nobody was sure of sits in the middle of the silence, a quiet voice in another
    r = repair.propose([fault("dead_air", t0=20, t1=23)], *ONE, spoken((1, 20), (21.3, 21.6), (23, 58)))
    assert not cuts(r) and "word1" in r["left"][0]["why"]
    r = repair.propose([fault("dead_air", t0=20, t1=23)], *ONE, spoken((1, 20), (23, 58)), [(1, 20), (21.3, 21.6), (23, 58)])
    assert not cuts(r) and "quietly" in r["left"][0]["why"]
    r = repair.propose([fault("dead_air", t0=20, t1=24)], *ONE, None)
    assert not cuts(r) and "not there" in r["left"][0]["why"]


def test_a_pause_across_a_cut_takes_that_cut_in():
    e = edit([(20.5, 22, "pause")], [(0, 20.5, "wide", 1), (22, 60, "medium", 1)])
    r = repair.propose([fault("dead_air", t0=20, t1=22.5)], *e, spoken((1, 20), (24, 58)))
    # 2.5 s are left of a pause of 4 s: one cut over the old one, 0.65 s stay
    [(a, b)] = cuts(r)
    assert a <= 20.5 and b >= 22 and 4 - (b - a) == pytest.approx(.65, abs=.03)


def test_the_first_try_of_a_line_stays_its_own_cut():
    e = edit([(20.5, 25, "restart")], [(0, 20.5, "wide", 1), (25, 60, "medium", 1)])
    r = repair.propose([fault("dead_air", t0=20, t1=23)], *e, spoken((1, 20), (21, 24.5), (27.5, 58)))
    assert cuts(r) and all(not (a < 24.5 and 21 < b) for a, b in cuts(r))                      # the words of the first try are not asked for again
    assert sum(b - a for a, b in cuts(r)) == pytest.approx(3 - .65, abs=.03)


def test_a_cut_of_the_person_stays_whole():
    state = {"args": {"cut": "10.00-15.00,40.00-41.00"}}
    e = edit([(10, 15, "asked"), (40, 41, "asked")], [(0, 10, "wide", 1), (15, 40, "medium", 1), (41, 60, "wide", 1)])
    r = repair.propose([fault("dead_air", t0=20, t1=24)], *e, spoken((1, 9), (11, 14), (16, 25), (29, 58)), state=state)
    assert (10, 15) in cuts(r) and (40, 41) in cuts(r) and len(cuts(r)) == 3


def test_a_cut_that_would_leave_a_short_shot_carries_the_shot_through():
    e = edit([], [(0, 18, "wide", 1), (18, 60, "medium", 1)])
    r = repair.propose([fault("dead_air", t0=20, t1=24)], *e, spoken((1, 20), (24, 58)))
    assert repair.read_args(r["args"])["join"] == [pytest.approx(20.3, abs=.02)]


def test_the_pause_cuts_close_by_stay():
    # plan_edit.py drops its own cut when another is asked for within 4 s of it: a pause of 3 s would come back
    shots = lambda **m: [(0, 13, "wide", 1), (15.5, 60, "medium", 1, m)]
    said = spoken((1, 12.7), (15.8, 18), (21, 58))
    e = edit([(13, 15.5, "pause")], shots())
    r = repair.propose([fault("dead_air", t0=15.5, t1=18.5)], *e, said)
    assert (13, 15.5) in cuts(r) and len(cuts(r)) == 2
    assert repair.read_args(r["args"])["join"] == [pytest.approx(18.3, abs=.02)]
    # the frames at the cut before were compared and match: the shot is joined there
    good = {"hands": False, "eyes": False, "opposite": False, "soft_landmarks": .01, "soft_area": .01}
    r = repair.propose([fault("dead_air", t0=15.5, t1=18.5)], *edit([(13, 15.5, "pause")], shots(join_measure=good)), said)
    assert repair.read_args(r["args"])["join"] == [13]
    r = repair.propose([fault("dead_air", t0=15.5, t1=18.5)], *e, [*said, {"w": "far", "t0": 13.2, "t1": 13.5}])
    assert not cuts(r) and "Another pause" in r["left"][0]["why"]


@pytest.mark.parametrize("change, why", [({"pauses": "keep"}, "asked to keep"), ({"left_alone": [[20.3, 23.6, "a long pause, but where \"word\" is spoken is not certain"]]}, None)])
def test_what_the_person_asked_wins(change, why):
    plan, S = copy.deepcopy(ONE)
    plan.update(change)
    r = repair.propose([fault("dead_air", t0=20, t1=24)], plan, S, spoken((1, 20), (24, 58)))
    assert (why is None) == bool(cuts(r))
    if why: assert why in r["left"][0]["why"]


def test_a_given_voice_is_never_cut():
    plan, S = copy.deepcopy(ONE)
    S["sound"] = {"voice_kind": "given"}
    r = repair.propose([fault("dead_air", t0=20, t1=24), fault("pickup_level", measured=5, pickup=0, what="level", t0=1, t1=2)], plan, S, spoken((1, 20), (24, 58)))
    assert r["args"] == {} and len(r["left"]) == 2


def short(gone, **more):
    return edit([(20, 20 + gone, "pause")], [(0, 20, "wide", 1), (20 + gone, 22 + gone, "medium", 1, more), (22 + gone, 60, "wide", 1)])


def test_a_short_shot_gets_its_pause_back_unless_that_is_dead_air():
    r = repair.propose([fault("short_shot", t0=20, t1=22, camera=1)], *short(1.0))
    assert r["args"] == {"no_pause_cut": "20.50"}
    r = repair.propose([fault("short_shot", t0=20, t1=22, camera=1)], *short(3.0))
    assert r["args"] == {"join": "20.00"}


def test_where_the_person_moves_the_short_shot_takes_its_neighbors_size():
    p, no = fault("short_shot", t0=20, t1=22, camera=1), {"join_refused": .2}
    r = repair.propose([p], *short(3.0, **no))
    assert r["args"] == {} and "You move" in r["left"][0]["why"]                   # wide on both sides of a cut that shows would jump
    e = edit([(20, 23, "pause")], [(0, 20, "wide", 1), (23, 25, "medium", 1, no), (25, 60, "close", 1)])
    assert repair.propose([p], *e)["args"] == {"shot_fix": "24.00=close"}


def test_a_jump_is_blended_or_gets_another_size():
    shots = [(0, 20, "wide", 1), (22, 40, "wide", 1), (40, 60, "medium", 1)]
    r = repair.propose([fault("jump", t0=20, t1=20, camera=1)], *edit([(20, 22, "asked")], shots))
    assert r["args"] == {"join": "20.00"}
    shots = [(0, 20, "wide", 1), (22, 40, "wide", 1, {"join_look": "left"}), (40, 60, "close", 1), (60, 70, "medium", 1)]
    r = repair.propose([fault("jump", t0=20, t1=20, camera=1)], *edit([(20, 22, "asked")], shots, 70))
    assert r["args"] == {"shot_fix": "31.00=medium"}
    r = repair.propose([fault("jump", t0=20, t1=20, camera=1)], *edit([(20, 22, "asked")], shots[:2]))
    assert r["args"] == {} and "You move" in r["left"][0]["why"]


def test_a_head_at_the_edge_gets_a_wider_shot():
    e = edit([(20, 21, "pause")], [(0, 20, "wide", 1), (21, 60, "medium", 1)])
    r = repair.propose([fault("head_edge", t0=30, t1=30, edge="top", framing="medium", camera=1, in_recording=False)], *e)
    assert r["args"] == {"shot_fix": "40.50=wide", "join": "20.00"}               # wide beside wide: blended
    e[0]["shots"][1]["join_measure"] = {"hands": False, "eyes": False, "opposite": False, "soft_landmarks": .3, "soft_area": .01}
    r = repair.propose([fault("head_edge", t0=30, t1=30, edge="top", framing="medium", camera=1, in_recording=False)], *e)
    assert r["args"] == {} and "jump" in r["left"][0]["why"]                       # the plan measured that a blend would show
    r = repair.propose([fault("head_edge", t0=30, t1=30, edge="top", framing="medium", camera=1, in_recording=True)], *e)
    assert r["args"] == {} and "record" in r["left"][0]["why"]


def test_lips_move_by_what_was_measured_and_add_up():
    p = fault("lip_sync", measured=.1, camera=1, late=.1, what="lips", outside=False)
    assert repair.propose([p], *ONE)["args"] == {"late_add": "1=0.100"}
    assert repair.propose([p], *ONE, state={"args": {"late_add": "1=0.030,2=-0.05"}})["args"] == {"late_add": "1=0.130,2=-0.050"}
    assert repair.propose([p], *ONE, state={"args": {"late_add": "1=0.450"}})["left"]
    p["data"]["outside"] = True
    r = repair.propose([p], *ONE)
    assert r["args"] == {} and "somewhere else" in r["left"][0]["why"]


def test_level_light_and_black_are_bounded():
    r = repair.propose([fault("pickup_level", measured=3.0, pickup=1, what="level", t0=1, t1=2)], *ONE, state={"args": {"pick_gain": "1=+2.0,2=-1.0"}})
    assert r["args"] == {"pick_gain": "1=+2.0,2=-4.0"}
    light = fault("camera_light", "WARN", what="two cameras", b1=.6, b2=.3)
    assert repair.propose([light], *ONE)["args"] == {"cam2_lift": 1.4}
    assert repair.propose([light], *ONE, state={"args": {"cam2_lift": 1.4}})["left"]
    dark = fault("black", measured=.45, limit=.35)
    assert repair.propose([dark], *ONE)["left"]
    r = repair.propose([dark], *ONE, state={"args": {"look_tweak": "Contrast=5"}, "look": {"Blacks": -70, "Shadows": -10}})
    assert r["args"] == {"look_tweak": "Blacks=-20,Contrast=5,Shadows=0"}


def test_a_dark_look_is_softened_step_by_step():
    dark, look = fault("black", measured=.45, limit=.30), {"Blacks": -30, "Shadows": -16, "Contrast": 54, "Exposure": -.9}
    refused, tried = [], []
    while True:
        r = repair.propose([dark], *ONE, state={"args": {}, "refused": refused, "look": look})
        if not r["keys"]: break
        tried.append(r["args"]["look_tweak"]); refused += r["keys"]
    assert tried == ["Blacks=0,Shadows=0", "Blacks=0,Contrast=40.5,Exposure=-0.68,Shadows=0", "Blacks=0,Contrast=27,Exposure=-0.45,Shadows=0", "Blacks=0,Contrast=13.5,Exposure=0,Shadows=0"]
    assert "as far as the Studio goes" in r["left"][0]["why"]
    # a softer step that was kept is where the next one starts, and what is only a little dark keeps its contrast
    r = repair.propose([dark], *ONE, state={"args": {"look_tweak": tried[0]}, "look": look}); assert r["args"]["look_tweak"] == tried[1]
    assert repair.propose([dict(dark, level="WARN")], *ONE, state={"args": {"look_tweak": tried[0]}, "look": look})["left"]
    # a look that is bright and flat has nothing more to give
    assert repair.propose([dark], *ONE, state={"args": {}, "look": {"Blacks": 0, "Contrast": -5, "Exposure": .3}})["left"]


def test_no_look_is_not_told_to_get_softer():
    [x] = repair.propose([fault("black", "WARN", measured=.31, limit=.35, recording=.30)], *ONE, state={"args": {}, "look": {}})["left"]
    assert "No look is on" in x["why"]


def test_a_repair_that_was_no_better_is_not_proposed_again():
    ask = lambda **st: repair.propose([fault("dead_air", t0=20, t1=24)], *ONE, spoken((1, 20), (24, 58)), state=st)
    keys = ask()["keys"]
    assert keys == ["dead_air:cut@20.0"]
    assert ask(refused=keys)["args"] == {} and ask(refused=["dead_air:cut@20.3"])["args"] == {} and ask(refused=["dead_air:cut@25.0"])["args"]


def test_two_repairs_beside_each_other_wait_for_one_another():
    e = edit([(25, 26, "pause")], [(0, 25, "wide", 1), (26, 28, "medium", 1), (28, 60, "wide", 1)])
    r = repair.propose([fault("short_shot", t0=25, t1=27, camera=1), fault("dead_air", t0=20, t1=24)], *e, spoken((1, 20), (24, 24.8), (26.2, 58)))
    assert [f["code"] for f in r["fixed"]] == ["dead_air"] and "first" in r["left"][0]["why"]
    assert "no_pause_cut" not in r["args"]


def test_both_shapes_name_one_fault_once():
    a = [dict(fault("dead_air", t0=20, t1=24), shape=s) for s in ("16x9", "9x16")]
    r = repair.propose(a, *ONE, spoken((1, 20), (24, 58)))
    assert len(r["fixed"]) == 1 and len(cuts(r)) == 1


def test_everything_that_is_left_says_why_in_plain_words():
    codes = ["caption_time", "caption_fit", "caption_words", "loudness", "clipping", "missing_frames", "pickup_color", "other", "new_code"]
    r = repair.propose([fault(c, t0=i * 5.0, t1=i * 5.0) for i, c in enumerate(codes)] + [fault("dead_air", "INFO", 1, 2)], *ONE)
    assert sorted(x["code"] for x in r["left"]) == sorted(codes) and r["args"] == {}
    source = (ENGINE / "repair.py").read_text(encoding="utf-8")
    assert all(x["why"].endswith(".") for x in r["left"]) and "\u2014" not in source


def test_the_command_line(tmp_path):
    root = tmp_path / "a folder" / "edit_v001"
    (root / "_build" / "Talk").mkdir(parents=True)
    plan, S = copy.deepcopy(ONE)
    put = lambda name, v: (root / name).write_text(json.dumps(v), encoding="utf-8")
    put("_build/Talk/words.json", {"version": 2, "words": spoken((1, 20), (24, 58))})
    put("_build/Talk/voice.json", {"spans": [[1, 20], [24, 58]], "by": "silero"})
    put("Talk_edit.json", dict(plan, words=str(root / "_build/Talk/words.json")))
    put("segs.json", S)
    put("one.json", {"problems": [fault("dead_air", t0=20, t1=24)]})
    put("two.json", {"problems": [fault("caption_fit", "WARN", 3, 5)]})
    put("state.json", {"version": 1, "args": {"cam2_lift": 1.2}})
    done = subprocess.run([sys.executable, str(ENGINE / "repair.py"), "--problems", str(root / "one.json"), str(root / "two.json"), "--plan", str(root / "Talk_edit.json"),
                           "--segs", str(root / "segs.json"), "--state", str(root / "state.json"), "--out", str(root / "out.json")], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    r = json.loads((root / "out.json").read_text(encoding="utf-8"))
    assert r["version"] == 1 and r["args"]["cam2_lift"] == 1.2 and r["args"]["cut"] and len(r["fixed"]) == len(r["left"]) == 1


def test_a_wider_shot_never_becomes_one_very_long_shot():
    e = edit([], [(0, 20, "wide", 1), (20, 26, "medium", 1), (26, 45, "wide", 1)])
    p = fault("head_edge", t0=22, t1=22, edge="top", framing="medium", camera=1, in_recording=False)
    r = repair.propose([p], *e)
    assert r["args"] == {} and "too long" in r["left"][0]["why"]


def test_two_head_faults_in_shots_of_another_size_are_two_faults():
    rows = [fault("head_edge", t0=t, t1=t, edge="top", framing=z, camera=1, in_recording=False) for t, z in ((20.0, "wide"), (20.2, "medium"))]
    assert not repair.same(*rows) and repair.same(rows[0], dict(rows[0], t0=20.2))


def test_a_dash_in_the_script_is_no_word():
    words = spoken((1, 20), (24, 58)) + [{"w": "--", "t0": 22, "t1": 22.1, "from": "script"}]
    assert cuts(repair.propose([fault("dead_air", t0=20, t1=24)], *ONE, words))


def test_a_sign_that_is_said_is_a_word():
    words = spoken((1, 20), (24, 58)) + [{"w": "&", "t0": 22, "t1": 22.1, "from": "aligned"}]
    assert not cuts(repair.propose([fault("dead_air", t0=20, t1=24)], *ONE, words))


def test_a_close_shot_between_wide_ones_gets_the_size_between():
    moves = {"hands": False, "eyes": False, "opposite": False, "soft_landmarks": .3, "soft_area": .01}
    e = edit([(20, 21, "pause"), (30, 31, "pause")], [(0, 20, "wide", 1), (21, 30, "close", 1, {"join_measure": moves}), (31, 60, "wide", 1, {"join_measure": moves})])
    p = fault("head_edge", t0=24, t1=24, edge="top", framing="close", camera=1, in_recording=False)
    r = repair.propose([p], *e)
    assert r["args"] == {"shot_fix": "25.50=medium"} and "a little wider" in r["fixed"][0]["how"]
    assert repair.propose([p], *e, state={"refused": r["keys"]})["args"] == {}
    e[0]["shots"][2]["size"] = "medium"; e[0]["shots"][0]["size"] = "wide"
    assert "jump" in repair.propose([p], *e)["left"][0]["why"]                     # it would look like the shot after it


def test_a_shot_that_goes_on_through_a_cut_is_widened_where_it_began():
    e = edit([(30, 31, "pause")], [(0, 20, "medium", 2), (20, 30, "close", 1), (31, 40, "close", 1, {"join": True}), (40, 60, "medium", 2)])
    r = repair.propose([fault("head_edge", t0=33, t1=33, edge="top", framing="close", camera=1, in_recording=False)], *e)
    assert r["args"] == {"shot_fix": "25.00=wide"}
