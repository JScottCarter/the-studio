"""compare.py says SAME, DIFFERENT or NOT COMPARED for the right reasons. SPDX-License-Identifier: GPL-3.0-or-later

Made-up edit folders only (a plan, a check file, captions): no media, no engine, no ffprobe.
"""
import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("reference_compare", os.path.join(HERE, "compare.py"))
compare = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(compare)

TAKE, VIDEO = "My_take_01", "My_take_01_16x9"
PLAN = {"fps": 30.0, "size": [1920, 1080], "start": 5.00, "end": 40.0, "cuts": [[20.00, 20.62]],
        "shots": [{"t0": 5.00, "t1": 20.00, "why": "open", "size": "wide"},
                  {"t0": 20.62, "t1": 31.0, "why": "after a cut (pause)", "size": "medium"},
                  {"t0": 31.0, "t1": 40.0, "why": "comma", "size": "close"}]}
QA = {"fails": 1, "warns": 2, "length": 33.3, "snd": {"lufs": -14.0, "peak": -2.0},
      "results": [["PASS", "no shot under 3 s"], ["FAIL", "dead air: 4.2 s with no speech at 0:12.0"],
                  ["WARN", "the head fills most of the frame at 0:12.5"], ["WARN", "lip sync could not be measured well enough to trust"],
                  ["INFO", "speech sits 40 dB above the room noise"]]}
SRT = "1\n00:00:00,000 --> 00:00:02,000\nFour score and seven\n\n2\n00:00:02,000 --> 00:00:04,000\nyears ago\n"


def _folder(plan=PLAN, qa=QA, srt=SRT):
    d = tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))
    if plan is not None: json.dump(plan, open(os.path.join(d, TAKE + "_edit.json"), "w", encoding="utf-8"))
    if qa is not None: json.dump(qa, open(os.path.join(d, VIDEO + "_QA.json"), "w", encoding="utf-8"))
    if srt is not None: open(os.path.join(d, VIDEO + ".srt"), "w", encoding="utf-8").write(srt)
    return d


def _changed(base, fn):
    x = copy.deepcopy(base); fn(x); return x


def _row(rep): return rep["videos"][VIDEO]


def test_a_folder_against_itself_is_the_same():
    a = _folder()
    rep = compare.compare(a, a)
    assert rep["verdict"] == compare.SAME and not rep["problems"]
    assert [_row(rep)[k][0] for k in ("shots", "check", "length", "loudness", "captions")] == [compare.SAME] * 5
    assert "VERDICT: SAME" in compare.text(rep)


def test_a_shot_one_frame_off_is_the_same_and_two_frames_off_is_not():
    a = _folder()
    one = compare.compare(a, _folder(plan=_changed(PLAN, lambda p: p["shots"][1].update(t1=31.03) or p["shots"][2].update(t0=31.03))))
    assert _row(one)["shots"][0] == compare.SAME and one["verdict"] == compare.SAME
    two = compare.compare(a, _folder(plan=_changed(PLAN, lambda p: p["shots"][1].update(t1=31.07) or p["shots"][2].update(t0=31.07))))
    assert _row(two)["shots"][0] == compare.DIFFERENT and two["verdict"] == compare.DIFFERENT
    assert any("shot 2 ends 31.00 against 31.07" in s for s in _row(two)["shots"][1])
    assert _row(two)["length"][0] == compare.SAME                    # the cut moved, the length did not


def test_another_size_camera_or_number_of_shots_is_different():
    a = _folder()
    size = compare.compare(a, _folder(plan=_changed(PLAN, lambda p: p["shots"][2].update(size="wide"))))
    assert _row(size)["shots"][0] == compare.DIFFERENT and any("shot 3 is close against wide" in s for s in _row(size)["shots"][1])
    cam = compare.compare(a, _folder(plan=_changed(PLAN, lambda p: p["shots"][1].update(cam=2))))
    assert _row(cam)["shots"][0] == compare.DIFFERENT and any("camera 1 against 2" in s for s in _row(cam)["shots"][1])
    fewer = compare.compare(a, _folder(plan=_changed(PLAN, lambda p: p["shots"].pop())))
    assert _row(fewer)["shots"][0] == compare.DIFFERENT and "3 shots against 2" in _row(fewer)["shots"][1][0]


