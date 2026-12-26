"""The picture styles and the named looks of look version 2. SPDX-License-Identifier: GPL-3.0-or-later

A style (`STYLES`) is put on top of a take's own balance, and `fit.py` then sets Exposure for the face. A named look is
a fixed set of sliders. The first version's values (jobs/styles.py, engines/takeeditor/fit_look.py and looks/) were
chosen through a film curve that Blender added unasked: it made white grey and pale colours paler. They stay for older
versions; the ones here give the same moods without it. `convert` does the same for a look somebody saved.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata

import numpy as np

from . import spec
from ..core import atomic, paths

VERSION = 2
_ALL = {"Sharpening": 40, "Noise Reduction": 25, "Vignette Feather": 55, "Focus Depth": 80, "Focus Falloff": 70}
# "Warm" moves the balanced light in mireds (+ is warmer). "Exposure" is a step from the balanced picture; with a face in
# the take, fit.py replaces it by what brings the face to FACE. A slider that is not named has its default.
STYLES = {name: dict(_ALL, **values) for name, values in {
    "Natural": {"Contrast": 12, "Highlights": -18, "Whites": 5, "Blacks": -6, "Clarity": 4, "Vibrance": 4,
                "Vignette": -10, "Background Blur": 35},
    "Documentary": {"Exposure": -.35, "Warm": 2, "Contrast": 34, "Highlights": -20, "Shadows": -6, "Whites": 14,
                    "Blacks": -16, "Clarity": 18, "Saturation": -16, "Vignette": -32, "Background Blur": 58},
    "Dramatic": {"Exposure": -.5, "Warm": 3, "Contrast": 54, "Highlights": -18, "Shadows": -16, "Whites": 22,
                 "Blacks": -30, "Clarity": 16, "Saturation": -6, "Shadow Hue": 210, "Shadow Saturation": 18,
                 "Highlight Saturation": 9, "Vignette": -60, "Background Blur": 70},
    "Executive": {"Exposure": -.05, "Warm": -9, "Contrast": 26, "Highlights": -24, "Shadows": 4, "Whites": 5,
                  "Blacks": -13, "Clarity": 12, "Saturation": -6, "Shadow Hue": 215, "Shadow Saturation": 10,
                  "Vignette": -20, "Background Blur": 52},
    "Beauty": {"Exposure": .15, "Warm": 6, "Contrast": 4, "Highlights": -26, "Shadows": 16, "Whites": 12,
               "Clarity": -10, "Vibrance": 6, "Highlight Saturation": 8, "Sharpening": 20, "Vignette": -18,
               "Background Blur": 63},
    "Glamour": {"Exposure": .1, "Warm": 8, "Contrast": 28, "Highlights": -28, "Shadows": -2, "Whites": 7,
                "Blacks": -18, "Clarity": -8, "Vibrance": 18, "Highlight Saturation": 12, "Sharpening": 20,
                "Vignette": -42, "Background Blur": 84},
    "Podcast": {"Exposure": -.15, "Warm": 18, "Contrast": 32, "Highlights": -22, "Shadows": -10, "Whites": 9,
                "Blacks": -20, "Clarity": 8, "Vibrance": 6, "Shadow Hue": 25, "Shadow Saturation": 8,
                "Highlight Saturation": 8, "Vignette": -44, "Background Blur": 65},
    "Broadcast": {"Exposure": .2, "Contrast": 34, "Highlights": -20, "Whites": 6, "Blacks": -14, "Clarity": 18,
                  "Vibrance": 26, "Saturation": 4, "Vignette": -12, "Background Blur": 38},
    "Educational": {"Exposure": .15, "Contrast": 10, "Highlights": -14, "Shadows": 18, "Whites": 10, "Blacks": -4,
                    "Clarity": 7, "Vibrance": 6, "Vignette": -6, "Background Blur": 24},
    "Monochrome": {"Exposure": -.4, "Contrast": 40, "Highlights": -30, "Whites": 20, "Blacks": -22, "Clarity": 21,
                   "Saturation": -100, "Vignette": -38, "Background Blur": 55},
    "Custom": {"Contrast": 20, "Highlights": -18, "Whites": 4, "Blacks": -8, "Clarity": 4, "Vibrance": 4,
               "Vignette": -10, "Background Blur": 50},
    "Cinematic": {"Exposure": -.15, "Warm": 11, "Contrast": 60, "Highlights": -26, "Shadows": -18, "Whites": 8,
                  "Blacks": -40, "Clarity": 20, "Vibrance": 16, "Saturation": -4, "Shadow Hue": 205,
                  "Shadow Saturation": 34, "Highlight Hue": 38, "Highlight Saturation": 25, "Balance": 10,
                  "Vignette": -55, "Background Blur": 70},
    "Even": {"Exposure": -.05, "Contrast": -4, "Highlights": -18, "Shadows": 14, "Whites": 13, "Clarity": 5,
             "Vibrance": 2, "Background Blur": 70},
}.items()}
# How bright the middle of a face ends up that the balance leaves at FACE["Natural"]; darker and lighter faces are moved
# by the same step of light (see fit.py)
FACE = {"Natural": .45, "Documentary": .42, "Dramatic": .37, "Executive": .45, "Beauty": .49, "Glamour": .46, "Podcast": .42,
        "Broadcast": .47, "Educational": .48, "Monochrome": .55, "Custom": .45, "Cinematic": .41, "Even": .46}
CUSTOM = {"Exposure": (-200, 200, 0), "Contrast": (-100, 100, 15), "Background Blur": (0, 100, 50)}
LOOKS = {                                   # those of the first version, put through `convert`
    "cinematic_D": {"Temperature": 4700, "Tint": 3, "Exposure": .05, "Contrast": 28, "Highlights": -17, "Shadows": 10,
        "Whites": -16, "Blacks": 7, "Clarity": 15, "Vibrance": 7, "Saturation": -17, "Sharpening": 35,
        "Noise Reduction": 25, "Vignette": -30, "Vignette Feather": 70, "Background Blur": 70, "Focus Falloff": 70},
    "evening": {"Temperature": 5400, "Tint": -3, "Exposure": .23, "Contrast": 30, "Highlights": -31, "Shadows": -2,
        "Whites": -4, "Blacks": -21, "Clarity": 8, "Vibrance": 6, "Saturation": -22, "Shadow Saturation": 35,
        "Highlight Saturation": 20, "Balance": -11, "Sharpening": 40, "Noise Reduction": 25, "Vignette": -35,
        "Vignette Feather": 60, "Background Blur": 75, "Focus Falloff": 70},
    "office": {"Temperature": 5200, "Tint": 10, "Exposure": -.09, "Contrast": 36, "Highlights": -16, "Shadows": 3,
        "Whites": 7, "Blacks": -18, "Clarity": 5, "Vibrance": 3, "Saturation": -18, "Shadow Hue": 210,
        "Shadow Saturation": 15, "Highlight Saturation": 15, "Balance": 10, "Sharpening": 40, "Noise Reduction": 25,
        "Vignette": -40, "Background Blur": 50, "Focus Falloff": 70},
    "office_daylight": {"Temperature": 4600, "Tint": 6, "Exposure": -.27, "Contrast": 50, "Highlights": -4,
        "Shadows": -5, "Whites": -2, "Blacks": -34, "Clarity": 10, "Vibrance": 27, "Saturation": -6,
        "Shadow Hue": 200, "Shadow Saturation": 25, "Sharpening": 40, "Noise Reduction": 25, "Vignette": -50,
        "Focus Falloff": 70},
    "office_daylight_studio": {"Temperature": 6810, "Exposure": -.78, "Contrast": 70, "Highlights": 38,
        "Shadows": -15, "Whites": 7, "Blacks": -32, "Clarity": 20, "Vibrance": 18, "Saturation": -3,
        "Shadow Hue": 210, "Shadow Saturation": 30, "Highlight Saturation": 25, "Sharpening": 40,
        "Noise Reduction": 12, "Vignette": -12, "Vignette Feather": 55, "Background Blur": 26, "Focus Falloff": 70},
}


def recipe(base, name, custom=None):
    """The style on top of a balanced picture: `base` gives Temperature, Tint and Exposure. custom: the Custom style's own
    controls, in the units of CUSTOM (Exposure in hundredths of a stop); any other slider's name is set as it is."""
    name = style_name(name)
    base = spec.clean(base)
    look = dict(STYLES[name])
    step = look.pop("Exposure", 0)
    if name == "Custom":
        given = dict(custom or {})
        own = {}
        for key, (least, most, usual) in CUSTOM.items():
            try: own[key] = max(least, min(most, float(given.pop(key, usual))))
            except (TypeError, ValueError): own[key] = usual
        step += own.pop("Exposure") / 100
        own["Contrast"] += look["Contrast"] - CUSTOM["Contrast"][2]        # the middle of the slider is this style's own
        look.update(own)
        look.update({k: v for k, v in given.items() if k in spec.CONTROLS and k not in ("Temperature", "Tint")})
    warm = look.pop("Warm", 0)
    look["Temperature"] = 1e6 / max(80, 1e6 / base["Temperature"] - warm)
    look["Tint"] = base["Tint"]
    look["Exposure"] = base["Exposure"] + step
    return spec.clean(look)


