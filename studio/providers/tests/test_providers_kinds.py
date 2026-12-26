"""Each provider against a stand-in on 127.0.0.1, and the clean environment. SPDX-License-Identifier: GPL-3.0-or-later

No real service is reached and no real key exists here. The `claude` and `codex` programs are never run: a
stand-in script takes their place.
"""
import base64
import json
import os
import pytest
import socket
import sys
import tempfile

from studio.providers import api, env, kinds
from studio.providers.tests.standin import Standin
from studio.settings.keys import Keys, MemoryBackend

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(HERE, "fake_program.py")
KEY = "made-up-key-9d41f0aa77c2-for-the-stand-in"
JPEG = b"\xff\xd8\xff\xe0 a picture \xff\xd9"


@pytest.mark.skipif(os.name != "nt", reason="T3 Windows CLI layout")
def test_codex_discovery_prefers_path_then_latest_numeric_version(tmp_path, monkeypatch):
    provider = _new().get("codex")
    monkeypatch.setattr(kinds.Path, "home", lambda: tmp_path)
    for version in ("0.99.0", "0.179.0", "latest"):
        exe = tmp_path / ".t3/tools/codex" / version / "bin/codex.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
    monkeypatch.setattr(kinds.shutil, "which", lambda name: None)
    assert provider._cmd() == [str(tmp_path / ".t3/tools/codex/0.179.0/bin/codex.exe")]
    monkeypatch.setattr(kinds.shutil, "which", lambda name: "preferred.exe")
    assert provider._cmd() == ["preferred.exe"]


def _tmp():
    return tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))


def _new(**settings):
    p = api.Providers(settings, Keys(MemoryBackend()))
    p.consent.allow("job")
    return p


def _req(**kw):
    return api.Request("job", kw.pop("purpose", "review:colorist"), text=kw.pop("text", "What is in the pictures?"), **kw)


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    return port


# ---- anthropic ---------------------------------------------------------------------------------------------------
def test_anthropic_against_the_stand_in():
    with Standin(reply="two frames of a desk", key=KEY, tokens_in=4000, tokens_out=50) as srv:
        p = _new(**{"ai.provider": "anthropic", "ai.model": "sonnet"})
        p._all["anthropic"] = kinds.Anthropic(p, base=srv.url)
        p.keys.save("anthropic", KEY)
        assert p.status().state == api.READY
        r = p.provider().complete(_req(pictures=[JPEG, JPEG], most_output_tokens=900))
        assert r.ok and r.text == "two frames of a desk" and r.stop == "end" and (r.tokens_in, r.tokens_out) == (4000, 50)
        assert r.model_used == "claude-sonnet-5-5" and r.cost_usd is not None and r.cost_usd > 0 and r.error == ""
        sent = srv.posts()[0]
        assert sent["path"] == "/v1/messages" and sent["headers"]["x-api-key"] == KEY and sent["headers"]["anthropic-version"] == "2026-10-21"
        body = sent["body"]
        assert body["model"] == "claude-sonnet-5-5" and body["max_tokens"] == 900
        content = body["messages"][0]["content"]                   # pictures as base64 JPEG, then the text
        assert [c["type"] for c in content] == ["image", "image", "text"] and content[2]["text"] == "What is in the pictures?"
        assert content[0]["source"] == {"type": "base64", "media_type": "image/jpeg", "data": base64.standard_b64encode(JPEG).decode()}
        srv.stop_anthropic = "max_tokens"
        assert p.provider().complete(_req()).stop == "length"
        srv.stop_anthropic = "refusal"
        r = p.provider().complete(_req())
        assert not r.ok and r.stop == "refused" and r.error


def test_a_wrong_key_and_an_unreachable_service_give_plain_sentences_without_the_key():
    with Standin(key="another key") as srv:
        p = _new(**{"ai.provider": "anthropic"})
        p._all["anthropic"] = kinds.Anthropic(p, base=srv.url)
        p.keys.save("anthropic", KEY)
        r = p.provider().complete(_req())
        assert not r.ok and r.stop == "error" and "did not accept the key" in r.error and KEY not in r.error
        srv.key, srv.fail = None, 529
        r = p.provider().complete(_req())
        assert not r.ok and "529" in r.error and "told to fail" in r.error
    p._all["anthropic"] = kinds.Anthropic(p, base="http://127.0.0.1:%d" % _free_port())
    r = p.provider().complete(_req())
    assert not r.ok and "could not be reached" in r.error and KEY not in r.error


