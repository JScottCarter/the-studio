"""Where each frame of the second camera belongs in the take. SPDX-License-Identifier: GPL-3.0-or-later

A frame reaches us some time after it was taken, never before. So of all lines through (camera's own time, arrival),
the one that touches the arrivals from below is the camera's clock on the computer's clock. What is left, the shortest
delay, cannot be seen from inside: the lips, the head or a flash measure it.
"""
import numpy as np

JUMP = .08                  # seconds: a camera clock that moves this much against arrivals, and stays there, was set anew
UNEVEN = .05                # seconds off its own line for LASTING seconds: this clock cannot be used
LASTING = 5
NEAR = 60                   # frames looked at on both sides of such a place
GAP = .5                    # seconds without a picture that a shot may not run through
FASTEST = .002              # no crystal is this far off: such a "clock" is not one
STEADY = 20.                # seconds needed before the camera's speed can be told from its jitter


class ClockProblem(ValueError):
    """The times cannot be used. The message is a sentence for the person."""


def _segments(cam, arrival):
    """Stretches of one unbroken camera clock. A computer that hesitates delays arrivals, but the shortest delay comes back."""
    offset = arrival - cam
    starts = [0]
    for i in np.flatnonzero(np.abs(np.diff(offset)) > JUMP) + 1:
        before = offset[max(starts[-1], i - NEAR):i].min()
        # A computer that hesitates goes back to the old offset. A clock that was set anew does not.
        if (abs(offset[i:i + NEAR].min() - before) > JUMP
                and abs(offset[i:].min() - offset[starts[-1]:i].min()) > JUMP):
            starts.append(int(i))
    return list(zip(starts, starts[1:] + [len(cam)]))


def _under(x, y):
    """(slope, height) of the line under all points that lies closest to them: the hull's edge below their middle."""
    hull = []
    for p in zip(x.tolist(), y.tolist()):
        if hull and p[0] <= hull[-1][0]:
            if p[1] >= hull[-1][1]:
                continue
            hull.pop()
        while len(hull) > 1 and ((hull[-1][0] - hull[-2][0]) * (p[1] - hull[-2][1])
                                 <= (hull[-1][1] - hull[-2][1]) * (p[0] - hull[-2][0])):
            hull.pop()
        hull.append(p)
    middle = float(x.mean())
    for (x0, y0), (x1, y1) in zip(hull, hull[1:]):
        if x0 <= middle <= x1:
            slope = (y1 - y0) / (x1 - x0)
            return slope, y0 - slope * x0
    return 0., float(y.min())


def _pc_times(cam, arrival):
    """(seconds on the computer's clock, camera speed against it or None when too short to tell, likely error in seconds), or None without a real clock"""
    if not np.isfinite(cam).all():
        return None
    parts = _segments(cam, arrival)
    if len(parts) > 1 + len(cam) / (2 * NEAR):
        return None                                                     # set anew all the time
    longest = max(parts, key=lambda p: cam[p[1] - 1] - cam[p[0]])
    c, late = cam[slice(*longest)], (arrival - cam)[slice(*longest)]
    if c[-1] <= c[0]:
        return None
    # The slope of `late` is how far the two clocks run apart. `late` is small, so nothing is lost to rounding.
    apart = _under(c - c[0], late)[0] if c[-1] - c[0] >= STEADY else 0.
    if abs(np.polyfit(c - c[0], late, 1)[0]) > (FASTEST if c[-1] - c[0] >= STEADY else .05) or abs(apart) > FASTEST:
        return None
    known = c[-1] - c[0] >= STEADY
    out, errors = np.empty_like(cam), []
    for a, b in parts:
        own = cam[a:b] - cam[a]
        rest = arrival[a:b] - cam[a] - own * (1 + apart)
        out[a:b] = cam[a] + own * (1 + apart) + rest.min()
        second = np.floor(own).astype(int)
        off = np.array([rest[second == s].min() - rest.min() for s in np.unique(second)])
        if len(off) >= LASTING and np.lib.stride_tricks.sliding_window_view(off, LASTING).min(axis=1).max() > UNEVEN:
            return None                                                 # not a computer that hesitated: the clock itself moved
        errors += off[off <= UNEVEN].tolist()
    return out, 1 + apart if known else None, float(np.percentile(errors, 95))


