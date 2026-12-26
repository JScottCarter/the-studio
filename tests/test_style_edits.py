"""Regression checks for style-only edits and machine-specific estimates.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
from pathlib import Path

import pytest

from studio.jobs import analysis_cache as reuse, timings, looks
from studio.jobs.adapters import replay
from studio.rooms.base import look_words, picture_styles


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf8")


def setup_edit(root):
    params = dict(take="takes/speech_take_01.mp4", source="outside", shapes=["16x9"],
                  look="office", out="edit_v001")
    take = root / params["take"]
    put(take, "take")
    put(root / "speech.txt", "script")
    edit = root / params["out"]
    work = edit / "_build" / take.stem
    put(root / "project.json", dict(kept_edit=edit.name, edits=[
        dict(folder=edit.name, job="earlier", status="done")]))
    put(root / "jobs/earlier/job.json", dict(params=params, kind="make_video", status="done", tools={"cache":"pc"}))
    put(root / "jobs/earlier/analysis_inputs.json", reuse.inputs(take))
    put(work / "source" / (take.stem + "_QA.json"), dict(results=[["PASS", "ok"]]))
    put(work / "words.json", dict(version=2, words=["speech"]))
    put(work / "face.json", [])
    put(work / "plan_written.json", dict(asked="[]", sha="original"))
    put(edit / (take.stem + ".srt"), "caption")
    put(edit / (take.stem + "_edit.json"), dict(take=str(take), start=0, end=60, cuts=[[4, 5]],
        shots=[dict(t0=0, t1=4, face=[1, 2, 3], size="medium")]))
    return take, dict(params, look="style:dramatic", out="edit_v002")


def test_new_folder_preserves_cuts_and_independent_captions(tmp_path):
    take, params = setup_edit(tmp_path)
    assert reuse.seed(tmp_path, params, reuse.inputs(take)) == "edit_v001"
    plan = reuse.read(tmp_path / "edit_v002" / (take.stem + "_edit.json"))
    assert plan["cuts"] == [[4, 5]]
    assert Path(plan["words"]).is_relative_to(tmp_path / "edit_v002")
    Path(plan["srt"]).write_text("updated", encoding="utf8")
    assert reuse.read(tmp_path / "edit_v001" / (take.stem + ".srt")) == "caption"
    assert not reuse.seed(tmp_path, params, reuse.inputs(take))


@pytest.mark.parametrize("change", ["script", "input", "corrupt", "second_camera", "cancelled", "detector", "missing_signature"])
def test_unsafe_reuse_falls_back_to_fresh_analysis(tmp_path, change):
    take, params = setup_edit(tmp_path)
    saved = tmp_path / "jobs/earlier/analysis_inputs.json"
    if change == "missing_signature": saved.unlink()
    if change == "detector": put(saved, dict(reuse.inputs(take), detector="other"))
    if change == "script": put(tmp_path / "speech.txt", "new script")
    if change == "input": put(take, "another recording")
    if change == "corrupt": (tmp_path / "edit_v001/speech_take_01_edit.json").write_text("{")
    if change == "second_camera": put(take.parent / "cam2" / take.name, "camera")
    if change == "cancelled": put(tmp_path / "jobs/earlier/job.json", dict(status="cancelled"))
    assert not reuse.seed(tmp_path, params, reuse.inputs(take))
    assert not (tmp_path / "edit_v002").exists()


def test_styles_and_machine_timing(tmp_path):
    take, params = setup_edit(tmp_path)
    options = dict(picture_styles())
    assert options["cinematic_D"] == look_words("cinematic_D") == "Soft cinematic" != options["style:cinematic"]
    for style in ("Cinematic", "Natural", "Dramatic", "Beauty", "Even"):
        assert options["style:" + style.lower()] == style
    assert options["none"] == "None" and "office" in options
    events = tmp_path / "jobs/earlier/events.log"
    events.write_text("2026-12-19T14:46:49.404 < SUB 0/0 applying the look 'office' to the 118 s of the take uses\n"
                      "2026-12-19T14:52:29.371 < STEP 4/7 Making the wide video\n")
    job = dict(project=str(tmp_path), params=params, tools=dict(cache="pc"))
    assert 172 < timings.previous_grade(job) < 174
    job["tools"]["cache"] = "other"
    assert timings.previous_grade(job) is None


def test_slow_steps_do_not_freeze_at_the_time_of_future_steps():
    now = [0]
    clock = timings.Clock("make_video", minutes=1, history={"steps":{}}, now=lambda: now[0])
    clock.start("render_16x9", ["check_16x9"])
    assert clock.left() == 60
    now[0] = 46
    assert clock.left() == -1
    now[0] = 400
    assert clock.left() == -1
    clock.start("check_16x9", [])
    assert clock.left() == 15


def test_depth_follows_measured_throughput_and_grade_starts_a_new_clock():
    now = [0]
    clock = timings.Clock("make_video", minutes=1, history={"steps":{
        "make_video/grade":{"per_minute":180}}}, now=lambda:now[0])
    clock.start("depth", ["grade"])
    assert clock.left() == -1
    clock.progress(10, 100)
    now[0] = 20
    clock.progress(20, 100)
    assert clock.left() == 340
    now[0] = 60
    clock.progress(30, 100)
    assert clock.left() > 340
    clock.start("grade", [])
    assert clock.left() == 180


def test_same_look_can_reuse_analysis_in_a_new_folder(tmp_path):
    take, params = setup_edit(tmp_path)
    params["look"] = "office"
    assert reuse.seed(tmp_path, params, reuse.inputs(take)) == "edit_v001"


def test_real_adapter_splits_depth_and_grade_and_uses_preview_fit(tmp_path):
    take, params = setup_edit(tmp_path)
    tools = dict(cache=str(tmp_path / "cache"), engines=str(Path(__file__).resolve().parents[1] / "engines/takeeditor"))
    fit = looks.fitted_file(take, params["look"], tools)
    put(fit, {"Contrast": 60})
    lines = ["EVALUATE good sound", "PLAN 1 shots, 60 s", "DEPTH 8 / 3525  1 fps",
             "GRADE applying the look 'Dramatic' to the 60 s of the take (about 4 min)...",
             "EDIT 16x9...", "EDIT wrote video_16x9.mp4 1 MB", "QA checking video_16x9.mp4..."]
    output, io = replay.run(dict(kind="make_video", params=params, tools=tools, project=str(tmp_path)), [(lines, 0)])
    assert str(fit) in io.commands[0]
    assert "STEP 3/6 Mapping background depth" in output
    assert "STEP 4/6 Applying the picture style" in output
    assert not any("about 4 min" in line for line in output)
    assert output[-1] == "DONE"

def test_portrait_changes_reuse_analysis_after_transient_folder_lock(tmp_path, monkeypatch):
    take, params = setup_edit(tmp_path)
    rename = Path.rename
    attempts = []

    def locked_once(src, dest):
        attempts.append(dest)
        if len(attempts) == 1:
            raise PermissionError("sync in progress")
        return rename(src, dest)

    monkeypatch.setattr(Path, "rename", locked_once)
    params.update(beauty=20, custom={"Exposure": -5})
    assert reuse.seed(tmp_path, params, reuse.inputs(take)) == "edit_v001"
    assert len(attempts) == 2


def test_creative_looks_preserve_neutral_fit_and_legacy_labels():
    from studio.jobs import styles
    neutral = {"Temperature": 6500, "Exposure": 1.11, "Tint": 4}
    outputs = [styles.recipe(neutral, name) for name in styles.RECIPES]
    assert len({json.dumps(r, sort_keys=True) for r in outputs}) == 10
    assert all(r["Tint"] == 4 for r in outputs)
    assert styles.recipe(neutral, "Dramatic")["Exposure"] == .55
    assert styles.recipe(neutral, "Monochrome")["Saturation"] == -100
    custom = styles.recipe(neutral, "Custom", {"Exposure": -36, "Background Blur": 0})
    assert custom["Exposure"] == .75 and custom["Background Blur"] == 0
    assert neutral == {"Temperature": 6500, "Exposure": 1.11, "Tint": 4}
    assert set(styles.STYLES) <= set(dict(picture_styles()).values())


def test_portrait_follows_face_preserves_edges_and_skips_missing_frames():
    from studio.jobs import portrait
    import numpy as np
    track = [dict(f=1, x=20, y=10, w=40, h=60), dict(f=11, x=30, y=10, w=40, h=60)]
    assert portrait.box(track, 6, 30, 1920) == (50, 20, 80, 120)
    assert portrait.box(track, 40, 30, 960) is None
    assert portrait.box([], 1, 30, 960) is None
    image = np.full((120, 120, 3), [166, 189, 221], dtype=np.uint8)
    original = image.copy()
    rect = (15, 10, 80, 100)
    portrait.adjust(image, rect, 0, False)
    portrait.adjust(image, None, 100, True)
    assert np.array_equal(original, image)
    portrait.adjust(image, rect, 20, False)
    assert image[40, 55, 1] < original[40, 55, 1]
    assert np.array_equal(image[:, :16], original[:, :16])
    assert np.array_equal(image[108:], original[108:])
    glow = original.copy()
    portrait.adjust(glow, rect, 0, True)
    assert glow[40, 55, 1] > original[40, 55, 1]


@pytest.mark.parametrize("name", ["Dramatic", "Glamour", "Custom", "Documentary"])
def test_render_uses_same_neutral_fit_as_stills(tmp_path, name):
    from studio.jobs import styles
    take, params = setup_edit(tmp_path)
    params.update(look="style:" + name.lower(), beauty=20, custom={"Contrast": 27})
    tools = dict(cache=str(tmp_path / "cache"), engines=str(Path(__file__).resolve().parents[1] / "engines/takeeditor"),
                 python="python", depth=str(tmp_path / "depth"))
    neutral = {"Temperature": 6500, "Exposure": 1.11, "Contrast": 15}
    put(looks.fitted_file(take, "style:natural", tools), neutral)
    _, io = replay.run(dict(kind="make_video", params=params, tools=tools, project=str(tmp_path)),
                       [(["EDIT 16x9...", "EDIT wrote video_16x9.mp4 1 MB"], 0)])
    cmd = io.commands[0]
    assert ("--studio-fill" in cmd) == (name == "Dramatic")
    assert cmd[-3:] == ["--studio-portrait", "20", str(int(name == "Glamour"))]
    assert reuse.read(Path(cmd[cmd.index("--look")+1])) == styles.recipe(neutral, name, params["custom"])


def test_portrait_progress_is_separate_from_plan_and_grade(tmp_path):
    take, params = setup_edit(tmp_path)
    lines = ["EVALUATE good sound", "PLAN 1 shots, 60 s",
             "FOCUS Applying portrait adjustments 100 / 3525",
             "FOCUS Applying portrait adjustments 200 / 3525",
             "GRADE applying the look 'Dramatic' to the 60 s of the take",
             "EDIT 16x9...", "EDIT wrote video_16x9.mp4 1 MB"]
    output, io = replay.run(dict(kind="make_video", params=params, project=str(tmp_path)), [(lines, 0)])
    assert "STEP 3/6 Adjusting the face" in output
    assert any(line.startswith("SUB 200/3525 ") for line in output)
    assert "STEP 4/6 Applying the picture style" in output



def test_dramatic_fill_protects_forehead_highlights_and_background():
    import numpy as np
    from studio.jobs import portrait
    frame = np.full((120, 120, 3), [55, 77, 95], dtype=np.uint8)
    frame[45:55, 45:55] = 5
    frame[55:65, 65:75] = 195
    before = frame.copy()
    portrait.adjust(frame, (10, 10, 100, 100), 0, False, fill=True)
    assert np.all(frame[50, 60] > before[50, 60])
    assert np.array_equal(frame[:28], before[:28])
    assert np.array_equal(frame[:, :10], before[:, :10])
    assert np.array_equal(frame[50, 50], before[50, 50])
    assert np.array_equal(frame[60, 70], before[60, 70])
