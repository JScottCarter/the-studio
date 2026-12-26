"""SPDX-License-Identifier: GPL-3.0-or-later

Blender is never run here. "Blender" is a two-line script that prints a version line."""
import os
import shutil
import subprocess
import tempfile

import pytest

from studio.setup import tools


def _folder():
    return tempfile.mkdtemp(prefix="tools_", dir=os.environ.get("STUDIO_TEST_TMP"))


def _stand_in(folder, line, name="blender_stand_in"):
    """A tiny program that prints `line` when started with --version."""
    os.makedirs(folder, exist_ok=True)
    if os.name == "nt":
        path = os.path.join(folder, name + ".cmd")
        with open(path, "w", encoding="ascii", newline="\r\n") as fh: fh.write("@echo off\necho %s\n" % line)
    else:
        path = os.path.join(folder, name)
        with open(path, "w", encoding="ascii", newline="\n") as fh: fh.write("#!/bin/sh\necho '%s'\n" % line)
        os.chmod(path, 0o755)
    return path


def _file(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh: fh.write(data)
    return path


def test_the_version_line_is_read():
    assert tools.parse_version("Blender 5.2.3 LTS\n\tbuild date: 2026-10-21\n") == "5.2.3"
    assert tools.parse_version("Blender 5.2 LTS") == "5.2.0"
    assert tools.parse_version("Color management: ...\nBlender 4.5.1\n") == "4.5.1"
    assert tools.parse_version("hello") == "" and tools.parse_version("") == ""
    assert tools.series_ok("5.2.3") and tools.series_ok("5.2.0") and not tools.series_ok("5.20.1") and not tools.series_ok("5.1.9")


def test_a_blender_chosen_in_settings_is_started_once_and_used():
    d = _folder()
    try:
        program = _stand_in(d, "Blender 5.2.3 LTS")
        found = tools.find_blender(program, os.path.join(d, "none", "blender.exe"))
        assert (found.path, found.version, found.where, found.problems) == (program, "5.2.3", "settings", [])
        ran = []
        again = tools.find_blender(program, None, runner=lambda p: ran.append(p) or "Blender 9.9.9")
        assert again.version == "5.2.3" and ran == []                      # remembered: not started a second time
    finally: shutil.rmtree(d, ignore_errors=True)


@pytest.mark.parametrize("system, folder, binary", [
    ("windows", "", "blender.exe"),
    ("mac", "", "Blender.app/Contents/MacOS/Blender"),
    ("mac", "Blender.app", "Blender.app/Contents/MacOS/Blender"),
    ("other", "", "blender"),
])
def test_settings_may_name_the_folder_the_program_is_in(system, folder, binary):
    d = _folder()
    try:
        program = _file(os.path.join(d, *binary.split("/")))
        chosen = os.path.join(d, folder) if folder else d
        found = tools.find_blender(chosen, None, system=system, runner=lambda p: "Blender 5.2.4")
        assert found.path == program and found.where == "settings"
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_wrong_version_in_settings_is_said_and_the_downloaded_one_is_used():
    d = _folder()
    try:
        old = _stand_in(os.path.join(d, "old"), "Blender 5.1.2")
        ours = _file(os.path.join(d, "runtime", "blender.exe"))
        found = tools.find_blender(old, ours, runner=lambda p: "Blender 5.1.2" if p == old else "Blender 5.2.3 LTS")
        assert found.path == ours and found.where == "downloaded" and found.version == "5.2.3"
        assert found.problems == ["The Blender chosen in Settings is version 5.1.2. The Studio needs Blender 5.2.",
                                  "The Blender the Studio downloaded is being used instead."]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_wrong_version_read_from_a_real_stand_in_program():
    d = _folder()
    try:
        old = _stand_in(d, "Blender 4.5.1 LTS", "old_blender")
        found = tools.find_blender(old, None)
        assert found.path is None
        assert found.problems == ["The Blender chosen in Settings is version 4.5.1. The Studio needs Blender 5.2.",
                                  "Blender 5.2 has not been downloaded yet."]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_program_that_is_not_blender_is_said_so():
    d = _folder()
    try:
        other = _stand_in(d, "hello there", "not_blender")
        found = tools.find_blender(other, None)
        assert found.path is None and found.problems[0] == "The program at %s did not say it is Blender." % other
    finally: shutil.rmtree(d, ignore_errors=True)


def test_with_nothing_there_it_says_what_is_missing_and_starts_nothing():
    d = _folder()
    try:
        ran = []
        runner = lambda p: ran.append(p) or ""
        found = tools.find_blender("", os.path.join(d, "runtime", "blender", "5.2", "blender.exe"), runner=runner)
        assert found.path is None and found.problems == ["Blender 5.2 has not been downloaded yet."]
        gone = os.path.join(d, "gone")
        found = tools.find_blender(gone, None, runner=runner)
        assert found.problems == ["Settings point to a Blender at %s, but nothing is there." % gone,
                                  "Blender 5.2 has not been downloaded yet."]
        assert ran == []
    finally: shutil.rmtree(d, ignore_errors=True)


def test_the_version_is_remembered_on_disk_for_the_next_start():
    d = _folder()
    try:
        program = _file(os.path.join(d, "blender.exe"))
        cache, ran = os.path.join(d, "packs", "tool_versions.json"), []
        runner = lambda p: ran.append(p) or "Blender 5.2.3"
        assert tools.blender_version(program, runner, cache) == ("5.2.3", "")
        tools._memory.clear()                                              # as if the app had been closed
        assert tools.blender_version(program, runner, cache) == ("5.2.3", "")
        assert ran == [program]
        _file(program, b"a different program now")                       # the file changed: ask again
        assert tools.blender_version(program, lambda p: "Blender 5.2.5", cache) == ("5.2.5", "")
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_blender_that_cannot_be_started_gives_a_sentence_not_a_crash():
    d = _folder()
    try:
        program = _file(os.path.join(d, "blender.exe"), b"this is not a program")
        def boom(p): raise OSError(8, "Exec format error")
        version, why = tools.blender_version(program, boom)
        assert version == "" and why == "Blender at %s could not be started (Exec format error)." % program
    finally: shutil.rmtree(d, ignore_errors=True)


def test_ffmpeg_is_reported_and_its_absence_is_not_a_problem():
    d = _folder()
    try:
        runtime = os.path.join(d, "runtime", "ffmpeg")
        assert tools.find_ffmpeg("", runtime, "windows") == (
            None, "There is no ffmpeg here yet. Recording needs it. Making a video without a picture style does not.")
        ours = _file(os.path.join(runtime, "bin", "ffmpeg.exe"))
        assert tools.find_ffmpeg("", runtime, "windows")[0] is None                                 # ffprobe is needed too
        _file(os.path.join(runtime, "bin", "ffprobe.exe"))
        assert tools.find_ffmpeg("", runtime, "windows") == (ours, "ffmpeg is at %s." % ours)
        chosen = _file(os.path.join(d, "mine", "ffmpeg.exe"))
        assert tools.find_ffmpeg(chosen, runtime, "windows")[0] == ours                             # half of the person's own
        _file(os.path.join(d, "mine", "ffprobe.exe"))
        assert tools.find_ffmpeg(os.path.join(d, "mine"), runtime, "windows")[0] == chosen          # settings first
        assert tools.find_ffmpeg(chosen, runtime, "windows")[0] == chosen                           # the program itself
        gone = os.path.join(d, "gone")
        shutil.move(runtime, runtime + "_moved")
        path, sentence = tools.find_ffmpeg(gone, runtime, "windows")
        assert path is None and "not there together" in sentence and "Recording needs both" in sentence
    finally: shutil.rmtree(d, ignore_errors=True)


def test_settings_are_read_without_another_stream_and_a_broken_file_is_empty():
    d = _folder()
    try:
        good = _file(os.path.join(d, "settings.json"), b'{"schema": 1, "folders": {"projects": "", "blender": "D:\\\\b", "ffmpeg": ""}}')
        assert tools.read_settings(good)["blender"] == "D:\\b"
        assert tools.read_settings(_file(os.path.join(d, "bad.json"), b"{not json")) == {}
        assert tools.read_settings(os.path.join(d, "none.json")) == {}
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_slow_first_start_is_waited_for_and_told_as_slow(tmp_path, monkeypatch):
    program = tmp_path / "blender.exe"; program.write_bytes(b"x")
    asked = []

    def slow(argv, timeout, **more):
        asked.append(timeout)
        raise subprocess.TimeoutExpired(argv, timeout)
    monkeypatch.setattr(tools.subprocess, "run", slow)
    version, sentence = tools.blender_version(str(program))
    assert asked[0] >= 300 and not version and "slow on a new computer" in sentence and "try again" in sentence
    tools.forget_failures()
