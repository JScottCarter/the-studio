"""What the rooms import for settings and keys. SPDX-License-Identifier: GPL-3.0-or-later

    from studio.settings import api as settings
    settings.get("ai.provider");  settings.set("ai.provider", "codex")
    settings.changed.connect(lambda path, value: ...)
    settings.keys.save("anthropic", text);  settings.keys.has("anthropic");  settings.keys.forget("anthropic")
    settings.keys.available()      # False: this computer has no keychain, and the key box says why (keys.why_not())

The one settings file and the one keychain are opened on first use, not on import. A test makes its own
`Settings(path)` and `Keys(MemoryBackend())` and never touches the person's.
"""
import threading

from studio.core import paths

from . import engine_file, migrate
from .keys import KEY_PROVIDERS, NO_KEYCHAIN, Keys, KeyringBackend, MemoryBackend, NoKeychain, system_backend
from .store import DEFAULT_SETTINGS, PROVIDER_IDS, REVIEWERS, Settings, SettingsRefused, Signals

_lock = threading.Lock()
_made = {}


def default_settings():
    with _lock:
        if "settings" not in _made: _made["settings"] = Settings(paths.settings_file())
        return _made["settings"]


def default_keys():
    with _lock:
        if "keys" not in _made: _made["keys"] = Keys(system_backend())
        return _made["keys"]


def get(path=None, default=None): return default_settings().get(path, default)
def set(path, value): return default_settings().set(path, value)          # noqa: A001 (the contract's name)
def bring_in(file): return migrate.bring_in(default_settings(), file)
def write_engine_file(project_folder, relay_url="", has_yes=False):
    return engine_file.write(project_folder, default_settings(), relay_url, has_yes)


def __getattr__(name):
    if name == "settings": return default_settings()
    if name == "keys": return default_keys()
    if name == "changed": return default_settings().changed
    raise AttributeError(name)


def signals(): return default_settings().signals()
