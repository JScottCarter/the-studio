"""What a cut looks like: the picture just before it against the picture just after it, and the best frames to join.

SPDX-License-Identifier: GPL-3.0-or-later

    python jump_look.py <job.json> <out.json>          (a Python that has OpenCV: STUDIO_ENGINE_PYTHON)

plan_edit.py asks this about every cut inside one camera. Three things are measured, on the frames that would really meet:
  landmarks  how far the eyes and the nose jump, as a share of the face's width (YuNet's own points: studio/faces)
  area       how much of the head, shoulders and hands changes, inside the framing of the finished video, once a change
             of brightness is taken out
  motion     which way and how fast the head goes in the three frames on each side; whether the hands or the eyes move
A cut may slide a few frames inside its pause to the pair of frames that match best. choose() then says: a straight cut, a
short dissolve, or neither (the plan then changes the size of the shot). Nothing here decides what is cut.

job.json: {"cuts": [{"id", "video", "fps" (the file's), "rate" (the edit's), "shift" (seconds from take time to this file's
picture), "late" (frames, instead of shift, for the take itself), "face": [x, y, height], "picture": [x0, y0, x1, y1],
"c0", "c1", "room0": [from, to], "room1": [from, to], "gone": [least, most] (seconds taken out)}]}
out.json: {"cuts": [{"id", "c0", "c1", "landmarks", "area": {size: ...}, "soft": {...}, ...} or {"id", "none": why}]}
"""
import json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))

# ---- the numbers, in one place (starting values of the plan of December 25, 2026)
CUT_LANDMARKS, CUT_AREA = 0.02, 0.03            # a straight cut passes as one shot up to here
SOFT_LANDMARKS, SOFT_AREA = 0.04, 0.06          # a dissolve does, on every frame of it
SOFT_SECONDS = 5 / 30                           # how long a dissolve lasts: 5 frames at 30 a second
SLIDE = 0.20                                    # a cut's edge moves at most this far, seconds
BESIDE = 3                                      # frames looked at on each side for the movement
STILL = 0.004                                   # head speed (face widths a frame, at 30 a second) under which it has no direction
SPEED_STEP = 0.015                              # the head's speed may change this much across a straight cut
HANDS = 0.02                                    # hands or shoulders move: this share of the person changes in three frames
EYES = 0.30                                     # the eyes open, close or look away: how unlike the two eye pictures are (0 to 1)
CHANGED = 25                                    # a picture point has changed: grey levels of 255
SMALL = 640                                     # the width the pictures are compared at
FACE_PICTURE = 480                              # the face detector sees the head in a picture this wide

# How edit_take.py frames a shot (its SIZES and framing(), kept equal by tests/test_jump_look.py)
SIZES = {"16x9": {"wide": 0.30, "medium": 1.38, "close": 1.50, "max": 1.75, "eye": 0.40, "head": 0.17, "floor": 1.0},
         "9x16": {"wide": 0.20, "medium": 1.12, "close": 1.40, "max": 2.50, "eye": 0.36, "head": 0.10, "floor": 1.06}}
FRAME = {"16x9": (1920, 1080), "9x16": (1080, 1920)}


def framing(face, size, pic, shape):
    """(scale, centre x, centre y): what the finished video shows of this camera's picture"""
    S, (OW, OH) = SIZES[shape], FRAME[shape]; px0, py0, px1, py1 = pic; fx, fy, fh = face
    s_min = max(OW / (px1 - px0), OH / (py1 - py0)); top = max(S["max"], s_min)
    s_w = min(top, max(s_min * S["floor"], OH * S["wide"] / fh))
    s = min(top, s_w * {"wide": 1.0, "medium": S["medium"], "close": S["close"]}[size])
    s = min(s, max(s_min, OH * 0.62 / fh)); cw, ch = OW / s, OH / s
    cx = min(max(fx, px0 + cw / 2), px1 - cw / 2)
    cy = min(fy - S["eye"] * ch + ch / 2, fy - fh / 2 - S["head"] * ch + ch / 2)
    return s, cx, min(max(cy, py0 + ch / 2), py1 - ch / 2)


def soft_frames(rate):
    return max(3, int(round(SOFT_SECONDS * rate)))


def soft_passes(m, size):
    s = m["soft"]
    return s["landmarks"] <= SOFT_LANDMARKS and s["area"][size] <= SOFT_AREA and not (m["hands"] or m["eyes"] or s["eyes"] or m["opposite"])


