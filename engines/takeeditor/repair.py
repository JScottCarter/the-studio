"""Decide which faults of an edit can be mended, and how. Changes nothing itself (docs/EDIT_DESCRIPTION.md, Repairs).

    <python> repair.py --problems <file> [<file> ...] --plan <take>_edit.json --segs <take>_<shape>_segs.json --state <file> --out <file>

<file>: what qa_predict.py or qa_edit.py wrote. The state holds the options in force: {"args": {...}}, and may hold
"refused" (keys of repairs that were tried and were no better: never proposed again) and "look" (the look's sliders:
without them the look is left alone). Writes {"version", "args", "fixed", "left", "keys"}: `text` is the fault as it was
found, `how` in "fixed" says what was done about it.

The rules: a spoken word is never touched. What is cut lies in measured silence, clear of every word and of every voice
too quiet for the level to show. Of two repairs near each other only one is made at a time, so they cannot undo each
other. Each has a limit. What is left says why, and what a person can do. Standard library only.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse, json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from align_words import SIGNS
from qa_predict import DEAD, DEAD_FAIL, LEVELS, LONG, SAME_SCALE, SHORT, mmss, shots_in
try: from jump_look import SOFT_AREA, SOFT_LANDMARKS      # what a dissolve can hide, as the plan measures it
except ImportError: SOFT_LANDMARKS, SOFT_AREA = 0.04, 0.06

KEEP, AFTER, BEFORE = 0.65, 0.30, 0.35     # seconds of a shortened pause that stay: in all, after the last word, before the next
LEAST = 0.30                               # a cut that takes less is not worth a join
CLEAR, UNSURE, QUIET = 0.04, 0.15, 0.05    # how far a cut stays from a word, from a word whose edge was not measured, from a quiet voice
NEAR = 0.4                                 # two takes on one moment are the same repair when closer than this
BESIDE = 4.0                               # seconds: plan_edit.py's own --min-piece, the room it wants between two cuts
APART = 3.0                                # seconds between two repairs made at once
MOST_LATE, MOST_GAIN, LIFT = 0.5, 12.0, (0.8, 1.4)
LISTS = ("cut", "no_pause_cut", "join", "shot_fix")
SIZES = ("wide", "medium", "close")


# ---- the options as make_edit.py takes them, and as lists
def items(v): return [str(x).strip() for x in (v if isinstance(v, list) else str(v or "").split(",")) if str(x).strip()]


def read_args(args):
    pairs = lambda v: [p.split("=", 1) for p in items(v) if "=" in p]
    args = args or {}
    return {"cut": [tuple(float(x) for x in p.split("-")) for p in items(args.get("cut"))],
            "no_pause_cut": [float(v) for v in items(args.get("no_pause_cut"))], "join": [float(v) for v in items(args.get("join"))],
            "shot_fix": [(float(t), v.strip().lower()) for t, v in pairs(args.get("shot_fix"))],
            "late_add": {int(c): float(v) for c, v in pairs(args.get("late_add"))}, "pick_gain": {int(c): float(v) for c, v in pairs(args.get("pick_gain"))},
            "cam2_lift": float(args.get("cam2_lift") or 1.0), "look_tweak": {k.strip(): float(v) for k, v in pairs(args.get("look_tweak"))}}


def write_args(st):
    out = {"cut": ",".join("%.3f-%.3f" % c for c in sorted(st["cut"])), "no_pause_cut": ",".join("%.2f" % t for t in sorted(st["no_pause_cut"])),
           "join": ",".join("%.2f" % t for t in sorted(st["join"])), "shot_fix": ",".join("%.2f=%s" % f for f in st["shot_fix"]),
           "late_add": ",".join("%d=%.3f" % kv for kv in sorted(st["late_add"].items())), "pick_gain": ",".join("%d=%+.1f" % kv for kv in sorted(st["pick_gain"].items())),
           "look_tweak": ",".join("%s=%g" % kv for kv in sorted(st["look_tweak"].items()))}
    if abs(st["cam2_lift"] - 1) > 1e-6: out["cam2_lift"] = round(st["cam2_lift"], 3)
    return {k: v for k, v in out.items() if v != ""}


# ---- keys: the kind of repair and its moment in the take, which do not change when the edit does
def key(code, what, t=None): return "%s:%s" % (code, what) + ("" if t is None else "@%.1f" % t)


def known(k, keys):
    """is this one of them, give or take a moment?"""
    name, _, t = k.partition("@")
    return any(n == name and (t == u or t and u and abs(float(t) - float(u)) <= NEAR) for n, _, u in (x.partition("@") for x in keys))


def score(problems):
    """(faults, warnings): smaller is better"""
    return sum(p["level"] == "FAIL" for p in problems), sum(p["level"] == "WARN" for p in problems)


# ---- times
def to_take(t, segs):
    """edit second -> (take second, number of the piece); None inside a line read again"""
    for n, (kind, s0, s1, _i, _g, e0) in enumerate(segs):
        if e0 - 1e-6 <= t <= e0 + s1 - s0 + 1e-6: return (s0 + t - e0, n) if kind == "take" else None
    return None


def cuts_of(plan):
    why = plan.get("cut_why") or []
    return [(c[0], c[1], why[i] if i < len(why) else "asked") for i, c in enumerate(plan.get("cuts") or [])]


def unsure(w):
    """may a cut fall beside this word, before it and after it?"""
    if w.get("from") == "script": return True, True
    ok = w.get("edge_ok")
    return tuple(v is False for v in ok) if isinstance(ok, list) and len(ok) == 2 else (w.get("cut_ok") is False,) * 2


def blocked(words, spans, gone):
    """[(t0, t1, word or None)]: where no cut may reach. `gone`: what is cut already with a person's or the restart rule's say"""
    out = []
    for w in words:
        if any(a - 0.02 <= w["t0"] and w["t1"] <= b + 0.02 for a, b in gone): continue
        u0, u1 = unsure(w); out.append((w["t0"] - (UNSURE if u0 else CLEAR), w["t1"] + (UNSURE if u1 else CLEAR), w))
    return out + [(a - QUIET, b + QUIET, None) for a, b in spans if not any(c - 0.02 <= a and b <= d + 0.02 for c, d in gone)]


def free(x, y, walls):
    """the longest stretch of x to y that no wall reaches, and the first wall in the way"""
    hit = sorted(w for w in ((max(a, x), min(b, y), n) for n, (a, b, _w) in enumerate(walls)) if w[1] > w[0])
    best, at = (x, x), x
    for a, b, _n in hit + [(y, y, None)]:
        if a - at > best[1] - best[0]: best = (at, a)
        at = max(at, b)
    return best, (walls[hit[0][2]][2] or {}) if hit else None


# ---- one rule for each fault. Each gives (key, what it does in words, the change, the take seconds it is about), or the reason there is none
class Left(Exception): pass


LISTEN = "Listen there, and cut it yourself if it should go."


class Edit:
    """The plan, one description of it and the options in force"""

    def __init__(self, plan, S, words=(), spans=(), state=None):
        state = state or {}
        self.plan, self.S, self.segs, self.words, self.spans = plan, S, S["segs"], words, [tuple(s) for s in spans]
        self.now, self.refused, self.look = read_args(state.get("args")), list(state.get("refused") or []), state.get("look")
        self.cuts = cuts_of(plan); self.shots = shots_in(plan, S); self.parts = S["parts"]; self.fps = S["fps"]
        self.given = (S.get("sound") or {}).get("voice_kind") == "given"

    def shot(self, t):
        """the number of the shot on screen at this edit second"""
        f = math.floor(t * self.fps + 0.01)
        return next((i for i, p in enumerate(self.parts) if p["rec"] <= f < p["rec"] + p["n"]), len(self.parts) - 1)

    def planned(self, i):
        s = self.shots[i]
        if "t0" not in s: raise Left("This edit's shots do not match its plan any more. Make the video again.")
        return s

    def between(self, i):
        """the cut between shot i-1 and shot i of one camera, or None"""
        if not 0 < i < len(self.shots): return None
        p, s = self.shots[i - 1], self.shots[i]
        if "t0" not in s or p.get("cam") != s.get("cam") or "pick" in p or "pick" in s: return None
        return next((c for c in self.cuts if abs(c[1] - s["t0"]) < 0.06 and abs(c[0] - p["t1"]) < 0.06), None)

    def straight(self, i):
        """does shot i go on where shot i-1 stopped, with nothing cut out?"""
        return 0 < i < len(self.shots) and self.shots[i - 1].get("cam") == self.shots[i].get("cam") and abs(self.shots[i]["t0"] - self.shots[i - 1]["t1"]) < 0.06 \
            and "pick" not in self.shots[i] and "pick" not in self.shots[i - 1]

    def carried(self, i): return bool(self.shots[i].get("join")) or self.shots[i].get("join_look") in ("cut", "left")

    def joined(self, c): return any(c[0] - 0.3 <= t <= c[1] + 0.3 for t in self.now["join"])

    def may_join(self, i):
        """can the shot before go on through this cut? Not twice, and not where the plan looked and the person moves"""
        c, s = self.between(i), self.shots[i]; m = s.get("join_measure")
        moves = "join_refused" in s or s.get("join_look") == "left" or bool(m) and (m["hands"] or m["eyes"] or m["opposite"] or m["soft_landmarks"] > SOFT_LANDMARKS or m["soft_area"] > SOFT_AREA)
        return bool(c) and not self.joined(c) and not moves

    def asked_size(self, i): return any(self.shots[i]["t0"] <= t < self.shots[i]["t1"] for t, _v in self.now["shot_fix"])

    def scale(self, size, camera):
        return next((p["scale"] for p in self.parts if p["size"] == size and p["kind"] == ("cam2" if camera == 2 else "take")), None)


def dead_air(p, e):
    edge = p["data"].get("edge")
    if edge: raise Left("The Studio does not move where the video %s by itself." % ("ends" if edge == "end" else "starts"))
    if e.given: raise Left("The video uses a finished voice file. A cut would move the picture away from it.")
    if e.words is None: raise Left("The timed words of this recording are not there, so nothing is cut.")
    if e.plan.get("pauses") == "keep": raise Left("You asked to keep every pause as recorded.")
    e0, e1 = p["t0"], p["t1"]; A, B = to_take(e0 + 0.02, e.segs), to_take(e1 - 0.02, e.segs)
    if not A or not B or any(s[0] == "pick" for s in e.segs[A[1]:B[1] + 1]): raise Left("It is beside a line that was read again. Choose other seconds for that line.")
    a, b = A[0] - 0.02, B[0] + 0.02
    cuts = [c for c in e.cuts if a < c[1] and c[0] < b]                            # the silence can run on through cuts that are there
    if any(c[2] in ("turn", "pickup") for c in cuts): raise Left("The camera changes in this pause. " + LISTEN)
    left, right = (cuts[0][0] - a, b - cuts[-1][1]) if cuts else (None, None)
    if cuts:
        before = min(left, max(AFTER, KEEP - right)); x, y = a + before, b - (KEEP - before)
        if y < cuts[-1][1]: y = cuts[-1][1]
    else: x, y = a + AFTER, b - BEFORE
    asked = e.now["cut"]; restart = [c[:2] for c in cuts if c[2] == "restart"]
    walls = blocked(e.words, e.spans, asked + restart); mine = []
    inside = next((w for w in walls if a < w[0] + UNSURE and w[1] - UNSURE < b and w[1] - w[0] < b - a), None)
    if inside: raise Left(why_not(inside[2] or {}, e, a, b))         # something is said in this silence, or it is not known where
    # a first try that was cut out stays its own cut: only the silence beside it is added
    todo, at = [], x
    for c in sorted(restart): todo.append((at, c[0])); at = c[1]
    for s0, s1 in todo + [(at, y)]:
        if s1 - s0 < 0.05: continue
        got, wall = free(s0, s1, walls)
        if any(c[2] != "restart" and s0 <= c[0] and c[1] <= s1 and not (got[0] <= c[0] + 1e-6 and c[1] <= got[1] + 1e-6) for c in cuts) or got[1] - got[0] < 0.05:
            raise Left(why_not(wall, e, a, b))
        mine.append(got)
    gone = sum(d - c for c, d in mine) - sum(c[1] - c[0] for c in cuts if c[2] != "restart")
    stays = e1 - e0 - gone; aim = DEAD if e1 - e0 <= DEAD_FAIL else DEAD_FAIL
    if gone < LEAST or stays > aim: raise Left(why_not(free(x, y, walls)[1], e, a, b))
    x, y = min(c for c, _ in mine), max(d for _, d in mine)
    # where the cut leaves a shot too short, the shot before goes on through it
    i, j = e.shot(e0 + 0.02), e.shot(e1 - 0.02); join = []
    s, t = e.planned(i), e.planned(j)
    run0, run1 = x - s["t0"], t["t1"] - y
    while i > 0 and e.carried(i): i -= 1; run0 += e.shots[i]["t1"] - e.shots[i]["t0"]
    k = j
    while k + 1 < len(e.shots) and e.carried(k + 1): k += 1; run1 += e.shots[k]["t1"] - e.shots[k]["t0"]
    for short_, n in ((run0 < SHORT + 0.1, i), (run1 < SHORT + 0.1 and k < len(e.shots) - 1, k + 1)):
        # At the cut on the other side the plan has compared the frames already. At the new one it is only a hope.
        if short_: join.append(round(e.between(n)[0] if e.may_join(n) and e.shots[n].get("join_measure") else x, 2))
    # the plan leaves an automatic cut out when another is asked for close to it: the ones that are there are asked for too
    for c in e.cuts:
        if c[2] == "pause" and x - BESIDE < c[1] and c[0] < y + BESIDE and not (x <= c[0] and c[1] <= y):
            if free(c[0], c[1], walls)[0] != (c[0], c[1]): raise Left("Another pause close to it was shortened, and both cannot be. " + LISTEN)
            mine.append(c[:2])

    def go(st):
        out = []
        for c in sorted(mine + st["cut"]):
            if out and c[0] <= out[-1][1] + 0.02: out[-1] = (out[-1][0], max(out[-1][1], c[1]))
            else: out.append(tuple(c))
        st["cut"] = [(round(c, 3), round(d, 3)) for c, d in out]
        st["join"] += [t for t in join if not any(abs(t - u) < 0.3 for u in st["join"])]
    return key("dead_air", "cut", a), "The pause of %.1f s at %s was shortened to %.1f s. No word was touched." % (e1 - e0, mmss(e0), stays), go, (a, b)


def why_not(wall, e, a, b):
    alone = next((str(l[2]) for l in e.plan.get("left_alone") or [] if l[0] < b and a < l[1]), None)
    if wall and wall.get("w"): return "Where \"%s\" is spoken is not certain enough to cut beside it. %s" % (wall["w"].strip(".,;:?!"), LISTEN)
    if wall is not None: return "Someone speaks very quietly there. " + LISTEN
    return alone[:1].upper() + alone[1:] + ". " + LISTEN if alone else "There is too little silence in it to cut safely. " + LISTEN


def short_shot(p, e):
    i = e.shot(p["t0"] + 0.02); e.planned(i)
    first = last = i
    while first > 0 and e.carried(first): first -= 1
    while last + 1 < len(e.shots) and e.carried(last + 1): last += 1
    t = e.shots[first]["t0"]; ends = [(n, e.between(n)) for n in (first, last + 1)]
    ends = sorted([(c[1] - c[0], n, c) for n, c in ends if c], key=lambda q: q[0])
    about = (e.shots[first]["t0"], e.shots[last]["t1"]); said = "The short shot at %s" % mmss(p["t0"])
    # The pause beside it comes back, when that does not make dead air of it
    if not e.given and e.plan.get("pauses") != "tighter":
        for gone, n, c in ends:
            k = key("short_shot", "uncut", c[0])
            if c[2] == "pause" and gone + KEEP <= DEAD and not known(k, e.refused):
                return k, said + " is longer now: the pause beside it is back.", (lambda st, m=round((c[0] + c[1]) / 2, 2): st["no_pause_cut"].append(m)), about
    for gone, n, c in ends:
        k = key("short_shot", "join", c[0])
        if e.may_join(n) and not known(k, e.refused):
            return k, said + " is part of the shot beside it now.", (lambda st, m=round(c[0], 2): st["join"].append(m)), about
    # nothing is cut beside it: it takes the size of its neighbor and becomes one shot with it
    for n, m, far, there in ((first, first - 1, last + 1, last + 1), (last + 1, last + 1, first, first - 1)):
        if not e.straight(n) or first != last or e.asked_size(first): continue
        size = e.shots[m]["size"]; k = key("short_shot", "size", t)
        if known(k, e.refused): continue
        if 0 <= there < len(e.shots) and e.between(far) and e.shots[there]["size"] == size and not e.joined(e.between(far)): continue      # that would make a jump there
        return k, said + " is part of the shot beside it now.", (lambda st, v=(round((about[0] + about[1]) / 2, 2), size): st["shot_fix"].append(v)), about
    if p["data"].get("camera") == 2: raise Left("The second camera is on for this line only. Choose another camera for it in the review, or leave it.")
    raise Left("You move at the cuts beside it, so it cannot be made one with its neighbors unseen. Watch it, and put the pause back if it feels rushed.")


def other_size(e, i, taken):
    """a size for shot i that looks different from its neighbors"""
    cam = e.shots[i].get("cam", 1); now = [e.scale(z, cam) for z in taken]
    for z in SIZES:
        s = e.scale(z, cam)
        if z not in taken and s and all(v and max(s, v) / min(s, v) >= SAME_SCALE for v in now): return z
    return None


def jump(p, e):
    i = e.shot(p["t0"] + 0.02); s = e.planned(i); c = e.between(i)
    if not c and e.plan.get("one_size"): raise Left("The picture follows you there, because you moved to another place. Watch it.")
    if not c: raise Left("Watch it. A change of size on one side would hide it.")
    about = (c[0], c[1]); at = mmss(p["t0"])
    if e.may_join(i) and not known(key("jump", "join", c[0]), e.refused):
        return key("jump", "join", c[0]), "The jump at %s is hidden by a short blend." % at, (lambda st, m=round(c[0], 2): st["join"].append(m)), about
    if e.plan.get("one_size"): raise Left("You move in the part that was cut, so the picture jumps a little. Put that part back, or leave it.")
    k = key("jump", "size", s["t0"])
    if not e.asked_size(i) and not known(k, e.refused):
        near = {e.shots[i - 1]["size"]} | ({e.shots[i + 1]["size"]} if i + 1 < len(e.shots) and e.shots[i + 1].get("cam") == s.get("cam") else set())
        z = other_size(e, i, near)
        if z: return k, "The jump at %s is hidden by another size of shot." % at, (lambda st, v=(round((s["t0"] + s["t1"]) / 2, 2), z): st["shot_fix"].append(v)), about
    raise Left("You move in the part that was cut, and no other size of shot hides it. Put that part back, or leave it.")


def head_edge(p, e):
    d = p["data"]
    if d.get("edge") == "none": raise Left("The Studio could not see a face there. Watch it.")
    if d.get("in_recording"): raise Left("The recording itself ends there. More room above the head is needed when you record.")
    if d.get("framing") == "wide" or not d.get("framing"): raise Left("The shot is as wide as it can be. Watch it, or record with more room around you.")
    i = e.shot((p["t0"] or 0) + 0.001); last = i
    while i > 0 and e.shots[i].get("join"): i -= 1               # a shot that goes on through a cut has the size of the one it began as
    while last + 1 < len(e.shots) and e.shots[last + 1].get("join"): last += 1
    s = e.planned(i); k = key("head_edge", "wide", s["t0"])
    if e.asked_size(i): raise Left("The size of this shot was set already. Choose a wider one in the review if the head needs more room.")
    beside = [e.shots[m]["size"] for n, m in ((i, i - 1), (last + 1, last + 1)) if e.between(n) or e.straight(n)]; half = key("head_edge", "medium", s["t0"])
    # where the widest cannot stand, one step wider still gives the head more room than a close shot
    step = (half, "The shot at %s is a little wider, so the head has more room." % mmss(p["t0"]), lambda st, v=(round((s["t0"] + s["t1"]) / 2, 2), "medium"): st["shot_fix"].append(v), (s["t0"], s["t1"])) \
        if s["size"] == "close" and "medium" not in beside and not known(half, e.refused) else None
    if known(k, e.refused):
        if step: return step
        raise Left("A wider shot was tried, and it was no better.")
    joins = []
    for n, m in ((i, i - 1), (last + 1, last + 1)):              # beside another wide shot the cut would jump
        c = e.between(n)
        if c and e.shots[m]["size"] == "wide" and not e.carried(n):
            if not e.may_join(n) and step: return step
            if not e.may_join(n): raise Left("A wider shot would jump at the cut beside it. Watch it, and choose.")
            joins.append(round(c[0], 2))
    lo, hi = i, last                                             # with nothing cut between, wide beside wide becomes one shot
    one = lambda n, m: 0 < n < len(e.shots) and e.shots[m]["size"] == "wide" and e.straight(n) and not e.shots[n].get("join")
    while one(lo, lo - 1): lo -= 1
    while one(hi + 1, hi + 1): hi += 1
    if hi > lo and sum(q["t1"] - q["t0"] for q in e.shots[lo:hi + 1]) > LONG:
        if step: return step
        raise Left("A wider shot would become one with the shots beside it, and last too long. Watch it, and choose.")
    group = [(round((s["t0"] + s["t1"]) / 2, 2), "wide")]

    def go(st): st["shot_fix"] += group; st["join"] += joins
    return k, "The shot at %s is wider, so the head has room." % mmss(p["t0"]), go, (s["t0"], s["t1"])


def lip_sync(p, e):
    d = p["data"]; cam = d.get("camera")
    if d.get("what") != "lips": raise Left("The pieces of picture and sound do not sit where they should. Make the video again.")
    if d.get("outside"): raise Left("This recording comes from somewhere else, so its picture is left where it was. Watch the lips and decide.")
    if cam not in (1, 2): raise Left("A line read again is too short to correct by its lips. Watch it.")
    total = e.now["late_add"].get(cam, 0.0) + d["late"]
    if abs(total) > MOST_LATE: raise Left("It is off by more than the Studio corrects by itself. Watch the lips.")
    k = key("lip_sync", "camera %d by %+.0f ms" % (cam, d["late"] * 1000))
    if known(k, e.refused): raise Left("Moving the picture was tried, and it was no better.")
    return k, "The %s camera's picture was moved by %.0f ms to meet the sound." % ("second" if cam == 2 else "main", abs(d["late"] * 1000)), \
        lambda st: st["late_add"].update({cam: round(total, 3)}), None


def pickup_level(p, e):
    d = p["data"]; n = d.get("pickup", 0) + 1
    if e.given: raise Left("The video uses a finished voice file. Change the level there.")
    if d.get("what") == "click": raise Left("Choose slightly other seconds for that line, inside a pause.")
    if d.get("what") != "level": raise Left("The two recordings sound different there. Read the line again in the same place, or leave it.")
    total = e.now["pick_gain"].get(n, 0.0) - p["measured"]
    if abs(total) > MOST_GAIN: raise Left("The two recordings are too far apart in level. Read the line again closer to the microphone.")
    k = key("pickup_level", "%d by %+.0f" % (n, -p["measured"]))
    if known(k, e.refused): raise Left("Another level was tried, and it was no better.")
    return k, "The line read again at %s is as loud as the words around it now." % mmss(p["t0"]), lambda st: st["pick_gain"].update({n: round(total, 1)}), None


def camera_light(p, e):
    d = p["data"]
    if d.get("what") != "two cameras": raise Left("Light and color are yours to choose. Try another look, or change its sliders in the review.")
    if not d.get("b2") or d["b2"] <= 0.05: raise Left("The second camera is too dark to correct.")
    new = round(min(LIFT[1], max(LIFT[0], e.now["cam2_lift"] * d["b1"] / d["b2"])), 3); k = key("camera_light", "lift %.2f" % new)
    if abs(new - e.now["cam2_lift"]) <= 0.02 or known(k, e.refused): raise Left("The second camera is changed as far as the Studio goes by itself. More light on that side helps.")
    return k, "The second camera is %s now, to match the main one." % ("brighter" if new > e.now["cam2_lift"] else "darker"), lambda st: st.update(cam2_lift=new), None


def black(p, e):
    if p["data"].get("recording") is not None and p["measured"] is not None and p["data"]["recording"] >= p["data"].get("limit", 0.35):
        raise Left("The recording itself is this dark. More light helps.")
    if not isinstance(e.look, dict): raise Left("The look makes much of the picture black. Raise Blacks and Shadows, or choose a softer look.")
    if not e.look: raise Left("No look is on, so the recording itself is this dark. More light helps.")
    own = {k: float(e.look.get(k) or 0) for k in ("Blacks", "Shadows")}; now = {k: e.now["look_tweak"].get(k, v) for k, v in own.items()}
    step = 50 if p["measured"] > 0.40 else 20                  # at most 50 above the look's own, never above 0
    new = {k: min(now[k] + step, own[k] + 50, max(0.0, now[k])) for k in own}; k = key("black", "%g %g" % (new["Blacks"], new["Shadows"]))
    if any(new[c] > now[c] + 0.5 for c in own) and not known(k, e.refused):
        return k, "The darkest parts of the look were raised a little. Your look itself is not changed.", lambda st: st["look_tweak"].update({c: v for c, v in new.items() if v > now[c] + 0.5}), None
    # What is left is made by contrast and by a darker picture: a quarter less of both, which is
    # often enough and leaves the face as the look has it, then half, then a quarter of the one and none of the other.
    for part, dim in ((0.75, 0.75), (0.5, 0.5), (0.25, 0.0)) if p["level"] == "FAIL" else ():
        full = {k_: float(e.look.get(k_) or 0) for k_ in ("Contrast", "Exposure")}; at = {k_: e.now["look_tweak"].get(k_, v) for k_, v in full.items()}
        more = {c: v for c, v in {"Blacks": min(0.0, own["Blacks"] + 50), "Shadows": min(0.0, own["Shadows"] + 50)}.items() if v > now[c] + 0.5}
        if full["Contrast"] > 0 and full["Contrast"] * part < at["Contrast"] - 0.5: more["Contrast"] = round(full["Contrast"] * part, 1)
        if full["Exposure"] < 0 and full["Exposure"] * dim > at["Exposure"] + 0.02: more["Exposure"] = round(full["Exposure"] * dim, 2) + 0.0
        k = key("black", "softer %g" % part)
        if ("Contrast" in more or "Exposure" in more) and not known(k, e.refused):
            return k, "The look was made softer, because it turned too much of the picture black. Your look itself is not changed.", lambda st, v=more: st["look_tweak"].update(v), None
    raise Left("The look is softened as far as the Studio goes by itself. Choose a softer look.")


RULES = {"dead_air": dead_air, "jump": jump, "short_shot": short_shot, "head_edge": head_edge, "lip_sync": lip_sync, "pickup_level": pickup_level, "camera_light": camera_light, "black": black}
WHY = {"caption_time": "Change this caption in Cuts and captions.", "caption_fit": "Break its lines another way in Cuts and captions.",
       "caption_words": "Read it, and correct it in Cuts and captions.", "loudness": "Listen to the video. Its loudness is set when it is made, so make it again if it is wrong.",
       "clipping": "Record a little quieter. What is distorted in the recording cannot be brought back.", "missing_frames": "See that every recording is in its place, and make the video again.",
       "pickup_color": "The two recordings are lit differently. Read the line again in the same light, or leave it."}
SPARE = "The Studio has no safe repair for this. Watch it and decide."


ABOUT = ("camera", "pickup", "what", "part", "framing")           # what tells two faults of one kind apart, beside their moment


def same(p, q):
    """one fault, said by both shapes or by two rules"""
    if p["code"] != q["code"] or any(p["data"].get(k) != q["data"].get(k) for k in ("camera", "pickup", "edge", "what", "framing")): return False
    if p["t0"] is None or q["t0"] is None: return p["t0"] is q["t0"]
    return abs(p["t0"] - q["t0"]) < 0.5


def propose(problems, plan, S, words=(), spans=(), state=None):
    """-> {"version", "args", "fixed", "left", "keys"}. `args`: every option in force, with the repairs in it"""
    rows = []
    for p in sorted((dict(p, data=p.get("data") or {}) for p in problems if p.get("level") in ("FAIL", "WARN")),
                    key=lambda p: (list(RULES).index(p["code"]) if p["code"] in RULES else 99, -LEVELS[p["level"]], p["t0"] or 0)):
        if not any(same(p, q) for q in rows): rows.append(p)
    e = Edit(plan, S, words and [w for w in words if any(c.isalnum() or c in SIGNS for c in str(w.get("w", "x")))], spans, state); st = read_args((state or {}).get("args")); near, fixed, left, keys = [], [], [], []
    for p in rows:
        say = {"code": p["code"], "text": p["text"], "t": p["t0"], "about": {k: p["data"].get(k) for k in ABOUT}}
        try:
            if p["code"] not in RULES: raise Left(WHY.get(p["code"], SPARE))
            k, text, change, about = RULES[p["code"]](p, e)
            if known(k, e.refused): raise Left("A repair was tried, and the video was no better.")
            if known(k, keys): continue
            if about and any(about[0] - APART < b and a < about[1] + APART for a, b in near): raise Left("Something beside it is mended first.")
        except Left as why: left.append(dict(say, why=str(why))); continue
        if about: near.append(about)
        change(st); keys.append(k); fixed.append(dict(say, how=text))
    return {"version": 1, "args": write_args(st), "fixed": fixed, "left": left, "keys": keys}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--problems", nargs="+", required=True)
    for v in ("plan", "segs", "state", "out"): ap.add_argument("--" + v, required=True)
    a = ap.parse_args(); load = lambda f: json.load(open(f, encoding="utf-8-sig"))
    try:
        plan, S, state = load(a.plan), load(a.segs), load(a.state) if os.path.exists(a.state) else {}
        problems = [p for f in a.problems for p in load(f)["problems"]]
    except (OSError, ValueError, KeyError, TypeError) as e:
        print("REPAIR the faults or the plan could not be read (%s: %s)" % (type(e).__name__, str(e)[:200])); return 2
    words, spans = None, []
    try: words = load(plan["words"])["words"]
    except (OSError, ValueError, KeyError, TypeError): pass
    try: spans = load(os.path.join(os.path.dirname(plan["words"]), "voice.json"))["spans"]
    except (OSError, ValueError, KeyError, TypeError): pass
    R = propose(problems, plan, S, words, spans, state)
    with open(a.out + ".new", "w", encoding="utf-8") as f: json.dump(R, f, indent=1)
    os.replace(a.out + ".new", a.out)
    print("REPAIR %d can be mended, %d cannot" % (len(R["fixed"]), len(R["left"])))
    return 0


if __name__ == "__main__": sys.exit(main())
