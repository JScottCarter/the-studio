"""Install the Studio as a person would, open it, and remove it. For a throwaway Windows machine only.
SPDX-License-Identifier: GPL-3.0-or-later

    python packaging/windows/check_installer.py out/Studio-Setup-1.0.0.exe [--parts]

It stops at the first thing that is wrong. Pictures of the screens go to out/. --parts also fetches the engine pack
and Blender (about 1 GB on a machine without NVIDIA) with the installed copy and starts every part.
Needs Pillow in the Python that runs it. What it cannot show: a PC without Microsoft's runtime files, and what
SmartScreen or Smart App Control say.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import winreg

LOCAL = Path(os.environ["LOCALAPPDATA"])
APP, DATA = LOCAL / "Programs" / "Studio", LOCAL / "Studio"
SHORTCUT = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/The Studio.lnk"
OUT = Path("out").resolve()
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{8C0B7A52-6E0F-4C0B-9B53-2D1B6E4B7F19}_is1"
# another Python's settings, which must not reach the Studio
ENV = dict(os.environ, PYTHONHOME=r"C:\nowhere", PYTHONPATH=r"C:\nowhere", STUDIO_NO_MESSAGE="1")

PARTS = """
import sys, time
from studio.setup.load_check import try_parts
from studio.setup.work import Work
w = Work(); last = [0.0]
def say(done, total, phase):
    if time.time() - last[0] > 15: last[0] = time.time(); print(" ", phase, done >> 20, "of", total >> 20, "MB", flush=True)
for name in ("engine_site", "blender"):
    s = w.install(name, say); print(name, s.state, s.sentence, flush=True)
tools = w.tools_report(ask=True)[0]; print(tools)
said = try_parts(tools); print("PARTS:", said or "every part starts")
sys.exit(1 if said else 0)
"""


def need(ok, what):
    print("ok  " if ok else "BAD ", what, flush=True)
    if not ok: sys.exit(1)


def picture(name):
    from PIL import ImageGrab
    try: ImageGrab.grab().save(OUT / name)
    except OSError as e: print("no picture:", e)


def stop(process):
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    process.wait(20)


def main():
    setup = str(Path(sys.argv[1]).resolve())
    OUT.mkdir(exist_ok=True)
    print("installer: %d MB" % (Path(setup).stat().st_size >> 20))
    if APP.exists() or DATA.exists(): sys.exit("There is a Studio on this computer already. This check is for a throwaway machine.")
    wizard = subprocess.Popen([setup])
    time.sleep(8); picture("installer_first_page.png"); stop(wizard)
    begun = time.time()
    done = subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=%s" % (OUT / "install.log")], timeout=600)
    need(done.returncode == 0, "installed in %.0f s" % (time.time() - begun))
    size = sum(p.stat().st_size for p in APP.rglob("*") if p.is_file())
    print("on the disk: %d MB" % (size >> 20))
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL) as key:
        need(winreg.QueryValueEx(key, "DisplayName")[0].startswith("The Studio"), "listed in Installed apps, for this person only")
    need(SHORTCUT.is_file(), "in the Start menu")
    ask = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s'); $s.TargetPath; $s.Arguments; $s.WorkingDirectory" % SHORTCUT
    target, arguments, folder = subprocess.run(["powershell", "-NoProfile", "-Command", ask], capture_output=True, text=True,
                                               check=True).stdout.strip().splitlines()
    need(Path(target).name == "pythonw.exe" and Path(target).is_file() and Path(folder).is_dir(), "the shortcut points to a real program")

    program = Path(arguments.split('"')[1]).parent               # the app's own folder; the shortcut starts in Documents
    need(program == APP / "app" and APP not in Path(folder).parents, "it starts in a folder that updates leave alone: " + folder)

    result = OUT / "selftest_installed.json"
    line = '"%s" %s' % (target, arguments)
    done = subprocess.run('%s --selftest start --out "%s"' % (line, result), cwd=folder, env=ENV, timeout=120)
    need(done.returncode == 0 and json.loads(result.read_text())["window_visible"], "the window opens: " + result.read_text())

    begun = time.time()
    studio = subprocess.Popen(line, cwd=folder, env=ENV)
    import ctypes
    find, seen = ctypes.windll.user32.FindWindowW, None
    while time.time() - begun < 15 and not seen:
        if find(None, "The Studio is starting. The first time can take a minute or two."): seen = time.time() - begun
        time.sleep(.02)
    need(seen, "a notice shows while it starts, after %.1f s" % (seen or 0))
    time.sleep(20); picture("first_run.png")
    need(not find(None, "The Studio is starting. The first time can take a minute or two."), "the notice goes away")
    need(find(None, "The Studio"), "the window is there")
    log = (DATA / "logs" / "app.log").read_text(encoding="utf-8")
    need(studio.poll() is None and "started The Studio" in log, "the real Studio stays open")
    need(" ERROR " not in log, "no error in its log:\n" + log)
    need(not (DATA / "downloads").exists() and not (DATA / "runtime").exists(), "nothing was fetched before the button")
    done = subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=600)
    need(done.returncode != 0 and studio.poll() is None and (program / "Studio.pyw").is_file(), "installing waits while the Studio is open")
    stop(studio)

    python = Path(target).with_name("python.exe")
    clean = {k: v for k, v in ENV.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    clean["PYTHONNOUSERSITE"] = "1"
    done = subprocess.run([python, "-c", "import cv2, numpy, PIL.Image, ssl, PySide6.QtMultimediaWidgets; "
                           "from studio.settings.keys import KeyringBackend; print(KeyringBackend().name); "
                           "cv2.FaceDetectorYN.create('studio/faces/model/face_detection_yunet_2023mar.onnx', '', (320, 320))"],
                          cwd=program, env=clean, capture_output=True, text=True)
    need(done.returncode == 0, "libraries, keychain and face model load: " + (done.stdout + done.stderr).strip())
    if "--parts" in sys.argv:
        need(subprocess.run([python, "-u", "-c", PARTS], cwd=program, env=clean).returncode == 0, "the downloaded parts start")

    # an update over an installed copy: an old file must not stay among the new ones
    old = program / "studio" / "left_over.py"; old.touch()
    done = subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=600)
    need(done.returncode == 0 and not old.exists() and python.is_file(), "installing again replaces the older copy")

    subprocess.run([APP / "unins000.exe", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=300)
    until = time.time() + 60                                  # the uninstaller finishes from a copy of itself
    while (APP.exists() or SHORTCUT.exists()) and time.time() < until: time.sleep(1)
    need(not APP.exists() and not SHORTCUT.exists(), "removed whole")
    need((DATA / "logs").is_dir(), "the person's data folder is left alone")


if __name__ == "__main__":
    main()
