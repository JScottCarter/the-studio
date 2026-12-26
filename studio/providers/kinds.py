"""The six AI choices. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 3 with AMENDMENTS.md (amendments 1 and 3).

    NoAI          never sends
    ClaudeCode    runs the person's own `claude` program, once per request
    Codex         runs the person's own `codex` program, once per request
    Anthropic     HTTPS to Anthropic's Messages API with the key from the keychain
    OpenAICompat  `<base_url>/chat/completions`: OpenAI, or a model at an address on this computer
    Gemini        Google's OpenAI-compatible address, with the key from the keychain

A key is read from the keychain at the moment of sending, goes into one request header, and is never kept,
logged, written, put on a command line or put in a program's environment.
"""
import base64
import json
import os
import shutil
from pathlib import Path
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from studio.core import log

from . import allowance, cost
from .base import (CANNOT_REACH, GROUP_HERE, GROUP_NONE, LONGEST_WAIT, Model, NEEDS_KEY, NEEDS_SIGN_IN, NEXT, NOT_INSTALLED,
                   READY, SENTENCE, NoConsent, Provider, Reply, Status, is_local, run_program, stopped)
from .env import clean_env

HIDDEN = "[hidden]"
PLAN_LIMIT = "Your plan's allowance is used up. The Studio carried on without AI."


def _plan_exhausted(message):
    return any(word in message.lower() for word in ("usage limit", "usage_limit_reached", "plan limit", "plan_limit"))



# ---- No AI ---------------------------------------------------------------------------------------------------
class NoAI(Provider):
    id, name, group = "none", "No AI", GROUP_NONE
    basis = "nothing is sent"
    to = "nobody"

    def status(self): return Status(READY, "No AI: nothing of yours leaves this computer.")
    def complete(self, req, cancel=None): raise NoConsent('"No AI" is chosen: nothing is ever sent')
    def test(self): return Reply(False, stop="refused", error='"No AI" is chosen: there is nothing to check.')


# ---- the AI apps already signed in on this computer --------------------------------------------------------------
class _Program(Provider):
    """An AI app the person installed and signed in to. The Studio never sees a password or a key."""
    group = GROUP_HERE
    program = ""                                      # the name looked for on the path

    def __init__(self, api, command=None):
        """`command` (a list) replaces the program found on the path. Tests use it to run a stand-in."""
        super().__init__(api)
        self._command = list(command) if command else None

    def _cmd(self):
        if self._command: return list(self._command)
        exe = shutil.which(self.program)
        if not exe and self.program == "codex" and os.name == "nt":
            # T3 installs versioned CLI builds outside PATH.
            root = Path.home() / ".t3" / "tools" / "codex"
            versions = {tuple(map(int, f.parent.parent.name.split("."))): f
                        for f in root.glob("*/bin/codex.exe") if f.is_file()
                        and len(f.parent.parent.name.split(".")) == 3
                        and all(x.isdecimal() for x in f.parent.parent.name.split("."))}
            if versions:
                exe = str(versions[max(versions)])
        return [exe] if exe else None

    def _check_before_send(self, cancel):
        return self.status(cancel=cancel) if cancel is not None else self.status()

    @staticmethod
    def _folder(pictures):
        """A fresh temporary folder with the pictures in it, and their names."""
        folder = tempfile.mkdtemp(prefix="studio_ai_")
        names = []
        for i, data in enumerate(pictures, 1):
            name = "picture_%02d.jpg" % i
            with open(os.path.join(folder, name), "wb") as f: f.write(data)
            names.append(name)
        return folder, names


NOT_ON_PLAN = "Pick a Claude Code model from the list. Another one could bill you beyond your plan, so the Studio does not use it."


