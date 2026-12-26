"""A fake setup layer. Stands in for studio.setup.api (stream D). SPDX-License-Identifier: GPL-3.0-or-later

This module is the executable form of docs/contracts/AMENDMENTS.md, amendments 2, 5 and 8.
By default it says "all there". It downloads nothing, checks nothing and writes nothing.

    from studio.core.fakes import fake_setup as setup              # later: from studio.setup import api as setup
    setup.status()                  # [PackStatus]
    setup.need()                    # Need: how much is left to fetch, and whether there is room
    setup.tools()                   # {python, engines, blender, ffmpeg, engine_site, hf_home, depth, cache}
    setup.missing_for("make_video") # [] = go
    setup.signals().progress.connect(lambda p: ...)        # Progress
    setup.signals().finished.connect(lambda ok, sentence: ...)
    setup.install();  setup.pause();  setup.resume();  setup.cancel();  setup.busy()

The contract's part: PackStatus, Need, Progress, Busy, NoRoom, Signals and the functions above.

The fake's own part (not in any contract): FakeSetup(missing=[...], broken=[...], speed=..., free_bytes=...,
fail=[...]) to build the first-run screens. speed=1.0 makes each pack take about 4 seconds; speed=0 runs with
no pauses (tests). `fail` names packs whose check fails once. Sizes are the round figures of the Take
Editor's INSTALL.md; Blender's is not known (-1). A QCoreApplication or QApplication must exist.
"""
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal

from .. import paths

PACK_STATES = ("ready", "missing", "downloading", "paused", "checking", "broken")
READY, MISSING, DOWNLOADING, PAUSED, CHECKING, BROKEN = PACK_STATES
GB = 1000 ** 3
TICKS = 20                       # the fake fetches a pack in this many pieces
_FAKE_UNKNOWN_SIZE = 400 * 1000 ** 2    # what the fake counts for a pack whose size is "not known"


class Busy(Exception):
    """An install is running or paused. str(e) == "busy"."""


class NoRoom(Exception):
    """There is not enough free room. The text is the plain sentence for the person."""


@dataclass(frozen=True)
class PackStatus:
    name: str
    label: str
    version: str
    state: str
    size_bytes: int               # -1 = not known yet
    done_bytes: int
    source: str
    needed_for: str
    sentence: str


@dataclass(frozen=True)
class Need:
    bytes_to_fetch: int
    unknown_sizes: int
    room_needed_bytes: int
    free_bytes: int
    enough_room: bool


@dataclass(frozen=True)
class Progress:
    pack: str
    state: str                    # "downloading" | "checking" | "paused"
    done_bytes: int
    total_bytes: int              # -1 = not known
    all_done_bytes: int
    all_total_bytes: int          # -1 while any size is not known
    seconds_left: int             # -1 = not known
    text: str


class Signals(QObject):
    progress = Signal(object)            # Progress
    pack_changed = Signal(object)        # PackStatus
    finished = Signal(bool, str)         # ok, one sentence ("" when ok)


#        name, label, version, size, source, needed for
PACKS = (
    ("engine_site", "The editing engine", "", 3 * GB, "pytorch.org and pypi.org", "making a video"),
    ("model_whisper", "Hearing your words", "", int(0.9 * GB), "Hugging Face (openai/whisper-small.en)", "captions and cuts"),
    ("model_wav2vec2", "Timing each word", "", int(1.2 * GB), "Hugging Face (facebook/wav2vec2-large-960h-lv60-self)", "exact word times"),
    ("model_depth", "How far away things are (depth)", "", int(0.1 * GB), "Hugging Face (depth-anything/Depth-Anything-V2-Small-hf)", "picture styles with a soft background"),
    ("ffmpeg", "FFmpeg", "", int(0.1 * GB), "gyan.dev (on GitHub)", "recording, picture styles and captions inside the video"),
    ("voice_tools", "Voice cleaner", "", int(0.02 * GB), "pypi.org", "taking room noise and echo out of a voice"),
    ("voice_models", "Voice cleaner (noise and echo)", "", int(0.07 * GB), "Hugging Face", "taking room noise and echo out of a voice"),
    ("model_moonshine", "Following your voice", "", int(0.18 * GB), "Hugging Face (moonshine-ai/moonshine-streaming-tiny)",
     "following your voice faster on a computer without a graphics card"),
    ("matte_model", "Background blur (finding the person)", "", int(0.014 * GB), "github.com", "a soft background behind the person"),
    ("blender", "Blender", "5.2", -1, "blender.org", "colour and writing the video"),
)
PACK_NAMES = tuple(p[0] for p in PACKS)
_ROW = {p[0]: p for p in PACKS}
_TOOL_OF = {"ffmpeg": "ffmpeg", "engine_site": "engine_site", "blender": "blender", "model_whisper": "hf_home",
            "model_wav2vec2": "hf_home", "model_depth": "hf_home", "voice_tools": "voice_tools",
            "voice_models": "voice_tools", "matte_model": "matte"}      # not model_moonshine: hf_home is given without it
