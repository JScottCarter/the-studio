"""After a take: line the second camera's picture up with it. SPDX-License-Identifier: GPL-3.0-or-later

The finished file has no sound and the take's own frame rate. Its frame k shows the moment k/rate of the take, so every
program that reads it can lay it beside the take as it is. The camera's own recording stays in the staged folder.
"""
import csv
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

import numpy as np

from studio.core import atomic, log
from studio.rooms import take_files
from . import marks
from .clock_map import ClockMap, ClockProblem

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEAREST = 90                # the file may have lost this many pictures before its first one
CLOSING = 45                # seconds the recorder may need to close its file
SAFE = " The take itself is safe."
KEPT = SAFE[:-1] + ", and so is the second camera's recording."


class Problem(Exception):
    """A plain sentence for the person."""


class Empty(Problem):
    """There is no recording that could be called safe."""


class Stopped(Problem):
    pass


def finish(staged, target, rate, clock_points, cues, script, tools, progress=None, cancel=None, counts=None):
    """Make takes/cam2/<take>.mp4 and .json. Never raises: `problem` in the answer says what went wrong.

    None when there was no second camera. It can be run again from the same staged folder.
    `cues` name rows of the strip, and `counts` are the words of each row as it was then.
    `progress(done, total)` is called now and then. `cancel` is a threading.Event or a function."""
    staged, target = Path(staged), Path(target)
    source, note = staged / "cam2.mkv", staged / "cam2.json"
    try:
        if not source.is_file():
            if not note.is_file():
                return None
            raise Empty("The second camera recorded nothing.")
        asked = cancel.is_set if hasattr(cancel, "is_set") else cancel or (lambda: False)
        return _finish(staged, target, source, note, Fraction(str(rate)), clock_points, cues, script, tools,
                       progress or (lambda done, total: None), asked, counts)
    except Stopped as exc:
        return {"problem": str(exc) + KEPT, "stopped": True}
    except Empty as exc:
        return {"problem": str(exc) + SAFE}
    except (Problem, ClockProblem) as exc:
        return {"problem": str(exc) + KEPT}
    except PermissionError:
        return {"problem": "The second camera's file is open in another program. Close it and start the Studio again." + KEPT, "again": True}
    except Exception:                                                   # a fault here must never cost the take
        log.get("camera2").exception("preparing the second camera failed")      # FFmpeg's words and the paths belong there
        return {"problem": "The second camera's picture could not be prepared." + KEPT}


def _finish(staged, target, source, note, rate, clock_points, cues, script, tools, progress, asked, counts):
    if rate <= 0:
        raise Problem("The take's frame rate is unknown.")
    if target.is_symlink() or not target.is_file():
        raise Problem("The take could not be found.")
    video = target.parent / "cam2" / target.name
    beside = video.with_suffix(".json")
    _ours(video, beside, staged)
    summary = _closed(note, asked)
    if not source.stat().st_size:                                       # only now: the recorder may still have been at it
        raise Empty("The second camera recorded nothing.")
    ff, probe = tools
    count = _take_frames(probe, target, rate)
    end = float(count / rate)
    size, colors, pts = _source(probe, source)
    camera_us, arrival_ns = _rows(staged / "cam2_frames.csv", pts)
    clock = ClockMap(camera_us, arrival_ns, clock_points)
    if not clock.covers(end):
        raise Problem("The second camera did not run during this take.")
    if not take_files.space_ok(staged, max(source.stat().st_size, int(end * 2_000_000))):
        raise Problem("Make more space on the disk, then try the second camera again.")
    video.parent.mkdir(exist_ok=True)
    movie = staged / f"cam2-{uuid.uuid4().hex}.mp4"
    try:
        decoded = _conform(ff, source, movie, clock.pick(count, rate), size, colors, rate, progress, asked)
        if decoded is not None and decoded < len(pts):
            _torn(probe, source, pts, decoded)
        covers, gaps = clock.covers(end, decoded), clock.gaps(end, decoded)     # a torn file can end before its record does
        if not covers:
            raise Problem("The second camera did not run during this take.")
        spans, lines, chosen = _lines(beside, script, cues, end, counts)
        camera = summary.get("camera")
        delay = summary.get("delay")
        info = {
            "schema": 2, "sound": False, "lag": 0.0, "rate": str(rate), "staged": staged.name,
            "camera": camera if isinstance(camera, dict) else {"id": str(camera or ""), "name": ""},
            "covers": covers, "gaps": gaps,
            "clock": {"drift_ppm": clock.drift_ppm, "error_ms": clock.error_ms, "how": clock.how},
            "frames": {"got": clock.got, "lost": max(clock.lost, _whole(summary.get("lost"))),
                       "longest_gap_ms": clock.longest_gap_ms, "pace": round(1 / clock.period, 1) if clock.period > 0 else None},
            "spans": marks.clip(spans, covers, gaps), "spans_from": chosen, "lines": lines,
            "marks_lost": chosen == marks.LOST,
            "delay": delay if isinstance(delay, dict) else None}
        _ours(video, beside, staged)                                    # the conversion took a while: look again
        # The words about the file go first. A film without them would be taken for one from the old Teleprompter.
        atomic.write_json(beside, info)
        _put(movie, video)
    finally:
        movie.unlink(missing_ok=True)
    return info


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _closed(note, asked):
    """The recorder's own words about the recording, once it has closed the file. It is another process, so it may still
    be at it. One that ended badly never says so: then its last words are used as they are."""
    until = time.monotonic() + CLOSING
    while (summary := _read(note)).get("done") is False and time.monotonic() < until:
        if asked():
            raise Stopped("Stopped preparing the second camera.")
        time.sleep(.1)
    return summary