class ClaudeCode(_Program):
    id, name, program = "claude_code", "Claude Code CLI", "claude"
    basis = "counts toward the plan you already have"
    # The engines' short names. "fable" is left out on purpose: without a window Claude Code may bill it to usage
    # credits, with no question, and the Studio promises no bill (code.claude.com/docs/en/model-config, Dec 24, 2026).
    model_list = (("sonnet", "Sonnet", True), ("opus", "Opus", True), ("haiku", "Haiku", True))
    to = "Anthropic, through the Claude Code program on this computer"
    # The flags the engines use today (review_run.py), with the tools cut down to Read as the contract says.
    FLAGS = ("-p", "--output-format", "json", "--model", "{model}", "--tools", "Read", "--allowedTools", "Read",
             "--permission-prompts", "none", "--strict-mcp-config", "--setting-sources", "user", "--no-session-persistence")

    def status(self, cancel=None):
        cmd = self._cmd()
        if not cmd:
            return Status(NOT_INSTALLED, SENTENCE[NOT_INSTALLED] % self.name, NEXT[NOT_INSTALLED])
        with tempfile.TemporaryDirectory() as folder:
            code, out, _, why = run_program(cmd + ["auth", "status", "--json"], "", folder, clean_env(), cancel=cancel, timeout=20)
        if why == "Stopped.": return Status(CANNOT_REACH, why)
        if why:
            return Status(CANNOT_REACH, "Cannot check Claude Code sign-in.", why)
        try:
            info = json.loads(out)
        except ValueError:
            info = None
        if code or not isinstance(info, dict) or info.get("loggedIn") is not True:
            return Status(NEEDS_SIGN_IN, "Claude Code is not signed in.", "Run claude auth login and check again.")
        if info.get("authMethod") != "claude.ai":
            return Status(NEEDS_SIGN_IN, "Claude Code needs a Claude plan sign-in.", "Sign in using your Claude account.")
        return Status(READY, SENTENCE[READY] % self.name)

    def _send(self, req, cancel):
        model = self.model_for(req.model) or "sonnet"
        if model not in [m[0] for m in self.model_list]:     # also a name written into the settings file by hand
            return Reply(False, stop="error", error=NOT_ON_PLAN, model_used=model)
        folder, names = self._folder(req.pictures)
        try:
            text = req.text
            if names:
                text += ("\n\nThe pictures are in the current folder: %s. Read each one with the Read tool before you answer."
                         % ", ".join(names))
            cmd = self._cmd() + [f.replace("{model}", model) for f in self.FLAGS]
            code, out, err, why = run_program(cmd, text, folder, clean_env(), cancel)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if why: return Reply(False, stop="error", error=why, model_used=model)
        try:
            R = json.loads(out)
            if not isinstance(R, dict): raise ValueError
        except ValueError:
            return Reply(False, stop="error", model_used=model,
                         error="Claude Code did not give an answer the Studio can read. Open Claude Code and check that it works.")
        u = R.get("usage") or {}
        tin = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        reply = Reply(True, text=str(R.get("result") or ""), tokens_in=tin, tokens_out=u.get("output_tokens") or 0,
                      cost_usd=R.get("total_cost_usd"), model_used=model)        # "worth about": a plan, not a bill
        if R.get("is_error"):
            said = str(R.get("result") or "").lower()
            if _plan_exhausted(said):
                return Reply(False, stop="plan_limit", error=PLAN_LIMIT, model_used=model)
            if any(w in said for w in ("log in", "login", "sign in", "authenticat", "/login")):
                # The check just before said that it is signed in. Bare mode, which will be the default for -p one day and has no flag to
                # turn it off, never reads the plan's sign-in and answers just like this (code.claude.com/docs/en/headless, Dec 26, 2026).
                why = ("Claude Code says it is not signed in, so it gave no answer. Open Claude Code, sign in, then try again. If you are signed "
                       "in there already, your version of Claude Code may no longer let other programs use your plan. Look for a newer Studio, or pick another AI.")
            else:
                why = "Claude Code reported a problem: %s" % log.scrub(str(R.get("result") or "no reason given"))[:300]
            reply.ok, reply.stop, reply.error, reply.text = False, "error", why, ""
        elif not reply.text.strip():
            reply.ok, reply.stop, reply.error = False, "error", "Claude Code gave an empty answer."
        return reply