def style_name(name):
    """The style's name as STYLES has it, from "style:<name>" or the name in any case."""
    word = str(name).removeprefix("style:").strip().capitalize()
    if word not in STYLES: raise ValueError(f"There is no picture style called {word}.")
    return word


# ---- looks saved under the old curve
# Blender 5.2.3's AgX as measured on 3 x 35937 colours: two mixes of red, green and blue with an S-shaped curve on the
# logarithm of the light in between. Within 2 levels of 255 on average. Only `convert` needs it.
_AGX_IN = np.array([[.5467, .3469, .1064], [.1283, .7318, .1399], [.1048, .2099, .6853]])
_AGX_OUT = np.array([[1.9618, -.8011, -.1607], [-.2635, 1.3765, -.1130], [-.2312, -.3379, 1.5691]])


def _old_curve(light):
    """Linear colours to what the old program showed."""
    d = np.log2(np.maximum(light @ _AGX_IN.T, 2 ** -12.47) / .18) / 16.5 * 2.2476
    low, high = np.maximum(-d, 0) / .4835, np.maximum(d, 0) / .5165
    y = np.where(d < 0, .4835 * (1 - low / (1 + low ** 1.8069) ** (1 / 1.8069)),
                 .4835 + .5165 * high / (1 + high ** 2.4341) ** (1 / 2.4341))
    return spec.to_display(np.clip(np.maximum(y, 0) ** 2.4 @ _AGX_OUT.T, 0, 1))


