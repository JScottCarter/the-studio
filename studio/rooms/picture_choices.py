"""The pictures a person chose for one finished video, without a window. SPDX-License-Identifier: GPL-3.0-or-later

docs/PICTURES_AND_MUSIC.md has the files: broll/broll.json (what was found, read here) and broll/approved.json (the
choices, written here and nowhere else). Every file is read as if it could be damaged: the engine, an older Studio or
a person may have written it, and what a library said is text to show, never something to follow.
"""
import copy
import hashlib
import json
import math
import os
import re
import shutil
import time
from dataclasses import dataclass

from studio.core import atomic, paths
from studio.project import states

LIBRARIES = (("commons", "Wikimedia Commons"), ("loc", "Library of Congress"), ("nasa", "NASA"))
LIBRARY_NAMES = dict(LIBRARIES, own="Your own file")
LAYOUTS = (("circle", "You in a circle"), ("full", "Picture only"), ("corner", "Picture in a corner"))
MOTIONS = (("in", "Moves closer"), ("out", "Moves wider"), ("still", "Stands still"))
OWN_ANSWERS = (("own", "I made it"), ("free", "It is free to use"), ("permission", "I have permission"))
PICTURE_FILES = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")
LEAST = 1.0                     # seconds a picture must stay
NEAR = 0.05                     # two times this close are the same moment
MOST_WORDS = 4                  # searches the job takes at once
SHARE_ALIKE = ("Share-alike means the maker asks that work made with the picture is shared under the same free license. "
               "That can mean your whole video.")


class NotSaved(Exception):
    """One plain sentence for the person."""


# ---------------------------------------------------------------- small readers
def number(v):
    return float(v) if type(v) in (int, float) and math.isfinite(v) else None


