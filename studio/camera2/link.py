"""Studio's end of the second camera's process. Nothing here waits, and nothing raises into a take.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import base64
import json
from pathlib import Path
import shutil
import time

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, QTimer, Signal
from PySide6.QtGui import QImage

from studio.core import atomic, paths

SILENT = 15                             # seconds without a word from a process that has a running camera
STALL = 2.5                             # seconds between two looks, one apart: Studio itself was held up
STUTTER, ONE_PAUSE = 30, 10             # again and again: seconds forgiven without a word, and the most one pause counts
STARTING = 30                           # a slow disk can need a while for the first start
UNSAVED = 40                            # and to say that a recording is closed
CLOSING = 12000                         # ms to finish a recording when Studio itself closes

_leaving = set()                        # processes that still close a file after their window has gone


class Link(QObject):
    opened = Signal(str, dict)          # name, format
    picture = Signal(QImage, int, int)  # a small picture, and the real width and height
    recording = Signal()
    counted = Signal(int, int)          # got, lost
    pace = Signal(float)                # pictures a second
    light = Signal(list)                # [[ns, level], ...]
    saved = Signal(dict)
    trouble = Signal(str, bool)         # a sentence, and whether the camera is gone

    def __init__(self, parent=None, command=None):
        super().__init__(parent)
        self.command = command or [paths.python_program(), "-u", "-m", "studio.camera2.recorder"]
        self.process = None
        self.camera, self.height = "", 1080
        self.live = self.busy = False
        self.folder = self.stopped = None
        self.looked, self.stood = None, 0
        self.watch = QTimer(self, interval=1000)
        self.watch.timeout.connect(self.look)

    def open(self, camera, height=1080):
        """Give this camera to the process, and start the process when there is none."""
        if self.busy:
            return
        self.camera, self.height, self.live = camera, height, False
        self.heard, self.patience = time.monotonic(), STARTING
        if self.process is None:
            self.start()
        self.send(do="open", camera=camera, height=height)

    def start(self):
        p = self.process = QProcess(QCoreApplication.instance())
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(paths.app_root())
        p.setStandardErrorFile(QProcess.nullDevice())
        p.readyReadStandardOutput.connect(self.read)
        p.finished.connect(self.ended)
        p.errorOccurred.connect(self.not_started)
        p.start(self.command[0], self.command[1:])
        self.looked, self.stood = None, 0
        self.watch.start()

    def send(self, **message):
        if self.process is not None:
            self.process.write((json.dumps(message) + "\n").encode("utf-8"))

    def record(self, folder, delay=None):
        """False when there is no running camera to record."""
        if not self.live or self.busy:
            return False
        self.busy, self.folder, self.stopped = True, Path(folder), None
        self.send(do="record", folder=str(folder), delay=delay)
        return True

    def stop(self):
        if self.busy and self.stopped is None:
            self.stopped = time.monotonic()
        self.send(do="stop")

    def watch_light(self, on):
        self.send(do="light", on=bool(on))

    def read(self):
        p = self.process
        while p is not None and p is self.process and p.canReadLine():
            line = bytes(p.readLine())
            try:
                message = json.loads(line)
                kind = message["is"]
            except (ValueError, KeyError, TypeError):
                continue                                            # a camera driver may print here too
            self.heard, self.stood = time.monotonic(), 0
            if kind == "picture":
                image = QImage.fromData(base64.b64decode(message["jpeg"]))
                if not image.isNull():
                    self.picture.emit(image, message["width"], message["height"])
            elif kind == "open":
                self.live, self.patience = True, SILENT
                self.opened.emit(message["name"], message["format"])
            elif kind == "recording": self.recording.emit()
            elif kind == "count": self.counted.emit(message["got"], message["lost"])
            elif kind == "pace": self.pace.emit(float(message["pace"]))
            elif kind == "light": self.light.emit(message["at"])
            elif kind == "saved":
                self.busy = False
                self.saved.emit(message)
            elif kind == "problem":
                if message["fatal"]:
                    self.live, self.camera, self.patience = False, "", STARTING
                    if self.busy:                                   # it closes the file by itself now, and may hang in that
                        self.stopped = self.stopped or time.monotonic()
                self.trouble.emit(message["text"], message["fatal"])

    def look(self):
        # A Studio that stood still itself has not read what the process said meanwhile. That time does not count.
        now, before = time.monotonic(), self.looked
        self.looked = now
        held = now - before if before else 0
        if held > STALL and self.stood < STUTTER:
            self.stood += min(held, ONE_PAUSE)
            self.heard = min(now, self.heard + held)
            self.stopped = self.stopped and min(now, self.stopped + held)
            return
        if self.live and time.monotonic() - self.heard > self.patience or \
                self.process is not None and not self.live and self.camera and self.patience == STARTING \
                and time.monotonic() - self.heard > 3 * STARTING or \
                self.process is not None and self.busy and self.stopped and time.monotonic() - self.stopped > UNSAVED:
            self.process.kill()                                     # ended() says it

    def not_started(self, error):
        if error == QProcess.FailedToStart:
            self.ended()

    def ended(self, *_):
        p, self.process = self.process, None
        if p is None:
            return
        self.watch.stop()
        p.deleteLater()
        busy, self.busy, self.live = self.busy, False, False
        if busy:
            self.close_notes()
        self.trouble.emit("The second camera stopped working." + (" The main recording goes on." if busy else
                          " Choose it again to start it."), True)
        if busy:
            self.saved.emit({"got": 0, "lost": 0, "problem": "The second camera stopped before the end of the take."})

    def close_notes(self):
        """The process died in a recording. Say that nothing more will come, so nobody waits for it."""
        file = self.folder / "cam2.json"
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            data.update(done=True, problem="The second camera stopped before the end of the take.")
            atomic.write_json(str(file), data, keep_bak=False)
        except (OSError, ValueError, AttributeError):
            pass                                                    # it never began to record

    def close(self, folder=None):
        """Let the process end by itself: it first closes a recording that is still open. `folder` is not kept."""
        p, self.process = self.process, None
        self.live = self.busy = False
        self.watch.stop()
        if p is None:
            clear(folder)
            return
        p.readyReadStandardOutput.disconnect()
        p.finished.disconnect()
        p.errorOccurred.disconnect()
        p.write(b'{"do": "quit"}\n')
        let_go(p, folder)


def clear(folder):
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


def let_go(p, folder=None):
    if p.state() == QProcess.NotRunning:
        clear(folder)
        p.deleteLater()
        return
    if not _leaving:
        QCoreApplication.instance().aboutToQuit.connect(wait_for_all)
    _leaving.add(p)

    def gone(*_):
        _leaving.discard(p)
        clear(folder)                                               # its files are closed only now
        p.deleteLater()
    p.finished.connect(gone)
    QTimer.singleShot(UNSAVED * 1000, p, p.kill)


def wait_for_all():
    """Studio itself is closing. A take's second file is worth a few seconds."""
    for p in _leaving:
        p.closeWriteChannel()                                       # the recorder reads this as: hurry
    for p in list(_leaving):
        if not p.waitForFinished(CLOSING):
            p.kill()
            p.waitForFinished(1000)
