"""Match the grade and its depth maps to the frame numbers used by edit_take.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from fractions import Fraction
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

# The engine counts frames with this rule; the graded picture must be counted the same way.
_spec = importlib.util.spec_from_file_location(
    "true_timing", Path(__file__).resolve().parents[2] / "engines" / "takeeditor" / "true_timing.py")
true_timing = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(true_timing)


def _ffmpeg():
    binary = shutil.which(os.environ.get("TAKEEDITOR_FFMPEG") or "ffmpeg")
    if not binary:
        raise FileNotFoundError("FFmpeg is required to check the picture timeline.")
    return Path(binary).resolve()


def _clock(path, fps):
    """Check actual display times, not just a duration or average frame rate."""
    fps = Fraction(fps)
    ff = _ffmpeg()
    raw = subprocess.check_output([
        str(ff.with_name("ffprobe" + ff.suffix)), "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=time_base,duration_ts,r_frame_rate:packet=pts", "-of", "json", str(path)],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = json.loads(raw)
    stream = data["streams"][0]
    unit = Fraction(stream["time_base"])
    pts = sorted(int(p["pts"]) for p in data["packets"])
    if "duration_ts" not in stream and len(pts) > 1:           # .mkv and .webm: up to the end of the last picture
        stream["duration_ts"] = pts[-1] + pts[-1] - pts[-2]
    frames = int(Fraction(stream["duration_ts"]) * unit * fps + Fraction(1, 2))
    if not pts or frames < 1:
        raise ValueError("No picture frames found for grading.")
    tick = unit * fps
    exact = (Fraction(stream["r_frame_rate"]) == fps and len(pts) == frames and
             all(t * tick.numerator == i * tick.denominator for i, t in enumerate(pts)))
    return frames, exact


def timeline(take, rate):
    """(the rate, the number of frames) of the edit's picture of this take. The rate is exact: 30, or "30000/1001"
    (kept as text for JSON)."""
    fps = true_timing.exact_rate(rate)
    fps = int(fps) if fps.denominator == 1 else str(fps)
    return fps, _clock(take, fps)[0]


def verify(path, timeline):
    fps, expected = timeline
    if _clock(path, fps) != (expected, True):
        raise ValueError(f"The graded picture does not match the edit's {expected} frames at {fps} fps.")


def _conform(take, folder, timeline):
    """Resample by presentation time. Relabelling a camera's frame rate changes playback speed."""
    path = folder / take.name
    if not path.exists():
        fps, frames = timeline
        print(f"PLAN Matching picture to the edit: {frames} frames at {fps} fps", flush=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / take.name
            subprocess.run([str(_ffmpeg()), "-nostdin", "-v", "error", "-threads", "3", "-i", str(take),
                            "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"fps={fps}:start_time=0:round=near",
                            "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-threads", "3",
                            "-c:a", "copy", str(staged)], check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            verify(staged, timeline)
            staged.rename(path)
    else:
        verify(path, timeline)
    return path


def complete(folder, frames):
    if not folder.is_dir():
        return False
    files = sorted(folder.glob("*.png"))
    return len(files) == frames and all(
        f.name == f"{i:05}.png" and f.is_file() and f.stat().st_size
        for i, f in enumerate(files, 1))


def _depth(source, folder, frames, run, cmd, env):
    dest = folder / (source.stem + "_depth")
    if complete(dest, frames):
        return dest
    # The legacy depth tool cleans a fixed subfolder of TEMP. Give this run
    # its own scratch space and publish only after checking the entire sequence.
    print(f"DEPTH finding depth for the background blur ({frames} frames)...", flush=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        old = env.copy()
        try:
            env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
            run([*cmd, "--take", str(source), "--out", tmp])
        finally:
            env.clear()
            env.update(old)
        staged = Path(tmp) / dest.name
        if not complete(staged, frames):
            raise ValueError(f"Background depth is incomplete. Expected {frames} frames.")
        if dest.exists():
            if complete(dest, frames):
                return dest
            # Preserve a damaged or partial directory for diagnosis.
            dest = folder / (dest.name + "_" + Path(tmp).name)
        staged.rename(dest)
    return dest


def prepare(take, depth_root, rate, blur, run, cmd, env):
    # edit_take uses the original Blender clip rate, as an exact fraction: 30, or "30000/1001" (kept as text for JSON).
    fps = true_timing.exact_rate(rate)
    fps = int(fps) if fps.denominator == 1 else str(fps)
    source = Path(take).resolve()
    frames, exact = _clock(source, fps)
    timeline = (fps, frames)
    stat = source.stat()
    identity = [str(source), stat.st_size, stat.st_mtime_ns, fps, frames]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:20]
    folder = Path(depth_root) / ("timeline_" + key)
    folder.mkdir(parents=True, exist_ok=True)
    if not exact:
        source = _conform(source, folder, timeline)
    depth = _depth(source, folder, frames, run, cmd, env) if blur else ""
    return str(source), str(depth), timeline
