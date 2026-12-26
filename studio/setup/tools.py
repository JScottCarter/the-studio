"""Finding Blender and ffmpeg, and saying in plain words what is missing. Plain Python, no Qt.
SPDX-License-Identifier: GPL-3.0-or-later

    found = tools.find_blender(chosen, downloaded)     # .path, .version, .where, .problems
    path, sentence = tools.find_ffmpeg(chosen, runtime_folder)

Blender is looked for in the order ARCHITECTURE.md gives, and nowhere else:
  1. the path in Settings (settings.json "folders.blender", an advanced setting; a program or the folder it is in)
  2. the one the Studio downloaded (<data>/runtime/blender/5.2/)
The computer is not searched for other Blenders: a wrong version fails in odd ways.

Its version is read by running `blender --version` once. The answer is remembered for that exact file (its
path, size and date), in memory and, when a cache file is given, on disk, so later starts run nothing.
Starting a program takes a moment, so the window's thread passes ask=False (amendment 8) and a worker asks.
It must be 5.2.x. Which 5.2.x is not held here: packs.json pins the one that is downloaded.

ffmpeg: looked for in Settings ("folders.ffmpeg"), then <data>/runtime/ffmpeg/, where the Studio's own goes (amendment
16). Only one with ffprobe beside it counts: recording needs both. Making a plain video needs none (Blender has its own),
so a missing ffmpeg is a note, not a problem.
"""
import json
import os
import re
import subprocess
from dataclasses import dataclass, field

from ..core import paths
from ..core.version import BLENDER_SERIES
from . import refusals

_VERSION = re.compile(r"\bBlender\s+(\d+)\.(\d+)(?:\.(\d+))?")
_memory = {}


@dataclass
class Found:
    path: str | None = None            # the Blender to use, or None
    version: str = ""                  # "5.2.3"
    where: str = ""                    # "settings" | "downloaded" | ""
    problems: list = field(default_factory=list)      # sentences for the person, most useful first
    unasked: list = field(default_factory=list)       # with ask=False: programs whose version is not known yet


# Windows reads a new program and its libraries through before the first start. On a new, slow PC Blender needed more
# than 30 seconds for that (Dec 24, 2026), and a sound Blender was called broken.
VERSION_SECONDS = 300


def _run_version(path, timeout=VERSION_SECONDS):
    """The text `blender --version` prints. Raises OSError or subprocess.SubprocessError if it cannot be run."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run([path, "--version"], capture_output=True, timeout=timeout, creationflags=flags,
                          stdin=subprocess.DEVNULL)
    text = done.stdout.decode("utf-8", "replace") + "\n" + done.stderr.decode("utf-8", "replace")
    if refusals.kind(text, done.returncode) == refusals.BLOCKED: raise refusals.Refused("stopped by Windows")
    return text


def parse_version(text):
    """'Blender 5.2.3 LTS\\n\\tbuild date...' -> '5.2.3'. '' if no such line."""
    m = _VERSION.search(text or "")
    if not m: return ""
    return "%s.%s.%s" % (m.group(1), m.group(2), m.group(3) or "0")


def _key(path):
    st = os.stat(path)
    return "%s|%d|%d" % (os.path.normcase(os.path.abspath(path)), st.st_size, int(st.st_mtime))


def _read_cache(cache_file):
    try:
        with open(cache_file, "r", encoding="utf-8") as fh: data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError): return {}


NOT_ASKED = "Blender is being looked at. This takes a moment."


def blender_version(path, runner=None, cache_file=None, ask=True):
    """(version text, sentence). The version is '' when it could not be read, and the sentence says why.

    ask=False never starts a program: it gives the remembered answer, or ('', NOT_ASKED). The window's thread
    uses that, and a worker thread asks."""
    try: key = _key(path)
    except OSError: return "", "There is no Blender at %s." % path
    if key in _memory: return _memory[key]
    stored = _read_cache(cache_file) if cache_file else {}
    if isinstance(stored.get(key), str) and stored[key]:
        _memory[key] = (stored[key], "")
        return _memory[key]
    if not ask: return "", NOT_ASKED
    try: text = (runner or _run_version)(path)
    except subprocess.TimeoutExpired:
        _memory[key] = ("", "Blender at %s did not answer within %d minutes. The first start can be slow on a new computer, "
                             "so try again." % (path, VERSION_SECONDS // 60))
        return _memory[key]
    except (OSError, subprocess.SubprocessError) as e:
        if isinstance(e, refusals.Refused) or refusals.kind(str(e), getattr(e, "winerror", None)) == refusals.BLOCKED:
            _memory[key] = ("", refusals.sentence("Blender", refusals.BLOCKED))
            return _memory[key]
        _memory[key] = ("", "Blender at %s could not be started (%s)." % (path, getattr(e, "strerror", None) or type(e).__name__))
        return _memory[key]
    version = parse_version(text)
    if not version:
        _memory[key] = ("", "The program at %s did not say it is Blender." % path)     # not asked again this session
        return _memory[key]
    _memory[key] = (version, "")
    if cache_file:
        try:
            os.makedirs(os.path.dirname(cache_file), exist_ok=True)
            stored[key] = version
            tmp = cache_file + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh: json.dump(stored, fh, indent=2)
            os.replace(tmp, cache_file)
        except OSError: pass                                  # remembering is a kindness, not a need
    return version, ""


def forget_failures():
    """A Blender that did not answer is asked again next time. Windows can block a program once and then let it run."""
    for key, (version, _) in list(_memory.items()):
        if not version: _memory.pop(key, None)


def series_ok(version, series=BLENDER_SERIES):
    return version.startswith(series + ".")


def program_in(chosen, system=None):
    """Settings may hold the program itself or the folder it is in. Returns the program's path (which may not exist)."""
    system = system or paths.current_system()
    if os.path.isdir(chosen):
        if system == paths.MAC:
            inner = "Contents/MacOS/Blender" if chosen.rstrip("/").endswith(".app") else "Blender.app/Contents/MacOS/Blender"
            return os.path.join(chosen, *inner.split("/"))
        return os.path.join(chosen, "blender.exe" if system == paths.WINDOWS else "blender")
    return chosen


