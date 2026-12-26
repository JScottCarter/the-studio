"""The recorded engine output is whole, labelled, and names nobody's folders. SPDX-License-Identifier: GPL-3.0-or-later"""
import importlib.util
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
TRANSCRIPTS = os.path.join(HERE, "transcripts")
_spec = importlib.util.spec_from_file_location("fake_engine", os.path.join(HERE, "fakes", "fake_engine.py"))
fake_engine = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(fake_engine)


def _all():
    out = []
    for folder, _, files in os.walk(TRANSCRIPTS):
        out += [os.path.join(folder, f) for f in sorted(files) if f.endswith(".txt") and not f.endswith(".expected.txt")]
    return sorted(out)


def test_there_is_a_whole_make_edit_run():
    files = [os.path.relpath(p, TRANSCRIPTS).replace("\\", "/") for p in _all()]
    assert "make_video/two_cameras_look_check_fail.txt" in files and len(files) >= 3


def test_every_transcript_loads_and_is_labelled():
    for path in _all():
        notes, lines, code = fake_engine.load(path)
        kind = os.path.basename(os.path.dirname(path))
        assert notes.get("kind") == kind, path
        for key in ("what", "source", "engine", "streams", "changed", "exit"):
            assert notes.get(key), "%s has no '#@ %s:' note" % (path, key)
        assert int(notes["exit"]) == code and lines, path


def test_no_transcript_holds_a_persons_folder():
    for path in _all():
        text = open(path, encoding="utf-8").read()
        assert not re.search(r"(?i)[A-Z]:[\\/]Users[\\/]", text), path
        assert not re.search(r"(?i)/(Users|home)/[a-z]", text), path
        assert "\r" not in text, path


def test_the_make_edit_run_has_the_lines_the_adapter_reads():
    _, lines, code = fake_engine.load(os.path.join(TRANSCRIPTS, "make_video", "two_cameras_look_check_fail.txt"))
    text = "\n".join(lines)
    assert code == 0
    assert lines[1] == "==== Talk_take_02"
    order = [text.index(x) for x in ("EVALUATE looking at the recording as it came", "PLAN reading frames and audio...",
                                     "GRADE applying the look", "EDIT 16x9...", "EDIT wrote <BUILD>", "QA checking ",
                                     "QA Talk_take_02_16x9: FAIL  (1 fail, 1 warn)", "DONE Talk_take_02 in 240 s")]
    assert order == sorted(order)
    assert re.search(r"^QA Talk_take_02_16x9\.mp4: FAIL \(read <BUILD>", text, re.M)
    assert lines[-1].startswith("DONE ") and "(log: <BUILD>" in lines[-1]      # a failing check does not fail the job
