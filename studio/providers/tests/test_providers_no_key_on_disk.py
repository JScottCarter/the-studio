"""A key never appears in any file the app writes. SPDX-License-Identifier: GPL-3.0-or-later

A full run with a made-up key: settings, the keychain (the system backend with a stand-in `keyring`), every key
provider against the stand-in, the relay, ai_use.json, the engines' settings file, a job.json, the app's log,
"Check my AI". Then every file under the config, data and project folders is searched for the key's text.
"""
import json
import os
import tempfile

from studio.core import log
from studio.providers import api, cost, kinds
from studio.providers.tests.standin import Standin
from studio.providers.tests.test_providers_relay import _body, _post
from studio.settings import migrate
from studio.settings.keys import KeyringBackend, Keys
from studio.settings.store import Settings
from studio.settings.tests.test_settings_keys import FakeKeyring

KEYS = {"anthropic": "sk-ant-MadeUpKeyForTheSearchTest-7c1e99a04b52d3f6",
        "openai_compat": "sk-proj-MadeUpKeyForTheSearchTest-0a44e1b97fd2c8",
        "gemini": "AIzaMadeUpKeyForTheSearchTest-5521c0de77ab93"}


def _search(root, needles):
    hits, files = [], 0
    for folder, _, names in os.walk(root):
        for name in names:
            files += 1
            data = open(os.path.join(folder, name), "rb").read()
            for needle in needles:
                for form in (needle.encode("utf-8"), needle.encode("utf-16-le")):
                    if form in data or needle in name: hits.append((os.path.join(folder, name), needle[:10]))
    return hits, files


def test_a_full_run_leaves_no_key_and_no_relay_word_in_any_file():
    root = tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))
    config, data, project = (os.path.join(root, n) for n in ("config", "data", "project"))
    os.makedirs(project)
    log.setup(os.path.join(data, "logs"))
    tokens = []
    try:
        settings = Settings(os.path.join(config, "settings.json"))
        keyring = FakeKeyring()
        p = api.Providers(settings, Keys(KeyringBackend(keyring)))
        with Standin(reply="ready", tokens_in=500, tokens_out=3) as srv:
            p._all["anthropic"] = kinds.Anthropic(p, base=srv.url)
            p._all["openai_compat"] = kinds.OpenAICompat(p, base=srv.url + "/v1")
            p._all["gemini"] = kinds.Gemini(p, base=srv.url + "/v1beta/openai")
            for pid, key in KEYS.items():
                p.choose(pid, {"anthropic": "sonnet", "openai_compat": "gpt-6.2-sol", "gemini": "gemini-helium"}[pid])
                p.keys.save(pid, key)                                  # the paste box hands the text straight to keys.save
                for path in ("ai.model", "advanced.ai_command", "folders.projects"):
                    try:
                        p.settings.set(path, key); assert False        # a key pasted into the wrong box is refused
                    except ValueError:
                        pass
                srv.key = key
                p.consent.allow("test")
                assert p.test().ok, pid                                # "Check my AI"
                job = "20261219-1531%02d-review" % len(tokens)
                relay = p.new_relay()
                url, token = relay.open(job, project=project, purpose="review:qa")
                tokens.append(token)
                json.dump({"id": job, "kind": "review", "relay": {"url": url, "token": "kept in memory by the runner"}},
                          open(os.path.join(project, "job_%d.json" % len(tokens)), "w", encoding="utf-8"))
                p.write_engine_file(project, relay_url=url, has_yes=True)
                p.consent.allow(job)
                assert _post(url, token, _body("the captions"))[0] == 200
                srv.key = "not the key"                                # a refused key: the error sentence must not hold it
                code, got = _post(url, token, _body("again"))
                assert code == 502 and key not in json.dumps(got)
                log.get("providers").info("a careless line: Authorization: Bearer %s and x-api-key=%s", key, key)
                relay.close()
                p.write_engine_file(project)
            sent_keys = {r["headers"].get("x-api-key") or r["headers"].get("authorization", "")[7:] for r in srv.posts()}
            assert set(KEYS.values()) <= sent_keys                     # the keys really were used, so the search means something
        home = os.path.join(root, "home"); os.makedirs(os.path.join(home, ".takeeditor"))
        old = os.path.join(root, "old", "editor_settings.json"); os.makedirs(os.path.dirname(old))
        json.dump({"ai": "anthropic_api", "ai_model": "opus", "token_budget": 150000}, open(old, "w", encoding="utf-8"))
        migrate.bring_in(p.settings, old)
        assert keyring.store == {("Studio", pid): key for pid, key in KEYS.items()}    # the keychain, and only the keychain
        assert len(cost.read_use(project)["uses"]) == 3
    finally:
        log.close()
    for folder in (config, data, project):
        hits, files = _search(folder, list(KEYS.values()) + tokens)
        assert files >= 1 and hits == [], hits
    assert os.path.exists(os.path.join(config, "settings.json")) and os.path.exists(os.path.join(data, "logs", "app.log"))
    assert os.path.exists(os.path.join(project, "ai_use.json")) and os.path.exists(os.path.join(project, "editor_settings.json"))
    assert "[hidden]" in open(os.path.join(data, "logs", "app.log"), encoding="utf-8").read()
