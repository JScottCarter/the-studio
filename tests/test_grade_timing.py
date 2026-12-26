"""Synthetic clocks and cache publication for the Blender grade. SPDX-License-Identifier: GPL-3.0-or-later"""
from pathlib import Path
import shutil
import subprocess

import cv2 as cv
import pytest

from studio.jobs import grade_timing as gt


def test_variable_camera_uses_edit_rate_and_preserves_motion(tmp_path, monkeypatch):
    ff = shutil.which("ffmpeg")
    if not ff or not shutil.which("ffprobe"):
        pytest.skip("local FFmpeg and ffprobe required")
    monkeypatch.setenv("TAKEEDITOR_FFMPEG", ff)
    camera = tmp_path / "sample.mp4"
    # A white flash at 1.024 seconds on the camera timeline.
    subprocess.run([ff, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "color=black:s=96x64:r=1000/33", "-f", "lavfi", "-i", "sine=duration=2",
                    "-vf", "drawbox=c=white:t=fill:enable='eq(n,31)',settb=1/16000,setpts=512*N+256*floor(N/12)",
                    "-fps_mode", "passthrough", "-enc_time_base:v", "1/16000",
                    "-frames:v", "60", "-c:v", "libx264", "-c:a", "aac", str(camera)],
                   check=True, timeout=15)
    original = camera.read_bytes()
    cache = tmp_path / "cache"
    path, _, timeline = gt.prepare(camera, cache, 30, False, None, [], {})
    assert Path(path) != camera and Path(path).name == camera.name
    assert timeline == (30, 60) and camera.read_bytes() == original
    gt.verify(path, timeline)
    reader = cv.VideoCapture(path)
    try:
        bright = [i for i in range(60) if reader.read()[1].mean() > 200]
    finally:
        reader.release()
    assert bright == [31]
    assert gt.prepare(path, cache, 30, False, None, [], {})[0] == path
    # The same two seconds of video, interpreted at the wrong rate by the grader.
    wrong = tmp_path / "wrong.mp4"
    subprocess.run([ff, "-v", "error", "-i", path, "-vf", "fps=125/2", "-an", str(wrong)],
                   check=True, timeout=15)
    with pytest.raises(ValueError, match="graded picture"):
        gt.verify(wrong, timeline)


def test_partial_depth_never_used_or_published(tmp_path):
    source = tmp_path / "sample.mp4"
    partial = tmp_path / "sample_depth"
    partial.mkdir()
    first = partial / "00001.png"
    first.write_bytes(b"original")
    env = dict(TEMP="original")
    calls = []

    def run(cmd):
        output = Path(cmd[-1]) / partial.name
        assert Path(env["TEMP"]) == output.parent
        output.mkdir()
        calls.append(cmd)
        for i in range(1, 4 if len(calls) > 1 else 3):
            (output / f"{i:05}.png").write_bytes(b"new")

    with pytest.raises(ValueError, match="incomplete"):
        gt._depth(source, tmp_path, 3, run, [], env)
    assert env == {"TEMP": "original"} and first.read_bytes() == b"original"
    good = gt._depth(source, tmp_path, 3, run, [], env)
    assert good != partial and gt.complete(good, 3)
    assert not gt.complete(partial, 3) and first.read_bytes() == b"original"


def test_complete_depth_reused_and_holes_rejected(tmp_path):
    depth = tmp_path / "take_depth"
    depth.mkdir()
    (depth / "00001.png").write_bytes(b"map")
    assert gt._depth(tmp_path / "take.mp4", tmp_path, 1, None, [], {}) == depth
    (depth / "00003.png").write_bytes(b"map")
    assert not gt.complete(depth, 2)
