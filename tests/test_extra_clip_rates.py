"""A pickup or a second camera at the take's frame rate, or at another one: every program that reads the edit's account
starts it at the right moment, and the check says when its picture leaves its sound.
SPDX-License-Identifier: GPL-3.0-or-later"""
from fractions import Fraction
import json
import re
import sys
from xml.etree import ElementTree

import pytest

import test_true_timing as base

MAIN = Fraction(30000, 1001)
LAG, CAM_LATE, PICK_LATE = 1.5, 0.1, 0.2
CAM_AT, PICK_AT = 6.0 - LAG + CAM_LATE, 12.0 + PICK_LATE       # where each starts in its own file, seconds


def _plan(rate):
    """take 0-6 s, camera 2 for 6-10 s, a pickup in the place of 14-17 s, camera 2 again for 20-22 s"""
    face = {"size": "wide", "face": [160, 80, 60]}
    clip = {"fps": float(Fraction(rate)), "size": [320, 180], "picture": [0, 0, 320, 180]}
    return {"fps": float(MAIN), "size": [320, 180], "picture": [0, 0, 320, 180], "picture_late": 0.0, "start": 0.0, "end": 22.0,
            "cuts": [[14.0, 17.0]], "cut_why": ["pickup"],
            "shots": [dict(face, t0=0.0, t1=6.0, cam=1), dict(face, t0=6.0, t1=10.0, cam=2), dict(face, t0=10.0, t1=14.0, cam=1),
                      dict(face, t0=14.0, t1=17.0, pick=0), dict(face, t0=17.0, t1=20.0, cam=1), dict(face, t0=20.0, t1=22.0, cam=2)],
            "cam2": dict(clip, file="cam2.mp4", lag=LAG, picture_late=CAM_LATE),
            "pickups": [dict(clip, file="again.mp4", t0=14.0, t1=17.0, p0=12.0, p1=15.0, picture_late=PICK_LATE, face=[160, 80, 60])]}


def _account(folder, rate, src_fps=True):
    """what edit_take.py writes down for that plan (test_the_real_editor... below holds it to the real one)"""
    own, snap = Fraction(rate), lambda t: round(t * MAIN) / MAIN
    pieces = [("take", 0, 6, 0), ("cam2", 6, 10, CAM_AT), ("take", 10, 14, 10), ("pick", 12, 15, PICK_AT), ("take", 17, 20, 17), ("cam2", 20, 22, 20 - LAG + CAM_LATE)]
    parts, rec = [], 0
    for kind, a, b, at in pieces:
        r = MAIN if kind == "take" else own; n = round(b * MAIN) - round(a * MAIN)
        p = {"kind": kind, "src": kind + ".mp4", "graded": None, "in": round(at * r), "n": n, "rec": rec, "frames": round(40 * r), "size": "wide",
             "scale": 1.0, "cx": 960, "cy": 540, "W": 1920, "H": 1080}
        if src_fps: p["src_fps"] = float(r)
        parts.append(p); rec += n
    segs, e = [], Fraction(0)
    for kind, a, b, i, gap in [("take", 0, 14, None, None), ("pick", 12, 15, 0, [14, 17]), ("take", 17, 22, None, None)]:
        segs.append([kind, float(snap(a)), float(snap(b)), i, gap, float(e)]); e += snap(b) - snap(a)
    S = {"fps": float(MAIN), "frame": [1920, 1080], "parts": parts, "segs": segs, "voice": "voice.wav", "soft": []}
    (folder / "_build").mkdir(exist_ok=True)
    (folder / "_build/clip_16x9_segs.json").write_text(json.dumps(S))
    return S


def _drift(S, rate):
    from true_timing import picture_drift
    plan = _plan(rate)
    return picture_drift(S, plan["fps"], float(MAIN), plan["picture_late"], plan["cam2"], plan["pickups"])


def test_the_check_passes_an_extra_clip_at_the_take_s_rate(tmp_path):
    """also with a second camera that started later, and pictures that are late in their own files"""
    assert abs(_drift(_account(tmp_path, MAIN), MAIN)[0]) < .5 / MAIN + .001


def test_the_check_fails_an_extra_clip_at_another_rate(tmp_path):
    lead, at = _drift(_account(tmp_path, "25"), "25")
    assert .75 < lead < .82 and 9.9 < at < 10                 # 0.2 s in each second of the 4 s from camera 2


@pytest.mark.parametrize("kind", ["cam2", "pick"])
def test_the_check_sees_each_kind_of_clip(tmp_path, kind):
    S = _account(tmp_path, MAIN)
    next(p for p in S["parts"] if p["kind"] == kind)["in"] += 6          # six frames too far on: 200 ms
    assert abs(_drift(S, MAIN)[0] - .2) < .02


