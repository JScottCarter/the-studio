"""The api matches the stand-in, the consent gate, the estimate and the price list. SPDX-License-Identifier: GPL-3.0-or-later"""
import dataclasses
import datetime
import inspect
import json
import os
import time

from studio.core.fakes import fake_providers as fake
from studio.providers import api, cost
from studio.settings import api as settings_api
from studio.settings.keys import Keys, MemoryBackend


def _new(keys=True, **settings):
    return api.Providers(settings, Keys(MemoryBackend() if keys else None))


def test_the_api_presents_the_stand_ins_names():
    for name in ("READY", "NEEDS_KEY", "NEEDS_SIGN_IN", "NOT_INSTALLED", "CANNOT_REACH", "STATES", "GROUP_HERE", "GROUP_NONE",
                 "GROUP_ADVANCED", "PROVIDER_IDS", "REVIEWERS", "DEFAULT_SETTINGS"):
        assert getattr(api, name) == getattr(fake, name), name
    assert api.SPENDING_WARNING
    for name in ("Status", "Model", "Request", "Reply", "Estimate"):
        mine = [(f.name, f.default) for f in dataclasses.fields(getattr(api, name))]
        theirs = [(f.name, f.default) for f in dataclasses.fields(getattr(fake, name))]
        assert [m[0] for m in mine] == [t[0] for t in theirs], name
        assert all(m[1] == t[1] or m[1] is dataclasses.MISSING for m, t in zip(mine, theirs)), name
    public = ("choices", "current", "choose", "models", "estimate", "check", "ai_on",
              "open_job", "allow", "close_job", "refresh", "signals")
    for name in public:
        assert inspect.signature(getattr(api, name)) == inspect.signature(getattr(fake, name))
    for name in ("Choice", "CheckResult", "AiForJob"):
        assert list(getattr(api, name).__dataclass_fields__) == list(getattr(fake, name).__dataclass_fields__)
    assert api.BILLINGS == fake.BILLINGS
    assert settings_api.Settings is api.Settings


def test_choices_and_estimates_follow_amendment_6():
    p, f = _new(), fake.FakeProviders()
    assert [c.id for c in p.choices()] == list(fake.PROVIDER_IDS)
    for choice, expected in zip(p.choices(), f.choices()):
        for field in ("name", "group", "billing", "needs_key", "chosen"):
            assert getattr(choice, field) == getattr(expected, field)
        p.choose(choice.id)
        assert p.current().chosen and p.current().id == choice.id
        assert p.models() == p.models(choice.id)
        e = p.estimate(api.Request("sample", "broll", text="hello world", pictures=[b"jpeg"]))
        assert (e.billing, e.words, e.pictures, e.size_line) == (
            choice.billing, 2, 1, "about 1 page of text and 1 small picture")
        if choice.billing == "plan":
            assert e.cost_line == fake.PLAN_LINE and e.basis == fake.PLAN_BASIS and e.usd_high is None


def test_no_ai_is_the_default_never_sends_and_a_bad_settings_value_is_no_ai():
    p = _new()
    assert p.current().id == "none" and not p.ai_on() and p.status().state == api.READY
    p.consent.allow("job1")
    try:
        p.provider().complete(api.Request("job1", "broll", text="x")); assert False
    except api.NoConsent:
        pass
    p.consent.allow("test")
    assert not p.test().ok
    p.settings._put("ai.provider", "skynet")                      # as if the file had been edited by hand
    assert p.current().id == "none" and not p.ai_on()


def test_nothing_is_sent_without_a_yes_for_that_job_and_a_yes_is_one_job():
    p = _new(**{"ai.provider": "anthropic"}); p.keys.save("anthropic", "made-up")
    for provider in map(p.get, api.PROVIDER_IDS):
        try:
            provider.complete(api.Request("job-a", "review:qa", text="hello")); assert False, provider.id
        except api.NoConsent:
            pass
    p.consent.allow("job-b")                                      # a yes for another job is not a yes for this one
    try:
        p.provider().complete(api.Request("job-a", "review:qa", text="hello")); assert False
    except api.NoConsent:
        pass
    assert p.consent.holds("job-b") and not p.consent.holds("job-a")
    p.consent.end("job-b")
    assert not p.consent.holds("job-b")
    assert not api.Providers({"ai.provider": "anthropic"}).consent.holds("job-b")      # never remembered, never in settings


