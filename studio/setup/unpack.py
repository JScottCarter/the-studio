"""Unpacking a downloaded archive into a folder, safely. Plain Python (zipfile), no Qt.
SPDX-License-Identifier: GPL-3.0-or-later

    unpack.unzip(archive, folder, strip=1)       # a zip, dropping its one top folder
    unpack.unzip(archive, folder, wheel=True)    # a Python wheel (a zip with one rule of its own)
    unpack.copy_from_dmg(image, "Blender.app", folder)     # Mac only; NEVER RUN YET, see the function

unzip() reads the whole list of names first and refuses the archive, before writing one byte, if any entry:
  - would land outside the folder ("../x", "/x", "C:/x", "a/../../x")
  - has a backslash or a colon in its name (on Windows those can mean another folder, a drive, or a hidden stream)
  - is a link to somewhere else (a link can point outside the folder)
  - does not sit under the top folder that `strip` is to drop
  - appears twice under names that differ only in capitals (one would silently replace the other)
It also refuses if the archive says it unpacks to more than the room that is free.

It returns [(path under the folder with forward slashes, size, sha256)] for the receipt, hashed while writing,
so "Check again" can later tell whether an unpacked file has changed.

The caller gives a folder that is new and empty (a staging folder). unzip() never replaces or deletes a file:
if a file it is about to write is already there, it stops. The one exception is a staging folder of the same
archives that was cut off (`carry_on`): a file that is whole there is kept, and one that is not is written again.

A wheel is unpacked the way an installer would lay it out, for the two cases that matter: files under
`<name>.data/purelib/` and `<name>.data/platlib/` go to the top; everything else stays where the wheel has it.
No start-up scripts are made (the engines are started with `python <file>`, never by a script's name).
PyTorch's files for building other programs against it are left out (`for_builders`): nothing in the Studio builds
anything, and on Windows they are 2.8 GB in more than 9,000 files, most of the time that unpacking took.
"""
import hashlib
import os
import stat
import subprocess
import sys
import zipfile
import zlib

from . import download
from .verify import long_path

CHUNK = 1024 * 1024


class UnsafeArchive(Exception):
    """The archive holds something that must not be unpacked. `sentence` is for the person."""
    def __init__(self, sentence, detail=""):
        super().__init__(sentence + (" (" + detail + ")" if detail else ""))
        self.sentence, self.detail = sentence, detail


def _refuse(archive, detail):
    return UnsafeArchive("%s holds a file that would be put outside its own folder, so none of it was unpacked."
                         % os.path.basename(archive), detail)


def _wheel_path(parts):
    """purelib and platlib under a wheel's .data folder belong at the top."""
    if len(parts) > 2 and parts[0].endswith(".data") and parts[1] in ("purelib", "platlib"): return parts[2:]
    return parts


def for_builders(name):
    """Is this file of a wheel only there to compile other programs against PyTorch? Running it needs the .dll, .pyd
    and .py files, never these."""
    name = name.lower()
    return name.startswith("torch/include/") or (name.startswith("torch/lib/") and name.endswith(".lib"))


def plan(archive, zf, strip=0, wheel=False):
    """[(ZipInfo, path parts under the target)] for every file entry, after every safety check. Folders are left out."""
    out, seen, top = [], {}, None
    for info in zf.infolist():
        name = info.filename
        if "\\" in name or ":" in name or "\0" in name: raise _refuse(archive, name)
        if name.startswith("/"): raise _refuse(archive, name)
        mode = info.external_attr >> 16
        if mode and stat.S_ISLNK(mode): raise _refuse(archive, name + " is a link")
        is_dir = name.endswith("/")
        parts = [p for p in name.split("/") if p != ""]
        if not parts or any(p in (".", "..") for p in parts): raise _refuse(archive, name)
        if strip:
            if top is None: top = parts[:strip]
            if parts[:strip] != top or (len(parts) <= strip and not is_dir):
                raise UnsafeArchive("%s is not laid out the way it was expected, so none of it was unpacked."
                                    % os.path.basename(archive), name)
            parts = parts[strip:]
        if is_dir or not parts: continue
        if wheel: parts = _wheel_path(parts)
        if any(p.endswith((" ", ".")) for p in parts): raise _refuse(archive, name)   # Windows drops these: two names, one file
        key = "/".join(parts).lower()
        if key in seen: raise UnsafeArchive("%s holds the same file twice, so none of it was unpacked."
                                            % os.path.basename(archive), "%s and %s" % (seen[key], name))
        seen[key] = name
        if wheel and for_builders(key): continue
        out.append((info, parts))
    return out


