"""The Podcast page: its choices, its request, and what it does with a finished podcast. SPDX-License-Identifier: GPL-3.0-or-later"""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import wave

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.rooms import podcast_plan as plan  # noqa: E402

# Two parts: 20 s of music, 48 s of the first with two stretches taken out, a gap of 2 s, 30 s of the second, music to 130 s.
PARTS = [{"take": "takes/a_take_01.wav", "from": 3.0, "to": 61.0, "at": 20.0, "until": 68.0, "keep": [[3.0, 13.0], [15.0, 35.0], [43.0, 61.0]]},
         {"take": "takes/b_take_01.wav", "from": 1.0, "to": 31.0, "at": 70.0, "until": 100.0, "keep": [[1.0, 31.0]]}]


@pytest.mark.parametrize("seconds, place, back", [
    (0, (1, None), 0),                  # the music before the first part
    (19.9, (1, None), 0),
    (20, (1, 3.0), 20),                 # the first word
    (25, (1, 8.0), 25),
    (30, (1, 15.0), 30),                # exactly on a join: the stretch that begins
    (49.5, (1, 34.5), 49.5),
    (50, (1, 43.0), 50),
    (67, (1, 60.0), 67),
    (68, (2, None), 70),                # the gap between two parts
    (69.9, (2, None), 70),
    (70, (2, 1.0), 70),
    (99, (2, 30.0), 99),
    (100, (2, 31.0), 100),              # the last word, and the music after it
    (130, (2, 31.0), 100),
])
def test_a_time_in_the_podcast_and_back(seconds, place, back):
    assert plan.to_take(seconds, PARTS) == place
    assert plan.to_podcast(*place, PARTS) == back


@pytest.mark.parametrize("part, at, seconds", [
    (1, 0.5, 20), (1, 14.0, 30), (1, 13.0, 30), (1, 36.0, 50), (1, 42.9, 50),       # before the first word, and inside what was taken out
    (1, 61.0, 68), (1, 500.0, 68), (2, 0.0, 70), (2, 31.5, 100)])
def test_a_moment_that_was_taken_out(part, at, seconds):
    assert plan.to_podcast(part, at, PARTS) == seconds


def test_every_moment_of_the_voice_survives_both_ways():
    for tenth in range(200, 1000):
        s = tenth / 10
        if not 68 <= s < 70: assert abs(plan.to_podcast(*plan.to_take(s, PARTS), PARTS) - s) < 0.002, s


def test_typed_times():
    assert [plan.typed(t) for t in ("1:05", "0:41.5", " 75 ", "1:02:03", "12:00")] == [65, 41.5, 75, 3723, 720]
    assert [plan.typed(t) for t in ("", "abc", "1:75", "1:99:00", "-3", "1:", ":30", "nan", "1:2:3:4")] == [None] * 9
    assert [plan.clock(s) for s in (0, 59.99, 65, 3723)] == ["0:00", "0:59", "1:05", "1:02:03"]


def test_first_picks():
    pick = lambda *rows: plan.first_picks(rows)
    assert pick(("takes/a_take_9.wav", 60, "good"), ("takes/a_take_10.wav", 60, None), ("takes/b_take_01.wav", 30, "quiet")) == {
        "takes/a_take_10.wav", "takes/b_take_01.wav"}
    assert pick(("takes/a_take_01.wav", 60, "good"), ("takes/a_take_02.wav", 60, "silent"), ("takes/a_take_03.wav", 8, "good")) == {"takes/a_take_01.wav"}
    assert pick(("takes/a_take_01.wav", 60, "silent")) == set()


def test_takes_with_the_microphone_only_and_their_extra_tracks(tmp_path):
    (tmp_path / "takes").mkdir()
    for f in ("T_take_01.wav", "T_take_02.wav", "T_take_02.voice_second.wav", "T_take_02.voice_raw.wav", "T_take_03.wav", "mine.mp3"): (tmp_path / "takes" / f).write_bytes(b"x")

    class Project:
        usable_takes = staticmethod(lambda: [])
        path = staticmethod(lambda f: str(tmp_path / f))
    assert [r[0] for r in plan.recordings(Project)] == ["takes/mine.mp3", "takes/T_take_01.wav", "takes/T_take_02.wav", "takes/T_take_03.wav"]
    Project.sound_takes = staticmethod(lambda: [{"file": "takes/T_take_02.wav", "seconds": 9.0, "text_starts": 3.5}, {"file": "takes/T_take_03.wav", "flag": "BAD"}])
    assert plan.recordings(Project) == [("takes/mine.mp3", None, 0.0), ("takes/T_take_01.wav", None, 0.0), ("takes/T_take_02.wav", 9.0, 3.5)]


