"""Changes a person picks in a review, made in a copy of the plan, and the proof that they arrived in the new version.
SPDX-License-Identifier: GPL-3.0-or-later

The plan is `<take>_edit.json` (docs/EDIT_DESCRIPTION.md). A change touches its own place only: no other cut moves and no
other shot gets another size. All times are take seconds unless they are called edit seconds.
"""
from copy import deepcopy
from dataclasses import dataclass

from . import timeline

SHORT = 3.0                                 # seconds: the check's own limit for a shot
SIZES = ("wide", "medium", "close")


class Impossible(ValueError):
    """This change cannot be made here. str() is for the person."""


def rate_of(plan):
    return timeline.exact(plan["fps"])


def on_frame(plan, t):
    rate = rate_of(plan)
    return round(float(round(t * rate) / rate), 3)


def cuts(plan):
    why = plan.get("cut_why") or []
    return [[float(c[0]), float(c[1]), why[i] if i < len(why) else "asked"] for i, c in enumerate(plan.get("cuts") or [])]


def _keep(plan, rows):
    rows.sort()
    plan["cuts"], plan["cut_why"] = [r[:2] for r in rows], [r[2] for r in rows]


# ---- where everything falls, from the plan alone
def pieces(plan):
    """The sound in order: {"kind", "t0", "t1", "pickup", "at"}. `t0`, `t1`: seconds in its own file, `at`: edit seconds."""
    out, last = [], float(plan["start"])
    picks = [(float(p["t0"]), float(p["t1"]), n) for n, p in enumerate(plan.get("pickups") or [])]
    gone = sorted([(a, b, None) for a, b, why in cuts(plan) if why != "pickup"] + picks, key=lambda g: g[:2])
    frame = 1 / float(rate_of(plan))
    for a, b, pick in [*gone, (float(plan["end"]), float(plan["end"]), None)]:
        if a - last > frame / 2:
            out.append({"kind": "take", "t0": last, "t1": a, "pickup": None})
        if pick is not None:
            p = plan["pickups"][pick]
            out.append({"kind": "pick", "t0": float(p["p0"]), "t1": float(p["p1"]), "pickup": pick})
        last = max(last, b)
    at = 0.0
    for p in out:
        p["at"] = at
        at += p["t1"] - p["t0"]
    return out


def pictures(plan):
    """The pieces of picture in order: {"kind", "shot", "t0", "t1", "at", "opens"}. `opens`: a stretch of sound starts here."""
    rate = float(rate_of(plan))
    out = []
    for piece in pieces(plan):
        if piece["kind"] == "pick":
            i = next((n for n, s in enumerate(plan["shots"]) if s.get("pick") == piece["pickup"]), None)
            out.append({"kind": "pick", "shot": i, "t0": piece["t0"], "t1": piece["t1"], "at": piece["at"], "opens": True})
            continue
        for i, shot in enumerate(plan["shots"]):
            a, b = max(piece["t0"], shot["t0"]), min(piece["t1"], shot["t1"])
            if "pick" not in shot and b - a > .5 / rate:
                out.append({"kind": "cam2" if shot.get("cam") == 2 else "take", "shot": i, "t0": a, "t1": b,
                            "at": piece["at"] + a - piece["t0"], "opens": abs(a - piece["t0"]) < 1 / rate})
    return out


def shot_at(plan, seconds):
    """The number of the shot on screen at this edit second, or None."""
    return next((p["shot"] for p in pictures(plan) if p["at"] <= seconds + .001 < p["at"] + p["t1"] - p["t0"]), None)


def cut_at(plan, seconds, reach=.5):
    """The cut nearest to this edit second."""
    seen = []
    for a, b in zip(pieces(plan), pieces(plan)[1:]):
        if a["kind"] == b["kind"] == "take" and abs(b["at"] - seconds) <= reach:
            hit = next((c for c in cuts(plan) if abs(c[0] - a["t1"]) < .05 and abs(c[1] - b["t0"]) < .05), None)
            if hit:
                seen.append((abs(b["at"] - seconds), hit))
    return min(seen)[1] if seen else None


