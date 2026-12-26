"""Display and compare actual render folders, including old projects. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path
import re

from . import states


def number(folder):
    match = re.fullmatch(r"edit_v([0-9]{1,9})", folder or "")
    return int(match[1]) if match else None


def label(folder):
    n = number(folder)
    return f"Version {n}" if n is not None else folder or "Unknown version"


def tag(folder):
    n = number(folder)
    return f"V{n:03d}" if n is not None else ""


def review_shape(edit):
    return "16x9" if "16x9" in edit["videos"] else "9x16"


def playable(project, shape):
    edits = [e for e in project.edits() if e.get("status") in states.KEEPABLE
             and not e.get("stand_in") and shape in (e.get("videos") or {})
             and Path(project.path(e["videos"][shape]["file"])).is_file()]
    return sorted(edits, key=lambda e: number(e["folder"]) or 0, reverse=True)


def previous(project, edit, shape):
    n = number(edit["folder"])
    if n is None:
        return None
    return next((e for e in playable(project, shape) if (number(e["folder"]) or n) < n), None)


def review_history(project, edit, ai_on=True):
    rounds = [(r.get("at") or "", e["folder"], r.get("round") or "")
              for e in project.edits() if not e.get("stand_in")
              for r in e.get("reviews") or [] if isinstance(r, dict)]
    if not rounds:
        return "No saved AI reviews." if ai_on else ""
    _, folder, path = max(rounds)
    last = label(folder)
    if path:
        last += " · " + Path(path).name.replace("_", " ")
    return "Last saved AI review: " + last + "." + (
        " No AI review saved for this version." if not edit.get("reviews") else "")


def _json(path):
    try:
        if path.stat().st_size <= 4_000_000:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(value, dict):
                return value
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _gaps(video):
    polish = _json(video.parent / "review_fixes.json").get("polish")
    if isinstance(polish, dict) and isinstance(polish.get("gaps"), (int, float)):
        return polish["gaps"]


def _timeline(video):
    data = _json(video.parent / "_build" / (video.stem + "_segs.json"))
    if data.get("segs"):
        return [data.get(key) for key in ("start", "segs", "soft", "fps", "frame")], _framing(data)


def _framing(timeline):
    fields = ("size", "scale", "cx", "cy", "W", "H")
    parts = timeline.get("parts")
    if isinstance(parts, list) and parts and all(
            isinstance(part, dict) and all(key in part for key in fields) for part in parts):
        return [tuple(part[key] for key in fields) for part in parts]


def captions(path):
    from studio.jobs.review_fixes import _cues
    try:
        if path.stat().st_size <= 4_000_000:
            return list(_cues(path))
    except (OSError, ValueError):
        pass
    return []


def _asked(old, new):
    """What the person changed in the cuts, the words and the sound. Versions from before these choices had the usual ones."""
    out = []
    was, now = (o.get("pauses") or "tidy" for o in (old, new))
    if was != now:
        out.append(f"Pauses {was} → {now}.")
    if bool(old.get("one_size")) != bool(new.get("one_size")):
        out.append("The picture keeps one size." if new.get("one_size") else "The picture comes closer at some cuts.")
    if bool(old.get("fix")) != bool(new.get("fix")):
        out.append("Automatic fixing " + ("off → on." if new.get("fix") else "on → off."))
    for key, name in (("cuts", "Your cuts"), ("pickups", "Lines read again"), ("caption_words", "Your caption wordings"),
                      ("caption_fixes", "Caption fixes from before")):
        was, now = (o.get(key) if isinstance(o.get(key), list) else [] for o in (old, new))
        if was != now:
            out.append(f"{name} {len(was)} → {len(now)}." if len(was) != len(now) else f"{name} changed.")
    if old.get("voice") != new.get("voice"):
        out.append("The voice from another program is used." if new.get("voice") else "The voice from another program is not used.")
    return out


def summary(project, edit, shape):
    """Compare recorded settings and actual caption/timeline files, never infer pixel equality."""
    before = previous(project, edit, shape)
    opts = edit.get("options") or {}
    if not isinstance(opts, dict):
        opts = {}
    selection = opts.get("review_selection")
    if not isinstance(selection, dict):
        selection = {}
    source = str(selection.get("round") or "").split("/")[0]
    intro = f"Based on the review of {label(source)}. " if source else ""
    if not before:
        return intro + "No earlier completed version of this shape to compare."
    old = before.get("options") or {}
    if not isinstance(old, dict):
        old = {}
    changes = []
    if edit.get("take") and before.get("take") and edit["take"] != before["take"]:
        changes.append("Different recording.")
    for key, name in (("look", "Picture style"), ("beauty", "Beauty strength"),
                      ("reflection", "Reflection removal"), ("voice_cleanup", "Voice clean-up"),
                      ("voice_strength", "Noise strength"), ("remove_echo", "Echo removal"), ("noisy_room", "Room noise cleanup")):
        was = old.get(key, {"voice_cleanup": False, "remove_echo": False}.get(key))       # versions from before it had none
        if key in opts and was is not None and opts[key] != was:
            def value(x):
                if isinstance(x, bool):
                    return "on" if x else "off"
                return str(x).removeprefix("style:").removeprefix("saved:") + ("%" if key == "beauty" else "")
            changes.append(f"{name} {value(was)} → {value(opts[key])}.")
    changes += _asked(old, opts)
    was, now = old.get("look_settings"), opts.get("look_settings")          # None: fitted when the video was made
    if old.get("look") == opts.get("look") and was and now and was != now:
        changes.append("Picture sliders changed.")
    if old.get("custom") != opts.get("custom") and opts.get("custom"):
        changes.append("Custom picture settings changed.")
    a, b = (Path(project.path(e["videos"][shape]["file"])) for e in (before, edit))
    first, second = _gaps(a), _gaps(b)
    if second is not None and first != second:
        change = f"from {first:g} to {second:g}" if first is not None else f"to {second:g}"
        changes.append(f"Noise reduction between words changed {change} dB.")
    elif first is not None and second is None:
        changes.append("Previous gap reduction setting absent.")
    x, y = captions(a.with_suffix(".srt")), captions(b.with_suffix(".srt"))
    if x and y:
        if len(x) == len(y):
            count = sum(i != j for i, j in zip(x, y))
            if count:
                text_unchanged = all(" ".join(" ".join(i[2]).split()) == " ".join(" ".join(j[2]).split())
                                     for i, j in zip(x, y))
                action = "changed" if not text_unchanged else "changed timing or line breaks"
                changes.append(f"{count} of {len(y)} captions {action}.")
            else:
                changes.append("Captions unchanged.")
        else:
            changes.append(f"Caption count {len(x)} → {len(y)}.")
    left, right = _timeline(a), _timeline(b)
    if left and right:
        changes.append("Same cut timing and transitions." if left[0] == right[0] else "Edit timeline changed.")
        if left[1] and right[1]:
            changes.append("Same framing." if left[1] == right[1] else "Shot framing changed.")
    return intro + f"Compared with {label(before['folder'])}: " + (
        " ".join(changes) or "No differences found in the available settings. Watch to compare.")
