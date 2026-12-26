"""Translate owner-selected review findings into the Take Editor's bounded --fixes format.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import re

from studio.look.spec import CONTROLS

from . import analysis_cache, review_captions, review_picture, review_plan, timeline as accounts


STALE = "The reviewed version has changed or is missing. Open Review again before making a new version."
OLDER = ("This version cannot be changed from its review: an older Studio made it, or the recording, the script or the project's "
         "folder changed since. Make a new version first, then review it.")
PARAMS = {"take", "shapes", "look", "source", "beauty", "custom", "noisy_room", "voice_cleanup", "voice_strength", "remove_echo", "reflection",
          "pauses", "fix", "caption_words", "cuts", "cut", "pickups", "pickup", "voice", "look_version", "look_settings",
          "look_light", "one_size", "caption_fixes"}
SHORTER = ((.65, "Shorten the pause to 0.65 s"), (.3, "Take the pause out, but for 0.3 s"))       # no pause is ever left shorter than this
MOST_GAIN, MOST_CHANGE, LIFT = 12, 6, (.8, 1.4)
# What a colorist may move: the words for more and less, and the largest step at once (TWEAK in engines/takeeditor/agent_edit.py)
SLIDERS = {"Exposure": ("Brighter picture", "Darker picture", .3), "Contrast": ("More contrast", "Less contrast", 15),
           "Highlights": ("Stronger bright areas", "Softer bright areas", 20), "Shadows": ("Lighter shadows", "Darker shadows", 20),
           "Whites": ("Brighter whites", "Softer whites", 15), "Blacks": ("Lighter black areas", "Deeper black areas", 15),
           "Clarity": ("More clarity", "Less clarity", 10), "Vibrance": ("Livelier colors", "Calmer colors", 15), "Saturation": ("Stronger colors", "Weaker colors", 10),
           "Temperature": ("Warmer picture", "Cooler picture", 400), "Tint": ("More magenta", "More green", 8),
           "Sharpening": ("Sharper picture", "Softer picture", 15), "Noise Reduction": ("Less picture noise", "Less noise reduction", 10)}
CAM2_OWN = ("Sharpening", "Clarity", "Shadows", "Blacks", "Contrast")          # --cam2-tweak in engines/takeeditor/make_edit.py: the older looks only
TWICE = "Two of these change the same place. Choose one of them."
INVALID = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError)


def _file(root, relative):
    path = root / relative
    if not path.is_relative_to(root) or path.resolve() != path or not path.is_file():
        raise ValueError(STALE)
    return path


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _cues(path):
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        lines = block.splitlines()
        if len(lines) < 3:
            continue
        stamps = re.findall(r"(\d+):(\d\d):(\d\d)[,.](\d{3})", lines[1])
        if len(stamps) == 2:
            start, end = [3600*int(h) + 60*int(m) + int(s) + int(ms)/1000 for h, m, s, ms in stamps]
            yield start, end, lines[2:]


@dataclass
class Choice:
    title: str
    detail: str
    # Build bounded operations locally. Never pass through an AI action.
    gaps: float = 0
    caption: dict | None = None
    cue: float | None = None
    before: str = ""
    pair: review_captions.Pair | None = None
    join: review_picture.Join | None = None
    after: str = ""
    cut: tuple | None = None                 # (t0, t1, why): goes, in take seconds
    back: tuple | None = None                # (t0, t1): a cut that is put back
    words: str = ""                          # exactly what goes or comes back
    wording: bool = False                    # other words in a caption
    shot: tuple | None = None                # (number, "size" or "soft", value)
    also: tuple = ()                         # ((number, size), ...): shots that change size together with it
    gain: tuple | None = None                # (number of the line read again, dB more)
    lift: float = 0                          # the second camera's light, times this
    look: tuple | None = None                # (slider, its new value) of the picture style, on every camera
    spans: list = field(default_factory=list)                 # the take seconds it is about

    @property
    def replans(self):
        """Does it change the plan's cuts or shots, without the older single-camera comparison?"""
        return bool(self.cut or self.back or self.shot)

    def targets(self):
        if self.cut or self.back:
            return {("cut", *(self.cut or self.back)[:2])}
        if self.shot:
            return {("shot", n) for n in (self.shot[0], *(i for i, _ in self.also))}
        if self.gain:
            return {("pickup", self.gain[0])}
        if self.lift:
            return {("light", None)}
        if self.look:
            return {("look", self.look[0])}
        if self.join:
            return {("shot", self.join.index)}
        if self.pair:
            return {("cue", c[0]) for c in self.pair.current}
        if self.caption:
            return {("cue", self.cue)}
        return {("room", None)}


def _caption_at(account, start, at):
    """The take second a caption is known by. A phrase that was moved shows later or earlier than that."""
    for c in (account.cues or ()) if account is not None else ():
        if abs(c["t0"] - start) < .03 and type(c.get("take")) in (int, float) and abs(c["take"] - at) > .2: return round(c["take"], 3)
    return round(at, 3)


def _choice(action, cues, segments, account=None):
    if action.get("type") == "voice_gaps":
        db = action.get("db")
        if type(db) in (int, float) and 3 <= db <= 12:
            return Choice(f"Reduce room noise between words by {db:g} dB",
                          "This targets quiet gaps. It keeps the pauses and the spoken words.", gaps=db)
    if action.get("type") != "caption_break":
        return
    t, text = action.get("t"), action.get("text")
    if type(t) not in (int, float) or not math.isfinite(t) or t < 0 or not isinstance(text, str):
        return
    lines = [s.strip() for s in text.replace(" / ", "\n").splitlines()]
    if not 1 <= len(lines) <= 2 or not all(0 < len(s) <= 46 and s.isprintable() for s in lines):
        return
    # Review times are rounded export times. The engine expects original take seconds.
    for start, end, old in cues:
        if not start <= t + .05 < end or old == lines or " ".join(old).split() != " ".join(lines).split():
            continue
        for kind, first, last, _, _, offset in segments:
            at = first + t + .05 - offset
            if kind == "take" and first <= at < last:
                return Choice(f"Rewrap the caption at {int(start//60)}:{start%60:04.1f}",
                              "\n".join(lines), before="\n".join(old),
                              caption={"t": _caption_at(account, start, at), "lines": lines}, cue=start, spans=[(at, at + end - start)])


