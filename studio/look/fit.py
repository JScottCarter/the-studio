"""Set a picture style for one take: its colour cast, and how bright the face is. SPDX-License-Identifier: GPL-3.0-or-later

The same sliders give another picture on another camera, so a few moments of the take are measured first.

COLOUR. What is trusted, in this order: white paper held up to the camera (step 6 reads it); the face; without a face,
the parts of the room that are nearly grey. The room alone never decides when there is a face: a blue wall is not a blue
light. Skin of every tone, from very light to very dark, lies in one narrow band of hues, because the same two pigments
color all of it; what differs is mostly how light it is. So nothing is done while the face is inside that band, and a
face outside is moved to the band's nearest edge and no further. No skin is pulled toward an ideal in the middle.

BRIGHTNESS. The face is judged, but how light a skin is and how much light falls on it look the same to a camera. The rule:
  - `wanted` is .45 for a face; one between .45 and .62 stays as it was recorded, a brighter one goes down
    toward .62.
  - a darker face gets the light the whole room is short of (ROOM), plus at most LIFT (0.8 stop) more, less when little is
    missing. In one room everybody gets nearly the same light added, whatever their skin, and stays lighter or
    darker than the others. A dark face in a well lit room becomes a little clearer, never a light one.
  - a room with nothing bright in it (a black backdrop) says nothing about the light, so only LIFT is left.
  - a style then makes the face lighter or darker by its own step of light (looks.FACE), and a dark face is darkened less.
  - the forehead must not burn (TOP), and white must not turn grey (WHITE).
"""
from threading import Lock

import cv2 as cv
import numpy as np

from . import looks, spec

LOW, HIGH = .45, .62                        # face brightness (the middle of the face, 0 to 1 as stored) that is left alone
ROOM = .64                                  # what the brighter fifth of a well lit room reaches
LIFT = .8                                   # stops
MOST_UP, MOST_DOWN = 1.6, .6                # stops, all together, before the style's own step
TOP = .89                                   # the brightest part of the face; the video check calls .92 burnt
WHITE = .92                                 # what white in the recording is never brought under: lamps must not turn grey
MORE = (.1, .4, .6, .9)                     # other moments, when too few of the first ones show a face

# skin as (how much redder than blue, how much less green than red and blue), in logarithms of linear light: the band that
# all skins lie in, and the part most of them do. Between the two the face is moved only when the room says the same.
BAND = np.array([[.60, 2.00], [-.35, .60]])
USUAL = np.array([[.90, 1.60], [-.20, .45]])
GREY = np.array([[-.12, .35], [-.12, .12]])   # what counts as grey: a room lit by lamps is a little warm, and may stay so
FACE_MOST = 70, 30                          # the most the face may ask for: mireds of Temperature, points of Tint
ROOM_MOST = 45, 20
PAPER_MOST = 150, 60
EASED = "Contrast", "Shadows", "Blacks"


def _light(display):
    return float(spec.to_linear(display))


def _ratios(linear):
    r, g, b = np.log(np.maximum(linear, 1e-5))
    return np.array([r - b, r + b - 2 * g])


