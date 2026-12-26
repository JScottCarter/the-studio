"""The setup layer's working part: looking at what is there, and fetching one pack. Plain Python, no Qt.
SPDX-License-Identifier: GPL-3.0-or-later

Rooms do not use this module. They use `studio.setup.api`, which runs this on a worker thread and reports by
signal (AMENDMENTS.md, amendments 5 and 8). Everything here that takes time BLOCKS.

    w = work.Work()                       # the real folders; tests pass folders, a manifest and a machine in
    w.status()                            # quick: small files only, never online, starts no program
    w.need()                              # quick
    w.install("blender", progress)        # blocks until the pack is ready, or raises
    w.fetch_ahead("blender", progress)    # blocks: only downloads, for the install() that follows
    w.check("blender", progress)          # blocks: looks at every file; a damaged pack becomes "broken"
    w.tools_report()                      # quick: (tools, problems, notes, Blenders not looked at yet)
    w.look_at_blender(path)               # blocks: runs `blender --version` once and remembers the answer

install(pack, progress):
  - progress(done_bytes, total_bytes, phase), phase "downloading" or "checking". If it returns False the work
    stops with verify.Stopped; the partial file is kept and the next install carries on from it.
  - Before anything is fetched it checks the disk has room for the download and the unpacked files, and raises
    SetupError with a plain sentence if not.
  - Every file is checked against its SHA-256 before it is used. A wrong one is moved to <data>/set_aside and
    SetupError is raised; nothing of it is unpacked.
  - An archive is unpacked into a new folder beside its target, and only a complete one takes the target's
    place. A folder it replaces is moved to <data>/set_aside. Stop is honoured while downloading and checking;
    once unpacking has begun it runs to its end (15 minutes or more for the largest on a slow computer). If the
    computer or the Studio is closed meanwhile, the next install keeps the files that are whole and carries on.
  - Errors: SetupError (its `.sentence` is for the person), ValueError for a pack name that does not exist.

Nothing is ever deleted by this module. Under the data folder it keeps:
    downloads/<pack>/     the archives as downloaded (kept, so a repair needs no second download), and .part files
    packs/<pack>.json     a receipt for each installed pack: version, and every unpacked file's size and SHA-256
    packs/<pack>.unpacking.json    which archives the folder being unpacked belongs to
    packs/tool_versions.json    the Blender versions already read
    set_aside/            anything that failed a check or was replaced, with the time in its name
Whether the app may remove a finished archive or empty set_aside is the owner's decision (packaging/PLAN.md).
"""
import errno
import fnmatch
import json
import os
import shutil
import sys
import time
import zipfile
from dataclasses import dataclass

from ..core import paths
from . import download, packs, tools as tool_finder, unpack, verify
from .verify import Stopped

PACK_STATES = ("ready", "missing", "downloading", "paused", "checking", "broken")
READY, MISSING, DOWNLOADING, PAUSED, CHECKING, BROKEN = PACK_STATES
UNPACK_GUESS = 2            # an archive whose unpacked size is not in the manifest is taken to need twice its size
AHEAD_TIMEOUT = 5                    # seconds of silence from a server, for a file fetched early
_MODEL_PREFIX = "model_"


class SetupError(Exception):
    """Something the person needs to be told. `sentence` is the text to show."""
    def __init__(self, sentence):
        super().__init__(sentence)
        self.sentence = sentence


class _InvalidPack(SetupError):
    """The downloaded contents failed validation."""


@dataclass(frozen=True)
class PackStatus:                 # amendment 5
    name: str
    label: str
    version: str
    state: str
    size_bytes: int               # the download's size; -1 = not known yet
    done_bytes: int               # what is already on disk of it
    source: str
    needed_for: str
    sentence: str


@dataclass(frozen=True)
class Need:                       # amendment 5
    bytes_to_fetch: int
    unknown_sizes: int
    room_needed_bytes: int
    free_bytes: int
    enough_room: bool


