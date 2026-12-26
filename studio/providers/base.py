"""The shapes every AI provider shares. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 3, with AMENDMENTS.md. The names, fields and defaults are the same as
studio/core/fakes/fake_providers.py, so a room swaps one import.
"""
import os
import subprocess
import time
from dataclasses import dataclass, field

READY, NEEDS_KEY, NEEDS_SIGN_IN, NOT_INSTALLED, CANNOT_REACH = "ready", "needs_key", "needs_sign_in", "not_installed", "cannot_reach"
BILLINGS = ("none", "plan", "free", "pay_as_you_go")
STATES = (READY, NEEDS_KEY, NEEDS_SIGN_IN, NOT_INSTALLED, CANNOT_REACH)
GROUP_HERE, GROUP_NONE, GROUP_ADVANCED = "on_this_computer", "none", "advanced"
SPENDING_WARNING = ("A key is billed by use, and the cost can grow fast. Set a spending limit with your AI "
                    "company before you paste a key here.")       # placeholder wording: stream A and the designer
TEST_JOB, TEST_TEXT = "test", "Reply with the word ready."
SMALL_PICTURE, FULL_FRAME, SHEET_WIDTH = 1300, 2100, 1100      # the engines' own rule (review_run.py, review_packet.py)
LONGEST_WAIT = 900                                             # seconds for one request: the engines' own limit


@dataclass
class Status:
    state: str
    sentence: str
    next_step: str = ""


@dataclass
class Model:
    id: str
    label: str
    takes_pictures: bool = True


@dataclass
class Request:
    job_id: str
    purpose: str                 # "review:colorist", "broll", "music", "test"
    model: str = ""
    text: str = ""
    pictures: list = field(default_factory=list)     # JPEG bytes
    most_output_tokens: int = 4000


@dataclass
class Reply:
    ok: bool
    text: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    model_used: str = ""
    seconds: float = 0.0
    stop: str = "end"            # "end" | "length" | "refused" | "error" | "plan_limit"
    error: str = ""              # one plain sentence


@dataclass(frozen=True)
class Choice:
    id: str
    name: str
    group: str
    billing: str
    installed: bool | None
    signed_in: bool | None
    needs_key: bool
    has_key: bool
    state: str
    sentence: str
    next_step: str
    cost_line: str
    chosen: bool


@dataclass(frozen=True)
class Estimate:
    billing: str
    tokens_in: int
    most_tokens_out: int
    words: int
    pictures: int
    size_line: str
    usd_low: float | None
    usd_high: float | None
    cost_line: str
    basis: str


@dataclass(frozen=True)
class CheckResult:
    provider: str
    ok: bool
    sentence: str
    next_step: str
    seconds: float


@dataclass(frozen=True)
class AiForJob:
    provider: str
    relay_url: str | None
    relay_token: str | None
    model: str | None


class NoConsent(Exception):
    """complete() was called for a job that holds no yes (CONTRACT_settings_providers.md section 6, rule 3)."""


SENTENCE = {
    READY: "%s is ready.",
    NEEDS_KEY: "%s needs a key.",
    NEEDS_SIGN_IN: "%s is installed but not signed in.",
    NOT_INSTALLED: "%s is not on this computer.",
    CANNOT_REACH: "%s cannot be reached right now.",
}
NEXT = {READY: "", NEEDS_KEY: "Paste a key under Advanced.", NEEDS_SIGN_IN: "Open it and sign in, then check again.",
        NOT_INSTALLED: "Install it and sign in, then check again.", CANNOT_REACH: "Check the internet connection, then check again."}


def is_local(base_url):
    """An address on this computer: nothing leaves it, no key is needed (section 2)."""
    from urllib.parse import urlsplit
    try:
        url = urlsplit(base_url or "")
        return (url.scheme in ("http", "https") and url.hostname in ("localhost", "127.0.0.1", "::1")
                and not url.username and not url.password and not url.query and not url.fragment)
    except (ValueError, AttributeError, TypeError):
        return False


