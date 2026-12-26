"""Put a look on a take, without Blender. SPDX-License-Identifier: GPL-3.0-or-later

    python grade.py --take take.mp4 --look look.json --out <folder> [--only 1.5-20,31-40] [--tweak Name=value,...]
                    [--gain r,g,b] [--contrast c,r,g,b] [--sat 0.8] [--no-blur] [--rate 30000/1001]
                    [--matte rvm.onnx [--engine-python <the Python with the depth model>]]
                    [--face face.json [--beauty 0-100] [--glamour] [--fill]]

Writes <folder>/<take>_graded.mp4. The options, the names and the frame counting are those of
engines/takeeditor/grade_take.py, which older versions keep using. The darkened corners are left out: they belong on the
finished shot, and edit_take.py puts them there.

The result has a constant rate (--rate, or the take's own). Each frame shows what the camera saw at that time, so a camera
that does not keep an even rate keeps its timing.

Lines: "GRADE <n> / <total>" while it works, "GRADE note: ..." for the person, and last "GRADE wrote ..." or, with exit
code 1, one sentence that says what is wrong. FFmpeg's own words go to the error stream, for the log.
"""
import argparse
from collections import deque
from fractions import Fraction
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import shutil
import subprocess
import sys
from threading import Event, Thread
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import cv2 as cv
import numpy as np

from studio.jobs import grade_timing
from studio.look import parts, spec
from studio.look.chain import Chain

_HIDDEN = dict(creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
WAITING = 48 << 20                          # bytes of pictures waiting between two steps: 7 frames of 1080p, 1 of 4K
LITTLE_ROOM = 64 << 20                      # less than this left on the disk: that is why FFmpeg stopped
NO_BLUR = "note: The background stays sharp, because the part that finds the person did not work on this computer."
# FFmpeg's names for how a recording stores its colors -> its scaler's names
MATRICES = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "bt470", "fcc": "fcc", "smpte240m": "smpte240m",
            "bt2020nc": "bt2020", "bt2020c": "bt2020"}


class Problem(Exception):
    """The look cannot be put on. The text is for the person."""


AGAIN = object()                                             # the same picture as the one before


def programs():
    ff = shutil.which(os.environ.get("TAKEEDITOR_FFMPEG") or "ffmpeg")
    if not ff: raise Problem("FFmpeg is needed for picture styles. Get the Studio's parts, or choose the FFmpeg folder in Settings, under Advanced.")
    ff = Path(ff).resolve()
    return str(ff), str(ff.with_name("ffprobe" + ff.suffix))


def facts(take, probe):
    """(width, height) as shown, the rate and the seconds the file gives, and FFmpeg's name for how its colors are stored."""
    try:
        raw = subprocess.check_output([probe, "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=width,height,r_frame_rate,avg_frame_rate,duration,color_space:stream_side_data=rotation:format=duration", "-of", "json", str(take)], **_HIDDEN)
        data = json.loads(raw)
        s = data["streams"][0]
        w, h = int(s["width"]), int(s["height"])
        turn = next((round(abs(float(d["rotation"]))) for d in s.get("side_data_list", []) if "rotation" in d), 0)
        if turn % 180 == 90: w, h = h, w                 # FFmpeg turns the picture upright when it reads it
        rate = Fraction(s["r_frame_rate"])
        if not 1 <= rate <= 240: rate = Fraction(s["avg_frame_rate"])      # some phones give 90000 here
        seconds = float(s.get("duration") or data["format"]["duration"])
    except (subprocess.CalledProcessError, OSError, LookupError, ValueError, ZeroDivisionError) as problem:
        raise Problem("The recording %s has no picture that can be read." % Path(take).name) from problem
    return w, h, rate, seconds, s.get("color_space")


def stretches(text, fps):
    """grade_take.py's rule for --only: frames counted from 1; stretches that touch are one."""
    if not text: return None
    out = []
    for a, b in sorted((int(float(p.split("-")[0]) * fps), int(float(p.split("-")[1]) * fps) + 2)
                       for p in text.split(",") if "-" in p):
        if out and a <= out[-1][1] + 3: out[-1][1] = max(out[-1][1], b)
        else: out.append([a, b])
    return out