def _seconds(*values):
    return all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values)


@dataclass
class Edit:
    """What the choices are built from: the reviewed version's own files"""
    folder: Path
    stem: str
    shape: str
    params: dict
    plan: dict
    data: dict                               # the description as it was written
    account: accounts.Timeline | None
    cues: list
    check: dict
    args: dict                               # the engine's options in force
    light: list | None                       # the second camera's gain in the graded picture
    _words: object = None

    def words(self):
        """studio/jobs/word_cuts.py and the words of this edit. Raises when either is not there."""
        from . import word_cuts
        if self._words is None:
            self._words = word_cuts.load(self.folder, self.stem)
        return word_cuts, self._words

    def said(self, t0, t1):
        cutter, words = self.words()
        return cutter.removed_text(words, t0, t1)


def _clear(edit, t0, t1, room=.04):
    """Is there no part of a word that stays in this stretch? A rough end time can run on into the pause after it."""
    _, words = edit.words()
    for r in words.rows:
        if r.state != "kept" or getattr(r, "ready", False):
            continue
        end = r.t1 if getattr(r, "source", None) == "aligned" else max(min(r.t1, r.t0 + .7), r.t0 + .05)
        if r.t0 < t1 + room and t0 - room < end:
            return False
    return True


def _words_out(action, edit):
    a, b = action.get("t0"), action.get("t1")
    if not _seconds(a, b) or a >= b or edit.params.get("voice"):
        return []
    a, b = edit.account.to_take(a), edit.account.to_take(max(a, b - .01))
    if a is None or b is None or a >= b:
        return []
    cutter, words = edit.words()
    rows = [i for i, r in enumerate(words.rows) if r.state == "kept" and a <= (r.t0 + r.t1) / 2 <= b]
    if not rows:
        return []
    got = cutter.cut_for(words, rows[0], rows[-1])
    if not got.safe or not got.text:
        return []                            # a join nobody could measure is made where it can be heard: in Cuts and captions
    return [Choice("Cut these words", "The words in \u201cCurrent\u201d go from the sound, the picture and the captions.", before=got.text,
                   after="Cut out", words=got.text, cut=(got.t0, got.t1, "asked"), spans=[(got.t0, got.t1)])]


def _pause(action, edit):
    t = action.get("t")
    if not _seconds(t) or edit.params.get("voice"):
        return []
    quiet = [p for p in [*(edit.check.get("pauses") or []), *(edit.check.get("dead") or [])] if p[0] - 1 <= t <= p[1] + 1]
    if not quiet:
        return []
    e0, e1 = min(quiet, key=lambda p: abs((p[0] + p[1]) / 2 - t))
    a, b = edit.account.to_take(e0 + .01), edit.account.to_take(e1 - .01)
    if a is None or b is None:
        return []
    inside = [c for c in review_plan.cuts(edit.plan) if a < c[1] and c[0] < b]
    if any(c[2] not in ("pause", "asked") for c in inside):
        return []
    out, now = [], f"{e1-e0:.1f} s"
    for stays, title in SHORTER:
        t0, t1 = a + stays * .45, b - stays * .55
        if inside:                           # a cut is in this pause already: it grows on both sides
            t0, t1 = min(t0, inside[0][0]), max(t1, inside[-1][1])
            if (inside[0][0] - a) + (b - inside[-1][1]) - stays < .1:
                continue
        if e1 - e0 - stays < .2 or not _clear(edit, t0, inside[0][0] if inside else t1) or inside and not _clear(edit, inside[-1][1], t1):
            continue
        out.append(Choice(title, "Only silence goes. Every word stays.", before=now, after=f"{stays:g} s", cut=(t0, t1, "pause"), spans=[(t0, t1)]))
    return out


def _put_back(action, edit):
    t = action.get("t")
    hit = review_plan.cut_at(edit.plan, t) if _seconds(t) and not edit.params.get("voice") else None
    if not hit or hit[2] not in ("pause", "asked", "restart"):
        return []
    text = "" if hit[2] == "pause" else edit.said(hit[0], hit[1])
    if hit[2] != "pause" and not text:
        return []
    return [Choice("Put these words back" if text else "Put the pause back", f"The video gets {hit[1]-hit[0]:.1f} s longer.", before="Cut out",
                   after=text or "As recorded", words=text, back=(hit[0], hit[1]), spans=[(hit[0], hit[1])])]


def _tried(plan, change):
    """Can this be made? On a copy."""
    try:
        change(deepcopy(plan))
        return True
    except review_plan.Impossible:
        return False


def _framings(edit, seconds, wanted=()):
    """Other sizes for the shot at this edit second, and a dissolve or a straight cut where it starts on a cut"""
    i = review_plan.shot_at(edit.plan, seconds)
    if i is None:
        return []
    shot, out = edit.plan["shots"][i], []
    used = {s["size"] for s in edit.plan["shots"]} | {"wide", "medium"}
    cut = review_plan.joined(edit.plan, i)
    about = [(cut[0] if cut else shot["t0"], shot["t0"] + .01)]
    now = f"{shot['size'].capitalize()} shot" + (", dissolve" if shot.get("join") else "")
    for on in (True, False):
        if not wanted and _tried(edit.plan, lambda p: review_plan.dissolve(p, i, on)):
            out.append(Choice("Dissolve" if on else "Straight cut", "Blend across the removed pause." if on else "The jump at this cut can show more.",
                              before=now, after=f"{shot['size'].capitalize()} shot" + (", dissolve" if on else ""), shot=(i, "soft", on), spans=about))
    for size in [] if edit.plan.get("one_size") else wanted or [z for z in review_plan.SIZES if z in used]:
        if size in review_plan.SIZES and _tried(edit.plan, lambda p: review_plan.resize(p, i, size)):
            out.append(Choice(f"{size.capitalize()} shot", "The whole shot takes this size." + (" A closer picture can be softer." if size != "wide" else ""),
                              before=now, after=f"{size.capitalize()} shot", shot=(i, "size", size), spans=about))
    return out


