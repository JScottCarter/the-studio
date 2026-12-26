"""What to do about the light, in plain words. SPDX-License-Identifier: GPL-3.0-or-later

    advise(reading)          # what to change, the most important first; the page shows one at a time
    summary(reading)         # one line
    not_measured(reading)    # what could not be seen, said openly

Left and right are the person's own (measure.py says how that follows from the picture).

A face is never called too dark for its own tone. Dark skin in good light and light skin in a dim room can have the same
level. What differs is the rest of the picture: grain, lost detail, and nothing bright anywhere.
"""
from dataclasses import dataclass

# Starting values, in linear light (measure.py). None of them has been tried on a real webcam yet.
HOT_SPOTS = .03                     # share of the picture with no detail left
BEHIND = 3.0                        # background against face
LOW_LEVEL = .10                     # below this, look for signs of too little light
NO_LEVEL = .012                     # below this the camera sees next to nothing, whatever the skin
DARK_ALL_OVER = .25                 # the brightest hundredth of the picture
CRUSHED = .15
TOO_BRIGHT = .75
CLIPPED, CLIPPED_BAD = .05, .15
UNEVEN, UNEVEN_BAD = 4.0, 8.0
FLICKER, FLICKER_BAD = 3.0, 8.0     # percent
CAST, CAST_BAD = 1.15, 1.35
NOISE, NOISE_BAD = 4.0, 8.0         # steps of 0 to 255
SMALL, LARGE = .12, .62             # the face's height in the picture
OFF_CENTRE = .2
LEAST_HEADROOM = .05


@dataclass(frozen=True)
class Advice:
    key: str
    level: str                      # "bad", "warn" or "note"
    title: str
    text: str


def _level(value, bad): return "bad" if value >= bad else "warn"


def _dark_everywhere(r): return r.brightest is not None and r.brightest < DARK_ALL_OVER


def _face(r):
    if r.face is not None: return None
    if "face" in r.why and r.faces is None: return Advice("face", "bad", "No picture", r.why["face"])
    if _dark_everywhere(r):
        return Advice("face", "bad", "No face found", "The picture is very dark. Turn on a lamp in front of you and look at the camera.")
    return Advice("face", "bad", "No face found", "Sit in front of the camera and look at it. If you already do, put a lamp in front of you.")


def _behind(r):
    if r.background_ratio is None or r.background_ratio < BEHIND: return None
    if (r.hot_spots or 0) >= HOT_SPOTS:
        return Advice("behind", "bad", "Bright light behind you",
                      "Turn so that the window or lamp is in front of you, or close the curtain and switch the lamp off.")
    return Advice("behind", "note", "What is behind you is much brighter than your face",
                  "If a window or a lamp is behind you, turn to face it. If it is only a pale wall, you can leave it.")


def _dark(r):
    if r.level is None or r.level >= LOW_LEVEL: return None
    text = "Put a soft lamp in front of you, a little above your eyes, or sit facing a window."
    lost = r.crushed is not None and r.crushed >= CRUSHED
    # Grain alone is the same for everybody in the room, so it has its own hint and never makes a dark face "too dark".
    if r.level < NO_LEVEL or lost or (r.noise is not None and r.noise >= NOISE and _dark_everywhere(r)):
        return Advice("dark", "bad", "Too little light", text)
    if _dark_everywhere(r):
        return Advice("dark", "note", "The whole picture is dark", "If it looks dark to you too, " + text[0].lower() + text[1:])
    return None


def _bright(r):
    if r.level is not None and r.level > TOO_BRIGHT and (r.clipped or 0) >= CLIPPED / 2:     # very pale skin may be this light
        return Advice("bright", "bad", "Too much light on your face", "Move the lamp farther away, or turn it down.")
    if r.clipped is not None and r.clipped >= CLIPPED:
        return Advice("clipped", _level(r.clipped, CLIPPED_BAD), "Shiny spots on your face have no detail",
                      "Move the lamp farther away, or let it shine on a wall or through a thin white cloth.")
    return None


