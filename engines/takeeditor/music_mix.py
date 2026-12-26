"""The sound arithmetic of the music step: where somebody speaks, how far down the music goes, and the mix. numpy only,
nothing runs on import. SPDX-License-Identifier: GPL-3.0-or-later

    heard(x)                        where the sound itself says that somebody speaks: [(t0, t1)] in seconds
    same_sound(video, voice)        is the voice file what the video plays, and how many samples apart are they?
    Voice(samples, lag, length)     the voice, laid where the video has it, always two channels
    Layer(cue, track, end, busy)    one piece of music in its place; .set_level(voice_level) turns it to the asked level
    mix(voice, layers, a, b)        the samples a to b of the whole. The same samples whatever a and b are

All sound is float, 48,000 a second. A Layer and a Voice are read in slices, like an array, so an hour is never in
memory at once. "Under" and "gap" are LU: the loudness of BS.1770 over the stretches they speak of, not over the whole
track. A track that swells or hits hard is held back: over any 3 s it is at most 2 LU louder than asked, over any second at most 4.
"""
import numpy as np
from voice_master import BLOCK, _tenths

RATE = 48000
TICK, TENTH = RATE // 100, RATE // 10             # the gain is drawn every 10 ms, loudness is counted every 100 ms
GAP = 1.5                                         # s: only a longer silence lets the music come up
DOWN, WAIT, UP = 0.5, 0.15, 1.0                   # s: down before the first word; after the last one a moment, then slowly up
BOOST = 12.0                                      # dB a nearly silent stretch of a track may be lifted above the track's own level
LOUDER = ((3, 2.0), (1, 4.0))                     # (s, LU): over so long, music is never more than so much louder than asked
LONG = 3                                          # s a stretch must last to be measured by itself: shorter, and one beat would decide
SILENT = -69.0


def db(v): return 10 * np.log10(np.maximum(v, 1e-14))


# ---- where somebody speaks
def join(spans, gap=0.0):
    """in order, and one where they touch or lie closer than `gap`"""
    out = []
    for a, b in sorted((float(a), float(b)) for a, b in spans if b > a):
        if out and a - out[-1][1] <= gap: out[-1][1] = max(out[-1][1], b)
        else: out.append([a, b])
    return [tuple(s) for s in out]


