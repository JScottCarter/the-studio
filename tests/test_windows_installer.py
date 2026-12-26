"""What the Windows installer relies on, checked without Windows. SPDX-License-Identifier: GPL-3.0-or-later

The installer itself is made and tried by .github/workflows/build.yml (packaging/windows/check_installer.py).
"""
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import zipfile

import pytest

from studio.core import paths, version

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "packaging" / "windows"


def test_children_get_the_python_with_a_console(tmp_path):
    windowed, console = tmp_path / "pythonw.exe", tmp_path / "python.exe"
    windowed.touch()
    assert paths.python_program(str(windowed)) == str(windowed)          # nothing better is there
    console.touch()
    assert paths.python_program(str(windowed)) == str(console)
    assert paths.python_program(str(console)) == str(console)
    assert paths.python_program() == sys.executable


def test_shipped_libraries_match_the_engine_pack():
    """Jobs put the engine pack in front of the installer's libraries, so the two must agree on what both hold."""
    lock = dict(re.findall(r"^([\w.-]+)==(\S+) --hash=sha256:[0-9a-f]{64}$", (HERE / "requirements.lock").read_text(), re.M))
    packs = json.loads((ROOT / "packaging/packs/packs.json").read_text(encoding="utf-8"))["packs"]
    engine = next(p for p in packs if p["name"] == "engine_site")
    for build in engine["builds"]:
        if not any(m.startswith("windows") for m in build["machines"]): continue
        have = {f["name"].split("-")[0]: f["name"].split("-")[1] for f in build["files"]}
        for name in ("numpy", "pillow"): assert lock[name] == have[name], name


def test_the_app_folder_is_complete_and_has_no_tests():
    build = runpy.run_path(str(HERE / "build.py"))
    names = build["app_files"]()
    for needed in ("studio/__main__.py", "studio/shell/studio.ico", "studio/shell/arrow.png", "studio/core/fakes/fake_setup.py", "LICENSE", "NOTICE.md",
                   "studio/faces/model/face_detection_yunet_2023mar.onnx", "packaging/packs/packs.json",
                   "engines/takeeditor/make_edit.py", "engines/takeeditor/fonts/Geist-Bold.ttf"):
        assert needed in names, needed
    assert not [n for n in names if "/tests/" in n or ".claude" in n]
    assert build["app_version"]() == version.__version__


def test_one_name_for_the_taskbar_and_the_open_window():
    launcher = runpy.run_path(str(HERE / "Studio.pyw"))
    script = (HERE / "Studio.iss").read_text(encoding="utf-8")
    assert 'AppUserModelID: "%s"' % launcher["APP_ID"] in script
    assert "\nAppMutex=%s\n" % launcher["APP_ID"] in script


def test_nothing_starts_in_the_folder_an_update_replaces():
    script = (HERE / "Studio.iss").read_text(encoding="utf-8")
    assert re.findall(r'WorkingDir: "([^"]+)"', script) == ["{localappdata}"] * 3


def test_the_installed_program_is_no_place_for_videos(tmp_path):
    root = tmp_path / "Studio" / "app"; (root / "studio").mkdir(parents=True)
    assert not paths.in_the_program(str(root), str(root))                 # a copy of the code, not an installed Studio
    (root / "Studio.pyw").touch()
    for inside in (root, root / "studio", root.parent): assert paths.in_the_program(str(inside), str(root))
    for outside in (tmp_path, tmp_path / "Studio videos"): assert not paths.in_the_program(str(outside), str(root))


def test_the_whole_unzipped_folder_is_no_place_for_videos(tmp_path):
    """People remove it by deleting it."""
    top = tmp_path / "Studio-1.2.3"; root = top / "files" / "app"; root.mkdir(parents=True); (root / "Studio.pyw").touch()
    (top / "files" / "start").mkdir(); (top / "files" / "start" / "sitecustomize.py").touch()
    for inside in (top, top / "My projects", root): assert paths.in_the_program(str(inside), str(root))
    assert not paths.in_the_program(str(tmp_path), str(root))


def test_another_python_on_the_computer_stays_out(tmp_path, monkeypatch):
    keep = runpy.run_path(str(HERE / "own_python.py"))["main"]
    home, engine, other = tmp_path / "python", tmp_path / "engine", tmp_path / "other"
    monkeypatch.setattr(sys, "executable", str(home / "python.exe")); monkeypatch.setenv("PYTHONPATH", str(engine))
    monkeypatch.setattr(sys, "path", [str(p) for p in (engine, home / "python313.zip", other / "Lib", home / "DLLs", home)])
    keep()
    assert sys.path == [str(p) for p in (engine, home / "python313.zip", home / "DLLs", home)]


def test_a_program_folder_is_refused_when_it_is_picked(monkeypatch):
    from PySide6 import QtWidgets
    from studio.shell import services
    told, one = [], services.Services.__new__(services.Services)
    one.title, one._projects_dir = "The Studio", str(ROOT / "not" / "there")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda parent, title, start: start)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *said: told.append(said))
    assert one._pick_folder() == str(ROOT) and not told                   # it opens at the nearest folder that exists
    monkeypatch.setattr(paths, "in_the_program", lambda folder: True)
    assert one._pick_folder() == "" and told


