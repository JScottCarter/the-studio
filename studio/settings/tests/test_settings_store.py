"""SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
import tempfile

from studio.settings import engine_file
from studio.settings.store import DEFAULT_SETTINGS, Settings, SettingsRefused


def _tmp():
    return tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))


def _file():
    return os.path.join(_tmp(), "config", "settings.json")


def test_defaults_are_the_contracts_and_nothing_is_written_until_a_change():
    f = _file()
    s = Settings(f)
    assert s.get() == DEFAULT_SETTINGS and s.get("ai.provider") == "none" and s.came_from == "default"
    assert s.get("no.such.field", 7) == 7
    assert not os.path.exists(f)
    got = s.get(); got["ai"]["provider"] = "gemini"              # a copy: changing it changes nothing
    assert s.get("ai.provider") == "none"


def test_set_writes_safely_keeps_bak_and_emits_changed():
    f = _file()
    s, seen = Settings(f), []
    assert s.signals() is s.signals()
    s.signals().changed.connect(lambda path, value: seen.append((path, value)))
    s.set("ai.provider", "codex")
    s.set("ai.provider", "codex")                                # no change: no signal, no write
    s.set("edit.look", "style:dramatic")
    assert seen == [("ai.provider", "codex"), ("edit.look", "style:dramatic")]
    on_disk = json.load(open(f, encoding="utf-8"))
    assert on_disk["ai"]["provider"] == "codex" and on_disk["edit"]["look"] == "style:dramatic" and on_disk["schema"] == 1
    assert json.load(open(f + ".bak", encoding="utf-8"))["edit"]["look"] == "none"      # the copy before the last write
    assert not os.path.exists(f + ".tmp")
    again = Settings(f)
    assert again.get("ai.provider") == "codex" and again.came_from == "file"


def test_unknown_fields_are_kept_and_missing_ones_filled_in():
    f = _file(); os.makedirs(os.path.dirname(f))
    json.dump({"schema": 1, "ai": {"provider": "claude_code", "later": 5}, "from_the_future": {"a": 1}}, open(f, "w", encoding="utf-8"))
    s = Settings(f)
    assert s.get("ai.later") == 5 and s.get("from_the_future") == {"a": 1}
    assert s.get("ai.most_tokens_per_review") == 200000 and s.get("edit.fix_rounds") == 3
    s.set("my.own.field", True)
    on_disk = json.load(open(f, encoding="utf-8"))
    assert on_disk["from_the_future"] == {"a": 1} and on_disk["ai"]["later"] == 5 and on_disk["my"]["own"]["field"] is True


def test_a_newer_schema_is_refused_and_the_file_is_not_touched():
    f = _file(); os.makedirs(os.path.dirname(f))
    text = json.dumps({"schema": 2, "ai": {"provider": "claude_code"}, "new_thing": [1, 2]})
    open(f, "w", encoding="utf-8").write(text)
    s = Settings(f)
    assert s.refused and "newer" in s.refused and s.get("ai.provider") == "none"
    try:
        s.set("ai.provider", "codex"); assert False
    except SettingsRefused as e:
        assert str(e) == s.refused
    assert open(f, encoding="utf-8").read() == text and not os.path.exists(f + ".bak")


def test_a_broken_file_falls_back_to_the_older_copy():
    f = _file()
    s = Settings(f); s.set("edit.fix_rounds", 5); s.set("edit.fix_rounds", 6)
    open(f, "w", encoding="utf-8").write('{"schema": 1, "edit": {"fix_ro')           # cut off in the middle
    again = Settings(f)
    assert again.came_from == "bak" and again.get("edit.fix_rounds") == 5


def test_bad_values_are_refused_and_change_nothing():
    f = _file(); s = Settings(f)
    for path, value in (("ai.provider", "skynet"), ("ai.reviewers", ["colorist", "nobody"]), ("schema", 9)):
        try:
            s.set(path, value); assert False, path
        except ValueError:
            pass
    try:
        s.set_many({"edit.fix_rounds": 9, "ai.provider": "skynet"}); assert False
    except ValueError:
        pass
    assert s.get("edit.fix_rounds") == 3 and not os.path.exists(f)
    s.set("ai.reviewers", ["colorist", "qa"]); s.set("ai.reviewers", None)


def test_text_shaped_like_a_key_never_goes_into_settings():
    f = _file(); s = Settings(f)
    made_up = "sk-" + "madeUpForThisTest0123456789"
    for path, value in (("ai.model", made_up), ("ai.base_url", "https://x.example/v1?api_key=" + made_up),
                        ("advanced.ai_command", "tool --header 'Authorization: Bearer %s'" % made_up), ("notes", {"deep": [made_up]})):
        try:
            s.set(path, value); assert False, path
        except ValueError as e:
            assert made_up not in str(e)
    assert not os.path.exists(f)


def test_the_engines_file_for_a_job_with_no_ai_is_off():
    folder = _tmp(); s = Settings(start={"ai.provider": "claude_code", "ai.model": "sonnet", "advanced.ai_command": "some program"})
    for url, yes in (("", False), ("http://127.0.0.1:5/v1", False), ("", True)):
        p = engine_file.write(folder, s, url, yes)
        got = json.load(open(p, encoding="utf-8"))
        assert got == {"ai": "off", "rounds": 3, "token_budget": 200000, "broll_with_credit": False}, got
    s.set("ai.provider", "none")
    assert engine_file.build(s, "http://127.0.0.1:5/v1", True)["ai"] == "off"          # "No AI" is never switched on by a yes


def test_the_engines_file_for_a_job_with_an_ai_and_a_yes_points_at_the_relay():
    folder = _tmp()
    s = Settings(start={"ai.provider": "anthropic", "ai.model": "sonnet", "ai.reviewers": ["showrunner", "colorist"],
                        "ai.second_look": True, "ai.review_pictures": False, "edit.fix_rounds": 4,
                        "ai.most_tokens_per_review": 150000, "music.folder": "D:\\Music", "broll.with_credit": True,
                        "advanced.ai_command": "some program"})
    got = json.load(open(engine_file.write(folder, s, "http://127.0.0.1:53124/v1", True), encoding="utf-8"))
    assert got == {"ai": "openai_api", "ai_url": "http://127.0.0.1:53124/v1", "ai_model": "sonnet", "ai_tier": "text",
                   "ai_experts": "showrunner,colorist", "ai_rounds": 2, "rounds": 4, "token_budget": 150000,
                   "music_folder": "D:\\Music", "broll_with_credit": True}
    s.set("ai.reviewers", None); s.set("ai.review_pictures", True); s.set("ai.second_look", False)
    got = engine_file.build(s, "http://127.0.0.1:53124/v1", True)
    assert "ai_experts" not in got and got["ai_tier"] == "pictures" and got["ai_rounds"] == 1      # empty values are left out