def _colours():
    """What a look is judged on: greys, five skins in several lights, and a round of other colours."""
    grey = np.repeat(np.linspace(0, 1, 41)[:, None], 3, 1)
    skin = np.array([[.86, .66, .56], [.76, .57, .46], [.6, .42, .32], [.45, .29, .2], [.3, .18, .13]])
    lit = [np.clip(spec.to_display(spec.to_linear(skin) * 2.0 ** e), 0, 1) for e in (-1.5, -1, -.5, 0, .5)]
    other = [v * (1 - s + s * spec._hue(h)) for h in range(0, 360, 45) for v in (.25, .5, .8) for s in (.25, .6)]
    return np.concatenate([grey, grey, np.ones((8, 3)), *lit, *lit, other])


_MOVES = {"Exposure": .5, "Contrast": 30, "Highlights": 30, "Shadows": 30, "Whites": 30, "Blacks": 30, "Vibrance": 30,
          "Saturation": 30}


def convert(old):
    """A look saved under the old curve, as a look that shows the same picture now, but with clean whites. The sliders
    that set brightness, contrast and strength of colour are moved, the least that is needed; the rest is kept."""
    old = spec.clean(old)
    x = _colours()
    # the balance is done before the curve and stays; without it the greys judge the curve alone
    flat = dict(old, Temperature=6500, Tint=0)
    seen = _old_curve(spec.colour(spec.tone(x, flat), flat))
    level = seen @ spec.LUMA
    white = float((_old_curve(spec.colour(spec.tone(np.ones((1, 3)), flat), flat)) @ spec.LUMA)[0])
    aim = min(1.0, white / .769 + .06)                      # .769: the old curve's own white
    lift = max(0, aim - white) * (np.maximum(level - .5, 0) / max(.1, white - .5)) ** 2
    wanted = np.clip(seen * ((level + lift) / np.maximum(level, 1e-4))[:, None], 0, 1)
    names = [n for n in _MOVES if not (old["Saturation"] <= -99 and n in ("Vibrance", "Saturation"))]
    unit = np.array([_MOVES[n] for n in names], float)
    least, most = (np.array([spec.CONTROLS[n][i] for n in names], float) for i in (1, 2))
    start = np.array([old[n] for n in names])

    def off(p):
        got = spec.grade(x, dict(flat, **dict(zip(names, p))))
        return np.r_[(got - wanted).ravel() / np.sqrt(len(x)), .01 * (p - start) / unit]
    p, damp = start, 1e-3
    r = off(p)
    for _ in range(25):                                     # Levenberg and Marquardt's least squares
        slope = np.stack([(off(p + step) - r) / .03 for step in np.diag(unit * .03)], 1)
        q = np.clip(p + np.linalg.solve(slope.T @ slope + damp * np.eye(len(p)), -slope.T @ r) * unit, least, most)
        rq = off(q)
        better = r @ r - rq @ rq
        if better > 0:
            p, r, damp = q, rq, damp / 3
            if better < 1e-7: break
        else: damp *= 5
    new = dict(old, **{n: float(v) for n, v in zip(names, p)})
    return {n: round(v, 2 if n in ("Exposure", "Sharpen Radius") else 0) for n, v in new.items()}


