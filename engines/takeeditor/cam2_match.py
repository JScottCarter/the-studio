"""The second camera's contrast, beside the main one's. SPDX-License-Identifier: GPL-3.0-or-later

plan_edit.py already brings its skin to the main camera's with one gain for each colour. Two cameras also differ in how
far dark and light lie apart. One exponent c mends that and leaves the skin where the gain put it:
    out = skin * (in * gain / skin) ^ c
It is the same exponent on the picture as stored and on linear light (2.2 apart), so one number serves the plain cut
and the look. Measured on what both cameras see: the light and dark of the skin, the hair, the shirt. The cameras see
different walls, so nothing else is looked at. Used only when frames that were not fitted come out closer by it.
"""
import glob
import json
import os

import numpy as np

MOST = 2.4                            # a colour made stronger than this shows the camera's noise
LEAST_GAIN = 0.12                     # one made weaker shows none: only a wrong measurement goes below this
BEFORE = 0.5                          # the lower limit until Dec 26, 2026: too high for warm light beside a neutral webcam
LOW, HIGH = 0.8, 1.25                 # further than this is not a camera's doing
CALM = 0.6                            # evidence that counts as much as "leave it alone"
BETTER = 0.15                         # the error on the other frames must fall by this part
LEAST = 6                             # frames of each camera
ANCHORS = (("skin_low", 0.5), ("skin_high", 0.5), ("hair", 1.0), ("shirt", 1.0))      # how much each is believed
LUMA = np.array([0.2126, 0.7152, 0.0722])


def anchors(picture, f):
    """{name: [r, g, b] 0-1} of one frame: the middle of the skin, its darker and lighter parts, the hair, the shirt"""
    im = np.asarray(picture, np.float32)[:, :, :3] / 255.0; x, y, w, h = (float(f[k]) for k in "xywh"); out = {}

    def box(x0, y0, x1, y1):
        b = im[max(0, int(y + h * y0)):max(0, int(y + h * y1)), max(0, int(x + w * x0)):max(0, int(x + w * x1))].reshape(-1, 3)
        return b if len(b) >= 60 else None
    skin = box(.25, .3, .75, .75)
    if skin is None: return out
    out["skin"] = skin.mean(0); lum = skin @ LUMA; a, b = np.percentile(lum, (25, 75))
    out["skin_low"], out["skin_high"] = skin[lum <= a].mean(0), skin[lum >= b].mean(0)
    hair, shirt = box(.3, -.12, .7, .02), box(-.1, 1.35, 1.1, 1.9)
    if hair is not None:
        v = np.median(hair, 0)
        if v @ LUMA < 0.6 * (out["skin"] @ LUMA) and (hair @ LUMA).std() < 0.12: out["hair"] = v          # a bald head shows the wall there
    if shirt is not None: out["shirt"] = np.median(shirt, 0)
    return out


