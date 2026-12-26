"""Every row of the import table (CONTRACT_settings_providers.md section 2). SPDX-License-Identifier: GPL-3.0-or-later"""
import hashlib
import json
import os
import tempfile

from studio.settings import migrate
from studio.settings.keys import Keys, MemoryBackend, NoKeychain
from studio.settings.store import Settings


def _tmp():
    return tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))


def _c(old):
    return migrate.convert(old)


def test_row_ai_off():
    assert _c({"ai": "off"}) == ({"ai.provider": "none"}, [])


def test_row_ai_claude_code():
    assert _c({"ai": "claude_code"}) == ({"ai.provider": "claude_code"}, [])


def test_row_ai_anthropic_api():
    assert _c({"ai": "anthropic_api"}) == ({"ai.provider": "anthropic"}, [])


def test_row_ai_openai_api_with_its_address():
    assert _c({"ai": "openai_api", "ai_url": "http://localhost:11434/v1"}) == (
        {"ai.provider": "local", "ai.base_url": "http://localhost:11434/v1"}, [])
    assert _c({"ai": "claude_code", "ai_url": "http://localhost:11434/v1"})[0] == {"ai.provider": "claude_code"}   # only for openai_api


def test_row_ai_command_is_no_ai_and_the_command_is_kept_with_a_sentence():
    ch, notes = _c({"ai": "command", "ai_command": "mytool {prompt_file}"})
    assert ch == {"ai.provider": "none", "advanced.ai_command": "mytool {prompt_file}"}
    assert notes == ["Your old setting ran another program as the AI. The Studio does not do that yet. Pick an AI."]


def test_row_ai_model_short_names_stay_as_they_are():
    for name in ("sonnet", "opus", "haiku", "llava:13b"):
        assert _c({"ai_model": name})[0] == {"ai.model": name}


def test_row_ai_tier():
    assert _c({"ai_tier": "text"})[0] == {"ai.review_pictures": False}
    assert _c({"ai_tier": "pictures"})[0] == {"ai.review_pictures": True}
    assert _c({"ai_tier": "banana"})[0] == {}


def test_row_ai_experts_as_a_list_or_as_names_with_commas():
    assert _c({"ai_experts": ["showrunner", "qa"]})[0] == {"ai.reviewers": ["showrunner", "qa"]}
    assert _c({"ai_experts": "copy-editor, colorist ,picture-editor"})[0] == {"ai.reviewers": ["copy-editor", "colorist", "picture-editor"]}
    ch, notes = _c({"ai_experts": "qa,gaffer"})
    assert ch == {"ai.reviewers": ["qa"]} and "gaffer" in notes[0]


def test_row_ai_rounds():
    assert _c({"ai_rounds": 1})[0] == {"ai.second_look": False}
    assert _c({"ai_rounds": 2})[0] == {"ai.second_look": True}
    assert _c({"ai_rounds": "2"})[0] == {"ai.second_look": True}


def test_row_rounds():
    assert _c({"rounds": 5})[0] == {"edit.fix_rounds": 5}


def test_row_token_budget():
    assert _c({"token_budget": 120000})[0] == {"ai.most_tokens_per_review": 120000}
    assert _c({"token_budget": "a lot"})[0] == {}


def test_row_music_folder():
    assert _c({"music_folder": "D:\\Music\\Video Music"})[0] == {"music.folder": "D:\\Music\\Video Music"}
    assert _c({"music_folder": ""})[0] == {}


def test_row_broll_with_credit():
    assert _c({"broll_with_credit": True})[0] == {"broll.with_credit": True}
    assert _c({"broll_with_credit": False})[0] == {"broll.with_credit": False}


def test_an_unknown_ai_never_becomes_a_service():
    ch, notes = _c({"ai": "claud_code"})
    assert ch == {"ai.provider": "none"} and notes and "Pick an AI" in notes[0]
    assert "ai.provider" not in _c({"rounds": 2})[0]               # no "ai" field: the choice is left alone


def test_bring_in_the_engines_own_example_and_leave_the_old_file_exactly_as_it_is():
    here = os.path.dirname(os.path.abspath(__file__))
    example = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(here))), "engines", "takeeditor", "editor_settings.example.json")
    folder = _tmp(); takes = os.path.join(folder, "TakeEditor", "takes"); os.makedirs(takes)
    old = os.path.join(folder, "TakeEditor", "editor_settings.json")
    open(old, "wb").write(open(example, "rb").read())
    before = hashlib.sha256(open(old, "rb").read()).hexdigest()
    assert migrate.find(os.path.join(folder, "TakeEditor")) == old and migrate.find(takes) == old     # the folder, or a takes folder's parent
    assert migrate.find(_tmp()) is None
    s = Settings(os.path.join(folder, "config", "settings.json"))
    assert migrate.bring_in(s, old) == []
    assert (s.get("ai.provider"), s.get("ai.model"), s.get("ai.review_pictures"), s.get("ai.second_look")) == ("claude_code", "sonnet", True, False)
    assert s.get("edit.fix_rounds") == 3 and s.get("ai.most_tokens_per_review") == 200000 and s.get("migrated_from") == old
    assert hashlib.sha256(open(old, "rb").read()).hexdigest() == before
    assert sorted(os.listdir(os.path.dirname(old))) == ["editor_settings.json", "takes"]            # nothing left beside it


def test_a_file_that_cannot_be_read_brings_in_nothing():
    folder = _tmp(); bad = os.path.join(folder, "editor_settings.json")
    open(bad, "w", encoding="utf-8").write("{ not json")
    s = Settings(os.path.join(folder, "settings.json"))
    try:
        migrate.bring_in(s, bad); assert False
    except ValueError as e:
        assert "Nothing was brought in" in str(e)
    assert s.get("migrated_from") is None and not os.path.exists(s.path)


def test_an_old_key_file_is_found_by_name_and_only_moved_after_a_yes():
    home = _tmp(); os.makedirs(os.path.join(home, ".takeeditor"))
    f = os.path.join(home, ".takeeditor", "anthropic_key.txt")
    made_up = "made-up-old-key-0000"
    open(f, "w", encoding="utf-8").write(made_up + "\n")
    assert migrate.old_key_files(home) == [("anthropic", f)]       # found, not read
    keys = Keys(MemoryBackend())
    assert not keys.has("anthropic")
    said = migrate.move_old_key(keys, "anthropic", f)              # the app calls this only after the person's yes
    assert keys.has("anthropic") and keys.read("anthropic") == made_up
    assert os.path.exists(f) and "still there" in said and made_up not in said
    try:
        migrate.move_old_key(Keys(None), "anthropic", f); assert False     # no keychain: refused, in plain words
    except NoKeychain as e:
        assert "No key was saved" in str(e)
