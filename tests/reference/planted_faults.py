"""How many faults does the check before the video is made find, and how often does it cry wolf?

    python tests/reference/planted_faults.py [--edits 40] [--show]

Makes good edits (a made-up voice, words, captions, face track, plan and description; both shapes, with and without a
second camera and a line read again), plants one fault at a time, small and large, and runs qa_predict.py on each.
A small fault is just past the limit in qa_predict.py. Prints one row for each fault. Nothing real is read or kept.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engines" / "takeeditor"))
import qa_predict  # noqa: E402
import true_timing  # noqa: E402

FS = 48000
WORDS = "we make a small film here today and then talk about light sound people work paper bright morning table garden window river simple story".split()
SIZE = {"16x9": {"wide": 1.0, "medium": 1.38}, "9x16": {"wide": 1.9, "medium": 2.13}}


class Edit:
    """A good edit in memory. `save` puts it in a folder and `check` runs the prediction on it."""

    def __init__(self, seed):
        self.rng = r = np.random.default_rng(seed)
        self.shape = ("16x9", "9x16")[seed % 2]
        self.fps = [30.0, 30000 / 1001, 25.0][seed % 3]
        self.OW, self.OH = (1920, 1080) if self.shape == "16x9" else (1080, 1920)
        cam2, pick = seed % 4 in (1, 3), seed % 4 in (2, 3)
        snap = lambda t: round(t * self.fps) / self.fps
        # the take: sentences of words, with pauses between
        t, self.words, sentences = 1.0, [], []
        for _ in range(12):
            first = len(self.words)
            for k in range(int(r.integers(8, 15))):
                d = float(r.uniform(.17, .42))
                self.words.append({"w": str(r.choice(WORDS)), "t0": round(t, 3), "t1": round(t + d, 3)})
                t += d + float(r.choice([.02, .05, .3], p=[.6, .3, .1]))
            self.words[-1]["w"] += "."
            sentences.append((first, len(self.words)))
            t += float(r.uniform(.5, 1.5))
        self.take_len = t + 2
        cut_after = {2: "cut", 5: "cut", 8: "cut"}
        # pieces: every few sentences, with a pause cut between them
        starts = [0] + [i + 1 for i in cut_after]
        ends = [i for i in cut_after] + [len(sentences) - 1]
        self.plan = {"take": "Talk_take_01.mp4", "fps": self.fps, "size": [1920, 1080], "picture": [0, 0, 1920, 1080], "picture_late": 0.0,
                     "sync": ["main camera: the picture was +0 ms behind the sound (40 words): corrected"], "cuts": [], "cut_why": [], "shots": []}
        self.segs, self.parts, at = [], [], 0.0
        for n, (a, b) in enumerate(zip(starts, ends)):
            w0, w1 = self.words[sentences[a][0]], self.words[sentences[b][1] - 1]
            self.segs.append(["take", snap(w0["t0"] - .3), snap(w1["t1"] + .35), None, None, 0.0])
        if pick:                                               # the third piece is replaced by the same words, read again
            old = self.segs[2]
            gap = [self.segs[1][2], self.segs[3][1]]
            shift = 7.0
            self.plan["pickups"] = [{"file": "Talk_take_02.mp4", "t0": gap[0], "t1": gap[1], "p0": old[1] - shift, "p1": old[2] - shift, "fps": self.fps, "size": [1920, 1080],
                                     "picture_late": 0.0, "map": [[w["t0"], w["t0"] - shift] for w in self.words if old[1] < w["t0"] < old[2]]}]
            self.segs[2] = ["pick", snap(old[1] - shift), snap(old[1] - shift) + old[2] - old[1], 0, gap, 0.0]
        for s in self.segs:
            s[5], at = at, at + s[2] - s[1]
        self.total = round(at * self.fps)
        if cam2:
            self.plan["cam2"] = {"file": "cam2.mp4", "fps": self.fps, "lag": .4, "picture_late": 0.0, "size": [1920, 1080]}
            self.plan["sync"].append("second camera: the picture was +0 ms behind the sound (30 words): corrected")
        # shots: each piece in one or two sizes, never the same size across a cut
        rec, size = 0, "medium"
        for n, s in enumerate(self.segs):
            a, b = round(s[1] * self.fps), round(s[2] * self.fps)
            kind = "pick" if s[0] == "pick" else "cam2" if cam2 and n == 1 else "take"
            mid = None if kind != "take" else next((round((x["t1"] + .1) * self.fps) for x in self.words if x["w"].endswith(".") and s[1] + 6 < x["t1"] < s[2] - 6), None)
            for x0, x1 in [(a, b)] if mid is None else [(a, mid), (mid, b)]:
                size = "wide" if size == "medium" else "medium"
                scale = SIZE[self.shape][size]
                cx, cy = 960.0, 540.0
                off = round(.4 * self.fps) if kind == "cam2" else 0
                self.parts.append({"id": "p%03d" % len(self.parts), "kind": kind, "src": {"take": "Talk_take_01.mp4", "cam2": "cam2.mp4", "pick": "Talk_take_02.mp4"}[kind], "graded": None,
                                   "in": x0 - off, "n": x1 - x0, "src_fps": self.fps, "rec": rec, "frames": round(self.take_len * self.fps) + 60, "size": size, "scale": scale, "cx": cx, "cy": cy,
                                   "W": 1920, "H": 1080, "soft": None, "color": None})
                rec += x1 - x0
        self.total = rec
        # the face, two looks a second, moving a little, with room above it in both shapes and sizes
        self.faces = {}
        for name in ("take", "cam2", "pick"):
            step = max(1, round(self.fps / 2))
            self.faces[name] = [{"f": f + 1, "x": 420 + float(r.normal(0, 3)), "y": 158 + float(r.normal(0, 3)), "w": 120, "h": 150} for f in range(0, round(self.take_len * self.fps), step)]
        # captions: up to six words, broken to fit
        self.cues = []
        for a, b in sentences:
            ws = self.words[a:b]
            groups = [ws[i:i + 6] for i in range(0, len(ws), 6)]
            if len(groups) > 1 and len(groups[-1]) < 3:
                rest = groups.pop()
                groups[-1] = groups[-1] + rest
            for g in groups:
                t0, t1 = (qa_predict.edit_time(w, self.segs, self.plan.get("pickups") or []) for w in (g[0]["t0"], g[-1]["t0"]))
                self.cues.append({"t0": t0, "t1": t1 + .5, "lines": self.wrap([w["w"] for w in g]), "take": g[0]["t0"]})
        for c, d in zip(self.cues, self.cues[1:]):
            c["t1"] = min(c["t1"], d["t0"] - .02)
        self.cues[-1]["t1"] = min(self.cues[-1]["t1"], self.total / self.fps)
        self.x = self.speak()

    def wrap(self, ws):
        line = " ".join(ws)
        if len(line) <= 38:
            return [line]
        k = min(range(1, len(ws)), key=lambda i: abs(len(" ".join(ws[:i])) - len(line) / 2))
        return [" ".join(ws[:k]), " ".join(ws[k:])]

    def speak(self):
        """A buzz with a slow swell for each word, over the noise of a room, at the usual loudness"""
        r, n = self.rng, round(self.total * FS / self.fps)
        x = r.normal(0, 1, n) * .0012
        for w in self.words:
            t = qa_predict.edit_time(w["t0"], self.segs, self.plan.get("pickups") or [])
            if t is None:
                continue
            d = w["t1"] - w["t0"]
            i, m = round(t * FS), round(d * FS)
            m = min(m, n - i)
            k = np.arange(m) / FS
            f = r.uniform(100, 140)
            s = sum(np.sin(2 * np.pi * f * h * k + r.uniform(0, 6)) / h ** 1.2 for h in range(1, 24)) + r.normal(0, .25, m)
            x[i:i + m] += s * np.minimum(1, np.minimum(k / .03, (d - k) / .05).clip(0)) * r.uniform(.08, .11)
        for _ in range(3):
            x *= 10 ** ((-14 - qa_predict.loudness(x, FS)) / 20)
            x = np.clip(x, -.8, .8)
        return x

    def at(self, t):
        return round(t * FS)

    def save(self, folder):
        root = Path(folder)
        edit, work = root / "edit_v001", root / "edit_v001/_build/Talk_take_01"
        (work / "cam2").mkdir(parents=True, exist_ok=True)
        (work / "pick_Talk_take_02").mkdir(exist_ok=True)
        S = self.description(root)
        for p in S["inputs"]:
            Path(p["path"]).write_bytes(b"x")
            s = Path(p["path"]).stat()
            p.update(size=s.st_size, mtime_ns=s.st_mtime_ns)
        with wave.open(S["voice"], "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(FS)
            w.writeframes((np.clip(self.x, -1, 1) * 32767).astype("<i2").tobytes())
        put = lambda p, v: p.write_text(json.dumps(v), encoding="utf-8")
        put(work / "words.json", {"version": 2, "words": self.words})
        put(work / "face.json", self.faces["take"])
        put(work / "cam2/face.json", self.faces["cam2"])
        put(work / "pick_Talk_take_02/face.json", self.faces["pick"])
        plan = dict(self.plan, words=str(work / "words.json"))
        put(edit / "Talk_take_01_edit.json", plan)
        put(edit / f"_build/Talk_take_01_{self.shape}_segs.json", S)
        return S, plan, str(edit)

    def description(self, root):
        full = lambda f: str(root / f)
        rate = true_timing.exact_rate(self.fps)
        parts = copy.deepcopy(self.parts)
        for p in parts:
            p["src"] = full(p["src"])
            if p["soft"]:
                p["soft"]["src"] = full(p["soft"]["src"])
        pieces, at = [], 0
        for s in self.segs:
            n = round((s[2] - s[1]) * FS)
            pieces.append({"kind": s[0], "src": full("Talk_take_01.mp4"), "s0": s[1], "s1": s[2], "at": round(s[5] * FS), "n": n, "gain_db": 0.0, "eq": [], "lead": 0, "tail": 0})
        voice = str(root / f"edit_v001/_build/Talk_take_01_{self.shape}_voice.wav")
        return {"version": 2, "shape": self.shape, "rate": [rate.numerator, rate.denominator], "fps": self.fps, "frame": [self.OW, self.OH], "total_frames": self.total, "start": self.segs[0][1],
                "total": self.total / self.fps, "plan": None, "inputs": [{"path": p} for p in sorted({p["src"] for p in parts} | {full(f) for f in getattr(self, "extra_files", [])}) if "gone" not in p],
                "parts": parts, "segs": self.segs, "soft": [dict(p["soft"], rec=p["rec"]) for p in parts if p["soft"]], "voice": voice, "voice_raw": voice,
                "sound": {"rate": FS, "pieces": getattr(self, "pieces", None) or pieces, "voice_final": voice, "voice_kind": "made"},
                "captions": {"cues": self.cues, "burned": self.shape == "9x16"}, "vignette": None, "fade_out": 15, "rendered": False, "notes": []}

    def check(self):
        with tempfile.TemporaryDirectory() as tmp:
            S, plan, edit = self.save(tmp)
            return qa_predict.predict(S, plan, edit, "Talk_take_01")


# ---- the faults. Each changes a good edit and gives the second it is at, or the piece (None: anywhere), or False when this edit has no place for it
def _piece(e, p): return p["rec"] / e.fps, (p["rec"] + p["n"]) / e.fps


def _quiet(e, seconds):
    t = e.total / e.fps * .45
    e.x[e.at(t):e.at(t + seconds)] = e.rng.normal(0, .0012, e.at(t + seconds) - e.at(t))
    return t


def pause(small): return lambda e: _quiet(e, 2.0 if small else 4.0)


def slow_start(small):
    def go(e):
        n = e.at(1.4 if small else 3.0)
        e.x[:n] = e.rng.normal(0, .0012, n)
        return 0
    return go


def short(small):
    def go(e):
        i = next((i for i in range(1, len(e.parts) - 1) if e.parts[i]["kind"] == e.parts[i - 1]["kind"] == "take" and e.parts[i - 1]["in"] + e.parts[i - 1]["n"] == e.parts[i]["in"]), None)
        if i is None: return False
        p, q = e.parts[i - 1], e.parts[i]
        move = p["n"] - round((2.8 if small else .9) * e.fps)
        p["n"] -= move
        q["in"] -= move; q["rec"] -= move; q["n"] += move
        return p["rec"] / e.fps
    return go


def jump(small):
    def go(e):
        for p, q in zip(e.parts, e.parts[1:]):
            if p["kind"] == q["kind"] == "take" and q["in"] - p["in"] - p["n"] > 5:
                q["scale"] = p["scale"] * (1.035 if small else 1)
                if not small: q["size"] = p["size"]
                return q["rec"] / e.fps
        return False
    return go


def lips(kind, small):
    def go(e):
        p = next((p for p in e.parts[1:] if p["kind"] == kind), None)
        if p is None: return False
        p["in"] += math.ceil((.075 if small else .4) * e.fps)
        return _piece(e, p)
    return go


def sound_moved(small):
    def go(e):
        S = e.description(Path("."))["sound"]["pieces"]
        S[1]["s0"] += .08 if small else .5
        e.pieces = S
        return e.segs[1][5]
    return go


def pick_level(db):
    def go(e):
        s = next((s for s in e.segs if s[0] == "pick"), None)
        if s is None: return False
        a, b = e.at(s[5]), e.at(s[5] + s[2] - s[1])
        e.x[a:b] *= 10 ** (db / 20)
        return s[5]
    return go


def pick_click(small):
    def go(e):
        s = next((s for s in e.segs if s[0] == "pick"), None)
        if s is None: return False
        e.x[e.at(s[5]) + 10] = .4 if small else .9
        return s[5]
    return go


def cue(change):
    def go(e):
        i = len(e.cues) // 2
        t = e.cues[i]["t0"]
        change(e, i)
        return t
    return go


def overlap(by): return cue(lambda e, i: e.cues[i - 1].update(t1=e.cues[i]["t0"] + by))


def moved(by):
    def go(e):
        i = len(e.cues) // 2
        t = e.cues[i]["t0"]
        for c in e.cues[i:]:
            c["t0"] += by; c["t1"] += by
        while e.cues[-1]["t0"] > e.total / e.fps - 1: e.cues.pop()
        return t, t + by
    return go


def swap(e, i): e.cues[i], e.cues[i + 1] = e.cues[i + 1], e.cues[i]


def fast(share):
    return cue(lambda e, i: e.cues[i].update(t1=e.cues[i]["t0"] + len(qa_predict.words_in(e.cues[i]["lines"])) / share))


def fit(letters):
    def go(e, i):
        ws = qa_predict.words_in(e.cues[i]["lines"])
        line = " ".join(ws)
        limit = qa_predict.LINE[e.shape][0] + letters
        while len(line) < limit: line += "m"                    # one long word more: only the width is at fault here
        e.words = [dict(w) for w in e.words]
        k = min(range(len(e.words)), key=lambda n: abs(e.words[n]["t0"] - e.cues[i]["take"])) + len(ws) - 1
        e.words[k]["w"] = line.split()[-1]
        e.cues[i]["lines"] = [line]
    return cue(go)


def too_many_lines(e, i): e.cues[i]["lines"] = qa_predict.words_in(e.cues[i]["lines"])


def words(change):
    def go(e, i):
        ws = change(qa_predict.words_in(e.cues[i]["lines"]))
        e.cues[i]["lines"] = e.wrap(ws)
    return cue(go)


def bare(n):
    def go(e, i): del e.cues[i:i + n]
    return cue(go)


def head(kind, share):
    """the top of the head at this share of the frame, all through one shot"""
    def go(e):
        p = next((p for p in e.parts if p["kind"] == kind), None)
        if p is None: return False
        y = ((share * e.OH - e.OH / 2) / p["scale"] + p["cy"]) / 2
        for f in e.faces[kind]:
            if p["in"] <= f["f"] - 1 <= p["in"] + p["n"]: f["y"] = y
        return _piece(e, p)
    return go


def aside(share):
    def go(e):
        p = e.parts[0]
        x = ((-share * e.OW - e.OW / 2) / p["scale"] + p["cx"]) / 2
        for f in e.faces["take"]:
            if p["in"] <= f["f"] - 1 <= p["in"] + p["n"]: f["x"] = x
        return _piece(e, p)
    return go


def lean(e):
    p = e.parts[0]
    f = [f for f in e.faces["take"] if p["in"] <= f["f"] - 1 <= p["in"] + p["n"]][-1]
    f["y"] = ((-.05 * e.OH - e.OH / 2) / p["scale"] + p["cy"]) / 2
    return (f["f"] - 1 - p["in"]) / e.fps


def louder(db):
    def go(e): e.x = np.clip(e.x * 10 ** (db / 20), -.95, .95)
    return go


def clip(small):
    def go(e):
        if small:
            i = e.at(5); e.x[i:i + 30] = 1.0
        else: e.x = np.clip(e.x * 6, -1, 1); e.x *= 1.0
    return go


def frames(over):
    def go(e):
        p = e.parts[1]
        p["frames"] = p["in"] + p["n"] - over
        return p["rec"] / e.fps
    return go


def hole(n):
    def go(e):
        for p in e.parts[2:]: p["rec"] += n
        return e.parts[2]["rec"] / e.fps
    return go


def gone(e):
    e.parts[1]["graded"] = "gone_graded.mp4"
    return e.parts[1]["rec"] / e.fps


F = [("dead_air", "pause of 2 s", pause(True)), ("dead_air", "pause of 4 s", pause(False)),
     ("dead_air", "1.4 s before the first word", slow_start(True)), ("dead_air", "3 s before the first word", slow_start(False)),
     ("short_shot", "shot of 2.8 s", short(True)), ("short_shot", "shot of 0.9 s", short(False)),
     ("jump", "sizes 3.5% apart", jump(True)), ("jump", "same size", jump(False)),
     ("lip_sync", "main camera 75 ms off", lips("take", True)), ("lip_sync", "main camera 400 ms off", lips("take", False)),
     ("lip_sync", "second camera 75 ms off", lips("cam2", True)), ("lip_sync", "second camera 400 ms off", lips("cam2", False)),
     ("lip_sync", "line read again 75 ms off", lips("pick", True)), ("lip_sync", "line read again 400 ms off", lips("pick", False)),
     ("lip_sync", "sound piece 80 ms off", sound_moved(True)), ("lip_sync", "sound piece 500 ms off", sound_moved(False)),
     ("pickup_level", "3 dB louder", pick_level(3)), ("pickup_level", "3 dB quieter", pick_level(-3)),
     ("pickup_level", "8 dB louder", pick_level(8)), ("pickup_level", "8 dB quieter", pick_level(-8)),
     ("pickup_level", "small click", pick_click(True)), ("pickup_level", "loud click", pick_click(False)),
     ("caption_time", "overlap of 0.05 s", overlap(.05)), ("caption_time", "overlap of 2 s", overlap(2)),
     ("caption_time", "two in the wrong order", cue(swap)), ("caption_time", "6 words a second", fast(6)), ("caption_time", "15 words a second", fast(15)),
     ("caption_time", "all 1.2 s late", moved(1.2)), ("caption_time", "all 5 s late", moved(5)), ("caption_time", "one caption missing", bare(1)), ("caption_time", "three captions missing", bare(3)),
     ("caption_fit", "2 letters too long", fit(2)), ("caption_fit", "40 letters too long", fit(40)), ("caption_fit", "a word a line", cue(too_many_lines)),
     ("caption_words", "one word left out", words(lambda w: w[:2] + w[3:])), ("caption_words", "one word changed", words(lambda w: w[:1] + ["zebra"] + w[2:])),
     ("caption_words", "four words more", words(lambda w: w + "nobody says these words".split())), ("caption_words", "a whole caption changed", words(lambda w: "entirely other text is here".split())),
     ("head_edge", "just touching, main camera", head("take", .045)), ("head_edge", "head cut off, main camera", head("take", -.1)),
     ("head_edge", "just touching, second camera", head("cam2", .045)), ("head_edge", "head cut off, line read again", head("pick", -.1)),
     ("head_edge", "out at the side, a little", aside(.03)), ("head_edge", "out at the side, much", aside(.12)), ("head_edge", "leans out at the end of a shot", lean),
     ("loudness", "1.5 dB quiet", louder(-1.5)), ("loudness", "8 dB quiet", louder(-8)), ("loudness", "1.5 dB loud", louder(1.5)),
     ("clipping", "30 samples at the limit", clip(True)), ("clipping", "much too loud", clip(False)),
     ("missing_frames", "3 frames past the end", frames(3)), ("missing_frames", "2 s past the end", frames(60)),
     ("missing_frames", "1 frame between shots", hole(1)), ("missing_frames", "30 frames between shots", hole(30)), ("missing_frames", "a file is gone", gone)]


def bad(r): return [p for p in r["problems"] if p["level"] in ("FAIL", "WARN")]


def run(edits, first=0, only=""):
    """-> {"good", "alarms", "rows": [(code, fault, planted, found)], "missed"}"""
    good, alarms, clean, edit = 0, [], [], []
    for seed in range(first, first + edits):
        edit.append(Edit(seed))
        got = bad(edit[-1].check())
        good += 1
        clean.append({(p["code"], p["t0"]) for p in got})
        if got: alarms.append((seed, got))
    rows, missed = [], []
    for n, (code, name, plant) in enumerate(F):
        if only not in code: continue
        planted = found = 0
        for seed in range(first, first + edits):
            if (seed + n) % 5 and edits > 8: continue            # each fault in a fifth of the edits, all kinds of edit
            e = copy.deepcopy(edit[seed - first])
            at = plant(e)
            if at is False: continue
            planted += 1
            a, b = (None, None) if at is None else at if isinstance(at, tuple) else (at, at)
            # a caption that is gone is a fault of its time or of its words, whichever rule sees it
            codes = {code, "caption_words"} if name.endswith("missing") else {code}
            got = [p for p in bad(e.check()) if p["code"] in codes and (p["code"], p["t0"]) not in clean[seed - first]
                   and (at is None or p["t0"] is None or p["t0"] - 3 <= b and a <= max(p["t1"] or 0, p["t0"]) + 3 or code == "missing_frames")]
            if got: found += 1
            else: missed.append((code, name, seed))
        rows.append((code, name, planted, found))
    return {"good": good, "alarms": alarms, "rows": rows, "missed": missed}


def table(r):
    out = ["| Code | Fault | Planted | Found |", "|---|---|---|---|"] + ["| %s | %s | %d | %d |" % row for row in r["rows"]]
    n, k = sum(x[2] for x in r["rows"]), sum(x[3] for x in r["rows"])
    return "\n".join(out + ["", "Found %d of %d (%.1f%%). Good edits with a false alarm: %d of %d (%.1f%%)." % (k, n, 100 * k / n, len(r["alarms"]), r["good"], 100 * len(r["alarms"]) / r["good"])])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--edits", type=int, default=40)
    ap.add_argument("--first", type=int, default=0, help="the first seed: another set of edits")
    ap.add_argument("--show", action="store_true", help="say what was missed and every false alarm")
    ap.add_argument("--only", default="", help="one code")
    a = ap.parse_args()
    r = run(a.edits, a.first, a.only)
    print(table(r))
    if a.show:
        for m in r["missed"]: print("missed", *m)
        for seed, got in r["alarms"]: print("alarm", seed, [(p["code"], p["text"]) for p in got])
