"""The last step for any finished sound: one loudness, and no peak above the ceiling. numpy only, so that it also runs
in Blender's Python. SPDX-License-Identifier: GPL-3.0-or-later

    y, report = master(x, sr, lufs=-14.0, peak=-1.5)      x: float samples, (n,) or (n, channels)
    measure(x, sr) -> {"lufs", "true_peak"}               for example of the sound decoded from the finished file

Do this once, after the music. The loudness is BS.1770 with gating. The peak is the true peak: what a player's
converter makes between the samples, found at four times the rate. Every attempt starts from the sound as it came in,
so the limiter never works on its own result. The length and the timing do not change.
"""
import functools

import numpy as np

BLOCK = 1 << 19                                   # samples worked on at a time: an hour must not need gigabytes
LOOK, RELEASE = 5, 120                            # ms: the gain falls this long before a peak, and recovers after it
MARGIN = 0.05                                     # dB kept free, for what four times the rate still misses


def _channels(x):
    x = np.asarray(x)
    if x.dtype.kind != "f": raise TypeError("float samples are needed, -1 to 1")
    return x[:, None] if x.ndim == 1 else x


def _db(v): return 10 * np.log10(np.maximum(v, 1e-14))


@functools.lru_cache(4)
def _k_filter(sr):
    """BS.1770's two filters as one impulse response. It has faded far below hearing after a sixth of a second."""
    f0, gain, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = np.tan(np.pi * f0 / sr); vh = 10 ** (gain / 20); vb = vh ** 0.4996667741545416; a0 = 1 + k / q + k * k
    one = ([(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0],
           [2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0])
    f0, q = 38.13547087602444, 0.5003270373238773; k = np.tan(np.pi * f0 / sr); a0 = 1 + k / q + k * k
    two = ([1.0, -2.0, 1.0], [2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0])
    h = [1.0] + [0.0] * (sr // 6)
    for b, a in (one, two):
        out = []; x1 = x2 = y1 = y2 = 0.0
        for v in h:
            y = b[0] * v + b[1] * x1 + b[2] * x2 - a[0] * y1 - a[1] * y2
            x2, x1, y2, y1 = x1, v, y1, y; out.append(y)
        h = out
    return np.array(h)


def _tenths(x, sr, gain=None):
    """energy of the K-weighted sound in every tenth of a second, all channels together. gain: one value per ms"""
    h = _k_filter(sr); step = sr // 10; n = 1 << 17                          # small pieces: four times faster than big ones
    while n < len(h) + step: n *= 2
    size = (n - len(h)) // step * step; H = np.fft.rfft(h, n); out = []
    for at in range(0, len(x), size):
        a = max(0, at - len(h) + 1); part = x[a:at + size].astype(np.float64)
        if gain is not None: part = part * _curve(gain, a, len(part), sr)[:, None]
        y = np.fft.irfft(np.fft.rfft(part, n, axis=0) * H[:, None], n, axis=0)[at - a:len(part)]
        k = len(y) // step
        out.append((y[:k * step] ** 2).reshape(k, step, x.shape[1]).sum(axis=(1, 2)))
    return np.concatenate(out) if out else np.zeros(0)


def _gated(tenths, sr):
    if len(tenths) < 4: return -70.0
    p = np.concatenate([[0], np.cumsum(tenths)]); ms = (p[4:] - p[:-4]) / (4 * (sr // 10))
    ms = ms[-0.691 + _db(ms) > -70]
    if not len(ms): return -70.0
    loud = ms[_db(ms) > _db(ms.mean()) - 10]
    return float(-0.691 + _db(loud.mean()))


def _peaks(x, sr):
    """the highest true peak in every millisecond, over all channels"""
    taps, over = 48, 4
    t = np.arange(-taps * over // 2, taps * over // 2 + 1) / over
    h = np.sinc(t) * np.kaiser(len(t), 8.0)
    ms = sr // 1000; count = -(-len(x) // ms); out = np.zeros(count); size = BLOCK // ms * ms
    for at in range(0, len(x), size):
        a, b = max(0, at - taps), min(len(x), at + size + taps); end = min(len(x), at + size)
        top = np.zeros(end - at)
        for c in range(x.shape[1]):
            v = x[a:b, c].astype(np.float64); top = np.maximum(top, np.abs(v[at - a:end - a]))
            for phase in range(1, over):
                f = h[phase::over]                # from sample i to the point phase/4 after it, or before it
                w = np.abs(np.convolve(v, f / f.sum(), "same"))[at - a:end - a]
                top = np.maximum(top, w); top[:-1] = np.maximum(top[:-1], w[1:]); top[1:] = np.maximum(top[1:], w[:-1])
        k = -(-len(top) // ms); padded = np.zeros(k * ms); padded[:len(top)] = top
        out[at // ms:at // ms + k] = padded.reshape(k, ms).max(axis=1)
    return out


def _gain(peaks, ceiling):
    """the limiter's gain per millisecond: down in time for every peak, smoothly, and slowly up again"""
    need = np.minimum(1, ceiling / np.maximum(peaks, 1e-9)); reach = LOOK + 1
    wide = np.pad(need, reach, constant_values=1.0)
    low = np.lib.stride_tricks.sliding_window_view(wide, 2 * reach + 1).min(axis=1)
    out = np.empty(len(low)); now = 1.0; up = 1 - np.exp(-1 / RELEASE)
    for i, v in enumerate(low.tolist()):
        now = v if v < now else min(v, now + (1 - now) * up); out[i] = now
    w = np.hanning(2 * LOOK + 3)[1:-1]
    return np.convolve(np.pad(out, LOOK, mode="edge"), w / w.sum(), "valid")


def _curve(gain, start, count, sr):
    """the gain for each sample from `start`, in straight lines between the milliseconds"""
    return np.interp((np.arange(start, start + count) + 0.5) / (sr // 1000) - 0.5, np.arange(len(gain)), gain)


def measure(x, sr):
    x = _channels(x)
    if not len(x): return dict(lufs=-70.0, true_peak=-140.0)
    return dict(lufs=_gated(_tenths(x, sr), sr), true_peak=float(2 * _db(_peaks(x, sr).max())))


def master(x, sr, lufs=-14.0, peak=-1.5, squash=None):
    """Returns (y, report): y as float32, in the shape of x. squash: the most dB the limiter may take off the loudest
    moment; the result is then quieter than asked rather than squashed (for a finished recording from elsewhere).
    report: before, lufs, true_peak, gain (dB given), limited (dB the limiter took at the loudest moment), reached
    (whether the loudness is within 0.1 of what was asked)."""
    v = _channels(x)
    if not np.isfinite(v).all(): raise ValueError("the sound holds values that are not numbers")
    before = _gated(_tenths(v, sr), sr) if len(v) else -70.0
    report = dict(before=before, lufs=before, true_peak=-140.0, gain=0.0, limited=0.0, reached=False)
    if before <= -69:                                                       # silence: nothing to make louder
        if len(v): report["true_peak"] = float(2 * _db(_peaks(v, sr).max()))
        return np.array(x, np.float32), report
    peaks = _peaks(v, sr); top = float(2 * _db(peaks.max())); ceiling = 10 ** ((peak - MARGIN) / 20)
    most = np.inf if squash is None else peak - top + squash
    want = min(lufs - before, most)
    for _ in range(12):
        loud = 10 ** (want / 20); g = _gain(peaks * loud, ceiling) * loud
        now = _gated(_tenths(v, sr, g), sr); off = lufs - now
        if abs(off) < 0.05 or (off > 0 and want >= most): break
        step = min(want + off, most, lufs - before + 9)                     # rather a little quiet than crushed
        if step == want: break
        want = step
    y = np.empty(v.shape, np.float32)
    for at in range(0, len(v), BLOCK):
        part = v[at:at + BLOCK]; y[at:at + BLOCK] = part * _curve(g, at, len(part), sr)[:, None]
    report.update(lufs=now, true_peak=float(2 * _db(_peaks(y, sr).max())), gain=float(want),
                  limited=float(-20 * np.log10((g / loud).min())), reached=bool(abs(lufs - now) < 0.1))
    return y.reshape(np.shape(x)), report
