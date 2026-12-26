"""Hold a camera's automatic settings still for a take. SPDX-License-Identifier: GPL-3.0-or-later

    lock = CameraLock(controls, store)       # controls: camera_controls.Controls; store: a file, or None
    lock.start(now)
    lock.feed(face_level, now)               # once for each measured picture: the face's linear light, None = no face
    lock.state, lock.said, lock.locked       # "off", "settling", "checking", "locked" or "refused"
    lock.undo()                              # every setting as it was; True when the camera confirms all of them

Each automatic setting in turn: wait until the face is steady, read what the camera chose, set exactly that by hand,
and look at ten pictures. A face that changed, or a picture that went dark, undoes that setting at once. Nothing is
called locked that was not confirmed by the camera and seen in the picture.

Many cameras do not tell what automatic does: they name an old exposure, and brighten the picture inside without a word.
Held at what they name, the picture is nearly black. Then the exposure and the gain that give the same face are looked for
by hand (_Match), and the result is checked like any other setting. If there are none, the camera stays on automatic.

How things were is written to `store` before the first change and removed only when the camera has confirmed that all
is back, so restore_leftover() repairs a camera after a crash. No Qt here, and no clock: the caller gives the time.
"""
from collections import deque
import math
import os
from statistics import median

from studio.core import atomic

ORDER = ("exposure", "gain", "white_balance", "focus")
WORDS = {"exposure": "exposure", "gain": "gain", "white_balance": "white balance", "focus": "focus", "power_line": "flicker setting"}

# Starting values, to be judged on real cameras.
PICTURES = 10                                        # looked at before and after a change
STEADY = .05                                         # the light may move this much and still count as settled
SETTLE_SECONDS = 1.0                                 # and has to stay so for this long
SETTLE_LIMIT = 10.0
OLD_PICTURES = .6                                    # seconds after a change that may still show the time before it
CHECK_LIMIT = 4.0
CHANGED = .10                                        # of the face's linear light
COLOUR_CHANGED = .08                                 # of red to green or blue to green
SOFTER = .30
DARK = .15
TRIES = 3                                            # to put a setting back
SHUTTER = -5                                         # 1/32 second, about the longest that keeps 30 pictures a second
SLOWER = .85                                         # of the pictures a second that came before: a longer shutter takes them
PROBE = 5                                            # pictures looked at for each try
CLOSE = .04                                          # near enough to stop looking
NEAREST = .30                                        # without gain a step of exposure doubles the light: this near will do
MATCH_LIMIT = 25.0
TINTS = 3400, 4000, 4600, 5200, 5800, 6400           # white balances to try, in kelvin
TINT_NEAR = .15                                      # of red against blue; nothing nearer: the camera keeps its own


def _listed(names):
    names = [WORDS[n] for n in names]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _read_store(store):
    try: got = atomic.read_json(store, {}) if store else {}
    except (OSError, ValueError): return {}
    cameras = got.get("cameras") if isinstance(got, dict) else None
    return {k: v for k, v in cameras.items() if isinstance(v, dict) and isinstance(v.get("was"), dict)} if isinstance(cameras, dict) else {}


def _write_store(store, cameras):
    if not store: return
    if cameras:
        os.makedirs(os.path.dirname(os.fspath(store)) or ".", exist_ok=True)
        atomic.write_json(store, {"schema": 1, "cameras": cameras}, keep_bak=False)     # an old copy would undo twice
    elif os.path.exists(store):
        os.remove(store)


def _good(was):
    """Only what we can hand to a camera: the file may have been damaged."""
    return {n: [v[0], v[1]] for n, v in was.items() if n in WORDS and isinstance(v, list) and len(v) == 2
            and type(v[0]) is int and type(v[1]) is bool}


def _put_back(controls, was):
    """Every setting is tried, whatever happens to the others. Returns those the camera did not confirm."""
    failed = []
    for name, (value, auto) in was.items():
        try: ok = controls.set(name, value, auto)
        except (OSError, RuntimeError, ValueError): ok = False
        if not ok: failed.append(name)
    return failed


