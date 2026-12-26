"""Read an edit's own account of itself (docs/EDIT_DESCRIPTION.md), old or new, and turn its times back and forth.

Standard library only, so any part of the Studio can use it. Nothing here writes into an edit.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from dataclasses import dataclass, field
from fractions import Fraction
import json
import math
from pathlib import Path

SOUND_RATE = 48000
SHAPES = ("16x9", "9x16")
CODES = ("dead_air", "short_shot", "jump", "lip_sync", "camera_light", "black", "pickup_level", "pickup_color", "caption_time",
         "caption_fit", "caption_words", "head_edge", "loudness", "clipping", "missing_frames", "other")
_NTSC = [Fraction(n, 1001) for n in (24000, 30000, 48000, 60000, 120000)]


class Unreadable(ValueError):
    """The description is damaged, or says something that cannot be true."""


def _need(ok, why):
    if not ok:
        raise Unreadable(why)


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def exact(fps):
    """29.97002997 -> 30000/1001. The same rule as true_timing.exact_rate in the engine."""
    rate = Fraction(float(fps))
    near = min(_NTSC + [Fraction(n) for n in (24, 25, 30, 48, 50, 60, 100, 120)], key=lambda r: abs(r - rate))
    return near if abs(near - rate) <= near / 100000 else rate.limit_denominator(1001)


@dataclass
class Piece:
    """A stretch of sound, in the order of the video. `start`, `end`: seconds in its own file. `at`: edit second."""
    kind: str
    start: float
    end: float
    at: float
    pickup: int | None = None
    gap: tuple | None = None


@dataclass
class Timeline:
    version: int
    shape: str | None
    rate: Fraction
    frame: tuple
    total_frames: int
    parts: list
    pieces: list
    cues: list | None
    data: dict = field(repr=False)

    @property
    def seconds(self):
        return float(self.total_frames / self.rate)

    @property
    def samples(self):
        return round(self.total_frames * SOUND_RATE / self.rate)

    @property
    def voice(self):
        """The voice that is in the video."""
        return (self.data.get("sound") or {}).get("voice_final") or self.data.get("voice")

    def frame_at(self, seconds):
        """The edit frame on screen at this edit second."""
        return min(max(math.floor(Fraction(seconds).limit_denominator(1000000) * self.rate), 0), self.total_frames - 1)

    def part_at(self, frame):
        return next((p for p in self.parts if p["rec"] <= frame < p["rec"] + p["n"]), None)

    def to_edit(self, take_seconds):
        """Take second -> edit second. None when that moment is not in the video. A pickup's words have times of their own."""
        for p in self.pieces:
            if p.kind == "take" and p.start - 1e-6 <= take_seconds <= p.end + 1e-6:
                return p.at + min(max(take_seconds, p.start), p.end) - p.start
        return None

    def to_take(self, edit_seconds):
        """Edit second -> take second. None inside a pickup and outside the video."""
        for p in self.pieces:
            if p.at <= edit_seconds < p.at + p.end - p.start:
                return p.start + edit_seconds - p.at if p.kind == "take" else None
        return None

    def cuts(self):
        """What was taken out between the pieces of the take: [(from, to)] in take seconds."""
        take = [p for p in self.pieces if p.kind == "take"]
        return [(a.end, b.start) for a, b in zip(take, take[1:]) if b.start > a.end]


def parse(data):
    _need(isinstance(data, dict), "The edit's account is not in a form the Studio knows.")
    version = data.get("version", 1)
    _need(version in (1, 2), "This edit was described by a newer Studio.")
    parts, segs, size = data.get("parts"), data.get("segs"), data.get("frame")
    _need(isinstance(parts, list) and parts and isinstance(segs, list) and segs, "The edit's account has no pieces.")
    _need(isinstance(size, list) and len(size) == 2 and all(type(v) is int and v > 0 for v in size), "The edit's picture size is missing.")
    if version == 2:
        pair = data.get("rate")
        _need(isinstance(pair, list) and len(pair) == 2 and all(type(v) is int and v > 0 for v in pair), "The edit's frame rate is missing.")
        rate = Fraction(*pair)
    else:
        _need(_number(data.get("fps")) and data["fps"] > 0, "The edit's frame rate is missing.")
        rate = exact(data["fps"])
    at = 0
    for p in parts:
        _need(isinstance(p, dict) and p.get("kind") in ("take", "cam2", "pick") and all(type(p.get(k)) is int for k in ("in", "n", "rec")),
              "A piece of the edit is damaged.")
        _need(p["in"] >= 0 and p["n"] > 0 and p["rec"] == at, "The pieces of the edit do not follow one another.")
        at += p["n"]
    pieces, sec = [], 0.0
    for s in segs:
        _need(isinstance(s, list) and len(s) >= 5 and s[0] in ("take", "pick") and _number(s[1]) and _number(s[2]) and s[2] > s[1],
              "A stretch of the edit's sound is damaged.")
        pieces.append(Piece(s[0], s[1], s[2], s[5] if len(s) > 5 and _number(s[5]) else sec, s[3], tuple(s[4]) if s[4] else None))
        sec = pieces[-1].at + s[2] - s[1]
    cues = None
    if version == 2:
        _need(data.get("shape") in SHAPES, "The edit's shape is missing.")
        _need(data.get("total_frames") == at, "The edit's length does not match its pieces.")
        cues = _cues(data, at / rate)
        _sound(data, round(at * SOUND_RATE / rate))
    return Timeline(version, data.get("shape"), rate, tuple(size), at, parts, pieces, cues, data)


def _cues(data, seconds):
    caps = data.get("captions")
    if caps is None:
        return None
    _need(isinstance(caps, dict) and isinstance(caps.get("cues"), list), "The edit's captions are damaged.")
    last = 0.0
    for c in caps["cues"]:
        _need(isinstance(c, dict) and _number(c.get("t0")) and _number(c.get("t1")) and isinstance(c.get("lines"), list), "A caption is damaged.")
        _need(last - 0.001 <= c["t0"] < c["t1"] <= float(seconds) + 0.05, "The captions are out of order or run past the end.")
        last = c["t0"]
    return caps["cues"]


def _sound(data, samples):
    sound = data.get("sound")
    if sound is None:
        return
    _need(isinstance(sound, dict) and isinstance(sound.get("pieces"), list), "The edit's sound is damaged.")
    at = 0
    for p in sound["pieces"]:
        _need(isinstance(p, dict) and type(p.get("at")) is int and type(p.get("n")) is int and p["n"] > 0 and p["at"] == at,
              "The pieces of the edit's sound do not follow one another.")
        at += p["n"]
    # Each piece is cut on whole frames, so the sum can be a sample or two off for each piece.
    _need(abs(at - samples) <= 2 * len(sound["pieces"]), "The edit's sound is not as long as its picture.")


def load(path):
    """The account in this file, checked. Raises Unreadable, or OSError when it is not there."""
    try:
        return parse(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Unreadable("The edit's account cannot be read.") from None


def of_video(video):
    """The account beside a finished video: <edit>/<take>_16x9.mp4 -> <edit>/_build/<take>_16x9_segs.json."""
    video = Path(video)
    return load(video.parent / "_build" / (video.stem + "_segs.json"))
