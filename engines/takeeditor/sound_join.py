"""Joining stretches of sound without a hole, a click or a syllable coming back. numpy only: edit_take.py runs it in Blender.

Two stretches meet in an overlap of about 30 ms at equal power: the first one runs on a little past its cut while the second
starts a little before its own. What they run on into was cut out, so only the room may be heard in it: never a word that was
removed. Where that is not certain the overlap gets shorter, down to a plain short fade. The length never changes.
SPDX-License-Identifier: GPL-3.0-or-later"""
import numpy as np

EACH = 0.015              # seconds borrowed at each side of a join, at the most
LEAST = 0.005             # an overlap shorter than this is no overlap: a plain fade of this length at each side instead
WORD = 0.04               # kept clear of a removed word: the times of words are a few hundredths of a second off
VOICE = 0.02              # kept clear of a removed stretch of voice
OVER_ROOM = 8.0           # dB: louder than the room by this much is taken for voice, whatever the lists say
HOP = 0.005


def quiet_line(x, fs):
    """the level in dBFS under which a short block of this sound holds only the room: a little over its quiet tenth, and
    well under its voice. A recording with hardly a pause in it has no quiet to go by: then the second one keeps voice out."""
    n = fs // 50
    if len(x) < n: return -90.0
    db = 20 * np.log10(np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(axis=1)) + 1e-9)
    db = db[db > -90]
    return float(min(np.percentile(db, 10), np.percentile(db, 95) - 24) + OVER_ROOM) if len(db) else -90.0


def safe(x, fs, edge, step, most, quiet, words=(), spans=None):
    """How many samples past `edge` hold only the room: step 1 goes on after it, step -1 goes back before it. `words`
    ({"t0", "t1", "cut_ok"}) and `spans` ([t0, t1] of voice) are in seconds of the same sound."""
    left = min(most, len(x) - edge if step > 0 else edge)
    t = edge / fs
    for w in words:
        t0, t1 = w["t0"], max(w["t1"], w["t0"])
        if ((t0 + t1) / 2 - t) * step < 0:                     # a word that stays
            if w.get("cut_ok") is False and abs((t1 if step > 0 else t0) - t) < 0.06: return 0
            continue
        left = min(left, (t0 - WORD - t if step > 0 else t - t1 - WORD) * fs)
    for s0, s1 in spans or ():
        if s0 < t < s1:
            if (s1 - t if step > 0 else t - s0) > 0.03: return 0      # the voice goes straight on through the cut
        elif (s0 - t) * step > 0 or (s1 - t) * step > 0:
            left = min(left, ((s0 - t if step > 0 else t - s1) - VOICE) * fs)
    left = int(max(0, left))
    hop = int(HOP * fs); limit = 10 ** (quiet / 20)
    for k in range(0, left, hop):
        b = x[edge + k:edge + k + hop] if step > 0 else x[max(0, edge - k - hop):edge - k]
        if np.sqrt((b ** 2).mean()) > limit: return k
    return left


def join(pieces, fs):
    """pieces: [{"x": the sound it is cut from, "i0": first sample, "n": samples, "quiet": quiet_line(), "words", "spans", "src"}], in order.
    Returns (the joined sound, [(lead, tail)] in samples for each piece)."""
    take = lambda p, i, j: np.concatenate([np.zeros(max(0, min(j, 0) - i)), p["x"][max(i, 0):max(j, 0)], np.zeros(max(0, j - max(i, len(p["x"]))))])
    out = np.concatenate([take(p, p["i0"], p["i0"] + p["n"]) for p in pieces]); ends = [[0, 0] for _ in pieces]
    at, most, short = 0, int(EACH * fs), int(LEAST * fs)
    for k, (a, b) in enumerate(zip(pieces, pieces[1:])):
        at += a["n"]; stop = a["i0"] + a["n"]
        room_for = [min(most, a["n"] // 2), min(most, b["n"] // 2)]          # joins either side of a very short piece do not meet
        if a["src"] == b["src"] and b["i0"] >= stop: room_for = [min(v, b["i0"] - stop) for v in room_for]      # never a sound that is kept: it would be heard twice
        lead = safe(b["x"], fs, b["i0"], -1, room_for[0], b["quiet"], b.get("words") or (), b.get("spans"))
        tail = safe(a["x"], fs, stop, 1, room_for[1], a["quiet"], a.get("words") or (), a.get("spans"))
        if lead + tail < short:
            n = min(short, a["n"] // 2, b["n"] // 2)
            if n: out[at - n:at] *= np.cos(np.linspace(0, np.pi / 2, n)) ** 2; out[at:at + n] *= np.sin(np.linspace(0, np.pi / 2, n)) ** 2
            continue
        g = (np.arange(lead + tail) + 0.5) / (lead + tail) * np.pi / 2
        out[at - lead:at + tail] = take(a, stop - lead, stop + tail) * np.cos(g) + take(b, b["i0"] - lead, b["i0"] + tail) * np.sin(g)
        ends[k][1], ends[k + 1][0] = tail, lead
    return out, [tuple(e) for e in ends]


def tone(x, fs, bells):
    """a gentle equalizer: [[Hz, dB], ...], one octave-wide bell each. No delay (it works on the spectrum)."""
    bells = [(float(f), float(g)) for f, g in bells if abs(float(g)) >= 0.05 and 0 < float(f) < fs * 0.45]
    if not bells or not len(x): return x
    n = len(x) + fs // 4; w = 2 * np.pi * np.fft.rfftfreq(n, 1 / fs) / fs; z = np.exp(-1j * w); h = np.ones(len(w))
    for f, g in bells:
        A = 10 ** (g / 40); w0 = 2 * np.pi * f / fs; al = np.sin(w0) / (2 * 1.41); c = -2 * np.cos(w0)
        h *= np.abs((1 + al * A + c * z + (1 - al * A) * z * z) / (1 + al / A + c * z + (1 - al / A) * z * z))
    return np.fft.irfft(np.fft.rfft(x, n) * h, n)[:len(x)]
