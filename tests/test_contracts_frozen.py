"""The contracts are frozen at version 1; changes go in AMENDMENTS.md. SPDX-License-Identifier: GPL-3.0-or-later"""
import hashlib
import os

HERE = os.path.dirname(os.path.abspath(__file__))
CONTRACTS = os.path.join(os.path.dirname(HERE), "docs", "contracts")
DECISION = "a way without a key comes first, through Claude Code or Codex on the person's own computer"


def test_the_three_contracts_are_as_frozen():
    rows = [l.split("  ", 1) for l in open(os.path.join(CONTRACTS, "HASHES.txt"), encoding="utf-8").read().splitlines()
            if l.strip() and not l.startswith("#")]
    assert sorted(name for _, name in rows) == ["CONTRACT_jobs.md", "CONTRACT_project.md", "CONTRACT_settings_providers.md"]
    for digest, name in rows:
        with open(os.path.join(CONTRACTS, name), "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == digest, \
                name + " was edited. A contract is changed by an amendment in AMENDMENTS.md, not in place"


def test_amendment_1_keeps_the_owners_decision_and_adds_codex():
    text = open(os.path.join(CONTRACTS, "AMENDMENTS.md"), encoding="utf-8").read()
    assert "## Amendment 1" in text and DECISION in text
    assert "`codex`" in text and "Advanced" in text and "spending warning" in text and '"No AI" stays a full choice' in text


def test_every_amendment_is_there_dated_and_says_why():
    text = open(os.path.join(CONTRACTS, "AMENDMENTS.md"), encoding="utf-8").read()
    for n in range(1, 11):
        head = "## Amendment %d (Dec 19, 2026)" % n
        assert head in text, head
        assert text.count("## Amendment %d (" % n) == 1, "amendment %d appears twice" % n
        body = text.split(head, 1)[1].split("\n## ", 1)[0]
        assert "**Changes:**" in body, n
        assert n in (1, 2) or "\nWhy: " in body, n
    assert "~/Library/Caches/Studio" in text and "def start(project: str, kind: str, params: dict) -> JobId" in text
    assert "stream C verifies" in text.lower().replace("stream c", "stream C") and "## Not settled" in text


def test_the_fakes_follow_the_amended_provider_list():
    import unittest
    try:
        from studio.core.fakes import fake_providers
    except ImportError:
        raise unittest.SkipTest("PySide6 is not installed")
    assert fake_providers.PROVIDER_IDS == ("claude_code", "codex", "none", "local", "anthropic", "openai_compat", "gemini")
