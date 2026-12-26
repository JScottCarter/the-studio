"""The edit keeps the take's own frame rate, and a muted stretch does not hide the pauses. All media here is made by
the tests. The Blender tests run where Blender is found (STUDIO_TEST_BLENDER, or beside this repository).
SPDX-License-Identifier: GPL-3.0-or-later"""
import ast
from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engines" / "takeeditor"
BLENDER = Path(os.environ.get("STUDIO_TEST_BLENDER") or ROOT.parent.parent / "Blender/blender-5.2.3/blender.exe")
RATES = ["24000/1001", "25", "30000/1001", "30"]
QUIET = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
sys.path.insert(0, str(ENGINE))


def _run(cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240, **QUIET, **kw)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    return r.stdout


# ---- the rate
@pytest.mark.parametrize("given, want", [
    (23.976024627685547, "24000/1001"), (23.976, "24000/1001"), (24, "24"), (25.0, "25"), (29.970029830932617, "30000/1001"),
    (29.97, "30000/1001"), ("30000/1001", "30000/1001"), (30.0, "30"), (59.94, "60000/1001"), (1000 / 33, "1000/33")])
def test_exact_rate(given, want):
    from true_timing import exact_rate
    assert exact_rate(given) == Fraction(want)


def test_no_rate_is_an_error():
    from true_timing import exact_rate
    with pytest.raises(ValueError):
        exact_rate(0)


def _account(rate, counted, cuts=(0, 40, 90, 150)):
    """What edit_take.py writes down for a take at `rate` whose frames are counted at `counted` a second."""
    rate, counted = Fraction(rate), Fraction(counted)
    snap = lambda t: Fraction(round(t * rate)) / rate
    segs, parts, e, rec = [], [], Fraction(0), 0
    for a, b in zip(cuts, cuts[1:]):
        a, b = snap(a + 1.37), snap(b)
        f0, f1 = round(a * counted), round(b * counted)
        segs.append(["take", float(a), float(b), None, None, float(e)]); e += b - a
        parts.append({"kind": "take", "in": f0, "n": f1 - f0, "rec": rec, "graded": None}); rec += f1 - f0
    return {"fps": float(counted), "parts": parts, "segs": segs}


def _strip_frames(name, **known):
    """Run edit_take.py's own lines that choose a pickup's or a second camera's first and last frame."""
    from render_common import frame_after
    from true_timing import exact_rate, plain
    tree = ast.parse((ENGINE / "edit_take.py").read_text(encoding="utf-8"))
    loop = next(n for n in tree.body if isinstance(n, ast.For) and ast.unparse(n.target) == "(k0, k1, sh, pi)")
    branch = next(n for n in loop.body if isinstance(n, ast.If) and ast.unparse(n.test) == name)
    lines = [n for n in branch.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) in ("own", "g0", "g1")]
    space = dict(known, exact_rate=exact_rate, plain=plain, frame_after=frame_after)
    exec(compile(ast.Module(lines, []), "edit_take.py", "exec"), space)
    return space["g0"], space.get("g1")


@pytest.mark.parametrize("rate", RATES)
def test_a_pickup_and_a_second_camera_have_a_first_and_a_last_frame(rate):
    own = Fraction(rate); f0, f1 = 100, 148
    want = round(20 * own)
    assert _strip_frames("pi is not None", pk={"fps": float(own)}, k0=20.0) == (want, None)
    assert _strip_frames("two", C2={"fps": float(own)}, lag_=0.0, k0=20.0, f0=f0, f1=f1, RATE=own) == (want, want + 48)
    main = Fraction(30000, 1001); after = want + (round(48 * own / main) if abs(own - main) > .1 else 48)      # a dissolve goes on from the clip's own next frame
    assert _strip_frames("two", C2={"fps": float(own)}, lag_=0.0, k0=20.0, f0=f0, f1=f1, RATE=main) == (want, after)


