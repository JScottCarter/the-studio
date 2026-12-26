"""The job `podcast`: what it accepts, and how the maker's lines become the app's (amendment 26). SPDX-License-Identifier: GPL-3.0-or-later"""
import copy
import json
import os

import pytest

from studio.jobs import adapters, api
from studio.jobs.adapters import replay

EPISODE = {"parts": [{"take": "takes/A_take_01.mp4", "start": None, "end": 9.5, "text_starts": 3.2, "script": "A.txt", "cuts": [[1.0, 2.0]]}, {"take": "takes/B.wav"}],
           "gap": 0.6, "pauses": {"on": True, "sentence": 0.65, "comma": 0.4, "hesitation": 0.2}, "clean": True, "strength": "strong", "echo": True, "blend": True, "lufs": -16.0,
           "music": [{"file": "podcast/sounds/t.mp3", "place": 2, "start": 0.0, "length": 600.0, "level": -2.0, "under_before": 8.0, "under_after": 0.0, "under_level": -22.0}],
           "bed": {"file": "podcast/sounds/b.mp3", "level": -24.0, "dip": 6.0, "parts": [1]}, "title": "T", "show": "", "author": "", "description": "a\nb", "cover": None,
           "chapters": [{"title": "One", "part": 1, "at": None}], "m4a": False, "target": [7, 9]}


def test_a_whole_request_is_accepted(tmp_path):
    api._validate(str(tmp_path), "podcast", {"out": "podcast/v001", "episode": EPISODE})
    api._validate(str(tmp_path), "podcast", {"out": "podcast/v001", "episode": {"parts": [{"take": "takes/a.wav"}]}})


@pytest.mark.parametrize("name", ["My\u00a0talk.mp4", "Aufnahme \u202fPM.mov", "\u3000a.wav", "\U0001f469\u200d\U0001f3a4.mp3"])
def test_names_as_a_mac_writes_them(tmp_path, name): api._validate(str(tmp_path), "podcast", {"out": "podcast/v001", "episode": {"parts": [{"take": "takes/" + name}]}})


@pytest.mark.parametrize("where, value", [
    (("parts",), []), (("parts", 0, "take"), "../a.mp4"), (("parts", 0, "take"), "C:/a.mp4"), (("parts", 0, "script"), "/etc/passwd"), (("parts", 0, "end"), float("nan")),
    (("parts", 0, "start"), 20), (("parts", 0, "cuts"), [[2, 1]]), (("parts", 0, "cuts"), [["1", 2]]), (("parts", 0, "extra"), 1), (("extra",), 1), (("clean",), 1),
    (("strength",), "most"), (("music", 0, "file"), "\\\\server\\x"), (("music", 0, "place"), 3), (("music", 0, "length"), -1), (("bed", "file"), None), (("bed", "parts"), [3]),
    (("cover",), "../c.png"), (("chapters", 0, "part"), 5), (("chapters", 0, "at"), True), (("title",), None), (("target",), [9, 7]), (("lufs",), 0), (("pauses", "comma"), "a")])
def test_what_is_refused(tmp_path, where, value):
    e = copy.deepcopy(EPISODE); at = e
    for key in where[:-1]: at = at[key]
    at[where[-1]] = value
    with pytest.raises(ValueError): api._validate(str(tmp_path), "podcast", {"out": "podcast/v001", "episode": e})


@pytest.mark.parametrize("out", ["podcast", "podcast/_work", "podcast/v1", "edit_v001", "podcast/v001/x", "podcast/v001\n"])
def test_a_podcast_has_a_folder_of_its_own(tmp_path, out):
    with pytest.raises(ValueError): api._validate(str(tmp_path), "podcast", {"out": out, "episode": EPISODE})


def test_a_finished_podcast_is_never_written_over(tmp_path):
    (tmp_path / "podcast" / "v001").mkdir(parents=True); (tmp_path / "podcast" / "v001" / "podcast.json").write_text("{}")
    with pytest.raises(ValueError, match="already"): api._validate(str(tmp_path), "podcast", {"out": "podcast/v001", "episode": EPISODE})


def job(tmp_path, **episode):
    return {"id": "j1", "kind": "podcast", "project": str(tmp_path), "params": {"out": "podcast/v001", "episode": dict(EPISODE, **episode)},
            "tools": {"python": "PY", "engines": "E", "voice_tools": "VT"}}