# ---- openai_compat -----------------------------------------------------------------------------------------------
def test_openai_with_a_key_against_the_stand_in():
    with Standin(reply="ready", key=KEY, tokens_in=1200, tokens_out=3) as srv:
        p = _new(**{"ai.provider": "openai_compat", "ai.model": "gpt-6.2-sol"})
        p._all["openai_compat"] = kinds.OpenAICompat(p, base=srv.url + "/v1")
        assert p.status().state == api.NEEDS_KEY
        p.keys.save("openai_compat", KEY)
        assert p.status().state == api.READY
        r = p.provider().complete(_req(pictures=[JPEG]))
        assert r.ok and r.text == "ready" and (r.tokens_in, r.tokens_out) == (1200, 3) and r.cost_usd > 0
        sent = srv.posts()[0]
        assert sent["path"] == "/v1/chat/completions" and sent["headers"]["authorization"] == "Bearer " + KEY
        content = sent["body"]["messages"][0]["content"]           # the form review_run.py sends: text, then pictures
        assert sent["body"]["model"] == "gpt-6.2-sol" and content[0] == {"type": "text", "text": "What is in the pictures?"}
        assert content[1] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.standard_b64encode(JPEG).decode()}}
        srv.stop_openai = "length"
        assert p.provider().complete(_req()).stop == "length"


def test_a_model_on_this_computer_needs_no_key_is_never_sent_one_and_is_free():
    with Standin(reply="a local answer", tokens_in=700, tokens_out=9) as srv:
        p = _new(**{"ai.provider": "local", "ai.base_url": srv.url + "/v1", "ai.model": "llava:13b"})
        p.keys._b.set("openai_compat", KEY)                        # even if a key is saved, a local model never gets it
        st = p.status()
        assert st.state == api.READY and "nothing leaves it" in st.sentence
        r = p.provider().complete(_req(pictures=[JPEG]))
        assert r.ok and r.text == "a local answer" and r.cost_usd == 0.0
        sent = srv.posts()[0]
        assert "authorization" not in sent["headers"] and "x-api-key" not in sent["headers"] and sent["body"]["model"] == "llava:13b"
        assert KEY not in json.dumps(srv.seen)
        assert p.provider().to_whom().startswith("this computer")
        p.settings.set("ai.model", "")
        r = p.provider().complete(_req())
        assert not r.ok and "model's name" in r.error and len(srv.posts()) == 1
    st = p.status()                                                # the stand-in is closed: nothing answers
    assert st.state == api.CANNOT_REACH and "Start your model program" in st.next_step


def test_a_plain_address_that_is_not_on_this_computer_is_refused():
    p = _new(**{"ai.provider": "openai_compat", "ai.base_url": "http://models.example/v1", "ai.model": "m"})
    p.keys._b.set("openai_compat", KEY)
    st = p.status()
    assert st.state == api.CANNOT_REACH and "https" in st.next_step
    r = p.provider().complete(_req())
    assert not r.ok and r.error == st.sentence


# ---- gemini ------------------------------------------------------------------------------------------------------
def test_gemini_against_the_stand_in():
    with Standin(reply="ready", key=KEY, tokens_in=900, tokens_out=2) as srv:
        p = _new(**{"ai.provider": "gemini", "ai.base_url": "http://localhost:1/v1"})       # the settings' address is not Gemini's
        assert kinds.Gemini(p).base() == "https://generativelanguage.googleapis.com/v1beta/openai"
        p._all["gemini"] = kinds.Gemini(p, base=srv.url + "/v1beta/openai")
        assert p.status().state == api.NEEDS_KEY
        p.keys.save("gemini", KEY)
        r = p.provider().complete(_req(pictures=[JPEG]))
        assert r.ok and r.text == "ready" and r.cost_usd > 0 and r.model_used == "gemini-helium"
        sent = srv.posts()[0]
        assert sent["path"] == "/v1beta/openai/chat/completions" and sent["headers"]["authorization"] == "Bearer " + KEY
        assert sent["body"]["messages"][0]["content"][1]["type"] == "image_url"
        assert [m.id for m in p.models()] == ["gemini-helium", "gemini-4-carbon"]


# ---- the AI apps on this computer -----------------------------------------------------------------------------------
def _program(kind, mode="ok"):
    record = os.path.join(_tmp(), "record.json")
    return record, [sys.executable, FAKE, record, kind, mode]