class _Step(Thread):
    """Runs `work` over what comes in, in order. An error is handed on and raised by whoever reads the end. Nobody waits
    for a step that has ended: once `stop` is set, every step lets go."""

    def __init__(self, source, work, stop, ahead):
        super().__init__(daemon=True)
        self.source, self.work, self.stop, self.out = source, work, stop, Queue(ahead)
        self.start()

    def _put(self, item):
        while not self.stop.is_set():
            try: self.out.put(item, timeout=.2)
            except Full: continue
            return True
        return False

    def run(self):
        end = None
        try:
            for item in self.source:
                if not self._put(self.work(item)): return
        except BaseException as problem:
            end = problem
        self._put(end)

    def __iter__(self):
        while not self.stop.is_set():
            try: item = self.out.get(timeout=.2)
            except Empty: continue
            if item is None: return
            if isinstance(item, BaseException): raise item
            yield item


class _Program:
    """One FFmpeg. What it complains about goes to the error stream, and its last words are kept."""

    def __init__(self, command, **pipes):
        self.p = subprocess.Popen(command, stderr=subprocess.PIPE, bufsize=0, **pipes, **_HIDDEN)
        self.words = deque(maxlen=20)
        self.listener = Thread(target=self._listen, daemon=True)
        self.listener.start()

    def _listen(self):
        said = 0
        for raw in iter(self.p.stderr.readline, b""):
            text = raw.decode("utf-8", "replace").rstrip()
            self.words.append(text)
            said += 1
            if said <= 40: print(text, file=sys.stderr, flush=True)       # a damaged recording can complain about every frame

    def end(self):
        code = self.p.wait()
        self.listener.join(5)
        return code

    def kill(self):
        try: self.p.kill()
        except OSError: pass


def _send(pipe, image):
    view = memoryview(np.ascontiguousarray(image)).cast("B")
    while view: view = view[pipe.write(view):]


def _why(sink, folder):
    """The sentence for a graded video that could not be written."""
    full = any("No space left" in t for t in sink.words)
    try: full = full or shutil.disk_usage(folder).free < LITTLE_ROOM
    except OSError: pass
    if full: return "The disk is full, so the picture style could not be put on. Make some room and try again."
    return "The video with the picture style could not be written. The details are in the log."


def _measure_room(take, spans, rate, own, person, python, say):
    """room.Room: how far away the things behind the person are. None: everything there is equally soft."""
    from studio.look import room
    if not python or not hasattr(room, "measure"): return None
    start = lambda argv: subprocess.Popen([python, "-u", *argv], stdin=subprocess.PIPE, stdout=subprocess.PIPE, **_HIDDEN)
    # it counts at the file's own rate, the picture here at the edit's
    moved = lambda k, by: round((k - 1) * by) + 1
    found = room.measure(take, spans and [(moved(a, own / rate), moved(b, own / rate)) for a, b in spans], person, start, say=say)
    return found if own == rate else room.Room([(moved(k, rate / own), depth) for k, depth in found.keys])


