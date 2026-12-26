"""The job host: one job, in its own process. SPDX-License-Identifier: GPL-3.0-or-later

    "<PY>" -u -m studio.jobs.host "<project>/jobs/<job id>/job.json"

It reads job.json, runs the adapter for that kind of job, starts the engine with the environment of
CONTRACT_jobs.md section 8, and prints protocol lines on its standard output (section 2). It reads `ANSWER`
and `CANCEL` on its standard input (section 3). Its exit code is 0 with DONE, 1 with FAILED, 2 with CANCELLED.

What it adds to the adapter's lines: `HELLO` first, `ALIVE` every 5 seconds from a thread of its own (so it
keeps coming while an engine is silent, a question is open or the AI is thinking), and `ETA` at each STEP and
every 5 seconds.

It stops the engine, and every process under the engine, when: `CANCEL` arrives; its input closes (the window
is gone); its output cannot be written (the same); on Mac and Linux, its parent changes. On Windows the engine
lives in a Job Object this process holds, so the engine also dies if this process is killed.

Files it writes in `jobs/<job id>/`: `engine.log` (everything the engine printed, both streams, unchanged, with
one line of its own before each run: `---- studio: <time> <the command>`), and `pids.json` (this process and
the engine, for the runner). In a build folder a stopped job leaves `CANCELLED.txt`.

By hand, from a terminal, it runs a job to the end with nobody answering: a question then waits for a typed
`ANSWER q1 yes`. An input that is neither a pipe nor a terminal (the null device) is not read, so closing it
stops nothing.

For tests only: STUDIO_JOBS_ALIVE_EVERY and STUDIO_JOBS_ETA_EVERY (seconds) shorten the two clocks.
"""
import json
import os
import queue
import stat
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request

from . import procs, protocol, timings
from .adapters import AI_KINDS, Cancelled, RelayError, make

ALIVE_EVERY, ETA_EVERY = 5.0, 5.0
REMOVED = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "TELEPROMPTER_TTS",
           "STUDIO_VOICE_PROFILE", "STUDIO_SOUND_PYTHON", "STUDIO_STYLE_DEVICE",
           "STUDIO_VOICE_TOOLS", "STUDIO_VOICE_STRENGTH", "STUDIO_VOICE_ECHO", "STUDIO_VOICE_NOISE",
           "STUDIO_VOICE_TRACK")     # these are set by the job, when it needs them
APP_FAULT = "The job stopped on a fault of the app itself. The details are in the log."
NOT_STARTED = "The editor could not be started. The details are in the log."
RELAY_SECONDS = 15 * 60
HIDDEN = "[hidden]"


class HostFailure(Exception):
    """The job cannot go on. The text is the sentence for FAILED."""


def engine_env(job, environ=None, system=None):
    """The environment every engine gets: CONTRACT_jobs.md section 8, row by row."""
    env = dict(os.environ if environ is None else environ)
    tools, ai = job.get("tools") or {}, job.get("ai") or {}
    mac = (system or sys.platform) in ("darwin", "mac")
    for name in REMOVED: env.pop(name, None)
    for name, value in (("TELEPROMPTER_BLENDER", tools.get("blender")), ("HF_HOME", tools.get("hf_home")),
                        ("TELEPROMPTER_DEPTH", tools.get("depth")), ("PYTHONPATH", tools.get("engine_site")),
                        ("STUDIO_ENGINE_PYTHON", tools.get("face_python") or tools.get("python"))):
        if value: env[name] = value
        else: env.pop(name, None)
    env["HF_HUB_OFFLINE"] = "1"
    if mac and tools.get("cache"): env["LOCALAPPDATA"] = tools["cache"]
    if tools.get("python"):
        env["PATH"] = os.path.dirname(tools["python"]) + os.pathsep + env.get("PATH", "")
    env["PYTHONIOENCODING"], env["PYTHONUNBUFFERED"] = "utf-8", "1"
    env["TAKEEDITOR_WINDOW"], env["TAKEEDITOR_NO_DECIDE"] = "1", "1"
    if tools.get("ffmpeg") and os.path.isfile(tools["ffmpeg"]): env["TAKEEDITOR_FFMPEG"] = tools["ffmpeg"]
    else: env.pop("TAKEEDITOR_FFMPEG", None)          # set to a missing file it stops the run (render_common.py)
    ff = env.get("TAKEEDITOR_FFMPEG", "")             # its folder is on no path, so the ffprobe beside it is named too
    probe = os.path.join(os.path.dirname(ff), "ffprobe" + os.path.splitext(ff)[1])
    if ff and os.path.isfile(probe): env["TAKEEDITOR_FFPROBE"] = probe
    else: env.pop("TAKEEDITOR_FFPROBE", None)
    if job.get("kind") in AI_KINDS and ai.get("relay_token"):
        env["OPENAI_API_KEY"] = ai["relay_token"]     # the job's relay word, not a key: the relay checks it
    return env


