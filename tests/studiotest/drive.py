"""Drives the Studio's own window from inside, so that a test on StudioTest needs no mouse. SPDX-License-Identifier: GPL-3.0-or-later

It opens the real Studio, presses its buttons the way a click would, and goes on as soon as each step is done. Every step
gets a time and a picture. Run it with the Python that came with the Studio, for example in an extracted zip:

    files\\python\\python.exe -I drive.py --app files\\app --out results --refuse files --clip short.mp4

    --app <folder>      the folder that holds studio\\
    --out <folder>      report.json and the pictures go here. It must be new or empty
    --parts             press "Get the parts" and wait for them. Without it, missing parts end the run
    --refuse <folder>   choose this projects folder in Settings and expect the Studio to refuse it, in both looks
    --clip <video>      make a video from this file in a new project
    --shape 16x9|9x16   its shape (16x9)
    --recorded          treat the clip as a recording made in the Studio, so that its voice is cleaned
    --style <name>      with this picture style, for example dramatic
    --echo              take out room echo too (needs --recorded and the voice cleaner's parts)
    --size 1024x690     the window's size. Without it the Studio chooses, as it does for a person
    --preview           stand-ins only: nothing is downloaded or made. For trying this script itself

The exit code is 0 when every step went well. What it cannot show: whether Windows lets a new user download, unpack and
open the Studio, and how the real folder and file windows look. Do those with the mouse before a release.
"""
import argparse
import json
import os
import re
import sys
import time

HOUR = 3600


class Failed(Exception):
    """A step did not go as it should."""


def contrast(a, b):
    """How far apart two colours are for the eye, 1 to 21 (WCAG). Text needs 4.5."""
    def light(c):
        parts = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in (c.redF(), c.greenF(), c.blueF())]
        return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2] + .05
    a, b = light(a), light(b)
    return max(a, b) / min(a, b)


