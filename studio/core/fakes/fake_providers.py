"""Fake AI providers, fake settings and a fake key store. Stand in for studio.providers.api, studio.settings.api
and studio.settings.keys (stream C). SPDX-License-Identifier: GPL-3.0-or-later

This module is the executable form of docs/contracts/AMENDMENTS.md, amendments 1, 6, 7 and 8, on top of
CONTRACT_settings_providers.md. Nothing here sends anything anywhere, looks for a program, reads a keychain,
or writes a file.

    from studio.core.fakes import fake_providers as providers      # later: from studio.providers import api
    providers.choices()             # [Choice] in the order the person sees them
    providers.current()             # the Choice that is chosen
    providers.choose("codex")
    providers.models()              # [Model]
    providers.choose_reviewer_model("colorist", "opus");  providers.reviewer_models()      # {"colorist": "opus"}
    providers.estimate(req)         # Estimate: the size of what would be sent, and what it costs or does not
    providers.check(yes=True)       # "Check my AI": the answer comes as signals().checked(CheckResult)
    providers.refresh()             # look again; then signals().choices_changed
    providers.ai_on()
    providers.open_job(job_id); providers.allow(job_id); providers.close_job(job_id)      # for the runner
    providers.settings.get("ai.provider");  providers.settings.set("edit.look", "none")
    providers.settings.signals().changed.connect(lambda path, value: ...)
    providers.keys.save("anthropic", text);  providers.keys.has("anthropic");  providers.keys.forget("anthropic")

The rooms never see a key and never call complete(): that holds for the fakes too.

The fake's own part (not in any contract):
  - FakeProviders.set_app(id, installed, signed_in) and set_state(id, state): show any state on a screen.
  - FakeProviders.use_up_plan(id): the next request answers with stop "plan_limit".
  - The pay as you go price is MADE UP (FAKE_USD_PER_MILLION) so the question panel has a figure to show.
    Real prices come only from prices.json (stream C), each copied from the provider's own page.
  - provider(id): the object with the class interface of the contract's section 3 (status, models, estimate,
    complete, test), for stream B's tests. A QCoreApplication or QApplication must exist.
"""
import copy
import secrets
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal

from studio.providers.kinds import NOT_ON_PLAN

STATES = ("ready", "needs_key", "needs_sign_in", "not_installed", "cannot_reach")
READY, NEEDS_KEY, NEEDS_SIGN_IN, NOT_INSTALLED, CANNOT_REACH = STATES
BILLINGS = ("none", "plan", "free", "pay_as_you_go")
GROUP_HERE, GROUP_NONE, GROUP_ADVANCED = "on_this_computer", "none", "advanced"
PROVIDER_IDS = ("claude_code", "codex", "none", "local", "anthropic", "openai_compat", "gemini")     # amendment 6, in order
PLAN_AIS = ("claude_code", "codex")
REVIEWERS = ("showrunner", "copy-editor", "mastering-engineer", "picture-editor", "colorist", "qa")
PLAN_LINE = "Nothing from the Studio. It uses your plan's allowance."
PLAN_BASIS = "counts toward the plan you already have"
FREE_LINE = "Free: it runs on this computer."
NO_PRICE_LINE = "Price not known for this model."
PLAN_USED_UP = "Your plan's allowance is used up. The Studio carried on without AI."
SPENDING_WARNING = ("A key is billed by use, and the cost can grow fast. Set a monthly stop before you paste "
                    "a key here.")                             # placeholder wording: stream A and the designer
FAKE_USD_PER_MILLION = (1.0, 1.0)                              # MADE UP: in, out. Never a real price
FAKE_BASIS = "a made-up price list, for building screens only"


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


class NoConsent(Exception):
    """Something would be sent with no yes for it (section 6, rule 3; amendment 6, check())."""