class Codex(_Program):
    """Run the local CLI using a verified ChatGPT sign-in."""
    id, name, program = "codex", "Codex CLI", "codex"
    basis = "counts toward the plan you already have"
    # Shown only until the Codex on this computer has said which models it offers. Names read on
    # learn.chatgpt.com/docs/models, Dec 26, 2026. Which of them a person has depends on their plan.
    model_list = (("default", "Codex default", True), ("gpt-6.3-astra", "GPT-6.3 Astra", True), ("gpt-6.2-sol", "GPT-6.2 Sol", True),
                  ("gpt-6.1-terra", "GPT-6.1 Terra", True), ("gpt-6-luna", "GPT-6 Luna", True))
    to = "OpenAI, through the Codex program on this computer"

    def __init__(self, api, command=None):
        super().__init__(api, command)
        self.names = ()                               # (id, label, is it the default) of each model, as this program said it

    def ask_names(self):
        """Not for the window's thread. Sends nothing of the person's."""
        cmd = self._cmd()
        return tuple(allowance.models(cmd)) if cmd else ()

    def models(self):
        if not self.names: return super().models()
        usual = next((label for _, label, first in self.names if first), "")
        return [Model("default", "Codex default (%s)" % usual if usual else "Codex default")] + [Model(m, label) for m, label, _ in self.names]

    def status(self, cancel=None):
        cmd = self._cmd()
        if not cmd: return Status(NOT_INSTALLED, SENTENCE[NOT_INSTALLED] % self.name, NEXT[NOT_INSTALLED])
        with tempfile.TemporaryDirectory() as folder:
            code, out, err, why = run_program(cmd + ["login", "status"], "", folder, clean_env(), cancel=cancel, timeout=20)
        if why == "Stopped.": return Status(CANNOT_REACH, why)
        said = (out + " " + err).lower()
        if why or code != 0:
            return Status(NEEDS_SIGN_IN, SENTENCE[NEEDS_SIGN_IN] % self.name, NEXT[NEEDS_SIGN_IN])
        if "api key" in said or "apikey" in said or "api_key" in said:
            return Status(NEEDS_SIGN_IN, "Codex is signed in with a key, which is billed by use.",
                          "Sign in with ChatGPT and check again.")
        if "logged in using chatgpt" not in said:
            return Status(NEEDS_SIGN_IN, "Cannot verify a ChatGPT plan sign-in.", "Run codex login status.")
        return Status(READY, SENTENCE[READY] % self.name)

    def allowance(self, model="", cancel=None):
        """May a request go now, without spending the person's ChatGPT credits? See allowance.py. Everything that
        sends through Codex asks this first, right before each request."""
        cmd = self._cmd()
        return allowance.check(cmd, model, cancel) if cmd else allowance.Allowance(False, "unknown", SENTENCE[NOT_INSTALLED] % self.name)

    def _send(self, req, cancel):
        model = self.model_for(req.model)
        left = self.allowance(model, cancel)
        if not left.ok:
            stop = "plan_limit" if left.state in ("used_up", "nearly") else "error"
            return Reply(False, stop=stop, error=left.sentence, model_used=model)
        if stopped(cancel): return Reply(False, stop="error", error=allowance.STOPPED, model_used=model)      # pressed during the check
        cmd = self._cmd() + ["exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only",
                             "--ignore-user-config"]
        if model and model != "default": cmd += ["--model", model]
        folder, names = self._folder(req.pictures)
        for name in names:
            cmd += ["--image", name]
        cmd += ["-"]
        try:
            code, out, err, why = run_program(cmd, req.text, folder, clean_env(), cancel)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if why: return Reply(False, stop="error", error=why, model_used=model)
        text, tin, tout, failed, events = "", 0, 0, "", 0
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict): continue
            events += 1
            kind = ev.get("type")
            if kind == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
                text = str(ev["item"].get("text") or "")                   # the last message is the answer
            elif kind == "turn.completed":
                u = ev.get("usage") or {}
                tin += u.get("input_tokens") or 0; tout += u.get("output_tokens") or 0
            elif kind in ("turn.failed", "error"):
                e = ev.get("error")
                failed = str((e.get("message") if isinstance(e, dict) else e) or ev.get("message") or "no reason given")
        if failed or code != 0 or not events:
            said = (failed or err).lower()
            if _plan_exhausted(said):
                return Reply(False, stop="plan_limit", error=PLAN_LIMIT, model_used=model)
            if any(w in said for w in ("log in", "login", "sign in", "not logged", "unauthorized", "401")):
                why = "Codex is not signed in. Open Codex, sign in with your ChatGPT account, then check again."
            elif failed:
                why = "Codex reported a problem: %s" % log.scrub(failed)[:300]
            else:
                why = "Codex did not give an answer the Studio can read. Open Codex and check that it works."
            return Reply(False, stop="error", error=why, tokens_in=tin, tokens_out=tout, model_used=model)
        if not text.strip():
            return Reply(False, stop="error", error="Codex gave an empty answer.", tokens_in=tin, tokens_out=tout, model_used=model)
        return Reply(True, text=text, tokens_in=tin, tokens_out=tout, cost_usd=None, model_used=model)


# ---- over the network (Advanced) --------------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None      # a key is never carried on to another address