def test_the_request():
    c = plan.choices(None)
    c["parts"] = [{"take": "takes/b.wav", "on": True, "start": 2.5, "end": None}, {"take": "takes/x.wav", "on": False, "start": None, "end": None},
                  {"take": "takes/a.wav", "on": True, "start": None, "end": 50.0}]
    c["cuts"] = {"takes/a.wav": [[4.0, 5.0]]}
    c["chapters"] = [{"title": "Two", "take": "takes/a.wav", "at": 9.0}, {"title": "Gone", "take": "takes/x.wav", "at": None}, {"title": "One", "take": "takes/b.wav", "at": None}]
    for name in ("intro", "between", "outro"): c["music"][name].update(file="podcast/sounds/m.mp3", under_before=30)
    c["bed"].update(file="podcast/sounds/b.mp3", off=[1])
    e = plan.request(c, {"takes/a.wav": 1.7})
    assert e["parts"] == [{"take": "takes/b.wav", "start": 2.5, "end": None, "text_starts": 0.0, "script": None, "cuts": []},
                          {"take": "takes/a.wav", "start": None, "end": 50.0, "text_starts": 1.7, "script": None, "cuts": [[4.0, 5.0]]}]
    assert e["chapters"] == [{"title": "One", "part": 1, "at": None}, {"title": "Two", "part": 2, "at": 9.0}]
    assert [m["place"] for m in e["music"]] == [0, 1, 2]
    assert [(m["under_before"], m["under_after"]) for m in e["music"]] == [(0, 8), (30, 4), (30, 0)] and e["music"][1]["length"] == 600
    assert e["bed"]["parts"] == [2] and e["target"] is None and e["cover"] is None and e["strength"] == "auto"
    documented = json.loads((ROOT / "docs/PODCAST.md").read_text(encoding="utf-8").split("```json")[1].split("```")[0])
    assert set(e) <= set(documented) and set(e["parts"][0]) == set(documented["parts"][0])
    assert set(e["music"][0]) == set(documented["music"][0]) and set(e["bed"]) == set(documented["bed"]) and set(e["pauses"]) == set(documented["pauses"])
    c["parts"][0]["on"] = False                                    # one part: nothing can be between
    e = plan.request(c, {}, blend=False)
    assert [m["place"] for m in e["music"]] == [0, 1] and e["bed"]["parts"] == [] and e["blend"] is False       # and "not under part 1" cannot be chosen, or seen
    c.update(chapters=[], target={"on": True, "from": 7, "to": 9})
    assert plan.request(c, {})["chapters"] == [] and plan.request(c, {})["target"] == [7, 9]


def test_damaged_choices_are_left_out():
    c = plan.choices({"parts": [3, {"take": 4}, {"take": "takes/a.wav", "on": 1, "start": "x"}], "gap": "wide", "pauses": 4, "music": {"intro": {"level": float("nan"), "start": 4}},
                      "cuts": {"takes/a.wav": [[3, 1], [1, 2], "x"], "b": 7}, "chapters": "no", "strength": "huge", "new": 1})
    assert c["parts"] == [{"take": "takes/a.wav", "on": True, "start": None, "end": None}] and c["cuts"] == {"takes/a.wav": [[1.0, 2.0]]}
    assert c["gap"] == 0.6 and c["pauses"] == plan.CHOICES["pauses"] and c["chapters"] is None and c["strength"] == "auto" and "new" not in c
    assert c["music"]["intro"]["level"] == -2 and c["music"]["intro"]["start"] == 4
    assert plan.choices([1]) == plan.choices(None) and plan.CHOICES["parts"] == []


