"""What the camera's picture says about the light. SPDX-License-Identifier: GPL-3.0-or-later

    meter = Meter()                       # about two seconds of the live picture
    meter.add(bgr, time.monotonic())      # every frame, at any rate, until meter.done
    reading = meter.result()              # a Reading; advice.py turns it into words

A picture's numbers are coded for the eye: 2.5 times the number is about 7.5 times the light. Every level and ratio here
is taken after going back to real (linear) light, 0 = black to 1 = the most the camera can show.

The picture is the camera's own, NOT mirrored: the left side of the picture is the person's right side. Fields named
`left` and `right` are the person's own. A page that shows a mirrored preview must still hand over the camera's own frame.

What could not be measured is None, and `why` holds the sentence that says so. Nothing is guessed. No Qt here.
"""
from dataclasses import dataclass, field

import cv2
import numpy as np

from studio.faces import track_face

# Starting values. None of them has been tried on a real webcam yet.
SECONDS = 2.0
SAMPLE_WIDTH = 480                  # points taken across a frame; never averaged, so the noise of a pixel stays
CELLS = 64, 48                      # across, down: the grid that follows each place over time
FACE_EVERY = .3                     # seconds between two searches for the face
CLIPPED, CRUSHED = 250, 12          # coded: at or above, at or below = no detail left
STILL = .06                         # a place whose light changes more than this share is moving
LEAST_FRAMES, LEAST_RATE = 12, 12   # for flicker
FLICKER_MOTION = .25                # with more of the background moving, flicker cannot be told
FLICKER_WAVES = .7, 8               # dark bands down one picture
MAINS_PULSES = 100, 120             # a lamp blinks twice for each wave of 50 or 60 Hz mains
IN_STEP = 1.2                       # Hz: this near to a multiple of the frame rate, bands (nearly) stand still
SKIN_RED = 1.15, 3.4                # red against green in linear light, from very light to very dark skin
SKIN_BLUE = .35, 1.0                # blue against green
PAPER_AREA = .15, 4.0               # of the face's box
PAPER_BRIGHTER = 1.4                # than the same place without the sheet
PAPER_OVER_FACE = 1.15
PAPER_UNEVEN = .15
PAPER_FILL = .85                    # how much of its own rectangle it fills
PAPER_CAST = .4, 2.5                # outside this it is a coloured thing, not a white one

_CODED = np.arange(256) / 255.0
_LINEAR = np.where(_CODED <= .04045, _CODED / 12.92, ((_CODED + .055) / 1.055) ** 2.4).astype(np.float32)
_WEIGHTS = np.array([.0722, .7152, .2126], np.float32)      # blue, green, red


def to_linear(bgr):
    """Coded 0 to 255 -> the real amount of light, 0 to 1."""
    return cv2.LUT(np.ascontiguousarray(bgr), _LINEAR)


def luminance(linear):
    return linear @ _WEIGHTS


def find_faces(detector, bgr):
    """Every face as (x, y, w, h), the largest first. The picture is made as small as track_face makes it."""
    h, w = bgr.shape[:2]
    k = min(1.0, track_face.DETECT_LONG_SIDE / max(w, h))
    small = cv2.resize(bgr, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA) if k < 1 else bgr
    sh, sw = small.shape[:2]
    detector.setInputSize((sw, sh))
    found = detector.detect(small)[1]
    boxes = [] if found is None else [(float(f[0]) * w / sw, float(f[1]) * h / sh,
                                       float(f[2]) * w / sw, float(f[3]) * h / sh) for f in found]
    return sorted(boxes, key=lambda b: -b[2] * b[3])


def find_face(detector, bgr):
    face = track_face.detect_raw(detector, bgr)
    return face[:4] if face else None


def _part(picture, box, x0, y0, x1, y1):
    """The part of the box between these shares of its width and height, kept inside the picture."""
    x, y, w, h = box
    rows, cols = picture.shape[:2]
    left, right = max(0, int(x + x0 * w)), min(cols, int(np.ceil(x + x1 * w)))
    top, bottom = max(0, int(y + y0 * h)), min(rows, int(np.ceil(y + y1 * h)))
    return picture[top:max(top, bottom), left:max(left, right)]


def _inner(picture, box):
    return _part(picture, box, .18, .15, .82, .85)