class Work:
    def __init__(self, system=None, env=None, home=None, manifest=None, machine=None, settings=None,
                 free_bytes=None, sleep=time.sleep, blender_runner=None, waits=download.WAITS, chunk=download.CHUNK):
        """Everything can be passed in, so tests never touch the person's real folders.

        manifest: a packs.Manifest or a path to a packs.json; None = packaging/packs/packs.json.
        machine: "windows_nvidia" | "windows_cpu" | "mac_arm"; None = look at this computer.
        settings: the "folders" part of settings.json as a dict; None = read settings.json each time.
        free_bytes: the free room on the disk; None = ask the disk."""
        self._where = (system, env, home)
        self._manifest = manifest
        self._machine, self._machine_sentence = machine, ""
        self._settings = settings
        self._receipts, self._staged = {}, {}
        self._free, self._sleep, self._runner, self._waits, self._chunk = free_bytes, sleep, blender_runner, waits, chunk

    # ---- where things are
    def data(self, *parts):
        return os.path.join(paths.data_dir(*self._where), *parts)

    def _target(self, build):
        return self.data(*build.target.split("/"))

    def _aside(self):
        return self.data("set_aside")

    def _versions_file(self):
        return self.data("packs", "tool_versions.json")

    def _folders(self):
        if self._settings is None: return tool_finder.read_settings(paths.settings_file(*self._where))
        return self._settings

    @property
    def manifest(self):
        if self._manifest is None or isinstance(self._manifest, str):
            try: self._manifest = packs.load(self._manifest)
            except packs.ManifestError as e: raise SetupError("The list of downloads is damaged (%s). Download the Studio again." % e)
        return self._manifest

    @property
    def machine(self):
        if self._machine is None and not self._machine_sentence:
            self._machine, self._machine_sentence = packs.detect_machine(self._where[0])
        return self._machine

    def machine_sentence(self):
        return "" if self.machine else self._machine_sentence

    # ---- receipts
    def _receipt_file(self, name):
        return self.data("packs", name + ".json")

    def _receipt(self, name):
        """Read again only when the file has changed: the engine's lists thousands of files, and the window asks often."""
        path = self._receipt_file(name)
        try:
            st = os.stat(path)
            stamp = st.st_mtime_ns, st.st_size
            kept = self._receipts.get(name)
            if kept is not None and kept[0] == stamp: return kept[1]
            with open(path, "r", encoding="utf-8") as fh: data = json.load(fh)
        except (OSError, ValueError): return None
        data = data if isinstance(data, dict) else None
        self._receipts[name] = stamp, data
        return data

    def _write_receipt(self, pack, build, files, broken=()):
        path = self._receipt_file(pack.name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = {"name": pack.name, "version": pack.version, "machine": self.machine, "target": build.target,
                "installed": time.strftime("%Y-%m-%dT%H:%M:%S"), "files": [list(f) for f in files], "broken": list(broken)}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh: json.dump(data, fh)
        verify.move(tmp, path)
        self._receipts.pop(pack.name, None)

    # ---- state
    def _packs(self):
        """The packs made for this kind of computer. On one that is not supported all of them are listed, as missing.
        A pack that a supported computer has no build of (ffmpeg on a Mac) is left out: it must not count as missing."""
        return [p for p in self.manifest.packs if self.machine is None or p.build_for(self.machine) is not None]

    def _find_blender(self, downloaded, ask):
        return tool_finder.find_blender((self._folders().get("blender") or "").strip(), downloaded, runner=self._runner,
                                        cache_file=self._versions_file(), system=self._where[0], ask=ask)

    def _state(self, pack):
        """(state, sentence, build). Quick: it reads the receipt and looks whether a few files exist."""
        if pack.name == "blender" and self._find_blender(None, ask=False).where == "settings":
            return READY, "The Blender chosen in Settings is being used.", pack.build_for(self.machine)
        if pack.name == "ffmpeg" and tool_finder.find_ffmpeg((self._folders().get("ffmpeg") or "").strip(), "", self._where[0])[0]:
            return READY, "The ffmpeg chosen in Settings is being used.", pack.build_for(self.machine)
        if self.machine is None: return MISSING, self._machine_sentence, None
        build = pack.build_for(self.machine)
        if build is None: return MISSING, "This is not made for this kind of computer.", None
        receipt = self._receipt(pack.name)
        target = self._target(build)
        if receipt and receipt.get("version") == pack.version and receipt.get("machine") == self.machine:
            gone = [p for p in build.probe if not os.path.exists(os.path.join(target, *p.split("/")))]
            if receipt.get("broken") or gone or not os.path.isdir(target):
                return BROKEN, "It is damaged. Fetch it again.", build
            return READY, "It is here.", build
        why = build.why_not()
        if why: return MISSING, "It cannot be fetched yet: %s." % why[0], build
        if receipt: return MISSING, "A different version is here. This one needs fetching.", build
        have = self._on_disk(pack, build)
        if have:
            size, unknown = build.download_bytes()
            count = download.size_words(have)
            if not unknown: count += " of " + download.size_words(size)
            return MISSING, "Part of it is here (%s). It picks up where it stopped." % count, build
        return MISSING, "Not fetched yet.", build

    def _download_dir(self, pack):
        return self.data("downloads", pack.name)

    def _file_done(self, pack, build, f):
        """Bytes of this file already on this computer (a whole file, a partial one, or one already in its place)."""
        if f.unpack == "file":
            placed = os.path.join(self._target(build), *f.to.split("/"))
            try: return os.path.getsize(placed)
            except FileNotFoundError: pass
        whole = os.path.join(self._download_dir(pack), f.name)
        for path in (whole, whole + ".part"):
            try: return os.path.getsize(path)
            except FileNotFoundError: continue
        return 0

    def _on_disk(self, pack, build):
        return sum(min(self._file_done(pack, build, f), f.size if f.size is not None else 1 << 62) for f in build.files)

    def _bytes_left(self, pack, build):
        return sum(max(0, f.size - self._file_done(pack, build, f)) for f in build.files if f.size is not None)

    def pack_status(self, name):
        pack = self.manifest.pack(name)
        state, sentence, build = self._state(pack)
        size = done = -1
        if build is not None:
            known, unknown = build.download_bytes()
            size = -1 if unknown else known
            done = known if state == READY and not unknown else self._on_disk(pack, build)
        return PackStatus(pack.name, pack.label, pack.version, state, size, max(done, 0), pack.source, pack.needed_for, sentence)

    def status(self):
        return [self.pack_status(p.name) for p in self._packs()]

    def _unpack_room(self, pack, build):
        if build.files[0].unpack == "file": return 0
        whole = build.unpacked_bytes if build.unpacked_bytes is not None else UNPACK_GUESS * build.download_bytes()[0]
        return max(0, whole - self._staged_bytes(pack, build))

    # ---- an unpacking that was cut off
    def _staging(self, build):
        return self._target(build) + ".staging"

    def _staging_note(self, pack):
        return self.data("packs", pack.name + ".unpacking.json")

    def _can_carry_on(self, pack, build):
        """The staging folder holds these same archives, so far as they got. A disk image is always copied afresh."""
        if any(f.unpack == "dmg" for f in build.files) or not os.path.isdir(self._staging(build)): return False
        try:
            with open(self._staging_note(pack), "r", encoding="utf-8") as fh: return json.load(fh) == [f.sha256 for f in build.files]
        except (OSError, ValueError): return False

    def _staged_bytes(self, pack, build):
        """Added up once: it can be 20,000 files. _install_archives has it added up again."""
        if pack.name not in self._staged:
            self._staged[pack.name] = _tree_bytes(self._staging(build)) if self._can_carry_on(pack, build) else 0
        return self._staged[pack.name]

    def need(self):
        """What is left to fetch over every pack that is not ready, and whether the disk has room for it."""
        fetch = unknown = room = 0
        for pack in self._packs():
            state, _, build = self._state(pack)
            if state == READY: continue
            if build is None: unknown += 1; continue
            _, missing_sizes = build.download_bytes()
            if missing_sizes: unknown += 1
            still = self._bytes_left(pack, build)
            fetch += still
            room += still + self._unpack_room(pack, build)
        if room: room += download.RESERVE
        free = self._free if self._free is not None else download.free_space(paths.data_dir(*self._where))
        return Need(fetch, unknown, room, free, free >= room)

    def no_room_sentence(self, need):
        return ("There is not enough room on this computer: about %s is needed and %s is free. "
                "Free up %s and try again. %s"
                % (download.size_words(need.room_needed_bytes), download.size_words(max(need.free_bytes, 0)),
                   download.size_words(need.room_needed_bytes - need.free_bytes),
                   "What was fetched is kept." if any(s.done_bytes for s in self.status()) else "Nothing was fetched."))

    # ---- install
    def install(self, name, progress=None, unpacking=None):
        """Fetch, check and unpack one pack. Blocks. Returns its PackStatus. Raises Stopped, SetupError, ValueError.

        unpacking(room): called once everything is fetched and checked and only the unpacking is left, which needs `room` bytes."""
        p = self.manifest.pack(name)                                  # ValueError for an unknown name
        tell = progress or (lambda done, total, phase: None)
        state, _, build = self._state(p)
        if state == READY: return self.pack_status(name)
        if self.machine is None: raise SetupError(self._machine_sentence)
        if build is None: raise SetupError("%s is not made for this kind of computer." % p.label)
        why = build.why_not()
        if why: raise SetupError("%s cannot be fetched yet: %s." % (p.label, why[0]))
        try:
            if build.files[0].unpack == "file": self._install_files(p, build, tell)
            else: self._install_archives(p, build, tell, unpacking)
        except (verify.WrongHash, _InvalidPack) as e:
            self._write_receipt(p, build, [], broken=[e.sentence])
            raise SetupError(e.sentence) from e
        except download.DownloadError as e:
            raise SetupError(e.sentence) from e
        except OSError as e:
            if e.errno == errno.ENOSPC:
                raise SetupError("This disk is full. Free up some room and try again. What was downloaded is kept.") from e
            if not isinstance(e, PermissionError): raise
            raise SetupError("A file of %s is in use by another program. Close Blender and any video being made, then try again."
                             % p.label) from e
        if p.name == "blender":                                        # we are on a worker thread: read its version now
            placed = paths.blender_binary(system=self._where[0], env=self._where[1], home=self._where[2])
            if os.path.isfile(placed): self.look_at_blender(placed)
        return self.pack_status(name)

    def fetch_ahead(self, name, progress, keep_free=0, sleep=time.sleep):
        """Bring the files of one pack to the downloads folder while another pack is unpacked. Blocks.

        Nothing is checked or put in its place here: install() finds the files, or the part of one that came, and does
        that. An error is for the log, not for the person: install() tries again and says what is wrong.
        progress() is called as each piece arrives; to stop, it raises Stopped. NoSpace is raised rather than leave less
        than keep_free bytes and the reserve. A silent server is given up on after a few seconds, so that stopping is quick."""""
        p = self.manifest.pack(name)
        state, _, build = self._state(p)
        if state == READY or build is None or build.why_not(): return
        for f in build.files:
            if f.unpack == "file" and os.path.isfile(os.path.join(self._target(build), *f.to.split("/"))): continue

            def tell(done, total):
                download.need_space(keep_free + max(0, total - done), self.data(), self._free)
                progress()
            download.fetch(f.address, os.path.join(self._download_dir(p), f.name), size=f.size, progress=tell,
                           aside_dir=self._aside(), sleep=sleep, waits=self._waits, timeout=AHEAD_TIMEOUT, chunk=self._chunk)

    def _fetch_checked(self, p, f, tell, base, total):
        """One file, fetched (or carried on) and checked. Returns its path in the downloads folder."""
        dest = os.path.join(self._download_dir(p), f.name)

        def stop_unless(answer):
            if answer is False: raise Stopped()
            return True
        down = lambda d, t: stop_unless(tell(base + d, total, DOWNLOADING))
        download.fetch(f.address, dest, size=f.size, progress=down, aside_dir=self._aside(), sleep=self._sleep, waits=self._waits,
                       chunk=self._chunk)
        done = base + os.path.getsize(dest)
        check = lambda d, t: stop_unless(tell(done, total, CHECKING))
        check(0, 0)
        verify.require(dest, self._aside(), f.size, f.sha256, f.git_sha1, check)
        return dest

    def _room(self, p, build, extra):
        still = self._bytes_left(p, build)
        so_far = "What was downloaded is kept." if self._on_disk(p, build) else "Nothing was downloaded."
        try: download.need_space(still + extra, paths.data_dir(*self._where), self._free, so_far=so_far)
        except download.NoSpace as e:
            raise SetupError(e.sentence) from e

    def _install_files(self, p, build, tell):
        """Plain files (the models): each is fetched, checked and moved to its place. One that is already good is left."""
        target = self._target(build)
        known, unknown = build.download_bytes()
        total = -1 if unknown else known
        todo, base = [], 0
        self._room(p, build, 0)
        for f in build.files:
            placed = os.path.join(target, *f.to.split("/"))
            if os.path.isfile(placed) and verify.check_file(
                placed, f.size, f.sha256, f.git_sha1,
                lambda done, size: tell(base + size, total, CHECKING),
            )[0]:
                base += os.path.getsize(placed)
            else:
                todo.append((f, placed))
        for f, placed in todo:
            got = self._fetch_checked(p, f, tell, base, total)
            verify.set_aside(placed, self._aside())                   # a damaged one that was in the way
            os.makedirs(os.path.dirname(placed), exist_ok=True)
            verify.move(got, placed)
            base += os.path.getsize(placed)
        self._write_texts(build, target)
        self._write_receipt(p, build, [(f.to, f.size, f.sha256 or "git:" + f.git_sha1) for f in build.files])

    def _write_texts(self, build, folder):
        for w in build.write:
            path = os.path.join(folder, *w["to"].split("/"))
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    if fh.read() == w["text"]: continue
            except OSError: pass
            verify.set_aside(path, self._aside())
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as fh: fh.write(w["text"])

    def _install_archives(self, p, build, tell, unpacking=None):
        """Archives (the engine site, Blender): all fetched and checked first, then unpacked beside the target, then swapped in."""
        self._staged.pop(p.name, None)                                # what is there now, and again after this try
        try: self._unpack_all(p, build, tell, unpacking)
        finally: self._staged.pop(p.name, None)

    def _unpack_all(self, p, build, tell, unpacking=None):
        target = self._target(build)
        known, unknown = build.download_bytes()
        total = -1 if unknown else known
        self._room(p, build, self._unpack_room(p, build))
        got, base = [], 0
        for f in build.files:
            path = self._fetch_checked(p, f, tell, base, total)
            got.append(path)
            base += os.path.getsize(path)
        if unpacking: unpacking(self._unpack_room(p, build))
        staging = self._staging(build)
        if not self._can_carry_on(p, build):
            verify.set_aside(staging, self._aside())
            os.makedirs(os.path.dirname(self._staging_note(p)), exist_ok=True)
            with open(self._staging_note(p), "w", encoding="utf-8") as fh: json.dump([f.sha256 for f in build.files], fh)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        receipt, written = [], set()
        for f, path in zip(build.files, got):
            try:
                if f.unpack == "dmg":
                    unpack.copy_from_dmg(path, f.to, staging)
                    receipt += _hash_tree(staging)
                else:
                    receipt += unpack.unzip(path, staging, strip=f.strip, wheel=(f.unpack == "wheel"),
                                            free_bytes=self._free, carry_on=written)
            except (unpack.UnsafeArchive, zipfile.BadZipFile) as error:
                verify.set_aside(path, self._aside())
                verify.set_aside(staging, self._aside())
                sentence = getattr(error, "sentence", "%s did not arrive as a readable archive. Fetch it again." % p.label)
                raise _InvalidPack(sentence) from error
        receipt += _copy_within(build, staging, {name.lower() for name, _, _ in receipt})
        self._write_texts(build, staging)
        gone = [x for x in build.probe if not os.path.exists(os.path.join(staging, *x.split("/")))]
        if gone:
            moved = verify.set_aside(staging, self._aside())
            for path in got:
                verify.set_aside(path, self._aside())
            raise _InvalidPack("%s unpacked, but %s is not in it, so it was not used. It has been set aside in %s."
                               % (p.label, gone[0], os.path.dirname(moved)))
        verify.set_aside(target, self._aside())                       # the old or damaged one, if any
        verify.move(staging, target)
        self._write_receipt(p, build, receipt)

    # ---- check again
    def check(self, name, progress=None):
        """Look at every file of one installed pack against its receipt. Blocks, and can take minutes.

        A damaged pack is marked, so status() says "broken"; install() then puts it right. A damaged model file
        is moved aside at once. Returns the PackStatus. progress(done_files, all_files, "checking") may stop it."""
        p = self.manifest.pack(name)
        build = p.build_for(self.machine) if self.machine else None
        receipt = self._receipt(p.name)
        if build is None or not receipt or receipt.get("version") != p.version: return self.pack_status(name)
        target, bad = self._target(build), []
        files = receipt.get("files") or []
        for i, (rel, size, digest) in enumerate(files):
            if progress and progress(i, len(files), CHECKING) is False: raise Stopped()
            path = os.path.join(target, *rel.split("/"))
            sha, git = (None, digest[4:]) if str(digest).startswith("git:") else (digest, None)
            if not verify.check_file(verify.long_path(path), size, sha, git)[0]:
                bad.append(rel)
                if build.files[0].unpack == "file": verify.set_aside(path, self._aside())
        if bad or receipt.get("broken"):
            self._write_receipt(p, build, files, broken=bad or receipt.get("broken"))
        return self.pack_status(name)

    # ---- tools
    def look_at_blender(self, path):
        """Run `blender --version` for this program and remember the answer. Blocks for a moment. Returns (version, sentence)."""
        return tool_finder.blender_version(path, self._runner, self._versions_file())

    def blender_report(self, ask=False):
        downloaded = paths.blender_binary(system=self._where[0], env=self._where[1], home=self._where[2])
        if "blender" not in self.manifest.names() or self.pack_status("blender").state != READY:
            downloaded = None
        return self._find_blender(downloaded, ask)

    def tools_report(self, ask=False):
        """(the tools dict, problems, notes, Blenders not looked at yet). Problems stop a video; notes do not.

        ask=False (the default) starts no program: a Blender whose version is not remembered counts as not there
        yet and is listed last, for look_at_blender() on a worker thread."""
        system, env, home = self._where
        layout = paths.tool_layout(system, env, home)
        folders = self._folders()
        problems, notes = [], []
        layout["python"] = paths.python_program()
        if not os.path.isdir(layout["engines"]):
            problems.append("The Studio's own editing scripts are missing. Download the Studio again.")
        found = self.blender_report(ask)
        layout["blender"] = found.path
        (notes if found.path else problems).extend(found.problems)
        layout["ffmpeg"], ffmpeg_note = tool_finder.find_ffmpeg((folders.get("ffmpeg") or "").strip(),
                                                                paths.ffmpeg_dir(system, env, home), system)
        notes.append(ffmpeg_note)
        rows = self.status()
        states = {s.name: s.state for s in rows}
        for s in rows:
            if s.state == READY or s.name in ("blender", "ffmpeg", *packs.OPTIONAL): continue       # the first two have their own sentence above; a video is made without the others
            problems.append("%s: %s" % (s.label, s.sentence))
        if states.get("engine_site") != READY: layout["engine_site"] = None
        if any(states.get(n) != READY for n in packs.VOICE_CLEANER): layout["voice_tools"] = None
        if any(states.get(n) != READY for n in packs.MATTE): layout["matte"] = None
        models = [state for name, state in states.items() if name.startswith(_MODEL_PREFIX) and name not in packs.OPTIONAL]
        if not models or any(state != READY for state in models): layout["hf_home"] = None
        if self.machine is None and self._machine_sentence not in problems: problems.insert(0, self._machine_sentence)
        return layout, problems, notes, found.unasked


def _tree_bytes(folder):
    total = 0
    for base, _, names in os.walk(verify.long_path(folder)):
        for name in names:
            try: total += os.path.getsize(os.path.join(base, name))
            except OSError: pass
    return total


def _copy_within(build, folder, unpacked=()):
    """Put the build's "copy" files in their second place. Returns their receipt lines. One that an archive put there
    (`unpacked`, small letters) is left; one from a run that was cut off may be half a file, so it is written again.

    Blender's python.exe needs Microsoft's runtime files, and Blender keeps them in blender.crt, where only blender.exe
    looks. A new Windows has no others, and only the program's own folder works: PATH does not (tested Dec 23, 2026)."""
    out = []
    for c in build.copy:
        source, to = os.path.join(folder, *c["from"].split("/")), os.path.join(folder, *c["to"].split("/"))
        if not os.path.isdir(source): continue                        # the build's probe says what must be there
        os.makedirs(verify.long_path(to), exist_ok=True)
        for name in sorted(os.listdir(source)):
            dest = verify.long_path(os.path.join(to, name))
            if (c["to"] + "/" + name).lower() in unpacked or not any(fnmatch.fnmatch(name.lower(), m.lower()) for m in c["match"]): continue
            shutil.copyfile(verify.long_path(os.path.join(source, name)), dest)
            out.append((c["to"] + "/" + name, os.path.getsize(dest), verify.sha256_of(dest)))
    return out


def _hash_tree(folder):
    out = []
    for base, _, names in os.walk(folder):
        for n in sorted(names):
            path = os.path.join(base, n)
            if os.path.islink(path): continue
            out.append((os.path.relpath(path, folder).replace(os.sep, "/"), os.path.getsize(path), verify.sha256_of(path)))
    return out
