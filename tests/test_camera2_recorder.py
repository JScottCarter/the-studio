"""The second camera's process, its link and its panel, with a made-up camera. SPDX-License-Identifier: GPL-3.0-or-later"""
import csv
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

import numpy as np
import pytest

pytest.importorskip("PySide6.QtMultimedia")
from PySide6.QtCore import QCoreApplication, QEvent, QSize
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QVideoFrameFormat
from PySide6.QtWidgets import QApplication

from studio.camera2 import finish, flash, known, link, panel, recorder

PixelFormat = QVideoFrameFormat.PixelFormat


@pytest.fixture
def app():
    return QApplication.instance() or QApplication(sys.argv[:1])


def until(app, ready, seconds=25):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "waited too long"
        app.processEvents()
        time.sleep(.01)


class Told:
    def __init__(self, l):
        self.saved, self.trouble = [], []
        l.saved.connect(self.saved.append)
        l.trouble.connect(lambda text, gone: self.trouble.append((text, gone)))


def rows(folder):
    with (folder / "cam2_frames.csv").open() as f:
        return list(csv.DictReader(f))


# ---- the choice of a picture size
class Form:
    def __init__(self, w, h, rate, pixel): self.w, self.h, self.rate, self.pixel = w, h, rate, pixel
    def resolution(self): return QSize(self.w, self.h)
    def maxFrameRate(self): return self.rate
    def pixelFormat(self): return self.pixel


def test_the_compressed_picture_is_chosen_and_never_a_slow_or_too_large_one():
    raw, jpeg = PixelFormat.Format_YUYV, PixelFormat.Format_Jpeg
    big = [Form(3840, 2160, 30, jpeg), Form(1920, 1080, 5, raw), Form(1920, 1080, 30, raw), Form(1920, 1080, 30, jpeg),
           Form(1280, 720, 30, jpeg), Form(1280, 720, 10, raw), Form(640, 480, 30, raw)]
    pick = recorder.choose_format(big, 1080)
    assert (pick.w, pick.rate, pick.pixel) == (1920, 30, jpeg)
    pick = recorder.choose_format(big, 720)
    assert (pick.w, pick.rate, pick.pixel) == (1280, 30, jpeg)
    assert recorder.choose_format([], 720) is None


def test_stamps_follow_the_camera_and_survive_a_clock_that_is_set_anew():
    s = recorder.Stamps()
    assert s.next(9_000_000, 10**9) == 0
    assert s.next(9_033_000, 10**9 + 41_000_000) == 33_000             # not the late arrival
    assert s.next(100, 10**9 + 66_000_000) == 66_000                   # the driver began again at zero
    assert s.next(33_100, 10**9 + 100_000_000) == 99_000
    assert s.next(33_100, 10**9 + 100_000_000) == 100_000              # never the same time twice
    s = recorder.Stamps()
    assert [s.next(None, t) for t in (5, 20_000_005)] == [0, 20_000]


# ---- the process
def test_a_recording_has_every_picture_and_the_missing_ones_leave_a_hole(app, tmp_path):
    l = link.Link()
    told = Told(l)
    pictures = []
    l.picture.connect(lambda *a: pictures.append(a))
    l.open("pretend:ppm=200,missing=80+81+82")
    until(app, lambda: l.live and pictures)
    assert l.record(tmp_path, {"after_main": .1, "how": "remembered"}) and not l.record(tmp_path)
    until(app, lambda: (tmp_path / "cam2_frames.csv").is_file())
    time.sleep(3)
    l.stop()
    until(app, lambda: told.saved)
    l.close()
    note = json.loads((tmp_path / "cam2.json").read_text())
    got = rows(tmp_path)
    assert note["done"] and note["lost"] == 0 and note["written"] == len(got) >= 80 and not told.trouble
    assert note["delay"] == {"after_main": .1, "how": "remembered"}
    steps = np.diff([int(r["stamp_us"]) for r in got])
    assert (steps > 100_000).sum() == 1 and np.median(steps) == pytest.approx(33_340, abs=20)
    if shutil.which("ffprobe"):
        _, _, pts = finish._source(shutil.which("ffprobe"), tmp_path / "cam2.mkv")
        assert len(pts) == len(got)                                     # nothing doubled to fill the hole


