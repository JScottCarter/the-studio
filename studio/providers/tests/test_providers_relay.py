"""The relay on 127.0.0.1. SPDX-License-Identifier: GPL-3.0-or-later

Every server started here is on this computer and is closed before the test ends.
"""
import base64
import json
import os
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request

from studio.providers import api, kinds
from studio.providers.tests.standin import Standin
from studio.settings.keys import Keys, MemoryBackend

KEY = "made-up-key-55e0c3-for-the-relay-test"
JPEG = b"\xff\xd8\xff\xe0 a picture \xff\xd9"
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _tmp():
    return tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))


def _set(srv, **settings):
    """Providers set to "Claude, with your own key", talking to the stand-in."""
    p = api.Providers(dict({"ai.provider": "anthropic", "ai.model": "sonnet"}, **settings), Keys(MemoryBackend()))
    p._all["anthropic"] = kinds.Anthropic(p, base=srv.url)
    p.keys.save("anthropic", KEY)
    return p


def _body(text="Review this edit.", pictures=()):
    """The form review_run.py sends for openai_api."""
    return {"model": "sonnet", "messages": [{"role": "user", "content": [{"type": "text", "text": text}] + [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.standard_b64encode(p).decode("ascii")}} for p in pictures]}]}


def _post(url, token, body, path="/chat/completions", headers=None):
    head = {"Content-Type": "application/json"}
    if token is not None: head["Authorization"] = "Bearer " + token
    head.update(headers or {})
    req = urllib.request.Request(url + path, json.dumps(body).encode("utf-8"), head)
    try:
        with NO_PROXY.open(req, timeout=30) as r: return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as x:
        return x.code, json.loads(x.read().decode("utf-8"))


def _can_connect(port):
    s = socket.socket(); s.settimeout(1)
    try:
        s.connect(("127.0.0.1", port)); return True
    except OSError:
        return False
    finally:
        s.close()


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    return port


def test_with_no_yes_the_relay_answers_401_and_with_a_yes_it_answers():
    with Standin(reply='{"findings": []}', key=KEY, tokens_in=3000, tokens_out=40) as srv:
        p = _set(srv); project = _tmp()
        relay = p.new_relay()
        try:
            url, token = relay.open("20261219-153100-review", project=project, purpose="review")
            assert url.startswith("http://127.0.0.1:") and url.endswith("/v1") and len(token) >= 32
            code, got = _post(url, token, _body())
            assert code == 401 and "yes" in got["error"]["message"] and srv.posts() == []       # nothing left the relay
            assert not os.path.exists(os.path.join(project, "ai_use.json"))
            p.consent.allow("20261219-153100-review")                # the person said yes
            code, got = _post(url, token, _body(pictures=[JPEG]), headers={"X-Studio-Purpose": "review:colorist"})
            assert code == 200, got
            assert got["choices"][0]["message"]["content"] == '{"findings": []}' and got["choices"][0]["finish_reason"] == "stop"
            assert got["usage"]["prompt_tokens"] == 3000 and got["usage"]["completion_tokens"] == 40
            sent = srv.posts()[0]["body"]
            assert sent["model"] == "claude-sonnet-5-5" and [c["type"] for c in sent["messages"][0]["content"]] == ["image", "text"]
            use = json.load(open(os.path.join(project, "ai_use.json"), encoding="utf-8"))
            u = use["uses"][0]
            assert (u["job"], u["purpose"], u["provider"], u["model"]) == ("20261219-153100-review", "review:colorist", "anthropic", "claude-sonnet-5-5")
            assert (u["tokens_in"], u["tokens_out"]) == (3000, 40) and u["usd"] > 0 and use["total_usd"] == round(u["usd"], 4)
            assert u["to"] == "127.0.0.1:%d" % srv.port and u["sent"] == ["text, about 3 words", "1 picture"] and u["basis"].startswith("Anthropic's price list")
            assert "Review this edit" not in json.dumps(use)         # what was sent is named, not copied
        finally:
            relay.close()
        assert not p.consent.holds("20261219-153100-review")         # the yes ends with the job
        assert not _can_connect(int(url.rsplit(":", 1)[1].split("/")[0]))


