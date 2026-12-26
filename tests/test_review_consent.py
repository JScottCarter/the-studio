"""Review must stop for Studio's own consent dialog. SPDX-License-Identifier: GPL-3.0-or-later"""
import io
import json
from pathlib import Path
import sys

import pytest

from studio.jobs.adapters import make, replay
from studio.jobs.host import Host


ESTIMATE = ("REVIEW will send to test: 6 reviewer(s), 1 pictures each for the picture reviewers, "
            "about 56100 words of reading in all (your AI plan or bill counts that as about 74861 tokens).")
STOP = ("REVIEW nothing sent", "err")
DETAILS = [
    "REVIEW also: at most 6 frames for each of the 3 picture reviewer(s).",
    "REVIEW what leaves this PC: the captions, the measurements, and small still frames of the video.",
    "REVIEW send it? Type y and press Enter to send, or n and Enter to stop without sending anything: ",
]


def job(tmp_path):
    return dict(kind="review", project=str(tmp_path), params={"edit": "edit"},
                tools={"python": sys.executable, "engines": str(Path(__file__).resolve().parents[1] / "engines" / "takeeditor")},
                ai={"provider": "claude_code", "relay_url": "http://127.0.0.1:1", "model": "test"})


@pytest.mark.parametrize("position", [0, 1, 4])
def test_review_asks_once_regardless_of_stderr_order(tmp_path, position):
    lines = [ESTIMATE, *DETAILS]
    lines.insert(position, STOP)
    out, io_ = replay.run(job(tmp_path), [(lines, 1)], answers=["no"])
    assert len(io_.questions) == 1
    q = io_.questions[0]
    assert q["kind"] == "send" and q["default"] == "no" and q["most_tokens"] == 74861
    assert any("1 small still" in s for s in q["what"])
    assert any("up to 6 full-size frames for each of the 3" in s for s in q["what"])
    assert len(io_.commands) == 1 and "--yes" not in io_.commands[0]
    assert out[-1] == "DONE" and json.loads(out[-2].removeprefix("RESULT ")) == {"sent": False}


def test_close_while_asking_does_not_send(tmp_path):
    out, io_ = replay.run(job(tmp_path), [([ESTIMATE, STOP, *DETAILS], 1)])
    assert out[-1] == "CANCELLED" and len(io_.questions) == 1
    assert len(io_.commands) == 1 and "--yes" not in io_.commands[0]


def test_review_only_explicit_yes_advances_to_replayed_second_pass(tmp_path):
    first = ([ESTIMATE, STOP, *DETAILS], 1)
    notes = tmp_path / "edit" / "review" / "round_1" / "REVIEW.md"
    out, io_ = replay.run(job(tmp_path), [first, (["REVIEW wrote " + str(notes)], 0)], answers=["yes"])
    assert len(io_.questions) == 1 and len(io_.commands) == 2
    assert "--yes" not in io_.commands[0] and io_.commands[1] == [*io_.commands[0], "--yes"]
    assert out[-1] == "DONE" and json.loads(out[-2].removeprefix("RESULT "))["sent"] is True


@pytest.mark.parametrize("lines,code,reason", [
    ([ESTIMATE, *DETAILS], 1, "confirm"),
    ([ESTIMATE, *DETAILS, "REVIEW nothing sent"], 1, "confirm"),
    ([ESTIMATE, STOP, ("RuntimeError: failed", "err"), *DETAILS], 1, "confirm"),
    ([ESTIMATE, STOP, *DETAILS], 2, "confirm"),
    ([STOP, *DETAILS], 1, "how much"),
    ([ESTIMATE, ("REVIEW stopped, nothing was sent: this review would be about 74861 tokens of reading, "
                 "which is over the limit you set for one review (1000).", "err"), *DETAILS[:2]], 1, "over the limit"),
])
def test_unconfirmed_or_over_budget_review_stays_blocked(tmp_path, lines, code, reason):
    out, io_ = replay.run(job(tmp_path), [(lines, code)])
    assert not io_.questions and len(io_.commands) == 1 and "--yes" not in io_.commands[0]
    assert out[-1].startswith("FAILED ") and reason in out[-1]
    assert "Type y" not in out[-1]


def test_real_review_preparation_with_closed_stdin_and_no_send(tmp_path, monkeypatch):
    """Use the actual host pipes and review driver with an existing synthetic packet."""
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "Studio"))
    for key in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    packet = tmp_path / "edit" / "review" / "round_1"
    (packet / "briefs").mkdir(parents=True)
    (tmp_path / "edit" / "sample_16x9.mp4").touch()
    (packet / "facts.json").write_text('{"video":"sample_16x9.mp4"}')
    (packet / "transcript.txt").write_text("A test.")
    (packet / "briefs" / "colorist.md").write_text("Check the picture.")
    (packet / "evidence").mkdir()
    (packet / "evidence" / "page.jpg").touch()
    spec = job(tmp_path)
    spec["params"]["reviewers"] = ["colorist"]
    output = io.BytesIO()
    host = Host(spec, str(tmp_path), out=output)
    host.answers["q1"] = "no"
    engine = host.engine

    def offline(argv, on_line, stdin=False):
        assert not stdin and "--yes" not in argv
        guard = ("import runpy, sys\n"
                 "def deny(event, args):\n"
                 "    if event.startswith(('socket.', 'subprocess.')): raise RuntimeError(event)\n"
                 "sys.addaudithook(deny)\n"
                 "sys.argv = sys.argv[1:]\n"
                 "runpy.run_path(sys.argv[0], run_name='__main__')\n")
        return engine([*argv[:2], "-I", "-B", "-c", guard, *argv[2:]], on_line)

    monkeypatch.setattr(host, "engine", offline)
    make(spec, host).run()
    lines = output.getvalue().decode().splitlines()
    assert host.asked == 1 and host.final == "DONE", lines
    assert any(line.startswith("ASK q1 ") and "full-size frames" in line for line in lines)
    assert json.loads(lines[-2].removeprefix("RESULT ")) == {"sent": False}
    assert not (packet / "review_log.json").exists()
