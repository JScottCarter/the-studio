"""Unzip the Studio and open it as a person would. For a throwaway Windows machine only.
SPDX-License-Identifier: GPL-3.0-or-later

    python packaging/windows/check_zip.py out/Studio-1.0.0.zip [--again] [--parts]

It stops at the first thing that is wrong. --again allows a Studio's data to be there already. --parts also fetches the
engine and Blender, or uses those already there, and starts every part. What it cannot show: how long Windows' own Extract All takes, a PC without
Microsoft's runtime files, and what SmartScreen or Smart App Control say.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import winreg
import zipfile

from check_installer import DATA, ENV, OUT, PARTS, need, picture


def main():
    if DATA.exists() and "--again" not in sys.argv: sys.exit("There is a Studio on this computer already. This check is for a throwaway machine.")
    OUT.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="a person's downlöads ")) / "Studio"           # spaces and an accent, as in real folders
    with zipfile.ZipFile(sys.argv[1]) as z: z.extractall(folder)
    python, app = folder / "files/python/python.exe", folder / "files/app"

    result = OUT / "selftest_zip.json"
    done = subprocess.run([python.with_name("pythonw.exe"), "-I", app / "Studio.pyw", "--selftest", "start", "--out", result],
                          env=ENV, timeout=120)
    need(done.returncode == 0 and json.loads(result.read_text())["window_visible"], "the window opens")
    clean = {k: v for k, v in ENV.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    done = subprocess.run([python, "-c", "import cv2, numpy, numpy.random, numpy.testing, PIL.Image, ssl, sqlite3, PySide6.QtMultimediaWidgets; "
                           "from studio.settings.keys import KeyringBackend; print(KeyringBackend().name); "
                           "cv2.FaceDetectorYN.create('studio/faces/model/face_detection_yunet_2023mar.onnx', '', (320, 320))"],
                          cwd=app, env=clean, capture_output=True, text=True)
    need(done.returncode == 0, "libraries, keychain and face model load: " + (done.stdout + done.stderr).strip())

    # another Python 3.13 on the computer names its folders in the registry: the Studio's children must not use them
    other = r"Software\Python\PythonCore\3.13\PythonPath"
    try: before = winreg.QueryValue(winreg.HKEY_CURRENT_USER, other)
    except OSError: before = None
    winreg.SetValue(winreg.HKEY_CURRENT_USER, other, winreg.REG_SZ, r"C:\nowhere\Lib;C:\nowhere\DLLs")
    try:
        engine = str(OUT)                                 # stands for the engine, which is asked for with PYTHONPATH
        said = subprocess.run([python, "-c", "import sys; print(*sys.path[1:], sep='\\n')"], env=dict(clean, PYTHONPATH=engine),
                              capture_output=True, text=True, check=True).stdout.splitlines()
    finally:
        if before is None: winreg.DeleteKey(winreg.HKEY_CURRENT_USER, other)
        else: winreg.SetValue(winreg.HKEY_CURRENT_USER, other, winreg.REG_SZ, before)
    need(engine in said and all(p == engine or Path(p).resolve().is_relative_to(python.parent.resolve()) for p in said), "only its own libraries: %s" % said)
    if "--parts" in sys.argv:
        need(subprocess.run([python, "-u", "-c", PARTS], cwd=app, env=clean).returncode == 0, "the downloaded parts start")

    import ctypes
    find = ctypes.windll.user32.FindWindowW
    need(not find(None, "The Studio"), "no Studio is open yet")
    written = DATA / "logs" / "app.log"
    old = written.stat().st_size if written.exists() else 0
    need(subprocess.run([folder / "Open the Studio.exe"], env=ENV, timeout=60).returncode == 0, "the double-click hands over")
    until = time.time() + 90
    while not find(None, "The Studio") and time.time() < until: time.sleep(.5)
    need(find(None, "The Studio"), "the Studio's window is there")
    time.sleep(5); picture("zip_first_run.png")
    log = written.read_bytes()[old:].decode("utf-8", "replace")
    need("started The Studio" in log and " ERROR " not in log, "no error in its log:\n" + log)
    subprocess.run(["taskkill", "/T", "/F", "/FI", "WINDOWTITLE eq The Studio"], capture_output=True)


if __name__ == "__main__":
    main()
