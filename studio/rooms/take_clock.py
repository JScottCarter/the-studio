"""When each picture and each piece of sound really arrived, and what that says about a take.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from array import array
from collections import deque
from fractions import Fraction
from pathlib import Path
import json
import math
import os
import threading

import numpy as np

SCHEMA = 1
LEAST_GAP = .015        # shorter holes can't be told from uneven reading
LEAST_REPAIR = .02      # nobody notices less, so the take is left alone
LEAST_END = .10         # a tail this short is an ordinary stop
SETTLE = 3.0            # a late read is a gap only if nothing catches up for this long
MATCH = .0025           # Matroska rounds to 1 ms, and so may the step before it
RATES = [Fraction(n, d) for n, d in ((5, 1), (15, 2), (10, 1), (12, 1), (15, 1), (20, 1), (24000, 1001), (24, 1),
                                     (25, 1), (30000, 1001), (30, 1), (48, 1), (50, 1), (60000, 1001), (60, 1),
                                     (90, 1), (100, 1), (120000, 1001), (120, 1))]


class ClockLog:
    """camera(), sound() and event() only remember. flush() writes, and may run in another thread."""

    def __init__(self, path):
        self.path = Path(path)
        self._camera, self._sound, self._events = array("q"), array("q"), []
        self._done = [0, 0, 0]
        self._file, self._good, self._first = None, 0, b""
        self._lock = threading.Lock()

    def camera(self, start_us, arrival_ns):
        self._camera.extend((start_us, arrival_ns))

    def sound(self, samples_total, arrival_ns):
        self._sound.extend((samples_total, arrival_ns))

    def event(self, name, arrival_ns, *extra):
        self._events.append([name, arrival_ns, *extra])

    def data(self):
        return dict(camera=_pairs(self._camera[:]), sound=_pairs(self._sound[:]), events=list(self._events))

    def flush(self):
        with self._lock:
            self._write()

    def _write(self):
        ends = [len(self._camera), len(self._sound), len(self._events)]
        if ends == self._done:
            return
        row = {}
        for key, values, start, end in zip(("camera", "sound"), (self._camera, self._sound), self._done, ends):
            if end > start:
                row[key] = values[start:end].tolist()
        if ends[2] > self._done[2]:
            row["events"] = self._events[self._done[2]:ends[2]]
        line = json.dumps(row, separators=(",", ":")).encode() + b"\n"
        if self._file is None:
            self._file = open(self.path, "ab", buffering=0)
            self._good = self._file.seek(0, os.SEEK_END)
            # A line cut short by a crash must not swallow the next one.
            self._first = b"\n" if self._good else b""
        if self._file.seek(0, os.SEEK_END) != self._good:
            self._file.truncate(self._good)         # what a failed try left behind
        line = self._first + line
        view = memoryview(line)
        while view:
            view = view[self._file.write(view):]
        os.fsync(self._file.fileno())
        self._good, self._done, self._first = self._good + len(line), ends, b""

    def close(self):
        with self._lock:
            try:
                self._write()
            finally:
                if self._file is not None:
                    self._file.close()
                    self._file = None

    @staticmethod
    def read(path):
        camera, sound, events = [], [], []
        try:
            lines = Path(path).read_bytes().splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                row = json.loads(line)
                cam, snd = (array("q", row.get(key, [])) for key in ("camera", "sound"))
                new = [e for e in row.get("events", []) if isinstance(e[0], str) and type(e[1]) is int]
            except (ValueError, TypeError, AttributeError, LookupError, OverflowError, RecursionError):
                continue
            if len(cam) % 2 == len(snd) % 2 == 0:
                camera.extend(cam)
                sound.extend(snd)
                events.extend(new)
        return dict(camera=_pairs(camera), sound=_pairs(sound), events=events)


def _pairs(values):
    return np.array(values, dtype=np.int64).reshape(-1, 2)


def _floors(x, late, starts, slope):
    return np.minimum.reduceat(late - slope * x, starts)


def _fit(x, late, starts):
    """The highest line that no arrival is under, bent only at `starts`: (slope, noise around it)."""
    # Only the earliest arrival in each quarter second can touch the line.
    part = np.zeros(len(x), dtype=np.int64)
    part[starts] = 1
    cell = np.cumsum(part) * 10**7 + np.floor((x - x[0]) / .25).astype(np.int64)
    order = np.lexsort((late, cell))
    keep = order[np.r_[True, np.diff(cell[order]) > 0]]
    keep.sort()
    x, late, part = x[keep], late[keep], np.cumsum(part)[keep]
    first = np.flatnonzero(np.r_[True, np.diff(part) > 0])
    weight = np.diff(np.r_[first, len(x)])
    total = x.sum()
    low, high = -.003, .003
    for _ in range(50):
        a, b = low + (high - low) / 3, high - (high - low) / 3
        fa, fb = ((_floors(x, late, first, s) * weight).sum() + s * total for s in (a, b))
        if fa < fb:
            low = a
        else:
            high = b
    slope = (low + high) / 2
    noise = float(np.median(late - slope * x - np.repeat(_floors(x, late, first, slope), weight)))
    longest = float((x[np.r_[first[1:], len(x)] - 1] - x[first]).max())
    if longest < 10 or abs(slope) * longest < max(.004, 2 * noise):
        slope = 0.0                 # can't be told from uneven arrivals
    return slope, noise


def _steps(at, late):
    """Reads from which every later one stays late."""
    n = len(at)
    ahead = np.empty(n)             # the earliest arrival in the next few seconds
    line, times, values = deque(), at.tolist(), late.tolist()
    for i in range(n - 1, -1, -1):
        while line and values[line[-1]] >= values[i]:
            line.pop()
        line.append(i)
        while times[line[0]] > times[i] + SETTLE:
            line.popleft()
        ahead[i] = values[line[0]]
    ahead, found = ahead.tolist(), []
    line.clear()
    for i in range(n):
        while len(line) > 1 and times[line[0]] < times[i] - SETTLE:      # the last read before a long standstill is what tells
            line.popleft()
        if (line and ahead[i] - values[line[0]] > LEAST_GAP * .8 and i + 5 <= n and times[-1] - times[i] > .3):
            found.append(i)
            line.clear()
        while line and values[line[-1]] >= values[i]:
            line.pop()
        line.append(i)
    return found


def _sound_line(x, at):
    """(slope, noise, floors, first read of each part). A new part begins where sound was lost."""
    late = at - x
    starts = np.array([0, *_steps(at, late)])
    while True:
        slope, noise = _fit(x, late, starts)
        floors = _floors(x, late, starts, slope)
        # Nothing arrives early: a later low point proves that the parts before it were only waiting.
        floors = np.minimum.accumulate(floors[::-1])[::-1]
        steps = np.diff(floors)
        if not len(steps) or steps.min() >= LEAST_GAP:
            return slope, noise, floors, starts
        starts = np.delete(starts, 1 + int(steps.argmin()))


def _apart(known, values):
    """How far each value is from the nearest of the sorted `known`."""
    if not len(known):
        return np.full(len(values), np.inf)
    spot = np.searchsorted(known, values)
    after = values - known[np.minimum(spot, len(known) - 1)]
    before = values - known[np.maximum(spot - 1, 0)]
    return np.where(abs(before) < abs(after), before, after)


def _first_frame(taken, wait, pts, record):
    """The camera time of the file's first picture: (time, share matched, equally good answers)."""
    n = len(pts)
    use = np.arange(n) if n <= 3000 else np.unique(np.r_[:1500, np.linspace(0, n - 1, 1500).astype(int)])
    p = pts[use]
    # The file's first picture may itself be absent from the log.
    guesses = [taken] + [taken - pts[i] for i in (1, 2, 4, 8, 16, 32) if i < n]
    if record is not None:
        near = [g[(g + wait > record - 2) & (g + wait < record + 30)] for g in guesses]
        guesses = near if any(len(g) for g in near) else guesses
    known = guesses[0]
    for g in guesses[1:]:
        g = g[abs(_apart(known, g)) > .003]
        known = np.sort(np.r_[known, g])
    known = known[:4000]
    earliest = taken[0] if record is None else max(taken[0], record - .005 - wait)
    rank = np.arange(len(known)) - np.searchsorted(known, earliest - 1e-6)
    # A recorder begins with the first picture it is given, so that is the answer unless the pattern disagrees.
    prior = np.where(rank < 0, 8., np.minimum(6., .75 * rank))
    costs = np.full((len(known), len(p)), np.nan, dtype=np.float32)
    offs = costs.copy()
    shifts, hits = np.zeros(len(known)), np.zeros(len(known), dtype=int)
    for i, guess in enumerate(known.tolist()):
        want = guess + p
        logged = (want > taken[0] - MATCH) & (want < taken[-1] + MATCH)
        off = _apart(taken, want[logged])
        hit = abs(off) < MATCH
        hits[i] = hit.sum()
        if hits[i]:
            shifts[i] = off[hit].mean()
            offs[i, logged] = np.where(hit, off, np.nan)
            costs[i, logged] = np.where(hit, np.minimum(5., ((off - shifts[i]) / .00035) ** 2 / 2), 5.)
    seen = np.isfinite(costs).sum(axis=1)
    able = (hits >= 5) & (seen >= seen.max() / 2)
    if not able.any():
        return None, 0, 0
    # Guesses near the log's end see fewer pictures. Compare each with the likeliest one, on the pictures both see.
    usual = int(np.where(able, prior, np.inf).argmin())
    # Both are shifted by what these same pictures say: the camera's times are whole milliseconds, and fewer pictures fit
    # that rounding better by chance.
    far = lambda v: np.minimum(5., ((v - v.mean()) / .00035) ** 2 / 2)
    worse = np.full(len(known), np.inf)
    for i in np.flatnonzero(able):
        both = costs[i] - costs[usual]
        shared = int(np.isfinite(both).sum())
        if shared >= 5:
            hit = np.isfinite(offs[i]) & np.isfinite(offs[usual])
            if hit.any():
                both[hit] = far(offs[i, hit]) - far(offs[usual, hit])
            worse[i] = np.nansum(both) * len(p) / shared
    best = int((worse + prior).argmin())
    return float(known[best] - shifts[best]), hits[best] / int(seen[best]), int((worse < worse[best] + 3).sum())


