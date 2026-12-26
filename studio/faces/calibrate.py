"""Old face detector against new, on the same frames. SPDX-License-Identifier: GPL-3.0-or-later

Run on Windows (the old detector is Windows' own). Two steps:

    python calibrate.py extract <video> <frames folder> [--step 15] [--width 960]
        frames of a video as the engines' prep step names them (0001.jpg, 0016.jpg, ...), read with OpenCV

    python calibrate.py run --results <folder> --fit take=<frames folder> [--check edit=<frames folder> ...]
        for every set: track_face.ps1 (old) and YuNet (new, uncorrected) on each frame;
        fits ONE correction on the --fit sets (medians), and writes into <folder>:
            <set>_windows.json            the old detector's output, as it wrote it
            <set>_yunet_raw.json          YuNet's own boxes (not rounded) and scores
            <set>_yunet_corrected.json    what track_face.py writes with the fitted correction
            calibration.json, calibration.md      the table: found by each, overlap, differences, residuals
            side_by_side.jpg              about 12 frames, old box green, new corrected box orange
        and prints the constant to paste into track_face.py (YUNET_TO_WINDOWS_BOX).

Differences are given as a percentage of the frame (centre x and width of its width, centre y and height of its
height). Overlap is intersection over union of the two boxes, 0 to 1.
Needs numpy and OpenCV only.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)
import track_face as tf                                   # noqa: E402  (this folder's own, also when run as a script)

OLD_COLOUR, NEW_COLOUR = (90, 255, 120), (40, 150, 255)   # blue, green, red: green and orange


# ---------------------------------------------------------------- frames out of a video
def extract(video, out, step=15, width=960, quality=90):
    """every `step`-th frame, scaled to `width`, named by its 1-based frame number. Returns (frames written, fps)."""
    import cv2
    os.makedirs(out, exist_ok=True)
    cap = cv2.VideoCapture(video)
    if not cap.isOpened(): raise ValueError("OpenCV cannot open %s" % video)
    fps = cap.get(cv2.CAP_PROP_FPS); n = written = 0
    while True:
        ok, im = cap.read()
        if not ok: break
        n += 1
        if (n - 1) % step: continue
        h, w = im.shape[:2]
        if w != width: im = cv2.resize(im, (width, int(width * h / w) // 2 * 2), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, quality])
        buf.tofile(os.path.join(out, "%04d.jpg" % n)); written += 1
    cap.release()
    return written, fps


# ---------------------------------------------------------------- the two detectors
def run_old(frames, out_json):
    """track_face.ps1, called as the engines call it"""
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.abspath(tf.OLD_SCRIPT), frames, out_json],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(out_json):
        raise RuntimeError("the old detector did not run: %s" % (r.stderr or r.stdout)[-600:])
    return load_boxes(out_json)


def load_boxes(path):
    return {int(e["f"]): e for e in json.load(open(path, encoding="utf-8-sig"))}


def run_new_raw(frames):
    """{frame: {"x","y","w","h","score"}} YuNet's own boxes; and {frame: (width, height)} of every picture"""
    det = tf.make_detector(); raw, sizes = {}, {}
    for number, path in tf.list_frames(frames):
        im = tf.read_picture(path); sizes[number] = (im.shape[1], im.shape[0])
        b = tf.detect_raw(det, im)
        if b: raw[number] = {"f": number, "x": b[0], "y": b[1], "w": b[2], "h": b[3], "score": b[4]}
    return raw, sizes


def corrected(raw, sizes, correction):
    out = {}
    for f, b in raw.items():
        box = tf.correct_box(b["x"], b["y"], b["w"], b["h"], sizes[f][0], sizes[f][1], correction)
        if box: out[f] = {"f": f, "x": box[0], "y": box[1], "w": box[2], "h": box[3]}
    return out


# ---------------------------------------------------------------- the numbers
def iou(a, b):
    x0, y0 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x1, y1 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    return inter / (a["w"] * a["h"] + b["w"] * b["h"] - inter)


