"""The setup interface of amendment 5, as the fake gives it. SPDX-License-Identifier: GPL-3.0-or-later"""
import dataclasses
import time
import unittest

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("PySide6 is not installed")

from studio.core import paths
from studio.core.fakes import fake_setup as fs

_app = QApplication.instance() or QApplication([])
KEYS = ["blender", "cache", "depth", "engine_site", "engines", "ffmpeg", "hf_home", "matte", "python", "voice_tools"]


def _watch(s):
    seen = []
    s.signals.progress.connect(lambda p: seen.append(("progress", p)))
    s.signals.pack_changed.connect(lambda p: seen.append(("pack", p)))
    s.signals.finished.connect(lambda ok, sentence: seen.append(("finished", ok, sentence)))
    return seen


def _pump(until, seconds=5.0):
    end = time.time() + seconds
    while not until() and time.time() < end:
        _app.processEvents(); time.sleep(0.001)
    _app.processEvents()
    assert until(), "timed out"


def _ended(seen):
    return lambda: any(e[0] == "finished" for e in seen)


def test_the_types_have_exactly_the_contracts_fields():
    names = lambda c: [f.name for f in dataclasses.fields(c)]
    assert names(fs.PackStatus) == ["name", "label", "version", "state", "size_bytes", "done_bytes", "source", "needed_for", "sentence"]
    assert names(fs.Need) == ["bytes_to_fetch", "unknown_sizes", "room_needed_bytes", "free_bytes", "enough_room"]
    assert names(fs.Progress) == ["pack", "state", "done_bytes", "total_bytes", "all_done_bytes", "all_total_bytes", "seconds_left", "text"]
    assert fs.PACK_STATES == ("ready", "missing", "downloading", "paused", "checking", "broken")
    for name in ("status", "need", "install", "pause", "resume", "cancel", "busy", "tools", "missing_for", "signals"):
        assert callable(getattr(fs, name)), name


def test_the_default_says_all_there():
    packs = fs.status()
    assert [p.name for p in packs] == ["engine_site", "model_whisper", "model_wav2vec2", "model_depth", "ffmpeg", "voice_tools", "voice_models",
                                       "model_moonshine", "matte_model", "blender"]
    assert all(p.state == "ready" and p.label and p.source and p.needed_for and p.sentence for p in packs)
    assert fs.need().bytes_to_fetch == 0 and fs.need().enough_room and not fs.busy()
    t = fs.tools()
    assert sorted(t) == KEYS and t["ffmpeg"] is None and all(t[k] for k in KEYS if k != "ffmpeg")
    assert t["engines"] == paths.engines_dir() and t["cache"] == paths.cache_dir() and t["depth"] == paths.depth_cache()
    assert fs.missing_for("make_video") == [] and fs.signals() is fs.signals()


def test_a_first_run_with_things_missing():
    s = fs.FakeSetup(missing=["engine_site", "blender"], broken=["model_depth"])
    assert {p.name: p.state for p in s.status()} == {"engine_site": "missing", "model_whisper": "ready", "model_wav2vec2": "ready",
                                                     "model_depth": "broken", "ffmpeg": "ready", "voice_tools": "ready",
                                                     "voice_models": "ready", "model_moonshine": "ready", "matte_model": "ready", "blender": "missing"}
    n = s.need()
    assert n.bytes_to_fetch == 3 * fs.GB + int(0.1 * fs.GB) and n.unknown_sizes == 1 and n.enough_room
    assert [p.size_bytes for p in s.status()][-1] == -1                    # Blender's size is not known
    t = s.tools()
    assert t["engine_site"] is None and t["blender"] is None and t["hf_home"] is None
    assert t["python"] and t["engines"] and t["depth"] and t["cache"]      # never None
    assert s.missing_for("make_video") == ["The editing engine", "How far away things are (depth)", "Blender"]
    assert s.missing_for("music_find") == ["The editing engine"]


def test_the_voice_follower_is_not_waited_for():
    s = fs.FakeSetup(missing=["model_moonshine"])
    assert s.tools() == fs.FakeSetup().tools() and all(s.missing_for(kind) == [] for kind in fs._NEEDS)


def test_install_returns_at_once_and_reports_by_signal():
    s = fs.FakeSetup(missing=["model_whisper", "model_depth"])
    seen = _watch(s)
    assert s.install() is None
    assert s.busy() and seen == []                                         # nothing has happened yet: it did not block
    try:
        s.install(); assert False
    except fs.Busy as e:
        assert str(e) == "busy"
    _pump(_ended(seen))
    assert seen[-1] == ("finished", True, "") and not s.busy() and all(p.state == "ready" for p in s.status())
    prog = [e[1] for e in seen if e[0] == "progress"]
    assert [p.pack for p in prog] == ["model_whisper"] * 21 + ["model_depth"] * 21
    assert prog[0].state == "downloading" and prog[20].state == "checking" and prog[20].done_bytes == prog[20].total_bytes
    totals = [p.all_done_bytes for p in prog]
    assert totals == sorted(totals) and prog[-1].all_done_bytes == prog[-1].all_total_bytes == int(0.9 * fs.GB) + int(0.1 * fs.GB)
    assert prog[0].text == "Fetching Hearing your words" and prog[0].seconds_left == -1
    states = [(e[1].name, e[1].state) for e in seen if e[0] == "pack"]
    assert states == [("model_whisper", "downloading"), ("model_whisper", "checking"), ("model_whisper", "ready"),
                      ("model_depth", "downloading"), ("model_depth", "checking"), ("model_depth", "ready")]
    assert s.tools()["hf_home"]


