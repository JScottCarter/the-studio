"""The second camera's files are prepared here after a take, one at a time and out of the way of the next take.

SPDX-License-Identifier: GPL-3.0-or-later

What is still to do is read from the takes folder itself, so a take from before a crash is found too. What came
of it is kept there as well (cam2_done.json), never in the project's index, which another room may be changing.
"""
from collections import deque
import json
from pathlib import Path
import time

from PySide6.QtCore import QCoreApplication, QObject, Signal

from studio.core import atomic, log
from studio.shell import widgets as w
from studio.rooms.take_files import media_tools
from .finish import finish
from .recorder import SLOW

DONE = "cam2_done.json"
_one = None


def after():
    """The one line of work of this Studio."""
    global _one
    if _one is None:
        _one = After(QCoreApplication.instance())
    return _one


def kept(project, take):
    """The folder with this take's own recordings when a second camera recorded too, else None."""
    recording = take.get("recording")
    if not isinstance(recording, str):
        return None
    staged = Path(project.path(recording)).parent
    return staged if (staged / "cam2.json").is_file() else None


def _json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class After(QObject):
    changed = Signal(str)                       # the take's path, at a start, at each new percent and at the end

    def __init__(self, parent=None):
        super().__init__(parent)
        self.line, self.now, self.work = deque(), None, None
        self.notes = {}                         # staged folder: what came of it in this run of the Studio
        self.held = self.stopping = False
        self.percent = 0
        if parent is not None:
            parent.aboutToQuit.connect(self.leave)

    def look(self, project, media):
        """Take on what this project still needs. `media`: ffmpeg and ffprobe. Never raises into a take or a room."""
        try:
            self.take_on(project, media)
        except Exception:
            log.get("camera2").exception("looking for work failed")

    def take_on(self, project, media):
        known = {job[1] for job in self.line} | set(self.notes) | ({self.now[1]} if self.now else set())
        for take in project.takes():
            staged = kept(project, take)
            if staged and staged not in known and not (staged / DONE).is_file():
                self.line.append((project, staged, take["file"], media))
        self.go()

    def visit(self, project, services):
        """A room shows this project. What an earlier run of the Studio left undone goes on."""
        if project is None or services.fake:
            return
        try:
            media = media_tools(services.setup.tools(), services.settings.get("folders.ffmpeg"))
        except Exception:
            return                              # no ffmpeg yet: at the next visit
        self.look(project, media)

    def hold(self, on):
        """While a take runs, the computer is for the cameras."""
        self.held = bool(on)

    def state(self, path):
        """None when nothing is open for this take, else how far it is in percent."""
        same = lambda job: Path(job[0].path(job[2])) == Path(path)
        if self.now and same(self.now):
            return self.percent
        return 0 if any(map(same, self.line)) else None

    def note(self, project, take):
        """{"problem"} or {"got", "lost"} once this take's second camera is done with, else {}."""
        staged = kept(project, take)
        return (self.notes.get(staged) or _json(staged / DONE)) if staged else {}

    def go(self):
        if self.work or not self.line or self.stopping:
            return
        self.now, self.percent = self.line.popleft(), 0
        project, staged, take, media = self.now
        target = Path(project.path(take))

        def work():
            timing, info = _json(staged / "timing.json"), _json(staged / "recording.json")
            picture = timing.get("picture")
            script = staged / "script.txt"
            return finish(staged, target, (picture.get("rate") if isinstance(picture, dict) else None) or "0",
                          timing.get("clock_points"), info.get("cues"),
                          script.read_text(encoding="utf-8") if script.is_file() else "", media, self.progress, self.asked,
                          counts=info.get("cue_word_counts"))
        self.work = w.Work(work, self)
        self.work.done.connect(self.finished)
        self.work.start()
        self.changed.emit(str(target))

    def asked(self):
        """Called from the work itself: wait here while a take runs."""
        while self.held and not self.stopping:
            time.sleep(.1)
        return self.stopping

    def progress(self, done, total):
        percent = int(100 * done / max(1, total))
        if percent != self.percent:
            self.percent = percent
            self.changed.emit(self.now[0].path(self.now[2]))

    def finished(self, info, problem):
        self.work.wait()
        self.work.deleteLater()
        project, staged, take, _ = self.now
        self.work = self.now = None
        info = info if isinstance(info, dict) else {"problem": problem or "The second camera recorded nothing."}
        if not info.get("stopped"):             # stopped: it is found again at the next start
            frames = info.get("frames") or {}
            note = {"problem": info["problem"]} if info.get("problem") else {"got": frames.get("got"), "lost": frames.get("lost")}
            if (frames.get("pace") or SLOW) < SLOW:
                note["pace"] = frames["pace"]
            if info.get("marks_lost"):
                note["marks_lost"] = True
            self.notes[staged] = note
            if not info.get("again"):
                try:
                    atomic.write_json(str(staged / DONE), note, keep_bak=False)
                except OSError:
                    pass                        # it is worked out again at the next start
        self.changed.emit(project.path(take))
        self.go()

    def leave(self):
        self.stopping = True
        if self.work:
            self.work.wait(20000)
