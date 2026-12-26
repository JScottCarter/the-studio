"""Session-wide job interface, amendments 3 and 4. SPDX-License-Identifier: GPL-3.0-or-later"""
from copy import deepcopy
from dataclasses import dataclass, field
import math
import os
import re

from PySide6.QtCore import QObject, Signal

from .adapters import AI_KINDS, RETIRED
from .runner import Busy, Runner, _utc, artifact_path, default_consent

JobId = str
STATES = ("running", "done", "failed", "cancelled", "interrupted")
PARAMS = {
    "make_video": (("take", "out", "shapes", "look", "source"),
                   ("noisy_room", "voice_cleanup", "voice_strength", "remove_echo", "cuts", "pickups", "voice", "reflection", "beauty", "custom", "review_selection",
                    "pauses", "fix", "caption_words", "look_version", "look_settings",
                    "look_light", "one_size", "caption_fixes")),
    "check": (("video",), ("plan",)),
    "hand_off": (("edit", "shape", "program"), ("raw", "copy_clips")),
    "review": (("edit",), ("shape", "take")),
    "broll_find": (("edit", "video"), ("with_credit", "share_alike")),
    "broll_apply": (("edit", "shapes"), ("music",)),
    "music_find": ((), ("edit", "video", "folder", "make_folder", "free")),
    "music_apply": (("edit", "shapes"), ("pictures",)),
    "broll_search": (("edit", "video", "t0", "t1", "line", "words", "libraries"), ("with_credit", "share_alike")),
    "music_list": (("edit",), ("folder",)),
    "music_preview": (("edit", "video", "t0", "t1"), ()),
    "podcast": (("out", "episode"), ()),
}
_PATH_KEYS = ("take", "out", "video", "edit", "plan", "voice")
PAUSES = ("keep", "tidy", "tighter")
MOST = 500                                        # cuts, captions: far more than a person makes, few enough for a command line
MOST_PICKUPS = 50
LONGEST = 24 * 3600                               # seconds
_SPAN = r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*"


@dataclass
class JobInfo:
    id: str
    kind: str
    project: str
    params: dict
    state: str = "running"
    reason: str = ""
    result: dict | None = None
    artifacts: list = field(default_factory=list)      # (role, absolute path)
    notes: list = field(default_factory=list)          # (level, text)
    step: tuple = (0, 0, "")
    eta: int = -1
    ask_id: str | None = None
    question: dict | None = None
    not_answering: bool = False
    started: str = ""
    ended: str = ""


class Signals(QObject):
    started = Signal(str, str, str)            # job_id, kind, project
    step = Signal(str, int, int, str)          # job_id, n, total, text
    sub = Signal(str, int, int, str)           # job_id, n, total, text. total 0 = not known
    eta = Signal(str, int)                     # job_id, seconds left; -1 = not known
    note = Signal(str, str, str)               # job_id, "info" | "warn", text
    ask = Signal(str, str, object)             # job_id, ask_id, the question (dict)
    artifact = Signal(str, str, str)           # job_id, role, absolute path
    result = Signal(str, object)               # job_id, the RESULT (dict)
    not_answering = Signal(str, bool)          # job_id, on or off
    finished = Signal(str, str, str)           # job_id, "done" | "failed" | "cancelled", reason



_session = None
_history = {}


def _runner():
    global _session
    if _session is None:
        _session = Runner(consent=_consent)
        _session.events = Signals(_session)
    return _session


def _consent(job_id, yes):
    """A job with no AI has no relay to open: its yes is for the search it shows."""
    job = _history.get(job_id)
    if job is None or job.kind in AI_KINDS:
        default_consent(job_id, yes)


def configure_tools(tools):
    """Select a tool layout before starting jobs in this session."""
    if current() is not None:
        raise Busy("busy")
    _runner().tools = tools


def signals():
    return _runner().events


def current():
    job = _runner().current
    return job.id if job else None


def info(job_id):
    return deepcopy(_history[job_id])


