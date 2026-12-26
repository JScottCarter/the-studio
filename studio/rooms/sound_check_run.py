"""Runs the engine's sound check for the window: it measures the recordings and makes the samples.
SPDX-License-Identifier: GPL-3.0-or-later

    run = Measure(tools(), parent)
    run.progress.connect(...); run.done.connect(...); run.failed.connect(...)
    run.start(folder, [(1, "Headset", "raw", 70), ...])        # files chk_1.wav, ... in folder
    run.stop()                                                 # nothing is left running, and no signal comes after it

It needs scipy, so it runs in the engine's Python, as a program of its own and not as a job: a video that is being made
goes on. It starts programs itself (the trained noise network), so it runs in a procs.Tree and not a QProcess: ending a
QProcess on Windows leaves the programs under it running, and a Tree ends them all, also when the app dies.
"""
import json
import os
from pathlib import Path
import queue
import shutil
import threading
import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from studio.jobs import host, procs
from studio.jobs.adapters.make_video import NETWORK_NOISE

SECONDS = 240                                # about 15 are usual; an old computer gets its time, a hang does not
LOG = "sound_check.log"
NO_TOOLS = "The sound check needs the editing tools, and they are not installed yet. You can get them in Settings."
NOT_STARTED = "The sound check could not be started. Close other programs and try again."
TOO_LONG = "Measuring took too long, so it was stopped. Close other programs, or tick fewer microphones, and try again."
NO_ROOM = "There is not enough free space on this disk for the sound check. Make some room and try again."
BROKE = "The sound check stopped before it was finished. Please try again."


def command(tools, folder, items, pick=None, fixed_level=False):
    """(what to run, its environment): the noise goes the way a video's clean-up takes it out (make_video.clean_voice)"""
    env = host.engine_env({"tools": tools})
    env["STUDIO_VOICE_STRENGTH"] = "auto"
    if tools.get("voice_tools") and NETWORK_NOISE: env.update(STUDIO_VOICE_TOOLS=str(tools["voice_tools"]), STUDIO_VOICE_NOISE="1")
    argv = [str(tools["python"]), "-u", str(Path(tools["engines"]) / "sound_check.py"), "--dir", str(folder), "--desc", json.dumps([list(i) for i in items])]
    return argv + (["--pick", str(pick)] if pick is not None else []) + (["--fixed-level"] if fixed_level else []), env


class Measure(QObject):
    progress, done, failed = Signal(str), Signal(dict), Signal(str)

    def __init__(self, tools, parent=None):
        super().__init__(parent)
        self.tools, self.limit, self.run, self.folder = dict(tools or {}), SECONDS, None, None
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self._look)
        if QCoreApplication.instance(): QCoreApplication.instance().aboutToQuit.connect(self.stop)

    def running(self): return self.run is not None

    def start(self, folder, items, pick=None, fixed_level=False):
        """A check that is still running is stopped first. The answer always comes as a signal, after this returns."""
        self.stop()
        self.folder = Path(folder)
        self.run = run = dict(tree=None, lines=queue.Queue(), out=[], err=[], until=time.monotonic() + self.limit, problem=None)
        python, engines = self.tools.get("python"), self.tools.get("engines")
        if not (python and engines and os.path.isfile(python) and os.path.isfile(os.path.join(engines, "sound_check.py"))): run["problem"] = NO_TOOLS
        else:
            argv, env = command(self.tools, folder, items, pick, fixed_level)
            try: run["tree"] = procs.Tree(argv, env=env, cwd=str(folder), stdin=False)
            except (OSError, ValueError) as why: run["problem"] = NOT_STARTED; run["err"].append(repr(why))
        if run["tree"]:
            run["readers"] = [threading.Thread(target=self._read, args=(run["tree"].stdout, lambda line: (run["out"].append(line), run["lines"].put(line))), daemon=True),
                              threading.Thread(target=self._read, args=(run["tree"].stderr, run["err"].append), daemon=True)]
            for reader in run["readers"]: reader.start()
        self.timer.start()

    @staticmethod
    def _read(pipe, take):
        try:
            for line in iter(pipe.readline, b""): take(line.decode("utf-8", "replace").strip())
        except (OSError, ValueError):                       # the pipe was closed under it
            pass

    def _look(self):
        run = self.run
        if run is None: return
        ended = run["tree"] is None or (run["tree"].poll() is not None and not any(r.is_alive() for r in run["readers"]))
        while not run["lines"].empty():
            line = run["lines"].get()
            if line.startswith("SOUND ") and not line.startswith("SOUND detail"):
                self.progress.emit(line[6:])
                if self.run is not run: return              # the window stopped it, or started another
        if not ended:
            if time.monotonic() > run["until"]: self._finish(TOO_LONG)
            return
        if run["problem"]: return self._finish(run["problem"])
        try: result = json.loads(next((line for line in reversed(run["out"]) if line.startswith("{")), ""))
        except ValueError: result = None
        if run["tree"].poll() != 0 or not isinstance(result, dict):
            said = "\n".join(run["err"])
            return self._finish(NO_ROOM if "Errno 28" in said or "No space left" in said or "WinError 112" in said else BROKE)
        self._finish(result.get("error"), result)

    def _finish(self, problem, result=None):
        self._end()
        if problem: self.failed.emit(problem)
        else: self.done.emit(result)

    def stop(self):
        """End it, with everything it started. No signal follows."""
        self._end()

    def _end(self):
        run, self.run = self.run, None
        self.timer.stop()
        if run is None: return
        if run["tree"]: run["tree"].close()                 # also ends whatever is still running under it
        try:
            (self.folder / LOG).write_text("\n".join([*(line for line in run["out"] if not line.startswith("{")), *run["err"], ""]), encoding="utf-8")
            for left in self.folder.glob("*.part"): left.unlink()                        # samples that were not finished
            for left in (self.folder / ".studio-voice").glob("*/"): shutil.rmtree(left, ignore_errors=True)
        except OSError:
            pass
