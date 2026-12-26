"""The providers and settings interfaces of amendments 1, 6 and 7, as the fake gives them.
SPDX-License-Identifier: GPL-3.0-or-later"""
import dataclasses
import time
import unittest

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("PySide6 is not installed")

from studio.core.fakes import fake_providers as fp

_app = QApplication.instance() or QApplication([])


def _new(**settings):
    return fp.FakeProviders(settings)


def _pump(until, seconds=5.0):
    end = time.time() + seconds
    while not until() and time.time() < end:
        _app.processEvents(); time.sleep(0.001)
    _app.processEvents()
    assert until(), "timed out"


def _by_id(p):
    return {c.id: c for c in p.choices()}


def test_the_types_have_exactly_the_contracts_fields():
    names = lambda c: [f.name for f in dataclasses.fields(c)]
    assert names(fp.Choice) == ["id", "name", "group", "billing", "installed", "signed_in", "needs_key", "has_key", "state",
                                "sentence", "next_step", "cost_line", "chosen"]
    assert names(fp.Estimate) == ["billing", "tokens_in", "most_tokens_out", "words", "pictures", "size_line", "usd_low",
                                  "usd_high", "cost_line", "basis"]
    assert names(fp.CheckResult) == ["provider", "ok", "sentence", "next_step", "seconds"]
    assert names(fp.AiForJob) == ["provider", "relay_url", "relay_token", "model"]
    for name in ("choices", "refresh", "current", "choose", "models", "estimate", "check", "ai_on", "open_job", "allow",
                 "close_job", "signals"):
        assert callable(getattr(fp, name)), name
    assert fp.signals() is fp.signals() and fp.settings.get("schema") == 1 and fp.current().id == fp.settings.get("ai.provider")


def test_the_list_is_in_the_order_the_person_sees_it():
    cs = _new().choices()
    assert [c.id for c in cs] == ["claude_code", "codex", "none", "local", "anthropic", "openai_compat", "gemini"]
    assert [c.group for c in cs] == ["on_this_computer"] * 2 + ["none"] + ["advanced"] * 4
    assert [c.billing for c in cs] == ["plan", "plan", "none", "free", "pay_as_you_go", "pay_as_you_go", "pay_as_you_go"]
    assert [c.needs_key for c in cs] == [False, False, False, False, True, True, True]
    assert [c.name for c in cs][:3] == ["Claude Code CLI", "Codex CLI", "No AI"]
    assert all("pay as you go" in c.name for c in cs[4:]) and all(c.sentence and c.cost_line for c in cs)
    assert [c.chosen for c in cs] == [False, False, True, False, False, False, False]         # No AI until the person picks
    assert fp.SPENDING_WARNING


def test_the_two_apps_say_found_or_not_found_and_signed_in_or_not():
    p, seen = _new(), []
    p.signals().choices_changed.connect(lambda: seen.append(1))
    c = _by_id(p)
    assert (c["claude_code"].installed, c["claude_code"].signed_in, c["claude_code"].state) == (True, True, "ready")
    assert c["claude_code"].sentence == "Found." and c["none"].installed is None and c["anthropic"].signed_in is None
    p.set_app("codex", installed=False)
    c = _by_id(p)["codex"]
    assert (c.installed, c.signed_in, c.state, c.sentence) == (False, None, "not_installed", "Not found on this computer.") and c.next_step
    p.set_app("codex", installed=True, signed_in=False)
    c = _by_id(p)["codex"]
    assert (c.installed, c.signed_in, c.state) == (True, False, "needs_sign_in") and "sign in" in c.next_step
    p.set_app("codex", installed=True, signed_in=None)                       # found; not known until checked
    c = _by_id(p)["codex"]
    assert c.signed_in is None and c.state == "ready" and "Check my AI" in c.sentence
    assert len(seen) == 3
    for state in fp.STATES:
        p.set_state("claude_code", state)
        assert _by_id(p)["claude_code"].state == state
    try:
        p.set_app("anthropic", True); assert False
    except ValueError:
        pass