@pytest.mark.parametrize("rate", RATES)
def test_the_check_sees_drift_and_passes_the_true_rate(rate):
    from true_timing import picture_drift
    good = picture_drift(_account(rate, rate), float(Fraction(rate)), float(Fraction(rate)))
    assert abs(good[0]) < .001
    whole = round(Fraction(rate))
    drift = picture_drift(_account(rate, whole), float(Fraction(rate)), whole)
    if "/" in rate:
        assert drift[0] > .12 and drift[1] > 100       # what the old code made: 150 s in, the picture is far ahead
    else:
        assert abs(drift[0]) < .001


# ---- the take cut by the real edit_take.py
def _take(folder, rate, seconds):
    ff = shutil.which("ffmpeg")
    if not ff or not BLENDER.is_file():
        pytest.skip("ffmpeg and Blender required")
    path = folder / "clip.mp4"
    _run([ff, "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={rate}:d={seconds}", "-f", "lavfi", "-i",
          f"sine=440:d={seconds}:r=48000", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", path])
    return path


def _edit(folder, take, rate, end, cuts, *more):
    edges = [0.5] + [v for c in cuts for v in c] + [end]
    shots = [{"t0": a, "t1": b, "size": s, "face": [160, 80, 60], "cam": 1}
             for (a, b), s in zip(zip(edges[::2], edges[1::2]), ["wide", "medium"] * 5)]
    plan = {"take": str(take), "fps": float(Fraction(rate)), "size": [320, 180], "picture": [0, 0, 320, 180], "picture_late": 0.0,
            "start": .5, "end": end, "cuts": cuts, "cut_why": ["pause"] * len(cuts), "shots": shots}
    pj = folder / "clip_edit.json"; pj.write_text(json.dumps(plan))
    out = _run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", ENGINE / "edit_take.py", "--", "--take", take, "--plan", pj, "--out", folder / "edit", *more])
    return out, json.loads((folder / "edit/_build/clip_16x9_segs.json").read_text())


@pytest.mark.parametrize("rate", RATES)
def test_cuts_stay_in_step_for_the_whole_take(tmp_path, rate):
    """Every shot shows the frames that belong to the sound under it, to half a frame, three minutes in."""
    true = Fraction(rate)
    out, S = _edit(tmp_path, _take(tmp_path, rate, 200), rate, 195.0, [[31.24, 36.9], [70.02, 75.61], [140.33, 142.77]], "--no-render")
    assert Fraction(S["fps"]).limit_denominator(1001) == true, out
    assert len(S["parts"]) == 4
    for p, sg in zip(S["parts"], S["segs"]):
        assert abs(p["in"] / true - Fraction(sg[1])) < Fraction(1, 1000)          # starts on the frame of its sound
        assert abs(p["rec"] / true - Fraction(sg[5])) < Fraction(1, 1000)         # and lands where the sound was put
    assert abs(sum(p["n"] for p in S["parts"]) / true - Fraction(S["total"])) < Fraction(1, 1000)


@pytest.mark.parametrize("rate", RATES)
def test_the_finished_video_plays_at_the_take_s_rate(tmp_path, rate):
    probe = shutil.which("ffprobe")
    take = _take(tmp_path, rate, 5)
    _edit(tmp_path, take, rate, 4.5, [[2.0, 3.0]])
    d = json.loads(_run([probe, "-v", "error", "-show_entries", "stream=codec_type,r_frame_rate,avg_frame_rate,duration", "-of", "json",
                         tmp_path / "edit/clip_16x9.mp4"]))["streams"]
    v, a = (next(s for s in d if s["codec_type"] == k) for k in ("video", "audio"))
    assert Fraction(v["r_frame_rate"]) == Fraction(v["avg_frame_rate"]) == Fraction(rate)
    assert abs(float(v["duration"]) - float(a["duration"])) < .05


def test_the_edit_cleans_the_voice_with_the_named_settings(tmp_path, monkeypatch):
    """STUDIO_VOICE_PROFILE wins over the file beside the take (engines/PATCHES.md, patch 8)."""
    named = tmp_path / "named.json"
    named.write_text(json.dumps({"profile": dict(version=1, highpass=80, noise=0, eq=[0]*23, deess=0, ratio=1.5, drive=0, air=0, tone=0)}))
    tone = _take(tmp_path, "25", 6)
    take = tmp_path / "words" / "clip.mp4"; take.parent.mkdir()
    # a buzz that comes and goes like syllables: a steady tone is not a voice, and the clean-up would find none
    _run([shutil.which("ffmpeg"), "-v", "error", "-i", tone, "-f", "lavfi", "-i",
          r"aevalsrc=0.2*(mod(t*130\,1)-0.5)*gt(sin(2*PI*2.5*t)\,-0.3)+0.001*random(0):d=6:s=48000", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", take])
    (take.parent / "voice_profile.json").write_text("not json")
    monkeypatch.setenv("STUDIO_VOICE_PROFILE", str(named))
    if subprocess.run(["python", "-c", "import scipy"], capture_output=True, **QUIET).returncode:
        pytest.skip("the engines' python with scipy must be first on PATH")
    out, _ = _edit(tmp_path, take, "25", 5.5, [], "--clean", "--no-render")
    assert "voice_clean: sound check profile" in out
    def loudest(name):
        with wave.open(str(tmp_path / "edit/_build" / name)) as f:
            return np.abs(np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(int)).max()
    assert loudest("clip_16x9_voice_clean.wav") > 3000
    out, _ = _edit(tmp_path, tone, "25", 5.5, [], "--clean", "--no-render")      # no voice to be found: the sound stays as it was
    assert "nothing was left of the voice" in out and "sound check profile" not in out


# ---- Studio's own code counts the same way
@pytest.mark.parametrize("rate", RATES)
def test_the_graded_picture_uses_the_same_frames(tmp_path, monkeypatch, rate):
    from studio.jobs import grade_timing as gt
    ff = shutil.which("ffmpeg")
    if not ff or not shutil.which("ffprobe"):
        pytest.skip("local FFmpeg and ffprobe required")
    monkeypatch.setenv("TAKEEDITOR_FFMPEG", ff)
    take = tmp_path / "t.mp4"
    _run([ff, "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=96x64:r={rate}", "-frames:v", "60", "-c:v", "libx264", take])
    path, _, timeline = gt.prepare(take, tmp_path / "cache", round(float(Fraction(rate)), 6), False, None, [], {})
    assert Path(path) == take.resolve()                   # already on its own clock: nothing to resample
    assert Fraction(timeline[0]) == Fraction(rate) and timeline[1] == 60
    json.dumps(list(timeline))                             # the grade's stamp is a JSON file
    gt.verify(path, timeline)


@pytest.mark.parametrize("rate", RATES)
def test_a_look_keeps_the_take_s_clock(tmp_path, monkeypatch, rate):
    """Blender's own figure for 24000/1001 is a hair off: the graded file came out at 24 and Studio refused it."""
    from studio.jobs import grade_timing as gt
    take = _take(tmp_path, rate, 2)
    monkeypatch.setenv("TAKEEDITOR_FFMPEG", shutil.which("ffmpeg"))
    _, _, timeline = gt.prepare(take, tmp_path / "cache", rate, False, None, [], {})
    _run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", ENGINE / "grade_take.py", "--", "--take", take,
          "--look", ENGINE / "looks/office.json", "--out", tmp_path / "graded"])
    gt.verify(next((tmp_path / "graded").rglob("*.mp4")), timeline)


@pytest.mark.parametrize("rate, base, ntsc", [("30000/1001", 30, "TRUE"), ("24000/1001", 24, "TRUE"), ("25", 25, "FALSE")])
def test_the_hand_off_names_the_true_rate(tmp_path, rate, base, ntsc):
    build = tmp_path / "_build"; build.mkdir()
    part = {"kind": "take", "src": "a.mp4", "graded": None, "in": 0, "n": 90, "rec": 0, "frames": 200, "size": "wide", "scale": 1.0,
            "cx": 960, "cy": 540, "W": 1920, "H": 1080}
    (build / "clip_16x9_segs.json").write_text(json.dumps({"fps": float(Fraction(rate)), "frame": [1920, 1080], "parts": [part]}))
    _run([sys.executable, "-B", ENGINE / "export_timeline.py", tmp_path])
    xml = (tmp_path / "handoff/clip_16x9.xml").read_text(encoding="utf-8")
    assert f"<timebase>{base}</timebase><ntsc>{ntsc}</ntsc>" in xml
    otio = json.loads((tmp_path / "handoff/clip_16x9.otio").read_text(encoding="utf-8"))
    assert abs(otio["global_start_time"]["rate"] - float(Fraction(rate))) < 1e-6


# ---- pauses
SR = 16000


def _speech(plan, room=10 ** (-62 / 20)):
    """[(kind, seconds)]: "voice" bursts, "room" noise, "mute" (exact zeros)"""
    rng, out = np.random.default_rng(4), []
    for kind, s in plan:
        n = int(s * SR); noise = rng.normal(0, 1, n)
        if kind == "mute": out.append(np.zeros(n))
        elif kind == "room": out.append(noise * room)
        else: out.append(noise * .08 * (.6 + .4 * np.sin(np.arange(n) / SR * 25)) + noise * room)
    return np.concatenate(out)


def _pauses(tmp_path, x):
    """plan_edit.py's own voice_pauses(), taken from the file: the script itself runs on import."""
    tree = ast.parse((ENGINE / "plan_edit.py").read_text(encoding="utf-8"))
    names = {"np": np, "_wave": wave}
    try:
        from true_timing import sound_range
        names["sound_range"] = sound_range
    except ImportError:
        pass
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "voice_pauses")
    exec(compile(ast.Module([fn], []), "plan_edit.py", "exec"), names)
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return names["voice_pauses"](str(wav))


TALK = [("voice", 6), ("room", 1.5), ("voice", 7), ("room", 3), ("voice", 5), ("room", .8), ("voice", 6)]


def _near(got, want):
    assert len(got) == len(want), got
    for g, w in zip(got, want):
        assert abs(g[0] - w[0]) < .1 and abs(g[1] - w[1]) < .1, (g, w)


def test_pauses_without_total_silence(tmp_path):
    pauses, length = _pauses(tmp_path, _speech(TALK))
    _near(pauses, [(6, 7.5), (14.5, 17.5), (22.5, 23.3)]); assert abs(length - 29.3) < .01


def test_total_silence_is_a_pause_and_hides_no_other(tmp_path):
    pauses, _ = _pauses(tmp_path, _speech([("mute", 4)] + TALK + [("mute", 5), ("voice", 4), ("mute", 6)]))
    _near(pauses, [(0, 4), (10, 11.5), (18.5, 21.5), (26.5, 27.3), (33.3, 38.3), (42.3, 48.3)])


def test_muted_between_every_word(tmp_path):
    pauses, _ = _pauses(tmp_path, _speech([("voice", 5), ("mute", 2), ("voice", 5), ("mute", 1), ("voice", 5)]))
    _near(pauses, [(5, 7), (12, 13)])


def test_a_clip_with_no_sound_at_all_is_one_pause(tmp_path):
    pauses, length = _pauses(tmp_path, np.zeros(SR * 5))
    assert pauses == [(0.0, 5.0)] and length == 5.0


def test_the_check_measures_the_room_not_the_mute():
    """qa_edit.py passed a video with 14 s of mute as "longest pause 0.0 s"."""
    from true_timing import sound_range
    x = _speech([("mute", 3)] + TALK + [("mute", 3)]); n = SR // 100
    db = 20 * np.log10(np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(axis=1)) + 1e-7)
    floor, top = sound_range(db)
    assert -65 < floor < -59 and top > -25
    assert "sound_range(db)" in (ENGINE / "qa_edit.py").read_text(encoding="utf-8")
