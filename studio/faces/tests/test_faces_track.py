"""track_face.py against the old script's output. SPDX-License-Identifier: GPL-3.0-or-later

fixture/frames: six frames of the reference take as the engines' prep step makes them (960 wide), and one more
(2611) with the face painted over. fixture/windows.json: what engines/takeeditor/track_face.ps1 wrote for that
folder on Windows, byte for byte.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FACES = os.path.dirname(HERE)
APP = os.path.dirname(os.path.dirname(FACES))
FIXTURE = os.path.join(HERE, "fixture")
FRAMES = os.path.join(FIXTURE, "frames")
OLD_OUTPUT = os.path.join(FIXTURE, "windows.json")
BIG = os.path.join(os.path.dirname(APP), "reference_media", "faces")       # outside the repository: calibrate.py's results
ROW = re.compile(r'^ \{"f": \d+, "x": \d+, "y": \d+, "w": \d+, "h": \d+\},?$')

try:
    import cv2  # noqa: F401
    import numpy  # noqa: F401
except ImportError as e:                                                   # the detector's two needs; without them nothing here can run
    raise unittest.SkipTest("OpenCV and numpy are needed for the face detector's tests (%s)" % e)

from studio.faces import track_face as tf  # noqa: E402


def _folder():
    return tempfile.mkdtemp(prefix="faces_", dir=os.environ.get("STUDIO_TEST_TMP"))


def _iou(a, b):
    x0, y0 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x1, y1 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    return inter / float(a["w"] * a["h"] + b["w"] * b["h"] - inter)


def _median(v):
    v = sorted(v); return v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2.0


def _same_shape_as_the_old_file(raw):
    """the bytes of an out.json are laid out as track_face.ps1 lays them out"""
    assert not raw.startswith(b"\xef\xbb\xbf"), "no byte order mark"
    assert b"\r" not in raw, "line ends are \\n"
    text = raw.decode("utf-8")
    lines = text.split("\n")
    assert lines[0] == "[" and lines[-2] == "]" and lines[-1] == "", text[-40:]
    rows = lines[1:-2]
    for i, line in enumerate(rows):
        assert ROW.match(line), line
        assert line.endswith(",") == (i < len(rows) - 1), line
    return rows


def test_the_model_is_the_one_that_was_calibrated():
    with open(tf.MODEL, "rb") as f: digest = hashlib.sha256(f.read()).hexdigest()
    assert digest == tf.MODEL_SHA256
    assert digest.startswith("8f2383e4")


def test_the_old_scripts_own_file_has_the_shape_the_test_checks():
    with open(OLD_OUTPUT, "rb") as f: raw = f.read()
    assert len(_same_shape_as_the_old_file(raw)) == 6


def test_format_rows_writes_the_old_files_bytes():
    old = json.load(open(OLD_OUTPUT, encoding="utf-8-sig"))
    with open(OLD_OUTPUT, "rb") as f: raw = f.read()
    assert tf.format_rows(old).encode("utf-8") == raw            # the old detector's own numbers, written by the new writer
    assert tf.format_rows([]) == "[\n \n]\n"                     # what the old script writes when no frame has a face


@unittest.skipUnless(os.path.isdir(FRAMES), "Private reference frames are local only")
@unittest.skipUnless(os.path.isfile(tf.MODEL), "Local YuNet model is absent")
def test_the_fixture_gives_a_file_like_the_old_one():
    d = _folder()
    try:
        out = os.path.join(d, "face.json"); said = []
        found, looked = tf.track(FRAMES, out, say=said.append)
        assert (found, looked) == (6, 7)
        assert said == ["FACE found in 6 of 7 frames -> %s" % out]
        with open(out, "rb") as f: raw = f.read()
        assert len(_same_shape_as_the_old_file(raw)) == 6
        new = json.load(open(out, encoding="utf-8-sig"))         # the engines' own way of reading it
        old = json.load(open(OLD_OUTPUT, encoding="utf-8-sig"))
        assert [list(e) for e in new] == [["f", "x", "y", "w", "h"]] * 6
        assert all(type(v) is int for e in new for v in e.values())
        assert [e["f"] for e in new] == [e["f"] for e in old] == [1, 511, 781, 1351, 2011, 3301]      # 2611 has no face: left out by both
        overlaps = [_iou(a, b) for a, b in zip(old, new)]
        assert _median(overlaps) >= 0.80 and min(overlaps) >= 0.70, overlaps
        assert not os.path.exists(out + ".tmp")
    finally: shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.isdir(FRAMES), "Private reference frames are local only")
@unittest.skipUnless(os.path.isfile(tf.MODEL), "Local YuNet model is absent")
def test_a_frame_with_no_face_is_left_out_and_an_empty_folder_gives_an_empty_list():
    import numpy as np
    d = _folder()
    try:
        frames = os.path.join(d, "frames"); os.makedirs(frames)
        out = os.path.join(d, "face.json"); said = []
        assert tf.track(frames, out, say=said.append) == (0, 0)
        assert open(out, "rb").read() == b"[\n \n]\n" and json.load(open(out, encoding="utf-8-sig")) == []
        assert said == ["FACE found in 0 of 0 frames -> %s" % out]
        grey = np.full((270, 480, 3), 128, np.uint8)
        cv2.imencode(".jpg", grey)[1].tofile(os.path.join(frames, "0007.jpg"))
        shutil.copy(os.path.join(FRAMES, "0001.jpg"), os.path.join(frames, "0031.JPG"))
        open(os.path.join(frames, "notes.txt"), "w").write("not a frame")
        assert tf.track(frames, out, say=said.append) == (1, 2)
        assert [e["f"] for e in json.load(open(out, encoding="utf-8-sig"))] == [31]
    finally: shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.isdir(FRAMES), "Private reference frames are local only")
@unittest.skipUnless(os.path.isfile(tf.MODEL), "Local YuNet model is absent")
def test_progress_is_said_after_every_40th_frame():
    d = _folder()
    try:
        small = cv2.resize(tf.read_picture(os.path.join(FRAMES, "0001.jpg")), (320, 180))
        data = cv2.imencode(".jpg", small)[1]
        for n in range(1, 82): data.tofile(os.path.join(d, "%04d.jpg" % n))
        out = os.path.join(d, "face.json"); said = []
        found, looked = tf.track(d, out, say=said.append)
        assert looked == 81 and said[:2] == ["FACE 40 of 81", "FACE 80 of 81"] and len(said) == 3
        assert said[2] == "FACE found in %d of 81 frames -> %s" % (found, out)
    finally: shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.isdir(FRAMES), "Private reference frames are local only")
@unittest.skipUnless(os.path.isfile(tf.MODEL), "Local YuNet model is absent")
def test_the_command_line_is_the_old_scripts():
    d = _folder()
    try:
        out = os.path.join(d, "face.json")
        env = dict(os.environ); env.pop(tf.DETECTOR_VARIABLE, None)
        r = subprocess.run([sys.executable, os.path.join(FACES, "track_face.py"), FRAMES, out], capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr
        assert r.stdout.splitlines() == ["FACE found in 6 of 7 frames -> %s" % out]
        assert r.stderr.strip() == "", r.stderr                  # OpenCV's own warnings are kept off the engines' error text
        assert len(json.load(open(out, encoding="utf-8-sig"))) == 6
        r = subprocess.run([sys.executable, os.path.join(FACES, "track_face.py"), FRAMES], capture_output=True, text=True, env=env)
        assert r.returncode == 2 and "use:" in r.stderr
    finally: shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.isdir(FRAMES), "Private reference frames are local only")
def test_a_name_that_is_not_a_number_stops_the_run_and_writes_nothing():
    d = _folder()
    try:
        frames = os.path.join(d, "frames"); os.makedirs(frames)
        shutil.copy(os.path.join(FRAMES, "0001.jpg"), os.path.join(frames, "0001.jpg"))
        shutil.copy(os.path.join(FRAMES, "0001.jpg"), os.path.join(frames, "sheet.jpg"))
        out = os.path.join(d, "face.json")
        assert tf.main([frames, out]) == 1 and not os.path.exists(out)
        os.remove(os.path.join(frames, "sheet.jpg"))
        open(os.path.join(frames, "0002.jpg"), "wb").write(b"this is not a picture")
        assert tf.main([frames, out]) == 1 and not os.path.exists(out)
    finally: shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.isdir(FRAMES), "Private reference frames are local only")
@unittest.skipUnless(os.path.isfile(tf.MODEL), "Local YuNet model is absent")
@unittest.skipUnless(os.path.isfile(os.path.join(FACES, "calibration", "calibration.json")), "Local calibration is absent")
def test_the_correction_constant_is_the_calibrated_one_and_is_applied():
    c = tf.YUNET_TO_WINDOWS_BOX
    assert sorted(c) == ["scale_h", "scale_w", "shift_x", "shift_y"]
    stored = json.load(open(os.path.join(FACES, "calibration", "calibration.json"), encoding="utf-8"))
    assert stored["correction"] == c, "track_face.py's constant is not the one calibrate.py last fitted"
    assert stored["detect_long_side"] == tf.DETECT_LONG_SIDE and stored["score_threshold"] == tf.SCORE_THRESHOLD
    assert c != tf.NO_CORRECTION
    # the sum itself, on round numbers
    assert tf.correct_box(400, 200, 100, 200, 960, 540, {"scale_w": 1.1, "scale_h": 1.2, "shift_x": 0.05, "shift_y": -0.1}) == (400, 160, 110, 240)
    assert tf.correct_box(400.2, 199.6, 100.3, 200.4, 960, 540, tf.NO_CORRECTION) == (400, 200, 100, 200)
    x, y, w, h = tf.correct_box(400, 200, 100, 200, 960, 540)
    assert (w, h) == (round(100 * c["scale_w"]), round(200 * c["scale_h"]))
    assert abs((x + w / 2.0) - (450 + c["shift_x"] * 100)) <= 1 and abs((y + h / 2.0) - (300 + c["shift_y"] * 200)) <= 1
    # a box never leaves the frame, and is never negative (the engines cut pictures with these numbers)
    assert tf.correct_box(-20, -30, 100, 200, 960, 540, tf.NO_CORRECTION) == (0, 0, 80, 170)
    assert tf.correct_box(900, 400, 100, 200, 960, 540, tf.NO_CORRECTION) == (900, 400, 60, 140)
    # and track() uses it: the same frames with and without the correction differ by the constant
    d = _folder()
    try:
        tf.track(FRAMES, os.path.join(d, "with.json"), say=lambda s: None)
        tf.track(FRAMES, os.path.join(d, "without.json"), correction=tf.NO_CORRECTION, say=lambda s: None)
        a = json.load(open(os.path.join(d, "with.json"))); b = json.load(open(os.path.join(d, "without.json")))
        assert len(a) == len(b) == 6
        for p, q in zip(a, b):
            assert abs(p["h"] / float(q["h"]) - c["scale_h"]) < 0.012 and abs(p["w"] / float(q["w"]) - c["scale_w"]) < 0.015, (p, q)
            assert p["y"] < q["y"]                               # the corrected box starts higher: taller, and moved up
    finally: shutil.rmtree(d, ignore_errors=True)


def test_the_old_detector_can_still_be_asked_for():
    assert tf.which_detector({}) == "yunet"
    assert tf.which_detector({tf.DETECTOR_VARIABLE: "windows"}) == "windows"
    assert tf.which_detector({tf.DETECTOR_VARIABLE: " Windows "}) == "windows"
    assert tf.which_detector({tf.DETECTOR_VARIABLE: "yunet"}) == "yunet"
    assert tf.which_detector({tf.DETECTOR_VARIABLE: "something else"}) == "yunet"
    assert os.path.isfile(tf.OLD_SCRIPT), "the old script must stay in engines/takeeditor for the comparison"
    if os.name != "nt":
        try: tf.track_windows(FRAMES, "nowhere.json"); raise AssertionError("the old detector cannot run off Windows")
        except RuntimeError as e: assert "Windows only" in str(e)


@unittest.skipUnless(os.path.isdir(FRAMES), "Private reference frames are local only")
def test_the_old_detector_itself_when_asked():
    if os.name != "nt": raise unittest.SkipTest("the old detector is Windows' own")
    if os.environ.get("STUDIO_TEST_OLD_DETECTOR") != "1":
        raise unittest.SkipTest("runs PowerShell and Windows' face detector: set STUDIO_TEST_OLD_DETECTOR=1 to run it")
    d = _folder()
    try:
        out = os.path.join(d, "face.json")
        env = dict(os.environ); env[tf.DETECTOR_VARIABLE] = "windows"
        r = subprocess.run([sys.executable, os.path.join(FACES, "track_face.py"), FRAMES, out], capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr
        assert open(out, "rb").read() == open(OLD_OUTPUT, "rb").read()
    finally: shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.isfile(tf.MODEL), "Local YuNet model is absent")
def test_the_whole_reference_take():
    frames, old_json = os.path.join(BIG, "frames_take"), os.path.join(BIG, "take_windows.json")
    if not (os.path.isdir(frames) and os.path.isfile(old_json)):
        raise unittest.SkipTest("the reference take's frames are not on this machine (%s): calibrate.py makes them, on Windows" % frames)
    d = _folder()
    try:
        out = os.path.join(d, "face.json")
        found, looked = tf.track(frames, out, say=lambda s: None)
        old = {e["f"]: e for e in json.load(open(old_json, encoding="utf-8-sig"))}
        new = {e["f"]: e for e in json.load(open(out, encoding="utf-8-sig"))}
        assert looked >= 150
        assert found >= len(old), "the new detector found a face in fewer frames (%d) than the old one (%d)" % (found, len(old))
        overlaps = [_iou(old[f], new[f]) for f in old if f in new]
        assert _median(overlaps) >= 0.80, _median(overlaps)
        assert min(overlaps) >= 0.70, min(overlaps)
    finally: shutil.rmtree(d, ignore_errors=True)
