"""The screen as a soft light: which parts of it help this face, in this room. SPDX-License-Identifier: GPL-3.0-or-later

    test = ScreenTest(style="natural", key_side="auto")
    test.levels, test.tints                   # what the screen has to show now, one level and color for each of AREAS
    ScreenTest(others=1)                      # with a second screen: one more level, for all of it. See by_screen()
    test.feed(look(bgr, box), now)            # every picture; look() with box None when no face was found
    test.state                                # "running", "done" or "stopped"
    test.said, test.map, test.levels          # the outcome; `map` can be planned again for another style with plan_for()

A screen is large and near, so its light is soft; it is also weak. The first thing the test does is light all of it. When
that adds less than a tenth to the face, no pattern will help and the answer is a lamp. Only then six areas are tried
one by one. An area that shows up in glasses, or in something shiny behind the person, is left dark. Another screen,
such as a laptop's own beside the monitor, counts as one more area: it lights the face from its own side.

Every amount is linear light (measure.py). The camera's automatic exposure turns the whole picture down when the screen
lights up, so the face is compared with the room behind it, unless the exposure is held (`held=True`). The screen lights
the room a little too. How much follows from the areas and the whole screen together: see room_share().

Left and right are the person's own, for the face and for the screen in front of it. No Qt here, and no clock.
"""
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import measure

ROWS, COLUMNS = 2, 3
AREAS = tuple("%s %s" % (v, h) for v in ("top", "bottom") for h in ("left", "middle", "right"))
COUNT = len(AREAS)
BLACK = (0.0,) * COUNT
WHITE = "#FFFFFF"
OTHERS = 2                          # so many screens beside the first can be a light; more stay black
SPOTS = "it makes bright spots around your eyes, as in glasses"

# Starting values, to be judged on real cameras and screens.
WAIT = .9                           # seconds for the screen, the camera and its automatic exposure to follow a change
LOOK_SECONDS, LOOK_PICTURES = .3, 5
STEP_LIMIT = 8.0                    # without a still face for this long, the test stops
LEAST_GAIN = .10                    # of the face's light; under it the screen is not worth lighting
LEAST_AREA = .01                    # an area that adds less than this does nothing
MOVED = .2                          # of the face's width
GLARE = 1 / 600                     # share of the face's box that turned into bright spots around the eyes
SPOT = 1.6                          # so much brighter than the skin's own change explains
TOO_BRIGHT = .05                    # share of the face that lost all detail: nothing can be measured there
POWERS = (1.0, .3, .1)              # of the screen's light; a face that gets too bright is measured with less
LEAST_ROOM = .003                   # a room this black in the picture cannot be compared with
REFLECTION = .35                    # one spot behind the person gets this much brighter than the rest
LEAST_SPILL = .05                   # of the room by the whole screen; less cannot be told from grain
UNSTEADY = 1.25                     # the face with a black screen, brightest against darkest; beyond it the room changed
LEVELS = (0.0, .25, .5, .75, 1.0)
GRID = 32, 18
EYES = 48, 24
SCREEN_SHAPES = 1.6                 # brighter side against darker: about the most a screen in front of a face can do


@dataclass(frozen=True)
class Style:
    name: str
    about: str
    ratio: float                    # the brighter side of the face against the darker one
    over_under: float               # the upper half against the lower one
    share: float                    # how much of the face's light should come from the screen
    key: str                        # the color of the areas that light the brighter side
    fill: str                       # and of the others
    warmth: float = 1.0             # red against blue on the skin, in linear light, against the camera's own white balance

    @property
    def needs_lamp(self): return self.ratio > SCREEN_SHAPES


STYLES = {
    "natural": Style("Natural", "Soft, like a window. One side a little brighter.", 1.5, 1.1, .45, "#FFF1E4", "#F2F5FF"),
    "beauty": Style("Beauty", "Even, from above. Kind to skin.", 1.0, 1.2, .5, "#FFF0E2", "#FFF0E2", 1.07),
    "even": Style("Even", "Flat and clear, straight from the front.", 1.0, 1.0, .6, "#FFFFFF", "#FFFFFF"),
    "cinematic": Style("Cinematic", "One side brighter and warm, the other soft and cool. Needs a lamp or a window at your side; the screen softens the shadow.",
                       2.5, 1.2, .35, "#FFE4C8", "#D2E2FF", 1.22),
    "dramatic": Style("Dramatic", "One side in deep shadow. Needs a lamp or a window at your side; the screen adds a little.",
                      4.0, 1.2, .25, "#FFDDBE", "#C8DAFF", 1.22),
}