def _shot_starts(edit, i):
    """The edit second at which shot i comes on screen"""
    return next(p["at"] for p in review_plan.pictures(edit.plan) if p["shot"] == i)


def _together(rows, choices, more, edit):
    """Sizes that can only change together. A picture editor asked for a medium shot and then a wide one (Dec 26, 2026):
    each alone would match the shot beside it, so neither was offered, and a size nobody asked for was."""
    asked = {}
    for i, row in enumerate(rows if not edit.plan.get("one_size") else ()):
        action = row.get("action")
        if (row["group"] in ("auto", "yes") and isinstance(action, dict) and action.get("type") == "shot_size" and action.get("size") in review_plan.SIZES
                and _seconds(action.get("t")) and i not in choices):
            shot = review_plan.shot_at(edit.plan, action["t"])
            if shot is not None and "pick" not in edit.plan["shots"][shot] and edit.plan["shots"][shot]["size"] != action["size"]:
                asked.setdefault(shot, (action["size"], []))[1].append(i)
    left = sorted(asked)
    while left:                                      # shots next to each other are one change
        run = [left.pop(0)]
        while left and left[0] == run[-1] + 1:
            run.append(left.pop(0))
        sizes = {n: asked[n][0] for n in run}
        if len(run) < 2 or not _tried(edit.plan, lambda p: review_plan.resize_all(p, sizes)):
            continue
        shots, words = edit.plan["shots"], lambda size: "\n".join(f"{_clock(_shot_starts(edit, n))}  {size(n)} shot" for n in run)
        about = [(shots[n]["t0"], shots[n]["t0"] + .01) for n in run]
        item = Choice(f"{len(run)} shots change size together", "Each of these sizes needs the other: alone, it would match the shot beside it and show as a jump.",
                      before=words(lambda n: shots[n]["size"].capitalize()), after=words(lambda n: sizes[n].capitalize()),
                      shot=(run[0], "size", sizes[run[0]]), also=tuple((n, sizes[n]) for n in run[1:]), spans=about)
        for i in (i for n in run for i in asked[n][1]):
            choices[i], more[i] = item, []


def _level(action, edit):
    a, b, db = action.get("t0"), action.get("t1"), action.get("db")
    if not _seconds(a, b) or a >= b or type(db) not in (int, float) or not .5 <= abs(db) <= 24 or edit.params.get("voice") or not edit.data.get("sound"):
        return []
    for p in edit.account.pieces:
        end = p.at + p.end - p.start
        if p.kind == "pick" and min(b, end) - max(a, p.at) > .5 * min(b - a, end - p.at):
            now = _numbers(edit.args.get("pick_gain")).get(p.pickup + 1, 0)
            db = max(-MOST_CHANGE, min(MOST_CHANGE, db))
            db = round(max(-MOST_GAIN, min(MOST_GAIN, now + db)) - now, 1)
            if abs(db) >= .5:
                return [Choice(f"Make the line read again at {_clock(p.at)} {abs(db):g} dB {'louder' if db > 0 else 'quieter'}",
                               "Only that line changes.", gain=(p.pickup + 1, db))]
    return []


def _light(action, edit, facts):
    if action.get("slider") != "Exposure" or not _seconds(abs(action["value"]) if type(action.get("value")) in (int, float) else None) or not edit.light:
        return []
    own = facts.get("look_sliders") or {}
    now = {**own, **((facts.get("second_camera") or {}).get("tweak") or {})}.get("Exposure", 0)
    more, before = action["value"] > now, float(edit.args.get("cam2_lift") or 1)
    if action["value"] == now:
        return []
    out = []
    for step, how in ((1.1, "a little "), (1.2, "")):
        times = round(min(LIFT[1], max(LIFT[0], before * (step if more else 1 / step))) / before, 3)
        if abs(times - 1) > .04 and all(abs(times - c.lift) > .02 for c in out):
            word = "brighter" if more else "darker"
            out.append(Choice(f"Second camera {how}{word}", "The main camera stays as it is.", before="As it is", after=f"{abs(times-1)*100:.0f}% {word}", lift=times))
    return out


def _look(action, edit, facts):
    """One slider of the picture style. The step is bounded: an expert judged it from small stills."""
    slider, value, now = action.get("slider"), action.get("value"), (facts.get("look_sliders") or {}).get(action.get("slider"))
    if slider not in SLIDERS or any(type(v) not in (int, float) or not math.isfinite(v) for v in (value, now)) or edit.params.get("look") in (None, "none"):
        return []
    if edit.params.get("look_version") != 2 and edit.plan.get("cam2") and slider in CAM2_OWN:
        return []                            # the engine's own values win on the second camera there, so the two would differ
    more, less, step = SLIDERS[slider]
    _, low, high = CONTROLS[slider]
    new = round(min(high, max(low, min(now + step, max(now - step, value)))), 2)
    if abs(new - now) < step / 20:
        return []
    return [Choice(more if new > now else less, f"{slider} goes from {now:g} to {new:g}, on every camera. Your saved style stays as it is."
                   + (f" The expert asked for {value:g}: this is the largest step at once." if new != round(value, 2) else ""),
                   before=f"{slider} {now:g}", after=f"{slider} {new:g}", look=(slider, new))]