def _size(path, most):
    try: return min(os.path.getsize(long_path(path)), most)
    except OSError: return 0


def _already_there(path, info):
    """The SHA-256 of the file at `path` when it is this entry, whole (its size and the zip's own check value); else ""."""
    try:
        if os.path.getsize(path) != info.file_size: return ""
        h, crc = hashlib.sha256(), 0
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(CHUNK), b""): h.update(block); crc = zlib.crc32(block, crc)
    except FileNotFoundError: return ""
    return h.hexdigest() if crc == info.CRC else ""


def _program(path, info):
    """Keep "this is a program" on a Mac."""
    if (info.external_attr >> 16) & 0o111 and os.name != "nt": os.chmod(path, 0o755)


def unzip(archive, folder, strip=0, wheel=False, progress=None, free_bytes=None, reserve=download.RESERVE, carry_on=None):
    """Unpack `archive` into `folder`. Returns [(relative path, size, sha256)]. See the top of this file.

    progress(done_bytes, total_bytes) is told as it goes; its answer is not looked at (unpacking runs to the end).
    carry_on: a set, the same one for every archive that goes into this folder, when the folder may hold files from
    a run that was cut off. unzip() adds the names it wrote, so two archives still cannot write one file.
    Raises UnsafeArchive, download.NoSpace, or zipfile.BadZipFile for a file that is not a zip at all."""
    folder = os.path.abspath(folder)
    root = os.path.normcase(os.path.realpath(folder))
    with zipfile.ZipFile(archive) as zf:
        todo = plan(archive, zf, strip, wheel)
        total = sum(info.file_size for info, _ in todo)
        here = 0 if carry_on is None else sum(_size(os.path.join(folder, *parts), info.file_size) for info, parts in todo)
        download.need_space(total - here, folder, free_bytes, reserve, "What was downloaded is kept.")
        os.makedirs(folder, exist_ok=True)
        done, receipt = 0, []
        for info, parts in todo:
            dest = os.path.join(folder, *parts)
            real = os.path.normcase(os.path.realpath(dest))
            if os.path.commonpath([root, real]) != root: raise _refuse(archive, info.filename)   # belt and braces
            dest = long_path(dest)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            again = carry_on is not None and "/".join(parts).lower() not in carry_on
            if carry_on is not None: carry_on.add("/".join(parts).lower())
            kept = _already_there(dest, info) if again else ""
            if kept:
                _program(dest, info)
                done += info.file_size
                receipt.append(("/".join(parts), info.file_size, kept))
                if progress: progress(done, total)
                continue
            h, size = hashlib.sha256(), 0
            with zf.open(info) as src, open(dest, "wb" if again else "xb") as out:     # "x": never write over a file
                while True:
                    block = src.read(CHUNK)
                    if not block: break
                    size += len(block)
                    if size > info.file_size:
                        raise UnsafeArchive("%s is larger inside than it says, so unpacking was stopped."
                                            % os.path.basename(archive), info.filename)
                    out.write(block); h.update(block)
            _program(dest, info)
            done += size
            receipt.append(("/".join(parts), size, h.hexdigest()))
            if progress: progress(done, total)
    return receipt


def copy_from_dmg(image, item, folder, run=subprocess.run):
    """Mac only: open a disk image without showing it, copy `item` (for example "Blender.app") into `folder`, close it.

    NOT VERIFIED: this has never been run. No Mac was at hand when it was written (RISKS.md risk 2). The commands
    are macOS's own `hdiutil` and `ditto`. Whether the copy opens without a prompt is one of risk 2's open
    questions; nothing here removes a quarantine mark or goes around a security check.
    Returns the copied item's path."""
    if sys.platform != "darwin":
        raise UnsafeArchive("A Mac disk image can only be opened on a Mac.")
    mount = folder.rstrip("/") + ".mount"
    os.makedirs(mount, exist_ok=True)
    os.makedirs(folder, exist_ok=True)
    run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", mount, image], check=True, capture_output=True)
    try:
        source = os.path.join(mount, item)
        if not os.path.exists(source):
            raise UnsafeArchive("%s does not hold %s." % (os.path.basename(image), item))
        dest = os.path.join(folder, item)
        run(["ditto", source, dest], check=True, capture_output=True)
    finally:
        run(["hdiutil", "detach", mount], check=False, capture_output=True)
    return dest
