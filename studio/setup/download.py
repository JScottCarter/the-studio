"""Fetching one file so that it can stop and carry on. Plain Python (urllib), no Qt.
SPDX-License-Identifier: GPL-3.0-or-later

    download.need_space(needed_bytes, folder)        # raises NoSpace with a plain sentence; call it BEFORE fetching
    download.fetch(address, dest, size=..., progress=fn, aside_dir=...)      # blocks; returns dest

How fetch() behaves:
  - While it runs the bytes go to `dest + ".part"`. Only a whole file is ever named `dest`.
  - If a .part is already there, it asks the server for the rest only (HTTP Range) and adds to it.
  - progress(done_bytes, total_bytes) is called after every block (256 KB). If it returns False, fetch stops
    and raises Stopped. The .part stays, and the next fetch carries on from it.
  - A dropped connection, a time-out or a busy server is tried again after a wait (1, 2, 5, 10, 20, 30 seconds),
    from where it got to. Six failures in a row with no new bytes between them end it with DownloadError.
  - "Not found" and "not allowed" are not tried again.
  - A refused certificate is not a lost connection. Windows is asked once to complete its list of trusted roots
    (certificates.py), then one more try is made with every check on. A second refusal ends it, and says why.
  - Nothing is deleted. A .part that cannot be carried on from (the server ignored the Range, or the file there
    changed size) is moved into `aside_dir`.

fetch() does not check the file's hash: verify.require() does, after. It does check the size, when one is given.
It runs in the caller's thread, so call it from a worker thread, never from the window's.
"""
import errno
import http.client
import os
import shutil
import socket
import time
import urllib.error
import urllib.request

from . import certificates, packs, verify
from .verify import Stopped, move

CHUNK = 256 * 1024
WAITS = (1, 2, 5, 10, 20, 30)
RESERVE = 500 * 1000 * 1000          # kept free on top of what is needed, so the computer is not left full
AGENT = "Mozilla/5.0 (compatible; setup-downloader)"
_TRY_AGAIN = (408, 425, 429, 500, 502, 503, 504)


class DownloadError(Exception):
    """A download could not be finished. `sentence` is for the person."""
    def __init__(self, sentence):
        super().__init__(sentence)
        self.sentence = sentence


class NoSpace(DownloadError):
    """There is not enough room on the disk. Raised before anything is fetched."""


def size_words(n):
    """1536000000 -> '1.5 GB'. Decimal units, as file sizes are shown on download pages."""
    if n >= 1000 ** 3: return "%.1f GB" % (n / 1000 ** 3)
    if n >= 1000 ** 2: return "%d MB" % round(n / 1000 ** 2)
    return "%d KB" % max(1, round(n / 1000))


def free_space(folder):
    """Free bytes on the disk that holds `folder` (which need not exist yet)."""
    probe = os.path.abspath(folder)
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe: break
        probe = parent
    return shutil.disk_usage(probe).free


def need_space(needed_bytes, folder, free_bytes=None, reserve=RESERVE, so_far="Nothing was downloaded."):
    """Raise NoSpace unless the disk holding `folder` has room for needed_bytes and the reserve. Returns the free bytes.

    free_bytes: pass the figure in (tests do); None asks the disk. so_far: what the person should know about the download."""
    free = free_space(folder) if free_bytes is None else free_bytes
    short = needed_bytes + reserve - free
    if short > 0:
        raise NoSpace("There is not enough room on this disk. This needs about %s and %s is free. "
                      "Free up %s and try again. %s"
                      % (size_words(needed_bytes + reserve), size_words(max(free, 0)), size_words(short), so_far))
    return free


def _total_from(response, have):
    """The whole file's size as this answer tells it, or None."""
    rng = response.headers.get("Content-Range", "")            # "bytes 400-999/1000"
    if response.status == 206 and "/" in rng:
        tail = rng.rsplit("/", 1)[1].strip()
        if tail.isdigit(): return int(tail)
    length = response.headers.get("Content-Length")
    if length and length.isdigit(): return int(length) + (have if response.status == 206 else 0)
    return None