def _to_take(ns, points):
    """Piecewise straight, and straight on past both ends."""
    x, y = points
    out = np.interp(ns, x, y)
    first, last = (y[1] - y[0]) / (x[1] - x[0]), (y[-1] - y[-2]) / (x[-1] - x[-2])
    out = np.where(ns < x[0], y[0] + (ns - x[0]) * first, out)
    return np.where(ns > x[-1], y[-1] + (ns - x[-1]) * last, out)


def _local_period(steps):
    """The usual time between frames around each step. In poor light a camera slows down: that is not a lost frame."""
    if len(steps) < 3:
        return steps
    half = min(15, (len(steps) - 1) // 2)
    padded = np.pad(steps, half, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, 2 * half + 1), axis=1)


class ClockMap:
    """`times`: the take's second for each frame. Also `how`, `drift_ppm`, `error_ms`, `got`, `lost`, `longest_gap_ms`."""

    def __init__(self, camera_us, arrival_ns, clock_points):
        """`camera_us` may hold NaN where the driver gave no time."""
        arrival_ns = np.asarray(arrival_ns, dtype=np.int64)
        if len(arrival_ns) < 2:
            raise ClockProblem("The second camera recorded too few pictures.")
        try:
            points = sorted((int(p[0]), float(p[1])) for p in clock_points or ())
        except (TypeError, ValueError, IndexError):
            points = []
        x, y = np.array([p[0] for p in points], np.int64), np.array([p[1] for p in points])
        if len(points) < 2 or not np.isfinite(y).all() or (np.diff(x) <= 0).any() or (np.diff(y) <= 0).any():
            raise ClockProblem("The take has no clock record, so the second camera cannot be lined up with it.")
        zero = int(x[0])                                                # small numbers keep their exactness as floats
        x = (x - zero) / 1e9
        overall = (y[-1] - y[0]) / (x[-1] - x[0])
        if not .95 < overall < 1.05:
            raise ClockProblem("The take's clock record does not fit its length, so the second camera cannot be lined up with it.")
        arrival = np.maximum.accumulate((arrival_ns - zero) / 1e9)
        cam = np.asarray(camera_us, dtype=float)
        # Counting from the first stamp keeps a driver's huge numbers exact too.
        found = _pc_times(cam / 1e6 - cam[0] / 1e6, arrival) if np.isfinite(cam).all() else None
        if found:
            self.how = "camera"
            pc, speed, error = found
        else:
            self.how = "arrival"
            steps = np.diff(arrival)
            pc, speed, error = arrival, None, float(np.percentile(np.abs(steps - np.median(steps)), 95))
        self.times = np.maximum.accumulate(_to_take(pc, (x, y)))
        # The camera's seconds for each of the take's. None: it could not be measured.
        self.drift_ppm = round(float(1 / (speed * overall) - 1) * 1e6, 1) if speed else None
        self.error_ms = round(error * 1000, 1)
        self.got = len(arrival)
        steps = np.diff(self.times)
        usual = np.maximum(_local_period(steps), 1e-4)
        self.period = float(np.median(steps))
        self.lost = int(np.maximum(np.rint(steps / usual) - 1, 0).sum())
        self.longest_gap_ms = round(float(steps.max()) * 1000)

    def covers(self, end, frames=None):
        """[from, to] in the take where this camera has a picture, or None."""
        times = self.times[:frames]
        if not len(times):
            return None
        a, b = max(0., float(times[0])), min(float(end), float(times[-1]) + self.period)
        return [round(a, 3), round(b, 3)] if b > a else None

    def gaps(self, end, frames=None):
        times = self.times[:frames]
        out = []
        for i in np.flatnonzero(np.diff(times) > GAP):
            a, b = max(0., float(times[i]) + self.period), min(float(end), float(times[i + 1]))
            if b > a:
                out.append([round(a, 3), round(b, 3)])
        return out

    def pick(self, count, rate):
        """The frame to show at each of `count` moments k/rate."""
        ticks = np.arange(count) / float(rate)
        right = np.clip(np.searchsorted(self.times, ticks), 1, len(self.times) - 1)
        nearest = np.where(ticks - self.times[right - 1] <= self.times[right] - ticks, right - 1, right)
        if abs(self.period * float(rate) - 1) > .1:
            return nearest
        # At equal rates two frames can be about as near for a long time. Go on to the next one, not back and forth.
        out, last, room = nearest.tolist(), None, .7 / float(rate)
        for k, n in enumerate(out):
            if last is not None and last + 1 < len(self.times) and abs(self.times[last + 1] - ticks[k]) <= room:
                n = last + 1
            elif last is not None:
                n = max(n, last)
            out[k] = last = n
        return np.array(out)
