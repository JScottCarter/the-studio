"""The picture and music jobs: the questions, the parts, the refusals, and which version is exported.
SPDX-License-Identifier: GPL-3.0-or-later"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea

from studio.core.fakes import fake_runner
from studio.jobs import api, protocol
from studio.jobs.adapters import base, broll, make, music, replay
from studio.project import finished, states
from studio.project.store import Project, ProjectError
from studio.shell.ask_panel import AskPanel

_app = QApplication.instance() or QApplication([])
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("fake_engine", HERE / "fakes" / "fake_engine.py")
fake_engine = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(fake_engine)
WIDE, TALL = "Talk_take_01_16x9", "Talk_take_01_9x16"
AI = {"provider": "claude_code", "relay_url": "http://127.0.0.1:1", "relay_token": "x", "name": "Claude"}
SEARCH = {"edit": "edit_v001", "video": WIDE, "t0": 6.0, "t1": 9.0, "line": "our fathers", "words": ["steam train 1900"],
          "libraries": ["commons", "nasa"]}


@pytest.fixture
def project(tmp_path):
    """A project with one finished edit, in a folder with a space and an accent."""
    root = tmp_path / "My vidéo"
    edit = root / "edit_v001"
    (edit / "_build").mkdir(parents=True)
    (root / "takes").mkdir()
    (root / "takes" / "Talk_take_01.mp4").write_bytes(b"take")
    for name in (WIDE, TALL):
        (edit / (name + ".mp4")).write_bytes(b"video " + name.encode())
        (edit / (name + "_QA.json")).write_text('{"fails": 0, "warns": 0, "length": 24, "results": []}')
    (edit / (WIDE + ".srt")).write_text("1\n00:00:00,500 --> 00:00:03,900\nFourscore\n")
    for part in ("broll", "music"):
        (edit / part).mkdir()
        (edit / part / "approved.json").write_text('{"version": 2}')
    return root


def recorded(project, case, also=None):
    """One run of the engine: its lines, its exit code, and what it does on the disk."""
    _, lines, code = fake_engine.load(str(HERE / "transcripts" / (case + ".txt")))
    lines = [x.replace("<BUILD>", str(project)) for x in lines]
    return (lines[:-1] + [(lines[-1], "err")] if code else lines), code, also


class IO(replay.ReplayIO):
    """A replay that also leaves the files the engine says it wrote."""

    def __init__(self, passes, answers=(), replies=()):
        super().__init__([p[:2] for p in passes], answers, replies)
        self.effects, self.frames, self.stop_at = [p[2] for p in passes], [], None

    def engine(self, argv, on_line, stdin=False, limit=None):
        effect = self.effects.pop(0) if self.effects else None
        if effect: effect(argv)
        for entry in self.passes[0][0] if self.passes else []:
            text = entry if isinstance(entry, str) else entry[0]
            if " wrote " in text and not text.endswith("json") and not Path(text.split(" wrote ")[1]).exists():
                Path(text.split(" wrote ")[1]).write_bytes(b"made")
        if self.stop_at == len(self.commands): raise base.Cancelled()
        return super().engine(argv, on_line, stdin, limit)

    def frame_progress(self, done, total): self.frames.append((done, total))


def play(project, kind, params, passes, answers=(), replies=(), ffmpeg="ffmpeg", ai=None, stop_at=None):
    api._validate(str(project), kind, params)
    io = IO(passes, answers, replies)
    io.stop_at = stop_at
    adapter = make({"id": "j", "kind": kind, "project": str(project), "params": params, "ai": ai or {},
                    "tools": {"python": "PY", "engines": "E", "ffmpeg": ffmpeg}}, io)
    with patch.object(broll.shutil, "which", lambda name: None):
        try: adapter.run()
        except base.Cancelled: io.emit(protocol.cancelled())
    io.adapter = adapter
    return io


def result(io):
    assert io.out[-1] == "DONE", io.out
    return json.loads(next(x for x in io.out if x.startswith("RESULT "))[7:])


def notes(io, level): return [x.split(" ", 2)[2] for x in io.out if x.startswith("NOTE %s " % level)]
def steps(io): return [x.split(" ", 2)[1:] for x in io.out if x.startswith("STEP ")]
def ran(io, flag): return [c for c in io.commands if flag in c]


# ---------------------------------------------------------------- finding pictures
def find_passes(project):
    def question(argv): (project / "edit_v001/broll/PASTE_broll.md").write_text("The captions. " * 20)

    def plan(argv):
        moments = [{"t0": 6.1, "t1": 9.5, "line": "a", "show": "Union soldiers in camp", "queries": ["union soldiers camp"], "libraries": ["commons", "loc"]},
                   {"t0": 13.7, "t1": 17.1, "line": "b", "show": "The cemetery", "queries": ["gettysburg cemetery", "bad\u202eword"], "libraries": ["commons"]}]
        (project / "edit_v001/broll/search.json").write_text(json.dumps({"version": 2, "moments": moments}))
    return [recorded(project, "broll_find/v2_1_question", question), recorded(project, "broll_find/v2_2_plan", plan), recorded(project, "broll_find/v2_3_search")]


FIND = {"edit": "edit_v001", "video": WIDE, "with_credit": True, "share_alike": False}
REPLY = 'Here you are:\n```json\n{"moments": [{"t0": 6.1}]}\n```'


def test_find_asks_before_the_captions_and_again_before_the_search(project):
    io = play(project, "broll_find", FIND, find_passes(project), ["yes", "yes"], [REPLY], ai=AI)
    done = result(io)
    assert (done["list"], done["moments"], done["pictures"]) == ("edit_v001/broll/broll.json", 2, 6)
    assert "error 503" in done["warnings"][0] and done["warnings"] == notes(io, "warn")       # a failed search is said
    first, second = io.questions
    assert not first.get("search") and "also" not in first and "captions" in first["what"][0]
    assert second["search"] and second["to"] == "Wikimedia Commons and the Library of Congress"
    assert second["what"] == ['"union soldiers camp" (Wikimedia Commons and the Library of Congress)', '"gettysburg cemetery" (Wikimedia Commons)']
    # what was shown is what the engine is given, and nothing else
    given = json.loads((project / "edit_v001/broll/search.json").read_text(encoding="utf-8"))
    assert [m["queries"] for m in given["moments"]] == [["union soldiers camp"], ["gettysburg cemetery"]]
    assert given["with_credit"] is True and given["share_alike"] is False and given["video"] == WIDE
    assert "--with-credit" in ran(io, "--plan")[0] and "--share-alike" not in ran(io, "--plan")[0]
    assert len(steps(io)) == 2 and any(x.startswith("SUB 1/2 Union soldiers in camp: 5 pictures") for x in io.out)


@pytest.mark.parametrize("answers, chats, runs", [(["no"], 0, 1), ([], 0, 1), (["yes", "no"], 1, 2), (["yes"], 1, 2)])
def test_without_both_answers_the_search_never_starts(project, answers, chats, runs):
    io = play(project, "broll_find", FIND, find_passes(project), answers, [REPLY], ai=AI)
    assert not ran(io, "--search") and len(io.chats) == chats and len(io.commands) == runs
    if answers and answers[-1] == "no":
        said = result(io)
        assert said["sent"] is False and said.get("captions_sent", False) is bool(chats)       # the page must not say that nothing left
    else: assert io.out[-1] == "CANCELLED"


def test_a_plan_with_no_moment_searches_nothing(project):
    passes = find_passes(project)[:2]
    passes[1] = (["BROLL planned 0 moment(s)"], 0, None)
    io = play(project, "broll_find", FIND, passes, ["yes"], [REPLY], ai=AI)
    assert result(io)["moments"] == 0 and len(io.questions) == 1


def test_a_long_question_leaves_moments_out_and_never_hides_words(project):
    many = [{"t0": i * 10.0, "t1": i * 10 + 5.0, "queries": ["%02d%d " % (i, k) + "x" * 70 for k in range(4)], "libraries": ["commons"]} for i in range(60)]
    passes = find_passes(project)
    plan = passes[1][2]
    passes[1] = (passes[1][0], 0, lambda argv: (plan(argv), (project / "edit_v001/broll/search.json").write_text(json.dumps({"moments": many}))))
    io = play(project, "broll_find", FIND, passes, ["yes", "yes"], [REPLY], ai=AI)
    asked = protocol.parse([x for x in io.out if x.startswith("ASK q2")][0]).question["what"]
    given = json.loads((project / "edit_v001/broll/search.json").read_text(encoding="utf-8"))["moments"]
    assert asked == ['"%s"' % q for m in given for q in m["queries"]] and 10 < len(given) < 60
    assert any("left out" in x for x in notes(io, "warn"))


def test_a_persons_own_search(project):
    io = play(project, "broll_search", SEARCH, [recorded(project, "broll_search/v2_one_moment")], ["yes"])
    assert result(io)["pictures"] == 4 and not io.chats
    assert io.questions[0]["what"] == ['"steam train 1900"'] and io.questions[0]["to"] == "Wikimedia Commons and NASA"
    moment = json.loads((project / "edit_v001/broll/search.json").read_text(encoding="utf-8"))["moments"][0]
    assert (moment["t0"], moment["t1"], moment["queries"], moment["libraries"]) == (6.0, 9.0, ["steam train 1900"], ["commons", "nasa"])
    for answers in (["no"], []):
        (project / "edit_v001/broll/search.json").unlink(missing_ok=True)
        io = play(project, "broll_search", SEARCH, [], answers)
        assert not io.commands and not (project / "edit_v001/broll/search.json").exists()
    io = play(project, "broll_search", SEARCH, [recorded(project, "broll_search/v2_no_network")], ["yes"])
    assert io.out[-1].startswith("FAILED None of the libraries could be reached")


# ---------------------------------------------------------------- laying them on
BOTH = {"edit": "edit_v001", "shapes": ["16x9", "9x16"]}


def test_pictures_on_both_shapes_one_after_the_other(project):
    io = play(project, "broll_apply", BOTH, [recorded(project, "broll_apply/v2_wide"), recorded(project, "broll_apply/v2_tall")], ffmpeg=None)
    done = result(io)                                        # and with no ffmpeg on this computer
    assert done["variant"] == "broll" and done["videos"] == {"16x9": "edit_v001/%s_broll.mp4" % WIDE, "9x16": "edit_v001/%s_broll.mp4" % TALL}
    assert steps(io) == [["1/2", "Adding your pictures to the wide video"], ["2/2", "Adding your pictures to the tall video"]]
    assert io.frames == [(1, 720), (360, 720), (720, 720), (720, 720)] and "SUB 360/720 360 of 720 frames" in io.out
    assert [c[c.index("--video") + 1] for c in io.commands] == [WIDE, TALL]
    assert done["warnings"] == ['Left out "The cemetery": its page is not there any more', "The wide video: The picture at 0:08 is small for this frame",
                                "The wide video: Not measured: lip sync"]
    assert not [x for x in io.out if str(project) in x]      # no folder of this computer in what a person reads


def test_a_shape_that_failed_does_not_hide_the_one_that_was_made(project):
    for first, second, made, failed in (("v2_fails", "v2_tall", TALL, "wide"), ("v2_wide", "v2_fails", WIDE, "tall")):
        io = play(project, "broll_apply", BOTH, [recorded(project, "broll_apply/" + first), recorded(project, "broll_apply/" + second)])
        done = result(io)
        assert list(done["videos"].values()) == ["edit_v001/%s_broll.mp4" % made]
        assert "The %s video was not made. The details are in the log." % failed in done["warnings"], done
    io = play(project, "broll_apply", BOTH, [recorded(project, "broll_apply/v2_fails")] * 2)
    assert io.out[-1] == "FAILED The video was not made. The details are in the log." and not [x for x in io.out if x.startswith("RESULT")]
    assert "ARTIFACT log edit_v001/broll/blender_log.txt" in io.out


def test_an_engine_that_says_nothing_or_names_another_file_made_nothing(project):
    one = dict(BOTH, shapes=["16x9"])
    for lines in ([], ["BROLL wrote %s/edit_v001/%s.mp4" % (project, WIDE)], ["Traceback (most recent call last):", "KeyError: 'x'"]):
        io = play(project, "broll_apply", one, [(lines, 0, None)])
        assert io.out[-1].startswith("FAILED The editor stopped on a fault of its own"), lines


def test_pictures_and_music_together(project):
    params = dict(BOTH, shapes=["16x9"], music=True)
    passes = [recorded(project, "broll_apply/v2_wide"), recorded(project, "music_apply/v2_wide_on_pictures")]
    io = play(project, "broll_apply", params, passes)
    assert result(io)["variant"] == "broll_music" and result(io)["videos"] == {"16x9": "edit_v001/%s_broll_music.mp4" % WIDE}
    assert len(steps(io)) == 2 and io.commands[1][-2:] == ["--on", WIDE + "_broll"]
    # the music fails, or cannot be made here: the pictures version is the result, and it says so
    for ffmpeg, second, why in (("ffmpeg", [recorded(project, "music_apply/v2_no_track")], "No approved track can be used"), (None, [], "Music needs FFmpeg")):
        io = play(project, "broll_apply", params, [recorded(project, "broll_apply/v2_wide")] + second, ffmpeg=ffmpeg)
        done = result(io)
        assert done["variant"] == "broll" and done["videos"] == {"16x9": "edit_v001/%s_broll.mp4" % WIDE}
        assert any(why in x for x in done["warnings"]), done


def stamp(project):
    edit = project / "edit_v001"
    (edit / (WIDE + "_broll.mp4")).write_bytes(b"made")
    source = (edit / (WIDE + ".mp4")).stat()
    (edit / "_build" / (WIDE + "_broll_extras.json")).write_text(json.dumps({"version": 1, "from": {"file": WIDE + ".mp4", "size": source.st_size,
        "mtime_ns": source.st_mtime_ns}, "approved_sha256": hashlib.sha256((edit / "broll/approved.json").read_bytes()).hexdigest()}))


def test_a_stopped_mix_leaves_no_unpacked_sound(project):
    from studio.jobs.adapters.broll import sweep
    work = project / "edit_v001/music/work"; work.mkdir(parents=True, exist_ok=True)
    for n in ("video_12.f32", "voice_a.npz.part", "voice_a.npz"): (work / n).write_bytes(b"x")
    sweep(str(project / "edit_v001"))
    assert [p.name for p in work.iterdir()] == ["voice_a.npz"]


def test_music_that_fails_for_one_shape_keeps_its_pictures(project):
    sound = lambda name: (["MUSIC wrote %s/edit_v001/%s_broll_music.mp4" % (project, name)], 0, "%s_broll_music" % name)
    pics = lambda name: (["BROLL wrote %s/edit_v001/%s_broll.mp4" % (project, name)], 0, "%s_broll" % name)
    for name in (WIDE, TALL):
        for end in ("_broll", "_broll_music"): (project / "edit_v001" / (name + end + ".mp4")).write_bytes(b"v")
    io = play(project, "broll_apply", dict(BOTH, music=True), [pics(WIDE)[:2] + (None,), sound(WIDE)[:2] + (None,), pics(TALL)[:2] + (None,), (["MUSIC the track is gone."], 1, None)])
    done = result(io)
    assert done["variant"] == "broll_music" and done["variants"] == {"16x9": "broll_music", "9x16": "broll"}
    assert done["videos"]["9x16"] == "edit_v001/%s_broll.mp4" % TALL and any("only the pictures" in x for x in done["warnings"]), done


def test_music_makes_the_pictures_first_only_when_they_are_missing_or_old(project):
    params = dict(BOTH, shapes=["16x9"], pictures=True)
    mix, lay = recorded(project, "music_apply/v2_wide_on_pictures"), recorded(project, "broll_apply/v2_wide")
    def scripts(io): return [Path(c[2]).name for c in io.commands]
    assert scripts(play(project, "music_apply", params, [lay, mix])) == ["broll_apply.py", "music_apply.py"]
    stamp(project)
    io = play(project, "music_apply", params, [mix])
    assert scripts(io) == ["music_apply.py"] and result(io)["variant"] == "broll_music" and steps(io)[0][0] == "1/1"
    (project / "edit_v001/broll/approved.json").write_text('{"version": 2, "approved": []}')
    assert scripts(play(project, "music_apply", params, [lay, mix])) == ["broll_apply.py", "music_apply.py"]
    stamp(project)
    os.utime(project / "edit_v001" / (WIDE + ".mp4"), ns=(1, 1))
    assert scripts(play(project, "music_apply", params, [lay, mix])) == ["broll_apply.py", "music_apply.py"]


def test_music_alone_and_what_it_says(project):
    io = play(project, "music_apply", dict(BOTH, shapes=["16x9"]), [recorded(project, "music_apply/v2_wide")])
    done = result(io)
    assert done["variant"] == "music" and "--on" not in io.commands[0]
    assert done["warnings"] == ["Refused calm/Gone.mp3: the file is gone", "The music is nearly as loud as the voice at 0:12"]
    io = play(project, "music_apply", dict(BOTH, shapes=["16x9"]), [recorded(project, "music_apply/v2_no_track")])
    assert io.out[-1] == "FAILED No approved track can be used, so the video stays as it is."
    (project / "edit_v001" / (TALL + ".mp4")).unlink()
    done = result(play(project, "music_apply", BOTH, [recorded(project, "music_apply/v2_wide")]))
    assert list(done["videos"]) == ["16x9"] and "The tall video is not in this version." in done["warnings"][-1]


def test_music_says_that_it_needs_ffmpeg_before_anything_starts(project):
    where = {"edit": "edit_v001", "video": WIDE}
    for kind, params in (("music_apply", dict(BOTH, pictures=True)), ("music_list", {"edit": "edit_v001"}), ("music_find", where),
                         ("music_preview", dict(where, t0=2, t1=12))):
        io = play(project, kind, params, [], ffmpeg=None, ai=AI)
        assert io.out[-1].startswith("FAILED Music needs FFmpeg") and not io.commands and not io.questions, kind
    io = play(project, "music_find", {"make_folder": True, "folder": str(project)}, [(["MUSIC the folder is ready: %s" % project], 0, None)], ffmpeg=None)
    assert result(io)["folder"]


def test_music_list_find_and_preview(project):
    io = play(project, "music_list", {"edit": "edit_v001", "folder": os.path.abspath(os.sep + "Music")}, [recorded(project, "music_list/v2_three_tracks")])
    assert result(io) == {"list": "edit_v001/music/tracks.json", "tracks": 3, "usable": 2}
    assert "SUB 2/3 calm/Untitled.mp3" in io.out and io.commands[0][-1] == os.path.abspath(os.sep + "Music")
    ask = recorded(project, "music_find/v2_1_question", lambda argv: (project / "edit_v001/music/PASTE_music.md").write_text("Tracks"))
    io = play(project, "music_find", {"edit": "edit_v001", "video": WIDE}, [ask, recorded(project, "music_find/v2_2_reply")], ["yes"], ["{}"], ai=AI)
    assert result(io)["suggestions"] == 1 and "SUB 0/0 calm/Quiet Morning.mp3" in io.out
    old = project / "edit_v001/music/preview.wav"
    old.write_bytes(b"old")
    preview = {"edit": "edit_v001", "video": WIDE + ".mp4", "t0": 2, "t1": 12.0}
    io = play(project, "music_preview", preview, [recorded(project, "music_preview/v2_ten_seconds")])
    assert result(io) == {"sound": "edit_v001/music/preview.wav"} and old.read_bytes() == b"made"
    assert io.commands[0][io.commands[0].index("--video") + 1:][:4] == [WIDE, "--preview", "2.000", "12.000"]
    old.write_bytes(b"old")
    io = play(project, "music_preview", preview, [([("MUSIC there is no sound there.", "err")], 1, None)])
    assert io.out[-1].startswith("FAILED") and old.read_bytes() == b"old"


def test_stopping_leaves_no_mark_and_no_half_made_file(project):
    edit = project / "edit_v001"
    before = sorted(p.relative_to(edit) for p in edit.rglob("*"))
    def half(argv):
        for name in ("_build/%s_broll.making.mp4" % WIDE, "broll/broll.json.part", "%s_broll.srt.part" % WIDE): (edit / name).write_bytes(b"half")
    lines, code, _ = recorded(project, "broll_apply/v2_fails")
    io = play(project, "broll_apply", BOTH, [(lines, code, half)], stop_at=0)
    assert io.out[-1] == "CANCELLED" and io.adapter.build_folders() == []
    assert sorted(p.relative_to(edit) for p in edit.rglob("*")) == before


# ---------------------------------------------------------------- the interface
def test_validation(project):
    good = [("broll_find", FIND), ("broll_search", SEARCH), ("broll_apply", BOTH), ("broll_apply", dict(BOTH, music=True)), ("music_apply", BOTH),
            ("music_list", {"edit": "edit_v001"}), ("music_find", {"make_folder": True}), ("music_find", {"edit": "edit_v001", "video": WIDE, "folder": os.path.abspath(os.sep)}),
            ("music_preview", {"edit": "edit_v001", "video": TALL, "t0": 0, "t1": 2.5}), ("broll_search", dict(SEARCH, words=["a", "b", "c", "d" * 80]))]
    for kind, params in good: api._validate(str(project), kind, params)
    bad = [("broll_find", dict(FIND, with_credit=1)), ("broll_find", dict(FIND, share_alike="yes")), ("broll_find", dict(FIND, video="Talk")), ("broll_find", dict(FIND, video="../" + WIDE)),
           ("broll_find", dict(FIND, edit="../other")), ("broll_find", dict(FIND, edit=".")), ("broll_find", dict(FIND, yes=True)),
           ("broll_apply", {"edit": "edit_v001"}), ("broll_apply", dict(BOTH, corner="left")), ("music_apply", dict(BOTH, on="x")), ("music_apply", dict(BOTH, pictures=None)),
           ("music_find", {"edit": "edit_v001"}), ("music_find", {}), ("music_find", {"make_folder": True, "edit": "edit_v001"}), ("music_find", {"make_folder": True, "folder": "../x"}),
           ("music_list", {"edit": "edit_v001", "folder": "C:\\a\nb"}), ("music_preview", {"edit": "edit_v001", "video": WIDE, "t0": 5, "t1": 5})]
    bad += [("broll_apply", dict(BOTH, shapes=s)) for s in ([], ["1x1"], ["16x9", "16x9"], "16x9", [["16x9"]], None)]
    bad += [("broll_search", dict(SEARCH, words=x)) for x in ([], ["a"] * 5, [""], ["  "], ["x" * 81], ["a\nb"], ["a\x00"], ["a\u202eb"], [5], "train", None)]
    bad += [("broll_search", dict(SEARCH, libraries=x)) for x in ([], ["google"], ["nasa", "nasa"], "nasa", [["nasa"]])]
    bad += [("broll_search", dict(SEARCH, **t)) for t in ({"t0": -1}, {"t0": float("nan")}, {"t1": float("inf")}, {"t0": True}, {"t0": "6"}, {"t1": 6.5}, {"t1": 3}, {"line": None})]
    for kind, params in bad:
        with pytest.raises(ValueError): api._validate(str(project), kind, params); pytest.fail("%s %r" % (kind, params))
    assert set(api.PARAMS) == set(fake_runner.PARAMS) == set(fake_runner.KINDS)
    for kind in api.PARAMS:
        if kind.startswith(("broll", "music")): assert api.PARAMS[kind] == fake_runner.PARAMS[kind], kind


ENGINE = '''import json, os, sys, time
edit = sys.argv[1]
open(os.path.join(edit, "started.txt"), "a").write(" ".join(sys.argv[2:]) + "\\n")
if "--search" in sys.argv:
    n = len(json.load(open(os.path.join(edit, "broll", "search.json"), encoding="utf-8"))["moments"])
    print("BROLL total %d moment(s), 3 picture(s)" % n)
else:
    print("BROLL laying 1 picture(s) into the video...", flush=True)
    open(os.path.join(edit, "_build", "x.making.mp4"), "w").close()
    time.sleep(60)
'''


def test_a_real_host_waits_for_the_yes_and_stops_clean(project, tmp_path):
    engines = tmp_path / "engines"
    engines.mkdir()
    for name in ("broll_find.py", "broll_apply.py"): (engines / name).write_text(ENGINE)
    before, api._session = api._session, None
    edit = project / "edit_v001"

    def until(check, seconds=20):
        end = time.time() + seconds
        while not check() and time.time() < end: _app.processEvents(); time.sleep(0.01)
        assert check(), "timed out"

    def run(kind, params, answer):
        jid = api.start(str(project), kind, params)
        if kind == "broll_search":
            until(lambda: api.info(jid).ask_id)
            assert not (edit / "started.txt").exists()       # the question is open: nothing has started
        else: until(lambda: (edit / "_build/x.making.mp4").exists())
        api.cancel(jid) if answer is None else api.answer(jid, api.info(jid).ask_id, answer)
        until(lambda: api.info(jid).state != "running")
        return api.info(jid)
    try:
        api.configure_tools(lambda: {"python": sys.executable, "engines": str(engines)})
        no = run("broll_search", SEARCH, "no")
        assert no.state == "done" and no.result == {"sent": False} and not (edit / "started.txt").exists()
        assert run("broll_search", SEARCH, None).state == "cancelled" and not (edit / "started.txt").exists()
        yes = run("broll_search", SEARCH, "yes")             # a yes counts although no AI is set up
        assert yes.state == "done" and yes.result["pictures"] == 3, yes
        stopped = run("broll_apply", BOTH, None)
        assert stopped.state == "cancelled" and not (edit / "CANCELLED.txt").exists() and not (edit / "_build/x.making.mp4").exists()
    finally:
        api._session = before


def test_the_search_question_reads_right():
    from studio.shell import theme
    _app.setStyleSheet(theme.qss("dark"))                       # its fonts: the letters' width decides how tall the rows are
    panel = AskPanel()
    answers = []
    panel.answered.connect(lambda ask_id, value: answers.append(value))
    q = broll.Search.question([{"queries": ["<b>steam</b> train"], "libraries": ["commons", "nasa"]}])
    panel.show_question("q1", q)
    text = "\n".join(x.text() for x in panel.findChildren(QLabel))
    assert '"<b>steam</b> train"' in text and "Wikimedia Commons and NASA" in text
    assert "AI" not in text and "cost" not in text.lower() and panel.buttons["yes"].text() == "Yes, search"
    many = [{"queries": ["%s %d %d" % ("long words " * 6, i, k) for k in range(4)], "libraries": ["commons", "loc"][:1 + i % 2]} for i in range(8)]
    page = QScrollArea(); page.setWidgetResizable(True); page.setWidget(panel); panel.show()
    for width in (420, 700, 1100):                           # every word can be read, however long the list is
        panel.show_question("q1", broll.Search.question(many))
        page.resize(width, 500); page.show()
        for _ in range(5): _app.processEvents()
        labels = [x for x in panel.findChildren(QLabel) if x.isVisible()]
        assert len(labels) > 32 and not [x.text() for x in labels if x.height() < x.heightForWidth(x.width())], width
    panel.give_up()
    assert answers == ["no"]
    panel.show_question("q2", base.send_question(AI, ["the captions"], 100))
    assert "What it costs" in panel.rows and panel.buttons["yes"].text() == "Yes, send it"


# ---------------------------------------------------------------- the version the person chose
def test_accept_checks_and_keeps_the_choice(project):
    p = Project.open(str(project))
    p.edit("edit_v001")["status"] = "done"
    p.keep("edit_v001"); p.mark_reviewed("check_read")
    plain = finished.this_is_the_one(p, "16x9")
    for bad in (("edit_v001", "16x9", "broll"), ("edit_v001", "16x9", "nice"), ("edit_v001", "1x1", "plain"), ("edit_v009", "16x9", "plain")):
        with pytest.raises(ProjectError): p.accept(*bad)
    assert "accepted" not in p.edit("edit_v001")
    (project / "edit_v001" / (WIDE + "_broll.mp4")).write_bytes(b"with pictures")
    assert p.accept("edit_v001", "16x9", "broll") == "edit_v001/%s_broll.mp4" % WIDE
    p = Project.open(str(project))
    e = p.edit("edit_v001")
    assert e["accepted"] == {"16x9": "broll"} and e["variants"] == {"16x9": ["plain", "broll"], "9x16": ["plain"]}
    assert states.is_reviewed(p.folder, p.data) and states.finished_status(p.folder, p.data, "16x9") == "out_of_date"
    p.accept("edit_v001", "16x9", "plain")
    assert states.finished_status(p.folder, p.data, "16x9") == "ready" and plain["from"].endswith(WIDE + ".mp4")
    p.edit("edit_v001")["status"] = "cancelled"
    with pytest.raises(ProjectError): p.accept("edit_v001", "16x9", "broll")


def test_a_video_made_again_can_be_exported_again(project):
    p = Project.open(str(project)); p.edit("edit_v001")["status"] = "done"; p.keep("edit_v001")
    file = project / "edit_v001" / (WIDE + "_broll.mp4"); file.write_bytes(b"one"); p.accept("edit_v001", "16x9", "broll")
    how = lambda: states.finished_status(p.folder, p.data, "16x9")
    entry = finished.this_is_the_one(p, "16x9"); assert how() == "ready"
    file.write_bytes(b"three"); assert how() == "out_of_date"
    entry = finished.this_is_the_one(p, "16x9"); assert how() == "ready"
    del entry["source"]                                      # as an older Studio wrote it: the time decides
    os.utime(file, (time.time() - 60,) * 2); assert how() == "ready"
    os.utime(file, (time.time() + 60,) * 2); assert how() == "out_of_date"


def test_an_export_carries_the_credits_of_its_own_file(project):
    p = Project.open(str(project))
    p.edit("edit_v001")["status"] = "done"
    p.keep("edit_v001")
    edit, old = project / "edit_v001", project / "finished" / "Credits to paste in the description.txt"
    out = project / "finished" / (os.path.splitext(finished.file_name(p.name, "16x9", folder="edit_v001"))[0] + " - credits to paste in the description.txt")
    for variant in ("broll", "music"):
        (edit / ("%s_%s.mp4" % (WIDE, variant))).write_bytes(variant.encode())
        (edit / ("%s_%s_CREDITS.txt" % (WIDE, variant))).write_text("credits of " + variant)
    (edit / "DESCRIPTION_CREDITS.txt").write_text("the newest one")
    finished.this_is_the_one(p, "16x9")
    assert not out.exists()                                  # nothing to credit in the plain video
    for variant in ("broll", "music"):
        p.accept("edit_v001", "16x9", variant)
        finished.this_is_the_one(p, "16x9")
        assert out.read_text() == "credits of " + variant
    (edit / (WIDE + "_music_CREDITS.txt")).unlink()
    finished.this_is_the_one(p, "16x9")
    assert out.read_text() == "the newest one"
    # the tall video has its own, and an export with nothing to credit takes only its own away
    (edit / (TALL + "_music.mp4")).write_bytes(b"m"); (edit / (TALL + "_music_CREDITS.txt")).write_text("tall")
    p.accept("edit_v001", "9x16", "music"); tall = project / finished.this_is_the_one(p, "9x16")["credits"]
    old.write_text("of both"); del p.data["finished"]["9x16"]["credits"]           # an older Studio wrote the tall one
    p.accept("edit_v001", "16x9", "plain"); assert finished.this_is_the_one(p, "16x9")["credits"] is None
    assert not out.exists() and tall.read_text() == "tall" and old.exists()
    finished.this_is_the_one(p, "9x16"); assert tall.exists() and not old.exists()


def test_a_video_without_its_credits_is_not_exported(project):
    p = Project.open(str(project)); p.edit("edit_v001")["status"] = "done"; p.keep("edit_v001"); edit = project / "edit_v001"; base = WIDE + "_broll"
    (edit / (base + ".mp4")).write_bytes(b"new"); (edit / (base + "_check.json")).write_text("{}"); (edit / (base + "_CREDITS.txt")).write_text("old credits")
    p.accept("edit_v001", "16x9", "broll"); stamp = edit / "_build" / (base + "_extras.json"); stamp.parent.mkdir(exist_ok=True)
    for said in (None, {"credits": False}):
        if said: stamp.write_text(json.dumps(said))
        with pytest.raises(finished.ProjectError, match="credits"): finished.this_is_the_one(p, "16x9")
    stamp.write_text(json.dumps({"credits": True})); assert finished.this_is_the_one(p, "16x9")["credits"]


def test_a_job_can_end_while_the_project_file_is_held(project, monkeypatch):
    p = Project.open(str(project))
    def held(): raise PermissionError(13, "in use")
    monkeypatch.setattr(p, "save", held); p.record_job("j1", "broll_apply", "done"); assert p.data["last_job"]["status"] == "done"


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
def test_captions_go_into_an_exported_variant(project):
    video = project / "edit_v001" / (WIDE + "_broll_music.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=30:d=4", "-f", "lavfi", "-i", "sine=d=4", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-y", str(video)], check=True)
    shutil.copyfile(project / "edit_v001" / (WIDE + ".srt"), video.with_suffix(".srt"))
    p = Project.open(str(project))
    p.edit("edit_v001")["status"] = "done"
    p.keep("edit_v001"); p.accept("edit_v001", "16x9", "broll_music")
    assert finished.this_is_the_one(p, "16x9")["captions"]
    for mode in ("embedded", "burned"):
        entry = finished.this_is_the_one(p, "16x9", mode=mode, tools=("ffmpeg", "ffprobe"))
        assert entry["caption_mode"] == mode and entry["from"].endswith("_broll_music.mp4") and Path(p.path(entry["file"])).stat().st_size > 1000


# ---------------------------------------------------------------- the preview's stand-ins
def test_the_fake_runner_leaves_files_of_version_2(project):
    r = fake_runner.FakeRunner(speed=0)
    r.signals.ask.connect(lambda job, ask_id, q: r.answer(job, ask_id, "yes"))

    def run(kind, params):
        jid = r.start(str(project), kind, params)
        end = time.time() + 20
        while r.info(jid).state == "running" and time.time() < end: _app.processEvents()
        assert r.info(jid).state == "done", r.info(jid)
        return r.info(jid).result
    edit = project / "edit_v001"
    found = run("broll_find", {"edit": "edit_v001", "video": WIDE})
    run("broll_search", SEARCH)
    listed = json.loads((project / found["list"]).read_text(encoding="utf-8"))
    assert listed["version"] == 2 and len(listed["moments"]) == 3 and "made up" in listed["note"]
    c = listed["moments"][0]["candidates"][0]
    assert "made up" in c["title"] and (edit / "broll" / c["thumb_file"]).read_bytes().startswith(b"\x89PNG")
    tracks = json.loads((project / run("music_list", {"edit": "edit_v001"})["list"]).read_text(encoding="utf-8"))["tracks"]
    assert [bool(t["refused"]) for t in tracks] == [False, False, True] and all(os.path.isfile(t["file"]) for t in tracks)
    cues = json.loads((project / run("music_find", {"edit": "edit_v001", "video": WIDE})["list"]).read_text(encoding="utf-8"))["cues"]
    assert cues[0]["under"] == 20 and os.path.isfile(cues[0]["file"])
    assert (project / run("music_preview", {"edit": "edit_v001", "video": WIDE, "t0": 1, "t1": 4})["sound"]).read_bytes()[:4] == b"RIFF"
    made = run("broll_apply", BOTH)
    assert made["variant"] == "broll" and sorted(made["videos"]) == ["16x9", "9x16"]
    made = run("music_apply", dict(BOTH, pictures=True))
    p = Project.open(str(project))
    p.edit("edit_v001")["status"] = "done"
    for shape in made["videos"]: assert p.accept("edit_v001", shape, made["variant"]) == made["videos"][shape]
    assert "made up" in (edit / (WIDE + "_broll_music_CREDITS.txt")).read_text()
