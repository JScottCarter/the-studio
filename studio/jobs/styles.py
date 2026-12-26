"""Creative recipes layered on a take's neutral white balance and exposure.
SPDX-License-Identifier: GPL-3.0-or-later
"""
FIELDS = ("Exposure", "Temperature", "Contrast", "Highlights", "Shadows", "Whites",
          "Blacks", "Clarity", "Vibrance", "Vignette", "Background Blur")
RECIPES = {
    "Natural":      (-.15,   0,  8, -22,  8,  0,  -5,  4,  7, -10, 35),
    "Documentary":  (-.20, 130, 25, -32,  2,  1, -13, 12, 12, -32, 58),
    "Dramatic":     (-.56, 180, 36, -38,  4,  1, -15, 12, 10, -60, 70),
    "Executive":    (-.12, -80, 21, -28, 12,  3, -10, 10,  8, -20, 52),
    "Beauty":       (-.10, 180,  7, -39, 18,  1,  -5, -5,  9, -18, 63),
    "Glamour":      (-.11, 300, 24, -36, 10,  4, -14, -6, 20, -42, 84),
    "Podcast":      (-.23, 420, 28, -30,  1,  2, -16,  7, 15, -44, 65),
    "Broadcast":    (-.09,   0, 30, -28,  9,  4, -11, 17, 24, -12, 38),
    "Educational":  (-.08,  40, 10, -25, 21,  2,  -4,  6, 10,  -6, 24),
    "Monochrome":   (-.16,   0, 38, -36,  4,  4, -19, 21,  0, -38, 55),
}
CUSTOM = {"Exposure": (-200, 200, 0), "Contrast": (-100, 100, 15),
          "Background Blur": (0, 100, 50)}
STYLES = (*RECIPES, "Custom", "Cinematic", "Even")


def creative(look):
    return look.startswith("style:") and look[6:].capitalize() in (*RECIPES, "Custom")


def recipe(base, name, custom=None, look_version=1):
    """The one place where the two look versions part: version 2 has its own recipes, made for a picture without
    Blender's film curve (studio/look/looks.py)."""
    if look_version == 2:
        try: from ..look.looks import recipe as newer
        except ImportError: pass
        else: return newer(base, name, custom)
    result = dict(base)
    values = dict(zip(FIELDS, RECIPES.get(name, RECIPES["Natural"])))
    if name == "Custom":
        for k, (lo, hi, default) in CUSTOM.items():
            value = max(lo, min(hi, int((custom or {}).get(k, default))))
            values[k] = value / 100 if k == "Exposure" else value
    values["Exposure"] = round(max(-2, min(2, base["Exposure"] + values["Exposure"])), 2)
    values["Temperature"] = max(2000, min(10000, base["Temperature"] + values["Temperature"]))
    result.update(values)
    if name == "Dramatic":
        result.update({"Shadow Hue": 210, "Shadow Saturation": 12, "Highlight Saturation": 9})
    if name in ("Beauty", "Glamour"):
        result["Sharpening"] = 20
    if name == "Monochrome":
        result["Saturation"] = -100
    return result