# ---- the person's own looks
def folder():
    return Path(paths.data_dir()) / "looks"


def _plain(name):
    """A name as it is kept: one line, no odd spaces."""
    name = "".join(c if c.isprintable() else " " for c in unicodedata.normalize("NFC", str(name)))
    return " ".join(name.split())[:60].strip()


tidy = _plain                               # the window compares names as they are kept


def _file(name):
    """Any name gives a file Windows accepts, and names that differ only in capitals are the same look."""
    key = _plain(name).casefold()
    return folder() / f"look {re.sub(r'[^a-z0-9 _-]', '_', key)[:40].strip()}-{hashlib.sha256(key.encode()).hexdigest()[:8]}.json"


_converted = {}                             # {file: (its size and time, what `_read` gave)}: `convert` is slow, and a list reads every file


def _read(file):
    """(name, settings). Raises ValueError or OSError for a file that is no look."""
    file = Path(file)
    is_now = file.stat(); is_now = is_now.st_size, is_now.st_mtime_ns
    was, kept = _converted.get(file, (None, None))
    if was == is_now: return kept[0], dict(kept[1])
    data = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict): raise ValueError("not a look")
    if data.get("look_version") == VERSION:
        name, settings = data.get("name"), data.get("settings")
        if not isinstance(name, str) or not _plain(name) or not isinstance(settings, dict): raise ValueError("not a look")
        return _plain(name), spec.clean(settings)
    if not set(data) & set(spec.CONTROLS): raise ValueError("not a look")
    kept = _plain(file.stem), convert(data)                 # copied from the old program's looks folder
    _converted[file] = is_now, kept
    return kept[0], dict(kept[1])