class Drive:
    """Runs a generator inside the Studio's event loop. It yields (what it waits for, a test, seconds)."""

    def __init__(self, options, app):
        from PySide6.QtCore import QTimer
        self.o, self.app, self.win = options, app, None
        self.report = {"ok": False, "steps": [], "pages": {}, "asked": sys.argv[1:]}
        self.errors, self.before = [], {}
        self.began = self.step_began = time.monotonic()
        self.pictures, self.busy, self.waiting = 0, False, None
        self.after = QTimer.singleShot
        self.clock = QTimer(); self.clock.setInterval(100); self.clock.timeout.connect(self.tick)

    # ---- the engine of it
    def start(self):
        from studio.shell.window import MainWindow
        self.win = next(x for x in self.app.topLevelWidgets() if isinstance(x, MainWindow))
        told = sys.excepthook

        def hook(kind, error, trace):                       # an error inside a button's work ends the run; Qt only prints it
            self.errors.append("%s: %s" % (kind.__name__, error)); told(kind, error, trace)
        sys.excepthook = hook
        settings = self.win.services.settings
        self.before = {name: settings.get(name) for name in ("folders.projects", "app.theme")}
        if self.o.size:
            from PySide6.QtCore import Qt
            wide, high = map(int, self.o.size.split("x"))
            self.win.setWindowState(Qt.WindowState.WindowNoState); self.win.setMinimumSize(300, 300); self.win.resize(wide, high)
        self.done("the first page")
        self.script = self.walk()
        self.clock.start()

    def tick(self):
        if self.busy: return                                # a message box runs its own event loop inside a step
        self.busy = True
        try:
            if self.errors: raise Failed("the Studio had an error: " + self.errors[0])
            if self.waiting:
                what, test, until = self.waiting
                if not test():
                    if time.monotonic() < until: return
                    raise Failed("waited too long for " + what)
            what, test, seconds = next(self.script)
            self.waiting = what, test, time.monotonic() + seconds
        except StopIteration:
            self.report["ok"] = True
            self.end()
        except Exception as e:
            self.report["problem"] = "%s: %s" % (type(e).__name__, e)
            self.end()
        finally: self.busy = False

    def end(self):
        """Whatever goes wrong here, the window closes. The Studio stops a running job first."""
        self.clock.stop()
        try:
            self.report["seconds"] = round(time.monotonic() - self.began, 1)
            self.picture("end")
            box = self.modal()
            if box: box.close()
            if self.before.get("app.theme") != self.win.services.settings.get("app.theme"): self.win.set_theme(self.before["app.theme"] or "dark")
            for name, value in self.before.items():
                if self.win.services.settings.get(name) != value: self.win.services.settings.set(name, value)
            self.save()
        except Exception as e:
            self.report.update(ok=False, problem=self.report.get("problem") or "the end: %s: %s" % (type(e).__name__, e))
        finally:
            self.after(0, self.win.close)

    @staticmethod
    def modal():
        from PySide6.QtWidgets import QApplication
        return QApplication.activeModalWidget()

    def save(self):
        with open(os.path.join(self.o.out, "report.json"), "w", encoding="utf-8") as f: json.dump(self.report, f, indent=1)

    def done(self, step, **more):
        now = time.monotonic()
        self.report["steps"].append(dict(step=step, seconds=round(now - self.step_began, 1), picture=self.picture(step), **more))
        self.step_began = now
        self.save()                                         # so that a crash leaves what is known so far
        print("%7.1f s  %s" % (now - self.began, step), flush=True)

    def picture(self, name):
        self.pictures += 1
        file = "%02d-%s.png" % (self.pictures, re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))
        (self.modal() or self.win).grab().save(os.path.join(self.o.out, file))
        return file

    # ---- what a person does
    def press(self, button):
        """Only what a person could press: in sight and awake. The click comes from the event loop, because it may open a box."""
        if not button.isVisible(): raise Failed('"%s" is not on the screen' % button.text())
        if not button.isEnabled(): raise Failed('"%s" cannot be pressed' % button.text())
        self.after(0, button.click)

    def find(self, page, name):
        from PySide6.QtWidgets import QPushButton
        button = next((b for b in page.findChildren(QPushButton, name) if b.isVisible()), None)
        if button is None: raise Failed("there is no button %s on this page" % name)
        return button

    def go(self, view):
        self.press(self.win.rail[view])
        # the Studio names the page first and shows it last, so an error in between is seen here
        return "the page " + view, lambda: self.win.view == view and self.win.views.currentWidget() is self.win.pages[view], 30

    def box(self):
        from PySide6.QtWidgets import QMessageBox
        box = self.modal()
        return box if isinstance(box, QMessageBox) else None

    # ---- the walk
    def walk(self):
        yield from self.first_run()
        if self.o.refuse: yield from self.refusal()
        if self.o.clip: yield from self.video()
        yield from self.all_pages()

    def first_run(self):
        win, services = self.win, self.win.services
        from studio.setup.packs import OPTIONAL
        failed = services.check is not None and services.check.state == "failed"
        if self.o.parts and (failed or not services.parts_here()):      # here but not checked yet: that starts by itself
            tour = win.root.currentIndex() == 0
            bar = win.first.bar if tour else win.parts_bar
            self.press(bar.btn)
            yield "the download to start", lambda: services.setup.busy() or services.parts_here(), 60
            for part in [p for p in services.setup.status() if p.state != "ready" and p.name not in OPTIONAL]:
                def here(name=part.name):
                    if win.downloader.state == "failed": raise Failed(win.downloader.problem or "the parts did not arrive")
                    return next(p for p in services.setup.status() if p.name == name).state == "ready"
                yield "the part " + part.label, here, 2 * HOUR
                self.done("part: " + part.label)
        if self.o.parts or self.o.clip:
            def ready():
                if not services.parts_here(): raise Failed("the parts are not here. Use --parts to fetch them")
                if services.check is not None and services.check.state == "failed": raise Failed(services.check.problem)
                return services.parts_ready()
            yield "the check of the parts", ready, HOUR
            self.done("the parts are ready")
        if win.root.currentIndex() == 0:
            self.press(self.find(win.first, "skip"))
            yield "My videos", lambda: win.root.currentIndex() == 1, 30
            self.done("My videos")

    def refusal(self):
        from PySide6.QtWidgets import QFileDialog, QLabel
        win, real = self.win, QFileDialog.getExistingDirectory
        before = win.services.projects_dir()
        QFileDialog.getExistingDirectory = lambda *a, **k: os.path.abspath(self.o.refuse)      # Windows' own window has no buttons for us
        try:
            for name in ("dark", "light"):
                win.set_theme(name)
                yield self.go("settings")
                self.press(win.settings_view.controls["folders.projects"].change)
                yield "the refusal", lambda: self.box() is not None, 10
                box = self.box()
                label = next(x for x in box.findChildren(QLabel) if x.text() == box.text())
                scale, whole = box.devicePixelRatioF(), box.grab().toImage()
                corner, ground = label.mapTo(box, label.rect().topLeft()), whole.pixelColor(4, 4)
                spots = [whole.pixelColor(int((corner.x() + x) * scale), int((corner.y() + y) * scale))
                         for x in range(label.width()) for y in range(label.height())]
                ink = max(spots, key=lambda c: contrast(c, ground))
                clear = round(contrast(ink, ground), 1)
                self.done("refused, %s look" % name, words=box.text(), text_colour=ink.name(), background=ground.name(), contrast=clear)
                if "Choose another folder" not in box.text(): raise Failed("another message came: " + box.text())
                if clear < 4.5: raise Failed("the refusal cannot be read in the %s look" % name)
                self.after(0, box.buttons()[0].click)
                yield "the message to close", lambda: self.box() is None, 10
                if win.services.projects_dir() != before: raise Failed("the refused folder was taken")
        finally:
            QFileDialog.getExistingDirectory = real

    def video(self):
        win, edit = self.win, self.win.rooms["edit"]
        yield self.go("library")
        self.press(self.find(win.library, "new_video"))
        yield "the name box", win.library.name_box.isVisible, 10
        win.library.name_box.setText(time.strftime("Test %Y-%m-%d %H%M%S"))
        self.press(self.find(win.library, "create"))

        def made():
            if win.library.name_msg.isVisible(): raise Failed("no new project: " + win.library.name_msg.text())
            return win.project is not None and win.view == "script"
        yield "the new project", made, 30
        yield self.go("edit")
        pick = win.services.pick_file
        win.services.pick_file = lambda: os.path.abspath(self.o.clip)
        self.press(self.find(edit, "bring_in"))
        yield "the copy of the clip", lambda: edit._work is None and edit.take_box.count() > 0, 600
        win.services.pick_file = pick
        self.done("the clip is in")
        for shape, button in edit.shapes.buttons.items():
            if button.isChecked() != (shape == self.o.shape): self.press(button)
        yield "the shape", lambda: list(edit.shapes.values()) == [self.o.shape], 10
        if self.o.recorded:
            edit._source = lambda take: "teleprompter"
            edit.update_make()
        if self.o.echo:
            if not edit.remove_echo.isEnabled(): raise Failed("echo cannot be chosen: " + edit.echo_note.text())
            self.press(edit.remove_echo)
        if self.o.style:
            at = edit.style_box.findData("style:" + self.o.style)
            if at < 0: raise Failed("there is no style " + self.o.style)
            edit.style_box.setCurrentIndex(at)
        yield "Make the video to wake", edit.make.isEnabled, 60
        last = edit.job
        self.press(edit.make)
        yield "the job to start", lambda: edit.job is not last, 60
        job, ended, doing = edit.job, [], ["making it: getting started"]

        def next_step(n, total, text):                      # a time belongs to the step that is over
            self.done(doing[0]); doing[0] = "making it, step %d of %d: %s" % (n, total, text)
        told = []
        job.note.connect(lambda *what: told.append([str(x) for x in what]))
        job.step.connect(next_step)
        job.finished.connect(lambda status, reason, result: ended.append((status, reason)))
        yield "the video", lambda: bool(ended) or win.job_room is None, 3 * HOUR
        if ended and ended[0][0] != "done": raise Failed("the video: %s, %s" % ended[0])
        self.done(doing[0])
        self.done("what it said", notes=[t for t in told])
        yield "the finished page", lambda: edit.stack.currentWidget() is edit.done, 60
        rows = {shape: {"check": row["pill"].text(), "findings": row["findings"], "file": win.project.path(row["video"]["file"])}
                for shape, row in edit.shape_rows.items()}
        self.done(edit.done_title.text(), video=rows)
        if self.o.shape not in edit.shape_rows: raise Failed("the video does not have the shape that was asked for")
        video = edit.shape_rows[self.o.shape]["video"]
        if video.get("check") != "PASS" or video.get("fails"): raise Failed("the check of the video: " + rows[self.o.shape]["check"])
        if not os.path.isfile(rows[self.o.shape]["file"]): raise Failed("the finished video is not there")

    def all_pages(self):
        """Is anything too wide for this window? Only reported: a sideways scroll bar is not always wrong."""
        from PySide6.QtWidgets import QScrollArea
        for view, page in self.win.pages.items():
            if view in self.win.rooms and self.win.project is None: continue
            yield self.go(view)
            yield "the page to settle", iter([False, False, True]).__next__, 10
            self.report["pages"][view] = {"picture": self.picture("page " + view), "too_wide_by": max(
                [a.horizontalScrollBar().maximum() for a in page.findChildren(QScrollArea) if a.isVisible()] or [0])}
        self.done("all pages")