def test_choose_writes_settings_and_tells_the_rooms():
    p, seen, changed = _new(), [], []
    p.signals().choices_changed.connect(lambda: seen.append(1))
    p.settings.signals().changed.connect(lambda path, value: changed.append((path, value)))
    assert p.current().id == "none" and not p.ai_on()
    p.choose("codex")
    assert p.current().id == "codex" and p.current().chosen and p.ai_on() and seen
    assert changed == [("ai.provider", "codex")] and p.settings.get("ai.model") == ""
    p.choose("claude_code", "opus")
    assert changed[1:] == [("ai.provider", "claude_code"), ("ai.model", "opus")]
    try:
        p.choose("skynet"); assert False
    except ValueError:
        pass


def test_settings_get_set_and_changed():
    p, seen = _new(), []
    s = p.settings
    s.signals().changed.connect(lambda path, value: seen.append((path, value)))
    everything = s.get()
    assert everything["schema"] == 1 and everything["ai"]["monthly_stop_usd"] is None
    assert everything["edit"] == {"fix_rounds": 3, "shapes": ["16x9", "9x16"], "look": "none"}
    everything["ai"]["provider"] = "gemini"                                  # a copy: changing it changes nothing
    assert s.get("ai.provider") == "none" and s.get("no.such.path") is None and s.get("no.such", 7) == 7
    s.set("edit.look", "style:dramatic"); s.set("edit.look", "style:dramatic")        # the same value: no signal
    s.set("later.field", 5)                                                  # unknown fields are kept
    s.set("ai.monthly_stop_usd", 10)
    assert seen == [("edit.look", "style:dramatic"), ("later.field", 5), ("ai.monthly_stop_usd", 10)]
    try:
        s.set("ai.provider", "skynet"); assert False
    except ValueError:
        pass
    assert s.get("ai.provider") == "none"


def test_keys_are_saved_asked_about_and_forgotten_never_shown():
    p = _new(**{"ai.provider": "anthropic"})
    assert p.current().state == "needs_key" and not p.current().has_key and p.current().next_step
    p.keys.save("anthropic", "  made-up-key-for-a-test  ")
    assert p.keys.has("anthropic") and p.current().state == "ready" and p.current().has_key
    assert "made-up-key" not in repr(p.choices())
    p.keys.forget("anthropic")
    assert p.current().state == "needs_key"
    try:
        p.keys.save("gemini", "   "); assert False
    except ValueError:
        pass


def test_a_local_ai_needs_an_address_on_this_computer_and_no_key():
    p = _new(**{"ai.provider": "local"})
    assert p.current().state != "ready" and not p.current().needs_key
    for url in ("http://localhost:11434/v1", "http://127.0.0.1:1234/v1", "http://[::1]:8080/v1"):
        p.settings.set("ai.base_url", url)
        assert p.current().state == "ready", url
    for url in ("https://api.example.com/v1", "http://localhost.example.com/v1", ""):
        p.settings.set("ai.base_url", url)
        assert p.current().state != "ready", url


