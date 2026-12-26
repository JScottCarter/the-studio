"""The job runner: the window's side of a job. SPDX-License-Identifier: GPL-3.0-or-later

Internal process driver. Rooms use studio.jobs.api (amendments 3 and 4).

How it stays out of the window's way: the host is a child process; two small threads read its two output
streams and hand each line to the window's thread through a Qt signal. Nothing here waits on the host. A
`finished` signal is never sent from inside start(), so there is always time to connect to it.

What it writes in `<project>/jobs/<job id>/`: `job.json` (the request, then status, ended, reason) and
`events.log` (every protocol line in both directions, each with a time; `<` from the host, `>` to it, `!` what
the host said on its error stream, `#` the runner's own remarks).

Not from the contract (see the hand-over notes): the three hooks `tools`, `ai` and `consent` a Runner can be
given, and `interrupted(project)`.
"""
import json
import os
import re
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from ..core import atomic, log, paths
from ..core.version import PROTOCOL
from . import first_video, procs, protocol
from .adapters import AI_KINDS, KINDS
from .adapters.base import reviewer_words

FINAL = protocol.FINAL
ASKING_KINDS = AI_KINDS
NO_RESULT = protocol.NO_RESULT
NOT_STARTED = "the job could not be started"
INTERRUPTED = "The app closed while this job was running."
AI_NAMES = {"claude_code": "Claude Code", "codex": "Codex"}
PICTURE_REVIEWERS = ("picture-editor", "colorist", "qa")
NO_AI = {"provider": "none", "relay_url": None, "relay_token": None, "model": None}
_log = log.get("jobs")


class Busy(RuntimeError):
    """A job is already running. Phase 1 runs one at a time and does not queue."""


def new_job_id(kind, now=None):
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-" + kind


def _utc(now=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))


def artifact_path(project, wire):
    """An ARTIFACT path as sent (relative to the project, forward slashes) -> a whole path, or None when it
    points outside the project folder (amendment 2, point 6)."""
    if not wire or "\\" in wire or wire.startswith("/") or ".." in wire.split("/") or ":" in wire:
        return None
    whole = os.path.normpath(os.path.join(project, wire))
    root = os.path.realpath(project)
    try:
        if os.path.commonpath([root, os.path.realpath(whole)]) == root:
            return whole
    except ValueError:
        pass
    return None


def default_tools():
    """job.json "tools": from the setup layer when it is there, else where each tool belongs (core/paths.py)."""
    try:
        from ..setup import api as setup
        return dict(setup.tools())
    except Exception:
        return paths.tool_layout()


def default_ai(job_id, kind, project=None):
    """Only AI jobs can open a loopback relay. It refuses requests until consent."""
    if kind not in AI_KINDS:
        return dict(NO_AI)
    from ..providers import api as providers
    from ..settings import api as settings
    from ..settings.store import expert_prompts
    choice = providers.current()
    if choice.id == "none":
        return dict(NO_AI)
    options = dict(tier="pictures" if settings.get("ai.review_pictures") else "text",
                   reviewers=settings.get("ai.reviewers"),
                   token_budget=settings.get("ai.most_tokens_per_review"),
                   expert_prompts=expert_prompts(settings))
    if options["reviewers"] == []:
        raise ValueError("Choose at least one reviewer in Settings.")
    picks = providers.reviewer_picks() if kind == "review" else {}         # another job asks the AI in use, and only that one
    asks = {r: picks.get(r, (choice.id, ""))[0] for r in reviewers_asked(options["reviewers"], options["tier"])}
    used = [c for c in providers.choices() if c.id in asks.values()] if picks else [choice]
    for c in used:
        who = [reviewer_words(r) for r, pid in asks.items() if pid == c.id]
        if c.state != "ready":
            raise ValueError(c.sentence if c.id == choice.id else "%s is picked for: %s. %s %s" % (c.name, ", ".join(who), c.sentence, c.next_step))
        if c.billing == "pay_as_you_go":
            raise ValueError("Choose a plan or local AI. Metered reviews require a verified cost estimate.")
    opened = providers.open_job(job_id, project=project)       # the folder is where ai_use.json is kept
    # Adapters append /v1 to the relay origin.
    return dict(provider=opened.provider, model=opened.model, name=" and ".join(c.name for c in used),
                relay_url=opened.relay_url.rstrip("/").removesuffix("/v1"),
                relay_token=opened.relay_token, cost_basis=" ".join(dict.fromkeys(c.cost_line for c in used)),
                asks={r: {"name": c.name, "cost_basis": c.cost_line} for c in used for r, pid in asks.items() if pid == c.id},
                reviewer_models=reviewer_names(providers, opened.model, options["reviewers"], options["tier"], picks), **options)


