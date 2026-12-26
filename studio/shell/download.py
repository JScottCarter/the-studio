"""Fetching the Studio's parts: what the bar on top of first run shows. SPDX-License-Identifier: GPL-3.0-or-later

A thin layer over `setup.api` (amendment 5): install() returns at once and reports by signal; pause() keeps
what is on disk; resume() carries on from where it stopped. This object turns that into the few facts the bar
needs: how much is done, of how much, about how long is left, and one state word.

Nothing is fetched until the person presses the button: only start() begins a download, and only the bar calls it.
When the last part is here the part check (setup/load_check.py) runs, and DONE means that it passed.
"""
import time

from PySide6.QtCore import QObject, QTimer, Signal

from studio.setup import packs

IDLE, WORKING, PAUSED, CHECKING, DONE, FAILED = "idle", "working", "paused", "checking", "done", "failed"


class Downloader(QObject):
    changed = Signal()                         # anything the bar shows has changed

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.setup, self.check, self.problem, self._failed = services.setup, services.check, "", False
        self._names, self._left, self.unpacking, self._pausing = [], -1, False, False
        self._t0, self._from = None, 0
        self._still = QTimer(self); self._still.setSingleShot(True); self._still.setInterval(2000)
        self._still.timeout.connect(lambda: self._unpacks(True))
        sig = services.setup_signals
        sig.progress.connect(self._progress)
        sig.pack_changed.connect(self._pack_changed)
        sig.finished.connect(self._finished)
        if self.check is not None:
            self.check.changed.connect(self.changed)
            services.settings_signals.changed.connect(self._setting_changed)
        self.reset()

    def reset(self):
        """Count from now: the packs that are not here yet are what the bar is about."""
        self._names = [p.name for p in self.setup.status() if p.state != "ready"]
        self.problem, self._failed, self._left, self._pausing = "", False, -1, False

    # ---- what the bar shows
    def _packs(self):
        return [p for p in self.setup.status() if p.name in self._names]

    def total_bytes(self):
        """Over the packs whose size is known."""
        return sum(p.size_bytes for p in self._packs() if p.size_bytes >= 0)

    def done_bytes(self):
        return sum(p.size_bytes if p.state == "ready" else min(p.done_bytes, p.size_bytes) for p in self._packs() if p.size_bytes >= 0)

    def unknown(self):
        """The labels of the packs still to come whose size is not known yet."""
        return [p.label for p in self._packs() if p.size_bytes < 0 and p.state != "ready"]

    def all_here(self):
        """All that a video needs. The other parts are fetched too, and nothing waits for them."""
        return packs.ready(self.setup.status())

    @property
    def state(self):
        if self.all_here() and not self.setup.busy():
            if self.check is None or self.check.state == "passed": return DONE
            return FAILED if self.check.state == "failed" else CHECKING
        if self._failed and not self.all_here(): return FAILED
        if any(p.state == "paused" for p in self.setup.status()): return PAUSED
        if self.setup.busy(): return WORKING
        return IDLE

    @property
    def pausing(self):
        """Pause was pressed and the work has not stopped yet: a part that is being unpacked is finished first."""
        return self._pausing and self.state == WORKING

    def seconds_left(self):
        """The setup layer's own figure when it has one; else measured from the speed since the last start."""
        if self.state != WORKING or self.unpacking: return -1
        if self._left >= 0: return self._left
        if self._t0 is None: return -1
        took, got = time.time() - self._t0, self.done_bytes() - self._from
        if took < 1.0 or got <= 0: return -1
        return (self.total_bytes() - self.done_bytes()) / (got / took)

    # ---- what the buttons do
    def look(self):
        """Fetches nothing: parts that are already here are checked, unless they passed before."""
        if self.check is None: return
        self.check.start_media()               # recording needs only this one, so it is tried during a download too
        if self.all_here(): self.check.start()             # also while the parts a video can do without still come

    def start(self):
        if self.all_here() and not self.setup.busy():
            if self.check is not None: self.check.start(again=True)
            return
        if self.setup.busy():
            self.resume(); return
        self.problem, self._failed, self._pausing = "", False, False
        self._t0, self._from = time.time(), self.done_bytes()
        try:
            self.setup.install()
        except Exception as e:                 # NoRoom carries the plain sentence; Busy means it is running already
            if e.__class__.__name__ != "Busy": self.problem, self._failed = str(e), True
        self.changed.emit()

    def pause(self):
        self._pausing = True
        self.setup.pause()
        self.changed.emit()

    def resume(self):
        self._pausing = False
        if self.setup.busy():
            self._t0, self._from, self._left = time.time(), self.done_bytes(), -1
            self.setup.resume()
            self.changed.emit()
        else:
            self.start()

    # ---- from the setup layer
    def _pack_changed(self, _pack):
        self.look()
        self.changed.emit()

    def _setting_changed(self, path, _value):
        if path not in ("folders.blender", "folders.ffmpeg"): return
        self.check.start_media()
        if self.setup.busy(): return
        self.reset()                           # clearing one can mean that the Studio's own is still to fetch
        self.check.start()                     # another program: a pass for the old one does not count
        self.changed.emit()

    def _progress(self, p):
        self._left = p.seconds_left if p.all_total_bytes >= 0 else -1
        # What was fetched is checked, then unpacked, and nothing reports meanwhile. A small file's check is over at once.
        if p.state != "checking": self._still.stop(); self.unpacking = False
        elif not self.unpacking and not self._still.isActive(): self._still.start()
        self.changed.emit()

    def _unpacks(self, yes):
        self._still.stop()
        self.unpacking = yes
        self.changed.emit()

    def _finished(self, ok, sentence):
        self._pausing = False
        if not ok: self.problem, self._failed = sentence, True
        self.look()
        self._unpacks(False)