def post_json(url, headers, body, timeout=LONGEST_WAIT, secret=None, method="POST"):
    """POST (or GET) JSON. Returns (answer, None) or (None, a plain sentence). The sentence never holds the key."""
    handlers = [_NoRedirect()]
    if is_local(url): handlers.append(urllib.request.ProxyHandler({}))      # this computer: no proxy in between
    opener = urllib.request.build_opener(*handlers)
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data, dict(headers, **{"Content-Type": "application/json"}), method=method)
    where = urllib.parse.urlsplit(url).netloc

    def clean(text):
        text = log.scrub(str(text))
        return text.replace(secret, HIDDEN) if secret else text

    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")), None
    except urllib.error.HTTPError as x:
        try:
            err = json.loads(x.read().decode("utf-8", "replace")).get("error", {})
            msg = err.get("message", "") if isinstance(err, dict) else str(err)
        except Exception:
            msg = ""
        if x.code in (401, 403):
            return None, "%s did not accept the key (answer %d)%s" % (where, x.code, ": " + clean(msg)[:200] if msg else ".")
        return None, "%s answered with an error (%d)%s" % (where, x.code, ": " + clean(msg)[:300] if msg else ".")
    except (urllib.error.URLError, OSError) as x:
        return None, "%s could not be reached (%s)." % (where, clean(getattr(x, "reason", x))[:160])
    except ValueError:
        return None, "%s gave an answer the Studio cannot read." % where


class _Keyed(Provider):
    needs_key = True

    def __init__(self, api, base=None):
        """`base` replaces the service's address. Tests use it to talk to a stand-in on 127.0.0.1."""
        super().__init__(api)
        self._base = base.rstrip("/") if base else None

    def base(self): return self._base or self.BASE
    def host(self): return urllib.parse.urlsplit(self.BASE if self._base else self.base()).hostname or ""
    def to_whom(self): return urllib.parse.urlsplit(self.base()).netloc

    def status(self):
        if not self._api.keys.has(self.id):
            if not self._api.keys.available():
                return Status(NEEDS_KEY, self._api.keys.why_not(), "Use Claude Code, Codex, a model on this computer, or No AI.")
            return Status(NEEDS_KEY, SENTENCE[NEEDS_KEY] % self.name, NEXT[NEEDS_KEY])
        return Status(READY, SENTENCE[READY] % self.name)

    def _priced(self, reply, model):
        if reply.ok or reply.tokens_in: reply.cost_usd = cost.real_cost(self, model, reply.tokens_in, reply.tokens_out)
        return reply


class Anthropic(_Keyed):
    id, name = "anthropic", "Claude, with a key (pay as you go)"
    BASE = "https://api.anthropic.com"
    VERSION = "2026-10-21"        # the newest value on platform.claude.com/docs/en/api/versioning, read Dec 19, 2026
    # Model ids read on platform.claude.com/docs/en/about-claude/models/overview, Dec 19, 2026.
    FULL = {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "haiku": "claude-haiku-5-5"}
    model_list = (("sonnet", "Sonnet 5.5", True), ("opus", "Opus 5.5", True), ("haiku", "Haiku 5.5", True))

    def model_for(self, req_model):
        m = super().model_for(req_model) or "sonnet"
        return self.FULL.get(m, m)

    def _send(self, req, cancel):
        key, model = self._api.keys.read(self.id), self.model_for(req.model)
        pics = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.standard_b64encode(p).decode("ascii")}} for p in req.pictures]
        body = {"model": model, "max_tokens": int(req.most_output_tokens or 4000),
                "messages": [{"role": "user", "content": pics + [{"type": "text", "text": req.text}]}]}
        R, err = post_json(self.base() + "/v1/messages", {"x-api-key": key, "anthropic-version": self.VERSION}, body, secret=key)
        if err: return Reply(False, stop="error", error=err, model_used=model)
        u = R.get("usage") or {}
        text = "".join(b.get("text", "") for b in R.get("content") or [] if isinstance(b, dict) and b.get("type") == "text")
        why = R.get("stop_reason")
        stop = {"max_tokens": "length", "model_context_window_exceeded": "length", "refusal": "refused"}.get(why, "end")
        reply = Reply(stop != "refused", text=text, stop=stop, model_used=R.get("model") or model,
                      tokens_in=sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                      tokens_out=u.get("output_tokens") or 0)
        if stop == "refused": reply.error = "The model declined to answer."
        return self._priced(reply, model)