def _range_start(response):
    rng = response.headers.get("Content-Range", "")
    try: return int(rng.split()[1].split("-")[0])
    except (IndexError, ValueError): return None


def fetch(address, dest, size=None, progress=None, aside_dir=None, waits=WAITS, sleep=time.sleep, timeout=30,
          opener=None, chunk=CHUNK, ask_windows=certificates.ask_windows, agent=AGENT):
    """Fetch `address` into `dest`, carrying on from `dest + ".part"` if it is there. Returns dest.

    Raises Stopped (progress returned False), DownloadError (with a sentence), NoSpace (the disk filled up)."""
    if not packs.address_ok(address): raise DownloadError("This address is not a secure one, so nothing was fetched from it.")
    if os.path.isfile(dest): return dest
    name = os.path.basename(dest)
    part = dest + ".part"
    aside_dir = aside_dir or os.path.join(os.path.dirname(dest), "set_aside")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open_url = (opener or urllib.request.build_opener()).open
    failures, asked = 0, False

    def tell(done, total):
        if progress and progress(done, total if total is not None else (size or 0)) is False: raise Stopped()

    while True:
        have = os.path.getsize(part) if os.path.isfile(part) else 0
        if size is not None and have > size:
            verify.set_aside(part, aside_dir); have = 0
        if size is not None and have == size and size > 0:
            move(part, dest); return dest
        headers = {"User-Agent": agent, "Accept-Encoding": "identity"}
        if have: headers["Range"] = "bytes=%d-" % have
        got = 0
        try:
            tell(have, size)
            try:
                response = open_url(urllib.request.Request(address, headers=headers), timeout=timeout)
            except urllib.error.HTTPError as e:
                if e.code == 416 and have:                           # the server says there is nothing after `have`
                    if size is None: move(part, dest); return dest
                    verify.set_aside(part, aside_dir); continue
                if e.code in _TRY_AGAIN: raise ConnectionError("the server answered %d" % e.code)
                if e.code == 404: raise DownloadError("%s was not found at its address. The address may have changed." % name)
                raise DownloadError("The server would not give %s (it answered %d)." % (name, e.code))
            with response:
                if have and (response.status != 206 or _range_start(response) != have):
                    verify.set_aside(part, aside_dir); have = 0      # it sent the whole file again: start clean
                    if response.status == 206: continue
                total = _total_from(response, have)
                if size is not None and total is not None and total != size:
                    raise DownloadError("%s is not the size that was expected (%s, not %s), so it was not downloaded."
                                        % (name, size_words(total), size_words(size)))
                with open(part, "ab" if have else "wb") as out:
                    while True:
                        block = response.read(chunk)
                        if not block: break
                        try: out.write(block)
                        except OSError as e:
                            if e.errno == errno.ENOSPC:
                                raise NoSpace("The disk filled up while downloading %s. Free up some room and try again. "
                                              "What was downloaded is kept." % name)
                            raise DownloadError("%s could not be written to the disk (%s)." % (name, e.strerror or e))
                        got += len(block)
                        tell(have + got, total)
                done = have + got
                want = size if size is not None else total
                if want is not None and done < want: raise ConnectionError("the connection closed early")
                if want is not None and done > want:
                    verify.set_aside(part, aside_dir)
                    raise DownloadError("%s came out larger than expected, so it was not used. It has been set aside." % name)
            move(part, dest)
            return dest
        except (Stopped, DownloadError):
            raise
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, socket.timeout, TimeoutError, OSError) as e:
            refused = certificates.refusal(e)
            if refused is not None:
                if not asked and ask_windows(address):
                    asked = True
                    if opener is None: open_url = urllib.request.build_opener().open     # reads the trusted roots again
                    continue
                raise DownloadError(certificates.sentence(name, refused)) from e
            failures = 1 if got else failures + 1                    # new bytes arrived: the count starts again
            if failures > len(waits):
                raise DownloadError("The download of %s kept failing (%s). Check the internet connection and try again. "
                                    "What was downloaded is kept." % (name, _reason(e)))
            sleep(waits[failures - 1])


def _reason(e):
    r = getattr(e, "reason", None)
    text = str(r if r is not None else e).strip() or type(e).__name__
    return text[:120]
