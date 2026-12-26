"""The job protocol, version 1: every line, written and read. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_jobs.md sections 2 and 3. Plain Python, no Qt, so the host, the runner and the tests share it.

    protocol.step(2, 6, "Planning the cuts")          -> "STEP 2/6 Planning the cuts"
    protocol.parse("STEP 2/6 Planning the cuts")      -> Line(word="STEP", n=2, total=6, text="Planning the cuts")
    protocol.parse("NEWWORD something")               -> Line(word="NEWWORD", known=False)   (ignored, logged)
    protocol.parse_command("ANSWER q1 yes")           -> Line(word="ANSWER", ask_id="q1", value="yes")

Rules kept here:
  - one line each: a line break inside a text becomes a space
  - 8,000 characters at most: a longer line is cut (a RESULT is made smaller first, so it stays JSON)
  - a first word that is not known is not an error: parse() says known=False and the caller logs it
  - a known word with a body that cannot be read (STEP with no numbers) says ok=False; it is logged and skipped
"""
import json
import re

VERSION = 1
MAX = 8000

HELLO, STEP, SUB, ETA, NOTE, ASK, ARTIFACT, RESULT, ALIVE, DONE, FAILED, CANCELLED = (
    "HELLO", "STEP", "SUB", "ETA", "NOTE", "ASK", "ARTIFACT", "RESULT", "ALIVE", "DONE", "FAILED", "CANCELLED")
ANSWER, CANCEL = "ANSWER", "CANCEL"
HOST_WORDS = (HELLO, STEP, SUB, ETA, NOTE, ASK, ARTIFACT, RESULT, ALIVE, DONE, FAILED, CANCELLED)
RUNNER_WORDS = (ANSWER, CANCEL)
FINAL = (DONE, FAILED, CANCELLED)
EXIT_CODE = {DONE: 0, FAILED: 1, CANCELLED: 2}
LEVELS = ("info", "warn")
ROLES = ("video_16x9", "video_9x16", "captions", "check_report", "check_sheet", "review_notes", "credits", "log")
NO_RESULT = "the job stopped without a result"

_FRACTION = re.compile(r"(\d+)/(\d+)$")
_ID = re.compile(r"[A-Za-z0-9_.-]+$")


class Line:
    """One parsed line. `word` is the first word; the other fields depend on it. `known` is False for a first
    word this version does not know; `ok` is False when a known word's body could not be read."""

    def __init__(self, word, raw="", known=True, ok=True, **fields):
        self.word, self.raw, self.known, self.ok = word, raw, known, ok
        self.fields = fields
        for k, v in fields.items(): setattr(self, k, v)

    def __repr__(self):
        return "Line(%s%s%s)" % (self.word, "".join(", %s=%r" % kv for kv in self.fields.items()),
                                 "" if self.known and self.ok else ", known=%s, ok=%s" % (self.known, self.ok))

    def __eq__(self, other):
        return isinstance(other, Line) and (self.word, self.fields, self.known, self.ok) == (other.word, other.fields, other.known, other.ok)


# ---------------------------------------------------------------- writing
def one_line(text):
    """Any text -> one line: line breaks and tabs become spaces, the ends are trimmed."""
    return re.sub(r"[\r\n\t\v\f\x00]+", " ", str(text)).strip()


def clip(line):
    """The 8,000 character limit. The cut is plain: no mark is added, the line stays a valid line of its kind
    (a RESULT or an ASK must be made to fit before it comes here: see result())."""
    return line if len(line) <= MAX else line[:MAX]


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def hello(job_id): return "HELLO %d %s" % (VERSION, job_id)
def step(n, total, text): return clip("STEP %d/%d %s" % (n, total, one_line(text)))
def sub(n, total, text): return clip("SUB %d/%d %s" % (n, total, one_line(text)))
def eta(seconds): return "ETA %d" % (-1 if seconds is None or seconds < 0 else round(seconds))
def alive(): return ALIVE
def done(): return DONE
def cancelled(): return CANCELLED
def failed(reason): return clip("FAILED %s" % (one_line(reason) or "the job could not finish"))
def cancel(): return CANCEL


def note(level, text):
    if level not in LEVELS: raise ValueError("a NOTE is info or warn, not %r" % (level,))
    return clip("NOTE %s %s" % (level, one_line(text)))


