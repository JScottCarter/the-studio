"""What every adapter shares. SPDX-License-Identifier: GPL-3.0-or-later

An adapter knows one engine: its flags and its printed lines (CONTRACT_jobs.md section 9). It runs inside the
job host and talks to it through a small object, `io`:

    io.emit(line)                          one protocol line out (the host adds HELLO, ALIVE and ETA itself)
    io.env                                 the environment the engine gets
    io.engine(argv, on_line, stdin=False)  run the engine; on_line(text, stream) for every line of both of its
                                           output streams ("out" or "err"); returns the exit code
    io.engine_write(text)                  to the running engine's input (the answer to its own question)
    io.ask(question)                       ASK, wait for ANSWER, return the value ("yes", "no", an option id)
    io.chat(text)                          the text through the relay to the person's AI; returns the reply
    io.step_started(key, later)            for the ETA clock
    io.length(seconds)                     the length of the video, when the engine says it
    io.cancelled                           Cancelled is raised from any of these when the person stops the job

The host gives the real `io` (host.py). The tests give one that replays a recording (replay.py). An adapter
never starts a process, never opens a window, and never prints: it only calls `io`.
"""
import json
import os
import re

from .. import protocol

WIDE, TALL = "16x9", "9x16"
AI_KINDS = ("review", "broll_find", "music_find")
NOT_SENT = ["the video", "the sound"]
# advice that belonged to the Take Editor's own windows and means nothing in the app: a refusal is cut before it
OLD_ADVICE = (" Drag the take's .mp4", " Give one with --look", " It should be in the Blender folder",
              " A take is an .mp4", " Save the look again", " For the options, add --help", " Give the finished video",
              " It is <take>_edit.json", " Set TELEPROMPTER_BLENDER", " Open the b-roll list", " Open the music list",
              " Make it with: music_find.py", " Each track needs a note beside it: see READ ME.txt",
              " Run the review first (Review Edit.bat)", " Give another name with --out", " Mend it, or leave --plan out")


class Cancelled(Exception):
    """The person stopped the job, or the window is gone."""


class RelayError(Exception):
    """The AI could not be reached or refused. The text is one plain sentence."""


def slashes(path):
    return path.replace("\\", "/")


def relative(project, path):
    """A path the engine printed -> the form ARTIFACT carries: relative to the project, forward slashes.
    A path outside the project comes back whole (the runner refuses it)."""
    a, b = slashes(path.strip()).rstrip("/"), slashes(project).rstrip("/")
    if a.lower() == b.lower(): return "."
    if a.lower().startswith(b.lower() + "/"): return a[len(b) + 1:]
    return a


def absolute(project, path):
    """A path from job.json params (relative to the project, or already whole) -> a whole path on this system."""
    if not path: return path
    if os.path.isabs(path) or re.match(r"^[A-Za-z]:[\\/]", path): return os.path.normpath(path)
    return os.path.normpath(os.path.join(project, *slashes(path).split("/")))


def base_name(path):
    return slashes(path).rstrip("/").rsplit("/", 1)[-1]


def shape_of(name):
    """Which shape a video's file name says."""
    return TALL if "_9x16" in name else WIDE


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f: return json.load(f)
    except (OSError, ValueError):
        return None


def capital(text):
    text = protocol.one_line(text)
    return text[:1].upper() + text[1:]


def sentence(text, cut=OLD_ADVICE):
    """An engine's refusal -> one plain sentence for FAILED: its label and the old windows' advice taken off."""
    text = protocol.one_line(text)
    text = re.sub(r"^(EXPORT|REVIEW|BROLL|MUSIC|QA|LOOK|PACKET) ", "", text)
    for marker in cut:
        i = text.find(marker)
        if i > 0: text = text[:i]
    return capital(text.strip())


