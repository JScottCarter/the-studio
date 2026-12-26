"""What must never cost a good take. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from studio.project.store import Project
from studio.rooms import take_files

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs FFmpeg")


@pytest.fixture
def project(tmp_path):
    p = Project.create("Demo", str(tmp_path))
    take_files.save_script(p, "Hello there.")
    return p


def record(project, volume=.3, sound_only=False):
    staged, target, _ = take_files.prepare(project, sound_only)
    tone = ["-f", "lavfi", "-i", f"sine=440:r=48000:d=2,volume={volume}"]
    if sound_only:
        args = [*tone, "-c:a", "pcm_s16le", str(staged / "capture.wav")]
    else:
        args = ["-f", "lavfi", "-i", "testsrc=s=160x90:r=30:d=2", *tone, "-c:v", "mpeg4", "-c:a", "flac", str(staged / "capture.mkv")]
    subprocess.run(["ffmpeg", "-v", "error", *args], check=True)
    return staged, target


def save(project, **more):
    staged, target = record(project, **more)
    info = take_files.finish(staged, target, {"read_percent": 100}, ("ffmpeg", "ffprobe"))
    return take_files.register(project, target, staged, info), info


@pytest.mark.parametrize("spoiled", ["take,file\r\n1,Café.mp4\r\n".encode("cp1252"), "take,file\r\n".encode("utf-16"),
                                     b'take,file\r"1,a.mp4\r'])
def test_a_spoiled_list_costs_no_take(project, spoiled):
    folder = Path(project.folder) / "takes"
    folder.mkdir(exist_ok=True)
    (folder / "takes_log.csv").write_bytes(spoiled)
    rel, info = save(project)
    assert project.takes()[0]["file"] == rel and not list(take_files.unfinished_captures(project.folder))


def test_a_list_that_is_open_in_excel(project, monkeypatch):
    save(project)
    real = take_files.atomic.write_bytes
    monkeypatch.setattr(take_files.atomic, "write_bytes", lambda path, data, *a: (_ for _ in ()).throw(PermissionError("open"))
                        if Path(path).suffix == ".csv" else real(path, data, *a))
    rel, info = save(project)
    assert len(project.takes()) == 2 and "takes_log.csv" in info["log_problem"]
    take_files.mark_bad(project, rel, True)
    assert project.takes()[1]["flag"] == "BAD"


def test_a_mark_keeps_other_columns(project):
    rel, _ = save(project)
    log = Path(project.folder) / "takes/takes_log.csv"
    log.write_bytes(b"take,file,saved_at,note,flag\r\n1,Demo_take_01.mp4,now,best one,\r\n")
    take_files.mark_bad(project, rel, True)
    assert "best one" in log.read_text() and "BAD" in log.read_text()
    take_files.mark_bad(project, rel, False)
    assert "best one" in log.read_text() and "BAD" not in log.read_text()


def test_the_mark_wins_over_the_name(project):
    rel, _ = save(project)
    old = Path(project.path(rel))
    old.rename(old.with_name("Demo_take_01_BAD.mp4"))
    project.refresh()
    take, = project.takes()
    assert take["flag"] == "BAD"
    take_files.mark_bad(project, take["file"], False)
    project.refresh()
    assert project.takes()[0]["flag"] == ""


def test_a_refused_take_leaves_no_copies(project):
    staged, target = record(project, volume=0)
    for _ in range(2):
        with pytest.raises(ValueError, match="No audible"):
            take_files.finish(staged, target, {"read_percent": 0}, ("ffmpeg", "ffprobe"))
    assert not list(staged.glob("checked-*")) and (staged / "capture.mkv").is_file() and not target.exists()


def test_without_a_clock_the_take_still_gets_sound_that_every_player_knows(project):
    rel, _ = save(project)
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                          project.path(rel)], capture_output=True, text=True).stdout
    assert out.strip() == "aac"


def test_recovery_keeps_why_it_ended_and_an_empty_sound_file_is_no_recording(project):
    staged, _ = record(project)
    (staged / "prompt.json").write_text(json.dumps({"ended_early": "The disk is nearly full.", "read_percent": 5}))
    _, info = take_files.recover(staged, ("ffmpeg", "ffprobe"))
    assert info["ended_early"] == "The disk is nearly full."
    empty, target, _ = take_files.prepare(project, True)
    (empty / "capture.wav").write_bytes(bytes(44))
    assert take_files.captured(empty) is None


def test_a_wrong_length_of_the_last_block_adds_no_sound(monkeypatch):
    """Qt writes 1.024 s for a block of 1024 samples. FFmpeg 6 corrects that while reading, FFmpeg 9 passes it on."""
    from studio.rooms import take_repair
    rows = ["packet|stream_index=1|pts_time=%.3f|dts_time=%.3f|duration_time=1.024000" % (i * 1024 / 48000, i * 1024 / 48000)
            for i in range(200)]
    rows += ["packet|stream_index=0|pts_time=0.0|dts_time=0.0|duration_time=0.033",
             "stream|index=0|codec_name=h264|codec_type=video",
             "stream|index=1|codec_name=flac|codec_type=audio|sample_rate=48000|channels=1", "format|start_time=0.0"]
    monkeypatch.setattr(take_repair, "_run", lambda *a, **k: "\n".join(rows).encode())
    assert abs(take_repair.probe("x", ("ffmpeg", "ffprobe"))[1] - 200 * 1024) < 100
