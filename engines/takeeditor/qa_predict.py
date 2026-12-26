"""Find an edit's faults before the video is made, from its own description (docs/EDIT_DESCRIPTION.md).

    <python> qa_predict.py <edit>\\_build\\<take>_<shape>_segs.json --plan <edit>\\<take>_edit.json --out <file.json>

Writes {"version": 1, "problems": [...], "not_measured": [...]}. What cannot be known without the finished picture is
in not_measured, never a pass. Exit code 0 = written, 2 = the description or the plan cannot be read.

qa_edit.py takes its rules from here, so the check before the video is made and the check of the finished one cannot
disagree about what counts as a fault. Numpy only; 22 to 54 s for 40 minutes of voice.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse, difflib, glob, json, math, os, re, sys, wave
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from true_timing import exact_rate, picture_drift, sound_range

# ---- the limits, in one place
DEAD, DEAD_FAIL = 1.8, 2.5             # seconds. A pause held for effect can run two seconds; past 2.5 nobody is holding it
LEAD, TAIL = 1.2, 2.0                  # seconds before the first word and after the last
SHORT, BRISK, LONG = 3.0, 4.0, 30.0    # seconds a shot is on screen
SAME_SCALE = 1.05                      # two framings closer than this look like one: the cut between them shows as a jump
SYNC_WARN, SYNC_FAIL = 0.07, 0.12      # seconds between lips and sound
PICK_WARN, PICK_FAIL, PICK_ROOM = 2.0, 4.0, 6.0      # dB against the take around the pickup
HEADROOM = 0.055                       # share of the frame. The face finder's box stops below the top of the hair
FILLS = {"16x9": 0.66, "9x16": 0.50}   # share of the frame's height a head may take
LUFS, CLIPPED = -14.0, 20              # dB; samples at the limit
FAST, SLOW, BRIEF = 5.5, 0.8, 0.5      # words a second; seconds on screen
LINE = {"16x9": (46, 2), "9x16": (40, 3)}            # letters a line, lines. More runs off the picture or hides it
LEVELS = {"INFO": 0, "WARN": 1, "FAIL": 2}
mmss = lambda t: "%d:%04.1f" % (t // 60, t % 60)


def problem(code, level, text, t0=None, t1=None, measured=None, **data):
    r = lambda v: None if v is None else round(float(v), 3)
    data = {k: v.item() if isinstance(v, np.generic) else v for k, v in data.items()}
    return {"code": code, "level": level, "shape": None, "t0": r(t0), "t1": r(t1), "text": text, "measured": r(measured), "data": data, "by": None}


def worst(items):
    """the level of a line that stands for these problems"""
    return max((p["level"] for p in items), key=LEVELS.get, default="PASS")


def stamped(items, shape, by):
    for p in items: p["shape"], p["by"] = shape, by
    return items


# ---- sound
def levels(x, fs):
    """the level of every 10 ms of a mono sound, in dB"""
    n = fs // 100
    return 20 * np.log10(np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(axis=1)) + 1e-7)


def silences(db):
    """(the quiet stretches between the first and the last word as (t0, t1), the 10 ms steps with a voice in them)"""
    floor, top = sound_range(db)
    on = db > floor + 0.35 * (top - floor)
    # A click, a creak of the chair or the room itself in a pause is not speech: sound counts when it is there for 0.06 s of a third of a second
    on &= np.convolve(on, np.ones(31), "same")[:len(on)] >= 6
    voiced = np.flatnonzero(on)
    if not len(voiced): return [], voiced
    edge = np.flatnonzero(np.diff(np.concatenate([[1], on.astype(np.int8), [1]])))
    return [(a * 0.01, b * 0.01) for a, b in zip(edge[::2], edge[1::2]) if voiced[0] < a and b < voiced[-1]], voiced


def dead_air(quiet):
    return [problem("dead_air", "FAIL" if b - a > DEAD_FAIL else "WARN", "A pause of %.1f s at %s." % (b - a, mmss(a)), a, b, b - a)
            for a, b in quiet if b - a > DEAD]


def ends(lead, tail, length):
    out = []
    if lead > LEAD: out.append(problem("dead_air", "FAIL", "The video starts %.1f s before the first word." % lead, 0, lead, lead, edge="start"))
    if tail > TAIL: out.append(problem("dead_air", "FAIL", "The video runs on for %.1f s after the last word." % tail, length - tail, length, tail, edge="end"))
    return out


def loudness(xs, fs):
    """integrated loudness (BS.1770) of samples x channels, weighted in blocks so an hour fits in memory"""
    xs = xs.reshape(len(xs), -1)
    hop, pad, step = fs // 10, fs // 2, fs * 30 // (fs // 10) * (fs // 10)
    size = step + pad
    w = np.exp(-2j * np.pi * np.fft.rfftfreq(2 * size))
    H = np.ones(len(w), complex)
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = math.tan(math.pi * f0 / fs); Vh = 10 ** (G / 20); Vb = Vh ** 0.4996667741545416; a0 = 1 + K / Q + K * K
    H *= ((Vh + Vb * K / Q + K * K) + 2 * (K * K - Vh) * w + (Vh - Vb * K / Q + K * K) * w * w) / (a0 + 2 * (K * K - 1) * w + (1 - K / Q + K * K) * w * w)
    f0, Q = 38.13547087602444, 0.5003270373238773; K = math.tan(math.pi * f0 / fs); a0 = 1 + K / Q + K * K
    H *= a0 * (1 - 2 * w + w * w) / (a0 + 2 * (K * K - 1) * w + (1 - K / Q + K * K) * w * w)
    power = np.zeros(len(xs) // hop)                       # the energy of every 100 ms, all channels added
    for c in range(xs.shape[1]):
        for i in range(0, len(xs), step):
            j = max(0, i - pad)
            y = np.fft.irfft(np.fft.rfft(xs[j:i + step, c], 2 * size) * H)[i - j:min(i + step, len(xs)) - j]
            k = len(y) // hop
            power[i // hop:i // hop + k] += (y[:k * hop].reshape(k, hop) ** 2).sum(axis=1)
    if len(power) < 4: return -70.0
    z = np.convolve(power, np.ones(4), "valid") / (4 * hop)
    l = -0.691 + 10 * np.log10(z + 1e-12); z = z[l > -70]
    if not len(z): return -70.0
    rel = -0.691 + 10 * np.log10(z.mean()) - 10
    return float(-0.691 + 10 * np.log10(z[-0.691 + 10 * np.log10(z + 1e-12) > rel].mean()))


def held_back(lufs, held):
    """the edit itself stopped below the usual loudness, to keep the tone of the voice (<name>_level.json)"""
    return bool(held) and abs(lufs - held["lufs"]) < 1.0 and lufs < -15


def loud(lufs, held=None):
    if abs(lufs - LUFS) <= 1.0: return []
    if held_back(lufs, held):
        return [problem("loudness", "INFO", "The sound is quieter than usual (%.1f LUFS) on purpose, to keep the tone of the voice." % lufs, measured=lufs)]
    return [problem("loudness", "FAIL", "The sound is too %s: %.1f LUFS, it should be -14." % ("quiet" if lufs < LUFS else "loud", lufs), measured=lufs)]


def clipping(xs, fs):
    """(problems, samples at the limit). Asked of the voice file too: a one-channel voice is 3 dB lower in each channel of
    the finished video, so its flattened peaks no longer touch the limit there."""
    hot = np.flatnonzero((np.abs(xs) > 0.999).reshape(len(xs), -1).any(axis=1))
    if len(hot) <= CLIPPED: return [], len(hot)
    return [problem("clipping", "FAIL", "The sound is too loud and distorts (%d samples at the limit)." % len(hot), hot[0] / fs, hot[-1] / fs, len(hot))], len(hot)


def pick_sound(i, e0, e1, db, x, fs):
    """a pickup's voice and room against the 6 s of take either side, and a click at each join -> (problems, numbers) or None"""
    def level(t0, t1):
        v = db[max(0, int(t0 * 100)):max(0, int(t1 * 100))]
        return (float(np.percentile(v, 85)), float(np.percentile(v, 8))) if len(v) >= 20 else (None, None)
    (sa, na), (sb, nb), (sc, nc) = level(e0 - 6, e0), level(e0, e1), level(e1, e1 + 6)
    if sb is None or (sa is None and sc is None): return None
    step = float(sb - np.mean([v for v in (sa, sc) if v is not None])); room = float(nb - np.mean([v for v in (na, nc) if v is not None]))
    clicks = []
    for t in (e0, e1):
        k = int(t * fs); w = x[max(0, k - fs // 100):k + fs // 100]; around = x[max(0, k - fs // 5):k + fs // 5]
        if len(w) > 1 and np.abs(np.diff(w)).max() > 0.25 and np.abs(np.diff(w)).max() > 6 * (np.abs(np.diff(around)).std() + 1e-6): clicks.append(t)
    out = []
    if abs(step) > PICK_WARN:
        out.append(problem("pickup_level", "FAIL" if abs(step) > PICK_FAIL else "WARN", "The line read again at %s is %.1f dB %s than the words around it." % (
            mmss(e0), abs(step), "louder" if step > 0 else "quieter"), e0, e1, step, pickup=i, what="level"))
    if abs(room) > PICK_ROOM:
        out.append(problem("pickup_level", "WARN", "The room sounds %.1f dB %s in the line read again at %s." % (abs(room), "louder" if room > 0 else "quieter", mmss(e0)),
                           e0, e1, room, pickup=i, what="room"))
    out += [problem("pickup_level", "FAIL", "There is a click where the line read again joins the take, at %s." % mmss(t), t, t, pickup=i, what="click") for t in clicks]
    return out, {"step": step, "room": room, "clicks": clicks}


# ---- shots. Each is {"t0", "t1", "cam", "size", "pick", "carried", "alike"}: carried = it goes on from the shot before (a
# dissolve, or nothing was cut), alike = framed so nearly as the shot before that a cut between them jumps
def runs(shots):
    """for each shot, the seconds of the unbroken stretch it is part of"""
    grp = []
    for i, s in enumerate(shots): grp.append(grp[-1] if i and s["carried"] else i)
    return [sum(s["t1"] - s["t0"] for s, g in zip(shots, grp) if g == k) for k in grp], grp


def short_shots(shots):
    long_, grp = runs(shots); out = []
    for i, s in enumerate(shots):                          # a pickup is as long as its words, the last shot as long as the ending
        if s["pick"] is not None or i == len(shots) - 1: continue
        if long_[i] < SHORT: out.append((i, problem("short_shot", "FAIL", "The shot at %s is only %.1f s long." % (mmss(s["t0"]), s["t1"] - s["t0"]), s["t0"], s["t1"], long_[i], camera=s["cam"], size=s["size"])))
        elif long_[i] < BRISK and not s["carried"] and s["cam"] == 1:
            out.append((i, problem("short_shot", "INFO", "The shot at %s is brisk (%.1f s)." % (mmss(s["t0"]), long_[i]), s["t0"], s["t1"], long_[i], camera=1, size=s["size"])))
    return out


def jumps(shots):
    out = []
    for p, s in zip(shots, shots[1:]):
        if s["cam"] != p["cam"] or not s["alike"] or s["carried"] or s["t0"] - p["t1"] >= 0.1 or s["pick"] is not None or p["pick"] is not None: continue
        left = s.get("look") == "left"                                             # the plan compared the frames and found nothing that hides it
        out.append(problem("jump", "FAIL" if s["size"] == p["size"] and not left else "WARN", "The picture jumps at %s: %s." % (mmss(s["t0"]),
                           "you move in the part that was cut" if left else "the shot looks almost the same on both sides of the cut"), s["t0"], s["t0"], camera=s["cam"], size=s["size"], left=left))
    return out


def shots_in(plan, S):
    """the plan's shots, when there is one for each piece of picture; else as many empty ones"""
    shots = (plan or {}).get("shots") or []
    return shots if len(shots) == len(S["parts"]) else [{}] * len(S["parts"])


def shots_of(S, plan=None):
    """the shots of a description, from the pieces of picture as they were placed. One of version 1 has its dissolves in "soft".
    The plan knows of a cut where the frames that meet were compared and match: nothing is seen there."""
    fps = float(exact_rate(S["fps"])); soft = {d["rec"] for d in S.get("soft") or []}
    picks = iter([s[3] for s in S["segs"] if s[0] == "pick"]); out, p = [], None
    for q, look in zip(S["parts"], [s.get("join_look") for s in shots_in(plan, S)]):
        scale = [p["scale"], q["scale"]] if p else None
        same = p is not None and p["kind"] == q["kind"] != "pick"
        gap = q["in"] - (p["in"] + p["n"] * (p.get("src_fps") or fps) / fps) if same else None      # "in" counts the file's own frames, "n" the edit's
        alike = bool(same and max(scale) / min(scale) < SAME_SCALE)
        still = alike and abs(p["cx"] - q["cx"]) < 1 and abs(p["cy"] - q["cy"]) < 1 and max(scale) / min(scale) < 1.001
        out.append({"t0": q["rec"] / fps, "t1": (q["rec"] + q["n"]) / fps, "cam": 2 if q["kind"] == "cam2" else 1, "size": q["size"],
                    "pick": next(picks, None) if q["kind"] == "pick" else None, "alike": alike, "look": look,
                    "carried": bool(q.get("soft")) or q["rec"] in soft or bool(still and (abs(gap) <= 2 or look == "cut"))})
        p = q
    return out


# ---- captions: cues are (t0, t1, [lines])
def edits_own(skins, recorded, side):
    """Of the faces at fault, how many the edit made darker (side -1) or brighter (1) than the recording's own face. A face moves a
    little about its middle in any recording, so a single shot counts from twice the difference on."""
    if not skins or recorded is None or side * (sorted(skins)[len(skins) // 2] - recorded) >= 0.04: return len(skins)
    return sum(side * (s - recorded) >= 0.08 for s in skins)


def dark_cause(black, recorded):
    """What to say of black in the picture (shares, 0 to 1) beside the recording's own share."""
    own = ": the recording itself has %.0f%%, " % (100 * recorded)
    if black > recorded + 0.10: return own + "so the look does this. A lighter look, or No look, suits this recording better"
    if black > recorded + 0.03: return own + "and the look adds the rest. Raise Blacks and Shadows a little if it is too dark for you"
    return own + "so it was recorded this dark"


def softer_face(s1, s2, n1, n2):
    """The two cameras' sharpness at the eyes, as shown (s) and with the eyes brought to one size (n) -> (level, what to say).
    A camera shown smaller looks sharper, so it is a fault only where both say so. Both cameras get the same sharpening."""
    part = lambda a, b: min(a, b) / max(a, b, 1e-6)
    if not max(s1, s2) or part(s1, s2) >= 0.75: return "PASS", ""             # 0: too small to measure
    return "FAIL" if part(s1, s2) < 0.6 and part(n1, n2) < 0.6 else "WARN", (
        ": camera %d's face is softer. The Studio cannot mend this: a look sharpens both cameras alike, so it comes from the recording or from how "
        "large the face is shown. For the next recording, focus that camera on the eyes, give it more light, and put it closer" % (1 if s1 < s2 else 2))


def words_in(lines): return " ".join(lines).split()


def captions(cues, length, shape):
    """-> {"over", "brief", "late", "fast", "slow", "fit"}: problems for each rule"""
    out = {k: [] for k in ("over", "brief", "late", "fast", "slow", "fit")}
    n = lambda c: len(words_in(c[2])); at = lambda c: (c[0], c[1])
    for p, c in zip(cues, cues[1:]):
        if c[0] < p[1] - 0.01:
            back = c[0] < p[0]
            out["over"].append(problem("caption_time", "FAIL", "The caption at %s %s." % (mmss(c[0]), "comes before the one it follows" if back else "is on top of the one before"), *at(c), measured=p[1] - c[0]))
    for c in cues:
        t = max(0.05, c[1] - c[0])
        if c[1] - c[0] < BRIEF: out["brief"].append(problem("caption_time", "WARN", "The caption at %s is on screen for only %.1f s." % (mmss(c[0]), c[1] - c[0]), *at(c), measured=c[1] - c[0]))
        if c[1] > length + 0.5: out["late"].append(problem("caption_time", "FAIL", "The caption at %s stays after the video ends." % mmss(c[0]), *at(c), measured=c[1] - length))
        if n(c) >= 4 and n(c) / t > FAST:
            out["fast"].append(problem("caption_time", "FAIL", "The caption at %s goes too fast to read (%d words in %.1f s)." % (mmss(c[0]), n(c), c[1] - c[0]), *at(c), measured=n(c) / t))
        if c[1] - c[0] > 6.5 and n(c) / t < SLOW:
            out["slow"].append(problem("caption_time", "WARN", "The caption at %s stays too long for its words." % mmss(c[0]), *at(c), measured=c[1] - c[0]))
        wide, most = LINE[shape]; long_ = max((len(l) for l in c[2]), default=0)
        if long_ > wide or len(c[2]) > most:
            out["fit"].append(problem("caption_fit", "WARN", "The caption at %s has %s." % (mmss(c[0]), "a line of %d letters, too long for the picture" % long_ if long_ > wide else "%d lines, too many for the picture" % len(c[2])),
                                      *at(c), measured=long_ if long_ > wide else len(c[2])))
    if len(out["brief"]) > 2:
        for p in out["brief"]: p["level"] = "FAIL"
    return out


def bare_speech(voiced, cues, length):
    """speech of 1.5 s or more with no caption over it: [(second, how long)]"""
    cov = np.zeros(int(length * 100) + 2, bool)
    for c in cues: cov[max(0, int(c[0] * 100)):max(0, int(c[1] * 100) + 1)] = True
    vz = np.zeros(len(cov), bool); vz[voiced[voiced < len(cov)]] = True
    bare, i, out = vz & ~cov, 0, []
    while i < len(bare):
        if bare[i]:
            j = i
            while j < len(bare) and (bare[j] or (j + 30 < len(bare) and bare[j:j + 30].any() and not cov[j:j + 30].any())): j += 1
            if j - i >= 150: out.append((i / 100.0, (j - i) / 100.0))
            i = j
        else: i += 1
    return out


def bare_problems(found):
    return [problem("caption_time", "FAIL", "Someone speaks for %.1f s at %s with no caption." % (d, mmss(t)), t, t + d, d, bare=True) for t, d in found]


def norm(w): return re.sub(r"[^\w']", "", w.lower().replace("\u2019", "'"))


def voiced_part(w): return w["t0"], max(min(w["t1"], w["t0"] + 0.7), w["t0"] + 0.05)      # a word's end time often runs on into the pause after it


def edit_time(t, segs, pickups=()):
    """take second -> edit second; None for a moment that was cut out. A word replaced by a pickup is where the pickup says it."""
    for kind, s0, s1, i, gap, e0 in segs:
        if kind == "take" and s0 - 0.02 <= t <= s1 + 0.02: return e0 + min(max(t, s0), s1) - s0
        if kind == "pick" and gap and gap[0] < t < gap[1]:
            m = (pickups[i].get("map") if i < len(pickups) else None) or []
            return e0 + min(max(float(np.interp(t, [gap[0]] + [q[0] for q in m] + [gap[1]], [s0] + [q[1] for q in m] + [s1])) - s0, 0.0), s1 - s0)
    return None


def kept_words(words, segs, plan):
    """-> (every word with where it is in the edit, or None when its sound was cut; and whether that is certain)"""
    out, picks, asked = [], plan.get("pickups") or [], [c for c, w in zip(plan.get("cuts") or [], plan.get("cut_why") or []) if w == "asked"]
    for w in words:
        a, b = voiced_part(w)
        cut = b - a - sum(max(0.0, min(b, s1) - max(a, s0)) for k, s0, s1, *_ in segs if k == "take")
        inside = any(k == "pick" and g and g[0] <= a < g[1] for k, _, _, _, g, _ in segs)
        gone = not inside and cut > 0.5 * (b - a)
        # Only a cut that was asked for may take a word. In any other the word's time is the thing in doubt.
        sure = not gone or any(min(b, c1) - max(a, c0) > 0.5 * (b - a) for c0, c1 in asked)
        out.append((w, None if gone else edit_time(a, segs, picks), sure and w.get("from") != "script"))
    return out


def caption_words(cues, words, segs, plan, own=()):
    """The captions against the words that are left in the sound. `own`: take seconds of captions a person worded: their
    words are theirs, only the others are compared."""
    said = kept_words(words, segs, plan); want = [(norm(w["w"]), t, sure, w["t0"]) for w, t, sure in said if norm(w["w"]) and (t is not None or not sure)]
    gone = {norm(w["w"]) for w, t, sure in said if t is None and sure}
    have = [(norm(v), i) for i, c in enumerate(cues) for v in words_in(c[2]) if norm(v)]
    mine = {i for i, c in enumerate(cues) for t in own if (e := edit_time(t, segs, plan.get("pickups") or [])) is not None and c[0] - 0.3 <= e < c[1]}
    out, first, last = [], {}, {}
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, [w[0] for w in want], [h[0] for h in have], autojunk=False).get_opcodes():
        if op == "equal":
            for a, b in zip(range(a0, a1), range(b0, b1)):
                if want[a][2] and want[a][1] is not None: first.setdefault(have[b][1], want[a]); last[have[b][1]] = want[a]
            continue
        lost, extra = [w for w in want[a0:a1] if w[2] and w[1] is not None], [h for h in have[b0:b1] if h[1] not in mine]
        lost = [w for w in lost if not any(cues[i][0] - 0.3 <= w[1] < cues[i][1] + 0.3 for i in mine)]
        if "".join(w[0] for w in want[a0:a1]) == "".join(h[0] for h in have[b0:b1]) or not (lost or extra): continue      # "can not" and "cannot"
        t = lost[0][1] if lost else cues[extra[0][1]][0]; back = sum(h[0] in gone for h in extra)
        out.append(problem("caption_words", "FAIL", "The captions at %s %s." % (mmss(t), "leave out \"%s\"" % " ".join(w[0] for w in lost)[:60] if not extra else
                           "show \"%s\", which is %s" % (" ".join(h[0] for h in extra)[:60], "cut from the sound" if back else "not said there") if not lost else
                           "show \"%s\" where \"%s\" is said" % (" ".join(h[0] for h in extra)[:60], " ".join(w[0] for w in lost)[:60])),
                           t, t, len(lost) + len(extra), missing=len(lost), extra=len(extra)))
    for i, w in first.items():
        c, off = cues[i], None
        if norm(words_in(c[2])[0]) == w[0] and abs(c[0] - w[1]) > 1.0: off = c[0] - w[1]                       # it comes up away from its first word
        elif norm(words_in(c[2])[-1]) == last[i][0] and last[i][1] - c[1] > 0.7: off = c[1] - last[i][1]      # or is gone before its last
        if off is not None:
            out.append(problem("caption_time", "FAIL" if abs(off) > 1.5 else "WARN", "The caption at %s is %.1f s away from its words." % (mmss(c[0]), abs(off)), c[0], c[1], off, take=round(w[3], 2)))
    return out


# ---- lips and head
def sync_problem(cam, late, t=None, what="placement", **data):
    """`late`: seconds the picture is behind its sound"""
    if abs(late) <= SYNC_WARN: return []
    return [problem("lip_sync", "FAIL" if abs(late) > SYNC_FAIL else "WARN", "%s picture is %.0f ms %s the sound%s." % (
        "The second camera's" if cam == 2 else "The camera's" if cam == 1 else "The line read again: its", abs(late) * 1000, "behind" if late > 0 else "ahead of", "" if t is None else " at %s" % mmss(t)),
        t, t, late, camera=cam, late=round(late, 3), what=what, **data)]


def drifts(S, plan, shown_fps):
    """how far each camera's pieces sit from their sound: [(camera, seconds the picture is ahead, edit second)]"""
    out = []; lag = {p["rec"]: s["lag"] for p, s in zip(S["parts"], shots_in(plan, S)) if "lag" in s}      # a second camera whose clock runs apart
    for cam, kind in ((1, "take"), (2, "cam2"), (0, "pick")):
        mine = [p for p in S["parts"] if p["kind"] == kind]
        # one line for each pickup, because each has its own file and its own delay
        for group in ([[p] for p in mine] if kind == "pick" or kind == "cam2" and lag else [mine] if mine else []):
            c2 = plan.get("cam2")
            if kind == "cam2" and group[0]["rec"] in lag: c2 = dict(c2, lag=lag[group[0]["rec"]])
            got = picture_drift(dict(S, parts=group), plan.get("fps") or S["fps"], shown_fps, plan.get("picture_late", 0.0), c2, plan.get("pickups", []))
            if got: out.append((cam, *got))
    return out


def drift(S, plan, shown_fps):
    return [q for cam, lead, t in drifts(S, plan, shown_fps) for q in sync_problem(cam, -lead, t)]


def head_problem(t, room, size, shape, where="", **data):
    """`room`: share of the frame above the head's box; `size`: share of its height the head takes"""
    out = []
    if room < HEADROOM: out.append(problem("head_edge", "WARN" if where else "FAIL", "The head touches the top of the frame at %s%s." % (mmss(t), where), t, t, room, edge="top", **data))
    elif size > FILLS[shape]: out.append(problem("head_edge", "WARN", "The head fills most of the frame at %s%s." % (mmss(t), where), t, t, size, edge="size", **data))
    return out


def heads(S, plan, faces, shape):
    """The head in each shot, from the face track (two looks a second). faces: {kind or pickup number: [face, ...]} in the
    small frames it was found in, 960 wide. -> problems, and the shots with no face near their middle"""
    out, none = [], []; OW, OH = S["frame"]; fps = float(exact_rate(S["fps"])); picks = iter([s[3] for s in S["segs"] if s[0] == "pick"])
    for p in S["parts"]:
        track = faces.get(next(picks, None) if p["kind"] == "pick" else p["kind"])
        if track is None: continue
        k, own, t0 = p["W"] / 960.0, float(exact_rate(p.get("src_fps") or S["fps"])), p["rec"] / fps
        cut_off = p["cy"] - OH / p["scale"] / 2 < 0.02 * p["H"]                      # the window is already at the top of the recording
        found = []
        for f in track:
            at = (f["f"] - 1 - p["in"]) / own
            if not 0 <= at <= p["n"] / own: continue
            top, left = [((v * k - c) * p["scale"] + o / 2) / o for v, c, o in ((f["y"], p["cy"], OH), (f["x"], p["cx"], OW))]
            found.append((at, top, f["h"] * k * p["scale"] / OH, left, left + f["w"] * k * p["scale"] / OW))
        long_ = p["n"] / own; mid = [f for f in found if abs(f[0] - long_ / 2) <= 0.8]
        info = dict(framing=p["size"], camera=2 if p["kind"] == "cam2" else 1, pickup=p["kind"] == "pick", in_recording=bool(cut_off))
        if not mid:
            if long_ > 1.0: none.append(t0 + long_ / 2)
            if not found: continue
        got = []
        if mid:
            got = head_problem(t0 + long_ / 2, float(np.median([f[1] for f in mid])), float(np.median([f[2] for f in mid])), shape, **info)
        if not got:
            for f in found:                                 # it may be fine in the middle and leave near an end
                if f[1] < 0.02 or f[2] > FILLS[shape] * 1.1 or ((f[0] < 0.6 or long_ - f[0] < 0.6) and f[1] < HEADROOM):
                    got = head_problem(t0 + f[0], f[1], f[2], shape, ", when you move", **info)
                    if got: break
        side = [f for f in found if f[3] < -0.02 or f[4] > 1.02]
        if side and not any(g["data"]["edge"] == "top" for g in got):
            out.append(problem("head_edge", "FAIL" if len(side) > len(found) / 3 else "WARN", "Part of the head is outside the frame at %s." % mmss(t0 + side[0][0]), t0 + side[0][0], t0 + side[-1][0],
                               max(max(-f[3], f[4] - 1) for f in side), edge="side", **info))
        out += got
    return out, none


# ---- files
def frames_there(S, exists=os.path.exists):
    out, gone = [], set(); fps = float(exact_rate(S["fps"])); at = 0
    for p in S["parts"]:
        t0, t1 = p["rec"] / fps, (p["rec"] + p["n"]) / fps
        if p["rec"] != at: out.append(problem("missing_frames", "FAIL", "%d frame(s) are %s at %s." % (abs(p["rec"] - at), "missing" if p["rec"] > at else "used twice", mmss(t0)), t0, t0, p["rec"] - at))
        at = p["rec"] + p["n"]
        for q, n in ((p, p["n"]), (p.get("soft") or {}, None)):
            for f in {q.get("src"), q.get("graded")} - {None}:
                if f not in gone and not exists(f):
                    gone.add(f); out.append(problem("missing_frames", "FAIL", "A file the edit needs is not there: %s." % re.split(r"[\\/]", f)[-1], t0, t1, file=f))
            if n and (q["in"] < 0 or (q.get("frames") and q["in"] + n > q["frames"])):
                over = -q["in"] if q["in"] < 0 else q["in"] + n - q["frames"]
                if over <= 2 and p is S["parts"][-1]: continue                 # under the closing fade
                out.append(problem("missing_frames", "FAIL" if over > 2 else "WARN", "The recording has no picture for %d frame(s) of the shot at %s." % (over, mmss(t0)), t0, t1, over))
    if S.get("total_frames") is not None and S["total_frames"] != at:
        out.append(problem("missing_frames", "FAIL", "The pieces of picture make %d frames and the edit has %d." % (at, S["total_frames"]), measured=at - S["total_frames"]))
    return out


def changed_files(S):
    """a recording that is not the one the edit was described from"""
    out = []
    for f in S.get("inputs") or []:
        try: st = os.stat(f["path"])
        except OSError: continue                           # said as missing already
        if st.st_size != f["size"] or st.st_mtime_ns != f["mtime_ns"]:
            out.append(problem("other", "FAIL", "This recording changed after the edit was planned: %s." % re.split(r"[\\/]", f["path"])[-1], file=f["path"]))
    return out


def sound_places(S):
    """the pieces of sound against the pieces the picture was placed by"""
    P = (S.get("sound") or {}).get("pieces")
    if not P: return []
    if len(P) != len(S["segs"]): return [problem("lip_sync", "FAIL", "The sound has %d pieces and the picture was placed for %d." % (len(P), len(S["segs"])), camera=None, what="placement")]
    out = []
    for p, s in zip(P, S["segs"]):
        off = p["at"] / 48000.0 - s[5] - (p["s0"] - s[1])                          # seconds this piece plays late
        if abs(off) > SYNC_WARN: out += sync_problem(1 if s[0] == "take" else 0, -off, s[5])
    return out


# ---- all of it
def read_wav(path):
    """samples x channels, 1.0 = full scale"""
    with wave.open(path, "rb") as w:
        n, width, fs, raw = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.readframes(w.getnframes())
    if width == 2: x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif width == 3: b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32); x = ((b[:, 0] | b[:, 1] << 8 | b[:, 2] << 16) << 8 >> 8).astype(np.float32) / 8388608
    elif width == 4: x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
    else: raise ValueError("a kind of sound file this cannot read")
    return x.reshape(-1, n), fs


def _json(path, default=None):
    try: return json.load(open(path, encoding="utf-8-sig"))
    except (OSError, ValueError): return default


def own_wording(edit):
    """take seconds of the captions a person worded, from the edit's own files of fixes"""
    out = []
    for f in [os.path.join(edit, "review_fixes.json")] + sorted(glob.glob(os.path.join(glob.escape(edit), "_build", "*", "given_fixes.json"))):
        fixes = _json(f, {}) or {}; mine = fixes.get("caption_words") or []
        out += [c["t"] for c in (fixes.get("captions") or []) + mine if isinstance(c, dict) and (c.get("words") or c in mine) and "t" in c]
    return out


def lips_not_known(plan, kinds):
    """what the plan could not say about each camera's lips: [(camera, why)]"""
    notes = [str(n) for n in plan.get("sync") or []]; out = []
    for cam, kind, name in ((1, "take", "main camera"), (2, "cam2", "second camera")):
        if kind not in kinds: continue
        mine = [n for n in notes if n.startswith(name)]
        if not mine: out.append((cam, "The %s's lips were not compared with the sound." % name))
        elif any("could not be measured" in n for n in mine): out.append((cam, "The %s's lips could not be compared with the sound: there were too few clear words." % name))
    return out + [(0, "A line read again is too short to compare its lips with its sound.")] * (("pick" in kinds) and any("could not be measured in it" in n for n in notes))


def matched(S, plan):
    """what the plan could not bring together when it matched a line read again to the take -> (problems, [(code, why)])"""
    out, blind = [], []; fps = float(exact_rate(S["fps"])); parts = [p for p in S["parts"] if p["kind"] == "pick"]
    for s, p in zip([s for s in S["segs"] if s[0] == "pick"], parts):
        m = ((plan.get("pickups") or [])[s[3]:s[3] + 1] or [{}])[0].get("match"); t0, t1 = p["rec"] / fps, (p["rec"] + p["n"]) / fps
        if m is None: blind.append(("pickup_color", "How the line read again at %s matches in light and color shows only in the finished picture." % mmss(t0))); continue
        for why in m.get("poor") or []:
            light = why.startswith(("the color", "the background"))
            out.append(problem("pickup_color" if light else "pickup_level" if why.startswith(("the tone", "the level")) else "other", "WARN",
                               "The line read again at %s does not match the take well: %s." % (mmss(t0), why), t0, t1, pickup=s[3], what="light" if light else "tone"))
        for why in m.get("not_measured") or []:
            blind.append(("pickup_color" if why.startswith("color") else "pickup_level" if why.startswith(("level", "tone")) else "other", "The line read again at %s: %s." % (mmss(t0), why)))
        if any(abs(v - 1) > 0.03 for v in m.get("color") or []) and not (p.get("color") or {}).get("gain"):
            blind.append(("pickup_color", "The color correction of the line read again at %s is not in this edit's account." % mmss(t0)))
    return out, blind


def plan_unknown(plan):
    """what the plan itself says it could not measure. Lips are said by lips_not_known, pickups by matched."""
    for u in plan.get("not_measured") or []:
        why = str(u.get("why") or "")
        if why.startswith("pickup ") or u.get("code") == "lip_sync" and not why.startswith("when "): continue
        yield u.get("code") or "other", why[:1].upper() + why[1:] + "."


def predict(S, plan, edit, base):
    """the description, the plan, the edit's folder and the take's name -> {"version", "problems", "not_measured"}"""
    shape = S.get("shape") or ("9x16" if S["frame"][1] > S["frame"][0] else "16x9"); fps = float(exact_rate(S["fps"]))
    work = os.path.join(edit, "_build", base); length = sum(p["n"] for p in S["parts"]) / fps
    P, unknown = [], []; miss = lambda code, why, **more: unknown.append(dict({"code": code, "why": why}, **more))
    kinds = {p["kind"] for p in S["parts"]}; shots = shots_of(S, plan)

    # what is there, and where
    P += frames_there(S)
    got, blind = matched(S, plan); only = got + changed_files(S) + sound_places(S); P += only
    for p in only: p["data"]["paper_only"] = True                  # the check of the finished video does not look at these
    P += [q for _, q in short_shots(shots)] + jumps(shots)
    P += drift(S, plan, S["fps"])
    for cam, why in lips_not_known(plan, kinds): miss("lip_sync", why)
    for code, why in blind: miss(code, why, **({"paper_only": True} if code == "other" else {}))
    for code, why in plan_unknown(plan): miss(code, why, paper_only=True)

    # the finished voice
    voiced = None; voice = (S.get("sound") or {}).get("voice_final") or S.get("voice")
    try: xs, fs = read_wav(voice)
    except (OSError, ValueError, EOFError, TypeError, wave.Error):
        xs = None
        if not voice or not os.path.exists(voice): P.append(problem("missing_frames", "FAIL", "The finished voice is not there.", file=voice))
        for code in ["dead_air", "loudness", "clipping"] + ["pickup_level"] * ("pick" in kinds): miss(code, "The finished voice could not be read.")
    if xs is not None and len(xs) > fs:
        if abs(len(xs) / fs - length) > 0.1:
            P.append(problem("lip_sync", "FAIL", "The voice is %.2f s long and the picture %.2f s." % (len(xs) / fs, length), measured=len(xs) / fs - length, camera=None, what="length"))
        x = xs.mean(axis=1); db = levels(x, fs); quiet, voiced = silences(db)
        if db.max() < -60 or not len(voiced):
            P.append(problem("loudness", "FAIL", "The finished voice is silent.", 0, length)); voiced = None
        else:
            P += dead_air(quiet) + ends(voiced[0] * 0.01, max(0.0, length - voiced[-1] * 0.01), length)
            P += loud(loudness(xs, fs), _json(os.path.join(edit, "_build", "%s_%s_level.json" % (base, shape)))) + clipping(xs, fs)[0]
            for s in S["segs"]:
                if s[0] != "pick": continue
                r = pick_sound(s[3], s[5], s[5] + s[2] - s[1], db, x, fs)
                if r: P += r[0]
                else: miss("pickup_level", "The line read again at %s is too short to compare with the take." % mmss(s[5]))
    elif xs is not None: miss("dead_air", "The finished voice is under a second long.")

    # the captions
    caps = S.get("captions"); cues = [(c["t0"], c["t1"], c["lines"]) for c in caps["cues"]] if caps else None
    if cues is None:
        for code in ("caption_time", "caption_fit", "caption_words"): miss(code, "This edit's account holds no captions.")
    else:
        rules = captions(cues, length, shape); P += [p for group in rules.values() for p in group]
        if voiced is not None: P += bare_problems(bare_speech(voiced, cues, length))
        words = (_json(plan.get("words") or "", None) or _json(os.path.join(work, "words.json"), {}) or {}).get("words")
        if words: P += caption_words(cues, words, S["segs"], plan, own_wording(edit))
        else: miss("caption_words", "The timed words of this recording are not there.")

    # the head in the frame
    faces = {"take": _json(os.path.join(work, "face.json")), "cam2": _json(os.path.join(work, "cam2", "face.json"))}
    for i, pk in enumerate(plan.get("pickups") or []):
        faces[i] = _json(os.path.join(work, "pick_" + os.path.splitext(re.split(r"[\\/]", pk.get("file") or "")[-1])[0], "face.json"))
    used = [k for k in ("take", "cam2") if k in kinds] + sorted({s[3] for s in S["segs"] if s[0] == "pick"})
    if any(faces.get(k) for k in used):
        for k in used:
            if faces.get(k) is None: miss("head_edge", "The face was not followed in the %s." % {"take": "main camera", "cam2": "second camera"}.get(k, "line read again"))
        got, none = heads(S, plan, faces, shape); P += got
        for t in none: P.append(problem("head_edge", "WARN", "No face was found in the shot at %s." % mmss(t), t, t, edge="none"))
    else: miss("head_edge", "The face was not followed in this recording.")

    # only the finished picture shows these
    if "cam2" in kinds and "take" in kinds: miss("camera_light", "How the two cameras' faces match in brightness shows only in the finished picture.")
    miss("black", "How dark the picture is shows only in the finished picture.")
    P.sort(key=lambda p: (p["t0"] is None, p["t0"] or 0))
    return {"version": 1, "problems": stamped(P, shape, "predicted"), "not_measured": unknown}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("description"); ap.add_argument("--plan", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        S, plan = [json.load(open(f, encoding="utf-8-sig")) for f in (a.description, a.plan)]
        if not S["parts"] or not S["segs"] or not S["fps"] > 0: raise ValueError("it has no pieces")
        R = predict(S, plan, os.path.dirname(os.path.dirname(os.path.abspath(a.description))), re.sub(r"_edit\.json$", "", os.path.basename(a.plan)))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
        print("PREDICT the edit's account could not be read (%s: %s)" % (type(e).__name__, str(e)[:200])); return 2
    tmp = a.out + ".new"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(R, f, indent=1)
    os.replace(tmp, a.out)
    n = [sum(p["level"] == l for p in R["problems"]) for l in ("FAIL", "WARN")]
    print("PREDICT %s: %d fault(s), %d warning(s), %d thing(s) that only the finished video can show" % (R["problems"][0]["shape"] if R["problems"] else S.get("shape", ""), n[0], n[1], len(R["not_measured"])))
    return 0


if __name__ == "__main__": sys.exit(main())
