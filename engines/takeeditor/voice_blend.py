"""Blend two microphones that recorded the same voice: the close mic for the voice, the far mic for the top end.

    <tts>\\.venv\\Scripts\\python.exe voice_blend.py main.wav air.wav out.wav [--cross 6500]

A close mic (a headset) is clean and dry but may stop at 8 kHz; a laptop's mics reach higher but hear the room.
Adding them together would sound hollow, because each hears the voice at a different delay. So each does one job:
  main   everything below --cross Hz (6500, or lower for a mic that stops lower)
  air    everything above it, lined up with main (their clocks differ a little, so the delay is followed all the way),
         matched in level, and only opened while main hears speech, which keeps the far mic's room out of pauses
Where the air recording has nothing, main keeps its own top end. If the two cannot be lined up (not the same
performance), or air hears more room than voice up there, main is written unchanged and the exit code is 3.
Used by sound_check.py and edit_podcast.py; blend() is importable.
"""
import os, sys
import numpy as np
from scipy.ndimage import map_coordinates, maximum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfiltfilt, correlate, resample_poly
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voice_chain as vc

CROSS = 6500.0
FAR = 10                     # seconds: the recordings start at most this far apart
PIECE = 4                    # seconds lined up at a time
CLEAR = 15.0                 # dB: how far the voice must stand above the room in the band the air mic adds


def _match(air, seg):
    """where seg fits best in air: (the place, to a part of a sample; how alike they are there, 0 to 1; its sign)"""
    c = correlate(air, seg, "valid", method="fft"); e = np.concatenate([[0], np.cumsum(air ** 2)])
    here = np.maximum(e[len(seg):] - e[:-len(seg)], 1e-3 * e[-1] + 1e-12)
    c = c / np.sqrt(here[:len(c)] * (np.sum(seg ** 2) + 1e-12)); k = int(np.argmax(np.abs(c))); s = 1.0 if c[k] >= 0 else -1.0; off = 0.0
    if 0 < k < len(c) - 1:
        a, b, d = s * c[k - 1], s * c[k], s * c[k + 1]
        if a - 2 * b + d < 0: off = 0.5 * (a - d) / (a - 2 * b + d)
    return k + off, float(abs(c[k])), s


