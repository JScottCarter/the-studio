"""A fake job runner: replays protocol lines with pauses. Stands in for studio.jobs.api (stream B).
SPDX-License-Identifier: GPL-3.0-or-later

This module is the executable form of docs/contracts/AMENDMENTS.md, amendments 3, 4 and 8, on top of
CONTRACT_jobs.md. It starts no process and touches no engine.

    from studio.core.fakes import fake_runner as jobs          # later: from studio.jobs import api as jobs
    jobs.signals().step.connect(lambda job_id, n, total, text: ...)
    jobs.signals().ask.connect(lambda job_id, ask_id, question: jobs.answer(job_id, ask_id, "yes"))
    jobs.signals().finished.connect(lambda job_id, state, reason: ...)
    job_id = jobs.start(project, "make_video", {"take": "takes/My_take_01.mp4", "out": "edit_v001",
                                                "shapes": ["16x9", "9x16"], "look": "none", "source": "teleprompter"})
    jobs.cancel(job_id);  jobs.info(job_id);  jobs.current();  jobs.interrupted(project)

The contract's part: start, answer, cancel, current, info, interrupted, signals, Busy, JobInfo, Signals.

The fake's own part (not in any contract, and not in the real api):
  - scenarios. Put "_fake": "<name>" in params, or set runner().scenario for the next start:
        "ok" (default), "fail" (FAILED part of the way), "no_result" (the host dies: no final line),
        "stall" (it stops talking, so not_answering shows; cancel still ends it)
    For kinds that ask before sending, the person's answer decides the rest: "no" ends done with {"sent": false}.
  - FakeRunner(speed=...): the scripts are written in seconds for a short demo (a make_video is about 25 s,
    not 8 minutes). speed divides every pause; speed=0 means no pauses at all (tests).
  - FakeRunner.replay(project, lines): play given protocol lines.
  - stand-in files: when the project folder exists, a finished make_video writes small files into
    <project>/<out>/ (a text file named .mp4, the captions, _QA.json, _QA.txt) so the project store has
    something to find. They say they are made up. FakeRunner(write_files=False) turns that off.
"""
import copy
from dataclasses import dataclass, field
import json
import os
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import atomic
from . import fake_extras

from ..version import PROTOCOL

STATES = ("running", "done", "failed", "cancelled", "interrupted")
FINAL = ("DONE", "FAILED", "CANCELLED")
KINDS = ("make_video", "check", "hand_off", "review", "podcast",
         "broll_find", "broll_apply", "music_find", "music_apply",
         "broll_search", "music_list", "music_preview")
ASKING_KINDS = ("review", "broll_find", "music_find", "broll_search")
NO_RESULT = "the job stopped without a result"
MADE_UP = "made up by the fake runner"


class Busy(Exception):
    """A job is already running. One at a time, never queued. str(e) == "busy"."""


