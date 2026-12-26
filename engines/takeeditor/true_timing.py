"""Exact frame rates, the room's noise level, and whether an edit's picture keeps step with its sound.

Shared by the engine scripts (inside Blender and outside it) and by studio/jobs/grade_timing.py, so they all count the
same frames. A camera's 29.97 is 30000/1001: calling it 30 moves the picture 1 ms ahead for every second of the take.
"""
from fractions import Fraction

RATES = [Fraction(n, 1001) for n in (24000, 30000, 48000, 60000, 120000)] + [Fraction(n) for n in (24, 25, 30, 48, 50, 60, 100, 120)]
SILENT = -90.0            # dBFS: under one step of 16-bit sound. No room is this quiet: the sound was muted or left out.


def exact_rate(fps):
    """the frame rate as an exact fraction, from a rounded figure (23.976, 29.97003, "30000/1001")"""
    r = Fraction(fps) if isinstance(fps, str) else Fraction(float(fps))
    if r <= 0: raise ValueError("a video needs a frame rate above zero")
    near = min(RATES, key=lambda s: abs(s - r))
    return near if abs(near - r) <= near / 100000 else r.limit_denominator(1001)


def plain(rate):
    """a rate for a JSON file or a sum: 30, or 29.97002997002997"""
    return int(rate) if rate.denominator == 1 else float(rate)


def on_frame(t, fps):
    """the time of the frame nearest to t: a cut can only fall there"""
    rate = plain(exact_rate(fps))
    return round(round(float(t) * rate) / rate, 3)


def text(rate):
    """a rate for ffmpeg: 30, or 30000/1001"""
    return str(rate)


def sound_range(db):
    """(the room's level, the level of loud speech) from short blocks in dBFS. Total silence is not the room: counted
    in, it put the floor at -140 dB and every real pause above the line between voice and room. It is still a pause."""
    import numpy as np
    heard = np.asarray(db); heard = heard[heard > SILENT]
    if not len(heard): return SILENT, SILENT
    return float(np.percentile(heard, 5)), float(np.percentile(heard, 95))


def without_muted_end(x, sr, keep=0.5):
    """the sound (floats, 1.0 = full scale) without a totally silent end, less `keep` seconds of it. Given only silence,
    speech recognition makes words up, and hangs the last real one on the far side of it. Only samples within one step
    of 16-bit zero are left out, so the quietest speech stays; a sound with no such end comes back as it is."""
    import numpy as np
    heard = np.flatnonzero(np.abs(x) > 1.5 / 32768)
    return x[:heard[-1] + 1 + int(keep * sr)] if len(heard) else x


def words_inside(chunks, seconds):
    """speech recognition's words, less any that start at or after the end of the sound it was given; one that runs over
    the end stops there. (Dec 22: four words at 195.65 s of a 176 s file.)"""
    out = []
    for c in chunks:
        t0, t1 = c["timestamp"]
        if t0 is not None and t0 >= seconds: continue
        out.append(dict(c, timestamp=(t0, seconds)) if t1 is not None and t1 > seconds else c)
    return out


def at_rate(frame, part, rate):
    """a piece's frame number (counted at its own file's rate, src_fps) as the frame at the same moment at `rate`: what a
    program that places every file on one clock wants. An account without src_fps was counted at the edit's rate."""
    return int(round(frame * exact_rate(rate) / exact_rate(part.get("src_fps") or rate)))