def test_check_my_ai_needs_its_own_yes_each_time():
    p = _new(**{"ai.provider": "anthropic"}); p.keys.save("anthropic", "made-up")
    p.get("anthropic")._send = lambda req, cancel: api.Reply(True, text="ready", tokens_in=9, tokens_out=1)
    try:
        p.test(); assert False
    except api.NoConsent:
        pass
    p.consent.allow("test")
    r = p.test()
    assert r.ok and r.text == "ready"
    try:
        p.test(); assert False                                    # the yes was used up
    except api.NoConsent:
        pass


def test_a_key_provider_with_no_key_or_no_keychain_says_so():
    p = _new(**{"ai.provider": "gemini"})
    st = p.status()
    assert st.state == api.NEEDS_KEY and st.next_step
    p.consent.allow("j")
    r = p.provider().complete(api.Request("j", "music", text="x"))
    assert not r.ok and r.stop == "error" and r.error == st.sentence
    q = _new(keys=False, **{"ai.provider": "anthropic"})
    st = q.status()
    assert st.state == api.NEEDS_KEY and "keychain" in st.sentence and "No AI" in st.next_step


def test_the_estimate_is_arithmetic_with_a_price_from_the_list_or_price_not_known():
    p = _new(**{"ai.provider": "anthropic", "ai.model": "sonnet"})
    req = api.Request("j", "review:colorist", text="a" * 400000, pictures=[b"jpg", b"jpg"], most_output_tokens=10000)
    e = p.estimate(req)
    assert e.tokens_in == 100000 + 2 * 1300 and e.most_tokens_out == 10000
    entry = cost.prices()["providers"]["anthropic"]["models"]["claude-sonnet-5-5"]
    times = cost.prices()["providers"]["anthropic"]["more_tokens"]["times"]
    assert abs(e.usd_high - (102600 * entry["in"] + 10000 * entry["out"]) / 1e6 * times) < 1e-4 and 0 < e.usd_low < e.usd_high
    assert e.basis.startswith("Anthropic's price list as of ") and "2026" in e.basis
    s = p.cost_sentence(e)
    assert s.startswith("This will cost at most about ") and "cent" in s and "basis: Anthropic's price list" in s
    p.settings.set("ai.model", "a-model-nobody-priced")
    e = p.estimate(req)
    assert e.usd_low is None and e.usd_high is None and e.basis == "price not known" and e.tokens_in == 102600
    assert "price is not known" in p.cost_sentence(e) and "102600" in p.cost_sentence(e)


def test_the_basis_sentences_for_a_plan_a_local_model_and_another_service():
    req = api.Request("j", "broll", text="word " * 800)
    for pid, words in (("claude_code", "counts toward the plan you already have"),
                       ("codex", "counts toward the plan you already have"), ("none", "nothing is sent")):
        e = _new(**{"ai.provider": pid}).estimate(req)
        assert (e.usd_low, e.usd_high, e.basis) == (None, None, words), pid
    local = _new(**{"ai.provider": "local", "ai.base_url": "http://localhost:11434/v1", "ai.model": "llava"})
    e = local.estimate(req)
    assert (e.usd_low, e.usd_high, e.basis) == (0.0, 0.0, "free: runs on this computer")
    assert "costs nothing" in local.cost_sentence(e)
    openai = _new(**{"ai.provider": "openai_compat", "ai.model": "gpt-6.2-sol"})
    assert openai.estimate(req).basis.startswith("OpenAI's price list as of ") and openai.estimate(req).usd_high > 0
    other = _new(**{"ai.provider": "openai_compat", "ai.base_url": "https://some.other.example/v1", "ai.model": "gpt-6.2-sol"})
    assert other.estimate(req).basis == "price not known"          # the same name at another service is not OpenAI's price