class OpenAICompat(_Keyed):
    id, name = "openai_compat", "OpenAI or another service, with a key (pay as you go)"
    BASE = "https://api.openai.com/v1"
    model_list = (("typed", "The model name you type", True),)

    def base(self):
        return self._base or (self._api.settings.get("ai.base_url") or "").strip().rstrip("/") or self.BASE

    def _local(self): return False
    def is_free_here(self): return self._local()
    def to_whom(self): return "this computer (%s)" % urllib.parse.urlsplit(self.base()).netloc if self._local() else super().to_whom()
    def host(self): return "api.openai.com" if self._base else (urllib.parse.urlsplit(self.base()).hostname or "")

    def models(self):
        chosen = self._api.settings.get("ai.model") or ""
        if chosen and chosen != "typed": return [Model(chosen, chosen, True)]
        return self.models_default()

    def models_default(self): return super().models()

    def model_for(self, req_model):
        m = req_model or self._api.settings.get("ai.model") or ""
        return "" if m == "typed" else m

    def _plain_and_far(self):
        return not self._base and not self._local() and not self.base().lower().startswith("https://")

    def status(self):
        if self._local():
            # An address on this computer: asking it for its list of models sends nothing of the person's.
            address = self.base()
            if not is_local(address): return Status(CANNOT_REACH, "Choose an address on this computer.")
            R, err = post_json(address + "/models", {}, None, timeout=2, method="GET")
            if err:
                return Status(CANNOT_REACH, "Nothing is answering at %s on this computer." % self.base(),
                              "Start your model program, then check again.")
            return Status(READY, "A model on this computer: nothing leaves it.")
        if self._plain_and_far():
            return Status(CANNOT_REACH, "The address %s is not on this computer and is not a safe (https) address." % self.base(),
                          "Use an address that starts with https, or an address on this computer.")
        return super().status()

    def _send(self, req, cancel):
        model = self.model_for(req.model)
        if not model:
            return Reply(False, stop="error", error="Type the model's name first, as the service lists it.")
        address = self.base()
        if self.id == "local" and not is_local(address):
            return Reply(False, stop="error", error="Choose an address on this computer.")
        key = None if self._local() else self._api.keys.read(self.id)       # a model on this computer is never sent a key
        content = [{"type": "text", "text": req.text}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.standard_b64encode(p).decode("ascii")}}
            for p in req.pictures]
        body = {"model": model, "messages": [{"role": "user", "content": content}]}
        R, err = post_json(address + "/chat/completions", {"Authorization": "Bearer " + key} if key else {}, body, secret=key)
        if err: return Reply(False, stop="error", error=err, model_used=model)
        ch = (R.get("choices") or [{}])[0]
        text = (ch.get("message") or {}).get("content") or ""
        if isinstance(text, list): text = "".join(b.get("text", "") for b in text if isinstance(b, dict))
        why, u = ch.get("finish_reason"), R.get("usage") or {}
        stop = {"length": "length", "max_tokens": "length", "refusal": "refused", "content_filter": "refused"}.get(why, "end")
        reply = Reply(stop != "refused", text=text, stop=stop, model_used=R.get("model") or model,
                      tokens_in=u.get("prompt_tokens") or 0, tokens_out=u.get("completion_tokens") or 0)
        if stop == "refused": reply.error = "The model declined to answer."
        return self._priced(reply, model)


class Local(OpenAICompat):
    id, name, needs_key = "local", "An AI that runs on this computer", False
    BASE = ""

    def __init__(self, api, base=None):
        super().__init__(api, base)
        self.names = "", ()                           # the address that was asked, and the models it said it has

    def _local(self): return True

    @staticmethod
    def ask_names(address):
        """The models the program at this address has. Sends nothing of the person's. Not for the window's thread."""
        if not is_local(address): return ()
        R, err = post_json(address + "/models", {}, None, timeout=2, method="GET")
        rows = R.get("data") if isinstance(R, dict) else None
        return tuple(sorted({r["id"] for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]}
                            if isinstance(rows, list) else ()))

    def models(self):
        chosen, (address, names) = self._api.settings.get("ai.model") or "", self.names
        if address != self.base(): names = ()
        if not chosen and not names: return self.models_default()
        return [Model(n, n, True) for n in dict.fromkeys(([chosen] if chosen and chosen != "typed" else []) + list(names))]

    def status(self):
        if not is_local(self.base()):
            return Status(CANNOT_REACH, "Choose an address on this computer.", "Enter your local model server address.")
        return super().status()


class Gemini(OpenAICompat):
    """Google's OpenAI-compatible address (read on aistudio.google.com/docs/openai, Dec 19, 2026: the base address,
    the bearer key, and pictures as image_url data addresses are all shown there)."""
    id, name = "gemini", "Gemini, with a key (pay as you go)"
    BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
    model_list = (("gemini-helium", "Gemini Helium", True), ("gemini-4-carbon", "Gemini Carbon", True))

    def base(self): return self._base or self.BASE                # fixed: the settings' address is not for Gemini
    def _local(self): return False
    def host(self): return urllib.parse.urlsplit(self.BASE).hostname
    def models(self): return self.models_default()
    def model_for(self, req_model): return req_model or self._api.settings.get("ai.model") or self.model_list[0][0]