def picture_drift(S, take_fps, shown_fps, late=0.0, cam2=None, pickups=()):
    """(seconds the picture leads its sound by at the worst place, where in the video), from edit_take.py's own account
    of the pieces (<name>_segs.json), the take's rate and the rate the finished video really plays at. `late` is the
    correction the plan asked for; `cam2` and `pickups` are the plan's own entries (rate, start, correction). An older
    video shows one frame of the source for each of its own, whatever the source's rate, so a file at another rate falls
    out of step. From version 2 of the account on, such a file is shown by its time. None when the account holds no piece."""
    worst = None; shown = float(exact_rate(shown_fps))
    for p in S.get("parts") or []:
        if not p["n"]: continue
        mid = (p["rec"] + p["n"] / 2.0) / shown                            # the sound piece this shot sits in
        kind = "pick" if p["kind"] == "pick" else "take"                   # the second camera is shown over the take's sound
        sg = next((g for g in S["segs"] if g[0] == kind and g[5] <= mid < g[5] + g[2] - g[1]), None)
        if sg is None: continue
        clip = {"fps": take_fps, "picture_late": late}
        if p["kind"] == "cam2": clip = cam2 or {}
        elif kind == "pick": clip = pickups[sg[3]] if sg[3] < len(pickups) else {}
        # an older edit of a graded take: its picture had been resampled to the edit's own rate
        own = float(exact_rate(p.get("src_fps") or (S["fps"] if p.get("graded") else clip.get("fps") or take_fps)))
        # (a piece that stays within half a frame is still shown one for one)
        timed = S.get("version", 1) >= 2 and abs(p["n"] / own - p["n"] / float(exact_rate(S["fps"]))) >= 0.5 / float(exact_rate(S["fps"]))
        for k in (0, p["n"] - 1):
            t = (p["rec"] + k) / shown
            # the moment of the sound, in the picture's own file: a second camera started `lag` seconds after the take
            want = sg[1] + t - sg[5] - clip.get("lag", 0.0) + clip.get("picture_late", 0.0)
            lead = (p["in"] / own + k / shown if timed else (p["in"] + k) / own) - want
            if worst is None or abs(lead) > abs(worst[0]): worst = (lead, t)
    return worst


def lips_say(curves, grid):
    """What lip_sync.py's curves say (one for each word: how open the mouth is, at `grid` seconds from the burst). `late` is
    given only for a dip that chance does not make: 12 words, clear, deeper than all but 1% of the dips the same curves give
    when each is moved along by any amount, and at the same place (100 ms) in 80% of new draws of the words."""
    import numpy as np
    n = len(curves); res = {"late": None, "words": n, "depth": 0.0}
    if n < 8: return res
    C, grid = np.asarray(curves, np.float32), np.asarray(grid); g = C.shape[1]

    def dip(m):
        c = 0.25 * m[..., :-2] + 0.5 * m[..., 1:-1] + 0.25 * m[..., 2:]; inner = c[..., 1:-1]
        return c, inner.argmin(-1) + 2, np.median(c, -1) - inner.min(-1)
    c, k, deep = dip(C.mean(0)); rng = np.random.default_rng(0)                         # the same words always give the same answer
    moved = dip(np.array([np.take_along_axis(C, (np.arange(g) + rng.integers(g, size=(n, 1))) % g, 1).mean(0) for _ in range(1000)]))[2]
    drawn = dip(np.array([C[rng.integers(n, size=n)].mean(0) for _ in range(500)]))[1]
    said = round(float(grid[k]) + 0.08, 3)                                              # in step = most shut 80 ms before the burst
    res.update(depth=round(float(deep / (c.std() + 1e-9)), 2), reading=said, chance=round(float((1 + (moved >= deep).sum()) / 1001), 4),
               holds=round(float((np.abs(grid[drawn] - grid[k]) <= 0.101).mean()), 2),
               curve=[[round(float(t), 3), round(float(v), 3)] for t, v in zip(grid[1:-1], c)])
    if n >= 12 and res["depth"] >= 2.5 and res["chance"] < 0.01 and res["holds"] >= 0.8 and abs(said) <= 0.9: res["late"] = said
    return res


def cameras_say(each):
    """What cam_sync.py's stretches ([[seconds, likeness], ...]) say together: {"b_after_a": seconds or None, "windows",
    "spread"}. Two movements that have nothing to do with each other are alike somewhere too, so at least three stretches,
    and half of all that were compared, must be alike and must agree."""
    import numpy as np
    good = [e[0] for e in each if e[1] >= 0.3]; res = {"b_after_a": None, "windows": len(good)}
    if len(good) >= 3: res["spread"] = round(float(np.percentile(good, 75) - np.percentile(good, 25)), 3)
    if len(good) >= max(3, len(each) / 2) and res["spread"] <= 0.07: res["b_after_a"] = round(float(np.median(good)), 3)
    return res


