"""Hear a cut before it is made: the recording's own sound around it, joined as the video will join it.
SPDX-License-Identifier: GPL-3.0-or-later

FFmpeg puts the pieces together in a temporary file, away from the window's thread. Skipping ahead in a player instead
would add a gap of its own at the very moment the person is listening for.
"""
import os
import subprocess
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import QCoreApplication, QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

from studio.shell import widgets as w

AROUND = 3.0                                 # seconds heard on each side of the join
BLEND = 0.01                                 # as short as the engine's own overlap between words that touch
SHORTEST = 0.03
PAST = 0.3                                   # seconds after the join until it counts as heard


def pieces(t0, t1, removed=(), end=None, around=AROUND):
    """The stretches of the recording heard around a cut t0 to t1, leaving out it and what is `removed` already."""
    out = [(a, b) for a, b in removed if b > a]
    if t1 > t0: out.append((t0, t1))
    out = _union(out)
    before, need, stop = [], around, t0
    for a, b in reversed(out):
        if a >= t0: continue
        if b < stop: need = _take(before, max(b, stop - need), stop, need)
        stop = min(stop, a)
        if need <= 0: break
    if need > 0 and stop > 0: _take(before, max(0.0, stop - need), stop, need)
    after, need, at = [], around, t1
    last = end if end is not None else float("inf")
    for a, b in out:
        if b <= t1: continue
        if a > at: need = _take(after, at, min(a, at + need, last), need)
        at = max(at, b)
        if need <= 0: break
    if need > 0 and at < last: _take(after, at, min(at + need, last), need)
    return [p for p in before[::-1] + after if p[1] - p[0] >= SHORTEST]


def _take(into, a, b, need):
    if b > a: into.append((round(a, 3), round(b, 3)))
    return round(need - (b - a), 6)


def _union(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 0.001: out[-1] = (out[-1][0], max(b, out[-1][1]))
        else: out.append((a, b))
    return out


def command(ffmpeg, take, parts, out):
    argv = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y"]
    for a, b in parts:
        argv += ["-protocol_whitelist", "file", "-ss", "%.3f" % a, "-t", "%.3f" % (b - a), "-i", str(take)]
    graph, last = ["[%d:a:0]aresample=48000,aformat=channel_layouts=mono[p%d]" % (i, i) for i in range(len(parts))], "p0"
    for i in range(1, len(parts)):
        graph.append("[%s][p%d]acrossfade=d=%g:c1=qsin:c2=qsin[j%d]" % (last, i, BLEND, i)); last = "j%d" % i
    return argv + ["-filter_complex", ";".join(graph), "-map", "[%s]" % last, "-c:a", "pcm_s16le", str(out)]


def make(ffmpeg, take, parts, out, stop):
    """Write the joined sound. ValueError with a plain sentence when it cannot be made."""
    if not parts: raise ValueError("There is nothing left to hear around these words.")
    if not os.path.isfile(take): raise ValueError("The recording is no longer in the project.")
    try:
        p = subprocess.Popen(command(ffmpeg, take, parts, out), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        raise ValueError("FFmpeg did not start. Check its folder in Settings.") from None
    for _ in range(300):                                     # 60 seconds at most
        try:
            p.communicate(timeout=.2)
            break
        except subprocess.TimeoutExpired:
            if stop.is_set(): break
    if p.poll() is None:
        p.kill(); p.communicate()
        if stop.is_set(): return None
        raise ValueError("This part of the recording took too long to read.")
    if p.returncode or not os.path.isfile(out) or os.path.getsize(out) <= 44:
        raise ValueError("The sound of this recording could not be read.")
    return out


class JoinSound(QObject):
    """One player for a page. A second press stops what is playing. `said` carries one line for the person, `heard` tells
    that the sound was played on past the join."""
    said = Signal(str)
    heard = Signal()

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self.folder, self.n = None, 0
        self.worker, self.stop_it, self.next = None, None, None
        self.player, self.audio = None, None
        QCoreApplication.instance().aboutToQuit.connect(self.close)

    def busy(self):
        return self.worker is not None or self.player is not None

    def play(self, take, parts, words, join=0.0):
        """`words`: what is said when it plays, for example "This is how it will sound". `join`: its second in the joined sound."""
        self.stop()
        job = (take, list(parts), words, join)
        if self.worker is not None: self.next = job           # the one before is still being put down
        else: self._start(job)

    def _start(self, job):
        take, parts, words, join = job
        from .take_files import media_tools
        try:
            problem = self.services.media_problem()
            if problem: raise ValueError(problem)
            ffmpeg, _ = media_tools(self.services.setup.tools(), self.services.settings.get("folders.ffmpeg"))
        except (ValueError, OSError, AttributeError) as e:
            self.said.emit(str(e) if isinstance(e, ValueError) and str(e) else "Check the FFmpeg folder in Settings.")
            return
        if self.folder is None: self.folder = TemporaryDirectory(prefix="studio_join_", ignore_cleanup_errors=True)
        self.n += 1
        out = os.path.join(self.folder.name, "join_%d.wav" % self.n)
        stop = self.stop_it = Event()
        self.said.emit("Getting the sound ready…")
        self.worker = w.Work(lambda: make(ffmpeg, take, parts, out, stop), self)
        self.worker.done.connect(lambda path, problem: self._ready(path, problem, words, join, stop))
        self.worker.finished.connect(self._worker_gone)
        self.worker.start()

    def _worker_gone(self):
        self.worker.deleteLater(); self.worker = None
        job, self.next = self.next, None
        if job: self._start(job)

    def _ready(self, path, problem, words, join, stop):
        if stop.is_set(): return
        if not problem and not QMediaDevices.audioOutputs(): problem = "No sound output was found. Connect a speaker or headphones to hear it."
        if problem: self.said.emit(problem); return
        self._play_file(path, join)
        self.said.emit(words)

    def _play_file(self, path, join):
        self.player, self.audio = QMediaPlayer(self), QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.mediaStatusChanged.connect(lambda s: (self.heard.emit(), self._end()) if s == QMediaPlayer.EndOfMedia else None)
        self.player.positionChanged.connect(lambda ms: self.heard.emit() if ms >= 1000 * (join + PAST) else None)
        self.player.errorOccurred.connect(lambda _, text: (self.said.emit("The sound could not be played. " + text), self._end()))
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def _end(self):
        p, self.player = self.player, None
        a, self.audio = self.audio, None
        if p is not None:
            p.stop(); p.setSource(QUrl()); p.setAudioOutput(None)
            p.deleteLater(); a.deleteLater()

    def stop(self):
        self.next = None
        if self.stop_it is not None: self.stop_it.set()
        self._end()

    def close(self):
        """Leaving the page: nothing keeps playing and nothing is left on the disk."""
        self.stop()
        if self.worker is not None: self.worker.wait(3000)
        if self.folder is not None: self.folder.cleanup(); self.folder = None