def test_when_studio_goes_away_the_file_is_closed_and_the_process_ends(app, tmp_path):
    l = link.Link()
    l.open("pretend:")
    until(app, lambda: l.live)
    l.record(tmp_path)
    until(app, lambda: (tmp_path / "cam2.json").is_file())
    time.sleep(1.5)
    process = l.process
    process.closeWriteChannel()
    until(app, lambda: process.state() == process.ProcessState.NotRunning)
    assert json.loads((tmp_path / "cam2.json").read_text())["done"] is True
    assert (tmp_path / "cam2.mkv").stat().st_size > 1000


def test_a_process_that_dies_or_hangs_in_a_take_is_told_once_and_can_start_again(app, tmp_path, monkeypatch):
    monkeypatch.setattr(link, "SILENT", 2)
    for spec in ("dies=60", "hangs=60"):
        folder = tmp_path / spec[:4]
        folder.mkdir()
        l = link.Link()
        told = Told(l)
        l.open("pretend:" + spec)
        until(app, lambda: l.live)
        assert l.record(folder)
        until(app, lambda: told.saved)
        assert len(told.trouble) == 1 and told.trouble[0][1] and "before the end" in told.saved[0]["problem"]
        assert json.loads((folder / "cam2.json").read_text())["done"] is True          # finish() does not wait for it
        l.open("pretend:")
        until(app, lambda: l.live)
        l.close()


def test_a_folder_that_cannot_be_written_does_not_block_the_next_take(app, tmp_path):
    l = link.Link()
    told = Told(l)
    l.open("pretend:")
    until(app, lambda: l.live)
    l.record(tmp_path / "missing")
    until(app, lambda: told.saved)
    assert "could not be recorded" in told.saved[0]["problem"]
    assert l.record(tmp_path)
    until(app, lambda: (tmp_path / "cam2_frames.csv").is_file())
    l.close()
    link.wait_for_all()


def test_a_program_that_is_not_there_is_said(app):
    l = link.Link(command=["/nowhere/python"])
    told = Told(l)
    l.open("pretend:")
    until(app, lambda: told.trouble)
    assert told.trouble[0][1] and l.process is None
    l.close()


# ---- the flash
def watched(delay, *, frames=30, noise=.0, gain=40, seed=1, late=.0):
    """What a camera sees of the flash window, with its own exposure lag."""
    rng = np.random.default_rng(seed)
    edges = .7 + np.concatenate([[0], np.cumsum(flash.STEPS)])
    t = np.arange(0, 11, 1 / frames) + rng.uniform(0, 1 / frames)
    seen = np.searchsorted(edges, t - delay, side="right")
    on = (seen % 2 == 1) & (seen < len(edges))
    level = 60 + gain * on + rng.normal(0, noise, len(t)) + 8 * np.sin(t / 3 + seed)
    arrive = t + rng.exponential(.003, len(t)) + late
    return [[int(5e12 + a * 1e9), float(v)] for a, v in zip(arrive, level)]


@pytest.mark.parametrize("a,b", [(.05, .05), (.05, .55), (.3, .1), (.08, .121)])
def test_the_flash_finds_the_difference_between_two_cameras(a, b):
    for seed in range(4):
        got = flash.compare(watched(a, seed=seed, noise=1), watched(b, seed=seed + 9, noise=1, gain=12, frames=25))
        assert got and got["after_main"] == pytest.approx(b - a, abs=.02)


def test_the_flash_says_nothing_when_it_cannot_tell():
    good = watched(.1)
    assert flash.compare(good, watched(.1, gain=0, noise=1)) is None    # it does not see the screen
    assert flash.compare(good, watched(.1, gain=4, noise=8)) is None    # drowned in noise
    assert flash.compare(good, good[:30]) is None
    assert flash.compare([], []) is None
    assert min(flash.STEPS[i] + flash.STEPS[i + 1] for i in range(len(flash.STEPS) - 1)) > .75     # flashes a second