def test_install_with_nothing_to_do_still_finishes():
    s = fs.FakeSetup()
    seen = _watch(s)
    s.install(["blender"])
    _pump(_ended(seen))
    assert seen == [("finished", True, "")]


def test_an_unknown_size_is_minus_one_all_the_way():
    s = fs.FakeSetup(missing=["blender"])
    seen = _watch(s)
    s.install(["blender"])
    _pump(_ended(seen))
    prog = [e[1] for e in seen if e[0] == "progress"]
    assert all(p.total_bytes == -1 and p.all_total_bytes == -1 and p.seconds_left == -1 for p in prog) and prog[-1].done_bytes > 0


def test_pause_keeps_what_is_there_and_resume_carries_on():
    s = fs.FakeSetup(missing=["engine_site"], speed=20)
    seen = _watch(s)
    s.install()
    _pump(lambda: sum(1 for e in seen if e[0] == "progress") >= 5)
    s.pause(); s.pause()
    st = s.status()[0]
    assert st.state == "paused" and 0 < st.done_bytes < st.size_bytes and s.busy()
    assert seen[-1][0] == "progress" and seen[-1][1].state == "paused"
    count = len(seen)
    _pump(lambda: True); time.sleep(0.1); _app.processEvents()
    assert len(seen) == count                                              # paused means nothing moves
    s.resume()
    _pump(_ended(seen))
    assert seen[-1] == ("finished", True, "") and s.status()[0].state == "ready"
    done = [e[1].done_bytes for e in seen if e[0] == "progress"]
    assert done == sorted(done)                                            # it carried on; it did not start again


def test_cancel_stops_and_keeps_what_was_fetched_for_next_time():
    s = fs.FakeSetup(missing=["engine_site", "blender"], speed=20)
    seen = _watch(s)
    s.install()
    _pump(lambda: sum(1 for e in seen if e[0] == "progress") >= 5)
    s.cancel(); s.cancel()
    assert seen[-1][:2] == ("finished", False) and "kept" in seen[-1][2] and not s.busy()
    assert [e[0] for e in seen].count("finished") == 1
    st = s.status()[0]
    assert st.state == "missing" and st.done_bytes > 0
    kept, left = st.done_bytes, s.need().bytes_to_fetch
    assert left == 3 * fs.GB - kept
    seen.clear()
    s.install(["engine_site"])
    _pump(_ended(seen))
    assert seen[-1] == ("finished", True, "") and min(e[1].done_bytes for e in seen if e[0] == "progress") > kept
    assert s.status()[-1].state == "missing"                               # blender was not asked for this time


def test_a_pack_that_fails_its_check_is_broken_and_can_be_fetched_again():
    s = fs.FakeSetup(missing=["model_depth"], fail=["model_depth"])
    seen = _watch(s)
    s.install()
    _pump(_ended(seen))
    assert seen[-1][:2] == ("finished", False) and "again" in seen[-1][2]
    assert s.status()[3].state == "broken" and s.status()[3].done_bytes == 0 and not s.busy()
    seen.clear()
    s.install(["model_depth"])
    _pump(_ended(seen))
    assert seen[-1] == ("finished", True, "") and s.status()[3].state == "ready"


def test_no_room_is_said_before_anything_is_fetched():
    s = fs.FakeSetup(missing=["engine_site"], free_bytes=1 * fs.GB)
    seen = _watch(s)
    assert not s.need().enough_room
    try:
        s.install(); assert False
    except fs.NoRoom as e:
        assert "not enough room" in str(e) and "1.0 GB is free" in str(e)
    assert seen == [] and not s.busy() and s.status()[0].done_bytes == 0


def test_unknown_names_are_refused():
    for bad in (lambda: fs.FakeSetup(missing=["photoshop"]), lambda: fs.FakeSetup().install(["photoshop"]),
                lambda: fs.FakeSetup().missing_for("upload")):
        try:
            bad(); assert False
        except ValueError:
            pass


def test_tools_on_the_mac_use_the_one_cache_folder_of_amendment_2():
    t = fs.FakeSetup(system="mac", env={"HOME": "/Users/ann"}).tools()
    assert t["cache"] == "/Users/ann/Library/Caches/Studio" and t["depth"] == "/Users/ann/Library/Caches/Studio/depth"
    assert t["blender"].startswith("/Users/ann/Library/Application Support/Studio/runtime/blender/")
