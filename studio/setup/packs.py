"""The list of things the first run downloads, read from packaging/packs/packs.json. Plain Python, no Qt.
SPDX-License-Identifier: GPL-3.0-or-later

    manifest = packs.load()                       # packaging/packs/packs.json
    machine, sentence = packs.detect_machine()    # "windows_nvidia" | "windows_cpu" | "mac_arm" | None
    build = manifest.pack("blender").build_for(machine)
    build.files                                   # [PackFile]: name, address, size, sha256, unpack ...

A pack has one build for each kind of machine it is made for. A build is a list of files, each with an address,
a size and a check value, and a folder under the data folder that they unpack into.

This module only reads and checks the list. It fetches nothing and looks at no folder but the manifest's.

Rules load() holds every manifest to (a broken manifest is refused whole, with the reason):
  - an address is https, or http on this computer itself (127.0.0.1, for the tests)
  - a SHA-256 is 64 hex digits, or null. A file with no check value at all cannot be installed
  - a target and every "to" is a relative path with forward slashes that stays inside the data folder
  - pack names are unique, and no machine has two builds of one pack
A value that was not verified is null in the file, with "not verified" in its note. load() never fills one in.
"""
import json
import os
import platform
import re
import urllib.parse
from dataclasses import dataclass, field

from ..core import paths

# A video can be made without these, so nothing waits for them and a computer that got the Studio before they existed is not stopped.
VOICE_CLEANER = ("voice_tools", "voice_models")
VOICE_FOLLOWER = "model_moonshine"             # without it the script strip follows the voice with model_whisper
MATTE = ("voice_tools", "matte_model")          # blur behind the person: the network, and what runs it
OPTIONAL = (*VOICE_CLEANER, VOICE_FOLLOWER, "matte_model")


def ready(rows):
    """True when every part that a video needs is here. rows: what status() gives."""
    return all(row.state == "ready" for row in rows if row.name not in OPTIONAL)


def extras(rows, names=OPTIONAL):
    """The parts a video can do without that are not here yet: all of them, or those of one thing (VOICE_CLEANER, MATTE)."""
    return [row for row in rows if row.name in names and row.state != "ready"]

SCHEMA = 1
WINDOWS_NVIDIA, WINDOWS_CPU, MAC_ARM = "windows_nvidia", "windows_cpu", "mac_arm"
MACHINES = (WINDOWS_NVIDIA, WINDOWS_CPU, MAC_ARM)
MACHINE_WORDS = {WINDOWS_NVIDIA: "Windows with an NVIDIA graphics card", WINDOWS_CPU: "Windows without an NVIDIA graphics card",
                 MAC_ARM: "a Mac with Apple Silicon"}
UNPACK_KINDS = ("zip", "wheel", "file", "dmg")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_LOOPBACK = ("127.0.0.1", "localhost", "::1")


class ManifestError(Exception):
    """packs.json is not usable. The text says why, for the person who edits it."""


def default_path():
    return os.path.join(paths.app_root(), "packaging", "packs", "packs.json")


def address_ok(address):
    """https anywhere; plain http only to this computer itself."""
    try: u = urllib.parse.urlsplit(address)
    except ValueError: return False
    if u.scheme == "https" and u.hostname: return True
    return u.scheme == "http" and u.hostname in _LOOPBACK


def inside(relative):
    """True if a manifest path is relative, uses forward slashes and cannot climb out of its folder."""
    if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative: return False
    if relative.startswith("/"): return False
    return all(part not in ("", ".", "..") for part in relative.split("/"))


@dataclass
class PackFile:
    name: str                       # the file's name while it is in the downloads folder
    address: str | None             # None = not verified, cannot be fetched
    size: int | None                # bytes; None = not known
    sha256: str | None              # None = not verified
    unpack: str = "file"            # "zip" | "wheel" | "file" | "dmg"
    to: str = ""                    # unpack "file": where it goes under the target. "dmg": the item to copy out
    strip: int = 0                  # unpack "zip": leading folders to drop from every path in the archive
    git_sha1: str | None = None     # the git blob id of a small text file, where the listing gives no SHA-256
    page: str = ""                  # the public page the values were read from
    note: str = ""

    def checkable(self):
        return bool(self.sha256 or self.git_sha1)

    def why_not(self):
        """An empty text if this file can be fetched and checked, else what is missing."""
        if not self.address: return "%s has no address yet" % self.name
        if not self.checkable(): return "%s has no check value yet" % self.name
        return ""


