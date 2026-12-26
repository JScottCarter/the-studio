"""The part check, without PyTorch, Blender or a Windows policy. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import sys
import time
import types

import pytest
from PySide6.QtWidgets import QApplication

from studio.core.fakes.fake_setup import FakeSetup
from studio.setup import load_check, refusals
from studio.setup.load_check import CHECKING, FAILED, PASSED, WAITING, LoadCheck


@pytest.fixture(scope="module", autouse=True)
def app():
    return QApplication.instance() or QApplication([])


def _until(done, seconds=10):
    end = time.monotonic() + seconds
    while not done():
        QApplication.processEvents()
        assert time.monotonic() < end, "the part check did not get there"
        time.sleep(.002)


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(load_check, "BLOCK_WAIT", 0)


def _tools(tmp_path):
    site = tmp_path / "site"; site.mkdir(parents=True)
    (site / "good_part.py").write_text("x = 1\n")
    (site / "faulty_part.py").write_text("raise ImportError('a file is missing')\n")
    (site / "refused_part.py").write_text(
        "raise ImportError('DLL load failed while importing _C: An Application Control policy has blocked this file.')\n")
    (site / "numbered_part.py").write_text("e = OSError('refused'); e.winerror = 4551\nraise e\n")
    (site / "crashing_part.py").write_text("import os; os._exit(5)\n")
    return {"python": sys.executable, "engines": str(tmp_path), "engine_site": str(site), "blender": "blender"}


class _Child(load_check._Child):
    """Real for Python; answers for Blender."""
    blender = (0, "STUDIO_BLENDER_OK\n")

    def run(self, argv, env, cwd, seconds):
        if argv[0] != "blender": return super().run(argv, env, cwd, seconds)
        if isinstance(self.blender, Exception): raise self.blender
        return self.blender


def test_a_part_is_loaded_from_the_downloaded_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(load_check, "LIBRARIES", (("Good", "import good_part"),))
    assert load_check.try_parts(_tools(tmp_path), _Child()) == ""


@pytest.mark.parametrize("module, refused", [("faulty_part", False), ("refused_part", True),
                                             ("numbered_part", True), ("crashing_part", False)])
def test_the_part_that_does_not_load_is_named(tmp_path, monkeypatch, module, refused):
    monkeypatch.setattr(load_check, "LIBRARIES", (("Good", "import good_part"), ("PyTorch", "import " + module), ("Later", "import good_part")))
    said = load_check.try_parts(_tools(tmp_path), _Child())
    assert "PyTorch" in said and "Later" not in said and ("Windows blocked" in said) == refused


@pytest.mark.parametrize("answer, refused", [((1, "Error"), False), ((0, "nothing useful"), False),
                                             ((0xC0E90002, ""), True), ((0xC0E90002 - 2 ** 32, ""), True),
                                             (OSError("[WinError 4551] refused"), True), (FileNotFoundError("gone"), False)])
def test_blender_that_does_not_start_is_named(tmp_path, monkeypatch, answer, refused):
    monkeypatch.setattr(load_check, "LIBRARIES", ())
    child = _Child(); child.blender = answer
    said = load_check.try_parts(_tools(tmp_path), child)
    assert "Blender" in said and ("Windows blocked" in said) == refused


def test_a_part_that_is_blocked_once_is_tried_again_by_itself(tmp_path, monkeypatch):
    tools, mark = _tools(tmp_path), tmp_path / "tried"
    (tmp_path / "site" / "blocked_once.py").write_text(
        "import os\nif not os.path.exists(%r):\n    open(%r, 'w').close()\n    e = OSError('refused'); e.winerror = 4551\n    raise e\n"
        % (str(mark), str(mark)))
    monkeypatch.setattr(load_check, "LIBRARIES", (("PyTorch", "import blocked_once"),))
    assert load_check.try_parts(tools, _Child()) == "" and mark.exists()


@pytest.mark.parametrize("name", ["ffmpeg", "ffprobe"])
def test_ffmpeg_and_ffprobe_are_both_started(name):
    answers, ran, ffmpeg = {}, [], os.path.join("media", "ffmpeg.exe")

    class Child(_Child):
        def run(self, argv, env, cwd, seconds):
            part = os.path.basename(argv[0])
            ran.append(argv)
            answer = answers.get(part, (0, part[:-4] + " version 9.1"))
            if isinstance(answer, Exception): raise answer
            return answer
    assert load_check.try_media(ffmpeg, Child()) == ""
    assert ran == [[os.path.join("media", n + ".exe"), "-version"] for n in ("ffmpeg", "ffprobe")]
    answers[name + ".exe"] = OSError("[WinError 4551] refused")
    assert "Windows blocked FFmpeg" in load_check.try_media(ffmpeg, Child())
    assert [os.path.basename(a[0]) for a in ran].count(name + ".exe") == 3                 # a block is tried once more
    answers[name + ".exe"] = (1, "")
    said = load_check.try_media(ffmpeg, Child())
    assert "FFmpeg" in said and "Windows blocked" not in said


def test_an_ffmpeg_that_does_not_start_stops_only_what_needs_it(tmp_path, monkeypatch):
    from studio.shell.services import Services
    first, second = tmp_path / "ffmpeg.exe", tmp_path / "mine.exe"
    first.write_bytes(b"1"); second.write_bytes(b"22")
    tried = []
    monkeypatch.setattr(load_check, "try_media", lambda path, child: tried.append(path) or ("" if path == str(second) else "no ffmpeg"))
    ready, tools = types.SimpleNamespace(state="ready", name="x", version="1"), {"blender": "blender", "ffmpeg": str(first)}
    setup = types.SimpleNamespace(status=lambda: [ready], tools=lambda: tools, look_again=lambda: None)
    check = LoadCheck(setup, trial=lambda *a: "")
    svc = Services.__new__(Services); svc.check, svc.setup = check, setup
    check.start(); assert "is checking that FFmpeg" in svc.media_problem()      # not known yet is not a yes
    _until(lambda: check.state == PASSED and check.media_problem)
    assert svc.parts_ready() and svc.style_problem("none") == "" and svc.style_problem("style:x") == "no ffmpeg"
    check.start(); assert tried == [str(first)]                    # once for one ffmpeg
    tools["ffmpeg"] = str(second); check.start()
    assert check.media_problem == ""                               # the old answer is gone while the check still runs
    _until(lambda: len(tried) == 2 and check.state == PASSED and not check.media_trying); assert svc.media_problem() == ""
    check.start(again=True); _until(lambda: len(tried) == 3 and not check.media_trying)
    ready.state, tools["ffmpeg"] = "missing", str(first)           # recording needs no other part
    check.start_media(); _until(lambda: check.media_problem)
    tools["ffmpeg"] = None; check.start_media()
    assert svc.media_problem() == "" and len(tried) == 4
    check.stop()


def test_only_a_block_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(load_check, "LIBRARIES", ())
    for answer, times in (((1, "Error"), 1), ((0xC0E90002, ""), 2)):
        ran = []
        child = _Child()
        child.run = lambda argv, *a, answer=answer: ran.append(argv[0]) or (answer if argv[0] == "blender" else (0, "ALL"))
        load_check.try_parts(_tools(tmp_path / str(times)), child)
        assert ran.count("blender") == times


def test_what_the_person_is_told_fits_the_cause():
    assert refusals.kind("[WinError 4551] refused") == refusals.kind("", 0xC0E90002 - 2 ** 32) == refusals.BLOCKED
    assert refusals.kind("[WinError 126] x") == refusals.kind("", 0xC0000135) == refusals.MISSING_FILE
    assert refusals.kind("DLL load failed while importing _C: The specified module could not be found.") == refusals.MISSING_FILE
    assert refusals.kind("No module named 'x'", 1) == refusals.kind("WinError 1265") == ""
    for why in (refusals.BLOCKED, refusals.MISSING_FILE, ""):
        said = refusals.sentence("PyTorch", why)
        assert "PyTorch" in said and "Check again" in said and "internet" not in said and "turn" not in said.lower()


def test_a_blender_that_was_blocked_can_be_checked_again(tmp_path):
    from studio.setup.tests.test_setup_api import World, _install
    answers = [refusals.Refused("stopped by Windows"), "Blender 5.2.3 LTS"]

    def runner(path):
        answer = answers.pop(0)
        if isinstance(answer, Exception): raise answer
        return answer
    with World() as w:
        setup = w.make(blender_runner=runner)
        assert _install(setup) == (True, "")
        check = LoadCheck(setup, trial=lambda tools, child: "")
        check.start()
        assert check.state == FAILED and check.problem.startswith("Windows blocked Blender")
        check.start()
        assert check.state == FAILED and len(answers) == 1          # not asked again until the person says so
        check.start(again=True); _until(lambda: check.state == PASSED)


def test_it_waits_for_the_parts_and_remembers_only_a_pass(tmp_path):
    keep, asked, answers = str(tmp_path / "packs" / "load_check.json"), [], ["Windows blocked PyTorch", ""]

    def trial(tools, child):
        asked.append(tools); return answers.pop(0)
    setup = FakeSetup(missing=["blender"])
    check = LoadCheck(setup, keep, trial)
    check.start()
    assert check.state == WAITING and not asked
    setup.install(); _until(lambda: not setup.busy())
    check.start()
    assert check.state == CHECKING
    _until(lambda: check.state == FAILED)
    assert check.problem == "Windows blocked PyTorch" and not os.path.exists(keep)
    check.start()                                             # not asked again until the person says so
    assert check.state == FAILED and len(asked) == 1
    check.start(again=True); _until(lambda: check.state == PASSED)
    assert check.problem == "" and len(asked) == 2

    later = LoadCheck(setup, keep, trial)
    later.start()
    assert later.state == PASSED and len(asked) == 2          # the next start of the app runs nothing


def test_another_blender_is_checked_again(tmp_path):
    asked, chosen = [], {"blender": "/one/blender"}
    setup = FakeSetup()
    layout = setup.tools
    setup.tools = lambda: dict(layout(), **chosen)
    for name in ("one", "two"):
        (tmp_path / name).write_text(name * 3)
    chosen["blender"] = str(tmp_path / "one")
    check = LoadCheck(setup, str(tmp_path / "keep.json"), lambda tools, child: asked.append(tools["blender"]) or "")
    check.start(); _until(lambda: check.state == PASSED)
    chosen["blender"] = str(tmp_path / "two")
    check.start(); _until(lambda: check.state == PASSED)
    assert asked == [str(tmp_path / "one"), str(tmp_path / "two")]


def _two_blenders(tmp_path, trial):
    chosen, setup = {}, FakeSetup()
    layout = setup.tools
    setup.tools = lambda: dict(layout(), **chosen)
    for name in ("one", "two"): (tmp_path / name).write_text(name * 3)

    def choose(name): chosen["blender"] = str(tmp_path / name)
    choose("one")
    return choose, LoadCheck(setup, str(tmp_path / "keep.json"), trial)


def test_a_blender_that_failed_is_not_accepted_after_another_one_passed(tmp_path):
    asked = []

    def trial(tools, child):
        asked.append(os.path.basename(tools["blender"]))
        return "Windows blocked Blender" if asked[-1] == "one" else ""
    choose, check = _two_blenders(tmp_path, trial)
    check.start(); _until(lambda: check.state == FAILED)
    choose("two"); check.start(); _until(lambda: check.state == PASSED)
    choose("one"); check.start(); _until(lambda: check.state != CHECKING)
    assert (check.state, check.problem) == (FAILED, "Windows blocked Blender")
    assert asked == ["one", "two"]                            # its answer is known: not started again unasked
    check.start(again=True); _until(lambda: check.state == FAILED)
    assert asked == ["one", "two", "one"]


def test_going_back_to_a_failed_blender_during_a_check_does_not_wait_for_ever(tmp_path):
    from threading import Event
    go = Event()

    def trial(tools, child):
        if os.path.basename(tools["blender"]) == "one": return "Blender did not start"
        go.wait(5); return ""
    choose, check = _two_blenders(tmp_path, trial)
    check.start(); _until(lambda: check.state == FAILED)
    choose("two"); check.start()
    assert check.state == CHECKING
    choose("one"); check.start(); go.set()                    # changed back before the second one has answered
    _until(lambda: check.state == FAILED)
    assert check.problem == "Blender did not start"


def test_closing_the_app_ends_the_child(tmp_path, monkeypatch):
    monkeypatch.setattr(load_check, "LIBRARIES", (("Slow", "import time; time.sleep(60)"),))
    tools = _tools(tmp_path)
    setup = FakeSetup(); setup.tools = lambda: tools
    check = LoadCheck(setup)
    check.start(); _until(lambda: check._child and check._child._process)
    process, begun = check._child._process, time.monotonic()
    check.stop()
    assert process.poll() is not None and time.monotonic() - begun < 5


def test_it_waits_as_long_as_blender_may_take_to_answer(app, caplog):
    """It gave up after 40 seconds while Blender was still starting for the first time."""
    from studio.setup import tools
    assert load_check.LOOK_SECONDS > 2 * tools.VERSION_SECONDS
    ready = types.SimpleNamespace(state="ready", name="x")
    setup = types.SimpleNamespace(status=lambda: [ready], tools=lambda: {"blender": None}, blender_problem=lambda: "")
    check = load_check.LoadCheck(setup)
    for _ in range(2 * tools.VERSION_SECONDS * 4): check._begin()
    assert check.state == load_check.CHECKING
    for _ in range(200): check._begin()
    assert check.state == load_check.FAILED and "could not read its version" in caplog.text      # and the app's log says so
    check.stop()


def test_ones_own_ffmpeg_is_tried_while_the_parts_still_come(tmp_path, monkeypatch):
    from studio.core.fakes import fake_providers, fake_runner
    from studio.shell.download import Downloader
    from studio.shell.services import Services
    mine = tmp_path / "ffmpeg.exe"; mine.write_bytes(b"1")
    monkeypatch.setattr(load_check, "try_media", lambda path, child: "blocked")
    setup = FakeSetup(missing=["blender"])
    setup.busy = lambda: True
    check = LoadCheck(setup, trial=lambda *a: "")
    svc = Services(fake_runner.FakeRunner(speed=0), fake_providers.FakeProviders(delay_ms=0), setup, check=check)
    bar = Downloader(svc)
    setup.tools = lambda: {"ffmpeg": str(mine)}
    bar._setting_changed("folders.ffmpeg", str(tmp_path))
    _until(lambda: svc.media_problem() == "blocked")
    assert check.state == WAITING
    check.stop()


def test_clearing_ones_own_ffmpeg_puts_the_studios_on_the_bar():
    from studio.core.fakes import fake_providers, fake_runner
    from studio.shell.download import Downloader
    from studio.shell.services import Services
    setup = FakeSetup()
    check = LoadCheck(setup, trial=lambda *a: "")
    svc = Services(fake_runner.FakeRunner(speed=0), fake_providers.FakeProviders(delay_ms=0), setup, check=check)
    bar = Downloader(svc)
    assert bar.total_bytes() == 0
    setup._state["ffmpeg"], setup._done["ffmpeg"] = "missing", 0
    bar._setting_changed("folders.ffmpeg", "")
    assert bar.total_bytes() == 100_000_000 and bar.done_bytes() == 0
    check.stop()