def test_a_dearer_price_above_a_prompt_length_is_used():
    entry = {"in": 1.0, "out": 2.0, "over": {"tokens": 100, "in": 10.0, "out": 20.0}}
    assert cost.dollars(entry, {}, 100, 0) == 100 / 1e6 and cost.dollars(entry, {}, 101, 0) == 1010 / 1e6
    assert cost.money(0.31) == "31 cents" and cost.money(0.01) == "1 cent" and cost.money(0.001) == "less than 1 cent"
    assert cost.money(2.05) == "2 dollars and 5 cents" and cost.money(1.0) == "1 dollar"


def test_a_full_size_frame_counts_more_than_a_sheet_picture():
    def jpeg(width):                                              # the smallest header that says how wide it is
        return b"\xff\xd8\xff\xe0\x00\x04\x00\x00\xff\xc0\x00\x11\x08" + (600).to_bytes(2, "big") + width.to_bytes(2, "big") + b"\x03" + b"\x00" * 9
    assert api.count_tokens(api.Request("j", "review:qa", text="abcd" * 10, pictures=[jpeg(1100), jpeg(1568), b"not a jpeg"])) == 10 + 1300 + 2100 + 1300


def test_every_number_in_prices_json_has_a_page_and_a_date():
    data = json.load(open(cost.PRICES_FILE, encoding="utf-8"))
    own_pages = {"anthropic": "https://platform.claude.com/", "openai_compat": "https://developers.openai.com/", "gemini": "https://aistudio.google.com/"}
    assert set(data["providers"]) == set(own_pages)

    def check(entry, where):
        assert entry["page"].startswith(own_pages[where]), entry
        datetime.date.fromisoformat(entry["read_on"])
    count = 0
    for pid, lst in data["providers"].items():
        check(lst, pid)
        if "more_tokens" in lst: check(lst["more_tokens"], pid); assert lst["more_tokens"]["times"] >= 1
        for model, entry in lst["models"].items():
            check(entry, pid)
            for rate in (entry, entry.get("over") or entry):
                assert isinstance(rate["in"], (int, float)) and isinstance(rate["out"], (int, float)) and 0 < rate["in"] <= rate["out"], model
            count += 1
    assert count >= 3
    text = open(cost.PRICES_FILE, encoding="utf-8").read()
    assert "\u2014" not in text


def test_choose_sets_the_provider_and_the_model_and_a_changed_address_forgets_the_key():
    p, seen = _new(), []
    p.settings.changed.connect(lambda path, value: seen.append(path))
    p.choose("openai_compat", "gpt-6.2-sol")
    assert p.current().id == "openai_compat" and p.settings.get("ai.model") == "gpt-6.2-sol" and seen == ["ai.provider", "ai.model"]
    p.keys.save("openai_compat", "made-up-key-for-openai")
    p.settings.set("ai.base_url", "https://api.openai.com/v1")     # no address meant OpenAI's own: the same host, the key stays
    assert p.keys.has("openai_compat")
    p.settings.set("ai.base_url", "https://elsewhere.example/v1")
    assert not p.keys.has("openai_compat")                         # a key is never carried to an address it was not saved for


def test_the_default_set_is_not_made_on_import():
    assert api._made == [] and settings_api._made == {}            # no test may open the person's own settings or keychain