def test_the_installer_loads_the_libraries_once_and_only_then_opens():
    run = (HERE / "Studio.iss").read_text(encoding="utf-8").split("[Run]")[1].split("[")[0]
    first, second = run.strip().split("\nFilename:")
    assert "--warm" in first and "StatusMsg" in first and "nowait" not in first
    assert "--warm" not in second and "postinstall nowait skipifsilent" in second


def test_the_licence_texts_are_whole_and_ship():
    words = lambda path: " ".join((ROOT / path).read_text(encoding="utf-8").split())
    gpl, lgpl = words("LICENSE"), words("packaging/licences/LGPL-3.0.txt")
    assert "GNU GENERAL PUBLIC LICENSE Version 3, 29 June 2007" in gpl and "END OF TERMS AND CONDITIONS" in gpl
    for n in range(18): assert " %d. " % n in gpl, n
    assert "TO DO" not in gpl and "GNU LESSER GENERAL PUBLIC LICENSE Version 3, 29 June 2007" in lgpl
    assert "packaging/licences/LGPL-3.0.txt" in runpy.run_path(str(HERE / "build.py"))["app_files"]()


def test_a_start_that_fails_leaves_the_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path)); monkeypatch.setenv("STUDIO_NO_MESSAGE", "1")
    tell = runpy.run_path(str(HERE / "Studio.pyw"))["tell"]
    try: raise ImportError("DLL load failed while importing QtCore")
    except ImportError as error: tell(error)
    assert "QtCore" in Path(paths.logs_dir(), "start.log").read_text(encoding="utf-8")


def test_the_launcher_ignores_another_python(tmp_path, monkeypatch):
    launcher = runpy.run_path(str(HERE / "Studio.pyw"))
    for name in ("PYTHONHOME", "PYTHONPATH"): monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("PYTHONNOUSERSITE", "")
    monkeypatch.chdir(tmp_path); here = os.getcwd()
    monkeypatch.setattr(sys, "path", list(sys.path)); monkeypatch.setattr(sys, "platform", "linux")
    seen = {}
    monkeypatch.setattr("studio.__main__.main", lambda ready: seen.update(os.environ) or 0)
    assert launcher["main"]() == 0
    assert "PYTHONHOME" not in seen and "PYTHONPATH" not in seen and seen["PYTHONNOUSERSITE"] == "1"
    assert os.getcwd() == here                          # a file window opens there, and an update replaces the program's folder


def test_the_zip_opens_with_a_program_python_signed(tmp_path):
    """No program of ours is in it: the one people open is pythonw.exe unchanged, with the libraries it loads beside it."""
    build = runpy.run_path(str(HERE / "build.py"))
    make = build["make_zip"]
    make.__globals__.update(STAGE=tmp_path / "Studio", ROOT=tmp_path, WORK=tmp_path, app_version=lambda: "1.2.3")
    (tmp_path / "out").mkdir()
    (tmp_path / "Studio/python").mkdir(parents=True)
    for name in ("pythonw.exe", "python313.dll", "vcruntime140.dll"): (tmp_path / "Studio/python" / name).write_text(name)
    library = tmp_path / "Studio/python/Lib"
    for name in ("os.py", "__pycache__/os.cpython-313.pyc", "json/__pycache__/__init__.cpython-313.pyc",
                 "site-packages/numpy/core.py", "site-packages/numpy/tests/test_core.py", "site-packages/numpy/core.pyi"):
        (library / name).parent.mkdir(parents=True, exist_ok=True)
        (library / name).write_text(name)
    make()
    with zipfile.ZipFile(tmp_path / "python313.zip") as z: assert sorted(z.namelist()) == ["json/__init__.pyc", "os.pyc"]
    with zipfile.ZipFile(tmp_path / "out/Studio-1.2.3.zip") as z:
        assert z.read("Open the Studio.exe") == z.read("files/python/pythonw.exe") == b"pythonw.exe"
        assert [n for n in z.namelist() if "/" not in n] == ["Open the Studio.exe", "python313.dll", "vcruntime140.dll",
                                                            "Extract All first.txt", "python313._pth"]
        assert z.read("python313._pth").decode().splitlines() == [
            r"files\start", r"files\python\python313.zip", r"files\python\DLLs", "import site"]
        assert "files/start/sitecustomize.py" in z.namelist() and "files/python/python313.zip" in z.namelist()
        # few files, because Extract All is slow for each: Python's own library is one, and no library brings its tests
        assert [n for n in z.namelist() if "/Lib/" in n] == [
            "files/python/Lib/site-packages/sitecustomize.py", "files/python/Lib/site-packages/numpy/core.py"]


@pytest.mark.skipif(os.name == "nt", reason="stands a script in for pythonw.exe")
def test_a_double_click_reaches_the_studio(tmp_path):
    start, python = tmp_path / "start", tmp_path / "python"
    start.mkdir(); python.mkdir()
    (start / "sitecustomize.py").write_bytes((HERE / "start_here.py").read_bytes())
    fake = python / "pythonw.exe"
    fake.write_text('#!/bin/sh\necho "$@"\n')
    fake.chmod(0o755)
    done = subprocess.run([sys.executable, "-c", "print('went on')"], env={**os.environ, "PYTHONPATH": str(start)},
                          capture_output=True, text=True, timeout=30)
    assert done.stdout.split() == ["-I", str(tmp_path / "app" / "Studio.pyw")]
