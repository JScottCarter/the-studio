"""What the rooms and the job runner import for AI. SPDX-License-Identifier: GPL-3.0-or-later

Rooms receive immutable choices. Provider objects and the synchronous compatibility
methods are for the relay and internal callers.
"""
import secrets
import threading
import time
import urllib.parse

from PySide6.QtCore import QObject, Qt, Signal, Slot

from studio.settings import api as _settings_api
from studio.settings import engine_file
from studio.settings.keys import Keys, MemoryBackend, NoKeychain
from studio.settings.store import DEFAULT_SETTINGS, PLAN_AIS, PROVIDER_IDS, REVIEWERS, Settings

from . import cost
from .base import (CANNOT_REACH, GROUP_ADVANCED, GROUP_HERE, GROUP_NONE, NEEDS_KEY, NEEDS_SIGN_IN, NOT_INSTALLED, READY,
                   SPENDING_WARNING, STATES, BILLINGS, Choice, CheckResult, AiForJob, TEST_TEXT, NEXT, Estimate, Model, NoConsent, Provider, Reply, Request, Status, count_tokens,
                   is_local)
from .consent import Consent
from .env import clean_env
from .kinds import NOT_ON_PLAN, Anthropic, ClaudeCode, Codex, Gemini, Local, NoAI, OpenAICompat
from .relay import Relay, RelayNotNeeded

ORDER = (ClaudeCode, Codex, NoAI, Local, Anthropic, OpenAICompat, Gemini)       # amendment 6


def _host(url):
    try:
        parsed = urllib.parse.urlsplit(url or OpenAICompat.BASE)
        return parsed.scheme, parsed.hostname, parsed.port
    except (ValueError, TypeError, AttributeError):
        return None


class Signals(QObject):
    choices_changed = Signal()
    checked = Signal(object)


