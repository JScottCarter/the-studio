"""When a site's certificate is refused: let Windows finish its list of trusted roots, and say truthfully what is wrong.
SPDX-License-Identifier: GPL-3.0-or-later

    why = certificates.refusal(error)            # the certificate error inside a download error, or None
    certificates.ask_windows(address)            # True if Windows was asked, so trying once more makes sense
    certificates.sentence(name, why)             # for the person

A new Windows holds only some of the root certificates Microsoft trusts. It adds a missing one when a program that
uses Windows' own checks meets it. Python's ssl reads the list and never asks for more, so on a new PC it refuses
sites that every browser there accepts (seen on Dec 23, 2026: download-r2.pytorch.org and files.pythonhosted.org).
ask_windows() makes one ordinary request to the same address with Windows' own client (WinINet, which also uses
the person's proxy settings). Windows then checks the site by its own rules and, if Microsoft trusts the root, adds it.

Nothing is weakened: no check is turned off, no certificate is installed by the Studio, and the answer to this request
is thrown away. The download itself is made by Python again, with every check on, and still has to match its SHA-256.
"""
import logging
import ssl
import sys
import time

_LOG = logging.getLogger(__name__)
SECONDS = 30
_DATE_CODES = (9, 10)                     # OpenSSL: not valid yet, has expired

# wininet.h
_PRECONFIG, _CONNECT_TIMEOUT, _SEND_TIMEOUT, _RECEIVE_TIMEOUT = 0, 2, 5, 6
_FLAGS = (0x80000000     # INTERNET_FLAG_RELOAD
          | 0x04000000   # INTERNET_FLAG_NO_CACHE_WRITE
          | 0x00800000   # INTERNET_FLAG_SECURE
          | 0x00080000   # INTERNET_FLAG_NO_COOKIES
          | 0x00000200)  # INTERNET_FLAG_NO_UI


def refusal(error):
    """The ssl.SSLCertVerificationError that `error` is or carries, or None."""
    seen = set()
    while isinstance(error, BaseException) and id(error) not in seen:
        if isinstance(error, ssl.SSLCertVerificationError): return error
        seen.add(id(error))
        reason = getattr(error, "reason", None)          # urllib's URLError
        error = reason if isinstance(reason, BaseException) else error.__cause__
    return None


def ask_windows(address):
    """One request to `address` with Windows' own client, only for its certificate check. Blocks.

    True when Windows was asked, whatever it answered: only a new try by Python tells whether that helped.
    Redirects are followed, so the site that really holds the file is checked too."""
    if sys.platform != "win32" or not address.startswith("https://"): return False
    import ctypes
    from ctypes import wintypes as t
    try:
        net = ctypes.WinDLL("wininet", use_last_error=True)
        net.InternetOpenW.argtypes = [t.LPCWSTR, t.DWORD, t.LPCWSTR, t.LPCWSTR, t.DWORD]
        net.InternetOpenW.restype = t.HANDLE
        net.InternetSetOptionW.argtypes = [t.HANDLE, t.DWORD, t.LPVOID, t.DWORD]
        net.InternetOpenUrlW.argtypes = [t.HANDLE, t.LPCWSTR, t.LPCWSTR, t.DWORD, t.DWORD, ctypes.c_size_t]
        net.InternetOpenUrlW.restype = t.HANDLE
        net.InternetCloseHandle.argtypes = [t.HANDLE]
        session = net.InternetOpenW("Mozilla/5.0 (compatible; setup-downloader)", _PRECONFIG, None, None, 0)
        if not session: raise ctypes.WinError(ctypes.get_last_error())
        try:
            wait = t.DWORD(SECONDS * 1000)
            for option in (_CONNECT_TIMEOUT, _SEND_TIMEOUT, _RECEIVE_TIMEOUT):
                net.InternetSetOptionW(session, option, ctypes.byref(wait), ctypes.sizeof(wait))
            headers = "Range: bytes=0-0\r\n"             # the file itself is not wanted here
            answer = net.InternetOpenUrlW(session, address, headers, len(headers), _FLAGS, 0)
            if answer: net.InternetCloseHandle(answer)
            else: _LOG.warning("Windows did not accept %s either (error %d)", address, ctypes.get_last_error())
        finally:
            net.InternetCloseHandle(session)
    except OSError:
        _LOG.exception("Windows could not be asked about %s", address)
        return False
    return True


def sentence(name, why):
    if why.verify_code in _DATE_CODES:
        return ("The download of %s was stopped: the site's certificate is not valid on this computer's date, %s. "
                "Check the computer's date and time, then try again. What was downloaded is kept."
                % (name, time.strftime("%Y-%m-%d")))
    return ("The download of %s was stopped for safety: this computer could not confirm that the site is the real one (%s). "
            "This is a certificate problem, not a lost connection. A security program, or a work or school network that "
            "inspects traffic, can cause it. Install any waiting system updates or use another network, then try again. "
            "What was downloaded is kept." % (name, why.verify_message or "certificate not accepted"))
