"""The black and the light on a monitor and a laptop's own screen. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import subprocess
import sys


def test_two_screens(tmp_path):
    # A QApplication of its own, with two screens.
    shape = dict(logicalDpi=96, logicalBaseDpi=96, dpr=1)
    screens = [dict(shape, name="Monitor", x=0, y=0, width=2560, height=1440), dict(shape, name="Laptop", x=2560, y=300, width=1920, height=1080)]
    (tmp_path / "screens.json").write_text(json.dumps({"screens": screens}))
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen:configfile=screens.json", PYTHONPATH=str(Path(__file__).resolve().parents[1]),
               PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(tmp_path))
    child = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert child.returncode == 0 and "two screens passed" in child.stdout, child.stdout + child.stderr


def exercise(work):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QWidget
    from studio.light import kit as kits, screen_light as light
    from studio.settings.store import Settings
    sys.path.insert(0, str(Path(__file__).parent))
    from test_screen_light import BOX, Room

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    errors = []
    sys.excepthook = lambda kind, value, tb: (errors.append(value), sys.__excepthook__(kind, value, tb))
    monitor, laptop = (next(s for s in app.screens() if s.name() == name) for name in ("Monitor", "Laptop"))

    class Sink(QObject):
        videoFrameChanged = Signal(object)

    sink, room, now = Sink(), Room(), [1000.0]
    settings = Settings(str(work / "settings.json"))
    owner, strip = QDialog(), QWidget(None, Qt.Window | Qt.WindowStaysOnTopHint)
    owner.setGeometry(100, 700, 600, 400); strip.setGeometry(900, 0, 700, 200)
    owner.show(); strip.show()
    device = SimpleNamespace(id=lambda: b"cam", description=lambda: "Cam")
    kit = kits.LightKit(owner, settings, sink, lambda: device, lambda: strip, opener=lambda i, n: None)
    kits.measure.find_face = lambda detector, bgr: BOX
    covered = lambda: {cover.screen().name(): cover for cover in kit.backdrop.covers}

    def move(screen):
        strip.move(screen.geometry().topLeft())
        app.processEvents()
        assert strip.screen() is screen
        kit._follow()

    # Both are black for a whole take, and the words may go to the laptop and back without a flicker.
    assert settings.get("light.all_screens")
    kit.take(True)
    before = covered()
    assert set(before) == {"Monitor", "Laptop"} and all(c.geometry() == c.screen().geometry() and c.isVisible() for c in before.values())
    move(laptop); assert covered() == before
    move(monitor); assert covered() == before
    kit.take(False); assert not kit.backdrop.covers

    # Only one, when that is chosen: the first stays covered while the words are away.
    kit.set("all_screens", False)
    kit.take(True); assert set(covered()) == {"Monitor"}
    first = covered()["Monitor"]
    move(laptop); assert set(covered()) == {"Monitor", "Laptop"} and covered()["Monitor"] is first
    move(monitor); assert covered()["Monitor"] is first and set(covered()) == {"Monitor"}
    kit.take(False)
    kit.set("all_screens", True)

    def test(style):
        kit.set("style", style); kit.set("key_side", "left")
        kit.open_page("box")
        page = kit.page
        page.clock = lambda: now[0]
        page.last_frame = now[0]
        page.try_screen.click()
        app.processEvents()
        return page

    # Esc, or a click on either screen, stops the test. So does a screen that comes or goes.
    for stop in (lambda p: QTest.keyClick(p.covers[0], Qt.Key_Escape), lambda p: QTest.mouseClick(p.covers[1], Qt.LeftButton),
                 lambda p: kit.backdrop.screens_changed.emit()):
        page = test("cinematic")
        assert [c.screen().name() for c in page.covers] == ["Monitor", "Laptop"] and page.covers[0].message and not page.covers[1].message
        stop(page)
        assert page.job is None and page.covers == [] and settings.get("light.map") is None
        page.reject()
    assert "taken away" in page.screen_said.text()

    # The test measures each, and both light the face in a take.
    page = test("cinematic")
    alone = set()
    while page.job:
        now[0] += .1
        shown = [c.levels for c in page.covers]
        assert shown == light.by_screen(page.test.levels)
        alone.add(tuple(any(s) for s in shown))
        bgr = room.picture(page.test.levels, page.test.tints)
        sink.videoFrameChanged.emit(QImage(bgr.tobytes(), 640, 360, 1920, QImage.Format_BGR888).copy())
        assert now[0] < 1060
    assert {(True, True), (True, False), (False, True), (False, False)} <= alone
    assert "The other screen lights you too." in page.screen_said.text(), page.screen_said.text()
    page.reject()
    assert kit.box.text() == "Light box: on"
    kit.take(True)
    before = covered()
    lit = {name: cover.levels for name, cover in before.items()}
    assert lit["Laptop"] == (kit.levels()[6],) * 6 and lit["Laptop"][0] and any(lit["Monitor"])
    move(laptop); assert covered() == before and {n: c.levels for n, c in covered().items()} == lit
    assert len(kit.details()["screen_light"]) == 7 and not kit.details()["black"]
    # A screen that goes in a take: the test no longer holds, so what is left is black.
    screens = kits.LightKit.screens
    kits.LightKit.screens = staticmethod(lambda: {n: s for n, s in screens().items() if s is monitor})
    kit.backdrop.screens_changed.emit()
    assert set(covered()) == {"Monitor"} and not any(covered()["Monitor"].levels) and "Test it again" in kit.note()
    kits.LightKit.screens = staticmethod(screens)
    kit.take(False)
    # The test holds wherever the words are, but not for one screen alone.
    assert strip.screen() is laptop and kit.tested()
    kit.set("all_screens", False); assert not kit.tested() and kit.box.text() == "Light box: off" and "Test it again" in kit.note()
    kit.set("all_screens", True); assert kit.box.text() == "Light box: on"
    # Another camera in the list: the button follows, and a press does what it then says.
    name = device.description
    device.description = lambda: "Two"; kit.show_box(); assert kit.box.text().endswith("off")
    device.description = name
    kit.light_box(); assert kit.box.text().endswith("on") and settings.get("light.screen_light")
    kit.light_box(); assert kit.box.text().endswith("off") and not settings.get("light.screen_light") and kit.page is None
    # A test after which nothing lights up: the button never says "on" for a light that stays dark.
    found = settings.get("light.map")
    settings.set("light.map", dict(found, adds=[[0] * 4] * 7))
    kit.show_box()
    kit.light_box(); app.processEvents()
    assert kit.box.text().endswith("off") and kit.page is not None and "stays dark" in kit.page.screen_said.text() and "stays dark" in kit.note(), (kit.box.text(), kit.page and kit.page.screen_said.text(), kit.note())
    kit.page.reject(); settings.set("light.map", found); kit.apply()
    settings.set("light.map", dict(settings.get("light.map"), screens=["one"])); assert kit.levels() is None and kit.lit() == {}
    kit.close()
    from shiboken6 import delete
    delete(kit.backdrop)
    app.screenAdded.emit(monitor)
    assert not errors, errors
    print("two screens passed")


if __name__ == "__main__": exercise(Path(sys.argv[1]))