@dataclass
class Build:
    machines: tuple
    target: str                     # folder under the data folder, forward slashes
    files: list
    probe: tuple = ()               # paths under the target that must exist for the pack to count as there
    write: tuple = ()               # small text files to write under the target: ({"to": ..., "text": ...},)
    unpacked_bytes: int | None = None
    copy: tuple = ()                # files of the pack that are needed in a second folder of it, after unpacking:
                                    # ({"from": folder, "match": [name patterns], "to": folder},)

    def download_bytes(self):
        """(known bytes, number of files whose size is not known)."""
        return sum(f.size or 0 for f in self.files), sum(1 for f in self.files if f.size is None)

    def why_not(self):
        return [w for w in (f.why_not() for f in self.files) if w]


@dataclass
class Pack:
    name: str
    label: str
    version: str
    source: str
    needed_for: str
    builds: list = field(default_factory=list)
    page: str = ""
    read_on: str = ""
    tested: bool = False
    note: str = ""

    def build_for(self, machine):
        for b in self.builds:
            if machine in b.machines: return b
        return None


@dataclass
class Manifest:
    packs: list
    read_on: str = ""
    path: str = ""

    def names(self):
        return tuple(p.name for p in self.packs)

    def pack(self, name):
        for p in self.packs:
            if p.name == name: return p
        raise ValueError("no pack named %r" % (name,))


def _file(d, where):
    for key in ("name",):
        if not isinstance(d.get(key), str) or not d[key]: raise ManifestError("%s: a file needs a %s" % (where, key))
    name = d["name"]
    where = "%s, file %s" % (where, name)
    if "/" in name or "\\" in name or name in (".", "..") or ":" in name: raise ManifestError("%s: the name must be a plain file name" % where)
    address, size, sha = d.get("address"), d.get("size"), d.get("sha256")
    if address is not None and not address_ok(address): raise ManifestError("%s: the address must be https" % where)
    if size is not None and (not isinstance(size, int) or isinstance(size, bool) or size < 0): raise ManifestError("%s: the size must be a whole number of bytes or null" % where)
    if sha is not None and not (isinstance(sha, str) and _HEX64.match(sha)): raise ManifestError("%s: the SHA-256 must be 64 small hex digits or null" % where)
    git = d.get("git_sha1")
    if git is not None and not (isinstance(git, str) and _HEX40.match(git)): raise ManifestError("%s: git_sha1 must be 40 small hex digits or null" % where)
    kind = d.get("unpack", "file")
    if kind not in UNPACK_KINDS: raise ManifestError("%s: unpack must be one of %s" % (where, ", ".join(UNPACK_KINDS)))
    to = d.get("to", "")
    if kind in ("file", "dmg") and not inside(to): raise ManifestError("%s: \"to\" must be a path inside the target" % where)
    strip = d.get("strip", 0)
    if not isinstance(strip, int) or isinstance(strip, bool) or strip < 0: raise ManifestError("%s: strip must be 0 or more" % where)
    return PackFile(name, address, size, sha, kind, to, strip, git, d.get("page", ""), d.get("note", ""))