def _whole(value):
    return value if type(value) is int and value > 0 else 0


def _ours(video, beside, staged):
    """Only a file made from this very recording may be made again."""
    if video.parent.is_symlink() or video.is_symlink() or beside.is_symlink():
        raise Problem("The folder for the second camera is a link to another place.")
    if (video.exists() or beside.exists()) and _read(beside).get("staged") != staged.name:
        raise Problem(f"Another recording of the second camera already has the name {video.name}.")


def _put(movie, video):
    # Sync programs can hold a new file open for a moment on Windows.
    for wait in (.1, .3, 1, None):
        try:
            os.replace(movie, video)
            return
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def _take_frames(probe, target, rate):
    data = json.loads(take_files.run(probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                     "stream=duration:format=duration", "-of", "json", str(target)))
    # By time, never by the number of pictures: the main camera may have lost some too.
    stream = (data.get("streams") or [{}])[0]
    seconds = float(stream.get("duration") or data.get("format", {}).get("duration") or 0)
    if seconds <= 0:
        raise Problem("The take's length is unknown.")
    return max(1, round(seconds * rate))


def _torn(probe, source, pts, decoded):
    """Fewer pictures came out than are in the file. At its end that is a torn file. In the middle, all later ones moved."""
    data = json.loads(take_files.run(probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time",
                                     "-of", "json", str(source)))
    seen = np.array([float(f["pts_time"]) for f in data.get("frames") or [] if "pts_time" in f])[:decoded]
    if len(seen) and np.abs(seen - pts[:len(seen)]).max() > .001:
        raise Problem("The second camera's recording is damaged in the middle, so it cannot be lined up.")