def joined(plan, i):
    """The cut that shot i starts on, when the shot before it is on the same camera. Else None."""
    if not 0 < i < len(plan["shots"]):
        return None
    a, b = plan["shots"][i - 1], plan["shots"][i]
    if "pick" in a or "pick" in b or a.get("cam", 1) != b.get("cam", 1):
        return None
    return next((c for c in cuts(plan) if abs(c[0] - a["t1"]) < .06 and abs(c[1] - b["t0"]) < .06), None)


def _aims(plan, a, b):
    """With one picture size, two shots differ only in where they are aimed: does that differ?"""
    return bool(plan.get("one_size")) and a.get("face") != b.get("face")


def carried(shot):
    return bool(shot.get("join")) or shot.get("join_look") in ("cut", "left")


# ---- the changes
def soften(plan, shot, on, why="chosen in the review"):
    """A dissolve into this shot, or none"""
    for key in ("join", "soft", "join_measure", "join_refused"):
        shot.pop(key, None)
    if on:
        shot["join"], shot["soft"] = True, max(3, round(float(rate_of(plan)) / 6))
    shot["join_look"], shot["join_why"] = "dissolve" if on else "punch", why


def beside(plan, i):
    """Does shot i follow a shot of the same camera? With or without a cut between them: one size on both sides shows as a jump."""
    if not 0 < i < len(plan["shots"]):
        return False
    a, b = plan["shots"][i - 1], plan["shots"][i]
    return "pick" not in a and "pick" not in b and a.get("cam", 1) == b.get("cam", 1)


def resize(plan, i, size):
    """Another size for one shot, and for the shots that go on from it unseen"""
    resize_all(plan, {i: size})


def resize_all(plan, sizes):
    """{the number of a shot: its new size}, made together: one can be possible only with another"""
    shots, new, groups = plan["shots"], {}, []
    for i, size in sizes.items():
        if size not in SIZES or shots[i]["size"] == size:
            raise Impossible("The shot has that size.")
        group = [i]
        while group[-1] + 1 < len(shots) and carried(shots[group[-1] + 1]) and joined(plan, group[-1] + 1):
            group.append(group[-1] + 1)
        if any(new.get(n, size) != size for n in group):
            raise Impossible("Two sizes were asked for one shot.")
        new.update(dict.fromkeys(group, size))
        groups.append(group)
    after = lambda n: new.get(n, shots[n]["size"])
    for group in groups:
        for side in (group[0], group[-1] + 1):
            if beside(plan, side) and after(side - 1) == after(side) and not (side - 1 in new and side in new and carried(shots[side])):
                raise Impossible("The shot beside it has that size, so the cut between them would jump.")
    for group in groups:
        if carried(shots[group[0]]) and not (group[0] - 1 in new and after(group[0] - 1) == after(group[0])):
            soften(plan, shots[group[0]], False)
    for n, size in new.items():
        shots[n]["size"] = size
        shots[n]["why"] = f"Chosen in Studio review. {size.capitalize()} shot"


def dissolve(plan, i, on):
    shot, cut = plan["shots"][i], joined(plan, i)
    if not cut or bool(shot.get("join")) == on:
        raise Impossible("There is no cut inside one camera there.")
    if on and (plan["shots"][i - 1]["size"] != shot["size"] or _aims(plan, plan["shots"][i - 1], shot) or (cut[1] - cut[0]) * float(rate_of(plan)) < 5):
        raise Impossible("The two sides of this cut are framed differently.")
    soften(plan, shot, on)
    if not on:
        shot["join_look"] = "left"                   # nothing hides it now, and the check says so
    shot["why"] = "Chosen in Studio review. " + ("Dissolve" if on else "Straight cut")


def _hide(plan, i):
    """Shot i starts on a new cut. Another size of shot hides it where there is room for one, else a dissolve does."""
    if not joined(plan, i):
        return
    shots = plan["shots"]
    a, b = shots[i - 1], shots[i]
    if a["size"] != b["size"]:
        if carried(b):
            soften(plan, b, False)
        return
    if _aims(plan, a, b):                           # a dissolve would show two pictures at once
        soften(plan, b, False)
        b["join_look"] = "left"
        return
    after = shots[i + 1] if i + 1 < len(shots) else None
    used = [z for z in ("wide", "medium") if any(s["size"] == z and s.get("cam", 1) == b.get("cam", 1) for s in shots)]
    other = next((z for z in used if z != b["size"]), None)
    long = min(a["t1"] - a["t0"], b["t1"] - b["t0"]) >= SHORT
    if other and long and not (after and (joined(plan, i + 1) and after["size"] == other or carried(after))):
        soften(plan, b, False)
        b["size"] = other
    else:
        soften(plan, b, True)