def test_a_wrong_or_missing_token_gets_401_even_with_a_yes():
    with Standin(key=KEY) as srv:
        p = _set(srv)
        with p.new_relay() as relay:
            url, token = relay.open("job-1")
            p.consent.allow("job-1")
            for bad in (None, "", "wrong-word", token[:-1], token + "x", KEY):
                code, got = _post(url, bad, _body())
                assert code == 401 and got["error"]["message"], bad
            assert srv.posts() == []
            assert _post(url, token, _body(), path="/other")[0] == 404
            assert _post(url, token, {"model": "sonnet"})[0] == 400
            far = {"model": "m", "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://example.com/a.jpg"}}]}]}
            assert _post(url, token, far)[0] == 400 and srv.posts() == []     # the relay never fetches an address
            assert _post(url, token, _body())[0] == 200
        other = p.new_relay()
        try:
            url2, token2 = other.open("job-2")
            assert token2 != token                                     # a fresh word for each job
            p.consent.allow("job-1")                                   # a yes for another job opens nothing
            assert _post(url2, token2, _body())[0] == 401
        finally:
            other.close()


def test_the_ceiling_stops_the_next_request():
    with Standin(key=KEY, tokens_in=60000, tokens_out=10) as srv:
        p = _set(srv, **{"ai.most_tokens_per_review": 100000}); project = _tmp()
        with p.new_relay() as relay:
            url, token = relay.open("job-c", project=project)
            p.consent.allow("job-c")
            assert _post(url, token, _body())[0] == 200                # 60,000 so far
            assert _post(url, token, _body())[0] == 200                # 120,000: over, so the next one is stopped
            code, got = _post(url, token, _body())
            assert code == 429 and "limit of 100000 tokens" in got["error"]["message"] and "nothing more was sent" in got["error"]["message"]
            assert len(srv.posts()) == 2 and relay.tokens_sent == 120000
            assert len(json.load(open(os.path.join(project, "ai_use.json"), encoding="utf-8"))["uses"]) == 2


def test_three_requests_at_once():
    with Standin(key=KEY, delay=0.6) as srv:
        p = _set(srv)
        with p.new_relay() as relay:
            url, token = relay.open("job-3", project=_tmp())
            p.consent.allow("job-3")
            got, t0 = [], time.time()
            threads = [threading.Thread(target=lambda i=i: got.append(_post(url, token, _body("reviewer %d" % i))[0])) for i in range(3)]
            for t in threads: t.start()
            for t in threads: t.join(30)
            took = time.time() - t0
            assert got == [200, 200, 200] and srv.most_at_once == 3, (got, srv.most_at_once)
            assert took < 1.5, took                                     # side by side, not one after another (3 x 0.6 s)
            assert relay.requests == 3


def test_a_failure_is_an_http_error_with_a_plain_sentence():
    with Standin(key=KEY, fail=500) as srv:
        p = _set(srv)
        with p.new_relay() as relay:
            url, token = relay.open("job-f")
            p.consent.allow("job-f")
            code, got = _post(url, token, _body())
            assert code == 502 and "answered with an error (500)" in got["error"]["message"] and KEY not in json.dumps(got)
            srv.fail, srv.stop_anthropic = 0, "refusal"
            code, got = _post(url, token, _body())
            assert code == 200 and got["choices"][0]["finish_reason"] == "refusal"
            srv.stop_anthropic = "max_tokens"
            assert _post(url, token, _body())[1]["choices"][0]["finish_reason"] == "length"


def test_no_ai_opens_no_port_and_sends_nothing():
    port = _free_port()
    p = api.Providers({"ai.provider": "none"}, Keys(MemoryBackend()))
    relay = p.new_relay(port=port)
    p.consent.allow("job-n")                                           # even a yes opens nothing
    try:
        relay.open("job-n"); assert False
    except api.RelayNotNeeded as e:
        assert "nothing is opened" in str(e)
    assert not relay.is_open() and relay.url == "" and not _can_connect(port)
    relay.close()
    assert not _can_connect(port)
    with Standin(key=KEY) as srv:                                      # the same port does open once an AI is chosen: the check is real
        q = _set(srv)
        with q.new_relay(port=port) as r2:
            r2.open("job-y")
            assert _can_connect(port)
        assert not _can_connect(port)


