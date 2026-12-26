"""Checking a downloaded file, and setting a bad one aside. Plain Python, no Qt.
SPDX-License-Identifier: GPL-3.0-or-later

    verify.check_file(path, size=..., sha256=...)          # (True, "") or (False, "why, in one sentence")
    verify.require(path, aside, size=..., sha256=...)      # the same, but a bad file is moved aside and WrongHash raised
    verify.set_aside(path, aside)                          # move a file or folder out of the way; returns where it went

Nothing here deletes. A file that fails its check is moved into the set-aside folder under a name with the
time in it, so the person (or a developer) can look at it, and so a second bad download does not overwrite
the first.

A file is checked against its SHA-256. A small text file from a model's page has no published SHA-256, only
its git blob id (the SHA-1 git itself uses), so that is accepted where the manifest gives no SHA-256.
A file with no check value at all is never accepted.
"""
import hashlib
import os
import time

CHUNK = 1024 * 1024


class Stopped(Exception):
    """The person (or the caller's progress function) asked to stop. What was done so far is kept."""


class WrongHash(Exception):
    """A file did not match its check value. `sentence` is for the person; `set_aside` is where the file went."""
    def __init__(self, sentence, set_aside=""):
        super().__init__(sentence)
        self.sentence, self.set_aside = sentence, set_aside


def long_path(path):
    """On Windows, the form of an absolute path that may be longer than 260 characters. Elsewhere, the path.

    PyTorch's files sit deep; under a long user name they pass Windows' old limit."""
    if os.name != "nt": return path
    path = os.path.abspath(path)
    if path.startswith("\\\\?\\"): return path
    if path.startswith("\\\\"): return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def sha256_of(path, progress=None):
    """The file's SHA-256 as 64 small hex digits. progress(done_bytes, total_bytes) may return False to stop (-> None)."""
    path = long_path(path)
    h, done, total = hashlib.sha256(), 0, os.path.getsize(path)
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block: break
            h.update(block); done += len(block)
            if progress and progress(done, total) is False: return None
    return h.hexdigest()


def git_sha1_of(path):
    """The id git gives this file's contents: SHA-1 over "blob <size>", a zero byte, then the bytes."""
    h = hashlib.sha1(b"blob %d\0" % os.path.getsize(path))
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""): h.update(block)
    return h.hexdigest()


def check_file(path, size=None, sha256=None, git_sha1=None, progress=None):
    """(ok, sentence). The size is looked at first because it is quick. Raises Stopped if progress returns False."""
    name = os.path.basename(path)
    if not os.path.isfile(path): return False, "%s is not there." % name
    if not sha256 and not git_sha1: return False, "%s has no check value, so it cannot be trusted." % name
    if size is not None and os.path.getsize(path) != size:
        return False, "%s is the wrong size: %d bytes where %d were expected." % (name, os.path.getsize(path), size)
    if sha256:
        found = sha256_of(path, progress)
        if found is None: raise Stopped()
        if found != sha256: return False, "%s does not match its check value." % name
    elif git_sha1_of(path) != git_sha1:
        return False, "%s does not match its check value." % name
    return True, ""


MOVE_WAITS = (.1, .2, .5, 1, 2, 3, 5, 5, 10, 10, 10, 10)          # seconds between tries, about a minute in all


def move(src, dst):
    """os.replace, tried again while Windows refuses it. A folder cannot be renamed while any program reads a file in it,
    and a virus scanner reads thousands of new ones for a while after they are unpacked."""
    for wait in MOVE_WAITS:
        try: return os.replace(src, dst)
        except PermissionError: time.sleep(wait)
    os.replace(src, dst)


def set_aside(path, aside_dir, now=None):
    """Move a file or a folder into aside_dir as <name>.<date-time>[.n]. Returns the new path, or "" if `path` is not there."""
    if not os.path.lexists(path): return ""
    os.makedirs(aside_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    base = os.path.join(aside_dir, "%s.%s" % (os.path.basename(os.path.normpath(path)), stamp))
    dest, n = base, 1
    while os.path.lexists(dest):
        n += 1; dest = "%s.%d" % (base, n)
    move(path, dest)
    return dest


def require(path, aside_dir, size=None, sha256=None, git_sha1=None, progress=None):
    """Check a downloaded file. A bad one is moved aside and WrongHash is raised; a good one is left where it is."""
    ok, why = check_file(path, size, sha256, git_sha1, progress)
    if ok: return path
    moved = set_aside(path, aside_dir)
    raise WrongHash("%s It was not used and has been set aside. Try again and it will be downloaded fresh." % why, moved)
