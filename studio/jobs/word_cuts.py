"""A finished edit seen as words: what is in it, what was cut, and where a cut on chosen words falls.
SPDX-License-Identifier: GPL-3.0-or-later

Reads words.json of version 1 and 2 (docs/EDIT_DESCRIPTION.md). Writes nothing. All times are take seconds. What cannot be
done raises Refused; its text is for the person. An edge nobody measured is never called safe: the person listens first.
"""
from dataclasses import dataclass, field
import difflib
import json
import math
from pathlib import Path
import re
from typing import NamedTuple

from . import timeline

GAP = .1                                    # a shorter silence can be the closed mouth inside a word
AWAY = .04                                  # a cut stays this far from the sound of the words that remain
SURE = .6
LINES, LETTERS = 2, 46
PAUSE = "\u2026"


class Refused(ValueError):
    """This cut cannot be made. str() is the sentence for the person."""


@dataclass
class Row:
    index: int
    text: str
    t0: float
    t1: float
    state: str = "kept"                     # "kept", "cut" or "pause cut" (a pause that was shortened, not a word)
    sure: float | None = None               # None: nobody measured it
    cut_ok: bool | None = None
    edges: tuple = (None, None)             # may a cut fall just before it, and just after it?
    source: str | None = None               # "extra": the recogniser heard it and no caption has it
    ready: bool = False                     # its times are already points to cut at (a line said twice, a line cut out)


@dataclass
class Words:
    rows: list
    cuts: list = field(default_factory=list)          # [t0, t1, why] in the plan of this edit
    said_twice: list = field(default_factory=list)
    measured: bool = False
    note: str = ""
    start: float = 0.0
    end: float = math.inf
    pickups: list = field(default_factory=list)       # [t0, t1] of lines that were read again
    folder: Path | None = None
    stem: str = ""


class Cut(NamedTuple):
    t0: float
    t1: float
    text: str                               # exactly what goes
    safe: bool
    why: str                                # why to listen first, or ""


def _key(text):
    return re.sub(r"[^\w]", "", text.casefold().replace("_", ""))


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _span(t0, t1):
    return type(t0) in (int, float) and type(t1) in (int, float) and math.isfinite(t0) and math.isfinite(t1) and t1 >= t0


def _voiced(row):
    """The part that is surely the word: a rough time can run on over a pause. The same rule as the engine's captions."""
    return row.t0, row.t1 if row.source == "aligned" else max(min(row.t1, row.t0 + .7), row.t0 + .05)


def _inside(row, t0, t1):
    a, b = _voiced(row)
    return min(b, t1) - max(a, t0) > .5 * (b - a)


