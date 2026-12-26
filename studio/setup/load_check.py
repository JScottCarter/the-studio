"""Do the downloaded parts really start on this computer? SPDX-License-Identifier: GPL-3.0-or-later

A download can be whole and still be of no use: Windows Smart App Control checks every library as it loads, and
PyTorch, numpy, OpenCV and most of Blender's libraries are not signed by their makers (RISKS.md risk 1). So
after the parts arrive, and before "Make the video" wakes, each one is started once in a child process with the
environment a job gives the engines.

ffmpeg and ffprobe are not signed either, but a plain video needs neither. So they are tried on their own, at every start
of the app, and one that does not start fills `media_problem` and leaves the state alone: only what needs it stops.

    check = LoadCheck(setup, remember=path)      # setup: studio.setup.api, or a Setup
    check.changed.connect(...)
    check.start()                                # returns at once; start(again=True) forgets an earlier pass
    check.state, check.problem                   # one of STATES; a sentence for the person when FAILED
    check.media_problem                          # why ffmpeg cannot be used, or "". While it is tried: media_trying

This file is the one place that decides what "works" means. What to try is LIBRARIES, BLENDER_TRY and MEDIA. How a
refusal is recognised, and what the person is told, is in refusals.py.

NOT VERIFIED: no block by Smart App Control has been seen by this code. 4551 is the error the Phase 0 trial met.
A pass says the libraries load. It does not say that a model loads or that a video comes out right.
"""
import json
import logging
import os
import subprocess
import sys
from threading import Event, Lock, Thread

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from . import packs, refusals
from . import tools as tool_finder

_LOG = logging.getLogger(__name__)
WAITING, CHECKING, PASSED, FAILED = STATES = ("waiting", "checking", "passed", "failed")

# (what the person is told, what is imported). The imports are the ones the engines use.
LIBRARIES = (
    ("numpy", "import numpy"),
    ("SciPy", "import scipy.signal, scipy.ndimage"),
    ("Pillow", "from PIL import Image"),
    ("OpenCV", "import cv2"),
    ("PyTorch", "import torch; torch.zeros(1) + 1"),
    ("Transformers", "from transformers import pipeline, AutoImageProcessor, AutoModelForDepthEstimation, "
                     "Wav2Vec2ForCTC, Wav2Vec2Processor, WhisperProcessor, WhisperForConditionalGeneration"),
)
LIBRARY_SECONDS = 1800             # a first load is slow while Windows checks several GB: the whole check took 394 s on a 4-core virtual PC
BLENDER_TRY = "import bpy, numpy; print('STUDIO_BLENDER_OK')"
BLENDER_SECONDS = 600
MEDIA = ("ffmpeg", "ffprobe")      # side by side in one folder; each is asked for its version
MEDIA_SECONDS = 300
# for a Blender's version, which another thread reads. There can be two to ask: Settings' and the downloaded one
LOOK_SECONDS = 2 * tool_finder.VERSION_SECONDS + 30
BLOCK_WAIT = 5                     # seconds before the one more try that follows a block

_CHILD = """
import json, sys
for name, line in json.loads(sys.argv[1]):
    print("TRY " + name, flush=True)
    try:
        exec(line, {})
    except BaseException as e:
        print("BAD " + json.dumps([getattr(e, "winerror", None), type(e).__name__ + ": " + str(e)]), flush=True)
        sys.exit(1)
print("ALL", flush=True)
"""


