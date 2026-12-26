"""settings.json: the person's choices. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 2, with AMENDMENTS.md (amendment 1 adds the provider `codex`).

    s = Settings(path)                    # path: studio.core.paths.settings_file()
    s.get("ai.provider")                  # one value;  s.get() is a copy of everything
    s.set("ai.provider", "claude_code")   # written to disk at once, the safe way (core.atomic)
    s.changed.connect(lambda path, value: ...)

Rules kept here:
  - Unknown fields are kept, in the file and in memory.
  - A file with a newer `schema` is refused: `s.refused` holds a plain sentence, the defaults are used in
    memory, and nothing is ever written over that file.
  - A key never goes into this file. set() refuses any text that has the shape of a key.
"""
import copy
import math
import os
import re
from PySide6.QtCore import QObject, Signal
import threading

from studio.core import atomic, log

SCHEMA = 1
PROVIDER_IDS = ("claude_code", "codex", "none", "local", "anthropic", "openai_compat", "gemini")
PLAN_AIS = ("claude_code", "codex")                # an expert can have either, whichever AI is in use
REVIEWERS = ("showrunner", "copy-editor", "mastering-engineer", "picture-editor", "colorist", "qa")

LONGEST_PROMPT = 8000                         # letters in one expert's own prompt: about 2,000 tokens for each review

DEFAULT_SETTINGS = {
    "schema": SCHEMA,
    "first_run_done": False,
    "ai": {"provider": "none", "model": "", "base_url": "", "reviewers": None, "reviewer_models": {}, "reviewer_ai": {}, "expert_prompts": {}, "review_pictures": True,
           "second_look": False, "most_tokens_per_review": 200000, "monthly_stop_usd": None},
    "edit": {"fix_rounds": 3, "shapes": ["16x9", "9x16"], "look": "none"},
    "broll": {"with_credit": False},
    "music": {"folder": ""},
    "folders": {"projects": "", "blender": "", "ffmpeg": ""},
    "advanced": {"ai_command": ""},
    "record": {},                                # the choices of the recording window (studio/rooms/record_options.py)
    "migrated_from": None,
    "light": {"black_takes": True, "all_screens": True, "screen_light": False, "style": "natural", "key_side": "auto",
              "mains": 0, "style_color": True, "map": None},
}

_MISSING = object()
MODEL_NAME = re.compile(r"[A-Za-z0-9][\w.:/@+\[\]-]{0,199}", re.ASCII)      # never starts with a dash: it goes on a command line


class Signals(QObject):
    changed = Signal(str, object)


class SettingsRefused(Exception):
    """The settings file cannot be changed. The message is a plain sentence for the person."""


def _merge(base, over):
    """`over` laid on a copy of `base`: fields only in `base` are filled in, fields only in `over` are kept."""
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict): out[k] = _merge(out[k], v)
        else: out[k] = copy.deepcopy(v)
    return out


def looks_like_a_key(value):
    """True for text shaped like a key or a bearer word. The second lock behind "a key is never in settings"."""
    return isinstance(value, str) and log.scrub(value) != value


