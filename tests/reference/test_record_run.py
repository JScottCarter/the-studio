"""The recorder keeps the two streams apart, with times, the exit code and the files. SPDX-License-Identifier: GPL-3.0-or-later

A tiny Python command stands in for the engine. Nothing real is run.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


record_run = _load("record_run", "record_run.py")
make_transcript = _load("reference_make_transcript", "make_transcript.py")
CHILD = ("import os, sys; print('EVALUATE looking at the recording'); print('PLAN reading', os.environ.get('GATE_X'), os.environ.get('GATE_GONE'));"
         "sys.stderr.write('a warning\\n'); open(os.path.join(sys.argv[1], 'made.txt'), 'w').write('x'); print('DONE it'); sys.exit(4)")


def _record():
    tmp = tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))
    dest, made = os.path.join(tmp, "run"), os.path.join(tmp, "out")
    os.makedirs(made)
    env = dict(os.environ, GATE_GONE="still here")
    p = subprocess.run([sys.executable, os.path.join(HERE, "record_run.py"), "--record", dest, "--cwd", tmp, "--set", "GATE_X=set by the test",
                        "--unset", "GATE_GONE", "--list", made, "--", sys.executable, "-c", CHILD, made], env=env, capture_output=True, text=True, timeout=60)
    return p, dest, made


def test_the_two_streams_are_kept_apart_with_a_time_on_every_line():
    p, dest, _ = _record()
    assert p.returncode == 0 and "RECORDED exit code 4" in p.stdout, p.stdout + p.stderr
    out, err = record_run.read_stamped(os.path.join(dest, "stdout.txt")), record_run.read_stamped(os.path.join(dest, "stderr.txt"))
    assert [t for _, _, t in out] == ["EVALUATE looking at the recording", "PLAN reading set by the test None", "DONE it"]
    assert [t for _, _, t in err] == ["a warning"]
    for raw in open(os.path.join(dest, "stdout.txt"), encoding="utf-8").read().splitlines():
        assert re.match(r"\d\d:\d\d:\d\d\.\d\d\d \+ *\d+\.\d\d\d \| ", raw), raw
    both = open(os.path.join(dest, "both.txt"), encoding="utf-8").read().splitlines()
    assert len(both) == 4 and sum(1 for l in both if l.startswith("ERR ")) == 1 and sum(1 for l in both if l.startswith("OUT ")) == 3


def test_the_command_the_environment_the_exit_code_and_the_files_are_recorded():
    _, dest, made = _record()
    run = json.load(open(os.path.join(dest, "run.json"), encoding="utf-8"))
    assert run["exit_code"] == 4 and run["command"][0] == sys.executable and run["stdout_lines"] == 3 and run["stderr_lines"] == 1
    assert [s["step"] for s in run["steps"]] == ["evaluate", "plan"] and run["seconds"] >= 0
    env = json.load(open(os.path.join(dest, "environment.json"), encoding="utf-8"))
    assert env["set"] == {"GATE_X": "set by the test"} and env["removed"] == ["GATE_GONE"] and "GATE_GONE" not in env["whole"]
    assert env["whole"]["GATE_X"] == "set by the test"
    files = json.load(open(os.path.join(dest, "files.json"), encoding="utf-8"))
    assert [os.path.basename(f["path"]) for f in files] == ["made.txt"] and files[0]["bytes"] == 1 and len(files[0]["sha256"]) == 64
    command = open(os.path.join(dest, "command.txt"), encoding="utf-8").read()
    assert command.splitlines()[0] == sys.executable and "working folder: " in command


def test_a_secret_in_the_environment_is_not_written_down():
    tmp = tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))
    env = dict(os.environ, SOME_API_KEY="do-not-write-me", MY_TOKEN="nor-me")
    subprocess.run([sys.executable, os.path.join(HERE, "record_run.py"), "--record", tmp, "--", sys.executable, "-c", "print(1)"], env=env, capture_output=True, timeout=60)
    text = open(os.path.join(tmp, "environment.json"), encoding="utf-8").read()
    assert "do-not-write-me" not in text and "nor-me" not in text and "SOME_API_KEY" in text


def test_it_runs_nothing_when_the_named_program_is_already_running():
    # this test's own Python is running, so asking to refuse on its name must refuse
    name = os.path.splitext(os.path.basename(sys.executable))[0]
    if not record_run.running(name):
        import unittest
        raise unittest.SkipTest("this system's process list does not show %s by that name" % name)
    tmp = tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))
    p = subprocess.run([sys.executable, os.path.join(HERE, "record_run.py"), "--record", os.path.join(tmp, "run"), "--refuse-if-running", name, "--",
                        sys.executable, "-c", "open(r'%s', 'w').write('ran')" % os.path.join(tmp, "ran.txt")], capture_output=True, text=True, timeout=60)
    assert p.returncode == 3 and "NOT STARTED" in p.stdout and not os.path.exists(os.path.join(tmp, "ran.txt"))


def test_paths_become_placeholders_whichever_way_the_slashes_lean():
    fix, count = make_transcript.replacer([(r"C:\Media", "<BUILD>"), (r"C:\Media\takes\one", "<PROJECT>"), (r"C:\People\sam", "<USER>")])
    assert fix(r"EDIT wrote C:\Media\golden\x\edit\a.mp4 12 MB") == r"EDIT wrote <BUILD>\golden\x\edit\a.mp4 12 MB"
    assert fix("C:/Media/takes/one/takes/a.mp4") == "<PROJECT>/takes/a.mp4"                # the longest folder first
    assert fix(r'"C:\\People\\sam\\x"') == r'"<USER>\\x"' and fix("c:\\media\\A") == "<BUILD>\\A"
    assert fix("PLAN 4 shots, 53.0 s") == "PLAN 4 shots, 53.0 s" and count[0] == 4
