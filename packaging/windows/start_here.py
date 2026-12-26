"""What "Open the Studio.exe" runs in the zip. SPDX-License-Identifier: GPL-3.0-or-later

That program is Python's own pythonw.exe under another name, unchanged, so it keeps its publisher's signature. Windows
stops downloaded .bat, .vbs and .lnk files where Smart App Control is on, so a program has to be what people open.
A program started by a double-click gets no arguments. Python runs this file by itself at every start (build.py puts it
beside the program as sitecustomize.py), and it starts the Studio the way the installer's Start menu entry does.
"""
import os
import subprocess

FILES = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    try:
        subprocess.Popen([os.path.join(FILES, "python", "pythonw.exe"), "-I", os.path.join(FILES, "app", "Studio.pyw")],
                         cwd=os.environ.get("LOCALAPPDATA") or None, close_fds=True)
        return 0
    except Exception as error:
        import ctypes
        text = ("The Studio could not start. Right-click the zip you downloaded, choose Extract All, and open the Studio "
                "from the new folder. Your videos are safe.\n\n%s" % error)
        ctypes.windll.user32.MessageBoxW(None, text, "The Studio", 0x10)
        return 1


if __name__ == "sitecustomize":
    os._exit(main())                             # otherwise Python would go on to wait for typed commands