def _numbers(text):
    """"1=+1.5,2=-2" -> {1: 1.5, 2: -2.0}"""
    return {int(p.split("=")[0]): float(p.split("=")[1]) for p in str(text or "").split(",") if "=" in p}


def _wording(action, edit):
    t, text = action.get("t"), action.get("text")
    if not _seconds(t) or not isinstance(text, str):
        return []
    lines = [s.strip() for s in text.replace(" / ", "\n").splitlines() if s.strip()]
    if len(lines) == 1 and len(lines[0]) > 46:
        lines = review_captions._wrap(lines[0].split())
    if not lines:                                    # empty, or it does not fit: never an empty caption
        return []
    for start, end, old in edit.cues:
        if not start <= t + .05 < end or old == lines:
            continue
        at = edit.account.to_take(start + .01)
        cutter, words = edit.words()
        ok, note = cutter.check_wording(words, at, lines) if at is not None else (False, "")
        if ok:
            stop = edit.account.to_take(end - .01) or at
            return [Choice(f"New words in the caption at {_clock(start)}", note or "Only the caption changes, not the sound.", before="\n".join(old), after="\n".join(lines),
                           caption={"t": _caption_at(edit.account, start, at), "lines": lines, "words": True}, cue=start, wording=True, spans=[(at, max(stop, at + .1))])]
    return []


def _more(row, edit, facts):
    """The choices of one finding that the older rules have none for. An AI's order only says where to look and which way."""
    action = row["action"]
    kind, group = action.get("type"), row["group"]
    if group not in ("auto", "yes") or edit.account is None:
        return []
    try:
        if kind == "cut": return _words_out(action, edit)
        if kind == "caption_text": return _wording(action, edit)
        if kind == "trim_pause": return _pause(action, edit)
        if kind == "uncut": return _put_back(action, edit)
        if kind == "shot_size" and _seconds(action.get("t")): return _framings(edit, action["t"], [action.get("size")])
        if kind == "gain_span": return _level(action, edit)
        if kind == "cam2_tweak": return _light(action, edit, facts)
        if kind == "look_tweak": return _look(action, edit, facts)
    except (ImportError, *INVALID):
        pass                                 # nothing certain to build it from: the finding is shown without a button
    return []


@dataclass
class Decision:
    title: str
    detail: str
    category: str
    rows: list
    options: list
    loudness: bool = False


def _clock(t):
    return f"{int(t//60)}:{t%60:05.2f}"


def _join_time(row, action, timeline, choice=None, edit=None):
    if row["group"] not in ("person", "auto", "disagree"):
        return
    time = row.get("t0", action.get("t"))
    if type(time) not in (int, float) or not math.isfinite(time) or time < 0:
        return
    if action.get("type") == "shot_size" and row["group"] == "auto" and timeline.get("fps"):
        starts = [part["rec"] / timeline["fps"] for part in timeline.get("parts", [])[1:]]
        fault = next((s for s in starts if abs(s - time) <= .1), None)       # the cut the finding is about
        if choice and choice.shot:                   # the size asked for can be made: other ways only when it is the shot after that cut
            return fault if not choice.also and fault is not None and abs(_shot_starts(edit, choice.shot[0]) - fault) <= .1 else None
        if fault is not None:
            return fault
        for part in timeline.get("parts", [])[1:]:
            if part["rec"] <= action.get("t", time) * timeline["fps"] < part["rec"] + part["n"]:
                return part["rec"] / timeline["fps"]
    if (action.get("type") == "none" and row.get("t1") == time
            and re.search(r"\b(cut|join|framing|dissolve|transition)\b", str(row.get("what", "")), re.I)):
        return time


