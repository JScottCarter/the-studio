"""Face track for a folder of frames, on Windows and Mac. SPDX-License-Identifier: GPL-3.0-or-later

    python track_face.py <frames folder> <out.json>

A drop-in for engines/takeeditor/track_face.ps1 (which uses Windows' own face detector and so runs on Windows
only). Same arguments, same output file, same lines printed:

  - every *.jpg in the folder, in name order; the file name without ".jpg" is the frame number
  - out.json: one entry per frame with a face, the largest face, in frame pixels, whole numbers:
        [
         {"f": 31, "x": 424, "y": 203, "w": 145, "h": 206},
         ...
        ]
    frames with no face are left out; UTF-8, no byte order mark, "\\n" line ends
  - prints "FACE n of m" after every 40th frame and "FACE found in a of b frames -> <out.json>" at the end
  - a file name that is not a number, or a picture that cannot be read, stops the run with exit code 1 and no
    out.json, as the old script did

The detector is YuNet (face_detection_yunet_2023mar.onnx, MIT licence, from OpenCV's model zoo) run through
OpenCV's FaceDetectorYN. YuNet draws its box a little differently from Windows' detector, and the engines'
thresholds were tuned to Windows' boxes, so every box is moved onto Windows' convention by one fixed correction,
YUNET_TO_WINDOWS_BOX below. calibrate.py measured it; reference_media/faces/calibration.md holds the evidence.

The old detector can still be chosen, on Windows, for the old-against-new comparison:
    STUDIO_FACE_DETECTOR=windows     this script then runs engines/takeeditor/track_face.ps1 itself
Anything else (or nothing) means YuNet.

Needs only Python, numpy and OpenCV (cv2). No Windows-only call is made unless the variable above asks for it.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "model", "face_detection_yunet_2023mar.onnx")
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
OLD_SCRIPT = os.path.join(HERE, "..", "..", "engines", "takeeditor", "track_face.ps1")

DETECTOR_VARIABLE = "STUDIO_FACE_DETECTOR"        # "windows" = the old detector; anything else = YuNet

# The picture is brought to this size (its longer side) before YuNet looks at it, and the box is scaled back.
# YuNet's box changes a little with the size of the picture it is given (calibrate.py shows this), so every caller
# gets the same size: the 960-wide frames of the plan, the check's frames and the b-roll's full-size frames alike.
# A smaller picture is looked at as it is.
DETECT_LONG_SIDE = 640
SCORE_THRESHOLD = 0.9                              # OpenCV's own default for YuNet
NMS_THRESHOLD = 0.3
TOP_K = 5000

# THE CORRECTION. YuNet's box -> the box Windows' detector would have drawn. One fixed scale and offset:
#     new centre x = centre x + shift_x * width          new width  = width  * scale_w
#     new centre y = centre y + shift_y * height         new height = height * scale_h
# Fitted by calibrate.py on the reference take (medians over every frame both detectors found).
# Do not change a number here by hand: run calibrate.py, look at the residuals, and paste what it prints.
YUNET_TO_WINDOWS_BOX = {"scale_w": 1.0535, "scale_h": 1.0522, "shift_x": -0.0042, "shift_y": -0.0356}
NO_CORRECTION = {"scale_w": 1.0, "scale_h": 1.0, "shift_x": 0.0, "shift_y": 0.0}


def list_frames(folder):
    """[(frame number, path)] for every .jpg in the folder, in name order. A name that is not a number is an error."""
    names = sorted((n for n in os.listdir(folder) if n.lower().endswith(".jpg") and os.path.isfile(os.path.join(folder, n))),
                   key=lambda n: (n.lower(), n))
    out = []
    for n in names:
        stem = os.path.splitext(n)[0]
        try: number = int(stem.strip())
        except ValueError: raise ValueError('"%s" is not a frame: a frame\'s file name is its number, like 0031.jpg' % n)
        out.append((number, os.path.join(folder, n)))
    return out


def read_picture(path):
    """the picture as OpenCV wants it (blue, green, red). Read through numpy so any folder name works on Windows."""
    import cv2
    import numpy as np
    picture = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if picture is None: raise ValueError("%s is not a picture I can read" % path)
    return picture


def make_detector():
    """YuNet, loaded once for a run"""
    import cv2
    import numpy as np
    try: cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)      # OpenCV 5 warns about targets on every load
    except AttributeError: pass
    if not os.path.isfile(MODEL): raise FileNotFoundError("the face model is missing: %s" % MODEL)
    # as bytes: on Windows OpenCV cannot open a file in a folder with an accent in its name
    return cv2.FaceDetectorYN.create("onnx", np.fromfile(MODEL, np.uint8), np.empty(0, np.uint8), (DETECT_LONG_SIDE, DETECT_LONG_SIDE), SCORE_THRESHOLD, NMS_THRESHOLD, TOP_K)


def detect_raw(detector, picture):
    """YuNet's own box for the largest face: (x, y, w, h, score) in the picture's pixels, not corrected; None = no face"""
    import cv2
    h, w = picture.shape[:2]
    k = min(1.0, DETECT_LONG_SIDE / float(max(w, h)))
    if k < 1.0:
        small = cv2.resize(picture, (max(1, int(round(w * k))), max(1, int(round(h * k)))), interpolation=cv2.INTER_AREA)
    else:
        small = picture
    sh, sw = small.shape[:2]
    detector.setInputSize((sw, sh))
    found = detector.detect(small)[1]                    # (a number, the faces); the faces are None when there are none
    if found is None or len(found) == 0: return None
    best = max(found, key=lambda e: float(e[2]) * float(e[3]))
    return (float(best[0]) * w / sw, float(best[1]) * h / sh, float(best[2]) * w / sw, float(best[3]) * h / sh, float(best[14]))


def correct_box(x, y, w, h, frame_w, frame_h, correction=None):
    """YuNet's box -> Windows' convention, as whole numbers kept inside the frame (Windows' boxes are never outside it)"""
    c = YUNET_TO_WINDOWS_BOX if correction is None else correction
    cx = x + w / 2.0 + c["shift_x"] * w
    cy = y + h / 2.0 + c["shift_y"] * h
    nw, nh = w * c["scale_w"], h * c["scale_h"]
    x0, y0 = max(0.0, cx - nw / 2.0), max(0.0, cy - nh / 2.0)
    x1, y1 = min(float(frame_w), cx + nw / 2.0), min(float(frame_h), cy + nh / 2.0)
    if x1 - x0 < 1 or y1 - y0 < 1: return None
    xi, yi = int(round(x0)), int(round(y0))
    return xi, yi, max(1, int(round(x1)) - xi), max(1, int(round(y1)) - yi)


def format_rows(rows):
    """the text of out.json, character for character as track_face.ps1 writes it"""
    lines = ['{"f": %d, "x": %d, "y": %d, "w": %d, "h": %d}' % (r["f"], r["x"], r["y"], r["w"], r["h"]) for r in rows]
    return "[\n " + ",\n ".join(lines) + "\n]\n"


def write_rows(out, rows):
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(format_rows(rows))
    os.replace(tmp, out)


def track(frames, out, correction=None, say=None):
    """The whole job. Returns (frames with a face, frames looked at). `say` gets each progress line (default: print)."""
    if say is None: say = lambda line: print(line, flush=True)
    files = list_frames(frames)
    detector = make_detector()
    rows = []
    for n, (number, path) in enumerate(files, 1):
        picture = read_picture(path)
        raw = detect_raw(detector, picture)
        if raw is not None:
            box = correct_box(raw[0], raw[1], raw[2], raw[3], picture.shape[1], picture.shape[0], correction)
            if box is not None:
                rows.append({"f": number, "x": box[0], "y": box[1], "w": box[2], "h": box[3]})
        if n % 40 == 0: say("FACE %d of %d" % (n, len(files)))
    write_rows(out, rows)
    say("FACE found in %d of %d frames -> %s" % (len(rows), len(files), out))
    return len(rows), len(files)


def track_windows(frames, out):
    """the old detector, for the comparison: runs track_face.ps1 as the engines used to. Returns its exit code."""
    if os.name != "nt": raise RuntimeError("%s=windows works on Windows only: the old detector is Windows' own" % DETECTOR_VARIABLE)
    script = os.path.abspath(OLD_SCRIPT)
    if not os.path.isfile(script): raise FileNotFoundError("the old script is missing: %s" % script)
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, frames, out])
    return r.returncode


def which_detector(environ=None):
    v = ((os.environ if environ is None else environ).get(DETECTOR_VARIABLE) or "").strip().lower()
    return "windows" if v == "windows" else "yunet"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("FACE use: python track_face.py <frames folder> <out.json>", file=sys.stderr); return 2
    frames, out = argv
    try:
        if which_detector() == "windows": return track_windows(frames, out)
        track(frames, out)
        return 0
    except Exception as e:                               # one plain last line: qa_edit.py shows the last line it gets
        print("FACE stopped: %s" % (str(e) or type(e).__name__), file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