def text(v, most=400):
    return " ".join(str(v).split())[:most] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def _dicts(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _read(path):
    try:
        got = atomic.read_json(path, None)
    except (OSError, ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


def inside(folder, rel):
    """The file `rel` names inside `folder`, or None when it is not a plain path that stays in there."""
    rel = rel.replace("\\", "/") if isinstance(rel, str) else ""
    parts = rel.split("/")
    if not rel or "\0" in rel or ":" in rel or any(p in ("", ".", "..") for p in parts): return None
    path = os.path.join(folder, *parts)
    root = os.path.realpath(folder)
    return path if os.path.realpath(path).startswith(root + os.sep) else None


def clock(seconds):
    seconds = int(max(0, seconds) + 1e-6)
    return "%d:%02d" % (seconds // 60, seconds % 60)


def span(t0, t1):
    return "%s to %s" % (clock(t0), clock(t1))


def long_words(seconds):
    n = round(seconds, 1)
    n = int(n) if n == int(n) or n >= 10 else n
    return "%s second%s" % (n, "" if n == 1 else "s")


# ---------------------------------------------------------------- the talk
@dataclass(frozen=True)
class Line:
    t0: float
    t1: float
    text: str


@dataclass(frozen=True)
class Piece:
    """A stretch of the recording as it lies in the video. `kind` "take", or "pick" for a pickup with times of its own."""
    kind: str
    start: float
    end: float
    at: float


def account(edit, video):
    """The edit's own description of this video, or {}."""
    return _read(os.path.join(edit, "_build", video + "_segs.json"))


def _srt(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f: whole = f.read()
    except OSError:
        return []
    out = []
    for block in re.split(r"\r?\n[ \t]*\r?\n", whole.strip()):
        rows = block.strip().splitlines()
        at = next((i for i, r in enumerate(rows[:2]) if "-->" in r), None)
        times = re.findall(r"(\d+):(\d+):(\d+)[,.](\d+)", rows[at]) if at is not None else []
        if len(times) != 2: continue
        t0, t1 = [int(h) * 3600 + int(m) * 60 + int(s) + float("0." + f) for h, m, s, f in times]
        out.append((t0, t1, " ".join(rows[at + 1:])))
    return out


def caption_lines(edit, video, desc=None):
    """The talk as its caption lines, in order: from the description, else from the .srt beside a video of the edit."""
    desc = account(edit, video) if desc is None else desc
    caps = desc.get("captions") if isinstance(desc.get("captions"), dict) else {}
    rows = [(c.get("t0"), c.get("t1"), " ".join(text(x) for x in c["lines"]))
            for c in _dicts(caps.get("cues")) if isinstance(c.get("lines"), list)]
    if not rows:
        rows = _srt(os.path.join(edit, video + ".srt"))
    if not rows and video.endswith("_9x16"):
        rows = _srt(os.path.join(edit, video[:-4] + "16x9.srt"))
    out, last = [], 0.0
    for t0, t1, words in sorted((r for r in rows if number(r[0]) is not None and number(r[1]) is not None), key=lambda r: r[0]):
        t0, words = max(float(t0), last), text(re.sub(r"<[^>]*>", "", words))
        if words and t1 - t0 > 0.01:
            out.append(Line(t0, float(t1), words)); last = float(t1)
    return out


def pieces(desc):
    """The description's sound pieces, or [] when they are missing or damaged."""
    try:
        from studio.jobs import timeline            # the shared reader; not there in every version of the Studio
        return [Piece(p.kind, p.start, p.end, p.at) for p in timeline.parse(desc).pieces]
    except (ImportError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        pass                                        # an older edit says less, but its sound pieces are enough here
    out, at = [], 0.0
    for s in desc.get("segs") if isinstance(desc.get("segs"), list) else []:
        if not isinstance(s, list) or len(s) < 3 or s[0] not in ("take", "pick"): return []
        a, b = number(s[1]), number(s[2])
        if a is None or b is None or b <= a: return []
        given = number(s[5]) if len(s) > 5 else None
        out.append(Piece(s[0], a, b, at if given is None else given))
        at = out[-1].at + b - a
    return out


def end_of(lines, found):
    """Where the video ends, as far as its account says."""
    return max([x.t1 for x in lines] + [p.at + p.end - p.start for p in found], default=0.0)


def to_take(found, t, end=False):
    """Edit second -> second of the recording, or None in a pickup. An end belongs to the piece it closes."""
    for p in found:
        stop = p.at + p.end - p.start
        if (p.at < t <= stop + 1e-6) if end else (p.at - 1e-6 <= t < stop):
            return round(p.start + t - p.at, 3) if p.kind == "take" else None
    return None


def place(found, take0, take1):
    """Where these seconds of the recording are in the video: (t0, t1), or None when under half of them or under a
    second is left, or when something else now stands between them."""
    kept = []
    for p in found:
        a, b = max(p.start, take0), min(p.end, take1)
        if p.kind == "take" and b - a > 0.02: kept.append((p.at + a - p.start, p.at + b - p.start))
    if not kept: return None
    left = sum(b - a for a, b in kept)
    t0, t1 = kept[0][0], kept[-1][1]
    if left < max(LEAST, (take1 - take0) / 2) or t1 - t0 > left + 0.1: return None
    return round(t0, 3), round(t1, 3)


# ---------------------------------------------------------------- words to start a search with
_SMALL = {"of", "the", "de", "du", "des", "da", "di", "la", "le", "van", "von", "der", "den", "del", "and"}
_TITLES = {"mr", "mrs", "ms", "dr", "st", "sr", "jr", "prof", "gen", "col", "capt", "lt", "sgt", "rev", "gov", "sen", "no", "vs"}
_NOT_NAMES = set("""i i'm i'll i've i'd a an the and but or so if when while then there here this that these those it its he she we they
you who what where why how which my our your his her their in on at by for from to of with as is are was were be do does did not
no yes well now today just let can could will would should may might must have has had after before because once every all some any
one two three four five six seven eight nine ten first second third next last ok okay hello hi hey thanks thank god
monday tuesday wednesday thursday friday saturday sunday january february march april june july august september october november
december""".split())
_MONTHS = set("january february march april may june july august september october november december".split())
_BEFORE_YEAR = _MONTHS | set("in since by from until till before after around about during of to and through between early late mid year circa".split())
_VERBS_IN_S = {"was", "is", "as", "has", "this", "his", "its", "us"}
_WORD = re.compile(r"\w+(?:[.'’\-]\w+)*", re.UNICODE)


def _tokens(words):
    """[(word, starts a sentence, joined to the word before)]"""
    out, end, start = [], 0, True
    for m in _WORD.finditer(words):
        between = words[end:m.start()]
        if out:
            last = out[-1][0].lower()
            abbreviated = between.startswith(".") and (last in _TITLES or re.fullmatch(r"[^\W\d_]", out[-1][0]) and out[-1][0].isupper())        # "Dr. Smith", "Ulysses S. Grant"
            start = bool(re.search(r"[.!?…:]", between)) and not abbreviated
            close = not between.strip() or (abbreviated and between.strip() == ".")
        else:
            close = False
        out.append((m.group(), start, close)); end = m.end()
    return out


def starters(lines, first, last, reach=2, most=8):
    """Names, places and years said in the lines `first` to `last`, then in the few lines around them."""
    if not lines or not 0 <= first <= last < len(lines): return []
    whole = " ".join(x.text for x in lines)
    seen = [t[0] for t in _tokens(whole)]
    letters = [x for x in seen if x[0].isalpha() and len(x) > 1]
    shouting = letters and sum(x.isupper() for x in letters) > 0.6 * len(letters)      # captions all in capitals tell nothing
    small = {x for x in seen if x.islower()}
    # Captions without full stops: any line may be the start of a sentence, so its capital tells nothing.
    between = " " if 40 * len(re.findall(r"[.!?…]", whole)) >= len(seen) else ". "

    def among(a, b):
        ends = a == 0 or re.search(r"[.!?…][\"”']?\s*$", lines[a - 1].text)
        tokens = _tokens(between.join(x.text for x in lines[a:b + 1]))
        if tokens and not ends and between == " ": tokens[0] = (tokens[0][0], False, False)
        found, i = [], 0
        while i < len(tokens):
            word, start, _ = tokens[i]
            year = _year(tokens, i)
            if year: found.append(year); i += 1; continue
            if shouting or not _named(word) or (start and not _is_name_at_start(tokens, i, small)): i += 1; continue
            run, j = [word], i + 1
            while j < len(tokens):
                hop, k = [], j
                while k < len(tokens) and tokens[k][2] and tokens[k][0].lower() in _SMALL - {"and"} and tokens[k][0].islower() and k - j < 2:
                    hop.append(tokens[k][0]); k += 1
                joined = k < len(tokens) and tokens[k][2] and (_named(tokens[k][0]) or re.fullmatch(r"[A-Z]", tokens[k][0]) and tokens[k][0] not in "AI"
                                                               or not hop and re.fullmatch(r"\d{1,3}", tokens[k][0]))
                if joined: run += hop + [tokens[k][0]]; j = k + 1
                else: break
            found.append(re.sub(r"['’]s$", "", " ".join(run))); i = j
        return found

    a, b = max(0, first - reach), min(len(lines) - 1, last + reach)
    out = []
    for word in among(first, last) + among(a, b):
        if any(word == o or re.search(r"(?<!\w)%s(?!\w)" % re.escape(word), o) for o in out): continue
        out = [o for o in out if not re.search(r"(?<!\w)%s(?!\w)" % re.escape(o), word)] + [word]
    return out[:most]


def _named(word):
    bare = re.sub(r"['’]\w{1,2}$", "", word)
    return len(bare) > 1 and bare[0].isupper() and bare.lower() not in _NOT_NAMES and word.lower().replace("’", "'") not in _NOT_NAMES


def _is_name_at_start(tokens, i, small):
    """The first word of a sentence has a capital anyway. It is a name when another one follows ("Abraham Lincoln
    wrote") or when the talk says it with a capital elsewhere."""
    word = tokens[i][0]
    if word.lower() in small: return False
    follows = i + 1 < len(tokens) and tokens[i + 1][2] and not tokens[i + 1][1] and _named(tokens[i + 1][0])
    return follows or any(t == word and not s for t, s, _ in tokens) or (word.isupper() and len(word) > 1)


def _year(tokens, i):
    word = tokens[i][0]
    if re.fullmatch(r"1[0-9]\d0s|20[0-2]0s", word): return word
    if not re.fullmatch(r"1[0-9]\d\d|20\d\d", word): return None
    before = tokens[i - 1][0].lower() if i else ""
    after = tokens[i + 1] if i + 1 < len(tokens) else None
    counted = after and after[2] and after[0].islower() and after[0].endswith("s") and after[0] not in _VERBS_IN_S
    if counted or (after and after[2] and after[0].lower() in ("people", "men", "women", "feet", "percent", "million", "thousand")): return None
    return word if before in _BEFORE_YEAR or (tokens[i][1] and i + 1 < len(tokens)) or not after or not after[2] else None


def split_words(typed):
    """The searches in the search field: one, or a few with commas between them."""
    out = []
    for part in re.split(r"[,;\n]", typed or ""):
        part = text(part, 120)
        if part and part.lower() not in [o.lower() for o in out]: out.append(part)
    return out


# ---------------------------------------------------------------- licences and candidates
def licences(path=None):
    """{id: entry} of the exact list the engine works with, or {} when it is not there."""
    path = path or os.path.join(paths.engines_dir(), "media_licences.json")
    return {x["id"]: x for x in _dicts(_read(path).get("licences")) if isinstance(x.get("id"), str) and x["id"]}


def licence_words(c, known=None):
    """(what it means for the person, its name)"""
    entry = (known or {}).get(c.get("licence")) or {}
    name = text(c.get("licence_name") or entry.get("name") or c.get("licence"), 80) or "License not stated"
    if c.get("source") == "own":
        return {"own": "You made it", "permission": "You have permission"}.get(c.get("licence"), "Free to use, as you said"), name
    if entry.get("share_alike") or "sa" in re.split(r"[-_ ]", str(c.get("licence") or "").lower()):
        return "Free to use with a credit line, share-alike", name
    if c.get("credit_needed") or entry.get("credit"): return "Free to use with a credit line", name
    if c.get("source") == "nasa": return "Free to use, name NASA as the source", name
    return "Free to use, no credit needed", name


def candidate(c):
    """A picture from a file, checked, or None. What is not known is left as it is: the engine gets it back whole."""
    if not isinstance(c, dict) or not re.fullmatch(r"\w{1,120}", str(c.get("id") or ""), re.ASCII): return None
    if not isinstance(c.get("source"), str) or c["source"] not in LIBRARY_NAMES: return None
    c = copy.deepcopy(c)
    if not isinstance(c.get("licence"), str): c["licence"] = ""                # not stated, so not usable
    c["title"], c["by"] = text(c.get("title")) or "Untitled", text(c.get("by"), 200)
    page = c.get("page")
    c["page"] = page if isinstance(page, str) and page.startswith("https://") and len(page) < 2000 else ""
    c["warnings"] = [text(x) for x in c["warnings"] if text(x)] if isinstance(c.get("warnings"), list) else []
    return c


def picture_file(edit, c):
    """The picture on this computer to show for this candidate, or None."""
    folder = os.path.join(edit, "broll")
    for rel in ((c.get("local"), c.get("thumb_file")) if c.get("source") == "own" else (c.get("thumb_file"),)):
        path = inside(folder, rel)
        if path and os.path.isfile(path): return path
    return None


def not_usable(c, known):
    """Why this candidate may not be used, or "". The engine reads the licence again at the download."""
    entry = known.get(c.get("licence"))
    if known and c.get("source") != "own" and (entry is None or not entry.get("pictures")):
        return "The license of this picture is not on the Studio's list, so it is not used."
    return ""


def found(edit):
    """broll.json: (moments in order, was it an old file). A moment without good times is left out."""
    data = _read(os.path.join(edit, "broll", "broll.json"))
    old, out = bool(data) and data.get("version") != 2, []
    for m in _dicts(data.get("moments")):
        t0, t1 = number(m.get("t0")), number(m.get("t1"))
        if t0 is None or t1 is None or not 0 <= t0 < t1: continue
        listed = lambda key: [text(x, 120) for x in m[key] if text(x)] if isinstance(m.get(key), list) else []
        out.append({"t0": t0, "t1": t1, "line": text(m.get("line")), "show": text(m.get("show")), "queries": listed("queries")[:MOST_WORDS],
                    "libraries": [x for x in listed("libraries") if x in dict(LIBRARIES)], "problems": listed("problems"), "notes": listed("notes"),
                    "candidates": [] if old else [c for c in map(candidate, _dicts(m.get("candidates"))) if c]})
    return sorted(out, key=lambda m: m["t0"]), old


def same_moment(a, t0, t1):
    return abs(a["t0"] - t0) <= NEAR and abs(a["t1"] - t1) <= NEAR


# ---------------------------------------------------------------- an own picture
def own_picture(edit, source, size, answer, by="", credit="", licence=None):
    """Copy a picture of the person's own into broll/own/ and describe it. `answer` is a key of OWN_ANSWERS."""
    ext = os.path.splitext(source)[1].lower()
    if ext not in PICTURE_FILES: raise NotSaved("Pick a picture that ends in .jpg, .png, .webp or .tif.")
    if answer not in dict(OWN_ANSWERS): raise NotSaved("Say first how you may use this picture.")
    if answer == "free" and not licence: raise NotSaved("Pick the license of this picture first.")
    by, credit = text(by, 200), text(credit, 400)
    if not by and (answer == "permission" or (licence or {}).get("credit")): raise NotSaved("Say who made this picture.")
    try:
        with open(source, "rb") as f: name = "own_" + hashlib.file_digest(f, "sha256").hexdigest()[:16]
        folder = paths.ensure(os.path.join(edit, "broll", "own"))
        target = os.path.join(folder, name + ext)
        if not os.path.isfile(target): atomic.copy_file(source, target)
    except OSError as e:
        raise NotSaved("This picture could not be copied. %s." % (e.strerror or "The file could not be read")) from None
    entry = licence or {}
    names = {"own": "My own work", "permission": "Used with permission"}
    return {"id": name, "source": "own", "title": text(os.path.splitext(os.path.basename(source))[0], 140) or "My picture", "page": "",
            "thumb_file": None, "file": None, "asset": None, "local": "own/" + name + ext, "w": size[0], "h": size[1],
            "licence": entry.get("id") or answer, "licence_name": entry.get("name") or names.get(answer, ""), "licence_url": entry.get("url") or "",
            "by": by, "credit": credit, "credit_needed": bool(credit or entry.get("credit")), "warnings": [], "query": "",
            "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "evidence": {"answer": dict(OWN_ANSWERS)[answer], "credit": credit}}


# ---------------------------------------------------------------- the choices
class Choices:
    """approved.json of one edit. Each change is written at once; a change that cannot be written raises NotSaved and
    stays in memory, so nothing the person did is lost while the window is open."""

    def __init__(self, edit, video):
        self.edit, self.video = edit, video
        self.file = os.path.join(edit, "broll", "approved.json")
        self.corner, self.approved, self.removed, self.notes = "right", [], [], []
        self.saved, self._keep_old = True, False
        self._load()

    def _load(self):
        data, came = atomic.read_json_or_bak(self.file, None)
        there = os.path.isfile(self.file)
        if not isinstance(data, dict):
            self._keep_old = there
            if there: self.notes.append("The pictures chosen before could not be read. The file is kept, and you can choose again.")
            return
        if came == "bak": self.notes.append("The last choice could not be read, so the choices before it are shown.")
        if data.get("corner") in ("right", "left"): self.corner = data["corner"]
        rows, lost = _dicts(data.get("approved")), 0
        if data.get("version") != 2:
            self._keep_old = there
            if rows: self.notes.append("%s chosen with an older or a newer Studio. The licenses were not kept in a way this one can check, so please "
                                       "search for them again." % ("1 picture was" if len(rows) == 1 else "%d pictures were" % len(rows)))
            return
        for row in sorted(rows, key=lambda r: number(r.get("t0")) or 0):
            t0, t1, c = number(row.get("t0")), number(row.get("t1")), candidate(row.get("candidate"))
            if c is None or t0 is None or t1 is None or t0 < 0 or t1 - t0 < LEAST - NEAR or self.clash(t0, t1): lost += 1; continue
            focus = row.get("focus") if isinstance(row.get("focus"), list) and len(row["focus"]) == 2 else [None, None]
            self.approved.append(dict(row, t0=t0, t1=t1, take0=number(row.get("take0")), take1=number(row.get("take1")), line=text(row.get("line")),
                                      layout=row.get("layout") if row.get("layout") in list(dict(LAYOUTS)) else "circle",
                                      motion=row.get("motion") if row.get("motion") in list(dict(MOTIONS)) else "in",
                                      focus=[min(1.0, max(0.0, v)) if (v := number(f)) is not None else 0.5 for f in focus], candidate=c))
        if lost:
            self._keep_old = there
            self.notes.append("%s could not be read and %s left out. The old file is kept." % (("1 choice", "was") if lost == 1 else ("%d choices" % lost, "were")))

    def save(self):
        self.approved.sort(key=lambda a: a["t0"])
        self.saved = False
        try:
            paths.ensure(os.path.dirname(self.file))
            if self._keep_old:
                n = 1
                while os.path.exists(old := os.path.join(os.path.dirname(self.file), "approved_old_%d.json" % n)): n += 1
                if os.path.isfile(self.file): shutil.copyfile(self.file, old)
                self._keep_old = False
            atomic.write_json(self.file, {"version": 2, "video": self.video, "corner": self.corner, "approved": self.approved})
        except OSError as e:
            raise NotSaved("Your choice could not be saved. %s. It is kept while this page is open." % (e.strerror or "The disk refused")) from None
        self.saved = True

    # ---- finding
    def clash(self, t0, t1, but=None):
        """The chosen picture that is on screen somewhere between these times."""
        return next((a for a in self.approved if a is not but and a["t0"] < t1 - 1e-3 and t0 < a["t1"] - 1e-3), None)

    def at(self, t0, t1):
        return next((a for a in self.approved if same_moment(a, t0, t1)), None)

    # ---- changing
    def add(self, t0, t1, line, c, take=(None, None), **look):
        """Put a picture on a moment. At a moment that has one it takes its place and keeps how it is shown."""
        if t1 - t0 < LEAST - 1e-6: raise NotSaved("A picture needs at least 1 second. Choose one more line.")
        old = self.at(t0, t1)
        other = self.clash(t0, t1, but=old)
        if other: raise NotSaved("There is already a picture at %s. Choose other lines, or remove that one first." % span(other["t0"], other["t1"]))
        row = {"t0": round(t0, 3), "t1": round(t1, 3), "take0": take[0], "take1": take[1], "line": text(line),
               "layout": (old or {}).get("layout", "circle"), "motion": (old or {}).get("motion", "in"), "focus": [0.5, 0.5], "candidate": copy.deepcopy(c)}
        if (old or {}).get("seconds_set"): row["seconds_set"] = True
        row.update(look)
        if old: self.approved.remove(old)
        self.approved.append(row)
        self.save()
        return row

    def change(self, row, **what):
        row.update(what); self.save()

    def set_corner(self, side):
        self.corner = side; self.save()

    def remove(self, row):
        if row in self.approved:
            self.approved.remove(row); self.removed.append(row); self.save()

    def put_back(self):
        """The picture removed last, on its moment again."""
        if not self.removed: return None
        row = self.removed[-1]
        other = self.clash(row["t0"], row["t1"])
        if other: raise NotSaved("There is another picture at %s now. Remove it first." % span(other["t0"], other["t1"]))
        self.removed.pop(); self.approved.append(row); self.save()
        return row

    # ---- longer and shorter, by whole caption lines
    def moved(self, row, lines, edge, way):
        """The new (t0, t1) when `edge` ("start" or "end") goes one line "earlier" or "later", or None when it cannot."""
        here = [i for i, x in enumerate(lines) if x.t0 < row["t1"] - NEAR and x.t1 > row["t0"] + NEAR]
        t0, t1 = row["t0"], row["t1"]
        if not here: return None
        a, b = here[0], here[-1]
        if edge == "start":
            i = a - 1 if way == "earlier" and lines[a].t0 >= t0 - NEAR else a if way == "earlier" else a + 1
            if not 0 <= i <= b: return None
            t0 = lines[i].t0
        else:
            i = b + 1 if way == "later" and lines[b].t1 <= t1 + NEAR else b if way == "later" else b - 1
            if not a <= i < len(lines): return None
            t1 = lines[i].t1
        if t1 - t0 < LEAST - 1e-6 or self.clash(t0, t1, but=row): return None
        return t0, t1

    # ---- longer and shorter, by seconds
    def room(self, row, end):
        """(the last second this picture can stay to, the picture that is in the way or None). `end`: the video's end."""
        after = min((a for a in self.approved if a is not row and a["t0"] >= row["t0"]), key=lambda a: a["t0"], default=None)
        return (after["t0"], after) if after and after["t0"] < end else (max(end, row["t1"]), None)

    # ---- before the video is made
    def downloads(self):
        """What the button will fetch, in words."""
        counts = {}
        for a in self.approved:
            c = a["candidate"]
            if c["source"] != "own": counts.setdefault(c["source"], set()).add(c["id"])
        own = len({a["candidate"]["id"] for a in self.approved if a["candidate"]["source"] == "own"})
        n = sum(map(len, counts.values()))
        if not self.approved: return "Choose at least one picture first."
        names = [(len(counts[k]), ("the " if k == "loc" else "") + name) for k, name in LIBRARIES if k in counts]
        if not n: words = "Nothing will be downloaded."
        elif len(names) == 1: words = "%d picture%s will be downloaded from %s." % (n, "" if n == 1 else "s", names[0][1])
        else: words = "%d pictures will be downloaded: %s." % (n, _listed(["%d from %s" % x for x in names]))
        return words + (" %d of your own %s already here." % (own, "is" if own == 1 else "are") if own else "")


def _listed(items):
    return items[0] if len(items) < 2 else ", ".join(items[:-1]) + " and " + items[-1]


# ---------------------------------------------------------------- from another version
def video_of(entry):
    """(name without .mp4, shape) of the video the choices are made on: the wide one when there is one."""
    videos = entry.get("videos") or {}
    for shape in ("16x9", "9x16"):
        file = (videos.get(shape) or {}).get("file")
        if file: return os.path.splitext(os.path.basename(file))[0], shape
    return None, None


def _recording(entry):
    return os.path.splitext(os.path.basename(str(entry.get("take") or "").replace("\\", "/")))[0]


def versions_with_pictures(project, folder):
    """The other versions of this video that have chosen pictures, newest first."""
    out = []
    for e in reversed(project.edits()):
        if e.get("folder") in (None, folder) or not e.get("videos") or e.get("status") not in states.KEEPABLE: continue
        video, _ = video_of(e)
        if video and Choices(project.path(e["folder"]), video).approved: out.append(e)
    return out


def downloaded(edit, c):
    """Where broll_apply.py keeps the original of a library's picture."""
    return os.path.join(edit, "broll", "media", re.sub(r"[^A-Za-z0-9_]", "", str(c.get("id") or ""))[:80] + ".bin")


def is_here(edit, c):
    """Can it be laid without asking its library? As picture_file of broll_apply.py decides."""
    if c["source"] == "own": return True
    file = downloaded(edit, c); page = _read(file[:-4] + ".json")
    return os.path.isfile(file) and os.path.getsize(file) > 0 and page.get("id") == c["id"] and page.get("licence") == c["licence"] and str(page.get("checked")) >= str(c.get("checked") or "")


def bring_over(choices, project, source, told=None):
    """Lay the pictures of another version on this one, by the second of the recording they were on.
    -> (how many were placed, [one sentence for each that was not]). `told`: a list that gets a sentence for each picture
    that is shorter now, and one for those that moved."""
    here = next((e for e in project.edits() if project.path(e["folder"]) == choices.edit), {})
    video, _ = video_of(source)
    base = project.path(source["folder"])
    theirs, their_pieces = Choices(base, video), pieces(account(base, video))
    ours = pieces(account(choices.edit, choices.video))
    same = _recording(source) == _recording(here)
    lines = caption_lines(choices.edit, choices.video)
    placed, left, moved, end = [], [], [], end_of(lines, ours)

    def stretch(row):
        take0, take1 = row["take0"], row["take1"]
        if take0 is None or take1 is None: take0, take1 = to_take(their_pieces, row["t0"]), to_take(their_pieces, row["t1"], end=True)
        if row.get("seconds_set") and take0 is not None and (take1 is None or take1 <= take0): take1 = take0 + LEAST          # it ends in a pickup: its start is enough
        return take0, take1
    starts_at = [spot[0] for r in theirs.approved if same and None not in stretch(r) and (spot := place(ours, *stretch(r)))]
    for row in theirs.approved:
        c, why = row["candidate"], None
        take0, take1 = stretch(row)
        spot = None
        if not same: why = "that version was made from another recording"
        elif not ours: why = "this version does not say which parts of the recording are in it"
        elif take0 is None or take1 is None or take1 <= take0: why = "its place in the recording is not known"
        else:
            spot = place(ours, take0, take1)
            if spot is None: why = "that part of the recording is not in this version"
        if spot:
            starts, ends = [x.t0 for x in lines], [x.t1 for x in lines]
            near = lambda t, edges: min((e for e in edges if abs(e - t) <= 0.35), key=lambda e: abs(e - t), default=t)
            first = near(spot[0], starts)
            if row.get("seconds_set"):                         # the person chose the seconds: they stay, up to the next picture
                stop = min([t for t in starts_at + [a["t0"] for a in choices.approved] if t > spot[0] + NEAR] + [end])
                spot = first, min(first + row["t1"] - row["t0"], stop)
            else: spot = first, near(spot[1], ends)
            if spot[1] - spot[0] < LEAST: why = "less than a second is left for it"
            elif choices.clash(*spot): why = "there is already a picture there"
        if not why:
            try:
                _bring_files(base, choices.edit, c)
            except OSError:
                why = "its file could not be copied"
        if why:
            left.append('"%s" (%s): %s.' % (c["title"], span(row["t0"], row["t1"]), why)); continue
        words = " ".join(x.text for x in lines if x.t0 < spot[1] - NEAR and x.t1 > spot[0] + NEAR) or row["line"]
        new = dict(copy.deepcopy(row), t0=round(spot[0], 3), t1=round(spot[1], 3), take0=to_take(ours, spot[0]), take1=to_take(ours, spot[1], end=True), line=words)
        choices.approved.append(new); placed.append(new)
        was, now = row["t1"] - row["t0"], spot[1] - spot[0]
        if told is not None and was - now > 0.3: told.append('"%s" is shorter now, %s and not %s, because of a cut.' % (c["title"], long_words(now), long_words(was)))
        elif told is not None and abs(spot[0] - row["t0"]) >= 1: moved.append('"%s" to %s' % (c["title"], clock(spot[0])))
    if placed:
        if len(placed) == len(choices.approved): choices.corner = theirs.corner
        choices.save()
    if moved: told.append("Moved along with your words: %s." % ", ".join(moved))
    return len(placed), left


def _bring_files(old, new, c):
    for key in ("local", "thumb_file"):
        source, target = inside(os.path.join(old, "broll"), c.get(key)), inside(os.path.join(new, "broll"), c.get(key))
        if not source or not os.path.isfile(source):
            if key == "local" and c["source"] == "own": raise OSError("missing")
            continue
        if target and not os.path.isfile(target):
            paths.ensure(os.path.dirname(target)); atomic.copy_file(source, target)
    if c["source"] == "own": return
    source, target = downloaded(old, c), downloaded(new, c)          # then the library need not be asked for it again
    for source, target in ((source[:-4] + ".json", target[:-4] + ".json"), (source, target)):
        if os.path.isfile(source) and not os.path.isfile(target):
            try:
                paths.ensure(os.path.dirname(target))
                if source.endswith(".json"): atomic.copy_file(source, target); continue
                os.link(source, target)                         # no second copy of a large file; it is only ever replaced, never written into
            except OSError:
                try: atomic.copy_file(source, target)
                except OSError: pass                             # it is only fetched again, when the person makes the video
