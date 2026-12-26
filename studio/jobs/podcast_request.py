"""Is this a podcast somebody could have asked for? docs/PODCAST.md is the form. SPDX-License-Identifier: GPL-3.0-or-later

The request goes to a program that reads and writes files, so every file in it has to lie inside the project, and every
number inside what the page can choose. What a file holds is the builder's to judge: a missing piece of music is a warning
there, not a refusal here.
"""
import math

LONGEST = 24 * 3600                              # seconds
MOST_PARTS, MOST_CUTS, MOST_MUSIC, MOST_CHAPTERS = 200, 500, 50, 500
FIELDS = {"parts", "gap", "pauses", "clean", "strength", "echo", "blend", "lufs", "music", "bed", "title", "show", "author",
          "description", "cover", "chapters", "m4a", "target"}
TEXTS = {"title": 300, "show": 300, "author": 300, "description": 20000}
PAUSES = ("sentence", "comma", "hesitation")
PIECE = {"start": (0, LONGEST), "length": (0, LONGEST), "level": (-60, 12), "under_before": (0, 600), "under_after": (0, 600), "under_level": (-60, 12)}


def _need(good, what):
    if not good: raise ValueError(what)


def _number(value, low, high, what):
    _need(type(value) in (int, float) and math.isfinite(value) and low <= value <= high, "%s must be a number from %g to %g." % (what, low, high))


def _rows(value, most, what):
    _need(isinstance(value, list) and len(value) <= most and all(isinstance(x, dict) for x in value), "%s: a list of at most %d is expected." % (what, most))
    return value


def _known(value, fields, what):
    _need(isinstance(value, dict) and not set(value) - set(fields), "The podcast's %s hold something unknown." % what)


def validate(episode, inside):
    """inside(path) -> the whole path, or None when it is not in the project. ValueError says what is wrong."""
    def file(path, what): _need(isinstance(path, str) and not any(ord(c) < 32 or ord(c) == 127 for c in path) and inside(path), "Expected a path inside the project for %s" % what)

    _known(episode, FIELDS, "choices")
    parts = _rows(episode.get("parts"), MOST_PARTS, "Recordings")
    _need(parts, "Choose at least one recording.")
    for p in parts:
        _known(p, ("take", "start", "end", "text_starts", "script", "cuts"), "recordings")
        file(p.get("take"), "a recording")
        if p.get("script") is not None: file(p["script"], "a script")
        for key in ("start", "end", "text_starts"):
            if p.get(key) is not None: _number(p[key], 0, LONGEST, "A place in a recording")
        if p.get("start") is not None and p.get("end") is not None: _need(p["start"] < p["end"], "A recording ends before it starts.")
        cuts = p.get("cuts", [])
        _need(isinstance(cuts, list) and len(cuts) <= MOST_CUTS, "Cuts: a list of at most %d is expected." % MOST_CUTS)
        for c in cuts:
            _need(isinstance(c, list) and len(c) == 2, "A cut has a start and an end.")
            for t in c: _number(t, 0, LONGEST, "A cut")
            _need(c[0] < c[1], "A cut ends before it starts.")
    for key in ("clean", "echo", "blend", "m4a"): _need(type(episode.get(key, False)) is bool, "The podcast's switches are on or off.")
    _need(episode.get("strength", "auto") in ("auto", "light", "strong"), "The noise strength is auto, light or strong.")
    if "gap" in episode: _number(episode["gap"], 0, 60, "The silence between two parts")
    if "lufs" in episode: _number(episode["lufs"], -30, -9, "The loudness")
    if "pauses" in episode:
        _known(episode["pauses"], ("on",) + PAUSES, "pauses")
        _need(type(episode["pauses"].get("on", True)) is bool, "Shortening pauses is on or off.")
        for key in PAUSES:
            if key in episode["pauses"]: _number(episode["pauses"][key], 0, 60, "A pause")
    for m in _rows(episode.get("music", []), MOST_MUSIC, "Music"):
        _known(m, ("file", "place", *PIECE), "music")
        file(m.get("file"), "music")
        _need(type(m.get("place", 0)) is int and 0 <= m.get("place", 0) <= len(parts), "Music goes before, between or after the recordings.")
        for key, (low, high) in PIECE.items():
            if key in m: _number(m[key], low, high, "Music")
    bed = episode.get("bed")
    if bed is not None:
        _known(bed, ("file", "level", "dip", "parts"), "music")
        file(bed.get("file"), "music")
        if "level" in bed: _number(bed["level"], -60, 12, "Music")
        if "dip" in bed: _number(bed["dip"], 0, 40, "Music")
        under = bed.get("parts", [])
        _need(isinstance(under, list) and all(type(n) is int and 1 <= n <= len(parts) for n in under), "Music goes under recordings that are there.")
    for key, most in TEXTS.items(): _need(isinstance(episode.get(key, ""), str) and len(episode.get(key, "")) <= most, "The podcast's %s is too long. At most %d letters fit." % (key, most))
    if episode.get("cover") is not None: file(episode["cover"], "the cover picture")
    if episode.get("chapters") is not None:
        for c in _rows(episode["chapters"], MOST_CHAPTERS, "Chapters"):
            _known(c, ("title", "part", "at"), "chapters")
            _need(isinstance(c.get("title"), str) and len(c["title"]) <= 300, "A chapter needs a title.")
            _need(type(c.get("part")) is int and 1 <= c["part"] <= len(parts), "A chapter is in a recording that is there.")
            if c.get("at") is not None: _number(c["at"], 0, LONGEST, "A chapter's place")
            else: _need("at" in c, "A chapter needs a place.")
    target = episode.get("target")
    if target is not None:
        _need(isinstance(target, list) and len(target) == 2, "The length to aim for is two numbers.")
        for t in target: _number(t, 0, 1440, "The length to aim for")
        _need(target[0] <= target[1], "The length to aim for goes from a smaller to a larger number.")