# ---- the panel
class Settings(dict):
    def set(self, path, value): self[path] = value


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(known.paths, "data_dir", lambda: str(tmp_path / "data"))
    return tmp_path


class Lens:
    def id(self): return b""


def make(app, monkeypatch, cameras, chosen="pretend:"):
    monkeypatch.setattr(panel, "ALONE", 0)
    monkeypatch.setattr(panel.SecondCamera, "inputs", lambda self: list(cameras))
    settings = Settings({panel.SETTING: {"id": chosen, "name": "Side camera"}} if chosen else {})
    p = panel.SecondCamera(settings=settings)
    assert p.link.process is None                                       # nothing opens before the main camera does
    p.main_camera(Lens())
    return p, settings


def test_with_one_camera_nothing_is_shown_or_started(app, home, monkeypatch):
    p, _ = make(app, monkeypatch, [("aa", "Webcam")], chosen="")
    p.main = "aa"
    p.fill()
    assert p.isHidden() and p.link.process is None
    p.record(home)
    p.stop()
    p.close()
    assert not list(home.glob("cam2*"))


def test_a_missing_camera_stays_chosen_and_comes_back(app, home, monkeypatch):
    cameras = [("aa", "Webcam")]
    p, settings = make(app, monkeypatch, cameras, chosen="bb")
    opened = []
    monkeypatch.setattr(p.link, "open", lambda *a: opened.append(a))
    assert "not connected" in p.box.currentText() and "one camera until" in p.note.text() and not opened
    cameras.append(("bb", "Side camera"))
    p.fill()
    until(app, lambda: opened)
    assert opened == [("bb", 1080)] and settings[panel.SETTING]["id"] == "bb"
    assert p.box.currentText() == "Side camera"
    p.main = "bb"

    class Device:
        def id(self): return bytes.fromhex("bb")
    p.main_camera(Device())
    assert p.wanted == ("", "") and p.box.findData("bb") < 0            # never both
    p.close()


def test_a_take_through_the_panel_and_what_it_says(app, home, monkeypatch):
    known.put("", "pretend:", 1080, delay={"after_main": .2, "spread": .0, "how": "flash"})
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])
    until(app, lambda: p.link.live)
    folder = home / "staged"
    folder.mkdir()
    p.record(str(folder))
    assert p.recording and not p.box.isEnabled() and not p.check.isEnabled()
    until(app, lambda: (folder / "cam2.json").is_file())
    time.sleep(1)
    p.stop()
    until(app, lambda: not p.recording)
    assert "every picture" in p.note.text() and p.box.isEnabled()
    assert json.loads((folder / "cam2.json").read_text())["delay"]["how"] == "remembered"
    p.close()


def test_start_over_records_the_next_take_as_soon_as_the_last_file_is_closed(app, home, monkeypatch):
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])
    until(app, lambda: p.link.live)
    one, two = home / "one", home / "two"
    for folder in (one, two):
        folder.mkdir()
    p.record(one)
    until(app, lambda: (one / "cam2.json").is_file())
    time.sleep(.5)
    p.stop()
    p.record(two)                                                       # in the same moment
    until(app, lambda: (two / "cam2_frames.csv").is_file())
    assert p.recording and json.loads((one / "cam2.json").read_text())["done"] is True
    time.sleep(1)
    p.stop()
    until(app, lambda: not p.recording)
    assert rows(one) and rows(two)
    p.close()


def test_a_fault_in_the_panel_never_reaches_the_take(app, home, monkeypatch):
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])

    def broken(*_): raise RuntimeError("driver")
    monkeypatch.setattr(p.link, "record", broken)
    monkeypatch.setattr(p.link, "stop", broken)
    p.record(home)
    p.recording = True
    p.stop()
    p.main_frame(None)
    assert "driver" in p.note.text()
    p.close()


