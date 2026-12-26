"""Is the sound of a saved take usable? Its level, distortion and shape, and one sentence about them. No Qt in here.

The limits are the ones of the first Teleprompter's review card. ffmpeg hands the sound over piece by piece, so an hour
takes no more memory than a minute. SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
import math
from pathlib import Path
import subprocess
import tempfile

import numpy as np

GATE = 10 ** (-45 / 10)                     # power: a 50 ms piece above it counts as speech
CLIP = .999
PIECES = 50                                 # points of the shape kept from each 50 ms
FAILED = "Could not check the sound: "


class Stop:
    """Call it to end a measurement early, for example because the file is needed for something else."""

    def __init__(self):
        self.asked, self.proc = False, None

    def __call__(self):
        self.asked = True
        if self.proc: self.proc.kill()

    def start(self, args, errors):
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.proc = proc
        if self.asked: proc.kill()
        return proc


def _db(power):
    return round(10 * math.log10(power), 1) if power > 1e-12 else -120.0


def _number(text):
    try: value = float(text)
    except (TypeError, ValueError): return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def _said(errors):
    errors.seek(0)
    lines = errors.read().decode(errors="replace").strip().splitlines()
    return lines[-1][-300:] if lines else "FFmpeg could not read the file."


def _run(stop, args, read):
    """Run one program and let read(stdout) take what it says. Never leaves it running."""
    with tempfile.TemporaryFile() as errors:
        with stop.start(args, errors) as proc:
            try: found = read(proc.stdout)
            except BaseException:
                proc.kill()
                raise
        if stop.asked: raise ValueError("The check was stopped.")
        if proc.returncode: raise ValueError(_said(errors))
        return found


def _measure(file, tools, bins, stop):
    ffmpeg, ffprobe = tools
    file = Path(file).absolute()
    if not file.is_file(): raise ValueError("The file is gone.")
    facts = json.loads(_run(stop, [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                                   "stream=channels,sample_rate:format=duration", "-of", "json", str(file)], lambda out: out.read()))
    sound = (facts.get("streams") or [{}])[0]
    channels, rate = int(sound.get("channels") or 0), int(sound.get("sample_rate") or 0)
    if channels < 1 or rate < 1000: raise ValueError("The recording has no sound track.")
    window = rate // 20
    cuts = np.arange(PIECES) * window // PIECES
    shape, total = [], dict(frames=0, peak=0.0, clipped=0, windows=0, loud=0, power=0.0)

    def read(out):
        while True:
            data = out.read(window * 20 * channels * 2)         # one second
            n = len(data) // (2 * channels)
            if not n: return
            block = np.frombuffer(data, "<i2", n * channels).reshape(n, channels).astype(np.float32) / 32768
            total["frames"] += n
            total["clipped"] += int((np.abs(block) >= CLIP).any(axis=1).sum())       # one channel can clip alone
            mono = block.mean(axis=1)
            whole = n // window
            power = (mono[:whole * window].reshape(whole, window).astype(np.float64) ** 2).mean(axis=1)
            loud = power[power > GATE]
            total["windows"] += whole; total["loud"] += len(loud); total["power"] += float(loud.sum())
            size = np.zeros(-(-n // window) * window, np.float32)
            size[:n] = np.abs(mono)
            total["peak"] = max(total["peak"], float(size.max()))
            shape.append(np.maximum.reduceat(size.reshape(-1, window), cuts, axis=1).ravel())

    # A pause at the start or a gap in the sound track becomes silence, so the shape stays in step with the picture.
    _run(stop, [ffmpeg, "-nostdin", "-v", "error", "-i", str(file), "-map", "0:a:0", "-vn", "-af", "aresample=async=1:first_pts=0",
                "-ar", str(rate), "-ac", str(channels), "-c:a", "pcm_s16le", "-f", "s16le", "-"], read)
    if not total["frames"]: raise ValueError("The sound track is empty.")
    heard = total["frames"] / rate
    seconds = max(heard, _number((facts.get("format") or {}).get("duration")))
    shape = np.concatenate(shape)
    # The bars cover the whole recording, also when its sound ends before the picture does.
    at = (np.arange(bins + 1) * (seconds * rate / window * PIECES) / bins).astype(np.int64)
    envelope = [round(float(shape[a:max(a + 1, b)].max()), 3) if a < len(shape) else 0.0 for a, b in zip(at[:-1], at[1:])]
    return dict(seconds=round(seconds, 3), peak_db=_db(total["peak"] ** 2),
                speech_db=_db(total["power"] / total["loud"]) if total["loud"] else -120.0,
                speech_share=round(total["loud"] / total["windows"], 3) if total["windows"] else 0.0,
                clipped=total["clipped"], envelope=envelope)


def judge(m):
    """(grade, sentence): 0 good, 1 worth a look, 2 unusable."""
    if m["peak_db"] < -50 or m["speech_share"] < .02:
        return 2, ('Silent. The microphone picked up nothing. Choose the right one in the Mic list of the Record window, '
                   'press "Check microphone", then record again.')
    if m["clipped"] >= 100:
        return 1, ('Too loud in places: the sound distorts (%d clipped samples). Move back a little, or turn the microphone down '
                   'and press "Check microphone" before the next take.' % m["clipped"])
    if m["speech_db"] < -38:
        return 1, "Quiet: your voice sits at %.0f dB. It can be made louder, but moving closer to the microphone sounds cleaner." % m["speech_db"]
    extra = ""
    if m["clipped"]:
        extra = " %d sample%s touched the top, which you cannot hear." % (m["clipped"], "" if m["clipped"] == 1 else "s")
    return 0, "Good level: voice %.0f dB, peaks %.0f dB.%s" % (m["speech_db"], m["peak_db"], extra)


def measure_take(file, tools, bins=1200, stop=None):
    """Measure a take with tools = (ffmpeg, ffprobe). Never raises: what went wrong is the verdict, with an empty envelope."""
    try:
        found = _measure(file, tools, bins, stop or Stop())
        found["grade"], found["verdict"] = judge(found)
        return found
    except Exception as exc:
        return dict(seconds=0.0, peak_db=-120.0, speech_db=-120.0, speech_share=0.0, clipped=0, envelope=[],
                    grade=1, verdict=FAILED + (str(exc) or exc.__class__.__name__))
