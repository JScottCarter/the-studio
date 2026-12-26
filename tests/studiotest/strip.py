"""Tries the script strip on a real Windows desktop: what a test without a screen cannot show. SPDX-License-Identifier: GPL-3.0-or-later

It moves the mouse and presses keys, so nobody may use the computer meanwhile (about 3 minutes, more with --follow):

    files\\python\\python.exe -I strip.py --app files\\app --out results [--follow]

    --app <folder>   the folder that holds studio\\
    --out <folder>   report.json and pictures go here. It must be new or empty
    --follow         also fetch the part that follows the voice (178 MB) and let Windows' own voice read to it

No camera or microphone is needed: stand-ins take their place. Settings and project are temporary.
"""
import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

GREEN = (20, 200, 60)
SCRIPT = ("Welcome back to the channel. Today we look at three simple ways to make your videos sound better. "
          "First, move the microphone closer to your mouth. Second, turn off anything in the room that makes a noise. "
          "Third, record a few seconds of silence before you start.")
KEYS = {"ctrl": 0x11, "alt": 0x12, "f7": 0x76, "f8": 0x77, "f11": 0x7A, "m": 0x4D, "p": 0x50, "t": 0x54}


def press(*names):
    for flag, order in ((0, names), (2, names[::-1])):
        for name in order: ctypes.windll.user32.keybd_event(KEYS[name], 0, flag, 0)


def mouse(x, y, *events):
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    for event in events: ctypes.windll.user32.mouse_event(event, 0, 0, 0, 0)