def test_the_camera_test_keeps_nothing_and_goes_down_to_a_smaller_picture(app, home, monkeypatch):
    monkeypatch.setattr(panel, "TEST_SECONDS", 3)
    monkeypatch.setattr(panel, "KEEPS_UP", .99)
    p, _ = make(app, monkeypatch, [("pretend:missing=100+110+120+130", "Side camera")], "pretend:missing=100+110+120+130")
    until(app, lambda: p.link.live)
    heights, folders, real = [], [], p.link.open
    monkeypatch.setattr(p.link, "open", lambda c, h: (heights.append(h), real("pretend:", h)))
    record = p.link.record
    monkeypatch.setattr(p.link, "record", lambda f, d=None: (folders.append(f), record(f, d))[1])
    time.sleep(2)
    p.start_test()
    until(app, lambda: len(folders) == 2 and p.test is None, 30)
    assert heights == [720] and p.height == 720 and "keep up" in p.note.text()
    from pathlib import Path
    assert not any(Path(f).exists() for f in folders)
    assert known.get("", "pretend:missing=100+110+120+130", 720)["check"]["needed"] is True
    p.close()


def test_verdicts():
    good = {"whole": 1., "pace": 30.}
    assert panel.verdict(good, 30, 30, 1080)[0] and panel.verdict(good, None, None, 1080)[0]
    ok, text = panel.verdict(good, 20, 30, 1080)
    assert not ok and "main camera" in text and "smaller" in text
    ok, text = panel.verdict({"whole": .8, "pace": 30.}, 30, 30, 720)
    assert not ok and "USB" in text
    ok, text = panel.verdict({**good, "behind": 60}, 30, 30, 1080)
    assert not ok and "Camera 2" in text                        # nothing lost yet, but a long take would lose some
    assert "More light" in panel.verdict({"whole": 1., "pace": 15.}, 30, 30, 1080)[1]


def test_the_flash_through_the_panel(app, home, monkeypatch):
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])
    until(app, lambda: p.link.live)
    p.start_flash()
    window = p.window_
    p.lights = {"main": watched(.1), "second": watched(.25, seed=3)}
    window.end(True)
    assert "behind the main camera" in p.note.text() and p.window_ is None
    found = known.delay("", "pretend:", 1080)
    assert found["how"] == "remembered" and found["after_main"] == pytest.approx(.15, abs=.02)
    p.start_flash()
    p.window_.end(False)
    assert "Nothing was measured" in p.note.text()
    p.close()
    link.wait_for_all()


def test_brightness():
    image = QImage(64, 36, QImage.Format_RGB32)
    image.fill(0xff808080)
    assert recorder.brightness(image) == pytest.approx(128, abs=1)


def test_a_camera_is_never_opened_during_a_take(app, home, monkeypatch):
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])
    opened = []
    monkeypatch.setattr(p.link, "open", lambda *a: opened.append(a))
    p.record(home)                                                      # before the camera had its first moment
    assert "one camera" in p.note.text()
    p.fill()
    p.open()
    for _ in range(20):
        app.processEvents()
        time.sleep(.01)
    assert not opened and "one camera" in p.note.text()
    p.stop()
    until(app, lambda: opened)
    p.close()


def test_a_full_disk_is_said_and_the_next_take_goes_on(app, home):
    if not os.path.exists("/dev/full"):
        pytest.skip("needs /dev/full")
    one, two = home / "one", home / "two"
    one.mkdir(); two.mkdir()
    (one / "cam2_frames.csv").symlink_to("/dev/full")
    each, said = link.Link(), []
    each.saved.connect(said.append)
    each.open("pretend:")
    until(app, lambda: each.live)
    each.record(one)
    end = time.monotonic() + 1.5
    until(app, lambda: time.monotonic() > end)
    each.stop()
    until(app, lambda: said)
    assert "time record" in said[0]["problem"] and not each.busy
    assert each.record(two)
    until(app, lambda: (two / "cam2.json").is_file())
    each.stop()
    until(app, lambda: len(said) == 2)
    assert not said[1]["problem"]
    each.close()
    link.wait_for_all()


