"""Local-only regression checks for the approved take calibration and reviewer packets.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from studio.jobs import reflection, studio_review
from studio.jobs.adapters import replay


ENGINES = Path(__file__).resolve().parents[1] / "engines/takeeditor"


def test_suppress_only_persistent_amber_spot():
    original = np.full((1080, 1920, 3), 8, np.uint8)
    region = reflection.crop(original)
    reflection.cv.ellipse(region, (233, 161), (13, 9), 0, 0, 360, (31, 65, 91), -1)
    hit = reflection.detect(region)
    assert hit
    assert reflection.supported([None, hit, None], 1) is None
    point = reflection.supported([hit, hit, hit, None], 1)
    assert abs(point[0] - 233) <= 5 and abs(point[1] - 161) <= 3
    unchanged = original.copy()
    reflection.apply(unchanged, None)
    assert np.array_equal(original, unchanged)
    layer = reflection.overlay(unchanged, point)
    assert layer[161, 233, 3] and layer[161, 233, 2] < 15
    assert np.array_equal(original[:760], unchanged[:760])
    assert not np.any(layer[:, :170, 3])
    assert not reflection.detect(np.full_like(region, 8))
    with pytest.raises(ValueError):
        reflection.apply(unchanged, [0, 0])


def test_take_specific_settings_and_disabled_correction(tmp_path):
    take = tmp_path / "clip.mp4"
    take.write_bytes(b"video")
    reflection.calibrate(take, {"Exposure": 1.05, "Contrast": 60}, [[233, 161]])
    tools = dict(python=sys.executable, depth=str(tmp_path / "depth"), engines=str(ENGINES))
    for flag in (True, False):
        params = dict(take=take.name, out="trial"+str(flag), look="style:dramatic",
                      source="outside", shapes=["16x9"], reflection=flag)
        _, io = replay.run(dict(kind="make_video", params=params, project=str(tmp_path), tools=tools),
                           [(["EDIT 16x9...", "EDIT wrote clip_16x9.mp4 1 MB"], 0)])
        cmd = io.commands[0]
        assert ("--studio-reflection" in cmd) is flag
        fitted = Path(cmd[cmd.index("--look")+1])
        assert json.loads(fitted.read_text())["Exposure"] == 1.05
    take.write_bytes(b"replaced video")
    assert reflection.profile(take) is None


def test_review_packet_source_and_effective_look(tmp_path):
    edit = tmp_path / "edit"
    folder = edit / "review/round_1"
    (folder / "briefs").mkdir(parents=True)
    (tmp_path / "project.json").write_text('{"source":"outside"}')
    (edit / "clip_graded_Dramatic.mp4.json").write_text('{"studio_mask":1,"studio_reflection":"key"}')
    (folder / "facts.json").write_text(json.dumps(dict(video="clip_9x16.mp4", source={},
                                                      look_sliders={"Background Blur": 70})))
    for role in studio_review.ROLES:
        (folder / "briefs" / (role+".md")).write_text("Build it\n## This review\n- Save your reply as a file")
    studio_review.refresh(folder, edit, tmp_path)
    facts = json.loads((folder / "facts.json").read_text())
    assert not facts["source"]["recorded_with_the_teleprompter_on_the_owners_pc"]
    assert facts["look_sliders"]["Background Blur"] == 60
    assert facts["style"] == "Dramatic" and facts["shirt_reflection_corrected"]
    text = (folder / "PASTE_qa.md").read_text()
    assert "Save your reply" not in text and "Build it" not in text
    assert "ship, first_pass or no" in text and "three lines" in text
    studio_review.bind(ENGINES / "review_run.py")



def test_host_profile_read_does_not_load_opencv_or_numpy():
    # On Windows these imports can block behind the host's cancellation pipe reader.
    import subprocess
    code = """
import sys
from studio.jobs.take_profile import profile
assert profile("missing-take.mp4") is None
assert "cv2" not in sys.modules and "numpy" not in sys.modules
"""
    subprocess.run([sys.executable, "-S", "-c", code], cwd=ENGINES.parents[1],
                   timeout=10, check=True)