def _picture(pts):
    steps = np.diff(pts)
    if not len(steps) or pts[-1] <= 0:
        return dict(frames=len(pts), rate=None, missing=[], longest_gap=0.0), 0.0
    middle = float(np.median(steps)) or 1 / 30
    counts = np.maximum(1, np.round(steps / middle))
    steady = float(np.mean((counts == 1) & (abs(steps - middle) < .25 * middle))) > .9
    usual = np.full(len(steps), middle)
    if steady:
        # The median is rounded to 1 ms: the whole length is not.
        span = float(pts[-1] - pts[0])
        for _ in range(2):
            interval = span / float(np.maximum(1, np.round(steps / middle)).sum())
            middle = interval
        usual[:] = interval
        best = min(RATES, key=lambda r: abs(float(r) * interval - 1))
        fits = abs(float(best) * interval - 1) < max(.0003, min(.004, .003 / span))
        rate = str(best) if fits else f"{1 / interval:.4f}".rstrip("0").rstrip(".")
    else:
        # A camera that slows down in the dark is not losing pictures.
        around = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(steps, 15, "edge"), 15), axis=1)
        usual = np.maximum(around[:len(steps)], around[-len(steps):])
        interval = float(np.median(steps[-15:]))
        rate = f"{(len(pts) - 1) / float(pts[-1] - pts[0]):.4f}".rstrip("0").rstrip(".")
    lost = np.flatnonzero(steps > 1.6 * usual)
    missing = [[round(float(pts[i] + usual[i]), 4), round(float(steps[i] - usual[i]), 4)] for i in lost]
    return dict(frames=len(pts), rate=rate, missing=missing, longest_gap=round(float(steps.max()), 4)), interval