class Providers(QObject):
    _found = Signal(int, object)
    _checked = Signal(object, object)

    def __init__(self, settings=None, keys=None, consent=None):
        super().__init__()
        self._signals = Signals(self)
        self._known = {}
        self._app_status = {}
        self._jobs = {}
        self._key_revision = {}
        self._generation = 0
        self._found.connect(self._apply_refresh, Qt.ConnectionType.QueuedConnection)
        self._checked.connect(self._apply_check, Qt.ConnectionType.QueuedConnection)
        if settings is None or isinstance(settings, dict): settings = Settings(start=settings)    # in memory, as the stand-in
        self.settings = settings
        self.monthly = cost.MonthlySpend(settings)
        self.keys = keys if keys is not None else Keys(None)
        self.consent = consent if consent is not None else Consent()
        self._all = {c.id: c(self) for c in ORDER}
        self._address = self.settings.get("ai.base_url") or ""
        self.settings.changed.connect(self._on_change)
        self.keys.changed.connect(self._on_key_change)

    @Slot(str, bool)
    def _on_key_change(self, provider_id, present):
        self._key_revision[provider_id] = self._key_revision.get(provider_id, 0) + 1
        self._known[provider_id] = present
        self._signals.choices_changed.emit()

    def _on_change(self, path, value):
        # A key saved for one address is never sent to another: when the address changes, the key is forgotten.
        if path in ("ai.provider", "ai.base_url"):
            self.consent.clear()
        if path == "ai.base_url":
            if _host(value) != _host(self._address) and self.keys.has("openai_compat"):
                self.keys.forget("openai_compat")
            self._address = value or ""
            self._known.pop("openai_compat", None)
        if path in ("ai.provider", "ai.base_url") and self.provider().id == "local":
            self.refresh()                                # ask the program on this computer which models it has
        if path.startswith("ai."):
            self._signals.choices_changed.emit()

    def get(self, provider_id): return self._all[provider_id]

    def signals(self): return self._signals

    def provider(self, provider_id=None):
        if provider_id is not None: return self.get(provider_id)
        return self._all.get(self.settings.get("ai.provider"), self._all["none"])

    def _choice(self, p):
        installed = signed_in = None
        has_key = False
        if p.group == GROUP_HERE:
            installed, signed_in = self._known.get(p.id, (False, None))
            state = NOT_INSTALLED if not installed else NEEDS_SIGN_IN if signed_in is False else READY
            st = Status(state, {READY: "Found.", NOT_INSTALLED: "Not found on this computer.",
                                NEEDS_SIGN_IN: "Found, but not signed in."}[state], NEXT[state])
            if installed: st = self._app_status.get(p.id, st)
            billing, line = "plan", "Nothing from the Studio. It uses your plan's allowance."
        elif p.needs_key:
            has_key = self._known.get(p.id, False)
            st = Status(READY, "Ready.") if has_key else Status(NEEDS_KEY, "It needs a key.", NEXT[NEEDS_KEY])
            billing, line = "pay_as_you_go", "Pay as you go: your AI company bills you for what you use."
        elif p.id == "local":
            st = Status(READY, "An address on this computer.") if is_local(p.base()) else Status(
                CANNOT_REACH, "Choose an address on this computer.", "Enter your local model server address.")
            billing, line = "free", "Free: it runs on this computer."
        else:
            st = p.status()
            billing, line = "none", "Nothing is sent, so nothing is charged."
        return Choice(p.id, p.name, p.group, billing, installed, signed_in, p.needs_key, has_key,
                      st.state, st.sentence, st.next_step, line, p is self.provider())

    def choices(self): return [self._choice(p) for p in self._all.values()]
    def current(self): return self._choice(self.provider())
    def status(self): return self.provider().status()
    def models(self, provider_id=None): return self.provider(provider_id).models()
    def estimate(self, req): return self.provider().estimate(req)
    def test(self): return self.provider().test()
    def ai_on(self): return self.provider().id != "none"

    def choose(self, provider_id, model=""):
        before = self.provider().id, self.settings.get("ai.model")
        self.settings.set_many({"ai.provider": provider_id, "ai.model": model})
        if before == (provider_id, model): self._signals.choices_changed.emit()

    def codex_said(self):
        """True when the Codex on this computer has said which models it offers."""
        return bool(self.get("codex").names)

    def reviewer_picks(self):
        """{reviewer: (AI, model)}: only the reviewers with a pick of their own. Amendment 29: a pick can name another AI
        than the one in use."""
        every, pinned, now = self.settings.get("ai.reviewer_models"), self.settings.get("ai.reviewer_ai"), self.provider().id
        every, pinned = every if isinstance(every, dict) else {}, pinned if isinstance(pinned, dict) else {}
        out = {}
        for r in REVIEWERS:
            pid = pinned.get(r) if now != "none" and pinned.get(r) in PLAN_AIS else now
            model = every[pid].get(r) if isinstance(every.get(pid), dict) else None
            if isinstance(model, str) and model: out[r] = pid, model
        return out

    def reviewer_models(self):
        """{reviewer: model} of those picks."""
        return {r: model for r, (_, model) in self.reviewer_picks().items()}

    def choose_reviewer_model(self, reviewer, model="", provider_id=None):
        """Give one reviewer its own model. With `provider_id` (Claude Code or Codex) the reviewer keeps that AI whichever is
        in use; without it the pick belongs to the AI in use. An empty model goes back to the usual AI and model."""
        every, pinned = self.settings.get("ai.reviewer_models"), self.settings.get("ai.reviewer_ai")
        every, pinned = every if isinstance(every, dict) else {}, pinned if isinstance(pinned, dict) else {}
        if model and (provider_id or self.provider().id) == "claude_code" and model not in [m.id for m in self.models("claude_code")]:
            raise ValueError(NOT_ON_PLAN)
        if provider_id or reviewer in pinned:     # one pick only: an old one must not come back with another AI
            every = {pid: {r: m for r, m in picks.items() if r != reviewer} for pid, picks in every.items() if isinstance(picks, dict)}
            pinned = {r: pid for r, pid in pinned.items() if r != reviewer}
        if provider_id: pinned[reviewer] = provider_id
        if model:
            pid = provider_id or self.provider().id
            every[pid] = dict(every.get(pid) or {}, **{reviewer: model})
        elif isinstance(every.get(self.provider().id), dict): every[self.provider().id].pop(reviewer, None)
        self.settings.set_many({"ai.reviewer_models": {pid: picks for pid, picks in every.items() if picks}, "ai.reviewer_ai": pinned})

    def refresh(self):
        self._generation += 1
        generation = self._generation
        revisions = self._key_revision.copy()
        address = self.get("local").base() if self.provider().id == "local" else ""

        def discover():
            found = {}
            for p in self._all.values():
                if p.group == GROUP_HERE: found[p.id] = bool(p._cmd())
                elif p.needs_key: found[p.id] = self.keys.has(p.id)
            names = self.get("local").ask_names(address)
            self._found.emit(generation, (found, revisions, address, names, None))
            if found.get("codex"): self._found.emit(generation, (found, revisions, address, names, self.get("codex").ask_names()))

        threading.Thread(target=discover, daemon=True).start()

    @Slot(int, object)
    def _apply_refresh(self, generation, snapshot):
        found, revisions, address, names, codex = snapshot
        if generation != self._generation: return
        if codex is not None:                     # the second answer: it takes longer, and the rest is in place already
            if codex: self.get("codex").names = codex; self._signals.choices_changed.emit()
            return
        self.get("local").names = address, names
        for pid, present in found.items():
            if self.get(pid).group == GROUP_HERE:
                # "Look again" forgets a refusal: the person may have signed in since, and a test sentence tells
                signed_in = self._known.get(pid, (False, None))[1] if present else None
                self._known[pid] = present, signed_in or None
                self._app_status.pop(pid, None)
            elif self._key_revision.get(pid) == revisions.get(pid):
                self._known[pid] = present
        self._signals.choices_changed.emit()

    def check(self, provider_id=None, yes=False):
        if yes is not True: raise NoConsent("Check my AI needs your yes.")
        p = self.provider(provider_id)
        def run():
            started = time.monotonic()
            job_id = secrets.token_urlsafe(24)
            self.consent.allow(job_id)
            st = Status(CANNOT_REACH, "The AI could not be checked.", "Try checking again.")
            try:
                st = p.status()
                if p.id == "none":
                    result = Reply(False, error="No AI is chosen: there is nothing to check.")
                else:
                    result = p.complete(Request(job_id, "test", text=TEST_TEXT, most_output_tokens=20))
            except Exception:
                result = Reply(False, error="The AI could not be checked.")
            finally:
                self.consent.end(job_id)
            if not result.ok and "not signed in" in result.error.lower():
                st = Status(NEEDS_SIGN_IN, result.error, NEXT[NEEDS_SIGN_IN])
            self._checked.emit(CheckResult(p.id, result.ok, "It answered." if result.ok else result.error,
                                           "" if result.ok else st.next_step, time.monotonic() - started), st)
        threading.Thread(target=run, daemon=True).start()

    @Slot(object, object)
    def _apply_check(self, result, st):
        if self.get(result.provider).group == GROUP_HERE:
            if not result.ok and st.state != READY: self._app_status[result.provider] = st
            else: self._app_status.pop(result.provider, None)
            self._known[result.provider] = (st.state != NOT_INSTALLED,
                                            True if result.ok else False if st.state == NEEDS_SIGN_IN else None)
            self._signals.choices_changed.emit()
        self._signals.checked.emit(result)

    def open_job(self, job_id, project=None, purpose="review"):
        """`project` is the video's folder: every send of this job is then written to its ai_use.json."""
        if not job_id: raise ValueError("A job needs an id.")
        if job_id in self._jobs: return self._jobs[job_id][0]
        p = self.provider()
        relay = None
        url = token = model = None
        if p.id != "none":
            relay = self.new_relay()
            url, token = relay.open(job_id, project=project, purpose=purpose, models=self.reviewer_picks() if purpose == "review" else {})
            model = self.settings.get("ai.model") or next((m.id for m in p.models()), None)
        job = AiForJob(p.id, url, token, model)
        self._jobs[job_id] = job, relay
        return job

    def allow(self, job_id):
        job, relay = self._jobs[job_id]
        if relay: self.consent.allow(job_id)

    def close_job(self, job_id):
        job, relay = self._jobs.pop(job_id, (None, None))
        if relay: relay.close(wait=False)

    # -- for the job runner --------------------------------------------------------------------------------
    def new_relay(self, port=0): return Relay(self, port)
    def cost_sentence(self, est): return cost.sentence(est)
    def write_engine_file(self, project_folder, relay_url="", has_yes=False):
        return engine_file.write(project_folder, self.settings, relay_url, has_yes and self.ai_on())


