"""What the Start menu opens on Windows. SPDX-License-Identifier: GPL-3.0-or-later

There is no command window to show an error in, so a start that fails says so in a message box.
The shortcut runs pythonw.exe -I, which keeps another Python on the computer from lending us its libraries.
The Studio's own child processes are not started with -I, so the settings that would do that are cleared here.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP_ID = "ScottCarter.Studio"                     # the same as in Studio.iss, so the taskbar shows one Studio


class Starting:
    """A small notice while the Studio loads. On a slow PC the first start takes a minute or more, and nothing else would
    say so. It is made with Windows' own calls, because loading Qt is most of the wait. It has a thread of its own."""

    def __init__(self):
        import ctypes
        import threading
        from ctypes import wintypes as t
        self.user, self.gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        self.user.CreateWindowExW.restype = t.HWND
        self.user.CreateWindowExW.argtypes = [t.DWORD, t.LPCWSTR, t.LPCWSTR, t.DWORD] + [ctypes.c_int] * 4 + [
            t.HWND, t.HMENU, t.HINSTANCE, t.LPVOID]
        self.user.SendMessageW.argtypes = self.user.PostMessageW.argtypes = [t.HWND, t.UINT, t.WPARAM, t.LPARAM]
        self.user.GetMessageW.argtypes = [ctypes.POINTER(t.MSG), t.HWND, t.UINT, t.UINT]
        self.user.DispatchMessageW.argtypes = [ctypes.POINTER(t.MSG)]
        self.user.SetForegroundWindow.argtypes = self.user.DestroyWindow.argtypes = [t.HWND]
        self.user.PostThreadMessageW.argtypes = [t.DWORD, t.UINT, t.WPARAM, t.LPARAM]
        self.user.SetProcessDpiAwarenessContext.argtypes = [t.HANDLE]
        self.gdi.CreateFontW.restype = t.HANDLE
        self.gdi.CreateFontW.argtypes = [ctypes.c_int] * 5 + [t.DWORD] * 8 + [t.LPCWSTR]
        # what Qt asks for itself (sharp on every screen). It can be set once, before the first window
        self.user.SetProcessDpiAwarenessContext(t.HANDLE(-4))
        self.message, self.up = t.MSG(), threading.Event()
        self.thread = threading.Thread(target=self._show, daemon=True)
        self.thread.start(); self.up.wait(5)

    def _show(self):
        import ctypes
        import threading
        self.id = threading.get_native_id()
        dpi = self.user.GetDpiForSystem()
        wide, high = 460 * dpi // 96, 120 * dpi // 96
        x, y = (self.user.GetSystemMetrics(0) - wide) // 2, (self.user.GetSystemMetrics(1) - high) // 2
        text = "The Studio is starting. The first time can take a minute or two."
        # 0x90800201: a visible pop-up with a thin border, its text in the middle. 8: above the other windows
        window = self.user.CreateWindowExW(8, "STATIC", text, 0x90800201, x, y, wide, high, None, None, None, None)
        font = self.gdi.CreateFontW(-15 * dpi // 96, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        self.user.SendMessageW(window, 0x30, font or 0, 1)                    # WM_SETFONT
        self.user.SetForegroundWindow(window)                                 # so the Studio may come to the front later
        self.up.set()
        while self.user.GetMessageW(ctypes.byref(self.message), None, 0, 0) > 0:
            self.user.DispatchMessageW(ctypes.byref(self.message))
        self.user.DestroyWindow(window)

    def close(self):
        if self.thread.is_alive():
            self.user.PostThreadMessageW(self.id, 0x12, 0, 0)                 # WM_QUIT
            self.thread.join(5)


def tell(error):
    text = "The Studio could not start.\n\n%s: %s" % (type(error).__name__, error)
    try:
        from studio.setup import refusals
        why = refusals.kind(str(error), getattr(error, "winerror", None))
        if why == refusals.BLOCKED:
            text = ("Windows blocked one of the Studio's files. Its protection sometimes accepts a file on a later try, "
                    "so open the Studio again. Leave the protection on.\n\n%s" % error)
        elif why == refusals.MISSING_FILE:
            text = "One of the Studio's files is missing. Download the Studio again. Your videos are safe.\n\n%s" % error
    except Exception: pass
    try:
        import traceback
        from studio.core import paths
        os.makedirs(paths.logs_dir(), exist_ok=True)
        with open(os.path.join(paths.logs_dir(), "start.log"), "w", encoding="utf-8") as out:
            traceback.print_exception(error, file=out)
        text += "\n\nDetails: %s" % out.name
    except Exception: pass
    if os.environ.get("STUDIO_NO_MESSAGE"): return            # the installer check has nobody to press OK
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "The Studio", 0x10)


def warm():
    """The installer runs this once while its progress bar shows. Windows checks each new library the first time it is
    loaded, which took a minute on a slow PC; done here, the person's first start does not wait for it."""
    try:
        from PySide6.QtWidgets import QApplication
        from studio.shell import services, window
        QApplication(["Studio"])                           # loads the part of Qt that draws windows. None is shown
    except Exception: pass                                 # the first start will say what is wrong
    return 0


def main():
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"): os.environ.pop(name, None)
    os.environ["PYTHONNOUSERSITE"] = "1"
    sys.path.insert(0, HERE)
    if "--warm" in sys.argv: return warm()
    close = lambda: None
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.CreateMutexW(None, False, APP_ID)     # Studio.iss looks for it before removing files
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
            if "--selftest" not in sys.argv:
                try: close = Starting().close
                except Exception: pass                     # the notice is a kindness, not a need
        from studio.__main__ import main as studio
        return studio(ready=close)
    except Exception as error:
        close()
        tell(error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
