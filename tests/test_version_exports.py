"""Generated clips only. No recording, external media or provider. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from studio.jobs.adapters import replay
from studio.project import finished, states, versions
from studio.project.store import Project, ProjectError


def tools():
    ff, probe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ff or not probe:
        pytest.skip("Need local FFmpeg and ffprobe")
    return ff, probe


def run(*args):
    return subprocess.run(list(args), capture_output=True, stdin=subprocess.DEVNULL, check=True,
                          timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout


def create(root):
    ff, _ = tools()
    p = Project.create("Sam's talk", str(root))
    sample = Path(p.path("takes/Sample_take_01.mp4"))
    sample.parent.mkdir(exist_ok=True)
    run(ff, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=480x270:r=25:d=4",
        "-f", "lavfi", "-i", "sine=frequency=410:duration=4", "-c:v", "libx264", "-threads", "2",
        "-c:a", "aac", "-pix_fmt", "yuv420p", str(sample))
    p.refresh()
    for n in (5, 6, 7, 8):
        name = f"edit_v{n:03}"
        directory = Path(p.path(name))
        directory.mkdir()
        if n == 6:
            p.record_edit(name, "stopped", "cancelled", "takes/" + sample.name, {})
            continue
        video = directory / (sample.stem + "_16x9.mp4")
        shutil.copyfile(sample, video)
        video.with_suffix(".srt").write_text(
            "1\n00:00:00,000 --> 00:00:01,800\nVersion " + str(n)
            + "\n\n2\n00:00:02,200 --> 00:00:03,900\nSame caption\n", encoding="utf8")
        (directory / (video.stem + "_QA.json")).write_text('{"fails":0,"warns":0,"results":[]}')
        (directory / "_build").mkdir()
        (directory / "_build" / (video.stem + "_segs.json")).write_text('{"segs":[["take", 0, 4]],"fps":25}')
        (directory / "review_fixes.json").write_text(json.dumps({"polish": {"gaps": 7 if n == 8 else 4}}))
        options = {"look": "style:dramatic", "shapes": ["16x9"]}
        if n == 8:
            options["review_selection"] = {"round": "edit_v007/review/round_1", "selected": [0, 1]}
        p.record_edit(name, f"job-{n}", "done", "takes/" + sample.name, options)
    p.add_review("edit_v007", "edit_v007/review/round_1", {"findings": 7})
    return p


def test_numbers_and_history(tmp_path):
    p = create(tmp_path)
    assert versions.label("edit_v008") == "Version 8" and versions.tag("edit_v008") == "V008"
    assert versions.label("edit_v1001") == "Version 1001" and versions.label("legacy") == "legacy"
    assert versions.previous(p, p.edit("edit_v007"), "16x9")["folder"] == "edit_v005"
    assert [e["folder"] for e in versions.playable(p, "16x9")] == ["edit_v008", "edit_v007", "edit_v005"]
    msg = versions.summary(p, p.kept(), "16x9")
    for part in ("review of Version 7", "Compared with Version 7", "from 4 to 7 dB", "1 of 2 captions", "Same cut timing"):
        assert part in msg
    assert "Version 7 · round 1" in versions.review_history(p, p.kept())
    assert "No AI review saved" in versions.review_history(p, p.kept())
    Path(p.path("edit_v008/review_fixes.json")).write_text("invalid")
    assert "from 4 to 7" not in versions.summary(p, p.kept(), "16x9")


def test_framing_line_breaks_and_missing_subtitles(tmp_path):
    p = create(tmp_path)
    for n in (7, 8):
        edit = p.edit(f"edit_v00{n}")
        clip = Path(p.path(edit["videos"]["16x9"]["file"]))
        srt = clip.with_suffix(".srt")
        srt.write_text(srt.read_text().replace(f"Version {n}", "first\nline" if n == 7 else "first line"))
        timeline = clip.parent / "_build" / (clip.stem + "_segs.json")
        shot = dict(size="wide", scale=1.0, cx=200, cy=150, W=480, H=270, graded=f"v{n}.mp4")
        timeline.write_text(json.dumps(dict(segs=[["take", 0, 4]], parts=[shot])))
    msg = versions.summary(p, edit, "16x9")
    assert "changed timing or line breaks" in msg and "Same framing." in msg
    shot["scale"] = 1.5
    timeline.write_text(json.dumps(dict(segs=[["take", 0, 4]], parts=[shot])))
    assert "Shot framing changed." in versions.summary(p, edit, "16x9")
    srt.unlink()
    with pytest.raises(ProjectError):
        finished.this_is_the_one(p, "16x9", mode="burned", tools=tools())
    entry = finished.this_is_the_one(p, "16x9")
    assert entry["caption_mode"] == "none" and not entry["captions"]


def test_exports_preserve_audio_caption_content_and_original(tmp_path):
    p = create(tmp_path)
    ff, probe = tools()
    original = Path(p.path(p.kept()["videos"]["16x9"]["file"]))
    before = original.read_bytes()
    srt = original.with_suffix(".srt").read_bytes()

    def data(file, stream):
        return run(ff, "-v", "error", "-i", str(file), "-map", "0:" + stream, "-c", "copy", "-f", "data", "-")

    def frame(file):
        return run(ff, "-v", "error", "-ss", "1", "-i", str(file), "-frames:v", "1",
                   "-pix_fmt", "gray", "-f", "rawvideo", "-")

    audio = data(original, "a")
    for mode in ("separate", "embedded", "burned"):
        entry = finished.this_is_the_one(p, "16x9", mode=mode, tools=(ff, probe))
        output = Path(p.path(entry["file"]))
        assert output.name == "YouTube - Sam's talk - V008.mp4"
        assert states.finished_status(p.folder, p.data, "16x9") == "ready"
        assert data(output, "a") == audio and audio
        streams = json.loads(run(probe, "-v", "error", "-show_streams", "-of", "json", str(output)))["streams"]
        assert [s["codec_name"] for s in streams if s["codec_type"] == "subtitle"] == (["mov_text"] if mode == "embedded" else [])
        if mode == "separate":
            assert entry["captions"] == entry["file"][:-4] + ".srt"
            assert output.read_bytes() == before and output.with_suffix(".srt").read_bytes() == srt
        else:
            assert not entry["captions"] and not output.with_suffix(".srt").exists()
            if mode == "embedded":
                assert data(output, "v") == data(original, "v")
                captions = run(ff, "-v", "error", "-i", str(output), "-map", "0:s", "-f", "srt", "-")
                assert b"Version 8" in captions and b"Same caption" in captions
            else:
                assert max(frame(original)) < 15 and max(frame(output)) > 170
    assert original.read_bytes() == before and original.with_suffix(".srt").read_bytes() == srt
    assert len(list(Path(p.path("finished/_previous")).glob("*.mp4"))) == 2
    assert Project.open(p.folder).data["finished"]["16x9"]["caption_mode"] == "burned"


def test_failed_export_and_stale_selection(tmp_path, monkeypatch):
    p = create(tmp_path)
    previous = finished.this_is_the_one(p, "16x9")
    before = {Path(p.path(previous[k])): Path(p.path(previous[k])).read_bytes() for k in ("file", "captions")}
    with pytest.raises(ProjectError):
        finished.this_is_the_one(p, "16x9", expected="edit_v007")
    with pytest.raises(ValueError):
        finished.this_is_the_one(p, "16x9", mode="embedded", tools=("missing-test-encoder.exe", "invalid"))
    assert not Path(p.path("finished/_previous")).exists()
    p.keep("edit_v007")
    assert states.finished_status(p.folder, p.data, "16x9") == "out_of_date"

    def failed():
        raise OSError("simulated full disk")
    monkeypatch.setattr(p, "save", failed)
    with pytest.raises(OSError, match="full disk"):
        finished.this_is_the_one(p, "16x9")
    assert p.data["finished"]["16x9"] == previous
    assert all(file.read_bytes() == content for file, content in before.items())
    assert finished.videos_in_finished(p) == [Path(previous["file"]).name]


def test_consent_target(tmp_path):
    spec = dict(kind="review", project=str(tmp_path),
                params=dict(edit="edit_v008", shape="16x9", take="Sample_take_01"),
                ai=dict(provider="test", relay_url="http://127.0.0.1:1"))
    lines = ["REVIEW will send to test: 1 reviewer(s), about 100 tokens", ("REVIEW nothing sent", "err")]
    out, io = replay.run(spec, [(lines, 1)], answers=["no"])
    assert len(io.commands) == 1 and "--yes" not in io.commands[0]
    assert io.commands[0][-4:] == ["--take", "Sample_take_01", "--shape", "16x9"]
    assert io.questions[0]["default"] == "no" and "Version 8 (wide)" in io.questions[0]["title"]
    assert not io.chats and out[-1] == "DONE"


def test_export_stops_on_request_and_on_its_time_limit(tmp_path):
    """Note 23, fault 7: an export that hangs must end by Stop or by the clock, with a plain sentence."""
    import sys, threading, time
    from studio.project import caption_export
    sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
    began = time.monotonic()
    with pytest.raises(ValueError, match="did not finish"):
        caption_export._run(sleeper, tmp_path, limit=0.3)
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    with pytest.raises(caption_export.Stopped, match="earlier files are unchanged"):
        caption_export._run(sleeper, tmp_path, cancel, limit=60)
    assert time.monotonic() - began < 20
    note = tmp_path / "progress.txt"
    assert caption_export._done_seconds(note) is None
    note.write_text("frame=10\nout_time_us=1500000\nprogress=continue\nframe=20\nout_time_us=3000000\nprogress=continue\n")
    assert caption_export._done_seconds(note) == 3.0


def test_a_stopped_export_installs_nothing_and_progress_is_reported(tmp_path):
    import threading
    from studio.project import caption_export
    p = create(tmp_path)
    before = finished.this_is_the_one(p, "16x9")
    listing = sorted(x.name for x in Path(p.path("finished")).iterdir())
    cancel = threading.Event(); cancel.set()
    for mode in (None, "embedded", "burned"):
        with pytest.raises(caption_export.Stopped):
            finished.this_is_the_one(p, "16x9", mode=mode, tools=tools(), cancel=cancel)
    assert p.data["finished"]["16x9"] == before
    assert sorted(x.name for x in Path(p.path("finished")).iterdir()) == listing      # no staging folder left behind
    seen = []
    entry = finished.this_is_the_one(p, "16x9", mode="burned", tools=tools(), cancel=threading.Event(), on_progress=seen.append)
    assert entry["caption_mode"] == "burned" and all(0 <= x <= 1 for x in seen)
    assert not [x for x in Path(p.path("finished")).iterdir() if x.name == caption_export.PROGRESS_FILE]


def test_the_export_window_has_a_stop_button_that_ends_the_work():
    """Window tests run in their own process (as test_version_window does): one Qt application each."""
    import os, sys
    child = r"""