def test_choosing_no_ai_while_a_job_runs_stops_the_next_request():
    with Standin(key=KEY) as srv:
        p = _set(srv)
        with p.new_relay() as relay:
            url, token = relay.open("job-s")
            p.consent.allow("job-s")
            assert _post(url, token, _body())[0] == 200
            p.settings.set("ai.provider", "none")
            assert _post(url, token, _body())[0] == 401 and len(srv.posts()) == 1


def test_a_plan_is_worth_about_and_is_not_added_to_the_bill():
    project = _tmp()
    p = api.Providers({"ai.provider": "claude_code"}, Keys(MemoryBackend()))
    p.get("claude_code").status = lambda cancel=None: api.Status(api.READY, "ready")
    p.get("claude_code")._send = lambda req, cancel: api.Reply(True, text="ok", tokens_in=9000, tokens_out=20, cost_usd=0.05)
    with p.new_relay() as relay:
        url, token = relay.open("job-p", project=project, purpose="music", sent=["the captions", "the names of 12 tracks"])
        p.consent.allow("job-p")
        assert _post(url, token, _body())[0] == 200
    use = json.load(open(os.path.join(project, "ai_use.json"), encoding="utf-8"))
    u = use["uses"][0]
    assert u["usd"] is None and u["worth_usd"] == 0.05 and use["total_usd"] == 0 and u["purpose"] == "music"
    assert u["sent"] == ["the captions", "the names of 12 tracks"] and u["basis"] == "counts toward the plan you already have"
    from studio.providers import cost
    assert cost.so_far(project) == "AI for this video so far: about 0 cents."
    assert cost.so_far(_tmp()) == "No AI has been used for this video."


def test_job_api_consent_and_monthly_stop_survive_reopening(tmp_path):
    settings = api.Settings(tmp_path / "settings.json")
    p = api.Providers(settings, Keys(MemoryBackend()))
    assert p.open_job("offline") == api.AiForJob("none", None, None, None)
    p.allow("offline")
    assert not p.consent.holds("offline")
    p.close_job("offline")
    with Standin(key=KEY) as srv:
        p.choose("anthropic", "sonnet")
        p.get("anthropic")._base = srv.url
        p.keys.save("anthropic", KEY)
        settings.set("ai.monthly_stop_usd", 0.000001)
        first = p.open_job("one")
        try:
            assert first.provider == "anthropic" and first.model == "sonnet"
            assert _post(first.relay_url, first.relay_token, _body())[0] == 401
            p.allow("one")
            assert _post(first.relay_url, first.relay_token, _body())[0] == 200
        finally:
            p.close_job("one")
        assert not p.consent.holds("one")
        again = api.Providers(api.Settings(settings.path), p.keys)
        again.get("anthropic")._base = srv.url
        job = again.open_job("two")
        try:
            assert first.relay_token != job.relay_token
            again.allow("two")
            code, result = _post(job.relay_url, job.relay_token, _body())
            assert code >= 400 and "monthly spending stop" in result["error"]["message"]
            assert len(srv.posts()) == 1
        finally:
            again.close_job("two")


def test_a_job_opened_with_its_project_leaves_a_use_record_and_a_refused_one_leaves_none(tmp_path):
    """Note 23, fault 1: the runner's path must write ai_use.json, and nothing when there was no yes."""
    from studio.providers import cost
    project = tmp_path / "video"; project.mkdir()
    settings = api.Settings(tmp_path / "settings.json")
    p = api.Providers(settings, Keys(MemoryBackend()))
    with Standin(key=KEY) as srv:
        p.choose("anthropic", "sonnet")
        p.get("anthropic")._base = srv.url
        p.keys.save("anthropic", KEY)
        job = p.open_job("review-1", project=str(project))
        try:
            assert _post(job.relay_url, job.relay_token, _body())[0] == 401
            assert not (project / cost.USE_FILE).exists()                 # no yes: nothing sent, nothing recorded
            p.allow("review-1")
            assert _post(job.relay_url, job.relay_token, _body())[0] == 200
        finally:
            p.close_job("review-1")
    uses = cost.read_use(str(project))["uses"]
    assert len(uses) == 1 and uses[0]["job"] == "review-1" and uses[0]["provider"] == "anthropic"
    assert uses[0]["sent"] and uses[0]["tokens_in"] > 0
