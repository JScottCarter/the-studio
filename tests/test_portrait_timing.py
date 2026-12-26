"""Synthetic portrait timing and layer alignment. SPDX-License-Identifier: GPL-3.0-or-later"""
from fractions import Fraction
import json
import shutil
import subprocess

import cv2 as cv
import pytest

from studio.jobs import portrait


def clocks(probe, path):
    info = json.loads(subprocess.check_output([
        probe, "-v", "error", "-show_entries", "stream=time_base,duration_ts:packet=stream_index,pts",
        "-of", "json", str(path)]))
    result = []
    for index, stream in enumerate(info["streams"]):
        unit = Fraction(stream["time_base"])
        pts = sorted(int(p["pts"]) * unit for p in info["packets"] if p["stream_index"] == index)
        result.append((pts, int(stream["duration_ts"]) * unit))
    return result


@pytest.mark.parametrize("variable", [True, False], ids=["camera", "constant"])
def test_portrait_preserves_frame_clock_and_alignment(tmp_path, monkeypatch, variable):
    ff, probe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ff or not probe:
        pytest.skip("requires local ffmpeg and ffprobe")
    monkeypatch.setenv("TAKEEDITOR_FFMPEG", ff)
    source, output = tmp_path / "camera.mp4", tmp_path / "portrait.mp4"
    # Like a webcam writing a millisecond clock, alternating 32 and 48 ms,
    # with a 33 ms final sample. The average cannot describe the individual frames.
    rate = "1000/33" if variable else "30"
    timing = (["-vf", "settb=1/16000,setpts=512*N+256*floor(N/9)",
               "-enc_time_base:v", "1/16000", "-video_track_timescale", "16000"] if variable else [])
    subprocess.run([ff, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    f"color=c=0x634f42:s=160x90:r={rate}", "-f", "lavfi", "-i",
                    "sine=frequency=440:sample_rate=48000:duration=2",
                    *timing, "-fps_mode", "passthrough", "-frames:v", "60", "-c:v", "libx264",
                    "-bf", "0", "-c:a", "aac", str(source)], check=True, timeout=15)
    before = clocks(probe, source)
    assert len(before) == 2 and len(before[0][0]) == 60 and before[1][0]
    pts = before[0][0]
    assert (len({b - a for a, b in zip(pts, pts[1:])}) > 1) == variable
    # Move the patch every frame so even a one-frame overlay slip is observable.
    track = [dict(f=i+1, x=60 if i % 2 == 0 else 600, y=120, w=300, h=300) for i in range(60)]
    portrait.encode(source, output, track, 20, False, fill=True)
    assert clocks(probe, output) == before
    reader = cv.VideoCapture(str(output))
    try:
        for i in range(60):
            ok, frame = reader.read()
            assert ok
            left, right = (frame[40:50, x-5:x+5].mean() for x in (35, 125))
            assert (left - right) * (-1 if i % 2 else 1) > 5, i
    finally:
        reader.release()