def test_claude_code_runs_the_program_with_the_contracts_flags_and_no_key_in_its_environment():
    record, cmd = _program("claude")
    os.environ["STUDIO_MADE_UP_API_KEY"] = KEY; os.environ["OPENAI_MADE_UP_ADDRESS"] = "https://made.up.example"
    try:
        p = _new(**{"ai.provider": "claude_code", "ai.model": "opus"})
        p._all["claude_code"] = kinds.ClaudeCode(p, command=cmd)
        assert p.status().state == api.READY
        r = p.provider().complete(_req(pictures=[JPEG, JPEG]))
    finally:
        del os.environ["STUDIO_MADE_UP_API_KEY"], os.environ["OPENAI_MADE_UP_ADDRESS"]
    assert r.ok and r.text == "ready" and (r.tokens_in, r.tokens_out) == (8312, 4) and r.cost_usd == 0.0123 and r.model_used == "opus"
    got = json.load(open(record, encoding="utf-8"))
    assert got["args"] == ["-p", "--output-format", "json", "--model", "opus", "--tools", "Read", "--allowedTools", "Read",
                           "--permission-prompts", "none", "--strict-mcp-config", "--setting-sources", "user", "--no-session-persistence"]
    assert got["input"].startswith("What is in the pictures?") and "picture_01.jpg, picture_02.jpg" in got["input"]   # the text on its input
    assert got["files"] == ["picture_01.jpg", "picture_02.jpg"] and not os.path.exists(got["cwd"])    # a temporary folder, gone afterwards
    names = {n.upper() for n in got["env_names"]}
    assert "STUDIO_MADE_UP_API_KEY" not in names and "OPENAI_MADE_UP_ADDRESS" not in names
    assert not [n for n in names if env.holds_a_key(n) and n != "CLAUDE_CODE_OAUTH_TOKEN"], "a key variable reached the program"
    assert p.estimate(_req()).basis == "counts toward the plan you already have"


def test_claude_code_not_installed_not_signed_in_and_a_broken_answer():
    p = _new(**{"ai.provider": "claude_code"})
    p._all["claude_code"] = kinds.ClaudeCode(p)
    p._all["claude_code"].program = "a-program-that-is-not-on-this-computer"
    st = p.status()
    assert st.state == api.NOT_INSTALLED and st.next_step
    r = p.provider().complete(_req())
    assert not r.ok and r.error == st.sentence
    for mode, words in (("signed_out", "not signed in"), ("garbage", "did not give an answer")):
        record, cmd = _program("claude", mode)
        p._all["claude_code"] = kinds.ClaudeCode(p, command=cmd)
        r = p.provider().complete(_req())
        assert not r.ok and r.stop == "error" and words in r.error and r.text == "", r


def test_codex_runs_exec_with_the_prompt_on_its_input_and_reads_the_json_lines():
    record, cmd = _program("codex")
    p = _new(**{"ai.provider": "codex"})
    p._all["codex"] = kinds.Codex(p, command=cmd)
    assert p.status().state == api.READY
    r = p.provider().complete(_req(text="Suggest three pieces of music."))
    assert r.ok and r.text == "ready" and (r.tokens_in, r.tokens_out) == (2400, 6) and r.cost_usd is None
    got = json.load(open(record, encoding="utf-8"))
    assert got["args"] == ["exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only", "--ignore-user-config", "-"]
    assert got["input"] == "Suggest three pieces of music." and got["files"] == [] and not os.path.exists(got["cwd"])
    assert not [n for n in got["env_names"] if env.holds_a_key(n)], "a key variable reached the program"
    p.settings.set("ai.model", "a-typed-model")
    p.provider().complete(_req())
    assert json.load(open(record, encoding="utf-8"))["args"][-3:] == ["--model", "a-typed-model", "-"]


def test_codex_is_never_shown_as_ready_when_it_is_not():
    p = _new(**{"ai.provider": "codex"})
    p._all["codex"] = kinds.Codex(p); p._all["codex"].program = "a-program-that-is-not-on-this-computer"
    assert p.status().state == api.NOT_INSTALLED
    for mode, words in (("signed_out", "not signed in"), ("key_login", "billed by use")):
        record, cmd = _program("codex", mode)
        p._all["codex"] = kinds.Codex(p, command=cmd)
        st = p.status()
        assert st.state == api.NEEDS_SIGN_IN and words in st.sentence and st.next_step, st
        r = p.provider().complete(_req())
        assert not r.ok and r.error == st.sentence and not os.path.exists(record)        # exec was never run
    record, cmd = _program("codex", "garbage")
    p._all["codex"] = kinds.Codex(p, command=cmd)
    r = p.provider().complete(_req())
    assert not r.ok and "did not give an answer" in r.error


