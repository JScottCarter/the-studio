"""A voice that comes back from another program: is it this edit's voice, and does it still lie where it did?

    python voice_return.py <returned file> <the edit's voice_raw.wav> [<the edit's finished voice>]

The returned sound is laid beside the edit's own, as recorded and as finished, and compared in many places: the ups and downs of
the voice find it roughly, the phase of the sound finds it to a fraction of a millisecond. Cleaning, another level, stereo and
another sample rate do not matter. It is accepted; or accepted and moved, when it is early or late by the same amount
everywhere; or refused, with the reason. edit_take.py asks here for its --voice. numpy only: Blender has no scipy.
SPDX-License-Identifier: GPL-3.0-or-later"""
import os, subprocess, sys

import numpy as np

FS = 8000                 # the comparing is done at this rate: 0.125 ms a sample
WINDOW, HOP = 4.0, 2.0    # seconds compared at a time
NEAR = 0.6                # seconds searched either side of where the last window was found
STEADY = 0.010            # a shift that changes by more than this is drift, or another cut
LAST = 1.5                # seconds at the end of the voice that are compared once more by themselves
LEAVE = 0.005             # a shift smaller than this is nobody's fault and is left alone
SHARE = 0.9               # of the places compared, this many have to be the same voice
CLEAR = 9.0               # how far a match has to stand out of the rest


