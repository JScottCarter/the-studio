"""`python -m studio`: opens the window. SPDX-License-Identifier: GPL-3.0-or-later

Stream A's entry point: the window, the side bar, the rooms (studio/shell/window.py).

    python -m studio                               the app. First run shows the tour and offers the parts; then real jobs
    python -m studio --preview                     the same window on stand-ins: nothing is downloaded or made
    python -m studio --local-edit <folder> <blender>   real jobs with an existing development installation
    python -m studio --selftest start [--out f]    open the window, write a small JSON with the time it took,
                                                   close by itself. Default file: out/selftest_start.json in
                                                   the folder the command was run from. Stream F's gate and
                                                   the build machines use it

A self-test writes nothing but its JSON: no log, no project, and it starts no download.
A normal run writes the app's log to the data folder's logs (core/log.py).
"""
import time

T_IMPORT = time.time()

import os
import sys


def process_start_time():
    """When this process was made (seconds since 1970). On Windows a virtual environment's python.exe is a small
    launcher that starts the real Python as a child: when the parent is that launcher, its start is used.
    Carried over from the trial (trial/a_pyside/app.py), where the same figure was measured."""
    if sys.platform != "win32": return T_IMPORT
    try:
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = w.HANDLE; k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
        k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
        k.CloseHandle.argtypes = [w.HANDLE]

        def info(pid):
            h = k.OpenProcess(0x1000, False, pid)                      # PROCESS_QUERY_LIMITED_INFORMATION
            if not h: return None, ""
            c, e, kt, u = w.FILETIME(), w.FILETIME(), w.FILETIME(), w.FILETIME()
            ok = k.GetProcessTimes(h, c, e, kt, u)
            buf, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
            k.QueryFullProcessImageNameW(h, 0, buf, n); k.CloseHandle(h)
            t = ((c.dwHighDateTime << 32) | c.dwLowDateTime) / 1e7 - 11644473600.0
            return (t if ok else None), buf.value

        mine, _ = info(os.getpid())
        parent, exe = info(os.getppid())
        here = os.path.normcase(os.path.dirname(sys.executable))
        if parent and mine and os.path.normcase(os.path.dirname(exe)) == here and 0 <= mine - parent < 5: return parent
        return mine or T_IMPORT
    except Exception:
        return T_IMPORT


T0 = process_start_time()


def _log_windowed_messages():
    """Keep Qt warnings available when the Windows GUI has no visible terminal."""
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    from studio.core import log

    logger = log.get("qt")
    report = {QtMsgType.QtWarningMsg: logger.warning, QtMsgType.QtCriticalMsg: logger.error,
              QtMsgType.QtFatalMsg: logger.critical}

    def message(kind, context, text):
        if kind in report:
            report[kind]("%s: %s", context.category or "Qt", text)

    qInstallMessageHandler(message)


def _to_the_front(win):
    """Windows opens a program behind the others when the person clicked something since. Being on top for a moment brings
    it forward. On a new PC it once opened behind the Finish page's File Explorer and looked as if nothing had started."""
    if sys.platform != "win32": return
    import ctypes
    from ctypes import wintypes as w
    place = ctypes.WinDLL("user32").SetWindowPos
    place.argtypes = [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]
    for where in (-1, -2): place(int(win.winId()), where, 0, 0, 0, 0, 0x13)      # topmost, then not; no move, size or activation


def main(argv=None, ready=lambda: None):
    """ready() is called when there is something to see: the window, or a message."""
    argv = list(sys.argv[1:] if argv is None else argv)
    mode, out = None, None
    if "--selftest" in argv:
        i = argv.index("--selftest")
        mode = argv[i + 1] if i + 1 < len(argv) else ""
        if mode != "start": sys.exit("--selftest needs: start")
    if "--out" in argv:
        i = argv.index("--out")
        out = argv[i + 1] if i + 1 < len(argv) else None
        if not out: sys.exit("--out needs a file name")

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    import PySide6
    from studio.core import atomic, log, version
    from studio.shell import services as services_mod
    from studio.shell.window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName(version.APP_NAME)
    app.setApplicationVersion(version.__version__)
    app.setWindowIcon(QIcon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "shell", "studio.ico")))
    if mode is None:
        try:
            log.setup(); log.catch_everything()
            if sys.platform == "win32" and ("--preview" not in argv or sys.stderr is None):
                _log_windowed_messages()
            log.get("shell").info("started %s %s", version.APP_NAME, version.__version__)
        except OSError:
            pass                                   # no log folder is not a reason to refuse to open
    local = "--local-edit" in argv
    if mode is None and "--preview" not in argv:
        from PySide6.QtCore import QLockFile
        from PySide6.QtWidgets import QMessageBox
        from studio.core import paths
        i = argv.index("--local-edit") if local else 0
        if local and len(argv) != i + 3:
            sys.exit("--local-edit needs a Blender project folder and Blender executable")
        os.makedirs(paths.data_dir(), exist_ok=True)
        lock = QLockFile(os.path.join(paths.data_dir(), "editor.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            ready()
            QMessageBox.warning(None, "Studio", "Close the other Studio window before opening another one.")
            return 2
        try:
            services = services_mod.local(argv[i + 1], argv[i + 2]) if local else services_mod.real()
        except OSError as exc:
            ready()
            QMessageBox.warning(None, "Studio", str(exc))
            return 2
    else:
        services = services_mod.default()
    if mode == "start": services.setup.speed = 0   # a self-test waits for nothing
    win = MainWindow(services, show_first_run=False if mode == "start" or local else None)
    if services.fake and mode is None:
        win.setWindowTitle("Studio preview - simulated edits and downloads")
    win.show(); win.raise_(); win.activateWindow(); _to_the_front(win)
    QTimer.singleShot(0, ready)                    # from the event loop, once the window has been drawn

    if mode == "start":
        def report():
            ms = round((time.time() - T0) * 1000)
            file = os.path.abspath(out or os.path.join("out", "selftest_start.json"))
            os.makedirs(os.path.dirname(file), exist_ok=True)
            atomic.write_json(file, {
                "selftest": "start", "ok": True, "ms_to_window": ms,
                "window_title": win.windowTitle(), "window_visible": win.isVisible(),
                "app_version": version.__version__, "python": sys.version.split()[0],
                "pyside6": PySide6.__version__, "system": sys.platform,
                "places": sorted(win.pages), "stand_ins": bool(services.fake),
            }, keep_bak=False)
            print("SELFTEST start: window after %d ms -> %s" % (ms, file), flush=True)
            QTimer.singleShot(100, win.close)
            QTimer.singleShot(200, app.quit)

        # after the window has been shown and the first pass of the event loop has run, as the trial measured it
        QTimer.singleShot(0, report)
        QTimer.singleShot(30000, lambda: app.exit(3))      # never hang a build machine

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
