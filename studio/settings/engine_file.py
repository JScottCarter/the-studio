"""The engines' settings file, written by the app before each job. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 7. `<project>/editor_settings.json` is made from settings.json. For a job
with an AI and a yes it points the engine at the relay; for every other job "ai" is "off". It never holds a
key, a token or the old `ai_command`: it is built from a fixed list of fields and nothing else.
"""
import os

from studio.core import atomic

NAME = "editor_settings.json"


def build(settings, relay_url="", has_yes=False):
    """The file's content as a dict. `relay_url` is "http://127.0.0.1:<port>/v1" while that job runs."""
    g = settings.get
    ai_on = bool(relay_url) and bool(has_yes) and (g("ai.provider") or "none") != "none"
    out = {"ai": "openai_api" if ai_on else "off"}
    if ai_on:
        reviewers = g("ai.reviewers")
        out.update({
            "ai_url": relay_url,
            "ai_model": g("ai.model") or "",
            "ai_tier": "pictures" if g("ai.review_pictures", True) else "text",
            "ai_experts": ",".join(reviewers) if reviewers else "",
            "ai_rounds": 2 if g("ai.second_look") else 1,
        })
    out.update({
        "rounds": int(g("edit.fix_rounds", 3)),
        "token_budget": int(g("ai.most_tokens_per_review", 200000)),
        "music_folder": g("music.folder") or "",
        "broll_with_credit": bool(g("broll.with_credit")),
    })
    return {k: v for k, v in out.items() if k == "ai" or (v != "" and v is not None)}     # empty values are left out


def write(project_folder, settings, relay_url="", has_yes=False):
    """Write `<project>/editor_settings.json` the safe way. Returns its path."""
    path = os.path.join(project_folder, NAME)
    atomic.write_json(path, build(settings, relay_url, has_yes), keep_bak=False)
    return path