def cut(plan, t0, t1, why="asked"):
    """Take a stretch out of the plan. The shots around it end and start there; the others stay."""
    t0, t1 = on_frame(plan, t0), on_frame(plan, t1)
    if not float(plan["start"]) - .001 <= t0 < t1 <= float(plan["end"]) + .001:
        raise Impossible("That is not inside the video.")
    if any(t0 < float(p["t1"]) and float(p["t0"]) < t1 for p in plan.get("pickups") or []):
        raise Impossible("That line was read again. Take the new reading out first.")
    rows, near = [], [c for c in cuts(plan) if c[2] != "pickup" and c[0] <= t1 + .02 and t0 <= c[1] + .02]
    for c in near:
        t0, t1 = min(t0, c[0]), max(t1, c[1])
        why = "asked" if c[2] != "pause" else why
    rows = [c for c in cuts(plan) if c not in near] + [[t0, t1, why]]
    shots, new = [], None
    for s in plan["shots"]:
        if "pick" in s or s["t1"] <= t0 or t1 <= s["t0"]:
            if new is None and s["t0"] >= t1 - .001 and "pick" not in s:
                new = len(shots)
            shots.append(s)
            continue
        before, after = dict(s, t1=t0), dict(deepcopy(s), t0=t1)
        if before["t1"] - before["t0"] > .02:
            shots.append(before)
        if after["t1"] - after["t0"] > .02:
            if s["t0"] < t0:                        # its own start stays with the first half
                soften(plan, after, False)
            after["why"] = "after a cut chosen in Studio review"
            new = len(shots) if new is None else new
            shots.append(after)
    if not shots:
        raise Impossible("That is all of the video. Leave some of it in.")
    plan["shots"] = shots
    _keep(plan, rows)
    if new is not None:
        _hide(plan, new)
    return t0, t1


def restore(plan, t0, t1):
    """Put a cut stretch back. The shot after it starts earlier."""
    rows = cuts(plan)
    hit = next((c for c in rows if abs(c[0] - t0) < .02 and abs(c[1] - t1) < .02 and c[2] != "pickup"), None)
    if not hit:
        raise Impossible("That cut is not there any more.")
    rows.remove(hit)
    shots = plan["shots"]
    i = next((n for n, s in enumerate(shots) if "pick" not in s and abs(s["t0"] - hit[1]) < .06), None)
    before = next((s for s in shots if "pick" not in s and abs(s["t1"] - hit[0]) < .06), None)
    if i is None and before is None:
        raise Impossible("The shots around that cut do not fit it any more.")
    if i is None:
        before["t1"] = hit[1]
    else:
        s = shots[i]
        if before is not None and before.get("cam", 1) == s.get("cam", 1) and before["size"] == s["size"] and not _aims(plan, before, s):
            before["t1"] = s["t1"]                  # one shot again
            shots.pop(i)
        else:
            s["t0"] = hit[0]
            for key in ("join", "soft", "join_look", "join_why", "join_measure", "join_refused"):
                s.pop(key, None)
            if before is not None and before.get("cam", 1) == s.get("cam", 1) and _aims(plan, before, s):
                s["join_look"] = "left"         # the picture follows the speaker there
    _keep(plan, rows)


# ---- the proof
@dataclass
class Missing(Exception):
    """str() names what is not as it was chosen."""
    text: str

    def __str__(self):
        return self.text


