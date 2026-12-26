"""Where the Studio keeps things, on Windows and on Mac. SPDX-License-Identifier: GPL-3.0-or-later

Sources: ARCHITECTURE.md ("Where Blender and ffmpeg sit"), CONTRACT_settings_providers.md section 1,
CONTRACT_project.md section 1, CONTRACT_jobs.md section 8.

                 Windows                              Mac
    config       %APPDATA%\\Studio                     ~/Library/Application Support/Studio
    data         %LOCALAPPDATA%\\Studio                ~/Library/Application Support/Studio
    cache        %LOCALAPPDATA%\\Studio\\cache          ~/Library/Caches/Studio
    projects     Documents\\Studio                     ~/Documents/Studio

Every function only works out a path. None creates a folder (use ensure()) and none looks for a program:
whether a tool is really there is stream D's `setup.api.tools()`.

Every function takes an optional `system` ("windows" or "mac"), `env` and `home`, so both systems can be
tested on one machine. Paths come back as text, written the way that system writes them.

STUDIO_HOME, when set, moves everything under one folder (config, data, data/cache, projects). Tests and a
portable copy use it. It is never set for a normal installed run.
"""
import ntpath
import os
import posixpath
import sys

from .version import BLENDER_SERIES, FOLDER_NAME

WINDOWS, MAC, OTHER = "windows", "mac", "other"


def current_system():
    if sys.platform == "win32": return WINDOWS
    if sys.platform == "darwin": return MAC
    return OTHER                         # not a supported system; used only by developers and test machines


def _ctx(system, env, home):
    system = system or current_system()
    env = os.environ if env is None else env
    mod = ntpath if system == WINDOWS else posixpath
    if home is None:
        home = env.get("USERPROFILE") if system == WINDOWS else env.get("HOME")
        if not home and system == current_system(): home = os.path.expanduser("~")
        if not home: raise RuntimeError("the user folder is not known: pass home=")
    return system, env, mod, home


def _override(env, mod, *parts):
    root = env.get("STUDIO_HOME")
    return mod.join(root, *parts) if root else None


def config_dir(system=None, env=None, home=None):
    """Small things that are the person's choices: settings.json."""
    system, env, mod, home = _ctx(system, env, home)
    o = _override(env, mod, "config")
    if o: return o
    if system == WINDOWS: return mod.join(env.get("APPDATA") or mod.join(home, "AppData", "Roaming"), FOLDER_NAME)
    if system == MAC: return mod.join(home, "Library", "Application Support", FOLDER_NAME)
    return mod.join(env.get("XDG_CONFIG_HOME") or mod.join(home, ".config"), FOLDER_NAME)


def data_dir(system=None, env=None, home=None):
    """Large things tied to this computer: runtime (Blender, the engine site), models, logs."""
    system, env, mod, home = _ctx(system, env, home)
    o = _override(env, mod, "data")
    if o: return o
    if system == WINDOWS: return mod.join(env.get("LOCALAPPDATA") or mod.join(home, "AppData", "Local"), FOLDER_NAME)
    if system == MAC: return mod.join(home, "Library", "Application Support", FOLDER_NAME)
    return mod.join(env.get("XDG_DATA_HOME") or mod.join(home, ".local", "share"), FOLDER_NAME)


def cache_dir(system=None, env=None, home=None):
    """Working files that can be made again: depth frames, check frames, fitted looks.

    Windows: <data>\\cache. Mac: ~/Library/Caches/Studio (CONTRACT_settings_providers.md section 1 names that
    folder; CONTRACT_jobs.md section 8 writes it as "<data>/cache". This function is the one place that decides,
    so job hosts must take the cache from here and not join "cache" onto the data folder themselves)."""
    system, env, mod, home = _ctx(system, env, home)
    o = _override(env, mod, "data", "cache")
    if o: return o
    if system == MAC: return mod.join(home, "Library", "Caches", FOLDER_NAME)
    if system == WINDOWS: return mod.join(data_dir(system, env, home), "cache")
    return mod.join(env.get("XDG_CACHE_HOME") or mod.join(home, ".cache"), FOLDER_NAME)


def _windows_documents():
    """The real Documents folder (it may have been moved, for example into OneDrive). None if it cannot be asked."""
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

        # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
        fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
        shell32, ole32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p)]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        out = ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) != 0: return None
        value = out.value
        ole32.CoTaskMemFree(ctypes.cast(out, ctypes.c_void_p))
        return value or None
    except Exception:
        return None


def documents_dir(system=None, env=None, home=None):
    asked = system is None and env is None and home is None
    system, env, mod, home = _ctx(system, env, home)
    if asked and system == WINDOWS:
        real = _windows_documents()
        if real: return real
    return mod.join(home, "Documents")


def projects_dir(chosen="", system=None, env=None, home=None):
    """Where projects live. `chosen` is settings.json "folders.projects"; empty means the default."""
    if chosen: return chosen
    s, e, mod, _ = _ctx(system, env, home)
    o = _override(e, mod, "projects")
    if o: return o
    return mod.join(documents_dir(system, env, home), FOLDER_NAME)


