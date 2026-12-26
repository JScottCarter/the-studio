"""The one description of a picture look: its sliders, and what they do to a colour.
SPDX-License-Identifier: GPL-3.0-or-later

The live view and the finished video both use this file, so they agree. The colour rules are the ones grade_take.py
builds out of Blender nodes (with Blender's "Standard" view), written out in numpy. How those nodes count (white point,
color correction, saturation) follows Blender: Copyright Blender Authors, GPL-2.0-or-later. Everything that depends on one
pixel alone becomes a table of colours (`table`); what needs the pixels around it is in frame.py.

Parts adapted from Blender (source/blender/blenlib/intern/math_color.cc, v5.2.3):
SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved. GPL-2.0-or-later.
Changed: rewritten in Python with numpy, Dec 2026.
"""
import numpy as np

# name: (default, least, most), in the order of grade_take.py's CONTROLS
CONTROLS = {
    "Temperature": (6500, 2000, 12000), "Tint": (0, -100, 100),
    "Exposure": (0.0, -3, 3), "Contrast": (0, -100, 100),
    "Highlights": (0, -100, 100), "Shadows": (0, -100, 100), "Whites": (0, -100, 100), "Blacks": (0, -100, 100),
    "Clarity": (0, -100, 100), "Vibrance": (0, -100, 100), "Saturation": (0, -100, 100),
    "Shadow Hue": (195, 0, 360), "Shadow Saturation": (0, 0, 100),
    "Highlight Hue": (35, 0, 360), "Highlight Saturation": (0, 0, 100), "Balance": (0, -100, 100),
    "Sharpening": (0, 0, 150), "Sharpen Radius": (1.0, 0.5, 3.0), "Noise Reduction": (0, 0, 100),
    "Vignette": (0, -100, 100), "Vignette Feather": (50, 0, 100),
    "Background Blur": (0, 0, 100), "Focus Depth": (80, 0, 100), "Focus Falloff": (40, 1, 100),
}
LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
SIZE = 33                                   # steps of the colour table along each of red, green and blue

# Robertson's isotemperature lines (mired, u, v, slope): Wyszecki and Stiles, Color Science, 1982, pages 227 and 228
_LINES = np.array([
    (0, .18006, .26352, -.24341), (10, .18066, .26589, -.25479), (20, .18133, .26846, -.26876),
    (30, .18208, .27119, -.28539), (40, .18293, .27407, -.30470), (50, .18388, .27709, -.32675),
    (60, .18494, .28021, -.35156), (70, .18611, .28342, -.37915), (80, .18740, .28668, -.40955),
    (90, .18880, .28997, -.44278), (100, .19032, .29326, -.47888), (125, .19462, .30141, -.58204),
    (150, .19962, .30921, -.70471), (175, .20525, .31647, -.84901), (200, .21142, .32312, -1.0182),
    (225, .21807, .32909, -1.2168), (250, .22511, .33439, -1.4512), (275, .23247, .33904, -1.7298),
    (300, .24010, .34308, -2.0637), (325, .24792, .34655, -2.4681), (350, .25591, .34951, -2.9641),
    (375, .26400, .35200, -3.5814), (400, .27218, .35407, -4.3633), (425, .28039, .35577, -5.3762),
    (450, .28863, .35714, -6.7262), (475, .29685, .35823, -8.5955), (500, .30505, .35907, -11.324),
    (525, .31320, .35968, -15.628), (550, .32129, .36011, -23.325), (575, .32931, .36038, -40.770),
    (600, .33724, .36051, -116.45)])
_XYZ = np.array([[.4123908, .3575843, .1804808], [.2126390, .7151687, .0721923], [.0193308, .1191948, .9505322]])
_BRADFORD = np.array([[.8951, .2664, -.1614], [-.7502, 1.7135, .0367], [.0389, -.0685, 1.0296]])


def clean(look, tweak=None):
    """Every slider, inside its range. Unknown names are ignored, missing ones get their default."""
    both = dict(look or {}, **(tweak or {}))
    out = {}
    for name, (default, least, most) in CONTROLS.items():
        try: value = float(both.get(name, default))
        except (TypeError, ValueError): value = float(default)
        out[name] = min(most, max(least, value)) if value == value else float(default)
    return out


