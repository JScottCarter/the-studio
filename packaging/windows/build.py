"""Build the Windows installer. SPDX-License-Identifier: GPL-3.0-or-later

    python packaging/windows/build.py             make the zip and out/Studio-Setup-<version>.exe
    python packaging/windows/build.py --stage     only gather the files (works on any system)
    python packaging/windows/build.py --zip       make out/Studio-<version>.zip: unzip, then double-click (any system)

Needs Python 3.13 with pip and pefile. It downloads Python and the Inno Setup compiler from nuget.org and the
libraries in requirements.lock from pypi.org. Each file is checked against a SHA-256 written here or in the lock.

What is gathered, and where it lands on the person's computer:
    python/     Python 3.13, signed by its publisher, with the libraries and Microsoft's runtime files
    app/        this repository's studio/, engines/ and pack list, and Studio.pyw, which the Start menu opens
"""
import fnmatch
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORK = ROOT / "out" / "windows"
STAGE = WORK / "Studio"
NUGET = "https://api.nuget.org/v3-flatcontainer/%s/%s/%s.%s.nupkg"
PYTHON = ("python", "3.13.17", "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5")
INNO = ("tools.innosetup", "7.1.1", "116cc1548c861f2f9bb9aef9b3017ed834e49804b6435853a8b6ba2e8f76ba67")

# From this repository. Only files Git knows are taken, so nothing private beside them can slip in.
APP = ("studio", "engines", "packaging/packs/packs.json", "LICENSE", "NOTICE.md", "packaging/licences")
APP_LEFT_OUT = ("*/tests/*", "*/.claude/*", "studio/faces/calibration/*")

PYTHON_LEFT_OUT = ("include", "libs", "Lib/site-packages", "Lib/ensurepip", "Lib/venv")
# PySide6 brings all of Qt. The Studio uses these modules; what they load is worked out below.
QT_MODULES = ("QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtMultimedia", "QtMultimediaWidgets")
QT_PLUGINS = ("platforms", "styles", "imageformats", "iconengines", "multimedia", "networkinformation", "tls")
QT_BY_NAME = ("opengl32sw.dll", "d3dcompiler_47.dll")        # loaded by name on computers without a good graphics card
# Beside python.exe: a new Windows has none of these, and PyTorch and Blender's libraries look for them there.
RUNTIME = ("msvcp140*.dll", "vcruntime140*.dll", "concrt140.dll", "vcomp140.dll")
STARTER = "Open the Studio"     # the program people double-click in the zip
FIRST = """Extract the Studio before you open it.

1. Right-click the zip you downloaded and choose Extract All, then Extract. This can take several minutes.
2. In the new folder, double-click "Open the Studio". The first start can take a minute or two.

Keep the whole folder together, and keep your own files out of it. To remove the Studio, delete the folder.
The parts it downloaded take several GB. To remove those too, delete the folder %LOCALAPPDATA%\\Studio.
Your settings are in %APPDATA%\\Studio. Your projects are in Documents, unless you chose another folder.
"""


