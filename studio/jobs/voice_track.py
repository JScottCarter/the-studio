"""One voice track for a take, from the extra recordings made beside it. SPDX-License-Identifier: GPL-3.0-or-later

    <engine python> voice_track.py <engines folder> <ffmpeg> <take> <out.wav> [--raw raw.wav] [--second second.wav] [--cross 6500]

The camera recorder's own sound is in step with the picture. The microphone's raw recording and a second microphone
start at another moment and run on other clocks, so each is moved, a stretch at a time, to where the take's own sound
has the same words. voice_blend.align does this for a sound check of half a minute. It loses a long take: it looks 30 ms
to either side of one delay, and 50 ppm of drift is 60 ms after 20 minutes; a gap or a late start loses it as well.

The result is as long as the take's own sound, to the sample. Where an extra recording has nothing, the take's own
sound is put in at the same level. The take and the extra recordings are only read. It runs in the engines' Python,
which has scipy. The last line it prints is TRACK and a JSON object:
    {"main": "raw" | "take" | null, "second": bool, "filled": seconds, "apart": seconds, "drift": ms}
main is null when the raw recording could not be lined up: then no file is written.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

import numpy as np

RATE, LOW = 48000, 8000                     # the finished track, and the copies that are compared
WINDOW, HOP = 4 * LOW, 2 * LOW             # longer would blur a poor clock: 300 ppm are 1.2 ms in 4 s
NEAR, WIDE, FIRST = LOW // 4, 30 * LOW, 90 * LOW        # how far to look: usually, after a gap, for the first match
SURE, LOST = .2, .08                        # how alike two stretches are: the same words; surely not the same
STEP = 2 * LOW // 1000                      # a delay that changes more than 2 ms in 2 s is a gap, not a clock
FRAME = LOW // 100                          # 10 ms
MOST_FILLED = .25                           # of the speech. More than this, and the take's own sound is the better choice
FADE = RATE // 100
PIECE, LAP = 90 * RATE, RATE                # the blend goes through in pieces: five minutes in one go need 4 GB
TAPS, PHASES = 32, 2048


# ---- finding the delay
def heard(x):
    from scipy.signal import butter, sosfiltfilt
    return sosfiltfilt(butter(4, [300, 3000], "bandpass", fs=LOW, output="sos"), x).astype(np.float32)


def at(x, start, end):
    """x[start:end], with silence outside the recording"""
    out = np.zeros(end - start, x.dtype)
    a, b = max(start, 0), min(end, len(x))
    if b > a: out[a - start:b - start] = x[a:b]
    return out


def match(own, extra, i0, lag, reach, size=WINDOW):
    """(delay, likeness) of the stretch at i0: extra[i + delay] is own[i]. Delay in samples and parts of one."""
    from scipy.signal import correlate
    seg = at(own, i0, i0 + size)
    there = at(extra, i0 + lag - reach, i0 + size + lag + reach)
    c = correlate(there, seg, "valid", method="fft")
    run = np.concatenate([[0], np.cumsum(there.astype(float) ** 2)])
    power = run[size:] - run[:-size]
    q = np.abs(c) / np.sqrt(np.maximum(power, 1e-3 * max(power.max(), 1e-9)) * max(float((seg.astype(float) ** 2).sum()), 1e-9))
    k = int(np.argmax(q))
    part = 0.0
    if 0 < k < len(q) - 1:
        a, b, d = q[k - 1:k + 2]
        if a - 2 * b + d < 0: part = float(np.clip(.5 * (a - d) / (a - 2 * b + d), -.5, .5))
    return lag - reach + k + part, float(q[k])


def delays(own, extra):
    """[(middle of the stretch, delay, likeness)] for the stretches where somebody speaks. delay is None when not found."""
    starts = np.arange(0, max(1, len(own) - WINDOW // 2), HOP)
    level = np.sqrt([np.mean(at(own, i, i + WINDOW).astype(float) ** 2) for i in starts])
    spoken = np.flatnonzero(level > max(1e-4, .1 * np.percentile(level, 95)))
    if not len(spoken): return []
    # The first match may lie far away, so it is looked for wide, at up to 12 places over the whole take.
    tried = []
    for k in spoken[np.unique(np.linspace(0, len(spoken) - 1, 12).astype(int))]:
        lag, q = match(own, extra, int(starts[k]), 0, FIRST)
        tried.append((q, int(k), lag))
        if q > .5: break
    q, first, lag0 = max(tried)
    if q < SURE: return []
    found = {first: (lag0, q)}
    for way in (spoken[spoken > first], spoken[spoken < first][::-1]):
        last = lag0
        for k in way:
            lag, q = match(own, extra, int(starts[k]), int(round(last)), NEAR)
            if q < SURE:
                far = match(own, extra, int(starts[k]), int(round(last)), WIDE)
                if far[1] >= 1.5 * SURE: lag, q = far
            if q >= SURE: last = lag
            found[int(k)] = (lag if q >= SURE else None, q)
    return [(int(starts[k]) + WINDOW // 2, *found[k]) for k in sorted(found)]


def likeness(own, extra, line, a, b):
    """For each 10 ms from a to b: how much the extra recording, moved by `line`, sounds like the take. Under 0: not at all."""
    n = (b - a) // FRAME
    i = a + np.arange(n * FRAME)
    j = np.rint(i + line(i)).astype(int)
    inside = (j >= 0) & (j < len(extra))
    x, y = own[i].astype(float), np.where(inside, extra[np.clip(j, 0, len(extra) - 1)], 0).astype(float)
    smooth = lambda v: np.convolve(v.reshape(n, FRAME).sum(axis=1), np.ones(5), "same")
    xx, yy, xy = smooth(x * x), smooth(y * y), smooth(x * y)
    size = np.minimum(1, xx / max(np.percentile(xx, 90) * .1, 1e-9))      # silence says nothing about either
    return (np.abs(xy) / np.sqrt(xx * yy + 1e-12) - .4) * size


def follow(own, extra):
    """The stretches [(start, end, line)] in which one line, delay = line(sample), holds, and the holes [(start, end)]."""
    found = delays(own, extra)
    good = [(c, lag) for c, lag, _ in found if lag is not None]
    if not good: return [], []
    runs = [[good[0]]]
    for before, now in zip(good, good[1:]):
        (runs[-1].append(now) if abs(now[1] - before[1]) <= STEP * max(1, (now[0] - before[0]) / HOP) else runs.append([now]))
    # A stretch with a gap in it can give one odd delay between two that agree. It is not a run of its own.
    if len(runs) > 2: runs = [r for r in runs if len(r) > 1] or runs
    joined = [runs[0]]
    for r in runs[1:]:
        before, now = joined[-1][-1], r[0]
        if abs(now[1] - before[1]) <= STEP * max(1, (now[0] - before[0]) / HOP): joined[-1].extend(r)
        else: joined.append(r)
    lines = [straight(r) for r in joined]
    stretches, holes, start = [], [], 0
    for n, line in enumerate(lines[:-1]):
        a, b = max(0, joined[n][-1][0] - WINDOW), min(len(own), joined[n + 1][0][0] + WINDOW)
        up, down = likeness(own, extra, line, a, b), likeness(own, extra, lines[n + 1], a, b)
        before = np.concatenate([[0], np.cumsum(up)])
        after = np.concatenate([np.cumsum(down[::-1])[::-1], [0]])
        mid = (a + b) // 2
        lost = max(0, int(np.ceil((line(mid) - lines[n + 1](mid)) / FRAME)))      # the extra recording is shorter there: this much is missing
        lost = min(lost, len(up))
        cut = a + FRAME * int(np.argmax(before[:len(before) - lost] + after[lost:]))
        if lost: holes.append((cut, cut + lost * FRAME))
        stretches.append((start, cut, line)); start = cut
    stretches.append((start, len(own), lines[-1]))
    # Speech in the take, and something else in the extra recording.
    for n, (c, lag, q) in enumerate(found):
        if lag is None and q < LOST:
            holes.append((0 if n == 0 else c - HOP // 2, len(own) if n == len(found) - 1 else c + HOP // 2))
    return stretches, holes


def straight(points):
    """A clock runs evenly, so the delays of a stretch lie on a line. When they do not, they are followed as they are."""
    x, y = np.array([p[0] for p in points], float), np.array([p[1] for p in points], float)
    if len(points) < 3: return lambda i, x=x, y=y: np.interp(i, x, y)
    pairs = np.subtract.outer(y, y)[np.triu_indices(len(x), 1)] / np.subtract.outer(x, x)[np.triu_indices(len(x), 1)]
    slope = float(np.median(pairs)); base = float(np.median(y - slope * x))
    if np.percentile(np.abs(y - slope * x - base), 95) < STEP / 4: return lambda i: slope * i + base
    from scipy.ndimage import median_filter
    y = median_filter(y, 3, mode="nearest")
    return lambda i: np.interp(i, x, y)


def dead(own, extra, extra_low, stretches):
    """Where the take has a voice and the extra recording has nothing: before its start, after its end, or cut out."""
    out = []
    n = len(own) // FRAME
    lag = np.empty(n)
    middle = np.arange(n) * FRAME + FRAME // 2
    for a, b, line in stretches:
        here = (middle >= a) & (middle < b); lag[here] = line(middle[here])
    j = np.rint(middle + lag).astype(int)
    first, last = np.flatnonzero(j >= 0), np.flatnonzero(j < len(extra) - FRAME)
    if not len(first) or not len(last): return [(0, len(own))]
    if first[0]: out.append((0, int(first[0] + 1) * FRAME))
    if last[-1] < n - 1: out.append((int(last[-1]) * FRAME, len(own)))
    level = np.sqrt((own[:n * FRAME].reshape(n, FRAME).astype(float) ** 2).mean(axis=1))
    voice = level > max(1e-4, .1 * np.percentile(level, 95))
    m = len(extra_low) // FRAME
    empty = np.abs(extra_low[:m * FRAME]).reshape(m, FRAME).max(axis=1) < 2 / 32768
    none = empty[np.clip(j // FRAME, 0, m - 1)]
    edges = np.flatnonzero(np.diff(np.concatenate([[0], none.astype(int), [0]])))
    out += [(int(a) * FRAME, int(b) * FRAME) for a, b in zip(edges[::2], edges[1::2]) if (none[a:b] & voice[a:b]).sum() >= 6]
    return out


def merged(holes, length):
    out = []
    for a, b in sorted((max(0, a - FRAME), min(length, b + FRAME)) for a, b in holes):
        if out and a - out[-1][1] < LOW // 5: out[-1][1] = max(out[-1][1], b)
        else: out.append([a, b])
    return out


def in_time(own, extra, stretches, holes):
    """A last look with short stretches of 2 s at the places found: nearly all must be right within 5 ms. A track that is a little
    late spoils the voice against the lips, and the take's own sound is always there instead."""
    short, off = 2 * LOW, []
    for i in range(0, len(own) - short, short):
        line = next(line for a, b, line in stretches if i < b)
        if any(a < i + short and b > i for a, b in holes) or any(i < b < i + short for _, b, _ in stretches): continue
        lag = float(line(i + short // 2))
        there, q = match(own, extra, i, int(round(lag)), LOW // 20, short)
        if q >= 1.5 * SURE: off.append(abs(there - lag))
    return bool(off) and np.mean(np.array(off) < .005 * LOW) > .9


def line_up(own_low, extra_low):
    """Everything needed to write the extra recording on the take's own time, or None when it cannot be lined up."""
    own, extra = heard(own_low), heard(extra_low)
    stretches, holes = follow(own, extra)
    if not stretches: return None
    holes = merged(holes + dead(own, extra, extra_low, stretches), len(own))
    n = len(own) // FRAME
    level = (own[:n * FRAME].reshape(n, FRAME).astype(float) ** 2).mean(axis=1)
    voice = level > .01 * np.percentile(level, 95)
    kept = np.ones(n, bool)
    for a, b in holes: kept[a // FRAME:-(-b // FRAME)] = False
    if not voice.any() or (voice & ~kept).sum() > MOST_FILLED * voice.sum(): return None
    if not in_time(own, extra, stretches, holes): return None
    a = np.arange(n) * FRAME
    other = np.zeros(n)
    for s0, s1, line in stretches:
        here = np.flatnonzero((a >= s0) & (a < s1) & kept & voice)
        j = np.clip(np.rint(a[here] + line(a[here])).astype(int), 0, max(0, len(extra) - FRAME))
        other[here] = (extra[j[:, None] + np.arange(FRAME)].astype(float) ** 2).mean(axis=1)
    use = kept & voice
    gain = float(np.clip(np.sqrt(other[use].mean() / max(level[use].mean(), 1e-12)), .03, 30))
    return dict(stretches=stretches, holes=holes, gain=gain, filled=sum(b - a for a, b in holes) / LOW,
                apart=float(stretches[0][2](0)) / LOW,
                drift=1000 * sum(float(line(b) - line(a)) for a, b, line in stretches) / LOW)


# ---- writing the track
def _table():
    t = np.arange(TAPS) - (TAPS // 2 - 1) - np.arange(PHASES + 1)[:, None] / PHASES
    w = np.sinc(t) * np.i0(8 * np.sqrt(np.maximum(0, 1 - (t / (TAPS / 2)) ** 2))) / np.i0(8)
    return (w / w.sum(axis=1, keepdims=True)).astype(np.float32)


def moved(extra, where, table):
    """The recording's sound at these places, which lie between its samples. A plain straight line would dull the top end."""
    whole = np.floor(where).astype(np.int64)
    phase = np.rint((where - whole) * PHASES).astype(int)
    lo, hi = int(whole.min()) - TAPS, int(whole.max()) + TAPS + 1
    near = at(extra, lo, hi).astype(np.float32) / 32768
    start = whole - lo - (TAPS // 2 - 1)
    return np.einsum("ij,ij->i", near[start[:, None] + np.arange(TAPS)], table[phase])


def write(plan, extra, fill, out):
    """extra on the take's own time into out (int16, as long as fill), with `fill` at the same level in the holes"""
    k, table, n = RATE // LOW, _table(), len(fill)
    ends = [(a * k, min(n, b * k) if b < plan["stretches"][-1][1] else n, line) for a, b, line in plan["stretches"]]
    for a, b, line in ends:
        for i in range(a, b, 1 << 17):
            p = np.arange(i, min(b, i + (1 << 17)))
            out[p[0]:p[-1] + 1] = _int(moved(extra, p + k * line(p / k), table))
    for a, b, _ in ends[1:]:                 # where the delay jumps without a hole: no click
        soften(out, a)
    for a, b in plan["holes"]:
        a, b = a * k, n if b * k >= n - k * FRAME else b * k
        ramp = np.ones(b - a, np.float32); f = min(FADE, (b - a) // 2)
        if a: ramp[:f] = np.linspace(0, 1, f)
        if b < n: ramp[-f:] = np.linspace(1, 0, f)
        for i in range(a, b, 1 << 20):
            j = min(b, i + (1 << 20)); r = ramp[i - a:j - a]
            out[i:j] = _int(out[i:j] / 32768 * (1 - r) + fill[i:j] / 32768 * plan["gain"] * r)


def soften(out, i, f=RATE // 200):
    a, b = max(0, i - f), min(len(out), i + f)
    out[a:b] = (out[a:b] * np.abs(np.linspace(-1, 1, b - a))).astype(np.int16)


def _int(x): return np.rint(np.clip(x, -1, 1) * 32767).astype(np.int16)


def blend(main, air, out, cross):
    """True when the second microphone was used. It is one decision for the whole take: when most pieces are clear enough, the
    others need less, or the voice would turn dull halfway because a fan came on."""
    import voice_blend
    used = _pieces(main, air, out, cross, voice_blend.CLEAR)
    if len(main) / 2 < used < len(main): used = _pieces(main, air, out, cross, voice_blend.CLEAR - 6)
    return used > len(main) / 2


def _pieces(main, air, out, cross, clear_at):
    """voice_blend.blend in pieces, each fading into the next. How many samples got the second microphone."""
    import voice_blend
    used, i = 0, 0
    while i < len(main):
        end = i + PIECE if len(main) - i > 1.5 * PIECE else len(main)
        start = max(0, i - LAP)
        x = main[start:end] / 32768
        try: y, info = voice_blend.blend(x, air[start:end] / 32768, RATE, cross, clear_at)
        except (IndexError, ValueError): y, info = x, {"ok": False}       # nobody speaks in this piece
        used += (end - i) * bool(info["ok"])
        if i:
            ramp = np.linspace(0, 1, i - start)
            out[start:i] = _int(out[start:i] / 32768 * (1 - ramp) + y[:i - start] * ramp)
        out[i:end] = _int(y[i - start:])
        i = end
    return used


def main(argv=None):
    ap = argparse.ArgumentParser()
    for name in ("engines", "ffmpeg", "take", "out"): ap.add_argument(name)
    ap.add_argument("--raw"); ap.add_argument("--second"); ap.add_argument("--cross", type=float, default=6500.0)
    a = ap.parse_args(argv)
    sys.path.insert(0, a.engines)
    said = {"main": "take", "second": False, "filled": 0.0, "apart": 0.0, "drift": 0.0}
    with tempfile.TemporaryDirectory(prefix="track-", dir=os.path.dirname(os.path.abspath(a.out)), ignore_cleanup_errors=True) as folder:
        def sound(path, rate, name):
            """Decoded to the disk, not to memory: an hour of three recordings is a lot"""
            file = os.path.join(folder, name)
            extra = ["-ignore_length", "1"] if path.lower().endswith(".wav") else []      # a recording cut off by a crash says it is empty
            got = subprocess.run([a.ffmpeg, "-v", "error", "-nostdin", "-y", *extra, "-i", path, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(rate),
                                  "-f", "s16le", "-c:a", "pcm_s16le", file], stdin=subprocess.DEVNULL)
            if got.returncode or not os.path.isfile(file) or os.path.getsize(file) < 2 * rate: return None
            return np.memmap(file, np.int16, "r")
        os.environ["TAKEEDITOR_FFMPEG"] = a.ffmpeg
        from render_common import own_clock                      # as edit_take.py reads it: the sound starts with the picture
        take = own_clock(a.take, os.path.join(folder, "take.wav"))
        own, own_low = sound(take, RATE, "own"), sound(take, LOW, "own8")
        if own is None or own_low is None:
            print("TRACK the take's sound could not be read"); return 3
        def lined(path, name, fill, level=1.0):
            x, low = sound(path, RATE, name), sound(path, LOW, name + "8")
            plan = line_up(own_low / 32768, low / 32768) if low is not None and x is not None else None
            if not plan: return None, None
            plan["gain"] /= level                              # fill may have a level of its own
            out = np.memmap(os.path.join(folder, name + "t"), np.int16, "w+", shape=(len(own),))
            write(plan, x, fill, out)
            print("TRACK %s: %.3f s apart, drift %.1f ms, %.1f s filled from the take's own sound" % (name, plan["apart"], plan["drift"], plan["filled"]))
            return out, plan
        voice, air, mixed, level = own, None, None, 1.0
        if a.raw:
            voice, plan = lined(a.raw, "raw", own)
            if plan is None:
                print("TRACK " + json.dumps(dict(said, main=None))); return 0
            level = plan["gain"]
            said.update(main="raw", **{k: round(plan[k], 4) for k in ("filled", "apart", "drift")})
        if a.second:
            air, plan = lined(a.second, "second", voice, level)
            if plan is not None:
                mixed = np.memmap(os.path.join(folder, "mixed"), np.int16, "w+", shape=(len(own),))
                if blend(voice, air, mixed, a.cross): voice, said["second"] = mixed, True
        if said["main"] == "raw" or said["second"]:
            import wave
            with wave.open(a.out + ".part", "wb") as f:
                f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
                for i in range(0, len(voice), 1 << 22): f.writeframes(voice[i:i + (1 << 22)].astype("<i2").tobytes())
            os.replace(a.out + ".part", a.out)
        del own, own_low, voice, air, mixed                     # Windows cannot remove a file that is still mapped
    print("TRACK " + json.dumps(said))
    return 0


if __name__ == "__main__":
    sys.exit(main())
