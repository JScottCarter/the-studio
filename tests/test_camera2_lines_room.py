"""Which camera was faced, and choosing cameras after the take in the Edit room. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from studio.camera2 import facing, lines_page
from studio.camera2.after import After
from studio.project.store import Project

FF = shutil.which("ffmpeg")
LINES = [{"text": "One is here.", "from": 0, "to": 3, "camera": 1}, {"text": "Two.", "from": 3, "to": 6, "camera": 2},
         {"text": "Three.", "from": 6, "to": 9, "camera": 1}]


def head(degrees, tilt=0, size=40):
    """YuNet's five points for a made-up head."""
    a, t = np.radians([degrees, tilt])
    points = np.array([[-.5, -.4, 0], [.5, -.4, 0], [0, .1, .45], [-.4, .6, 0], [.4, .6, 0]]) * size
    x = points[:, 0] * np.cos(a) + points[:, 2] * np.sin(a)
    y = points[:, 1]
    return np.stack([x * np.cos(t) - y * np.sin(t), x * np.sin(t) + y * np.cos(t)], 1).ravel() + 100


def test_a_turn_of_the_head_is_seen_and_a_tilt_is_not():
    turns = [facing.turned(head(d)) for d in (0, 10, 20, 35, 50)]
    assert turns[0] < .01 and turns == sorted(turns) and turns[3] - turns[1] > facing.CLEAR
    assert facing.turned(head(-35)) == pytest.approx(turns[3])
    assert facing.turned(head(0, tilt=20)) < .01 and facing.turned(np.zeros(10)) is None


def views(*degrees_and_gap):
    """(main, second) with 3 pictures a second, 3 s for each angle, the second camera 40 degrees to the side"""
    each = [d for d in degrees_and_gap for _ in range(9)] + [degrees_and_gap[-1]]
    return [facing.turned(head(d)) for d in each], [facing.turned(head(d - 40)) for d in each]


def test_only_a_line_said_to_the_other_camera_is_suggested():
    assert facing.suggest(LINES, *views(0, 40, 0)) == (set(), set())
    assert facing.suggest(LINES, *views(40, 0, 0)) == ({0, 1}, set())
    assert facing.suggest(LINES, *views(20, 20, 20)) == (set(), set())           # between the two
    assert facing.suggest(LINES, *views(90, 40, 0))[0] == set()                  # faced neither
    main, second = views(40, 40, 0)
    main[3] = 0.                                                                 # one bad reading
    assert facing.suggest(LINES, main, second) == ({0}, set())


def test_without_faces_it_says_that_it_cannot_tell():
    main, second = views(40, 40, 0)
    second[:7] = [None] * 7
    assert facing.suggest(LINES, main, second) == (set(), {0})
    assert facing.suggest(LINES, [], []) == (set(), {0, 1, 2})


@pytest.mark.skipif(not FF, reason="needs ffmpeg")
def test_a_file_is_read_and_can_be_stopped(tmp_path):
    clip = tmp_path / "a clip.mp4"
    subprocess.run([FF, "-v", "error", "-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=4", str(clip)], check=True)
    seen = facing.look(clip, FF)
    assert len(seen) == 12 and set(seen) == {None}
    stop = threading.Event()
    stop.set()
    with pytest.raises(facing.Stopped):
        facing.look(clip, FF, stop)
    with pytest.raises(ValueError):
        facing.look(tmp_path / "absent.mp4", FF)


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from studio.shell import services
    from studio.shell.window import MainWindow
    p = Project.create("Two", str(tmp_path))
    take = os.path.join(p.folder, "takes", "Two_take_01.mp4")
    os.makedirs(os.path.dirname(take), exist_ok=True)
    open(take, "wb").write(b"take")
    p.refresh()
    svc = services.default(speed=0)
    svc.setup.tools = lambda: {}
    win = MainWindow(svc, show_first_run=False)
    win.set_project(p, "edit")
    yield SimpleNamespace(win=win, room=win.rooms["edit"], take=take, project=p)
    win.close()
    win.deleteLater()


