"""SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import tempfile

from studio.settings import keys as K

MADE_UP = "made-up-key-for-the-keys-test-41c9"


class _RealLooking:                                   # a stand-in for the system keychain's class
    pass


_RealLooking.__module__ = "keyring.backends.Windows"


class _Fail:
    pass


_Fail.__module__ = "keyring.backends.fail"


class _File:
    pass


_File.__module__ = "keyrings.alt.file"


class FakeKeyring:
    """The three documented calls of the `keyring` library, and get_keyring()."""

    def __init__(self, backend=_RealLooking):
        self._backend, self.store, self.calls = backend, {}, []

    def get_keyring(self): return self._backend()
    def get_password(self, service, username): self.calls.append(("get", service, username)); return self.store.get((service, username))
    def set_password(self, service, username, password): self.calls.append(("set", service, username)); self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.calls.append(("delete", service, username))
        if (service, username) not in self.store: raise RuntimeError("not found")
        del self.store[(service, username)]


def test_save_has_forget_read_in_memory():
    k = K.Keys(K.MemoryBackend())
    assert k.available() and k.why_not() == "" and not k.has("anthropic") and k.read("anthropic") is None
    k.save("anthropic", "  %s \n" % MADE_UP)
    assert k.has("anthropic") and k.read("anthropic") == MADE_UP and not k.has("gemini")
    k.forget("anthropic"); k.forget("anthropic")
    assert not k.has("anthropic")


def test_only_the_key_providers_have_a_key_and_an_empty_key_is_refused():
    k = K.Keys(K.MemoryBackend())
    for bad in ("claude_code", "codex", "none", "skynet"):
        try:
            k.save(bad, MADE_UP); assert False, bad
        except ValueError:
            pass
        assert not k.has(bad) and k.read(bad) is None
    for empty in ("", "   ", None):
        try:
            k.save("gemini", empty); assert False
        except ValueError:
            pass


def test_the_system_backend_uses_the_service_studio_and_the_provider_id():
    fake = FakeKeyring()
    k = K.Keys(K.KeyringBackend(fake))
    k.save("openai_compat", MADE_UP)
    assert fake.store == {("Studio", "openai_compat"): MADE_UP}
    assert k.has("openai_compat") and k.read("openai_compat") == MADE_UP
    k.forget("openai_compat"); k.forget("openai_compat")           # forgetting what is not there is not a fault
    assert fake.store == {} and not k.has("openai_compat")
    assert {c[1] for c in fake.calls} == {"Studio"}


def test_with_no_keychain_the_app_says_so_and_never_falls_back_to_a_file():
    folder = tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))
    here = os.getcwd()
    os.chdir(folder)
    try:
        for backend in (_Fail, _File):                 # nothing at all, and a keyring that keeps keys in a file
            try:
                K.KeyringBackend(FakeKeyring(backend)); assert False, backend
            except K.NoKeychain as e:
                assert str(e) == K.NO_KEYCHAIN
        k = K.Keys(None)
        assert not k.available() and "keychain" in k.why_not() and "No key was saved" in k.why_not()
        try:
            k.save("anthropic", MADE_UP); assert False
        except K.NoKeychain as e:
            assert MADE_UP not in str(e)
        assert not k.has("anthropic") and k.read("anthropic") is None
        k.forget("anthropic")
    finally:
        os.chdir(here)
    assert os.listdir(folder) == []                    # nothing was written


def test_this_machine_has_no_keyring_library_or_a_real_one():
    """`keyring` is not installed on the build PC: system_backend() must then be None, with no fault. Where it is
    installed, the backend must be a real keychain. Nothing is saved or read here."""
    b = K.system_backend()
    try:
        import keyring  # noqa: F401
    except Exception:
        assert b is None
        return
    assert b is None or isinstance(b, K.KeyringBackend)


def test_a_keychain_that_refuses_gives_a_sentence_without_the_key():
    class Refusing(K.MemoryBackend):
        def set(self, account, text): raise OSError("refused: " + text)
    try:
        K.Keys(Refusing()).save("gemini", MADE_UP); assert False
    except K.NoKeychain as e:
        assert MADE_UP not in str(e) and "No key was saved" in str(e)
