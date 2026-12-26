"""The podcast's choices, its request and its account, without a window. SPDX-License-Identifier: GPL-3.0-or-later

docs/PODCAST.md is the form of both. The page keeps one dict of choices per project; request() turns it into what the job
takes, and read() turns the finished podcast's own account back into something safe to show.
"""
import copy
import csv
import json
import math
import os
import re

from studio.project import scan

FOLDER, SOUNDS, ACCOUNT = "podcast", "podcast/sounds", "podcast.json"
SOUND_EXT = (".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg")
SHORT = 20                                   # seconds: a take under this is most likely a false start
WHOLE = 600                                  # seconds: "all of it" for a piece of music, ten minutes at most
DAMAGED = "This podcast's own notes could not be read. The sound file may still be fine: look in its folder, or make the podcast again."
_EXTRA = re.compile(r"\.voice(_raw|_second)?$", re.I)             # a take's extra tracks are not recordings of their own
_V = re.compile(r"v(\d{3,9})$")

PIECE = {"file": "", "outside": "", "start": 0, "length": 20, "level": -2, "under_before": 0, "under_after": 0, "under_level": -22}
CHOICES = {
    "touched": False, "ordered": False, "parts": [], "cuts": {}, "chapters": None,
    "clean": True, "strength": "auto", "echo": False, "blend": True,
    "pauses": {"on": True, "sentence": 0.65, "comma": 0.40, "hesitation": 0.20}, "gap": 0.6,
    "music": {"intro": dict(PIECE, under_after=8), "between": dict(PIECE, length=0, under_after=4, after=1), "outro": dict(PIECE)},
    "bed": {"file": "", "outside": "", "level": -24, "dip": 6, "off": []},
    "title": "", "show": "", "author": "", "description": "", "cover": "",
    "target": {"on": False, "from": 7, "to": 9}, "m4a": False,
    "draft": None,
}


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def fill(base, saved):
    """`base` with what was saved laid over it. A value of another kind (a damaged file) is left out."""
    out = copy.deepcopy(base)
    for k, v in (saved.items() if isinstance(saved, dict) else ()):
        if k not in base: continue
        old = base[k]
        if isinstance(old, dict) and old: out[k] = fill(old, v)
        elif old is None or (number(v) if number(old) else type(v) is type(old)): out[k] = copy.deepcopy(v)
    return out


def choices(saved):
    c = fill(CHOICES, saved)
    c["parts"] = [{"take": p["take"], "on": bool(p.get("on")), "start": moment(p.get("start")), "end": moment(p.get("end"))}
                  for p in c["parts"] if isinstance(p, dict) and isinstance(p.get("take"), str)]
    c["cuts"] = {t: stretches(v) for t, v in c["cuts"].items() if stretches(v)}
    c["bed"]["off"] = [n for n in c["bed"]["off"] if type(n) is int]
    for d, limits in ((c, {"gap": 10}), (c["pauses"], {"sentence": 5, "comma": 5, "hesitation": 5}), (c["target"], {"from": 600, "to": 600})):
        for key, most in limits.items(): d[key] = min(max(d[key], 0), most)                  # a damaged file: as the page's own boxes would
    for m in (*c["music"].values(), c["bed"]):
        for key in ("start", "length", "under_before", "under_after"):
            if key in m: m[key] = min(max(m[key], 0), 86400 if key == "start" else 600)
        for key in ("level", "under_level", "dip"):
            if key in m: m[key] = min(max(m[key], 0 if key == "dip" else -60), 12)
    c["target"]["to"] = max(c["target"]["from"], c["target"]["to"])
    for key, most in (("title", 200), ("show", 200), ("author", 200), ("description", 20000)): c[key] = c[key][:most]
    if c["strength"] not in ("auto", "light", "strong"): c["strength"] = "auto"
    if c["chapters"] is not None:
        c["chapters"] = [x for x in c["chapters"] if isinstance(x, dict) and isinstance(x.get("title"), str)
                         and isinstance(x.get("take"), str)] if isinstance(c["chapters"], list) else None
        for x in c["chapters"] or []: x["at"] = moment(x.get("at"))
    return c


def moment(v):
    """A time from a file: seconds, or None."""
    return float(v) if number(v) and v >= 0 else None