_SENTENCE = {READY: "It is here.", MISSING: "Not fetched yet.", DOWNLOADING: "Fetching it now.", PAUSED: "Paused. It picks up where it stopped.",
             CHECKING: "Checking it.", BROKEN: "It is damaged. Fetch it again."}
# every job kind needs the engine and Blender; the ones that cut or caption need the speech models too. ffmpeg is for recording,
# and a voice can be cleaned without its cleaner and followed without model_moonshine
_VIDEO = tuple(n for n in PACK_NAMES if n not in ("ffmpeg", "voice_tools", "voice_models", "model_moonshine", "matte_model"))
_NEEDS = {"make_video": _VIDEO, "hand_off": ("engine_site",),
          "check": ("engine_site", "model_whisper", "model_wav2vec2", "blender"), "review": ("engine_site", "model_whisper", "model_wav2vec2", "blender"),
          "broll_find": ("engine_site",), "broll_apply": ("engine_site", "blender"),
          "music_find": ("engine_site", "ffmpeg"), "music_apply": ("engine_site", "blender", "ffmpeg"),
          "broll_search": ("engine_site",), "music_list": ("engine_site", "ffmpeg"), "music_preview": ("engine_site", "ffmpeg"),
          "podcast": ("engine_site", "model_whisper", "model_wav2vec2", "ffmpeg")}


