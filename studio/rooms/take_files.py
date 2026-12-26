"""Project script and take naming shared by Script and Record.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from pathlib import Path
import re
import csv
import hashlib
import io
import json
import os
import subprocess
import tempfile
import shutil
import time
import uuid
from datetime import datetime

from studio.core import atomic, paths
from studio.project.scan import make_stem
from studio.project.store import MAX_STEM
from studio.setup.tools import find_ffmpeg

from . import take_clock, take_repair, voice_tracks

CAPTURES = {"capture.mkv": 0, "capture.wav": 44}      # picture and sound, or sound only: the size without any content


def script_path(project):
    root = Path(project.folder).resolve()
    name = project.data.get("script") or make_stem(project.stem or project.name) + ".txt"
    path = root / name
    if path.resolve().parent != root or path.is_symlink() or path.suffix.lower() != ".txt":
        raise ValueError("Choose a project text file in the video folder.")
    return path


def read_script(project):
    path = script_path(project)
    return path.read_text(encoding="utf-8-sig") if path.exists() else ""


def captured(staged):
    """The recorder's own file in a capture folder, or None."""
    for name, empty in CAPTURES.items():
        file = staged / name
        if file.is_file() and not file.is_symlink() and (not empty or file.stat().st_size > empty):
            return file
    return None


def pending_names(project):
    folder = Path(project.folder) / "takes"
    for staged in folder.glob("*_take_*-*"):
        if staged.is_symlink() or not staged.is_dir():
            continue
        if not captured(staged) and not (staged / "recording.json").exists():
            continue
        try:
            yield pending_name(staged)
        except (OSError, ValueError, AttributeError):
            # A damaged journal must not prevent opening the project.
            match = re.fullmatch(r"(.+_take_\d+)-[\w-]+", staged.name)
            if match:
                yield match[1] + (".wav" if (staged / "capture.wav").is_file() else ".mp4")


def pending_name(staged):
    meta = json.loads((staged / "pending.json").read_text(encoding="utf8"))
    name = meta.get("file") if isinstance(meta, dict) else None
    if not isinstance(name, str) or Path(name).name != name or not re.fullmatch(r"[^/\\:]+_take_\d+\.(?:mp4|wav)", name):
        raise ValueError("Invalid recovery name.")
    return name


def unfinished_captures(folder):
    """Find the same retained originals in the library and the Record room."""
    try:
        for staged in Path(folder, "takes").glob("*_take_*"):
            try:
                if staged.is_symlink() or not staged.is_dir():
                    continue
                file = captured(staged)
                if file and not (staged / "indexed.json").exists():
                    yield file
            except OSError:
                # An unavailable capture should not hide the others.
                continue
    except OSError:
        # The library can still show the project index if takes/ is offline.
        return


