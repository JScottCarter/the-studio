"""The cost estimate, the cost sentence and ai_use.json. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 5. The estimate is arithmetic on this computer and sends nothing.
Prices come from prices.json beside this file; a model with no entry there is "price not known", never a guess.
"""
from contextlib import nullcontext
import datetime
import json
import os
import threading

from studio.core import atomic

from .base import Estimate, count_tokens

HERE = os.path.dirname(os.path.abspath(__file__))
PRICES_FILE = os.path.join(HERE, "prices.json")
USE_FILE = "ai_use.json"
NOT_KNOWN = "price not known"
FREE_HERE = "free: runs on this computer"
_lock = threading.Lock()
_cache = {}


def prices(path=None):
    path = path or PRICES_FILE
    if path not in _cache:
        with open(path, "r", encoding="utf-8") as f:
            _cache[path] = json.load(f)
    return _cache[path]


def price_of(provider_id, model, host="", path=None):
    """(entry, list) for a model, or (None, None) when no price was read for it. `entry` has "in" and "out" in
    dollars for a million tokens, and may have "over" (a dearer price above a prompt length)."""
    lst = prices(path).get("providers", {}).get(provider_id)
    if not lst: return None, None
    only = lst.get("only_for_host")
    if only and host and host.lower() != only: return None, None       # another service that speaks the same form
    entry = lst.get("models", {}).get(model)
    return (entry, lst) if entry else (None, None)


def dollars(entry, lst, tokens_in, tokens_out):
    over = entry.get("over")
    rate = over if (over and tokens_in > over["tokens"]) else entry
    times = (lst.get("more_tokens") or {}).get("times", 1.0)
    return (tokens_in * rate["in"] + tokens_out * rate["out"]) / 1_000_000 * times


def _date_words(iso):
    try:
        d = datetime.date.fromisoformat(iso)
        return "%s %d, %d" % (d.strftime("%b"), d.day, d.year)
    except (TypeError, ValueError):
        return str(iso)


def basis_for(provider, model):
    """The basis sentence and the price entry for this provider and model."""
    if provider.is_free_here(): return FREE_HERE, None, None
    if not provider.needs_key: return provider.basis, None, None          # none, claude_code, codex
    entry, lst = price_of(provider.id, model, getattr(provider, "host", lambda: "")())
    if not entry: return NOT_KNOWN, None, None
    return "%s as of %s" % (lst["name"], _date_words(entry["read_on"])), entry, lst


def estimate(provider, req):
    """Estimate for one request. Local arithmetic only."""
    tokens_in, most_out = count_tokens(req), int(req.most_output_tokens or 0)
    basis, entry, lst = basis_for(provider, provider.model_for(req.model))
    words, pictures = len(req.text.split()), len(req.pictures)
    pages = max(1, round(words / 500)) if words else 0
    parts = []
    if pages: parts.append(f"about {pages} page" + ("s" if pages != 1 else "") + " of text")
    if pictures: parts.append(f"{pictures} small picture" + ("s" if pictures != 1 else ""))
    low = high = None
    if provider.is_free_here():
        billing, line, low, high = "free", "Free: it runs on this computer.", 0.0, 0.0
    elif provider.id == "none":
        billing, line = "none", "Nothing is sent."
    elif not provider.needs_key:
        billing, line = "plan", "Nothing from the Studio. It uses your plan's allowance."
    else:
        billing, line = "pay_as_you_go", "Price not known for this model."
        if entry:
            low = round(dollars(entry, lst, tokens_in, 0), 4)
            high = round(dollars(entry, lst, tokens_in, most_out), 4)
            line = "At most about %s." % money(high)
    return Estimate(billing, tokens_in, most_out, words, pictures, " and ".join(parts) or "nothing",
                    low, high, line, basis)


def real_cost(provider, model, tokens_in, tokens_out):
    """The bill for a finished request from the same price list, or None when no price is known."""
    basis, entry, lst = basis_for(provider, model)
    if basis == FREE_HERE: return 0.0
    if not entry: return None
    return round(dollars(entry, lst, tokens_in, tokens_out), 6)