def _input_kind(fd=0):
    """"pipe", "terminal" or "other" (the null device, a file, or no input at all)."""
    try:
        if os.isatty(fd): return "terminal"
        mode = os.fstat(fd).st_mode
        if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode): return "pipe"
        if sys.platform == "win32":
            import ctypes
            import msvcrt
            k = ctypes.WinDLL("kernel32")
            k.GetFileType.argtypes = [ctypes.c_void_p]
            if k.GetFileType(msvcrt.get_osfhandle(fd)) == 3: return "pipe"       # FILE_TYPE_PIPE
    except (OSError, ValueError):
        pass
    return "other"


class Host:
    """Runs one job. It is also the `io` the adapter talks to (adapters/base.py)."""

    def __init__(self, job, job_dir, out=None, alive_every=None, eta_every=None):
        self.job, self.job_dir = job, job_dir
        self.out = out if out is not None else sys.stdout.buffer
        self.alive_every = alive_every or float(os.environ.get("STUDIO_JOBS_ALIVE_EVERY") or ALIVE_EVERY)
        self.eta_every = eta_every or float(os.environ.get("STUDIO_JOBS_ETA_EVERY") or ETA_EVERY)
        self.lock, self.stop, self.gone = threading.Lock(), threading.Event(), False
        self.answers, self.asked, self.tree, self.final = {}, 0, None, None
        self.token = (job.get("ai") or {}).get("relay_token") or None
        self.env = engine_env(job)
        self.clock = timings.Clock(job.get("kind") or "")
        if job.get("kind") == "make_video" and job.get("project") and job.get("params", {}).get("look") not in (None, "none"):
            steps = self.clock.history.setdefault("steps", {})
            if "make_video/grade" not in steps:
                grade = timings.previous_grade(job)
                if grade:
                    steps["make_video/grade"] = {"per_minute": grade, "runs": 1}
        self.engine_log = os.path.join(job_dir, "engine.log")

    # ---------------------------------------------------------------- lines out
    def emit(self, line):
        """One protocol line to the runner. After the final line nothing more is written."""
        if self.token: line = line.replace(self.token, HIDDEN)
        line = protocol.clip(protocol.one_line(line))
        with self.lock:
            if self.final or self.gone: return
            word = line.split(" ", 1)[0]
            if word in protocol.FINAL: self.final = word
            try:
                self.out.write(line.encode("utf-8", "replace") + b"\n")
                self.out.flush()
            except (OSError, ValueError):
                self.gone = True; self.stop.set()             # nobody is reading: the window is gone

    def _log(self, text):
        if self.token: text = text.replace(self.token, HIDDEN)
        try:
            with open(self.engine_log, "a", encoding="utf-8", errors="replace", newline="\n") as f: f.write(text + "\n")
        except OSError:
            pass

    # ---------------------------------------------------------------- the threads
    def _alive_loop(self):
        last_eta = time.time()
        while not self.final and not self.gone:
            time.sleep(self.alive_every)
            self.emit(protocol.alive())
            if time.time() - last_eta >= self.eta_every and self.clock.current is not None:
                last_eta = time.time()
                self.emit(protocol.eta(self.clock.left()))

    def _input_loop(self, fd=0):
        buf = b""
        while True:
            chunk = procs.read_input(fd)
            if not chunk: break                                # the input closed: the window is gone
            *lines, buf = (buf + chunk).split(b"\n")
            for raw in lines:
                line = protocol.parse_command(raw.decode("utf-8", "replace"))
                if line.word == protocol.CANCEL: self.stop.set()
                elif line.word == protocol.ANSWER and line.ok: self.answers[line.ask_id] = line.value
        self.stop.set()

    def _parent_loop(self):
        first = os.getppid()
        while not self.final:
            time.sleep(1.0)
            if os.getppid() != first:                          # Mac and Linux: the parent died and we were handed on
                self.stop.set(); return

    def check(self):
        if self.stop.is_set(): raise Cancelled()

    # ---------------------------------------------------------------- what the adapter calls
    def engine(self, argv, on_line, stdin=False, limit=None, after_stop=False):
        """Run the engine to its end. Every line of both of its output streams goes to engine.log and to
        on_line(text, "out" | "err"). Returns its exit code, or 1 when it was stopped after `limit` seconds.
        after_stop: a short run that puts in order what a stopped job had already made (the runner waits 30 s for a review)."""
        check = (lambda: None) if after_stop else self.check
        check()
        self._log("---- studio: %s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join('"%s"' % a if " " in a else a for a in argv)))
        try:
            tree = procs.Tree(argv, env=self.env, cwd=self.job["project"], stdin=stdin)
        except OSError as e:
            self._log("---- studio: the engine could not be started: %s" % e)
            raise HostFailure(NOT_STARTED)
        self.tree = tree
        self._pids(tree.pid)
        lines = queue.Queue()

        def read(pipe, name):
            try:
                for raw in iter(pipe.readline, b""): lines.put((name, raw))
            except (OSError, ValueError):
                pass
            lines.put(None)

        for pipe, name in ((tree.stdout, "out"), (tree.stderr, "err")):
            threading.Thread(target=read, args=(pipe, name), daemon=True).start()
        open_streams, ended_at, started = 2, None, time.monotonic()
        try:
            while open_streams:
                check()
                if limit and time.monotonic() - started > limit:
                    self._log("---- studio: stopped, no end after %d seconds" % limit)
                    return 1
                try: item = lines.get(timeout=0.1)
                except queue.Empty:
                    if tree.poll() is not None:               # ended, but something it started still holds its output
                        ended_at = ended_at or time.time()
                        if time.time() - ended_at > 2.0: break
                    continue
                if item is None:
                    open_streams -= 1; continue
                name, raw = item
                text = raw.decode("utf-8", "replace").rstrip("\r\n")
                self._log(text)
                on_line(text, name)
            code = tree.wait(30)
            if code is None: code = 1
            self._log("---- studio: the engine ended with exit code %d" % code)
            return code
        finally:
            tree.kill(wait=5.0)                               # the engine and every process under it, in every case
            tree.close()
            self.tree = None
            self._pids(None)

    def engine_write(self, text):
        """To the running engine's input: the answer to a question it asked on its own output."""
        tree = self.tree
        if not tree or not tree.stdin: return
        try:
            tree.stdin.write(text.encode("utf-8")); tree.stdin.flush()
        except (OSError, ValueError):
            pass

    def ask(self, question):
        """ASK, then wait for ANSWER. A stopped job, or a closed window, never answers: Cancelled is raised."""
        self.check()
        self.asked += 1
        ask_id = "q%d" % self.asked
        self.emit(protocol.ask(ask_id, question))
        while ask_id not in self.answers:
            self.check()
            time.sleep(0.02)
        value = self.answers.pop(ask_id)
        if question.get("kind") in ("send", "confirm"): return "yes" if value == "yes" else "no"
        return value

    def chat(self, text):
        """The text to the person's AI through the relay; the reply's text back. The relay refuses unless the
        person said yes to this job (CONTRACT_settings_providers.md section 4)."""
        ai = self.job.get("ai") or {}
        if not ai.get("relay_url"): raise RelayError("no AI is chosen, so nothing was sent")
        body = json.dumps({"model": ai.get("model") or "default",
                           "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}]}).encode("utf-8")
        request = urllib.request.Request(ai["relay_url"].rstrip("/") + "/v1/chat/completions", data=body, method="POST",
                                         headers={"Content-Type": "application/json", "Authorization": "Bearer %s" % (self.token or "")})
        box = {}

        def post():
            try:
                # the relay is on this computer: a proxy set for the internet must not get to see it
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=RELAY_SECONDS) as r:
                    box["reply"] = json.loads(r.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                try: box["error"] = str(json.loads(e.read().decode("utf-8", "replace"))["error"]["message"])
                except Exception: box["error"] = "your AI could not be reached (the app's relay answered %d)" % e.code
            except Exception as e:
                box["error"] = "your AI could not be reached (%s)" % type(e).__name__

        worker = threading.Thread(target=post, daemon=True)
        worker.start()
        while worker.is_alive():
            self.check()
            worker.join(0.05)
        if "error" in box: raise RelayError(protocol.one_line(box["error"])[:400])
        try:
            content = box["reply"]["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RelayError("your AI gave an answer that could not be read")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        return str(content or "")

    def step_started(self, key, later):
        self.clock.start(key, later)
        self.emit(protocol.eta(self.clock.left()))

    def length(self, seconds):
        self.clock.set_minutes(seconds / 60.0)

    def frame_progress(self, done, total):
        self.clock.progress(done, total)
        self.emit(protocol.eta(self.clock.left()))

    # ---------------------------------------------------------------- the job
    def _pids(self, engine_pid):
        try:
            with open(os.path.join(self.job_dir, "pids.json"), "w", encoding="utf-8") as f:
                json.dump({"host": os.getpid(), "engine": engine_pid}, f)
        except OSError:
            pass

    def _mark_stopped(self, adapter):
        when = time.strftime("%Y-%m-%d %H:%M")
        for folder in (adapter.build_folders() if adapter else []):
            try:
                with open(os.path.join(folder, "CANCELLED.txt"), "w", encoding="utf-8") as f:
                    f.write("This folder was being made when the job was stopped (%s). It is not finished.\nJob: %s\n" % (when, self.job.get("id", "")))
            except OSError:
                pass

    def run(self, read_input=True):
        """-> the exit code."""
        self.emit(protocol.hello(self.job.get("id", "job")))
        threading.Thread(target=self._alive_loop, daemon=True).start()
        kind = _input_kind() if read_input else "other"
        if kind != "other": threading.Thread(target=self._input_loop, daemon=True).start()
        if sys.platform != "win32": threading.Thread(target=self._parent_loop, daemon=True).start()
        adapter = None
        try:
            adapter = make(self.job, self)
            adapter.run()
            if not self.final: self.emit(protocol.failed(protocol.NO_RESULT))
            elif self.final == protocol.DONE: self.clock.record()
        except Cancelled:
            self._mark_stopped(adapter)
            self.emit(protocol.cancelled())
        except HostFailure as e:
            self.emit(protocol.artifact("log", "jobs/%s/engine.log" % self.job.get("id", "job")))
            self.emit(protocol.failed(str(e)))
        except Exception:
            self._log("---- studio: the host stopped on a fault of its own\n" + traceback.format_exc())
            self.emit(protocol.artifact("log", "jobs/%s/engine.log" % self.job.get("id", "job")))
            self.emit(protocol.failed(APP_FAULT))
        return protocol.EXIT_CODE.get(self.final, 2 if self.gone else 1)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1: sys.exit("Give one file: python -m studio.jobs.host <project>/jobs/<job id>/job.json")
    path = os.path.abspath(argv[0])
    try:
        with open(path, "r", encoding="utf-8-sig") as f: job = json.load(f)
        if not isinstance(job, dict) or not job.get("kind") or not job.get("project"): raise ValueError("it names no kind or no project")
        if job.get("protocol", protocol.VERSION) != protocol.VERSION: raise ValueError("it is for protocol %r, this host speaks %d" % (job.get("protocol"), protocol.VERSION))
    except (OSError, ValueError) as e:
        sys.stdout.write(protocol.failed("The job could not be read (%s)." % protocol.one_line(str(e))[:200]) + "\n")
        sys.stdout.flush()
        os._exit(1)
    code = Host(job, os.path.dirname(path)).run()
    try: sys.stdout.flush()
    except (OSError, ValueError): pass
    os._exit(code)                                            # the input thread may be waiting in a read: do not wait for it


if __name__ == "__main__":
    main()