def sound_lag(xa, xb, sr=16000, most=5.0):
    """How long after recording a recording b was started, from the sound both heard: {"lag": seconds or None, "peak",
    "by", "map": [[a's second, lag], ...], "drift": seconds the lag changes over the file}. None = it could not be measured;
    nothing is assumed then. The map says the lag along the file: two cameras' clocks do not run quite alike. A drift of 0
    with "drift_measured" False is not a finding: fewer than two places along the file could be compared."""
    import numpy as np
    n = min(len(xa), len(xb), sr * 180); h = sr // 200
    env = lambda x: np.log(np.sqrt((x[:len(x) // h * h].reshape(-1, h) ** 2).mean(1)) + 1e-4 * max(1.0, np.abs(x).max()))
    out = {"lag": None, "peak": 0.0, "by": "", "map": [], "drift": 0.0, "drift_measured": False}

    def match(a, b, near, reach, rate):
        """(lag, peak) of the best match of b's sound in a's, looked for at `near` give or take `reach` seconds"""
        m = max(len(a), len(b)); a, b = a - a.mean(), b - b.mean()
        c = np.fft.irfft(np.fft.rfft(a, 2 * m) * np.conj(np.fft.rfft(b, 2 * m)))
        lo, hi = int(round((near - reach) * rate)), int(round((near + reach) * rate)); w = c[np.arange(lo, hi + 1) % (2 * m)]
        k = int(np.argmax(w))
        return (lo + k) / rate, float(w[k] / (np.sqrt((a ** 2).sum() * (b ** 2).sum()) + 1e-9)), w

    def one_place(w):
        """a hum both microphones hear is as alike a wave later, and a wave after that: it says nothing about when"""
        k = int(np.argmax(w)); far = np.r_[w[:max(0, k - sr // 25)], w[k + sr // 25 + 1:]]
        return not len(far) or far.max() < 0.9 * w[k]
    if n < sr: return out
    a, b = np.asarray(xa[:n], np.float32), np.asarray(xb[:n], np.float32)
    lag, peak, w = match(a, b, 0.0, most, sr)
    size, full = 20 * sr, min(len(xa), len(xb))
    if peak < 0.2 and full > 2 * size:                 # two clocks drifting apart blur the match over minutes, not over 20 s
        lag, peak, w = match(np.asarray(xa[:size], np.float32), np.asarray(xb[:size], np.float32), 0.0, most, sr)
    if peak >= 0.2 and one_place(w): out.update(lag=lag, peak=round(peak, 3), by="sound")
    else:                                              # another microphone hears another sound, but as loud at the same moments
        lag, peak2, w = match(env(a), env(b), 0.0, most, 200.0)
        k = int(np.argmax(w)); far = np.r_[w[:max(0, k - 60)], w[k + 61:]]
        if peak2 >= 0.5 and (not len(far) or far.max() < 0.8 * w[k]): out.update(lag=lag, peak=round(peak2, 3), by="loudness")
        else: out["peak"] = round(max(peak, 0.0), 3); return out
    # along the file, a stretch each minute: 20 s of the sound itself, or a minute of its loudness
    loud = out["by"] == "loudness"; size, least = (60 * sr, 0.5) if loud else (size, 0.2); now, seen = out["lag"], []
    for t in range(0, max(1, full - size), 60 * sr):
        i = max(0, t + int(now * sr)); p, q = np.asarray(xa[i:i + size], np.float32), np.asarray(xb[t:t + size], np.float32)
        if min(len(p), len(q)) < size // 2: continue
        d, pk, w = match(env(p), env(q), 0.0, 0.3, 200.0) if loud else match(p, q, 0.0, 0.3, sr)
        if pk >= least and (loud or one_place(w)): now = i / sr - t / sr + d; seen.append([round((i + size / 2) / sr, 1), round(now, 4)])
    # clocks part by a few ms a minute. A place that no neighbour bears out found an echo, not the voice
    near = lambda j, k: 0 <= k < len(seen) and abs(seen[j][1] - seen[k][1]) <= 0.02 * max(1.0, abs(seen[j][0] - seen[k][0]) / 60)
    out["map"] = [v for j, v in enumerate(seen) if len(seen) == 1 or near(j, j - 1) or near(j, j + 1)]
    if len(out["map"]) > 1: out["drift"] = round(out["map"][-1][1] - out["map"][0][1], 4); out["drift_measured"] = True
    return out