def stretches(v):
    return [[float(p[0]), float(p[1])] for p in v if isinstance(p, (list, tuple)) and len(p) == 2
            and number(p[0]) and number(p[1]) and 0 <= p[0] < p[1]] if isinstance(v, list) else []


# ---------------------------------------------------------------- the recordings
def recordings(project):
    """[(path in the project, seconds or None, text_starts)]: usable video takes, then sound files beside them, by name."""
    starts, out = _logged_starts(project.path("takes/takes_log.csv")), {}
    known = set()

    def row(t):
        own = moment(t.get("text_starts"))               # else the old Teleprompter's list
        return moment(t.get("seconds")), starts.get(os.path.basename(t["file"]), 0.0) if own is None else own
    for t in project.usable_takes(): out[t["file"]] = row(t)
    for t in getattr(project, "sound_takes", list)():             # recorded with the microphone only
        known.add(t["file"])
        if t.get("flag") != "BAD" and os.path.isfile(project.path(t["file"])): out[t["file"]] = row(t)
    try: names = os.listdir(project.path("takes"))
    except OSError: names = []
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() in SOUND_EXT and "takes/" + name not in known and not _EXTRA.search(stem) and not stem.upper().endswith("_BAD") and os.path.isfile(project.path("takes/" + name)):
            out["takes/" + name] = (None, starts.get(name, 0.0))
    return [(take, *out[take]) for take in sorted(out, key=by_name)]


def by_name(take):
    """take_9 before take_10."""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", take.lower())]


def _logged_starts(path):
    try:
        with open(path, encoding="utf-8-sig", newline="") as f: rows = list(csv.DictReader(f))
    except (OSError, ValueError, csv.Error):
        return {}
    out = {}
    for row in rows:
        try: at = float(row.get("text_starts_at_seconds") or 0) - 0.3
        except (TypeError, ValueError): continue
        if row.get("file") and math.isfinite(at): out[row["file"]] = round(max(0.0, at), 3)
    return out


def first_picks(rows):
    """rows: [(take, seconds or None, mark or None)]. The newest take of each script that is long enough and has sound."""
    best = {}
    for take, seconds, mark in rows:
        if mark == "silent" or (seconds is not None and seconds < SHORT): continue
        script = scan.take_stem(take).lower()
        if script not in best or by_name(take) > by_name(best[script]): best[script] = take
    return set(best.values())


# ---------------------------------------------------------------- the request
def request(c, starts, blend=True, echo=True, scripts=None):
    """The job's `episode`. starts: {take: text_starts}. echo: whether the part that removes it is here. scripts: {take: its text}."""
    on = [p for p in c["parts"] if p["on"]]
    where = {p["take"]: n for n, p in enumerate(on, 1)}
    n, music = len(on), []
    for name, place in (("intro", 0), ("between", max(1, min(int(c["music"]["between"]["after"]), n - 1))), ("outro", n)):
        m = c["music"][name]
        if not m["file"] or (name == "between" and n < 2): continue
        music.append({"file": m["file"], "place": place, "start": float(m["start"]), "length": float(m["length"] or WHOLE), "level": float(m["level"]),
                      "under_before": 0.0 if name == "intro" else float(m["under_before"]),
                      "under_after": 0.0 if name == "outro" else float(m["under_after"]), "under_level": float(m["under_level"])})
    bed, under = None, [i for i in range(1, n + 1) if n == 1 or i not in c["bed"]["off"]]
    if c["bed"]["file"] and under:
        bed = {"file": c["bed"]["file"], "level": float(c["bed"]["level"]), "dip": float(c["bed"]["dip"]), "parts": [] if len(under) == n else under}
    chapters = c["chapters"]
    if chapters:
        chapters = [{"title": x["title"], "part": where[x["take"]], "at": x["at"]} for x in chapters if x["take"] in where]
        chapters.sort(key=lambda x: (x["part"], x["at"] or 0))
        chapters = chapters or None
    return {
        "parts": [{"take": p["take"], "start": p["start"], "end": p["end"], "text_starts": float(starts.get(p["take"]) or 0),
                   "script": (scripts or {}).get(p["take"]),
                   "cuts": copy.deepcopy(c["cuts"].get(p["take"]) or [])} for p in on],
        "gap": float(c["gap"]), "pauses": copy.deepcopy(c["pauses"]),
        "clean": c["clean"], "strength": c["strength"], "echo": bool(c["echo"] and c["clean"] and echo), "blend": bool(c["blend"] and blend),
        "music": music, "bed": bed,
        "title": c["title"], "show": c["show"], "author": c["author"], "description": c["description"], "cover": c["cover"] or None,
        "chapters": chapters, "m4a": c["m4a"],
        "target": [c["target"]["from"], c["target"]["to"]] if c["target"]["on"] else None,
    }