def test_nothing_of_a_test_is_kept_when_the_camera_goes_off_in_it(app, home, monkeypatch):
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])
    until(app, lambda: p.link.live)
    p.start_test()
    folder = Path(p.test["folder"])
    until(app, lambda: (folder / "cam2_frames.csv").is_file())
    p.main_camera(None)
    assert p.leftover is None
    link.wait_for_all()
    until(app, lambda: not folder.exists())
    p.close()


def test_an_encoder_that_starts_late_and_never_says_so_gets_the_pictures(app, home, monkeypatch):
    """Seen on a slow Windows machine: it had room again, but the queue stayed full until the end of the take."""
    from io import StringIO
    from types import SimpleNamespace
    each = recorder.Recorder(app, StringIO())
    room, took = [], []
    each.input = SimpleNamespace(sendVideoFrame=lambda f: bool(room) and (took.append(f) or True))
    each.rec, each.got, each.lost, each.written = True, 0, 0, 0
    each.stamps, each.queue, each.fault = recorder.Stamps(), recorder.deque(), ""
    each.log = StringIO()
    picture = QImage(16, 16, QImage.Format_RGBA8888)
    from PySide6.QtMultimedia import QVideoFrame
    monkeypatch.setattr(recorder, "WAITING", 45)
    for n in range(100):
        if n == 60:
            room.append(1)
        each.keep(QVideoFrame(picture), n * 33333, n * 33_333_333)
    assert each.lost == 60 - recorder.WAITING and len(took) == 100 - each.lost and not each.queue
    each.rec = None
    each.watch.stop()


@pytest.fixture
def slow(app, home):
    """A recorder whose encoder takes only as many pictures as `room` says, and never asks for more."""
    from io import StringIO
    from types import SimpleNamespace
    from PySide6.QtMultimedia import QMediaRecorder, QVideoFrame
    each = recorder.Recorder(app, StringIO())
    each.watch.stop()
    each.room, each.closed, each.took = 0, [], []

    def take(frame):
        each.send()                                             # Qt may ask again from inside
        if len(each.took) >= each.room:
            return False
        each.took.append(frame.startTime())
        return True
    each.rec = SimpleNamespace(recorderState=lambda: QMediaRecorder.RecordingState, stop=lambda: each.closed.append("file"))
    each.input = SimpleNamespace(sendVideoFrame=take)
    each.saved = lambda: each.closed.append("saved")
    each.got = each.lost = each.written = 0
    each.stamps, each.queue, each.fault, each.log = recorder.Stamps(), recorder.deque(), "", StringIO()
    each.push.start()
    picture = QImage(16, 16, QImage.Format_RGBA8888)
    for n in range(20):
        each.keep(QVideoFrame(picture), 1 + n * 33333, 1 + n * 33_333_333)
    yield each
    each.push.stop()
    each.rec = each.input = None


def test_what_waits_at_the_stop_is_written_as_soon_as_there_is_room(app, slow):
    """Seen on a slow Windows machine: pictures that were safely kept were thrown away 5 seconds after the stop."""
    slow.stop()
    assert slow.behind == 20
    slow.stop_asked -= 20                                       # long ago, but the encoder still takes some
    slow.look()
    assert not slow.closed
    slow.room = 100
    until(app, lambda: slow.closed)
    assert len(slow.took) == len(set(slow.took)) == slow.written == 20 and not slow.lost


def test_a_stuck_encoder_or_a_studio_that_goes_away_does_not_wait_so_long(slow):
    slow.stop()
    slow.quit()                                                 # the window closes, Studio goes on: the same patience
    slow.stop_asked -= 8
    slow.moved -= 8
    slow.look()
    assert not slow.closed
    slow.quit(hurry=True)                                       # its last seconds begin now, not at the stop
    slow.look()
    assert not slow.closed
    slow.stop_asked -= 5
    slow.look()
    assert slow.closed == ["file"]
    slow.closing -= 7
    slow.look()
    assert slow.closed[-1] == "saved"