def fit(pairs):
    """pairs: [(old box, YuNet raw box)]. The one correction: medians of the four ratios."""
    import numpy as np
    return {"scale_w": round(float(np.median([o["w"] / n["w"] for o, n in pairs])), 4),
            "scale_h": round(float(np.median([o["h"] / n["h"] for o, n in pairs])), 4),
            "shift_x": round(float(np.median([((o["x"] + o["w"] / 2.0) - (n["x"] + n["w"] / 2.0)) / n["w"] for o, n in pairs])), 4),
            "shift_y": round(float(np.median([((o["y"] + o["h"] / 2.0) - (n["y"] + n["h"] / 2.0)) / n["h"] for o, n in pairs])), 4)}


def _spread(values):
    import numpy as np
    v = np.array(values, dtype=float)
    if not len(v): return None
    return {"mean": round(float(v.mean()), 3), "sd": round(float(v.std()), 3), "worst": round(float(v[np.argmax(np.abs(v))]), 3)}


def compare(old, new, sizes):
    """new against old over the frames both found. Differences are new minus old, in percent of the frame."""
    import numpy as np
    both = sorted(set(old) & set(new))
    d = {"cx": [], "cy": [], "w": [], "h": [], "h_rel": []}; ious = []
    for f in both:
        o, n = old[f], new[f]; W, H = sizes[f]
        d["cx"].append(100.0 * ((n["x"] + n["w"] / 2.0) - (o["x"] + o["w"] / 2.0)) / W)
        d["cy"].append(100.0 * ((n["y"] + n["h"] / 2.0) - (o["y"] + o["h"] / 2.0)) / H)
        d["w"].append(100.0 * (n["w"] - o["w"]) / W)
        d["h"].append(100.0 * (n["h"] - o["h"]) / H)
        d["h_rel"].append(100.0 * (n["h"] / float(o["h"]) - 1))
        ious.append(iou(o, n))
    r = {"frames": len(sizes), "old_found": len(old), "new_found": len(new), "both": len(both),
         "only_old": sorted(set(old) - set(new)), "only_new": sorted(set(new) - set(old)),
         "diff": {k: _spread(v) for k, v in d.items()}}
    if ious:
        r["iou"] = {"mean": round(float(np.mean(ious)), 3), "median": round(float(np.median(ious)), 3), "worst": round(float(np.min(ious)), 3),
                    "worst_frame": both[int(np.argmin(ious))]}
        r["iou_by_frame"] = {f: round(v, 3) for f, v in zip(both, ious)}
    return r


def size_drift(old, new):
    """does the leftover height difference grow with the size of the face? (slope in percent per doubling of the height)"""
    import numpy as np
    both = sorted(set(old) & set(new))
    if len(both) < 10: return None
    x = np.log2(np.array([old[f]["h"] for f in both], float)); y = np.array([100.0 * (new[f]["h"] / float(old[f]["h"]) - 1) for f in both])
    if x.std() < 1e-6: return None
    return {"percent_per_doubling": round(float(np.polyfit(x, y, 1)[0]), 2), "correlation": round(float(np.corrcoef(x, y)[0, 1]), 2),
            "old_height_from": int(min(old[f]["h"] for f in both)), "old_height_to": int(max(old[f]["h"] for f in both))}


# ---------------------------------------------------------------- the table, in words
def _row(label, s):
    return "| %s | %+.2f | %.2f | %+.2f |" % (label, s["mean"], s["sd"], s["worst"]) if s else "| %s | | | |" % label


