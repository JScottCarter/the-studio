"""A line read again, matched to the take around the gap it fills: which reading, level, tone, colour, framing.

SPDX-License-Identifier: GPL-3.0-or-later

plan_edit.py measures with these and writes the plan's pickups[i].match; edit_take.py applies it. Every correction is
bounded: a recording that needs more than that is said to match poorly, never bent into shape.
  gain_db   dB for the whole pickup, put on after the tone
  eq        [[Hz, dB], ...] bells one octave wide
  color     [red, green, blue], a gain on the picture as stored; color_linear: the same on linear light, before a look
  frame     {shape: {size: [scale, x, y]}}: the framing that puts the head where the take has it, as large
  rate      [numerator, denominator], the file's own
  poor      what does not match well, in words; not_measured: what could not be measured
"""
import difflib, math
import numpy as np
from jump_look import framing, FRAME, SIZES

MOST_LEVEL = 12.0                     # dB
MOST_TONE, TONE_PART, TONE_STILL = 6.0, 0.7, 1.0      # dB a band moves at most; how much of the difference is taken; under this it stays
MOST_COLOR = 0.25                     # a channel is raised or lowered by a quarter at most
BANDS = [(100, 250), (250, 500), (500, 1000), (1000, 2000), (2000, 4000), (4000, 7500)]
LEAST_SPEECH = 1.0                    # seconds of voice needed to compare tone
SAME = 0.12                           # the background says the same as the skin when their gains differ by less


