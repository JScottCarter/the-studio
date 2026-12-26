"""The fake engine replays a transcript as a real process. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(HERE, "fakes", "fake_engine.py")
T = os.path.join(HERE, "transcripts")
MAKE = os.path.join(T, "make_video", "two_cameras_look_check_fail.txt")
MISSING = os.path.join(T, "make_video", "missing_take_old_engine.txt")
REVIEW = os.path.join(T, "review", "six_reviewers.txt")


def _run(*args, stdin=None, timeout=60):
    p = subprocess.run([sys.executable, "-u", FAKE] + [str(a) for a in args], input=stdin, capture_output=True,
                       timeout=timeout, encoding="utf-8")
    return p.returncode, p.stdout.split("\n")[:-1] if p.stdout else [], p.stderr


def _body(path):
    lines = open(path, encoding="utf-8").read().split("\n")
    while lines[-1] == "": lines.pop()
    return [l for l in lines if not l.startswith("#@ ")][:-1]


def test_it_replays_every_line_in_order_with_the_recorded_exit_code():
    code, out, err = _run(MAKE, "--delay", 0)
    assert code == 0 and err == "" and out == _body(MAKE) and len(out) == 60
    code, out, _ = _run(MISSING, "--delay", 0)
    assert code == 1 and out == _body(MISSING)


def test_arguments_after_two_dashes_are_the_engines_and_are_ignored():
    code, out, _ = _run(MISSING, "--delay", 0, "--", "take.mp4", "--out", "edit_v001", "--die-after", 1)
    assert code == 1 and len(out) == len(_body(MISSING))


def test_it_can_die_halfway_with_no_more_output():
    code, out, _ = _run(MAKE, "--delay", 0, "--die-after", 10)
    assert code == 3 and out == _body(MAKE)[:10]


def test_exit_code_can_be_overridden_and_lines_sent_to_the_error_stream():
    code, out, err = _run(MISSING, "--delay", 0, "--exit", 2, "--err", "^(Traceback|AttributeError|  File )")
    assert code == 2 and "AttributeError" in err and not any(l.startswith("AttributeError") for l in out)
    assert len(out) + len(err.split("\n")[:-1]) == len(_body(MISSING))


def test_pauses_spread_the_lines_over_time():
    t0 = time.time()
    code, out, _ = _run(MISSING, "--total", 0.6)
    assert code == 1 and time.time() - t0 >= 0.6


def test_it_stops_for_an_answer_at_a_question():
    case = os.path.join(os.environ.get("STUDIO_TEST_TMP") or HERE, "ask_case_%d.txt" % os.getpid())
    try:
        with open(case, "w", encoding="utf-8", newline="\n") as f:
            f.write("#@ kind: made by the test\nAGENT this run would use your AI.\nAGENT ASK send it when the time comes?\n"
                    "AGENT no AI will be used in this run: nothing leaves this PC.\nEXIT 0\n")
        code, out, _ = _run(case, "--delay", 0, "--ask", stdin="n\n")
        assert code == 0 and out[1] == "AGENT ASK send it when the time comes?" and out[2] == "FAKE_ENGINE answer: n" and len(out) == 4
        code, out, err = _run(case, "--delay", 0, "--ask", stdin="")           # the input closes: the window is gone
        assert code == 1 and len(out) == 2 and "input closed" in err
    finally:
        if os.path.exists(case): os.remove(case)


def test_it_hangs_until_killed_and_its_child_can_be_found():
    p = subprocess.Popen([sys.executable, "-u", FAKE, REVIEW, "--delay", "0", "--hang-after", "3", "--grandchild"],
                         stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, encoding="utf-8")
    child = None
    try:
        first = p.stdout.readline().strip()
        assert first.startswith("FAKE_ENGINE child "), first
        child = int(first.split()[-1])
        got = [p.stdout.readline().rstrip("\n") for _ in range(3)]
        assert got == _body(REVIEW)[:3]
        time.sleep(0.3)
        assert p.poll() is None                                  # still there, saying nothing
    finally:
        p.kill(); p.wait(10); p.stdout.close()
        if child:                                                # the test cleans up the process it asked for
            if os.name == "nt": subprocess.run(["taskkill", "/PID", str(child), "/T", "/F"], capture_output=True)
            else:
                try: os.kill(child, 9)
                except OSError: pass
