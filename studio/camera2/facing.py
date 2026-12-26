"""After a take: which camera the person faced in each line. SPDX-License-Identifier: GPL-3.0-or-later

Only a suggestion for the person to accept. It reads the turn of the head, not the eyes, so a glance alone is missed.
"""
import subprocess

import numpy as np

RATE = 3                    # pictures a second
SIZE = 640, 360
CLEAR = .18                 # how much straighter one view must be. Straight on is 0, a head turned 30 degrees about .4
STRAIGHT = .30              # and it must itself be about straight on
MOST = .7                   # of the line
KNOWN = .5                  # of the line's pictures need a face in both views before anything is said
FACED = "You faced the other camera here."
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Stopped(Exception):
    pass


def turned(marks):
    """How far the head is turned to one side, from YuNet's five points (x, y): both eyes, the nose, both mouth corners.
    The nose leaves the middle between the eyes, and the more so as they come closer together. None: not a usable face."""
    eye1, eye2, nose, mouth1, mouth2 = np.asarray(marks, float).reshape(5, 2)
    middle, down = (eye1 + eye2) / 2, (mouth1 + mouth2) / 2 - (eye1 + eye2) / 2
    tall = float(np.hypot(*down))
    if tall < 4:
        return None
    side = np.array([-down[1], down[0]]) / tall         # across the face, so a tilted head does not count as turned
    apart = max(abs(float((eye2 - eye1) @ side)), .15 * tall)
    return abs(float((nose - middle) @ side)) / apart


def _smooth(values):
    """The middle of each three, without the missing ones. A picture without a face stays without."""
    out = np.array(values, float)
    padded = np.pad(out, 1, constant_values=np.nan)
    for i in np.flatnonzero(np.isfinite(out)):
        out[i] = np.nanmedian(padded[i:i + 3])
    return out


def suggest(lines, main, second, rate=RATE):
    """({line index}: faced the camera that is not picked, {line index}: could not tell).

    `main` and `second` hold turned() for the pictures at 0, 1/rate, 2/rate ... of the take, None where no face was found."""
    count = min(len(main), len(second))
    a, b = (_smooth([np.nan if v is None else v for v in x[:count]]) for x in (main, second))
    times = np.arange(count) / rate
    other, unsure = set(), set()
    for i, line in enumerate(lines):
        # The turn itself falls at a line's edges: leave a quarter second out at both.
        inside = (times >= line["from"] + .25) & (times <= line["to"] - .25)
        x, y = a[inside], b[inside]
        both = np.isfinite(x) & np.isfinite(y)
        if both.sum() < max(2, KNOWN * len(x)):
            unsure.add(i)
            continue
        x, y = x[both], y[both]
        if line["camera"] == 2:
            x, y = y, x
        if np.mean((x - y > CLEAR) & (y < STRAIGHT)) >= MOST:
            other.add(i)
    return other, unsure


def look(file, ffmpeg, cancel=None):
    """turned() for RATE pictures a second of a video, None where no face was found."""
    import cv2
    from studio.faces.track_face import make_detector
    detector = make_detector()
    detector.setInputSize(SIZE)
    w, h = SIZE
    out = []
    process = subprocess.Popen(
        [ffmpeg, "-v", "error", "-nostdin", "-i", str(file), "-map", "0:v:0", "-vf",
         f"fps={RATE}:start_time=0,scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:-1:-1",
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        while len(data := process.stdout.read(w * h * 3)) == w * h * 3:
            if cancel and cancel.is_set():
                raise Stopped()
            faces = detector.detect(np.frombuffer(data, np.uint8).reshape(h, w, 3))[1]
            face = None if faces is None or not len(faces) else max(faces, key=lambda f: float(f[2]) * float(f[3]))
            out.append(None if face is None else turned(face[4:14]))
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        process.wait()
    if not out:
        raise ValueError("The picture could not be read.")
    return out


def compare(take, second, lines, ffmpeg, cancel=None):
    """What suggest() says about two files that are lined up."""
    return suggest(lines, look(take, ffmpeg, cancel), look(second, ffmpeg, cancel))