def options(argv):
    p = argparse.ArgumentParser(description="Drive the Studio's window without a mouse.")
    p.add_argument("--app", required=True); p.add_argument("--out", required=True)
    p.add_argument("--parts", action="store_true"); p.add_argument("--preview", action="store_true")
    p.add_argument("--refuse"); p.add_argument("--clip"); p.add_argument("--size")
    p.add_argument("--recorded", action="store_true"); p.add_argument("--echo", action="store_true"); p.add_argument("--style")
    p.add_argument("--shape", choices=("16x9", "9x16"), default="16x9")
    o = p.parse_args(argv)
    if o.clip and not os.path.isfile(o.clip): p.error("there is no clip at " + o.clip)
    if o.size and not re.fullmatch(r"\d+x\d+", o.size): p.error("--size is for example 1024x690")
    os.makedirs(o.out, exist_ok=True)
    if os.listdir(o.out): p.error("--out must be new or empty")
    o.out = os.path.abspath(o.out)
    return o


def main(argv=None):
    o = options(sys.argv[1:] if argv is None else argv)
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"): os.environ.pop(name, None)      # as Studio.pyw does
    os.environ["PYTHONNOUSERSITE"] = "1"
    sys.path.insert(0, os.path.abspath(o.app))
    from studio.__main__ import main as studio
    drives = []

    def ready():
        from PySide6.QtWidgets import QApplication
        drives.append(Drive(o, QApplication.instance()))
        try: drives[0].start()
        except Exception as e:
            drives[0].report["problem"] = "%s: %s" % (type(e).__name__, e)
            QApplication.instance().exit(1)
    code = studio(["--preview"] if o.preview else [], ready=ready)
    report = drives[0].report if drives else {"ok": False, "problem": "the Studio did not open"}
    print("OK" if report["ok"] else "FAILED: " + report.get("problem", "it was closed before the end"), flush=True)
    return code or (0 if report["ok"] else 1)


if __name__ == "__main__":
    sys.exit(main())