def test_codex_attaches_only_selected_pictures_and_cleans_up():
    record, cmd = _program("codex")
    p = _new(**{"ai.provider": "codex"})
    p._all["codex"] = kinds.Codex(p, command=cmd)
    r = p.provider().complete(_req(pictures=[JPEG]))
    assert r.ok
    got = json.load(open(record, encoding="utf-8"))
    assert got["args"][-3:] == ["--image", "picture_01.jpg", "-"]
    assert got["files"] == ["picture_01.jpg"] and not os.path.exists(got["cwd"])
    assert p.models() and all(m.takes_pictures for m in p.models())


@pytest.mark.parametrize("in_status", [True, False])
def test_a_stop_ends_a_program_that_is_still_running(in_status):
    slow = os.path.join(_tmp(), "slow.py")
    open(slow, "w", encoding="utf-8").write("import time\ntime.sleep(60)\n")
    p = _new(**{"ai.provider": "claude_code"})
    p._all["claude_code"] = kinds.ClaudeCode(p, command=[sys.executable, slow])
    if not in_status:
        p.get("claude_code").status = lambda **kw: api.Status(api.READY, "ready")
    calls = []
    r = p.provider().complete(_req(), cancel=lambda: calls.append(1) or len(calls) > 3)
    assert not r.ok and r.error == "Stopped." and r.seconds < 20


# ---- the clean environment -----------------------------------------------------------------------------------------
def test_the_clean_environment_holds_no_key_and_no_service_address():
    made_up = {"ANTHROPIC_API_KEY": KEY, "OPENAI_API_KEY": KEY, "ANTHROPIC_BASE_URL": "https://a.example", "OPENAI_BASE_URL": "https://o.example",
               "ANTHROPIC_AUTH_TOKEN": KEY, "CLAUDE_CODE_OAUTH_TOKEN": KEY, "CODEX_API_KEY": KEY, "GEMINI_API_KEY": KEY, "GOOGLE_API_KEY": KEY,
               "HF_TOKEN": KEY, "ELEVENLABS_API_KEY": KEY, "My_Secret": KEY, "openai_api_key": KEY, "DB_PASSWORD": KEY,
               "PATH": "C:\\bin", "SystemRoot": "C:\\Windows", "PYTHONPATH": "x", "HF_HOME": "D:\\models", "CODEX_HOME": "C:\\codex",
               "STUDIO_HOME": "D:\\s", "USERPROFILE": "C:\\Users\\someone", "TOKENIZERS_PARALLELISM": "false"}
    before = dict(made_up)
    out = env.clean_env(made_up)
    assert out == {"PATH": "C:\\bin", "SystemRoot": "C:\\Windows", "PYTHONPATH": "x", "HF_HOME": "D:\\models", "CODEX_HOME": "C:\\codex",
                   "STUDIO_HOME": "D:\\s", "USERPROFILE": "C:\\Users\\someone", "TOKENIZERS_PARALLELISM": "false"}
    assert KEY not in json.dumps(out) and made_up == before         # the caller's own environment is not changed
    for name in env.NAMED: assert name not in out
    with_word = env.clean_env(made_up, relay_token="the-relay-word-for-one-job")
    assert with_word["OPENAI_API_KEY"] == "the-relay-word-for-one-job" and KEY not in json.dumps(with_word)
    for_claude = env.clean_env(made_up, keep_sign_in="claude")
    assert set(for_claude) - set(out) == {"CLAUDE_CODE_OAUTH_TOKEN"} and "ANTHROPIC_API_KEY" not in for_claude


def test_plan_exhaustion_has_a_distinct_stop_reason():
    for pid, program, cls in (("codex", "codex", kinds.Codex), ("claude_code", "claude", kinds.ClaudeCode)):
        _, command = _program(program, "plan_limit")
        p = _new(**{"ai.provider": pid})
        p._all[pid] = cls(p, command=command)
        reply = p.provider().complete(_req())
        assert not reply.ok and reply.stop == "plan_limit" and reply.error == kinds.PLAN_LIMIT


def test_claude_key_login_never_runs_review():
    record, cmd = _program("claude", "key_login")
    p = _new(**{"ai.provider": "claude_code"})
    provider = kinds.ClaudeCode(p, command=cmd)
    assert provider.status().state == api.NEEDS_SIGN_IN
    assert not provider.complete(_req()).ok and not os.path.exists(record)