def _middle(seen, name):
    v = [s[name] for s in seen if name in s]
    return np.median(v, 0) if len(v) >= max(2, len(seen) // 2) else None


def _pairs(one, two, gain):
    """[(name, weight, main, second after the gain)] for what both cameras show well enough to compare"""
    out = []
    for name, weight in ANCHORS:
        a, b = _middle(one, name), _middle(two, name)
        if a is None or b is None: continue
        b = b * gain
        if min(a.min(), b.min()) < 0.02 or max(a.max(), b.max()) > 0.97: continue          # crushed or blown: no shade left to compare
        if abs(np.log((a @ LUMA) / (b @ LUMA))) > 0.7: continue                            # not the same thing in both
        out.append((name, weight, a, b))
    return out


def _error(pairs, c, pivot):
    return float(np.sqrt(sum(w * ((pivot * (b / pivot) ** c - a) ** 2).mean() for _, w, a, b in pairs) / sum(w for _, w, _, _ in pairs)))


def contrast(one, two, match):
    """{"c", "error": [before, after], "by": [names]} from the anchors of each camera's frames, or {"c": 1.0, "why"}.
    `match`: the gain on the picture as stored."""
    if min(len(one), len(two)) < LEAST: return {"c": 1.0, "why": "too few frames of both cameras"}
    gain = np.asarray(match, float); skin = _middle(two[::2], "skin")
    if skin is None: return {"c": 1.0, "why": "no skin to compare"}
    pivot = np.clip(skin * gain, 0.02, 1.0); fit, held = _pairs(one[::2], two[::2], gain), _pairs(one[1::2], two[1::2], gain)
    names = [n for n, *_ in fit]
    if not {"hair", "shirt"} & set(names) or not {"hair", "shirt"} & {n for n, *_ in held}: return {"c": 1.0, "why": "no hair or shirt to compare"}
    # straight line through the skin, on logarithms; CALM pulls it toward "leave it alone" when the shades lie close together
    up = sum(w * float((np.log(b / pivot) * np.log(a / pivot)).mean()) for _, w, a, b in fit); down = sum(w * float((np.log(b / pivot) ** 2).mean()) for _, w, _, b in fit)
    c = round(float(min(HIGH, max(LOW, (up + CALM * 0.1) / (down + CALM * 0.1)))), 3)
    was, now = _error(held, 1.0, pivot), _error(held, c, pivot)
    if abs(c - 1) < 0.02 or now > (1 - BETTER) * was: return {"c": 1.0, "why": "a change of contrast does not bring them closer", "error": [round(was, 4), round(now, 4)]}
    if max(plain(gain, pivot, c)) > 2.0: return {"c": 1.0, "why": "it needs more gain than the editor has"}
    return {"c": c, "pivot": [round(float(v), 4) for v in pivot], "error": [round(was, 4), round(now, 4)], "by": names}


def plain(gain, pivot, c):
    """the gain that, followed by the exponent c, is this contrast: (in * g) ^ c"""
    return [float(g) * float(p) ** ((1 - c) / c) for g, p in zip(gain, pivot)]


def color(cam2, gamma):
    """(gain, gamma) for edit_take.py: the second camera's plain colour, with its contrast when it has one"""
    match, k = tuple(cam2.get("match", [1, 1, 1])), cam2.get("contrast") or {}
    if not k.get("pivot"): return match, gamma
    return tuple(plain(match, k["pivot"], k["c"])), gamma / k["c"]


# ---- the gain for each colour, from the skin
def _inside(t, spans): return any(s0 + 1.5 <= t <= s1 - 1.0 for s0, s1 in spans)


def _faces(camera, spans, want, most):
    """(picture's path, its face) where he faces this camera, at most about so many. camera: (pictures, faces, rate, shift)"""
    pictures, faces, rate, shift = camera; by = {f["f"]: f for f in faces}; use = []
    for p in pictures:
        n = int(os.path.splitext(os.path.basename(p))[0])
        if n in by and _inside((n - 1) / rate + shift, spans) == want: use.append((p, by[n]))
    return use[::max(1, len(use) // most)]


def _open(p):
    from PIL import Image          # not above: edit_take.py uses color() inside Blender, whose Python has no Pillow
    return np.asarray(Image.open(p).convert("RGB"), dtype=np.float32) / 255.0


def skin(camera, spans, want):
    """the skin's colour (as stored 0-255, on linear light), or None"""
    vals, lin = [], []
    for p, f in _faces(camera, spans, want, 40):
        x0, y0 = int(f["x"] + f["w"] * 0.25), int(f["y"] + f["h"] * 0.3)
        box = _open(p)[y0:int(y0 + f["h"] * 0.45), x0:int(x0 + f["w"] * 0.5)].reshape(-1, 3)
        if box.size: vals.append(box.mean(axis=0) * 255); lin.append((box ** 2.2).mean(axis=0))
    return (np.median(vals, axis=0), np.median(lin, axis=0)) if vals else None


def colourful(camera, spans, want, gain):
    """how colourful the shirt under his face is (0-1), after the gain on linear light: the cameras differ in this too"""
    out = []
    for p, f in _faces(camera, spans, want, 30):
        box = _open(p)[int(f["y"] + f["h"] * 1.35):int(f["y"] + f["h"] * 1.9), max(0, int(f["x"] - f["w"] * 0.2)):int(f["x"] + f["w"] * 1.2)]
        if box.size < 300: continue
        px = np.clip((box.reshape(-1, 3) ** 2.2) * np.array(gain, np.float32), 0, 1) ** (1 / 2.2)
        mx, mn = px.max(1), px.min(1); ok = mx > 0.12
        if ok.sum() > 100: out.append(float(np.median((mx[ok] - mn[ok]) / mx[ok])))
    return float(np.median(out)) if out else None


def limited(want):
    """(the gain that is used, whether it falls short). When one colour would need too much, all three go down together:
    the skin comes out darker then, but in the right colour."""
    want = np.maximum(np.asarray(want, float), 1e-6); used = want * min(1.0, MOST / want.max())
    if used.min() < LEAST_GAIN: used = np.maximum(used, LEAST_GAIN)
    return used, bool(np.abs(used / want - 1).max() > 0.02)


def measure(one, two, spans):
    """{"match" (as stored), "gain" (on linear light), "sat", "short", "shirt"} that bring camera two to camera one"""
    out = {"match": [1.0, 1.0, 1.0], "gain": [1.0, 1.0, 1.0], "sat": 1.0, "short": False, "shirt": None}
    a, b = skin(one, spans, False), skin(two, spans, bool(spans))
    if a and b and b[0].min() > 8:
        gain, out["short"] = limited(a[1] / b[1])
        out["gain"] = [round(float(v), 3) for v in gain]
        # what was held back in the gain is held back here too (2.2 apart)
        out["match"] = [round(float(v), 3) for v in a[0] / b[0] * (gain / (a[1] / b[1])) ** (1 / 2.2)]
    c1, c2 = colourful(one, spans, False, [1, 1, 1]), colourful(two, spans, bool(spans), out["gain"])
    if c1 and c2 and c2 > 0.05:
        out["sat"] = round(float(min(1.15, max(0.45, c1 / c2))), 3); out["shirt"] = [round(c2, 3), round(c1, 3)]
    return out


def said(got):
    out = []
    if got["gain"] != [1.0, 1.0, 1.0]: out.append("PLAN the second camera's colour was matched to the main camera (red x%.2f, green x%.2f, blue x%.2f)" % tuple(got["gain"]))
    if got["short"]: out.append("PLAN warning: the two cameras differ so much in color or light that the second one could not be matched fully. More light on that side, or the same white balance in both, helps")
    if got["shirt"]: out.append("PLAN second camera's colour strength set to x%.2f (shirt colour %.2f against the main camera's %.2f)" % (got["sat"], *got["shirt"]))
    return out


def again(plan, work, lifted=False):
    """What changes in plan["cam2"] of a plan that is kept, when the old limits held its colours back, or None. What a
    person wrote stays: only the very numbers the old limits gave are replaced.
    lifted: its light was already set by a repair or a review, so it stays as bright as it was and only its colour changes."""
    cam = plan["cam2"]
    if "short" in cam or len(cam.get("gain") or []) != 3 or not (min(cam["gain"]) == BEFORE or max(cam["gain"]) == MOST): return None

    def camera(folder, rate, shift):
        with open(os.path.join(folder, "face.json"), encoding="utf-8-sig") as f: faces = json.load(f)
        return sorted(glob.glob(os.path.join(folder, "frames", "*.jpg"))), faces, float(rate), shift
    one, two = camera(work, plan["fps"], 0.0), camera(os.path.join(work, "cam2"), cam["fps"], float(cam["lag"]))
    spans = cam.get("spans") or []; a, b = skin(one, spans, False), skin(two, spans, bool(spans))
    if not a or not b or b[0].min() <= 8: return None
    old = np.clip(a[1] / b[1], BEFORE, MOST)
    if np.abs(old - cam["gain"]).max() > 0.02: return None
    got = measure(one, two, spans)
    if got["gain"] == cam["gain"]: return None
    c1, c2 = colourful(one, spans, False, [1, 1, 1]), colourful(two, spans, bool(spans), cam["gain"])
    ours = {"match": np.clip(a[0] / b[0], 0.6, 1.6), "sat": min(1.15, max(0.45, c1 / c2)) if c1 and c2 and c2 > 0.05 else 1.0}
    for name, was in ours.items():
        if name in cam and np.abs(np.asarray(cam[name], float) - was).max() > 0.02: got[name] = cam[name]
    if lifted:
        by = float((b[1] * cam["gain"]) @ LUMA / ((b[1] * got["gain"]) @ LUMA))
        by = min(by, MOST / max(got["gain"]))
        got["gain"] = [round(v * by, 3) for v in got["gain"]]
        if got["match"] != cam.get("match"): got["match"] = [round(v * by ** (1 / 2.2), 3) for v in got["match"]]
    k = cam.get("contrast") or {}
    if k.get("pivot"):         # its exponent stays (measured anew it differs by a few hundredths); it turns about the skin, which is somewhere else now
        pivot = [round(min(1.0, max(0.02, p * new / max(old_, 1e-6))), 4) for p, new, old_ in zip(k["pivot"], got["match"], cam.get("match", [1, 1, 1]))]
        got["contrast"] = dict(k, pivot=pivot, pivot_linear=[round(p ** 2.2, 5) for p in pivot])
    return got