def _uneven(r):
    if r.ratio is None or r.ratio < UNEVEN: return None
    side, other = ("left", "right") if r.left < r.right else ("right", "left")
    return Advice("uneven", _level(r.ratio, UNEVEN_BAD), "Your %s side is much darker" % side,
                  "Turn a little toward the light on your %s, or put a white sheet or a second lamp on your %s." % (other, side))


def _flicker(r):
    if r.flicker is None or r.flicker < FLICKER: return None
    return Advice("flicker", _level(r.flicker, FLICKER_BAD), "The light flickers",
                  "Switch your lamps off one at a time to find the one that flickers, then use another. Daylight never flickers.")


def _cast(r):
    if r.cast is None: return None
    red, blue = r.cast
    size = max(red, 1 / red, blue, 1 / blue)
    if size < CAST: return None
    parts = {"red": red, "green": 1.0, "blue": blue}
    most, least = max(parts, key=parts.get), min(parts, key=parts.get)
    tint = {("red", "blue"): "orange", ("red", "green"): "pink", ("green", "blue"): "yellow-green", ("green", "red"): "blue-green",
            ("blue", "red"): "blue", ("blue", "green"): "purple"}[most, least]
    if most == "green" and .9 < red / blue < 1.1: tint = "green"
    return Advice("cast", "warn" if r.cast_source != "paper" else _level(size, CAST_BAD), "The picture looks " + tint,
                  "Use one kind of light: daylight alone or lamps alone. Move away from walls and screens in a strong color.")


def _noise(r):
    if r.noise is None or r.noise < NOISE: return None
    return Advice("noise", _level(r.noise, NOISE_BAD), "The picture is grainy", "Add more light in front of you. The grain gets less by itself.")


def _framing(r):
    if r.face is None: return
    x, y, w, h = r.face
    if x <= .005 or x + w >= .995 or y <= .005 or y + h >= .995:
        yield Advice("edge", "warn", "Your face is near the edge", "Move so that your whole face is in the picture.")
    elif r.size < SMALL: yield Advice("far", "warn", "You are far away", "Move closer to the camera.")
    elif r.size > LARGE: yield Advice("near", "warn", "You are very close", "Move back from the camera.")
    elif abs(r.off_centre) > OFF_CENTRE:
        yield Advice("centre", "note", "You are not in the middle",
                     "Move to your %s, or turn the camera toward you. You can leave it if you want it so." % ("right" if r.off_centre > 0 else "left"))
    elif r.headroom < LEAST_HEADROOM:
        yield Advice("headroom", "note", "Little room above your head", "Tilt the camera up a little.")
    if (r.faces or 0) > 1:
        yield Advice("faces", "note", "More than one face", "The light is measured on the largest one.")


def advise(reading):
    found = [rule(reading) for rule in (_face, _behind, _dark, _bright, _uneven, _flicker, _cast, _noise)]
    return [a for a in found if a] + list(_framing(reading))


_NAMES = (("level", "The light on your face"), ("ratio", "The two sides of your face"), ("background", "The background"),
          ("flicker", "Flicker"), ("cast", "Color"), ("noise", "Grain"))


def not_measured(reading):
    out = ["%s could not be measured. %s" % (name, reading.why[key]) for key, name in _NAMES
           if key in reading.why and getattr(reading, key) is None]
    if reading.flicker_blind and reading.flicker is not None:
        out.append("Lamps that blink %s times a second are in step with your camera, so their flicker cannot be seen here."
                   % " or ".join(map(str, reading.flicker_blind)))
    return out


def summary(reading):
    found = advise(reading)
    serious = [a for a in found if a.level != "note"]
    if serious:
        return serious[0].title + "." + ("" if len(serious) == 1 else " %d more to look at." % (len(serious) - 1))
    if reading.flicker_blind or any(getattr(reading, key) is None for key, _ in _NAMES):
        return "No fault found, but not everything could be measured."
    return "The light looks good."
