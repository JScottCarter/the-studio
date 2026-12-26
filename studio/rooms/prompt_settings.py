"""What the person chose for the script strip. SPDX-License-Identifier: GPL-3.0-or-later

Kept under `prompt` in the settings file (amendment 22). A value that is missing or damaged gives the default.
"""
DEFAULTS = {
    "width_cm": 18.0,           # room for 18 large letters, and still near the lens
    "phrase_chars": 18,
    "lines": 3,                 # the line being read and those after it
    "font_px": 0,               # 0: as large as the lines allow
    "background": 88,           # percent. The words always stay solid
    "mirror": False,
    "centre": True,
    "buttons": True,            # the buttons under the words
    "hide_from_capture": False,
    "global_keys": True,
    "floating": False,          # it floated when Record was last used
    "screen": "",               # and on this screen
    "places": {},               # "screen | camera" -> [middle, top] from the screen's corner
    "follow_camera": True,      # lines for camera 2 move the strip to its place there
    "second_screen": "",        # where the person put it for camera 2. "" is another screen, at the middle of its top edge
    "follow_mic": "",           # "" is the microphone that records
}
LIMITS = {"width_cm": (6, 60), "phrase_chars": (10, 80), "lines": (2, 8), "background": (0, 100)}
FONT = (20, 160)


def _good(name, value):
    if name == "font_px":
        return type(value) is int and (value == 0 or FONT[0] <= value <= FONT[1])
    if name in LIMITS:
        low, high = LIMITS[name]
        return type(value) in (int, float) and low <= value <= high and (name == "width_cm" or type(value) is int)
    if name == "places":
        return isinstance(value, dict) and all(
            isinstance(p, list) and len(p) == 2 and all(type(n) is int for n in p) for p in value.values())
    return type(value) is type(DEFAULTS[name])


class StripSettings:
    def __init__(self, settings=None):
        self._settings = settings
        saved = settings.get("prompt") if settings is not None else None
        if saved is not None and not isinstance(saved, dict):
            saved = None
            try:
                settings.set("prompt", {})      # or nothing could be saved in it
            except Exception:
                pass
        saved = saved or {}
        self._values = {name: saved[name] if name in saved and _good(name, saved[name]) else default
                        for name, default in DEFAULTS.items()}

    def __getitem__(self, name):
        value = self._values[name]
        return dict(value) if isinstance(value, dict) else value

    def __setitem__(self, name, value):
        if name in LIMITS:
            low, high = LIMITS[name]
            value = max(low, min(high, value))
        if not _good(name, value):
            raise ValueError(f"{name}: {value!r}")
        if value == self._values[name]:
            return
        self._values[name] = value
        if hasattr(self._settings, "set"):
            try:
                self._settings.set("prompt." + name, value)
            except Exception:           # a full disk, or a newer Studio's file: the choice holds until Record closes
                pass
