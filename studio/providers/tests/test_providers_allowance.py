"""What is left of a ChatGPT plan is asked before every send. SPDX-License-Identifier: GPL-3.0-or-later"""
import copy
import json
import os
import threading
import time

import pytest

from studio.providers import allowance, kinds
from studio.providers.tests.test_providers_kinds import _new, _program, _req, _tmp

WEEK, FIVE_HOURS = 10080, 300
HELD, NONE_HELD = {"hasCredits": True, "unlimited": False, "balance": "1"}, {"hasCredits": False, "unlimited": False, "balance": None}


def _left(used=54, minutes=WEEK, credits=HELD, second=None, **more):
    """The shape Codex CLI 0.179.0 gave on Windows for a ChatGPT plan, with made-up figures."""
    one = {"limitId": "codex", "limitName": None, "normalModelSlug": None, "primary": {"usedPercent": used, "windowDurationMins": minutes, "resetsAt": 1798322336},
           "secondary": second, "credits": credits, "individualLimit": None, "spendControlReached": False, "planType": "pro", "rateLimitReachedType": None}
    return dict({"ordinaryUsageAllowed": True, "rateLimits": one, "rateLimitsByLimitId": {"codex": copy.deepcopy(one)},
                 "rateLimitResetCredits": {"availableCount": 1, "credits": None}, "accountId": "x", "rateLimitUpsell": None}, **more)


def _with(change, **more):
    a = _left(**more)
    for b in (a["rateLimits"], a["rateLimitsByLimitId"]["codex"]): b.update(change)
    return a


@pytest.mark.parametrize("answer, state", [
    (_left(), "ready"), (_left(89), "ready"), (_left(90), "nearly"),                               # a week
    (_left(79, FIVE_HOURS), "ready"), (_left(80, FIVE_HOURS), "nearly"), (_left(80, None), "nearly"),
    (_left(10, FIVE_HOURS, second={"usedPercent": 95, "windowDurationMins": WEEK}), "nearly"),
    (_left(88, WEEK, second={"usedPercent": 81, "windowDurationMins": FIVE_HOURS}), "nearly"),     # the fuller one is not the one that stops it
    (_left(99, credits=NONE_HELD), "ready"), (_left(100, credits=NONE_HELD), "used_up"),           # no credits: nothing can be spent
    (_left(95, credits=None), "nearly"), (_left(95, credits={"hasCredits": False, "unlimited": True}), "nearly"),
    (_left(10, ordinaryUsageAllowed=False), "used_up"), (_left(10, ordinaryUsageAllowed=None), "ready"),
    (_with({"rateLimitReachedType": "rate_limit_reached"}), "used_up"),
    (_with({"planType": "enterprise_cbp_usage_based"}), "billed_by_use"),
    (_with({"primary": None}), "unknown"), (_with({"primary": {"usedPercent": "54"}}), "unknown"), (_with({"primary": 5}), "unknown"), (_left(float("nan")), "unknown"),
    (_left(rateLimitsByLimitId=None), "ready"), (_left(rateLimits=None), "unknown"), ({}, "unknown"), (None, "unknown"),
])
def test_the_rule(answer, state):
    left = allowance.judge(answer)
    assert left.state == state and left.ok == (state == "ready") and bool(left.sentence) == (not left.ok), left


def test_a_limit_of_one_model_counts_for_that_model_only():
    a = _left()
    a["rateLimitsByLimitId"]["small"] = dict(_left(97)["rateLimits"], limitId="small", normalModelSlug="gpt-6-luna")
    assert allowance.judge(a, "gpt-6-luna").state == "nearly" and allowance.judge(a, "gpt-6.2-sol").ok
    assert allowance.judge(a, "default").sentence == allowance.judge(a).sentence == allowance.A_MODEL       # it may be that one
    a["rateLimitsByLimitId"]["small"].update(normalModelSlug=None, limitName="GPT-6 Luna")
    assert allowance.judge(a, "gpt-6-luna").state == "nearly" and allowance.judge(a, "gpt-6.2-sol").ok
    a["rateLimitsByLimitId"]["small"]["limitName"] = None                                                  # nobody can tell whose it is
    assert allowance.judge(a, "gpt-6.2-sol").state == "nearly"
    p, record = _codex(dict(a, rateLimitsByLimitId={"small": dict(_left(97)["rateLimits"], normalModelSlug="gpt-6-luna")}))
    assert not p.provider().complete(_req(model="gpt-6-luna")).ok and not os.path.exists(record)
    assert p.provider().complete(_req(model="gpt-6.2-sol")).ok and os.path.exists(record)


def test_a_stop_during_the_check_sends_nothing(monkeypatch):
    p, record = _codex(_left())
    stop, judge = threading.Event(), allowance.judge
    monkeypatch.setattr(allowance, "judge", lambda *a: stop.set() or judge(*a))
    r = p.provider().complete(_req(), cancel=stop)
    assert not r.ok and r.error == allowance.STOPPED and not os.path.exists(record)


def test_the_sentence_says_how_much_and_when_and_never_the_balance():
    left = allowance.judge(_left(93, credits=dict(HELD, balance="4321")))
    when = time.localtime(1798322336)
    assert left.sentence.startswith("93% of your ChatGPT plan's allowance is used, so this request was not sent.")
    assert left.sentence.endswith("at %s." % time.strftime("%H:%M", when)) and "4321" not in repr(left)


def _codex(answer):
    path = os.path.join(_tmp(), "left.json")
    with open(path, "w", encoding="utf-8") as f: json.dump(answer, f)
    record, cmd = _program("codex", "allowance=" + path)
    p = _new(**{"ai.provider": "codex"})
    p._all["codex"] = kinds.Codex(p, command=cmd)
    return p, record


def test_codex_sends_while_there_is_enough_left():
    p, record = _codex(_left())
    assert p.provider().complete(_req()).ok and os.path.exists(record)


@pytest.mark.parametrize("answer, stop, words", [
    (_left(93), "plan_limit", "can spend your ChatGPT credits"), (_left(100), "plan_limit", "used up"),
    ("refused", "error", "could not say"), ("old program", "error", "could not say")])
def test_codex_sends_nothing_when_a_request_could_spend_credits(answer, stop, words):
    p, record = _codex(answer)
    r = p.provider().complete(_req())
    assert not r.ok and r.stop == stop and words in r.error and "was not sent" in r.error and not os.path.exists(record)


def test_a_silent_program_and_a_stop_are_not_waited_for():
    p, _ = _codex("silent")
    t0 = time.monotonic()
    assert allowance.check(p.provider()._cmd(), timeout=0.5).state == "unknown"
    calls = []
    assert p.provider().allowance(cancel=lambda: calls.append(1) or len(calls) > 3).state == "stopped"
    assert allowance.check(["a-program-that-is-not-on-this-computer"]).state == "unknown"
    assert time.monotonic() - t0 < 15