class Settings:
    def __init__(self, path=None, start=None):
        """`path` None keeps everything in memory (tests). `start` is {path: value} laid over what was read."""
        self.path = os.fspath(path) if path else None
        self._signals = Signals()
        self.changed = self._signals.changed                      # emits (path, value)
        self.refused = ""                            # a sentence when the file is from a newer Studio
        self.came_from = "default"                   # "file", "bak" (the older copy was used) or "default"
        self._lock = threading.RLock()
        self._d = copy.deepcopy(DEFAULT_SETTINGS)
        if self.path: self._load()
        for p, v in (start or {}).items(): self._put(p, v)

    def signals(self): return self._signals

    def _load(self):
        atomic.clean_leftovers(self.path)
        got, self.came_from = atomic.read_json_or_bak(self.path, None)
        if not isinstance(got, dict):
            self.came_from = "default"
            return
        schema = got.get("schema", SCHEMA)
        if not isinstance(schema, int) or isinstance(schema, bool) or schema > SCHEMA:
            self.refused = ("These settings were saved by a newer Studio. This Studio will not change them. "
                            "Update the Studio to use them.")
            self.came_from = "default"
            return
        self._d = _merge(DEFAULT_SETTINGS, got)
        ai = self._d.get("ai")
        if isinstance(ai, dict) and ai.get("provider") == "openai_compat" and "monthly_stop_usd" not in got.get("ai", {}):
            from studio.providers.base import is_local
            if is_local(ai.get("base_url")): ai["provider"] = "local"
        self._d["schema"] = SCHEMA

    def get(self, path=None, default=None):
        with self._lock:
            if not path: return copy.deepcopy(self._d)
            node = self._d
            for part in path.split("."):
                if not isinstance(node, dict) or part not in node: return default
                node = node[part]
            return copy.deepcopy(node)

    def _put(self, path, value):
        node, parts = self._d, path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})         # unknown fields are kept, and may be added
            if not isinstance(node, dict): raise KeyError(path)
        node[parts[-1]] = copy.deepcopy(value)

    def _check(self, path, value):
        if self.refused: raise SettingsRefused(self.refused)
        if path == "schema": raise ValueError("the schema number is not a setting")
        if path == "ai.provider" and value not in PROVIDER_IDS:
            raise ValueError("there is no AI choice named %r" % (value,))
        if path == "ai.monthly_stop_usd" and value is not None:
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("The monthly stop must be a non-negative dollar amount.")
        if path == "ai.reviewers" and value is not None:
            bad = [r for r in value if r not in REVIEWERS]
            if bad: raise ValueError("there is no reviewer named %s" % ", ".join(map(str, bad)))
        if path == "ai.reviewer_models": _check_reviewer_models(value)
        if path == "ai.reviewer_ai": _check_reviewer_ai(value)
        if path == "ai.expert_prompts": _check_expert_prompts(value)
        for text in _texts(value):
            if looks_like_a_key(text) and path == "ai.expert_prompts":
                raise ValueError("Something in this text looks like a key or a password. Those are never kept in the settings file. Take it out, then save again.")
            if looks_like_a_key(text):
                raise ValueError("That looks like a key. A key is never kept in the settings file. "
                                 "Paste it in the key box under Advanced.")

    def set(self, path, value):
        self.set_many({path: value})

    def set_many(self, changes):
        """Several changes, one write. Nothing is changed when any one of them is refused."""
        with self._lock:
            for path, value in changes.items(): self._check(path, value)
            real = [(p, v) for p, v in changes.items() if self.get(p, _MISSING) != v]
            if not real: return
            before = copy.deepcopy(self._d)
            try:
                for p, v in real: self._put(p, v)
                self._write()
            except Exception:
                self._d = before
                raise
        for p, v in real: self.changed.emit(p, copy.deepcopy(v))

    def _write(self):
        if not self.path: return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        atomic.write_json(self.path, self._d)


def _check_reviewer_models(value):
    """{AI choice: {reviewer: model name}}. A reviewer that is not named uses `ai.model`."""
    if not isinstance(value, dict): raise ValueError("the reviewers' models must be a list by AI choice")
    for provider, picks in value.items():
        if provider not in PROVIDER_IDS: raise ValueError("there is no AI choice named %r" % (provider,))
        if not isinstance(picks, dict): raise ValueError("the reviewers' models must be a list by reviewer")
        for reviewer, model in picks.items():
            if reviewer not in REVIEWERS: raise ValueError("there is no reviewer named %s" % reviewer)
            if not isinstance(model, str) or not MODEL_NAME.fullmatch(model):
                raise ValueError("That is not a model's name. Use the name your AI shows, with no spaces.")


def _check_reviewer_ai(value):
    """{reviewer: the AI it always uses}. A reviewer that is not named uses `ai.provider`."""
    if not isinstance(value, dict): raise ValueError("the experts' AIs must be a list by expert")
    for reviewer, provider in value.items():
        if reviewer not in REVIEWERS: raise ValueError("there is no expert named %s" % reviewer)
        if provider not in PLAN_AIS: raise ValueError("An expert can have Claude Code, Codex, or the AI in use.")


def _check_expert_prompts(value):
    """{reviewer: the person's own text}. A reviewer that is not named uses the Studio's text (studio/jobs/studio_review.py)."""
    if not isinstance(value, dict): raise ValueError("the experts' prompts must be a list by expert")
    for reviewer, text in value.items():
        if reviewer not in REVIEWERS: raise ValueError("there is no expert named %s" % reviewer)
        if not isinstance(text, str) or not text.strip(): raise ValueError("A prompt cannot be empty. Go back to the original instead.")
        if len(text) > LONGEST_PROMPT: raise ValueError("A prompt can have %s letters at most. This one has %s." % (format(LONGEST_PROMPT, ","), format(len(text), ",")))


def expert_prompts(settings):
    """The person's own prompts that can be used. A file changed by hand may hold others: those are left out and logged."""
    every, good = settings.get("ai.expert_prompts"), {}
    for reviewer, text in (every.items() if isinstance(every, dict) else ()):
        try: _check_expert_prompts({reviewer: text})
        except ValueError as e: log.get("settings").warning("an expert's own prompt was left out: %s", e)
        else: good[reviewer] = text
    return good


def _texts(value):
    if isinstance(value, str): yield value
    elif isinstance(value, dict):
        for v in value.values(): yield from _texts(v)
    elif isinstance(value, (list, tuple)):
        for v in value: yield from _texts(v)