class FakeSetup(QObject):
    def __init__(self, missing=(), broken=(), speed=0.0, free_bytes=200 * GB, fail=(), system=None, env=None, home=None, parent=None):
        super().__init__(parent)
        for name in tuple(missing) + tuple(broken) + tuple(fail):
            if name not in PACK_NAMES: raise ValueError("there is no pack named %r" % (name,))
        self.signals = Signals(self)
        self._state = {n: (MISSING if n in missing else BROKEN if n in broken else READY) for n in PACK_NAMES}
        self._done = {n: (self._size(n) if self._state[n] == READY else 0) for n in PACK_NAMES}
        self.speed, self.free_bytes, self._fail, self._where = speed, free_bytes, set(fail), (system, env, home)
        self._queue, self._asked, self._paused = [], [], False
        self._timer = QTimer(self); self._timer.setSingleShot(True); self._timer.timeout.connect(self._tick)

    # ---- the contract
    def status(self):
        return [self._status(n) for n in PACK_NAMES]

    def need(self):
        todo = [n for n in PACK_NAMES if self._state[n] != READY]
        fetch = sum(max(0, _ROW[n][3] - self._done[n]) for n in todo if _ROW[n][3] >= 0)
        room = fetch * 2                                   # the fake's rule of thumb; stream D gives the real one
        return Need(fetch, sum(1 for n in todo if _ROW[n][3] < 0), room, self.free_bytes, self.free_bytes >= room)

    def install(self, packs=None):
        if self.busy(): raise Busy("busy")
        names = list(PACK_NAMES) if packs is None else list(packs)
        for n in names:
            if n not in PACK_NAMES: raise ValueError("there is no pack named %r" % (n,))
        need = self.need()
        if not need.enough_room:
            raise NoRoom("There is not enough room on this computer: %.1f GB is needed and %.1f GB is free."
                         % (need.room_needed_bytes / GB, need.free_bytes / GB))
        self._asked = [n for n in PACK_NAMES if n in names and self._state[n] != READY]
        self._queue, self._paused = list(self._asked), False
        self._timer.start(0)                               # also with nothing to do: finished(True, "") follows

    def pause(self):
        if not self._queue or self._paused: return
        self._paused = True; self._timer.stop()
        self._set(self._queue[0], PAUSED)
        self.signals.progress.emit(self._progress(self._queue[0], PAUSED))

    def resume(self):
        if not self._queue or not self._paused: return
        self._paused = False
        self._set(self._queue[0], DOWNLOADING)
        self._timer.start(0)

    def cancel(self):
        if not self._queue: return
        self._timer.stop()
        name, self._queue, self._paused = self._queue[0], [], False
        self._set(name, MISSING)                           # what is on disk (done_bytes) is kept
        self.signals.finished.emit(False, "Stopped. What was fetched is kept, and it picks up from there next time.")

    def busy(self):
        return bool(self._queue)

    def tools(self):
        system, env, home = self._where
        layout = paths.tool_layout(system, env, home)
        for pack, key in _TOOL_OF.items():
            if self._state[pack] != READY: layout[key] = None
        if self._state["voice_tools"] != READY: layout["matte"] = None        # it runs on the voice cleaner's ONNX Runtime
        return layout

    def blender_problem(self):
        return ""

    def look_again(self):
        pass

    def missing_for(self, kind):
        if kind not in _NEEDS: raise ValueError("there is no job kind %r" % (kind,))
        return [_ROW[n][1] for n in _NEEDS[kind] if self._state[n] != READY]

    # ---- inside
    def _size(self, name):
        return _ROW[name][3] if _ROW[name][3] >= 0 else _FAKE_UNKNOWN_SIZE

    def _status(self, name):
        _, label, version, size, source, needed = _ROW[name]
        state = self._state[name]
        return PackStatus(name, label, version, state, size, self._done[name], source, needed, _SENTENCE[state])

    def _set(self, name, state):
        if self._state[name] != state:
            self._state[name] = state
            self.signals.pack_changed.emit(self._status(name))

    def _progress(self, name, state):
        known = all(_ROW[n][3] >= 0 for n in self._asked)
        all_done = sum(self._done[n] for n in self._asked)
        all_total = sum(self._size(n) for n in self._asked)
        left = -1
        if self.speed and known:
            left = round((all_total - all_done) / max(1, all_total) * len(self._asked) * TICKS * 0.2 / self.speed)
        words = {DOWNLOADING: "Fetching %s", CHECKING: "Checking %s", PAUSED: "Paused: %s"}[state] % _ROW[name][1]
        return Progress(name, state, self._done[name], _ROW[name][3], all_done, all_total if known else -1, left, words)

    def _tick(self):
        if self._paused: return
        if not self._queue:
            self.signals.finished.emit(True, ""); return
        name, size = self._queue[0], self._size(self._queue[0])
        if self._state[name] == CHECKING:
            if name in self._fail:
                self._fail.discard(name); self._done[name] = 0; self._queue = []
                self._set(name, BROKEN)
                self.signals.finished.emit(False, "%s did not arrive whole. Fetch it again." % _ROW[name][1])
                return
            self._set(name, READY)
            self._queue.pop(0)
            if not self._queue:
                self.signals.finished.emit(True, ""); return
        elif self._done[name] >= size:
            self._set(name, CHECKING)
            self.signals.progress.emit(self._progress(name, CHECKING))
        else:
            self._set(name, DOWNLOADING)
            self._done[name] = min(size, self._done[name] + -(-size // TICKS))
            self.signals.progress.emit(self._progress(name, DOWNLOADING))
        self._timer.start(int(200 / self.speed) if self.speed else 0)


_default = None


def _one():
    global _default
    if _default is None: _default = FakeSetup()
    return _default


def status(): return _one().status()
def need(): return _one().need()
def install(packs=None): _one().install(packs)
def pause(): _one().pause()
def resume(): _one().resume()
def cancel(): _one().cancel()
def busy(): return _one().busy()
def tools(): return _one().tools()
def blender_problem(): return _one().blender_problem()
def look_again(): _one().look_again()
def missing_for(kind): return _one().missing_for(kind)
def signals(): return _one().signals