def face_level(bgr, box):
    """The light on the middle of the face, 0 to 1. None when the box is outside the picture. Made for every frame."""
    part = _inner(bgr, box)
    if not part.size: return None
    step = max(1, int((part.shape[0] * part.shape[1] / 16000) ** .5))
    return float(np.median(luminance(to_linear(part[::step, ::step]))))


@dataclass
class Reading:
    face: tuple = None              # x, y, width, height as shares of the picture
    faces: int = None
    size: float = None              # the face's height as a share of the picture's
    off_centre: float = None        # -0.5 to 0.5; above 0 the face is right of the picture's middle (the person's left)
    headroom: float = None          # the share of the picture above the face's box
    level: float = None             # the light on the face
    clipped: float = None           # share of the face too bright to hold detail
    crushed: float = None           # share of the face too dark to hold detail
    left: float = None              # the light on the person's own left side of the face
    right: float = None
    ratio: float = None             # the brighter side against the darker one, 1 or more
    background: float = None        # the light behind the person
    background_ratio: float = None  # background against face. A pale wall behind dark skin is high too, in good light
    hot_spots: float = None         # share of what is behind the person with no detail left (a window, a lamp)
    brightest: float = None         # the light of the brightest hundredth of the picture: low = dark all over
    flicker: float = None           # percent, up and down from the middle
    flicker_blind: tuple = ()       # lamps blinking this often a second are in step with the camera and cannot be seen
    noise: float = None             # grain on places that keep still, in steps of 0 to 255
    cast: tuple = None              # red/green, blue/green; 1, 1 = no cast seen
    cast_source: str = None         # "paper" or "skin"
    motion: float = None            # share of the picture that moves
    frame_rate: float = None
    why: dict = field(default_factory=dict)


@dataclass
class Paper:
    box: tuple                      # x, y, width, height in the picture's pixels
    cast: tuple                     # red/green, blue/green
    level: float