def test_an_encoder_that_takes_nothing_is_given_up(slow):
    slow.stop()
    slow.moved -= recorder.STUCK + 1
    slow.look()
    assert slow.closed == ["file"]


def test_the_time_limits_fit_together():
    usual, hurry = recorder.DRAIN_WITHIN + recorder.CLOSE_WITHIN, sum(recorder.HURRY)
    assert usual < link.UNSAVED and hurry < link.CLOSING / 1000 and usual + recorder.HURRY[1] < finish.CLOSING


def test_the_waiting_pictures_never_fill_the_memory():
    from PySide6.QtCore import QSize
    from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat
    form = QVideoFrameFormat.PixelFormat
    most = lambda kind: recorder.Recorder.most_waiting(QVideoFrame(QVideoFrameFormat(QSize(1920, 1080), kind)))
    assert most(form.Format_Jpeg) == recorder.WAITING and 45 <= most(form.Format_NV12) < 60


def test_the_encoder_is_started_once_before_the_first_take_and_leaves_nothing(app, home, tmp_path, monkeypatch):
    """On a slow Windows machine the first start took over 2 seconds of the first take."""
    from io import StringIO
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    each = recorder.Recorder(app, StringIO())
    each.do({"do": "open", "camera": "pretend:"})
    until(app, lambda: each.warm)
    folder = Path(each.scrap)
    until(app, lambda: not each.warm)
    until(app, lambda: not folder.exists())
    each.shut()
    each.do({"do": "open", "camera": "pretend:"})
    until(app, lambda: each.last_picture)
    assert each.warm is None and Path(each.scrap) == folder     # once for each process
    each.shut()
    each.watch.stop()


def test_a_take_that_begins_during_the_warm_up_is_whole(app, home, tmp_path):
    from io import StringIO
    each = recorder.Recorder(app, StringIO())
    each.do({"do": "open", "camera": "pretend:"})
    until(app, lambda: each.warm)
    each.do({"do": "record", "folder": str(tmp_path)})
    assert each.warm is None
    until(app, lambda: each.got > 30)
    each.stop()
    until(app, lambda: each.rec is None)
    note = json.loads((tmp_path / "cam2.json").read_text())
    assert note["done"] and not note["lost"] and not note["problem"] and note["written"] == note["got"]
    each.shut()
    each.watch.stop()


def test_the_studio_hears_of_the_camera_after_the_warm_up(app, home, monkeypatch):
    """A first start of the encoder that stands still must not look like a process that hangs."""
    from io import StringIO
    each, said = recorder.Recorder(app, StringIO()), []
    each.say = lambda kind, **more: said.append((kind, bool(each.warm)))
    each.do({"do": "open", "camera": "pretend:"})
    until(app, lambda: each.warm)
    assert "open" not in [kind for kind, _ in said]
    until(app, lambda: "open" in [kind for kind, _ in said])
    assert ("open", False) in said and ("open", True) not in said
    each.shut()
    each.watch.stop()


def test_a_studio_that_stood_still_does_not_blame_the_second_camera(app, tmp_path, monkeypatch):
    """Seen on a very slow Windows machine: the healthy process was ended in the take."""
    monkeypatch.setattr(link, "SILENT", 2)
    l = link.Link()
    told = Told(l)
    l.open("pretend:")
    until(app, lambda: l.live)
    assert l.record(tmp_path)
    until(app, lambda: (tmp_path / "cam2.json").is_file())
    end = time.monotonic() + 1.5
    until(app, lambda: time.monotonic() > end)
    time.sleep(5)
    l.look()                                                    # before anything that waits is read
    end = time.monotonic() + 1.5
    until(app, lambda: time.monotonic() > end)
    assert l.live and l.busy and not told.trouble
    l.stop()
    until(app, lambda: told.saved)
    assert not told.saved[0]["problem"] and told.saved[0]["got"] > 150
    l.close()
    link.wait_for_all()


