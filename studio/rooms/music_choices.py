"""The Music page's plain part: the folder's notes, where music plays, and the choices file. No Qt here.
SPDX-License-Identifier: GPL-3.0-or-later

docs/PICTURES_AND_MUSIC.md describes the files. Times are edit seconds. A cue is a plain dict.
"""
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
import shutil

from studio.core import atomic, paths
from studio.project import versions

SOUNDS = (".mp3", ".wav", ".flac", ".ogg", ".m4a")
MOODS = ("calm", "upbeat", "intro", "ending", "effects")
ROLES = {"opening": "Opening", "ending": "Ending", "whole": "Whole talk", "bed": "Some words", "effect": "A short sound"}
FITS = {"opening": ("intro", "upbeat", "calm"), "ending": ("ending", "calm", "upbeat"), "whole": ("calm", "upbeat"),
        "bed": ("calm", "upbeat"), "effect": ("effects",)}
UNDER, GAP = (10, 34, 20), (6, 34, 14)          # least, most, first
SHORTEST, NEAR = 1.0, 0.011
FAINT = 27                                       # from here on small speakers may not carry it
NEWER = "These music choices were made by a newer Studio. Update the Studio to change them."


class Refused(ValueError):
    """One plain sentence for the person. Nothing was changed."""


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def _dict(path):
    try:
        got = atomic.read_json(path, None)
    except (OSError, ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


# ---------------------------------------------------------------- the music folder and its notes
def default_folder():
    """Where the engine looks when no folder was chosen."""
    return os.path.abspath(os.path.join(os.path.expanduser("~"), "Music", "Video Music"))


def folder_in_use(chosen):
    """The chosen folder, or the usual one when it is there, or ""."""
    if chosen: return os.path.abspath(chosen)
    return default_folder() if os.path.isdir(default_folder()) else ""


def licences(path=None):
    """What may be said about a track: the entries of the exact list that allow music in a video."""
    rows = _dict(path or os.path.join(paths.engines_dir(), "media_licences.json")).get("licences")
    return [r for r in rows if isinstance(r, dict) and r.get("id") and r.get("name") and r.get("music") is True
            and not r.get("share_alike")] if isinstance(rows, list) else []


def licence_of(words, rows):
    """The list's entry for these exact words, or None."""
    words = " ".join(str(words or "").lower().split())
    return next((r for r in rows if words and words in [r["name"].lower()] + [str(n).lower() for n in r.get("names") or []]), None)


def track_path(folder, rel):
    """A track's place in the folder. "" when `rel` leads out of it."""
    root = os.path.abspath(folder or ".")
    file = os.path.abspath(os.path.join(root, *str(rel).replace("\\", "/").split("/")))
    return file if folder and file.startswith(root.rstrip(os.sep) + os.sep) else ""


def note_path(track):
    return os.path.splitext(track)[0] + ".txt"


_FIELD = re.compile(r"\s*(source|license|licence|credit)\s*:\s*(.*)", re.I)


def _note_text(track):
    try:
        with open(note_path(track), "rb") as f: raw = f.read()
    except FileNotFoundError:
        return ""
    try: return raw.decode("utf-8-sig")
    except UnicodeDecodeError: return raw.decode("cp1252", "replace")          # Notepad of an older Windows


def read_note(track):
    out = {"source": "", "license": "", "credit": ""}
    try: text = _note_text(track)
    except OSError: return out
    for line in text.splitlines():
        m = _FIELD.match(line)
        if m: out[m[1].lower().replace("licence", "license")] = m[2].strip()
    return out


def write_note(track, source, license, credit=""):
    """The three lines the engine reads. Any other line of the note stays where it was."""
    if os.path.splitext(track)[1].lower() not in SOUNDS or not os.path.isfile(track):
        raise Refused("That track is no longer in your music folder.")
    values = {k: " ".join(str(v).split()) for k, v in (("source", source), ("license", license), ("credit", credit))}
    out, left = [], dict(values)
    for line in _note_text(track).splitlines():
        m = _FIELD.match(line)
        if not m: out.append(line); continue
        key = m[1].lower().replace("licence", "license")
        if key in left: out.append("%s: %s" % (key, left.pop(key)))            # a second one would win over the first
    out += ["%s: %s" % kv for kv in left.items()]
    # No .bak: the page writes nothing but the note into the person's folder.
    atomic.write_text(note_path(track), "\n".join(out).rstrip() + "\n", keep_bak=False)
    return note_path(track)


def moods(folder):
    """The mood folders that are there, the usual ones first."""
    try: here = [n for n in sorted(os.listdir(folder)) if os.path.isdir(os.path.join(folder, n)) and not n.startswith(".")]
    except OSError: here = []
    return [m for m in MOODS if m in here] + [n for n in here if n not in MOODS]


def add_track(source, folder, mood):
    """Copy a sound file into a mood folder. The person's own file is not moved. Returns its place (rel)."""
    stem, ext = os.path.splitext(os.path.basename(source))
    if ext.lower() not in SOUNDS:
        raise Refused("That is not a sound file the Studio can use. Pick one ending in " + ", ".join(SOUNDS) + ".")
    if not os.path.isfile(source): raise Refused("That file is not there any more.")
    root = os.path.abspath(folder)
    if os.path.abspath(source).startswith(root.rstrip(os.sep) + os.sep):
        return os.path.relpath(os.path.abspath(source), root).replace(os.sep, "/")
    if mood not in moods(folder) and mood not in MOODS: raise Refused("Pick a mood for this track.")
    home = paths.ensure(os.path.join(root, mood))
    taken = {os.path.splitext(n)[0].lower() for n in os.listdir(home)}         # a note goes with the name without its ending
    name, n = stem, 1
    while name.lower() in taken: n += 1; name = "%s %d" % (stem, n)
    atomic.copy_file(source, os.path.join(home, name + ext))
    return mood + "/" + name + ext


@dataclass
class Tracks:
    folder: str = ""
    rows: list = field(default_factory=list)

    def get(self, rel):
        return next((t for t in self.rows if t["rel"].lower() == str(rel or "").replace("\\", "/").lower()), None)

    @property
    def good(self):
        return [t for t in self.rows if not t["refused"]]

    def by_mood(self):
        names = {t["mood"] for t in self.rows}
        for mood in [m for m in MOODS if m in names] + sorted(names - set(MOODS)):
            yield mood, [t for t in self.rows if t["mood"] == mood]

    def for_role(self, role):
        """A track to begin with. The person sees it and can pick another."""
        good = [t for t in self.good if role == "effect" or t["mood"] != "effects"] or self.good
        return next((t for mood in FITS[role] for t in good if t["mood"] == mood), good[0] if good else None)


def load_tracks(edit_path, folder):
    """The list of an earlier look, when it was a look in this folder. None when there is none."""
    got = _dict(os.path.join(edit_path, "music", "tracks.json"))
    if got.get("version") != 2 or not isinstance(got.get("tracks"), list): return None
    root = str(got.get("folder") or "")
    if folder and os.path.normcase(os.path.abspath(root)) != os.path.normcase(os.path.abspath(folder)): return None
    rows = []
    for t in got["tracks"]:
        if not isinstance(t, dict) or not isinstance(t.get("rel"), str) or not track_path(root, t["rel"]): continue
        ok = _number(t.get("seconds")) and t["seconds"] > 0
        rows.append({"rel": t["rel"], "file": track_path(root, t["rel"]), "mood": str(t.get("mood") or ""),
                     "seconds": float(t["seconds"]) if ok else None, "licence": t.get("licence"),
                     "refused": str(t["refused"]) if t.get("refused") else (None if ok else "Its length could not be read.")})
    return Tracks(root, rows)


def title(rel):
    return os.path.splitext(str(rel).replace("\\", "/").split("/")[-1])[0]


# ---------------------------------------------------------------- the video the music is for
@dataclass
class EditInfo:
    folder: str                      # "edit_v003"
    path: str
    video: str                       # "Talk_take_01_16x9"
    shapes: list
    length: float
    captions: list                   # [(t0, t1, words)]
    pieces: list = field(default_factory=list)       # [(kind, start, end, at)]: seconds of its own file, edit second
    take: str = ""


def _pieces(data, video):
    try:
        from studio.jobs import timeline
        return [(p.kind, p.start, p.end, p.at) for p in timeline.of_video(video).pieces]
    except (ImportError, OSError, ValueError):
        pass
    out, at = [], 0.0
    for s in data.get("segs") if isinstance(data.get("segs"), list) else []:
        if not (isinstance(s, list) and len(s) > 2 and _number(s[1]) and _number(s[2]) and s[2] > s[1]): return []
        if len(s) > 5 and _number(s[5]): at = s[5]
        out.append((s[0], s[1], s[2], at)); at += s[2] - s[1]
    return out


def edit_info(project, folder):
    """What the page needs to know of one version. Refused when it has no video."""
    e = project.edit(folder) or {}
    videos = {s: v["file"] for s, v in (e.get("videos") or {}).items()
              if isinstance(v, dict) and v.get("file") and os.path.isfile(project.path(v["file"]))}
    if not videos: raise Refused("The finished video of %s is not there, so no music can be added." % versions.label(folder))
    shape = versions.review_shape({"videos": videos})
    video = Path(project.path(videos[shape]))
    data = _dict(video.parent / "_build" / (video.stem + "_segs.json"))
    cues = data["captions"].get("cues") if isinstance(data.get("captions"), dict) else None
    captions = [(float(c["t0"]), float(c["t1"]), " ".join(map(str, c.get("lines") or []))) for c in cues
                if isinstance(c, dict) and _number(c.get("t0")) and _number(c.get("t1"))] if isinstance(cues, list) else []
    for file in videos.values():
        if not captions:
            captions = [(a, b, " ".join(words)) for a, b, words in versions.captions(Path(project.path(file)).with_suffix(".srt"))]
    captions = sorted(c for c in captions if c[1] > c[0] >= 0)
    length = 0.0
    if isinstance(data.get("rate"), list) and len(data["rate"]) == 2 and all(type(v) is int and v > 0 for v in data["rate"]) and _number(data.get("total_frames")):
        length = data["total_frames"] * data["rate"][1] / data["rate"][0]
    for other in (data.get("total"), _dict(str(video)[:-4] + "_QA.json").get("length")):
        if length <= 0 and _number(other): length = float(other)
    if length <= 0 and captions: length = captions[-1][1]
    if length < SHORTEST: raise Refused("The Studio could not read how long this video is, so it cannot place music in it.")
    captions = [(a, min(b, length), text) for a, b, text in captions if a < length]
    take = os.path.splitext(os.path.basename(str(e.get("take") or video.stem.rsplit("_", 1)[0])))[0]
    return EditInfo(folder, str(video.parent), video.stem, [s for s in ("16x9", "9x16") if s in videos], round(length, 3), captions,
                    _pieces(data, video), take)


# ---------------------------------------------------------------- cues
def clean(cue, length):
    """A cue inside the limits of the shared description, or None when it is not one."""
    if not isinstance(cue, dict) or not isinstance(cue.get("track"), str) or not all(_number(cue.get(k)) for k in ("t0", "t1")): return None
    t0, t1 = max(0.0, float(cue["t0"])), min(float(length), float(cue["t1"]))
    if t1 - t0 < SHORTEST - NEAR: return None
    def among(key, low, high, first):
        return min(high, max(low, cue[key])) if _number(cue.get(key)) else first
    under = among("under", *UNDER[:2], among("db_under_voice", *UNDER))         # the older name of it
    fade_in = among("fade_in", 0.0, min(10.0, t1 - t0), 1.0)
    return {"t0": round(t0, 3), "t1": round(t1, 3), "track": cue["track"].replace("\\", "/"), "file": str(cue.get("file") or ""),
            "role": cue.get("role") if cue.get("role") in ROLES else "bed", "under": under,
            "gap": min(under, among("gap", *GAP)), "dips": cue.get("dips") is not False, "fade_in": round(fade_in, 2),
            "fade_out": round(among("fade_out", 0.0, min(10.0, t1 - t0 - fade_in), min(2.5, t1 - t0 - fade_in)), 2),
            "loop": bool(cue.get("loop"))}


def order(cues):
    return sorted(cues, key=lambda c: (c["t0"], c["t1"]))


def opening_end(info, want=8.0, track=None):
    """The end of the caption line nearest to `want`: a few seconds, never a whole short video, and no longer than the room or the track."""
    most = max(SHORTEST, min(info.length / 2, track or info.length))
    ends = [c[1] for c in info.captions if 3.0 <= c[1] <= most]
    return round(min(ends, key=lambda t: abs(t - want)) if ends else min(want, most), 3)


def ending_start(info, want=8.0, track=None):
    first = min(info.length - SHORTEST, max(info.length / 2, info.length - (track or info.length)))
    starts = [c[0] for c in info.captions if first <= c[0] <= info.length - 3.0]
    at = info.length - want
    return round(min(starts, key=lambda t: abs(t - at)) if starts else max(at, first), 3)


def _free(cues, length):
    """The stretches with no music."""
    out, at = [], 0.0
    for c in order(c for c in cues if c["role"] != "effect"):
        if c["t0"] - at >= SHORTEST: out.append((at, c["t0"]))
        at = max(at, c["t1"])
    if length - at >= SHORTEST: out.append((at, length))
    return out


def span_for(role, info, cues, want=8.0, track=None):
    """Where a new piece of this kind goes."""
    others = [c for c in cues if c["role"] not in ("effect", "whole")]
    if role == "opening": return 0.0, opening_end(info, want, min([track or info.length] + [c["t0"] for c in others]))
    if role == "ending": return ending_start(info, want, min([track or info.length] + [info.length - c["t1"] for c in others])), info.length
    free = _free([c for c in cues if role != "effect"], info.length)
    if not free: raise Refused("Music already plays the whole time. Take a piece out first.")
    a, b = max(free, key=lambda f: f[1] - f[0])
    if role == "whole": return a, b
    lines = [c for c in info.captions if c[0] >= a - NEAR and c[1] <= b + NEAR]
    few = lines[len(lines) // 3:][:1 if role == "effect" else 3]
    return (few[0][0], few[-1][1]) if few and few[-1][1] - few[0][0] >= SHORTEST else (a, min(b, a + 10.0))


def new_cue(role, track, info, cues, want=8.0):
    t0, t1 = span_for(role, info, cues, want, track["seconds"])
    cue = clean({"t0": t0, "t1": t1, "track": track["rel"], "file": track["file"], "role": role}, info.length)
    if cue is None: raise Refused("There is no room for that in this video.")
    return dict(cue, loop=role == "whole" and (track["seconds"] or 0) < t1 - t0)


def place(cues, cue):
    """The list with this cue in it. Music for the whole talk makes room at its ends. Only one piece plays at a time."""
    if cue["role"] == "effect": return order(cues + [cue])
    out = []
    for c in cues:
        if c["role"] != "effect" and c["t0"] < cue["t1"] - NEAR and c["t1"] > cue["t0"] + NEAR:
            if c["role"] == "whole" and cue["t0"] <= c["t0"] + NEAR and c["t1"] - cue["t1"] >= SHORTEST: c = dict(c, t0=cue["t1"])
            elif c["role"] == "whole" and cue["t1"] >= c["t1"] - NEAR and cue["t0"] - c["t0"] >= SHORTEST: c = dict(c, t1=cue["t0"])
            else:
                raise Refused("Other music already plays there: %s, from %s to %s. Only one piece can play at a time." %
                              (ROLES[c["role"]].lower(), when(c["t0"]), when(c["t1"])))
        out.append(c)
    return order(out + [cue])


def take_out(cues, cue):
    """The list without this cue. Music for the whole talk takes its place again where they met."""
    out = []
    for c in cues:
        if c is cue: continue
        if c["role"] == "whole" and cue["role"] != "effect":
            if abs(c["t0"] - cue["t1"]) < NEAR: c = dict(c, t0=cue["t0"])
            if abs(c["t1"] - cue["t0"]) < NEAR: c = dict(c, t1=cue["t1"])
        out.append(c)
    return order(out)


def line_edge(info, now, end, way):
    """The start (or end) of the line before or after this moment. None when there is none."""
    edges = [info.length] + [c[1] for c in info.captions] if end else [0.0] + [c[0] for c in info.captions]
    found = [t for t in edges if (t - now) * way > NEAR]
    return (min if way > 0 else max)(found) if found else None


def moved(cues, cue, end, to, length):
    """The cue with its start or end moved as near to `to` as the video, a second's length and its neighbors allow."""
    others = [c for c in cues if c is not cue and c["role"] not in ("effect", "whole") and cue["role"] != "effect"]   # the whole talk gives way
    if end:
        limit = min([c["t0"] for c in others if c["t0"] >= cue["t1"] - NEAR] + [length])
        value = max(cue["t0"] + SHORTEST, min(to, limit))
    else:
        limit = max([c["t1"] for c in others if c["t1"] <= cue["t0"] + NEAR] + [0.0])
        value = min(cue["t1"] - SHORTEST, max(to, limit))
    return clean(dict(cue, **{"t1" if end else "t0": value}), length) or cue


def when(t):
    t = round(float(t), 1)
    return "%d:%04.1f" % (t // 60, t % 60)


def loud_words(under):
    return "Faint" if under >= FAINT else "Quiet" if under >= 24 else "Medium" if under >= 17 else "Louder"


def preview_span(cue, info, long=12.0):
    """About 12 seconds that hold the start of the cue, or a spot in it, and someone speaking."""
    long = min(long, info.length)
    a = cue["t0"] - 3.0
    spoken = lambda t: sum(max(0.0, min(c[1], t + long, cue["t1"]) - max(c[0], t, cue["t0"])) for c in info.captions)
    inside = [c for c in info.captions if c[1] > cue["t0"] and c[0] < cue["t1"]]
    if inside and spoken(max(0.0, min(a, info.length - long))) < 1.0:
        a = max(inside[0][0], cue["t0"]) - long / 2
    a = max(0.0, min(a, info.length - long))
    return round(a, 2), round(a + long, 2)


# ---------------------------------------------------------------- the choices file
def choices_file(edit_path):
    return os.path.join(edit_path, "music", "approved.json")


def found_file(cue, folder):
    """Where the cue's track is now, or ""."""
    here = track_path(folder, cue["track"])
    return here if here and os.path.isfile(here) else cue["file"] if os.path.isabs(cue["file"]) and os.path.isfile(cue["file"]) else ""


def load_choices(edit_path, length, folder=""):
    return read_choices(edit_path, length, folder)[0]


def read_choices(edit_path, length, folder=""):
    """(every kept cue, a sentence when some could not be read, must the old file be kept). Also the cues that were set
    aside because their track was gone. A cue whose track is gone has file ""."""
    file = choices_file(edit_path)
    got, came = atomic.read_json_or_bak(file, None)
    if not isinstance(got, dict):
        there = os.path.isfile(file)
        return [], "The music chosen before could not be read. The file is kept, and you can choose again." if there else "", there
    lost, there = 0, came == "bak" and os.path.isfile(file)
    note = "The last music choice could not be read, so the choices before it are shown." if came == "bak" else ""
    if _number(got.get("version")) and got["version"] > 2: raise Refused(NEWER)
    out = []
    for key in ("approved", "set_aside"):
        for row in got.get(key) if isinstance(got.get(key), list) else []:
            cue = clean(row, length)
            if cue is None: lost += 1; continue
            cue["file"] = found_file(cue, folder)
            try: out = place(out, cue)
            except Refused: lost += 1                     # a hand-made file: the first of two that overlap stays
    if lost:
        note = (note + " %s could not be read and %s left out. The old file is kept." % (("1 piece of music", "was") if lost == 1 else ("%d pieces of music" % lost, "were"))).strip()
    return out, note, there or bool(lost)


def keep_old(edit_path):
    """A copy of a choices file that could not be read whole, before a new one takes its place."""
    file, n = choices_file(edit_path), 1
    while os.path.exists(old := os.path.join(os.path.dirname(file), "approved_old_%d.json" % n)): n += 1
    if os.path.isfile(file): shutil.copyfile(file, old)


def save_choices(info, folder, cues, usable, keep=False):
    """With `keep` the file that was there is copied first (see read_choices). Write what is in the video. `usable(cue)` False keeps the cue apart, so a track that comes back is not chosen twice.
    An unchanged file is not written again: its age tells whether the video is up to date."""
    file = choices_file(info.path)
    old = _dict(file)
    if _number(old.get("version")) and old["version"] > 2: raise Refused(NEWER)
    data = {"version": 2, "video": info.video, "folder": folder, "approved": [c for c in order(cues) if usable(c)]}
    aside = [c for c in order(cues) if not usable(c)]
    if aside: data["set_aside"] = aside
    if data == old or not cues and not old: return False
    paths.ensure(os.path.dirname(file))
    if keep: keep_old(info.path)
    atomic.write_json(file, data)
    return True


def load_suggestions(info):
    """(cues with "why", the note to the person) of the last answer about this video."""
    got = _dict(os.path.join(info.path, "music", "music.json"))
    out = []
    for row in got.get("cues") if isinstance(got.get("cues"), list) else []:
        cue = clean(row, info.length)
        if cue: out.append(dict(cue, why=str(row.get("why") or "")[:400]))
    return out, str(got.get("note") or "")[:800]


def load_searches(info):
    """What the AI would look for among the free music: [{"mood", "words", "why"}]."""
    got = _dict(os.path.join(info.path, "music", "music.json")).get("look_for")
    text = lambda row, key, most: " ".join(str(row.get(key) or "").split())[:most]
    rows = [{"mood": text(r, "mood", 40), "words": text(r, "words", 60), "why": text(r, "why", 300)} for r in got if isinstance(r, dict)] if isinstance(got, list) else []
    return [r for r in rows if r["mood"] or r["words"]][:3]


def has_pictures(edit_path):
    """Are there pictures the engine can lay? It takes only a list of version 2."""
    got = _dict(os.path.join(edit_path, "broll", "approved.json"))
    return got.get("version") == 2 and isinstance(got.get("approved"), list) and bool(got["approved"])


def has_music(edit_path):
    got = _dict(choices_file(edit_path))
    return not (_number(got.get("version")) and got["version"] > 2) and isinstance(got.get("approved"), list) and bool(got["approved"])


def included(edit, what):
    """Is `what` ("broll" or "music") in the video in use? Yes too when no version was chosen yet."""
    accepted = edit.get("accepted") or {}
    return not accepted or any(what in str(v).split("_") for v in accepted.values())


# ---------------------------------------------------------------- from another version
def others_with_music(project, folder):
    """The other versions with music choices, newest first."""
    out = []
    for e in project.edits():
        name = e.get("folder")
        if name and name != folder:
            got = _dict(choices_file(project.path(name)))
            if any(isinstance(got.get(k), list) and got[k] for k in ("approved", "set_aside")): out.append(name)
    return sorted(out, key=lambda n: versions.number(n) or 0, reverse=True)


def _spots(old, new, t0, t1):
    """Where the stretches of the recording between these times lie in the new version."""
    spots = []
    for kind, s, e, at in old.pieces:
        a, b = max(t0, at), min(t1, at + e - s)
        if kind != "take" or b <= a: continue
        a, b = s + a - at, s + b - at
        for k2, s2, e2, at2 in new.pieces:
            c, d = max(a, s2), min(b, e2)
            if k2 == "take" and d > c:
                spots.append((at2 + c - s2, at2 + d - s2))
    return spots


def map_span(old, new, t0, t1):
    """The same words in another version, through the seconds of the recording. None when half of them or more is gone."""
    spots = _spots(old, new, t0, t1)
    if not spots or sum(b - a for a, b in spots) <= (t1 - t0) / 2: return None
    return round(min(s[0] for s in spots), 3), round(max(s[1] for s in spots), 3)


def _same_times(old, new, cue, out):
    """The person's own times of an opening, an ending or music for the whole talk, by the seconds of the recording. None when
    they cannot be found again. The video's own start and end stay its start and end."""
    if old.take != new.take or not old.pieces or not new.pieces: return None
    first, last = cue["t0"] <= NEAR, cue["t1"] >= old.length - NEAR
    spots = [(c, d) for c, d in _spots(old, new, cue["t0"], cue["t1"])]
    if not spots and not (first and last): return None
    t0, t1 = 0.0 if first else min(s[0] for s in spots), new.length if last else max(s[1] for s in spots)
    for i, edges in ((0, 0), (1, 1)):                              # an edge that lay on a caption's edge goes to the one that is there now
        was = cue["t0"] if i == 0 else cue["t1"]
        if any(abs(c[edges] - was) <= NEAR for c in old.captions):
            near = min((c[edges] for c in new.captions), key=lambda t: abs(t - (t0 if i == 0 else t1)), default=None)
            if near is not None and abs(near - (t0 if i == 0 else t1)) <= 0.35: t0, t1 = (near, t1) if i == 0 else (t0, near)
    for c in out:
        if c["role"] == "effect": continue
        if c["t0"] <= t0 + NEAR < c["t1"]: t0 = c["t1"]
        if c["t0"] < t1 - NEAR <= c["t1"]: t1 = c["t0"]
    return (round(t0, 3), round(t1, 3)) if t1 - t0 >= SHORTEST else None


def bring_over(old, old_cues, new, cues, told=None):
    """(the new list, [(cue, why it was not placed)]). `told`: a list that gets a sentence for each piece that plays longer
    or shorter now, other than music from start to end, which goes with the video."""
    out, missed = list(cues), []
    rank = {"opening": 0, "ending": 1, "bed": 2, "effect": 3, "whole": 4}
    for cue in sorted(old_cues, key=lambda c: (rank[c["role"]], c["t0"])):
        try:
            role = cue["role"]
            if role in ("opening", "ending", "whole"):
                if any(c["role"] == role for c in out): raise Refused("This version already has one.")
                span = _same_times(old, new, cue, out) or span_for(role, new, out, cue["t1"] - cue["t0"])
            else:
                if old.take != new.take: raise Refused("That version was made from another recording.")
                if not old.pieces or not new.pieces: raise Refused("One of the two versions has no record of its cuts.")
                span = map_span(old, new, cue["t0"], cue["t1"])
                if not span: raise Refused("Those words are not in this version.")
            fresh = clean(dict(cue, t0=span[0], t1=span[1]), new.length)
            if not fresh: raise Refused("There is no room for it.")
            out = place(out, fresh)
            was, now = cue["t1"] - cue["t0"], fresh["t1"] - fresh["t0"]
            if told is not None and abs(was - now) > 0.3 and not (role == "whole" and cue["t1"] >= old.length - NEAR and fresh["t1"] >= new.length - NEAR):
                told.append("%s (%s) plays %.1f seconds now, not %.1f." % (title(cue["track"]), ROLES[role].lower(), now, was))
        except Refused as why:
            missed.append((cue, str(why)))
    return out, missed


# ---------------------------------------------------------------- how the finished video came out
_LOUD = re.compile(r"(-?\d+(?:\.\d+)?) LUFS")


def loudness_words(texts):
    """The engine's measured loudness in plain words, or that it is not known."""
    for text in texts:
        m = _LOUD.search(text)
        if m:
            level = float(m[1])
            words = ("The finished sound is louder than YouTube plays it. YouTube will turn the whole video down." if level > -13 else
                     "The finished sound is as quiet as your video without music. Louder would have hurt the tone of your voice." if level < -14.5 and "as quiet as the video" in text else
                     "The finished sound is quieter than most videos." if level < -16 else "The finished sound has the usual loudness for YouTube.")
            return "%s (%.1f LUFS)" % (words, level)
    return "The loudness of the finished sound was not measured."


def outcome(project_path, result, notes):
    """What the person is told after the job: the loudness first, then each warning once."""
    out = [loudness_words([t for _, t in notes])]
    said = [str(t) for t in result.get("warnings") or []] + [t for level, t in notes if level == "warn"]
    for file in (result.get("videos") or {}).values():
        got = _dict(os.path.splitext(project_path(file))[0] + "_check.json")
        said += [str(p["text"]) for p in got.get("problems") or [] if isinstance(p, dict) and p.get("text") and p.get("level") != "INFO"]
        for n in got.get("not_measured") or []:
            why = str(n.get("why") or n.get("code") or "") if isinstance(n, dict) else ""
            if why and not any(why in t for t in said): said.append("Not checked: " + why)
    for text in said:
        text = text.strip()
        if text and text not in out: out.append(text[0].upper() + text[1:])
    return list(dict.fromkeys(out))
