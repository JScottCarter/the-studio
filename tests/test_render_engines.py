"""One edit made by Blender and by the second engine: the same frames, and the same picture in each kind of frame. The edit has a
cut, a dissolve, a second camera, a punch-in, a pickup at another rate, captions, darkened corners and the closing fade.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import re
import shutil
import subprocess
import sys

import pytest

import test_true_timing as base
from test_render_description import edit, material

FF = shutil.which("ffmpeg")


def likeness(folder, name, S):
    """{kind of frame: the lowest PSNR}"""
    stats = folder / "psnr.txt"
    base._run([FF, "-y", "-v", "error", "-i", f"{name}_ffmpeg.mp4", "-i", f"{name}.mp4", "-lavfi", "psnr=stats_file=psnr.txt", "-f", "null", "-"], cwd=folder)
    v = [min(99.0, float(m)) for m in re.findall(r"psnr_avg:(\S+)", stats.read_text())]; assert len(v) == S["total_frames"]
    low = {}
    for f, x in enumerate(v):
        p = next(p for p in S["parts"] if p["rec"] <= f < p["rec"] + p["n"])
        k = "fade" if f >= S["total_frames"] - S["fade_out"] else "dissolve" if p["soft"] and f < p["rec"] + p["soft"]["n"] else p["kind"]
        if S["captions"]["burned"] and any(c["t0"] * S["fps"] - 1 < f < c["t1"] * S["fps"] + 1 for c in S["captions"]["cues"]): k = "caption"
        low[k] = min(low.get(k, 99), x)
    return low


@pytest.mark.parametrize("shape, more", [("16x9", ["--vignette=-20,50"]), ("9x16", ["--burn"])])
def test_the_two_engines_make_the_same_video(tmp_path, shape, more):
    if not FF or not shutil.which("ffprobe"): pytest.skip("ffmpeg required")
    pj = material(tmp_path); plan = json.loads(pj.read_text())
    plan["pickups"][0]["match"] = {"gain_db": 1.0, "color": [1.05, 1.0, .95]}; pj.write_text(json.dumps(plan))
    _, path = edit(pj, *more, shape=shape); S = json.loads(path.read_text()); folder = path.parents[1]
    assert S["sound"]["pieces"][2]["gain_db"] == 1.0
    assert next(p for p in S["parts"] if p["kind"] == "pick")["color"] == {"gain": [1.05, 1.0, .95], "gamma": 1.15}
    said = base._run([sys.executable, "-B", base.ENGINE / "ffmpeg_render.py", folder, "--shape", shape, "--cpu"])
    assert "WARNING" not in said, said
    low = likeness(folder, f"clip_{shape}", S); print(low)      # shown when it fails
    assert set(low) == ({"take", "caption", "pick", "fade"} if "--burn" in more else {"take", "cam2", "pick", "dissolve", "fade"})      # the others are under a caption there
    assert min(low.values()) > 27, low


def test_many_short_pieces_keep_every_frame_in_its_place(tmp_path):
    """The pieces' own files round to a millisecond; at 29.97 the joined video ran ahead of the sound and lost its last frames."""
    if not FF or not shutil.which("ffprobe"): pytest.skip("ffmpeg required")
    clip = tmp_path / "clip.mp4"; build = tmp_path / "edit/_build"; build.mkdir(parents=True); voice = build / "v.wav"; parts = []; n, many, total = 10, 150, 0
    base._run([FF, "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x64:r=30000/1001", "-vf", "geq=lum='20+8*mod(N,25)':cb=128:cr=128", "-frames:v", (n + 3) * many, "-c:v", "libx264", "-qp", "4", "-g", "15", clip])
    for k in range(many):
        parts.append({"id": "p%03d" % k, "kind": "take", "src": str(clip), "graded": None, "in": k * (n + 3), "n": n, "src_fps": 30000 / 1001, "rec": total, "frames": (n + 3) * many, "size": "wide",
                      "scale": 1.0, "cx": 32, "cy": 32, "W": 64, "H": 64, "soft": None, "color": None}); total += n
    base._run([FF, "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", total * 1001 / 30000, voice])
    (build / "c_16x9_segs.json").write_text(json.dumps({"version": 2, "shape": "16x9", "rate": [30000, 1001], "fps": 30000 / 1001, "frame": [64, 64], "total_frames": total, "parts": parts, "segs": [], "soft": [],
                                                       "voice": str(voice), "voice_raw": str(voice), "captions": None, "vignette": None, "fade_out": 0}))
    said = base._run([sys.executable, "-B", base.ENGINE / "ffmpeg_render.py", tmp_path / "edit", "--cpu"]); assert "WARNING" not in said, said
    raw = subprocess.run([FF, "-v", "error", "-i", str(tmp_path / "edit/c_16x9_ffmpeg.mp4"), "-vf", "scale=1:1:flags=area,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True).stdout
    assert [round((v * 219 / 255 - 4) / 8) for v in raw] == [(p["in"] + i) % 25 for p in parts for i in range(n)]