def film(take, **more):
    notes = lines_page.notes_file(take)
    os.makedirs(os.path.dirname(notes), exist_ok=True)
    open(notes[:-5] + ".mp4", "wb").write(b"side")
    info = {"schema": 2, "covers": [0, 9], "gaps": [], "spans": [[3, 6]], "spans_from": "script marks", "lines": LINES, "delay": None, **more}
    open(notes, "w", encoding="utf-8").write(json.dumps(info))
    return notes


def test_the_button_is_there_only_for_a_take_with_lines(window):
    button = window.room.line_cameras
    assert button.isHidden()
    for more, hidden in (({}, False), ({"lines": []}, True), ({"schema": 1}, True), ({"lines": [{"text": 3}]}, True)):
        film(window.take, **more)
        window.room.refresh()
        assert button.isHidden() == hidden, more


def test_choices_are_saved_for_the_next_video(window, monkeypatch):
    notes = film(window.take)
    before = open(notes, encoding="utf-8").read()
    monkeypatch.setattr(lines_page.TakeLines, "exec", lambda page: lines_page.QDialog.Accepted)
    window.room.choose_cameras()
    assert open(notes, encoding="utf-8").read() == before                       # nothing changed, nothing written

    def pick(page):
        page.ticks[2].click()
        return lines_page.QDialog.Accepted
    monkeypatch.setattr(lines_page.TakeLines, "exec", pick)
    window.room.choose_cameras()
    info = json.loads(open(notes, encoding="utf-8").read())
    assert info["spans"] == [[3, 9]] and [x["camera"] for x in info["lines"]] == [1, 2, 2]
    assert info["spans_from"] == "your choices" and info["delay"] is None
    assert "Make the video again" in window.win.notice_text.text()


def test_suggestions_come_while_the_page_is_open(window, monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel
    film(window.take)
    window.room.services.setup.tools = lambda: {"ffmpeg": "ffmpeg"}
    monkeypatch.setattr(facing, "compare", lambda *a: ({0}, {2}))
    said = []

    def wait(page):
        for _ in range(200):
            if "could not tell" in page.looking.text(): break
            QTest.qWait(10)
        said.extend(x.text() for x in page.findChildren(QLabel))
        assert page.chosen() == {1}
        return lines_page.QDialog.Rejected
    monkeypatch.setattr(lines_page.TakeLines, "exec", wait)
    window.room.choose_cameras()
    assert said.count(facing.FACED) == 1 and "could not tell which camera you faced in 1 of 3 lines" in " ".join(said)


def test_the_record_room_says_what_became_of_the_second_camera(window, monkeypatch):
    from PySide6.QtWidgets import QLabel
    record = window.win.rooms["record"]

    def shown():
        record.set_project(window.project)
        record.refresh()
        return " ".join(x.text() for x in record.takes.findChildren(QLabel))
    monkeypatch.setattr(After, "visit", lambda *a: None)
    staged = Path(window.take).parent / "own"
    staged.mkdir()
    (staged / "cam2.json").write_text("{}")
    window.project.takes()[0]["recording"] = window.project.rel(str(staged / "recording.json"))
    line = After()
    monkeypatch.setattr("studio.rooms.record.after", lambda: line)
    line.now = window.project, staged, window.project.takes()[0]["file"], None
    line.percent = 40
    assert "Preparing camera 2, 40%." in shown()
    line.now = None
    (staged / "cam2_done.json").write_text('{"problem": "The second camera recorded nothing."}')
    assert "The second camera recorded nothing." in shown()
    film(window.take)
    assert "Two cameras." in shown() and "recorded nothing" not in shown()
    (staged / "cam2_done.json").write_text('{"got": 97, "lost": 3}')
    assert "Two cameras. Camera 2 lost 3 of 100 pictures." in shown()
    (staged / "cam2_done.json").write_text('{"got": 97, "lost": 0, "pace": 10.0}')
    assert "Camera 2 gave only 10 pictures a second." in shown()
    (staged / "cam2_done.json").write_text('{"got": 97, "lost": 0, "marks_lost": true}')
    assert "Choose them in Edit" in shown()