def test_a_recorder_that_stood_still_does_not_blame_the_camera(app, home, monkeypatch):
    from io import StringIO
    monkeypatch.setattr(recorder, "NO_PICTURE", 1)
    each, said = recorder.Recorder(app, StringIO()), []
    each.say = lambda kind, **more: said.append(kind)
    each.do({"do": "open", "camera": "pretend:"})
    until(app, lambda: "open" in said)
    each.look()
    time.sleep(2.5)
    each.look()
    assert "problem" not in said and each.opened
    each.pretend.stop()                                         # but a camera that stops is still told
    until(app, lambda: "problem" in said, 6)
    each.shut()
    each.watch.stop()


def test_the_second_camera_waits_until_the_main_one_has_a_pace(app, home, monkeypatch):
    monkeypatch.setattr(panel, "ALONE", 1)
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])
    p.frames.clear()
    p.alone = None
    p.waits = 0
    opened = []
    monkeypatch.setattr(p.link, "open", lambda *a: opened.append(p.alone))
    p.wake.stop()
    p.open()
    assert not opened and p.wake.isActive()
    p.wake.stop()
    p.frames.extend(n * 33_333_333 for n in range(30))
    p.open()
    assert opened and 29 < opened[0] < 31
    p.frames.clear()
    p.alone = None
    for _ in range(panel.WAITS + 1):                            # and not for ever
        p.open()
    assert len(opened) == 2
    p.close()


class Clock:
    """The computer's own time, and `ahead` seconds more: a sleep that takes no time."""
    ahead = 0.

    def __getattr__(self, name): return getattr(time, name)
    def monotonic(self): return time.monotonic() + self.ahead


@pytest.fixture
def watched_camera(app, home, monkeypatch):
    from io import StringIO
    clock = Clock()
    monkeypatch.setattr(recorder, "time", clock)
    each, said = recorder.Recorder(app, StringIO()), []
    each.say = lambda kind, **more: said.append(kind)
    each.do({"do": "open", "camera": "pretend:"})
    until(app, lambda: "open" in said)
    each.watch.stop()
    each.look()
    yield each, said, clock
    each.shut()


def test_a_camera_that_pauses_and_returns_is_watched_again(app, watched_camera):
    each, said, clock = watched_camera
    each.gone("It stopped.")
    until(app, lambda: said.count("open") == 2)
    assert each.opened
    each.pretend.stop()
    for _ in range(4):
        clock.ahead += 1.4
        each.look()
    assert said.count("problem") == 2
    each.quitting, each.opened, each.last_picture = True, None, None
    each.pretend.timer.start()
    until(app, lambda: each.last_picture)
    assert each.opened is None


def test_a_sleep_does_not_put_the_last_picture_into_the_future(app, watched_camera):
    each, said, clock = watched_camera
    clock.ahead += 600
    each.pretend.tick()                                         # one picture is read before the look
    each.pretend.stop()
    each.look()
    assert each.last_picture <= clock.monotonic() and each.opened <= clock.monotonic()
    for _ in range(4):
        clock.ahead += 1.4
        each.look()
    assert "problem" in said


def test_a_computer_that_stutters_does_not_hide_a_dead_camera(app, watched_camera):
    each, said, clock = watched_camera
    each.pretend.stop()
    for n in range(30):
        clock.ahead += 1.6
        each.look()
        assert n > 15 or "problem" not in said
    assert "problem" in said


def test_the_words_of_qt_and_paths_stay_out_of_what_is_said(app, home):
    from io import StringIO
    each, said = recorder.Recorder(app, StringIO()), []
    each.say = lambda kind, **more: said.append(more.get("text") or more.get("problem"))
    each.watch.stop()
    each.camera_error(None, "[dshow @ 0x5] /dev/video0")
    each.last_picture = 1.
    each.do({"do": "record", "folder": str(home / "missing")})
    assert "Another program" in said[0] and "could not be recorded" in said[1] and not any("/" in s or "0x" in s for s in said)
    each.record_error(None, "[mkv @ 0x5]")
    assert each.fault == "The second camera could not be recorded." and "0x5" in each.detail


