"""Offline checks for script, capture and take selection. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path

import pytest

from studio.project.store import Project
from studio.rooms import take_files as files
from studio.rooms.prompter import phrases, follow, previous, delay


def test_words_and_voice():
    rows = phrases("First sentence. Next sentence! Last words. [hidden] // {look up}")
    assert rows == ["First sentence.", "Next sentence!", "Last words. //", "{look up}"]
    assert previous(rows, 2) == 1
    assert previous(rows, 0) == 0
    assert follow(rows, 0, "first sentence") == 1
    assert follow(rows, 1, "an unrelated aside") == 1
    assert delay("//", 150) > delay("word", 150)


def test_versions_and_companions(tmp_path):
    p = Project.create("My story", str(tmp_path))
    files.save_script(p, "The first script.")
    staged, path, _ = files.prepare(p)
    assert path.name == "My_story_take_01.mp4"
    path.write_bytes(b"test take")
    sibling = path.parent / "cam2" / path.name
    sibling.parent.mkdir()
    sibling.write_bytes(b"side")
    profile = path.parent / "voice_profile.json"
    profile.write_text("{}")
    info = dict(seconds=3.5, read_percent=50, source="teleprompter", file=path.name)
    files.register(p, path, staged, info)
    assert files.next_take(p).name.endswith("02.mp4")
    (path.parent / "My_story_take_05_BAD.mp4").write_bytes(b"rejected")
    assert files.next_take(p).name.endswith("06.mp4")
    files.save_script(p, "Second version.")
    assert (tmp_path / "My story/My_story.txt").read_text() == "The first script."
    assert (staged / "script.txt").read_text() == "The first script."
    assert files.next_take(p).stem.removesuffix("_take_01") == files.script_path(p).stem
    p = Project.open(p.folder)
    assert files.read_script(p) == "Second version."
    assert p.chosen_take() == "takes/" + path.name
    assert p.takes()[0]["source"] == "teleprompter"
    assert path.name in (path.parent / "takes_log.csv").read_text()
    assert sibling.read_bytes() == b"side" and profile.read_text() == "{}"
    imported = tmp_path / "clip.mp4"
    imported.write_bytes(b"other")
    rel = p.bring_in(str(imported))
    assert next(t for t in p.takes() if t["file"] == rel)["source"] == "outside"


@pytest.mark.parametrize("offset,length,missing", [(1.02, 2, False), (0, 3, False), (0, 2, True)])
def test_bad_tracks_do_not_promote(tmp_path, monkeypatch, offset, length, missing):
    staged = tmp_path / "stage"
    staged.mkdir()
    source = staged / "capture.mkv"
    source.write_bytes(b"recoverable")
    target = tmp_path / "take.mp4"
    streams = [dict(codec_type="video", start_time=0, duration=2, nb_frames=60)]
    if not missing:
        streams.append(dict(codec_type="audio", start_time=offset, duration=length, nb_frames=100))
    monkeypatch.setattr(files, "run", lambda *args: json.dumps(dict(streams=streams)))
    with pytest.raises(ValueError):
        files.finish(staged, target, {}, ("ffmpeg", "ffprobe"))
    assert not target.exists() and source.read_bytes() == b"recoverable"


def test_capture_collision_keeps_both_files(tmp_path, monkeypatch):
    target = tmp_path / "take.mp4"
    target.write_bytes(b"original")
    staged = tmp_path / "stage"
    staged.mkdir()
    (staged / "capture.mkv").write_bytes(b"source")
    monkeypatch.setattr(files.take_repair, "save", lambda source, movie, *_: movie.write_bytes(b"second"))
    monkeypatch.setattr(files, "validate", lambda *args: dict(seconds=5))
    with pytest.raises(FileExistsError):
        files.finish(staged, target, {}, ("ffmpeg", "ffprobe"))
    assert target.read_bytes() == b"original"
    assert not list(staged.glob("checked-*")) and (staged / "capture.mkv").read_bytes() == b"source"


def test_pending(tmp_path, monkeypatch):
    p = Project.create("Demo", str(tmp_path))
    root = Path(p.folder)
    (root / "Demo.txt").write_bytes(b"external\r\n")
    files.save_script(p, "original")
    assert next((root / "_script_backups").iterdir()).read_bytes() == b"external\r\n"
    staged, target, _ = files.prepare(p)
    (staged / "capture.mkv").write_bytes(b"original media")
    assert files.next_take(p).name == "Demo_take_02.mp4"
    files.save_script(p, "revised")
    assert (root / "Demo.txt").read_text() == "original"
    monkeypatch.setattr(files.take_repair, "save", lambda source, movie, *_: movie.write_bytes(b"checked"))
    monkeypatch.setattr(files, "validate", lambda *args: dict(seconds=3))
    tools = ("ffmpeg", "ffprobe")
    target, info = files.recover(staged, tools)
    with monkeypatch.context() as patch:
        def interrupted():
            raise OSError("simulated index write failure")
        patch.setattr(p, "save", interrupted)
        with pytest.raises(OSError):
            files.register(p, target, staged, info)
    assert target.exists() and not (staged / "indexed.json").exists()
    target, info = files.recover(staged, tools)
    files.register(p, target, staged, info)
    assert (staged / "indexed.json").is_file()
    assert (target.parent / "takes_log.csv").read_text().count(target.name) == 1
    assert (staged / "capture.mkv").read_bytes() == b"original media"
    target.write_bytes(b"other file")
    with pytest.raises(ValueError, match="Another take"):
        files.recover(staged, tools)


def test_long_stem(tmp_path):
    p = Project.create("Demo", str(tmp_path))
    p.data["stem"] = "x" * 40
    files.save_script(p, "first")
    staged, _, _ = files.prepare(p)
    (staged / "capture.mkv").write_bytes(b"partial")
    files.save_script(p, "second")
    assert len(files.script_path(p).stem) == 40
    assert files.script_path(p).stem.endswith("_script_v002")


def test_space_and_tools(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import os
    monkeypatch.setattr(files.shutil, "disk_usage", lambda folder: SimpleNamespace(free=150_000_000))
    assert files.space_ok(tmp_path, 1000)
    assert not files.space_ok(tmp_path, 100_000_000)
    suffix = ".exe" if os.name == "nt" else ""
    exe, probe = [tmp_path / (name + suffix) for name in ("ffmpeg", "ffprobe")]
    exe.touch()
    with pytest.raises(ValueError):
        files.media_tools({"ffmpeg": str(exe)})
    probe.touch()
    assert files.media_tools({"ffmpeg": str(exe)}) == (str(exe), str(probe))
    assert files.media_tools({}, str(tmp_path)) == (str(exe), str(probe))
    with pytest.raises(ValueError):
        files.media_tools({}, str(tmp_path / "missing"))


def test_audio_blocks():
    from PySide6.QtMultimedia import QAudioFormat
    from studio.rooms.capture import AudioBlocks
    fmt = QAudioFormat()
    fmt.setSampleRate(48000)
    fmt.setChannelCount(1)
    fmt.setSampleFormat(QAudioFormat.Int16)
    attempts = []

    def send(buf):
        attempts.append((buf.startTime(), buf.frameCount()))
        return 1 < len(attempts) < 4

    blocks = AudioBlocks(fmt, send)
    blocks.push(bytes(3840))
    blocks.push(bytes(256))
    assert attempts == [(0, 1024), (0, 1024), (21333, 1024)]
    assert not blocks.pending
    blocks.push(bytes(2048))
    with pytest.raises(BufferError):            # it stopped taking sound in the middle of a take
        blocks.push(bytes(200000))
    slow = AudioBlocks(fmt, lambda _: False)
    slow.push(bytes(300000))                    # before the first picture it may take its time
    assert len(slow.pending) == 300000
    with pytest.raises(BufferError):
        slow.push(bytes(1000000))
    taken = iter([False, True])                 # after a wait of 3 seconds only one block goes in at first
    slow = AudioBlocks(fmt, lambda _: next(taken, False))
    slow.push(bytes(200))
    slow.push(bytes(2048))
    slow.push(bytes(300000))
    assert slow.samples == 1024


def test_restarts():
    from studio.rooms.prompter import VoiceCursor
    cursor = VoiceCursor()
    rows = ["A new beginning", "for the film.", "Here we are", "in the garden.", "Another day."]
    assert cursor.update(rows, 3, "A new beginning") == 3
    assert cursor.update(rows, 3, "A new beginning") == 1      # said again, so the words after it come next
    # The approved range is the previous sentence. A repeated current opening
    # is ambiguous with delayed speech recognition, so it does not rewind.
    for _ in range(2):
        assert cursor.update(rows, 3, "Here we are") == 3
    repeated = ["Here we are.", "Here we are.", "Move forward."]
    assert cursor.update(repeated, 1, "Here we are") == 2


def test_bad_journal(tmp_path):
    p = Project.create("Clip", str(tmp_path))
    staged, target, _ = files.prepare(p)
    (staged / "pending.json").write_text("{")
    assert files.next_take(p) == target  # no microphone or camera ever started
    (staged / "capture.mkv").write_bytes(b"partial")
    assert files.next_take(p).name == "Clip_take_02.mp4"
    files.save_script(p, "next words")
    assert files.script_path(p).stem == "Clip_script_v002"


def test_dead_lock(tmp_path, monkeypatch):
    """Exit without destructors only inside a new, synthetic child process."""
    import subprocess
    import sys
    from PySide6.QtCore import QLockFile
    p = Project.create("Clip", str(tmp_path))
    staged, target, _ = files.prepare(p)
    source = staged / "capture.mkv"
    source.write_bytes(b"synthetic partial")
    lock = staged / "capture.lock"
    active = QLockFile(str(lock))
    assert active.tryLock(0)
    try:
        with pytest.raises(ValueError, match="still being finalized"):
            files.recover(staged, ("ffmpeg", "ffprobe"))
    finally:
        active.unlock()
    child = """