def align(main, air, sr):
    """(lag, match, sign): lag holds, for the middle of each piece of main, how many samples later air has it; None when
    the recordings do not belong together. match: how alike they are (0 to 1)."""
    step = PIECE * sr; q = sr // 4000; count = len(main) // step
    if count < 2 or len(air) < 2 * step: return None, 0.0, 1.0
    low = lambda v: sosfiltfilt(butter(4, [300, 1800], "bandpass", fs=sr / q, output="sos"), resample_poly(v, 1, q))
    head = min(len(main), 90 * sr); m4, a4 = low(main[:head]), low(air[:head + FAR * sr]); s4 = step // q; far = int(FAR * sr / q)
    level = np.array([np.mean(main[i * step:(i + 1) * step] ** 2) for i in range(count)]); spoken = level > 0.05 * np.percentile(level, 90)
    # 1. roughly, on the first minute and a half: pieces of one performance agree on the delay, others do not
    rough = []
    for i in range(min(count, len(m4) // s4)):
        lo, hi = max(0, i * s4 - far), min(len(a4), (i + 1) * s4 + far)
        if spoken[i] and hi - lo > s4: k, v, s = _match(a4[lo:hi], m4[i * s4:(i + 1) * s4]); rough.append((i, (lo + k) * q - i * step, v, s))
    if not rough: return None, 0.0, 1.0
    near = lambda r, t: abs(r[1] - t[1]) < (0.002 + 3e-4 * PIECE * abs(r[0] - t[0])) * sr        # clocks differ by 300 in a million at most
    best = max(rough, key=lambda t: sum(r[2] for r in rough if near(r, t))); same = [r for r in rough if near(r, best)]
    loud = 1e-3 * np.percentile(a4 ** 2, 95)

    def heard(i):                                                # air was recording at that time: a gap says nothing against it
        k = int((i * step + best[1]) / q); part = a4[max(0, k):max(0, k + s4)]
        return len(part) > 0.9 * s4 and np.mean(part ** 2) > loud
    rough = [r for r in rough if r in same or heard(r[0])]
    match = float(np.mean([r[2] for r in same])); sign = 1.0 if sum(r[2] * r[3] for r in same) >= 0 else -1.0
    if len(same) < max(2, 0.6 * len(rough)) or match < 0.2: return None, match if len(same) > 1 else 0.0, sign
    # 2. exactly, one piece after the other from the best one outward, so a delay that grows for an hour is followed
    bp = butter(4, [300, 3000], "bandpass", fs=sr, output="sos"); W = int(0.02 * sr); mb, ab = sosfiltfilt(bp, main), np.pad(sosfiltfilt(bp, air), W)
    lag = np.full(count, np.nan); start = max(same, key=lambda r: r[2])
    for way in (range(start[0], count), range(start[0], -1, -1)):
        now = start[1]
        for i in way:
            a = i * step + int(round(now)); b = a + step + 2 * W                 # ab begins W samples early
            if not spoken[i] or a < 0 or b > len(ab): continue
            k, v, s = _match(ab[a:b], mb[i * step:(i + 1) * step])
            if v > 0.25 and s == sign: lag[i] = now = a + k - W - i * step
    at = np.flatnonzero(np.isfinite(lag))
    if len(at) < 2: return None, match, sign
    got = lag[at]; slope = np.median([(got[j] - got[i]) / (at[j] - at[i]) for i in range(len(at)) for j in range(max(i + 1, len(at) // 2), len(at), 1 + len(at) // 40) if j > i] or [0.0])
    line = np.median(got - slope * at) + slope * np.arange(count)
    if np.mean(np.abs(got - line[at]) < 0.0005 * sr) >= 0.8: return line, match, sign            # two steady clocks: a straight line
    calm = np.array([np.median(got[max(0, i - 1):i + 2]) for i in range(len(got))])              # a gap in one of them, or a clock that wanders
    return np.interp(np.arange(count), at, calm), match, sign


def blend(main, air, sr, cross=None, clear_at=CLEAR):
    """returns (mixed, info). info["ok"] is False when the second mic would not help (mixed is then main, untouched);
    info["why"] says so in words. cross: Hz; without it the place is chosen from how high main hears.
    clear_at: dB, see CLEAR"""
    no = lambda why, match=0.0: (main, dict(ok=False, match=round(match, 2), why=why))
    if min(len(main), len(air)) < 2 * PIECE * sr: return no("one of the two recordings is too short")
    lag, match, sign = align(main, air, sr)
    if lag is None: return no("the two microphones do not line up", match)
    if cross is None:
        try: cross = min(CROSS, 0.8 * vc.measure(main[:90 * sr], sr)["reach"])
        except (IndexError, ValueError): return no("there is too little voice in it", match)
    top = min(cross, sr * 0.45); mid = (np.arange(len(lag)) + 0.5) * PIECE * sr
    al, there = np.zeros(len(main)), np.zeros(len(main), bool); slope = (lag[-1] - lag[0]) / (mid[-1] - mid[0])
    for a in range(0, len(main), 60 * sr):                       # a minute at a time: the places between samples, by spline
        i = np.arange(a, min(len(main), a + 60 * sr)); at = i + np.interp(i, mid, lag)
        at += np.where(i < mid[0], (i - mid[0]) * slope, np.where(i > mid[-1], (i - mid[-1]) * slope, 0))
        lo, hi = max(0, int(at[0]) - 64), min(len(air), int(at[-1]) + 64)
        if hi - lo > 64: al[i] = map_coordinates(air[lo:hi], [at - lo], order=5, mode="constant"); there[i] = (at >= 0) & (at <= len(air) - 1)
    hop = int(sr * 0.02); on, off = vc.speech_mask(main, sr); k = min(len(on), len(main) // hop)
    dead = (al[:k * hop].reshape(k, hop) ** 2).max(axis=1) == 0; there[:k * hop] &= ~np.repeat(dead, hop)       # digital silence is a gap too
    talk, rest = on[:k] & there[:k * hop:hop], off[:k] & there[:k * hop:hop]
    if rest.sum() < 25: rest = ~on[:k] & there[:k * hop:hop]                  # somebody who hardly pauses
    if talk.sum() * 0.02 < 2: return no("the second microphone heard too little of the voice", match)
    band = lambda v, w, kind: sosfiltfilt(butter(4, w, kind, fs=sr, output="sos"), v)
    lo, mine, hi = band(main, top, "lowpass"), band(main, top, "highpass"), band(al, top, "highpass")
    power = lambda v, mask: float(np.mean(vc.pick(v, sr, mask) ** 2)) if mask.any() else 0.0
    voice = lambda v: max(power(v, talk) - power(v, rest), 1e-14)                          # without the room
    up = band(al, [top, min(max(1.5 * top, 9000), sr * 0.45)], "bandpass")
    clear = 10 * np.log10(voice(up) / max(power(up, rest), 1e-14))
    if clear < clear_at: return no("the second microphone hears too much of the room", match)
    shared = [top * 0.6, top]; g = float(np.clip(np.sqrt(voice(band(main, shared, "bandpass")) / voice(band(al, shared, "bandpass"))), 0.003, 100))    # the band both hear
    env = np.repeat(np.convolve(maximum_filter1d(on, 9).astype(float), np.ones(8) / 8, "same"), hop)      # an S before or after a word is part of it
    env = np.pad(env, (0, max(0, len(main) - len(env))))[:len(main)]
    have = np.zeros(len(main)); have[:] = uniform_filter1d(there.astype(float), 2 * hop, mode="nearest"); have = np.clip(2 * have - 1, 0, 1)
    mix = lo + mine * (1 - have) + sign * g * hi * (0.15 + 0.85 * env) * have
    return mix, dict(ok=True, match=round(match, 2), lag_ms=round(1000 * float(np.median(lag)) / sr), drift_ms=round(1000 * float(lag.max() - lag.min()) / sr, 1),
                     gain_db=round(float(20 * np.log10(g)), 1), cross=float(round(top)), clear_db=round(float(clear), 1))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("main"); ap.add_argument("air"); ap.add_argument("out")
    ap.add_argument("--cross", type=float)
    a = ap.parse_args()
    x, sr = vc.read_wav(a.main); y, sr2 = vc.read_wav(a.air)
    if sr2 != sr: y = resample_poly(y, sr, sr2)
    mix, info = blend(x, y, sr, a.cross)
    vc.write_wav(a.out, mix, sr)
    if not info["ok"]:
        print("BLEND skipped: %s (match %.2f)" % (info["why"], info["match"])); sys.exit(3)
    print("BLEND ok: second mic above %d Hz, %d ms apart, drift %.1f ms, level %+.1f dB, match %.2f" % (
        info["cross"], info["lag_ms"], info["drift_ms"], info["gain_db"], info["match"]))