def _decisions(rows, choices, cues, words, plan, timeline, facts, single_wide, edit, more):
    groups = {}
    for i, row in enumerate(rows):
        action = row.get("action")
        action = action if isinstance(action, dict) else {}
        kind = action.get("type")
        cut = _join_time(row, action, timeline, choices.get(i), edit)
        if kind == "voice_gaps":
            key = ("room", None)
        elif cut is not None:
            key = ("join", round(cut, 2))
        elif i in choices and choices[i].caption:
            key = ("caption", choices[i].cue)
        elif i in choices and choices[i].targets():
            key = ("change", sorted(choices[i].targets(), key=str)[0])      # two reviewers who ask for one thing
        elif kind == "none" and re.search(r"\b(lufs|loudness)\b", str(row.get("what", "")), re.I):
            key = ("level", None)
        else:
            key = ("other", i)
        groups.setdefault(key, []).append(i)

    decisions = []
    next_id = len(rows)
    for (kind, t), indices in groups.items():
        options = [i for i in indices if i in choices]
        category = "Fix automatically" if options else "Investigate"
        title, detail = "Review manually", str(rows[indices[0]].get("what") or "See the original finding.")
        if kind == "room":
            title = "Room noise between words"
            if options:
                detail = choices[options[0]].title + ". This leaves speech and pauses in place."
                if len(indices) > len(options):
                    detail += " The other advice is included below. Only one adjustment will be used."
        elif kind == "level":
            title = "Check playback loudness"
            detail = "Playback and mono voice analysis can differ. Check the finished video locally before changing gain."
            lines = (facts.get("check") or {}).get("lines", [])
            measured = re.search(r"loudness\s+(-?\d+(?:\.\d+)?)\s+LUFS", str(lines), re.I)
            voice = (facts.get("sound") or {}).get("lufs")
            if measured and type(voice) in (float, int) and abs(float(measured[1])-voice) > .1:
                detail = f"The playback check reported {measured[1]} LUFS and the voice analysis reported {voice:g} LUFS. " + detail
        elif kind == "join":
            title = "Cut at " + _clock(t)
            try:
                joins = review_picture.alternatives(plan, timeline, t) if single_wide else []
            except INVALID:
                joins = []
            if joins:
                original = joins[0].original
                category = "Preview alternatives"
                detail = f"Current edit · {original.name}. "
                if original.dissolve:
                    detail += "Leave unchanged to keep the soft transition and avoid enlarging the picture."
                else:
                    detail += "Compare the framing and transition before changing the join."
                for join in joins:
                    opt = join.proposed
                    options = [o for o in options if choices[o].shot != (join.index, "size", opt.size)]      # the same change, now with a preview
                    note = ("A closer crop for the entire following shot can soften detail." if opt.size != original.size
                            else "Blend across the removed pause." if opt.dissolve
                            else "Removing the dissolve can make the jump more visible and trigger a check.")
                    choices[next_id] = Choice(opt.name, note, join=join, spans=[(plan["shots"][join.index-1]["t1"], plan["shots"][join.index]["t0"] + .01)])
                    options.append(next_id)
                    next_id += 1
            elif framings := _joins(edit, t):
                category, detail = "Preview alternatives", "Compare the framing and transition before changing the join."
                for item in framings:
                    if any(choices[o].shot == item.shot for o in options):
                        continue
                    choices[next_id] = item
                    options.append(next_id)
                    next_id += 1
            else:
                detail += " No compatible single-camera preview is available for this cut."
        elif kind == "caption":
            title = "Caption at " + _clock(t)
            detail = ("Change the words that are shown. The sound stays." if any(choices[i].wording for i in options)
                      else "Change the line break without changing the words or timing.")
            if single_wide and words:
                try:
                    pair = review_captions.regroup(cues, t, timeline["segs"], words)
                except INVALID:
                    pair = None
                if pair:
                    for (start, _, _), fix in zip(pair.current, pair.commands):
                        fix["t"] = _caption_at(edit.account, start, fix["t"])
                    def display(items):
                        return "\n\n".join(f"{_clock(s)}\n" + "\n".join(lines) for s, _, lines in items)
                    choices[next_id] = Choice("Move the phrase and match its timing", display(pair.proposed),
                                              pair=pair, before=display(pair.current))
                    options.append(next_id)
                    next_id += 1
                    category = "Preview alternatives"
                    detail = "Compare a line wrap with moving a phrase into the next caption at its spoken time."
        elif kind == "change":
            for i in indices:
                for item in more.get(i, []):
                    if not any(item.title == choices[o].title for o in options):
                        choices[next_id] = item
                        options.append(next_id)
                        next_id += 1
            options = [o for n, o in enumerate(options) if not any(choices[o].title == choices[x].title for x in options[:n])]
            first = choices[options[0]]
            title, category = first.title + (" at " + _clock(_shot_starts(edit, first.shot[0])) if first.shot else ""), "Preview alternatives" if len(options) > 1 else "Fix automatically"
            if len(options) > 1:
                at = rows[indices[0]].get("t0", rows[indices[0]]["action"].get("t"))
                title = ("Pause" if first.cut else "Light of the second camera" if first.lift else first.look[0] if first.look else "Shot") + (" at " + _clock(at) if _seconds(at) else "")
        elif rows[indices[0]]["group"] in ("overruled", "lane", "settled", "repeat", "limit", "nolook"):
            title, category = "No edit proposed", "Leave unchanged"
        elif rows[indices[0]]["group"] == "yes":
            title = "Needs your permission"
        decisions.append(Decision(title, detail, category, indices, options, kind == "level"))
    return decisions


def _joins(edit, seconds):
    """For edits with a second camera, a line read again or only a tall video: the same changes, without the moving preview"""
    try:
        i = review_plan.shot_at(edit.plan, seconds + .02) if edit.account is not None else None
        return _framings(edit, seconds + .02) if i is not None and review_plan.joined(edit.plan, i) else []
    except INVALID:
        return []


def _clash(choices):
    """Does one of these cut, or put back, a place that another changes?"""
    rows = [(a, b, n) for n, c in enumerate(choices) for a, b in c.spans]
    return any(n != m and a < d and c < b and (choices[n].cut or choices[n].back) for a, b, n in rows for c, d, m in rows)


@dataclass
class Review:
    folder: str
    round: str
    params: dict
    findings: list
    choices: dict
    fingerprint: str
    previous: dict
    decisions: list
    take: Path
    export: Path
    args: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    note: str = ""                           # why nothing can be picked, when nothing can

    def request(self, selected, out):
        if (not selected or any(type(i) is not int for i in selected)
                or not set(selected) <= self.choices.keys() or len(set(selected)) != len(selected)):
            raise ValueError("Choose at least one available fix.")
        targets = [key for i in selected for key in self.choices[i].targets()]
        if len(set(targets)) != len(targets):
            raise ValueError("Choose one alternative for each cut, caption or sound setting.")
        picked = [self.choices[i] for i in selected]
        if _clash(picked):
            raise ValueError(TWICE)
        if any(c.replans for c in picked):
            try:
                changed(self.plan, picked)
            except INVALID as why:
                raise ValueError(str(why) if isinstance(why, review_plan.Impossible) else TWICE) from None
        return dict(self.params, out=out, review_selection={
            "round": self.round, "fingerprint": self.fingerprint, "selected": selected})


def _maybe(path):
    try:
        data = _read(path)
        return data if isinstance(data, dict) else {}
    except INVALID:
        return {}


def _args(folder, stem):
    """The options the reviewed version was made with, beyond the ones a person set (written by make_edit.py)"""
    args = _maybe(folder / "_build" / stem / "repairs.json").get("args")
    return args if isinstance(args, dict) else {}


def _light_of(account, plan):
    """The gain the second camera's picture was graded with: written beside that picture"""
    if account is None or not plan.get("cam2"):
        return None
    graded = next((p.get("graded") for p in account.parts if p["kind"] == "cam2" and p.get("graded")), None)
    gain = _maybe(Path(graded + ".json")).get("gain") if graded else None
    return gain if isinstance(gain, list) and len(gain) == 3 and _seconds(*gain) else None


