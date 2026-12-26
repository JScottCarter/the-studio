"""Bring in a Take Editor `editor_settings.json`. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 2, "Bringing in editor_settings.json". The old file is read and left
exactly as it is. Nothing here reads a key: an old key file is only looked for by name, and is read only by
move_old_key(), which the app calls after the person has said yes.

    file = find(folder)                       # the TakeEditor folder, or a takes folder (its parent is tried too)
    changes, notes = convert(read(file))      # {settings path: value}, [plain sentences for the person]
    notes = bring_in(settings, file)          # applies them in one write and sets "migrated_from"
"""
import json
import os

from .store import REVIEWERS

NAME = "editor_settings.json"
COMMAND_NOTE = ("Your old setting ran another program as the AI. The Studio does not do that yet. Pick an AI.")
_AI = {"off": "none", "claude_code": "claude_code", "anthropic_api": "anthropic", "openai_api": "openai_compat",
       "command": "none"}
OLD_KEY_FILES = (("anthropic", "anthropic_key.txt"), ("openai_compat", "openai_key.txt"))


def find(folder):
    """The settings file in `folder` or in its parent, or None."""
    if not folder: return None
    folder = os.path.abspath(folder)
    if os.path.isfile(folder) and os.path.basename(folder) == NAME: return folder
    for place in (folder, os.path.dirname(folder)):
        f = os.path.join(place, NAME)
        if os.path.isfile(f): return f
    return None


def read(file):
    """The old file's content. Raises ValueError with a plain sentence when it cannot be read."""
    try:
        with open(file, "r", encoding="utf-8-sig") as f:
            got = json.load(f)
    except (OSError, ValueError):
        raise ValueError("The old settings file cannot be read: %s. Nothing was brought in." % file)
    if not isinstance(got, dict):
        raise ValueError("The old settings file is not in the form the Take Editor writes: %s. "
                         "Nothing was brought in." % file)
    return got


def _whole(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def convert(old):
    """One row of the contract's table for each old field. Returns (changes, notes)."""
    ch, notes = {}, []
    if "ai" in old:
        ai = str(old.get("ai") or "").strip()
        if ai in _AI:
            ch["ai.provider"] = _AI[ai]
            if ai == "command": notes.append(COMMAND_NOTE)
        else:
            ch["ai.provider"] = "none"
            notes.append("Your old settings named an AI the Studio does not know (%s). No AI is chosen. Pick an AI." % ai)
    if old.get("ai_command"):
        ch["advanced.ai_command"] = str(old["ai_command"])
    if old.get("ai") == "openai_api" and old.get("ai_url"):
        from studio.providers.base import is_local
        ch["ai.base_url"] = str(old["ai_url"]).strip()
        if is_local(ch["ai.base_url"]): ch["ai.provider"] = "local"
    if old.get("ai_model"):
        ch["ai.model"] = str(old["ai_model"]).strip()          # sonnet, opus, haiku stay as they are
    if old.get("ai_tier") in ("text", "pictures"):
        ch["ai.review_pictures"] = old["ai_tier"] == "pictures"
    if old.get("ai_experts"):
        names = old["ai_experts"]
        if isinstance(names, str): names = names.split(",")
        names = [str(n).strip() for n in names if str(n).strip()]
        known = [n for n in names if n in REVIEWERS]
        gone = [n for n in names if n not in REVIEWERS]
        if gone: notes.append("These reviewers are not in the Studio and were left out: %s." % ", ".join(gone))
        if known: ch["ai.reviewers"] = known
    if "ai_rounds" in old and _whole(old["ai_rounds"]) is not None:
        ch["ai.second_look"] = _whole(old["ai_rounds"]) >= 2
    if "rounds" in old and _whole(old["rounds"]) is not None:
        ch["edit.fix_rounds"] = _whole(old["rounds"])
    if "token_budget" in old and _whole(old["token_budget"]) is not None:
        ch["ai.most_tokens_per_review"] = _whole(old["token_budget"])
    if old.get("music_folder"):
        ch["music.folder"] = str(old["music_folder"])
    if "broll_with_credit" in old:
        ch["broll.with_credit"] = bool(old["broll_with_credit"])
    return ch, notes


def bring_in(settings, file):
    """Read `file`, lay its choices on `settings` in one write, and note where they came from.
    Returns the sentences to show. The old file is not changed."""
    changes, notes = convert(read(file))
    changes["migrated_from"] = os.path.abspath(file)
    settings.set_many(changes)
    return notes


def old_key_files(home=None):
    """Old key files that exist: [(provider id, path)]. They are found by name only and are NOT read.
    The app then asks: "Move this key into your computer's keychain?" """
    home = home or os.path.expanduser("~")
    found = []
    for provider_id, name in OLD_KEY_FILES:
        f = os.path.join(home, ".takeeditor", name)
        if os.path.isfile(f): found.append((provider_id, f))
    return found


def move_old_key(keys, provider_id, file):
    """Call only after the person said yes. Saves the key from `file` to the keychain. The file is left for the
    person to delete. Returns the sentence to show. Raises keys.NoKeychain when there is no keychain."""
    with open(file, "r", encoding="utf-8-sig") as f:
        text = f.read().strip()
    if not text: raise ValueError("That file is empty. No key was saved.")
    keys.save(provider_id, text)
    return ("The key is now in your computer's keychain. The old file is still there: %s. "
            "Delete it yourself when you are ready." % file)