def analyse(data, video_pts, sound_samples, rate=48000):
    """The timing record of one take (timing.json).

    start_offset: seconds from the first picture to the sound's first sample; negative when the sound began first.
    drift_ppm: how fast the microphone's clock runs against the camera's; positive means that it gives too many samples.
    """
    problems = []
    raw = np.sort(np.asarray(video_pts, dtype=float))
    first_pts = float(raw[0]) if len(raw) else 0.0
    pts = raw - first_pts
    picture, interval = _picture(pts)
    length = float(pts[-1]) + interval if len(pts) else 0.0
    timing = dict(schema=SCHEMA, usable=False, needs_repair=False, start_offset=0.0, gaps=[], drift_ppm=0.0,
                  end_offset=None, picture=picture, sound=dict(rate=int(rate), samples=int(sound_samples)),
                  seconds=round(length, 6), uncertainty=None, first_picture=None, epoch_ns=None, camera_delay=None,
                  clock_points=[], problems=problems)
    # A camera's own delay between light and time stamp can't be seen in arrivals. That is what camera_delay=None says.
    camera, sound = (np.asarray(data.get(key, []), dtype=np.int64).reshape(-1, 2) for key in ("camera", "sound"))
    camera = camera[camera[:, 0] >= 0]
    if len(camera) > 1:
        back = np.flatnonzero(np.diff(camera[:, 0]) < -1_000_000)
        if len(back):
            camera = camera[back[-1] + 1:]          # the camera was opened again
        camera = camera[np.unique(camera[:, 0], return_index=True)[1]]
    if len(sound) > 1:
        sound = sound[np.r_[True, np.diff(sound[:, 0]) > 0]]
    if len(pts) < 5 or pts[-1] <= 0 or len(camera) < 5:
        problems.append("The camera did not give enough picture times to check the sound against the picture.")
        return timing
    if len(sound) < 10 or sound[-1, 0] - sound[0, 0] < .3 * rate or sound_samples <= 0:
        problems.append("There are not enough microphone times to check the sound against the picture.")
        return timing

    base = int(min(camera[0, 1], sound[0, 1]))
    origin = int(camera[0, 0])
    taken, seen = (camera[:, 0] - origin) / 1e6, (camera[:, 1] - base) / 1e9
    one = np.array([0])
    camera_slope, camera_noise = _fit(taken, seen - taken, one)
    wait = float(_floors(taken, seen - taken, one, camera_slope)[0])
    record = next((e[1] for e in data.get("events", []) if e[0] == "record"), None)
    first, matched, ties = _first_frame(taken * (1 + camera_slope), wait, pts * (1 + camera_slope),
                                        None if record is None else (record - base) / 1e9)
    # Half of the pictures fit by chance when an encoder evens out their times. Then nothing is known, and nothing is moved.
    if first is None or matched < .9:
        problems.append("The picture times in the file do not match the camera's own times.")
        return timing
    first /= 1 + camera_slope
    timing["first_picture"] = dict(matched=round(float(matched), 4), equal=ties, camera_us=round(first * 1e6) + origin)

    # The camera's own clock may jump. A lasting jump can't be told from slower delivery, so it is only reported.
    late = seen - taken * (1 + camera_slope) - wait
    # A jump leaves the start or the end late. Pictures that waited in between, while the computer stood still, are on time again.
    moved = float(max(late[taken < 5].min(), late[taken > taken[-1] - 5].min())) if taken[-1] > 10 else 0.0
    if moved > .25:
        problems.append(f"The camera's clock moved by {moved:.1f} seconds during the take, so the sound was not checked against it.")
        return timing
    if moved > .06:
        problems.append(f"The camera's times moved by {moved:.2f} seconds during the take. The sound may be off by that much in places.")

    def in_take(perf):
        return (perf - wait) / (1 + camera_slope) - first

    x, at = sound[:, 0] / rate, (sound[:, 1] - base) / 1e9
    slope, noise, floors, starts = _sound_line(x, at)
    stretch = (1 + slope) / (1 + camera_slope)
    start = in_take(float(floors[0]))
    if abs(start) > 5:          # a very even camera after a long standstill: another picture fits as well as the right one
        problems.append("The sound and the picture could not be matched for certain, so nothing was moved.")
        return timing
    gaps, lost = [], 0.0
    for i, step in zip(starts[1:].tolist(), np.diff(floors).tolist()):
        old, new = int(sound[i - 1, 0]), int(sound[i, 0])
        # A buffer that filled up during a stall keeps its beginning and loses what came after.
        spot = new if new - old > rate // 2 else (old + new) // 2
        if spot >= sound_samples:
            break
        step /= 1 + camera_slope
        if gaps and spot - gaps[-1]["at_sample"] < rate / 10:       # one loss, seen by two reads
            gaps[-1]["seconds"] = round(gaps[-1]["seconds"] + step, 4)
            lost += step
            continue
        gaps.append(dict(at_sample=spot, at=round(start + spot / rate * stretch + lost, 4), seconds=round(step, 4)))
        lost += step
    end = start + sound_samples / rate * stretch + lost
    # How far each place would move, against sound that is only counted from the file's start. Qt's AAC files
    # begin their picture a second late, which counts as well.
    moves, lost = [start + first_pts], 0.0
    for gap in gaps:
        here = start + first_pts + gap["at_sample"] / rate * (stretch - 1) + lost
        lost += gap["seconds"]
        moves += [here, here + gap["seconds"]]
    moves.append(end + first_pts - sound_samples / rate)
    epoch = base + round((wait + first * (1 + camera_slope)) * 1e9)
    if x[-1] < sound_samples / rate - 2 or taken[-1] - first < pts[-1] - 2:
        problems.append("The timing notes stop before the take ends. The rest is assumed to have gone on evenly.")
    if start > .5:
        problems.append(f"The microphone began {start:.1f} seconds after the picture.")
    if gaps:
        total = sum(g["seconds"] for g in gaps)
        problems.append(f"The microphone lost {total:.2f} seconds of sound in {len(gaps)} "
                        f"place{'s' if len(gaps) > 1 else ''}.")
    if end < length - .5:
        problems.append(f"The sound stops {length - end:.1f} seconds before the picture.")
    timing.update(
        usable=True, start_offset=round(start, 5), gaps=gaps, drift_ppm=round((1 / stretch - 1) * 1e6, 2),
        end_offset=round(end - length, 4), epoch_ns=epoch,
        needs_repair=max(map(abs, moves)) > LEAST_REPAIR or abs(end - length) > LEAST_END,
        uncertainty=round(.001 + camera_noise + noise + (interval if ties > 1 else 0) + (moved if moved > .06 else 0), 4),
        clock_points=[[epoch, 0.0], [epoch + round(length * (1 + camera_slope) * 1e9), round(length, 6)]])
    return timing