def _same_inputs(root, job, params):
    """Is everything the version was made from as it was? make_video keeps the reviewed plan only then."""
    try:
        files = [root / f for f in analysis_cache.pickup_files(params)]
        return _read(root / "jobs" / job / "analysis_inputs.json") == analysis_cache.inputs(root / params["take"], files)
    except INVALID:
        return False


def load(project, entry):
    """Read only the last indexed round of this completed Studio version."""
    root = Path(project).resolve()
    folder = entry["folder"]
    rnd = entry["reviews"][-1]["round"]
    if (not re.fullmatch(r"edit_v\d+", folder) or not re.fullmatch(folder + r"/review/round_\d+", rnd)
            or entry["status"] != "done" or entry.get("stand_in") or not re.fullmatch(r"[\w-]+", entry["job"])):
        raise ValueError(STALE)
    job = _read(_file(root, f"jobs/{entry['job']}/job.json"))
    params = job["params"].copy()
    previous = {}
    if params.pop("review_selection", None) or (root / folder / "review_fixes.json").is_file():      # its own, or one it took over
        previous = _read(_file(root, folder + "/review_fixes.json"))
    if (job["kind"] != "make_video" or job["status"] != "done" or params.pop("out") != folder
            or set(params) - PARAMS or params["take"] != entry["take"]
            or not isinstance(params.get("shapes"), list) or not set(params["shapes"]) <= {"16x9", "9x16"}
            or not (re.fullmatch(r"(?:style:)?[\w -]+", params["look"]) or params["look"].startswith("saved:") and params["look"].isprintable())
            or not re.fullmatch(r"takes/[^/\\]+", params["take"])):
        raise ValueError(STALE)
    take = _file(root, params["take"])
    facts = _file(root, rnd + "/facts.json")
    packet = _read(facts)
    video = packet["video"]
    shape = next((s for s in ("16x9", "9x16") if video == f"{take.stem}_{s}.mp4"), None)
    if not shape or entry["videos"][shape]["file"] != folder + "/" + video or shape not in params["shapes"]:
        raise ValueError(STALE)
    export = _file(root, folder + "/" + video)
    plan = _file(root, folder + "/" + take.stem + "_edit.json")
    if max(export.stat().st_mtime, plan.stat().st_mtime) > facts.stat().st_mtime + 2:
        raise ValueError(STALE)
    rows = _read(_file(root, rnd + "/findings.json"))["findings"]
    if not isinstance(rows, list) or not all(isinstance(row, dict) and isinstance(row.get("group"), str) for row in rows):
        raise ValueError(STALE)
    cues, timeline, words = [], {}, []
    source_plan = _read(plan)
    segfile = export.parent / "_build" / (export.stem + "_segs.json")
    if segfile.is_file():
        timeline = _read(_file(root, segfile))
    segments = timeline.get("segs", [])
    try:
        account = accounts.parse(timeline)
    except (accounts.Unreadable, *INVALID):
        account = None
    if shape == "16x9" and export.with_suffix(".srt").is_file():
        cues = list(_cues(_file(root, export.with_suffix(".srt"))))
        word_file = export.parent / "_build" / take.stem / "words.json"
        if word_file.is_file():
            try:
                words = _read(_file(root, word_file)).get("words", [])
            except INVALID:
                words = []  # Optional timings must not hide the rest of a review.
    if not cues and account is not None and account.cues:
        cues = [(c["t0"], c["t1"], list(c["lines"])) for c in account.cues]
    edit = Edit(export.parent, take.stem, shape, params, source_plan, timeline, account, cues, _maybe(export.with_name(export.stem + "_QA.json")),
                _args(export.parent, take.stem), _light_of(account, source_plan))
    choices, more = {}, {}
    note = "" if _same_inputs(root, entry["job"], params) else OLDER
    for i, row in enumerate(rows if not note else ()):
        if isinstance(row.get("action"), dict):
            item = _choice(row["action"], cues, segments, account) if row.get("group") == "auto" else None
            found = [item] if item else _more(row, edit, packet)
            if found:
                choices[i], more[i] = found[0], found[1:]
    if not note and account is not None:
        try:
            _together(rows, choices, more, edit)
        except INVALID:
            pass
    decisions = _decisions(rows, choices, cues, words, source_plan, timeline, packet, shape == "16x9", edit, more)
    identity = [rnd, entry["job"], params, previous, edit.args, rows, cues, timeline, source_plan, words, packet,
                take.stat().st_size, take.stat().st_mtime_ns, export.stat().st_mtime_ns,
                export.stat().st_size, plan.stat().st_mtime_ns]
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return Review(folder, rnd, params, rows, choices, fingerprint, previous, decisions, take, export, edit.args, source_plan, note)


def validate(selection):
    ids = selection.get("selected") if isinstance(selection, dict) else None
    if (not isinstance(ids, list) or not ids or any(type(i) is not int or i < 0 for i in ids)
            or not re.fullmatch(r"edit_v\d+/review/round_\d+", str(selection.get("round")))
            or not re.fullmatch(r"[0-9a-f]{64}", str(selection.get("fingerprint")))):
        raise ValueError("Invalid review selection.")


def resolve(project, params):
    """Check the selection again in the worker before making or copying any files."""
    validate(params["review_selection"])
    root = Path(project).resolve()
    data = _read(_file(root, "project.json"))
    entry = next((e for e in data["edits"] if e["folder"] == data["kept_edit"]), None)
    if not entry or not re.fullmatch(r"edit_v\d+", params["out"]) or (root / params["out"]).exists():
        raise ValueError(STALE)
    review = load(root, entry)
    ids = params["review_selection"]["selected"]
    if review.request(ids, params["out"]) != params:
        raise ValueError(STALE)
    return review, [review.choices[i] for i in ids]


