"""Write the finished movie from a recording: the picture is copied, and the sound is put where it was heard.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from fractions import Fraction
from pathlib import Path
import json
import subprocess
import tempfile
import threading
import time

import numpy as np

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FADE = .005             # a cut into silence clicks without it
AGREE = .05
AAC = ("-c:a", "aac", "-b:a", "256k", "-ar", "48000")


class Cancelled(ValueError):
    pass


def _limit(seconds):
    # A one hour take on a slow or synced disk still finishes, and a stuck program does not wait forever.
    return 300 + max(0, seconds or 0)


def _wait(done, limit, cancel):
    """Ask done(wait) until it is, the person cancels or time is up."""
    end = time.monotonic() + limit
    while True:
        if cancel and cancel():                 # asked first, so that a step quicker than the wait hears it too
            raise Cancelled("Saving was cancelled. The original recording is kept.")
        if done(.1):
            return
        if time.monotonic() > end:
            raise ValueError("FFmpeg took too long with this recording. The original recording is kept.")


def _failed(errors, fallback):
    errors.seek(0)
    return ValueError(errors.read().decode(errors="replace").strip()[-400:] or fallback)


def _run(args, limit=600, cancel=None):
    # Files instead of pipes: neither a long answer nor many warnings can block the program.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([str(a) for a in args], stdin=subprocess.DEVNULL, stdout=out, stderr=errors,
                                   creationflags=HIDDEN)

        def done(wait):
            try:
                process.wait(wait)
            except subprocess.TimeoutExpired:
                return False
            return True
        try:
            _wait(done, limit, cancel)
        finally:
            _end(process)
        if process.returncode:
            raise _failed(errors, "Cannot read the recording.")
        out.seek(0)
        return out.read()


def _end(process):
    if process.poll() is None:
        process.kill()
    process.wait()


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _look(file, tools, cancel=None):
    """Everything the packets say. Neither picture nor sound is decoded."""
    text = _run([tools[1], "-v", "error", "-show_entries",
                 "packet=stream_index,pts_time,dts_time,duration_time:"
                 "stream=index,codec_type,codec_name,sample_rate,channels,initial_padding:format=start_time",
                 "-of", "compact", file], 1800, cancel).decode(errors="replace")
    streams, times, start = {}, {}, 0.0
    for line in text.splitlines():
        kind, *fields = line.strip().split("|")
        row = dict(f.split("=", 1) for f in fields if "=" in f)
        if kind == "packet":
            at = _number(row.get("pts_time"))
            at = _number(row.get("dts_time")) if at is None else at
            times.setdefault(row.get("stream_index"), []).append((at, _number(row.get("duration_time")) or 0.0))
        elif kind == "stream":
            streams.setdefault(row.get("codec_type"), row)
        elif kind == "format":
            start = _number(row.get("start_time")) or 0.0
    video, audio = streams.get("video"), streams.get("audio")
    if not video or not audio:
        raise ValueError("Missing picture or sound.")
    pictures = [p for p in times.get(video["index"], []) if p[0] is not None]
    blocks = times.get(audio["index"], [])
    if not pictures or not blocks:
        raise ValueError("The recording has no picture or no sound in it.")
    pictures.sort()
    rate = int(audio["sample_rate"])
    padding = int(_number(audio.get("initial_padding")) or 0)
    heard = [b for b in blocks if b[0] is not None]
    if audio["codec_name"] == "aac":
        # Qt's own AAC times jump by a second at the start. Every packet holds 1024 samples.
        samples = len(blocks) * 1024 - padding
    elif heard:
        # Qt notes the length of a block in the wrong unit, 1.024 s for 1024 samples, and FFmpeg 9 repeats that.
        # The blocks are all alike, so the last one is as long as the way from one to the next.
        span, last = heard[-1][0] - heard[0][0], heard[-1][1]
        if len(heard) > 1 and span > 0:
            last = min(last, span / (len(heard) - 1)) if last else span / (len(heard) - 1)
        samples = round((span + last) * rate)
    else:
        samples = 0
    return dict(video=[p[0] for p in pictures], picture_end=max(sum(p) for p in pictures),
                samples=max(0, samples), rate=rate, channels=int(audio["channels"]), codec=audio["codec_name"],
                padding=padding, first_block=heard[0][0] if heard else 0.0, index=audio["index"], start=start)


def probe(file, tools):
    """(video packet times in order, samples of sound, samples per second, channels)"""
    found = _look(file, tools)
    return found["video"], found["samples"], found["rate"], found["channels"]


def _priming(source, found, tools):
    """Samples that the AAC encoder put first. Some FFmpeg versions remove them while decoding, others do not."""
    if not found["padding"]:
        return 0
    text = _run([tools[1], "-v", "error", "-select_streams", found["index"], "-read_intervals", "%+#2",
                 "-show_entries", "frame=pts_time", "-of", "csv=p=0", source]).decode(errors="replace")
    first = next((n for n in (_number(line.strip(", \r")) for line in text.splitlines()) if n is not None), None)
    gone = 0 if first is None else round((first - found["first_block"]) * found["rate"])
    return 0 if gone > found["padding"] / 2 else found["padding"]


def _pieces(timing, samples, rate, length):
    """(resampling ratio, [[first sample, end sample, place in the movie], ...]) in samples after resampling."""
    stretch = Fraction(1 / (1 + timing["drift_ppm"] / 1e6)).limit_denominator(100000)
    pieces, begin, at = [], 0, timing["start_offset"]
    for gap in [*timing["gaps"], None]:
        end = min(samples, gap["at_sample"]) if gap else samples
        a, b = round(begin * stretch), round(end * stretch)
        place = round(at * rate) + a
        # Only what falls inside the picture is kept.
        cut = max(0, -place)
        a, place = a + cut, place + cut
        b = min(b, a + length - place)
        if b > a:
            pieces.append([a, b, place])
        if gap:
            begin, at = max(begin, end), at + gap["seconds"]
    return stretch, pieces


def _faded(block, at, piece, fade):
    """`block` begins at sample `at` of the sound. Fade it near the edges of its piece."""
    a, b, _ = piece
    if at < a + fade or at + len(block) > b - fade:
        n = np.arange(at, at + len(block))
        gain = np.minimum(1, np.minimum(n - a + 1, b - n) / fade).clip(0)
        block = block * gain[:, None].astype(np.float32)
    return block


def _pump(read, write, pieces, length, channels, drop, fade):
    """Move the sound across in small blocks, so that an hour needs no more memory than a second."""
    width, size = 4 * channels, 1 << 16
    done, at, rest = 0, -drop, b""

    def quiet(until):
        nonlocal done
        while done < until:
            n = min(size, until - done)
            write(bytes(n * width))
            done += n
    pieces = list(pieces)
    while data := read(size * width):
        data = rest + data
        whole = len(data) // width
        rest = data[whole * width:]
        block = np.frombuffer(data, dtype="<f4", count=whole * channels).reshape(whole, channels)
        while pieces:
            a, b, place = piece = pieces[0]
            low, high = max(a, at), min(b, at + whole)
            if high > low:
                quiet(place + low - a)
                write(_faded(block[low - at:high - at], low, piece, fade).astype("<f4").tobytes())
                done += high - low
            if b > at + whole:
                break
            pieces.pop(0)
        at += whole         # with nothing left to keep, the reader is still emptied so that it can end well
    quiet(length)


def _repair(source, movie, timing, tools, found, length, cancel):
    ff, rate, channels = tools[0], found["rate"], found["channels"]
    samples = found["samples"]
    total = max(1, round(length * rate))
    stretch, pieces = _pieces(timing, samples, rate, total)
    drop = _priming(source, found, tools)
    read = [ff, "-nostdin", "-v", "error", "-xerror", "-i", source, "-map", "0:a:0", "-vn"]
    if stretch != 1:
        # Two made-up rates carry the exact ratio: a real rate in whole hertz is 20 ppm coarse.
        k = max(1, -(-rate // min(stretch.numerator, stretch.denominator)))
        read += ["-af", f"asetrate={stretch.denominator * k},aresample={stretch.numerator * k}"]
        drop = round(drop * stretch)
    read += ["-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
    # FFmpeg counts time from the file's earliest packet. The movie begins with the first picture instead.
    write = [ff, "-nostdin", "-v", "error", "-xerror", "-n", "-itsoffset", f"{found['start'] - found['video'][0]:.6f}",
             "-i", source, "-f", "f32le", "-ar", rate, "-ac", channels, "-i", "pipe:0",
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *AAC, "-movflags", "+faststart", movie]
    with tempfile.TemporaryFile() as heard, tempfile.TemporaryFile() as written:
        reader = subprocess.Popen(list(map(str, read)), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=heard, creationflags=HIDDEN)
        writer = None
        problem = []
        try:
            writer = subprocess.Popen(list(map(str, write)), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                      stderr=written, creationflags=HIDDEN)

            def work():
                try:
                    _pump(reader.stdout.read, writer.stdin.write, pieces, total, channels, drop,
                          max(1, round(FADE * rate)))
                    # A broken reader must not end as a movie with silence in it.
                    if reader.wait():
                        writer.kill()
                    writer.stdin.close()
                    writer.wait()
                except Exception as exc:
                    problem.append(exc)
                    for process in (reader, writer):
                        process.kill()
            pump = threading.Thread(target=work, daemon=True)
            pump.start()

            def done(wait):
                pump.join(wait)
                return not pump.is_alive()
            try:
                _wait(done, _limit(length), cancel)
            except ValueError:
                for process in (reader, writer):
                    process.kill()
                pump.join(10)
                raise
        finally:
            for process in (reader, writer):
                if process:
                    _end(process)
            reader.stdout.close()
            if writer:
                try:
                    writer.stdin.close()
                except OSError:
                    pass
        if writer.returncode and written.seek(0, 2):
            raise _failed(written, "")
        if reader.returncode:
            raise _failed(heard, "Cannot read the sound of the recording.")
        if writer.returncode or problem:
            raise _failed(written, str(problem[0]) if problem else "Cannot write the finished movie.")


def measure(movie, tools, cancel=None):
    """Where picture and sound really begin and end in a finished movie, in seconds. The sound is decoded."""
    found = _look(movie, tools, cancel)
    with tempfile.TemporaryDirectory() as folder:
        # The hash reads every sample without keeping any. framecrc lists each decoded block and its place.
        listed = Path(folder, "sound.txt")
        _run([tools[0], "-nostdin", "-v", "error", "-xerror", "-copyts", "-i", movie, "-map", "0:a:0", "-vn",
              "-c:a", "pcm_s16le", "-f", "framecrc", listed], _limit(found["picture_end"]), cancel)
        first = last = None
        base = Fraction(1, found["rate"])
        with listed.open(encoding="utf8", errors="replace") as lines:
            for line in lines:
                if line.startswith("#tb"):
                    base = Fraction(line.split(":")[1].strip())
                elif not line.startswith("#"):
                    parts = line.split(",")
                    at = int(parts[2])
                    first = at if first is None else first
                    last = at + int(parts[3])
    if first is None:
        raise ValueError("The finished movie has no sound in it.")
    # Whatever lies before zero is the encoder's lead-in, which the movie tells players to skip.
    begin, end = max(0.0, float(first * base)), float(last * base)
    return dict(picture_start=round(found["video"][0], 4), picture_end=round(found["picture_end"], 4),
                sound_start=round(begin, 4), sound_end=round(end, 4),
                start_difference=round(begin - found["video"][0], 4),
                end_difference=round(end - found["picture_end"], 4), video=found["video"])


def save(source, movie, timing, tools, cancel=None):
    """Write `movie` (.mp4, not there yet) and return what was measured in it. The source is only read.

    Raises ValueError with a sentence for the person, and Cancelled when `cancel()` said so. A failed movie is removed.
    """
    source, movie = Path(source), Path(movie)
    if movie.exists():
        raise ValueError("The finished movie is already there, so it was not written again.")
    timing = timing or {}
    fix = bool(timing.get("usable") and timing.get("needs_repair"))
    found = _look(source, tools, cancel)
    pictures = found["video"]
    length = max(timing.get("seconds") or 0, pictures[-1] - pictures[0])
    try:
        if fix:
            _repair(source, movie, timing, tools, found, length, cancel)
        else:
            sound = ("-c:a", "copy") if found["codec"] == "aac" else AAC
            _run([tools[0], "-nostdin", "-v", "error", "-xerror", "-n", "-i", source, "-map", "0:v:0",
                  "-map", "0:a:0", "-c:v", "copy", *sound, "-movflags", "+faststart", movie], _limit(length), cancel)
        result = measure(movie, tools, cancel)
        now = result.pop("video")
        # A crash cuts the last picture in half, and FFmpeg leaves that one out.
        if not 0 <= len(pictures) - len(now) <= 1 or max(
                abs((a - now[0]) - (b - pictures[0])) for a, b in zip(now, pictures)) > .002:
            raise ValueError("The picture did not come across unchanged. The original recording is kept.")
        # The movie does not say how long its last picture stays, so the sound's end is held against the length asked for.
        if fix and (max(abs(result["start_difference"]), abs(result["sound_end"] - now[0] - length)) > AGREE
                    or length - (now[-1] - now[0]) > .5):
            raise ValueError("Picture and sound still do not agree after the repair. The original recording is kept.")
    except BaseException:
        movie.unlink(missing_ok=True)
        raise
    return dict(repaired=fix, **result)


def probe_sound(file, tools):
    """(samples, rate) of a sound-only recording."""
    got = json.loads(_run([tools[1], "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,duration_ts",
                           "-of", "json", str(file)]))
    stream = (got.get("streams") or [{}])[0]
    if not stream.get("sample_rate"):
        raise ValueError("Missing sound.")
    return int(stream.get("duration_ts") or 0), int(stream["sample_rate"])