def load(edit_folder, take_stem):
    """The words of this edit, in the order they were spoken. Raises OSError or ValueError when they cannot be read."""
    folder = Path(edit_folder)
    data = _read(folder / "_build" / take_stem / "words.json")
    if not isinstance(data, dict) or not isinstance(data.get("words"), list):
        raise ValueError("The words of this edit cannot be read.")
    new = data.get("version", 1) >= 2
    rows = []
    for w in data["words"]:
        if not isinstance(w, dict) or not isinstance(w.get("w"), str) or not _span(w.get("t0"), w.get("t1")):
            raise ValueError("The words of this edit cannot be read.")
        ok = w.get("cut_ok") if new else None
        edges = tuple(w["edge_ok"]) if new and isinstance(w.get("edge_ok"), list) and len(w["edge_ok"]) == 2 else (ok, ok)
        rows.append(Row(0, w["w"], float(w["t0"]), float(w["t1"]), sure=w.get("sure"), cut_ok=ok, edges=edges, source=w.get("from")))
    words = Words(rows, folder=folder, stem=take_stem, measured=any(r.source == "aligned" for r in rows),
                  note=str(data.get("timing_note") or "") if new else "This video was made by an older Studio, which did not measure its words.")
    try:
        plan = _read(folder / (take_stem + "_edit.json"))
        why = plan.get("cut_why") or []
        words.cuts = [[float(c[0]), float(c[1]), why[i] if i < len(why) else "asked"] for i, c in enumerate(plan.get("cuts") or [])]
        words.pickups = [[float(p["t0"]), float(p["t1"])] for p in plan.get("pickups") or []]
        words.start, words.end = float(plan["start"]), float(plan["end"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
        words.cuts, words.pickups, words.start, words.end = [], [], 0.0, math.inf      # the words alone are enough to look at

    def gone(r):
        return not r.t0 < words.end or r.t1 <= words.start or any(k not in ("pause", "pickup") and _inside(r, a, b) for a, b, k in words.cuts)
    for r in rows:
        if gone(r):
            r.state = "cut"
    restarts = [r for r in data.get("restarts") or [] if isinstance(r, list) and len(r) >= 3 and _span(r[0], r[1])]
    words.said_twice = [r for r in data.get("repeats") or [] if isinstance(r, dict) and _span(r.get("t0"), r.get("t1"))]
    for a, b, text in (r[:3] for r in restarts):
        if not any(abs(r["t0"] - a) < .05 for r in words.said_twice):
            words.said_twice.append({"t0": a, "t1": b, "text": text, "kind": "restart", "sure": None})
    words.said_twice.sort(key=lambda r: r["t0"])
    # What is said once in the script and twice in the recording has one row so far. The other try is shown as well.
    for r in words.said_twice:
        if not any(r["t0"] <= (w.t0 + w.t1) / 2 < r["t1"] for w in rows):
            hit = next((c for c in words.cuts if min(c[1], r["t1"]) - max(c[0], r["t0"]) > .5 * (r["t1"] - r["t0"])), None)
            ok = bool(r.get("cut_ok")) if new and "cut_ok" in r else None
            rows.append(Row(0, str(r.get("text") or PAUSE), *(hit[:2] if hit else (r["t0"], r["t1"])), "cut" if hit else "kept",
                            r.get("sure"), ok, (ok, ok), None, True))
    for r in _extras(data, rows):
        r.state = "cut" if gone(r) else "kept"
        rows.append(r)
    for a, b, k in words.cuts:
        if k == "pause":
            rows.append(Row(0, PAUSE, a, b, "pause cut", ready=True))
    rows.sort(key=lambda r: (r.t0, r.t1))
    for i, r in enumerate(rows):
        r.index = i
    return words


def _extras(data, rows):
    """What the recogniser heard and no caption has (an aside, a word added to the script), so no cut takes it out unseen"""
    heard = [h for h in data.get("heard") or [] if isinstance(h, list) and len(h) >= 3 and isinstance(h[0], str) and _span(*h[1:3]) and _key(h[0])]
    same = difflib.SequenceMatcher(None, [_key(w["w"]) for w in data["words"]], [_key(h[0]) for h in heard], autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in same.get_opcodes():
        if op == "insert" or op == "replace" and j2 - j1 > i2 - i1 + 2:            # the engine's own rule: fewer is another spelling
            out += [Row(0, h[0], float(h[1]), float(h[2]), sure=0.0, cut_ok=False, edges=(False, False), source="extra")
                    for h in heard[j1:j2] if h[2] > h[1] and not any(r.t0 <= (h[1] + h[2]) / 2 < r.t1 for r in rows)]
    return out


def _side(words, word, other, end, left):
    """(where the cut falls beside `word`, was it measured, why not). `other`: the word next to it that remains, or None."""
    edge = 0 if left else 1
    if word.ready:
        return (word.t0 if left else word.t1), bool(word.edges[edge]), "The place between these words was not found for certain."
    if other is None:                       # the first or last word: up to where the video starts or ends
        near, ok = end, True
    elif other.ready or other.state == "cut":
        # Beside something that is out already: no sliver may stay between the two cuts.
        near = other.t1 if left else other.t0
        hit = next((c for c in words.cuts if other.state == "cut" and c[0] <= (other.t0 + other.t1) / 2 <= c[1]), None)
        if hit:
            near = hit[1] if left else hit[0]
        gap = word.t0 - near if left else near - word.t1
        if gap >= -.02 or other.ready:
            return near, bool(word.edges[edge] and (hit or other.cut_ok)), f"\u201c{word.text}\u201d runs into what is beside it."
        near, ok = (other.t1 if left else other.t0), bool(other.edges[1 - edge])
    else:
        near, ok = (other.t1 if left else other.t0), bool(other.edges[1 - edge])
    gap = word.t0 - near if left else near - word.t1
    if gap < GAP:
        name = other.text if other else "the edge of the video"
        pair = (name, word.text) if left else (word.text, name)
        middle = (word.t0 + near) / 2 if left else (word.t1 + near) / 2
        return middle, False, "\u201c%s\u201d and \u201c%s\u201d run together." % pair
    before = other if left else word
    keep = .65 if before is not None and before.text.rstrip("\"'\u201d\u2019)").endswith((".", "?", "!")) else .4
    room = min(gap, keep) * (.45 if left else .55)
    if word.edges[edge] is False and word.source == "aligned":
        room = gap                          # something may be said in between: the cut stays close to its own word
    room = min(max(room, AWAY), gap - AWAY / 2)
    ok = ok and bool(word.edges[edge]) and all((r is None or (r.sure or 0) >= SURE) for r in (word, other))
    return near + room if left else near - room, ok, "What lies right %s \u201c%s\u201d is not certain." % ("before" if left else "after", word.text)


def cut_for(words, first, last):
    """The cut that takes out rows first to last: (t0, t1, text, safe, why). Its ends lie in the quiet beside the words."""
    rows = words.rows
    if type(first) is not int or type(last) is not int or not 0 <= first <= last < len(rows):
        raise Refused("Choose at least one word.")
    chosen = [r for r in rows[first:last + 1] if r.state != "pause cut" and _key(r.text)]
    if not chosen:
        raise Refused("There is no word in what you chose.")
    if any(r.state == "cut" for r in chosen):
        raise Refused("Some of these words are cut already. Choose words that are still in the video.")
    if not any(r.state == "kept" and _key(r.text) for r in rows[:first] + rows[last + 1:]):
        raise Refused("That is every word of the video. Leave at least one in.")
    a, b = chosen[0], max(chosen, key=lambda r: r.t1)
    talk = [r for r in rows if r.state != "pause cut" and _key(r.text)]
    before = next((r for r in reversed(talk[:talk.index(a)])), None)
    after = next((r for r in talk[talk.index(chosen[-1]) + 1:]), None)
    t0, ok0, why0 = _side(words, a, before, words.start, True)
    # With no end known, the last word is cut up to its own end.
    t1, ok1, why1 = _side(words, b, after, words.end if math.isfinite(words.end) else b.t1 + GAP, False)
    t0, t1 = round(max(t0, words.start, 0.0), 3), round(min(t1, words.end), 3)
    if t1 - t0 < .05:
        raise Refused("These words are too short to cut by themselves. Choose the words around them too.")
    if any(t0 < q and p < t1 for p, q in words.pickups):
        raise Refused("That line was read again. Take the new reading out first.")
    if any(c[0] <= t0 and t1 <= c[1] for c in words.cuts):
        raise Refused("That is cut already.")
    text = " ".join(r.text for r in chosen)
    if not words.measured and not any(r.ready for r in chosen):
        return Cut(t0, t1, text, False, (words.note or "The words of this video were not measured.") + " Listen first.")
    if not (ok0 and ok1):
        return Cut(t0, t1, text, False, (why0 if not ok0 else why1) + " Listen first.")
    doubt = next((r for r in chosen if (r.sure or 0) < SURE), None)
    if doubt:
        return Cut(t0, t1, text, False, "The Studio did not hear \u201c%s\u201d clearly. Listen first." % doubt.text)
    return Cut(t0, t1, text, True, "")


def removed_text(words, t0, t1):
    """The words that go when this stretch is cut, as they stand in the list. "" when it holds none."""
    return " ".join(r.text for r in words.rows if r.state != "pause cut" and _key(r.text) and _inside(r, t0, t1))


def repeats(words):
    """What was started again or said twice, first try first: {"t0", "t1", "text", "kind", "sure", "done", "cut"}. `done`: it is
    out already. `cut`: a ready cut of the first try, or None. Nothing here is cut before the person says so."""
    out = []
    for r in words.said_twice:
        t0, t1 = r["t0"], r["t1"]
        # A word said three times and written twice: the middle of each, and how many are too many. With any one out, it is right.
        run, over = r.get("run"), r.get("over")
        run = (tuple(run), over) if isinstance(run, list) and all(_span(t, t) for t in run) and type(over) is int else None
        done = any(min(b, t1) - max(a, t0) > .5 * (t1 - t0) for a, b, _ in words.cuts) or t1 <= words.start or t0 >= words.end
        cut = None
        if not done and t1 - t0 >= .05 and not any(t0 < q and p < t1 for p, q in words.pickups):
            safe = bool(r.get("cut_ok")) and (r.get("sure") or 0) >= SURE
            cut = Cut(t0, t1, removed_text(words, t0, t1) or str(r.get("text") or ""), safe,
                      "" if safe else "It is not certain that this was said twice. Listen first.")
        out.append({"t0": t0, "t1": t1, "text": str(r.get("text") or ""), "kind": r.get("kind") or "repeat", "sure": r.get("sure"), "done": done, "cut": cut,
                    "run": run})
    return out


def merge(cuts, new):
    """These cuts and one more, in order; cuts that touch become one. Each is [t0, t1]."""
    spans = [[float(c[0]), float(c[1])] for c in [*cuts, new]]
    if any(not _span(a, b) or b - a < .02 or a < 0 for a, b in spans):
        raise Refused("A cut needs a start before its end.")
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + .02:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def restore(cuts, index):
    """The cuts without the one at this place in the list."""
    if type(index) is not int or not 0 <= index < len(cuts):
        raise Refused("That cut is not there any more.")
    return [list(c) for i, c in enumerate(cuts) if i != index]


def _srt(path):
    clock = r"(\d+):(\d\d):(\d\d)[,.](\d{3})"
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        lines = block.splitlines()
        stamps = re.findall(clock, lines[1]) if len(lines) >= 3 else []
        if len(stamps) == 2:
            yield *(3600*int(h) + 60*int(m) + int(s) + int(ms)/1000 for h, m, s, ms in stamps), [x.strip() for x in lines[2:]]


def caption_rows(words, shape="16x9"):
    """The captions of this edit: {"t", "t0", "t1", "lines"}. `t`: the take second that names it for `caption_words`;
    `t0`, `t1`: when it is on screen, in seconds of the video."""
    try:
        account = timeline.load(words.folder / "_build" / f"{words.stem}_{shape}_segs.json")
    except (OSError, timeline.Unreadable):
        account = None
    if account and account.cues is not None:
        out = []
        for c in account.cues:
            t = c.get("take") if type(c.get("take")) in (int, float) else account.to_take(c["t0"])
            if t is not None:
                out.append({"t": t, "t0": c["t0"], "t1": c["t1"], "lines": list(c["lines"])})
        return out
    # An older edit: its captions before the cuts, moved through them.
    try:
        plan = _read(words.folder / (words.stem + "_edit.json"))
        shift = float(plan.get("srt_start", plan["start"]))
        cues = list(_srt(words.folder / (words.stem + ".srt")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    out = []
    for a, b, lines in cues:
        t0, t1 = a + shift, b + shift
        if account is None:
            out.append({"t": round(t0, 3), "t0": a, "t1": b, "lines": lines})
            continue
        spans = [(max(p.start, t0), min(p.end, t1), p) for p in account.pieces if p.kind == "take" and p.start < t1 and t0 < p.end]
        if spans:
            (x, _, p), (_, y, q) = spans[0], spans[-1]
            out.append({"t": round(t0, 3), "t0": round(p.at + x - p.start, 3), "t1": round(q.at + y - q.start, 3), "lines": lines})
    return out


def _close(a, b):
    """The same word, or only its spelling mended"""
    return a == b or (min(len(a), len(b)) >= 6 and a[0] == b[0] and difflib.SequenceMatcher(None, a, b).ratio() >= .8)


def check_wording(words, t=None, lines=None):
    """(may this wording be used, what to say about it). check_wording(lines) looks at the form alone; with the words and
    the caption's own time it also says when the caption is not what is heard there. That is the person's choice."""
    said = None
    if lines is None:
        lines = words
    else:
        caps = sorted(c["t"] for c in caption_rows(words)) if words.folder else []
        until = next((c for c in caps if c > t + .05), math.inf)
        said = [_key(r.text) for r in words.rows if r.state == "kept" and t - .1 <= r.t0 < until - .1 and _key(r.text) and not r.ready and r.source != "extra"]
        if not caps:
            said = None                     # where this caption ends is not known
    lines = lines.splitlines() if isinstance(lines, str) else list(lines)
    if not lines or not any(isinstance(s, str) and s.strip() for s in lines):
        return False, "A caption needs at least one word."
    if len(lines) > LINES:
        return False, "A caption has one or two lines."
    if not all(isinstance(s, str) and s.strip() for s in lines):
        return False, "One of the lines is empty."
    if not all(s.isprintable() for s in lines):
        return False, "There is a character in it that cannot be shown."
    if any(len(s.strip()) > LETTERS for s in lines):
        return False, f"This line is too long for the screen. A line has {LETTERS} characters at most."
    if said:
        now = [_key(w) for w in " ".join(lines).split() if _key(w)]
        if "".join(now) != "".join(said) and (len(now) != len(said) or not all(map(_close, now, said))):
            return True, "This is not what is said there. People who listen and read will notice."
    return True, ""