def other_program(log):
    """A green window of another program over the whole screen. It writes down every click and key it gets, and holds
    Ctrl+Alt+M, so the Studio cannot have that one."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication, QWidget
    ctypes.windll.user32.RegisterHotKey(None, 1, 3, KEYS["m"])
    app = QApplication([])
    note = open(log, "a", buffering=1)

    class Green(QWidget):
        def mousePressEvent(self, event): note.write("click\n")
        def keyPressEvent(self, event): note.write("key %d\n" % event.key())
    window = Green()
    window.setWindowFlags(Qt.FramelessWindowHint)
    look = window.palette(); look.setColor(QPalette.Window, QColor(*GREEN)); window.setPalette(look)
    window.showFullScreen()
    app.exec()


class Try:
    def __init__(self, options):
        self.o, self.report = options, {"checks": [], "facts": {}}

    def check(self, name, good, **more):
        self.report["checks"].append(dict(name=name, good=bool(good), **more))
        print("%-6s %s %s" % ("ok" if good else "FAILED", name, more or ""), flush=True)
        with open(os.path.join(self.o.out, "report.json"), "w", encoding="utf-8") as f: json.dump(self.report, f, indent=1)

    def record(self):
        from studio.rooms import capture

        class Devices:
            def __init__(self, dialog):
                self.audio = self.stream = None
                self.kept = [SimpleNamespace(id=lambda n=n: n, description=lambda n=n: n) for n in ("Test microphone", "Test camera")]
                dialog.mics.addItem("Test microphone", self.kept[0]); dialog.cameras.addItem("Test camera", self.kept[1])
            def __getattr__(self, name): return lambda *a, **k: None
        dialog = capture.Capture(self.parent, self.project, self.tools, Devices)
        dialog.show()
        self.wait(400)
        return dialog, dialog.prompt, dialog.prompt.window_box

    def wait(self, ms):
        from PySide6.QtCore import QEventLoop, QTimer         # the Studio's own Python has no QtTest
        loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()

    def heard(self):
        with open(self.log) as f: return f.read()

    def seen(self, picture, box):
        """What stands where the strip is: the share of pure green, and of black, away from its edge."""
        wide = picture.width() / box.screen().geometry().width()
        g, all_, green, black = box.geometry(), 0, 0, 0
        for x in range(g.x() + 20, g.right() - 20, 7):
            for y in range(g.y() + 12, g.bottom() - 12, 5):
                c = picture.pixelColor(int(x * wide), int(y * wide)); all_ += 1
                green += abs(c.red() - GREEN[0]) + abs(c.green() - GREEN[1]) + abs(c.blue() - GREEN[2]) < 25
                black += c.red() + c.green() + c.blue() < 12
        return {"green": round(green / all_, 2), "black": round(black / all_, 2)}

    def screens(self, name, box):
        """The screen as three kinds of recorder see it."""
        from PySide6.QtGui import QImage
        out = {}
        path = os.path.join(self.o.out, name + "-print.png")
        picture = box.screen().grabWindow(0).toImage(); picture.save(path); out["print"] = self.seen(picture, box)
        for way, source in (("duplication", "ddagrab=framerate=5"), ("windows_graphics", "gfxcapture=monitor_idx=0")):
            path = os.path.join(self.o.out, "%s-%s.png" % (name, way))
            try:
                run = subprocess.run([self.ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", source + ",hwdownload,format=bgra", "-frames:v", "1",
                                      path], capture_output=True, text=True, timeout=40, creationflags=0x08000000)
                picture = QImage(path)
                out[way] = self.seen(picture, box) if not picture.isNull() else {"not possible here": run.stderr[-200:]}
            except Exception as e: out[way] = {"not possible here": "%s: %s" % (type(e).__name__, e)}
        return out

    def run(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from studio.core import paths
        from studio.project.store import Project
        from studio.rooms import take_files
        from studio.settings.store import Settings
        from studio.setup.api import Setup
        from studio.shell import theme
        app = QApplication([]); app.setQuitOnLastWindowClosed(False); app.setStyleSheet(theme.qss("dark"))
        errors, told = [], sys.excepthook
        sys.excepthook = lambda kind, error, trace: (errors.append("%s: %s" % (kind.__name__, error)), told(kind, error, trace))
        work = tempfile.mkdtemp(prefix="strip_")
        self.log = os.path.join(work, "other.txt"); open(self.log, "w").close()
        settings = Settings(os.path.join(work, "settings.json"))
        self.parent = QWidget(); self.parent.services = SimpleNamespace(settings=settings)
        self.project = Project.create("Strip", work); take_files.save_script(self.project, SCRIPT)
        setup = Setup(); self.tools = setup.tools()
        self.ffmpeg = self.tools.get("ffmpeg") or "ffmpeg"
        self.report["facts"].update(windows=sys.getwindowsversion().build, tools=self.tools, screens=[
            [s.name(), s.geometry().getRect(), s.devicePixelRatio(), round(s.physicalDotsPerInchX())] for s in app.screens()])
        other = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "--other", self.log])
        try:
            self.wait(4000)
            self.strip(settings)
            if self.o.follow: self.follow(setup, work)
        finally:
            other.terminate()
            self.check("no error in the Studio", not errors, errors=errors)

    def strip(self, settings):
        user = ctypes.windll.user32
        d, strip, box = self.record()
        strip.detach.click(); self.wait(600)
        ratio = box.devicePixelRatioF()
        spot = lambda x, y: ((box.x() + x) * ratio, (box.y() + y) * ratio)
        strip.snap(); self.wait(300)
        self.check("the strip floats at the top edge without a frame", strip.floating and box.y() == 0 and box.frameGeometry() == box.geometry(),
                   place=box.geometry().getRect())
        d.move(0, box.screen().geometry().height() - 60); self.wait(300)      # nothing of ours under the strip

        for back in (100, 88, 40):
            strip.set_background(back); self.wait(500)
            shown = self.screens("shown-%d" % back, box)
            self.check("seen in a picture of the screen, background %d%%" % back, shown["print"]["green"] < .9, **shown)
            for through in (False, True):
                strip.set_click_through(through); strip.message = ""; strip.set_hidden_from_capture(True); self.wait(700)
                agreed, hidden = strip.settings["hide_from_capture"], self.screens("hidden-%d-%s" % (back, "through" if through else "solid"), box)
                ways = [v for v in hidden.values() if "green" in v]
                self.check("hidden from recordings, background %d%%, mouse %s" % (back, "through" if through else "held"),
                           agreed and all(v["green"] > .97 for v in ways), ways=len(ways), windows_agreed=agreed, message=strip.message, **hidden)
                strip.set_hidden_from_capture(False); strip.set_click_through(False); self.wait(300)
                if strip.options: strip.options.close()
        strip.set_background(88); self.wait(400)

        # The mouse: held by the strip, then through it to the other program.
        middle = spot(box.width() / 2, 40)
        before = self.heard().count("click"); mouse(*middle, 2, 4); self.wait(400)
        self.check("the strip holds a click", self.heard().count("click") == before)
        strip.set_click_through(True); self.wait(300)
        mouse(*middle, 2, 4); self.wait(500)
        self.check("a click goes through to the other program", self.heard().count("click") == before + 1)
        ours = ctypes.c_ulong(); user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(ours))
        self.check("the other program is in front now", ours.value != os.getpid())
        press("f11"); self.wait(500)
        self.check("F11 ends it from the other program", not strip.click_through and "key" not in self.heard(), other=self.heard()[-80:])
        press("ctrl", "alt", "t"); self.wait(400)
        self.check("Ctrl+Alt+T does too, back on", strip.click_through)
        self.check("the way out is a button in Record", strip.way_out.isVisible()); strip.way_out.click(); self.wait(200)
        self.check("and it works", not strip.click_through)
        notes = {label: note for label, _, note in strip.keys.rows()}
        self.check("the key that the other program holds is named", "Ctrl+Alt+M" in notes["Put a marker in the take"], notes=notes)

        # Resize at the right edge, and move, with the mouse.
        wide = box.width(); x, y = spot(box.width() - 2, box.height() / 2)
        mouse(x, y, 2); self.drag(x, y, 90, 0); self.wait(1300)
        self.check("dragging the edge makes it wider", box.width() > wide + 40, before=wide, after=box.width(), kept=strip.settings["width_cm"])
        strip.next.setEnabled(True); index = d.index; at = strip.next.mapTo(box, strip.next.rect().center())
        mouse(*spot(at.x(), at.y()), 2, 4); self.wait(400)
        self.check("a button on the strip works after that", d.index == index + 1)
        place = box.pos(); x, y = spot(box.width() / 2, 40)
        mouse(x, y, 2); self.drag(x, y, -120, 60); self.wait(1300)
        self.check("dragging the words moves it", box.x() < place.x() - 60 and box.y() > place.y() + 20, after=box.geometry().getRect())
        kept = box.geometry()
        d.cleanup(); d.hide(); self.wait(300)
        got = user.RegisterHotKey(None, 77, 0x4000, KEYS["f11"]); user.UnregisterHotKey(None, 77)
        self.check("F11 is free again after Record", got)
        d, strip, box = self.record(); self.wait(500)
        self.check("next time it floats at the same place", strip.floating and abs(box.x() - kept.x()) <= 2 and abs(box.y() - kept.y()) <= 2
                   and abs(box.width() - kept.width()) <= 2, before=kept.getRect(), after=box.geometry().getRect())
        d.grab().save(os.path.join(self.o.out, "record.png"))
        strip.show_options(); self.wait(300); box.screen().grabWindow(0).save(os.path.join(self.o.out, "options.png"))
        if strip.options: strip.options.close()
        d.cleanup(); d.hide()

    def drag(self, x, y, dx, dy):
        """From another thread, because Windows runs its own loop inside the window while something is dragged."""
        import threading

        def move():
            time.sleep(.3)
            for i in range(1, 11): ctypes.windll.user32.SetCursorPos(int(x + dx * i / 10), int(y + dy * i / 10)); time.sleep(.03)
            ctypes.windll.user32.mouse_event(4, 0, 0, 0, 0)
        threading.Thread(target=move, daemon=True).start()
        self.wait(900)

    def follow(self, setup, work):
        """The recognizer in its own program, as Record starts it, hearing Windows' voice in real time."""
        import wave
        from studio.rooms import speech_worker
        ended = []
        setup.signals().finished.connect(lambda ok, why: ended.append((ok, why)))
        began = time.monotonic(); setup.install(["model_moonshine"])
        while not ended and time.monotonic() - began < 900: self.wait(200)
        self.check("the listening part is fetched", ended and ended[0][0], said=ended, seconds=round(time.monotonic() - began))
        sound, tools = os.path.join(work, "voice.wav"), setup.tools()
        text = SCRIPT.replace("'", "")
        subprocess.run(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                        "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,'Sixteen','Mono'); $s.SetOutputToWaveFile('%s',$f);"
                        "$s.Speak('%s'); $s.Dispose()" % (sound, text)], timeout=120, capture_output=True)
        with wave.open(sound) as w: data = w.readframes(w.getnframes())
        env = dict(os.environ, HF_HOME=tools["hf_home"], HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONIOENCODING="utf-8")
        if tools.get("engine_site"): env["PYTHONPATH"] = tools["engine_site"]
        import threading
        lines, began = [], time.monotonic()
        worker = subprocess.Popen([tools["python"], "-B", "-u", speech_worker.__file__], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=open(os.path.join(self.o.out, "worker.txt"), "w"), creationflags=0x08000000)
        threading.Thread(target=lambda: [lines.append((time.monotonic(), l.decode("utf-8", "replace").strip())) for l in worker.stdout], daemon=True).start()
        while not lines and worker.poll() is None and time.monotonic() - began < 240: self.wait(100)
        self.check("the recognizer starts", bool(lines) and lines[0][1] == "ready", seconds=round(time.monotonic() - began, 1))
        size, start = speech_worker.BLOCK_BYTES, time.monotonic()
        for i in range(0, len(data) - size, size):
            worker.stdin.write((0).to_bytes(4, "little") + data[i:i + size]); worker.stdin.flush()
            time.sleep(max(0, start + (i / size + 1) * .1 - time.monotonic()))
        time.sleep(4); worker.stdin.close(); worker.wait(20)
        with open(os.path.join(self.o.out, "worker.txt"), encoding="utf-8", errors="replace") as f: said = f.read()
        from studio.rooms.prompter import VoiceCursor, phrases
        rows, cursor, index, moves = phrases(SCRIPT), VoiceCursor(), 0, []
        for at, line in lines[1:]:
            kind, _, rest = line.partition(" ")
            now = cursor.silence(rows, index) if kind == "quiet" else cursor.update(rows, index, rest.partition(" ")[2])
            if now != index: moves.append([round(at - start, 2), rows[now]]); index = now
        self.check("the new recognizer was used, and the words reach the end", "moonshine" not in said and cursor.done, moves=moves,
                   answers=len(lines), sound_seconds=round(len(data) / 32000, 1), heard=[l for _, l in lines[-4:]])


def main():
    p = argparse.ArgumentParser(description="Try the script strip on a real Windows desktop.")
    p.add_argument("--app"); p.add_argument("--out"); p.add_argument("--follow", action="store_true"); p.add_argument("--other")
    o = p.parse_args()
    if o.other: return other_program(o.other)
    os.makedirs(o.out, exist_ok=True); o.out = os.path.abspath(o.out)
    if os.listdir(o.out): p.error("--out must be new or empty")
    sys.path.insert(0, os.path.abspath(o.app))
    one = Try(o)
    one.run()
    bad = [c["name"] for c in one.report["checks"] if not c["good"]]
    print("OK" if not bad else "FAILED: " + "; ".join(bad), flush=True)
    os._exit(1 if bad else 0)


if __name__ == "__main__":
    main()
