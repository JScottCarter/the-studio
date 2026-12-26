"""Make a local MP4 with selectable or permanent captions. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from .versions import captions

PROBE_LIMIT = 60.0          # seconds for one look at a file
LEAST_LIMIT = 600.0         # seconds: no export is given less
LIMIT_PER_SECOND = 30.0     # and a long video gets this many seconds for each second of its length
PROGRESS_FILE = "progress.txt"


class Stopped(ValueError):
    """The person pressed Stop. Nothing was installed."""
    def __init__(self):
        super().__init__("Export stopped. Your earlier files are unchanged.")


def _run(command, folder, cancel=None, limit=PROBE_LIMIT, tick=None):
    """Run one FFmpeg program to its end. `cancel` (a threading.Event) and `limit` (seconds) both end it early;
    `tick()` is called a few times a second while it runs."""
    try:
        process = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        raise ValueError("Check the FFmpeg folder in Settings.") from exc
    started = time.monotonic()
    while True:
        try:
            out, err = process.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            stopped = cancel is not None and cancel.is_set()
            late = limit is not None and time.monotonic() - started > limit
            if stopped or late:
                process.kill()
                process.communicate()
                if stopped: raise Stopped() from None
                raise ValueError("FFmpeg did not finish in %d minutes, so the export was ended. "
                                 "Your earlier files are unchanged." % round(limit / 60)) from None
            if tick: tick()
    if process.returncode:
        detail = err.decode("utf-8", "replace").strip()[-350:]
        raise ValueError("FFmpeg could not prepare this export. " + detail)
    return out


def _done_seconds(file):
    """How far FFmpeg says it is, from the last lines of its progress file. None when it has not said yet."""
    try:
        with open(file, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 2000))
            tail = f.read().decode("ascii", "replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        if line.startswith(("out_time_us=", "out_time_ms=")):          # both are in millionths of a second
            try: return int(line.split("=", 1)[1]) / 1e6
            except ValueError: return None
    return None


def _streams(probe, file, cancel=None):
    raw = _run([probe, "-v", "error", "-protocol_whitelist", "file,pipe", "-f", "mov",
                "-show_entries", "stream=codec_type,codec_name,start_time,duration,nb_frames",
                "-of", "json", str(file)], file.parent, cancel)
    return {s["codec_type"]: s for s in json.loads(raw)["streams"]}


def make(source, sidecar, destination, mode, tools, cancel=None, on_progress=None):
    """Write only inside the caller's private staging folder. Keep original video timestamps and sound.
    `cancel` (a threading.Event) stops it; `on_progress(0..1)` is called as FFmpeg reports how far it is."""
    ffmpeg, probe = tools
    source, dest = Path(source), Path(destination)
    if mode not in ("embedded", "burned") or not captions(Path(sidecar)):
        raise ValueError("This video needs a readable SRT file for that caption option.")
    # A fixed, simple relative filter path also works with apostrophes and Windows drive letters.
    shutil.copyfile(sidecar, dest.parent / "captions.srt")
    before = _streams(probe, source, cancel)
    try: length = max(0.0, float(before["video"]["duration"]))
    except (KeyError, TypeError, ValueError): length = 0.0
    progress = dest.parent / PROGRESS_FILE

    def tick():
        done = _done_seconds(progress)
        if on_progress and length and done is not None:
            on_progress(min(1.0, max(0.0, done / length)))

    args = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-n", "-progress", PROGRESS_FILE,
            "-protocol_whitelist", "file,pipe", "-f", "mov", "-i", str(source)]
    if mode == "embedded":
        args += ["-f", "srt", "-i", "captions.srt", "-map", "0:v:0", "-map", "0:a?",
                 "-map", "1:s:0", "-c", "copy", "-c:s", "mov_text", "-disposition:s:0", "default"]
    else:
        args += ["-map", "0:v:0", "-map", "0:a?", "-vf", "subtitles=captions.srt",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                 "-threads", "3", "-fps_mode", "passthrough", "-c:a", "copy"]
    _run(args + ["-metadata", "title=" + dest.stem, str(dest)], dest.parent, cancel,
         limit=max(LEAST_LIMIT, LIMIT_PER_SECOND * length), tick=tick)
    after = _streams(probe, dest, cancel)
    if mode == "embedded" and after.get("subtitle", {}).get("codec_name") != "mov_text":
        raise ValueError("The exported subtitle track was missing.")
    for kind in ("video", "audio"):
        if kind == "audio" and kind not in before:
            continue
        if kind not in before or kind not in after:
            raise ValueError("The export was missing " + kind + ".")
        x, y = before[kind], after[kind]
        if any(abs(float(x[k]) - float(y[k])) > .05 for k in ("duration", "start_time")):
            raise ValueError("The export changed the timing of the " + kind + ".")
        if kind == "video" and x.get("nb_frames") != y.get("nb_frames"):
            raise ValueError("The export changed the frame count.")