def save_script(project, text, *, new_version=False):
    path = script_path(project)
    # Preserve the exact file the editor will look up for every existing take.
    used = {re.sub(r"_take_\d+(?:_bad)?$", "", Path(t["file"]).stem.lower())
            for t in project.takes() + project.sound_takes()}
    used.update(name.rsplit("_take_", 1)[0].lower() for name in pending_names(project))
    if new_version or path.stem.lower() in used:
        base = re.sub(r"_script_v[0-9]+$", "", path.stem)
        version = 2
        while True:
            suffix = f"_script_v{version:03d}"
            path = path.with_name(base[:MAX_STEM-len(suffix)] + suffix + ".txt")
            if not path.exists() and not path.is_symlink() and path.stem.lower() not in used:
                break
            version += 1
    if len(path.stem) > MAX_STEM:
        raise ValueError("Use a shorter script name before recording.")
    backups = path.parent / "_script_backups"
    backups.mkdir(exist_ok=True)
    if backups.is_symlink() or backups.resolve().parent != path.parent:
        raise ValueError("Check the script backup folder.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    with (backups / f"{path.stem}-{stamp}.txt").open("xb") as backup:
        backup.write(path.read_bytes() if path.exists() else text.encode("utf-8"))
        backup.flush()
        os.fsync(backup.fileno())
    atomic.write_bytes(path, text.encode("utf-8"))
    original = project.data.get("script")
    project.data["script"] = path.name
    try:
        project.save()
    except OSError:
        project.data["script"] = original
        raise


def next_take(project, sound_only=False):
    stem = script_path(project).stem
    if len(stem) > MAX_STEM:
        raise ValueError("Script name is too long for the editor.")
    folder = Path(project.folder) / "takes"
    folder.mkdir(exist_ok=True)
    pattern = re.compile(re.escape(stem) + r"_take_(\d+)(?:_BAD)?$", re.I)
    stems = [voice_tracks.take_stem(file) for file in folder.iterdir()]       # a deleted take's extra files keep its number
    stems.extend(Path(name).stem for name in pending_names(project))
    last = max((int(m[1]) for name in stems if (m := pattern.fullmatch(name))), default=0)
    return folder / f"{stem}_take_{last + 1:02d}{'.wav' if sound_only else '.mp4'}"



def prepare(project, sound_only=False):
    target = next_take(project, sound_only)
    staged = Path(tempfile.mkdtemp(prefix=target.stem + "-", dir=target.parent))
    script = read_script(project)
    (staged / "script.txt").write_text(script, encoding="utf8")
    atomic.write_json(staged / "pending.json", {"file": target.name})
    return staged, target, script


def run(*args, limit=120):
    result = subprocess.run(args, capture_output=True, timeout=limit,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace")[-400:] or "Cannot read the recording.")
    return result.stdout


def media_tools(tools=None, chosen=""):
    """Honor an explicit selection. Otherwise check runtime, then the launcher's PATH."""
    configured = (tools or {}).get("ffmpeg") or chosen
    exe, _ = find_ffmpeg(str(configured or ""), "" if configured else paths.ffmpeg_dir())
    if not exe and not configured:
        exe = shutil.which("ffmpeg")
    if exe:
        ff = Path(exe).resolve()
        probe = ff.with_name("ffprobe" + ff.suffix)
        if ff.stem.lower() == "ffmpeg" and ff.is_file() and probe.is_file():
            return str(ff), str(probe)
    if configured:
        raise ValueError("Recording needs ffmpeg and ffprobe together. Check the FFmpeg folder in Settings.")
    if paths.current_system() == paths.MAC:
        raise ValueError("This needs FFmpeg, which the Studio does not supply for a Mac. Choose its folder in Settings, under Advanced.")
    raise ValueError('This needs FFmpeg, one of the Studio\'s parts. Press "Get the parts" at the top, or choose your own FFmpeg '
                     "folder in Settings, under Advanced.")


def space_ok(folder, size):
    # Reserve another copy plus mux overhead and enough space for the log and index.
    return shutil.disk_usage(folder).free >= size + size // 10 + 100_000_000


def validate(file, tools=None, *, manual=False):
    ff, probe = tools or media_tools()
    data = json.loads(run(probe, "-v", "error", "-show_streams", "-of", "json", str(file)))
    streams = {s["codec_type"]: s for s in data["streams"]}
    if not {"video", "audio"} <= streams.keys():
        raise ValueError("Missing picture or sound.")
    video, audio = streams["video"], streams["audio"]
    duration = float(video["duration"])
    offset = float(audio["start_time"]) - float(video["start_time"])
    drift = float(audio["duration"]) - duration
    if duration < 0.3 or min(int(s["nb_frames"]) for s in (audio, video)) < 2:
        raise ValueError("The recording is too short to check.")
    warnings = []
    if abs(offset) > .10 or abs(offset + drift) > .25:
        warnings.append(f"Sound and picture timing differs (start {offset:+.3f}s, end {offset + drift:+.3f}s).")
        if not manual:
            raise ValueError(warnings[0])
    peaks = sound_peaks(ff, file, duration)
    if max(peaks) < -50:
        warnings.append("No audible microphone signal. Check the selected microphone.")
    if warnings and not manual:
        raise ValueError(" ".join(warnings))
    run(ff, "-v", "error", "-xerror", "-i", str(file), "-t", "1", "-f", "null", "-")
    return dict(seconds=duration, audio_offset=offset, end_offset=offset + drift,
                peak_db=max(-120, max(peaks)), quiet_end=len(peaks) >= 4 and max(peaks[-4:]) < -50,
                unverified=manual, capture_warnings=warnings)


def validate_sound(file, tools, *, manual=False):
    ff, probe = tools
    data = json.loads(run(probe, "-v", "error", "-select_streams", "a:0", "-show_streams", "-of", "json", str(file)))
    if not data.get("streams"):
        raise ValueError("Missing sound.")
    seconds = float(data["streams"][0].get("duration") or 0)
    if seconds < .3:
        raise ValueError("The recording is too short to check.")
    peaks = sound_peaks(ff, file, seconds)
    warnings = [] if max(peaks) >= -50 else ["No audible microphone signal. Check the selected microphone."]
    if warnings and not manual:
        raise ValueError(warnings[0])
    return dict(seconds=seconds, peak_db=max(-120, max(peaks)), quiet_end=len(peaks) >= 4 and max(peaks[-4:]) < -50,
                unverified=manual, capture_warnings=warnings)


def sound_peaks(ff, file, seconds=0):
    """The loudest sample of each second. Sound is decoded throughout: a stream header says nothing about silence."""
    stats = run(ff, "-v", "error", "-xerror", "-i", str(file), "-vn", "-af",
                "asetnsamples=n=48000:p=0,astats=metadata=1:reset=1,"
                "ametadata=print:key=lavfi.astats.Overall.Peak_level:file=-", "-f", "null", "-", limit=300 + seconds)
    peaks = [float(p) for p in re.findall(rb"Peak_level=([0-9.inf-]+)", stats)]
    if not peaks:
        raise ValueError("Could not measure the microphone signal.")
    return peaks


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def told(data, timing):
    """What happened when, in seconds of the finished take: where the words start, the markers, and each row of the script."""
    events = data["events"]
    begun = next((e[1] for e in events if e[0] == "record"), None)

    def at(ns):
        exact = take_clock.seconds(timing, ns)
        return round(exact if exact is not None else max(0, ns - begun) / 1e9 if begun is not None else 0.0, 3)

    out = dict(markers=[at(e[1]) for e in events if e[0] == "marker"],
               cues=[[at(e[1]), e[2]] for e in events if e[0] == "cue" and len(e) > 2])
    starts = [at(e[1]) for e in events if e[0] == "text"]
    if starts:
        out["text_starts"] = starts[0]
    return out


def finish(staged, target, details, tools=None):
    """Never expose an unfinished file to the scanner or replace an existing take."""
    tools = tools or media_tools()
    source = captured(staged)
    if source is None:
        raise ValueError("Recording file is missing.")
    if not space_ok(staged, source.stat().st_size):
        raise ValueError("Free space for a second copy of this recording, then try recovery.")
    sound_only = target.suffix == ".wav"
    for old in staged.glob("checked-*"):        # what an earlier try left behind
        old.unlink(missing_ok=True)
    movie = staged / ("checked-" + uuid.uuid4().hex + target.suffix)
    try:
        return _finish(staged, target, details, tools, source, movie, sound_only)
    except BaseException:
        movie.unlink(missing_ok=True)
        raise


def _finish(staged, target, details, tools, source, movie, sound_only):
    ff = tools[0]
    manual, clock = details.get("manual"), staged / "clock.jsonl"
    data = take_clock.ClockLog.read(clock)
    if sound_only:
        timing = take_clock.sound_only(data, *take_repair.probe_sound(source, tools))
        atomic.write_json(staged / "timing.json", timing)
        run(ff, "-v", "error", "-n", "-i", str(source), "-map", "0:a:0", "-c", "copy", str(movie))
        checks = validate_sound(movie, tools, manual=bool(manual))
    elif clock.is_file():
        pictures, samples, rate, _ = take_repair.probe(source, tools)
        timing = take_clock.analyse(data, pictures, samples, rate)
        atomic.write_json(staged / "timing.json", timing)
        saved = take_repair.save(source, movie, timing, tools)
        details = dict(details, timing_repaired=saved["repaired"], frame_rate=timing["picture"]["rate"])
    else:                                       # a recording from before the Studio kept times
        timing = None
        take_repair.save(source, movie, None, tools)
    if not sound_only:
        checks = validate(movie, tools, manual=True) if manual else validate(movie, tools)
    if timing:
        details = {**details, **told(data, timing), "timing_notes": timing["problems"],
                   "marked_bad": sum(e[0] == "bad" for e in data["events"]) % 2 == 1}
    info = {**details, **checks, "source": "teleprompter", "file": target.name}
    info["movie_sha256"] = fingerprint(movie)
    atomic.write_json(staged / "recording.json", info)
    if os.name == "nt":
        # Windows rename fails if the destination exists, including on synced folders.
        for wait in (.05, .1, .2, .4, .8, 1.6, 0):
            try:
                movie.rename(target)
                break
            except PermissionError:             # a virus scanner looks at the new file for a moment
                if not wait or target.exists():
                    raise
                time.sleep(wait)
    else:
        os.link(movie, target)
        movie.unlink()
    follow(staged, target, info)
    return info


def follow(staged, target, info):
    problem = voice_tracks.follow(staged, target)
    if problem:
        info["voice_note"] = problem


def follow_again(project):
    """When a project is opened: extra recordings that another program held are moved to their take now."""
    moved = False
    for take in project.takes() + project.sound_takes():
        if not (take.get("voice_note") and take.get("recording")):
            continue
        staged = Path(project.path(take["recording"])).parent
        if voice_tracks.follow(staged, project.path(take["file"]), patient=False):
            continue
        del take["voice_note"]
        moved = True
    if moved:
        project.save()


def recover(staged, tools, manual=False):
    from PySide6.QtCore import QLockFile
    if staged.is_symlink() or staged.resolve().parent != staged.parent.resolve():
        raise ValueError("Recovery folder is outside this project.")
    lock = QLockFile(str(staged / "capture.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        raise ValueError("This recording is still being finalized. Try again later.")
    try:
        return _recover(staged, tools, manual)
    finally:
        lock.unlock()


def _recover(staged, tools, manual):
    """Recheck an interrupted capture without replacing another take or changing its script."""
    if staged.is_symlink() or staged.resolve().parent != staged.parent.resolve():
        raise ValueError("Recovery folder is outside this project.")
    source = captured(staged)
    if source is None:
        raise ValueError("Recording file is missing.")
    try:
        name = pending_name(staged)
    except (OSError, ValueError):
        match = re.fullmatch(r"(.+_take_\d+)-[\w-]+", staged.name)
        if not match:
            raise ValueError("Recovery name unavailable.")
        name = match[1] + (".wav" if source.suffix == ".wav" else ".mp4")
    target = staged.parent / name
    script = staged.parent.parent / (target.stem.rsplit("_take_", 1)[0] + ".txt")
    original = (staged / "script.txt").read_text(encoding="utf8")
    if (script.read_text(encoding="utf-8-sig") if script.exists() else "") != original:
        raise ValueError("The script changed. Restore the matching script before recovery.")
    if target.exists():
        saved = staged / "recording.json"
        if target.is_symlink() or not saved.is_file():
            raise ValueError("Another take already uses this number.")
        info = json.loads(saved.read_text(encoding="utf8"))
        if info.get("file") != name or info.get("movie_sha256") != fingerprint(target):
            raise ValueError("Another take already uses this number. Both files retained.")
        check = validate_sound if target.suffix == ".wav" else validate
        if manual or info.get("unverified"):
            info.update(check(target, tools, manual=True), recovered=True)
        else:
            info.update(check(target, tools), recovered=True)
        follow(staged, target, info)
        return target, info
    saved, origin = atomic.read_json_or_bak(staged / "prompt.json", {})
    if not isinstance(saved, dict):
        saved = {}
    details = {key: saved[key] for key in ("read_percent", "events", "prompt", "ended_early") if key in saved}
    counts = saved.get("cue_word_counts")
    if isinstance(counts, list) and all(type(n) is int and n > 0 for n in counts):
        details["cue_word_counts"] = counts
    details.setdefault("read_percent", 0)
    details.update(recovered=True, manual=manual, prompt_origin=origin)
    return target, finish(staged, target, details, tools)


LOG_COLUMNS = "take,file,saved_at,video_seconds,text_starts_at_seconds,read_percent,flag,markers_seconds".split(",")


def _log_rows(log):
    if not log.exists():
        return []
    # Text first: a row that Excel saved with other line ends must not be lost.
    return list(csv.DictReader(io.StringIO(log.read_bytes().decode("utf-8-sig"), newline="")))


def _log(target, info):
    """One line in the list of takes. It is a copy to read, and no reason to lose a take: Excel may hold it open."""
    log = target.parent / "takes_log.csv"
    if any(entry.get("file") == target.name for entry in _log_rows(log)):
        return
    row = io.StringIO(newline="")
    writer = csv.writer(row)
    old = log.read_bytes() if log.exists() else b""
    if not old:
        writer.writerow(LOG_COLUMNS)
    elif not old.endswith((b"\n", b"\r")):
        old += b"\r\n"
    writer.writerow([int(target.stem.rsplit("_", 1)[1]), target.name, datetime.now().isoformat(timespec="seconds"),
                     round(info["seconds"], 3), round(info.get("text_starts") or 0, 2), info["read_percent"],
                     "BAD" if info.get("marked_bad") else "UNVERIFIED" if info.get("unverified") else "",
                     " ".join("%.1f" % m for m in info.get("markers") or ())])
    atomic.write_bytes(log, old + row.getvalue().encode("utf8"))


def register(project, target, staged, info):
    project.refresh()
    rel, bad = project.rel(str(target)), bool(info.get("marked_bad"))
    take = next(t for t in project.takes() + project.sound_takes() if t["file"] == rel)
    kept = {key: value for key, value in info.items() if key not in ("cues", "marked_bad")}    # cues: long, and in recording.json
    take.update(kept, file=rel, recording=project.rel(str(staged / "recording.json")), flag="BAD" if bad else take.get("flag", ""))
    if bad:
        take["marked_bad"] = True
    if target.suffix == ".wav":
        project.save()
    else:
        if len(project.takes()) == 1:
            project.data["source"] = "teleprompter"
        project.choose_take(rel) if not bad else project.save()
    # Retain the original and snapshot even after successful recovery.
    atomic.write_json(staged / "indexed.json", {"file": rel})
    try:
        _log(target, info)
    except (OSError, UnicodeError, csv.Error):
        info["log_problem"] = "The list takes_log.csv could not be written. Is it open in another program?"
    return rel


def mark_bad(project, rel, bad):
    """A mark that can be taken back. The recording keeps its name."""
    project.mark_take(rel, bad)
    log = Path(project.path(rel)).parent / "takes_log.csv"
    try:
        rows, name = _log_rows(log), Path(rel).name
        if not any(r.get("file") == name for r in rows):
            return
        unverified = any(t["file"] == rel and t.get("unverified") for t in project.takes() + project.sound_takes())
        columns = [c for c in rows[0] if c]     # an older list has other columns
        text = io.StringIO(newline="")
        writer = csv.DictWriter(text, columns + [c for c in LOG_COLUMNS if c not in columns], extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            if r.get("file") == name:
                r["flag"] = "BAD" if bad else "UNVERIFIED" if unverified else ""
            writer.writerow(r)
        atomic.write_bytes(log, text.getvalue().encode("utf8"))
    except (OSError, UnicodeError, csv.Error):
        pass                                    # the project holds the mark. The list is only a copy to read