class Meter:
    """Collects a short stretch of the live picture. Keeps small samples only, never whole frames."""

    def __init__(self, seconds=SECONDS, detector=None, faces=None):
        self.seconds = seconds
        self._detector = detector
        self._faces = faces or self._look           # faces(bgr) -> boxes, the largest first
        self._reset()

    def _reset(self):
        self.shape = self.first = self.last = self._previous = None
        self._times, self._light, self._grain, self._stills = [], [], [], []
        self._searched = None

    def _look(self, bgr):
        if self._detector is None: self._detector = track_face.make_detector()
        return find_faces(self._detector, bgr)

    @property
    def progress(self):
        return 0.0 if self.first is None else min(1.0, (self.last - self.first) / self.seconds)

    @property
    def done(self):
        return self.progress >= 1

    def add(self, bgr, now):
        if self.shape != bgr.shape: self._reset()             # the first frame, or the camera changed its picture
        if self.first is not None and (self.done or now <= self.last): return
        if self.first is None: self.first, self.shape = now, bgr.shape
        self.last = now
        step = max(1, round(bgr.shape[1] / SAMPLE_WIDTH))
        sample = np.ascontiguousarray(bgr[::step, ::step])
        green = sample[:, :, 1].astype(np.float32)
        if self._previous is not None:
            change = green - self._previous
            if not change.any(): return                        # the same frame handed over twice
            middle = cv2.resize(change, CELLS, interpolation=cv2.INTER_AREA)
            self._grain.append(cv2.resize(change * change, CELLS, interpolation=cv2.INTER_AREA) - middle * middle)
        self._previous = green
        self._times.append(now)
        self._light.append(cv2.resize(luminance(to_linear(sample)), CELLS, interpolation=cv2.INTER_AREA))
        if self._searched is None or now - self._searched >= FACE_EVERY:
            self._searched = now
            h, w = bgr.shape[:2]
            boxes = [(x / w, y / h, bw / w, bh / h) for x, y, bw, bh in self._faces(bgr)]
            self._stills.append((sample, boxes))

    def result(self):
        r = Reading()
        if not self._times:
            for name in ("face", "level", "background", "flicker", "noise", "cast", "motion"):
                r.why[name] = "The camera sent no picture."
            return r
        self._measure_face(r)
        light = np.stack(self._light)
        r.brightest = float(np.median([np.percentile(luminance(to_linear(s)), 99) for s, _ in self._stills]))
        behind = _behind(r.face)
        sigma, moving = self._measure_motion(r, light)
        self._measure_noise(r, light, sigma, moving)
        self._measure_flicker(r, light, behind, moving)
        return r

    def _measure_face(self, r):
        seen = [(sample, boxes) for sample, boxes in self._stills if boxes]
        r.faces = int(np.median([len(b) for _, b in self._stills]))
        if len(seen) * 2 < len(self._stills) or not seen:
            r.faces = 0
            for name in ("face", "level", "background", "cast"): r.why[name] = "No face was found in the picture."
            r.hot_spots = float(np.median([(s.max(axis=2) >= CLIPPED).mean() for s, _ in self._stills]))
            return
        r.faces = max(1, r.faces)
        one = seen[0][1][0]                                     # with two people, stay with the same one
        seen = [(sample, [max(boxes, key=lambda b: (_overlap(b, one), b[2] * b[3]))]) for sample, boxes in seen]
        r.face = x, y, w, h = tuple(float(v) for v in np.median([b[0] for _, b in seen], axis=0))
        r.size, r.off_centre, r.headroom = h, x + w / 2 - .5, y
        rows = [_still(sample, boxes[0]) for sample, boxes in seen]
        rows = [row for row in rows if row]
        if not rows:
            for name in ("level", "background", "cast"): r.why[name] = "The face is at the edge of the picture."
            return
        def middle(name):
            values = [row[name] for row in rows if row[name] is not None]
            return float(np.median(values)) if values else None
        for name in ("level", "clipped", "crushed", "left", "right", "background", "hot_spots"):
            setattr(r, name, middle(name))
        dark = _LINEAR[CRUSHED]
        if max(r.left, r.right) > dark: r.ratio = max(r.left, r.right) / max(min(r.left, r.right), dark)
        else: r.why["ratio"] = "Your face is too dark in the picture to compare its two sides."
        if r.background is None: r.why["background"] = "You fill the picture, so what is behind you cannot be measured."
        elif r.level > 0: r.background_ratio = r.background / max(r.level, dark)
        red, blue = middle("red"), middle("blue")
        if red is None: r.why["cast"] = "Your face is too dark or too bright in the picture to judge its color."
        else:
            r.cast = _outside(red, SKIN_RED), _outside(blue, SKIN_BLUE)
            r.cast_source = "skin"
            r.why["cast"] = "Judged by skin, which shows only a strong color. A white sheet of paper tells more."

    def _measure_motion(self, r, light):
        """-> the grain of one sample (coded, None = unknown) and which places move."""
        if len(light) < 4:
            for name in ("motion", "noise", "flicker"): r.why[name] = "The camera sent too few pictures."
            return None, None
        sigma = float(np.median(np.sqrt(np.maximum(np.stack(self._grain), 0) / 2)))
        mean = np.maximum(light.mean(axis=0), 1e-4)
        share = light / mean
        common = np.median(share, axis=2, keepdims=True)           # what a whole row does together: exposure and flicker
        spread = (share - common).std(axis=0)
        coded = 255 * np.maximum(mean, 1e-4) ** (1 / 2.2)
        count = self._previous.size / (CELLS[0] * CELLS[1])
        moving = spread > np.maximum(STILL, 4 * 2.2 * sigma / coded / count ** .5)
        r.motion = float(moving.mean())
        return sigma, moving

    def _measure_noise(self, r, light, sigma, moving):
        if sigma is None: return
        mean = light.mean(axis=0)
        useful = ~moving & (mean > _LINEAR[25]) & (mean < _LINEAR[225])      # grain is lost in black and in white
        if useful.sum() < 30:
            r.why["noise"] = "Too little of the picture keeps still and holds detail."
            return
        r.noise = float(np.sqrt(max(0, np.median(np.stack(self._grain)[:, useful])) / 2))

    def _measure_flicker(self, r, light, behind, moving):
        """Lamps on the mains blink. The camera reads its rows one after another, so the blinking shows as dark bands
        that sit elsewhere in every frame. What a whole frame does together (automatic exposure) is taken out."""
        if moving is None: return
        steps = np.diff(self._times)
        usual = np.median(steps)
        r.frame_rate = float(np.maximum(1, np.round(steps / usual)).sum() / steps.sum())
        r.flicker_blind = tuple(p for p in MAINS_PULSES if abs(p - round(p / r.frame_rate) * r.frame_rate) < IN_STEP)
        if len(light) < LEAST_FRAMES or r.frame_rate < LEAST_RATE:
            r.why["flicker"] = "The camera sends too few pictures a second to see flicker."
            return
        mean = light.mean(axis=0)
        useful = behind & (mean > _LINEAR[25]) & (mean < _LINEAR[240])
        if useful.sum() < 100 or moving[useful].mean() > FLICKER_MOTION:
            r.why["flicker"] = "Too much of the picture moved, or was black or white, to see flicker."
            return
        useful &= ~moving
        rows = np.flatnonzero(useful.sum(axis=1) >= 5)
        if len(rows) < CELLS[1] // 2:
            r.why["flicker"] = "Too little of what is behind you can be seen to find flicker."
            return
        share = np.stack([np.median((light[:, y] / np.maximum(mean[y], 1e-4))[:, useful[y]], axis=1) for y in rows], axis=1)
        share -= share.mean(axis=1, keepdims=True)
        most = 0.0
        for waves in np.arange(FLICKER_WAVES[0], FLICKER_WAVES[1], .1):
            turn = 2 * np.pi * waves * rows / CELLS[1]
            basis = np.stack([np.ones_like(turn), np.cos(turn), np.sin(turn)], axis=1)
            fit = np.linalg.lstsq(basis, share.T, rcond=None)[0]
            most = max(most, ((basis @ fit) ** 2).mean())
        r.flicker = float(100 * (2 * most) ** .5)


