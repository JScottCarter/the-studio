"""edit_take.py's own account of an edit (docs/EDIT_DESCRIPTION.md, version 2): written last, whole without a video too, and
the same words in both shapes. All media here is made by the tests; the real edit_take.py makes the edits, in Blender.
SPDX-License-Identifier: GPL-3.0-or-later"""
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys

import pytest

import test_true_timing as base
from studio.jobs import timeline
sys.path.insert(0, str(base.ENGINE))
import qa_predict

MAIN = Fraction(30000, 1001)
SRT = """1
00:00:00,200 --> 00:00:03,000
The first words of the talk,

2
00:00:03,100 --> 00:00:07,500
said once and clearly, and then a good deal more of them

3
00:00:07,600 --> 00:00:09,000
that one piece holds.
"""


def material(folder, rate="25", seconds=14):
    """a take, a second camera that started 1 s later, a line read again, and a plan that uses all three"""
    files = {}
    for name, r in (("clip", str(MAIN)), ("cam2", rate), ("again", rate)):
        d = folder / name; d.mkdir(parents=True); files[name] = base._take(d, r, seconds)
    snap = lambda t: float(Fraction(round(t * MAIN)) / MAIN)
    face = {"size": "wide", "face": [160, 80, 60]}
    clip = {"fps": float(Fraction(rate)), "size": [320, 180], "picture": [0, 0, 320, 180]}
    srt = folder / "clip.srt"; srt.write_text(SRT, encoding="utf-8")
    plan = {"take": str(files["clip"]), "fps": float(MAIN), "size": [320, 180], "picture": [0, 0, 320, 180], "picture_late": 0.0, "start": 0.5, "end": 12.0,
            "srt": str(srt), "srt_start": 0.5, "cuts": [[3.6, 4.4], [7.0, 9.0]], "cut_why": ["pause", "pickup"],
            "shots": [dict(face, t0=0.5, t1=3.6, cam=1), dict(face, t0=snap(4.4), t1=5.5, cam=1, join=1), dict(face, t0=5.5, t1=7.0, cam=2, size="medium"),
                      dict(face, t0=7.0, t1=9.0, pick=0, size="medium"), dict(face, t0=9.0, t1=12.0, cam=1)],
            "cam2": dict(clip, file=str(files["cam2"]), lag=1.0, match=[1.05, 1.0, 0.9]),
            "pickups": [dict(clip, file=str(files["again"]), t0=7.0, t1=9.0, p0=2.0, p1=4.5, face=[160, 80, 60], map=[])]}
    pj = folder / "clip_edit.json"; pj.write_text(json.dumps(plan))
    return pj


def edit(pj, *more, shape="16x9", out="edit"):
    plan = json.loads(pj.read_text())
    said = base._run([base.BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", base.ENGINE / "edit_take.py", "--", "--take", plan["take"], "--plan", pj,
                      "--shape", shape, "--out", pj.parent / out, *more])
    return said, pj.parent / out / "_build" / f"clip_{shape}_segs.json"


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    folder = tmp_path_factory.mktemp("account"); pj = material(folder)
    said, wide = edit(pj, "--no-render", "--vignette=-20,50")
    return pj, said, wide, edit(pj, "--no-render", "--burn", shape="9x16")[1]


def test_it_is_whole_without_a_video(made):
    pj, said, wide, _ = made
    t = timeline.load(wide); S = t.data
    assert not (wide.parents[1] / "clip_16x9.mp4").exists() and S["rendered"] is False
    assert t.version == 2 and t.shape == "16x9" and t.rate == MAIN and S["vignette"] == [-20, 50] and S["fade_out"] == 15
    assert S["plan"] == {"file": pj.name, "sha256": hashlib.sha256(pj.read_bytes()).hexdigest()}
    assert [Path(i["path"]).parent.name for i in S["inputs"]] == ["clip", "cam2", "again"]
    assert all(os.stat(i["path"]).st_size == i["size"] and os.stat(i["path"]).st_mtime_ns == i["mtime_ns"] for i in S["inputs"])
    assert [p["id"] for p in t.parts] == ["p%03d" % k for k in range(len(t.parts))]
    assert not list(wide.parent.glob("*.part"))