import os, sys
from PySide6.QtCore import QLockFile
lock = QLockFile(sys.argv[1])
lock.setStaleLockTime(0)
assert lock.tryLock(0)
os._exit(47)
"""
    result = subprocess.run([sys.executable, "-B", "-c", child, str(lock)], cwd=staged, timeout=12)
    assert result.returncode == 47 and lock.exists()
    monkeypatch.setattr(files.take_repair, "save", lambda source, movie, *_: movie.write_bytes(b"synthetic movie"))
    monkeypatch.setattr(files, "validate", lambda *args: dict(seconds=2))
    file, info = files.recover(staged, ("ffmpeg", "ffprobe"))
    files.register(Project.open(p.folder), file, staged, info)
    assert Project.open(p.folder).chosen_take() == "takes/" + target.name
    assert source.read_bytes() == b"synthetic partial"


def test_primary_framing():
    """Exercise only the actual shot loop. Importing the CLI would start a full edit."""
    import ast
    import numpy as np
    engine = Path(__file__).resolve().parents[1] / "engines/takeeditor/plan_edit.py"
    tree = ast.parse(engine.read_text(encoding="utf-8-sig"))
    loop, = [node for node in tree.body if isinstance(node, ast.For)
             and isinstance(node.iter, ast.Name) and node.iter.id == "shots"
             and any(isinstance(n, ast.Name) and n.id == "faces2" for n in ast.walk(node))]
    code = compile(ast.Module(body=[loop], type_ignores=[]), str(engine), "exec")

    def frame(track):
        shot = dict(cam=1, t0=0, t1=1, size="medium")
        exec(code, dict(shots=[shot], faces=track, fps=30, k_small=2,
                        picture=[10, 0, 630, 360], np=np))
        return shot

    empty = []
    assert frame(empty) == dict(t0=0, t1=1, size="wide", face=[320, 180, 108])
    assert empty == []
    boxes = [dict(f=1, x=10, y=20, w=30, h=40), dict(f=15, x=20, y=30, w=30, h=40)]
    assert frame(boxes) == dict(t0=0, t1=1, size="medium", face=[60, 90, 80])
    # No detection in this shot, but one outside it still supplies the existing nearest box.
    assert frame([dict(boxes[0], f=90)]) == dict(t0=0, t1=1, size="medium", face=[50, 80, 80])
