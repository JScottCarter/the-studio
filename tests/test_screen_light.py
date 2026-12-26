"""The screen as a light, the dark screens and the light page, on made-up pictures. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from studio.light import screen_light as light

BOX = (250.0, 90.0, 140.0, 180.0)


class Room:
    """A person before a screen. Every number is linear light; the camera's automatic exposure is part of it."""

    def __init__(self, left=.10, right=.10, each=.02, behind=.10, spill=.0, auto=True, seed=1):
        self.left, self.right, self.each, self.behind, self.spill, self.auto = left, right, each, behind, spill, auto
        self.glass = self.mirror = None                                  # an area that shows in the glasses, or behind
        self.rng = np.random.default_rng(seed)
        self.grain = 1.0
        self.beside = .06                                                # a second screen, at the person's left
        self.skin = None                                                 # with it: a forehead and the whites of two eyes

    def face(self, levels, tint="#FFFFFF"):
        lv = np.array(levels) * ([light.strength(t) for t in tint] if isinstance(tint, tuple) else light.strength(tint))
        beside, lv = lv[light.COUNT:].sum() * self.beside, lv[:light.COUNT]
        column = np.arange(light.COUNT) % 3
        near = self.each * np.array([1.4, 1.0, .6])                      # an area at the person's left lights that side more
        return self.left + (lv * near[column]).sum() + beside, self.right + (lv * near[::-1][column]).sum() + .1 * beside

    def picture(self, levels, tint="#FFFFFF"):
        h, w = 360, 640
        left, right = self.face(levels, tint)
        scene = np.full((h, w), self.behind + self.spill * (np.array(levels) * ([light.strength(t) for t in tint] if isinstance(tint, tuple) else light.strength(tint))).sum())
        x, y, bw, bh = (int(v) for v in BOX)
        scene[y:y + bh, x:x + bw // 2] = right                           # not mirrored: the person's right is on the left
        scene[y:y + bh, x + bw // 2:x + bw] = left
        if self.skin:
            scene[y:y + bh, x:x + bw] *= self.skin / .35
            scene[y:y + bh * 4 // 10, x:x + bw] *= 1.25
            for eye in (x + 35, x + 90): scene[y + 78:y + 86, eye:eye + 16] *= .5 / self.skin
        if self.glass is not None and levels[self.glass]: scene[y + 60:y + 80, x + 30:x + 50] = .9
        if self.mirror is not None and levels[self.mirror]: scene[20:60, 20:60] += .6
        if self.auto: scene *= .18 / scene.mean()
        coded = np.where(scene <= .0031308, scene * 12.92, 1.055 * np.clip(scene, 1e-9, None) ** (1 / 2.4) - .055) * 255
        coded = coded[..., None] + self.rng.normal(0, self.grain, (h, w, 1))
        return np.clip(np.repeat(coded, 3, 2), 0, 255).astype(np.uint8)


def run(room, box=lambda t: BOX, **options):
    test, now = light.ScreenTest(**options), 100.0
    while test.state == "running" and now < 200:
        test.feed(light.look(room.picture(test.levels, test.tints), box(now - 100)), now)
        now += .1
    test.seconds = now - 100
    return test


def test_a_weak_screen_says_lamp_after_two_patterns():
    test = run(Room(each=.001))
    assert test.state == "done" and not test.worked and test.map is None and test.levels == light.BLACK
    assert "lamp" in test.said and test.seconds < 4


@pytest.mark.parametrize("auto", [True, False])
def test_an_even_style_from_an_uneven_room(auto):
    room = Room(left=.10, right=.06, auto=auto)
    test = run(room, style="even", held=not auto)
    assert test.worked and test.seconds < 30, test.said
    left, right = room.face(test.levels, test.tints)
    assert 1 <= max(left, right) / min(left, right) < 1.3 < .10 / .06
    truth = (left + right) / .16 - 1
    assert abs(test.gain - truth) < .12 * truth                          # the camera's exposure is cancelled out
    assert "about" in test.said


@pytest.mark.parametrize("room", [dict(spill=.01), dict(left=.01, right=.01, behind=.01, each=.015, spill=.0015),
                                  dict(left=.01, right=.01, behind=.01, each=.015, spill=.003)])
def test_a_room_that_the_screen_lights_too(room):
    room = Room(**room)
    test = run(room, style="even")
    assert test.worked, test.said
    truth = sum(room.face(test.levels, test.tints)) / (room.left + room.right) - 1
    assert abs(test.gain - truth) < .15 * truth, (test.gain, truth)


def test_a_face_that_gets_too_bright_is_measured_with_less_light():
    room = Room(left=.10, right=.10, behind=.02, each=.03)
    test = run(room, style="even")
    assert test.worked, test.said
    assert light.look(room.picture(test.levels, test.tints), BOX).blown < .05
    assert not [why for why in test.dropped.values() if "eyes" in why]


@pytest.mark.parametrize("skin", [.05, .1, .2, .35, .6])
@pytest.mark.parametrize("sides", [(.10, .02), (.01, .01)])
def test_eyes_and_forehead_are_no_glasses(skin, sides):
    """The white of an eye against any tone of skin, and a forehead nearer to the lamp."""
    room = Room(*sides, behind=.06)
    room.skin = skin
    test = run(room, style="even")
    assert test.state == "done" and not [why for why in test.dropped.values() if "eyes" in why], (test.said, skin)


@pytest.mark.parametrize("each", [.003, .006])
def test_a_small_gain_is_not_made_larger(each):
    room = Room(each=each)
    test = run(room, style="even")
    truth = sum(room.face(test.levels, test.tints)) / .2 - 1
    assert test.worked and abs(test.gain - truth) < .04, (test.gain, truth)


def test_same_room_same_answer():
    gains = [run(Room(seed=s), style="natural").gain for s in (1, 2, 3)]
    assert max(gains) / min(gains) < 1.1


@pytest.mark.parametrize("auto", [True, False])
def test_a_second_screen_at_the_side(auto):
    room = Room(auto=auto)
    one, two = (run(room, style="cinematic", key_side="left", held=not auto, others=n) for n in (0, 1))
    assert two.worked and len(two.levels) == 7 and two.levels[6] and "other screen lights you too" in two.said, two.said
    ratio = [left / right for left, right in (room.face(t.levels, t.tints) for t in (one, two))]
    assert ratio[1] > 1.15 * ratio[0]                                    # it does what the one before the face cannot
    assert two.seconds < one.seconds + 2
    assert light.plan_for(two.map, "cinematic", "left") == two.levels and len(light.plan_for(two.map, "even")) == 7
    away = run(room, style="natural", key_side="right", held=not auto, others=1)
    assert away.levels[6] <= .25                                         # it stands on the wrong side for this
    room.glass = 6
    seen = run(room, style="cinematic", key_side="left", held=not auto, others=1)
    assert not seen.levels[6] and "in glasses: the other screen" in seen.said
    assert light.by_screen(two.levels) == [two.levels[:6], (two.levels[6],) * 6]
    assert run(Room(each=.001), others=1).worked is True and run(Room(), others=2).levels.__len__() == 8


def test_reflections_stay_dark():
    room = Room()
    room.glass, room.mirror = 1, 4
    test = run(room, style="even")
    assert test.worked and not test.levels[1] and not test.levels[4]
    assert test.dropped["top middle"] == light.SPOTS and test.dropped["bottom middle"] == "it reflects behind you"
    assert "in glasses: top middle" in test.said


def test_a_strong_style_asks_for_a_lamp_on_the_right_side():
    test = run(Room(left=.09, right=.10), style="dramatic")
    assert test.worked and "lamp" in test.said and "on your right" in test.said
    test = run(Room(), style="dramatic", key_side="left")
    left, right = Room().face(test.levels)
    assert left > right and "on your left" in test.said
    assert light.STYLES["cinematic"].needs_lamp and not light.STYLES["natural"].needs_lamp


def test_moving_away_waits_and_then_stops():
    assert run(Room(), box=lambda t: None if 3 < t < 5 else BOX).worked
    gone = run(Room(), box=lambda t: BOX if t < 3 else (20.0, 90.0, 140.0, 180.0))
    assert gone.state == "stopped" and gone.levels == light.BLACK and gone.map is None and "keep" not in gone.said.lower()
    assert gone.seconds < 13


def test_a_lamp_switched_on_halfway_is_noticed():
    room, test, now = Room(auto=False), light.ScreenTest(held=True), 0.0
    while test.state == "running" and now < 60:
        if now > 6: room.left = room.right = .25
        test.feed(light.look(room.picture(test.levels), BOX), now)
        now += .1
    assert test.state == "stopped" and "changed" in test.said


def test_a_face_that_fills_the_picture():
    test = run(Room(), box=lambda t: (100.0, 5.0, 440.0, 350.0))
    assert test.state == "stopped" and "Move back" in test.said
    grows = run(Room(), box=lambda t: BOX if t < 5 else (100.0, 5.0, 440.0, 350.0))
    assert grows.state == "stopped" and "moved" in grows.said
    near = lambda k: (320 - 165 * k, 60.0, 330 * k, 250.0)               # a little nearer: the room is no longer in the picture
    assert run(Room(), box=lambda t: near(1) if t < 5 else near(1.15)).state in ("stopped", "done")


def test_a_black_room_and_a_weak_style():
    assert "small lamp" in run(Room(behind=.00001)).said
    test = run(Room(each=.0018), style="dramatic")
    assert not test.worked and test.map and "In this style" in test.said and "All its light" not in test.said


def test_a_saved_map_is_checked():
    test = run(Room(), style="natural")
    for style in light.STYLES: assert len(light.plan_for(test.map, style)) == light.COUNT
    for bad in (None, {}, dict(test.map, base=[1]), dict(test.map, adds="x"), dict(test.map, base=[float("nan")] * 4),
                dict(test.map, usable=[False] * 6), dict(test.map, most=0)):
        assert light.plan_for(bad, "even") is None


def test_the_brighter_side_is_warm_and_the_other_cool():
    test = run(Room(), style="cinematic", key_side="left", others=1)
    style = light.STYLES["cinematic"]
    assert test.tints == (style.key, style.key, style.fill) * 2 + (style.key,)          # the one beside stands at the left
    assert light.colors_for(test.map, "cinematic", "right") == (style.fill, style.key, style.key) * 2 + (style.fill,)
    assert set(light.colors_for(test.map, "even")) == {light.WHITE}


def test_colors_are_real_light():
    assert light.color_of(1, "#FFFFFF") == (255, 255, 255) and light.color_of(0, "#FFFFFF") == (0, 0, 0)
    assert light.color_of(.5, "#FFFFFF") == (188, 188, 188)               # half the light, not half the number


def test_the_window(tmp_path):
    # A QApplication of its own, as in test_voice_session.py.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(Path(__file__).resolve().parents[1]),
               PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(tmp_path))
    child = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert child.returncode == 0 and "light checks passed" in child.stdout, child.stdout + child.stderr


def exercise(work, pictures=None):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog
    from studio.light import kit as kits, measure, page as pages
    from studio.light.camera_controls import Control
    from studio.settings.store import Settings
    from studio.shell import theme

    app = QApplication([])
    app.setStyleSheet(theme.qss(os.environ.get("LIGHT_THEME", "dark")))
    app.setQuitOnLastWindowClosed(False)
    errors = []
    sys.excepthook = lambda kind, value, tb: (errors.append(value), sys.__excepthook__(kind, value, tb))

    class Sink(QObject):
        videoFrameChanged = Signal(object)

    class Camera:
        """A webcam's settings, as camera_controls gives them."""
        device, name = "usb#cam", "Cam"
        def __init__(self): self.now = {"exposure": (-6, True), "white_balance": (4500, True)}; self.closed = 0
        def read(self): return {n: Control(-10, 9000, 1, 0, n != "gain", True, v, a) for n, (v, a) in self.now.items()}
        def set(self, name, value, auto): self.now[name] = (value, auto); return True
        def close(self): self.closed += 1

    camera, sink, room, now = Camera(), Sink(), Room(left=.1, right=.08), [1000.0]
    settings = Settings(str(work / "settings.json"))
    owner = QDialog(); owner.resize(600, 400); owner.show()
    device = SimpleNamespace(id=lambda: b"cam", description=lambda: "Cam")
    kit = kits.LightKit(owner, settings, sink, lambda: device, opener=lambda i, n: camera)
    kits.measure.find_face = lambda detector, bgr: BOX if bgr.max() > 40 else None      # no face in a black picture
    measure.Meter._look = lambda self, bgr: [BOX]
    kits.time = SimpleNamespace(monotonic=lambda: now[0])

    def pictures_for(seconds, step=1 / 30, until=lambda: False):
        end = now[0] + seconds
        while now[0] < end and not until():
            now[0] += step
            levels, tint = (kit.page.test.levels, kit.page.test.tints) if kit.page and kit.page.test else (light.BLACK, "#FFFFFF")
            bgr = room.picture(levels, tint)
            if "gain" in camera.now and not camera.now["exposure"][1]:                  # by hand it needs gain to be as bright
                bgr = (bgr * ((.0001 + max(0, camera.now["gain"][0]) / 9000) * 2 ** (camera.now["exposure"][0] + 7)) ** (1 / 2.2)).clip(0, 255).astype("uint8")
            sink.videoFrameChanged.emit(QImage(bgr.tobytes(), 640, 360, 1920, QImage.Format_BGR888).copy())
            app.processEvents()

    def light_help(kit): return "L shows" in kit.backdrop.covers[0].message

    def shot(name):
        if pictures: app.processEvents(); kit.page.grab().save(str(pictures / name))

    # A take: black under the words, clicks go nowhere, and gone afterwards.
    kit.take(True)
    cover = kit.backdrop.covers[0]
    assert cover.isVisible() and not cover.windowFlags() & Qt.WindowTransparentForInput and cover.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert cover.geometry() == owner.screen().geometry() and cover.grab().toImage().pixelColor(5, 5).lightness() == 0
    assert not kit.button.isEnabled()
    kit.toggle_black(); assert not kit.backdrop.covers                   # the way out, for this take only
    kit.toggle_black(); assert kit.backdrop.covers
    kit.toggle_black(); kit.take(False); kit.take(True); assert kit.backdrop.covers
    kit.take(False); assert not kit.backdrop.covers
    kit.toggle_black(); assert kit.backdrop.covers; kit.toggle_black(); assert not kit.backdrop.covers
    kit.set("black_takes", False); kit.take(True); assert not kit.backdrop.covers; kit.take(False)
    kit.set("black_takes", True)

    assert kit.backdrop.covers == [] and kit.uncover.isHidden()
    kit.toggle_black(); kit.take(True); assert kit.uncover.isVisibleTo(owner) or not kit.uncover.isHidden()
    assert light_help(kit); owner.activateWindow(); app.processEvents(); QTest.keyClick(owner, Qt.Key_L); assert not kit.backdrop.covers      # one press, whatever covered it
    kit.take(False)
    assert kit.details()["shown_again"] and not kit.details()["black"]
    # The words went to another screen, or the screen changed its size.
    kit.take(True); old = kit.backdrop.covers[0]
    kit.backdrop.shown = [("elsewhere", (0, 0, 1, 1), 1.0)]
    kit._follow(); assert kit.backdrop.covers[0] is not old; kit.take(False)
    assert kit.details()["black"] and not kit.details()["shown_again"] and not kit.backdrop.covers

    # The check: one hint at a time.
    kit.open_page()
    page = kit.page
    page.clock = lambda: now[0]
    page.last_frame = now[0]
    shot("1-start.png")
    assert not page.paper.isEnabled() and not page.use.isEnabled()
    page.again.click(); pictures_for(4, until=lambda: page.job is None)
    assert page.reading and page.reading.face and page.paper.isEnabled() and page.title.text()
    from studio.light.advice import Advice
    page.found = [Advice("a", "bad", "First", "Do this."), Advice("b", "warn", "Second", "Do that.")]
    page.show_advice(); assert page.title.text() == "First" and "1 of 2" in page.more.text()
    shot("2-hint.png")
    page.skip.click(); assert page.title.text() == "Second"
    page.skip.click(); assert "last hint" in page.title.text()
    page.paper.click(); pictures_for(15, .1, lambda: page.job is None)
    assert "not seen clearly" in page.title.text()

    # The screen: Esc stops and changes nothing; a whole test turns the light on for takes.
    page.try_screen.click(); assert page.covers[0].isVisible()
    QTest.keyClick(page.covers[0], Qt.Key_Escape)
    assert page.covers == [] and page.job is None and settings.get("light.map") is None and "Stopped" in page.screen_said.text()
    page.try_screen.click(); pictures_for(40, .1, lambda: page.job is None)
    assert settings.get("light.screen_light") and page.use.isChecked() and "adds" in page.screen_said.text(), page.screen_said.text()
    shot("3-tested.png")
    assert any(kit.levels()) and kit.backdrop.covers[0].levels == kit.levels() and kit.lit()[kit.home()][0] == kit.levels()

    # The lock, and everything back when the window closes.
    page.hold.click(); assert page.job == "lock" and not page.style_box.isEnabled() and not page.use.isEnabled()
    kit.toggle_black(); assert page.job is None and "light changed" in page.lock_said.text() and camera.now["exposure"][1]
    kit.toggle_black(); assert kit.backdrop.covers and page.style_box.isEnabled()
    page.hold.click(); assert page.job == "lock"
    pictures_for(20, .1, lambda: page.job is None)
    assert kit.lock.state == "locked" and camera.now["exposure"] == (-6, False), page.lock_said.text()
    assert page.hold.text() == "Unlock the camera" and kit.store.exists()
    shot("4-locked.png")
    # The same with a camera that is black when its exposure is held: the face is lost on the way, and found again.
    page.hold.click(); assert camera.now["exposure"][1] and not kit.store.exists()
    camera.now["gain"] = (0, False)
    page.hold.click()
    pictures_for(40, .1, lambda: page.job is None)
    assert "Locked: exposure, gain" in page.lock_said.text() and camera.now["gain"][0] > 500 and not camera.now["exposure"][1], page.lock_said.text()
    page.hold.click(); assert camera.now["gain"] == (0, False) and camera.now["exposure"][1]
    del camera.now["gain"]
    page.hold.click(); pictures_for(20, .1, lambda: page.job is None)
    page.reject(); app.processEvents(); assert kit.page is None and not kit.backdrop.covers
    kit.take(True)
    pictures_for(15, .5)
    said = kit.details()
    assert "exposure" in said["locked"] and abs(said["face_light_change"]) < .05 and any(said["screen_light"]) and not said["black"]
    kit.take(False)
    assert kit.details() == said and kit.note() == ""
    found = settings.get("light.map")
    settings.set("light.map", dict(found, where="another")); assert "Test it again" in kit.note(); settings.set("light.map", found)

    # The page again: what is locked is said, and a change of the light after the lock too.
    kit.open_page(); page = kit.page
    assert page.lock_said.text() == kit.lock.said
    page.choose("style", "even"); assert "last test" in page.screen_said.text() and "after the lock" in page.lock_said.text()
    page.reject(); app.processEvents()

    # A camera that goes silent during a test does not leave the screen covered.
    kit.open_page(); page = kit.page; page.clock = lambda: now[0]; page.last_frame = now[0]
    page.try_screen.click(); now[0] += 6; page._monitor()
    assert page.covers == [] and "No picture" in page.screen_said.text()
    # Closing the recording window with the page open and a lock held.
    page.try_screen.click()
    kit.close()
    assert kit.page is None and camera.now["exposure"] == (-6, True) and camera.closed == 4 and not kit.store.exists()
    assert not [x for x in app.topLevelWidgets() if isinstance(x, kits.Backdrop) or (type(x).__name__ == "Cover" and x.isVisible())]
    kit.close(); kit.take(True); assert not kit.backdrop.covers and not kit.button.isEnabled() and "exposure" in kit.details()["locked"]
    assert not errors, errors
    print("light checks passed")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