def _build(d, where):
    machines = tuple(d.get("machines") or ())
    if not machines or any(m not in MACHINES for m in machines): raise ManifestError("%s: machines must be from %s" % (where, ", ".join(MACHINES)))
    target = d.get("target")
    if not inside(target): raise ManifestError("%s: the target must be a folder inside the data folder" % where)
    files = [_file(f, where) for f in d.get("files") or ()]
    if not files: raise ManifestError("%s: a build needs at least one file" % where)
    names = [f.name for f in files]
    if len(set(n.lower() for n in names)) != len(names): raise ManifestError("%s: two files have the same name" % where)
    kinds = set(f.unpack for f in files)
    if "file" in kinds and len(kinds) > 1: raise ManifestError("%s: plain files and archives cannot share one build" % where)
    probe = tuple(d.get("probe") or ())
    write = tuple(d.get("write") or ())
    for p in probe:
        if not inside(p): raise ManifestError("%s: a probe must be a path inside the target" % where)
    for w in write:
        if not inside(w.get("to")) or not isinstance(w.get("text"), str): raise ManifestError("%s: a \"write\" needs \"to\" and \"text\"" % where)
    copy = tuple(d.get("copy") or ())
    for c in copy:
        match = c.get("match")
        if not inside(c.get("from")) or not inside(c.get("to")) or not isinstance(match, list) or not match \
                or not all(isinstance(m, str) and m and "/" not in m and "\\" not in m for m in match):
            raise ManifestError("%s: a \"copy\" needs \"from\", \"to\" and a list of file names in \"match\"" % where)
    unpacked = d.get("unpacked_bytes")
    if unpacked is not None and (not isinstance(unpacked, int) or unpacked < 0): raise ManifestError("%s: unpacked_bytes must be a number or null" % where)
    return Build(machines, target, files, probe, write, unpacked, copy)


def parse(data, path=""):
    if not isinstance(data, dict): raise ManifestError("the manifest must be a JSON object")
    if data.get("schema") != SCHEMA: raise ManifestError("the manifest's schema must be %d" % SCHEMA)
    out, seen = [], set()
    for d in data.get("packs") or ():
        name = d.get("name")
        if not isinstance(name, str) or not re.match(r"^[a-z][a-z0-9_]*$", name): raise ManifestError("a pack's name must be small letters, digits and _")
        if name in seen: raise ManifestError("two packs are named %s" % name)
        seen.add(name)
        for key in ("label", "version", "source", "needed_for"):
            if not isinstance(d.get(key), str) or not d[key]: raise ManifestError("pack %s needs a %s" % (name, key))
        builds = [_build(b, "pack %s" % name) for b in d.get("builds") or ()]
        used = [m for b in builds for m in b.machines]
        if len(used) != len(set(used)): raise ManifestError("pack %s has two builds for one kind of machine" % name)
        out.append(Pack(name, d["label"], d["version"], d["source"], d["needed_for"], builds, d.get("page", ""),
                        d.get("read_on", ""), bool(d.get("tested", False)), d.get("note", "")))
    if not out: raise ManifestError("the manifest lists no packs")
    return Manifest(out, data.get("read_on", ""), path)


def load(path=None):
    path = path or default_path()
    try:
        with open(path, "r", encoding="utf-8") as fh: data = json.load(fh)
    except OSError as e: raise ManifestError("the list of downloads could not be read: %s" % e)
    except ValueError as e: raise ManifestError("the list of downloads is not valid JSON: %s" % e)
    return parse(data, path)


def _has_nvidia(env=None):
    """True if NVIDIA's driver is on this Windows PC. It looks for the driver's own files and starts nothing."""
    env = os.environ if env is None else env
    root = env.get("SystemRoot") or env.get("WINDIR") or r"C:\Windows"
    return any(os.path.exists(os.path.join(root, "System32", f)) for f in ("nvcuda64.dll", "nvcuda.dll", "nvidia-smi.exe"))


def detect_machine(system=None, arch=None, has_nvidia=None, env=None):
    """(machine, sentence). machine is None for a computer the Studio does not support, and the sentence says so."""
    system = system or paths.current_system()
    arch = (arch or platform.machine() or "").lower()
    if system == paths.WINDOWS:
        if arch in ("amd64", "x86_64"):
            if has_nvidia is None: has_nvidia = _has_nvidia(env)
            m = WINDOWS_NVIDIA if has_nvidia else WINDOWS_CPU
            return m, "This is %s." % MACHINE_WORDS[m]
        return None, "This Windows computer has a processor the Studio does not support yet. It needs an Intel or AMD processor."
    if system == paths.MAC:
        if arch in ("arm64", "aarch64"): return MAC_ARM, "This is %s." % MACHINE_WORDS[MAC_ARM]
        return None, "This Mac has an Intel processor. The Studio needs a Mac with Apple Silicon."
    return None, "The Studio runs on Windows and on Macs with Apple Silicon. This computer is neither."