def markdown(result):
    c = result["correction"]; L = []
    L += ["# Face detector calibration: Windows' detector (old) against YuNet (new)", "",
          "Made by `studio/faces/calibrate.py`. OpenCV %s, model `%s`." % (result["opencv"], os.path.basename(tf.MODEL)),
          "YuNet looks at each picture with its longer side at %d pixels, score threshold %.2f." % (tf.DETECT_LONG_SIDE, tf.SCORE_THRESHOLD), "",
          "## The correction (fitted on: %s)" % ", ".join(result["fit_sets"]), "",
          "    YUNET_TO_WINDOWS_BOX = %s" % json.dumps(c), "",
          "The new box is made %.1f%% wider and %.1f%% taller, and its centre moves %+.1f%% of its width sideways and %+.1f%% of its height down (minus = up)." % (
              100 * (c["scale_w"] - 1), 100 * (c["scale_h"] - 1), 100 * c["shift_x"], 100 * c["shift_y"]), ""]
    L += ["## Frames where each found a face", "", "| Set | Role | Frames | Old found | New found | Both | Only old | Only new |", "|---|---|---|---|---|---|---|---|"]
    for name, s in result["sets"].items():
        a = s["after"]
        L.append("| %s | %s | %d | %d | %d | %d | %d | %d |" % (name, s["role"], a["frames"], a["old_found"], a["new_found"], a["both"], len(a["only_old"]), len(a["only_new"])))
    L += ["", "## Overlap of the boxes (intersection over union; 1.00 = the same box)", "",
          "| Set | Before: mean | median | worst | After: mean | median | worst | Worst frame after |", "|---|---|---|---|---|---|---|---|"]
    for name, s in result["sets"].items():
        b, a = s["before"].get("iou"), s["after"].get("iou")
        if not a: L.append("| %s | no frame found by both | | | | | | |" % name); continue
        L.append("| %s | %.3f | %.3f | %.3f | %.3f | %.3f | %.3f | %s |" % (name, b["mean"], b["median"], b["worst"], a["mean"], a["median"], a["worst"], a["worst_frame"]))
    for name, s in result["sets"].items():
        if not s["after"].get("iou"): continue
        L += ["", "## %s: new box minus old box, percent of the frame" % name, "",
              "| | Before: mean | spread (sd) | worst | After: mean | spread (sd) | worst |", "|---|---|---|---|---|---|---|"]
        for key, label in (("cx", "centre x"), ("cy", "centre y"), ("w", "width"), ("h", "height"), ("h_rel", "height, percent of the old height")):
            b, a = s["before"]["diff"][key], s["after"]["diff"][key]
            L.append("| %s | %+.2f | %.2f | %+.2f | %+.2f | %.2f | %+.2f |" % (label, b["mean"], b["sd"], b["worst"], a["mean"], a["sd"], a["worst"]))
        dr = s.get("size_drift")
        if dr: L += ["", "Leftover height difference against face size (old height %d to %d px): %+.2f%% per doubling of the height, correlation %+.2f." % (
            dr["old_height_from"], dr["old_height_to"], dr["percent_per_doubling"], dr["correlation"])]
        if s["after"]["only_old"]: L += ["", "Found only by the old detector, frames: %s" % ", ".join(str(f) for f in s["after"]["only_old"][:40])]
        if s["after"]["only_new"]: L += ["", "Found only by the new detector, frames: %s" % ", ".join(str(f) for f in s["after"]["only_new"][:40])]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- the picture for the owner