def _under(base, *parts, system=None, env=None, home=None):
    _, _, mod, _ = _ctx(system, env, home)
    return mod.join(base(system, env, home), *parts)


def settings_file(system=None, env=None, home=None): return _under(config_dir, "settings.json", system=system, env=env, home=home)
def logs_dir(system=None, env=None, home=None): return _under(data_dir, "logs", system=system, env=env, home=home)
def app_log(system=None, env=None, home=None): return _under(data_dir, "logs", "app.log", system=system, env=env, home=home)
def runtime_dir(system=None, env=None, home=None): return _under(data_dir, "runtime", system=system, env=env, home=home)
def engine_site_dir(system=None, env=None, home=None): return _under(data_dir, "runtime", "engine-site", system=system, env=env, home=home)
def ffmpeg_dir(system=None, env=None, home=None): return _under(data_dir, "runtime", "ffmpeg", system=system, env=env, home=home)
def voice_tools_dir(system=None, env=None, home=None): return _under(data_dir, "runtime", "voice", system=system, env=env, home=home)
def matte_model(system=None, env=None, home=None): return _under(data_dir, "runtime", "matte", "rvm_mobilenetv3_fp32.onnx", system=system, env=env, home=home)
def hf_home(system=None, env=None, home=None): return _under(data_dir, "models", "hf-cache", system=system, env=env, home=home)
def depth_cache(system=None, env=None, home=None): return _under(cache_dir, "depth", system=system, env=env, home=home)
def timings_file(system=None, env=None, home=None): return _under(data_dir, "timings.json", system=system, env=env, home=home)


def blender_dir(version=BLENDER_SERIES, system=None, env=None, home=None):
    """The folder a downloaded Blender unpacks into: <data>/runtime/blender/<version>."""
    return _under(data_dir, "runtime", "blender", version, system=system, env=env, home=home)


def blender_binary(version=BLENDER_SERIES, system=None, env=None, home=None):
    """Where the downloaded Blender's program is expected. Stream D confirms the inner layout of each download."""
    s, _, mod, _ = _ctx(system, env, home)
    base = blender_dir(version, system, env, home)
    if s == WINDOWS: return mod.join(base, "blender.exe")
    if s == MAC: return mod.join(base, "Blender.app", "Contents", "MacOS", "Blender")
    return mod.join(base, "blender")


def app_root():
    """The folder that holds `studio/` and `engines/` (this repository, or the installed app)."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def in_the_program(folder, root=None):
    """True for a folder in the Studio's own: an update replaces it whole, and people who unzipped it remove it by deleting it.
    Studio.pyw is there only when it was installed or unzipped."""
    root = root or app_root()
    if not os.path.isfile(os.path.join(root, "Studio.pyw")): return False
    home = os.path.dirname(root)
    if os.path.isfile(os.path.join(home, "start", "sitecustomize.py")): home = os.path.dirname(home)      # the unzipped folder
    home, folder = (os.path.normcase(os.path.realpath(p)) for p in (home, folder))
    return folder == home or folder.startswith(home + os.sep)


def engines_dir():
    """The Take Editor's scripts: `E` in CONTRACT_jobs.md section 9."""
    return os.path.join(app_root(), "engines", "takeeditor")


def python_program(program=None):
    """The Python to start child processes with. The installed app runs on pythonw.exe, which has no console. A child
    started with that would make every console program under it, such as Blender, open a window of its own."""
    program = program or sys.executable
    folder, name = os.path.split(program)
    if name.lower() == "pythonw.exe":
        beside = os.path.join(folder, "python.exe")
        if os.path.isfile(beside): return beside
    return program


def tool_layout(system=None, env=None, home=None, python=None):
    """The default place of every tool, with the keys of job.json "tools" and of `setup.api.tools()`.

    This says where each thing belongs, not whether it is there. ffmpeg is None until one is found; voice_tools and matte may stay None.
    Stream D's tools() starts from this, applies the settings (folders.blender, folders.ffmpeg), and checks."""
    return {
        "python": python or python_program(),
        "engines": engines_dir(),
        "blender": blender_binary(BLENDER_SERIES, system, env, home),
        "ffmpeg": None,
        "engine_site": engine_site_dir(system, env, home),
        "voice_tools": voice_tools_dir(system, env, home),
        "matte": matte_model(system, env, home),
        "hf_home": hf_home(system, env, home),
        "depth": depth_cache(system, env, home),
        "cache": cache_dir(system, env, home),
    }


def ensure(path):
    """Make the folder (and its parents) if it is not there. Returns the path."""
    os.makedirs(path, exist_ok=True)
    return path


def to_project_path(project_folder, path):
    """An absolute path inside a project -> the form project.json keeps: relative, forward slashes."""
    return os.path.relpath(path, project_folder).replace("\\", "/")


def from_project_path(project_folder, relative):
    """The reverse: a project.json path -> an absolute path on this system."""
    return os.path.normpath(os.path.join(project_folder, *relative.split("/")))