def restore_leftover(store, open_controls):
    """Put back what an unfinished session left. Call before the camera is used. Returns a sentence, or "" for nothing
    to say. A camera that is not here now keeps its entry for another day."""
    cameras = _read_store(store)
    back, stuck, damaged = [], [], []
    for key, entry in list(cameras.items()):
        name, was = str(entry.get("name") or "the camera"), _good(entry["was"])
        if len(was) < len(entry["was"]) or not was:
            damaged.append(name)
            entry["was"] = was
            if not was:
                del cameras[key]
                continue
        # By its place, not by its name: another camera of the same make must not get these.
        controls = open_controls(entry.get("id") or key, name if key == name else "")
        if controls is None: continue
        try: failed = _put_back(controls, was)
        finally: controls.close()
        if failed:
            entry["was"] = {n: was[n] for n in failed}
            stuck.append("%s: %s" % (name, _listed(failed)))
        else:
            del cameras[key]
            back.append(name)
    if not back and not stuck and not damaged: return ""
    try: _write_store(store, cameras)
    except OSError: pass                             # it is tried again next time, which does no harm
    said = []
    if back: said.append("The Studio put back the settings of %s after an unfinished session." % " and ".join(back))
    if stuck: said.append("These camera settings could not be put back. " + ". ".join(stuck) + ".")
    if damaged: said.append("The record of how %s was set could not be read in full. Unplugging a camera and plugging it "
                            "in again usually resets it." % " and ".join(damaged))
    return " ".join(said)


class _Match:
    """Looks for the exposure and gain that give a face its light back: try_ is to be set, seen() tells what came of it.
    More gain and a longer exposure both make the picture brighter; nothing else is taken for granted."""

    def __init__(self, target, exposure, gain, pace):
        self.target, self.exposure, self.gain, self.pace = target, exposure, gain, pace
        self.enough = CHANGED if gain else NEAREST
        self.top = gain.low + (gain.high - gain.low) // max(1, gain.step) * max(1, gain.step) if gain else None
        self.best = None                             # (how far off, level, exposure, gain)
        self.done = False
        self._steps = self._look()
        self.try_ = next(self._steps)

    def seen(self, level, pace):
        try: self.try_ = self._steps.send((level, pace))
        except StopIteration: self.done = True

    def _look(self):
        low, high, step = self.exposure.low, self.exposure.high, max(1, self.exposure.step)
        exposure = min(max(SHUTTER, low), high)
        came_from = 0
        while True:
            way = yield from (self._gains(exposure) if self.gain else self._one(exposure, None))
            if not way or came_from == -way: return                     # found, or it lies between two exposures
            came_from, exposure = way, exposure + way * step
            if not low <= exposure <= high: return

    def _one(self, exposure, gain):
        """0 when this will do, 1 when it needs more light, -1 when less."""
        level, pace = yield exposure, gain
        if exposure > SHUTTER and pace < SLOWER * self.pace: return 0         # fewer pictures than automatic gave
        off = abs(level / self.target - 1)
        if self.best is None or off < self.best[0]: self.best = (off, level, exposure, gain)
        return 0 if off <= CLOSE else 1 if level < self.target else -1

    def _gains(self, exposure):
        low, high, step = self.gain.low, self.gain.high, max(1, self.gain.step)
        way = yield from self._one(exposure, self.top)
        if way >= 0: return way
        way = yield from self._one(exposure, low)
        if way <= 0: return way
        while high - low > step:                                        # low is too dark, high is too bright
            middle = low + (high - low) // step // 2 * step
            way = yield from self._one(exposure, middle)
            if not way: return 0
            if way > 0: low = middle
            else: high = middle
        return 0