@pytest.mark.parametrize("rate", [MAIN, "25"])
def test_the_real_editor_writes_that_account(tmp_path, rate):
    files = {}
    for name, r, seconds in (("clip", MAIN, 24), ("cam2", rate, 24), ("again", rate, 18)):
        d = tmp_path / name; d.mkdir(); files[name] = base._take(d, str(r), seconds)
    plan = _plan(rate); plan["take"] = str(files["clip"]); plan["cam2"]["file"] = str(files["cam2"]); plan["pickups"][0]["file"] = str(files["again"])
    pj = tmp_path / "plan.json"; pj.write_text(json.dumps(plan))
    base._run([base.BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", base.ENGINE / "edit_take.py", "--", "--take", files["clip"],
               "--plan", pj, "--out", tmp_path / "edit", "--no-render"])
    S = json.loads((tmp_path / "edit/_build/clip_16x9_segs.json").read_text()); want = _account(tmp_path, rate)
    keys = ("kind", "in", "n", "rec")
    assert [[p[k] for k in keys] for p in S["parts"]] == [[p[k] for k in keys] for p in want["parts"]]
    assert all(abs(p["src_fps"] - q["src_fps"]) < 1e-9 for p, q in zip(S["parts"], want["parts"]))
    lead = abs(_drift(S, rate)[0])
    assert lead < (.05 if rate == "25" else .02)


def _starts(rate):
    return [0, 6 - LAG + CAM_LATE, 10, PICK_AT, 17, 20 - LAG + CAM_LATE]


def _close(frames, want, rate):
    """on the right moment, to half a frame of either file"""
    slack = .5 / float(MAIN) + .5 / float(Fraction(rate)) + 1e-6
    assert len(frames) == len(want)
    for f, w in zip(frames, want): assert abs(float(f / MAIN) - w) <= slack, (frames, want)


@pytest.mark.parametrize("rate", [MAIN, "25"])
def test_the_hand_off_starts_each_clip_at_its_moment(tmp_path, rate):
    S = _account(tmp_path, rate)
    base._run([sys.executable, "-B", base.ENGINE / "export_timeline.py", tmp_path])
    out = tmp_path / "handoff"; want = _starts(rate)
    clips = [c for c in ElementTree.parse(out / "clip_16x9.xml").iter("clipitem") if c.get("id").startswith("clip-")]
    _close([int(c.find("in").text) for c in clips], want, rate)
    assert [int(c.find("out").text) - int(c.find("in").text) for c in clips] == [p["n"] for p in S["parts"]]
    assert all(c.find("rate/timebase").text == "30" for c in clips)                  # one clock for the timeline
    file_rate = clips[1].find("file/rate")                                            # and each file with its own
    assert (file_rate.find("timebase").text, file_rate.find("ntsc").text) == (("25", "FALSE") if rate == "25" else ("30", "TRUE"))
    track = json.loads((out / "clip_16x9.otio").read_text(encoding="utf-8"))["tracks"]["children"][0]["children"]
    _close([c["source_range"]["start_time"]["value"] for c in track], want, rate)
    assert all(abs(c["media_reference"]["available_range"]["duration"]["value"] / MAIN - 40) < .05 for c in track)
    codes = re.findall(r"^\d{3}  AX +V +C +(\d\d):(\d\d):(\d\d):(\d\d)", (out / "clip_16x9.edl").read_text(encoding="utf-8"), re.M)
    _close([((int(h) * 60 + int(m)) * 60 + int(s)) * 30 + int(f) for h, m, s, f in codes], want, rate)


def _mlt(folder):
    base._run([sys.executable, "-B", base.ENGINE / "mlt_render.py", folder, "--project-only"])
    tree = ElementTree.parse(folder / "clip_16x9.mlt")
    return {e.get("producer"): int(e.get("in")) for e in tree.iter("entry") if e.get("producer").startswith(("piece", "tail"))}


@pytest.mark.parametrize("rate", [MAIN, "25"])
def test_mlt_starts_each_clip_and_dissolve_at_its_moment(tmp_path, rate):
    S = _account(tmp_path, rate)
    end = S["parts"][1]["in"] + S["parts"][1]["n"]                        # the second camera runs on under the next piece
    S["soft"] = [{"rec": S["parts"][2]["rec"], "in": end, "n": 5}]
    (tmp_path / "_build/clip_16x9_segs.json").write_text(json.dumps(S))
    got = _mlt(tmp_path)
    _close([got["piece%03d" % k] for k in range(6)], _starts(rate), rate)
    _close([got["tail002"]], [float(end / Fraction(rate))], rate)


def test_an_account_without_src_fps_is_read_as_before(tmp_path):
    S = _account(tmp_path, MAIN, src_fps=False)
    assert list(_mlt(tmp_path).values()) == [p["in"] for p in S["parts"]]
    base._run([sys.executable, "-B", base.ENGINE / "export_timeline.py", tmp_path])
    track = json.loads((tmp_path / "handoff/clip_16x9.otio").read_text(encoding="utf-8"))["tracks"]["children"][0]["children"]
    assert [c["source_range"]["start_time"]["value"] for c in track] == [p["in"] for p in S["parts"]]
    assert abs(_drift(S, MAIN)[0]) < .02