def seconds(timing, ns):
    """Where a perf_counter_ns time falls in the finished take."""
    points = timing.get("clock_points") or []
    if not timing.get("usable") or len(points) < 2:
        return None
    # The nearest pair of points also serves a time just after the end.
    i = next((i for i in range(1, len(points) - 1) if ns <= points[i][0]), len(points) - 1)
    (a, t), (b, u) = points[i - 1], points[i]
    value = t + (ns - a) * (u - t) / (b - a) if b > a else t
    return max(0.0, value) if math.isfinite(value) else None


def sound_only(data, samples, rate=48000):
    """The timing record of a take without a picture. Nothing is there to be out of step with, so nothing is repaired."""
    sound = np.asarray(data.get("sound", []), dtype=np.int64).reshape(-1, 2)
    timing = dict(schema=SCHEMA, usable=False, needs_repair=False, gaps=[], picture=None,
                  sound=dict(rate=int(rate), samples=int(samples)), seconds=round(samples / rate, 6),
                  uncertainty=None, epoch_ns=None, clock_points=[], problems=[])
    if len(sound) < 2 or samples <= 0:
        return timing
    # A read is never early. A lost piece makes all later ones late, so each place has its own beginning.
    begin = sound[:, 1] - sound[:, 0] * 1_000_000_000 // rate
    begin = np.minimum.accumulate(begin[::-1])[::-1]
    lost = (int(begin[-1]) - int(begin[0])) / 1e9
    if lost > max(.1, samples / rate * .001):
        timing["problems"].append(f"The microphone lost about {lost:.2f} seconds of sound. Listen for a jump.")
    points = {}
    for i in np.unique(np.linspace(0, len(sound) - 1, 200).astype(int)):
        points[int(sound[i, 0])] = int(begin[i]) + int(sound[i, 0]) * 1_000_000_000 // rate
    epoch = int(begin[0])
    timing.update(usable=True, epoch_ns=epoch, clock_points=[[epoch, 0.0]] + [
        [ns, round(n / rate, 6)] for n, ns in sorted(points.items()) if n > 0 and ns > epoch])
    return timing
