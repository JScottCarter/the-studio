"""The gate's automatic part runs, fails nothing, and does not call a stand-in the real thing. SPDX-License-Identifier: GPL-3.0-or-later"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _gate(*args):
    try:
        import PySide6  # noqa: F401
    except ImportError:
        raise unittest.SkipTest("PySide6 is not installed")
    out = os.path.join(tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP")), "gate_check.json")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    p = subprocess.run([sys.executable, os.path.join(HERE, "gate_check.py"), "--out", out] + list(args), cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=180)
    return p, (json.load(open(out, encoding="utf-8")) if os.path.isfile(out) else None)


def test_the_gate_check_runs_every_step_and_nothing_fails():
    p, rep = _gate()
    assert p.returncode == 0, p.stdout + p.stderr
    assert rep and rep["failed"] == 0 and [s["step"] for s in rep["steps"]] == [1, 2, 3, 4, 5, 6, 7]
    assert all(s["status"] in ("PASS", "WAIT") for s in rep["steps"])
    assert "GATE CHECK: nothing failed" in p.stdout or "GATE CHECK: every step passed" in p.stdout


def test_a_step_on_a_stand_in_says_so_and_the_gate_is_not_called_passed():
    p, rep = _gate()
    by = {s["step"]: s for s in rep["steps"]}
    assert by[2]["status"] == "PASS" and by[2]["how"] == "real"                  # the app really starts
    on_fakes = [s for s in rep["steps"] if s["how"] == "fake"]
    for s in on_fakes: assert s["waits_for"].startswith(("stream", "the owner")), s
    waiting = [s for s in rep["steps"] if s["status"] == "WAIT" or s["waits_for"]]
    assert rep["gate_passed"] == (not waiting and not rep["failed"])
    if waiting: assert "The gate is NOT passed" in p.stdout


def test_an_edit_folder_with_no_checked_video_fails_step_7():
    empty = tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))
    p, rep = _gate("--edit", empty)
    assert p.returncode == 1 and rep["failed"] == 1 and rep["steps"][-1]["status"] == "FAIL" and "no video was checked" in rep["steps"][-1]["text"]


def test_the_golden_edit_on_this_computer_passes_step_7_for_real():
    spec = importlib.util.spec_from_file_location("e2e_refmedia", os.path.join(ROOT, "tests", "reference", "refmedia.py"))
    refmedia = importlib.util.module_from_spec(spec); spec.loader.exec_module(refmedia)
    goldens = refmedia.manifest()["goldens"]
    if not goldens: raise unittest.SkipTest("no golden result is listed in tests/reference/MANIFEST.json")
    g = goldens[0]
    edit = refmedia.need(g["edit_folder"])                            # skipped when the media is not here
    p, rep = _gate("--edit", edit, "--golden", os.path.join(ROOT, "tests", "reference", "golden", g["name"]))
    assert p.returncode == 0, p.stdout + p.stderr
    last = [s for s in rep["steps"] if s["step"] == 7]
    assert [s["status"] for s in last] == ["PASS", "PASS"] and all(s["how"] == "real" for s in last)
    assert "check %s" % g["check"]["verdict"] in last[0]["text"] and "VERDICT: SAME" in p.stdout


def test_the_hand_steps_and_the_script_use_the_same_step_numbers():
    text = open(os.path.join(HERE, "GATE.md"), encoding="utf-8").read()
    for n, word in ((1, "Install"), (2, "Open"), (3, "First run"), (4, "Pick an AI"), (5, "Bring in the sample take"), (6, "Make the video"), (7, "Find the finished file")):
        assert "### %d. %s" % (n, word) in text, (n, word)
    assert "Smart App Control ON" in text and "No AI" in text