def files_in(episode):
    """[(path, what it is)] of everything a request needs."""
    out = [(p["take"], "take") for p in episode.get("parts") or []] + [(m["file"], "music") for m in episode.get("music") or []]
    if episode.get("bed"): out.append((episode["bed"]["file"], "music"))
    if episode.get("cover"): out.append((episode["cover"], "cover"))
    return out


def without(episode, gone):
    """The request with music and a cover that are no longer there left out."""
    e = copy.deepcopy(episode)
    e["music"] = [m for m in e.get("music") or [] if m["file"] not in gone]
    if e.get("bed") and e["bed"]["file"] in gone: e["bed"] = None
    if e.get("cover") in gone: e["cover"] = None
    return e


# ---------------------------------------------------------------- the folders and the account
def _numbers(folder):
    try: names = os.listdir(os.path.join(folder, FOLDER))
    except OSError: return []
    return sorted((int(m[1]), name) for name in names if (m := _V.match(name)))


def next_folder(folder):
    """podcast/vNNN, one past the highest. An unfinished one counts: nothing is ever written over."""
    return "%s/v%03d" % (FOLDER, max([n for n, _ in _numbers(folder)], default=0) + 1)


def versions(folder):
    """The finished ones, newest first: [(number, "podcast/vNNN")]. An unfinished folder has no account."""
    return [(n, FOLDER + "/" + name) for n, name in reversed(_numbers(folder))
            if os.path.isfile(os.path.join(folder, FOLDER, name, ACCOUNT))]


def read(folder, version):
    """The account of "podcast/vNNN", with everything of the wrong kind left out. ValueError when it cannot be used."""
    path = os.path.join(folder, *version.split("/"), ACCOUNT)
    try:
        if os.path.getsize(path) > 8_000_000: raise ValueError
        with open(path, encoding="utf-8-sig") as f: d = json.load(f)
        if d["version"] != 1 or not number(d["seconds"]): raise ValueError
        parts = []
        for p in d["parts"]:                      # slips and chapters count the parts, so a bad one spoils them all
            keep = stretches(p["keep"])
            if not keep or not isinstance(p["take"], str) or not all(number(p[k]) for k in ("from", "to", "at", "until")): raise ValueError
            parts.append({"take": p["take"], "from": p["from"], "to": p["to"], "at": p["at"], "until": p["until"], "keep": keep})
        if not parts: raise ValueError
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise ValueError(DAMAGED) from None
    part = lambda x: isinstance(x, dict) and type(x.get("part")) is int and 1 <= x["part"] <= len(parts)
    obj = lambda k: d.get(k) if isinstance(d.get(k), dict) else {}
    rows = lambda k: d.get(k) if isinstance(d.get(k), list) else []
    texts = lambda v: [" ".join(t.split()) for t in v if isinstance(t, str) and t.strip()] if isinstance(v, list) else []
    check, pauses = obj("check"), obj("pauses")
    slips = [{"part": s["part"], "start": s["start"], "end": s["end"] if number(s.get("end")) and s["end"] > s["start"] else None,
              "at": moment(s.get("at")), "text": " ".join(str(s.get("text") or "").split()), "kind": s.get("kind"), "sure": s.get("sure") is True,
              "cut": s.get("cut") is True} for s in rows("slips") if part(s) and number(s.get("start")) and s["start"] >= 0]
    chapters = [{"title": str(x.get("title") or ""), "part": x["part"], "at": moment(x.get("at")),
                 "seconds": x["seconds"] if number(x.get("seconds")) else to_podcast(x["part"], moment(x.get("at")), parts)}
                for x in rows("chapters") if part(x)]
    return {
        "request": obj("request"), "seconds": max(0, d["seconds"]), "parts": parts, "slips": slips, "chapters": chapters,
        "files": {k: v for k, v in obj("files").items() if isinstance(v, str) and v and v == os.path.basename(v.replace("\\", "/"))},
        "check": {"lufs": check.get("lufs") if number(check.get("lufs")) else None, "ok": check.get("ok") is True,
                  "true_peak": check.get("true_peak") if number(check.get("true_peak")) else None, "problems": texts(check.get("problems"))},
        "pauses": {k: pauses.get(k) if number(pauses.get(k)) else 0 for k in ("count", "seconds")},
        "target": d.get("target") if d.get("target") in ("inside", "short", "long") else None, "warnings": texts(d.get("warnings")),
    }