def app_version():
    text = (ROOT / "studio/core/version.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "([^"]+)"', text, re.M).group(1)


def nuget(name, version, sha256):
    """One package, downloaded once and checked. Returns its path."""
    path = WORK / "downloads" / ("%s.%s.zip" % (name, version))
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        with urllib.request.urlopen(NUGET % (name, version, name, version), timeout=120) as answer, open(part, "wb") as out:
            shutil.copyfileobj(answer, out)
        part.replace(path)
    found = hashlib.sha256(path.read_bytes()).hexdigest()
    if found != sha256: sys.exit("%s has SHA-256 %s, not %s. Nothing was built." % (path, found, sha256))
    return path


def unpack_tools(package, target):
    """The tools/ folder of a nuget package."""
    with zipfile.ZipFile(package) as z:
        for info in z.infolist():
            if not info.filename.startswith("tools/") or info.is_dir(): continue
            parts = info.filename.split("/")[1:]
            if ".." in parts: sys.exit("unsafe name in %s: %s" % (package, info.filename))
            to = target.joinpath(*parts)
            to.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(to, "wb") as out: shutil.copyfileobj(src, out)


def app_files():
    listed = subprocess.run(["git", "ls-files", "-z", "--", *APP], cwd=ROOT, check=True, capture_output=True).stdout
    names = [n for n in listed.decode("utf-8").split("\0") if n]
    return [n for n in names if not any(fnmatch.fnmatch(n, bad) for bad in APP_LEFT_OUT)]


def imports(path):
    """The libraries a Windows program file names, lower case."""
    import pefile
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                               pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
    entries = getattr(pe, "DIRECTORY_ENTRY_IMPORT", []) + getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", [])
    found = {e.dll.decode().lower() for e in entries}
    pe.close()
    return found


def missing_qt(path, libraries):
    return sorted(n for n in imports(path) if n.startswith("qt6") and n not in libraries)


def trim_qt(folder):
    """Keep the Qt modules in use and every library they load. Drop the rest (about two thirds)."""
    libraries = {p.name.lower(): p for p in folder.glob("*.dll")}
    todo = [folder / (m + ".pyd") for m in QT_MODULES] + [libraries[n] for n in QT_BY_NAME if n in libraries]
    for name in QT_PLUGINS:                      # a plugin for a part of Qt that is not here (Pdf) could not load
        todo += [p for p in (folder / "plugins" / name).glob("*.dll") if not missing_qt(p, libraries)]
    keep = set()
    while todo:
        path = todo.pop()
        if path in keep: continue
        keep.add(path)
        if missing_qt(path, libraries): sys.exit("%s needs %s" % (path.name, missing_qt(path, libraries)))
        todo += [libraries[n] for n in imports(path) if n in libraries]
    for path in sorted(folder.rglob("*"), reverse=True):
        if path.is_dir():
            if not any(path.iterdir()): path.rmdir()
        elif path not in keep and path.suffix != ".py": path.unlink()
        elif path.suffix == ".py" and path.parent != folder and "support" not in path.parts: path.unlink()


def gather():
    if STAGE.exists(): shutil.rmtree(STAGE)
    python, site = STAGE / "python", STAGE / "python" / "Lib" / "site-packages"
    unpack_tools(nuget(*PYTHON), python)
    for name in PYTHON_LEFT_OUT: shutil.rmtree(python / name, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-deps", "--no-compile", "--require-hashes",
                    "--only-binary=:all:", "--platform", "win_amd64", "--implementation", "cp", "--python-version", "3.13",
                    "--target", str(site), "-r", str(HERE / "requirements.lock")], check=True)
    shutil.rmtree(site / "bin", ignore_errors=True)
    for pattern in RUNTIME:
        for path in (site / "PySide6").glob(pattern):
            if not (python / path.name).exists(): shutil.copy2(path, python)      # Python's own are newer
    trim_qt(site / "PySide6")
    for name in app_files():
        to = STAGE / "app" / name
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, to)
    shutil.copy2(HERE / "Studio.pyw", STAGE / "app")
    # Compiled now, so the first start on a slow computer does not wait for it. The engines stay as they are:
    # their files are checked by SHA-256 and jobs read them as text.
    subprocess.run([sys.executable, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    "-s", str(STAGE),            # the files do not name the folder they were built in
                    str(python / "Lib"), str(STAGE / "app" / "studio")], check=True)
    size = sum(p.stat().st_size for p in STAGE.rglob("*") if p.is_file())
    print("Gathered %d MB in %s" % (size >> 20, STAGE), flush=True)


def compile_installer():
    inno = WORK / "inno"
    unpack_tools(nuget(*INNO), inno)
    subprocess.run([str(inno / "ISCC.exe"), "/Qp", "/DVersion=" + app_version(), "/DStage=" + str(STAGE),
                    "/O" + str(ROOT / "out"), str(HERE / "Studio.iss")], check=True)
    made = ROOT / "out" / ("Studio-Setup-%s.exe" % app_version())
    print("%s  %d MB  SHA-256 %s" % (made, made.stat().st_size >> 20, hashlib.sha256(made.read_bytes()).hexdigest()))


def standard_library(library, to):
    """Python's own library as one file, compiled, in the place and under the name Python looks for by itself."""
    with zipfile.ZipFile(to, "w") as z:                       # not compressed: a start reads it, and the outer zip is
        for path in sorted(library.rglob("*.pyc")):
            inside = path.relative_to(library)
            if inside.parts[0] == "site-packages": continue
            z.write(path, (inside.parent.parent / (path.name.split(".")[0] + ".pyc")).as_posix())


def left_out(name):
    """Files of the libraries that nothing runs: their own tests, type notes and sources in other languages."""
    return "/site-packages/" in name and ("/tests/" in name or "/sboms/" in name or name.endswith((".pyi", ".h", ".c", ".f", ".f90")))


def make_zip():
    """The Studio as one zip, with no program of our own in it. See start_here.py. The files are at the top of the zip,
    because Windows' Extract All makes a folder named after it. Extract All is slow for each file, so there are few:
    3,434 took 14 minutes on a slow PC."""
    python, made = STAGE / "python", ROOT / "out" / ("Studio-%s.zip" % app_version())
    library = WORK / "python313.zip"
    standard_library(python / "Lib", library)
    lines = ["files\\start", "files\\python\\python313.zip", "files\\python\\DLLs", "import site"]
    with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(python / "pythonw.exe", STARTER + ".exe")
        for name in ("python313.dll", "vcruntime140.dll"): z.write(python / name, name)      # the program loads these
        z.writestr("Extract All first.txt", FIRST.replace("\n", "\r\n"))       # seen above the program inside the zip
        z.writestr("python313._pth", "\n".join(lines) + "\n")
        z.write(HERE / "start_here.py", "files/start/sitecustomize.py")
        z.write(library, "files/python/python313.zip")
        z.write(HERE / "own_python.py", "files/python/Lib/site-packages/sitecustomize.py")
        for path in sorted(STAGE.rglob("*")):
            name = path.relative_to(STAGE).as_posix()
            if not path.is_file() or left_out(name): continue
            if name.startswith("python/Lib/") and not name.startswith("python/Lib/site-packages/"): continue
            z.write(path, "files/" + name)
        files = len(z.namelist())
    print("%s  %d files  %d MB  SHA-256 %s" % (made, files, made.stat().st_size >> 20, hashlib.sha256(made.read_bytes()).hexdigest()))


if __name__ == "__main__":
    if sys.version_info[:2] != (3, 13): sys.exit("This needs Python 3.13, the version it ships.")
    gather()
    if "--stage" not in sys.argv[1:]: make_zip()
    if not {"--stage", "--zip"} & set(sys.argv[1:]):
        if os.name != "nt": sys.exit("The zip is made. The installer itself can only be made on Windows.")
        compile_installer()
