"""What is left of a ChatGPT plan, asked before anything is sent through Codex. SPDX-License-Identifier: GPL-3.0-or-later

At the end of the plan's allowance Codex goes on by itself with credits the person already holds, and it has no
setting to ask first (help.openai.com, articles 12642688, read Dec 24, 2026). The Studio promises no bill, so
everything that sends through Codex asks here first:

    left = check(command, model, cancel)          # or Codex(...).allowance(model, cancel)
    if not left.ok: nothing is sent; left.sentence says why

It asks the person's own `codex app-server` for its figures. No model is used, nothing of the person's is sent, and
the credit balance and the account's name are not kept.
"""
import json
import math
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

from studio.core import log
from studio.settings.store import MODEL_NAME

from .base import stopped
from .env import clean_env

LONGEST_READ = 20                                 # seconds; about half a second is usual
DAY = 24 * 60                                     # minutes
# Where to stop when credits are held, or may be. The relay sends up to three requests at once, and on a Plus plan one
# can take about 6% of the five hours (learn.chatgpt.com/docs/pricing), so 20% is kept back. The same requests are a
# far smaller part of a week.
STOP_SHORT, STOP_LONG = 80, 90
BY_USE = ("self_serve_business_usage_based", "enterprise_cbp_usage_based", "enterprise_cbp_automation", "hc_consumption")

# "This request": an earlier one of the same review may have gone out while there was enough left.
USED_UP = "Your ChatGPT plan's allowance is used up, so this request was not sent.%s"
NEARLY = ("%d%% of your ChatGPT plan's allowance is used, so this request was not sent. Past the limit, Codex can spend your "
          "ChatGPT credits without asking.%s")
A_MODEL = ("One model in your ChatGPT plan is near its own limit, and it may be the one Codex picks, so this request was not "
           "sent. Past the limit, Codex can spend your ChatGPT credits. Pick a model by name in Settings.")
BILLED = "This ChatGPT plan is billed by use, so this request was not sent."
UNKNOWN = ("Codex could not say how much of your ChatGPT plan is left, so this request was not sent. It could have spent credits. "
           "Check the internet connection, and that Codex is signed in and up to date.")
STOPPED = "Stopped before anything was sent."


@dataclass(frozen=True)
class Allowance:
    ok: bool                     # True: a request may be sent now
    state: str                   # "ready" | "used_up" | "nearly" | "billed_by_use" | "unknown" | "stopped"
    sentence: str = ""           # why not, in plain words
    used_percent: int | None = None      # the fullest limit that counts
    resets_at: int | None = None         # when that one starts again, in Unix seconds


def _unknown(): return Allowance(False, "unknown", UNKNOWN)


def _number(value): return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _again(resets_at):
    """" It starts again on Dec 26 at 21:58.", in this computer's time, or nothing."""
    try: t = time.localtime(resets_at)
    except (OSError, OverflowError, TypeError, ValueError): return ""
    return " It starts again on %s %d at %s." % (time.strftime("%b", t), t.tm_mday, time.strftime("%H:%M", t)) if resets_at else ""


def _plain(name): return re.sub(r"[^a-z0-9.]", "", str(name or "").lower())      # "GPT-6 Luna" is "gpt-6-luna"


def _stop_at(window):
    minutes = window.get("windowDurationMins")
    return STOP_LONG if _number(minutes) and minutes > DAY else STOP_SHORT


def judge(answer, model=""):
    """The rule: Codex's answer to `account/rateLimits/read` -> Allowance. What cannot be told is a no."""
    if not isinstance(answer, dict) or not isinstance(answer.get("rateLimits"), dict): return _unknown()
    by_id = answer.get("rateLimitsByLimitId")
    by_id = by_id if isinstance(by_id, dict) else {}
    model = "" if model == "default" else _plain(model)
    limits, others = [answer["rateLimits"]], []
    for name, b in by_id.items():                 # some models have a limit of their own
        if not isinstance(b, dict): continue
        names = {_plain(n) for n in (name, b.get("limitName"), b.get("normalModelSlug"))}
        if name == "codex" or (model and model in names) or not (b.get("limitName") or b.get("normalModelSlug")): limits.append(b)
        elif not model: others.append(b)          # Codex picks the model, and does not say which
    windows = [w for b in limits + others for w in (b.get("primary"), b.get("secondary")) if w is not None]
    if any(not isinstance(w, dict) or not _number(w.get("usedPercent")) for w in windows): return _unknown()
    windows = [w for b in limits for w in (b.get("primary"), b.get("secondary")) if w is not None]
    fullest = max(windows, key=lambda w: w["usedPercent"], default={})
    used, resets = fullest.get("usedPercent"), fullest.get("resetsAt")
    if any(b.get("planType") in BY_USE for b in limits): return Allowance(False, "billed_by_use", BILLED, used, resets)
    if answer.get("ordinaryUsageAllowed") is False or any(b.get("rateLimitReachedType") for b in limits) or (used or 0) >= 100:
        return Allowance(False, "used_up", USED_UP % (_again(resets) if (used or 0) >= 100 else ""), used, resets)
    if not windows: return _unknown()
    credits = [b["credits"] for b in limits if isinstance(b.get("credits"), dict)]
    if not credits or any(c.get("hasCredits") is not False or c.get("unlimited") is not False for c in credits):
        for w in sorted(windows, key=lambda w: -w["usedPercent"]):
            if w["usedPercent"] >= _stop_at(w):
                return Allowance(False, "nearly", NEARLY % (w["usedPercent"], _again(w.get("resetsAt"))), w["usedPercent"], w.get("resetsAt"))
        for w in (w for b in others for w in (b.get("primary"), b.get("secondary")) if w is not None):
            if w["usedPercent"] >= _stop_at(w): return Allowance(False, "nearly", A_MODEL, w["usedPercent"], w.get("resetsAt"))
    return Allowance(True, "ready", "", used, resets)