def test_refresh_and_explicit_check_deliver_on_the_ui_thread(monkeypatch):
    import threading
    import time
    import pytest
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    owner = threading.get_ident()
    p = _new()
    probes, changes, checks = [], [], []
    def probe():
        probes.append(threading.get_ident())
        return ["stand-in"]
    def wait_for(results):
        end = time.monotonic() + 3
        while not results and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.002)
        assert results

    monkeypatch.setattr(p.get("claude_code"), "_cmd", probe)
    monkeypatch.setattr(p.get("codex"), "_cmd", lambda: None)
    p.keys.save("anthropic", "stand-in")
    signals = p.signals()
    assert signals is p.signals()
    signals.choices_changed.connect(lambda: changes.append(threading.get_ident()))
    signals.checked.connect(lambda r: checks.append((threading.get_ident(), r)))
    assert p.current().id == "none" and not p.choices()[0].installed and not probes
    p.refresh()
    wait_for(changes)
    assert probes and owner not in probes and changes == [owner]
    assert p.choices()[0].installed and p.choices()[4].has_key
    with pytest.raises(api.NoConsent): p.check()
    p.check(yes=True)
    wait_for(checks)
    thread, result = checks.pop()
    assert thread == owner and result.provider == "none" and not result.ok
    sent = []
    def answer(req, cancel):
        sent.append((threading.get_ident(), req))
        return api.Reply(True, text="ready")
    monkeypatch.setattr(p.get("claude_code"), "status", lambda: api.Status(api.READY, "ready"))
    monkeypatch.setattr(p.get("claude_code"), "_send", answer)
    p.check("claude_code", yes=True)
    wait_for(checks)
    assert checks[0][0] == owner and checks[0][1].ok and p.choices()[0].signed_in
    thread, req = sent[0]
    assert thread != owner and req.text == "Reply with the word ready." and not req.pictures
    assert not p.consent.holds(req.job_id)


def test_look_again_after_a_refused_sign_in_lets_the_person_try_again(monkeypatch):
    """The test sentence was refused, the person signs in and presses "Look again" as the page says: it must not stay "not signed in"."""
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([]); p = _new(**{"ai.provider": "claude_code"})
    monkeypatch.setattr(type(p.get("claude_code")), "_cmd", lambda self: ["there"])
    mine = lambda: next(c for c in p.choices() if c.id == "claude_code")

    def look():
        said = []; slot = lambda: said.append(1); p.signals().choices_changed.connect(slot); p.refresh(); end = time.monotonic() + 5
        while not said and time.monotonic() < end: app.processEvents(); time.sleep(.01)
        assert said; p.signals().choices_changed.disconnect(slot)
    look(); assert mine().state == api.READY
    refused = api.Status(api.NEEDS_SIGN_IN, "Claude Code says it is not signed in.", "Sign in.")
    p._apply_check(api.CheckResult("claude_code", False, refused.sentence, "", 0), refused); assert mine().state == api.NEEDS_SIGN_IN
    look(); assert mine().state == api.READY and mine().signed_in is None
    p._apply_check(api.CheckResult("claude_code", True, "It answered.", "", 0), api.Status(api.READY, "Ready.")); look(); assert mine().signed_in is True


def test_local_rejects_external_addresses_before_transport(monkeypatch):
    from studio.providers import kinds
    def unexpected(*args, **kwargs):
        raise AssertionError("No transport expected")
    monkeypatch.setattr(kinds, "post_json", unexpected)
    p = _new(**{"ai.provider": "local", "ai.base_url": "https://external.example/v1"})
    p.consent.allow("job")
    assert p.current().state == api.CANNOT_REACH
    assert not p.provider().complete(api.Request("job", "test")).ok
    assert not p.current().needs_key


def test_public_settings_and_key_functions_share_the_app_services(tmp_path, monkeypatch):
    from studio.settings import keys
    settings = api.Settings(tmp_path / "settings.json")
    vault = Keys(MemoryBackend())
    monkeypatch.setattr(settings_api, "_made", {"settings": settings, "keys": vault})
    signals = settings_api.signals()
    changes = []
    signals.changed.connect(lambda path, value: changes.append((path, value)))
    settings_api.set("ai.provider", "local")
    settings_api.set("ai.provider", "local")
    assert settings_api.signals() is signals and changes == [("ai.provider", "local")]
    assert settings_api.get("ai.provider") == "local" and settings_api.get("ai.monthly_stop_usd") is None
    keys.save("anthropic", "stand-in")
    assert keys.has("anthropic") and vault.read("anthropic") == "stand-in"
    keys.forget("anthropic")
    assert not keys.has("anthropic")