# ---------------------------------------------------------------- settings and keys (amendment 7)
DEFAULT_SETTINGS = {
    "schema": 1,
    "first_run_done": False,
    "ai": {"provider": "none", "model": "", "base_url": "", "reviewers": None, "reviewer_models": {}, "reviewer_ai": {}, "expert_prompts": {}, "review_pictures": True,
           "second_look": False, "most_tokens_per_review": 200000, "monthly_stop_usd": None},
    "edit": {"fix_rounds": 3, "shapes": ["16x9", "9x16"], "look": "none"},
    "broll": {"with_credit": False},
    "music": {"folder": ""},
    "folders": {"projects": "", "blender": "", "ffmpeg": ""},
    "record": {},
    "advanced": {"ai_command": ""},
    "migrated_from": None,
    "light": {"black_takes": True, "all_screens": True, "screen_light": False, "style": "natural", "key_side": "auto",
              "mains": 0, "style_color": True, "map": None},
}
_MISSING = object()


class SettingsSignals(QObject):
    changed = Signal(str, object)        # the path, the new value


class Settings:
    """get(path=None, default=None), set(path, value), signals().changed. Kept in memory; nothing is written."""

    def __init__(self, start=None):
        self._d = copy.deepcopy(DEFAULT_SETTINGS)
        self._signals = SettingsSignals()
        for path, value in (start or {}).items(): self._put(path, value)

    def signals(self):
        return self._signals

    def get(self, path=None, default=None):
        if not path: return copy.deepcopy(self._d)
        node = self._d
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node: return default
            node = node[part]
        return copy.deepcopy(node)

    def _put(self, path, value):
        if path == "ai.provider" and value not in PROVIDER_IDS:
            raise ValueError("there is no AI choice named %r" % (value,))
        node, parts = self._d, path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})         # unknown fields are kept, and may be added
            if not isinstance(node, dict): raise ValueError("%s is not a place a value can go" % path)
        node[parts[-1]] = copy.deepcopy(value)

    def set(self, path, value):
        if self.get(path, _MISSING) == value: return
        self._put(path, value)
        self._signals.changed.emit(path, copy.deepcopy(value))


class Keys:
    """studio/settings/keys.py: save, has, forget, and read (the provider layer only). Held in memory here."""

    def __init__(self): self._k = {}

    def save(self, provider_id, text):
        if not text or not text.strip(): raise ValueError("there is no key to save")
        self._k[provider_id] = text.strip()

    def has(self, provider_id): return provider_id in self._k
    def forget(self, provider_id): self._k.pop(provider_id, None)
    def read(self, provider_id): return self._k.get(provider_id)       # the provider layer only


# ---------------------------------------------------------------- the providers (the class interface of section 3)
def is_local(base_url):
    """An address on this computer: nothing leaves it and no key is needed."""
    rest = (base_url or "").split("://", 1)[-1]
    host = rest.split("/", 1)[0].rsplit("@", 1)[-1]
    host = host[1:].split("]", 1)[0] if host.startswith("[") else host.split(":", 1)[0]
    return host.lower() in ("localhost", "127.0.0.1", "::1")


def count_tokens(req):
    """The contract's rule (section 5): the text's characters divided by 4, plus 1,300 for each small picture.
    (Full-size frames count 2,100; the fake cannot tell them apart and counts every picture as small.)"""
    return len(req.text) // 4 + 1300 * len(req.pictures)


def size_line(req):
    pages = max(1, round(len(req.text.split()) / 500)) if req.text.strip() else 0
    parts = []
    if pages: parts.append("about %d page%s of text" % (pages, "" if pages == 1 else "s"))
    if req.pictures: parts.append("%d small picture%s" % (len(req.pictures), "" if len(req.pictures) == 1 else "s"))
    return " and ".join(parts) or "nothing"


def money_line(usd):
    if usd < 0.995: return "At most about %d cent%s." % (max(1, round(usd * 100)), "" if round(usd * 100) == 1 else "s")
    return "At most about $%.2f." % usd


_SENTENCE = {READY: "Ready.", NEEDS_KEY: "It needs a key.", NEEDS_SIGN_IN: "Found, but not signed in.",
             NOT_INSTALLED: "Not found on this computer.", CANNOT_REACH: "It cannot be reached right now."}