def test_the_sound_is_as_long_as_the_picture_to_a_sample(made):
    import wave
    t = timeline.load(made[2]); pieces = t.data["sound"]["pieces"]
    assert sum(p["n"] for p in pieces) == t.samples
    with wave.open(t.voice) as w: assert w.getnframes() == t.samples
    assert [p["kind"] for p in pieces] == ["take", "take", "pick", "take"]
    for p, s in zip(pieces, t.pieces): assert abs(p["at"] / 48000 - s.at) < 2e-5


def test_each_piece_names_its_dissolve_and_its_colour(made):
    """The piece before runs on under a dissolve, and an ungraded second camera wears the main one's colour."""
    parts = timeline.load(made[2]).parts
    soft = [p for p in parts if p["soft"]]
    assert len(soft) == 1 and soft[0]["id"] == "p001"
    before = parts[0]; s = soft[0]["soft"]
    assert s["n"] == 5 and s["in"] == before["in"] + before["n"] and all(s[k] == before[k] for k in ("src", "graded", "src_fps", "scale", "cx", "cy", "W", "H"))
    assert next(p for p in parts if p["kind"] == "cam2")["color"]["gain"] == [1.05, 1.0, 0.9]


def test_both_shapes_carry_the_same_words(made):
    wide, tall = timeline.load(made[2]), timeline.load(made[3])
    words = lambda t: [" ".join(c["lines"]).split() for c in t.cues]
    assert words(wide) == words(tall) and len(wide.cues) == 3
    assert [c["take"] for c in wide.cues] == [c["take"] for c in tall.cues] == pytest.approx([.7, 3.6, 8.1])
    assert (wide.data["captions"]["burned"], tall.data["captions"]["burned"]) == (False, True)
    assert max(len(line) for c in tall.cues for line in c["lines"]) <= 40


def test_it_names_the_voice_after_the_mastering_orders(tmp_path, monkeypatch):
    """The account was written before voice_polish.py ran, so it named the voice from before it."""
    pj = material(tmp_path)
    if sys.platform == "win32": fake = tmp_path / "python.cmd"; fake.write_text("@copy /b %2 %3 >nul\r\n")
    else: fake = tmp_path / "python"; fake.write_text('#!/bin/sh\ncp "$2" "$3"\n'); fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("STUDIO_SOUND_PYTHON", str(fake)); monkeypatch.delenv("TELEPROMPTER_TTS", raising=False)
    fixes = tmp_path / "fixes.json"; fixes.write_text(json.dumps({"polish": {"de_ess": 3}}))
    t = timeline.load(edit(pj, "--no-render", "--fixes", fixes)[1])
    assert t.voice.endswith("_voice_polished.wav") and t.data["voice"] == t.voice and t.data["sound"]["voice_kind"] == "polished"


def test_rendered_is_said_only_of_a_finished_video(tmp_path):
    pj = material(tmp_path)
    _, path = edit(pj)
    assert timeline.load(path).data["rendered"] is True and timeline.of_video(tmp_path / "edit/clip_16x9.mp4").cues
    _, path = edit(pj, "--no-render")
    assert timeline.load(path).data["rendered"] is False


def test_the_plans_own_figures_for_a_shot_are_used(tmp_path):
    """A dissolve's length, a second camera's own lag for one shot, and where the pickup's head was measured to belong."""
    pj = material(tmp_path); plan = json.loads(pj.read_text())
    plan["shots"][1]["soft"] = 3; plan["shots"][2]["lag"] = 1.2
    plan["pickups"][0]["match"] = {"frame": {"16x9": {"medium": [8.5, 150.0, 85.0]}}, "eq": [[350, 2.0]], "gain_db": -1.5}
    pj.write_text(json.dumps(plan)); S = timeline.load(edit(pj, "--no-render", "--pick-gain", "1=0.5")[1]).data
    kinds = {p["kind"]: p for p in S["parts"]}
    assert S["parts"][1]["soft"]["n"] == 3 and S["soft"][0]["n"] == 3
    assert kinds["cam2"]["in"] == round((S["segs"][1][1] + S["parts"][1]["n"] / float(MAIN) - 1.2) * 25)
    assert [kinds["pick"][k] for k in ("scale", "cx", "cy")] == [8.5, 150.0, 85.0]
    pick = next(p for p in S["sound"]["pieces"] if p["kind"] == "pick")
    assert (pick["gain_db"], pick["eq"]) == (-1.0, [[350, 2.0]])