def test_the_check_must_have_the_same_counts_and_the_same_fail_and_warn_sentences():
    a = _folder()
    more = _changed(QA, lambda q: q.update(warns=3) or q["results"].append(["WARN", "sound: the room is heard between the words"]))
    rep = compare.compare(a, _folder(qa=more))
    assert _row(rep)["check"][0] == compare.DIFFERENT and rep["verdict"] == compare.DIFFERENT
    said = " | ".join(_row(rep)["check"][1])
    assert "2 WARN line(s) against 3" in said and 'WARN only in B: "sound: the room is heard between the words"' in said
    numbers = _changed(QA, lambda q: q["results"].__setitem__(2, ["WARN", "the head fills most of the frame at 0:21.0"]))
    rep = compare.compare(a, _folder(qa=numbers))
    assert _row(rep)["check"][0] == compare.DIFFERENT and "differs in its numbers only" in _row(rep)["check"][1][0]
    passes = _changed(QA, lambda q: q["results"].__setitem__(0, ["PASS", "no shot under 4 s"]) or q["results"].__setitem__(4, ["INFO", "speech sits 35 dB above the room noise"]))
    assert _row(compare.compare(a, _folder(qa=passes)))["check"][0] == compare.SAME      # PASS and INFO lines carry measurements


def test_loudness_within_half_is_the_same():
    a = _folder()
    near = compare.compare(a, _folder(qa=_changed(QA, lambda q: q["snd"].update(lufs=-14.4))))
    far = compare.compare(a, _folder(qa=_changed(QA, lambda q: q["snd"].update(lufs=-14.6))))
    assert _row(near)["loudness"][0] == compare.SAME and _row(far)["loudness"][0] == compare.DIFFERENT
    none = compare.compare(a, _folder(qa=_changed(QA, lambda q: q.pop("snd"))))
    assert _row(none)["loudness"][0] == compare.MISSING and none["verdict"] == compare.MISSING


def test_length_within_one_frame_from_the_plans_when_there_is_no_video():
    a = _folder()
    assert abs(compare.plan_seconds(PLAN) - (40.0 - 5.00 - 0.62)) < 1e-9
    near = compare.compare(a, _folder(plan=_changed(PLAN, lambda p: p.update(end=40.03) or p["shots"][2].update(t1=40.03))))
    far = compare.compare(a, _folder(plan=_changed(PLAN, lambda p: p.update(end=40.5) or p["shots"][2].update(t1=40.5))))
    assert _row(near)["length"][0] == compare.SAME and "from the plans" in _row(near)["length"][1][0]
    assert _row(far)["length"][0] == compare.DIFFERENT and far["verdict"] == compare.DIFFERENT


def test_captions_are_shown_and_counted_only_when_asked():
    a, b = _folder(), _folder(srt=SRT.replace("seven", "eleven"))
    rep = compare.compare(a, b)
    assert _row(rep)["captions"][0] == compare.DIFFERENT and rep["verdict"] == compare.SAME and "(shown, not counted)" in compare.text(rep)
    assert compare.compare(a, b, captions=True)["verdict"] == compare.DIFFERENT
    broken = compare.compare(a, _folder(srt="1\n00:00:00,000 --> 00:00:04,000\nFour score and seven years ago\n"), captions=True)
    assert _row(broken)["captions"][0] == compare.SAME                # the same words in other caption breaks


def test_what_is_missing_is_said_and_never_called_the_same():
    a = _folder()
    gone = compare.compare(a, os.path.join(a, "not_there"))
    assert gone["verdict"] == compare.MISSING and "there is no folder" in gone["problems"][0]
    no_check = compare.compare(a, _folder(qa=None))
    assert no_check["verdict"] == compare.MISSING and any("only in A" in p for p in no_check["problems"])
    empty = compare.compare(_folder(None, None, None), _folder(None, None, None))
    assert empty["verdict"] == compare.MISSING


def test_the_command_line_prints_a_verdict_and_ends_0_1_or_2_and_writes_nothing_into_the_folders():
    a = _folder()
    b = _folder(plan=_changed(PLAN, lambda p: p["shots"][2].update(size="wide")))
    before = sorted(os.listdir(a)) + sorted(os.listdir(b))
    run = lambda *args: subprocess.run([sys.executable, os.path.join(HERE, "compare.py")] + list(args), capture_output=True, text=True, timeout=60)
    same, diff, miss = run(a, a), run(a, b), run(a, os.path.join(a, "nope"))
    assert same.returncode == 0 and "VERDICT: SAME" in same.stdout
    assert diff.returncode == 1 and "VERDICT: DIFFERENT" in diff.stdout and "shot 3 is close against wide" in diff.stdout
    assert miss.returncode == 2 and "VERDICT: NOT COMPARED" in miss.stdout
    report = os.path.join(tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP")), "r.json")
    assert run(a, b, "--json", report).returncode == 1 and json.load(open(report, encoding="utf-8"))["verdict"] == "DIFFERENT"
    assert sorted(os.listdir(a)) + sorted(os.listdir(b)) == before