_NEXT = {READY: "", NEEDS_KEY: "Paste a key.", NEEDS_SIGN_IN: "Open the app and sign in, then look again.",
         NOT_INSTALLED: "Install the app and sign in, then look again.",
         CANNOT_REACH: "Check the internet connection, then look again."}


class FakeProvider:
    id, name, group, billing = "", "", GROUP_ADVANCED, "pay_as_you_go"
    is_app = needs_key = False
    model_list = ()

    def __init__(self, api):
        self._api, self.forced, self.sent = api, None, []      # sent: every Request complete() let through
        self.installed = self.signed_in = True if self.is_app else None
        self.plan_used_up = False

    def state(self):
        if self.forced: return self.forced
        if self.is_app and not self.installed: return NOT_INSTALLED
        if self.is_app and self.signed_in is False: return NEEDS_SIGN_IN
        if self.needs_key and not self._api.keys.has(self.id): return NEEDS_KEY
        return READY

    def sentence(self):
        st = self.state()
        if st == READY and self.is_app:
            return "Found." if self.signed_in else "Found. Press Check my AI to make sure it is signed in."
        return _SENTENCE[st]

    def status(self):
        return Status(self.state(), self.sentence(), _NEXT[self.state()])

    def models(self):
        return [Model(*m) for m in self.model_list]

    def cost_line(self):
        return {"plan": PLAN_LINE, "free": FREE_LINE, "none": "Nothing is sent, so nothing is charged.",
                "pay_as_you_go": "Pay as you go: your AI company bills you for what you use."}[self.billing]

    def estimate(self, req):
        tin, words = count_tokens(req), len(req.text.split())
        base = (self.billing, tin, req.most_output_tokens, words, len(req.pictures), size_line(req))
        if self.billing == "plan": return Estimate(*base, None, None, PLAN_LINE, PLAN_BASIS)
        if self.billing == "free": return Estimate(*base, 0.0, 0.0, FREE_LINE, "it runs on this computer")
        if self.billing == "none": return Estimate(*base, None, None, "Nothing is sent.", "No AI is chosen")
        if req.model and req.model not in [m[0] for m in self.model_list]:
            return Estimate(*base, None, None, NO_PRICE_LINE, "no price is listed for %s" % req.model)
        low = tin * FAKE_USD_PER_MILLION[0] / 1e6
        high = low + req.most_output_tokens * FAKE_USD_PER_MILLION[1] / 1e6
        return Estimate(*base, round(low, 4), round(high, 4), money_line(high), FAKE_BASIS)

    def complete(self, req, cancel=None):
        if not self._api.holds_yes(req.job_id):
            raise NoConsent("nothing is sent without a yes for this job (%s)" % req.job_id)
        st = self.status()
        if st.state != READY: return Reply(False, stop="error", error=st.sentence, model_used=req.model)
        if self.plan_used_up: return Reply(False, stop="plan_limit", error=PLAN_USED_UP, model_used=req.model)
        if cancel is not None and (cancel() if callable(cancel) else getattr(cancel, "is_set", lambda: False)()):
            return Reply(False, stop="error", error="Stopped before anything was sent.", model_used=req.model)
        self.sent.append(req)
        text = self._api.replies.get(req.purpose.split(":")[0], "ready")
        return Reply(True, text=text, tokens_in=count_tokens(req), tokens_out=max(1, len(text) // 4), cost_usd=None,
                     model_used=req.model or (self.model_list[0][0] if self.model_list else ""), seconds=0.0, stop="end")

    def test(self):
        return self.complete(Request(job_id="test", purpose="test", text="Reply with the word ready.", most_output_tokens=20))


class ClaudeCode(FakeProvider):
    id, name, group, billing, is_app = "claude_code", "Claude Code CLI", GROUP_HERE, "plan", True
    model_list = (("sonnet", "Sonnet", True), ("opus", "Opus", True), ("haiku", "Haiku", True))   # the engines' short names


class Codex(FakeProvider):                       # how it is found and started is NOT verified: see amendment 6
    id, name, group, billing, is_app = "codex", "Codex CLI", GROUP_HERE, "plan", True
    model_list = (("default", "Codex default", True), ("gpt-6.3-astra", "GPT-6.3 Astra", True), ("gpt-6.2-sol", "GPT-6.2 Sol", True),
                  ("gpt-6.1-terra", "GPT-6.1 Terra", True), ("gpt-6-luna", "GPT-6 Luna", True))


class NoAI(FakeProvider):
    id, name, group, billing = "none", "No AI", GROUP_NONE, "none"

    def sentence(self): return "Nothing of yours leaves this computer."
    def complete(self, req, cancel=None): raise NoConsent('"No AI" is chosen: nothing is ever sent')
    def test(self): return Reply(False, stop="refused", error="No AI is chosen: there is nothing to check.")


class Local(FakeProvider):
    id, name, group, billing = "local", "An AI that runs on this computer", GROUP_ADVANCED, "free"
    model_list = (("typed", "The model name you type", True),)

    def state(self):
        if self.forced: return self.forced
        return READY if is_local(self._api.settings.get("ai.base_url")) else CANNOT_REACH

    def sentence(self):
        return "It runs on this computer: nothing leaves it." if self.state() == READY else "It needs the address of the AI on this computer."


class Anthropic(FakeProvider):
    id, name, needs_key = "anthropic", "Claude, with a key (pay as you go)", True
    model_list = ClaudeCode.model_list


class OpenAICompat(FakeProvider):
    id, name, needs_key = "openai_compat", "OpenAI or another service, with a key (pay as you go)", True
    model_list = (("typed", "The model name you type", True),)


class Gemini(FakeProvider):
    id, name, needs_key = "gemini", "Gemini, with a key (pay as you go)", True
    model_list = (("default", "Gemini", True),)


# ---------------------------------------------------------------- the interface the rooms and the runner use
class Signals(QObject):
    choices_changed = Signal()
    checked = Signal(object)             # CheckResult


class FakeProviders(QObject):
    """One self-contained set: settings, keys and the seven providers. Make your own for a test, or use the
    module-level one. `delay_ms` is how long a check or a refresh pretends to take (0 in tests)."""

    def __init__(self, settings=None, delay_ms=0, parent=None):
        super().__init__(parent)
        self._signals = Signals(self)
        self.settings, self.keys, self.delay_ms = Settings(settings), Keys(), delay_ms
        self.replies = {"broll": '{"moments": []}', "music": '{"cues": []}', "review": '{"findings": []}'}
        self._all = {c.id: c(self) for c in (ClaudeCode, Codex, NoAI, Local, Anthropic, OpenAICompat, Gemini)}
        self._yes, self._jobs = set(), {}
        self.settings.signals().changed.connect(self._on_setting)

    def _on_setting(self, path, value):
        if path.startswith("ai."): self._signals.choices_changed.emit()

    # ---- the contract (amendment 6)
    def signals(self):
        return self._signals

    def choices(self):
        chosen = self.settings.get("ai.provider") or "none"
        out = []
        for p in self._all.values():
            st = p.status()
            out.append(Choice(p.id, p.name, p.group, p.billing, p.installed, p.signed_in, p.needs_key,
                              self.keys.has(p.id), st.state, st.sentence, st.next_step, p.cost_line(), p.id == chosen))
        return out

    def refresh(self):
        QTimer.singleShot(self.delay_ms, self._signals.choices_changed.emit)

    def current(self):
        return next(c for c in self.choices() if c.chosen)

    def choose(self, provider_id, model=""):
        if provider_id not in PROVIDER_IDS: raise ValueError("there is no AI choice named %r" % (provider_id,))
        before = (self.settings.get("ai.provider"), self.settings.get("ai.model"))
        self.settings.set("ai.provider", provider_id)
        self.settings.set("ai.model", model)
        if before == (provider_id, model): self._signals.choices_changed.emit()

    def codex_said(self): return False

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
        self.settings.set("ai.reviewer_ai", pinned)
        self.settings.set("ai.reviewer_models", {pid: picks for pid, picks in every.items() if picks})

    def models(self, provider_id=None):
        return self.provider(provider_id).models()

    def estimate(self, req):
        return self.provider().estimate(req)

    def check(self, provider_id=None, yes=False):
        p = self.provider(provider_id)
        if not yes: raise NoConsent("Check my AI sends one sentence: the room passes yes=True when the person pressed the button")

        def run():
            if p.id == "none":
                res = CheckResult(p.id, False, "No AI is chosen: there is nothing to check.", "", 0.0)
            else:
                self._yes.add("test")
                try: r = p.test()
                finally: self._yes.discard("test")
                if r.ok and p.is_app: p.signed_in = True
                res = CheckResult(p.id, r.ok, "It answered." if r.ok else r.error, "" if r.ok else p.status().next_step,
                                  self.delay_ms / 1000.0)
            self._signals.checked.emit(res)
            if p.is_app: self._signals.choices_changed.emit()
        QTimer.singleShot(self.delay_ms, run)

    def ai_on(self):
        return self.provider().id != "none"

    def open_job(self, job_id, project=None, purpose="review"):
        p = self.provider()
        if p.id == "none": job = AiForJob("none", None, None, None)
        else:                                          # the fake opens no port: the address is not a real one
            job = AiForJob(p.id, "http://127.0.0.1:0/v1", secrets.token_urlsafe(16),
                           self.settings.get("ai.model") or (p.model_list[0][0] if p.model_list else None))
        self._jobs[job_id] = job
        return job

    def allow(self, job_id):
        if job_id not in self._jobs: raise KeyError("open_job(%r) was not called" % (job_id,))
        if self._jobs[job_id].provider != "none": self._yes.add(job_id)

    def close_job(self, job_id):
        self._jobs.pop(job_id, None); self._yes.discard(job_id)

    # ---- the fake's own
    def holds_yes(self, job_id):
        return job_id in self._yes

    def provider(self, provider_id=None):
        return self._all[provider_id or self.settings.get("ai.provider") or "none"]

    def set_app(self, provider_id, installed, signed_in=None):
        p = self._all[provider_id]
        if not p.is_app: raise ValueError("%s is not an app on this computer" % provider_id)
        p.installed, p.signed_in = installed, (signed_in if installed else None)
        self._signals.choices_changed.emit()

    def set_state(self, provider_id, state=None):
        if state is not None and state not in STATES: raise ValueError(state)
        self._all[provider_id].forced = state
        self._signals.choices_changed.emit()

    def use_up_plan(self, provider_id, used_up=True):
        self._all[provider_id].plan_used_up = used_up


_default = None


def _one():
    """The shared set (made on first use)."""
    global _default
    if _default is None: _default = FakeProviders()
    return _default


class _Lazy:
    """providers.settings and providers.keys, made on first use like everything else."""

    def __init__(self, name): self._name = name
    def __getattr__(self, attr): return getattr(getattr(_one(), self._name), attr)


settings, keys = _Lazy("settings"), _Lazy("keys")


def choices(): return _one().choices()
def refresh(): _one().refresh()
def current(): return _one().current()
def choose(provider_id, model=""): _one().choose(provider_id, model)
def models(provider_id=None): return _one().models(provider_id)
def reviewer_models(): return _one().reviewer_models()
def codex_said(): return _one().codex_said()
def reviewer_picks(): return _one().reviewer_picks()
def choose_reviewer_model(reviewer, model="", provider_id=None): return _one().choose_reviewer_model(reviewer, model, provider_id)
def estimate(req): return _one().estimate(req)
def check(provider_id=None, yes=False): _one().check(provider_id, yes)
def ai_on(): return _one().ai_on()
def open_job(job_id, project=None, purpose="review"): return _one().open_job(job_id, project, purpose)
def allow(job_id): _one().allow(job_id)
def close_job(job_id): _one().close_job(job_id)
def signals(): return _one().signals()