class _Child:
    """One child process at a time, which stop() can end."""

    def __init__(self):
        self._lock, self._process, self._end = Lock(), None, Event()

    @property
    def stopped(self):
        return self._end.is_set()

    def rest(self, seconds):
        """Wait. True if stop() was called meanwhile."""
        return self._end.wait(seconds)

    def run(self, argv, env, cwd, seconds):
        """(exit code, output). Raises OSError or subprocess.TimeoutExpired."""
        with self._lock:
            if self.stopped: raise OSError("stopped")
            self._process = process = subprocess.Popen(
                argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            out, _ = process.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            process.kill(); process.communicate()
            raise
        return process.returncode, out.decode("utf-8", "replace")

    def stop(self):
        with self._lock:
            self._end.set()
            if self._process is not None and self._process.poll() is None: self._process.kill()


def _try(child, argv, env, cwd, seconds):
    """(exit code or None, output, refusals.kind of it)"""
    try:
        code, out = child.run(argv, env, cwd, seconds)
        return code, out, refusals.kind(out, code)
    except subprocess.TimeoutExpired:
        return None, "no answer after %d seconds" % seconds, ""
    except OSError as e:
        return None, str(e), refusals.kind(str(e), getattr(e, "winerror", None))


def _try_all(tools, child):
    """Start every part once. None when all of them work, else (the part that does not, refusals.kind)."""
    from ..jobs.host import engine_env          # the environment a job's engines get, from the code that makes it
    env, cwd = engine_env({"tools": tools}), tools["engines"]
    code, out, why = _try(child, [tools["python"], "-c", _CHILD, json.dumps(LIBRARIES)], env, cwd, LIBRARY_SECONDS)
    lines = out.splitlines()
    if code != 0 or "ALL" not in lines:
        tried = [line[4:] for line in lines if line.startswith("TRY ")]
        for line in lines:                      # the library's own error, which may carry the Windows number
            if line.startswith("BAD "):
                number, words = json.loads(line[4:])
                why = why or refusals.kind(words, number)
        part = tried[-1] if tried else "The Studio's Python"
        _LOG.error("Part check: %s did not load (exit %s): %s", part, code, out[-2000:])
        return part, why
    argv = [tools["blender"], "-b", "--factory-startup", "--python-exit-code", "9", "--python-expr", BLENDER_TRY]
    code, out, why = _try(child, argv, env, cwd, BLENDER_SECONDS)
    if code != 0 or "STUDIO_BLENDER_OK" not in out:
        _LOG.error("Part check: Blender did not start (exit %s): %s", code, out[-2000:])
        return "Blender", why
    return None


def try_parts(tools, child=None):
    """Start every part once. Blocks. "" when all of them work, else one sentence for the person.

    After a block everything is tried once more by itself: Windows has blocked a genuine file and then loaded it."""
    child = child or _Child()
    bad = _try_all(tools, child)
    if bad and bad[1] == refusals.BLOCKED and not child.rest(BLOCK_WAIT):
        _LOG.warning("Part check: trying once more after the block")
        bad = _try_all(tools, child)
    return refusals.sentence(*bad) if bad else ""


def try_media(ffmpeg, child=None):
    """Start ffmpeg and the ffprobe beside it once. Blocks. "" when both work, else one sentence for the person."""
    child, (folder, file) = child or _Child(), os.path.split(ffmpeg)
    for name in MEDIA:
        argv = [os.path.join(folder, name + os.path.splitext(file)[1]), "-version"]
        code, out, why = _try(child, argv, None, None, MEDIA_SECONDS)
        if why == refusals.BLOCKED and not child.rest(BLOCK_WAIT): code, out, why = _try(child, argv, None, None, MEDIA_SECONDS)
        if code == 0 and out.startswith(name + " version"): continue
        _LOG.error("Part check: %s did not start (exit %s): %s", argv[0], code, out[-2000:])
        return refusals.media_sentence(why)
    return ""


def _program(path):
    """One program file, so that another one in its place is noticed. None when there is none."""
    if not path: return None
    try: st = os.stat(path)
    except OSError: return None
    return [os.path.normcase(path), st.st_size, int(st.st_mtime)]


def _signature(setup, tools):
    """What a pass was for. A new pack, another Blender or another Python is checked again."""
    return json.loads(json.dumps({
        "packs": [[p.name, p.version] for p in setup.status() if p.name not in packs.OPTIONAL], "blender": _program(tools.get("blender")),
        "engine_site": tools.get("engine_site"),
        "python": [tools.get("python"), sys.version.split()[0]], "tries": [LIBRARIES, BLENDER_TRY]}))


class LoadCheck(QObject):
    changed = Signal()
    _answer = Signal(object, str)
    _media_answer = Signal(object, str)

    def __init__(self, setup, remember=None, trial=try_parts, parent=None):
        super().__init__(parent)
        self._setup, self._remember, self._trial = setup, remember, trial
        self.state, self.problem = WAITING, ""
        self._child, self._thread, self._looks, self._failed_for = None, None, 0, None
        self._wait = QTimer(self); self._wait.setSingleShot(True); self._wait.setInterval(250)
        self._wait.timeout.connect(self._begin)
        self._answer.connect(self._ended, Qt.ConnectionType.QueuedConnection)
        self.media_problem, self.media_trying = "", False
        self._media_for, self._media_child, self._media_thread = None, None, None
        self._media_answer.connect(self._media_ended, Qt.ConnectionType.QueuedConnection)

    def start(self, again=False):
        """Check the parts if they are all here. A pass that is remembered for these same parts is enough."""
        self.start_media(again)
        if self.state == CHECKING: return       # _ended() looks whether the parts changed meanwhile
        if again:
            self._forget(); self._failed_for = None
            self._setup.look_again()            # a Blender that was blocked once is started again
        self._looks = 0
        self._begin()

    def stop(self):
        """The app is closing: leave no child process behind."""
        self._wait.stop()
        for child in (self._child, self._media_child):
            if child is not None: child.stop()
        for thread in (self._thread, self._media_thread):
            if thread is not None: thread.join(5)

    # ---- inside
    def _set(self, state, problem=""):
        if (state, problem) != (self.state, self.problem):
            self.state, self.problem = state, problem
            if state == FAILED: _LOG.warning("The part check failed: %s", problem)      # for a person who asks for help
            self.changed.emit()

    def _begin(self):
        if not packs.ready(self._setup.status()):
            self._set(WAITING); return
        tools = self._setup.tools()
        if not tools.get("blender"):            # its version is still being read on another thread
            problem = self._setup.blender_problem()
            if problem:
                self._set(FAILED, problem); return
            self._looks += 1
            if self._looks * self._wait.interval() > LOOK_SECONDS * 1000:
                self._set(FAILED, "Blender is here, but the Studio could not read its version. Try again.")
            else:
                self._set(CHECKING); self._wait.start()
            return
        signature = _signature(self._setup, tools)
        if self._remembered() == signature:
            self._set(PASSED); return
        if self._failed_for and self._failed_for[0] == signature:       # tried again only by start(again=True)
            self._set(FAILED, self._failed_for[1]); return
        self._child = child = _Child()

        def work():
            try: problem = self._trial(tools, child)
            except Exception:
                _LOG.exception("The part check failed")
                problem = "The Studio could not check its parts. The details are in the app log."
            if not child.stopped: self._answer.emit(signature, problem)
        self._thread = Thread(target=work, name="Studio part check", daemon=True)
        self._set(CHECKING)
        self._thread.start()

    def start_media(self, again=False):
        """Try the ffmpeg in use, whatever else is here: on a thread of its own, once for each ffmpeg. The answer for one
        that is no longer in use is dropped."""
        ffmpeg = self._setup.tools().get("ffmpeg")
        program = _program(ffmpeg)
        if program == self._media_for and not (again and not self.media_trying): return
        self._media_for = program
        if self._media_child is not None: self._media_child.stop()
        self._media_child = None
        self._set_media("", program is not None)
        if program is None: return
        self._media_child = child = _Child()

        def work():
            try: problem = try_media(ffmpeg, child)
            except Exception:
                _LOG.exception("The ffmpeg check failed")
                problem = refusals.media_sentence("")
            if not child.stopped: self._media_answer.emit(program, problem)
        self._media_thread = Thread(target=work, name="Studio ffmpeg check", daemon=True)
        self._media_thread.start()

    @Slot(object, str)
    def _media_ended(self, program, problem):
        if program == self._media_for: self._set_media(problem, False)

    def _set_media(self, problem, trying):
        if (problem, trying) != (self.media_problem, self.media_trying):
            self.media_problem, self.media_trying = problem, trying
            self.changed.emit()

    @Slot(object, str)
    def _ended(self, signature, problem):
        self._child = self._thread = None
        tools = self._setup.tools()
        if _signature(self._setup, tools) != signature:       # another Blender was chosen meanwhile
            self._looks = 0
            self._begin(); return
        if problem: self._failed_for = signature, problem
        else: self._save(signature)
        self._set(FAILED if problem else PASSED, problem)

    def _remembered(self):
        if not self._remember: return None
        try:
            with open(self._remember, encoding="utf-8") as f: return json.load(f)
        except (OSError, ValueError): return None

    def _save(self, signature):
        if not self._remember: return
        from ..core import atomic
        try:
            os.makedirs(os.path.dirname(self._remember), exist_ok=True)
            atomic.write_json(self._remember, signature, keep_bak=False)
        except OSError: _LOG.warning("The part check's answer could not be kept")      # it is asked again next time

    def _forget(self):
        if self._remember and os.path.isfile(self._remember): self._save(None)