def test_estimate_on_a_plan_gives_the_size_and_no_money():
    req = fp.Request("j", "review:qa", model="sonnet", text="word " * 3000, pictures=[b"1", b"2"], most_output_tokens=3000)
    for provider in ("claude_code", "codex"):
        e = _new(**{"ai.provider": provider}).estimate(req)
        assert e.billing == "plan" and e.usd_low is None and e.usd_high is None
        assert e.cost_line == "Nothing from the Studio. It uses your plan's allowance."
        assert e.basis == "counts toward the plan you already have"
        assert (e.tokens_in, e.most_tokens_out, e.words, e.pictures) == (15000 // 4 + 2 * 1300, 3000, 3000, 2)
        assert e.size_line == "about 6 pages of text and 2 small pictures"


def test_estimate_with_a_key_gives_a_figure_and_never_a_guess():
    p = _new(**{"ai.provider": "anthropic"})
    req = fp.Request("j", "review:qa", model="sonnet", text="word " * 3000, pictures=[b"1"], most_output_tokens=3000)
    e = p.estimate(req)
    assert e.billing == "pay_as_you_go" and e.usd_low is not None and 0 < e.usd_low < e.usd_high
    assert e.cost_line.startswith("At most about ") and "cent" in e.cost_line and "made-up" in e.basis
    assert e.size_line == "about 6 pages of text and 1 small picture"
    e = p.estimate(dataclasses.replace(req, model="a-model-with-no-price"))
    assert e.usd_low is None and e.usd_high is None and e.cost_line == "Price not known for this model." and e.tokens_in > 0
    assert fp.money_line(0.31) == "At most about 31 cents." and fp.money_line(2.5) == "At most about $2.50."
    p.choose("local"); p.settings.set("ai.base_url", "http://localhost:11434/v1")
    e = p.estimate(req)
    assert (e.billing, e.usd_low, e.usd_high, e.cost_line) == ("free", 0.0, 0.0, "Free: it runs on this computer.")
    e = _new().estimate(req)
    assert e.billing == "none" and e.usd_high is None


def test_check_my_ai_returns_at_once_and_answers_by_signal():
    p, got = _new(**{"ai.provider": "codex"}), []
    p.signals().checked.connect(got.append)
    p.set_app("codex", installed=True, signed_in=None)
    try:
        p.check(); assert False                                               # the button press is its yes
    except fp.NoConsent:
        pass
    assert p.check(yes=True) is None and got == []                           # it did not block
    _pump(lambda: got)
    assert got[0] == fp.CheckResult("codex", True, "It answered.", "", 0.0)
    assert p.current().signed_in is True and p.current().sentence == "Found."
    assert not p.holds_yes("test")                                           # the yes was for that one check
    p.set_app("codex", installed=False); got.clear()
    p.check(yes=True); _pump(lambda: got)
    assert not got[0].ok and got[0].sentence == "Not found on this computer." and got[0].next_step
    got.clear(); p.check("none", yes=True); _pump(lambda: got)
    assert got[0] == fp.CheckResult("none", False, "No AI is chosen: there is nothing to check.", "", 0.0)
    got.clear(); p.check("claude_code", yes=True); _pump(lambda: got)        # any provider can be checked, not only the chosen one
    assert got[0].provider == "claude_code" and got[0].ok


def test_refresh_looks_again_without_blocking():
    p, seen = _new(), []
    p.signals().choices_changed.connect(lambda: seen.append(1))
    assert p.refresh() is None and seen == []
    _pump(lambda: seen)


def test_the_runner_opens_a_job_gets_a_yes_and_closes_it():
    p = _new(**{"ai.provider": "claude_code", "ai.model": "opus"})
    job = "20261219-153100-review"
    ai = p.open_job(job)
    assert ai.provider == "claude_code" and ai.model == "opus" and ai.relay_url.startswith("http://127.0.0.1:") and len(ai.relay_token) >= 16
    assert p.open_job("another").relay_token != ai.relay_token               # a fresh word for each job
    req = fp.Request(job, "review:colorist", model="opus", text="a" * 4000, pictures=[b"jpg", b"jpg"])
    try:
        p.provider().complete(req); assert False                             # opened is not a yes
    except fp.NoConsent:
        pass
    p.allow("another")
    try:
        p.provider().complete(req); assert False                             # a yes belongs to one job
    except fp.NoConsent:
        pass
    assert p.provider().sent == []
    p.allow(job)
    r = p.provider().complete(req)
    assert r.ok and r.stop == "end" and r.tokens_in == 1000 + 2 * 1300 and r.cost_usd is None and r.model_used == "opus"
    p.close_job(job)
    try:
        p.provider().complete(req); assert False                             # and it is not remembered
    except fp.NoConsent:
        pass
    try:
        p.allow("never-opened"); assert False
    except KeyError:
        pass


def test_no_ai_never_sends_whatever_anyone_does():
    p = _new()
    ai = p.open_job("j1")
    assert ai == fp.AiForJob("none", None, None, None)
    p.allow("j1")
    assert not p.holds_yes("j1")
    try:
        p.provider().complete(fp.Request("j1", "broll", text="x")); assert False
    except fp.NoConsent:
        pass
    assert not p.ai_on() and p.models() == []


def test_a_used_up_plan_is_said_plainly():
    p = _new(**{"ai.provider": "claude_code"})
    p.open_job("j"); p.allow("j"); p.use_up_plan("claude_code")
    r = p.provider().complete(fp.Request("j", "broll", text="x"))
    assert not r.ok and r.stop == "plan_limit" and r.error == "Your plan's allowance is used up. The Studio carried on without AI."


def test_models():
    p = _new(**{"ai.provider": "claude_code"})
    assert [m.id for m in p.models()] == ["sonnet", "opus", "haiku"] and all(m.takes_pictures for m in p.models())
    assert [m.id for m in p.models("codex")] == ["default", "gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"]
