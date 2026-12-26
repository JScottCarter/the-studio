"""Whole takes in the recording window: Qt's own recorder and FFmpeg, with a made-up camera and microphone.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

PARTS = ("whole", "over", "lost", "sound", "practice", "keys", "late", "light", "killed", "second", "still", "twins", "dies")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs FFmpeg")
@pytest.mark.parametrize("part", PARTS)
def test_take(tmp_path, part):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1",
               QT_FFMPEG_DECODING_HW_DEVICE_TYPES=",", QT_FFMPEG_ENCODING_HW_DEVICE_TYPES=",")
    for key in ("TEMP", "TMP", "HOME", "APPDATA", "LOCALAPPDATA", "STUDIO_HOME", "USERPROFILE"):
        env[key] = str(tmp_path)
    child = subprocess.run([sys.executable, "-B", __file__, part, str(tmp_path)], env=env, cwd=tmp_path,
                           capture_output=True, text=True, timeout=60)
    if "NO ENCODER" in child.stdout:
        pytest.skip("this Qt cannot write H.264 here")
    if part == "killed":
        assert child.returncode == -9 or os.name == "nt", child.stdout + child.stderr
        child = subprocess.run([sys.executable, "-B", __file__, "recover", str(tmp_path)], env=env, cwd=tmp_path,
                               capture_output=True, text=True, timeout=60)
    assert child.returncode == 0 and "take checks passed" in child.stdout, child.stdout + child.stderr


def exercise(part, work):
    from PySide6.QtCore import QObject, QTimer, Qt, Signal
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QLabel
    from PySide6.QtMultimedia import QVideoFrame, QVideoFrameInput
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    from studio.project.store import Project
    from studio.rooms import capture, take_files
    from studio.shell import theme

    app = QApplication([])
    app.setStyleSheet(theme.qss("dark"))
    app.setQuitOnLastWindowClosed(False)
    errors = []

    def report(kind, value, tb):
        errors.append(value)
        sys.__excepthook__(kind, value, tb)
    sys.excepthook = report
    capture.picture_check = lambda image: ""

    class Mic(QObject):
        """Delivers a quiet tone in real time, 20 ms at once."""
        readyRead = Signal()

        def __init__(self, device, fmt, owner):
            super().__init__(owner)
            self.fmt, self.sent = fmt, 0
            self.timer = QTimer(self, interval=20)
            self.timer.setTimerType(Qt.PreciseTimer)
            self.timer.timeout.connect(self.readyRead)

        def setBufferSize(self, size): pass

        def start(self):
            self.begun = time.perf_counter()
            self.timer.start()
            return self

        def readAll(self):
            due = int((time.perf_counter() - self.begun) * 48000) - self.sent
            first, self.sent = self.sent, self.sent + due
            return b"".join(struct.pack("<h", int(6000 * math.sin(i * math.pi / 60))) for i in range(first, first + due))

        def stop(self): self.timer.stop()

    capture.QAudioSource = Mic

    class Source(capture.Devices):
        """The Studio's own class, with generated pictures in place of a camera."""
        def __init__(self, d):
            self.dialog, self.audio, self.stream, self.used = d, None, None, {}
            self.mic = SimpleNamespace(id=lambda: b"mic", description=lambda: "Mic",
                                       isFormatSupported=lambda fmt: fmt.channelCount() == 1)
            self.lens = SimpleNamespace(id=lambda: b"lens", description=lambda: "Lens")
            self.cams, self.inputs = [self.lens], [self.mic]
            self.devices = SimpleNamespace(videoInputs=lambda: self.cams, audioInputs=lambda: self.inputs,
                                           defaultVideoInput=lambda: self.lens, defaultAudioInput=lambda: self.mic)
            self.timer = QTimer(d, interval=33)
            self.timer.setTimerType(Qt.PreciseTimer)
            self.timer.timeout.connect(self.shoot)
            self.video, self.closed_until = None, 0
            self.list()

        def preview(self):
            if self.check():
                self.video = QVideoFrameInput(self.dialog)
                self.dialog.session.setVideoFrameInput(self.video)
                self.timer.start()

        def stop_preview(self):
            self.timer.stop()
            self.dialog.session.setVideoFrameInput(None)

        def shoot(self):
            image = QImage(320, 180, QImage.Format_RGBA8888)
            image.fill(Qt.darkCyan)
            if part == "killed":                            # a real camera's picture fills the file. A plain one waits in memory
                image = QImage(os.urandom(320 * 180 * 4), 320, 180, QImage.Format_RGBA8888).copy()
            frame = QVideoFrame(image)
            now = time.perf_counter_ns() // 1000
            frame.setStartTime(now)
            frame.setEndTime(now + 33000)
            if self.dialog.phase in capture.BUSY and time.monotonic() > self.closed_until:
                self.video.sendVideoFrame(frame)
            if part == "light":
                self.dialog.sink.setVideoFrame(frame)           # the way a camera's picture comes: every listener gets it
            else:
                self.dialog.frame(frame)

    def until(what, seconds=40):                             # a virtual machine takes long to check a file
        end = time.monotonic() + seconds
        while not what():
            assert time.monotonic() < end and not errors, (d.phase, d.status.text(), d.problem, errors)
            QTest.qWait(10)

    class Kept(dict): set = dict.__setitem__                 # one that keeps choices
    settings = (Kept if part == "light" else dict)({"record.countdown": 1, "record.tail": 1, "record.pace": 240})
    parent = QWidget()
    parent.services = SimpleNamespace(settings=settings)
    if part in ("second", "dies"):
        from studio.camera2 import panel
        panel.ALONE = 1
        side = "pretend:dies=150" if part == "dies" else "pretend:"
        settings["record.second_camera"] = {"id": side, "name": "Side camera"}
        panel.SecondCamera.inputs = lambda self: [(b"lens".hex(), "Lens"), (side, "Side camera")]
    if part == "recover":
        p = Project.open(next(str(f.parent) for f in work.rglob("project.json")))
        file, = take_files.unfinished_captures(p.folder)
        target, info = take_files.recover(file.parent, take_files.media_tools())
        rel = take_files.register(p, target, file.parent, info)
        assert info["recovered"] and info["seconds"] > 4 and p.takes()[0]["file"] == rel, info
        assert not list(take_files.unfinished_captures(p.folder)) and file.is_file()
        print("take checks passed")
        return
    p = Project.create("Demo", str(work))
    takes = Path(p.folder) / "takes"
    text = "One two three. Four five six."
    take_files.save_script(p, text if part in ("whole", "practice") else text * 12)
    d = capture.Capture(parent, p, {}, Source)
    d.show()

    def ready():
        d.check.click()
        until(lambda: d.phase == "ready")
        assert "Ready to record" in d.status.text()

    def begin():
        d.start.click()
        end = time.monotonic() + 8
        while d.phase == "starting" and time.monotonic() < end:
            QTest.qWait(10)
        if d.phase != "countdown" and "ncoder" in d.status.text() + str(d.problem):
            print("NO ENCODER", d.status.text())
            sys.exit(0)
        assert d.phase == "countdown", (d.phase, d.status.text())

    if part == "whole":
        ready()
        begin()
        assert d.overlay.isVisible() and d.overlay.text() == "1" and d.pause.text() == "Skip countdown"
        assert d.stop.isVisible() and not d.start.isVisible() and not d.cameras.isEnabled()
        until(lambda: d.phase == "recording")
        assert not d.overlay.isVisible()
        QTest.keyClick(d, Qt.Key_M)
        until(lambda: d.phase == "tail")                    # the last word was reached by the pace alone
        assert "Hold still" in d.overlay.text() and d.stop.text() == "Stop now"
        until(lambda: d.carded)
        assert d.phase == "ready" and d.saved == "takes/Demo_take_01.mp4" and "Take 1 is saved" in d.card.heading.text()
        entry, = p.takes()
        timing = json.loads((Path(p.path(entry["recording"])).parent / "timing.json").read_text())
        words = entry["text_starts"]
        assert .8 < words < 1.6 and len(entry["markers"]) == 1 and words <= entry["markers"][0] < words + .5, entry
        assert words + 1 + 1 < entry["seconds"] < words + 6, entry
        assert abs(entry["audio_offset"]) < .1 and not entry["ended_early"], entry
        assert timing["picture"]["rate"] and p.chosen_take() == d.saved
        assert settings == {"record.countdown": 1, "record.tail": 1, "record.pace": 240}
        d.card.bad_button.click()
        assert p.takes()[0]["flag"] == "BAD" and not p.usable_takes()
        assert "BAD" in (takes / "takes_log.csv").read_text()
        d.card.bad_button.click()
        assert p.takes()[0]["flag"] == "" and Project.open(p.folder).usable_takes()
        d.card.again_button.click()
        assert d.phase in ("starting", "countdown") and not d.carded
        until(lambda: d.phase == "countdown")
        QTest.keyClick(d, Qt.Key_Space)                     # skips the rest of the countdown
        assert d.phase == "recording"
        until(lambda: d.rec.duration() > 1000)
        d.stop.click()
        assert d.phase == "tail"
        QTest.keyClick(d, Qt.Key_Escape)                    # a second press ends at once, and closes nothing
        until(lambda: d.carded)
        assert d.saved == "takes/Demo_take_02.mp4" and d.isVisible()
        d.card.edit_button.click()
        assert d.edit_take == d.saved and not d.isVisible() and d.phase == "closed"

    elif part == "over":
        d.options["review"] = False
        ready()
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 1500)
        d.next.click()
        QTest.keyClick(d, Qt.Key_Home)
        until(lambda: d.phase == "countdown")
        assert d.index == 0 and len(d.jobs) == 1 and not p.takes()
        until(lambda: d.phase == "recording")
        QTest.keyClick(d, Qt.Key_B)
        assert d.bad.text() == "Not a bad take"
        until(lambda: d.rec.duration() > 1500)
        d.press_stop()
        d.press_stop()
        until(lambda: len(p.takes()) == 2 and d.phase == "ready")
        assert [t["file"][-6:-4] for t in p.takes()] == ["01", "02"] and not d.carded
        assert [t.get("flag") for t in p.takes()] == ["", "BAD"] and p.chosen_take().endswith("01.mp4")
        assert "Take 2 is saved" in d.status.text() and d.start.isEnabled()
        d.reject()

    elif part == "lost":
        ready()
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 1500)
        d.source.cams = []                                  # the cable is pulled
        d.source.timer.stop()
        d.source.changed()
        until(lambda: d.carded)
        entry, = p.takes()
        assert "Lens" in entry["ended_early"] and "ended early" in d.card.warnings.text(), entry
        d.last_frame -= 10
        d.card.keep_button.click()
        d.close_preview("")
        d.source.changed()
        assert d.cameras.currentData() is None and "Lens (not connected)" in d.cameras.currentText()
        other = SimpleNamespace(id=lambda: b"new", description=lambda: "Other")
        d.source.cams = [other]
        d.source.changed()
        assert d.cameras.currentData() is None              # never swapped by itself
        d.check.click()
        assert "Lens (not connected)" in d.status.text() and d.phase in ("setup", "checking")
        d.source.cams = [other, d.source.lens]
        d.source.changed()
        assert d.cameras.currentText() == "Lens" and "connected again" in d.status.text()
        ready()
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 1200)
        real = take_files.space_ok

        def nearly_full(*_):                                # once: the check of the finished take asks again, in its own thread
            take_files.space_ok = real
            return False
        take_files.space_ok = nearly_full
        until(lambda: d.phase != "recording")
        until(lambda: d.carded)
        assert "disk" in p.takes()[1]["ended_early"]
        d.reject()

    elif part == "second":
        from studio.camera2 import lines_page
        from studio.camera2.after import after
        cam2 = d.second
        assert cam2.isVisible() and not cam2.link.live and cam2.box.findData(b"lens".hex()) < 0
        QTest.qWait(1300)
        assert cam2.link.process is None                    # both cameras stay off until Check picture
        ready()
        until(lambda: cam2.link.live, 90)                   # a slow computer needs a while to start the process
        assert cam2.alone, (len(cam2.frames), cam2.note.text())
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 6000)     # a slow computer needs its time to start
        assert cam2.recording and after().held, (cam2.recording, after().held, cam2.link.live, cam2.note.text())
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        assert not cam2.isVisible() and not after().held
        entry, = p.takes()
        take = p.path(entry["file"])
        until(lambda: after().state(take) is None, 90)
        note = lines_page.take_notes(take)
        assert note, after().note(p, entry)
        said = after().note(p, entry)
        assert said["got"] > 30 and said["lost"] <= said["got"] / 10, said     # a slow computer starts late, but keeps what came
        assert note["spans"] == [] or note["spans"][0][0] >= 0
        assert not after().line and (Path(p.path(entry["recording"])).parent / "cam2_done.json").is_file()
        after().look(p, take_files.media_tools())
        assert after().state(take) is None                  # nothing is done twice
        d.card.keep_button.click()
        assert cam2.isVisible()
        d.kind.setCurrentIndex(1)
        assert not cam2.isVisible() and not cam2.link.live  # sound only
        d.reject()
        assert cam2.link.process is None
        from studio.camera2 import link
        link.wait_for_all()

    elif part == "sound":
        d.kind.setCurrentIndex(1)
        assert d.phase == "ready" and d.start.isEnabled() and not d.cameras.isVisible() and not d.check.isVisible()
        d.start.click()
        assert d.phase == "countdown"
        until(lambda: d.phase == "recording")
        d.drop_marker()
        QTest.qWait(1200)
        d.press_stop()
        until(lambda: d.carded)
        assert not p.takes() and d.saved == "takes/Demo_take_01.wav"
        entry, = p.sound_takes()
        assert .8 < entry["text_starts"] < 1.4 and 2.8 < entry["seconds"] < 4 and entry["markers"], entry
        assert not d.card.edit_button.isVisible() and d.source.video is None
        d.card.keep_button.click()
        assert d.phase == "ready" and d.start.isEnabled()
        d.kind.setCurrentIndex(0)
        assert d.phase == "setup" and not d.start.isEnabled() and d.cameras.isVisible()
        d.reject()

    elif part == "practice":
        before = sorted(Path(p.folder).rglob("*"))
        d.practice.click()
        assert d.phase == "rehearsing" and d.overlay.isVisible() and d.source.audio is None
        until(lambda: d.index == 1)
        assert "Nothing is being recorded" in d.status.text()
        until(lambda: d.phase == "setup")                   # ends by itself after the last word
        assert "Practice finished" in d.status.text() and d.index == 0 and not d.overlay.isVisible()
        d.practice.click()
        d.practice.click()
        assert d.phase == "setup" and "stopped" in d.status.text()
        d.first = 1                                         # one line is read again: practice starts there, and returns there
        d.seek(1)
        d.practice.click()
        assert d.phase == "rehearsing" and d.index == 1
        d.practice.click()
        assert d.phase == "setup" and d.index == 1
        d.seek(0)
        d.options["warn_seconds"] = 60
        d.pace.setValue(60)
        d.rows = d.rows * 40
        d.count_words()
        d.show_length()
        assert "Longer than 1:00" in d.length.text() and d.length.property("tone") == "warn"
        assert sorted(Path(p.folder).rglob("*")) == before
        d.reject()

    elif part == "keys":
        def press(code):
            d.activateWindow()
            app.processEvents()
            QTest.keyClick(d.focusWidget() or d, code)
        d.pace.setValue(60)
        ready()
        begin()
        until(lambda: d.phase == "recording")
        d.pace.setFocus()
        press(Qt.Key_M)                                     # the number box does not swallow it
        assert d.markers == 1 and d.pace.value() == 60
        d.press_stop()
        row = d.index
        d.toggle()                                          # Keep recording: the words go on
        assert d.phase == "recording" and d.tick.isActive() and d.index == row
        d.seek(len(d.rows) - 1)
        d.press_stop()
        d.toggle()
        d.toggle()
        d.toggle()                                          # paused and resumed at the end of the script
        d.words_done()
        assert d.phase == "recording" and not d.tick.isActive()
        d.seek(0)
        assert d.tick.isActive()
        d.voice = SimpleNamespace(close=lambda: None, ready=True, realign=lambda: None)
        d.options["mode"] = 2
        d.voice_failed("Speech recognition stopped.")
        assert d.mode.currentIndex() == 1 and d.options["mode"] == 2
        until(lambda: d.rec.duration() > 2000)
        other = SimpleNamespace(id=lambda: b"new", description=lambda: "Other")
        d.source.cams = [d.source.lens, other]
        d.source.changed()
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        assert d.mode.currentIndex() == 2 and "following your voice" in d.card.warnings.text()
        assert d.cameras.count() == 2 and d.cameras.currentText() == "Lens"
        d.card.player.wave.setFocus()
        row = d.index
        press(Qt.Key_Right)
        assert d.index == row                               # the key belongs to the sound curve, not to the hidden words
        d.card.keep_button.setFocus()
        press(Qt.Key_Space)
        assert not d.carded and d.phase == "ready"
        press(Qt.Key_Down)
        assert d.index == row + 1
        d.mode.setCurrentIndex(0)
        real = take_files.finish                            # the first of two takes cannot be checked
        take_files.finish = lambda staged, target, *a: (_ for _ in ()).throw(ValueError("Broken.")) if target.stem.endswith("02") else real(staged, target, *a)
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 1500)
        d.start_over()
        until(lambda: d.phase == "recording" and len(d.jobs) == 1 and d.rec.duration() > 1500)
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        assert d.saved.endswith("03.mp4") and "Take 2 is not verified. Broken." in d.card.warnings.text()
        d.reject()

    elif part == "late":
        ready()
        d.source.closed_until = time.monotonic() + 3.5      # a slow computer: the encoder gets its first picture late
        begin()
        until(lambda: d.phase == "recording" and time.monotonic() > d.source.closed_until + 1.5)
        d.camera_gone = True                                # the cable was loose for a moment, and the pictures came again
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        assert not p.takes()[0]["ended_early"]
        d.card.again_button.click()
        assert d.phase == "setup" and "Check picture" in d.status.text()     # not a take without pictures
        d.reject()

    elif part == "light":
        from studio.light.camera_controls import Control
        now, closed = {"exposure": (-6, True)}, []
        webcam = SimpleNamespace(device="lens", name="Lens", close=lambda: closed.append(1),
                                 read=lambda: {n: Control(-10, 0, 1, -5, True, True, *v) for n, v in now.items()},
                                 set=lambda name, value, auto: now.__setitem__(name, (value, auto)) or True)
        d.light.opener = lambda device, name: webcam
        assert d.light.button.isEnabled() and d.light.box.isEnabled() and d.light.box.text() == "Light box: off"
        d.light.box.click()                                 # never tested: the picture starts, and the page opens at the test
        assert d.phase == "checking" and d.light.page is None
        until(lambda: d.light.page is not None)
        assert d.phase == "ready" and d.light.page.isVisible()
        app.processEvents()
        assert d.light.page.try_screen.hasFocus()
        d.light.page.reject()
        app.processEvents()
        d.light.settings["light.map"] = dict(where=d.light.where(), screens=["one"], base=[.1] * 4, adds=[[.05] * 4] * 6,
                                               usable=[True] * 6, glare=[0] * 6, most=1.0)
        d.light.show_box()
        d.light.box.click()                                 # tested: one press for on and off
        assert d.light.page is None and d.light.settings["light.screen_light"] and d.light.box.text() == "Light box: on"
        d.light.box.click()
        assert d.light.box.text() == "Light box: off" and not d.light.settings["light.screen_light"]
        d.light.settings.pop("light.map")
        ready()
        assert d.light.button.isEnabled() and not d.light.covered and d.light.uncover.isHidden()
        d.light.button.click()
        assert d.light.page.isVisible() and d.light.covered
        until(lambda: d.light.page.picture.pixmap().width() > 0)        # the same camera, seen by both windows
        d.light.page.reject()
        app.processEvents()
        assert not d.light.covered and d.phase == "ready"
        lock = d.light.start_lock(0.0)
        for i in range(200): lock.feed(.2, i / 30)
        assert lock.state == "locked" and now["exposure"] == (-6, False)
        begin()
        assert d.light.warning == ""
        assert d.light.covered and d.light.uncover.isVisible() and not d.light.button.isVisible()
        until(lambda: d.phase == "recording")
        assert "does not light your face" in d.picture.text()
        until(lambda: d.rec.duration() > 1200)
        d.activateWindow()
        QTest.keyClick(d, Qt.Key_L)
        assert not d.light.covered and d.phase == "recording"
        until(lambda: d.picture.pixmap().width() > 0)
        QTest.keyClick(d, Qt.Key_L)
        assert d.light.covered
        d.prompt.toggle_window()                            # L works in a floated prompt too, and it stays above
        d.light._follow()
        app.processEvents()
        assert d.prompt.window() is d.prompt.window_box and d.prompt.window_box in d.light.backdrop.keep
        QTest.keyClick(d.prompt.window_box, Qt.Key_L)
        assert not d.light.covered
        QTest.keyClick(d.prompt.window_box, Qt.Key_L)
        assert d.light.covered
        d.prompt.window_box.close()
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        entry, = p.takes()
        assert entry["light"]["black"] and entry["light"]["shown_again"] and entry["light"]["locked"] == ["exposure"], entry
        assert not d.light.covered
        d.card.keep_button.click()
        assert d.light.button.isEnabled()
        now["exposure"] = (-6, True)                        # the camera forgot its lock: the card says so
        d.light.settings["light.black_takes"] = False
        d.light.toggle_black()                              # black by hand before the take, not over the card after it
        assert d.light.covered
        begin()
        until(lambda: d.phase == "recording")
        until(lambda: d.rec.duration() > 1200)
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        assert not d.light.covered and "No longer locked: exposure" in d.light.warning
        assert any(d.light.warning in label.text() for label in d.card.findChildren(QLabel))
        d.card.keep_button.click()
        assert "No longer locked" in d.status.text()
        lock = d.light.start_lock(0.0)
        for i in range(200): lock.feed(.2, i / 30)
        assert lock.state == "locked" and d.light.note() == ""
        d.light.camera_off()                                # another picture size ends the lock, and that is said
        assert now["exposure"][1] and "Lock it again" in d.light.note()
        d.kind.setCurrentIndex(1)                           # sound only: the camera goes, and gets its settings back
        assert now["exposure"] == (-6, True) and closed and not d.light.button.isVisible()
        d.start.click()
        assert not d.light.covered
        until(lambda: d.phase == "recording")
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        d.reject()
        assert d.light.closed and not d.light.covered

    elif part == "still":
        ready()
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 1500)
        d.monitor()
        time.sleep(5)                                       # the computer sleeps
        d.monitor()
        QTest.qWait(700)
        assert d.phase == "recording" and not d.ended and d.stood == 0, (d.ended, d.stood)
        now = time.monotonic()
        d.looked, d.last_frame, d.source.last_audio = now - 600, now - 600, now - 1
        d.monitor()
        assert now - 1 < d.last_frame <= time.monotonic() and d.source.last_audio <= time.monotonic()    # never ahead of now
        d.press_stop()
        d.press_stop()
        d.looked -= 16                                      # and once more while the file is closed
        d.stopping -= 16
        d.monitor()
        assert d.phase != "failed", d.status.text()
        until(lambda: d.carded)
        assert not p.takes()[0]["ended_early"]
        d.card.keep_button.click()
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 1000)
        d.source.audio.timer.stop()                         # the microphone is really gone, also when every look comes late
        for _ in range(9):
            d.looked -= 5
            d.source.last_audio -= 5
            d.monitor()
        assert "microphone stopped" in d.ended
        until(lambda: d.carded)
        d.reject()

    elif part == "twins":
        s = d.source
        twin = SimpleNamespace(id=lambda: b"twin", description=lambda: "Lens")
        mic2 = SimpleNamespace(id=lambda: b"mic2", description=lambda: "Mic", isFormatSupported=s.mic.isFormatSupported)
        ready()
        s.cams, s.inputs = [s.lens, twin], [s.mic, mic2]
        s.changed()
        assert d.phase == "ready" and d.cameras.currentData() is s.lens and d.mics.currentData() is s.mic
        s.cams = [twin]
        s.changed()
        assert d.cameras.currentData() is None and d.phase == "setup" and "Lens (not connected)" in d.status.text()
        s.inputs = [mic2]
        s.changed()
        s.changed()                                         # and not at the next change either
        assert d.cameras.currentData() is None and d.mics.currentData() is None and "Mic (not connected)" in d.status.text()
        s.cams, s.inputs = [s.lens], [s.mic]
        s.changed()
        assert d.cameras.currentData() is s.lens and d.mics.currentData() is s.mic
        ready()
        s.lens = SimpleNamespace(id=lambda: b"other socket", description=lambda: "Lens")
        s.cams = [s.lens]
        s.changed()                                         # out and in again in one moment: found by its name, but the picture is over
        assert d.cameras.currentData() is s.lens and d.phase == "setup" and "connected again" in d.status.text()
        d.reject()

    elif part == "dies":
        ready()
        until(lambda: d.second.link.live, 90)
        begin()
        until(lambda: d.second.troubles, 20)
        until(lambda: d.phase == "recording" and d.rec.duration() > 1500)
        d.press_stop()
        d.press_stop()
        until(lambda: d.carded)
        said = d.card.warnings.text()
        assert ("Camera 2 stopped" in said or "Camera 2 recorded nothing" in said) and "/" not in said and "0x" not in said and not p.takes()[0]["ended_early"], said
        d.reject()
        from studio.camera2 import link
        link.wait_for_all()

    elif part == "killed":
        ready()
        begin()
        until(lambda: d.phase == "recording" and d.rec.duration() > 9000, 20)      # the file gets its pictures and sound in pieces of about 5 seconds
        os.kill(os.getpid(), 9)

    if errors:
        raise errors[0]
    assert not d.watch.isActive() and not d.source.timer.isActive()
    print("take checks passed")


if __name__ == "__main__":
    exercise(sys.argv[1], Path(sys.argv[2]))