def find_blender(chosen, downloaded, series=BLENDER_SERIES, runner=None, cache_file=None, system=None, ask=True):
    """Settings first, then the downloaded one. `chosen` is settings "folders.blender" ('' = not set).

    ask=False starts no program (see blender_version); a Blender not yet looked at is listed in `.unasked`."""
    out = Found()

    def version_of(program):
        version, why = blender_version(program, runner, cache_file, ask)
        if why == NOT_ASKED: out.unasked.append(program)
        return version, why
    if chosen:
        program = program_in(chosen, system)
        if not os.path.isfile(program):
            out.problems.append("Settings point to a Blender at %s, but nothing is there." % chosen)
        else:
            version, why = version_of(program)
            if not version: out.problems.append(why)
            elif not series_ok(version, series):
                out.problems.append("The Blender chosen in Settings is version %s. The Studio needs Blender %s." % (version, series))
            else:
                out.path, out.version, out.where = program, version, "settings"
                return out
    if downloaded and os.path.isfile(downloaded):
        version, why = version_of(downloaded)
        if not version: out.problems.append(why)
        elif not series_ok(version, series):
            out.problems.append("The downloaded Blender is version %s. The Studio needs Blender %s." % (version, series))
        else:
            out.path, out.version, out.where = downloaded, version, "downloaded"
            if chosen: out.problems.append("The Blender the Studio downloaded is being used instead.")
            return out
    else:
        out.problems.append("Blender %s has not been downloaded yet." % series)
    return out


def find_ffmpeg(chosen, runtime_folder, system=None):
    """(path or None, sentence). Looks in Settings, then the Studio's own runtime/ffmpeg folder. Runs nothing."""
    system = system or paths.current_system()
    end = ".exe" if system == paths.WINDOWS else ""
    for base in (chosen, runtime_folder):
        if not base: continue
        for candidate in ((base,) if os.path.isfile(base) else (os.path.join(base, "ffmpeg" + end), os.path.join(base, "bin", "ffmpeg" + end))):
            if os.path.isfile(candidate) and os.path.isfile(os.path.join(os.path.dirname(candidate), "ffprobe" + end)):
                return candidate, "ffmpeg is at %s." % candidate
    if chosen:
        return None, "Settings point to an ffmpeg at %s, but ffmpeg and ffprobe are not there together. Recording needs both." % chosen
    return None, "There is no ffmpeg here yet. Recording needs it. Making a video without a picture style does not."


def read_settings(settings_file):
    """The "folders" part of settings.json, read without stream C's code. A missing or broken file gives {}."""
    try:
        with open(settings_file, "r", encoding="utf-8") as fh: data = json.load(fh)
        folders = data.get("folders") if isinstance(data, dict) else None
        return folders if isinstance(folders, dict) else {}
    except (OSError, ValueError): return {}