@pytest.fixture(scope="module")
def full_size(tmp_path_factory):
    """ten seconds of a recording that leaves room to go closer, and stands for both cameras"""
    ff = shutil.which("ffmpeg")
    if not ff or not base.BLENDER.is_file(): pytest.skip("ffmpeg and Blender required")
    path = tmp_path_factory.mktemp("full") / "clip.mp4"
    base._run([ff, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=10", "-f", "lavfi", "-i", "sine=440:d=10:r=48000",
               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", path])
    return path


@pytest.mark.parametrize("change, one", [({}, True), ({"cam": 2}, True), ({"size": "wide"}, False), ({"face": [1250, 520, 460]}, False), ({"join_look": "left"}, False)])
def test_a_shot_that_only_seems_to_change_keeps_its_framing(tmp_path, full_size, change, one):
    """One camera runs on with nothing cut out, and the next shot is framed a few points beside the first: that is a jump"""
    first = dict(cam=change.get("cam", 1), size="close", face=[1060, 520, 460])
    clip = {"fps": 30.0, "size": [1920, 1080], "picture": [0, 0, 1920, 1080]}
    plan = dict(clip, take=str(full_size), picture_late=0.0, start=1.5, end=9.5, cuts=[], cut_why=[], cam2=dict(clip, file=str(full_size), lag=0.5),
                shots=[dict(first, t0=1.5, t1=5.5), dict(first, face=[1080, 530, 464], **{"t0": 5.5, "t1": 9.5}) | change])
    pj = tmp_path / "clip_edit.json"; pj.write_text(json.dumps(plan))
    _, account = edit(pj, "--no-render"); S = json.loads(account.read_text()); a, b = S["parts"]
    framed = lambda q: (q["scale"], q["cx"], q["cy"])
    assert (framed(a) == framed(b)) is one
    assert bool(qa_predict.jumps(qa_predict.shots_of(S, plan))) is (not one and "size" not in change)


def framed(account): return [(q["scale"], q["cx"], q["cy"]) for q in json.loads(account.read_text())["parts"]]


def shots_edit(tmp_path, take, shots, cuts=(), cam2=None, shape="16x9"):
    clip = {"fps": 30.0, "size": [1920, 1080], "picture": [0, 0, 1920, 1080]}
    plan = dict(clip, take=str(take), picture_late=0.0, start=shots[0]["t0"], end=shots[-1]["t1"], cuts=[list(c) for c in cuts], cut_why=["pause"] * len(cuts),
                shots=shots, cam2=dict(clip, file=str(take), lag=0.5) | (cam2 or {}))
    pj = tmp_path / "clip_edit.json"; pj.write_text(json.dumps(plan))
    return plan, edit(pj, "--no-render", shape=shape)[1]


@pytest.mark.parametrize("how", [{"join": True}, {"join_look": "cut"}])
def test_a_shot_carried_through_a_cut_goes_with_the_framing_that_was_kept(tmp_path, full_size, how):
    near = dict(cam=1, size="close", face=[1130, 530, 464])
    plan, account = shots_edit(tmp_path, full_size, [dict(near, face=[1060, 520, 460], size="medium", t0=1.0, t1=3.5), dict(near, t0=3.5, t1=5.5),
                                                     dict(near, t0=6.0, t1=7.5, **how), dict(near, t0=8.0, t1=9.5, **how)], [(5.5, 6.0), (7.5, 8.0)])
    assert len(set(framed(account))) == 1 and not qa_predict.jumps(qa_predict.shots_of(json.loads(account.read_text()), plan))


def test_the_head_is_not_brought_to_the_top_edge(tmp_path, full_size):
    first = dict(cam=1, size="medium", face=[960, 500, 540])
    _, account = shots_edit(tmp_path, full_size, [dict(first, t0=1.0, t1=4.0), dict(first, face=[960, 440, 540], t0=4.0, t1=8.0)], shape="9x16")
    a, b = framed(account)
    assert a != b


def test_a_second_camera_at_another_rate_runs_on_too(tmp_path, full_size):
    fast = tmp_path / "fast.mp4"
    base._run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-i", full_size, "-r", "60", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "copy", fast])
    near = dict(cam=2, size="close", face=[1060, 520, 460])
    plan, account = shots_edit(tmp_path, full_size, [dict(near, t0=1.0, t1=5.0), dict(near, face=[1080, 530, 464], t0=5.0, t1=9.0)], cam2=dict(file=str(fast), fps=60.0))
    a, b = framed(account)
    assert a == b and qa_predict.shots_of(json.loads(account.read_text()), plan)[1]["carried"]
