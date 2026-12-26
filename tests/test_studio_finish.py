"""Isolated caption, depth and driver checks. No video or model is launched.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from studio.jobs import caption_repair, soft_depth, studio_edit


def fixture(root):
    work = root / "_build/take"
    work.mkdir(parents=True)
    tokens = "Keep the speaker sharp keep the speaker sharp and clear.".split()
    times = [0, .4, .8, 1.2, 1.2, 1.2, 1.2, 1.2, 1.7, 2]
    words = [dict(w=t, t0=x, t1=x + (.05 if 4 <= k < 7 else .35))
             for k, (t, x) in enumerate(zip(tokens, times))]
    (work / "words.json").write_text(json.dumps(dict(words=words, start=0, end=3)))
    (root / "take_transcript.txt").write_text(" ".join(tokens))
    (root / "take.srt").write_text("1\n00:00:00,000 --> 00:00:01,160\nKeep the speaker sharp keep\n\n"
                                   "2\n00:00:01,200 --> 00:00:01,400\nthe speaker\n\n"
                                   "3\n00:00:01,200 --> 00:00:02,600\nsharp and clear.\n")
    return work


def test_protect_spoken_repetition_and_custom_text(tmp_path):
    work = fixture(tmp_path)
    words = json.loads((work / "words.json").read_text())["words"]
    assert list(caption_repair.echoes(words)) == [(4, 8)]
    for i, w in enumerate(words):
        w.update(t0=i*.4, t1=i*.4+.35)
    assert not list(caption_repair.echoes(words))
    (tmp_path / "take_transcript.txt").write_text("Owner's revision")
    assert not caption_repair.repair(tmp_path, "take", {})
    assert (tmp_path / "take_transcript.txt").read_text() == "Owner's revision"


def test_driver_repairs_before_both_shapes_and_uses_saved_focus(tmp_path, monkeypatch):
    cv = pytest.importorskip("cv2")
    import numpy as np
    driver = Path(__file__).resolve().parents[1] / "engines/takeeditor/make_edit.py"
    take = tmp_path / "take.mp4"
    take.touch()
    out = tmp_path / "scratch"
    work = fixture(out)
    (work / "face.json").write_text("[]")
    (work / "focus.json").write_text('{"focus":[80]}')
    (out / "take_edit.json").write_text(json.dumps(dict(fps=30, shots=[dict(t0=0, t1=3)])))
    raw = tmp_path / "take_depth"
    raw.mkdir()
    frame = np.zeros((48, 64), np.uint8)
    frame[:, 32:] = 255
    cv.imencode(".png", frame)[1].tofile(raw / "00001.png")
    monkeypatch.setenv("TELEPROMPTER_DEPTH", str(tmp_path))
    monkeypatch.setenv("TELEPROMPTER_BLENDER", sys.executable)
    monkeypatch.setattr(sys, "argv", [str(driver), str(take), "--out", str(out), "--no-watch",
                                      "--look", "cinematic_D", "--no-check"])
    commands = []
    grade_input = tmp_path / "timeline" / take.name
    verified = []

    def prepare(source, root, rate, blur, run, cmd, env):
        assert Path(source) == take and rate == 30 and blur
        return str(grade_input), str(raw), (30, 90)

    def verify(path, clock):
        assert clock == (30, 90)
        verified.append(Path(path))

    def fake(cmd, **kwargs):
        name = next(Path(x).name for x in cmd if x.endswith(".py"))
        commands.append(name)
        if name == "grade_take.py":
            assert str(grade_input) == cmd[cmd.index("--take")+1]
            assert "--focus" not in cmd
            assert "Background Blur=60" in cmd[cmd.index("--tweak")+1]
            masks = Path(cmd[cmd.index("--depth")+1])
            assert masks != raw and masks == soft_depth.prepare(raw, [80])
            data = cv.imdecode(np.fromfile(masks / "00001.png", np.uint8), 0)
            assert data[20, 0] == 20 and data[20, -1] == 250
            assert 20 < data[20, 32] < 250
            (out / "take_graded.mp4").touch()
        if name == "edit_take.py":
            assert str(take) == cmd[cmd.index("--take")+1]
            assert (out / "take_transcript.txt").read_text().strip() == "Keep the speaker sharp and clear."
            assert (out / "take.srt").read_text().count("-->") == 1
            assert len(json.loads((work / "words.json").read_text())["words"]) == 6
        return SimpleNamespace(stdout=[], wait=lambda: 0)

    monkeypatch.setattr(subprocess, "Popen", fake)
    monkeypatch.setattr(studio_edit, "grade_timing", SimpleNamespace(prepare=prepare, verify=verify))
    studio_edit.run(driver, studio_edit.Hooks(sys.executable), sys.argv[1:])
    assert verified == [grade_input, out / "take_graded_cinematic_D.mp4"]
    assert commands == ["plan_edit.py", "grade_take.py", "edit_take.py", "edit_take.py"]
    assert not caption_repair.repair(out, "take", {})
    assert not soft_depth.sliders({"Background Blur": 0})
    assert not (tmp_path / "take_depth_head").exists()