def changed(plan, choices):
    """A copy of the plan with these choices in it. Whole shots first, by their number, then what moves them."""
    plan = deepcopy(plan)
    for c in choices:
        if c.join:
            c.join.apply(plan)
    sizes = {i: size for c in choices if c.shot and c.shot[1] == "size" for i, size in ((c.shot[0], c.shot[2]), *c.also)}
    if sizes:
        review_plan.resize_all(plan, sizes)
    for c in choices:
        if c.shot and c.shot[1] == "soft":
            review_plan.dissolve(plan, c.shot[0], c.shot[2])
    for c in choices:
        if c.back:
            review_plan.restore(plan, *c.back)
    for c in choices:
        if c.cut:
            review_plan.cut(plan, *c.cut)
    return plan


def options(review, choices):
    """The engine's options with these choices in them"""
    args = dict(review.args)
    for c in choices:
        if c.gain:
            gains = _numbers(args.get("pick_gain"))
            gains[c.gain[0]] = gains.get(c.gain[0], 0) + c.gain[1]
            args["pick_gain"] = ",".join(f"{n}={v:+.1f}" for n, v in sorted(gains.items()))
        if c.lift:
            args["cam2_lift"] = round(float(args.get("cam2_lift") or 1) * c.lift, 3)
        if c.look:
            have = dict(p.split("=", 1) for p in str(args.get("look_tweak") or "").split(",") if "=" in p)
            args["look_tweak"] = ",".join(f"{k}={v}" for k, v in sorted(dict(have, **{c.look[0]: f"{c.look[1]:g}"}).items()))
    return args


def _write_cuts(folder, review, choices):
    """The cuts the person chose, as they stand after this review. The params keep the old ones: the plan was made with those."""
    asked = review.params.get("cuts") or []
    before = analysis_cache.cuts_now(folder.parent / review.folder)
    spans = [tuple(map(float, c.split("-"))) for c in (asked if before is None else before)]
    for c in choices:
        if c.back:                           # the plan's cut can be wider or narrower by a hair: no sliver of the old one stays
            a, b = c.back[:2]
            spans = [(x, y) for s, e in spans for x, y in ((s, min(e, a)), (max(s, b), e)) if y - x > (.1 if s < b and a < e else 0)]
        if c.cut and c.cut[2] == "asked":
            spans.append(c.cut[:2])
    now = []
    for a, b in sorted(spans):
        if now and a <= now[-1][1] + .001:
            now[-1][1] = max(b, now[-1][1])
        else:
            now.append([a, b])
    now = ["%.3f-%.3f" % (a, b) for a, b in now]
    if before is not None or any(c.back or c.cut for c in choices):
        (folder / "cuts_now.json").write_text(json.dumps(now), encoding="utf8")


def write(folder, review, choices):
    # A second review starts from the same raw take. Carry earlier approved changes once.
    previous = review.previous
    polish = previous.get("polish", {})
    captions = previous.get("captions", [])
    if (set(previous) - {"polish", "captions"} or set(polish) - {"gaps"}
            or ("gaps" in polish and not 3 <= polish["gaps"] <= 12)
            or any(set(c) not in ({"t", "lines"}, {"t", "lines", "words"}, {"t", "lines", "t0", "t1"}) for c in captions)):
        raise ValueError(STALE)
    # Keep the order. A pair moves existing words first, then wraps the new neighbour.
    fixes = list(captions)
    if any(c.join or c.replans for c in choices):
        plan_path = _file(Path(folder).resolve(), review.take.stem + "_edit.json")
        plan_path.write_text(json.dumps(changed(_read(plan_path), choices), indent=2), encoding="utf8")
    if any(c.gain or c.lift or c.look for c in choices):
        # make_edit.py starts from these when a plan is carried over (--repairs)
        work = Path(folder) / "_build" / review.take.stem
        work.mkdir(parents=True, exist_ok=True)
        (work / "repairs.json").write_text(json.dumps({"version": 1, "args": options(review, choices)}), encoding="utf8")

    for choice in choices:
        if choice.gaps:
            polish = {"gaps": choice.gaps}
        elif choice.pair:
            fixes.extend(choice.pair.commands)
        elif choice.caption:
            fixes.append(choice.caption)
    _write_cuts(Path(folder), review, choices)
    path = Path(folder) / "review_fixes.json"
    with path.open("x", encoding="utf8") as f:
        json.dump({"polish": polish, "captions": fixes}, f, indent=2)
    return path


class MissingAdjustment(ValueError):
    """A specific render failure that can safely be shown to the editor."""


def verify(folder, review, choices):
    """Some engine errors only produce a warning. Don't replace a kept edit with a missed fix."""
    root = Path(folder).resolve()
    stem = Path(review.params["take"]).stem
    log = _file(root, f"_build/{stem}_log.txt").read_text(encoding="utf8", errors="replace").splitlines()
    if not any(line.startswith("PLAN keeping the plan") for line in log):
        raise MissingAdjustment("The reviewed cuts were not reused.")
    gaps = next((c.gaps for c in choices if c.gaps), review.previous.get("polish", {}).get("gaps"))
    if gaps:
        # The audio tool can write a WAV, then fail before Blender selects it.
        if ("EDIT the mastering orders were NOT put on the voice" in log
                or log.count(f"EDIT POLISH gaps {gaps:g}") != len(review.params["shapes"])):
            raise MissingAdjustment("The room noise adjustment did not finish. Try again without that change.")
        for shape in review.params["shapes"]:
            if _file(root, f"_build/{stem}_{shape}_voice_polished.wav").stat().st_size <= 44:
                raise MissingAdjustment("The room noise adjustment produced no usable sound.")
    new = {}
    for shape in review.params["shapes"]:
        try:
            new[shape] = accounts.load(root / "_build" / f"{stem}_{shape}_segs.json")
        except (OSError, accounts.Unreadable):
            pass
    old = {}
    for shape in review.params["shapes"]:
        try:
            old[shape] = accounts.load(root.parent / review.folder / "_build" / f"{stem}_{shape}_segs.json")
        except (OSError, accounts.Unreadable):
            pass
    try:
        _verify_pictures(root, stem, review, choices, old, new)
        _verify_options(review, choices, old, new)
    except review_plan.Missing as why:
        raise MissingAdjustment(str(why)) from why
    _verify_captions(root, stem, review, choices, old, new)


