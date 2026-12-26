"""Tries the black screens on real Windows: what lies on top, and where the keys go. SPDX-License-Identifier: GPL-3.0-or-later

    files\\python\\python.exe -I -B light_try.py --app <folder with studio\\> --out results

No camera is needed: the screens go black as in a take, without one. Real key presses and mouse clicks are sent, so leave
the computer alone for the ten seconds it takes. Another window (a stand-in for any program) waits underneath, and must
get neither. report.json and the pictures go to --out, which must be new. The exit code is 0 when all went well.

On a computer that somebody uses: --idle 120 starts only when nobody touched it for two minutes, --no-pictures keeps no
picture of the screen. The black always ends by itself: after 30 seconds the whole try stops, whatever it was doing.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import sys
import threading
import types


def unused():
    """Seconds since the last key or mouse movement."""
    class Last(ctypes.Structure): _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]
    last = Last(ctypes.sizeof(Last), 0)
    if not ctypes.WinDLL("user32").GetLastInputInfo(ctypes.byref(last)): return 0
    return ((ctypes.WinDLL("kernel32").GetTickCount() - last.time) & 0xFFFFFFFF) / 1000


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--app", required=True); p.add_argument("--out", required=True)
    p.add_argument("--idle", type=int, default=0); p.add_argument("--no-pictures", action="store_true")
    o = p.parse_args()
    if o.idle and unused() < o.idle:
        print("Not started: somebody used this computer %d seconds ago." % unused())
        return 2
    threading.Timer(30, lambda: (print("FAILED: stopped after 30 seconds", flush=True), os._exit(3))).start()
    out = Path(o.out).resolve()
    out.mkdir(parents=True)
    for key in ("STUDIO_HOME", "LOCALAPPDATA", "APPDATA"): os.environ[key] = str(out / "home")
    (out / "home").mkdir()
    sys.path.insert(0, str(Path(o.app).resolve()))
    from PySide6.QtCore import QEventLoop, QPoint, QTimer
    from PySide6.QtGui import QShortcut
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget
    from studio.project.store import Project
    from studio.rooms import capture, take_files
    from studio.shell import theme

    app = QApplication([])
    app.setStyleSheet(theme.qss("dark"))
    user = ctypes.WinDLL("user32")
    user.WindowFromPoint.argtypes, user.WindowFromPoint.restype = [ctypes.wintypes.POINT], ctypes.c_void_p
    user.GetAncestor.argtypes, user.GetAncestor.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
    user.GetForegroundWindow.restype = ctypes.c_void_p
    report, bad = {"screens": [[s.name(), *s.geometry().getRect(), s.devicePixelRatio()] for s in app.screens()], "checks": {}}, []

    def check(name, good, seen=""):
        report["checks"][name] = {"ok": bool(good), "seen": str(seen)}
        if not good: bad.append(name)
        print("ok    " if good else "FAILED", name, seen, flush=True)

    def wait(ms):                                                    # the Studio's own Python has no QtTest
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def native(widget, at):
        """A point of the widget as Windows counts it."""
        screen, spot = widget.screen(), widget.mapToGlobal(at)
        corner, ratio = screen.geometry().topLeft(), screen.devicePixelRatio()
        return ctypes.wintypes.POINT(round(corner.x() + (spot.x() - corner.x()) * ratio), round(corner.y() + (spot.y() - corner.y()) * ratio))

    def click(widget, at):
        spot = native(widget, at)
        user.SetCursorPos(spot.x, spot.y)
        user.mouse_event(2, 0, 0, 0, 0); user.mouse_event(4, 0, 0, 0, 0)
        wait(300)

    def press(letter):
        user.keybd_event(ord(letter), 0, 0, 0); user.keybd_event(ord(letter), 0, 2, 0)
        wait(300)

    def on_top(widget):
        """Of nine places in the window, how many Windows would give to it."""
        w, h = widget.width(), widget.height()
        spots = [QPoint(w * x // 10, h * y // 10) for x in (1, 5, 9) for y in (1, 5, 9)]
        return sum(user.GetAncestor(user.WindowFromPoint(native(widget, s)), 2) == int(widget.winId()) for s in spots)

    def owner():
        got = user.GetForegroundWindow()
        for window in app.topLevelWidgets():
            if window.isVisible() and int(window.winId()) == got: return window
        return None

    def picture(name):
        if not o.no_pictures: app.primaryScreen().grabWindow(0).save(str(out / (name + ".png")))

    clicked = []
    below = QPushButton("A program underneath")
    below.clicked.connect(lambda: clicked.append(1))
    QShortcut("L", below).activated.connect(lambda: clicked.append("L"))
    below.showMaximized()
    parent = QWidget()
    parent.services = types.SimpleNamespace(settings={})
    project = Project.create("Demo", str(out / "home"))
    take_files.save_script(project, "Today I want to share a story. It begins on a small farm.")
    d = capture.Capture(parent, project, {})
    d.resize(min(d.width(), 900), min(d.height(), 560))
    d.show()
    wait(1000)
    click(d, QPoint(d.width() // 2, 4))
    report["at_start"] = str(owner())
    check("the recording window has the keyboard before", owner() is d, owner())

    d.light.settings["light.all_screens"] = False
    d.light.take(True)
    wait(700)
    cover = d.light.backdrop.covers[0]
    picture("1-black")
    check("the black covers the whole screen", cover.geometry() == cover.screen().geometry(), cover.geometry())
    check("the recording window is above the black", on_top(d) == 9, "%d of 9 places" % on_top(d))
    check("the recording window keeps the keyboard", owner() is d, owner())
    # On a small screen the recording window fills everything, so it moves half out of the way first.
    place = d.pos()
    d.move(place.x() - d.width() // 2 - 40, place.y() - d.height() // 2 - 40)
    wait(300)
    corner = QPoint(cover.width() - 5, cover.height() - 5)           # the taskbar's place
    top = user.GetAncestor(user.WindowFromPoint(native(cover, corner)), 2)
    check("the taskbar is covered by the black", top == int(cover.winId()))
    picture("1-black-corner")
    before = len(clicked)
    click(cover, corner)
    check("a click on the black reaches no program", top == int(cover.winId()) and len(clicked) == before, clicked)
    check("after that click the recording window still has the keyboard", owner() is d, owner())
    d.move(place)
    wait(300)
    check("and is still above the black", on_top(d) == 9, "%d of 9 places" % on_top(d))
    press("L")
    check("L shows the screen", not d.light.covered)
    press("L")
    check("L makes it black again", d.light.covered)

    d.prompt.toggle_window()
    wait(900)                                                 # the light looks twice a second where the words are
    box = d.prompt.window_box
    picture("2-floating-words")
    check("the floating words are above the black", box.isVisible() and on_top(box) == 9, "%d of 9 places" % on_top(box))
    click(box, QPoint(box.width() // 2, 4))
    check("the floating words take the keyboard when clicked", owner() is box, owner())
    press("L")
    check("L in the floating words shows the screen", not d.light.covered)
    press("L")
    wait(400)
    check("and makes it black again, with the words above", d.light.covered and on_top(box) == 9, "%d of 9 places" % on_top(box))
    check("with the keyboard still in the floating words", owner() is box, owner())
    picture("3-black-again")
    box.close()
    d.light.take(False)
    wait(400)
    check("after the take the screen is back", not d.light.covered)

    del d.light.settings["light.all_screens"]                 # as it comes
    d.light.take(True)
    wait(500)
    covers = d.light.backdrop.covers
    check("every screen is black", len(covers) == len(app.screens())
          and all(c.geometry() == c.screen().geometry() for c in covers), "%d of %d" % (len(covers), len(app.screens())))
    check("with the recording window above", on_top(d) == 9, "%d of 9 places" % on_top(d))
    d.light.take(False)
    d.light.settings["light.all_screens"] = False
    wait(300)

    click(d, QPoint(d.width() // 2, 4))
    d.light.open_page()
    wait(900)
    page = d.light.page
    picture("4-light-page")
    check("the Light page is above the black", d.light.covered and on_top(page) == 9, "%d of 9 places" % on_top(page))
    check("the Light page has the keyboard", owner() is page, owner())
    page.reject()
    wait(500)
    check("closing it gives the keyboard to the recording window", owner() is d and not d.light.covered, owner())
    check("the program underneath got no key and no click", not clicked, clicked)
    d.reject()
    report["ok"] = not bad
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf8")
    print("all went well" if not bad else "FAILED: " + "; ".join(bad))
    below.close()
    return 1 if bad else 0


if __name__ == "__main__":
    import ctypes.wintypes
    code = main()
    sys.stdout.flush()
    os._exit(code)                                                   # the timer of the 30 seconds must not hold it up