def mmss(t): return "%d:%04.1f" % (t // 60, t % 60)


def _text(im, s, x, y, scale=0.5, colour=(255, 255, 255), thick=1):
    import cv2
    cv2.putText(im, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 2, cv2.LINE_AA)
    cv2.putText(im, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, thick, cv2.LINE_AA)


def side_by_side(tiles, out, cols=4, tile_w=640):
    """tiles: [(picture path, old box or None, new box or None, label)]"""
    import cv2
    import numpy as np
    made = []
    for path, o, n, label in tiles:
        im = tf.read_picture(path); k = tile_w / float(im.shape[1])
        im = cv2.resize(im, (tile_w, int(round(im.shape[0] * k))), interpolation=cv2.INTER_AREA)
        for b, colour in ((o, OLD_COLOUR), (n, NEW_COLOUR)):
            if b: cv2.rectangle(im, (int(round(b["x"] * k)), int(round(b["y"] * k))), (int(round((b["x"] + b["w"]) * k)), int(round((b["y"] + b["h"]) * k))), colour, 2, cv2.LINE_AA)
        cv2.rectangle(im, (0, 0), (tile_w, 24), (0, 0, 0), -1)
        _text(im, label, 6, 17, 0.5, (80, 230, 255))
        if not o: _text(im, "old: no face found", 6, im.shape[0] - 28, 0.5, OLD_COLOUR)
        if not n: _text(im, "new: no face found", 6, im.shape[0] - 10, 0.5, NEW_COLOUR)
        made.append(im)
    th = max(t.shape[0] for t in made); rows = (len(made) + cols - 1) // cols; head = 44
    sheet = np.full((head + rows * th, cols * tile_w, 3), 24, np.uint8)
    _text(sheet, "GREEN box = old detector (Windows)", 12, 29, 0.8, OLD_COLOUR, 2)
    _text(sheet, "ORANGE box = new detector (YuNet), after the correction", 560, 29, 0.8, NEW_COLOUR, 2)
    _text(sheet, "overlap 100% = the same box", cols * tile_w - 470, 29, 0.7, (220, 220, 220), 1)
    for i, t in enumerate(made):
        y, x = head + (i // cols) * th, (i % cols) * tile_w
        sheet[y:y + t.shape[0], x:x + tile_w] = t
    ok, buf = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 88]); buf.tofile(out)
    return out


