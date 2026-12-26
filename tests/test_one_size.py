"""One picture size from start to end: no zooming in and out on a face.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json

import pytest

pytest.importorskip("PIL.Image")
from test_picture_plan import make, measures, plan

JUMPS = [(.01, .01, 0), (.09, .2, 0), (.09, .2, 0)]             # one cut that matches, two where the speaker moved


def test_without_it_the_picture_comes_closer_and_with_it_never(tmp_path):
    root = make(tmp_path); plan(root); measures(root, JUMPS)
    p, _ = plan(root)
    assert len({s["size"] for s in p["shots"]}) > 1 and "one_size" not in p
    p, _ = plan(root, "--one-size")
    assert p["one_size"] is True and {s["size"] for s in p["shots"]} == {"wide"} and len({tuple(s["face"]) for s in p["shots"]}) == 1
    assert [s.get("join_look") for s in p["shots"][1:]] == ["cut", "left", "left"]


def test_no_order_makes_another_size(tmp_path):
    root = make(tmp_path); plan(root, "--one-size"); measures(root, JUMPS)
    p, _ = plan(root, "--one-size", "--shot-fix", "5=close,30=split:medium,40=medium")
    assert {s["size"] for s in p["shots"]} == {"wide"} and len(p["shots"]) == 4


def faces(root, change):
    f = root / "my edit/_build/t/face.json"
    f.write_text(json.dumps([dict(r, **change(r["f"] / 30)) for r in json.loads(f.read_text())]))


def test_leaning_in_changes_nothing_and_another_place_is_followed_at_the_same_size(tmp_path):
    root = make(tmp_path); faces(root, lambda t: dict(w=150, h=200, x=405, y=120) if 13 < t < 24 else {})
    plan(root, "--one-size"); measures(root, JUMPS); p, _ = plan(root, "--one-size")
    assert len({tuple(s["face"]) for s in p["shots"]}) == 1
    root = make(tmp_path / "moved"); faces(root, lambda t: dict(x=700) if t > 26 else {})
    plan(root, "--one-size"); measures(root, JUMPS); p, _ = plan(root, "--one-size")
    seen = [s["face"] for s in p["shots"]]
    assert len({f[2] for f in seen}) == 1 and seen[-1][0] - seen[0][0] > 400


def test_a_plan_changed_by_hand_is_not_kept_when_this_is_asked_for_now(tmp_path):
    root = make(tmp_path); p, _ = plan(root); f = root / "my edit/t_edit.json"
    p["shots"][0]["size"] = "close"; f.write_text(json.dumps(p))
    p, out = plan(root, "--one-size")
    assert {s["size"] for s in p["shots"]} == {"wide"} and "by hand is not used" in out


def test_a_jump_is_reported_and_never_hidden_by_another_size(tmp_path):
    from test_checks_repair import repair
    e = type("E", (), dict(plan={"one_size": True}, refused=[], shot=lambda s, t: 0, planned=lambda s, i: {"t0": 5}, between=lambda s, i: (4, 5),
                           may_join=lambda s, i: False))()
    with pytest.raises(repair.Left, match="Put that part back"): repair.jump({"t0": 4.0, "data": {}}, e)


def test_the_window_asks_for_it_and_remembers_the_other_choice():
    from studio.jobs.adapters.base import make_options
    from studio.jobs.analysis_cache import AFTER_PLAN, PLAN_ONLY
    from studio.rooms.changes import SETTINGS
    assert "--one-size" in make_options({"one_size": True}, "/p") and "--one-size" not in make_options({"one_size": False}, "/p") + make_options({}, "/p")
    assert "one_size" in SETTINGS and "one_size" in PLAN_ONLY and "one_size" not in AFTER_PLAN


def test_a_review_offers_no_other_size(monkeypatch):
    from studio.jobs import review_fixes
    shots = [dict(t0=0, t1=9, size="wide", face=[1, 1, 1]), dict(t0=10, t1=19, size="wide", face=[1, 1, 1], join_look="left")]
    plan = dict(start=0, end=19, fps=30, cuts=[[9, 10]], cut_why=["pause"], shots=shots)
    edit = type("E", (), {})(); edit.plan = plan
    sizes = lambda: [c.title for c in review_fixes._framings(edit, 12)]
    assert "Medium shot" in sizes()
    plan["one_size"] = True
    assert sizes() == ["Dissolve"] and not review_fixes._framings(edit, 12, ["close"])


def test_a_line_read_again_shows_the_head_as_large_as_the_shot_beside_it():
    import pickup_match as pm
    near, aim, pick = [960, 450, 300], [960, 450, 240], [960, 450, 250]
    size = lambda **more: pm.frame(near, [0, 0, 1920, 1080], pick, [0, 0, 3840, 2160], **more)["frame"]["16x9"]["wide"][0] * pick[2]
    s, _, _ = pm.framing(aim, "wide", [0, 0, 1920, 1080], "16x9")
    assert size(aim=aim) == pytest.approx(s * near[2], abs=1) and size() < size(aim=aim)


def test_two_aims_are_never_blended_and_never_made_one_shot():
    from studio.jobs import review_plan as rp
    def moved():
        return dict(one_size=True, start=0, end=19, fps=30, cuts=[[9, 10]], cut_why=["pause"],
                    shots=[dict(t0=0, t1=9, size="wide", face=[900, 400, 200]), dict(t0=10, t1=19, size="wide", face=[1500, 400, 200], join_look="left")])
    with pytest.raises(rp.Impossible): rp.dissolve(moved(), 1, True)
    p = moved(); rp.restore(p, 9, 10); assert [s["face"][0] for s in p["shots"]] == [900, 1500] and p["shots"][1]["t0"] == 9 and p["shots"][1]["join_look"] == "left"
    p = moved(); rp.cut(p, 8, 10.5); assert not p["shots"][1].get("join") and p["shots"][1]["join_look"] == "left"
    p = moved(); p["shots"][1]["face"] = [900, 400, 200]; rp.restore(p, 9, 10); assert len(p["shots"]) == 1


def test_a_line_read_again_after_a_move_keeps_the_head_in_the_tall_video(tmp_path):
    import shutil
    from test_picture_plan import SR, noise, os, write
    root = make(tmp_path); faces(root, lambda t: dict(x=700) if t > 25 else {})
    again = root / "takes/p.mp4"; again.write_bytes(b"x"); os.utime(again, (1e9, 1e9)); w = root / "my edit/_build/t/pick_p"; (w / "frames").mkdir(parents=True)
    x = noise(14 * SR); x[SR:12 * SR] = noise(11 * SR, 3) * 90; write(w / "audio16k.wav", x); (w / "prep.txt").write_text("PREP 30.000000 1920 1080"); rows = []
    for f in range(1, 14 * 30, 15): shutil.copy(root / "my edit/_build/t/frames/0001.jpg", w / "frames" / ("%04d.jpg" % f)); rows.append(dict(f=f, x=420, y=140, w=120, h=160))
    (w / "face.json").write_text(json.dumps(rows)); (w / "voice.json").write_text(json.dumps({"spans": [(1, 12)], "by": "silero"}))
    (w / "words.json").write_text(json.dumps(dict(words=[dict(w="word", t0=1 + i * .5, t1=1.45 + i * .5) for i in range(22)])))
    p, _ = plan(root, "--one-size", "--pickup", "26-37=%s@1-6" % again); pk = p["pickups"][0]
    scale, at, _ = pk["match"]["frame"]["9x16"]["wide"]
    assert abs((pk["face"][0] - at) * scale) < 60 and {s["size"] for s in p["shots"]} == {"wide"}