def choose(m, size):
    """("cut", "dissolve" or None, why in words) for a measured join that keeps the framing it had"""
    area, soft = m["area"][size], m["soft"]
    said = "the eyes and nose jump %.1f%% of the face's width, %.1f%% of the person changes" % (100 * m["landmarks"], 100 * area)
    if m["landmarks"] <= CUT_LANDMARKS and area <= CUT_AREA and not m["opposite"] and not m["eyes"] and m["speed_step"] <= SPEED_STEP:
        return "cut", "a straight cut: " + said
    no = [w for w, bad in (("the hands or shoulders move", m["hands"]), ("the eyes open, close or turn", m["eyes"] or soft["eyes"]),
                           ("the head turns back the other way", m["opposite"])) if bad]
    if soft_passes(m, size):
        return "dissolve", "a %d frame dissolve: at most %.1f%% and %.1f%%" % (soft["n"], 100 * soft["landmarks"], 100 * soft["area"][size])
    return None, said + ("; " + ", ".join(no) if no else "")


# ---------------------------------------------------------------- from here on OpenCV is needed
def _tools():
    import cv2, numpy as np
    d = os.path.join(HERE, "..", "..", "studio", "faces")
    if d not in sys.path: sys.path.insert(0, d)
    import track_face
    return cv2, np, track_face


class Look:
    """The frames of one file near a cut, each brought down to what is compared"""

    def __init__(self, video, fps, face, detector):
        self.cv2, self.np, self.tf = _tools()
        self.cap = self.cv2.VideoCapture(video)
        if not self.cap.isOpened(): raise ValueError("%s cannot be opened" % os.path.basename(video))
        self.fps, self.det, self.seen, self.known = fps, detector, {}, {}
        self.W, self.H = int(self.cap.get(3)), int(self.cap.get(4)); self.k = min(1.0, SMALL / self.W)
        x, y, h = face; half = h * 1.15
        self.box = [int(max(0, x - half)), int(max(0, y - half)), int(min(self.W, x + half)), int(min(self.H, y + half))]

    def read(self, first, last):
        """frames first to last, by their time in the file: on a camera with an uneven rate the frame's number is not its time"""
        want = [i for i in range(max(0, first), last + 1) if i not in self.seen]
        if not want: return
        cv2 = self.cv2; self.cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, (want[0] - 1.5) / self.fps * 1000)); held = None
        half = 0.5 / self.fps
        while want:
            ok, im = self.cap.read()
            t = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000 if ok else math.inf
            while want and held is not None and t > want[0] / self.fps + half:       # the one before is the frame shown at that time
                self.seen[want.pop(0)] = self._facts(held)
            if not ok: break
            held = im

    def _facts(self, im):
        cv2, np = self.cv2, self.np
        g = cv2.GaussianBlur(cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), None, fx=self.k, fy=self.k, interpolation=cv2.INTER_AREA), (0, 0), 1.4)
        out = {"grey": g, "face": None}
        for x0, y0, x1, y1 in (self.box, [0, 0, self.W, self.H]):                    # the head where it usually is, then anywhere
            c = im[y0:y1, x0:x1]; k = FACE_PICTURE / max(c.shape[:2]) if (x1 - x0) < self.W else min(1.0, 960 / self.W)
            s = cv2.resize(c, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
            self.det.setInputSize((s.shape[1], s.shape[0])); f = self.det.detect(s)[1]
            if f is None or not len(f): continue
            e = max(f, key=lambda v: float(v[2]) * float(v[3])); q = e[4:10].reshape(3, 2) / k + [x0, y0]     # two eyes and the nose
            w = float(e[2]) / k; grey = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY); eyes = []
            for p in q[:2]:
                r = cv2.getRectSubPix(grey, (max(4, int(w * .28)), max(4, int(w * .16))), (float(p[0]), float(p[1])))
                r = cv2.GaussianBlur(cv2.resize(r, (56, 32)), (0, 0), 1.5).astype(np.float32); r -= r.mean(); eyes.append(r / (np.linalg.norm(r) + 1e-6))
            out.update(face=[float(e[0]) / k + x0, float(e[1]) / k + y0, w, float(e[3]) / k], points=q.astype(float), eyes=eyes)
            break
        return out


def _meet(p, q):
    return max(p[0], q[0]), max(p[1], q[1]), min(p[2], q[2]), min(p[3], q[3])


def _compare(L, a, b, windows=None):
    """two frames of Look.seen: {landmarks, area: {size: share}, eyes, hands (the change outside the head)} or None"""
    key = (a, b, windows is not None)
    if key not in L.known: L.known[key] = _compared(L, a, b, windows or {})
    return L.known[key]


