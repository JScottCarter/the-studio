"""Downloads from a site whose certificate this computer does not trust yet. SPDX-License-Identifier: GPL-3.0-or-later

The https server is real and runs on 127.0.0.1, with a made-up root that nothing trusts. "Windows adds the root" is
simulated through SSL_CERT_FILE, which Python reads when it reads the trusted roots. Python's checks are never turned off."""
import ssl
import sys
import urllib.error

import pytest

from studio.setup import certificates, download
from studio.setup.tests import made_up_certificates as made_up, serving

BODY = b"a part of the Studio" * 5000


@pytest.fixture
def site(tmp_path, monkeypatch):
    """site(certificate) -> a running https server with /a.bin."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1"); monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    running = []

    def start(certificate=made_up.SERVER):
        (tmp_path / "server.pem").write_text(certificate + made_up.SERVER_KEY)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(tmp_path / "server.pem")
        running.append(serving.Server({"/a.bin": BODY}, tls))
        return running[-1].__enter__()
    yield start
    for server in running: server.__exit__()


def _trust(tmp_path, monkeypatch):
    (tmp_path / "root.pem").write_text(made_up.ROOT)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "root.pem"))


def _fetch(server, tmp_path, ask, waited):
    return download.fetch(server.url("/a.bin"), str(tmp_path / "a.bin"), size=len(BODY), sleep=waited.append, ask_windows=ask)


def test_when_windows_adds_the_root_the_download_goes_on(site, tmp_path, monkeypatch):
    server, asked, waited = site(), [], []
    (tmp_path / "a.bin.part").write_bytes(BODY[:3000])

    def ask(address):
        asked.append(address); _trust(tmp_path, monkeypatch)
        return True
    _fetch(server, tmp_path, ask, waited)
    assert (tmp_path / "a.bin").read_bytes() == BODY
    assert asked == [server.url("/a.bin")] and waited == []
    assert server.log == [("/a.bin", "bytes=3000-")]                  # it carried on from what was there


@pytest.mark.parametrize("answer", [True, False])
def test_a_site_that_stays_untrusted_gives_nothing_and_the_internet_is_not_blamed(site, tmp_path, answer):
    server, asked, waited = site(), [], []
    with pytest.raises(download.DownloadError) as e:
        _fetch(server, tmp_path, lambda address: asked.append(address) or answer, waited)
    assert "certificate problem, not a lost connection" in e.value.sentence and "Check the internet" not in e.value.sentence
    assert len(asked) == 1 and waited == [] and server.log == [] and not (tmp_path / "a.bin").exists()


def test_a_certificate_out_of_date_points_at_the_clock(site, tmp_path, monkeypatch):
    _trust(tmp_path, monkeypatch)
    with pytest.raises(download.DownloadError) as e:
        _fetch(site(made_up.SERVER_EXPIRED), tmp_path, lambda address: True, [])
    assert "date and time" in e.value.sentence


def test_the_certificate_error_is_found_where_urllib_puts_it():
    why = ssl.SSLCertVerificationError(1, "refused")
    assert certificates.refusal(why) is why and certificates.refusal(urllib.error.URLError(why)) is why
    for other in (urllib.error.URLError("no route"), ConnectionError("cut"), ssl.SSLError("handshake")):
        assert certificates.refusal(other) is None


def test_windows_is_asked_only_on_windows_and_only_about_https(site):
    assert certificates.ask_windows("http://127.0.0.1/a.bin") is False
    # On Windows this makes the real request. Windows refuses the made-up root too, and must not add it.
    server = site()
    assert certificates.ask_windows(server.url("/a.bin")) is (sys.platform == "win32")
    assert server.log == []
