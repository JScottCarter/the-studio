"""What a person asks to change in a finished version, collected into one new make_video.
SPDX-License-Identifier: GPL-3.0-or-later

No window code here. Cuts and captions are in seconds of the recording, so they hold for every version made from it.
"""
import json
import math
import os
import re

PAUSES = ("keep", "tidy", "tighter")
CARRIED = ("cuts", "caption_words", "caption_fixes", "pickups", "voice")         # what a new version of the same recording can take over
SETTINGS = ("beauty", "custom", "reflection", "noisy_room", "voice_cleanup", "voice_strength", "remove_echo", "fix", "pauses", "look_version", "look_settings",
            "look_light", "one_size")
_SPAN = re.compile(r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)")


def span(text):
    """"12.5-14" -> (12.5, 14.0), else None."""
    m = _SPAN.fullmatch(text.strip()) if isinstance(text, str) else None
    a, b = (float(m[1]), float(m[2])) if m else (0, 0)
    return (a, b) if a < b else None


def words(t0, t1):
    return "%.3f-%.3f" % (t0, t1)


def overlaps(a, b):
    return a[0] < b[1] - 0.001 and b[0] < a[1] - 0.001


def union(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 0.001: out[-1] = (out[-1][0], max(b, out[-1][1]))
        else: out.append((a, b))
    return out


def without(spans, hole):
    """These stretches with one stretch taken out of them."""
    return [(a, b) for s in spans for a, b in ((s[0], min(s[1], hole[0])), (max(s[0], hole[1]), s[1])) if b - a > .001]


def pickup(text):
    """"12.5-14=takes/x.mp4" -> ((12.5, 14.0), "takes/x.mp4"), else None."""
    left, sep, file = text.partition("=") if isinstance(text, str) else ("", "", "")
    s = span(left)
    return (s, file) if s and sep and file else None


def _caption(c):
    return (isinstance(c, dict) and type(c.get("t")) in (int, float) and math.isfinite(c["t"]) and isinstance(c.get("lines"), list)
            and c["lines"] and all(isinstance(line, str) for line in c["lines"]))


def carried(options):
    """The choices of a version that belong to its recording, damaged ones left out."""
    options, out = options if isinstance(options, dict) else {}, {}
    many = lambda key: options.get(key) if isinstance(options.get(key), list) else []
    if cuts := [c for c in many("cuts") if span(c)]: out["cuts"] = cuts
    if picks := [x for x in many("pickups") if pickup(x)]: out["pickups"] = picks
    if caps := [{"t": c["t"], "lines": list(c["lines"])} for c in many("caption_words") if _caption(c)]: out["caption_words"] = caps
    if isinstance(options.get("voice"), str) and options["voice"]: out["voice"] = options["voice"]
    return out


def in_force(project, version):
    """The options of a version. Its cuts are the ones that hold since a review: words cut or put back there are in a file beside it."""
    options = version.get("options") if isinstance(version.get("options"), dict) else {}
    try:
        with open(os.path.join(project.path(version["folder"]), "cuts_now.json"), encoding="utf-8") as f: cuts = json.load(f)
    except (OSError, ValueError, KeyError): return options
    return dict(options, cuts=cuts) if isinstance(cuts, list) else options


def outside(spans, holes, least=.02):
    """These stretches without those, and no slivers left of them."""
    for h in holes: spans = without(spans, h)
    return [s for s in spans if s[1] - s[0] >= least]


# ---- what was decided about a recording. It belongs to the recording and not to one version, so it is there for the next one too.
def _spans(texts):
    return [s for s in map(span, texts if isinstance(texts, list) else []) if s]


def cuts_of(project, version):
    return _spans(in_force(project, version).get("cuts"))


def remembered(project, take):
    """(the stretches of this recording the person wants out, those they said stay in). A project from before this was
    kept has it in its versions: the one kept now or the newest, and what was picked and never made."""
    options = project.data.get("options") or {}
    kept = options.get("decided") if isinstance(options.get("decided"), dict) else {}
    if isinstance(kept.get(take), dict): return _spans(kept[take].get("cuts")), _spans(kept[take].get("left"))
    mine = [e for e in project.edits() if take_of(project, e) == take]
    now = project.kept() or {}
    now = next((e for e in mine if e["folder"] == now.get("folder")), None) or next((e for e in reversed(mine) if e.get("status") == "done"), None)
    cuts = cuts_of(project, now) if now else []
    drafts, left = options.get("changes") if isinstance(options.get("changes"), dict) else {}, []
    for e in mine:
        draft = Changes({}); draft.restore(drafts.get(e["folder"]), lambda file: False)
        for i in draft.of("back"): cuts, left = outside(cuts, [(i["t0"], i["t1"])]), left + [(i["t0"], i["t1"])]
        cuts = cuts + outside([(i["t0"], i["t1"]) for i in draft.of("cut")], cuts)
    return cuts, outside(left, cuts)


def remember(project, take, cuts, left, captions=None):
    options = project.data.get("options") or {}
    kept = dict(options["decided"]) if isinstance(options.get("decided"), dict) else {}
    new = {"captions": kept_captions(project, take) if captions is None else captions, "cuts": [words(*s) for s in sorted(cuts)], "left": [words(*s) for s in union(left)]}       # each cut by itself, so one can be undone
    if kept.get(take) != new: project.set_option("decided", dict(kept, **{take: new}))


def wanted_cuts(project, take, version=None):
    """The cuts for a new video of this recording: what is remembered, and what `version` has and was not put back since."""
    cuts, left = remembered(project, take)
    if version and take_of(project, version) == take: cuts = cuts + outside(cuts_of(project, version), left)
    return [words(*s) for s in union(cuts)]


def _fix(c):
    number = lambda v: type(v) in (int, float) and math.isfinite(v) and v >= 0
    return (_caption(c) and c["t"] >= 0 and all(line.strip() and line.isprintable() and len(line.strip()) <= 80 for line in c["lines"]) and len(c["lines"]) <= 3
            and ("t0" in c) == ("t1" in c) and ("t0" not in c or number(c["t0"]) and number(c["t1"]) and c["t0"] < c["t1"]))


def _fixes(some):
    return [dict({k: c[k] for k in ("t", "lines", "t0", "t1") if k in c}, **({"words": True} if c.get("words") else {}))
            for c in (some if isinstance(some, list) else []) if _fix(c)]


def _pairs(fixes):
    """The fixes one by one, the two halves of a moved phrase together"""
    out = []
    for c in fixes:
        if out and len(out[-1]) == 1 and "t1" in out[-1][0] and "t0" in c and 0 <= c["t0"] - out[-1][0]["t1"] < .2: out[-1].append(c)
        else: out.append([c])
    return out


def _after(older, newer):
    """Both lists in one, the newer choices last. What both have keeps its place, because a later fix was made for the captions it
    left; an older fix that came over one of those goes, or it would win from the newer list."""
    both = [c for c in older if c in newer]
    if both != [c for c in newer if c in older]: return [c for c in older if c not in newer] + newer
    over = lambda c, q: abs(c["t"] - q["t"]) <= .25 and (c.get("words") or not q.get("words"))
    out, todo = [], list(newer)
    for two in _pairs(older):
        for c in two:
            while c in newer and c in todo:                     # what the newer list has up to here
                out.append(todo.pop(0))
                if out[-1] == c: break
        if not any(c in newer for c in two) and not any(over(c, q) for c in two for q in out if q in newer): out += two
    return out + todo


def _review_captions(project, version):
    try:
        with open(os.path.join(project.path(version["folder"]), "review_fixes.json"), encoding="utf-8-sig") as f: return _fixes(json.load(f)["captions"])
    except (OSError, ValueError, KeyError, TypeError): return []


def caption_fixes(project, version):
    """Every caption fix this version was made with, in the order the engine got them: the newest is last and wins."""
    options = version.get("options") if isinstance(version.get("options"), dict) else {}
    first = _fixes(options.get("caption_fixes"))
    if not isinstance(options.get("caption_fixes"), list):
        first = _fixes([dict(c, words=True) for c in carried(options).get("caption_words", [])])
    return _after(first, _review_captions(project, version))


def kept_captions(project, take):
    """The caption fixes of this recording. A project from before they were kept has them in its newest version whose review changed some."""
    decided = (project.data.get("options") or {}).get("decided")
    had = decided.get(take) if isinstance(decided, dict) else None
    if isinstance(had, dict) and isinstance(had.get("captions"), list): return _fixes(had["captions"])
    return next((caption_fixes(project, e) for e in reversed(project.edits())
                 if e.get("status") == "done" and take_of(project, e) == take and _review_captions(project, e)), [])


def with_captions(project, params, version=None, now=()):
    """These settings for a new video, with the caption fixes of its recording and of `version`. `now`: the wordings typed for this
    very video. They are the newest."""
    take = params["take"]
    fixes = _after(caption_fixes(project, version) if version and take_of(project, version) == take else [], kept_captions(project, take))
    typed = _fixes([dict(c, words=True) for c in params.get("caption_words") or []])
    new = [c for c in typed if any(abs(c["t"] - q["t"]) <= .05 and c["lines"] == list(q["lines"]) for q in now)]
    fixes = _after([c for c in typed if c not in new], fixes)
    if fixes[len(fixes) - len(new):] != new: fixes += new          # an older wording stays before it: line breaks were chosen for it
    return dict(params, caption_fixes=fixes)


def version_made(project, version, source=None, dropped=False):
    """A finished version is the newest word on its recording. `source`: the version a review changed into this one.
    `dropped`: the person did not want their earlier cuts in it."""
    take = take_of(project, version)
    if not take: return
    cuts, left = remembered(project, take)
    now = cuts_of(project, version)
    gone = cuts if dropped else outside(cuts_of(project, source), now) if source else []
    cuts = outside(cuts, gone)
    captions = caption_fixes(project, version)
    if not dropped: captions = _after(kept_captions(project, take), captions)
    remember(project, take, cuts + outside(now, cuts), outside(left + gone, now), captions)


def said(kept):
    """"2 cuts, 1 caption in your words" for what carried() gave."""
    n = lambda count, one, many: "%d %s" % (count, one if count == 1 else many)
    out = []
    if kept.get("cuts"): out.append(n(len(kept["cuts"]), "cut you chose", "cuts you chose"))
    if kept.get("caption_words"): out.append(n(len(kept["caption_words"]), "caption in your words", "captions in your words"))
    mine = [c["lines"] for c in kept.get("caption_words") or []]
    if picked := [c for c in kept.get("caption_fixes") or [] if not (c.get("words") and c["lines"] in mine)]:
        out.append(n(len(picked), "caption fix from before", "caption fixes from before"))
    if kept.get("pickups"): out.append(n(len(kept["pickups"]), "line read again", "lines read again"))
    if kept.get("voice"): out.append("your finished voice track")
    return ", ".join(out)


def waiting(project, version):
    """What was changed on the Cuts and captions page for that version and is in no video yet, in words. Not named: cuts and
    pieces put back, which are kept with the recording for every new video, and pauses that Edit has too."""
    kept = (project.data.get("options") or {}).get("changes")
    draft = kept.get(version["folder"]) if isinstance(kept, dict) else None
    if not isinstance(draft, dict): return ""
    kinds = [i.get("kind") for i in (draft.get("items") if isinstance(draft.get("items"), list) else []) if isinstance(i, dict)]
    out = [name for name, of in (("captions", ("caption",)), ("a line read again", ("pickup", "unpick")), ("a voice track", ("voice",))) if any(k in kinds for k in of)]
    if draft.get("pauses") in PAUSES and draft["pauses"] not in ((version.get("options") or {}).get("pauses") or "tidy", (project.data.get("options") or {}).get("pauses")): out.append("pauses")
    return ", ".join(out[:-1]) + " and " + out[-1] if len(out) > 1 else "".join(out)


class Changes:
    """One version and what is to be different in the next. `items` is what the person sees, in the order they asked."""

    def __init__(self, options, pauses="tidy", reviewed=False):
        self.base = carried(options)
        self.base_pauses = self.pauses = options.get("pauses") if options.get("pauses") in PAUSES else pauses
        self.asked_pauses = options.get("pauses") in PAUSES
        self.reviewed = reviewed             # fixes from a review live in the version, not in its options
        self.items = []                      # {"kind": "cut" | "back" | "caption" | "pickup" | "unpick" | "voice", ...}

    # ---- asking
    def add(self, item):
        """Take one change on. ValueError with a sentence when it cannot go with the others."""
        kind = item["kind"]
        if kind == "cut" or kind == "pickup":
            here = item["t0"], item["t1"]
            for other in self.spans("pickup"):
                if overlaps(here, other): raise ValueError("This line was read again already. Take the new reading out first.")
            if kind == "pickup" and any(overlaps(here, other) for other in self.spans("cut")):
                raise ValueError("Part of this line is cut already. Undo that cut first.")
        if kind == "caption": self.items = [i for i in self.items if i["kind"] != "caption" or abs(i["t"] - item["t"]) > .05]
        if kind == "voice": self.items = [i for i in self.items if i["kind"] != "voice"]
        self.items.append(item)

    def remove(self, item):
        if item["kind"] in ("back", "unpick"):
            # What was asked for in the room it made would then lie over the old cut or the old reading.
            for i in self.of("pickup") + (self.of("cut") if item["kind"] == "unpick" else []):
                if overlaps((i["t0"], i["t1"]), (item["t0"], item["t1"])):
                    raise ValueError("Something else was asked for these words after that. Undo that first.")
        self.items = [i for i in self.items if i is not item]

    def of(self, kind):
        return [i for i in self.items if i["kind"] == kind]

    def spans(self, kind):
        """Take seconds of every cut or pickup in force: from before and asked for now."""
        if kind == "cut": return union(self._cuts())
        return [pickup(x)[0] for x in self.kept_pickups()] + [(i["t0"], i["t1"]) for i in self.of("pickup")]

    def kept_pickups(self):
        """The lines read again for the version this one starts from, without those taken out."""
        out = [(i["t0"], i["t1"]) for i in self.of("unpick")]
        return [x for x in self.base.get("pickups", []) if not any(overlaps(pickup(x)[0], o) for o in out)]

    def _cuts(self):
        spans = self.before()
        for i in self.items:                 # in the order they were asked: what was put back can be cut again
            if i["kind"] == "cut": spans.append((i["t0"], i["t1"]))
            elif i["kind"] == "back": spans = without(spans, (i["t0"], i["t1"]))
        return spans

    def before(self):
        """The cuts a person chose for the version this one starts from."""
        return [span(c) for c in self.base.get("cuts", [])]

    def moves(self):
        """Something here changes how long the voice is, so a finished voice track no longer fits."""
        return self.pauses != self.base_pauses or any(i["kind"] in ("cut", "back", "pickup", "unpick") for i in self.items)

    def drops_voice(self):
        return bool(self.base.get("voice") and self.moves() and not self.of("voice"))

    def problem(self):
        """Why no new version can be made of this yet, or ""."""
        if self.of("voice") and self.moves():
            return ("A finished voice track fits only the cuts it was made for. Make a version with the other changes first, "
                    "or undo the voice track.")
        if not self.items and self.pauses == self.base_pauses: return "Nothing is changed yet."
        return ""

    # ---- the job
    def params(self, version, take, source, out):
        """The make_video for a version (an entry of project.json) with these changes."""
        opts = version.get("options") or {}
        p = {"take": take, "out": out, "shapes": list(opts.get("shapes") or version.get("videos") or []), "look": opts.get("look") or "none",
             "source": source, **{k: opts[k] for k in SETTINGS if k in opts}}
        if self.asked_pauses or self.pauses != self.base_pauses: p["pauses"] = self.pauses
        cuts = [words(a, b) for a, b in self.spans("cut")]
        if cuts: p["cuts"] = cuts
        picks = self.kept_pickups() + ["%s=%s" % (words(i["t0"], i["t1"]), i["file"]) for i in self.of("pickup")]
        if picks: p["pickups"] = picks
        new = [{"t": i["t"], "lines": list(i["lines"])} for i in self.of("caption")]
        caps = [c for c in self.base.get("caption_words", []) if all(abs(c["t"] - n["t"]) > .05 for n in new)] + new
        if caps: p["caption_words"] = sorted(caps, key=lambda c: c["t"])
        voice = self.of("voice")
        if voice: p["voice"] = voice[0]["file"]
        elif self.base.get("voice") and not self.moves(): p["voice"] = self.base["voice"]
        return p

    # ---- kept with the project, so closing the app loses nothing
    def saved(self):
        return {"pauses": self.pauses, "items": [dict(i) for i in self.items if not i.get("brought")]}       # those are kept with the recording

    def restore(self, data, exists=os.path.isfile):
        """Take up what saved() gave. What is damaged, or whose file has gone, is left out."""
        if not isinstance(data, dict): return
        if data.get("pauses") in PAUSES: self.pauses = data["pauses"]
        for i in data.get("items") if isinstance(data.get("items"), list) else []:
            if not isinstance(i, dict): continue
            number = lambda key: type(i.get(key)) in (int, float) and math.isfinite(i[key])
            kind = i.get("kind")
            good = {"cut": number("t0") and number("t1") and i["t0"] < i["t1"], "caption": _caption(i)}
            good["back"] = good["pickup"] = good["unpick"] = good["cut"]
            good["voice"] = True
            if kind not in good or not good[kind] or not isinstance(i.get("text"), str): continue
            if kind in ("pickup", "voice") and not (isinstance(i.get("file"), str) and exists(i["file"])): continue
            try: self.add(dict(i))
            except ValueError: pass


def take_of(project, version):
    """The recording a version was made from, or None. A version found in the folder names only the start of the file."""
    named = version.get("take") or ""
    files = [t["file"] for t in project.usable_takes()]
    if named in files: return named
    return next((f for f in files if os.path.splitext(os.path.basename(f))[0] == named), None)