def _account(**more):
    request = {"parts": [{"take": p["take"], "start": None, "end": None, "text_starts": 0, "cuts": []} for p in PARTS], "gap": 0.6, "music": [], "title": "Kept", "chapters": None}
    request["parts"][0]["cuts"] = [[35.0, 43.0], [50.0, 50.4]]
    slip = {"part": 1, "start": 20.0, "end": 22.0, "at": 35.0, "text": "so the so the", "kind": "restart", "sure": True, "cut": False}
    return dict({"version": 1, "request": request, "files": {"mp3": "Kept.mp3", "notes": "Kept - show notes.txt", "wav": None}, "seconds": 130.0, "channels": 1,
                 "check": {"lufs": -16.0, "true_peak": -1.4, "ok": True, "problems": []}, "target": "long", "parts": PARTS, "pauses": {"count": 3, "seconds": 2.0},
                 "slips": [slip, dict(slip, start=35.2, end=43.1, at=None, cut=True), dict(slip, part=2, start=5.0, end=None, at=74.0, kind="script")],
                 "chapters": [{"title": "Hello", "part": 1, "at": None, "seconds": 0.0}, {"title": "Second", "part": 2, "at": None, "seconds": 70.0}],
                 "warnings": []}, **more)


def _write(project, name, account):
    folder = Path(project, "podcast", name); folder.mkdir(parents=True, exist_ok=True)
    (folder / "podcast.json").write_text(account if isinstance(account, str) else json.dumps(account), encoding="utf-8")
    return "podcast/" + name


def test_the_account(tmp_path):
    a = plan.read(str(tmp_path), _write(tmp_path, "v001", _account(files={"mp3": "../../x.mp3", "notes": "n.txt", "wav": "C:\\x.wav"}, target="far", new=3,
                                                                    slips=[None, {"part": 9, "start": 1}, {"part": 1, "start": 1}], chapters=[{"part": 0}, {"title": "A", "part": 2, "at": 11.0}])))
    assert a["files"] == {"notes": "n.txt"} and a["target"] is None and len(a["slips"]) == 1 and a["slips"][0]["end"] is None
    assert [(x["title"], x["seconds"]) for x in a["chapters"]] == [("A", 80.0)]
    for bad in ("", "{", "[]", "null", '{"version": 1}', _account(version=2), _account(parts=[]), _account(parts=[3]), _account(seconds="long"),
                _account(parts=[dict(PARTS[0], keep=[[5, 1]])])):
        _write(tmp_path, "v002", bad)
        with pytest.raises(ValueError, match="could not be read"): plan.read(str(tmp_path), "podcast/v002")
    with pytest.raises(ValueError): plan.read(str(tmp_path), "podcast/v009")
    (tmp_path / "podcast/v010").mkdir(); (tmp_path / "podcast/sounds").mkdir()               # an unfinished one counts for the next number only
    assert plan.versions(str(tmp_path)) == [(2, "podcast/v002"), (1, "podcast/v001")] and plan.next_folder(str(tmp_path)) == "podcast/v011"
    assert plan.next_folder(str(tmp_path / "nothing")) == "podcast/v001"


def test_making_it_again_changes_only_the_cuts(tmp_path):
    a = plan.read(str(tmp_path), _write(tmp_path, "v001", _account()))
    before = copy.deepcopy(a)
    same = plan.again(a, {1})                                       # nothing changed: the builder may have moved the cut a little
    assert same["parts"][0]["cuts"] == [[35.2, 43.1], [50.0, 50.4]]
    more, back = plan.again(a, {0, 1}), plan.again(a, set())
    assert more["parts"][0]["cuts"] == [[20.0, 22.0], [35.2, 43.1], [50.0, 50.4]] and back["parts"][0]["cuts"] == [[50.0, 50.4]]
    more["parts"][0]["cuts"] = a["request"]["parts"][0]["cuts"]
    assert more == a["request"] and a == before
    named = plan.again(a, {1}, [{"title": "New", "part": 2, "at": 4.0, "seconds": 9}])
    assert named["chapters"] == [{"title": "New", "part": 2, "at": 4.0}]
    c = plan.choices(None)
    plan.adopt(c, named, True)
    assert c["cuts"] == {PARTS[0]["take"]: [[35.2, 43.1], [50.0, 50.4]]} and c["chapters"] == [{"title": "New", "take": PARTS[1]["take"], "at": 4.0}]
    with pytest.raises(ValueError): plan.again(dict(a, request={}), set())