def make_options(params, project):
    """The make_edit.py options a job's params stand for (CONTRACT_jobs.md 9.1), without --out and --shapes."""
    p, out = params, []
    source = p.get("source") or "teleprompter"
    out += ["--source", source if source in ("teleprompter", "outside") else "teleprompter"]
    look = p.get("look") or "none"
    if look == "none": out += ["--no-grade"]
    elif look.lower().startswith("style:"): out += ["--look", look]
    else:
        file = absolute(project, look)
        out += ["--look", file if os.path.isfile(file) else look]
    if p.get("noisy_room"): out += ["--deep-clean"]
    cut = ",".join(p["cuts"]) if p.get("cuts") else p.get("cut")
    if cut:
        if not isinstance(cut, str): cut = ",".join("%s-%s" % (a, b) for a, b in cut)
        out += ["--cut", cut]
    for pick in p.get("pickups") or p.get("pickup") or []:
        span, sep, file = pick.partition("=")
        out += ["--pickup", span + sep + absolute(project, file) if sep else pick]
    if p.get("voice"): out += ["--voice", absolute(project, p["voice"])]
    if p.get("pauses"): out += ["--pauses", p["pauses"]]
    if p.get("one_size"): out += ["--one-size"]
    return out


def send_question(ai, what, most_tokens, also=None, not_sent=None):
    """The `send` question of CONTRACT_jobs.md section 4, from the job's "ai" and the engine's own figures."""
    name = ai.get("name") or {"claude_code": "Claude, through your Claude Code sign-in", "codex": "Codex, through your Codex sign-in",
                              "anthropic": "Claude, with your key", "gemini": "Gemini, with your key",
                              "openai_compat": "the AI service you set up"}.get(ai.get("provider"), "your AI")
    q = {"kind": "send", "title": "Send this to your AI?", "to": name, "what": list(what),
         "not_sent": list(not_sent or NOT_SENT), "most_tokens": most_tokens,
         "most_cost_usd": ai.get("most_cost_usd"), "cost_basis": ai.get("cost_basis") or "your AI plan or bill counts these",
         "default": "no"}
    if also: q["also"] = list(also)
    models = models_words(ai.get("reviewer_models"))
    if models: q["models"] = models
    return q


def reviewer_words(reviewer):
    """A reviewer's name as a person reads it. The engine calls the last one "qa"."""
    return "final checker" if reviewer == "qa" else reviewer


def models_words(names):
    """{"colorist": "Opus", "qa": "Sonnet"} -> "Opus: colorist. Sonnet: final checker." One model for all is only its name."""
    by = {}
    for reviewer, model in (names or {}).items(): by.setdefault(model, []).append(reviewer_words(reviewer))
    if len(by) < 2: return "".join(by)
    return " ".join("%s: %s." % (model, ", ".join(who)) for model, who in by.items())


def no_answer_reason(text):
    """The reason in the engine's own line for a reviewer that failed, or nothing."""
    m = re.search(r"FAILED: (.*?)\s{2}\S+s, \S+ tokens in", text)
    return re.sub(r"^the service answered \d+: ", "", m.group(1)) if m else ""


def no_answer(reviewer, text, names, own=()):
    """The note for a reviewer that failed: its model, and the reason in the engine's own line when there is one."""
    model = (names or {}).get(reviewer)
    why = no_answer_reason(text)
    return "the %s gave no usable answer%s%s%s" % (reviewer_words(reviewer), " with %s" % model if model else "",
                                                 ", using your own prompt" if reviewer in own else "", ": " + why if why else "")