def check(command, model="", cancel=None, timeout=LONGEST_READ):
    """Ask the codex program (`command`, a list) and judge its answer. It takes about half a second and must not run
    on the window's thread. It never raises for a program that is missing, old, silent or wrong."""
    answer = ask(command, "account/rateLimits/read", {"excludeResetCreditDetails": True}, cancel, timeout)
    return Allowance(False, "stopped", STOPPED) if stopped(cancel) and answer is None else judge(answer, model)


def models(command, cancel=None, timeout=LONGEST_READ):
    """[(id, label, is it the default)] of the models this codex program offers with the person's sign-in, its own default first, or [] when it
    does not say. No model is used and nothing of the person's is sent. Not for the window's thread."""
    answer = ask(command, "model/list", {}, cancel, timeout)
    rows = answer.get("data") if isinstance(answer, dict) else None
    good = [r for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict) and not r.get("hidden")
            and isinstance(r.get("model") or r.get("id"), str) and MODEL_NAME.fullmatch(r.get("model") or r.get("id"))]
    good.sort(key=lambda r: r.get("isDefault") is not True)
    return [(r.get("model") or r["id"], str(r.get("displayName") or r.get("model") or r["id"])[:40], r.get("isDefault") is True) for r in good]


def ask(command, method, params, cancel=None, timeout=LONGEST_READ):
    """One question to the person's own `codex app-server`: its answer, or None."""
    if stopped(cancel): return None
    with tempfile.TemporaryDirectory(prefix="studio_ai_", ignore_cleanup_errors=True) as folder:
        try:
            p = subprocess.Popen(list(command) + ["app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 cwd=folder, env=clean_env(), creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError:
            return None
        lines = queue.Queue()

        def listen():
            for line in p.stdout: lines.put(line)
            lines.put(None)                       # the program ended

        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        try:
            return _talk(p, lines, method, params, cancel, time.monotonic() + timeout)
        finally:                                  # a closed input is how this program is told to end
            try: p.stdin.close()
            except OSError: pass
            try: p.wait(3)
            except subprocess.TimeoutExpired: p.kill(); p.wait()
            listener.join(3)
            if not listener.is_alive(): p.stdout.close()


def _refused(method, message):
    """Codex's own words go to the Studio's log, for whoever has to find out why."""
    error = message.get("error")
    log.get("providers").warning("codex did not answer %s: %s", method, log.scrub(str(error.get("message") if isinstance(error, dict) else error))[:300])


def _talk(p, lines, method, params, cancel, end):
    """Its input stays open until the answer is here: with a closed one the program ends without answering."""
    def say(message):
        p.stdin.write(json.dumps(message).encode("utf-8") + b"\n"); p.stdin.flush()

    try:
        say({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "studio", "title": "Studio", "version": "1"}}})
        while time.monotonic() < end:
            if stopped(cancel): return None
            try: line = lines.get(timeout=0.1)
            except queue.Empty: continue
            if line is None: break
            try: message = json.loads(line)
            except ValueError: continue
            if not isinstance(message, dict) or "method" in message: continue        # its own news, not an answer
            if message.get("id") == 1:
                if "result" not in message: _refused(method, message); break
                say({"method": "initialized"})
                say({"id": 2, "method": method, "params": params})
            elif message.get("id") == 2:
                if "result" not in message: _refused(method, message)
                return message.get("result")
    except OSError:
        pass
    return None