def _sound(path, seconds, level=0.2, rate=16000):
    x = np.sin(np.arange(int(seconds * rate)) * 2 * np.pi * 220 / rate) * level
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(rate)
        f.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe")
def test_sound_marks_are_measured(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT), QT_QPA_PLATFORM="offscreen")
    for name, level in (("good", 0.2), ("quiet", 0.01), ("loud", 3.0), ("silent", 0.0)): _sound(tmp_path / (name + ".wav"), 3, level)
    (tmp_path / "broken.wav").write_bytes(b"not a sound")
    code = ("import sys, os; from studio.rooms.podcast_parts import measure; import shutil\n"
            "tools = shutil.which('ffmpeg'), shutil.which('ffprobe')\n"
            "for n in ('good', 'quiet', 'loud', 'silent', 'broken'): print(n, measure(os.path.join(sys.argv[1], n + '.wav'), tools))")
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, env=env, timeout=60)
    assert out.stdout.splitlines() == ["%s (3.0, '%s')" % (n, n) for n in ("good", "quiet", "loud", "silent")] + ["broken None"], out.stderr


def test_the_podcast_page(tmp_path):
    """In a process of its own: other tests make a Qt app that cannot have windows."""
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(tmp_path / "home"),
               QT_QPA_PLATFORM="offscreen", QT_OPENGL="software")
    proc = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=120, env=env, text=True, errors="replace")
    assert proc.returncode == 0 and "page passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