def _compared(L, a, b, windows):
    np, cv2 = L.np, L.cv2; A, B = L.seen.get(a), L.seen.get(b)
    if not A or not B or not A["face"] or not B["face"]: return None
    k = L.k; H, W = A["grey"].shape
    # brightness: a camera's own exposure drifts, and the points that stayed say by how much
    sa, sb = A["grey"][::6, ::6].astype(np.float32), B["grey"][::6, ::6].astype(np.float32); ok = (sa > 25) & (sa < 235) & (sb > 25) & (sb < 235)
    gain = float(np.clip(np.median(sa[ok] / sb[ok]), 0.7, 1.4)) if ok.sum() > 50 else 1.0
    off = cv2.compare(cv2.absdiff(A["grey"], cv2.convertScaleAbs(B["grey"], alpha=gain)), CHANGED, cv2.CMP_GT)
    x, y, fw, fh = [v * k for v in A["face"]]; cx = x + fw / 2
    whole = (0, 0, W, H); chin = min(H, y + 1.05 * fh)
    head = _meet((cx - .75 * fw, y - .45 * fh, cx + .75 * fw, chin), whole); body = _meet((cx - 1.8 * fw, chin, cx + 1.8 * fw, H), whole)
    near = _meet((cx - 2.4 * fw, y - .6 * fh, cx + 2.4 * fw, H), whole)                  # wider than the person: a raised hand counts too
    size_of = lambda r: max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])
    def count(r):
        c = off[max(0, int(r[1])):max(0, int(math.ceil(r[3]))), max(0, int(r[0])):max(0, int(math.ceil(r[2])))]
        return cv2.countNonZero(c) if c.size else 0
    out = {"landmarks": float(np.linalg.norm(A["points"] - B["points"], axis=1).max() / ((A["face"][2] + B["face"][2]) / 2)),
           "eyes": max(1 - float((p * q).sum()) for p, q in zip(A["eyes"], B["eyes"])),
           "hands": max(0, count(near) - count(_meet(near, head))) / max(1.0, size_of(head) + size_of(body)), "area": {}}
    for size, wins in windows.items():
        out["area"][size] = max(count(_meet(near, w)) / max(1.0, size_of(_meet(head, w)) + size_of(_meet(body, w))) for w in ([v * k for v in w_] for w_ in wins))
    return out


def _speed(L, a, b):
    """how far the head goes a frame, in face widths, from frame a to b: (x, y)"""
    A, B = L.seen.get(a), L.seen.get(b)
    if a == b or not A or not B or not A["face"] or not B["face"]: return None
    return (B["points"].mean(0) - A["points"].mean(0)) / A["face"][2] / (b - a) * L.fps / 30.0