def _span(text, what):
    """"12.5-14" -> (12.5, 14.0)"""
    match = re.fullmatch(_SPAN, text, re.ASCII) if isinstance(text, str) and len(text) < 60 else None
    if not match or not float(match[1]) < float(match[2]) <= LONGEST:
        raise ValueError("%s is given in seconds, from a smaller to a larger one: 45.6-51.1." % what)
    return float(match[1]), float(match[2])


def _list(value, most, what):
    if not isinstance(value, list) or len(value) > most:
        raise ValueError("%s: a list of at most %d is expected." % (what, most))
    return value


def _apart(spans, what):
    for before, after in zip(sorted(spans), sorted(spans)[1:]):
        if after[0] < before[1]:
            raise ValueError("%s overlap at %.2f seconds." % (what, after[0]))


def _validate_changes(project, params):
    """What a person changed in the words, the cuts and the pauses (amendment 19)."""
    if "pauses" in params and params["pauses"] not in PAUSES:
        raise ValueError("Pauses are kept, tidy or tighter.")
    if "fix" in params and type(params["fix"]) is not bool:
        raise ValueError("Automatic fixing is on or off.")
    if "one_size" in params and type(params["one_size"]) is not bool:
        raise ValueError("One picture size is on or off.")
    cuts = [_span(cut, "A cut") for cut in _list(params.get("cuts", []), MOST, "Cuts")]
    _apart(cuts, "Two cuts")
    spans = []
    for pickup in _list(params.get("pickups", []), MOST_PICKUPS, "Pickups"):
        span, sep, file = pickup.partition("=") if isinstance(pickup, str) else ("", "", "")
        at = re.fullmatch("(.+?)@(" + _SPAN + ")", file, re.ASCII)
        if at:
            file = at[1]
            _span(at[2], "The place in the new recording")
        if not sep or not artifact_path(project, file):
            raise ValueError("Invalid pickup path")
        spans.append(_span(span, "The place of a pickup"))
    _apart(spans, "Two pickups")
    if any(a[0] < b[1] and b[0] < a[1] for a in cuts for b in spans):
        raise ValueError("A cut and a pickup overlap.")
    seen = set()
    for words in _list(params.get("caption_words", []), MOST, "Captions"):
        t, lines = (words["t"], words["lines"]) if isinstance(words, dict) and set(words) == {"t", "lines"} else (None, None)
        if type(t) not in (int, float) or not math.isfinite(t) or not 0 <= t <= LONGEST or round(t, 2) in seen:
            raise ValueError("Each caption needs its own second of the recording.")
        seen.add(round(t, 2))
        if (not isinstance(lines, list) or not 1 <= len(lines) <= 3
                or not all(isinstance(s, str) and 0 < len(s.strip()) <= 80 and s.isprintable() and "-->" not in s for s in lines)):
            raise ValueError("A caption has one to three lines of at most 80 letters.")
    for fix in _list(params.get("caption_fixes", []), MOST, "Caption fixes"):
        times = [fix[k] for k in ("t", "t0", "t1") if k in fix] if isinstance(fix, dict) and fix.get("words", True) is True and \
            set(fix) - {"words"} in ({"t", "lines"}, {"t", "lines", "t0", "t1"}) else []
        lines = fix["lines"] if times else None
        if (not times or not all(type(t) in (int, float) and math.isfinite(t) and 0 <= t <= LONGEST for t in times) or len(times) == 3 and not times[1] < times[2]
                or not isinstance(lines, list) or not 1 <= len(lines) <= 3
                or not all(isinstance(s, str) and 0 < len(s.strip()) <= 80 and s.isprintable() and "-->" not in s for s in lines)):
            raise ValueError("A caption fix needs its second of the recording and one to three lines.")