def compare_plan(expected, actual):
    """The engine may only have carried this plan over."""
    near = lambda a, b: len(a) == len(b) and all(abs(x - y) < .002 for p, q in zip(a, b) for x, y in zip(p[:2], q[:2]))
    if not near(cuts(expected), cuts(actual)):
        raise Missing("The cuts are not the ones you chose.")
    key = lambda s: (s["size"], s.get("cam", 1), s.get("pick"), bool(s.get("join")))
    if not near([[s["t0"], s["t1"]] for s in expected["shots"]], [[s["t0"], s["t1"]] for s in actual["shots"]]) \
            or [key(s) for s in expected["shots"]] != [key(s) for s in actual["shots"]]:
        raise Missing("The shots are not the ones you chose.")


def compare_video(plan, account, old_plan=None, old=None, changed=()):
    """The description of the new video against its plan. With the old plan and description also: no other framing moved.
    `account`, `old`: timeline.Timeline. `changed`: numbers of the shots, in the new plan, that were meant to change."""
    rate = float(account.rate)
    want = pieces(plan)
    if [p["kind"] for p in want] != [p.kind for p in account.pieces] or any(
            abs(p["t0"] - q.start) > 1.6 / rate or abs(p["t1"] - q.end) > 1.6 / rate for p, q in zip(want, account.pieces)):
        raise Missing("The sound does not follow the cuts you chose.")
    shown = pictures(plan)
    if len(shown) != len(account.parts):
        raise Missing("The shots of the video are not the ones in its plan.")
    placed = {}
    if old is not None and old.version == 2:
        before = pictures(old_plan)
        if len(before) == len(old.parts):
            placed = {(s["kind"], s["size"], tuple(s["face"])): q for p, q in zip(before, old.parts)
                      if p["shot"] is not None for s in [dict(old_plan["shots"][p["shot"]], kind=p["kind"])] if s.get("face")}
    last = None
    soft = {d["rec"] for d in account.data.get("soft") or []}
    for p, q in zip(shown, account.parts):
        shot = plan["shots"][p["shot"]] if p["shot"] is not None else {}
        at = "%d:%04.1f" % divmod(p["at"], 60)
        if p["kind"] != q["kind"] or abs(q["n"] - (p["t1"] - p["t0"]) * rate) > 2.1 or abs(q["rec"] - p["at"] * rate) > 2.1:
            raise Missing(f"The shot at {at} is not where it should be.")
        if shot and q.get("size") != shot["size"]:
            raise Missing(f"The shot at {at} does not have the size it should have.")
        carries = bool(shot.get("join")) and p["opens"] and last not in (None, p["shot"]) and p["kind"] != "pick" and "pick" not in plan["shots"][last]
        if carries != (bool(q.get("soft")) or q["rec"] in soft):
            raise Missing(f"The dissolve at {at} is " + ("missing." if carries else "there, and it was not chosen."))
        was = placed.get((p["kind"], shot.get("size"), tuple(shot.get("face") or ())))
        if was and p["shot"] not in changed and any(abs(was[k] - q[k]) > (.002 if k == "scale" else 1) for k in ("scale", "cx", "cy")):
            raise Missing(f"The framing of the shot at {at} changed, and it was not chosen.")
        last = p["shot"]


def compare_words(old, new, gone=(), back=(), changed=()):
    """Captions before and after, each a list of (t0, t1, lines). Words may leave (`gone`) or come back (`back`) only as
    chosen. `changed`: {number of an old caption: its new words}."""
    import difflib
    tokens = lambda lines: [w for w in " ".join(lines).split()]
    key = lambda w: "".join(ch for ch in w.casefold() if ch.isalnum())
    want = [w for i, (_, _, lines) in enumerate(old) for w in tokens(changed[i] if changed and i in changed else lines)]
    have = [w for _, _, lines in new for w in tokens(lines)]
    lost, extra = [], []
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, list(map(key, want)), list(map(key, have)), autojunk=False).get_opcodes():
        if op != "equal":
            lost += map(key, want[a0:a1])
            extra += map(key, have[b0:b1])
    out, into = [key(w) for w in " ".join(gone).split()], [key(w) for w in " ".join(back).split()]
    spare = lambda some, allowed: [w for w in some if w and (w not in allowed or allowed.remove(w))]
    if spare(lost, list(out)):
        raise Missing("Words are missing from the captions that were not cut.")
    if spare(extra, list(into)):
        raise Missing("The captions show words that were not chosen.")
