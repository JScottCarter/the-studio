"""Safe file writes: write, flush, swap, keep `.bak`. SPDX-License-Identifier: GPL-3.0-or-later

The rule (CONTRACT_project.md section 3, CONTRACT_settings_providers.md section 2, ARCHITECTURE.md "Crash"):
the new content goes to `<name>.tmp`, is flushed to the disk, and is then swapped in; the copy before the write
stays as `<name>.bak`. A power cut at any moment leaves either the old file or the new one, whole, and never
a half-written one.

Order of work, and what is on disk if the power goes at each point:
    1. write <name>.tmp and flush it          <name> old, whole
    2. copy <name> to <name>.bak (itself through a temporary file and a swap)   <name> old, whole
    3. swap <name>.tmp over <name>            <name> new, whole; <name>.bak is the one before

JSON is written as UTF-8 with no byte-order mark, two-space indent, a new line at the end.
"""
import json
import os
import shutil
import time

TMP, BAK = ".tmp", ".bak"


def _replace(src, dst):
    """os.replace, tried again for a moment: on Windows a virus scanner or a sync program (OneDrive) can hold
    the file for an instant, which shows as PermissionError."""
    wait = 0.02
    for attempt in range(8):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 7: raise
            time.sleep(wait); wait *= 2


def _flush_folder(folder):
    """Make the swap itself durable where the system allows it (not on Windows)."""
    if os.name == "nt": return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try: os.fsync(fd)
    except OSError: pass
    finally: os.close(fd)


def write_bytes(path, data, keep_bak=True):
    """Write `data` to `path` safely. The folder must exist. Returns the path."""
    path = os.fspath(path)
    tmp = path + TMP
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if keep_bak and os.path.isfile(path):
        bak_tmp = path + BAK + TMP
        shutil.copyfile(path, bak_tmp)
        with open(bak_tmp, "rb+") as f: os.fsync(f.fileno())
        _replace(bak_tmp, path + BAK)
    _replace(tmp, path)
    _flush_folder(os.path.dirname(path) or ".")
    return path


def write_text(path, text, keep_bak=True):
    """UTF-8, no byte-order mark, line ends exactly as given."""
    return write_bytes(path, text.encode("utf-8"), keep_bak)


def dumps(obj):
    """The one JSON form the app writes for a person's files: two-space indent, real letters, new line at the end."""
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def write_json(path, obj, keep_bak=True):
    return write_text(path, dumps(obj), keep_bak)


def read_json(path, default=None):
    """The file's content, or `default` when the file is not there. A file that is there but broken raises
    ValueError: the caller decides (see read_json_or_bak). A byte-order mark from another program is accepted."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def read_json_or_bak(path, default=None):
    """As read_json, but a missing or broken file falls back to `<path>.bak`.

    Returns (content, came_from): came_from is "file", "bak" or "default". The caller tells the person when the
    older copy was used; nothing is repaired or rewritten here."""
    try:
        got = read_json(path, None)
        if got is not None: return got, "file"
    except (ValueError, OSError):
        pass
    try:
        got = read_json(os.fspath(path) + BAK, None)
        if got is not None: return got, "bak"
    except (ValueError, OSError):
        pass
    return default, "default"


def copy_file(src, dst):
    """Copy a file so that `dst` is never seen half-written (the rule for `finished/`: a temporary name, then a
    swap). An existing `dst` is replaced; moving the old one aside first is the caller's job, as the app never
    deletes a video. No `.bak` is kept."""
    dst = os.fspath(dst)
    tmp = dst + TMP
    shutil.copyfile(src, tmp)
    with open(tmp, "rb+") as f: os.fsync(f.fileno())
    _replace(tmp, dst)
    _flush_folder(os.path.dirname(dst) or ".")
    return dst


def clean_leftovers(path):
    """Remove a `<path>.tmp` left by a write that was cut off. Call when opening, before the first write."""
    for extra in (TMP, BAK + TMP):
        try: os.remove(os.fspath(path) + extra)
        except OSError: pass