def artifact(role, path):
    """`path` is relative to the project folder, with forward slashes (amendment 2, point 6)."""
    return clip("ARTIFACT %s %s" % (role, one_line(path).replace("\\", "/")))


def ask(ask_id, question):
    if not _ID.match(ask_id): raise ValueError("an ASK id is letters, digits, _ . or -: %r" % (ask_id,))
    line = "ASK %s %s" % (ask_id, _json(question))
    if len(line) > MAX:                                   # a question is short by nature; cut the lists, keep it JSON
        q = dict(question)
        for key in ("what", "not_sent", "also", "options"):
            while len("ASK %s %s" % (ask_id, _json(q))) > MAX and isinstance(q.get(key), list) and len(q[key]) > 1:
                q[key] = q[key][:-1]
        line = "ASK %s %s" % (ask_id, _json(q))
        if len(line) > MAX: raise ValueError("the question is too long for one line")
    return line


def result(data):
    """RESULT <one line of JSON>. Too long for one line: the longest lists lose their last items until it fits,
    and "cut_short": true is added, so what arrives is always whole JSON."""
    line = "RESULT " + _json(data)
    if len(line) <= MAX: return line
    data = json.loads(_json(data))
    data["cut_short"] = True

    def lists(node, found):
        if isinstance(node, dict):
            for v in node.values(): lists(v, found)
        elif isinstance(node, list):
            found.append(node)
            for v in node: lists(v, found)
        return found

    while len("RESULT " + _json(data)) > MAX:
        longest = max(lists(data, []), key=lambda x: len(_json(x)), default=None)
        if not longest: break
        longest.pop()
    line = "RESULT " + _json(data)
    if len(line) > MAX: line = "RESULT " + _json({"cut_short": True})
    return line


def answer(ask_id, value): return clip("ANSWER %s %s" % (ask_id, one_line(value)))


# ---------------------------------------------------------------- reading
def _first(text):
    word, _, rest = text.partition(" ")
    return word, rest


def parse(text):
    """One line from the host -> Line. Never raises."""
    raw = text.rstrip("\r\n")
    if len(raw) > MAX: raw = raw[:MAX]
    word, rest = _first(raw)
    if word not in HOST_WORDS: return Line(word, raw, known=False)
    bad = Line(word, raw, ok=False)
    try:
        if word == HELLO:
            version, job_id = _first(rest)
            return Line(word, raw, version=int(version), job_id=job_id.strip())
        if word in (STEP, SUB):
            frac, body = _first(rest)
            m = _FRACTION.match(frac)
            if not m: return bad
            return Line(word, raw, n=int(m.group(1)), total=int(m.group(2)), text=body)
        if word == ETA: return Line(word, raw, seconds=int(rest.strip()))
        if word == NOTE:
            level, body = _first(rest)
            if level not in LEVELS: return bad
            return Line(word, raw, level=level, text=body)
        if word == ASK:
            ask_id, body = _first(rest)
            question = json.loads(body)
            if not ask_id or not isinstance(question, dict): return bad
            return Line(word, raw, ask_id=ask_id, question=question)
        if word == ARTIFACT:
            role, path = _first(rest)
            if not role or not path.strip(): return bad
            return Line(word, raw, role=role, path=path.strip())
        if word == RESULT:
            data = json.loads(rest)
            if not isinstance(data, dict): return bad
            return Line(word, raw, data=data)
        if word == FAILED: return Line(word, raw, reason=rest.strip())
        if word in (ALIVE, DONE, CANCELLED): return Line(word, raw) if not rest.strip() else bad
    except (ValueError, TypeError):
        return bad
    return bad


def parse_command(text):
    """One line from the runner (the host's standard input) -> Line. Never raises."""
    raw = text.rstrip("\r\n")
    if len(raw) > MAX: raw = raw[:MAX]
    word, rest = _first(raw)
    if word not in RUNNER_WORDS: return Line(word, raw, known=False)
    if word == CANCEL: return Line(word, raw)
    ask_id, value = _first(rest)
    if not ask_id: return Line(word, raw, ok=False)
    return Line(word, raw, ask_id=ask_id, value=value.strip())
