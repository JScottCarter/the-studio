"""Makes podcasts on StudioTest through the Podcast page, without a mouse. SPDX-License-Identifier: GPL-3.0-or-later

    files\\python\\python.exe -I podcast_try.py --app <folder with studio\\> --clip short.mp4 --out results [--bat <seconds>] [--only-bat]

It uses drive.py, which lies beside this file, and the parts the installed Studio has fetched.
1. A new project with one recording, whose file name has an ampersand and a letter that is not English in it. Music before
   it, music under it, a cover picture, an M4A too: the podcast is made, and its files and its account are looked at.
2. On the finished page: listen, then a chapter's name is changed and it is made again. The first version must stay as it was.
3. With --bat: the recording is dropped onto Make Podcast.bat, the way Explorer does it. Stopped after that many seconds.
   --only-bat leaves out 1 and 2. On StudioTest those take about 15 minutes, and this about 10.

report.json and the pictures hold the answers. The exit code is 0 when all went well.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive  # noqa: E402

Failed = drive.Failed
NAME = "first & föhn_take_01"
TOOLS = {}
ONLY_BAT = []


def tune(path, seconds=8):
    with wave.open(path, "wb") as f:
        f.setnchannels(2); f.setsampwidth(2); f.setframerate(44100)
        f.writeframes(b"".join(struct.pack("<hh", v, v) for v in (int(6000 * math.sin(i * (.031 if i // 22050 % 2 else .047))) for i in range(44100 * seconds))))


class Podcasts(drive.Drive):
    def walk(self):
        yield from self.first_run()
        if ONLY_BAT: self.tools(); return
        self.o.shelf = os.path.join(self.o.out, "chosen files"); os.makedirs(self.o.shelf)
        take, music, bed, cover = (os.path.join(self.o.shelf, n) for n in (NAME + ".mp4", "opening & tune.wav", "quiet.wav", "cover.png"))
        shutil.copyfile(self.o.clip, take); tune(music); tune(bed)
        from PySide6.QtGui import QColor, QImage
        image = QImage(3000, 3000, QImage.Format.Format_RGB32); image.fill(QColor("#1f6f78")); image.save(cover)
        yield from self.fill(take, music, bed, cover)
        first = yield from self.make(self.room.make)
        yield from self.listen()
        yield from self.again(first)

    def fill(self, take, music, bed, cover):
        win = self.win
        yield self.go("library")
        self.press(self.find(win.library, "new_video"))
        yield "the name box", win.library.name_box.isVisible, 10
        win.library.name_box.setText(time.strftime("Podcast & test %H%M%S"))
        self.press(self.find(win.library, "create"))
        yield "the new project", lambda: win.project is not None and win.view == "script", 30
        yield self.go("podcast")
        self.room = room = win.rooms["podcast"]
        wanted = []
        room.pick = lambda *a, **k: list(wanted)
        still = lambda: room._work is None
        for path, act, there in ((take, room.add_recordings, lambda: len(room.parts.rows) == 1),
                                 (music, lambda: room.choose_music(next(iter(room.choices["music"]))), lambda: next(iter(room.choices["music"].values()))["file"]),
                                 (bed, lambda: room.choose_music("bed"), lambda: room.choices["bed"]["file"]),
                                 (cover, room.choose_cover, lambda: room.choices["cover"])):
            wanted[:] = [path]
            self.after(0, act)
            yield "the copy of " + os.path.basename(path), lambda there=there: still() and bool(there()), 120
        if not room.m4a.isChecked(): room.m4a.click()
        room.texts["title"].setText("A try: 50% & more"); room.texts["title"].textEdited.emit("A try: 50% & more"); room._set("title", "A try: 50% & more")
        yield "Make the podcast to wake", room.make.isEnabled, 300
        self.done("the page is filled in")

    def make(self, button):
        room, last, ended, told, steps = self.room, self.room.job, [], [], []
        self.press(button)
        yield "the job to start", lambda: room.job is not last and room.job is not None, 60
        job, began = room.job, time.monotonic()
        job.note.connect(lambda *what: told.append([str(x) for x in what]))
        job.step.connect(lambda n, total, text: steps.append([round(time.monotonic() - began, 1), n, total, text]))
        job.finished.connect(lambda status, reason, result: ended.append((status, reason)))
        shown = [False]

        def over():
            if not shown[0] and steps: shown[0] = True; self.picture("while it is made")
            return bool(ended)
        yield "the podcast", over, drive.HOUR
        self.done("made", steps=steps, notes=told, ended=ended[0])
        if ended[0][0] != "done": raise Failed("the podcast: %s, %s" % ended[0])
        yield "the finished page", lambda: room.stack.currentWidget() is room.done, 60
        folder = room.project.path(room.done.version)
        with open(os.path.join(folder, "podcast.json"), encoding="utf-8") as f: account = json.load(f)
        files = {name: os.path.getsize(os.path.join(folder, name)) for name in sorted(os.listdir(folder))}
        self.done(room.done.title.text(), summary=room.done.summary.text(), account=account, files=files)
        missing = [k for k, name in account["files"].items() if not name or not files.get(name)]
        if missing: raise Failed("these files are missing or empty: " + ", ".join(missing))
        if not account["check"]["ok"]: raise Failed("the check: " + " ".join(account["check"]["problems"]))
        for key in ("mp3", "wav", "m4a", "srt", "vtt", "notes", "transcript", "podcast.json"):
            name = account["files"].get(key) or (key if key in files else None)
            if name and os.path.splitext(name)[1] not in (".wav",):
                os.makedirs(os.path.join(self.o.out, room.done.version.replace("/", "-")), exist_ok=True)
                shutil.copy(os.path.join(folder, name), os.path.join(self.o.out, room.done.version.replace("/", "-"), name))
        return folder, {n: self.print_of(os.path.join(folder, n)) for n in files if os.path.isfile(os.path.join(folder, n))}

    @staticmethod
    def print_of(path):
        with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()

    def listen(self):
        """This computer has no loudspeaker: only reported. It must not hold the file or end in an error."""
        bar, until = self.room.done.bar, time.monotonic() + 4
        self.press(bar.button)
        yield "the player", lambda: time.monotonic() > until, 10
        self.done("listen", button=bar.button.text(), place=round(bar.at(), 1), said=bar.said.text())
        self.room.sound.stop()

    def again(self, first):
        from PySide6.QtWidgets import QLineEdit
        page = self.room.done
        box = next((b for b in page.chapter_card.findChildren(QLineEdit) if b.isVisible()), None)
        if box is None:
            self.press(next(b for b in page.chapter_card.findChildren(drive_button()) if b.isVisible()))
            yield "a chapter to name", lambda: any(b.isVisible() for b in page.chapter_card.findChildren(QLineEdit)), 10
            box = next(b for b in page.chapter_card.findChildren(QLineEdit) if b.isVisible())
        box.setFocus(); box.setText("My own & chapter"); box.textEdited.emit(box.text()); box.editingFinished.emit()
        yield "Make it again to wake", lambda: page.make.isVisible() and page.make.isEnabled(), 10
        self.done("a chapter is changed")
        second, _ = yield from self.make(page.make)
        folder, prints = first
        if second == folder: raise Failed("the first version was written over")
        if any(self.print_of(os.path.join(folder, n)) != p for n, p in prints.items()): raise Failed("the first version was changed")
        self.tools()

    def tools(self):
        TOOLS.update({k: v for k, v in self.win.services.setup.tools().items() if v})


def drive_button():
    from PySide6.QtWidgets import QPushButton
    return QPushButton


def drop(o):
    """Make Podcast.bat, with a file name that Windows does not quote: no space in it, and an ampersand."""
    folder = os.path.join(o.out, "drop"); os.makedirs(os.path.join(folder, "takes"))
    take = os.path.join(folder, "takes", "Tom&Jerry.mp4"); shutil.copyfile(o.clip, take)
    engines = os.path.join(folder, "engines"); shutil.copytree(TOOLS["engines"], engines)
    os.makedirs(os.path.join(engines, "tts", ".venv"))
    subprocess.run(["cmd", "/c", "mklink", "/J", os.path.join(engines, "tts", ".venv", "Scripts"), os.path.dirname(TOOLS["python"])], check=True, capture_output=True)
    env = dict(os.environ, HF_HOME=TOOLS["hf_home"], HF_HUB_OFFLINE="1", PATH=os.path.dirname(TOOLS["ffmpeg"]) + os.pathsep + os.environ["PATH"])
    if TOOLS.get("engine_site"): env["PYTHONPATH"] = TOOLS["engine_site"]
    with open(os.path.join(o.out, "bat.log"), "wb") as log:
        p = subprocess.Popen('cmd.exe /c ""%s" %s"' % (os.path.join(engines, "Make Podcast.bat"), take), stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd=folder)
        try: p.wait(o.bat)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            return {"ok": False, "problem": "not finished in %d s" % o.bat}
    made = {}
    for at, _, names in os.walk(folder):
        if os.path.basename(at) == "podcast": made = {n: os.path.getsize(os.path.join(at, n)) for n in names}
    return {"ok": any(n.endswith(".mp3") for n in made), "files": made}


def main():
    p = argparse.ArgumentParser()
    for name in ("--app", "--clip", "--out"): p.add_argument(name, required=True)
    p.add_argument("--bat", type=int, default=0); p.add_argument("--only-bat", action="store_true")
    o = p.parse_args()
    if o.only_bat: ONLY_BAT.append(True)
    drive.Drive = Podcasts
    code = drive.main(["--app", o.app, "--clip", o.clip, "--out", o.out])
    if o.bat and TOOLS:
        began = time.monotonic()
        try: answer = drop(argparse.Namespace(out=os.path.abspath(o.out), clip=os.path.abspath(o.clip), bat=o.bat))
        except Exception as e: answer = {"ok": False, "problem": "%s: %s" % (type(e).__name__, e)}
        answer["seconds"] = round(time.monotonic() - began, 1)
        with open(os.path.join(o.out, "drop.json"), "w", encoding="utf-8") as f: json.dump(answer, f, indent=1)
        print("Make Podcast.bat:", answer, flush=True)
        code = code or (0 if answer["ok"] else 1)
    return code


if __name__ == "__main__":
    sys.exit(main())
