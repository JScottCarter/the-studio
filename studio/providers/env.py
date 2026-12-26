"""The clean environment for every program the app starts. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 4: an engine never gets a key from the environment, and its own Claude
Code and API paths must never fall through to a service. So the host removes every variable that holds a key,
a token or a service address before it starts an engine, Claude Code or Codex.

    env = clean_env()                             # for an engine: no key of any kind
    env = clean_env(relay_token=token)            # for review_run.py: the one-job relay word, as OPENAI_API_KEY
    env = clean_env(keep_sign_in="claude")        # for the claude program: its own sign-in variable may stay

Variables are chosen by name. A value is never read, printed or logged.
"""
import os
import re

NAMED = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL", "OPENAI_BASE_URL")        # the contract's four
_PREFIXES = ("ANTHROPIC_", "OPENAI_", "CODEX_", "GEMINI_", "GOOGLE_API", "GOOGLE_GENAI", "AZURE_OPENAI", "CLAUDE_CODE_OAUTH",
             "CLAUDE_CODE_USE_", "AWS_BEARER_TOKEN", "OLLAMA_API")
_SHAPE = re.compile(r"(?:^|_)(API_?KEY|APIKEY|ACCESS_?KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIALS?|AUTH)(?:_|$)")
_KEPT_FOR = {"claude": ("CLAUDE_CODE_OAUTH_TOKEN",), "codex": ("CODEX_HOME",)}
_ALWAYS_KEPT = ("CODEX_HOME",)                     # a folder, not a key


def holds_a_key(name):
    """True when a variable of this name is removed."""
    up = name.upper()
    if up in _ALWAYS_KEPT: return False
    return up in NAMED or up.startswith(_PREFIXES) or bool(_SHAPE.search(up))


def clean_env(env=None, relay_token=None, keep_sign_in=None):
    """A copy of the environment with every key, token and AI service address removed.

    relay_token   the relay's word for one job, given to that one process as OPENAI_API_KEY (the contract's way
                  for review_run.py). It opens nothing but 127.0.0.1 and dies with the job.
    keep_sign_in  "claude" keeps the person's own long-lived sign-in variable for the claude program only.
    """
    env = os.environ if env is None else env
    kept = _KEPT_FOR.get(keep_sign_in, ())
    out = {k: v for k, v in env.items() if k.upper() in kept or not holds_a_key(k)}
    if relay_token: out["OPENAI_API_KEY"] = relay_token
    return out