def _validate(project, kind, params):
    if kind in RETIRED:
        raise ValueError("This kind of job is not made any more. Make the video with automatic fixing on, then ask for a review.")
    if kind not in PARAMS or not isinstance(params, dict):
        raise ValueError("Unknown job or invalid parameters")
    required, optional = PARAMS[kind]
    if set(required).difference(params) or set(params).difference(required + optional):
        raise ValueError("Invalid parameters for " + kind)
    for key in set(params).intersection(_PATH_KEYS):
        if not isinstance(params[key], str) or not artifact_path(project, params[key]):
            raise ValueError("Expected a path inside the project for " + key)
    if "beauty" in params and (type(params["beauty"]) is not int or not 0 <= params["beauty"] <= 100):
        raise ValueError("Beauty strength must be a whole percentage from 0 to 100.")
    if "look_version" in params and (type(params["look_version"]) is not int or params["look_version"] not in (1, 2)):
        raise ValueError("Unknown way of drawing picture styles.")
    if params.get("look_settings") is not None:
        from ..look.spec import CONTROLS
        given = params["look_settings"]
        if params.get("look_version") != 2 or not isinstance(given, dict) or not given or any(
                k not in CONTROLS or type(v) not in (int, float) or not CONTROLS[k][1] <= v <= CONTROLS[k][2] for k, v in given.items()):
            raise ValueError("Invalid picture sliders.")
    if params.get("look_light", "") not in ("", "glamour", "dramatic"):
        raise ValueError("The light on the face is glamour, dramatic or none.")
    if "voice_cleanup" in params and type(params["voice_cleanup"]) is not bool:
        raise ValueError("Voice clean-up is on or off.")
    if params.get("voice_strength", "auto") not in ("auto", "light", "strong"):
        raise ValueError("The noise strength is auto, light or strong.")
    if "remove_echo" in params and type(params["remove_echo"]) is not bool:
        raise ValueError("Echo removal is on or off.")
    if "review_selection" in params:
        from .review_fixes import validate
        validate(params["review_selection"])
    if "custom" in params:
        from .styles import CUSTOM
        if not isinstance(params["custom"], dict) or any(
                k not in CUSTOM or type(v) is not int or not CUSTOM[k][0] <= v <= CUSTOM[k][1]
                for k, v in params["custom"].items()):
            raise ValueError("Invalid custom picture controls.")
    if kind == "make_video":
        if not re.fullmatch(r"edit_v[0-9]{1,9}", params["out"]) or os.path.lexists(os.path.join(project, params["out"])):
            raise ValueError("A new version needs a new folder.")
        _validate_changes(project, params)
    if kind == "podcast":
        from .podcast_request import validate as episode
        if not re.fullmatch(r"podcast/v\d{3,9}", params["out"], re.ASCII):
            raise ValueError("A podcast goes into a folder of its own, podcast/v001.")
        if os.path.exists(os.path.join(project, params["out"], "podcast.json")):
            raise ValueError("This version of the podcast is there already.")
        episode(params["episode"], lambda path: artifact_path(project, path))
    if kind == "hand_off":
        from .adapters.hand_off import PROGRAMS
        if params["shape"] not in ("16x9", "9x16") or params["program"] not in PROGRAMS:
            raise ValueError("Choose a shape and a program for the hand-off.")
        if any(type(params.get(key, False)) is not bool for key in ("raw", "copy_clips")):
            raise ValueError("The hand-off choices are on or off.")
    if kind.startswith(("broll_", "music_")):
        _validate_extras(project, kind, params)