def test_the_link_is_neither_fooled_by_a_sleep_nor_by_stutter_nor_by_a_hang_after_the_camera_went(app, monkeypatch):
    from types import SimpleNamespace
    clock, killed = Clock(), []
    monkeypatch.setattr(link, "time", clock)
    lines = [b'{"is": "problem", "text": "Gone.", "fatal": true}\n']
    l = link.Link()
    l.process = SimpleNamespace(kill=lambda: killed.append(1), canReadLine=lambda: bool(lines), readLine=lambda: lines.pop(0))

    def wait(seconds, step):
        for _ in range(round(seconds / step)):
            clock.ahead += step
            l.look()
    l.live, l.patience, l.camera, l.heard = True, link.SILENT, "x", clock.monotonic()
    l.look()
    clock.ahead += 600
    l.heard = l.stopped = clock.monotonic()                     # a word was read, and Stop pressed, before the look
    l.look()
    assert l.heard <= clock.monotonic() and l.stopped <= clock.monotonic()
    l.stopped, l.stood = None, 0
    wait(24, 3)
    assert not killed
    wait(30, 3)
    assert killed                                               # every look came late, and no word for all that time
    killed.clear()
    l.busy, l.stopped = True, None
    l.read()                                                    # the camera went in a take, and then nothing more comes
    assert l.stopped and not l.live
    wait(30, 1)
    assert not killed
    wait(15, 1)
    assert killed
    l.process = None


def test_the_commands_are_read_from_the_pipe_itself_and_joined(monkeypatch):
    """On Windows a read that waits can hang a library that is loaded meanwhile."""
    parts = [b'{"do": "li', b'ght"}\n{"do": "stop"}\n{"do"', b': "quit"}', b""]
    monkeypatch.setattr(recorder.procs, "read_input", lambda fd: parts.pop(0))
    assert list(recorder.commands()) == [b'{"do": "light"}', b'{"do": "stop"}', b'{"do": "quit"}']
    into, out = os.pipe()
    monkeypatch.undo()
    os.write(out, b"one\ntwo")
    os.close(out)
    assert list(recorder.commands(into)) == [b"one", b"two"]
    os.close(into)


def test_the_card_hears_what_happened_to_camera_2_in_that_take_only(app, home, monkeypatch):
    p, _ = make(app, monkeypatch, [("pretend:", "Side camera")])
    monkeypatch.setattr(p.link, "record", lambda *a: True)
    monkeypatch.setattr(p, "fill", lambda: None)
    one, two = home / "one", home / "two"
    one.mkdir(); two.mkdir()
    p.record(one)
    p.trouble("Gone.", True)
    p.saved({"got": 0, "lost": 0, "problem": "The second camera stopped before the end of the take."})
    p.stop()
    assert p.trouble_in(one) == "Camera 2 recorded nothing in this take."
    (one / "cam2.mkv").write_bytes(b"something")
    assert p.trouble_in(one) == panel.STOPPED
    p.record(two)
    p.stop()
    p.saved({"got": 9, "lost": 0, "problem": ""})
    assert not p.trouble_in(two) and p.trouble_in(one)
    p.close()


def test_a_slow_camera_is_said_before_the_take(app, home, monkeypatch):
    """A laptop's camera gave 10 pictures a second in a real take, and nobody was told."""
    p, _ = make(app, monkeypatch, [("pretend:rate=10", "Side camera")], "pretend:rate=10")
    until(app, lambda: p.slow.text())
    assert "only 10 pictures a second" in p.slow.text() and "light" in p.slow.text() and p.slow.isVisibleTo(p)
    p.show_pace(29.9)
    assert not p.slow.text() and not p.slow.isVisibleTo(p)
    p.show_pace(10)
    p.main_camera(None)
    assert not p.slow.text()
    p.close()


def test_the_usual_pace_is_not_upset_by_a_pause():
    steps = [33_333_333] * 40
    steps[20] = 4 * 10 ** 9
    came = np.cumsum([0, *steps]).tolist()
    assert recorder.usual_pace(came) == 30 and recorder.usual_pace(came[:15]) is None and recorder.usual_pace([]) is None