def _verify_pictures(root, stem, review, choices, old, new):
    joins = [c.join for c in choices if c.join]
    replanned = any(c.replans for c in choices)
    if joins and not replanned:
        timeline = _read(_file(root, f"_build/{stem}_16x9_segs.json"))
        for join in joins:
            try:
                join.verify(timeline)
            except INVALID as exc:
                raise MissingAdjustment("The chosen framing or transition could not be verified.") from exc
    whole = len(new) == len(review.params["shapes"])
    if not whole and (replanned or any(a.version == 2 for a in new.values())):
        raise MissingAdjustment("The new version left no account of its pieces, so the changes could not be verified.")
    if not whole or not replanned and any(a.version != 2 for a in new.values()):
        return                               # a version made by an older engine, with older changes only: checked above
    before = _read(_file(root.parent, root.parent / review.folder / (stem + "_edit.json")))
    want = changed(before, choices)
    review_plan.compare_plan(want, _read(_file(root, stem + "_edit.json")))
    key = lambda s: (s["size"], s.get("face"), s.get("cam", 1), s.get("pick"))
    same = [key(s) for s in before["shots"]]
    moved = [i for i, s in enumerate(want["shots"]) if key(s) not in same]
    for shape, account in new.items():
        try:
            review_plan.compare_video(want, account, before, old.get(shape), moved)
        except review_plan.Missing as why:
            raise MissingAdjustment(f"{why} ({'Wide' if shape == '16x9' else 'Tall'} video.)") from why


def _verify_options(review, choices, old, new):
    for c in choices:
        for shape in review.params["shapes"] if c.gain or c.lift or c.look else ():
            if shape not in old or shape not in new:
                raise review_plan.Missing("The new version left no account of its pieces, so the changes could not be verified.")
        for shape in review.params["shapes"] if c.gain else ():
            level = lambda account: next((p["gain_db"] for p, s in zip((account.data.get("sound") or {}).get("pieces") or [], account.pieces) if s.pickup == c.gain[0] - 1), None)
            a, b = level(old[shape]), level(new[shape])
            if a is None or b is None or abs(b - a - c.gain[1]) > .11:
                raise review_plan.Missing("The line read again does not have the level you chose.")
        for shape in review.params["shapes"] if c.lift else ():
            a, b = [_light_of(e[shape], {"cam2": True}) for e in (old, new)]
            if not a or not b or any(abs(y / x - c.lift) > .02 for x, y in zip(a, b) if x):
                raise review_plan.Missing("The second camera does not have the light you chose.")
        for shape in review.params["shapes"] if c.look else ():
            for graded in {p["graded"] for p in new[shape].parts if p.get("graded") and p["kind"] in ("take", "cam2")} or {""}:
                have = dict(p.split("=", 1) for p in str(_maybe(Path(graded + ".json")).get("tweak") or "").split(",") if "=" in p)
                if c.look[0] not in have or abs(float(have[c.look[0]]) - c.look[1]) > .001:
                    raise review_plan.Missing("The picture does not have the look you chose.")


def _cues_of(account, srt):
    if account is not None and account.cues is not None:
        return [(c["t0"], c["t1"], list(c["lines"])) for c in account.cues]
    return list(_cues(srt)) if srt.is_file() else None


def _verify_captions(root, stem, review, choices, old_accounts, new_accounts):
    replacements = {c.cue: c.caption["lines"] for c in choices if c.caption}
    worded = {c.cue for c in choices if c.wording}
    paired = {old[0]: new for c in choices if c.pair for old, new in zip(c.pair.current, c.pair.proposed)}
    moved = any(c.cut or c.back for c in choices)
    for shape in review.params["shapes"]:
        name = f"{stem}_{shape}.srt"
        old = _cues_of(old_accounts.get(shape), root.parent / review.folder / name)
        new = _cues_of(new_accounts.get(shape), root / name)
        if old is None:
            if (replacements or paired) and shape == "16x9":
                raise MissingAdjustment("The new captions could not be compared with the ones before.")
            continue
        if new is None:
            raise MissingAdjustment("The new version has no captions.")
        at = lambda t, table: next((v for k, v in table.items() if abs(k - t) < .03), None)
        if moved:
            words = {i: at(t, replacements) for i, (t, _, _) in enumerate(old) if at(t, replacements)}
            try:
                review_plan.compare_words(old, new, [c.words for c in choices if c.cut], [c.words for c in choices if c.back], words)
            except review_plan.Missing as why:
                raise MissingAdjustment(str(why)) from why
            continue
        expected = [at(t, paired) or (t, end, at(t, replacements) or lines) for t, end, lines in old]
        plain = lambda rows, skip=(): [w for t, _, lines in rows if not any(abs(t - s) < .03 for s in skip) for w in " ".join(lines).split()]
        if plain(expected, worded) != plain(old, worded):
            raise MissingAdjustment("Caption words changed.")
        close = len(new) == len(expected) and all(abs(a[0] - b[0]) < .02 and abs(a[1] - b[1]) < .02 and a[2] == b[2] for a, b in zip(new, expected))
        if not close:
            raise MissingAdjustment("The new captions do not match the selected changes.")