def _validate_extras(project, kind, params):
    """Pictures and music (docs/PICTURES_AND_MUSIC.md, "Jobs")."""
    from .adapters.broll import LIBRARIES, MOST_WORDS, good_words
    for key in ("with_credit", "share_alike", "music", "pictures", "make_folder", "free"):
        if key in params and type(params[key]) is not bool:
            raise ValueError(key + " is on or off.")
    if kind == "music_find":
        given = {"edit", "video"}.intersection(params)
        if given if params.get("make_folder") else len(given) < 2:
            raise ValueError("music_find takes edit and video, or make_folder")
    if "edit" in params and ("/" in params["edit"] or params["edit"].strip(". ") == ""):
        raise ValueError("Expected the name of an edit folder.")
    if "video" in params:
        name = params["video"][:-4] if params["video"].lower().endswith(".mp4") else params["video"]
        if "/" in name or not name.endswith(("_16x9", "_9x16")):
            raise ValueError("Expected the name of a finished video.")
    if "shapes" in params:
        shapes = params["shapes"]
        if (not isinstance(shapes, (list, tuple)) or not shapes or any(s not in ("16x9", "9x16") for s in shapes)
                or len(set(shapes)) != len(shapes)):
            raise ValueError("The shapes are 16x9 and 9x16, each once.")
    if "t0" in params:
        t0, t1 = params["t0"], params["t1"]
        if any(type(t) not in (int, float) or not 0 <= t <= 86400 for t in (t0, t1)) or t1 <= t0:
            raise ValueError("Expected a start and a later end, in seconds.")
    if kind == "broll_search":
        if t1 - t0 < 0.999:
            raise ValueError("A picture needs at least 1 second.")
        if not isinstance(params["line"], str) or len(params["line"]) > 2000:
            raise ValueError("Expected the words that are spoken there.")
        words, libraries = params["words"], params["libraries"]
        if not isinstance(words, (list, tuple)) or not 1 <= len(words) <= MOST_WORDS or not all(map(good_words, words)):
            raise ValueError("Use 1 to 4 searches of at most 80 letters each.")
        if (not isinstance(libraries, (list, tuple)) or not libraries or any(not isinstance(x, str) or x not in LIBRARIES for x in libraries)
                or len(set(libraries)) != len(libraries)):
            raise ValueError("Choose at least one library.")
    if "folder" in params:
        folder = params["folder"]
        if (not isinstance(folder, str) or any(ord(c) < 32 for c in folder)
                or not (os.path.isabs(folder) or artifact_path(project, folder))):
            raise ValueError("Expected the whole path of the music folder.")


def start(project, kind, params):
    if current() is not None:
        raise Busy("busy")
    if not isinstance(project, str) or not os.path.isabs(project):
        raise ValueError("The project path must be absolute")
    _validate(project, kind, params)
    job = _runner().start(kind, deepcopy(params), project=project)
    jid = job.id
    record = _history[jid] = JobInfo(jid, kind, job.project, job.params, started=_utc())
    events = signals()

    def update(name, *args):
        if name in ("note", "artifact"):
            getattr(record, name + "s").append(args)
        elif name == "ask":
            record.ask_id, record.question = deepcopy(args)
        elif name == "step":
            record.step = args
        elif name != "sub":
            setattr(record, name, deepcopy(args[0]))
        getattr(events, name).emit(jid, *deepcopy(args))

    def finish(state, reason, result):
        record.state, record.reason, record.ended = state, reason, _utc()
        record.ask_id = record.question = None
        record.result = deepcopy(result)
        events.finished.emit(jid, state, reason)
        job.deleteLater()

    for name in ("step", "sub", "eta", "note", "ask", "artifact", "not_answering"):
        getattr(job, name).connect(lambda *args, key=name: update(key, *args))
    job.received.connect(lambda data: update("result", data))
    job.finished.connect(finish)
    events.started.emit(jid, kind, job.project)
    return jid


def answer(job_id, ask_id, value):
    job = _runner().current
    if not job or job.id != job_id or not ask_id or not job.answer(ask_id, value):
        return False
    _history[job_id].ask_id = _history[job_id].question = None
    return True


def cancel(job_id):
    job = _runner().current
    if job and job.id == job_id:
        job.cancel()
        _history[job_id].ask_id = _history[job_id].question = None


def interrupted(project):
    found = []
    for data in _runner().interrupted(project):
        if not isinstance(data.get("id"), str) or not data["id"]:
            continue
        item = JobInfo(data["id"], data.get("kind", ""), os.path.abspath(project),
                       data.get("params", {}), state=data["status"], reason=data["reason"],
                       started=data.get("started", ""), ended=data["ended"])
        _history.setdefault(item.id, item)
        found.append(deepcopy(item))
    return found