def bright_spots(bgr, box=None):
    """Places without any detail left, such as a lamp or a window, as (x, y, width, height) in shares of the picture. Shine
    on the face is left out: the check tells about it by itself."""
    import cv2
    across, down = 32, 18
    step = max(1, bgr.shape[1] // 640)
    small = (bgr[::step, ::step].max(axis=2) >= CLIPPED).astype(np.float32)
    hot = (cv2.resize(small, (across, down), interpolation=cv2.INTER_AREA) > .25).astype(np.uint8)
    if box is not None:
        h, w = bgr.shape[:2]
        x, y = (np.arange(across) + .5) / across * w, (np.arange(down) + .5) / down * h
        hot[np.ix_((y >= box[1]) & (y < box[1] + box[3]), (x >= box[0]) & (x < box[0] + box[2]))] = 0
    count, _, stats, _ = cv2.connectedComponentsWithStats(hot, connectivity=4)
    return [(x / across, y / down, w / across, h / down) for x, y, w, h, _ in stats[1:count].tolist()]


def _overlap(a, b):
    wide, high = (min(a[i] + a[i + 2], b[i] + b[i + 2]) - max(a[i], b[i]) for i in (0, 1))
    return max(0, wide) * max(0, high)


def _outside(value, limits):
    """1 inside the limits; else how many times beyond the nearer one."""
    return value / limits[0] if value < limits[0] else value / limits[1] if value > limits[1] else 1.0


def _behind(face):
    """Which cells show neither the head nor the body under it."""
    mask = np.ones((CELLS[1], CELLS[0]), bool)
    if face:
        x, y, w, h = face
        def cut(x0, y0, x1, y1):
            mask[max(0, int(y0 * CELLS[1])):max(0, int(np.ceil(y1 * CELLS[1]))),
                 max(0, int(x0 * CELLS[0])):max(0, int(np.ceil(x1 * CELLS[0])))] = False
        cut(x - .35 * w, y - .5 * h, x + 1.35 * w, y + 1.2 * h)
        cut(x - 1.1 * w, y + 1.0 * h, x + 2.1 * w, 1)
    return mask


def _still(sample, face):
    """One frame's sums. `face` is in shares of the picture."""
    rows, cols = sample.shape[:2]
    box = face[0] * cols, face[1] * rows, face[2] * cols, face[3] * rows
    inner = _inner(sample, box)
    sides = _part(sample, box, .10, .25, .42, .85), _part(sample, box, .58, .25, .90, .85)
    if min(inner.size, sides[0].size, sides[1].size) == 0: return None
    linear = to_linear(inner)
    top = inner.max(axis=2)
    out = dict(level=float(np.median(luminance(linear))), clipped=float((top >= CLIPPED).mean()),
               crushed=float((top <= CRUSHED).mean()))
    # The picture is not mirrored, so its left is the person's right.
    out["right"], out["left"] = (float(np.median(luminance(to_linear(side)))) for side in sides)
    holds = (top < CLIPPED) & (top > 30)
    out["red"] = out["blue"] = None
    if holds.mean() > .5:
        blue, green, red = np.median(linear[holds], axis=0)
        green = max(float(green), 1e-4)
        out["red"], out["blue"] = float(red) / green, float(blue) / green
    light = luminance(to_linear(sample))
    behind = cv2.resize(_behind(face).astype(np.uint8), (cols, rows), interpolation=cv2.INTER_NEAREST) > 0
    out["background"] = float(light[behind].mean()) if behind.mean() > .05 else None
    # Not the clothes: a white shirt is no window. The share is of the whole picture.
    out["hot_spots"] = float(((sample.max(axis=2) >= CLIPPED) & behind).mean())
    return out


def find_paper(bgr, box, before):
    """The white sheet held beside the face, or None when in any doubt.

    `before` is a frame of the same camera from just before the sheet came up. A window, a lamp and a wall were there
    already; a sheet was not. Nothing in one single picture tells an evening window from a sheet of paper."""
    if before is None or before.shape != bgr.shape: return None
    step = max(1, round(bgr.shape[1] / SAMPLE_WIDTH))
    size = bgr.shape[1] // step, bgr.shape[0] // step
    now, then = (cv2.resize(p, size, interpolation=cv2.INTER_AREA) for p in (bgr, before))
    x, y, w, h = (v / step for v in box)
    level = face_level(now, (x, y, w, h))
    if level is None: return None
    linear = to_linear(now)
    light, old = luminance(linear), np.maximum(luminance(to_linear(then)), 1e-3)
    share = light / old
    gain = float(np.median(share))                             # the camera's own answer to the white sheet
    look = np.zeros(light.shape, bool)
    x0, x1, y0, y1 = (max(0, int(v)) for v in (x - 2.5 * w, x + 3.5 * w, y - .8 * h, y + 2.2 * h))
    look[y0:y1, x0:x1] = True
    look[max(0, int(y)):int(y + h), max(0, int(x)):int(x + w)] = False
    mask = (look & (share > PAPER_BRIGHTER * gain) & (light > PAPER_OVER_FACE * level)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    outlines, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    found = [o for o in outlines if cv2.contourArea(o) >= PAPER_AREA[0] * w * h]
    if len(found) != 1: return None                            # none, or a choice between two
    outline = found[0]
    area = cv2.contourArea(outline)
    _, (rw, rh), _ = cv2.minAreaRect(outline)
    if area > PAPER_AREA[1] * w * h or area < PAPER_FILL * rw * rh or max(rw, rh) > 2.2 * min(rw, rh): return None
    px, py, pw, ph = cv2.boundingRect(outline)
    if px <= max(1, x0) or py <= max(1, y0) or px + pw >= min(size[0], x1) - 1 or py + ph >= min(size[1], y1) - 1:
        return None                                            # it goes on where it cannot be followed
    sheet = np.zeros(light.shape, np.uint8)
    cv2.drawContours(sheet, [outline], -1, 1, -1)
    edge = max(1, int(min(rw, rh) * .08))
    sheet = cv2.erode(sheet, np.ones((2 * edge + 1, 2 * edge + 1), np.uint8)) > 0
    if not sheet.any() or (now[sheet].max(axis=1) >= CLIPPED - 5).mean() > .01: return None
    if light[sheet].std() > PAPER_UNEVEN * light[sheet].mean(): return None
    blue, green, red = np.median(linear[sheet], axis=0)
    cast = float(red / green), float(blue / green)
    if not all(PAPER_CAST[0] < c < PAPER_CAST[1] for c in cast): return None
    return Paper((px * step, py * step, pw * step, ph * step), cast, float(np.median(light[sheet])))


def with_paper(reading, paper):
    """The reading with its color taken from the sheet instead of the skin."""
    reading.cast, reading.cast_source = paper.cast, "paper"
    reading.why.pop("cast", None)
    return reading