def money(usd):
    """Money in plain words: "31 cents", "less than 1 cent", "2 dollars and 5 cents"."""
    cents = int(round(usd * 100))
    if usd > 0 and cents < 1: return "less than 1 cent"
    if cents < 100: return "%d cent%s" % (cents, "" if cents == 1 else "s")
    d, c = divmod(cents, 100)
    words = "%d dollar%s" % (d, "" if d == 1 else "s")
    return words if not c else "%s and %d cent%s" % (words, c, "" if c == 1 else "s")


def sentence(est):
    """The one sentence shown before every send, in money first."""
    if est.usd_high is None:
        if est.basis == NOT_KNOWN:
            return "The price is not known. This sends about %d tokens and can get back at most %d." % (est.tokens_in, est.most_tokens_out)
        return "%s." % (est.basis[:1].upper() + est.basis[1:])
    if est.usd_high == 0: return "This costs nothing: it runs on this computer."
    return "This will cost at most about %s. (basis: %s)" % (money(est.usd_high), est.basis)


def read_use(project_folder):
    got, _ = atomic.read_json_or_bak(os.path.join(project_folder, USE_FILE), None)
    if not isinstance(got, dict): got = {}
    got.setdefault("total_usd", 0.0); got.setdefault("uses", [])
    return got


def record_use(project_folder, job, purpose, provider, model, sent, reply, when=None):
    """Add one send to `<project>/ai_use.json`. What was sent is named, never copied: the content is already in
    the project. Returns the new record."""
    basis, _, _ = basis_for(provider, model)
    use = {"when": when or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "job": job, "purpose": purpose,
           "provider": provider.id, "model": model, "to": provider.to_whom(), "sent": list(sent),
           "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out, "usd": None, "basis": basis}
    if provider.needs_key or provider.is_free_here():
        use["usd"] = reply.cost_usd
    elif reply.cost_usd is not None:
        use["worth_usd"] = reply.cost_usd            # a plan, not a bill: shown as "worth about", never added up
    if not reply.ok: use["failed"] = reply.error
    with _lock:
        data = read_use(project_folder)
        data["uses"].append(use)
        data["total_usd"] = round(sum(u.get("usd") or 0 for u in data["uses"]), 4)
        atomic.write_json(os.path.join(project_folder, USE_FILE), data)
    return use


def so_far(project_folder):
    """"AI for this video so far: about 27 cents"."""
    data = read_use(project_folder)
    if not data["uses"]: return "No AI has been used for this video."
    unknown = any(u.get("usd") is None and "worth_usd" not in u and not u.get("failed") for u in data["uses"])
    line = "AI for this video so far: about %s" % money(data["total_usd"])
    return line + (", plus sends with no known price." if unknown else ".")


class MonthlySpend:
    """The running total for paid requests. In-memory settings get an in-memory ledger."""

    def __init__(self, settings):
        self.settings = settings
        self.path = (os.path.join(os.path.dirname(settings.path), "ai_month.json")
                     if settings.path else None)
        self.data = {}
        self.lock = threading.Lock()
        self.capped = threading.Lock()

    def _month(self):
        month = datetime.date.today().strftime("%Y-%m")
        if self.path and os.path.exists(self.path):
            data, _ = atomic.read_json_or_bak(self.path, None)
            if not isinstance(data, dict) or "month" not in data or "total_usd" not in data:
                raise ValueError("The monthly spending record could not be read.")
            self.data = data
        if self.data.get("month") != month: self.data = {"month": month, "total_usd": 0.0}
        return self.data

    def send(self, provider, req, cancel):
        from .base import NoConsent, Reply, stopped

        limit = self.settings.get("ai.monthly_stop_usd")
        # With a stop, finish accounting for one send before admitting another.
        with self.capped if limit is not None else nullcontext():
            if limit is not None:
                with self.lock:
                    if self._month()["total_usd"] >= limit:
                        return Reply(False, stop="error", error="Your monthly spending stop has been reached.")
                if provider.estimate(req).usd_high is None:
                    return Reply(False, stop="error", error="The price is unknown, so the monthly stop cannot be applied.")
            if not provider._api.consent.holds(req.job_id):
                raise NoConsent("This job no longer has permission to send.")
            if stopped(cancel): return Reply(False, stop="error", error="Stopped before anything was sent.")
            reply = provider._send(req, cancel)
            if reply.cost_usd is not None:
                with self.lock:
                    data = self._month()
                    data["total_usd"] = round(data["total_usd"] + reply.cost_usd, 6)
                    if self.path: atomic.write_json(self.path, data)
            return reply