def _white(temperature, tint):
    """The colour of the light, as XYZ with Y = 1."""
    mired = 1e6 / temperature
    i = min(len(_LINES) - 1, max(1, int(np.searchsorted(_LINES[:, 0], mired))))
    a, b = _LINES[i - 1], _LINES[i]
    f = (b[0] - mired) / (b[0] - a[0])
    uv = a[1:3] * f + b[1:3] * (1 - f)
    da, db = (np.array([1.0, t]) / np.hypot(1, t) for t in (a[3], b[3]))
    d = da * f + db * (1 - f)
    uv = uv + d / np.hypot(*d) * -tint / 3000.0
    x = 1.5 * uv[0] / (uv[0] - 4 * uv[1] + 2)
    y = uv[1] / (uv[0] - 4 * uv[1] + 2)
    return np.array([x / y, 1.0, (1 - x - y) / y])


def balance_matrix(temperature, tint):
    """Linear RGB lit by that light, to linear RGB lit by 6500 K."""
    old, new = _BRADFORD @ _white(temperature, -tint), _BRADFORD @ _white(6500, 0)
    adapt = np.linalg.inv(_BRADFORD) @ np.diag(new / old) @ _BRADFORD
    return np.linalg.inv(_XYZ) @ adapt @ _XYZ


def to_linear(v):
    v = np.asarray(v)
    return np.where(v <= .04045, v / 12.92, ((np.maximum(v, 0) + .055) / 1.055) ** 2.4)


def to_display(v):
    v = np.asarray(v)
    return np.where(v <= .0031308, v * 12.92, 1.055 * np.maximum(v, 1e-9) ** (1 / 2.4) - .055)


def _saturate(rgb, factor, amount=1.0):
    """Blender's hue/saturation node: saturation of HSV times `factor`, mixed in by `amount`."""
    top = rgb.max(-1, keepdims=True)
    span = top - rgb.min(-1, keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        sat = np.where(top > 0, span / top, 0)
        scale = np.where(sat > 0, max(factor, 0), 1)
    return rgb + (np.maximum(top - (top - rgb) * scale, 0) - rgb) * amount


def _hue(degrees):
    h = degrees / 60.0
    return np.clip([abs(h - 3) - 1, 2 - abs(h - 2), 2 - abs(h - 4)], 0, 1)


def tone(rgb, s, gain=None, blues=None, contrast=None):
    """Display colours (0 to 1, any shape ending in 3) to LINEAR colours: everything up to Clarity."""
    x = to_linear(np.asarray(rgb, np.float64))
    if gain: x = x * np.asarray(gain)
    if contrast:                            # (c, r, g, b): around r, g, b, the skin, which stays where it is
        c, pivot = contrast[0], np.asarray(contrast[1:])
        x = np.maximum(x, 0) ** c * pivot ** (1 - c)
    if blues:
        other = np.maximum(x[..., 0], x[..., 1])
        amount = np.clip((x[..., 2] - other) / (x[..., 2] + .02) * 3, 0, 1)[..., None] * (1 - blues)
        x = x + ((x @ LUMA)[..., None] - x) * amount
    x = x @ balance_matrix(s["Temperature"], s["Tint"]).T * 2.0 ** s["Exposure"]
    x = to_display(x)
    level = x.mean(-1, keepdims=True)
    high = np.clip((level - .6) / .2, 0, 1)
    low = 1 - np.clip((level - .1) / .2, 0, 1)
    x = .5 + (x - .5) * (1 + s["Contrast"] * .004)
    x = x * (1 + low * s["Shadows"] * .006 + high * s["Highlights"] * .0035)
    white, black = 1 - s["Whites"] * .0025, -s["Blacks"] * .0008
    x = (x - black) / max(1e-5, white - black)
    bright = np.clip(x @ LUMA + s["Balance"] * .005, 0, 1)[..., None]
    for name, weight in (("Shadow", None), ("Highlight", bright)):
        amount = s[name + " Saturation"] * .003
        if not amount: continue
        if weight is None: weight = 1 - bright
        colour = _hue(s[name + " Hue"])
        x = x + (colour - colour @ LUMA) * weight ** 2 * amount
    return to_linear(x)


def colour(x, s):
    """Saturation and Vibrance, on linear colours."""
    x = _saturate(x, 1 + s["Saturation"] * .01)
    top = x.max(-1, keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        sat = np.where(top > 0, (top - x.min(-1, keepdims=True)) / top, 0)
    return _saturate(x, 1 + s["Vibrance"] * .008, np.clip(1 - sat * 1.6, 0, 1))


def grade(rgb, s, gain=None, blues=None, contrast=None):
    """Display colours to display colours, clarity aside."""
    return np.clip(to_display(colour(tone(rgb, s, gain, blues, contrast), s)), 0, 1).astype(np.float32)


def table(s, gain=None, blues=None, size=SIZE, contrast=None):
    """The look as a table: [blue, green, red] steps to (red, green, blue), 0 to 1."""
    g = np.linspace(0, 1, size)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")
    return grade(np.stack([r, gg, b], -1), s, gain, blues, contrast)