# ---------------------------------------------------------------- a time in the podcast and a time in a take
def to_take(seconds, parts):
    """(part, at) for a moment of the podcast. Music and gaps belong to the part that follows them: its beginning (None).
    After the last word it is the last word."""
    for n, p in enumerate(parts, 1):
        if seconds < p["at"]: return n, None
        if seconds < p["until"] or n == len(parts):
            left = seconds - p["at"]
            for a, b in p["keep"]:
                if left < b - a: return n, round(a + left, 3)
                left -= b - a
            return n, p["keep"][-1][1]
    return 1, None


def to_podcast(part, at, parts):
    """The other way. A moment that was cut out is where the voice goes on after it. The first part begins with the file."""
    p = parts[part - 1]
    if at is None: return 0.0 if part == 1 else p["at"]
    done = 0.0
    for a, b in p["keep"]:
        if at < b: return round(min(p["at"] + done + max(0.0, at - a), max(p["at"], p["until"])), 3)
        done += b - a
    return p["until"]


def clock(seconds):
    """m:ss, always rounded down, so the shown time is never after the moment."""
    s = int(max(0, seconds) + 1e-6)
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


def typed(text):
    """Seconds from "1:05", "1:02:03", "0:41.5" or "75". None when it is not a time."""
    m = re.fullmatch(r"(?:(?:(\d{1,2}):)?(\d{1,3}):)?(\d{1,4}(?:\.\d+)?)", text.strip(), re.ASCII)
    if not m or (m[2] is not None and float(m[3]) >= 60) or (m[1] is not None and int(m[2]) >= 60): return None
    return int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + float(m[3])


# ---------------------------------------------------------------- making it again
def same(a, b):
    """Two stretches that are one and the same, though a cut may have been moved a little to a quiet moment."""
    shared = min(a[1], b[1]) - max(a[0], b[0])
    return shared > 0.5 * min(a[1] - a[0], b[1] - b[0])


def again(account, left_out, chapters=None):
    """The request this podcast was made with, changed only in what is left out (slip numbers) and, if given, the chapters."""
    e = copy.deepcopy(account["request"])
    if not isinstance(e.get("parts"), list) or len(e["parts"]) != len(account["parts"]): raise ValueError(DAMAGED)
    for n, p in enumerate(e["parts"], 1):
        if not isinstance(p, dict) or not isinstance(p.get("take"), str): raise ValueError(DAMAGED)
        slips = [(i, [s["start"], s["end"]]) for i, s in enumerate(account["slips"]) if s["part"] == n and s["end"] is not None]
        # A cut that belongs to no slip in the list is not the page's to undo.
        cuts = [c for c in stretches(p.get("cuts") or []) if not any(same(c, s) for _, s in slips)]
        p["cuts"] = sorted(cuts + [s for i, s in slips if i in left_out])
    if chapters is not None: e["chapters"] = [{"title": x["title"][:300], "part": x["part"], "at": x["at"]} for x in chapters]
    return e


def adopt(c, episode, chapters=False):
    """What was left out, and the person's own chapters, go into the page's choices too: the next podcast keeps them."""
    for p in episode["parts"]:
        if p["cuts"]: c["cuts"][p["take"]] = copy.deepcopy(p["cuts"])
        else: c["cuts"].pop(p["take"], None)
    if chapters:
        c["chapters"] = [{"title": x["title"], "take": episode["parts"][x["part"] - 1]["take"], "at": x["at"]} for x in episode["chapters"] or []]
