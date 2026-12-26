"""The Look page and its moving picture, as a person uses them. Offscreen, made-up pictures, no sound, no network.
SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent


def test_every_slider_is_on_the_page_once():
    from studio.look import spec
    from studio.rooms import look_page
    names = [n for _, group in look_page.GROUPS for n in group]
    assert sorted(names) == sorted(spec.CONTROLS) and len(names) == 24
    assert set(names) <= set(look_page.ABOUT)


@pytest.mark.parametrize("name, text, value", [
    ("Temperature", "5000 K", 5000), ("Temperature", "5000k", 5000), ("Temperature", "6,500", 6500), ("Temperature", "99999", 12000),
    ("Exposure", "0,5", .5), ("Exposure", "+0.35 EV", .35), ("Exposure", "\u22121", -1), ("Exposure", "-9", -3), ("Contrast", " 12 ", 12),
    ("Contrast", ".5", .5), ("Shadow Hue", "210°", 210), ("Sharpen Radius", "1,5 px", 1.5), ("Contrast", "", None), ("Contrast", "a lot", None),
    ("Contrast", "nan", None), ("Contrast", "1.2.3", None), ("Contrast", "-", None)])
def test_typed_numbers(name, text, value):
    from studio.rooms.look_page import number_from
    assert number_from(name, text) == value


def test_what_a_box_shows_can_be_typed_back():
    from studio.rooms.look_page import LIMITS, number_from, words_of
    for name, (default, least, most) in LIMITS.items():
        for value in (default, least, most): assert number_from(name, words_of(name, value)) == value


def test_window_look(tmp_path):
    home = tmp_path / "S"; home.mkdir()
    env = dict(os.environ, PYTHONPATH=str(HERE.parent), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(home), USERPROFILE=str(home), HOME=str(home),
               LOCALAPPDATA=str(home), APPDATA=str(home), QT_QPA_PLATFORM="offscreen")
    done = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=110, env=env, text=True, errors="replace")
    assert done.returncode == 0 and "look passed" in done.stdout and "Traceback" not in done.stderr, done.stdout + done.stderr


class Looks:
    """In place of studio/look/looks.py."""
    kept = {}
    LOOKS = {}

    def own(self, say=None): return sorted(self.kept)
    def tidy(self, name): return name
    names = own

    def load(self, name): return dict(self.kept[name.removeprefix("saved:")])

    lit = {}

    def light(self, look): return self.lit.get(look[6:].casefold(), "") if look.startswith("saved:") else look.removeprefix("style:")

    def save(self, name, settings, light=""):
        self.lit[name.casefold()] = light
        if name == "bad": raise ValueError("That name is taken. Choose another one.")
        for old in [n for n in self.kept if n.casefold() == name.casefold()]: del self.kept[old]       # one file on Windows
        self.kept[name] = dict(settings); return name

    def delete(self, name):
        assert name.startswith("saved:"), "one that came with the Studio may have the same name"
        del self.kept[name[6:]]

    def recipe(self, base, name, custom=None):
        return dict(base, Contrast={"Dramatic": 40, "Natural": 10}.get(name, 20), **({"Background Blur": custom["Background Blur"]} if name == "Custom" else {}))


class Fit:
    """In place of studio/look/fit.py. It takes as long as `hold` says."""
    hold, asked = False, []

    def fit(self, take, style, faces=None, model=None, times=(.25, .5, .75), stop=None, custom=None, paper=None):
        import time
        self.asked.append(style)
        while self.hold and not stop.is_set(): time.sleep(.005)
        if stop.is_set(): raise InterruptedError("Preview cancelled.")
        return Looks().recipe({"Exposure": .5}, style.capitalize(), custom), ["measured"]


def main(root):
    import shutil
    import time
    import types

    import cv2 as cv
    import numpy as np
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    import studio.look
    from studio.look import looks as real_looks
    from studio.look import chain, matte, room as rooms
    from studio.project.store import Project
    from studio.rooms.look_view import _Painter
    from studio.shell import services
    from studio.shell.window import MainWindow

    looks, fit = Looks(), Fit()
    for name, stand_in in (("looks", looks), ("fit", fit)):
        sys.modules["studio.look." + name] = stand_in; setattr(studio.look, name, stand_in)

    class Person:
        """Finds a person in the left half."""
        calls = resets = 0

        def __init__(self, model, size): assert size == matte.LIVE
        def reset(self): Person.resets += 1

        def __call__(self, image):
            Person.calls += 1
            out = np.zeros((36, 64), np.float32); out[:, :32] = 1
            return out
    matte.Person = Person

    app = QApplication([])
    svc = services.default(speed=0)
    svc.fake, svc._projects_dir = False, root
    svc.parts_ready, svc.style_problem = lambda: True, lambda look: ""
    tools = {"ffmpeg": None, "matte": None}
    svc.setup.tools = lambda: tools
    svc.jobs.interrupted = lambda folder: []
    calls = []

    def start(kind, params, project):
        calls.append(params); raise RuntimeError("enough")
    svc.start_job = start

    def until(test, seconds=15):
        # not QTest.qWait: it keeps other Python threads waiting
        end = time.monotonic() + seconds
        while not test() and time.monotonic() < end: app.processEvents(); time.sleep(.002)
        assert test()

    def rest(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end: app.processEvents(); time.sleep(.002)

    p = Project.create("Look", root)
    video = cv.VideoWriter(p.path("takes/Look_take_01.mp4"), cv.VideoWriter_fourcc(*"mp4v"), 25, (320, 180))
    noise = np.random.default_rng(1).integers(0, 40, (180, 320, 3), np.uint8)
    for i in range(100): video.write(np.full((180, 320, 3), 60 + i, np.uint8) + noise)
    video.release()
    p.refresh()
    win = MainWindow(svc, show_first_run=False)
    win.setWindowState(Qt.WindowNoState); win.resize(1024, 768); win.show()
    room = win.rooms["edit"]; page = room.look; view = page.view
    win.set_project(p, "edit")

    # ---- opening: a still picture from the middle, the original
    assert view.painter is None, "nothing runs before the page is open"
    room.preview.click()
    until(lambda: view.after is not None)
    assert page.time.value() in (49, 50) and page.state()["look"] == "none" and view.before == view.after
    assert page.side.currentWidget() is page.styles_page and not page.rows["Contrast"].isVisible()
    painter = view.painter
    assert page.minimumSizeHint().width() <= 530, "with Windows' larger letters it still fits a small screen, 554 wide there"

    # ---- a style: at once as it is, then fitted; both are one step for Undo
    fit.hold = True
    page.picks["style:dramatic"].click()
    assert page.state()["settings"]["Contrast"] == 40 and page.state()["settings"]["Exposure"] == 0
    assert page.stop_fit.isVisible() and page.choice()["look_settings"] is None, "not fitted yet: the name alone goes to the video"
    fit.hold = False
    until(lambda: page.job is None)
    assert page.state()["settings"]["Exposure"] == .5 and fit.asked == ["dramatic"]
    until(lambda: view.after != view.before)
    page.undo_button.click()
    assert page.state()["look"] == "none" and page.picks["none"].isChecked()
    page.redo_button.click()
    assert page.state()["settings"]["Exposure"] == .5

    # ---- Cancel keeps the plain style and does not start again
    fit.hold = True
    page.picks["style:natural"].click(); page.stop_fit.click()
    until(lambda: page.job is None); rest(.1)
    assert page.job is None and page.state()["settings"]["Exposure"] == 0 and page.auto.isEnabled()
    fit.hold = False
    page.auto.click(); until(lambda: page.job is None)
    assert page.state()["settings"]["Exposure"] == .5

    # ---- the same style again while its first fit is stopping, and Back during a fit: it is fitted all the same
    page.fits.clear(); fit.hold = True
    for look in ("natural", "dramatic", "natural"): page.picks["style:" + look].click()
    fit.hold = False; until(lambda: page.job is None and "style:natural" in page.fits)
    fit.hold = True; page.fits.clear(); page.picks["style:dramatic"].click(); page._back(); room.preview.click()
    fit.hold = False; until(lambda: page.job is None and "style:dramatic" in page.fits)
    # Back, some time, and open again; and one that cannot be fitted is tried once
    fit.hold = True; page.fits.clear(); page.picks["style:natural"].click(); page._back(); until(lambda: page.job is None)
    real_fit, tries = fit.fit, []
    def broken_fit(*a, **k): tries.append(1); raise ValueError("no face")
    fit.fit = broken_fit; room.preview.click(); until(lambda: page.job is None and tries); rest(.1)
    assert len(tries) == 1 and "Could not fit" in page.auto_note.text()
    fit.fit, fit.hold = real_fit, False
    page.auto.click(); until(lambda: page.job is None and "style:natural" in page.fits)
    painter = view.painter

    # ---- the sliders: typed, keyboard, double-click, wheel, Undo
    page.tabs.buttons["tune"].click()
    row = page.rows["Exposure"]
    assert row.slider.accessibleName() == "Exposure" and row.box.accessibleName()
    row.box.setFocus(); row.box.selectAll(); QTest.keyClicks(row.box, "0,75"); QTest.keyClick(row.box, Qt.Key_Return)
    assert page.state()["settings"]["Exposure"] == .75 and row.box.text() == "+0.75 EV" and page.state()["touched"]
    row.box.setText("many"); QTest.keyClick(row.box, Qt.Key_Return)
    assert row.box.text() == "+0.75 EV"
    row = page.rows["Contrast"]
    QTest.keyClick(row.slider, Qt.Key_Right)
    assert page.state()["settings"]["Contrast"] == 11
    QTest.mouseDClick(row.slider, Qt.LeftButton)
    assert page.state()["settings"]["Contrast"] == 0
    page.undo(); assert page.state()["settings"]["Contrast"] in (10, 11)
    row.slider.setSliderDown(True)
    steps = len(page.history)
    for n in range(120, 160): row.slider.setValue(n)
    row.slider.setSliderDown(False)
    assert len(page.history) <= steps + 1 and page.state()["settings"]["Contrast"] == 59, "one drag is one step"
    page.undo(); assert page.state()["settings"]["Contrast"] in (10, 11)
    page.redo()

    # ---- blur without its part: said, with where to get it, and nothing breaks
    assert page.note.isHidden()
    page.rows["Background Blur"].slider.setValue(60)
    until(lambda: page.note.isVisible())
    assert "Settings" in page.note.text() and page.choice()["look_settings"]["Background Blur"] == 60
    tools["matte"] = __file__
    view.set_tools(tools); page._show()
    until(lambda: page.note.isHidden() and Person.calls)

    # ---- the room's depth, from the engine's Python: a still picture is drawn again when it is known
    room_script, rooms.SCRIPT = rooms.SCRIPT, Path(root) / "server.py"
    rooms.SCRIPT.write_text("import sys\nsys.argv = ['', 'good', %r]\nexec(open(%r).read())" % (str(Path(root) / "asked"), str(HERE / "fakes/depth_server.py")))
    tools.update(python=sys.executable, hf_home=root)
    even = view.after
    view.set_tools(tools); page._show()
    until(lambda: painter.room and painter.room.at() is not None and view.after != even)
    server = painter.room
    view.seek(20); until(lambda: painter.k == 20 and server.given == 21 and not server.busy)
    rooms.SCRIPT = room_script

    # ---- another size while a jump is under way: the jump still ends where it went
    slow_find = Person.__call__
    Person.__call__ = lambda self, image: (time.sleep(.3), slow_find(self, image))[1]
    view.seek(80); until(lambda: painter.going == 80)
    view.long = 320; painter.ask(resized=True)
    until(lambda: painter.k == 80 and painter.raw.shape[1] == 320 and not painter._due())
    Person.__call__ = slow_find
    view._fit_size(); until(lambda: painter.raw.shape[1] == 320 and not painter._due())     # the recording is no larger
    assert painter.k == 80

    # ---- the network stops: the preview goes on without blur and says so
    def lost(self, image): raise RuntimeError("no memory")
    find, Person.__call__ = Person.__call__, lost
    view.seek(30); until(lambda: "did not start" in page.note.text() and view.after is not None and painter.k == 30)
    Person.__call__ = find
    view.set_tools(tools); page._show(); until(lambda: page.note.isHidden() and painter.seen[1] is not None)

    # ---- still: another slider keeps the person that was found; only the newest value is drawn
    rest(.2)
    found, drawn, draw = Person.calls, [], chain.Chain.draw

    def slow(self, k, seen):
        drawn.append(self.settings["Contrast"]); time.sleep(.03); return draw(self, k, seen)
    chain.Chain.draw = slow
    before = view.after
    for n in range(50): page.rows["Contrast"].slider.setValue(100 + n)
    until(lambda: drawn and drawn[-1] == 49 and view.after != before)
    rest(.1)
    assert Person.calls == found and len(drawn) < 10, drawn
    page.rows["Noise Reduction"].slider.setValue(30); until(lambda: painter.settings["Noise Reduction"] == 30); rest(.1)
    assert Person.calls == found

    # ---- playing: in order and with pictures left out when it is slow, the window goes on, and it stops at the end
    chain.Chain.draw = lambda self, k, seen: (time.sleep(.15), draw(self, k, seen))[1]
    seen = []; view.moved.connect(seen.append)
    page.time.setValue(0); until(lambda: seen and seen[-1] == 0)
    seen.clear(); page.play.click()
    assert page.play.text() == "Pause"
    until(lambda: page.play.text() == "Play")
    assert seen == sorted(seen) and seen[-1] > 80 and 10 < len(seen) < 60, seen
    chain.Chain.draw = draw

    # ---- out of sight: no work
    page.time.setValue(0); page.play.click(); rest(.2)
    until(lambda: painter.room); server = painter.room; known = server.at()
    win.go("settings"); rest(.1)
    assert not view.playing()
    server.thread.join(8); assert not server.thread.is_alive() and painter.room is None, "the depth's program is not kept in memory"
    assert known is not None and painter.depth is not None
    count = len(seen); page.view.set_look({"Contrast": 5}); rest(.2)
    assert len(seen) == count
    win.go("edit"); until(lambda: len(seen) > count)
    assert room.stack.currentWidget() is page

    # ---- before and after
    page.before.setDown(True); page.before.pressed.emit(); assert view.holding
    page.before.setDown(False); page.before.released.emit(); assert not view.holding
    page.compare.click(); assert view.comparing
    area = view.picture_area()
    press = lambda kind, x: QMouseEvent(kind, QPointF(x, 60), view.mapToGlobal(QPointF(x, 60)), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    view.mousePressEvent(press(QEvent.MouseButtonPress, area.x() + area.width() * .25)); view.mouseReleaseEvent(None)
    assert abs(view.split - .25) < .01
    view.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Right, Qt.NoModifier)); assert abs(view.split - .27) < .01
    view.grab()

    # ---- looks of one's own
    page._show(); page.show_tab("styles")
    page.ask_name = lambda title, start="": "Kitchen"
    page.save_look()
    assert looks.kept["Kitchen"] == page.state()["settings"] and page.picks["saved:Kitchen"].isChecked() and page.rename.isVisible()
    looks.lit["kitchen"] = "glamour"; page.history[page.at] = dict(page.state(), light="glamour"); page._show()
    until(lambda: painter.face.want[1:] == (True, False))
    page.ask_name = lambda title, start="": "kitchen"
    page.rename_look(); assert looks.lit["kitchen"] == "glamour"
    assert list(looks.kept) == ["kitchen"] and page.state()["look"] == "saved:kitchen"
    page.ask_name = lambda title, start="": "bad"
    page.rename_look(); assert "taken" in page.auto_note.text() and list(looks.kept) == ["kitchen"]
    page.ask_name, page.ask_yes = lambda title, start="": "Kitchen", lambda title, text: False
    page.save_look(); assert list(looks.kept) == ["kitchen"], "a look is only replaced after a yes"
    # the same with the real ones, which tidy a name: one of these is the other
    was, studio.look.looks = (page.history, page.at), real_looks
    names, asked = iter(["My look", "My  look", "My  look", "My  look", "x" * 70]), []
    page.ask_name, page.ask_yes = lambda title, start="": next(names), lambda title, text: bool(asked.append(text))
    page.save_look(); page.rename_look()
    assert real_looks.own() == ["My look"] and page.picks["saved:My look"].isChecked(), "renamed to itself"
    page.save_look(); assert len(asked) == 1 and "“My look”" in asked[0]
    page.ask_yes = lambda title, text: True
    page.save_look(); assert page.picks["saved:My look"].isChecked()
    page.rename_look(); assert real_looks.own() == ["x" * 60] and page.picks["saved:" + "x" * 60].isChecked()
    studio.look.looks = looks; page.history, page.at = was; page.fill_picks(); page._show()

    # ---- Use this look: the video gets exactly these sliders
    sliders = dict(page.state()["settings"])
    page.rows["Beauty strength"].slider.setValue(35)
    page.use.click()
    assert room.stack.currentWidget() is room.setup and room.style_box.currentData() == "saved:kitchen" and room.beauty.value() == 35
    until(lambda: not painter.is_alive())
    room.make.click()
    made = calls[-1]
    assert (made["look"], made["look_version"], made["look_settings"], made["beauty"]) == ("saved:kitchen", 2, sliders, 35)
    assert made["look_light"] == "glamour" and p.data["options"]["look_light"] == "glamour"
    assert not room.look_note.isHidden()

    # opened again it shows the same; Back changes nothing
    room.preview.click(); assert page.state()["settings"] == sliders
    page.picks["none"].click(); page._back()
    assert p.data["options"]["look"] == "saved:kitchen" and room.stack.currentWidget() is room.setup
    # a deleted look: its sliders stay in this video
    looks.kept.clear(); room.show_setup()
    assert room.style_box.currentData() == "saved:kitchen"
    room.make.click(); assert calls[-1]["look_settings"] == sliders and calls[-1]["look_light"] == "glamour"

    # ---- another style in Edit lets go of them, and the old Custom controls are still there
    room.style_box.setCurrentIndex(room.style_box.findData("style:custom"))
    assert not room.custom_row.isHidden() and room.look_note.isHidden()
    room.custom["Background Blur"].setValue(33)
    room.make.click(); assert calls[-1]["custom"]["Background Blur"] == 33 and "look_settings" not in calls[-1] and calls[-1]["look_version"] == 2
    room.preview.click(); assert page.state()["settings"]["Background Blur"] == 33
    page._back()
    room.custom["Background Blur"].setValue(44)
    room.preview.click(); assert page.state()["settings"]["Background Blur"] == 44, "not the fit with the numbers from before"
    page._back()

    # ---- a camera: the newest picture only, and Auto from it
    fit.fit_picture = lambda images, style, faces=None, custom=None: (fit.asked.append((style, images[0].shape)), ({"Exposure": 1}, []))[1]
    room.stack.setCurrentWidget(page)
    page.open_camera({"look": "none"})
    count = len(seen)
    for i in range(30): view.show_frame(np.full((720, 1280, 3), i * 5, np.uint8))
    until(lambda: view.after is not None and view.after.pixelColor(5, 5).red() == 145)
    assert len(seen) - count < 10 and page.times.isHidden()
    view.show_frame(np.full((720, 1280, 3), 150, np.uint8)); until(lambda: view.after.width() == view.long == 480)      # as large as it is shown
    page.picks["style:natural"].click(); until(lambda: page.job is None)
    assert fit.asked[-1] == ("natural", (270, 480, 3)) and page.state()["settings"]["Exposure"] == 1

    # ---- a file that is no video: a sentence, no fault
    broken = Path(root) / "broken.mp4"; broken.write_bytes(b"x" * 50)
    page.open_take(str(broken), {"look": "none"})
    until(lambda: "could not be opened" in page.note.text())

    # Back, and the Studio closed at once: also what was let go of before is waited for
    painter, work = view.painter, _Painter._work
    _Painter._work = lambda self, *a: (time.sleep(.5), work(self, *a))[1]
    painter.ask(again=True); rest(.1)
    page.leave(); assert painter.is_alive()
    page.leave(wait=True); assert not painter.is_alive()
    server.thread.join(8); assert not server.thread.is_alive(), "no program is left behind"
    print("look passed")


if __name__ == "__main__":
    main(sys.argv[1])
