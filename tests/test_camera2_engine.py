"""The second camera in the editor: a silent file that is already on the take's clock, its own delay, and its contrast.
SPDX-License-Identifier: GPL-3.0-or-later"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import numpy as np
from PIL import Image
import pytest

import test_true_timing as base
from test_picture_plan import make, plan
import cam2_delay
import cam2_match

FF = shutil.which("ffmpeg")
WORDS = {"words": 5, "depth": 1.0}                    # what lip_sync.py says of lips it could not read
CLEAR = {"words": 30, "depth": 6.0}
needs_blender = pytest.mark.skipif(not (base.BLENDER.exists() and FF), reason="Blender and ffmpeg required")


def beside(folder, **more):
    """a second camera's file in the Studio's own form"""
    d = folder / "cam2"; d.mkdir(parents=True, exist_ok=True); f = d / "t.mp4"; f.write_bytes(b"not a real video"); os.utime(f, (1e9, 1e9))
    if more is not None: (d / "t.json").write_text(json.dumps(dict({"schema": 2, "sound": False, "lag": 0.0, "covers": [0, 62], "gaps": [], "spans": [], "delay": None}, **more)))
    return f


# ---- the clock
def test_only_the_studios_own_silent_file_is_on_the_clock(tmp_path):
    f = beside(tmp_path); wav = tmp_path / "audio16k.wav"
    assert cam2_delay.on_the_clock(str(f), str(wav))["lag"] == 0.0
    wav.write_bytes(b"x")
    f.with_suffix(".json").write_text('{"camera": "x", "spans": [[1, 2]]}')
    assert cam2_delay.on_the_clock(str(f), str(wav)) is None                                  # the old Teleprompter's: compare the sound
    wav.unlink(); assert cam2_delay.on_the_clock(str(f), str(wav))["lag"] is None              # silent, and nobody says when it started
    f.with_suffix(".json").write_text("{"); assert cam2_delay.on_the_clock(str(f), str(wav))["lag"] is None


def test_a_shot_stays_where_the_camera_filmed():
    d = {"covers": [2.0, 50.0], "gaps": [[20.0, 21.0], [30.0, 31.5]]}
    assert cam2_delay.filmed(d, 22, 29) == (21.0, 30.0) and cam2_delay.filmed(d, 1, 9) == (2.0, 20.0)
    assert cam2_delay.filmed(d, 40, 60, late=.2) == (31.5, 49.8) and cam2_delay.filmed(d, 1, 9, late=-.1) == (2.1, 20.0)
    assert cam2_delay.filmed({}, 5, 9) == (5, 9)


# ---- its own delay
def test_lips_first_then_the_head_then_a_flash():
    got = cam2_delay.choose(.05, .20, CLEAR, (.16, 1.0, 5), None)
    assert (got["late"], got["how"], got["measured"], got["why"]) == (.20, "lips", True, None) and "better supported" not in got["note"]
    got = cam2_delay.choose(.05, None, WORDS, (.16, 1.0, 9), {"after_main": .5, "how": "flash"})
    assert (got["late"], got["how"]) == (.21, "head")
    got = cam2_delay.choose(.05, None, WORDS, None, {"after_main": .12, "how": "flash"})
    assert (got["late"], got["how"], got["measured"]) == (.17, "flash", True)
    got = cam2_delay.choose(.05, None, WORDS, None, {"after_main": .12, "how": "remembered"})
    assert got["how"] == "remembered" and "not in this take" in got["note"]


def test_when_lips_and_head_disagree_it_is_said_and_the_better_one_is_taken():
    weak = {"words": 12, "depth": 2.5}
    got = cam2_delay.choose(.0, .30, weak, (.10, 1.0, 9), None)
    assert got["late"] == .10 and got["how"] == "head" and "better supported" in got["note"]
    assert cam2_delay.choose(.0, .30, CLEAR, (.10, .3, 3), None)["late"] == .30
    assert cam2_delay.choose(.0, .30, weak, (.10, 1.0, 9), {"after_main": .29, "how": "flash"})["late"] == .30          # a flash settles it


def test_a_flash_in_this_take_outweighs_weak_lips_and_it_is_said():
    weak, flash = {"words": 12, "depth": 2.5}, {"after_main": .05, "how": "flash"}
    got = cam2_delay.choose(.0, .30, weak, None, flash)
    assert (got["late"], got["how"]) == (.05, "flash") and "better supported" in got["note"]
    got = cam2_delay.choose(.0, .30, CLEAR, None, flash)
    assert (got["late"], got["how"]) == (.30, "lips") and "better supported" in got["note"]


def test_what_could_not_be_measured_is_never_a_zero_that_passes():
    for beside_ in (None, {"after_main": None}, {"after_main": 5.0, "how": "flash"}, {"after_main": True}, "x"):
        got = cam2_delay.choose(.05, None, WORDS, None, beside_)
        assert got["late"] == 0.0 and not got["measured"] and got["how"] is None and "could not be measured" in got["why"]
    got = cam2_delay.choose(None, None, WORDS, (.13, 1.0, 9), None)                            # the two agree, but with what?
    assert got["late"] == .13 and not got["measured"] and got["why"]


def test_the_heads_answer_must_agree_with_itself():
    assert cam2_delay.head({"b_after_a": None, "windows": 0}) is None and cam2_delay.head({"b_after_a": .1, "spread": .3, "windows": 9}) is None
    good, poor = cam2_delay.head({"b_after_a": .1, "spread": .01, "windows": 9}), cam2_delay.head({"b_after_a": .1, "spread": .14, "windows": 3})
    assert good[0] == .1 and good[1] > poor[1]


# ---- contrast
MAIN = {"skin": (.70, .52, .43), "skin_low": (.50, .36, .29), "skin_high": (.82, .63, .53), "hair": (.20, .15, .12), "shirt": (.25, .33, .52)}


def seen(c=1.0, gain=(1, 1, 1), n=20, noise=.004, without=(), wobble=0.0):
    r = np.random.default_rng(3)
    return [{k: np.clip((np.array(v) * gain) ** (c * (1 + (wobble if i % 2 else -wobble))) + r.normal(0, noise, 3), .001, 1) for k, v in MAIN.items() if k not in without} for i in range(n)]


def matched(two): return np.array(MAIN["skin"]) / np.median([t["skin"] for t in two], 0)


def test_a_flat_or_a_hard_second_camera_is_brought_to_the_main_one():
    for c in (.88, 1.14):
        two = seen(c, (1.1, .95, .9)); got = cam2_match.contrast(seen(), two, matched(two))
        assert abs(got["c"] * c - 1) < .05 and got["error"][1] < .5 * got["error"][0]
        g, gamma = cam2_match.color({"match": list(matched(two)), "contrast": got}, 1.0)
        for name, a in MAIN.items():
            b = np.median([t[name] for t in two], 0)
            assert np.abs((b * g) ** (1 / gamma) - a).max() < .03, name
        b = np.median([t["skin"] for t in two], 0); assert np.abs((b * g) ** (1 / gamma) - MAIN["skin"]).max() < .01        # the skin stays as the gain put it


def test_contrast_is_left_alone_without_good_evidence():
    two = seen(.88)
    assert cam2_match.contrast(seen(), seen(), [1, 1, 1])["c"] == 1.0
    assert cam2_match.contrast(seen(n=4), two, matched(two))["c"] == 1.0
    bare = seen(.88, without=("hair", "shirt")); assert cam2_match.contrast(seen(), bare, matched(bare))["c"] == 1.0
    two = seen(1.0, wobble=.12); assert cam2_match.contrast(seen(), two, matched(two))["c"] == 1.0        # the other frames say the opposite
    two = seen(.5); assert cam2_match.LOW <= cam2_match.contrast(seen(), two, matched(two))["c"] <= cam2_match.HIGH
    assert cam2_match.color({"match": [1.1, 1, .9]}, 1.15) == ((1.1, 1, .9), 1.15) and cam2_match.color({}, 1.0) == ((1, 1, 1), 1.0)


# ---- the plan
def two_cameras(root, faces=lambda f: 160, wav=False, **more):
    make(root); f = beside(root / "takes", **more); work = root / "my edit/_build/t/cam2"; (work / "frames").mkdir(parents=True); rows = []
    im = Image.fromarray(np.full((540, 960, 3), 90, np.uint8))
    for n in range(1, 62 * 30, 15): im.save(work / "frames" / ("%04d.jpg" % n)); rows.append(dict(f=n, x=420, y=140, w=120, h=faces(n)))
    (work / "prep.txt").write_text("PREP 30.000000 1280 720"); (work / "face.json").write_text(json.dumps(rows))
    if wav: shutil.copy(work.parent / "audio16k.wav", work / "audio16k.wav")
    return f


def cam2_shots(p): return [(s["t0"], s["t1"]) for s in p["shots"] if s.get("cam") == 2]


def test_a_silent_file_on_the_clock_is_planned(tmp_path):
    two_cameras(tmp_path, spans=[[25.2, 37.3]]); p, out = plan(tmp_path); c = p["cam2"]
    assert (c["lag"], c["lag_measured"], c["lag_by"], c["drift"], c["lag_map"]) == (0.0, True, "clock", 0.0, []) and "computer's clock" in out
    (a, *_), (*_, b) = cam2_shots(p)[0], cam2_shots(p)[-1]
    assert 25 < a < 26 and 37 <= b < 38 and "contrast" not in c


def test_no_marks_means_the_main_camera_and_leaning_in_guesses_nothing(tmp_path):
    lean = lambda f: 320 if 300 < f < 700 else 160
    two_cameras(tmp_path / "new", lean); p, out = plan(tmp_path / "new")
    assert p["cam2"]["spans"] == [] == cam2_shots(p) and "no line is marked for the second camera" in out
    f = two_cameras(tmp_path / "old", lean, wav=True); f.with_suffix(".json").write_text('{"camera": "x", "spans": []}')
    p, _ = plan(tmp_path / "old"); assert p["cam2"]["lag_by"] == "sound" and p["cam2"]["spans_from"].startswith("leaning") and cam2_shots(p)


def test_a_silent_file_with_no_word_of_its_start_is_left_out(tmp_path):
    f = two_cameras(tmp_path, spans=[[25.2, 37.3]]); f.with_suffix(".json").unlink(); p, _ = plan(tmp_path)
    assert not p["cam2"]["lag_measured"] and not cam2_shots(p) and any("could not be measured" in n["why"] for n in p["not_measured"])


def test_a_shot_never_starts_before_the_second_camera_did(tmp_path):
    two_cameras(tmp_path, spans=[[26.5, 37.3]], covers=[26.5, 36.0]); p, _ = plan(tmp_path); shots = cam2_shots(p)
    assert shots and shots[0][0] >= 26.49 and shots[-1][1] <= 36.01


# ---- with Blender
def script(name, *args): return base._run([base.BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", base.ENGINE / name, "--", *args])


def middle(video, x):
    raw = subprocess.run([FF, "-v", "error", "-ss", "0.5", "-i", str(video), "-frames:v", "1", "-vf", "scale=320:180", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True, **base.QUIET).stdout
    return np.frombuffer(raw, np.uint8).reshape(180, 320, 3)[70:110, x:x + 40].reshape(-1, 3).mean(0) / 255


@needs_blender
def test_prep_reads_a_file_without_sound(tmp_path):
    base._run([FF, "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=30:d=2", "-pix_fmt", "yuv420p", tmp_path / "a.mp4"])
    out = tmp_path / "out"; out.mkdir(); (out / "audio16k.wav").write_bytes(b"an older one")
    assert "PREP 30.000000 320 180" in script("prep_take.py", tmp_path / "a.mp4", out)
    assert not (out / "audio16k.wav").exists() and len(list((out / "frames").glob("*.jpg"))) == 4


@needs_blender
@pytest.mark.parametrize("k", [None, {"c": 1.2, "pivot": [.7, .5, .4]}, {"c": .85, "pivot": [.7, .5, .4]}])
def test_the_plain_cut_shows_the_contrast_and_its_account_says_so(tmp_path, k):
    from test_render_description import edit, material
    pj = material(tmp_path); p = json.loads(pj.read_text()); f = Path(p["cam2"]["file"]); f.unlink()
    base._run([FF, "-v", "error", "-f", "lavfi", "-i", "color=0x303030:s=320x180:r=25:d=14,drawbox=x=160:w=160:h=180:color=0x909090:t=fill", "-pix_fmt", "yuv420p", "-crf", "8", f])
    for s in p["shots"]:
        if s.get("cam") == 2: s.update(size="wide")
    p["cam2"]["match"] = [1.05, 1.0, .9]
    if k: p["cam2"]["contrast"] = k
    pj.write_text(json.dumps(p)); _, path = edit(pj, "--gamma", "1.15"); S = json.loads(path.read_text())
    part = next(q for q in S["parts"] if q["kind"] == "cam2"); col = part["color"]
    video = path.parents[1] / "clip_16x9.mp4"; cut = tmp_path / "cut.mp4"
    base._run([FF, "-v", "error", "-ss", str(part["rec"] / S["fps"]), "-i", video, "-t", "1.2", "-crf", "8", cut])
    for x, v in ((40, 0x30 / 255), (240, 0x90 / 255)):
        want = np.clip(np.array([1.05, 1.0, .9]) * v, 0, 1)
        if k: want = np.array(k["pivot"]) * (want / np.array(k["pivot"])) ** k["c"]
        want = want ** (1 / 1.15)
        assert np.abs((v * np.array(col["gain"])) ** (1 / col["gamma"]) - want).max() < 1e-6
        assert np.abs(middle(cut, x) - want).max() < .025, (x, middle(cut, x), want)


@needs_blender
def test_a_look_gets_the_same_contrast_on_linear_light(tmp_path):
    base._run([FF, "-v", "error", "-f", "lavfi", "-i", "color=0x303030:s=320x180:r=30:d=1,drawbox=x=160:w=160:h=180:color=0x909090:t=fill", "-pix_fmt", "yuv420p", "-crf", "8", tmp_path / "a.mp4"])
    (tmp_path / "look.json").write_text("{}"); got = {}
    for name, more in (("plain", []), ("hard", ["--contrast", "1.3,0.2,0.2,0.2"])):
        out = tmp_path / name; out.mkdir()
        script("grade_take.py", "--take", tmp_path / "a.mp4", "--look", tmp_path / "look.json", "--out", out, "--no-blur", *more)
        video = next(out.glob("*.mp4")); got[name] = [middle(video, x).mean() ** 2.2 for x in (40, 240)]
    low, high = got["plain"]; dark, light = got["hard"]
    assert dark < .85 * low and light > high * 1.02, got
    assert abs(np.log(light / dark) / np.log(high / low) - 1.3) < .08, got


@needs_blender
def test_both_cameras_and_the_sound_keep_one_clock_when_the_sound_began_first(tmp_path):
    """The sound of this take begins 0.3 s before its picture. A beep and a flash come 2 s after its first picture."""
    from studio.camera2 import finish
    takes, staged, out = tmp_path / "takes", tmp_path / "takes/own", tmp_path / "out"; staged.mkdir(parents=True); out.mkdir()
    flash = lambda at: "color=black:s=320x180:r=30:d=6,drawbox=w=iw:h=ih:color=white:t=fill:enable='between(t,%.3f,%.3f)'" % (at - .001, at + .15)
    beep = "aevalsrc=sin(880*2*PI*t)*between(t\\,2.3\\,2.45):s=48000:d=6.3"
    base._run([FF, "-v", "error", "-itsoffset", "0.3", "-f", "lavfi", "-i", flash(2), "-f", "lavfi", "-i", beep, "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-c:a", "aac", takes / "t_take_01.mp4"])
    base._run([FF, "-v", "error", "-f", "lavfi", "-i", flash(3), "-pix_fmt", "yuv420p", staged / "cam2.mkv"])       # it was started a second earlier
    zero = 10 ** 12
    (staged / "cam2.json").write_text('{"done": true}')
    (staged / "cam2_frames.csv").write_text("n,camera_us,arrival_ns,stamp_us\n" + "".join(
        "%d,%d,%d,%d\n" % (n, n * 1e6 / 30 + 5e6, zero + (n / 30 - 1) * 1e9, n * 1e6 / 30) for n in range(180)))
    info = finish.finish(staged, takes / "t_take_01.mp4", "30", [[zero, 0.0], [zero + 6 * 10 ** 9, 6.0]], [], "", (FF, shutil.which("ffprobe")))
    assert "problem" not in info, info
    script("prep_take.py", takes / "t_take_01.mp4", out)
    assert (out / "clock.txt").is_file()
    with wave.open(str(out / "audio16k.wav")) as w: x = np.frombuffer(w.readframes(w.getnframes()), "<i2")
    heard = np.flatnonzero(np.abs(x) > 3000)[0] / 16000
    raw = subprocess.run([FF, "-v", "error", "-i", str(takes / "cam2/t_take_01.mp4"), "-vf", "scale=8:8", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    seen = np.flatnonzero(np.frombuffer(raw, np.uint8).reshape(-1, 64).mean(1) > 128)[0] / 30
    assert abs(heard - 2) < .02 and abs(seen - 2) < .035, (heard, seen)


# ---- its color beside a main camera that sees another light
WARM, GREY = np.array([.45, .24, .06]), np.array([.30, .30, .30])           # one invented skin on linear light, as two cameras might give it


def camera(folder, skin, count=20, rate=1.0):
    (folder / "frames").mkdir(parents=True); faces = []
    im = np.full((270, 480, 3), 60, np.uint8); im[60:270, 150:330] = np.round(255 * skin ** (1 / 2.2))
    for f in range(1, count + 1):
        Image.fromarray(im).save(folder / "frames" / ("%04d.jpg" % f), quality=97); faces.append(dict(f=f, x=180, y=70, w=100, h=100))
    (folder / "face.json").write_text(json.dumps(faces))
    return sorted(map(str, (folder / "frames").glob("*.jpg"))), faces, rate, 0.0


def test_a_warm_main_camera_and_a_neutral_one_come_together(tmp_path):
    """Blue has to go to 0.2 here. The old limit of 0.5 would leave the second camera pale under the same style"""
    one, two = camera(tmp_path / "t", WARM), camera(tmp_path / "t/cam2", GREY)
    got = cam2_match.measure(one, two, [[10, 20]])
    assert not got["short"] and np.allclose(np.array(got["gain"]) * GREY, WARM, rtol=.06), got
    assert np.allclose(np.array(got["match"]) ** 2.2 * GREY, WARM, rtol=.08)
    assert got["gain"][2] < .25 and not any("warning" in x for x in cam2_match.said(got))


def test_a_colour_that_would_need_too_much_keeps_its_hue_and_is_said():
    used, short = cam2_match.limited([6.0, 3.0, 1.5])
    assert short and np.allclose(used, [2.4, 1.2, .6])
    assert cam2_match.limited([1.2, .9, .2]) [1] is False
    used, short = cam2_match.limited([1.0, 1.0, .01]); assert short and used[2] == cam2_match.LEAST_GAIN


def test_a_kept_plan_gets_the_colours_the_old_limits_held_back(tmp_path):
    camera(tmp_path / "t", WARM); camera(tmp_path / "t/cam2", GREY)
    want = WARM / GREY; old = [round(float(v), 3) for v in np.clip(want, .5, 2.4)]
    cam = {"gain": old, "match": [1, 1, .6], "sat": 1.15, "lag": 0.0, "fps": 1.0, "spans": [[10, 20]]}; plan_ = {"fps": 1.0, "cam2": cam}
    got = cam2_match.again(plan_, str(tmp_path / "t"))
    assert got and got["gain"][2] < .25
    assert cam2_match.again({"fps": 1.0, "cam2": dict(cam, **got)}, str(tmp_path / "t")) is None                 # once
    assert cam2_match.again({"fps": 1.0, "cam2": dict(cam, gain=[1.9, .7, .5])}, str(tmp_path / "t")) is None     # a person wrote these
    assert cam2_match.again({"fps": 1.0, "cam2": dict(cam, gain=[1.2, .9, .8])}, str(tmp_path / "t")) is None     # no limit held them


def test_a_kept_plan_keeps_what_a_person_wrote_beside_an_old_colour(tmp_path):
    one, two = camera(tmp_path / "t", WARM), camera(tmp_path / "t/cam2", GREY)
    old = [round(float(v), 3) for v in np.clip(WARM / GREY, .5, 2.4)]
    k = {"c": 1.1, "pivot": [.6, .5, .4], "pivot_linear": [1, 1, 1]}
    cam = {"gain": old, "match": [1.1, 1.1, 1.1], "sat": .7, "contrast": k, "lag": 0.0, "fps": 1.0, "spans": [[10, 20]]}
    got = cam2_match.again({"fps": 1.0, "cam2": cam}, str(tmp_path / "t"))
    assert got["match"] == [1.1, 1.1, 1.1] and got["sat"] == .7 and got["contrast"]["c"] == 1.1 and got["contrast"]["pivot"] == k["pivot"]
    lit = cam2_match.again({"fps": 1.0, "cam2": cam}, str(tmp_path / "t"), True)["gain"]            # as bright as the light a person chose
    assert abs((GREY * lit) @ cam2_match.LUMA / ((GREY * old) @ cam2_match.LUMA) - 1) < .02 and lit[2] < .25
    ours = [round(float(v), 3) for v in np.clip((WARM / GREY) ** (1 / 2.2), .6, 1.6)]
    got = cam2_match.again({"fps": 1.0, "cam2": dict(cam, match=ours)}, str(tmp_path / "t"))
    assert got["match"][2] < .5 and got["contrast"]["pivot"][2] < .36                   # it turns about the skin where that is now


@pytest.mark.parametrize("review", [False, True])
def test_new_colours_do_not_make_a_carried_plan_one_changed_by_hand(tmp_path, review):
    sha = lambda f: hashlib.sha1(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    work = tmp_path / "edit/_build/t"; camera(work, WARM); camera(work / "cam2", GREY)
    take, plan, stamp = tmp_path / "t.mp4", tmp_path / "edit/t_edit.json", work / "plan_written.json"
    take.write_bytes(b"not read"); os.utime(take, (1, 1))
    old = [round(float(v), 3) for v in np.clip(WARM / GREY, .5, 2.4)]
    plan.write_text(json.dumps(dict(start=0, end=20, fps=1.0, shots=[dict(t0=0, t1=20, size="wide", face=[1, 2, 3])],
                                    cam2=dict(gain=old, lag=0.0, fps=1.0, spans=[[10, 20]]))))
    asked = json.dumps([None, None, None, None, 8.0, 20.0, 14.0, .35, .9, .6, 4.0, False, False, [], "", "", "", ""])
    stamp.write_text(json.dumps(dict(sha="the engine's own", carried=sha(plan), asked=asked, **({"review": True} if review else {}))))
    was = sha(plan); out = base._run([sys.executable, base.ENGINE / "plan_edit.py", "--take", take, "--out", tmp_path / "edit"])
    assert "keeping the plan" in out and (sha(plan) == was) is review
    assert json.loads(stamp.read_text())["carried"] == sha(plan)