# amendment 4: the params of each kind: (needed, optional)
PARAMS = {
    "make_video": (("take", "out", "shapes", "look", "source"), ("noisy_room", "voice_cleanup", "voice_strength", "remove_echo", "cuts", "pickups", "voice",
                    "reflection", "beauty", "custom", "review_selection", "pauses", "fix", "caption_words", "look_version", "look_settings",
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
_PATH_KEYS = ("take", "out", "video", "edit", "from", "round", "plan")


def check_params(kind, params):
    """ValueError for an unknown kind, a missing key or a key the contract does not list ("_..." keys are the fake's own)."""
    if kind not in PARAMS: raise ValueError("there is no job kind %r (there are: %s)" % (kind, ", ".join(KINDS)))
    needed, optional = PARAMS[kind]
    missing = [k for k in needed if k not in params]
    extra = [k for k in params if k not in needed and k not in optional and not k.startswith("_")]
    if missing: raise ValueError("a %s job needs: %s" % (kind, ", ".join(missing)))
    if extra: raise ValueError("a %s job does not take: %s" % (kind, ", ".join(extra)))
    for key in _PATH_KEYS:
        value = params.get(key)
        if isinstance(value, str) and (os.path.isabs(value) or chr(92) in value or value[1:2] == ":"):
            raise ValueError("%s must be relative to the project, with forward slashes: %r" % (key, value))


def new_job_id(kind, project=None, now=None, taken=()):
    """YYYYMMDD-HHMMSS-<kind>, local time; "-2", "-3" ... when that id is already used."""
    base = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-" + kind
    job_id, n = base, 1
    while job_id in taken or (project and os.path.exists(os.path.join(project, "jobs", job_id))):
        n += 1; job_id = "%s-%d" % (base, n)
    return job_id


def absolute_in_project(project, wire_path):
    """An ARTIFACT path as it comes on the wire -> the absolute path for the signal, or None when it is absolute
    already or leads outside the project folder (amendment 4, point 2)."""
    if not wire_path or os.path.isabs(wire_path) or wire_path[1:2] == ":" or chr(92) in wire_path: return None
    parts = wire_path.split("/")
    if ".." in parts: return None
    return os.path.normpath(os.path.join(project, *parts))


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------- the scripts: lists of (pause in seconds, line)
def _take_name(params):
    take = params.get("take") or "takes/Sample_take_01.mp4"
    return os.path.splitext(os.path.basename(take.replace("\\", "/")))[0]


def _edit_take(project, params):
    """The take an edit folder was made from, so a variant gets its right name."""
    folder = os.path.join(project, *params["edit"].split("/"))
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    return next((n[:-len("_16x9.mp4")] for n in names if n.endswith(("_16x9.mp4", "_9x16.mp4"))), "Sample_take_01")


PLAN_LINE = "Nothing from the Studio. It uses your plan's allowance."


def _send_question(to, what, tokens, also=None):
    """The `send` question, with amendment 6's "billing" and "size". The fake always plays a plan."""
    q = {"kind": "send", "title": "Send this to your AI?", "to": to, "what": what,
         "not_sent": ["the video", "the sound"], "size": "about %d pages of text" % max(1, tokens // 700),
         "most_tokens": tokens, "billing": "plan", "most_cost_usd": None, "cost_basis": PLAN_LINE, "default": "no"}
    if also: q["also"] = also
    return "ASK q1 " + json.dumps(q, ensure_ascii=False, separators=(",", ":"))


def _to(params):
    return "Claude Code CLI"


def _video_role(name):
    return "video_9x16" if "9x16" in name else "video_16x9"


def _make_video(params, where):
    shapes = list(params.get("shapes") or ["16x9", "9x16"])
    look = params.get("look") or "none"
    edit, take = params.get("out") or "edit_v001", _take_name(params)
    names = {"16x9": ("the wide video", "Making the wide video"), "9x16": ("the tall video", "Making the tall video")}
    steps = [("Looking at your recording", 3.0), ("Planning the cuts", 5.0)]
    if look != "none": steps.append(("Fitting the look", 4.0))
    steps += [(names.get(s, (s, "Making the %s video" % s))[1], 5.0) for s in shapes]
    steps += [("Checking " + names.get(s, ("the %s video" % s,))[0], 2.5) for s in shapes]
    total, left = len(steps), sum(t for _, t in steps)
    out, n = [(0.0, "NOTE info The fake runner is making this up: no video is being made")], 0

    def step(extra=()):
        nonlocal n, left
        text, secs = steps[n]; n += 1
        out.append((0.2, "STEP %d/%d %s" % (n, total, text)))
        out.append((0.0, "ETA %d" % round(left)))
        left -= secs
        parts = len(extra) + 1
        for line in extra: out.append((secs / parts, line))
        return secs / parts

    rest = step(["NOTE info a face in every frame looked at", "NOTE warn loudness -19.8 LUFS (should be -14, the level YouTube expects)"])
    out.append((rest, "NOTE info speech sits 56 dB above the room noise"))
    rest = step(["SUB 0/0 reading frames and audio...", "SUB 0/0 finding your face in 197 frames...",
                 "SUB 0/0 timing the script's words (Whisper)...", "SUB 0/0 checking the lips against the sound..."])
    out.append((rest, "SUB 0/0 7 shots, 87.6 s"))
    if look != "none":
        rest = step(["SUB 0/0 finding depth...", "SUB 0/0 applying the look '%s'..." % look])
        out.append((rest, "SUB 0/0 the look is on"))
    videos = {}
    for s in shapes:
        rest = step(["SUB 0/0 the picture", "SUB 0/0 the sound"])
        file = "%s/%s_%s.mp4" % (edit, take, s)
        out.append((rest, "ARTIFACT video_%s %s" % (s, where(file))))
        videos[s] = {"file": file, "check": "PASS", "fails": 0, "warns": 1,
                     "report": "%s/%s_%s_QA.txt" % (edit, take, s), "sheet": None}
        if s == "16x9": out.append((0.0, "ARTIFACT captions %s" % where("%s/%s_16x9.srt" % (edit, take))))
    warnings = []
    for s in shapes:
        rest = step(["SUB 0/0 the picture, the sound, the captions"])
        warn = "the head fills most of the frame at 0:12.0 (%s)" % MADE_UP
        out.append((rest, "NOTE warn " + warn)); warnings.append(warn)
        out.append((0.0, "ARTIFACT check_report %s" % where(videos[s]["report"])))
    result = {"edit": edit, "videos": videos, "warnings": warnings, "seconds": round(sum(t for _, t in steps)), "fake": True}
    out.append((0.2, "ARTIFACT log %s" % where("%s/_build/%s_log.txt" % (edit, take))))
    out.append((0.0, "RESULT " + json.dumps(result, separators=(",", ":"))))
    out.append((0.0, "DONE"))
    return out


def _check(params, where):
    video = (params.get("video") or "edit_v001/Sample_take_01_16x9.mp4").replace("\\", "/")
    base = os.path.splitext(video)[0]
    result = {"video": video, "check": "FAIL", "fails": 1, "warns": 1, "report": base + "_QA.txt", "sheet": None, "fake": True}
    return [(0.2, "STEP 1/1 Checking the video"), (0.0, "ETA 4"), (1.0, "SUB 0/0 the picture"), (1.5, "SUB 0/0 the sound"),
            (1.5, "NOTE warn jump cut: the same size of shot on both sides of the cut at 0:30.0 (%s)" % MADE_UP),
            (0.0, "NOTE warn the head fills most of the frame at 0:12.0 (%s)" % MADE_UP),
            (0.0, "ARTIFACT check_report %s" % where(base + "_QA.txt")),
            (0.0, "RESULT " + json.dumps(result, separators=(",", ":"))), (0.0, "DONE")]


def _hand_off(params, where):
    folder = "%s/handoff/%s" % (params["edit"], params["program"]); file = folder + "/My_take_%s.xml" % params["shape"]
    result = {"folder": folder, "file": file, "notes": [], "fake": True}
    return [(0.2, "STEP 1/1 Writing the project for the other program"), (1.0, "ARTIFACT hand_off %s" % where(file)),
            (0.0, "RESULT " + json.dumps(result, separators=(",", ":"))), (0.0, "DONE")]


def _review(params, where):
    edit = params.get("edit") or "edit_v001"
    reviewers = list(params.get("reviewers") or ["showrunner", "copy-editor", "mastering-engineer", "picture-editor", "colorist", "qa"])
    out = [(0.2, "STEP 1/3 Checking the video first"), (0.0, "ETA 12"), (2.0, "STEP 1/3 Putting the facts together"),
           (1.5, _send_question(_to(params), ["the captions", "the check's measurements", "12 small still pictures of the video"], 85825)),
           ("ASK", None), (0.2, "STEP 2/3 Your AI is reviewing")]
    for i, name in enumerate(reviewers):
        out.append((1.0, "SUB %d/%d %s" % (i + 1, len(reviewers), name)))
    out += [(0.5, "STEP 3/3 Sorting what they found"),
            (1.0, "ARTIFACT review_notes %s" % where(edit + "/review/round_1/REVIEW.md"))]
    result = {"sent": True, "round": edit + "/review/round_1", "findings": 7, "editor_can_fix": 4, "need_your_yes": 1,
              "for_a_person": 2, "cannot_fix": 0, "fake": True}
    return out + [(0.0, "RESULT " + json.dumps(result, separators=(",", ":"))), (0.0, "DONE")]


def _music_find(params, where):
    edit = params.get("edit") or "edit_v001"
    if params.get("make_folder"):
        return [(0.2, "STEP 1/1 Making the music folders"), (0.3, "RESULT " + json.dumps({"folder": params.get("folder") or "Video Music", "fake": True})), (0.0, "DONE")]
    result = {"list": edit + "/music/music.json", "suggestions": 2, "fake": True}
    return [(0.3, "NOTE warn refused Untitled.mp3: no licence note beside it (%s)" % MADE_UP),
            (0.5, _send_question(_to(params), ["the captions", "the names, moods and lengths of your music tracks"], 3000)),
            ("ASK", None), (0.2, "STEP 1/1 Choosing music"), (0.0, "ETA 3"),
            (1.5, "SUB 0/0 Quiet Morning"), (1.5, "SUB 0/0 Open Road"),
            (0.2, "RESULT " + json.dumps(result, separators=(",", ":"))), (0.0, "DONE")]


def _podcast(params, where):
    out, episode = params.get("out") or "podcast/v001", params.get("episode") or {}
    n = len(episode.get("parts") or [])
    name = "".join(c for c in episode.get("title") or "Podcast" if c not in '\\/:*?"<>|').strip(" .") or "Podcast"
    lines = [(0.2, "STEP 1/5 Reading your recordings"), (0.0, "ETA 12"), (1.0, "NOTE info The fake runner is making this up: no podcast is being made"),
             (1.0, "STEP 2/5 Cleaning up your voice")]
    lines += [(1.0, "SUB %d/%d Part %d" % (i, n, i)) for i in range(1, n + 1)]
    lines += [(0.5, "STEP 3/5 Listening for pauses and slips"), (3.0, "STEP 4/5 Adding the music"), (2.0, "STEP 5/5 Setting the loudness and saving"),
              (2.0, "ARTIFACT podcast %s" % where("%s/%s.mp3" % (out, name)))]
    result = {"account": out + "/podcast.json", "mp3": "%s/%s.mp3" % (out, name), "fake": True}
    return lines + [(0.0, "RESULT " + json.dumps(result, separators=(",", ":"))), (0.0, "DONE")]


_BUILDERS = {
    "make_video": _make_video, "check": _check, "hand_off": _hand_off, "review": _review, "podcast": _podcast,
    "broll_find": fake_extras.find(_send_question("Claude Code CLI", ["the captions, about 740 words"], 2000)),
    "broll_apply": fake_extras.apply, "music_find": _music_find, "music_apply": fake_extras.apply,
    "broll_search": fake_extras.search, "music_list": fake_extras.music_list, "music_preview": fake_extras.music_preview,
}

_FAIL_SENTENCE = {
    "make_video": "Blender stopped while it was writing the video",
    "check": "the video could not be opened",
    "review": "no reviewer gave a usable answer",
    "podcast": "a recording could not be read",
    "broll_apply": "none of the approved pictures could be used",
    "music_apply": "no approved track can be used",
}


def script(project, kind, params, scenario="ok"):
    """The lines a job plays, as [(pause in seconds, line)]. ("ASK", None) marks "wait for the answer".
    HELLO is added by the job. Plain data, so a test can read it without Qt. ARTIFACT paths are as on the wire:
    relative to the project, forward slashes. The job makes them absolute for the signal."""
    params = dict(params or {})
    if kind not in _BUILDERS: raise ValueError("there is no job kind %r (there are: %s)" % (kind, ", ".join(KINDS)))
    if scenario not in ("ok", "fail", "no_result", "stall"): raise ValueError("no scenario %r" % scenario)

    def where(relative):                 # on the wire a path is relative to the project (amendment 4)
        return relative

    if kind in ("broll_apply", "music_apply"): params = dict(params, _kind=kind, _take=_edit_take(project, params))
    lines = _BUILDERS[kind](params, where)
    if scenario == "ok": return lines
    # cut the script part of the way: after the last STEP that is no later than the middle (and after any ASK)
    steps = [i for i, (_, line) in enumerate(lines) if line and line.startswith("STEP ")]
    cut = steps[len(steps) // 2] + 1 if steps else 1
    head = lines[:cut]
    if scenario == "fail":
        return head + [(1.0, "ARTIFACT log %s" % where("jobs/fake/engine.log")),
                       (0.0, "FAILED %s (%s)" % (_FAIL_SENTENCE.get(kind, "the job could not finish"), MADE_UP))]
    if scenario == "no_result": return head + [(1.0, "EOF")]
    return head + [(1.0, "STALL")]


def parse_replay(text):
    """Protocol lines from a file -> [(pause, line)]. A line may start with "+<seconds> " for the pause before
    it; without one the pause is 0.05 s. Empty lines and lines starting with "#" are skipped."""
    out = []
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        if not line.strip() or line.startswith("#"): continue
        pause = 0.05
        if line.startswith("+"):
            head, _, rest = line.partition(" ")
            try: pause, line = float(head[1:]), rest
            except ValueError: pass
        out.append((pause, line))
    return out


# ---------------------------------------------------------------- amendment 3: the interface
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


class _Job(QObject):
    """One replay. Inside the fake only: the rooms see ids, JobInfo copies and the signals."""
    ALIVE_EVERY, QUIET_AFTER, CANCEL_TAKES = 5.0, 30.0, 0.3

    def __init__(self, runner, info, lines):
        super().__init__(runner)
        self.info, self.sig, self._runner = info, runner.signals, runner
        self.log = [("<", "HELLO %d %s" % (PROTOCOL, info.id))]     # every protocol line, both ways
        self._lines, self._i, self._speed = list(lines), 0, runner.speed
        self._stalled = self._slept = self._cancelling = False
        self._alive_for = 0.0
        self._timer = QTimer(self); self._timer.setSingleShot(True); self._timer.timeout.connect(self._next)
        self._alive = QTimer(self); self._alive.timeout.connect(self._alive_tick)
        if self._speed: self._alive.start(max(1, int(1000 * self.ALIVE_EVERY / self._speed)))
        self._timer.start(0)

    def answer(self, ask_id, value):
        i = self.info
        if i.state != "running" or ask_id != i.ask_id: return False
        value = str(value)
        self.log.append((">", "ANSWER %s %s" % (ask_id, value)))
        question, i.ask_id, i.question = i.question or {}, None, None
        if question.get("kind") in ("send", "confirm") and value != "yes":
            if question.get("kind") == "send":
                self._lines[self._i:] = [(0.1, "NOTE info Nothing was %s." % ("searched" if question.get("search") else "sent")), (0.0, 'RESULT {"sent":false,"fake":true}'), (0.0, "DONE")]
            else:
                self._lines[self._i:] = [(0.1, 'RESULT {"confirmed":false,"fake":true}'), (0.0, "DONE")]
        self._slept = True
        self._wait(0.1)
        return True

    def cancel(self):
        if self.info.state != "running" or self._cancelling: return
        self._cancelling = True
        self.log.append((">", "CANCEL"))
        self._timer.stop(); self.info.ask_id = self.info.question = None
        self._lines, self._i, self._stalled, self._slept = [(0.0, "CANCELLED")], 0, False, True
        self._wait(self.CANCEL_TAKES)

    def _wait(self, seconds):
        self._timer.start(int(1000 * seconds / self._speed) if self._speed else 0)

    def _quiet(self, on):
        if self.info.not_answering != on:
            self.info.not_answering = on; self.sig.not_answering.emit(self.info.id, on)

    def _alive_tick(self):
        if self.info.state != "running": return
        if not self._stalled:
            self.log.append(("<", "ALIVE")); self._alive_for = 0.0
            return
        self._alive_for += self.ALIVE_EVERY
        if self._alive_for >= self.QUIET_AFTER: self._quiet(True)

    def _next(self):
        if self.info.state != "running": return
        while self._i < len(self._lines):
            pause, line = self._lines[self._i]
            if pause == "ASK":                       # the ASK line itself came just before: wait for answer()
                self._i += 1
                if self.info.ask_id: return
                continue
            if pause and self._speed and not self._slept:
                self._slept = True
                self._wait(pause)
                return
            self._slept = False
            self._i += 1
            if self._handle(line): return
        self._end("failed", NO_RESULT)

    def _handle(self, line):
        """Act on one line. True when the replay must stop here (a final line, a stall, the end of the host)."""
        i, sig = self.info, self.sig
        if line == "EOF":
            self._end("failed", NO_RESULT); return True
        if line == "STALL":
            self._stalled = True
            if not self._speed: self._quiet(True)
            return True
        self.log.append(("<", line))
        word, _, rest = line.partition(" ")
        try:
            if word in ("STEP", "SUB"):
                frac, _, text = rest.partition(" ")
                n, total = (int(v) for v in frac.split("/"))
                if word == "STEP":
                    i.step = (n, total, text); sig.step.emit(i.id, n, total, text)
                else: sig.sub.emit(i.id, n, total, text)
            elif word == "ETA":
                i.eta = int(rest); sig.eta.emit(i.id, i.eta)
            elif word == "NOTE":
                level, _, text = rest.partition(" ")
                if level not in ("info", "warn"): raise ValueError(level)
                i.notes.append((level, text)); sig.note.emit(i.id, level, text)
            elif word == "ASK":
                ask_id, _, data = rest.partition(" ")
                i.question = json.loads(data); i.ask_id = ask_id
                sig.ask.emit(i.id, ask_id, copy.deepcopy(i.question))
            elif word == "ARTIFACT":
                role, _, path = rest.partition(" ")
                full = absolute_in_project(i.project, path)
                if full is None: raise ValueError(path)              # outside the project: refused, logged, no signal
                i.artifacts.append((role, full)); sig.artifact.emit(i.id, role, full)
            elif word == "RESULT":
                if i.result is None:
                    i.result = json.loads(rest); sig.result.emit(i.id, copy.deepcopy(i.result))
            elif word == "DONE":
                self._end("done", ""); return True
            elif word == "FAILED":
                self._end("failed", rest); return True
            elif word == "CANCELLED":
                self._end("cancelled", ""); return True
            # HELLO, ALIVE and any first word not known: logged, nothing shown (CONTRACT_jobs.md section 2)
        except ValueError:
            pass                                       # a line that does not parse is logged and skipped
        return False

    def _end(self, state, reason):
        i = self.info
        self._timer.stop(); self._alive.stop()
        self._quiet(False)
        i.state, i.reason, i.ask_id, i.question, i.ended = state, reason, None, None, utc_now()
        if self._runner.write_files and os.path.isdir(i.project):
            try:
                if state == "done" and i.kind == "make_video" and i.result: _write_stand_ins(i.project, i.result)
                if state == "done" and i.result: fake_extras.write(i.project, i.kind, i.params, i.result)
                if state == "done" and i.kind == "podcast" and i.result: _write_podcast(i.project, i.params, i.result)
                if state == "cancelled" and i.params.get("out"):
                    folder = os.path.join(i.project, i.params["out"]); os.makedirs(folder, exist_ok=True)
                    with open(os.path.join(folder, "CANCELLED.txt"), "w", encoding="utf-8") as f: f.write("Stopped. (%s)\n" % MADE_UP)
            except OSError: pass
        if self._runner._current is self: self._runner._current = None
        self.sig.finished.emit(i.id, state, reason)


def _write_stand_ins(project, result):
    """Small files where a real make_video leaves its own, so the project store finds an edit. Not real video."""
    for shape, v in result.get("videos", {}).items():
        video = os.path.join(project, *v["file"].split("/"))
        os.makedirs(os.path.dirname(video), exist_ok=True)
        base = os.path.splitext(video)[0]
        with open(video, "w", encoding="utf-8") as f: f.write("This is not a video. It was %s.\n" % MADE_UP)
        with open(base + "_QA.json", "w", encoding="utf-8") as f:
            json.dump({"fails": v["fails"], "warns": v["warns"], "fake": True,
                       "results": [{"level": "WARN", "text": "the head fills most of the frame at 0:12.0 (%s)" % MADE_UP}]}, f, indent=1)
        with open(base + "_QA.txt", "w", encoding="utf-8") as f:
            f.write("QA %s: %s  (%d fail, %d warn)\n(%s)\n" % (os.path.basename(base), v["check"], v["fails"], v["warns"], MADE_UP))
        if shape == "16x9":
            with open(base + ".srt", "w", encoding="utf-8") as f:
                f.write("1\n00:00:00,000 --> 00:00:02,000\n(%s)\n" % MADE_UP)


def _write_podcast(project, params, result):
    """A made-up account (docs/PODCAST.md) and small stand-in files. One slip in the first part: it is gone when it was cut."""
    folder = os.path.join(project, *params["out"].split("/"))
    os.makedirs(folder, exist_ok=True)
    episode, name = params["episode"], os.path.splitext(os.path.basename(result["mp3"]))[0]
    asked, parts, at = episode.get("parts") or [], [], sum(m["length"] for m in episode.get("music") or [] if m["place"] == 0)
    slip = [20.0, 23.0]
    for n, p in enumerate(asked):
        cut = n == 0 and any(c[0] < slip[1] and c[1] > slip[0] for c in p.get("cuts") or [])
        keep = [[2.0, slip[0]], [slip[1], 62.0]] if cut else [[2.0, 62.0]]
        long = sum(b - a for a, b in keep)
        parts.append({"take": p["take"], "from": 2.0, "to": 62.0, "at": at, "until": at + long, "keep": keep})
        at += long + episode.get("gap", 0.6)
    gone = len(parts[0]["keep"]) > 1
    seconds, wanted = parts[-1]["until"], episode.get("target")
    chapters = episode.get("chapters")
    if chapters is None: chapters = [{"title": "Part %d" % n, "part": n, "at": None} for n in range(1, len(parts) + 1)]
    files = {"mp3": ".mp3", "wav": ".wav", "m4a": ".m4a" if episode.get("m4a") else None, "srt": ".srt", "vtt": ".vtt",
             "text": " - transcript.txt", "notes": " - show notes.txt"}
    account = {
        "version": 1, "fake": True, "request": episode, "files": {k: v and name + v for k, v in files.items()}, "seconds": seconds, "channels": 1,
        "check": {"lufs": -16.0, "true_peak": -1.4, "ok": True, "problems": []},
        "target": None if not wanted else "short" if seconds < 60 * wanted[0] else "long" if seconds > 60 * wanted[1] else "inside",
        "parts": parts, "pauses": {"count": 4, "seconds": 2.5},
        "slips": [{"part": 1, "start": slip[0], "end": slip[1], "at": None if gone else parts[0]["at"] + 18.0, "text": "so the reason, so the reason",
                   "kind": "restart", "sure": True, "cut": gone}],
        "chapters": [dict(c, seconds=0.0 if c["at"] is None and c["part"] == 1 else parts[c["part"] - 1]["at"] + max(0.0, (c["at"] or 2.0) - 2.0)) for c in chapters],
        "warnings": ["This podcast was %s. There is nothing to hear" % MADE_UP]}
    for file in filter(None, account["files"].values()):
        with open(os.path.join(folder, file), "w", encoding="utf-8") as f: f.write("This is not a podcast. It was %s.\n" % MADE_UP)
    atomic.write_json(os.path.join(folder, "podcast.json"), account, keep_bak=False)


class FakeRunner(QObject):
    """The same calls as the module (start, answer, cancel, current, info, interrupted, signals), on one object,
    so a test can have its own. `speed` divides every pause (0 = none)."""

    def __init__(self, parent=None, speed=1.0, write_files=True):
        super().__init__(parent)
        self.signals = Signals(self)
        self.speed, self.write_files, self.scenario = speed, write_files, None
        self._current, self._jobs = None, {}

    # ---- the contract
    def start(self, project, kind, params):
        if self._current is not None: raise Busy("busy")
        if not isinstance(project, str) or not os.path.isabs(project):
            raise ValueError("the project must be the absolute path of its folder: %r" % (project,))
        params = dict(params or {})
        check_params(kind, params)
        scenario = params.get("_fake") or self.scenario or "ok"
        self.scenario = None
        return self._begin(project, kind, params, script(project, kind, params, scenario))

    def answer(self, job_id, ask_id, value):
        job = self._jobs.get(job_id)
        return bool(job and job.answer(ask_id, value))

    def cancel(self, job_id):
        job = self._jobs.get(job_id)
        if job: job.cancel()

    def current(self):
        return self._current.info.id if self._current else None

    def info(self, job_id):
        return copy.deepcopy(self._jobs[job_id].info)

    def interrupted(self, project):
        out, folder = [], os.path.join(project, "jobs")
        if not os.path.isdir(folder): return out
        for name in sorted(os.listdir(folder)):
            file = os.path.join(folder, name, "job.json")
            try: data = atomic.read_json(file)
            except (ValueError, OSError): continue
            if not isinstance(data, dict) or data.get("status") != "running" or name == self.current(): continue
            data["status"], data["ended"] = "interrupted", utc_now()
            atomic.write_json(file, data, keep_bak=False)
            out.append(JobInfo(id=data.get("id", name), kind=data.get("kind", ""), project=project, params=data.get("params") or {},
                               state="interrupted", started=data.get("started", ""), ended=data["ended"]))
        return out

    # ---- the fake's own
    def replay(self, project, lines, kind="replay", params=None):
        """Play given protocol lines: a list of lines, of (pause, line), or the text of a file (see parse_replay)."""
        if self._current is not None: raise Busy("busy")
        if isinstance(lines, str): lines = parse_replay(lines)
        lines = [(0.05, x) if isinstance(x, str) else tuple(x) for x in lines]
        out = []
        for pause, line in lines:
            if line.startswith("HELLO "): continue
            out.append((pause, line))
            if line.startswith("ASK "): out.append(("ASK", None))
        return self._begin(project, kind, dict(params or {}), out)

    def log(self, job_id):
        """Every protocol line of the job, both ways: [("<" from the host | ">" to it, line)]."""
        return list(self._jobs[job_id].log)

    def _begin(self, project, kind, params, lines):
        info = JobInfo(id=new_job_id(kind, project, taken=self._jobs), kind=kind, project=project, params=params, started=utc_now())
        job = _Job(self, info, lines)
        self._jobs[info.id] = self._current = job
        self.signals.started.emit(info.id, kind, project)
        return info.id


_default = None


def runner():
    """The one shared fake runner (made on first use; a QCoreApplication or QApplication must exist by then)."""
    global _default
    if _default is None: _default = FakeRunner()
    return _default


def start(project, kind, params): return runner().start(project, kind, params)
def answer(job_id, ask_id, value): return runner().answer(job_id, ask_id, value)
def cancel(job_id): runner().cancel(job_id)
def current(): return runner().current()
def info(job_id): return runner().info(job_id)
def interrupted(project): return runner().interrupted(project)
def signals(): return runner().signals
