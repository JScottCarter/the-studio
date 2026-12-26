"""The setup interface used by the Studio UI (amendments 5 and 8).
SPDX-License-Identifier: GPL-3.0-or-later

Call from the UI thread. Work that fetches, checks or unpacks runs on a worker.
"""
import logging
import math
import os
import time
from dataclasses import dataclass, replace
from threading import Condition, Lock, Thread

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from . import tools as tool_finder
from .work import (
    BROKEN, CHECKING, DOWNLOADING, MISSING, PACK_STATES, PAUSED, READY,
    Need, PackStatus, SetupError, Stopped, Work,
)

_LOG = logging.getLogger(__name__)
_STOPPED = "Stopped. What was fetched is kept, and it picks up from there next time."
_PROGRESS_INTERVAL = 0.25
_STATES = {
    DOWNLOADING: ("Fetching %s", "Fetching it now."),
    CHECKING: ("Checking %s", "Checking it."),
    PAUSED: ("Paused: %s", "Paused. It picks up where it stopped."),
}
_VIDEO = ("engine_site", "model_whisper", "model_wav2vec2", "model_depth", "blender")
_SPEECH = ("engine_site", "model_whisper", "model_wav2vec2", "blender")
_ENGINE = ("engine_site",)
_RENDER = ("engine_site", "blender")
_NEEDS = {
    "make_video": _VIDEO,
    "hand_off": _ENGINE,
    "check": _SPEECH,
    "review": _SPEECH,
    "broll_find": _ENGINE,
    "broll_apply": _RENDER,
    "music_find": ("engine_site", "ffmpeg"),
    "music_apply": _RENDER + ("ffmpeg",),
    "broll_search": _ENGINE,
    "music_list": ("engine_site", "ffmpeg"),
    "music_preview": ("engine_site", "ffmpeg"),
    "podcast": ("engine_site", "model_whisper", "model_wav2vec2", "ffmpeg"),
}


class Busy(Exception):
    """An install is running or paused."""


class NoRoom(SetupError):
    """There is not enough room on the data disk."""


@dataclass(frozen=True)
class Progress:
    pack: str
    state: str
    done_bytes: int
    total_bytes: int
    all_done_bytes: int
    all_total_bytes: int
    seconds_left: int
    text: str


class Signals(QObject):
    progress = Signal(object)
    pack_changed = Signal(object)
    finished = Signal(bool, str)


class _Install:
    """The shared control for one install. The worker observes it at checkpoints."""

    def __init__(self):
        self.condition = Condition()
        self.action = None

    def request(self, action):
        with self.condition:
            if self.action != "cancel":
                self.action = action
                self.condition.notify_all()

    def checkpoint(self):
        with self.condition:
            if self.action is not None:
                raise Stopped()


class _Ahead:
    """Downloads the packs that come next while one is unpacked, which can take many minutes and needs no internet."""

    def __init__(self, work, names, control, arrived):
        self._work, self._names, self._control, self._arrived = work, names, control, arrived
        self._end, self._thread = False, None

    def start(self, keep_free):
        """keep_free: the bytes the unpacking may still need, which a download must not take."""
        if self._names and self._thread is None:
            self._thread = Thread(target=self._run, args=(keep_free,), name="Studio setup, next part", daemon=True)
            self._thread.start()

    def stop(self):
        """Two must never write one file, so this waits until it has let go."""
        with self._control.condition:
            self._end = True
            self._control.condition.notify_all()
        if self._thread is not None: self._thread.join()

    def _over(self): return self._end or self._control.action == "cancel"

    def _go_on(self):
        """Pause and Stop hold for this too. After a pause it carries on."""
        with self._control.condition:
            self._control.condition.wait_for(lambda: self._over() or self._control.action != "pause")
            if self._over(): raise Stopped()

    def _sleep(self, seconds):
        """The wait before another try. Stop ends it at once."""
        with self._control.condition: self._control.condition.wait_for(self._over, seconds)

    def _run(self, keep_free):
        def go_on(name):
            self._go_on()
            self._arrived(name)
        for name in self._names:
            try:
                self._work.fetch_ahead(name, lambda: go_on(name), keep_free, self._sleep)
                self._arrived(name, True)
            except Stopped: return
            except Exception: _LOG.warning("Fetching %s early did not work; it is fetched in its turn", name, exc_info=True)