def heard(x, sr=RATE):
    """Speech by its level alone: a safeguard for words that nobody wrote down. Breaths and clicks do not count."""
    n = sr // 50; w = np.hanning(n)[:, None]; f = np.fft.rfftfreq(n, 1 / sr); band = (f >= 150) & (f <= 4000); out = []
    size = BLOCK // n * n
    for at in range(0, len(x) // n * n, size):
        v = np.asarray(x[at:min(at + size, len(x) // n * n)], np.float32)
        v = v.mean(axis=1) if v.ndim == 2 else v
        out.append((np.abs(np.fft.rfft(v.reshape(-1, n) * w.T, axis=1)[:, band]) ** 2).sum(axis=1) * 2 / (w ** 2).sum() / n)
    if not out: return []
    l = db(np.concatenate(out)); hi = np.percentile(l, 95); lo = max(np.percentile(l, 8), hi - 45)
    top = np.percentile(l, 99.5)
    if top < -60: return []
    if top - hi > 20: hi = top; lo = max(lo, hi - 45)                         # a few words in a long silence
    on = np.concatenate([[False], l > lo + max(8.0, 0.45 * (hi - lo)), [False]])
    edge = np.flatnonzero(on[1:] != on[:-1]).reshape(-1, 2) * 0.02
    return [(max(0.0, a - 0.06), b + 0.06) for a, b in join(edge, 0.2) if b - a >= 0.1]


# ---- loudness of some stretches only
def loudness(tenths, mask=None):
    """BS.1770 with its gates, over the 0.4 s blocks that lie wholly inside the mask (one bool per tenth). None: no such block"""
    if len(tenths) < 4: return None
    p = np.concatenate([[0.0], np.cumsum(tenths)]); ms = (p[4:] - p[:-4]) / (4 * TENTH)
    if mask is not None:
        m = np.concatenate([[0], np.cumsum(mask)]); ms = ms[m[4:] - m[:-4] == 4]
    if not len(ms): return None
    ms = ms[-0.691 + db(ms) > -70]
    if not len(ms): return -70.0
    return float(-0.691 + db(ms[db(ms) > db(ms.mean()) - 10].mean()))


def tenths_of(x): return _tenths(x, RATE)


def mask_of(spans, count):
    """one bool per tenth of a second: it lies in one of the spans"""
    m = np.zeros(count, bool)
    for a, b in spans: m[max(0, int(np.ceil(a * 10 - 1e-6))):max(0, int(b * 10 + 1e-6))] = True
    return m


def voice_level(tenths, spans):
    """the voice's loudness while somebody speaks, or None when nobody does"""
    l = loudness(tenths, mask_of(spans, len(tenths)))
    if l is None and spans: l = loudness(tenths, mask_of([(a - 0.2, b + 0.2) for a, b in spans], len(tenths)))      # one short word
    return l if l is not None and l > SILENT else None


# ---- the voice
class Voice:
    """`length` samples in two channels (ch=1: one, to be measured at half the work). lag: sample i of the video is
    sample i - lag of the file."""
    def __init__(self, samples, lag=0, length=None, ch=2):
        self.x = samples if np.ndim(samples) == 2 else samples[:, None]
        self.lag = int(lag); self.shape = (int(len(self.x) + lag if length is None else length), ch)

    def __len__(self): return self.shape[0]

    def __getitem__(self, s):
        a, b, _ = s.indices(len(self)); y = np.zeros((max(0, b - a), self.shape[1]), np.float32)
        i, j = max(0, a - self.lag), min(len(self.x), b - self.lag)
        if j > i: y[i + self.lag - a:j + self.lag - a] = self.x[i:j]
        return y


def _mono(x, a, b): v = np.asarray(x[max(0, a):max(0, b)], np.float64); return v.mean(axis=1) if v.ndim == 2 else v


def lag_of(ref, x, reach=RATE // 2, window=8 * RATE):
    """(samples x is ahead of ref: ref[i] is x[i - lag], how alike they are 0 to 1), from the loudest stretch of x"""
    n = min(len(ref), len(x)); window = min(window, n)
    if window < TENTH: return None, 0.0
    steps = range(0, n - window + 1, max(1, window // 2))
    at = max(steps, key=lambda s: float((_mono(x, s, s + window)[::7] ** 2).sum()))
    v = _mono(x, at, at + window); a = max(0, at - reach); r = _mono(ref, a, at + window + reach); r = np.pad(r, (0, at + window + reach - a - len(r)))
    size = 1 << int(np.ceil(np.log2(len(r) + len(v))))
    c = np.fft.irfft(np.fft.rfft(r, size) * np.conj(np.fft.rfft(v, size)), size)[:max(1, len(r) - len(v) + 1)]
    p = np.concatenate([[0.0], np.cumsum(r ** 2)]); e = np.sqrt(np.maximum((p[len(v):] - p[:-len(v)])[:len(c)], 1e-12) * max((v ** 2).sum(), 1e-12))
    c = c / e; k = int(np.argmax(c))
    return a + k - at, float(c[k])


def same_sound(video, voice):
    """(lag, None) when the voice file is what the video plays, from the first second to the last, else (None, why).
    Looked at second by second: a cut that was made again since would show in one of them."""
    if abs(len(video) - len(voice)) > RATE // 10: return None, "it is not as long as the video's sound"
    lag, like = lag_of(video, voice)
    if lag is None or like < 0.9: return None, "it is not the sound that is in the video"
    rows = []
    for at in range(0, len(voice) - RATE // 2, RATE):
        i = max(at, -lag); v = _mono(voice, i, at + RATE); r = _mono(video, i + lag, at + RATE + lag); n = min(len(v), len(r)); v, r = v[:n], r[:n]
        if n: rows.append((float((v * v).sum()), float((r * r).sum()), float((v * r).sum())))
    vv, rr, vr = np.array(rows).T; turn = vr.sum() / vv.sum(); loud = np.maximum(vv * turn ** 2, rr); on = loud > loud.max() * 1e-3
    alike = vr[on] / np.sqrt(np.maximum(vv[on] * rr[on], 1e-20)); step = db(rr[on]) - db(vv[on] * turn ** 2)
    if alike.min() < 0.95 or np.abs(step).max() > 1.0: return None, "it differs from the sound in the video at %d s" % np.flatnonzero(on)[np.argmin(alike) if alike.min() < 0.95 else np.argmax(np.abs(step))]
    return lag, None


# ---- the music
def _smooth(v): return 0.5 - 0.5 * np.cos(np.pi * np.clip(v, 0, 1))


def openness(busy, t0, t1, ticks, dips=True):
    """0 = down under the voice, 1 = up where nobody speaks, for every tick of a cue. It comes up only in silences longer
    than GAP, waits a moment after the last word, and is down again when the next one starts."""
    s = np.zeros(ticks)
    if not dips: return s
    t = t0 + (np.arange(ticks) + 0.5) * TICK / RATE; edge = t0
    for a, b in join(busy, GAP) + [(t1, None)]:
        if b is not None and (b <= t0 or a >= t1): continue
        if b is None or a > edge:
            left, right = edge, min(a, t1)
            if right - left > GAP or (left == t0 and b is None):
                rise = np.ones(ticks) if left == t0 else _smooth((t - left - WAIT) / UP)
                fall = np.ones(ticks) if b is None else _smooth((right - t) / DOWN)
                part = (t >= left) & (t < right); s[part] = np.minimum(rise, fall)[part]
        if b is not None: edge = max(edge, b)
    return s


class Layer:
    """cue: {"t0", "t1", "under", "gap", "dips", "fade_in", "fade_out", "loop"}; track: samples (n, 2); end: the video's
    length in samples; busy: where somebody speaks, in seconds of the video. A slice of it is the track in its place, not
    yet turned; sound(a, b) is what goes into the mix."""
    def __init__(self, cue, track, end, busy):
        self.cue, self.track = cue, track; self.at = int(round(cue["t0"] * RATE)); n = len(track)
        want = min(int(round(cue["t1"] * RATE)), end) - self.at
        self.cross = min(2 * RATE, n // 4) if cue.get("loop") and n < want else 0
        self.period = n - self.cross
        self.shape = (max(0, want if self.cross else min(want, n)), 2)
        total = len(self); fi, fo = (max(0.01, float(cue.get(k) or 0)) * RATE for k in ("fade_in", "fade_out"))
        squeeze = min(1.0, total / (fi + fo)); self.fi, self.fo = max(1.0, fi * squeeze), max(1.0, fo * squeeze)
        self.open = openness(busy, cue["t0"], cue["t0"] + total / RATE, -(-total // TICK), cue.get("dips", True))
        self.low = self.high = np.zeros(len(self.open)); self.levels = (0.0, 0.0); self.tenths = None; self.off = []
        self.into = 0                             # the sample of the file where `track` begins

    def __len__(self): return self.shape[0]

    def __getitem__(self, s):
        a, b, _ = s.indices(len(self))
        if not self.cross: return np.asarray(self.track[a:b], np.float32)
        y = np.zeros((max(0, b - a), 2), np.float32)
        for k in range(a // self.period, max(a, b - 1) // self.period + 1):          # each turn, with the tail of the one before under its start
            start = k * self.period; i, j = max(a, start), min(b, start + self.period)
            if j <= i: continue
            part = np.array(self.track[i - start:j - start], np.float32); c = min(j, start + self.cross) - i
            if k and c > 0:
                w = np.pi / 2 * (np.arange(i, i + c) - start + 0.5)[:, None] / self.cross
                part[:c] = part[:c] * np.sin(w) + self.track[self.period + i - start:self.period + i - start + c] * np.cos(w)
            y[i - a:j - a] = part
        return y

    def fade(self, i):
        return _smooth((i + 0.5) / self.fi) * _smooth((len(self) - i - 0.5) / self.fo)

    def turn(self, i):
        """dB at each sample: down, up, or on the way"""
        if not len(self.open): return np.zeros(len(i))
        return np.interp(i / TICK - 0.5, np.arange(len(self.open)), self.low + (self.high - self.low) * self.open)

    def gain(self, a, b):
        """what each sample is multiplied by"""
        i = np.arange(a, b, dtype=np.float64)
        return (10 ** (self.turn(i) / 20) * self.fade(i)).astype(np.float32)

    def set_level(self, voice, tenths=None):
        """Turns the music so that it lies `under` and `gap` below the voice. Every stretch of LONG seconds or more is
        measured by itself; between two stretches the level glides. Where the track is louder than LOUDER allows, it is
        turned down further.
        False: the part that is used holds no sound."""
        self.tenths = t = tenths_of(self) if tenths is None else tenths; k = len(t); i = np.arange(k) * TENTH
        clear = (self.fade(i) > 0.99) & (self.fade(i + TENTH - 1) > 0.99)
        whole = loudness(t, clear)
        if whole is None or whole <= SILENT: whole = loudness(t)
        if whole is None: whole = -0.691 + float(db(t.mean() / TENTH)) if k else -70.0          # shorter than one 0.4 s block
        if whole <= SILENT: return False
        self.off, s = [], self.open[:k * 10].reshape(k, 10); curves, levels = [], []
        for name, on in (("under", s.max(axis=1) < 0.01), ("gap", s.min(axis=1) > 0.99)):
            on = on & clear; far = self.cue[name] if self.cue.get("dips", True) else self.cue["under"]
            all_ = loudness(t, on); all_ = whole if all_ is None else all_; at, to = [], []
            for a, b in np.flatnonzero(np.diff(np.concatenate([[0], on, [0]]))).reshape(-1, 2):
                here = loudness(t[a:b]) if b - a >= LONG * 10 else None; here = all_ if here is None else here; use = max(here, whole - BOOST)
                if use - here > 1: self.off.append((name, use - here, self.cue["t0"] + a / 10))
                at += [a * 10, b * 10 - 1]; to += [voice - far - use] * 2
            levels.append(voice - far - max(all_, whole - BOOST))
            curves.append(np.interp(np.arange(len(self.open)), at, to) if at else np.full(len(self.open), levels[-1]))
        self.low, self.high = curves; self.levels = tuple(levels)
        cut = self._too_loud(voice); self.low, self.high = self.low - cut, self.high - cut
        return True

    def _too_loud(self, voice):
        """how many dB more to turn down, for every tick, so that LOUDER holds everywhere: smooth, and never too little"""
        k = len(self.tenths); ticks = np.arange(len(self.open)); slide = np.lib.stride_tricks.sliding_window_view
        if not k: return np.zeros(len(ticks))
        up = np.interp(np.arange(k) * 10 + 4.5, ticks, self.open) if self.cue.get("dips", True) else 0.0
        asked = voice - self.cue["under"] + (self.cue["under"] - self.cue["gap"]) * up
        over = np.concatenate([[0.0], np.cumsum(self.energy() / TENTH / 10 ** ((asked + 0.691) / 10))]); cut = np.zeros(k)
        for seconds, most in LOUDER:
            n = min(k, seconds * 10); far = np.maximum(0.0, db((over[n:] - over[:-n]) / n) - most)       # of every window
            cut = np.maximum(cut, slide(np.pad(far, n - 1), n).max(axis=1))                             # of every tenth: the worst window it is in
        if not cut.any(): return np.zeros(len(ticks))
        r = 5; w = np.hanning(2 * r + 3)[1:-1]; w /= w.sum(); wide = lambda v: slide(np.pad(v, r, mode="edge"), 2 * r + 1)
        return np.interp(ticks, np.arange(k) * 10 + 4.5, wide(wide(cut).max(axis=1)) @ w)

    def places(self):
        """[[sample of the video, dB]]: how far the track is turned, as straight lines between points. Nowhere more than
        0.25 dB from what is in the mix. The fades are not in it."""
        db_ = self.low + (self.high - self.low) * self.open; at = self.at + (np.arange(len(db_)) + 0.5) * TICK; keep, k = [0] if len(db_) else [], 0
        while k < len(db_) - 1:
            lo, hi, j = -np.inf, np.inf, k + 1               # the steepest and the flattest line that still pass every point on the way
            for i in range(k + 1, len(db_)):
                far = i - k; a, b = (db_[i] - 0.25 - db_[k]) / far, (db_[i] + 0.25 - db_[k]) / far; here = (db_[i] - db_[k]) / far
                if lo <= here <= hi: j = i
                lo, hi = max(lo, a), min(hi, b)
                if lo > hi: break
            k = j; keep.append(k)
        return [[int(at[i]), round(float(db_[i]), 2)] for i in keep]

    def sound(self, a, b): return self[a:b] * self.gain(a, b)[:, None]

    def energy(self):
        """per tenth, as it goes into the mix"""
        mid = np.arange(len(self.tenths)) * TENTH + TENTH // 2
        return self.tenths * (10 ** (self.turn(mid) / 20) * self.fade(mid)) ** 2


def bounds(x):
    """(a, b): the samples that hold sound. Silence at a track's ends would be a hole at every turn of a loop"""
    top = max((float(np.abs(x[i:i + BLOCK]).max()) for i in range(0, len(x), BLOCK)), default=0.0)
    if top <= 0: return 0, len(x)
    def first(steps):
        for i in steps:
            on = np.flatnonzero(np.abs(x[i:i + BLOCK]).max(axis=1) > top * 1e-3)
            if len(on): return i + on
    return int(first(range(0, len(x), BLOCK))[0]), int(first(reversed(range(0, len(x), BLOCK)))[-1]) + 1


# ---- the mix
def mix(voice, layers, a, b):
    """The voice is added to, never changed."""
    y = np.array(voice[a:b], np.float32)
    for l in layers:
        i, j = max(a, l.at), min(b, l.at + len(l))
        if j > i: y[i - a:j - a] += l.sound(i - l.at, j - l.at)
    return y


def expected(voice_tenths, layers):
    """the loudness of the whole mix, from the tenths alone: a preview is then turned as the whole video will be"""
    t = np.array(voice_tenths, np.float64)
    for l in layers:
        e = l.energy(); at = int(round(l.at / TENTH)); n = min(len(e), len(t) - at)
        if n > 0: t[at:at + n] += e[:n]
    return loudness(t)