def _source(probe, source):
    try:
        said = take_files.run(probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height,color_space,color_transfer,color_primaries:packet=pts_time",
                              "-of", "json", str(source))
    except ValueError as exc:                                           # it was torn before its first picture
        log.get("camera2").warning("the second camera's file cannot be read: %s", exc)
        raise Empty("The second camera's recording could not be read.") from None
    data = json.loads(said)
    if not data.get("streams") or not data.get("packets"):
        raise Empty("The second camera's recording holds no picture.")
    s = data["streams"][0]
    colors = []
    for name, option in (("color_space", "-colorspace"), ("color_transfer", "-color_trc"), ("color_primaries", "-color_primaries")):
        if s.get(name) not in (None, "", "unknown", "reserved", "gbr"):
            colors += [option, s[name]]
    pts = np.sort([float(p["pts_time"]) for p in data["packets"] if "pts_time" in p])
    return (s["width"] // 2 * 2, s["height"] // 2 * 2), colors, pts


def _rows(path, pts):
    """(camera_us, arrival_ns) for each picture in the file. The record is written frame by frame and may end torn."""
    rows = []
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                try:
                    rows.append((float(row["camera_us"] or "nan"), int(row["arrival_ns"]), float(row["stamp_us"])))
                except (TypeError, ValueError, KeyError):
                    continue
    except OSError:
        raise Problem("The second camera's time record is missing, so its picture cannot be lined up.") from None
    if len(rows) < 2 or len(pts) < 2:
        raise Problem("The second camera recorded too few pictures.")
    stamps = np.array([r[2] for r in rows]) / 1e6
    if len(rows) == len(pts):
        index = np.arange(len(pts))
    else:
        index = _match(stamps, pts)
    return np.array([rows[i][0] for i in index]), np.array([rows[i][1] for i in index], np.int64)


def _match(stamps, pts):
    """Which record belongs to each picture, by its stamp. The file may count from its first picture."""
    best = None
    for shift in [0.] + [pts[0] - s for s in stamps[:NEAREST]]:
        moved = stamps + shift
        right = np.clip(np.searchsorted(moved, pts), 1, len(moved) - 1)
        index = np.where(pts - moved[right - 1] <= moved[right] - pts, right - 1, right)
        off = np.abs(moved[index] - pts)
        score = (float(np.percentile(off, 95)), index)
        if best is None or score[0] < best[0] - 1e-4:
            best = score
    if best[0] > .01:
        raise Problem("The second camera's time record does not fit its picture, so it cannot be lined up.")
    return best[1]


def _lines(beside, script, cues, end, counts=None):
    """(stretches, lines, where they came from). What the person chose after the take outlives making the file again."""
    old = _read(beside)
    if old.get("spans_from") == marks.CHOSEN and old.get("lines"):
        return marks.join(old["lines"]), old["lines"], marks.CHOSEN
    spans, lines = marks.spans(script or "", cues or [], end, counts)
    if not lines:                                                       # no script: the choice is by time instead
        lines = marks.pieces(end)
        if any(line.camera == 2 for line in marks.lines(script or "")):
            return spans, lines, marks.LOST
    return spans, lines, "script marks"


def _conform(ff, source, movie, picks, size, colors, rate, progress, asked):
    """Copy the chosen pictures, as they are decoded, to an encoder at a steady rate. -> how many could be decoded"""
    w, h = size
    picture = bytearray(w * h * 3 // 2)
    view = memoryview(picture)
    raw = ["-f", "rawvideo", "-pix_fmt", "yuv420p"]
    total, decoded, last_said = len(picks), 0, 0.
    with tempfile.TemporaryFile() as said_in, tempfile.TemporaryFile() as said_out:
        reader = writer = None
        try:
            reader = subprocess.Popen(
                [ff, "-v", "error", "-nostdin", "-i", str(source), "-map", "0:v:0",
                 "-vf", f"scale={w}:{h}:out_range=tv,format=yuv420p", "-fps_mode", "passthrough", *raw, "-"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=said_in, creationflags=NO_WINDOW)
            writer = subprocess.Popen(
                [ff, "-v", "error", "-n", *raw, "-color_range", "tv", "-s", f"{w}x{h}", "-r", str(rate), "-i", "-", "-an",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-bf", "0", "-g", str(max(1, math.ceil(rate))),
                 "-pix_fmt", "yuv420p", "-color_range", "tv", *colors, "-movflags", "+faststart", str(movie)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=said_out, creationflags=NO_WINDOW)
            whole = True
            for k, n in enumerate(picks):
                while whole and decoded <= n:
                    whole = _fill(reader.stdout, view)
                    decoded += whole
                if not decoded:
                    raise Problem("The second camera's recording could not be read.")
                try:
                    writer.stdin.write(view)
                except OSError:
                    break                                               # its own words say why, below
                now = time.monotonic()
                if now - last_said > .25:
                    if asked():
                        raise Stopped("Stopped preparing the second camera.")
                    progress(k + 1, total)
                    last_said = now
            try:
                writer.stdin.close()
            except OSError:
                pass
            if writer.wait(timeout=300):
                said_out.seek(0)
                log.get("camera2").warning("FFmpeg: %s", said_out.read().decode(errors="replace").strip()[-400:])
                raise Problem("The second camera's picture could not be saved.")
        finally:
            for process in (reader, writer):
                if process:
                    if process.poll() is None:
                        process.kill()
                    for pipe in (process.stdin, process.stdout):
                        try:
                            if pipe: pipe.close()
                        except OSError:
                            pass
                    process.wait()
    progress(total, total)
    return decoded if not whole else None


def _fill(stream, view):
    """One whole picture into `view`. The one before stays shown when the file ends inside a picture."""
    data = stream.read(len(view))
    if len(data) < len(view):
        return False
    view[:] = data
    return True