_lock = threading.Lock()
_made = []


def default():
    """The app's own set: the person's settings file and the system keychain. Made on first use."""
    with _lock:
        if not _made:
            _made.append(Providers(_settings_api.default_settings(), _settings_api.default_keys()))
            _made[0].refresh()
        return _made[0]


def choices(): return default().choices()
def current(): return default().current()
def status(): return default().status()
def models(provider_id=None): return default().models(provider_id)
def estimate(req): return default().estimate(req)
def test(): return default().test()
def get(provider_id): return default().get(provider_id)
def ai_on(): return default().ai_on()
def choose(provider_id, model=""): return default().choose(provider_id, model)
def reviewer_models(): return default().reviewer_models()
def codex_said(): return default().codex_said()
def reviewer_picks(): return default().reviewer_picks()
def choose_reviewer_model(reviewer, model="", provider_id=None): return default().choose_reviewer_model(reviewer, model, provider_id)
def new_relay(port=0): return default().new_relay(port)
def cost_sentence(est): return cost.sentence(est)
def write_engine_file(project_folder, relay_url="", has_yes=False): return default().write_engine_file(project_folder, relay_url, has_yes)


def __getattr__(name):
    if name in ("settings", "keys", "consent"): return getattr(default(), name)
    raise AttributeError(name)

def signals(): return default().signals()

def refresh(): return default().refresh()

def check(provider_id=None, yes=False): return default().check(provider_id, yes)

def open_job(job_id, project=None, purpose="review"): return default().open_job(job_id, project, purpose)

def allow(job_id): return default().allow(job_id)

def close_job(job_id): return default().close_job(job_id)