def grade(take, look, out, only=None, tweak=None, gain=None, blues=None, matte=None, face=None, rate=None, limit=0,
          say=print, encoder=None, python=None, contrast=None):
    """matte, face: see chain.py. contrast: see spec.tone. rate: frames a second of the result. limit: stop after so many frames (for measuring).
    python: the engine's Python, which has the depth model. Returns the number of frames."""
    ff, probe = programs()
    full_w, full_h, own, _, matrix = facts(take, probe)
    try: rate, total = grade_timing.timeline(take, rate or own)
    except (subprocess.CalledProcessError, LookupError, ValueError) as problem:
        raise Problem("The recording %s has no picture that can be read." % Path(take).name) from problem
    rate = Fraction(rate)
    if limit: total = min(total, limit)
    w, h = full_w // 2 * 2, full_h // 2 * 2              # the finished video's colors are stored for 2 x 2 pixels
    spans = stretches(only, float(rate))
    chain = Chain(spec.clean(look, tweak), w, h, gain=gain, blues=blues, contrast=contrast, person=matte, face=face,
                  room=_measure_room(take, spans, rate, own, matte, python, say) if matte else None)
    size = w * h * 3
    ahead = max(1, min(6, WAITING // size))
    # recordings that do not say how their colors are stored: HD, as the Studio's own recorder stores it, or the older way when small
    matrix = MATRICES.get(matrix) or ("bt709" if min(full_w, full_h) > 576 else "smpte170m")
    # accurate_rnd: without it a picture comes out 2 levels darker than it went in
    read = [ff, "-nostdin", "-v", "error", "-i", str(take), "-map", "0:v:0", "-vf",
            f"fps={rate}:start_time=0:round=near,scale={full_w}:{full_h}:in_color_matrix={matrix}:flags=bicubic+accurate_rnd+full_chroma_int,format=bgr24,crop={w}:{h}:0:0",
            "-frames:v", str(total), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    out = Path(out)
    part = out.with_name(out.stem + "_part.mp4")
    write = [ff, "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-framerate", str(rate),
             "-i", "-", "-i", str(take), "-map", "0:v", "-map", "1:a:0?",
             "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd,format=yuv420p",
             *(encoder or ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16"]),
             "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
             "-c:a", "aac", "-b:a", "256k", *(["-shortest"] if limit else []), str(part)]
    stop = Event()
    began = time.time()
    source = _Program(read, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    try: sink = _Program(write, stdin=subprocess.PIPE)
    except BaseException:
        source.kill(); source.end()
        raise

    def frames():
        k, last = 0, None
        while k < total:
            data = bytearray(size)
            view, got = memoryview(data), 0
            while got < size:
                n = source.p.stdout.readinto(view[got:])
                if not n: break
                got += n
            if got < size: break
            k += 1
            last = np.frombuffer(data, np.uint8).reshape(h, w, 3)
            yield k, last
        if stop.is_set(): return
        # a file often says it is a frame or two longer than it is: the last picture stays
        if last is None or total - k > max(2, rate):
            raise Problem("The recording %s could not be read to its end: it stops after %.1f of %.1f seconds."
                          % (Path(take).name, k / rate, total / rate))
        for k in range(k + 1, total + 1): yield k, last

    inside, before, drawn = [False], [None], [None]

    def see(item):
        k, image = item
        # a file may say 60 a second and hold 30: FFmpeg gives such a picture twice, and its result is used twice
        again = inside[0] and before[0] is not None and np.array_equal(image[::40], before[0][::40]) and np.array_equal(image, before[0])
        before[0] = image
        if spans is not None and not any(a <= k <= b for a, b in spans):
            inside[0] = False
            return k, image, None
        if not inside[0]: chain.jump()
        inside[0] = True
        return k, image, AGAIN if again else chain.see(k, image)

    def draw(item):
        k, image, seen = item
        if seen is None: return k, image
        if seen is not AGAIN: drawn[0] = chain.draw(k, seen)
        return k, drawn[0]

    steps = []
    done = 0
    try:
        steps.append(_Step(frames(), lambda i: i, stop, ahead))
        for work in (see, draw): steps.append(_Step(steps[-1], work, stop, ahead))
        for k, image in steps[-1]:
            try: _send(sink.p.stdin, image)
            except OSError as problem:
                sink.end()
                raise Problem(_why(sink, out.parent)) from problem
            done = k
            if k % 100 == 0 or k == total: say(f"GRADE {k} / {total}")
        try: sink.p.stdin.close()
        except OSError: pass                                   # its exit code says it
        if sink.end(): raise Problem(_why(sink, out.parent))
        try: os.replace(part, out)
        except OSError as problem:
            raise Problem("The video with the picture style could not be saved. Close other programs that show %s and try again." % out.name) from problem
    finally:
        stop.set()
        for program in (source, sink): program.kill()          # also lets go a step that waits for one of them
        for program in (source, sink): program.end()
        for step in steps: step.join(10)
        for program in (source, sink):
            for pipe in (program.p.stdin, program.p.stdout):
                try:
                    if pipe: pipe.close()
                except OSError: pass
        try: part.unlink(missing_ok=True)
        except OSError: pass
    say(f"GRADE wrote {out} ({done} frames, {done / max(.01, time.time() - began):.1f} a second)")
    return done


def face_change(file, rate, width, beauty, glamour, fill, gain=None):
    """The function (k, image) for chain.py, or None. file: the tracked face of this very recording."""
    if not (beauty or glamour or fill): return None
    try: rows = json.loads(Path(file).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError): rows = None
    if not rows:
        print("GRADE note: The face was not adjusted, because no face was found in this recording.", flush=True)
        return None
    try: from studio.look.face import Face
    except ImportError:
        from studio.jobs import portrait
        return lambda k, image: portrait.adjust(image, portrait.box(rows, k, rate, width), beauty, glamour, fill)
    return Face(rows, rate, width, beauty, glamour, fill, gain)


def tweaks(text):
    """"Name=value,Name=value" -> {name: value}"""
    pairs = (kv.partition("=") for kv in (text or "").split(","))
    return {k.strip(): v.strip() for k, sep, v in pairs if sep}


def options(argv):
    ap = argparse.ArgumentParser()
    for name in ("--take", "--look", "--out"): ap.add_argument(name, required=True)
    for name in ("--only", "--tweak", "--gain", "--contrast", "--matte", "--rate", "--face", "--engine-python"): ap.add_argument(name)
    ap.add_argument("--sat", type=float)
    ap.add_argument("--beauty", type=int, default=0)
    for name in ("--no-blur", "--glamour", "--fill"): ap.add_argument(name, action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    return ap.parse_args(argv)


def run(a):
    say = lambda text: print(text, flush=True)
    try:
        look = json.loads(Path(a.look).read_text(encoding="utf-8-sig"))
        if not isinstance(look, dict): raise ValueError("not a list of sliders")
    except (OSError, ValueError) as problem:
        raise Problem("The picture style %s cannot be read. Choose another one." % Path(a.look).stem) from problem
    settings = spec.clean(look, tweaks(a.tweak))
    # grade_take.py leaves out what nobody would see
    gain = [float(v) for v in a.gain.split(",")] if a.gain else None
    if gain and max(abs(v - 1) for v in gain) < .01: gain = None
    contrast = [float(v) for v in a.contrast.split(",")] if a.contrast else None
    blues = a.sat if a.sat and abs(a.sat - 1) > .02 else None
    os.makedirs(a.out, exist_ok=True)
    out = Path(a.out) / (Path(a.take).stem + "_graded.mp4")
    # Beside a picture that is less than was asked for: no later version may take it for the whole look
    less = out.with_name(out.name + ".less"); less.unlink(missing_ok=True); told = say

    def say(text):
        if text.startswith("GRADE note: "): less.write_text(text, encoding="utf-8")
        told(text)
    face = None
    if a.face:
        w, _, own, *_ = facts(a.take, programs()[1])
        face = face_change(a.face, float(Fraction(a.rate or own)), w, max(0, min(100, a.beauty)), a.glamour, a.fill, gain)
    matte = None
    if a.matte and not a.no_blur and settings["Background Blur"] > 0:
        matte = parts.person(a.matte)
        if matte is None: say("GRADE " + NO_BLUR)
    put_on = lambda matte: grade(a.take, settings, out, a.only, gain=gain, blues=blues, contrast=contrast, matte=matte, face=face, rate=a.rate, limit=a.limit,
                                  say=say, python=a.engine_python)
    try: put_on(matte)
    except parts.PersonLost as problem:
        print("the person model stopped: %s" % problem, file=sys.stderr, flush=True)
        say("GRADE " + NO_BLUR)
        put_on(None)


def main(argv=None):
    a = options(argv)
    for stream in (sys.stdout, sys.stderr): stream.reconfigure(encoding="utf-8", errors="replace")     # names in any language, on any Windows
    try: run(a)
    except Problem as problem: said = problem
    except (MemoryError, cv.error) as problem:
        if isinstance(problem, cv.error) and problem.code != cv.Error.StsNoMem: raise
        said = "There is not enough memory to put the picture style on. Close other programs and try again."
    else: return 0
    print("GRADE %s" % said, flush=True)                       # the last line: make_edit.py hands it to the person
    return 1


if __name__ == "__main__":
    sys.exit(main())