def _own(say=None):
    """{name: file} of the person's own looks."""
    try: files = sorted(folder().glob("*.json"))
    except OSError: files = []
    out = {}
    for file in files:
        try: out.setdefault(_read(file)[0], file)
        except (ValueError, OSError, RecursionError):
            if say: say(f"A saved look could not be read and was left out: {file.name}")
    return out


def own(say=None):
    """The person's own looks, by name."""
    return sorted(_own(say), key=str.casefold)


def names(say=None):
    """Every named look: first the ones that come with the Studio. say: gets a line for each damaged file."""
    return [*LOOKS, *(n for n in own(say) if _shipped(n) is None)]


def _shipped(name):
    key = _plain(name).casefold()
    return next((n for n in LOOKS if n.casefold() == key), None)


def _find(name):
    file = _file(name)
    if file.is_file(): return file
    key = _plain(name).casefold()
    return next((f for n, f in _own().items() if n.casefold() == key), None)


def load(name):
    """The sliders of a named look. "saved:<name>" is how the window writes one of the person's own."""
    shipped, name = _shipped(name), str(name).removeprefix("saved:")
    if shipped: return spec.clean(LOOKS[shipped])
    file = _find(name)
    if not file: raise LookupError(f"There is no saved look called {_plain(name)}.")
    try: return _read(file)[1]
    except (ValueError, OSError, RecursionError):
        raise LookupError(f"The saved look {_plain(name)} could not be read. Choose another one, or save it again.") from None


def light(look):
    """What a look does to the light on the face besides its sliders: "glamour" (a glow), "dramatic" (light from the
    front) or "". One of the person's own keeps it from the style it was made of."""
    look = str(look)
    if look.startswith("saved:"):
        file = _find(look.removeprefix("saved:"))
        try: word = json.loads(file.read_text(encoding="utf-8-sig")).get("light") if file else ""
        except (ValueError, OSError, AttributeError, RecursionError): word = ""
    else: word = look.removeprefix("style:").casefold() if look.startswith("style:") else ""
    return word if word in ("glamour", "dramatic") else ""


def save(name, settings, light=""):
    """Keep a look under a name; one with the same name is replaced. Returns the name as it is kept. light: see `light`."""
    name = _plain(name)
    if not name: raise ValueError("Give the look a name.")
    if name.casefold() == "none" or name.casefold().startswith(("style:", "saved:")) or name.capitalize() in STYLES or _shipped(name):
        raise ValueError("That name is taken. Choose another one.")
    old = _find(name)
    paths.ensure(folder())
    file = _file(name)
    atomic.write_json(str(file), dict(look_version=VERSION, name=name, settings=spec.clean(settings), light=light), keep_bak=False)
    if old and old != file: old.unlink(missing_ok=True)
    return name


def delete(name):
    """Remove one of the person's own looks, by its name or as "saved:<name>". False when there is none with this name."""
    if _shipped(name): raise ValueError("This look comes with the Studio and cannot be removed.")
    file = _find(str(name).removeprefix("saved:"))
    if not file: return False
    file.unlink(missing_ok=True)
    return True


def resolve(look, take, *, custom=None, faces=None, model=None, paper=None, stop=None):
    """What make_video's `look` stands for: (settings, lines to log). Settings are None for no picture style.

    look: "none", "style:<name>", the name of a shipped or saved look, or the sliders themselves. A style is fitted to
    the take; the rest is used as it is. custom, faces, model, paper, stop: see fit.fit. Raises LookupError or ValueError,
    with a sentence for the person, when there is no such look."""
    if look is None or isinstance(look, str) and look.strip().casefold() in ("", "none"): return None, []
    if isinstance(look, dict): return spec.clean(look), []
    if look.startswith("style:"):
        from . import fit
        return fit.fit(take, look, faces, model, stop=stop, custom=custom, paper=paper)
    return load(look), [f"Using the look {_plain(look.removeprefix('saved:'))} as it is."]