def _small(x, fs):
    x = np.asarray(x, np.float64); k = fs // FS
    return x[:len(x) // k * k].reshape(-1, k).mean(axis=1)


def _db(x, n=FS // 100): return 20 * np.log10(np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(axis=1)) + 1e-6)


def _shape(db): return np.maximum(db, np.percentile(db, 95) - 35)      # the voice's ups and downs; how quiet a pause is does not count


def _fine(a, b):
    """(samples b is late against a's place in it, how clearly): a is a window, b a longer stretch of the other sound"""
    n = 1 << int(np.ceil(np.log2(len(a) + len(b)))); f = np.fft.rfftfreq(n, 1 / FS)
    A, B = np.fft.rfft(a * np.hanning(len(a)), n), np.fft.rfft(b, n); c = np.conj(A) * B
    c *= ((f > 120) & (f < 3400)) / (np.abs(c) ** 0.8 + 1e-12 + np.abs(c).max() * 1e-9)
    r = np.abs(np.fft.irfft(c, n))[:max(1, len(b) - len(a) + 1)]; i = int(np.argmax(r))
    rest = np.concatenate([r[:max(0, i - 40)], r[i + 40:]])
    return i, float(r[i] / (np.sqrt((rest ** 2).mean()) + 1e-20)) if len(rest) > 80 else 0.0


def _places(ref, got):
    """[(second in the edit, seconds the returned voice is late there or None when it is not found, seconds compared)]"""
    w = int(min(WINDOW * FS, max(1.5 * FS, len(ref) / 3), len(ref))); h = max(1, int(min(HOP * FS, w / 2))); near = int(NEAR * FS)
    er, eg = _shape(_db(ref)), _shape(_db(got)); loud = np.percentile(_db(ref), 95) - 25; k = FS // 100
    voiced = lambda s, w: (_db(ref[s:s + w]) > loud).mean() > 0.15                       # only where there is a voice to compare
    starts = [(s, w) for s in range(0, len(ref) - w + 1, h) if voiced(s, w)]
    # What changed in the last seconds is too little of a whole window to win there: the end of the voice is compared by itself too.
    short = int(LAST * FS); end = (int(np.flatnonzero(_db(ref) > loud)[-1]) + 1) * k if len(starts) > 1 else 0
    if end - short > starts[-1][0] if starts else False: starts.append((end - short, short))
    pad = lambda i, n: np.concatenate([np.zeros(max(0, min(-i, n))), got[max(i, 0):max(i + n, 0)], np.zeros(max(0, i + n - max(len(got), i)))])

    def roughly(part):                                         # the best places in the whole returned sound, by ups and downs
        n = 1 << int(np.ceil(np.log2(len(part) + len(eg)))); p = part - part.mean()
        r = np.fft.irfft(np.conj(np.fft.rfft(p, n)) * np.fft.rfft(eg - eg.mean(), n), n); half = len(part) - k
        lags = np.concatenate([np.arange(0, len(eg)), np.arange(-half, 0)]) if half > 0 else np.arange(len(eg)); v = r[lags]; best = []
        for _ in range(3):
            i = int(np.argmax(v)); best.append(int(lags[i]) * k); v = np.where(np.abs(lags - lags[i]) < 30, -np.inf, v)
        return best
    out, last = [], None
    guess = roughly(er)
    for s, w in starts:
        a = ref[s:s + w]; found = None
        for g in ([last] if last is not None else guess):      # where the window before was found; at the start, the whole sound's best places
            i, clear = _fine(a, pad(s + g - near, w + 2 * near))
            if clear >= CLEAR: found = g - near + i; break
        if found is None:
            for g in roughly(er[s // k:(s + w) // k]):
                i, clear = _fine(a, pad(g - near // 2, w + near))
                if clear >= CLEAR * 1.25: found = g - near // 2 + i - s; break
        out.append((s / FS, None if found is None else found / FS, w / FS))
        if found is not None: last = found
    for i in range(1, len(out) - 1):                           # one place that disagrees with both its neighbours was found by chance
        a, b, c = (out[j][1] for j in (i - 1, i, i + 1))
        if None not in (a, b, c) and abs(a - c) <= STEADY and abs(b - a) > STEADY: out[i] = (out[i][0], None, out[i][2])
    return out


def clock(t): t = round(t, 1); return "%d:%04.1f" % (int(t) // 60, t % 60)


def compare(given, refs, fs):
    """given and each of refs (the edit's own voice: as recorded, finished): mono sound at fs, a multiple of 8000. Returns
    {"verdict": "accept", "shift" or "refuse", "code", "text": what to tell the person, "late": seconds, "matched": 0 to 1}"""
    said = lambda verdict, code, text, late=0.0, matched=0.0: {"verdict": verdict, "code": code, "text": text, "late": round(late, 6), "matched": round(matched, 3)}
    got = _small(given, fs); refs = [_small(r, fs) for r in refs if r is not None and len(r)]
    if not len(got) or 20 * np.log10(np.sqrt(np.percentile(got ** 2, 99)) + 1e-9) < -60: return said("refuse", "silent", "the file is silent")
    if len(got) < 0.5 * FS: return said("refuse", "short", "the file is only %.1f s long" % (len(got) / FS))
    best = None
    for ref in refs:
        places = _places(ref, got); hit = [(t, l) for t, l, _ in places if l is not None]; share = len(hit) / max(1, len(places))
        if best is None or share > best[0]: best = (share, hit, places, ref)
        if share >= 0.95: break
    share, hit, places, ref = best
    if not places: return said("refuse", "unsure", "there is too little speech in this edit to compare it with")
    length, whole = len(ref) / FS, len(got) / FS
    late = float(np.median([l for _, l in hit])) if hit else 0.0
    # Places it no longer reaches are not another recording: it is too short, and that is said.
    reached = [p for p in places if p[0] + late >= -0.05 and p[0] + p[2] + late <= whole + 0.05]
    found = [p for p in places if p[1] is not None]; steps = [(b[0] + b[2] / 2, b[1] - a[1]) for a, b in zip(found, found[1:]) if abs(b[1] - a[1]) > STEADY]
    if len(hit) < max(1, 0.35 * len(places)) or (len(hit) < 2 <= len(places) and len(reached) == len(places)):
        if len(reached) < 0.6 * len(places) and len(hit) > 1 and whole < length - 0.5: return said("refuse", "short", "it is %.1f s long and the edit is %.1f s" % (whole, length), late, share)
        return said("refuse", "other", "it does not sound like this edit's voice. It is another recording, or it was changed too much to tell", late, share)
    if len(hit) > 2:
        t, l = np.array(hit).T; i, j = np.triu_indices(len(t), 1); slope = np.median((l[j] - l[i]) / (t[j] - t[i])); run = slope * length      # the middle slope: a place or two found a pitch cycle off do not bend it
        rest = np.percentile(np.abs(l - slope * t - np.median(l - slope * t)), 80)
        if abs(run) > STEADY and rest < max(0.003, abs(run) * 0.1):
            return said("refuse", "drift", "it runs %s than the edit: %.0f ms %s by the end. Export it again at its own speed and sample rate" % (
                ("slower", abs(run) * 1000, "late") if run > 0 else ("faster", abs(run) * 1000, "early")), late, share)
    if steps:
        t, by = steps[0]
        return said("refuse", "cut", "it was cut differently: from about %s on it lies %.2f s %s. Change only its sound, not its length" % (clock(t), abs(by), "later" if by > 0 else "earlier"), late, share)
    db, k = _db(ref), FS // 100; voiced = np.flatnonzero(db > np.percentile(db, 95) - 25) * k / FS      # where the edit speaks
    lost = [v for v in voiced if v + late < -0.02 or v + late > whole + 0.02]
    if len(lost) > 5:
        end = lost[-1] + late > whole; by = lost[-1] + late - whole if end else -lost[0] - late
        return said("refuse", "short", "the %s %.1f s of the speech are missing" % ("last" if end else "first", max(by, 0.1)), late, share)
    # One place alone can be a cleaner that worked hard there. Two after each other are seconds of speech that are missing or another's.
    odd = [p for p in reached if p[1] is None]; two = next((p for p, q in zip(reached, reached[1:]) if p[1] is None and q[1] is None), None)
    if two or len(odd) > (1 - SHARE) * len(reached):
        return said("refuse", "part", "part of it does not sound like this edit, first near %s" % clock((two or odd[0])[0] + (two or odd[0])[2] / 2), late, share)
    listen = ". Listen near %s: the voice could not be recognized there" % " and ".join(clock(p[0] + p[2] / 2) for p in odd[:3]) if odd else ""
    if abs(late) <= LEAVE: return said("accept", "same", "it fits: compared in %d places%s" % (len(places), listen), 0.0, share)
    return said("shift", "moved", "it was %.0f ms %s everywhere and was moved into place (compared in %d places)%s" % (abs(late) * 1000, "late" if late > 0 else "early", len(places), listen), late, share)


def in_place(sound, late, n, fs):
    """the returned sound (one or more channels: samples x channels) moved by `late` seconds and as long as the edit"""
    i = int(round(late * fs)); out = np.zeros((n,) + sound.shape[1:], sound.dtype); a, b = max(0, i), min(len(sound), i + n)
    if b > a: out[a - i:b - i] = sound[a:b]
    return out


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from render_common import find_ffmpeg
    ff = find_ffmpeg("ffmpeg", "RETURN")
    if len(sys.argv) < 3 or not ff: sys.exit("RETURN " + ("ffmpeg was not found" if len(sys.argv) >= 3 else "wants: the returned file, the edit's voice_raw.wav and, if there is one, its finished voice"))

    def read(path):
        r = subprocess.run([ff, "-nostdin", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"], capture_output=True)
        if r.returncode: sys.exit("RETURN %s could not be read" % os.path.basename(path))
        return np.frombuffer(r.stdout, "<f4")
    v = compare(read(sys.argv[1]), [read(p) for p in sys.argv[2:4]], 48000)
    print("RETURN %s: %s" % (v["verdict"], v["text"])); sys.exit(2 if v["verdict"] == "refuse" else 0)