class _Moment:
    """One picture, measured: the middle of the face, the room around the person."""

    def __init__(self, image, box):
        h, w = image.shape[:2]
        k = min(1, 640 / max(w, h))
        small = cv.resize(image, None, fx=k, fy=k, interpolation=cv.INTER_AREA) if k < 1 else image
        rgb = small[:, :, ::-1] / 255.0
        self.face, room = None, np.ones(rgb.shape[:2], bool)
        if box is not None:
            x, y, bw, bh = (float(v) * k for v in box)
            # the same middle of the box that qa_edit.py judges
            part = rgb[int(max(0, y + bh * .30)):int(y + bh * .75) + 1, int(max(0, x + bw * .25)):int(x + bw * .75) + 1]
            part = part.reshape(-1, 3)
            if len(part) >= 30: self.face = part[::max(1, len(part) // 3000)]
            room[int(max(0, y - bh * .4)):, int(max(0, x - bw * .6)):int(x + bw * 1.6) + 1] = False
        edge = rgb[room][::7]
        self.room = edge if len(edge) > 500 else rgb.reshape(-1, 3)[::7]
        level = self.room @ spec.LUMA
        everything = rgb.reshape(-1, 3)[::7] @ spec.LUMA
        self.empty = np.percentile(everything, 99) - np.percentile(everything, 1) < .04       # black, white, a lens cap
        self.p80, self.p95, self.half = (float(np.percentile(level, p)) for p in (80, 95, 50))
        self.burnt = float((level > .98).mean())

    def skin(self):
        """The face's colour in linear light; None when it is too dark or burnt to tell."""
        level = self.face @ spec.LUMA
        good = self.face[(self.face.max(1) < .98) & (level > .04)]
        if len(good) > max(20, len(self.face) * .3): return np.median(spec.to_linear(good), 0)
        # red at its limit in a warm light: the face is at least as warm as it looks, which is all that is asked then
        red = self.face[(self.face[:, 0] >= .98) & (self.face[:, 1] < .95)]
        if len(red) < max(20, len(self.face) * .3): return None
        red = np.median(spec.to_linear(red), 0)
        return red if _ratios(red)[0] > BAND[0, 1] else None

    def grey(self):
        """The colour of the nearly grey parts of the room, as _ratios; None when there are too few."""
        level = self.room @ spec.LUMA
        x = spec.to_linear(self.room[(level > .12) & (self.room.max(1) < .97)])
        if len(x) < 200: return None
        c = np.log(np.maximum(x, 1e-5))
        c = np.stack([c[:, 0] - c[:, 2], c[:, 0] + c[:, 2] - 2 * c[:, 1]], 1)
        at = np.zeros(2)
        for reach in (1.2, .8, .5, .35, .35):
            near = np.hypot(*(c - at).T) < reach
            if near.sum() < len(x) * .08: return None
            at = np.median(c[near], 0)
        return at


def _balance(linear, wanted, most):
    """(Temperature, Tint) that bring a colour to these _ratios, inside `most`. `wanted`: one pair, or the band to be in."""
    p = np.zeros(2)
    band = np.stack([wanted, wanted], 1) if np.ndim(wanted) == 1 else wanted

    def at(p): return _ratios(spec.balance_matrix(1e6 / (1e6 / 6500 + p[0]), p[1]) @ linear)
    # warm and cold first: daylight and lamps differ in that alone. Tint takes what is left of green or magenta.
    for _ in range(20):
        for i in (0, 1):
            now = at(p)
            slope = (at(p + np.eye(2)[i]) - now)[i]
            p[i] = np.clip(p[i] + (_inside(now, band) - now)[i] / slope, -most[i], most[i])
    # inside the sliders' own range, warmest and coldest
    return 1e6 / np.clip(1e6 / 6500 + p[0], 1e6 / 12000, 1e6 / 2500), p[1]


def _inside(at, band):
    return np.clip(at, band[:, 0], band[:, 1])


def _colour(moments, paper):
    """(Temperature, Tint, what to say)."""
    if paper is not None:
        try:
            p = np.array([float(v) for v in paper])
            if p.shape != (3,) or not np.isfinite(p).all(): raise ValueError
            if p.max() > 1: p = p / 255
            if p.max() > .985 or p.min() < .06 or np.abs(_ratios(spec.to_linear(p))).max() > 1.8: raise ValueError
            t, tint = _balance(spec.to_linear(p), np.zeros(2), PAPER_MOST)
            return t, tint, "color set by the white paper"
        except (TypeError, ValueError): pass                # burnt, too dark or not paper: the face decides
    greys = [g for g in (m.grey() for m in moments) if g is not None]
    grey = np.median(greys, 0) if greys else None
    skins = [s for s in (m.skin() for m in moments if m.face is not None) if s is not None]
    if skins:
        ratios = np.array([_ratios(s) for s in skins])
        now = np.median(ratios, 0)
        skin = skins[int(np.argmin(np.abs(ratios - now).sum(1)))]
        now = _ratios(skin)
        to = _inside(now, BAND)
        band = BAND.copy()
        if grey is not None:
            # the room may ask for a little more, on the side of the band where few skins are
            more = _inside(to, USUAL) - to
            cast = -(grey - _inside(grey, GREY)) - (to - now)
            to = to + np.where(more * cast > 0, np.sign(more) * np.minimum(np.abs(more), np.abs(cast)), 0)
            band[:, 0], band[:, 1] = np.where(to > now, np.maximum(to, band[:, 0]), band[:, 0]), np.where(to < now, np.minimum(to, band[:, 1]), band[:, 1])
        if np.abs(to - now).max() < .01: return 6500.0, 0.0, "no color cast on the face"
        return *_balance(skin, band, FACE_MOST), "a color cast taken off the face"
    if grey is not None:
        to = _inside(grey, GREY)
        if np.abs(to - grey).max() >= .01:
            r, b = np.exp((grey[1] + grey[0]) / 2), np.exp((grey[1] - grey[0]) / 2)
            return *_balance(np.array([r, 1, b]) * .2, GREY, ROOM_MOST), "a color cast taken out, judged by the grey parts of the room"
        return 6500.0, 0.0, "no color cast in the room"
    return 6500.0, 0.0, "color left as recorded"


def _middle(m, s):
    """How bright the middle and the brightest part of the face are with these sliders, 0 to 1."""
    level = spec.grade(m.face, s) @ spec.LUMA
    return float(np.median(level)), float(np.percentile(level, 98))


def _short(m):
    """Stops of light the room is short of."""
    sure = np.clip((m.p80 - .10) / .20, 0, 1)
    return float(sure * np.clip(np.log2(_light(ROOM) / max(1e-4, _light(m.p80))), 0, 2))


def _step(m, balance):
    """Stops of light this moment needs, before any style."""
    if m.face is None:
        if m.p95 < .6 or m.half < .12: return min(1.2, _short(m))
        return -.3 if m.burnt > .15 else 0.0
    level = max(1e-4, _light(_middle(m, balance)[0]))
    if level > _light(HIGH): return max(-MOST_DOWN, np.log2(_light(HIGH) / level))
    missing = np.log2(_light(LOW) / level)
    if missing <= 0: return 0.0
    room = min(missing, _short(m))
    return min(MOST_UP, room + LIFT * (1 - np.exp(-(missing - room) / LIFT)))


def _fit(moments, style, custom, paper):
    style = looks.style_name(style)
    log = []
    good = [m for m in moments if not m.empty]
    if not good: return looks.recipe({}, style, custom), [f"{style}: the recording could not be measured, so the style was put on as it is."]
    seen = [m for m in good if m.face is not None]
    temperature, tint, said = _colour(seen or good, paper)
    base = spec.clean(dict(Temperature=temperature, Tint=tint))
    log.append(f"{style}: {said} (Temperature {temperature:.0f}, Tint {tint:+.0f}).")
    base["Exposure"] = float(np.median([_step(m, base) for m in seen or good]))
    look = looks.recipe(base, style, custom)
    if not seen:
        log.append(f"No face was found, so the room was judged. Exposure {look['Exposure']:+.2f}.")
        return _tidy(look), log
    plain = [_middle(m, base)[0] for m in seen]
    own = np.log2(_light(looks.FACE[style]) / _light(looks.FACE["Natural"]))
    wanted = [_light(f) * 2 ** (own * (min(1, f / LOW) if own < 0 else 1)) for f in plain]
    extra = looks.recipe({}, style, custom)["Exposure"] - looks.recipe({}, style)["Exposure"]      # Custom's own slider
    # more than this and the room would be sacrificed to a dark face under a style with much contrast
    low, most = -3.0, max(.1, look["Exposure"] - extra + .3)
    high = most
    for _ in range(14):
        e = (low + high) / 2
        got = [_middle(m, dict(look, Exposure=e)) for m in seen]
        over = np.median([np.log2(max(1e-5, _light(g[0])) / w) for g, w in zip(got, wanted)])
        burnt = np.median([g[1] for g in got]) - TOP
        # a face that was recorded burnt stays burnt: more darkness would only make it grey
        if spec.grade(np.ones((1, 3)), dict(look, Exposure=e))[0].mean() < (WHITE - .07 if burnt > 0 else WHITE): low = e
        elif over > 0 or burnt > 0 and over > -.5: high = e
        else: low = e
    look["Exposure"] = low
    # still too dark: ease the style's contrast, which pulls a dark face down, instead of flooding the room with light
    hard, soft = dict(look), looks.STYLES["Natural"]
    for k in range(5 if low > most - .02 else 0):
        got = [_middle(m, look)[0] for m in seen]
        if np.median([np.log2(max(1e-5, _light(g)) / w) for g, w in zip(got, wanted)]) > -.15: break
        look.update({n: hard[n] + (soft.get(n, 0) - hard[n]) * (k + 1) / 5 for n in EASED if abs(hard[n]) > abs(soft.get(n, 0))})
    look["Exposure"] = min(3, max(-3, low + extra))
    got = np.median([_middle(m, look)[0] for m in seen])
    log.append(f"Face brightness {np.median([np.median(m.face @ spec.LUMA) for m in seen]):.2f} as recorded, {got:.2f} with the style. "
               f"Exposure {look['Exposure']:+.2f}, judged at {len(seen)} moments.")
    return _tidy(look), log


def _tidy(look):
    return {n: round(v, 2 if n in ("Exposure", "Sharpen Radius") else 0) for n, v in look.items()}


def _box(face):
    if face is None: return None
    return tuple(face[k] for k in "xywh") if isinstance(face, dict) else tuple(face)[:4]


_finder, _one = None, Lock()               # the detector works on one picture at a time


def _find(image):
    """The largest face's box, or None. Finding faces must never stop a video."""
    global _finder
    from ..faces import track_face
    try:
        with _one:
            if _finder is None: _finder = track_face.make_detector()
            raw = track_face.detect_raw(_finder, image)
        return track_face.correct_box(*raw[:4], image.shape[1], image.shape[0]) if raw else None
    except (cv.error, OSError, AttributeError): return None


def fit_picture(images, style, faces=None, custom=None, paper=None):
    """The style for these pictures (BGR, 8 bits, as recorded): (settings, lines to log). faces: for each picture a box
    (x, y, w, h) in its pixels or None; without it they are looked for. custom: see looks.recipe. paper: the color
    (r, g, b), 0 to 255, that white paper has in the recording."""
    if isinstance(images, np.ndarray) and images.ndim == 3: images, faces = [images], [faces] if faces is not None else None
    boxes = [_find(i) for i in images] if faces is None else [_box(f) for f in faces]
    boxes += [None] * (len(images) - len(boxes))
    return _fit([_Moment(i, b) for i, b in zip(images, boxes)], style, custom, paper)


def fit(take, style, faces=None, model=None, times=(.25, .5, .75), stop=None, custom=None, paper=None):
    """The style fitted to a take: (settings, lines to log). style: a name from looks.STYLES, or "style:<name>".

    faces: the rows of an edit's face.json, if there is one, so nothing is looked for twice. model: accepted for the
    callers that have the person's outline at hand; not needed. stop: an Event that ends it with InterruptedError."""
    looks.style_name(style)
    from ..jobs.portrait import box
    cap = cv.VideoCapture(str(take))
    moments = []
    try:
        rate, count = cap.get(cv.CAP_PROP_FPS), cap.get(cv.CAP_PROP_FRAME_COUNT)
        for n, part in enumerate((*times, *MORE)):
            if n >= len(times) and (sum(m.face is not None for m in moments) >= min(2, len(times)) or not cap.isOpened()): break
            if stop is not None and stop.is_set(): raise InterruptedError("Preview cancelled.")
            at = int(max(0, min(count - 2, count * part)))
            cap.set(cv.CAP_PROP_POS_FRAMES, at)
            ok, image = cap.read()
            if not ok: continue
            moment = _Moment(image, (faces and box(faces, at + 1, rate, image.shape[1])) or _find(image))
            if not moment.empty: moments.append(moment)
    finally:
        cap.release()
    return _fit(moments, style, custom, paper)