def best_reading(want, said):
    """[(i, j)]: the words of the line (want[i]) and where the pickup says them (said[j]). People read a line until it is
    right: of readings that match equally well the last one is taken, and never one half of each."""
    best, n = (0, 0, []), len(want)
    for j in range(len(said)):
        if n > 1 and said[j] not in want[:max(2, n // 3)]: continue
        part = said[j:j + n + max(2, n // 4)]
        pairs = [(b.a + k, j + b.b + k) for b in difflib.SequenceMatcher(None, want, part, autojunk=False).get_matching_blocks() for k in range(b.size)]
        if pairs:
            key = (len(pairs), -(pairs[-1][1] - pairs[0][1]), pairs)          # the most words, then the least said between them
            if key[:2] >= best[:2]: best = key
    return best[2]


# ---- sound (16 kHz)
def _speech(x, sr, spans, a, b):
    out = [x[int(max(a, s0) * sr):int(min(b, s1) * sr)] for s0, s1 in spans if min(b, s1) - max(a, s0) > 0.05]
    return np.concatenate(out) if out else np.zeros(0, np.float32)


def _loud(v, sr):
    n = sr // 20
    return float(np.percentile(20 * np.log10(np.sqrt((v[:len(v) // n * n].reshape(-1, n) ** 2).mean(1)) + 1e-7), 80)) if len(v) >= 4 * n else None


def _bands(v, sr):
    n = 1024; w = np.hanning(n); f = np.fft.rfftfreq(n, 1 / sr)
    s = np.lib.stride_tricks.sliding_window_view(v, n)[::n // 2] * w; e = s.std(1)
    p = (np.abs(np.fft.rfft(s[e >= np.median(e) * .5])) ** 2).mean(0)
    return np.array([10 * math.log10(p[(f >= lo) & (f < hi)].mean() + 1e-12) for lo, hi in BANDS])


def _bell(f, hz, db):
    """what one of the renderer's bells does at these frequencies, in dB"""
    A = 10 ** (db / 40); s = 1j * np.asarray(f, float) / hz; q = 1.41
    return 20 * np.log10(np.abs((s * s + s * A / q + 1) / (s * s + s / (A * q) + 1)))


def sound(take, pick, sr, take_spans, pick_spans, gap, stretch):
    """level and tone of the pickup's stretch against the take's speech up to 8 s either side of the gap"""
    r = {"gain_db": None, "eq": [], "poor": [], "not_measured": []}
    near = np.concatenate([_speech(take, sr, take_spans, max(0, gap[0] - 8), gap[0]), _speech(take, sr, take_spans, gap[1], gap[1] + 8)])
    mine = _speech(pick, sr, pick_spans, *stretch); la, lb = _loud(near, sr), _loud(mine, sr)
    if la is None or lb is None: r["not_measured"].append("level and tone: too little speech"); return r
    change = 0.0
    if min(len(near), len(mine)) >= LEAST_SPEECH * sr:
        d = _bands(near, sr) - _bands(mine, sr); d -= d[1:5].mean()                   # the tone alone; the level comes after
        if np.abs(d).max() > MOST_TONE + 3: r["poor"].append("the tone differs by %.0f dB" % np.abs(d).max())
        smooth = np.convolve(np.pad(d, 1, "edge"), [.2, .6, .2], "valid")
        eq = [[int(round(math.sqrt(lo * hi))), round(float(np.clip(v * TONE_PART, -MOST_TONE, MOST_TONE)), 1)] for (lo, hi), v in zip(BANDS, smooth) if abs(v) >= TONE_STILL]
        r["eq"] = eq
        if eq:                                                                         # what the tone does to the loudness of this voice
            f = np.fft.rfftfreq(len(mine), 1 / sr); p = np.abs(np.fft.rfft(mine)) ** 2; g = sum(_bell(np.maximum(f, 1), *b) for b in eq)
            change = 10 * math.log10(float((p * 10 ** (g / 10)).sum()) / float(p.sum() + 1e-12))
    else: r["not_measured"].append("tone: under a second of speech to compare")
    g = la - lb - change
    if abs(g) > MOST_LEVEL: r["poor"].append("the level differs by %.0f dB" % abs(g))
    r["gain_db"] = round(max(-MOST_LEVEL, min(MOST_LEVEL, g)), 1)
    return r


# ---- picture. pictures: [(RGB array, face {x, y, w, h} in its points)] of each recording
def _patches(pictures):
    skin, back = [], []
    for im, f in pictures:
        im = np.asarray(im, np.float32); H, W = im.shape[:2]; x, y, w, h = [f[c] for c in "xywh"]
        s = im[int(y + .3 * h):int(y + .75 * h), int(x + .25 * w):int(x + .75 * w)].reshape(-1, 3)
        if len(s) > 20: skin.append(np.median(s, 0))
        m = np.ones((H, W), bool); m[:, int(max(0, x - 1.3 * w)):int(x + 2.3 * w)] = False
        b = im[m]; b = b[(b.max(1) < 245) & (b.max(1) > 20)]                            # no lamps, no black bars
        if len(b) > 200: back.append(np.median(b, 0))
    return (np.median(skin, 0) if skin else None), (np.median(back, 0) if back else None)


def color(take, pick):
    """gain per channel from the skin, and from the background when both recordings seem to share it"""
    r = {"color": [1.0, 1.0, 1.0], "color_linear": [1.0, 1.0, 1.0], "poor": [], "not_measured": []}
    (sa, ba), (sb, bb) = _patches(take), _patches(pick)
    if sa is None or sb is None or min(sa.min(), sb.min()) < 8: r["not_measured"].append("color: no face to compare"); return r
    g = sa / sb
    if ba is not None and bb is not None and min(ba.min(), bb.min()) >= 8:
        gb = ba / bb
        if np.abs(gb / g - 1).max() <= SAME: g = g ** .65 * gb ** .35
        else: r["poor"].append("the background is not lit as in the take")
    c = np.clip(g, 1 - MOST_COLOR, 1 + MOST_COLOR)
    if np.abs(c - g).max() > 0.01: r["poor"].append("the color or brightness differs by %.0f%%" % (100 * np.abs(g - 1).max()))
    r["color"], r["color_linear"] = [round(float(v), 3) for v in c], [round(float(v ** 2.2), 3) for v in c]
    return r


def frame(face_t, pic_t, face_p, pic_p, aim=None):
    """`aim`: the face the take's shot is framed by, when that is not where the head is there -> the crops of the pickup that put the head where the take has it; poor when its picture does not reach that far"""
    out, poor = {}, []
    for shape, (OW, OH) in FRAME.items():
        out[shape] = {}
        for size in ("wide", "medium", "close"):
            s, cx, cy = framing(aim or face_t, size, pic_t, shape); k = face_t[2] / float(face_p[2])
            least = max(OW / (pic_p[2] - pic_p[0]), OH / (pic_p[3] - pic_p[1])); most = max(least, SIZES[shape]["max"] * 1.15)
            sp = min(most, max(least, s * k)); w, h = OW / sp, OH / sp
            x = face_p[0] - (face_t[0] - cx) * s / sp; y = face_p[1] - (face_t[1] - cy) * s / sp      # the head at the same place on the screen
            xx = min(max(x, pic_p[0] + w / 2), pic_p[2] - w / 2); yy = min(max(y, pic_p[1] + h / 2), pic_p[3] - h / 2)
            out[shape][size] = [round(sp, 4), round(xx, 1), round(yy, 1)]
            off = max(abs(xx - x) * sp / OW, abs(yy - y) * sp / OH)
            if size == "wide" and (abs(sp / (s * k) - 1) > 0.03 or off > 0.03):
                poor.append("in the %s video the head is %s" % ("wide" if shape == "16x9" else "tall", "%.0f%% %s" % (100 * abs(sp / (s * k) - 1), "larger" if sp > s * k else "smaller")
                                                                 if abs(sp / (s * k) - 1) > 0.03 else "%.0f%% of the picture away from its place" % (100 * off)))
    return {"frame": out, "poor": poor}