def _walk(root):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QGuiApplication, QImage, QWheelEvent
    from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit, QPushButton, QScrollArea

    from studio.project.store import Project
    from studio.rooms import podcast, podcast_files, podcast_parts
    from studio.shell import services
    from studio.shell.window import MainWindow

    app = QApplication([])
    svc = services.default(speed=0)
    svc._projects_dir = str(root)
    svc.parts_ready, svc.extras_missing, svc.shown = (lambda: True), (lambda *names: []), []
    svc.show_file = svc.shown.append

    def until(true, what=""):
        end = time.monotonic() + 20
        while not true():
            assert time.monotonic() < end, what or "waited too long"
            app.processEvents(); time.sleep(.002)

    # ---- the real player: another file, while one plays, opens at its own moment
    for name in "ab": _sound(root / (name + ".wav"), 9)
    sound, heard = podcast_parts.Sound(app), []
    sound.moved.connect(lambda at: heard.append((sound.path[-5:], at)))
    sound.play(str(root / "a.wav"), 2.0, "a"); until(lambda: sound.position() > 2.1 and sound.on("a"))
    sound.play(str(root / "b.wav"), 5.0, "b"); until(lambda: sound.position() > 5.1 and sound.on("b") and not sound.on("a"))
    assert ("a.wav", 0.0) not in heard
    sound.pause(); assert not sound.on(); at = sound.position()
    sound.seek(1.0); until(lambda: sound.position() == 1.0 and at > 5)
    sound.stop(); assert sound.path == ""

    marks = {}
    podcast_parts.measure = lambda path, tools, started: marks.get(os.path.basename(path), (60.0, "good"))
    podcast.media_tools = lambda *_: ("ffmpeg", "ffprobe")
    podcast_parts.Sound.play = lambda self, path, at=0.0, key=None: (setattr(self, "key", key), setattr(self, "path", path), setattr(self, "fake_at", at), self.changed.emit())
    podcast_parts.Sound.on = lambda self, key=None: self.key is not None and key in (None, self.key)
    podcast_parts.Sound.position = lambda self: getattr(self, "fake_at", 0.0)
    podcast_parts.Sound.seek = lambda self, seconds: setattr(self, "fake_at", seconds)
    podcast_parts.Sound.pause = lambda self: self.stop()

    def new_project(name, *takes):
        p = Project.create(name, str(root))
        for t in takes: _sound(p.path("takes/" + t), 0.1)
        return p

    project = new_project("Talk", "Talk_part1_take_01.wav", "Talk_part1_take_02.wav", "Talk_part1_take_03.wav", "Talk_part1_take_04_BAD.wav", "Talk_part2_take_01.wav")
    marks.update({"Talk_part1_take_02.wav": (70.0, "silent"), "Talk_part1_take_03.wav": (5.0, "good")})
    Path(project.path("takes/takes_log.csv")).write_text("take,file,text_starts_at_seconds\n1,Talk_part2_take_01.wav,3.3\n1,x.wav,oops\n", encoding="utf-8")
    win = MainWindow(svc, show_first_run=False)
    win.resize(900, 600); win.show()
    win.set_project(project, "podcast")
    room = win.rooms["podcast"]
    find = lambda name, where=None, kind=QPushButton: (where or room).findChild(kind, name)
    ticks = lambda: [os.path.basename(r.take) for r in room.parts.rows if r.tick.isChecked()]
    assert win.rail["podcast"].text() == "Podcast" and win.top_title.text() == "Podcast: Talk"
    from studio.project import store
    project.refresh(); project.save()                     # as a saved take does
    card = win.library._card(store.summary(project.folder))              # four good ones and no video: not "No recording yet"
    assert (card.pill.word, card.open_btn.text(), card.summary["sound_takes"]) == ("Sound recorded", "Open podcast", 4)

    # ---- the recordings: the newest good one of each script, never a silent one
    until(lambda: all(r.mark for r in room.parts.rows))
    assert [os.path.basename(r.take) for r in room.parts.rows] == ["Talk_part1_take_01.wav", "Talk_part1_take_02.wav", "Talk_part1_take_03.wav", "Talk_part2_take_01.wav"]
    assert ticks() == ["Talk_part1_take_01.wav", "Talk_part2_take_01.wav"] and room.make.isEnabled()
    one, silent, _, two = room.parts.rows
    assert two.starts == 3.0 and silent.pill.word == "Silent" and "Very short" in room.parts.rows[2].info.text()
    assert not one.first.isVisible()
    one.play.click()
    assert one.play.text() == "Stop" and one.first.isVisible()
    room.sound.fake_at = 0.7; one.first.click(); assert one.start is None              # so near the top that it is the top
    room.sound.fake_at = 4.25; one.first.click(); assert one.start == 4.0
    room.sound.fake_at = 50.0; one.last.click(); assert one.end == 50.25
    one.play.click()
    assert one.first.text() == "From the top" and "from 0:04 to 0:50 of 1:00" in one.info.text()
    one.last.click(); assert one.end is None and not one.last.isVisible()
    one.play.click(); assert room.sound.fake_at == 4.0; one.play.click()
    two.up.click(); two.up.click(); two.up.click()
    assert room.parts.rows[0] is two and not two.up.isEnabled()
    for name in ticks(): next(r for r in room.parts.rows if r.take.endswith(name)).tick.click()
    assert not room.make.isEnabled() and room.make_msg.text() == "Tick at least one recording first."
    one.tick.click(); two.tick.click()

    # ---- files from somewhere else are copied, never moved, and Edit keeps its own choice
    away = root / "away"; away.mkdir()
    long = away / ("A very long name of a recording made on a phone in the garden_BAD.wav")
    _sound(long, 0.1); _sound(away / "hush.wav", 0.1); marks["hush.wav"] = (90.0, "silent")
    project.data["chosen_take"] = "takes/keep_me.mp4"
    room.pick = lambda *a: [str(long), str(away / "hush.wav")]
    room.add_recordings()
    assert not room.make.isEnabled() and "copying" in room.make_msg.text()
    until(lambda: room._work is None and all(r.mark for r in room.parts.rows))
    added = [r for r in room.parts.rows if r.take.startswith("takes/A very")]
    assert len(added) == 1 and len(os.path.basename(added[0].take)) <= 41 and added[0].tick.isChecked() and long.is_file()
    assert "takes/hush.wav" not in [r.take for r in room.parts.rows if r.tick.isChecked()] and "no sound" in room.parts.said.text()
    assert project.data["chosen_take"] == "takes/keep_me.mp4"
    added[0].tick.click()

    # ---- voice, music and the episode
    assert not room.blend.isVisibleTo(room)
    os.makedirs(project.path("takes/air")); _sound(project.path("takes/air/Talk_part1_take_01.wav"), 0.1); room.update_make()
    assert room.blend.isVisibleTo(room)
    find("echo", kind=QCheckBox).click(); room.strength.buttons["strong"].click()
    room.lengths["comma"].setValue(35)
    song, bed = away / "Song.mp3", away / "Bed.mp3"
    song.write_bytes(b"song"); bed.write_bytes(b"bed")
    room.pick = lambda *a: [str(song)]
    for key in ("intro", "between", "outro"):
        find("choose_" + key).click(); until(lambda: room._work is None)
    room.pick = lambda *a: [str(bed)]
    find("choose_bed").click(); until(lambda: room._work is None)
    assert sorted(os.listdir(project.path("podcast/sounds"))) == ["Bed.mp3", "Song.mp3"] and song.is_file()             # the same file once
    slot = room.music.slots["between"]
    slot.before.setCurrentIndex(slot.before.findData(60)); slot.before.activated.emit(2); slot.start.setValue(12); slot.length.setValue(45)
    slot.level_db.setValue(-5); assert slot.level.currentText() == "My own number"
    slot.level.setCurrentIndex(slot.level.findData(2)); slot.level.activated.emit(0); assert slot.level_db.value() == 2
    find("under_2", kind=QCheckBox).click()
    wheel = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    app.sendEvent(slot.start, wheel); assert slot.start.value() == 12                                                # the wheel is for the page
    picture = QImage(600, 400, QImage.Format_ARGB32); picture.fill(Qt.transparent); picture.save(str(away / "cover.png"))
    room.pick = lambda *a: [str(away / "cover.png")]
    find("choose_cover").click(); until(lambda: room._work is None)
    said = room.cover_note.text()
    assert all(x in said for x in ("not square", "smaller than 1400", "transparent"))
    fine = QImage(3000, 3000, QImage.Format_RGB32); fine.fill(Qt.white); fine.save(str(away / "fine.jpg"))
    assert podcast_files.cover_problem(str(away / "fine.jpg")) == "" and "could not be read" in podcast_files.cover_problem(str(song))
    for name, text in (("podcast_title", "Garden: talk"), ("podcast_show", "My show"), ("podcast_author", "Someone")):
        find(name, kind=QLineEdit).setText(text); find(name, kind=QLineEdit).editingFinished.emit()
    room.texts["description"].setPlainText("Two\nlines"); room.texts["description"].editingFinished.emit()
    find("target", kind=QCheckBox).click(); room.low.setValue(1); room.high.setValue(3)

    # ---- the request, the job, and the message in another room
    sent = []
    start = svc.start_job
    svc.start_job = lambda kind, params, folder: (sent.append((kind, copy.deepcopy(params), folder)), start(kind, params, folder))[1]
    room.make.click()
    win.go("script")
    until(lambda: room.job is not None and not room.view.running())
    app.processEvents()
    assert win.notice_text.text() == "The podcast is ready. Open Podcast to listen to it." and win.job_room is None
    kind, params, folder = sent[0]
    e = params["episode"]
    assert (kind, params["out"], folder) == ("podcast", "podcast/v001", project.folder)
    assert [(p["take"], p["start"], p["text_starts"]) for p in e["parts"]] == [("takes/Talk_part2_take_01.wav", None, 3.0), ("takes/Talk_part1_take_01.wav", 4.0, 0.0)]
    assert e["echo"] and e["strength"] == "strong" and e["blend"] and e["pauses"] == {"on": True, "sentence": .65, "comma": .35, "hesitation": .2}
    assert e["music"][1] == {"file": "podcast/sounds/Song.mp3", "place": 1, "start": 12, "length": 45, "level": 2, "under_before": 60, "under_after": 4, "under_level": -22}
    assert e["bed"]["parts"] == [1] and e["target"] == [1, 3] and e["cover"] == "podcast/sounds/cover.png" and e["description"] == "Two\nlines"
    assert all("\\" not in f and not os.path.isabs(f) for f, _ in plan.files_in(e))

    # ---- the finished podcast
    win.go("podcast")
    done = room.done
    assert room.stack.currentWidget() is done and done.title.text() == "Version 1 is ready" and "length you asked for" in done.summary.text()
    assert not done.pick_row.isVisibleTo(room) and not done.draft() and not done.undo.isVisible()
    done.make.click(); assert "Nothing is changed" in win.notice_text.text() and len(sent) == 1
    find("show_file").click(); find("copy_notes").click()
    assert svc.shown[0].endswith("Garden talk.mp3") and "made up" in QGuiApplication.clipboard().text()
    find("play_slip", done).click()
    assert room.sound.key == ("slip", 0) and room.sound.fake_at == 20 + 18 - 2
    leave = find("leave_out", done, QCheckBox)
    assert not leave.isChecked()                                                      # nothing is ticked for the person
    leave.click(); assert done.make.text() == "Make it again without these"
    times = lambda: [x.text() for x in done.chapter_card.findChildren(QLineEdit, "chapter_time")]
    names = lambda: [x.text() for x in done.chapter_card.findChildren(QLineEdit, "chapter_title")]
    assert times() == ["0:00", "1:20"]
    box = done.chapter_card.findChildren(QLineEdit, "chapter_title")[1]
    box.setText("The second"); box.textEdited.emit("The second")
    box = done.chapter_card.findChildren(QLineEdit, "chapter_time")[0]
    box.setText("0:30x"); box.editingFinished.emit(); assert box.text() == "0:00" and "1:30" in done.note.text()
    box.setText("0:30"); box.editingFinished.emit(); app.processEvents(); app.processEvents()
    assert times()[0] == "0:30" and done.chapters[0] == {"title": "Part 1", "part": 1, "at": 12.0}
    done.bar.go(45.0); find("add_chapter", done).click()
    assert names() == ["Part 1", "New chapter", "The second"] and times()[1] == "0:45"
    done.chapter_card.findChildren(QPushButton, "delete_chapter")[0].click()
    assert names() == ["New chapter", "The second"]

    win.go("edit"); win.go("podcast")                                                # what is not made yet is still there
    assert names() == ["New chapter", "The second"] and find("leave_out", done, QCheckBox).isChecked()
    done.make.click()
    until(lambda: not room.view.running() and done.version == "podcast/v002")
    again = copy.deepcopy(sent[1][1]["episode"])
    assert again["parts"][0].pop("cuts") == [[20.0, 23.0]] and e["parts"][0].pop("cuts") == []
    assert again.pop("chapters") == [{"title": "New chapter", "part": 1, "at": 27.0}, {"title": "The second", "part": 2, "at": None}] and e.pop("chapters") is None
    assert again == e                                                                # everything else stays as it was
    assert find("leave_out", done, QCheckBox).isChecked() and done.draft() is None and done.which.count() == 2
    find("play_slip", done).click()
    assert room.sound.path == project.path("takes/Talk_part2_take_01.wav") and room.sound.fake_at == 18.0       # it is out: heard in the recording
    find("leave_out", done, QCheckBox).click(); assert "brought back" in done.changes.text()
    done.undo.click(); assert done.draft() is None

    # ---- another version, and back: what was ticked is still ticked
    leave = lambda: find("leave_out", done, QCheckBox)
    leave().click(); assert not leave().isChecked()
    for folder in ("podcast/v001", "podcast/v002"): done.which.setCurrentIndex(done.which.findData(folder)); done.which.activated.emit(0); assert done.version == folder
    assert not leave().isChecked() and done.draft()
    done.undo.click(); assert done.draft() is None

    # ---- back to the choices: the cut and the chapters are kept there, and can be taken back
    find("change").click()
    assert room.stack.currentWidget() is room.setup and "1 slip left out" in room.parts.rows[0].info.text() and "your own 2" in room.chapter_note.text()
    room.parts.rows[0].whole.click(); find("suggest_chapters").click()
    assert not room.choices["cuts"] and room.choices["chapters"] is None

    # ---- older, damaged and vanished
    _write(project.folder, "v003", "{ half a file"); (Path(project.folder) / "podcast/v004").mkdir()
    room.refresh(); find("open_last").click()
    assert "could not be read" in done.summary.text() and not done.bar.button.isEnabled() and not done.slips.isVisibleTo(room)
    done.open(project, "podcast/v001"); assert done.title.text() == "Version 1 is ready" and done.which.count() == 3
    assert done.bar.button.isEnabled() and done.slips.isVisibleTo(room)
    os.remove(project.path("podcast/v001/Garden talk.mp3")); os.remove(project.path("podcast/v001/Garden talk.wav"))
    done.open(project, "podcast/v001"); assert not done.bar.button.isEnabled()
    os.remove(project.path("podcast/sounds/Bed.mp3")); room.show_setup()
    assert "“Bed.mp3”" in room.parts.said.text() and room.choices["bed"]["file"] == ""
    for size in ((900, 600), (1280, 820)):                                           # nothing is cut off at the side
        win.resize(*size)
        for page in (room.setup, done):
            room.stack.setCurrentWidget(page); app.processEvents()
            for more in room.setup.findChildren(QPushButton):
                if more.objectName().startswith("more_") and more.text() == "More" and more.isVisibleTo(room): more.click()
            app.processEvents(); app.processEvents()
            assert room.findChild(QScrollArea).horizontalScrollBar().maximum() == 0, size
    room.show_setup()
    room.save()

    # ---- it is all there the next time, and a new project begins with the last show and music
    other = new_project("Second", "Second_take_01.wav")
    win.set_project(other, "podcast")
    assert room.texts["show"].text() == "My show" and room.texts["title"].text() == "" and room.music.slots["intro"].name.text() == "Song.mp3"
    assert not os.path.exists(other.path("podcast"))                                 # looking at the page copies nothing
    assert not slot.after.isEnabled()
    until(lambda: room.parts.rows[0].mark)
    svc.jobs.speed = 1.0
    room.make.click(); until(lambda: room.view.running())
    assert os.listdir(other.path("podcast/sounds")) == ["Song.mp3"] and sent[-1][1]["episode"]["music"][0]["file"] == "podcast/sounds/Song.mp3"
    room.view.stop.click(); until(lambda: not room.view.running())
    assert "finished podcast stays" in room.view.end_text.text()
    room.view.back_btn.click(); assert room.stack.currentWidget() is room.setup and not room.last.isVisible()
    again = Project.open(project.folder)
    win.set_project(again, "podcast")
    assert room.choices["parts"][0]["take"] == "takes/Talk_part2_take_01.wav" and room.texts["title"].text() == "Garden: talk" and room.lengths["comma"].value() == 35
    assert ticks() == ["Talk_part2_take_01.wav", "Talk_part1_take_01.wav"] and room.parts.rows[1].start == 4.0

    # ---- a job that fails, and closing while one runs
    svc.jobs.scenario, svc.jobs.speed = "fail", 0
    room.make.click(); until(lambda: not room.view.running())
    assert "last finished podcast" in room.view.kept_text.text() and again.data["last_job"]["status"] == "failed"
    win.go("edit"); win.go("podcast"); assert room.stack.currentWidget() is room.view                # why it failed is still there
    room.view.back_btn.click()
    def full(*_): raise OSError("the disk is full")
    record, again.record_job = again.record_job, full
    room.make.click(); until(lambda: not room.view.running()); app.processEvents()
    assert win.job_room is None                                                                    # a full disk does not hold the window
    again.record_job = record
    room.view.back_btn.click()
    svc.job_busy = lambda: True; room.update_make(); assert "busy" in room.make_msg.text(); del svc.job_busy
    svc.jobs.speed = 1.0; room.update_make(); room.make.click(); assert room.view.running()
    win.close(); assert win.isVisible()
    until(lambda: not win.isVisible())


if __name__ == "__main__":
    _walk(Path(sys.argv[1]))
    print("page passed")


@pytest.mark.parametrize("count, seconds, words", [
    (1, 0.9, "0:15 long. 1 long pause was made shorter, which saved 1 second."), (2, 0.3, "0:15 long. 2 long pauses were made shorter."),
    (3, 5.4, "0:15 long. 3 long pauses were made shorter, which saved 5 seconds."), (0, 0, "0:15 long.")])
def test_how_much_the_pauses_saved(count, seconds, words):
    from studio.rooms.podcast_done import DonePage
    assert DonePage._words({"seconds": 15, "target": None, "pauses": {"count": count, "seconds": seconds}}) == words
