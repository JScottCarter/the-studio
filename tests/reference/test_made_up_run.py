"""The made-up run with no look is whole and replays. SPDX-License-Identifier: GPL-3.0-or-later

tests/transcripts/make_video/wide_no_look_pass.txt was written by hand in the words the engines print. No such
recording exists. This checks the lines CONTRACT_jobs.md section 9.1 maps, in
their order, and that fake_engine.py replays the file as it is written.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
CASE = os.path.join(TESTS, "transcripts", "make_video", "wide_no_look_pass")
FAKE = os.path.join(TESTS, "fakes", "fake_engine.py")
_spec = importlib.util.spec_from_file_location("fake_engine_for_made_up_run", FAKE)
fake_engine = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(fake_engine)


def test_it_has_the_lines_the_make_video_adapter_reads_in_order():
    notes, lines, code = fake_engine.load(CASE + ".txt")
    text = "\n".join(lines)
    assert code == 0 and notes["kind"] == "make_video" and "e7a4e03" in notes["engine"]
    assert lines[0] == "" and lines[1] == "==== Talk_take_01"
    marks = ["EVALUATE looking at the recording as it came (about a minute)...", "PLAN reading frames and audio...",
             "PLAN timing the script's words (Whisper)...", "PLAN wrote <BUILD>", "EDIT 16x9...", "EDIT wrote <BUILD>",
             "QA checking Talk_take_01_16x9.mp4...", "QA Talk_take_01_16x9: PASS  (0 fail, 1 warn)",
             "QA Talk_take_01_16x9.mp4: PASS (read <BUILD>", "DONE Talk_take_01 in "]
    order = [text.index(x) for x in marks]
    assert order == sorted(order)
    assert re.fullmatch(r"DONE Talk_take_01 in \d+ s  \(log: <BUILD>.+_log\.txt\)", lines[-1])
    assert re.search(r"^EDIT wrote <BUILD>.+_16x9\.mp4 \d+ MB$", text, re.M)


def test_what_a_no_look_wide_only_run_does_not_print():
    _, lines, _ = fake_engine.load(CASE + ".txt")
    starts = lambda word: [l for l in lines if l.startswith(word)]
    assert not starts("LOOK ") and not starts("GRADE ") and not starts("DEPTH ") and not starts("EDIT 9x16")
    assert not starts("SOURCE ") and not starts("WATCH ") and not starts("SHAPE ")
    assert len(starts("EDIT shot ")) == 4 and len(starts("QA   WARN")) == 1 and not starts("QA   FAIL")


def test_the_meta_file_holds_the_command_the_contract_gives_for_make_video():
    meta = json.load(open(CASE + ".meta.json", encoding="utf-8"))
    cmd = meta["command"]
    assert cmd[1] == "-u" and cmd[2].replace("\\", "/") == "<ENGINES>/make_edit.py" and cmd[3].startswith("<PROJECT>")
    assert cmd[4:] == ["--out", cmd[5], "--shapes", "16x9", "--no-watch", "--source", "teleprompter", "--no-grade"]
    assert meta["exit_code"] == 0 and meta["engine_commit"] == "e7a4e03" and meta["stderr_lines"] == []
    for name in ("TELEPROMPTER_BLENDER", "LOCALAPPDATA", "TELEPROMPTER_DEPTH", "HF_HOME", "HF_HUB_OFFLINE", "PYTHONIOENCODING", "PYTHONUNBUFFERED"):
        assert name in meta["environment"]["set"], name
    assert meta["environment"]["set"]["LOCALAPPDATA"].startswith("<BUILD>") and meta["environment"]["set"]["TELEPROMPTER_DEPTH"].startswith("<BUILD>")
    assert [s["step"] for s in meta["steps"]] == ["evaluate", "plan", "render_16x9", "check"]
    assert abs(sum(s["seconds"] for s in meta["steps"]) - meta["seconds"]) < 1.0


def test_the_fake_engine_replays_it_line_for_line_with_its_exit_code():
    _, lines, code = fake_engine.load(CASE + ".txt")
    p = subprocess.run([sys.executable, FAKE, CASE + ".txt", "--delay", "0"], capture_output=True, timeout=60)
    assert p.returncode == code == 0 and p.stderr == b""
    assert p.stdout.decode("utf-8").replace("\r\n", "\n").split("\n")[:-1] == lines