def look_at(c, detector):
    """one cut of the job -> its entry of the answer"""
    fps, rate = float(c["fps"]), float(c["rate"]); n = soft_frames(rate)
    src = (lambda f: f + int(c["late"])) if "late" in c else (lambda f: int(round((f / rate + c["shift"]) * fps)))
    L = Look(c["video"], fps, c["face"], detector)
    f0, f1 = int(round(c["c0"] * rate)), int(round(c["c1"] * rate))
    r0 = [f for f in range(int(math.ceil(c["room0"][0] * rate - 1e-6)), int(c["room0"][1] * rate + 1e-6) + 1)] or [f0]
    r1 = [f for f in range(int(math.ceil(c["room1"][0] * rate - 1e-6)), int(c["room1"][1] * rate + 1e-6) + 1)] or [f1]
    if f0 not in r0: r0 = sorted(r0 + [f0])
    if f1 not in r1: r1 = sorted(r1 + [f1])
    last = int(L.cap.get(7)) - 1
    L.read(src(r0[0] - BESIDE), src(r0[-1] + n)); L.read(src(r1[0] - 1), src(r1[-1] + max(n, BESIDE)))
    windows = {}
    for size in ("wide", "medium", "close"):
        windows[size] = []
        for shape, (ow, oh) in FRAME.items():
            s, cx, cy = framing(c["face"], size, c["picture"], shape); windows[size].append((cx - ow / s / 2, cy - oh / s / 2, cx + ow / s / 2, cy + oh / s / 2))
    # frame f0 would have come next: what is shown instead is f1, and a dissolve lays f0 + i under f1 + i
    best = []
    for a in r0:
        for b in r1:
            if (a, b) != (f0, f1) and not c["gone"][0] * rate - .5 <= b - a <= c["gone"][1] * rate + .5: continue
            A, B = L.seen.get(src(a)), L.seen.get(src(b))
            if not A or not B or not A["face"] or not B["face"]: continue
            j = float(L.np.linalg.norm(A["points"] - B["points"], axis=1).max() / A["face"][2])
            v = _speed(L, src(a - BESIDE), src(a)), _speed(L, src(b), src(b + BESIDE))
            step = float(L.np.linalg.norm(v[0] - v[1])) if v[0] is not None and v[1] is not None else 0.0
            eyes = max(1 - float((p * q).sum()) for p, q in zip(A["eyes"], B["eyes"]))
            quick = j / CUT_LANDMARKS + step / SPEED_STEP / 2 + eyes / EYES / 2 + 0.03 * (abs(a - f0) + abs(b - f1))
            best.append((quick, a, b))
    if not best: return {"id": c["id"], "none": "no face was found at the cut"}
    def full(a, b):
        m = _compare(L, src(a), src(b), windows)
        if m is None: return None
        m = dict(m)
        v = _speed(L, src(a - BESIDE), src(a)), _speed(L, src(b), src(b + BESIDE))
        m["opposite"] = m["moving"] = False; m["speed_step"] = 0.0
        if v[0] is not None and v[1] is not None:
            s0, s1 = [float(L.np.linalg.norm(q)) for q in v]
            m["opposite"] = bool(s0 > STILL and s1 > STILL and float((v[0] * v[1]).sum()) < -0.3 * s0 * s1); m["speed_step"] = round(float(L.np.linalg.norm(v[0] - v[1])), 4)
            m["speed"] = [round(s0, 4), round(s1, 4)]
        sides = [_compare(L, src(a - BESIDE), src(a)), _compare(L, src(b), src(b + BESIDE)), _compare(L, src(a), src(a + n - 1)), _compare(L, src(b), src(b + n - 1))]
        m["hands"] = any(s and s["hands"] > HANDS for s in sides)
        over = [_compare(L, src(a + i), src(b + i), windows) for i in range(n)]
        ends = src(a + n - 1) <= last and src(b + n - 1) <= last
        whole = ends and all(over)
        m["soft"] = {"n": n, "landmarks": max(o["landmarks"] for o in over) if whole else 9.0, "eyes": bool(any(s and s["eyes"] > EYES for s in sides[2:]) or not whole or max(o["eyes"] for o in over) > EYES),
                     "area": {s: max(o["area"][s] for o in over) if whole else 9.0 for s in windows}}
        m["eyes_change"] = round(m["eyes"], 3); m["eyes"] = m["eyes"] > EYES
        return m
    worth = lambda m: (m["landmarks"] / CUT_LANDMARKS + m["area"]["wide"] / CUT_AREA + 0.5 * min(3, m["soft"]["landmarks"] / SOFT_LANDMARKS) + 0.5 * min(3, m["soft"]["area"]["wide"] / SOFT_AREA)
                       + m["speed_step"] / SPEED_STEP / 2 + 2 * m["opposite"] + 2 * m["eyes"] + m["hands"])
    here, tried = full(f0, f1), []
    for _, a, b in sorted(best)[:24]:
        m = full(a, b)
        if m: tried.append(((0 if choose(m, "wide")[0] == "cut" else 1 if choose(m, "wide")[0] else 2), worth(m) + 0.05 * (abs(a - f0) + abs(b - f1)), a, b, m))
    if not tried: return {"id": c["id"], "none": "no face was found at the cut"}
    kind, w, a, b, m = min(tried, key=lambda t: t[:4])
    if here and kind == 2 and choose(here, "wide")[0] is None: a, b, m = f0, f1, here         # nothing is gained: the cut stays where it was
    r = lambda v: {k: r(x) for k, x in v.items()} if isinstance(v, dict) else round(v, 4) if isinstance(v, float) else v
    return r(dict(m, id=c["id"], c0=a, c1=b, moved=[a - f0, b - f1], before=None if here is None else {"landmarks": here["landmarks"], "area": here["area"]["wide"]}))


def main(job, out):
    cv2, np, tf = _tools(); det = tf.make_detector(); res = []
    for c in json.load(open(job, encoding="utf-8"))["cuts"]:
        try: res.append(look_at(c, det))
        except (ValueError, OSError, cv2.error) as e: res.append({"id": c["id"], "none": str(e).strip().splitlines()[-1][:200]})
    with open(out + ".new", "w", encoding="utf-8") as f: json.dump({"cuts": res}, f)
    os.replace(out + ".new", out)
    print("JUMP looked at %d cuts, %d could be measured" % (len(res), sum("none" not in r for r in res)), flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit("JUMP use: python jump_look.py <job.json> <out.json>")
    main(*sys.argv[1:])