def jpeg_width(data):
    """The width of a JPEG in pixels, read from its header, or 0 when it cannot be told."""
    try:
        i, n = 2, len(data)
        if data[:2] != b"\xff\xd8": return 0
        while i + 9 < n:
            if data[i] != 0xFF: return 0
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7: i += 2; continue
            size = int.from_bytes(data[i + 2:i + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(data[i + 7:i + 9], "big")
            i += 2 + size
    except Exception:
        pass
    return 0


def count_tokens(req):
    """The contract's rule (section 5): the text's characters divided by 4, plus 1,300 for each small sheet
    picture and 2,100 for each full-size frame. A picture wider than a sheet (1,100 px) counts as a frame."""
    pics = sum(FULL_FRAME if jpeg_width(p) > SHEET_WIDTH else SMALL_PICTURE for p in req.pictures)
    return len(req.text) // 4 + pics


def stopped(cancel):
    """True when the caller asked to stop. `cancel` is None, a function, or a threading.Event."""
    if cancel is None: return False
    if callable(cancel): return bool(cancel())
    return bool(getattr(cancel, "is_set", lambda: False)())


def run_program(cmd, text, cwd, env, cancel=None, timeout=LONGEST_WAIT):
    """Run a program with `text` on its input and no window. Returns (exit code, output, errors, why).
    `why` is "" or a plain sentence (stopped, no answer in time, could not be started)."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd,
                             env=env, creationflags=flags)
    except OSError as e:
        return -1, "", "", "The program could not be started (%s)." % type(e).__name__
    import threading
    got = {}

    def talk():
        try:
            out, err = p.communicate((text or "").encode("utf-8"))
            got["out"], got["err"] = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
        except Exception:
            got.setdefault("out", ""); got.setdefault("err", "")

    t = threading.Thread(target=talk, daemon=True)
    t.start()
    end, why = time.time() + timeout, ""
    while t.is_alive():
        t.join(0.1)
        if stopped(cancel): why = "Stopped."
        elif time.time() > end: why = "No answer in %d minutes." % (timeout // 60)
        if why:
            try: p.kill()
            except OSError: pass
            t.join(5)
            break
    return (p.returncode if p.returncode is not None else -1), got.get("out", ""), got.get("err", ""), why


class Provider:
    """One AI. The five calls of the contract: status, models, estimate, complete, test."""
    id, name, group, needs_key = "", "", GROUP_ADVANCED, False
    basis = "price not known"
    model_list = ()
    to = ""                                           # who it goes to, for ai_use.json and the question

    def __init__(self, api):
        self._api = api

    # -- the five calls ------------------------------------------------------------------------------------
    def status(self):
        return Status(READY, SENTENCE[READY] % self.name)

    def models(self):
        return [Model(*m) for m in self.model_list]

    def estimate(self, req):
        from . import cost
        return cost.estimate(self, req)

    def _check_before_send(self, cancel):
        return self.status()

    def complete(self, req, cancel=None):
        """The one call that sends. Refuses unless the consent gate holds a yes for req.job_id."""
        if not self._api.consent.holds(req.job_id):
            raise NoConsent("nothing is sent without a yes for this job (%s)" % req.job_id)
        st = self._check_before_send(cancel)
        if st.state != READY:
            return Reply(False, stop="error", error=st.sentence, model_used=req.model)
        if stopped(cancel):
            return Reply(False, stop="error", error="Stopped before anything was sent.", model_used=req.model)
        t0 = time.time()
        try:
            reply = self._api.monthly.send(self, req, cancel) if self.needs_key else self._send(req, cancel)
        except NoConsent:
            raise
        except Exception as e:                        # a fault in our own code must not look like an answer
            from studio.core import log
            log.get("providers").error("%s: a fault while sending (%s)", self.id, type(e).__name__)
            reply = Reply(False, stop="error", error="The Studio hit a fault while talking to %s. Nothing more was sent." % self.name)
        reply.seconds = round(time.time() - t0, 2)
        if not reply.model_used: reply.model_used = req.model
        return reply

    def test(self):
        """"Check my AI": one tiny fixed request. It needs its own yes (consent.allow("test")), used once."""
        try:
            return self.complete(Request(job_id=TEST_JOB, purpose="test", model=self._api.settings.get("ai.model") or "",
                                         text=TEST_TEXT, most_output_tokens=200))
        finally:
            self._api.consent.end(TEST_JOB)

    # -- for the classes -----------------------------------------------------------------------------------
    def _send(self, req, cancel):
        raise NotImplementedError

    def model_for(self, req_model):
        """The name the service wants for the model the person chose."""
        return req_model or self._api.settings.get("ai.model") or (self.model_list[0][0] if self.model_list else "")

    def is_free_here(self):
        """True when the request never leaves this computer and costs nothing."""
        return False

    def to_whom(self):
        """Who the request goes to, in words for the question and for ai_use.json."""
        return self.to

    def host(self):
        """The service's host name, for the price list. Empty when there is none."""
        return ""