def reviewers_asked(reviewers, tier):
    from ..settings.api import REVIEWERS
    if reviewers is not None: return reviewers
    return [r for r in REVIEWERS if tier == "pictures" or r not in PICTURE_REVIEWERS]         # the engine's own set (review_run.py, TIERS)


def reviewer_names(providers, usual, reviewers, tier, picks):
    """{reviewer: its model's label} for the reviewers this job would ask, for the question and the result. The AI's name is in
    it when a job asks more than one, so that the person sees what goes where."""
    now, out = providers.current().id, {}
    asks = {r: picks.get(r, (now, usual)) for r in reviewers_asked(reviewers, tier)}
    mixed = len({pid for pid, _ in asks.values()}) > 1
    for r, (pid, model) in asks.items():
        label = next((m.label for m in providers.models(pid) if m.id == model), model)
        if label: out[r] = "%s, %s" % (AI_NAMES.get(pid) or providers.current().name, label) if mixed else label
    return out


def default_consent(job_id, yes):
    from ..providers import api as providers
    if yes:
        providers.allow(job_id)
    else:
        providers.close_job(job_id)


class _Pump(QObject):
    """Carries lines from the reading threads to the window's thread."""
    out = Signal(object)
    err = Signal(object)
    closed = Signal()


class Job(QObject):
    received = Signal(object)
    step = Signal(int, int, str)
    sub = Signal(int, int, str)
    eta = Signal(int)
    note = Signal(str, str)
    ask = Signal(str, object)              # the ask id, the question as a dict
    artifact = Signal(str, str)            # the role, the whole path
    finished = Signal(str, str, object)    # "done" | "failed" | "cancelled", the reason ("" when done), the RESULT or None
    not_answering = Signal(bool)           # True after 30 s with nothing from the host; False when it talks again

    def __init__(self, runner, job_id, kind, params, project, folder):
        super().__init__(runner)
        self.id, self.kind, self.params, self.project, self.folder = job_id, kind, dict(params), project, folder
        self.status, self.reason, self.result = "running", "", None
        self.log = []                      # every protocol line, both ways: ("<" from the host | ">" to it, line)
        self.artifacts, self.notes = [], []
        self.waiting_for = None            # the id of the ASK being waited on, or None
        self._question, self._final, self._final_reason = {}, None, ""
        self._tree, self._cancelling, self._kill_at, self._closed_at, self._quiet = None, False, None, None, False
        self._last, self._done, self._said_yes = time.time(), False, False
        self._events = None
        self._pump = _Pump(self)
        self._pump.out.connect(self._on_out); self._pump.err.connect(self._on_err); self._pump.closed.connect(self._on_closed)
        self._tick = QTimer(self); self._tick.timeout.connect(self._on_tick)

    # ---- what a room calls
    def answer(self, ask_id, value):
        """ANSWER <id> <value>. An answer to a question that is not open is ignored."""
        if self.status != "running" or self._done or ask_id != self.waiting_for: return False
        value = protocol.one_line(value)
        question, self.waiting_for = self._question, None
        if question.get("kind") == "send" and value == "yes":
            if not self.parent()._consent(self.id, True):
                value = "no"
            else:
                self._said_yes = True
        self._send(protocol.answer(ask_id, value))
        return True

    def cancel(self):
        """CANCEL. The host has 5 seconds to stop; then its whole process tree is ended. Twice does no harm."""
        if self.status != "running" or self._done or self._cancelling: return
        self._cancelling, self.waiting_for = True, None
        wait = self.parent().kill_after
        if self.parent()._first_video(self.project, {"kind": self.kind, "params": self.params}): wait = max(wait, 30.0)      # a finished video is being put back
        elif self.kind == "review": wait = max(wait, 30.0)       # the answers that came are being kept
        self._kill_at = time.time() + wait
        if not self._send(protocol.cancel()): self._kill_at = time.time()

    def running(self):
        return self.status == "running"

    # ---- the host
    def _begin(self, argv, env, cwd):
        self._events = open(os.path.join(self.folder, "events.log"), "a", encoding="utf-8", newline="\n")
        try:
            self._tree = procs.Tree(argv, env=env, cwd=cwd, stdin=True)
        except OSError as e:
            self._event("#", "the host could not be started: %s" % e)
            QTimer.singleShot(0, lambda: self._finish("failed", NOT_STARTED))
            return
        self._update_json(pid=self._tree.pid)

        def read(pipe, signal, last):
            try:
                for raw in iter(pipe.readline, b""): signal.emit(raw)
            except (OSError, ValueError):
                pass
            if last: self._pump.closed.emit()

        threading.Thread(target=read, args=(self._tree.stderr, self._pump.err, False), daemon=True).start()
        threading.Thread(target=read, args=(self._tree.stdout, self._pump.out, True), daemon=True).start()
        self._tick.start(100)

    def _send(self, line):
        self.log.append((">", line)); self._event(">", line)
        try:
            self._tree.stdin.write(line.encode("utf-8") + b"\n"); self._tree.stdin.flush()
            return True
        except (OSError, ValueError, AttributeError):
            return False

    def _event(self, mark, text):
        if not self._events: return
        now = time.time()
        try:
            self._events.write("%s.%03d %s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)), int(now % 1 * 1000), mark, text))
            self._events.flush()
        except (OSError, ValueError):
            pass

    def _on_err(self, raw):
        self._event("!", raw.decode("utf-8", "replace").rstrip("\r\n")[:protocol.MAX])

    def _on_out(self, raw):
        if self._done: return
        text = raw.decode("utf-8", "replace").rstrip("\r\n")
        if len(text) > protocol.MAX:
            self._event("#", "a line of %d characters was cut to %d" % (len(text), protocol.MAX))
            text = text[:protocol.MAX]
        if not text: return
        self._last = time.time()
        if self._quiet:
            self._quiet = False; self.not_answering.emit(False)
        self.log.append(("<", text)); self._event("<", text)
        if self._final: return                                 # exactly one final line ends a job: the rest is logged only
        line = protocol.parse(text)
        if not line.known:
            _log.info("job %s: a line with a first word this version does not know: %s", self.id, line.word[:40]); return
        if not line.ok:
            _log.warning("job %s: a %s line that could not be read", self.id, line.word); return
        word = line.word
        if word == protocol.HELLO:
            if line.version != PROTOCOL: _log.warning("job %s: the host speaks protocol %s, the window %s", self.id, line.version, PROTOCOL)
        elif word == protocol.STEP: self.step.emit(line.n, line.total, line.text)
        elif word == protocol.SUB: self.sub.emit(line.n, line.total, line.text)
        elif word == protocol.ETA: self.eta.emit(line.seconds)
        elif word == protocol.NOTE:
            self.notes.append((line.level, line.text)); self.note.emit(line.level, line.text)
        elif word == protocol.ASK:
            if self._cancelling: return
            self._question, self.waiting_for = line.question, line.ask_id
            self.ask.emit(line.ask_id, line.question)
        elif word == protocol.ARTIFACT:
            whole = artifact_path(self.project, line.path)
            if whole is None:
                self._event("#", "refused, outside the project folder: %s" % line.path)
                _log.warning("job %s: an ARTIFACT outside the project folder was refused (%s)", self.id, line.role); return
            self.artifacts.append((line.role, whole)); self.artifact.emit(line.role, whole)
        elif word == protocol.RESULT and self.result is None:
            self.result = line.data
            self.received.emit(line.data)
        elif word in FINAL:
            self._final, self._final_reason = word, getattr(line, "reason", "")
            self.waiting_for = None
            self._closed_at = self._closed_at or time.time()   # the host should now end by itself, soon

    def _on_closed(self):
        self._closed_at = self._closed_at or time.time()
        self._on_tick()

    def _on_tick(self):
        if self._done or not self._tree: return
        now = time.time()
        ended = self._tree.poll() is not None
        if self._closed_at and (ended or now - self._closed_at > 2.0):
            return self._conclude()
        if ended and not self._closed_at: self._closed_at = now  # it is gone; give its last lines a moment to arrive
        if self._kill_at and now >= self._kill_at:
            self._kill_at = None
            self._event("#", "the host did not stop in time: its process tree was ended")
            self._tree.kill(wait=3.0)
            self._closed_at = self._closed_at or now
        if not self._quiet and not self._final and now - self._last > self.parent().quiet_after:
            self._quiet = True; self.not_answering.emit(True)

    def _conclude(self):
        if self._final == protocol.DONE: self._finish("done", "")
        elif self._final == protocol.FAILED: self._finish("failed", self._final_reason or "the job could not finish")
        elif self._final == protocol.CANCELLED or self._cancelling: self._finish("cancelled", "")
        else: self._finish("failed", NO_RESULT)

    def _finish(self, status, reason):
        if self._done: return
        self._done = True
        self._tick.stop()
        if self._tree:
            if not self._final and not procs.WINDOWS:           # Mac: an engine whose host died is in its own group
                pids = atomic.read_json(os.path.join(self.folder, "pids.json"), None) if os.path.isfile(os.path.join(self.folder, "pids.json")) else None
                if isinstance(pids, dict) and pids.get("engine"): procs.kill_group(pids["engine"])
            self._tree.kill(wait=3.0)                           # nothing of a job outlives it
            self._tree.close()
        if self._quiet:
            self._quiet = False; self.not_answering.emit(False)
        self.status, self.reason, self.waiting_for = status, reason, None
        if status != "done" and status != "failed": self.result = self.result if status == "cancelled" and self.kind == "review" else None      # a stopped review can leave answers
        self._event("#", "%s%s" % (status, ": " + reason if reason else ""))
        written = self._update_json(status=status, ended=_utc(), reason=reason)
        if status == "done" and written: first_video.settle(os.path.join(self.project, str(self.params.get("out") or "-")))
        try:
            if self._events: self._events.close()
        except OSError:
            pass
        self._events = None
        runner = self.parent()
        if self.kind in AI_KINDS: runner._consent(self.id, False)
        if runner.current is self: runner.current = None
        self.finished.emit(status, reason, self.result)
        runner.job_finished.emit(self)

    def _update_json(self, **changes):
        path = os.path.join(self.folder, "job.json")
        try:
            data = atomic.read_json(path, None) or {}
            data.update(changes)
            if changes.get("ended") and isinstance(data.get("ai"), dict):
                data["ai"]["relay_token"] = None
            atomic.write_json(path, data, keep_bak=False)
            return True
        except (OSError, ValueError) as e:
            _log.warning("job %s: job.json could not be written (%s)", self.id, type(e).__name__)
            return False


class Runner(QObject):
    """One job at a time. A second start raises Busy: "busy", not queued."""
    job_started = Signal(object)
    job_finished = Signal(object)

    def __init__(self, parent=None, tools=None, ai=None, consent=None, python=None, quiet_after=30.0, kill_after=5.0):
        super().__init__(parent)
        self.current = None
        self.used_ids = set()
        self.tools, self.ai, self.consent = tools or default_tools, ai or default_ai, consent or default_consent
        self.python = python or paths.python_program()
        self.quiet_after, self.kill_after = quiet_after, kill_after

    def busy(self):
        return self.current is not None

    def _consent(self, job_id, yes):
        try:
            self.consent(job_id, yes)
            return True
        except Exception:
            _log.warning("job %s: the provider layer could not be told about the answer", job_id)
            return False

    def start(self, kind, params=None, project=None):
        """Start a job. -> Job. Raises Busy when one is running, ValueError for a kind or a project that is not there."""
        if self.current is not None: raise Busy("busy")
        if kind not in KINDS: raise ValueError("there is no job of the kind %r (there are: %s)" % (kind, ", ".join(KINDS)))
        params = dict(params or {})
        project = project or params.pop("project", None)
        params.pop("project", None)
        if not project or not os.path.isdir(project): raise ValueError("a job needs its project folder, and this one is not there: %r" % (project,))
        project = os.path.abspath(project)
        jobs_dir = os.path.join(project, "jobs")
        base = job_id = new_job_id(kind)
        n = 1
        while job_id in self.used_ids or os.path.exists(os.path.join(jobs_dir, job_id)):
            n += 1
            job_id = f"{base}-{n}"
        folder = os.path.join(jobs_dir, job_id)
        try:
            ai = dict(NO_AI, **(self.ai(job_id, kind, project) or {}))
            os.makedirs(folder)
            record = {"protocol": PROTOCOL, "id": job_id, "kind": kind, "project": project.replace("\\", "/"), "params": params,
                      "tools": dict(self.tools() or {}), "ai": ai, "status": "running", "pid": 0, "started": _utc()}
            path = os.path.join(folder, "job.json")
            atomic.write_json(path, record, keep_bak=False)
        except Exception:
            if kind in AI_KINDS: self._consent(job_id, False)
            raise
        job = Job(self, job_id, kind, params, project, folder)
        self.used_ids.add(job_id)
        self.current = job
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        try:
            job._begin([self.python, "-u", "-m", "studio.jobs.host", path], env, paths.app_root())
        except OSError:
            QTimer.singleShot(0, lambda: job._finish("failed", NOT_STARTED))
        self.job_started.emit(job)
        return job

    @staticmethod
    def _first_video(project, data):
        """The folder of a job that ended while a finished video was made once more, or None."""
        out = (data.get("params") or {}).get("out") if isinstance(data.get("params"), dict) else None
        if data.get("kind") != "make_video" or not isinstance(out, str) or not re.fullmatch(r"edit_v\d+", out): return None
        folder = os.path.join(project, out)
        return folder if first_video.waiting(folder) else None

    def interrupted(self, project):
        """Jobs of this project still marked "running" that this runner is not running: the app closed, or the
        computer did, while they ran. Each is marked "interrupted" in its job.json and returned (the newest last),
        so the room can say so in one sentence. Their folders are kept. One whose finished video could be
        brought back into its folder is "done"."""
        found = []
        jobs_dir = os.path.join(project, "jobs")
        try: names = sorted(os.listdir(jobs_dir))
        except OSError: return found
        busy = {self.current.params.get("out")} if self.current is not None else set()        # its first video is its own business
        for name in reversed(names):                           # a folder belongs to the last job that made it
            path = os.path.join(jobs_dir, name, "job.json")
            if self.current is not None and name == self.current.id: continue
            try: data = atomic.read_json(path, None)
            except (ValueError, OSError): continue
            if not isinstance(data, dict): continue
            finished = self._first_video(project, data) if data.get("status") in ("running", "cancelled", "interrupted", "failed") else None
            if finished in busy or os.path.basename(finished or "") in busy: finished = None
            if finished: busy.add(finished)
            if data.get("status") != "running" and not finished: continue
            if finished and first_video.bring_back(finished, seconds=1.0): data.update(status="done", ended=_utc(), reason="")
            elif data["status"] == "running": data.update(status="interrupted", ended=_utc(), reason=INTERRUPTED)
            else: continue                                     # still held: tried again next time
            try: atomic.write_json(path, data, keep_bak=False)
            except OSError: continue
            if data["status"] == "done": first_video.settle(finished)
            found.insert(0, data)
        return found