class Setup(QObject):
    _update = Signal(object, object)
    _complete = Signal(bool, str)
    _blender_checked = Signal(object)

    def __init__(self, **work_options):
        super().__init__()
        self._work = Work(**work_options)
        self._worker_lock = Lock()
        self._signals = Signals(self)
        self._install = None
        self._active_pack = None
        self._blender_probe = None
        self._pending_progress = None
        self._pending_finish = None
        self._last_progress = -math.inf
        self._looked, self._looked_at = {}, -math.inf
        self._progress_timer = QTimer(self)
        self._progress_timer.setSingleShot(True)
        self._progress_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._progress_timer.timeout.connect(self._emit_progress)
        self._update.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        self._complete.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self._blender_checked.connect(self._finish_blender_probe, Qt.ConnectionType.QueuedConnection)

    def _look(self, what, read):
        """What the disk says. During an install the window asks many times for each step of progress, and a slow disk that
        is busy unpacking cannot answer each time, so one look serves until the next step (or for one interval)."""
        now = time.monotonic()
        if not self.busy() or now - self._looked_at > _PROGRESS_INTERVAL: self._looked = {}
        if not self._looked: self._looked_at = now
        if what not in self._looked: self._looked[what] = read()
        return self._looked[what]

    def status(self) -> list[PackStatus]:
        rows = self._look("status", self._work.status)
        self._start_blender_probe(rows)
        active = self._active_pack
        if active is None:
            return rows
        return [
            replace(active, done_bytes=row.done_bytes) if row.name == active.name else row
            for row in rows
        ]

    def need(self) -> Need:
        return self._look("need", self._work.need)

    def install(self, packs: list[str] | None = None) -> None:
        if self.busy():
            raise Busy("busy")
        if packs is not None:
            for name in packs:
                self._work.manifest.pack(name)
        needed = self.need()
        if not needed.enough_room:
            raise NoRoom(self._work.no_room_sentence(needed))
        asked = [
            row for row in self._work.status()
            if row.state != READY and (packs is None or row.name in packs)
        ]
        control = self._install = _Install()
        if not asked:
            self._complete.emit(True, "")
            return
        worker = Thread(target=self._run, args=(control, asked), name="Studio setup", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            self._install = None
            raise

    def pause(self) -> None:
        if self._install is not None:
            self._install.request("pause")

    def resume(self) -> None:
        if self._install is not None:
            self._install.request(None)

    def cancel(self) -> None:
        if self._install is not None:
            self._install.request("cancel")

    def busy(self) -> bool:
        return self._install is not None

    def tools(self) -> dict[str, str | None]:
        layout, _, _, unasked = self._work.tools_report()
        if unasked:
            self._start_blender_probe(self._work.status(), unasked)
        return {key: os.path.abspath(path) if path is not None else None for key, path in layout.items()}

    def blender_problem(self) -> str:
        """Why there is no Blender to use, once every candidate has been looked at. "" while one is, or when there is one."""
        found = self._work.blender_report()
        return "" if found.path or found.unasked or not found.problems else found.problems[0]

    def look_again(self) -> None:
        """Forget that a Blender did not start, so that the next look starts it once more."""
        tool_finder.forget_failures()

    def missing_for(self, kind: str) -> list[str]:
        if kind not in _NEEDS:
            raise ValueError("there is no job kind %r" % (kind,))
        return [p.label for p in self.status() if p.name in _NEEDS[kind] and p.state != READY]

    def signals(self) -> Signals:
        return self._signals

    def _start_blender_probe(self, rows, unasked=None):
        if self.busy() or self._blender_probe is not None:
            return
        before = next((row for row in rows if row.name == "blender"), None)
        if before is None:
            return
        if unasked is None:
            unasked = self._work.blender_report().unasked
        if not unasked:
            return
        self._blender_probe = before
        Thread(target=self._probe_blender, args=(unasked,), name="Studio Blender check", daemon=True).start()

    def _probe_blender(self, candidates):
        with self._worker_lock:
            try:
                for path in candidates:
                    self._work.look_at_blender(path)
                row = self._work.pack_status("blender")
            except Exception:
                _LOG.exception("Checking Blender failed")
                row = None
        self._blender_checked.emit(row)

    @Slot(object)
    def _finish_blender_probe(self, row):
        before, self._blender_probe = self._blender_probe, None
        if row is not None and row.state != before.state and not self.busy():
            self._signals.pack_changed.emit(row)

    def _run(self, control, asked):
        done = {row.name: row.done_bytes for row in asked}
        total = -1 if any(row.size_bytes < 0 for row in asked) else sum(row.size_bytes for row in asked)
        with self._worker_lock:
            try:
                for i, row in enumerate(asked):
                    self._run_pack(control, row, done, total, asked[i + 1:])
                with control.condition:
                    stopped = control.action == "cancel"
                result = (False, _STOPPED) if stopped else (True, "")
            except Stopped:
                result = False, _STOPPED
            except SetupError as error:
                result = False, error.sentence
            except Exception:
                _LOG.exception("Installing a Studio pack failed")
                result = False, "Something went wrong while fetching %s. Try again." % row.label
        self._complete.emit(*result)

    def _run_pack(self, control, row, all_done, all_total, coming=()):
        started = time.monotonic()
        initial_done = sum(all_done.values())
        sent_at, last_phase = -math.inf, None

        def report(done, total, phase, *, final=False):
            nonlocal sent_at, last_phase
            now = time.monotonic()
            changed = phase != last_phase
            if not final and not changed and now - sent_at < _PROGRESS_INTERVAL:
                return
            # The installer callback counts files in its current pass. Files
            # later in the pack may already be fully or partially on disk.
            done = max(done, self._work.pack_status(row.name).done_bytes)
            all_done[row.name] = done
            words, sentence = _STATES[phase]
            status = replace(row, state=phase, done_bytes=done, sentence=sentence)
            aggregate = sum(all_done.values())
            speed = (aggregate - initial_done) / max(now - started, 0.001)
            remaining = max(0, all_total - aggregate)
            eta = round(remaining / speed) if all_total >= 0 and speed > 0 and phase == DOWNLOADING else -1
            progress = Progress(row.name, phase, done, total, aggregate, all_total, eta, words % row.label)
            self._update.emit(status if changed else None, progress)
            sent_at, last_phase = now, phase

        def checkpoint(done, total, phase):
            control.checkpoint()
            report(done, total, phase)

        def arrived(name, whole=False):
            nonlocal ahead_at
            now = time.monotonic()
            if not whole and now - ahead_at < _PROGRESS_INTERVAL: return
            ahead_at = now
            all_done[name] = self._work.pack_status(name).done_bytes
            here = all_done[row.name]
            self._update.emit(None, Progress(row.name, CHECKING, here, row.size_bytes, sum(all_done.values()), all_total, -1,
                                             _STATES[CHECKING][0] % row.label))

        ahead_at = -math.inf
        try:
            while True:
                ahead = _Ahead(self._work, [r.name for r in coming], control, arrived)
                try:
                    control.checkpoint()
                    if row.name == "blender":
                        for path in self._work.blender_report().unasked:
                            self._work.look_at_blender(path)
                        control.checkpoint()
                    installed = self._work.install(row.name, checkpoint, ahead.start)
                    if installed.state != READY:
                        raise SetupError(installed.sentence)
                    all_done[row.name] = installed.done_bytes
                    if last_phase == CHECKING:
                        report(installed.done_bytes, row.size_bytes, CHECKING, final=True)
                    break
                except Stopped:
                    ahead.stop()
                    with control.condition:
                        if control.action == "pause":
                            report(0, row.size_bytes, PAUSED)
                            control.condition.wait_for(lambda: control.action != "pause")
                        if control.action == "cancel":
                            raise
                    started = time.monotonic()
                    initial_done = sum(all_done.values())
                finally:
                    ahead.stop()
        finally:
            current = self._work.pack_status(row.name)
            if last_phase is not None or current.state != row.state:
                self._update.emit(current, None)

    @Slot(object, object)
    def _receive(self, row, progress):
        self._looked = {}
        if row is not None:
            previous = self._active_pack
            self._active_pack = row if row.state in _STATES else None
            if previous is None or (previous.name, previous.state) != (row.name, row.state):
                self._signals.pack_changed.emit(row)
        if progress is not None:
            self._pending_progress = progress
            self._emit_progress()

    @Slot()
    def _emit_progress(self):
        if self._pending_progress is None:
            return
        delay = _PROGRESS_INTERVAL - (time.monotonic() - self._last_progress)
        if delay > 0:
            if not self._progress_timer.isActive():
                self._progress_timer.start(math.ceil(delay * 1000))
            return
        self._progress_timer.stop()
        progress, self._pending_progress = self._pending_progress, None
        self._looked = {}
        self._signals.progress.emit(progress)
        # Counted from when the window has drawn it. On a slow PC the steps that came meanwhile then become one, and do
        # not queue up: the window once showed a download that had stopped long before.
        self._last_progress = time.monotonic()
        if self._pending_finish is not None:
            self._deliver_finish()

    @Slot(bool, str)
    def _finish(self, ok, sentence):
        self._pending_finish = ok, sentence
        if self._pending_progress is None:
            self._deliver_finish()

    def _deliver_finish(self):
        ok, sentence = self._pending_finish
        self._pending_finish = self._active_pack = self._install = None
        self._looked = {}
        self._signals.finished.emit(ok, sentence)


_default = None


def _one():
    global _default
    if _default is None:
        _default = Setup()
    return _default


def status() -> list[PackStatus]:
    return _one().status()


def need() -> Need:
    return _one().need()


def install(packs: list[str] | None = None) -> None:
    _one().install(packs)


def pause() -> None:
    _one().pause()


def resume() -> None:
    _one().resume()


def cancel() -> None:
    _one().cancel()


def busy() -> bool:
    return _one().busy()


def tools() -> dict[str, str | None]:
    return _one().tools()


def blender_problem() -> str:
    return _one().blender_problem()


def look_again() -> None:
    _one().look_again()


def missing_for(kind: str) -> list[str]:
    return _one().missing_for(kind)


def signals() -> Signals:
    return _one().signals()