class CameraLock:
    def __init__(self, controls, store=None):
        self.controls, self.store = controls, store
        self.key = getattr(controls, "device", "") or getattr(controls, "name", "") or "camera"
        self.state, self.said = "off", "The camera is on automatic."
        self.locked = set()
        self.not_locked = {}                         # {setting: why}
        self.was = _good(_read_store(store).get(self.key, {}).get("was", {}))       # from before any change of ours
        self._recent = deque(maxlen=PICTURES)
        self.level = None                            # the face's light at the lock
        self.changed = set(self.was)                 # settings that are not yet back as they were
        self.already, self.unseen, self.waiting, self.flicker = set(), set(), [], ""
        self.stuck = False                           # a setting could not be put back
        self.first = None                            # the face before anything was held
        self.match, self.matched = None, False       # looking for an exposure and a gain by hand; it was done
        self.brightness = self.toned = ""
        self.warmth, self.tints, self.tinted = None, None, []           # looking for a white balance

    # ---- the camera, which may be gone at any moment
    def _read(self):
        try: return self.controls.read() if self.controls else {}
        except (OSError, RuntimeError, ValueError): return {}

    def _set(self, name, value, auto):
        return not _put_back(self.controls, {name: (value, auto)}) if self.controls else False

    def _save(self):
        cameras = _read_store(self.store)
        if self.was: cameras[self.key] = {"name": getattr(self.controls, "name", ""), "id": self.key, "was": self.was}
        else: cameras.pop(self.key, None)
        _write_store(self.store, cameras)

    def _remember(self, found):
        """Keep how it was, before the first change."""
        self.was = {name: [control.value, control.auto] for name, control in found.items()}
        self._save()

    # ---- the steps
    def start(self, now, power_line=None, warmth=None):
        """`power_line` 50 or 60 also tells the camera which lamps flicker around it, if it takes that. With `warmth` the
        white balance is held where the face's red against blue is that many times what automatic makes of it. The person's
        own skin is the measure, so it suits every tone; it needs `colour` in feed()."""
        if self.state in ("settling", "checking", "locked"): return
        if self.was and not self.undo():             # left over: automatic has to be back before it can be held
            return self._refuse("The camera stays as it is. " + self.said)
        self.locked, self.not_locked, self.level = set(), {}, None
        self.unseen, self.flicker, self.stuck, self.first = set(), "", False, None
        self._recent.clear()
        self.match, self.matched, self.brightness, self.toned = None, False, "", ""
        self.warmth, self.tints, self.tinted, self.searched = warmth, None, [], False
        found = self._read()
        self.can_gain = bool(found.get("gain") and found["gain"].can_manual and found["gain"].high > found["gain"].low)
        if not found: return self._refuse("This camera does not let the Studio hold its settings. It stays on automatic.")
        self.waiting, held = [], {}
        for name in ORDER:
            control = found.get(name)
            if name == "gain" and not (control and control.can_auto): continue      # it moves with the exposure, and does not say so
            if control is None: self.not_locked[name] = "this camera offers no control of it"
            elif name == "white_balance" and warmth and not control.auto and control.can_auto and control.can_manual:
                self.waiting.append(name); held[name] = control                      # automatic first: it is the measure
            elif not control.auto and control.can_auto: self.locked.add(name)       # already held by hand
            elif not control.can_manual: self.not_locked[name] = "it can only be automatic"
            elif not control.auto: self.not_locked[name] = "the camera does not say whether it moves by itself"
            else: self.waiting.append(name); held[name] = control
        self.already = set(self.locked)
        if "exposure" in held and self.can_gain: held.setdefault("gain", found["gain"])            # it may have to be raised
        hertz = {50: 1, 60: 2}.get(power_line)
        line = found.get("power_line") if hertz else None
        if line and line.value != hertz and line.low <= hertz <= line.high: held["power_line"] = line
        try: self._remember(held)
        except OSError:
            self.was = {}                            # nothing was changed yet
            return self._refuse("The camera was left on automatic, because the Studio could not save how it was.")
        if "power_line" in held:
            self.changed.add("power_line")
            if self._set("power_line", hertz, False): self.flicker = " The camera is set for %d Hz lamps." % power_line
            else: self._undo_one("power_line")
        elif line and line.value == hertz: self.flicker = " The camera was already set for %d Hz lamps." % power_line
        if hertz and not self.flicker: self.flicker = " The camera did not take a setting for %d Hz lamps." % power_line
        if "white_balance" in held and not held["white_balance"].auto:
            self.changed.add("white_balance")
            if not self._set("white_balance", held["white_balance"].value, True):
                self._undo_one("white_balance")
                self.waiting.remove("white_balance")
                self.not_locked["white_balance"] = "the camera refused"
        if self.waiting and not self.stuck: self._settle(now)
        else: self._finish()

    def _settle(self, now):
        self.state, self.since = "settling", now
        self.seen = []
        self.said = "Waiting for the camera to settle. Sit still and look at the lens."

    def feed(self, face_level, now, colour=None, sharpness=None):
        """`colour` is (red to green, blue to green) of the face, `sharpness` any number that grows with detail. With
        them white balance and focus are checked in the picture too; without them `said` tells that they were not."""
        if self.state == "locked":
            self._recent.append(face_level)
            if self.level is None and len(self._recent) == PICTURES and all(self._recent): self.level = median(self._recent)
            return
        if self.state not in ("settling", "checking"): return
        if self.match: return self._look(face_level, now)
        if self.tints is not None: return self._tint(face_level, colour, now)
        # A black picture has no face in it, so there the caller's None is the same as a face that left.
        if face_level is not None and face_level > 0 and not (self.state == "checking" and now - self.since < OLD_PICTURES):
            self.seen.append((now, face_level, colour, sharpness))
        elif self.state == "settling": self.seen = []
        self._steady(now) if self.state == "settling" else self._compare(now)

    def _steady(self, now):
        window = [s for s in self.seen if s[0] >= now - SETTLE_SECONDS]
        if len(window) < PICTURES: window = self.seen[-PICTURES:]       # a slow camera
        if self.seen and now - self.seen[0][0] >= SETTLE_SECONDS and len(window) >= PICTURES:
            levels = [s[1] for s in window]
            if max(levels) - min(levels) <= STEADY * median(levels) and self._color_settled(window): return self._hold_next(window, now)
        if now - self.since > SETTLE_LIMIT:
            why = ("your face was not seen, so it could not be checked" if not window else
                   "the camera sent too few pictures" if len(window) < PICTURES else "the light on your face kept changing")
            self._give_up(why)

    def _color_settled(self, window):
        """Before a white balance is looked for, automatic has to have ended its own. Halves are compared, because one step
        of a dark picture's 256 is a large share of its color."""
        if not self.warmth or self.waiting[0] != "white_balance": return True
        reds = [s[2][0] / s[2][1] for s in window if s[2] and s[2][1]]
        half = len(reds) // 2
        return not half or abs(median(reds[:half]) / median(reds[half:]) - 1) <= 2 * STEADY

    def _let_go(self, name):
        """One that was only put on automatic to be measured goes back."""
        if name in self.changed and name in self.was and name not in self.locked: self._undo_one(name)

    def _hold_next(self, window, now):
        self.before = self._sum(window)
        self.pace = (len(window) - 1) / max(1e-6, window[-1][0] - window[0][0])
        if self.first is None or not self.locked - self.already: self.first = self.before[0]
        while self.waiting and not self.stuck:
            name = self.waiting.pop(0)
            if name == "gain" and "exposure" not in self.locked:
                self.not_locked[name] = "the exposure is still automatic"
                continue
            control = self._read().get(name)
            if control is None:
                self._let_go(name)
                self.not_locked[name] = "the camera stopped answering"
                continue
            self.name = name
            self.changed.add(name)
            if name == "white_balance" and self.warmth and abs(self.warmth - 1) > .02 and self._search_tint(now): return
            if self._set(name, control.value, False):
                self.state, self.since, self.seen = "checking", now, []
                self.said = "Checking the %s. Stay as you are." % WORDS[name]
                return
            self._undo_one(name)
            self.not_locked.setdefault(name, "the camera refused")
        self._finish()

    @staticmethod
    def _sum(pictures):
        colours = [p[2] for p in pictures if p[2]]
        sharp = [p[3] for p in pictures if p[3] is not None]
        return (median(p[1] for p in pictures), [median(c[i] for c in colours) for i in (0, 1)] if colours else None,
                median(sharp) if sharp else None)

    def _compare(self, now):
        if len(self.seen) < PICTURES:
            if now - self.since > CHECK_LIMIT:
                if self._search(now): return
                self._fail("your face was not seen afterwards, so it was put back", now)
            return
        level, colour, sharp = self._sum(self.seen)
        was_level, was_colour, was_sharp = self.before
        why = ""
        if level < DARK * was_level: why = "the picture went dark, so it was put back"
        elif max(abs(level / was_level - 1), abs(level / self.first - 1)) > CHANGED: why = "the light on your face changed, so it was put back"
        elif colour and was_colour and any(abs(a / b - 1) > COLOUR_CHANGED for a, b in zip(colour, was_colour) if b):
            why = "the color changed, so it was put back"
        elif self.name == "focus" and sharp is not None and was_sharp and sharp < (1 - SOFTER) * was_sharp:
            why = "the picture went soft, so it was put back"
        else:
            still = self._read().get(self.name)
            if not still: why = "the camera stopped answering"
            elif still.auto: why = "the camera went back to automatic"
        if why and max(abs(level / was_level - 1), abs(level / self.first - 1)) > CHANGED and self._search(now): return
        if why and self.name == "white_balance" and self._search_tint(now, why): return
        looked = {"white_balance": bool(colour and was_colour), "focus": sharp is not None and bool(was_sharp)}.get(self.name, True)
        if why: return self._fail(why, now)
        self.locked.add(self.name)
        if self.matched and self.can_gain and self.name == "exposure":
            self.locked.add("gain")
            self.waiting = [n for n in self.waiting if n != "gain"]
        if not looked: self.unseen.add(self.name)
        self.level = level
        self._hold_next(self.seen, now)

    def _fail(self, why, now):
        """The setting that was just checked goes back, and the gain that was found with it."""
        self._undo_one(self.name)
        if self.matched and self.name == "exposure":
            self._undo_gain()
            self.brightness = ""
        if self.name == "white_balance":
            self.toned = ""
            if self.searched: self.first = self.first_was
        self.not_locked.setdefault(self.name, why)
        self._go_on(now)

    def _search_tint(self, now, why=""):
        """Begin to look for the white balance that gives the face its color. False when there is no point. `why`: what
        was wrong with the camera's own value, when that was tried first."""
        control, colour = self._read().get("white_balance"), self.before[1]
        if self.searched or control is None or not colour or min(colour) <= 0 or control.low >= control.high: return False
        self.grid = control.low, control.high, max(1, control.step)
        self.tints = sorted({self._on_grid(t) for t in TINTS if control.low <= t <= control.high} or {control.low, control.high})
        self.searched, self.tint_why, self.tinted, self.refined = True, why, [], False
        self.name, self.state = "white_balance", "checking"
        self.style_log = math.log(self.warmth or 1.0)
        self.aim, self.first_was = colour[0] / colour[1] * (self.warmth or 1.0), self.first
        self.said = "Finding the color. Stay as you are."
        self._try_tint(now)
        return True

    def _on_grid(self, value):
        low, high, step = self.grid
        return min(high, low + round((value - low) / step) * step)

    def _try_tint(self, now):
        """Set the next one that the camera takes."""
        self.seen, self.tried = [], now
        while self.tints and not self._set("white_balance", self.tints[0], False): self.tints.pop(0)
        if not self.tints: self._choose_tint(now)

    def _tint(self, level, colour, now):
        if now - self.tried < OLD_PICTURES: return
        if level and colour and min(colour) > 0: self.seen.append((now, level, colour, None))
        if len(self.seen) < PROBE:
            if now - self.tried > CHECK_LIMIT: self._no_tint("your face was not seen, so it was put back", now)
            return
        level, colour, _ = self._sum(self.seen)
        self.tinted.append((math.log(colour[0] / colour[1] / self.aim), self.tints.pop(0), level, colour))
        self._try_tint(now)

    def _choose_tint(self, now):
        """All were tried: the nearest one, after one more try where the aim must lie."""
        if not self.tinted: return self._no_tint("the camera refused", now)
        off, value, level, colour = min(self.tinted, key=lambda t: abs(t[0]))
        if abs(off) > CLOSE and not self.refined:
            tried = sorted(self.tinted, key=lambda t: t[1])
            between = [(a, b) for a, b in zip(tried, tried[1:]) if a[0] * b[0] < 0]
            if between:
                a, b = min(between, key=lambda p: abs(p[0][0]) + abs(p[1][0]))
                more = self._on_grid(a[1] + (b[1] - a[1]) * a[0] / (a[0] - b[0]))
            else: more = self.grid[1] if value == tried[-1][1] else self.grid[0] if value == tried[0][1] else value
            if more not in [t[1] for t in tried]:
                self.refined = bool(between)                             # from an edge it may be worth going between once more
                self.tints = [more]
                return self._try_tint(now)
        # Never colder than the camera makes it by itself for a style that wants it warmer.
        if abs(off) > TINT_NEAR or self.style_log + off < -CLOSE: return self._no_tint("no setting of it came near the color it should have", now)
        self.tints = None
        if not self._set("white_balance", value, False): return self._no_tint("the camera refused", now)
        # What was seen there is the measure from here on: a white balance moves the light a little as well.
        self.first, self.before = level, (level, colour) + tuple(self.before[2:])
        self.seen, self.since = [], now
        if self.style_log:
            self.toned = (" The color is suited to the light style." if abs(off) <= .05 and off >= -self.style_log / 2 else
                          " The color is as near to the light style as this camera allows.")
        self.said = "Checking the white balance. Stay as you are."

    def _no_tint(self, why, now):
        """The style's color is out of reach. What the camera does by itself is held then, or what was set by hand before."""
        self.tints = None
        if self.tint_why: return self._fail(self.tint_why, now)          # its own value was tried already
        value, auto = self.was["white_balance"]
        if self.style_log: self.toned = " The color of the light style could not be reached with this camera."
        if not auto:
            self._undo_one("white_balance")
            if not self.stuck: self.locked.add("white_balance"); self.already.add("white_balance")
            return self._go_on(now)
        if not self._set("white_balance", value, True): return self._fail(why, now)
        self.warmth = None
        self.waiting.insert(0, "white_balance")
        self._settle(now)

    # ---- by hand, when automatic does not say what it does
    @property
    def searching(self):
        """The picture may be black now. The caller then gives the light of the place where the face was."""
        return self.match is not None

    def _search(self, now):
        """Begin to look for the exposure and gain that give the face its light back. False when there is no point."""
        if self.name != "exposure" or self.matched or "gain" in self.locked: return False
        found = self._read()
        exposure, gain = found.get("exposure"), found.get("gain") if self.can_gain else None
        if exposure is None or exposure.low == exposure.high and not gain: return False
        self.matched, self.since = True, now
        self.match = _Match(self.first, exposure, gain, self.pace)
        self.said = "Matching the brightness by hand. Stay as you are. The picture may go dark for a moment."
        self._try(now)
        return True

    def _try(self, now):
        exposure, gain = self.match.try_
        self.seen, self.tried = [], now
        ok = self._set("exposure", exposure, False)
        if self.match and self.match.gain:
            self.changed.add("gain")
            ok = self._set("gain", gain, False) and ok
        if not ok: self._no_match(now, "the camera refused")

    def _look(self, level, now):
        if now - self.since > MATCH_LIMIT: return self._matched(now)
        if now - self.tried < OLD_PICTURES: return
        if level is not None: self.seen.append((now, max(level, 1e-6)))
        if len(self.seen) < PROBE:
            if now - self.tried > CHECK_LIMIT: self._matched(now)       # no pictures, or nobody can say how bright they are
            return
        pace = (len(self.seen) - 1) / max(1e-6, self.seen[-1][0] - self.seen[0][0])
        self.match.seen(median(s[1] for s in self.seen), pace)
        self._matched(now) if self.match.done else self._try(now)

    def _matched(self, now):
        best, enough = self.match.best, self.match.enough
        if best and best[3] is not None and best[3] == self.match.top and best[1] < self.first: enough = NEAREST     # all the light there is
        if best is None or best[0] > enough:
            dark = best is None or best[1] < self.first
            return self._no_match(now, "by hand this camera makes the picture %s than on automatic; %s light on your face may help"
                                  % (("darker", "more") if dark else ("brighter", "less")))
        self.match.try_ = best[2:]
        self._try(now)
        if self.match is None: return
        if best[0] > CHANGED:                        # the nearest step, and the measure for what is held after it
            self.brightness = (" The picture is a little darker than on automatic; more light on your face helps." if best[1] < self.first else
                               " The picture is a little brighter than on automatic.")
            self.first, self.before = best[1], (best[1],) + tuple(self.before[1:])
        self.match, self.since = None, now           # and now it is checked like any other setting
        self.said = "Checking the exposure. Stay as you are."

    def _no_match(self, now, why):
        self.match = None
        self._undo_one("exposure")
        self._undo_gain()
        self.not_locked.setdefault("exposure", why)
        self._go_on(now)

    def _undo_gain(self):
        if "gain" in self.changed: self._undo_one("gain")

    def _go_on(self, now):
        """After a setting was put back: automatic has to find its place again before the next one."""
        self._settle(now) if self.waiting and not self.stuck else self._finish()

    def _undo_one(self, name):
        if any(self._set(name, *self.was[name]) for _ in range(TRIES)):
            del self.was[name]
            self.changed.discard(name)
            try: self._save()
            except OSError: pass                     # the older record only puts back what is already back
        else: self.stuck = True                      # nothing more is held on top of a picture that may be wrong

    def _give_up(self, why):
        for name in self.waiting:
            self._let_go(name)
            self.not_locked[name] = why
        self.waiting = []
        self._finish()

    def _refuse(self, said):
        self.state, self.said = "refused", said

    def _finish(self):
        """What is held and what is not, in one or two sentences."""
        if self.stuck:
            back = self.undo()
            return self._refuse("The camera could not be locked. " + ("Everything is as it was before." if back else self.said))
        missing = [n for n in ORDER if n in self.not_locked]
        reasons = {}
        for n in missing: reasons.setdefault(self.not_locked[n], []).append(n)
        rest = " ".join("Not locked: %s, because %s." % (_listed(names), why) for why, names in reasons.items())
        ours = [n for n in ORDER if n in self.locked and n not in self.already]
        old = [n for n in ORDER if n in self.already]
        said = []
        if ours: said.append("Locked: %s." % _listed(ours))
        if old: said.append("Already set by hand before: %s." % _listed(old))
        for name in sorted(self.unseen):
            if name in ours: said.append("The camera confirms the %s, but the picture was not checked for it." % WORDS[name])
        if not said: said.append("The camera stays on automatic.")
        # Settings we did not manage to put back stay in `was`, and undo() tries them again.
        self.was = {n: v for n, v in self.was.items() if n in self.changed}
        try: self._save()
        except OSError: pass
        self.state = "locked" if self.locked else "refused"
        self.said = " ".join(said + ([rest] if rest else [])) + self.brightness + self.toned + self.flicker

    @property
    def drift(self):
        """How far the face's light is from what it was at the lock: .03 is 3% brighter. None when it cannot be told.
        Only a fact to show: the light, the person or the camera may have moved."""
        levels = [x for x in self._recent if x]
        if self.state != "locked" or not self.level or len(levels) < PICTURES: return None
        return median(levels) / self.level - 1

    def confirm(self):
        """Ask the camera again, before a take. A camera that was unplugged has forgotten its lock. False = not all held."""
        if self.state != "locked": return False
        now = self._read()
        lost = {n for n in self.locked if n not in now or now[n].auto}
        if not lost: return True
        self.locked -= lost
        self.said = "No longer locked: %s. Lock the camera again." % _listed([n for n in ORDER if n in lost])
        if not self.locked: self.state = "refused"
        return False

    def undo(self):
        """Put everything back. False when the camera did not confirm it all; the record stays, and undo() may be
        called again."""
        self.was = {n: v for n, v in self.was.items() if n in self.changed}
        failed = _put_back(self.controls, self.was) if self.controls else list(self.was)
        self.was = {n: self.was[n] for n in failed}
        self.changed = set(failed)
        try: self._save()
        except OSError: pass
        self.locked, self.waiting, self.level, self.match, self.tints = set(), [], None, None, None
        self._recent.clear()
        self.state = "off"
        self.said = ("The camera did not confirm that these are back as they were: %s. The Studio tries again the next "
                     "time you open the recording window. Unplugging the camera and plugging it in again usually resets it." % _listed(failed)
                     if failed else "The camera is as it was before.")
        return not failed
