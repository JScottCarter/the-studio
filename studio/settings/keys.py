"""Keys live in the system keychain and nowhere else. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 1: service name `Studio`, account = the provider id. Three calls for the
app (`save`, `has`, `forget`) and `read`, which only the provider layer may call.

Backends:
  KeyringBackend   the system keychain (Windows Credential Manager, macOS Keychain) through the `keyring`
                   library: get_password / set_password / delete_password. Used when `keyring` can be imported
                   and it reports a real system keychain.
  MemoryBackend    held in memory, gone when the program ends. For tests only.

With no keychain the app says so in plain words and refuses to save a key. It never falls back to a file:
a `keyring` backend that keeps keys in a file (the `keyrings.alt` family), or that keeps nothing (`fail`,
`null`), is refused the same way.

Not verified: `keyring` inside a packaged app on Windows and on a Mac (it is not installed on the build PC;
this backend is written against its documented calls and tested with a stand-in module).
"""
from PySide6.QtCore import QObject, Signal

SERVICE = "Studio"
KEY_PROVIDERS = ("anthropic", "openai_compat", "gemini")
NO_KEYCHAIN = ("This computer's keychain cannot be reached, so the Studio cannot keep a key safely. "
               "No key was saved. You can still use Claude Code, Codex, a model on this computer, or No AI.")
_REFUSED_BACKENDS = ("keyring.backends.fail", "keyring.backends.null", "keyring.backends.chainer", "keyrings.alt")


class NoKeychain(Exception):
    """There is no system keychain to keep a key in. The message is a plain sentence for the person."""


class MemoryBackend:
    """For tests. Nothing is written anywhere."""
    name = "memory (tests only)"

    def __init__(self): self._k = {}
    def get(self, account): return self._k.get(account)
    def set(self, account, text): self._k[account] = text
    def delete(self, account): self._k.pop(account, None)


class KeyringBackend:
    """The system keychain through `keyring`. Raises NoKeychain when there is no real one."""

    def __init__(self, module=None):
        if module is None:
            try:
                import keyring as module          # not installed on every machine: guarded
            except Exception:
                raise NoKeychain(NO_KEYCHAIN)
        self._kr = module
        try:
            backend = module.get_keyring()
        except Exception:
            raise NoKeychain(NO_KEYCHAIN)
        where = type(backend).__module__ or ""
        if any(where == bad or where.startswith(bad + ".") for bad in _REFUSED_BACKENDS):
            raise NoKeychain(NO_KEYCHAIN)        # a file, or nothing at all: not a keychain
        self.name = "%s.%s" % (where, type(backend).__name__)

    def get(self, account):
        return self._kr.get_password(SERVICE, account)

    def set(self, account, text):
        self._kr.set_password(SERVICE, account, text)

    def delete(self, account):
        try:
            self._kr.delete_password(SERVICE, account)
        except Exception:
            if self.get(account) is not None: raise      # it is still there: say so. Not there: nothing to do


def system_backend():
    """The system keychain, or None when this computer has none the Studio can use."""
    try:
        return KeyringBackend()
    except NoKeychain:
        return None


class Keys(QObject):
    """save, has, forget for the app; read for the provider layer only. A key is never returned to a room,
    never logged, never written to a file, never put on a command line."""

    changed = Signal(str, bool)

    def __init__(self, backend=None):
        super().__init__()
        self._b = backend

    def available(self):
        return self._b is not None

    def why_not(self):
        """A plain sentence when no key can be kept here, else an empty text."""
        return "" if self._b is not None else NO_KEYCHAIN

    @staticmethod
    def _account(provider_id):
        if provider_id not in KEY_PROVIDERS:
            raise ValueError("%r does not use a key" % (provider_id,))
        return provider_id

    def save(self, provider_id, text):
        account = self._account(provider_id)
        if not text or not text.strip(): raise ValueError("there is no key to save")
        if self._b is None: raise NoKeychain(NO_KEYCHAIN)
        try:
            self._b.set(account, text.strip())
        except NoKeychain:
            raise
        except Exception as e:                           # never the key itself: only the kind of fault
            raise NoKeychain("The keychain refused to save the key (%s). No key was saved." % type(e).__name__)

        self.changed.emit(provider_id, True)

    def has(self, provider_id):
        if self._b is None or provider_id not in KEY_PROVIDERS: return False
        try:
            return bool(self._b.get(provider_id))
        except Exception:
            return False

    def forget(self, provider_id):
        if self._b is None or provider_id not in KEY_PROVIDERS: return
        self._b.delete(provider_id)
        self.changed.emit(provider_id, False)

    def read(self, provider_id):
        """The provider layer only (studio/providers). No room, job or log may call this."""
        if self._b is None or provider_id not in KEY_PROVIDERS: return None
        try:
            return self._b.get(provider_id) or None
        except Exception:
            return None


def save(provider_id, text):
    from .api import default_keys
    return default_keys().save(provider_id, text)


def has(provider_id):
    from .api import default_keys
    return default_keys().has(provider_id)


def forget(provider_id):
    from .api import default_keys
    return default_keys().forget(provider_id)