class Adapter:
    kind = ""
    script = ""
    prompts_file = ""            # the person's own prompts for the experts, for a review

    def __init__(self, job, io):
        self.job, self.io = job, io
        self.params = dict(job.get("params") or {})
        self.project = job["project"]
        self.tools = dict(job.get("tools") or {})
        self.ai = dict(job.get("ai") or {})
        self.plan, self.started, self.current = [], [], None
        self.warnings, self._said = [], set()
        self.outcome, self.lines = None, []          # lines: everything the engine printed last, for a failure
        self._strip = [slashes(x).rstrip("/") + "/" for x in (self.project, self.tools.get("depth"), self.tools.get("cache")) if x]

    # ---- what the host asks
    def run(self):
        raise NotImplementedError

    def build_folders(self):
        """Folders this job is making that are not finished if it is stopped (CANCELLED.txt goes in each)."""
        out = self.params.get("out")
        folder = absolute(self.project, out) if out else None
        return [folder] if folder and os.path.isdir(folder) else []

    # ---- paths
    def rel(self, path): return relative(self.project, path)
    def abs(self, path): return absolute(self.project, path)
    def engine_log(self): return "jobs/%s/engine.log" % self.job.get("id", "job")

    def py(self, script, *args):
        """The command line of section 9: "PY" -u "E/<script>" ..."""
        python = self.tools.get("python") or "python"
        engine = os.path.join(self.tools.get("engines") or "", script)
        argv = [python, "-u"]
        if script == "review_run.py" and os.path.isfile(engine):
            argv.append(os.path.join(os.path.dirname(os.path.dirname(__file__)), "studio_review.py"))
            if self.prompts_file: argv += ["--prompts", self.prompts_file]
        return argv + [engine] + [str(a) for a in args]

    def plain(self, text):
        """An engine's own words, with this computer's folders taken out: a person reads this."""
        text = text.strip()
        m = re.match(r"^(wrote|reusing|rendered) (.+)$", text)
        if m: return "%s %s" % (m.group(1), base_name(m.group(2)))
        for prefix in self._strip:
            for variant in (prefix, prefix.replace("/", "\\")):
                i = text.lower().find(variant.lower())
                while i >= 0:
                    text = text[:i] + text[i + len(variant):]
                    i = text.lower().find(variant.lower())
        return text

    # ---- protocol lines
    def step(self, key, text, drop_skipped=True):
        """A step starts. Counted once each; n is how many have started, total how many are planned."""
        if key == self.current: return
        if key not in self.plan:
            at = self.plan.index(self.current) + 1 if self.current in self.plan else len(self.plan)
            self.plan.insert(at, key)
        if key not in self.started:
            if drop_skipped:                                     # steps planned before this one that never ran
                at = self.plan.index(key)
                self.plan = [k for i, k in enumerate(self.plan) if i >= at or k in self.started]
            self.started.append(key)
        self.current = key
        self.io.emit(protocol.step(len(self.started), len(self.plan), text))
        self.io.step_started(key, [k for k in self.plan if k not in self.started])

    def sub(self, text, n=0, total=0):
        self.io.emit(protocol.sub(n, total, text))

    def note(self, level, text, once=False):
        text = protocol.one_line(text)
        if not text: return
        if once and (level, text) in self._said: return
        self._said.add((level, text))
        if level == "warn" and text not in self.warnings: self.warnings.append(text)
        self.io.emit(protocol.note(level, text))

    def artifact(self, role, path):
        self.io.emit(protocol.artifact(role, self.rel(path)))

    def done(self, result):
        self.io.emit(protocol.result(result))
        self.io.emit(protocol.done())
        self.outcome = "done"

    def failed(self, reason):
        self.io.emit(protocol.failed(reason))
        self.outcome = "failed"

    # ---- the engine
    def keep(self, text):
        """Remember the last lines the engine printed: its refusal is among them when it stops."""
        if text.strip(): self.lines = (self.lines + [text])[-40:]

    def last_sentence(self, label=None):
        """The engine's last line that reads as a sentence (with `label` in front, when one is given)."""
        for text in reversed(self.lines):
            t = text.strip()
            if label and not t.startswith(label + " "): continue
            if t.startswith(("Traceback", "File ", "^")) or re.match(r"^\w+(Error|Exception|Warning)\b", t): continue
            return t
        return ""

    def fault(self, doing="working"):
        """The words for an engine that stopped on a fault of its own (a Python error, or nothing said)."""
        return "The editor stopped on a fault of its own while %s. The details are in the log." % doing

    def crashed(self):
        return any(t.strip().startswith("Traceback") for t in self.lines)
