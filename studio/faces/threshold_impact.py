"""What the new face boxes do to every engine threshold that reads the box. SPDX-License-Identifier: GPL-3.0-or-later

    python threshold_impact.py --results <folder> --take-frames <folder> --plan <take>_edit.json --edit-video <edit.mp4>
                               [--source-qa <take>_QA.json] [--edit-qa <edit>_QA.json]

Run after calibrate.py (it reads <results>/take_windows.json, take_yunet_corrected.json and, for the b-roll test,
edit_windows.json and edit_yunet_corrected.json). Nothing is rendered and no engine is run: the engines' own sums
are done again here, once with the old detector's boxes and once with the new corrected ones, on the same frames.

  1. the check of the recording (qa_edit.py with no plan: a frame every 10 s) -> the face's share of the height,
     which make_edit.py line 229 holds against 0.42 ("no closer shots"), headroom, face brightness
  2. the plan (plan_edit.py): a hand at the face (lines 174-190), each shot's face (lines 713-718), and what
     edit_take.py's framing() (lines 399-416) makes of it: the enlargement of every shot, wide and upright
  3. the check of the finished edit (qa_edit.py with the plan: the middle of every shot and both sides of every
     cut): face missing, dark, bright, headroom under 0.055, head over 0.66, the head at cuts, edit against source
  4. b-roll (broll_blender.py line 43): would two looks half a second apart be called "another shot"?

The frames of step 3 are read from the finished video with OpenCV, not by Blender as the check does, and the
sharpness sum uses OpenCV's filters, not scipy's and Pillow's: the old-detector column is printed beside the
check's own stored numbers so the size of that difference can be seen.
Writes <results>/thresholds.md and thresholds.json.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
import track_face as tf                                   # noqa: E402
import calibrate as cal                                   # noqa: E402

import numpy as np                                        # noqa: E402

SIZES = {"16x9": {"wide": 0.30, "medium": 1.38, "close": 1.50, "max": 1.75, "eye": 0.40, "head": 0.17, "floor": 1.0},      # edit_take.py line 395
         "9x16": {"wide": 0.20, "medium": 1.12, "close": 1.40, "max": 2.50, "eye": 0.36, "head": 0.10, "floor": 1.06}}
mmss = lambda t: "%d:%04.1f" % (t // 60, t % 60)


def rgb(path):
    return tf.read_picture(path)[:, :, ::-1].astype(np.float32)


def _box_filter(x, n):
    import cv2
    return cv2.blur(x, (n, n), borderType=cv2.BORDER_REFLECT)


def look_at(path, f):
    """qa_edit.py look_at(), lines 136-164"""
    import cv2
    im = rgb(path) / 255.0
    y = im @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    d = {"crushed": float((y < 0.04).mean()), "face": f, "mean": float(y.mean())}
    if f:
        x0, y0 = int(f["x"] + f["w"] * 0.25), int(f["y"] + f["h"] * 0.30)
        box = im[y0:int(y0 + f["h"] * 0.45), x0:int(x0 + f["w"] * 0.5)]
        yb = y[y0:int(y0 + f["h"] * 0.45), x0:int(x0 + f["w"] * 0.5)]
        if box.size:
            d["skin"] = float(np.median(yb)); d["top"] = float(np.percentile(yb, 98))
            c = box.reshape(-1, 3).mean(axis=0); d["rb"] = float(c[0] / max(1e-3, c[2])); d["rg"] = float(c[0] / max(1e-3, c[1]))
            ey = np.ascontiguousarray(y[int(f["y"] + f["h"] * 0.28):int(f["y"] + f["h"] * 0.58), int(f["x"] + f["w"] * 0.15):int(f["x"] + f["w"] * 0.85)])
            if ey.size > 400:
                b3, b9 = _box_filter(ey, 3), _box_filter(ey, 9)
                d["sharp"] = float(np.abs(ey - b3).mean() / (np.abs(b3 - b9).mean() + 1e-4)) * 10
                eyn = cv2.resize((np.clip(ey, 0, 1) * 255).astype(np.uint8), (160, max(8, int(160 * ey.shape[0] / ey.shape[1]))), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
                n3, n9 = _box_filter(eyn, 3), _box_filter(eyn, 9)
                d["sharp_n"] = float(np.abs(eyn - n3).mean() / (np.abs(n3 - n9).mean() + 1e-4)) * 10
            else: d["sharp"] = 0.0
        d["headroom"] = f["y"] / im.shape[0]
        d["size"] = f["h"] / im.shape[0]
    return d


def pic_numbers(M):
    med = lambda key: (float(np.median([d[key] for d in M if d.get(key) is not None])) if any(d.get(key) is not None for d in M) else None)
    return {k: med(k) for k in ("skin", "rb", "rg", "sharp", "sharp_n", "size", "headroom", "crushed")}


def face_verdicts(M, mids, source_skin=None, vertical=False):
    """qa_edit.py lines 258-313: the lines of the check that read the face box"""
    out = {}
    missing = [i for i, d in enumerate(M) if not d["face"]]
    out["a face in every shot"] = ("FAIL" if len(missing) > max(1, len(M) // 10) else "WARN" if missing else "PASS", [mmss(mids[i]) for i in missing])
    seen = [(i, d) for i, d in enumerate(M) if d.get("skin") is not None]
    if seen:
        sk = np.array([d["skin"] for _, d in seen])
        dark = [i for i, d in seen if d["skin"] < 0.36]; hot = [i for i, d in seen if d["skin"] > 0.62 or d["top"] > 0.92]
        asis = source_skin is not None and abs(float(np.median(sk)) - source_skin) < 0.04
        out["no dark faces (under 0.36)"] = ("INFO" if (dark and asis) else "FAIL" if len(dark) > len(seen) // 10 else "WARN" if dark else "PASS", [mmss(mids[i]) for i in dark])
        out["no blown-out faces"] = ("INFO" if (hot and asis) else "FAIL" if len(hot) > len(seen) // 10 else "WARN" if hot else "PASS", [mmss(mids[i]) for i in hot])
        tight = [i for i, d in seen if d["headroom"] < 0.055]
        out["room above the head (headroom 0.055)"] = ("FAIL" if tight else "PASS", [mmss(mids[i]) for i in tight])
        big = [i for i, d in seen if d["size"] > (0.50 if vertical else 0.66)]
        out["the head fills most of the frame (over 0.66)"] = ("WARN" if big else "PASS", [mmss(mids[i]) for i in big])
    return out


# ---------------------------------------------------------------- 1. the check of the recording
def source_check(frames_dir, boxes, fps, n_frames):
    names = dict(tf.list_frames(frames_dir))
    times = [t for t in (5 + 10 * k for k in range(360)) if t < n_frames / fps - 1.0] or [n_frames / fps / 2]
    use = [(t, max(1, min(n_frames, int(round(t * fps)) + 1))) for t in times]
    use = [(t, f) for t, f in use if f in names]
    M = [look_at(names[f], boxes.get(f)) for _, f in use]
    mids = [t for t, _ in use]
    return {"frames": [f for _, f in use], "pic": pic_numbers(M), "verdicts": face_verdicts(M, mids), "sizes": [round(d.get("size", 0), 4) for d in M]}


# ---------------------------------------------------------------- 2. the plan
def hands_at_face(frames_dir, faces, fps):
    """plan_edit.py lines 174-190"""
    rows = []
    for f in faces:
        fp = os.path.join(frames_dir, "%04d.jpg" % f["f"])
        if not os.path.exists(fp): continue
        im = rgb(fp)
        x, y, w, h = [int(f[c]) for c in "xywh"]
        ck = im[y + int(.45 * h):y + int(.7 * h), x + int(.15 * w):x + int(.85 * w)].reshape(-1, 3)
        reg = im[y + int(.8 * h):y + int(1.5 * h), max(0, x - int(.15 * w)):x + int(1.15 * w)].reshape(-1, 3)
        if len(ck) < 20 or len(reg) < 50: continue
        m = np.median(ck, 0); sm_ = reg.sum(1) + 1
        d = np.abs(reg / sm_[:, None] - m / m.sum()).sum(1)
        rows.append(((f["f"] - 1) / fps, float(((d < 0.05) & (sm_ > 0.6 * m.sum()) & (sm_ < 1.5 * m.sum())).mean())))
    if len(rows) < 40: return [], 0.0
    t = np.array([r[0] for r in rows]); v = np.array([r[1] for r in rows])
    usual = np.array([np.median(v[(t > ti - 20) & (t < ti + 20)]) for ti in t])
    return [float(ti) for ti, vi, ui in zip(t, v, usual) if vi > ui + 0.10], float(np.max(v - usual))


def shot_faces(plan, faces, k):
    """plan_edit.py lines 713-718: the median box over each shot, in take pixels"""
    out = []
    for s in plan["shots"]:
        inside = [f for f in faces if s["t0"] <= (f["f"] - 1) / plan["fps"] <= s["t1"]] or \
                 sorted(faces, key=lambda f: abs((f["f"] - 1) / plan["fps"] - (s["t0"] + s["t1"]) / 2))[:5]
        cx = np.median([(f["x"] + f["w"] / 2) * k for f in inside]); cy = np.median([(f["y"] + f["h"] / 2) * k for f in inside])
        h = np.median([f["h"] * k for f in inside])
        out.append([round(float(cx)), round(float(cy)), round(float(h))])
    return out


def framing(face, size, shape, plan):
    """edit_take.py framing(), lines 399-416"""
    OW, OH = (1920, 1080) if shape == "16x9" else (1080, 1920)
    S = SIZES[shape]; px0, py0, px1, py1 = plan.get("picture", [0, 0] + plan["size"])
    fx, fy, fh = face
    s_min = max(OW / (px1 - px0), OH / (py1 - py0))
    top = max(S["max"], s_min)
    s_w = min(top, max(s_min * S["floor"], OH * S["wide"] / fh))
    s = min(top, s_w * {"wide": 1.0, "medium": S["medium"], "close": S["close"]}[size])
    s = min(s, max(s_min, OH * 0.62 / fh))
    cw, ch = OW / s, OH / s
    cx = min(max(fx, px0 + cw / 2), px1 - cw / 2)
    cy = fy - S["eye"] * ch + ch / 2
    cy = min(cy, fy - fh / 2 - S["head"] * ch + ch / 2)
    cy = min(max(cy, py0 + ch / 2), py1 - ch / 2)
    return s, cx, cy


# ---------------------------------------------------------------- 3. the check of the finished edit
def edit_times(plan):
    """qa_edit.py lines 71-72 and 117-119 (no pickups): the middle of every shot, and both sides of every cut"""
    cuts = plan.get("cuts", [])
    et = lambda t: t - plan["start"] - sum(min(c1, t) - c0 for c0, c1 in cuts if c0 < t)
    shots = [(et(s["t0"]), et(s["t1"]), s.get("cam", 1), s["size"]) for s in plan["shots"]]
    mids = [(t0 + t1) / 2 for t0, t1, _, _ in shots]
    pairs = [(shots[i][1] - 0.10, shots[i + 1][0] + 0.10) for i in range(len(shots) - 1)]
    return shots, mids, pairs


def grab(video, out, times, width=960):
    """the frames the check would grab, named 0001.jpg ... in the order of `times`"""
    import cv2
    os.makedirs(out, exist_ok=True)
    cap = cv2.VideoCapture(video); fps = cap.get(cv2.CAP_PROP_FPS); n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    want = {}
    for k, t in enumerate(times): want.setdefault(max(1, min(n, int(round(t * fps)) + 1)), []).append(k + 1)
    i = 0
    while want:
        ok, im = cap.read()
        if not ok: break
        i += 1
        if i in want:
            h, w = im.shape[:2]
            im = cv2.resize(im, (width, int(width * h / w) // 2 * 2), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 92])
            for k in want.pop(i): buf.tofile(os.path.join(out, "%04d.jpg" % k))
    cap.release()
    return fps


def edit_check(frames_dir, boxes, plan, source_pic):
    shots, mids, pairs = edit_times(plan)
    P_ = lambda k: os.path.join(frames_dir, "%04d.jpg" % k)
    M = [look_at(P_(k + 1), boxes.get(k + 1)) for k in range(len(mids))]
    v = face_verdicts(M, mids, (source_pic or {}).get("skin"))
    edge = []
    for i in range(len(pairs)):
        for off, side in ((1, "last frame before"), (2, "first frame after")):
            k = len(mids) + 2 * i + off; d = look_at(P_(k), boxes.get(k))
            if d.get("face") and (d.get("headroom", 1) < 0.055 or d.get("size", 0) > 0.66):
                edge.append("%s the cut at %s (size %.3f, headroom %.3f)" % (side, mmss(pairs[i][0] if off == 1 else pairs[i][1]), d.get("size", 0), d.get("headroom", 1)))
    v["the head at the cuts (same two limits)"] = ("WARN" if edge else "PASS", edge)
    turned = [mmss(pairs[i][1]) for i in range(len(pairs)) if not boxes.get(len(mids) + 2 * i + 1) or not boxes.get(len(mids) + 2 * i + 2)]
    v["every cut has a face on both sides"] = ("FAIL" if turned else "PASS", turned)
    pic = pic_numbers(M)
    p0, p1 = source_pic or {}, pic
    if p0.get("size") and p1.get("size"):
        grow = p1["size"] / p0["size"]
        v["against the source: face size (fail over 0.72 and 1.5 times)"] = ("FAIL" if p1["size"] > 0.72 and grow > 1.5 else "WARN" if grow > 2.2 else "PASS",
                                                                              ["%.2f times as large; fills %.1f%% of the height, source %.1f%%" % (grow, 100 * p1["size"], 100 * p0["size"])])
    if p0.get("rb") and p1.get("rb"):
        drb, drg, dbr = p1["rb"] / p0["rb"] - 1, p1["rg"] / p0["rg"] - 1, p1["skin"] - p0["skin"]
        v["against the source: face colour and brightness"] = ("FAIL or INFO" if abs(drb) > 0.08 or abs(drg) > 0.06 or abs(dbr) > 0.07 else "PASS",
                                                                ["red to blue %+.3f, red to green %+.3f, brightness %+.3f" % (drb, drg, dbr)])
    if p0.get("sharp_n") and p1.get("sharp_n"):
        v["against the source: sharpness at the eyes (warn under 0.75)"] = ("WARN" if p1["sharp_n"] < 0.75 * p0["sharp_n"] else "PASS", ["%.2f of the source's" % (p1["sharp_n"] / p0["sharp_n"])])
    return {"pic": pic, "verdicts": v, "sizes": [round(d.get("size", 0), 4) for d in M], "headroom": [round(d.get("headroom", 0), 4) for d in M]}


# ---------------------------------------------------------------- 4. b-roll: "the same shot?"
def same(a, b, W, H):
    """broll_blender.py line 41-43"""
    if not a or not b: return True
    return 0.88 < a["h"] / b["h"] < 1.14 and abs((a["x"] + a["w"] / 2) - (b["x"] + b["w"] / 2)) < 0.06 * W and abs(a["y"] - b["y"]) < 0.08 * H


def broll_same(boxes, plan, fps=30.0, W=960, H=540):
    shots, _, _ = edit_times(plan)
    bounds = [s[0] for s in shots[1:]]
    fs = sorted(boxes); real_found = real = false_cut = inside = 0; false_at = []
    for a, b in zip(fs, fs[1:]):
        ta, tb = (a - 1) / fps, (b - 1) / fps
        is_cut = any(ta < c <= tb for c in bounds)
        differs = not same(boxes[a], boxes[b], W, H)
        if is_cut: real += 1; real_found += differs
        else:
            inside += 1; false_cut += differs
            if differs: false_at.append(mmss(tb))
    return {"real_cuts": real, "real_cuts_seen": int(real_found), "pairs_inside_a_shot": inside, "called_a_cut_by_mistake": int(false_cut), "at": false_at}


# ---------------------------------------------------------------- the report
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True); ap.add_argument("--take-frames", required=True)
    ap.add_argument("--plan", required=True); ap.add_argument("--edit-video", required=True)
    ap.add_argument("--source-qa"); ap.add_argument("--edit-qa"); ap.add_argument("--take-frame-count", type=int, default=0)
    a = ap.parse_args(argv)
    R = a.results
    plan = json.load(open(a.plan, encoding="utf-8")); fps = plan["fps"]; k_small = plan["size"][0] / 960.0
    old = cal.load_boxes(os.path.join(R, "take_windows.json")); new = cal.load_boxes(os.path.join(R, "take_yunet_corrected.json"))
    stored_src = json.load(open(a.source_qa, encoding="utf-8")) if a.source_qa else {}
    stored_edit = json.load(open(a.edit_qa, encoding="utf-8")) if a.edit_qa else {}
    n_take = a.take_frame_count or int(round(stored_src.get("length", 0) * fps)) or max(old) + 14
    out = {"detectors": {"old": "Windows (track_face.ps1)", "new": "YuNet, corrected %s" % json.dumps(tf.YUNET_TO_WINDOWS_BOX)}}

    # 1
    s_old, s_new = source_check(a.take_frames, old, fps, n_take), source_check(a.take_frames, new, fps, n_take)
    out["source_check"] = {"old": s_old, "new": s_new, "stored_by_the_real_check": stored_src.get("pic"),
                           "rule_042": {"old": s_old["pic"]["size"], "new": s_new["pic"]["size"], "limit": 0.42,
                                        "old_says_no_closer_shots": s_old["pic"]["size"] > 0.42, "new_says_no_closer_shots": s_new["pic"]["size"] > 0.42}}
    # 2
    h_old, peak_old = hands_at_face(a.take_frames, [old[f] for f in sorted(old)], fps)
    h_new, peak_new = hands_at_face(a.take_frames, [new[f] for f in sorted(new)], fps)
    f_old, f_new = shot_faces(plan, [old[f] for f in sorted(old)], k_small), shot_faces(plan, [new[f] for f in sorted(new)], k_small)
    shots = []
    for s, fo, fn in zip(plan["shots"], f_old, f_new):
        row = {"t0": s["t0"], "size": s["size"], "face_in_the_plan": s.get("face"), "face_old": fo, "face_new": fn}
        for shape in ("16x9", "9x16"):
            so, sn = framing(fo, s["size"], shape, plan), framing(fn, s["size"], shape, plan)
            OH = 1080 if shape == "16x9" else 1920
            row[shape] = {"scale_old": round(so[0], 4), "scale_new": round(sn[0], 4), "scale_change_percent": round(100 * (sn[0] / so[0] - 1), 2),
                          "window_moves_px_of_the_output": [round((sn[1] - so[1]) * sn[0], 1), round((sn[2] - so[2]) * sn[0], 1)],
                          "old_head_cap_062_active": bool(so[0] >= OH * 0.62 / fo[2] - 1e-9), "new_head_cap_062_active": bool(sn[0] >= OH * 0.62 / fn[2] - 1e-9)}
        shots.append(row)
    out["plan"] = {"hands": {"old": h_old, "new": h_new, "limit_over_the_usual": 0.10, "highest_over_the_usual_old": round(peak_old, 3), "highest_over_the_usual_new": round(peak_new, 3)},
                   "shots": shots}
    # 3
    _, mids, pairs = edit_times(plan)
    qdir = os.path.join(R, "frames_qa_edit")
    if not os.path.isdir(qdir) or len(os.listdir(qdir)) < len(mids) + 2 * len(pairs):
        grab(a.edit_video, qdir, mids + [t for p in pairs for t in p])
    qo_json, qn_json = os.path.join(R, "qa_edit_windows.json"), os.path.join(R, "qa_edit_yunet_corrected.json")
    qo = cal.load_boxes(qo_json) if os.path.exists(qo_json) else cal.run_old(qdir, qo_json)
    tf.track(qdir, qn_json, say=lambda line: None); qn = cal.load_boxes(qn_json)
    e_old, e_new = edit_check(qdir, qo, plan, s_old["pic"]), edit_check(qdir, qn, plan, s_new["pic"])
    out["edit_check"] = {"old": e_old, "new": e_new, "stored_by_the_real_check": stored_edit.get("pic"), "frames": len(mids) + 2 * len(pairs)}
    # 4
    eo, en = os.path.join(R, "edit_windows.json"), os.path.join(R, "edit_yunet_corrected.json")
    if os.path.exists(eo) and os.path.exists(en):
        out["broll_same_shot"] = {"old": broll_same(cal.load_boxes(eo), plan), "new": broll_same(cal.load_boxes(en), plan)}
    # skin patch (plan_edit.py 268-269, qa_edit.py 143-145, fit_look.py 104-105): brightness read through each box
    sk = [(look_at(p, old.get(f)).get("skin"), look_at(p, new.get(f)).get("skin")) for f, p in tf.list_frames(a.take_frames)[::4] if f in old and f in new]
    dsk = np.array([b - a_ for a_, b in sk if a_ is not None and b is not None])
    out["skin_patch"] = {"frames": len(dsk), "new_minus_old_mean": round(float(dsk.mean()), 4), "sd": round(float(dsk.std()), 4), "worst": round(float(dsk[np.argmax(np.abs(dsk))]), 4)}

    json.dump(out, open(os.path.join(R, "thresholds.json"), "w", encoding="utf-8"), indent=1)
    L = ["# What the new face boxes do to the engines' thresholds, on the reference take", "",
         "Made by `studio/faces/threshold_impact.py`. Old = Windows' detector. New = YuNet with the correction. Same frames for both.", "",
         "## 1. The check of the recording, and the 42% rule (make_edit.py line 229)", "",
         "| | Old | New | Stored by the real check |", "|---|---|---|---|"]
    st = stored_src.get("pic") or {}
    for key in ("size", "headroom", "skin", "rb", "sharp", "sharp_n"):
        L.append("| %s | %.4f | %.4f | %s |" % (key, s_old["pic"][key], s_new["pic"][key], "%.4f" % st[key] if st.get(key) is not None else ""))
    r = out["source_check"]["rule_042"]
    L += ["", "Face share of the height against the limit 0.42: old %.4f (%s), new %.4f (%s)." % (
        r["old"], "no closer shots" if r["old_says_no_closer_shots"] else "closer shots allowed", r["new"], "no closer shots" if r["new_says_no_closer_shots"] else "closer shots allowed"),
        "Per frame looked at (%d frames), old: %s" % (len(s_old["sizes"]), s_old["sizes"]), "new: %s" % s_new["sizes"], "",
        "| Line of the check | Old | New |", "|---|---|---|"]
    for key in s_old["verdicts"]:
        o, n = s_old["verdicts"][key], s_new["verdicts"].get(key, ("", []))
        L.append("| %s | %s %s | %s %s |" % (key, o[0], ", ".join(o[1]), n[0], ", ".join(n[1])))
    L += ["", "## 2. The plan (plan_edit.py) and the framing (edit_take.py)", "",
          "A hand at the face (limit: 0.10 over the usual): old %d moments (highest %.3f over the usual), new %d moments (highest %.3f)." % (len(h_old), peak_old, len(h_new), peak_new), "",
          "| Shot from | Size | Face in the stored plan | Face, old boxes | Face, new boxes | Wide 16:9 enlargement old / new | change | Upright 9:16 old / new | change |", "|---|---|---|---|---|---|---|---|---|"]
    for row in shots:
        L.append("| %s | %s | %s | %s | %s | %.3f / %.3f | %+.2f%% | %.3f / %.3f | %+.2f%% |" % (
            mmss(row["t0"]), row["size"], row["face_in_the_plan"], row["face_old"], row["face_new"], row["16x9"]["scale_old"], row["16x9"]["scale_new"], row["16x9"]["scale_change_percent"],
            row["9x16"]["scale_old"], row["9x16"]["scale_new"], row["9x16"]["scale_change_percent"]))
    L += ["", "Window moves (pixels of the finished frame, x and y), wide: %s; upright: %s" % ([r_["16x9"]["window_moves_px_of_the_output"] for r_ in shots], [r_["9x16"]["window_moves_px_of_the_output"] for r_ in shots]),
          "", "## 3. The check of the finished edit (%d frames: the middle of each shot, both sides of each cut)" % out["edit_check"]["frames"], "",
          "| | Old | New | Stored by the real check |", "|---|---|---|---|"]
    st = stored_edit.get("pic") or {}
    for key in ("size", "headroom", "skin", "rb", "sharp", "sharp_n"):
        L.append("| %s | %.4f | %.4f | %s |" % (key, e_old["pic"][key], e_new["pic"][key], "%.4f" % st[key] if st.get(key) is not None else ""))
    L += ["", "Face share of the height at the middle of each shot, old: %s" % e_old["sizes"], "new: %s" % e_new["sizes"],
          "Headroom, old: %s" % e_old["headroom"], "new: %s" % e_new["headroom"], "", "| Line of the check | Old | New | Same verdict |", "|---|---|---|---|"]
    for key in e_old["verdicts"]:
        o, n = e_old["verdicts"][key], e_new["verdicts"].get(key, ("", []))
        L.append("| %s | %s %s | %s %s | %s |" % (key, o[0], "; ".join(o[1]), n[0], "; ".join(n[1]), "yes" if o[0] == n[0] and len(o[1]) == len(n[1]) else "NO"))
    if "broll_same_shot" in out:
        bo, bn = out["broll_same_shot"]["old"], out["broll_same_shot"]["new"]
        L += ["", "## 4. B-roll: two looks half a second apart, the same shot or another? (broll_blender.py line 43)", "",
              "| | Old | New |", "|---|---|---|",
              "| real cuts between two looks | %d | %d |" % (bo["real_cuts"], bn["real_cuts"]),
              "| of those, seen as a change of shot | %d | %d |" % (bo["real_cuts_seen"], bn["real_cuts_seen"]),
              "| pairs inside one shot | %d | %d |" % (bo["pairs_inside_a_shot"], bn["pairs_inside_a_shot"]),
              "| of those, called a change of shot by mistake | %d | %d |" % (bo["called_a_cut_by_mistake"], bn["called_a_cut_by_mistake"]),
              "", "By mistake, old at: %s" % ", ".join(bo["at"]), "By mistake, new at: %s" % ", ".join(bn["at"])]
    s_ = out["skin_patch"]
    L += ["", "## The skin patch (plan_edit.py 268, qa_edit.py 143, fit_look.py 104)", "",
          "Face brightness read through the new box minus through the old box, %d frames of the recording: mean %+.4f, spread %.4f, worst %+.4f (the check's limits are 0.36 and 0.62; its steps of concern are 0.04 and 0.07)." % (
              s_["frames"], s_["new_minus_old_mean"], s_["sd"], s_["worst"])]
    open(os.path.join(R, "thresholds.md"), "w", encoding="utf-8", newline="\n").write("\n".join(L) + "\n")
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