def by_screen(each):
    """Levels or colors, six for each screen: those of the first, and the one of every other six times."""
    return [tuple(each[:COUNT])] + [(one,) * COUNT for one in each[COUNT:]]


def color_of(level, tint):
    """The red, green and blue a screen has to be sent for this share of its full light."""
    codes = np.array([int(tint[i:i + 2], 16) for i in (1, 3, 5)], np.uint8)
    light = measure.to_linear(codes[None, None])[0, 0] * max(0.0, min(1.0, level))
    coded = np.where(light <= .0031308, light * 12.92, 1.055 * np.maximum(light, 1e-9) ** (1 / 2.4) - .055)
    return tuple(int(round(255 * float(c))) for c in coded)


def strength(tint):
    """How much light the tint lets through, 1 = white."""
    red, green, blue = (int(tint[i:i + 2], 16) for i in (1, 3, 5))
    return float(measure.luminance(measure.to_linear(np.array([[[blue, green, red]]], np.uint8)))[0, 0])


@dataclass
class Look:
    """One picture's sums."""
    box: tuple = None
    zones: np.ndarray = None        # the light on the person's left, right, upper and lower face
    room: float = None
    cells: np.ndarray = None        # the light in a grid over the picture; NaN on the person
    eyes: np.ndarray = None         # the light around the eyes, as a small picture of a fixed size
    blown: float = 0.0              # share of the face without any detail left