import time
from PySide6.QtWidgets import QApplication, QPushButton
from studio.project import caption_export
from studio.rooms import version_export
app = QApplication([])
def wait(seconds):                 # QTest.qWait keeps Python's lock, so the working thread could not report
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents(); time.sleep(0.01)
def task(cancel, on_progress):
    on_progress(0.5)
    if not cancel.wait(20): return "finished without a stop"
    raise caption_export.Stopped()
dialog = version_export.Export(None, task, "edit_v008")
button = dialog.findChild(QPushButton, "stop_export")
assert button is not None and button.isEnabled()
dialog.worker.start()
wait(0.5)
assert dialog.bar.maximum() == 100 and dialog.bar.value() == 50, (dialog.bar.maximum(), dialog.bar.value())
button.click()
for _ in range(100):
    if dialog.worker.isFinished() and dialog.problem: break
    wait(0.05)
assert dialog.entry is None and "Export stopped" in dialog.problem and not button.isEnabled(), dialog.problem
print("stopped")
"""
    root = str(Path(__file__).resolve().parents[1])
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=root)
    proc = subprocess.run([sys.executable, "-B", "-c", child], cwd=root, env=env, capture_output=True, text=True,
                          timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert proc.returncode == 0 and "stopped" in proc.stdout, proc.stderr[-800:]


def test_moved_sliders_are_named(tmp_path):
    p = create(tmp_path)
    for n, contrast in ((7, 5), (8, 9)):
        p.edit(f"edit_v00{n}")["options"].update(look="saved:Mine", look_settings={"Contrast": contrast})
    edit = p.edit("edit_v008")
    assert "Picture sliders changed." in versions.summary(p, edit, "16x9")
    edit["options"].update(look="saved:Yours")
    said = versions.summary(p, edit, "16x9")
    assert "Picture style Mine → Yours." in said and "sliders" not in said