def pick_tiles(sets, want=12):
    """the hardest frames first (lowest overlap, found by one only, biggest face), then a spread"""
    chosen, seen = [], set()

    def add(name, f, why):
        if (name, f) in seen or len(chosen) >= want or f is None: return
        seen.add((name, f)); s = sets[name]
        o, n = s["old"].get(f), s["new"].get(f)
        ov = "overlap %d%%" % round(100 * iou(o, n)) if o and n else "found by one only"
        chosen.append((os.path.join(s["frames"], s["names"][f]), o, n, "%s %s   %s   (%s)" % (s["label"], mmss((f - 1) / s["fps"]), ov, why)))

    for name, s in sets.items():                        # 1. found by one detector only
        for f in (s["after"]["only_old"] + s["after"]["only_new"])[:2]: add(name, f, "one detector only")
    for name, s in sets.items():                        # 2. the lowest overlap of each set
        by = s["after"].get("iou_by_frame") or {}
        for f in sorted(by, key=by.get)[:2]: add(name, f, "lowest overlap")
    for name, s in sets.items():                        # 3. the biggest face of each set (leaning in), then moments asked for
        both = set(s["old"]) & set(s["new"])
        if both: add(name, max(both, key=lambda f: s["old"][f]["h"]), "biggest face")
        for t in s.get("moments", []):
            near = min(s["names"], key=lambda f: abs((f - 1) / s["fps"] - t))
            add(name, near, "asked for")
    for name, s in sets.items():                        # 4. a spread over the set
        fs = sorted(s["names"])
        for i in range(1, 6): add(name, fs[min(len(fs) - 1, i * len(fs) // 6)], "ordinary")
    return chosen


# ---------------------------------------------------------------- run
def run(a):
    import cv2
    os.makedirs(a.results, exist_ok=True)
    sets = {}
    for role, items in (("fit", a.fit), ("check", a.check or [])):
        for item in items:
            name, _, folder = item.partition("=")
            names = {n: os.path.basename(p) for n, p in tf.list_frames(folder)}
            old_json = os.path.join(a.results, name + "_windows.json")
            print("CAL %s: %d frames; old detector..." % (name, len(names)), flush=True)
            old = load_boxes(old_json) if (os.path.exists(old_json) and not a.redo) else run_old(folder, old_json)
            print("CAL %s: new detector..." % name, flush=True)
            raw, sizes = run_new_raw(folder)
            json.dump([raw[f] for f in sorted(raw)], open(os.path.join(a.results, name + "_yunet_raw.json"), "w", encoding="utf-8"), indent=0)
            sets[name] = {"role": role, "frames": folder, "names": names, "old": old, "raw": raw, "sizes": sizes,
                          "fps": float(dict(x.split("=") for x in (a.fps or [])).get(name, 30.0)),
                          "label": dict(x.split("=", 1) for x in (a.label or [])).get(name, name),
                          "moments": [float(v) for v in dict(x.split("=") for x in (a.moments or [])).get(name, "").split(",") if v]}
    pairs = [(s["old"][f], s["raw"][f]) for s in sets.values() if s["role"] == "fit" for f in sorted(set(s["old"]) & set(s["raw"]))]
    correction = fit(pairs)
    result = {"opencv": cv2.__version__, "model_sha256": tf.MODEL_SHA256, "detect_long_side": tf.DETECT_LONG_SIDE, "score_threshold": tf.SCORE_THRESHOLD,
              "correction": correction, "fit_sets": [n for n, s in sets.items() if s["role"] == "fit"], "fit_frames": len(pairs), "sets": {}}
    for name, s in sets.items():
        s["new"] = corrected(s["raw"], s["sizes"], correction)
        tf.write_rows(os.path.join(a.results, name + "_yunet_corrected.json"), [s["new"][f] for f in sorted(s["new"])])
        plain = corrected(s["raw"], s["sizes"], tf.NO_CORRECTION)
        s["before"], s["after"] = compare(s["old"], plain, s["sizes"]), compare(s["old"], s["new"], s["sizes"])
        result["sets"][name] = {"role": s["role"], "frames_folder": s["frames"], "before": s["before"], "after": s["after"], "size_drift": size_drift(s["old"], s["new"]),
                                "lowest_score": round(min([b["score"] for b in s["raw"].values()] or [0]), 3)}
    json.dump(result, open(os.path.join(a.results, "calibration.json"), "w", encoding="utf-8"), indent=1)
    md = markdown(result)
    open(os.path.join(a.results, "calibration.md"), "w", encoding="utf-8", newline="\n").write(md)
    side_by_side(pick_tiles(sets, a.tiles), os.path.join(a.results, "side_by_side.jpg"))
    print(md)
    print("CAL paste into track_face.py:  YUNET_TO_WINDOWS_BOX = %s" % json.dumps(correction))
    print("CAL track_face.py has:         YUNET_TO_WINDOWS_BOX = %s%s" % (json.dumps(tf.YUNET_TO_WINDOWS_BOX), "  (the same)" if tf.YUNET_TO_WINDOWS_BOX == correction else "  (DIFFERENT)"))
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="what", required=True)
    e = sub.add_parser("extract"); e.add_argument("video"); e.add_argument("out"); e.add_argument("--step", type=int, default=15); e.add_argument("--width", type=int, default=960)
    r = sub.add_parser("run"); r.add_argument("--results", required=True)
    r.add_argument("--fit", action="append", required=True, help="name=frames folder; the correction is fitted on these")
    r.add_argument("--check", action="append", help="name=frames folder; measured with the correction, not used to fit it")
    r.add_argument("--fps", action="append", help="name=frames a second, for the times on the picture (default 30)")
    r.add_argument("--label", action="append", help="name=plain words for the picture")
    r.add_argument("--moments", action="append", help="name=seconds,seconds: frames to put on the picture")
    r.add_argument("--tiles", type=int, default=12); r.add_argument("--redo", action="store_true", help="run the old detector again")
    a = ap.parse_args(argv)
    if a.what == "extract":
        n, fps = extract(a.video, a.out, a.step, a.width); print("CAL %d frames -> %s (the file says %.3f frames a second)" % (n, a.out, fps))
    else: run(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