LINES = ["PODCAST length: 60.0 s, 40.0 s new", "PODCAST part 1 of 2: A_take_01.mp4", "PODCAST listen 1 of 2: 20.0 s", "  a detail", "PODCAST clean 1 of 2: 20.0 s", "PODCAST part 2 of 2: B.wav",
         "PODCAST listen 2 of 2: 40.0 s", "PODCAST note: The voice in B.wav was not cleaned up.", "PODCAST join: 2 parts", "PODCAST music: t.mp3 at 0:50, 20 s",
         "PODCAST level: the whole podcast", "PODCAST save: T.mp3", "PODCAST save: T.mp3", "PODCAST pauses: 3 shortened, 2.0 s saved", "PODCAST done: x  1:00  -16.0 LUFS  -1.5 dB  in 9 s"]


def test_the_makers_lines_become_the_apps(tmp_path):
    (tmp_path / "podcast" / "v001").mkdir(parents=True)
    (tmp_path / "podcast" / "v001" / "T.mp3").write_bytes(b"x"); (tmp_path / "podcast" / "v001" / "podcast.json").write_text('{"files": {"mp3": "T.mp3"}}')
    out, io = replay.run(job(tmp_path), [(LINES, 0)])
    assert [x for x in out if x.startswith("STEP")] == ["STEP 1/4 Listening to your recordings", "STEP 2/4 Putting the podcast together", "STEP 3/4 Setting the loudness",
                                                        "STEP 4/4 Saving and checking the finished file"]
    assert "SUB 2/2 Listening to B.wav" in out and "NOTE warn The voice in B.wav was not cleaned up." in out and "ARTIFACT podcast podcast/v001/T.mp3" in out
    assert out[-1] == "DONE" and json.loads(out[-2].split(" ", 1)[1]) == {"account": "podcast/v001/podcast.json", "mp3": "podcast/v001/T.mp3"}
    assert os.path.isfile(io.env.pop("STUDIO_TRACKER"))
    assert io.env == {"STUDIO_VOICE_STRENGTH": "strong", "STUDIO_VOICE_TOOLS": "VT", "STUDIO_VOICE_NOISE": "1", "STUDIO_VOICE_ECHO": "1"}
    command = io.commands[0]
    assert command[2].endswith("edit_podcast.py") and json.load(open(command[command.index("--request") + 1], encoding="utf-8")) == EPISODE
    assert command[command.index("--work") + 1] == os.path.join(str(tmp_path), "podcast", "_work")


@pytest.mark.parametrize("lines, says", [
    ([("PODCAST no words were heard in B.wav. Listen to it, and leave it out if it is empty.", "err")], "No words were heard in B.wav. Listen to it, and leave it out if it is empty."),
    ([("Traceback (most recent call last):", "err"), ("KeyError: 1", "err")], "The editor stopped on a fault of its own while making the podcast. The details are in the log."), ([], None)])
def test_a_failure_says_why(tmp_path, lines, says):
    out, _ = replay.run(job(tmp_path), [(LINES[:3] + lines, 1)])
    assert out[-1].startswith("FAILED ") and (says is None or out[-1] == "FAILED " + says)


def test_a_voice_that_stays_as_it_is(tmp_path):
    _, io = replay.run(job(tmp_path, clean=False), [(LINES, 1)]); assert list(io.env) == ["STUDIO_TRACKER"]


def test_the_kind_is_known_everywhere():
    from studio.core.fakes import fake_runner, fake_setup
    from studio.setup import api as setup
    assert "podcast" in adapters.KINDS and api.PARAMS["podcast"] == fake_runner.PARAMS["podcast"] and setup._NEEDS["podcast"] == fake_setup._NEEDS["podcast"]


def test_a_short_recording_still_needs_the_word_finder_to_start():
    """On a slow computer an 11 second clip took minutes, and the window said a few seconds."""
    from studio.jobs import timings
    from studio.jobs.adapters.podcast import Podcast, _LENGTH
    clock = timings.Clock("podcast", history={"steps": {}}, now=lambda: 0.0)
    adapter = Podcast.__new__(Podcast); adapter.keep = lambda text: None; adapter.plan = ["voice", "join", "level", "save"]
    adapter.io = type("IO", (), {"length": staticmethod(lambda s: clock.set_minutes(s / 60))})()
    assert _LENGTH.match("length: 11.0 s, 11.0 s new")
    adapter.line("PODCAST length: 11.0 s, 11.0 s new", "out"); clock.plan(adapter.plan); clock.start("voice")
    assert clock.left() > 90
