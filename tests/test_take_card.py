"""The take card and its sound check, with made-up takes. No camera, microphone, sound output or AI.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from studio.rooms.take_sound import FAILED, Stop, judge, measure_take

TOOLS = shutil.which("ffmpeg"), shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not all(TOOLS), reason="Need local FFmpeg and ffprobe")


def make(path, sound, seconds=3, picture=True):
    args = [TOOLS[0], "-v", "error", "-y"]
    if picture: args += ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=25"]
    if sound: args += ["-f", "lavfi", "-i", sound]
    if picture: args += ["-c:v", "mpeg4"]
    subprocess.run(args + ["-c:a", "pcm_s16le", "-t", str(seconds), str(path)], check=True, timeout=60)
    return path


def tone(level, left=None, on="1"):
    """A tone of this peak level (0..1), 48 kHz, stereo when left is given."""
    parts = [f"'{x}*sin(2*PI*220*t)*{on}'" for x in ((level,) if left is None else (left, level))]
    return "aevalsrc=" + "|".join(parts) + ":s=48000"


@needs_ffmpeg
@pytest.mark.parametrize("sound, grade, word", [
    ("anullsrc=r=48000:cl=stereo", 2, "Silent"),
    (tone(.3, on="lt(t,.05)"), 2, "Silent"),                    # one click in three seconds
    (tone(.012), 1, "Quiet"),
    (tone(0, left=2), 1, "Too loud"),                           # one channel clips alone, their mix does not
    (tone(.2), 0, "Good level: voice -17 dB, peaks -14 dB."),
])
def test_verdicts(tmp_path, sound, grade, word):
    m = measure_take(make(tmp_path / "take.mkv", sound), TOOLS)
    assert (m["grade"], m["verdict"][:len(word)]) == (grade, word), m
    assert len(m["envelope"]) == 1200 and abs(m["seconds"] - 3) < .1
    json.dumps(m, allow_nan=False)


@needs_ffmpeg
def test_envelope_has_the_shape_of_the_sound(tmp_path):
    m = measure_take(make(tmp_path / "take.mkv", tone(.5, on="between(t,1,2)")), TOOLS, bins=30)
    env = m["envelope"]
    assert len(env) == 30 and max(env[:9] + env[21:]) == 0 and min(env[11:19]) == .5
    assert abs(m["speech_share"] - 1 / 3) < .03 and m["peak_db"] == -6 and abs(m["speech_db"] + 9) < .3
    short = measure_take(make(tmp_path / "short.wav", tone(.5), .3, picture=False), TOOLS)
    assert len(short["envelope"]) == 1200 and max(short["envelope"]) == .5


@needs_ffmpeg
def test_failures_are_sentences(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video" * 100)
    mute = make(tmp_path / "mute.mkv", None, 1)
    stop = Stop(); stop()
    for file, tools, stopper in ((bad, TOOLS, None), (mute, TOOLS, None), (tmp_path / "gone.mp4", TOOLS, None),
                                 (mute, ("no-ffmpeg", "no-ffprobe"), None), (mute, TOOLS, stop), (mute, None, None)):
        m = measure_take(file, tools, stop=stopper)
        assert m["verdict"].startswith(FAILED) and len(m["verdict"]) > len(FAILED) + 5
        assert m["grade"] == 1 and m["envelope"] == []
    assert "no sound track" in measure_take(mute, TOOLS)["verdict"]


def test_limits():
    base = dict(peak_db=-6, speech_db=-20, speech_share=.5, clipped=0)
    grade = lambda **change: judge({**base, **change})[0]
    assert [grade(), grade(clipped=99), grade(clipped=100), grade(speech_db=-38.1), grade(speech_db=-38)] == [0, 0, 1, 1, 0]
    assert [grade(speech_share=.019), grade(peak_db=-50.1), grade(speech_share=.02), grade(peak_db=-50)] == [2, 2, 0, 0]


@needs_ffmpeg
def test_card(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_OPENGL="software", QT_FFMPEG_DECODING_HW_DEVICE_TYPES=",",
               PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1")
    for key in ("TEMP", "TMP", "HOME", "APPDATA", "LOCALAPPDATA", "STUDIO_HOME", "USERPROFILE"):
        env[key] = str(tmp_path)
    child = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], env=env, cwd=tmp_path,
                           capture_output=True, text=True, errors="replace", timeout=60)
    assert child.returncode == 0 and "card checks passed" in child.stdout and "Traceback" not in child.stderr, child.stdout + child.stderr


def exercise(work):
    import threading
    from time import monotonic, sleep
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtMultimedia import QMediaPlayer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton
    from studio.rooms import playback, take_card
    from studio.shell import theme

    app = QApplication([])
    app.setStyleSheet(theme.qss("dark"))

    def until(check, what, seconds=10):
        end = monotonic() + seconds
        while not check():
            assert monotonic() < end, what
            QTest.qWait(10)

    def is_open(path):
        if not Path("/proc/self/fd").is_dir(): return False
        links = []
        for fd in Path("/proc/self/fd").iterdir():
            try: links.append(os.readlink(fd))
            except OSError: pass
        return str(path) in links

    first, second = make(work / "one_take_01.mkv", tone(.2), 3), make(work / "one_take_02.mkv", tone(.012), 2)
    real = take_card.measure_take
    card = take_card.TakeCard(tools=TOOLS, audio=None)
    player, wave, p = card.player, card.player.wave, card.player.player      # p: until a stop() while opening
    said = []
    for name in ("keep", "again", "edit"): getattr(card, name).connect(lambda n=name: said.append(n))
    card.bad.connect(lambda on: said.append(("bad", on)))
    card.show_after.connect(lambda on: said.append(("show", on)))
    card.resize(900, 640); card.show()
    press = lambda name: QTest.mouseClick(card.findChild(QPushButton, name), Qt.LeftButton)

    # Opens paused, and measures what came without its facts.
    measured = []
    player.measured.connect(lambda path, info: measured.append((path, info["grade"])))
    card.show_take(first, "Take 1 is saved, 0:03", dict(markers=[1.5], text_starts=.5), warnings=["Look at this."])
    assert "Checking the sound" in player.verdict.text()
    until(lambda: player.ready and measured, "opened and measured")
    assert measured == [(str(first), 0)] and player.verdict.text().startswith("Good level")
    assert player.verdict.property("tone") == "ok" and len(wave.envelope) == 1200
    assert not p.isPlaying() and p.position() == 0 and player.time.text() == "0:00 / 0:03"
    until(lambda: p.playbackState() == QMediaPlayer.PausedState and player.screen.videoSink().videoFrame().isValid(), "first picture")
    assert card.warnings.isVisible() and card.warnings.text() == "Look at this." and not card.pill.isVisible()
    assert [(round(t[0], 2), t[1]) for t in wave.ticks] == [(.5, "Marker 1, 0:02"), (.17, "The text starts, 0:00")]
    assert wave.accessibleName() and "Marker 1" in wave.accessibleDescription()
    assert not any(b.autoDefault() for b in card.findChildren(QPushButton))

    # Click, drag, keys, the picture.
    asked = []
    wave.seek.connect(asked.append)
    place = lambda f: QPoint(round(wave.width() * f), 20)
    QTest.mousePress(wave, Qt.LeftButton, Qt.NoModifier, place(.5))
    assert abs(asked[-1] - .5) < .01 and abs(p.position() - 1500) < 60 and not p.isPlaying()
    QTest.mouseMove(wave, place(.25))
    until(lambda: abs(asked[-1] - .25) < .01, "drag")
    QTest.mouseRelease(wave, Qt.LeftButton, Qt.NoModifier, place(.25))
    until(lambda: p.isPlaying() and player.play.text() == "Pause" and p.position() > 850, "plays from the click")
    QTest.mouseClick(player.screen, Qt.LeftButton)
    until(lambda: not p.isPlaying(), "the picture pauses")
    assert player.play.text() == "Play"
    QTest.keyClick(wave, Qt.Key_Left)
    assert asked[-1] == 0 and p.position() == 0
    QTest.keyClick(wave, Qt.Key_Right)
    assert asked[-1] == 1 and p.position() > 2800

    # At the end, Play begins again.
    press("take_play")
    until(lambda: p.mediaStatus() == QMediaPlayer.EndOfMedia, "the end")
    assert player.play.text() == "Play"
    press("take_play")
    until(lambda: p.isPlaying() and 0 < p.position() < 1500, "from the beginning")

    # Bad and back.
    press("card_bad")
    assert said == [("bad", True)] and card.pill.isVisible() and card.bad_button.text() == "Not a bad take" and card.message.isVisible()
    press("card_bad")
    assert said[1:] == [("bad", False)] and not card.pill.isVisible() and card.bad_button.text() == "Bad take"
    card.set_bad(True)
    assert card.pill.isVisible() and len(said) == 2
    card.show_box.click()
    assert said.pop() == ("show", False)

    # Each way out lets go of the file first. Play opens it again.
    assert is_open(first) or not Path("/proc/self/fd").is_dir()
    del said[:]
    for name in ("card_keep", "card_again", "card_edit"):
        press("take_play") if p.source().isEmpty() else None
        until(lambda: player.ready, "opened again")
        press(name)
        assert p.source().isEmpty() and not is_open(first)
    assert said == ["keep", "again", "edit"]
    moved = first.rename(first.with_name("moved.mkv"))
    press("take_play")
    assert "The file is gone" in player.verdict.text() and player.verdict.property("tone") == "bad"
    moved.rename(first)
    press("take_play")
    until(p.isPlaying, "found again")
    assert player.verdict.text().startswith("Good level")

    # An answer for a take that is no longer shown is dropped.
    gate, calls = threading.Event(), []

    def slow(file, tools, stop=None):
        calls.append(Path(file).name)
        if Path(file) == first: gate.wait(10)
        return real(file, tools)

    take_card.measure_take = slow
    del measured[:]
    card.show_take(first, "Take 1", bad=True)
    until(lambda: calls, "the first check began")
    assert card.pill.isVisible() and not card.warnings.isVisible()
    card.show_take(second, "Take 2")
    until(lambda: measured, "the second is measured")
    gate.set()
    until(lambda: not take_card._measuring, "both checks ended")
    app.processEvents()
    assert calls == [first.name, second.name] and [Path(m[0]) for m in measured] == [second]
    assert player.verdict.text().startswith("Quiet") and player.verdict.property("tone") == "warn"
    assert not card.pill.isVisible() and card.heading.text() == "Take 2"
    take_card.measure_take = real

    # A real check that is still running is ended by close_take, and known facts are not measured again.
    del measured[:]
    card.show_take(first, "Take 1")
    card.close_take()
    assert not is_open(first)
    for wait in (.002, .02):                                        # nor does a take that is only half open keep its file
        card.player.tools = None
        card.show_take(first, "Take 1")
        sleep(wait)
        card.close_take()
        assert not is_open(first)
    card.player.tools = TOOLS
    facts = real(first, TOOLS)
    card.show_take(first, "Take 1", facts)
    assert player.verdict.text() == facts["verdict"] and not player.work
    until(lambda: player.ready, "opened with facts")
    assert not measured

    broken = work / "broken.mp4"
    broken.write_bytes(b"no video" * 200)
    card.show_take(broken, "Take 3")
    until(lambda: not take_card._measuring and player.failed, "a broken file")
    app.processEvents()
    assert player.verdict.text().startswith("Could not play it here: ")

    card.resize(420, 640); app.processEvents()
    right = [b.geometry().right() for b in (card.keep_button, card.edit_button)]
    assert max(right) < 420 and card.edit_button.y() > player.play.y()
    card.close_take(); card.close()

    # The older window around the same player.
    playback.QAudioOutput = lambda parent: None
    for name, result in (("use_take", 1), ("", 0)):
        window = playback.Playback(None, str(first))
        window.show()
        until(lambda: window.player.position() > 100, "plays by itself")
        assert window.player.hasVideo() and window.player.hasAudio() and window.player.audioOutput() is None
        assert window.message.text() == "Watch and listen before choosing this take."
        if name: window.findChild(QPushButton, name).click()
        else: window.reject()
        assert window.result() == result and not is_open(first)
    window = playback.Playback(None, str(first), tools=TOOLS)
    until(lambda: window.take.verdict.text().startswith("Good level"), "measured in the window")
    window.reject()
    print("card checks passed")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
