"""A pickup and a second camera at another frame rate stay on their moment for their whole length, in Blender's video and in
the second engine's, and what each of them reuses. Flash clips and gray clips made by the tests.
SPDX-License-Identifier: GPL-3.0-or-later"""
from fractions import Fraction
import json
import shutil
import subprocess
import sys

import numpy as np
import pytest

import test_true_timing as base
from test_render_description import edit, material

MAIN = Fraction(30000, 1001)
FF = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FF or not shutil.which("ffprobe"), reason="ffmpeg required")


def grays(path, size=8):
    """the mean brightness of every frame"""
    r = subprocess.run([FF, "-v", "error", "-i", str(path), "-vf", f"scale={size}:{size}:flags=area,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True, **base.QUIET)
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, size * size).mean(axis=1)


def numbered(path, rate, frames, delay=0.0):
    """a clip whose frames say their own number, in 25 shades of gray"""
    base._run([FF, "-v", "error", "-f", "lavfi", "-i", f"color=black:s=64x64:r={rate}", "-vf", "geq=lum='20+8*mod(N,25)':cb=128:cr=128,setpts=PTS+%f/TB" % delay,
               "-frames:v", frames, "-c:v", "libx264", "-qp", "4", path])
    return path


@needs_ffmpeg
@pytest.mark.parametrize("own", ["24000/1001", "24", "25", "30", "50", "60000/1001"])
@pytest.mark.parametrize("first", [0, 7])
def test_a_clip_is_brought_to_the_edits_rate(tmp_path, own, first):
    from render_common import frame_after, frames_at_rate, in_step
    src = numbered(tmp_path / "a b#1.mp4", own, 260); n = 100
    if own == "30": assert in_step(n, own, MAIN); return                   # 3 ms in 3 s: shown as it is, not made again
    assert not in_step(n, own, MAIN)
    out = frames_at_rate(FF, str(src), first, n, own, MAIN, str(tmp_path)); shades = grays(src)[:25]; got = np.array([np.abs(shades - g).argmin() for g in grays(out)])
    want = np.array([first + float(i * Fraction(own) / MAIN) for i in range(n)])
    off = (got - want + 12) % 25 - 12
    assert len(got) == n and np.abs(off).max() <= .501 and abs(off.mean()) < .15, off          # never more than half a frame of the clip away
    assert abs(frame_after(first, n, own, MAIN) - (first + n * Fraction(own) / MAIN)) <= .5
    stamp = (tmp_path / out).stat().st_mtime_ns
    assert frames_at_rate(FF, str(src), first, n, own, MAIN, str(tmp_path)) == out and (tmp_path / out).stat().st_mtime_ns == stamp


@needs_ffmpeg
def test_a_picture_that_begins_after_its_sound_keeps_its_frame_numbers(tmp_path):
    from render_common import frames_at_rate
    quiet = numbered(tmp_path / "v.mp4", "25", 120, .2); src = tmp_path / "late.mp4"
    base._run([FF, "-v", "error", "-copyts", "-i", quiet, "-f", "lavfi", "-i", "anullsrc=d=5", "-c:v", "copy", "-c:a", "aac", src])
    a = grays(frames_at_rate(FF, str(src), 10, 30, "25", MAIN, str(tmp_path)))
    assert abs(a[0] - grays(src)[10]) < 2


def flash_clip(folder, rate, seconds=14):
    """white for a tenth of a second at each half second, a beep with it"""
    if not base.BLENDER.is_file(): pytest.skip("Blender required")
    folder.mkdir(parents=True, exist_ok=True); path = folder / "clip.mp4"
    base._run([FF, "-y", "-v", "error", "-f", "lavfi", "-i", f"color=black:s=320x180:r={rate}:d={seconds}", "-f", "lavfi", "-i",
               f"aevalsrc='0.3*sin(2*PI*1000*t)*lt(mod(t,0.5),0.1)+0.0005*random(0)':s=48000:d={seconds}", "-vf", "geq=lum='if(lt(mod(T+0.0001,0.5),0.1),235,16)':cb=128:cr=128",
               "-c:v", "libx264", "-qp", "8", "-c:a", "aac", "-b:a", "192k", path])


def onsets(v, rate, line):
    on = v > line; return np.flatnonzero(on[1:] & ~on[:-1]) / rate + 1 / rate


@needs_ffmpeg
def test_flash_and_beep_stay_together_in_both_engines(tmp_path):
    """25 in 29.97 ran 0.2 s ahead in each second: half a second at the end of this pickup."""
    pj = material(tmp_path, seconds=1); plan = json.loads(pj.read_text())
    flash_clip(tmp_path / "clip", MAIN); flash_clip(tmp_path / "cam2", "24"); flash_clip(tmp_path / "again", "25")
    plan["cam2"].update(fps=24.0, match=[1, 1, 1], lag=1.0); plan["pickups"][0]["p0"], plan["pickups"][0]["p1"] = 2.25, 5.25
    plan["shots"][1].pop("join"); pj.write_text(json.dumps(plan))
    _, path = edit(pj); S = json.loads(path.read_text()); folder = path.parents[1]
    base._run([sys.executable, "-B", base.ENGINE / "ffmpeg_render.py", folder, "--cpu"])
    kinds = {p["kind"] for p in S["parts"]}; assert kinds == {"take", "cam2", "pick"}
    pick = next(p for p in S["parts"] if p["kind"] == "pick")
    assert (pick["src_fps"], pick["in"]) == (25, round(S["segs"][2][1] * 25)) and pick["frames"] == 350      # the file's own numbers, not the copy's
    for video in ("clip_16x9.mp4", "clip_16x9_ffmpeg.mp4"):
        v = grays(folder / video); assert len(v) == S["total_frames"]
        r = subprocess.run([FF, "-v", "error", "-i", str(folder / video), "-ac", "1", "-ar", "48000", "-f", "f32le", "-"], capture_output=True, **base.QUIET)
        a = np.abs(np.frombuffer(r.stdout, "<f4")); a = a[:len(a) // 96 * 96].reshape(-1, 96).max(axis=1)
        flashes, beeps = onsets(v, float(MAIN), 90), onsets(a, 500, a.max() / 4)
        lo, hi = pick["rec"] / MAIN + .1, (pick["rec"] + pick["n"]) / MAIN - .1
        for t0, t1 in ((lo, hi), (.1, S["total"] - .7)):
            f = flashes[(flashes > t0) & (flashes < t1)]; off = [min((b - x for b in beeps), key=abs) for x in f]
            assert len(f) >= 5 and np.abs(off).max() < .045, (video, off)


@needs_ffmpeg
def test_the_second_engine_makes_a_dissolve_again_when_the_shot_before_changed(tmp_path):
    """Its reuse stamp did not hold the framing or the file of the old picture under a dissolve."""
    a, b = numbered(tmp_path / "a.mp4", "25", 100), numbered(tmp_path / "b.mp4", "25", 100)
    build = tmp_path / "_build"; build.mkdir()
    import wave
    with wave.open(str(build / "v.wav"), "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000); w.writeframes(bytes(2 * 38400))
    one = {"kind": "take", "src": str(a), "graded": None, "src_fps": 25, "frames": 100, "size": "wide", "scale": 1.0, "cx": 32.0, "cy": 32.0, "W": 64, "H": 64, "color": None}
    first = dict(one, id="p000", **{"in": 0}, n=10, rec=0, soft=None)
    under = {k: first[k] for k in ("src", "graded", "src_fps", "scale", "cx", "cy", "W", "H")}
    S = {"version": 2, "shape": "16x9", "rate": [25, 1], "fps": 25, "frame": [64, 64], "total_frames": 20, "voice": str(build / "v.wav"), "captions": None, "vignette": None, "fade_out": 0,
         "parts": [first, dict(one, id="p001", **{"in": 50}, n=10, rec=10, soft=dict(under, n=5, **{"in": 10}))]}
    seg, piece = build / "clip_16x9_segs.json", build / "ffmpeg_clip_16x9/p001.mkv"

    def made():
        seg.write_text(json.dumps(S)); base._run([sys.executable, "-B", base.ENGINE / "ffmpeg_render.py", tmp_path, "--cpu"]); return piece.stat().st_mtime_ns
    was = made(); assert made() == was                       # the same again: reused
    for change in ({"scale": 1.5}, {"src": str(b)}, {"in": 12}):
        S["parts"][1]["soft"].update(change); now = made(); assert now != was, change; was = now
    S["parts"][0]["color"] = {"gain": [1.2, 1, 1], "gamma": 1.0}; assert made() != was      # the old picture wears its own colour
    seen = grays(tmp_path / "clip_16x9_ffmpeg.mp4"); assert len(seen) == 20