def _level(light):
    """The mean of the middle half. A median could only be one of the picture's 256 steps, each about 2% of the light."""
    light = np.sort(light, axis=None)
    return float(light[light.size // 4:light.size - light.size // 4].mean())


def look(bgr, box):
    if box is None: return Look()
    parts = [measure._part(bgr, box, *p) for p in ((.58, .25, .82, .85), (.18, .25, .42, .85), (.2, .15, .8, .5), (.2, .5, .8, .85))]
    lenses, middle = measure._part(bgr, box, .1, .2, .9, .6), measure._inner(bgr, box)
    if min(p.size for p in parts + [lenses, middle]) == 0: return Look()
    def light(part, most=20000):
        step = max(1, int((part.shape[0] * part.shape[1] / most) ** .5))
        return measure.luminance(measure.to_linear(part[::step, ::step]))
    zones = np.array([_level(light(p)) for p in parts])
    eyes = cv2.resize(light(lenses, 40000), EYES, interpolation=cv2.INTER_AREA)
    step = max(1, round(bgr.shape[1] / 480))
    cells = cv2.resize(light(bgr[::step, ::step], 1e9), GRID, interpolation=cv2.INTER_AREA).astype(float)
    h, w = bgr.shape[:2]
    behind = measure._behind((box[0] / w, box[1] / h, box[2] / w, box[3] / h)).astype(np.uint8)
    behind = cv2.resize(behind, GRID, interpolation=cv2.INTER_AREA) > 0
    cells[~behind] = np.nan
    room = float(np.nanmedian(cells)) if behind.sum() >= 20 else None
    return Look(tuple(box), zones, room, cells, eyes, float((middle[::2, ::2].max(axis=2) >= measure.CLIPPED).mean()))


def _middle(looks):
    rooms = [l.room for l in looks if l.room is not None]
    cells = np.stack([l.cells for l in looks])
    return Look(tuple(np.median([l.box for l in looks], axis=0)), np.mean([l.zones for l in looks], axis=0),
                float(np.mean(rooms)) if len(rooms) == len(looks) else None, np.median(cells, axis=0),
                np.median([l.eyes for l in looks], axis=0).astype(np.float32), float(np.median([l.blown for l in looks])))


def new_spots(before, after):
    """The share of the face's box that holds bright spots around the eyes that were not there before. Each place is
    compared with itself, so the white of an eye, a pale forehead and any tone of skin count for nothing."""
    old, new = np.maximum(before.eyes, 1e-4), after.eyes
    change = cv2.medianBlur((new / old).astype(np.float32), 5)              # what the skin did here; a spot is smaller
    change = cv2.medianBlur(cv2.resize(change, (EYES[0] // 2, EYES[1] // 2), interpolation=cv2.INTER_AREA), 5)
    change = cv2.resize(change, EYES, interpolation=cv2.INTER_LINEAR)
    near = cv2.dilate(old, np.ones((3, 3), np.uint8))                       # a head is never quite still
    return float((new > SPOT * near * change).mean()) * (.8 * .4)


def reflection(before, after):
    """How much more one spot behind the person brightened than everything behind them did."""
    if not before.room or not after.room: return 0.0
    change = after.cells / after.room - before.cells / before.room
    if np.isnan(change).all(): return 0.0
    return float(np.nanmax(change) - np.nanmedian(change))


def key_zone(base, key_side):
    """0 = the person's left is the bright side, 1 = the right. Automatic follows the light that is already there."""
    return {"left": 0, "right": 1}.get(key_side, 0 if base[0] >= base[1] else 1)


def room_share(base, areas, whole):
    """How much one area adds to the room, as a share of the room without the screen.

    With automatic exposure only face/room is known: `base` with a black screen, `areas` with each area, `whole` with all
    of them. Light adds up, so (base + every area's part) / (1 + count * k) is `whole`; k follows, if it is the same for
    each area. Without it a dark room, which the screen lights well, would look as if the parts did not make the whole."""
    count = len(areas)
    under = count * whole - sum(areas)
    if under <= .05 * count * whole: return 0.0
    k = (sum(areas) - (count - 1) * base - whole) / under
    return k if count * k > LEAST_SPILL else 0.0


def colors(base, adds, style, key_side="auto"):
    """The color of each area: the key's where it lights the brighter side about as much as the other one, or more."""
    adds, key = np.asarray(adds, float), key_zone(base, key_side)
    return tuple(style.key if a[key] >= .9 * a[1 - key] else style.fill for a in adds)


def plan(base, adds, usable, glare, style, key_side="auto", most=1.0):
    """The levels that come nearest to the style. base: 4 zones; adds: what each area adds to them at full light."""
    through = np.array([strength(c) for c in colors(base, adds, style, key_side)])
    base, adds = np.asarray(base, float), np.asarray(adds, float) * through[:, None]
    usable = [bool(u) for u in usable]
    tries = most * np.stack([t.ravel() for t in np.meshgrid(*(LEVELS if u else (0.0,) for u in usable), indexing="ij")], axis=1)
    zones = np.maximum(base + tries @ adds, 1e-6)
    key = key_zone(base, key_side)
    face, dark = (zones[:, 0] + zones[:, 1]) / 2, (base[0] + base[1]) / 2
    share = 1 - dark / face
    wanted = min(style.share, float(share.max()))                       # what this screen can do at most
    ratio = zones[:, key] / zones[:, 1 - key]
    over = zones[:, 2] / zones[:, 3]
    flare = (tries > 0) @ np.asarray(glare, float) / GLARE
    cost = (10 * np.maximum(0, wanted - share) ** 2 + 2 * np.log(ratio / style.ratio) ** 2 + .75 * np.log(over / style.over_under) ** 2
            + 20 * np.maximum(0, flare - .8) ** 2 + .004 * tries.sum(axis=1))
    return tuple(float(v) for v in tries[int(np.argmin(cost))])


def plan_for(found, style, key_side="auto"):
    """The levels for another style from an earlier test's map, or None when the map is of no use."""
    try:
        base, adds, usable, glare, most = (np.asarray(found[k], float) for k in ("base", "adds", "usable", "glare", "most"))
    except (KeyError, TypeError, ValueError): return None
    count = usable.size
    if not COUNT <= count <= COUNT + OTHERS: return None
    if (base.shape, adds.shape, usable.shape, glare.shape, most.shape) != ((4,), (count, 4), (count,), (count,), ()): return None
    if not all(np.isfinite(a).all() for a in (base, adds, usable, glare, most)) or not usable.any() or (base < 0).any(): return None
    if not 0 < most <= 1: return None
    return plan(base, adds, usable, glare, STYLES.get(style, STYLES["natural"]), key_side, float(most))


def colors_for(found, style, key_side="auto"):
    """The colors that go with plan_for()."""
    return colors(found["base"], found["adds"], STYLES.get(style, STYLES["natural"]), key_side)


@dataclass
class ScreenTest:
    style: str = "natural"
    key_side: str = "auto"
    held: bool = False              # the camera's exposure does not move by itself
    others: int = 0                 # screens beside the first
    state: str = "running"
    said: str = "Sit as you will for the take. Look at the camera and keep still."
    levels: tuple = ()
    map: dict = None
    gain: float = None              # what the plan adds to the face, measured
    worked: bool = False
    dropped: dict = field(default_factory=dict)     # {area: why it stays dark}

    def __post_init__(self):
        self.count = COUNT + self.others
        self.black = (0.0,) * self.count
        self.tints = (WHITE,) * self.count
        self.areas = AREAS + (("the other screen",) if self.others == 1 else ("the second screen", "the third screen")[:self.others])
        self._steps = self._run()
        self._since = None
        self._looks, self._home = [], None
        self._begin(next(self._steps))

    @property
    def progress(self): return min(1.0, self._step / (self.count + 7))

    _step = 0

    def _begin(self, levels):
        self.levels, self._since, self._looks = levels, None, []
        self._step += 1

    def feed(self, seen, now):
        if self.state != "running": return
        if self._since is None: self._since = self._asked = now
        if now - self._since < WAIT: return
        if now - self._asked > STEP_LIMIT:
            return self._stop("You moved, or your face was not seen. Sit as for the take, look at the camera and try again.")
        # Without a room there is nothing to compare with; it is there at first and goes when the face comes nearer.
        if seen.box is None or not self._still(seen.box) or (seen.room is None and not self.held and self._home is not None):
            self._looks, self._since = [], now - WAIT + .3               # look again when the face is back in its place
            return
        self._looks.append((now, seen))
        if len(self._looks) < LOOK_PICTURES or now - self._looks[0][0] < LOOK_SECONDS: return
        got = _middle([s for _, s in self._looks])
        if self._home is None: self._home = got.box
        try: self._begin(self._steps.send(got))
        except StopIteration: pass

    def _still(self, box):
        if self._home is None: return True
        x, y, w, h = self._home
        return (abs(box[0] + box[2] / 2 - x - w / 2) < MOVED * w and abs(box[1] + box[3] / 2 - y - h / 2) < MOVED * h
                and abs(box[2] - w) < MOVED * w)

    def _stop(self, why):
        self.state, self.said, self.levels = "stopped", why, self.black

    def stop(self):
        if self.state == "running": self._stop("Stopped. Nothing was changed.")

    def _zones(self, seen):
        return seen.zones if self.held else seen.zones / max(seen.room, 1e-4)

    def _run(self):
        """Each `yield` shows a pattern and comes back with what the camera saw of it."""
        black = yield self.black
        if not self.held and black.room is None:
            return self._stop("You fill the picture, so the camera's own brightness changes cannot be told from the "
                              "screen's light. Move back a little, or lock the camera first.")
        if not self.held and black.room < LEAST_ROOM:
            return self._stop("What is behind you is black in the picture, so there is nothing to compare your face with. "
                              "Turn on a small lamp in the room, or lock the camera first.")
        if black.blown > TOO_BRIGHT: return self._stop("Your face is too bright in the picture already. The light box is not needed.")
        for power in POWERS:
            white = yield (power,) * self.count
            if white.blown <= TOO_BRIGHT: break
        else: return self._stop("The light box makes your face too bright to measure. Turn the screen's brightness down and test again.")
        base = self._zones(black)
        dark = max(float(base[:2].mean()), 1e-4)
        whole = float(self._zones(white)[:2].mean())
        self.gain = (whole / dark - 1) / power
        if self.gain < LEAST_GAIN: return self._too_weak()
        seen_zones, glare, usable, blacks, spots = np.zeros((self.count, 4)), np.zeros(self.count), np.zeros(self.count, bool), [base], []
        for i in range(self.count):
            if i == 3:                                                   # the room may have changed meanwhile
                black = yield self.black
                blacks.append(self._zones(black))
            seen = yield tuple(power * (j == i) for j in range(self.count))
            seen_zones[i] = self._zones(seen) * base / np.maximum(blacks[-1], 1e-4)     # a slow drift is taken out
            glare[i] = new_spots(black, seen)
            spots.append(reflection(black, seen))
        black = yield self.black
        blacks.append(self._zones(black))
        faces = [float(b[:2].mean()) for b in blacks]
        if max(faces) > UNSTEADY * max(min(faces), 1e-4):
            return self._stop("The light in the room changed during the test, or you moved. Try again.")
        k = 0.0 if self.held else room_share(dark, seen_zones[:, :2].mean(axis=1).tolist(), whole)
        adds = np.maximum(0, seen_zones * (1 + k) - base) / power
        self._spill = k / power
        for i in range(self.count):
            face = float(adds[i, :2].mean())
            if glare[i] >= GLARE: self.dropped[self.areas[i]] = SPOTS
            elif spots[i] >= REFLECTION and spots[i] >= power * face / (max(black.room or 1e-4, 1e-4) if self.held else 1):
                self.dropped[self.areas[i]] = "it reflects behind you"
            elif face < LEAST_AREA * dark: self.dropped[self.areas[i]] = "it adds nothing"
            else: usable[i] = True
        if not usable.any():
            why = sorted(set(self.dropped.values()))
            return self._no_use("Every part of the screen was left out: %s." % " or ".join(why))
        most = 1.0
        self.map = dict(base=base.tolist(), adds=adds.tolist(), usable=usable.tolist(), glare=glare.tolist(), most=most)
        self.tints = colors(base, adds, STYLES[self.style], self.key_side)
        for _ in range(4):
            levels = plan(base, adds, usable, glare, STYLES[self.style], self.key_side, most)
            if not any(levels):
                self.state, self.levels = "done", self.black
                self.said = "The room already gives you this look, so the light box stays dark in a take."
                return
            seen = yield levels
            if seen.blown > TOO_BRIGHT:
                most = self.map["most"] = most * .4
                continue
            if new_spots(black, seen) < GLARE: return self._finish(levels, base, self._zones(seen) * (1 + self._spill * sum(v * strength(c) for v, c in zip(levels, self.tints))))
            lit = [i for i in range(self.count) if levels[i]]
            worst = max(lit, key=lambda i: levels[i] * (glare[i] + 1e-6))      # fine alone, too much together
            usable[worst] = False
            self.dropped[self.areas[worst]] = SPOTS
            self.map["usable"] = usable.tolist()
            if not usable.any(): break
        self._no_use("The light box makes your face too bright, or makes bright spots around your eyes.")

    def _too_weak(self):
        self._no_use(("All its light together makes your face only %d%% brighter" % max(0, round(100 * self.gain))
                      + ("." if self.held else " than what is behind you.")) if self.gain > .005 else
                     "The camera sees no more light on your face with the screen lit.")

    def _no_use(self, why):
        self.state, self.levels, self.map, self.worked = "done", self.black, None, False
        self.said = why + " Use a lamp in front of you, a little above your eyes. The light box stays dark in a take."

    def _finish(self, levels, base, zones):
        style = STYLES[self.style]
        self.gain = float(zones[:2].mean() / max(base[:2].mean(), 1e-4)) - 1
        if self.gain < LEAST_GAIN:
            self.state, self.levels, self.worked = "done", self.black, False
            self.said = ("In this style the light box adds only about %d%% to the light on your face, so it stays dark in a take. "
                         "Try the style Even, or use a lamp in front of you." % max(0, round(100 * self.gain)))
            return
        key = key_zone(base, self.key_side)
        ratio = float(zones[key] / max(zones[1 - key], 1e-6))
        self.state, self.levels, self.worked = "done", levels, True
        said = ["The light box adds about %d%% to the light on your face." % round(100 * self.gain)]
        side, other = ("left", "right") if key == 0 else ("right", "left")
        said.append("Both sides are about equal." if .87 < ratio < 1.15 else
                    "Your %s side gets %.1f times the light of your %s." % ((side, ratio, other) if ratio > 1 else (other, 1 / ratio, side)))
        if ratio < .8 * style.ratio:
            said.append("%s wants about %.1f times on your %s side. A screen alone cannot do that: put a lamp or sit by a window on your %s, "
                        "then test again." % (style.name, style.ratio, side, side) if style.needs_lamp else
                        "%s wants about %.1f times. A lamp on your %s would do it." % (style.name, style.ratio, side))
        elif ratio > 1.6 * style.ratio:
            said.append("%s wants about %.1f times. Move the light on your %s farther to the front." % (style.name, style.ratio, side))
        for area, level in zip(self.areas[COUNT:], levels[COUNT:]):
            if level: said.append("%s%s lights you too." % (area[0].upper(), area[1:]))
        why = {}
        for area, reason in self.dropped.items(): why.setdefault(reason, []).append(area)
        said += ["Left dark, because %s: %s." % (reason, ", ".join(areas)) for reason, areas in why.items()]
        self.said = " ".join(said)
