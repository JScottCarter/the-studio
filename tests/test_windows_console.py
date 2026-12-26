"""Exercise the Windows launchers and worker pipes without opening devices or using media.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher")


@pytest.mark.parametrize("launcher", ["Studio Local.vbs", "Studio Local.bat"])
def test_launch_without_terminal(tmp_path, launcher):
    if not (ROOT / ".venv/Scripts/python.exe").is_file():
        pytest.skip("Local development launcher needs the app's Windows venv")
    # Exercise the original launchers from a different working directory. Resolve
    # -m studio to a test entry point first, then use the real package with fake
    # services. All paths and environment changes are confined to the child.
    (tmp_path / "studio.py").write_text(
        "import os, runpy, sys\n"
        "sys.path.remove(os.environ['PYTHONPATH'].split(os.pathsep)[0])\n"
        f"os.environ['PYTHONPATH'] = {str(ROOT)!r}\n"
        f"runpy.run_path({__file__!r}, run_name='__main__')\n", encoding="utf8")
    env = dict(os.environ, PYTHONSAFEPATH="1", PYTHONPATH=os.pathsep.join((str(tmp_path), str(ROOT))),
               PYTHONDONTWRITEBYTECODE="1", QT_QPA_PLATFORM="offscreen", QT_OPENGL="software",
               STUDIO_HOME=str(tmp_path), STUDIO_TEST_TMP=str(tmp_path))
    system = Path(os.environ["SystemRoot"]) / "System32"
    if launcher.endswith(".vbs"):
        cmd = [system / "wscript.exe", "//B", "//nologo", ROOT / launcher]
    else:
        cmd = [system / "cmd.exe", "/d", "/c", ROOT / launcher]
    subprocess.run(cmd, check=True, env=env, cwd=tmp_path, timeout=35,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    # The compatibility batch file returns while Studio is still running.
    result = tmp_path / "result.txt"
    deadline = time.monotonic() + 30
    while not result.exists() and time.monotonic() < deadline:
        time.sleep(.05)
    assert result.exists(), "No reply from the isolated launcher"
    assert result.read_text(encoding="utf8") == "ok"


def _window_probe(folder):
    import ctypes
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QTimer, qWarning
    from PySide6.QtWidgets import QApplication, QPushButton
    from studio import __main__ as entry
    from studio.core import paths
    from studio.jobs.runner import Runner
    from studio.shell import services
    from studio.shell.window import MainWindow

    assert Path.cwd() == ROOT and Path(sys.executable) == ROOT / ".venv/Scripts/python.exe"
    assert Runner().python == sys.executable

    def check_console():
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        assert not hwnd or not ctypes.windll.user32.IsWindowVisible(hwnd)

    check_console()
    show = MainWindow.show

    def local(root, blender):
        assert Path(root).resolve() == ROOT.parent.parent / "Blender"
        assert Path(blender).resolve() == ROOT.parent.parent / "Blender/blender-5.2.3/blender.exe"
        svc = services.default(speed=0)
        svc._projects_dir = str(folder)
        svc.show_file = Mock(return_value=True)
        return svc

    def shown(win):
        show(win)
        assert win.isVisible()
        check_console()
        qWarning("Synthetic warning token=private_placeholder")
        win.settings_view.findChild(QPushButton, "show_log").click()
        win.services.show_file.assert_called_once_with(paths.app_log())
        QTimer.singleShot(0, QApplication.instance().quit)

    with patch.object(services, "local", local), patch.object(MainWindow, "show", shown):
        assert entry.main() == 0
    log = Path(paths.app_log()).read_text(encoding="utf8")
    assert "Synthetic warning token=[hidden]" in log and "private_placeholder" not in log


def test_hidden_job_and_stop(tmp_path, monkeypatch):
    # A real host and adapter, with a Python stand-in for the media engine.
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from studio.jobs.runner import Runner

    monkeypatch.setenv("STUDIO_HOME", str(tmp_path))
    app = QApplication.instance() or QApplication([])
    engine = tmp_path / "qa_edit.py"
    console_probe = f"""
import ctypes
hwnd = ctypes.windll.kernel32.GetConsoleWindow()
assert not hwnd or not ctypes.windll.user32.IsWindowVisible(hwnd)
pids = (ctypes.c_ulong * 64)()
count = ctypes.windll.kernel32.GetConsoleProcessList(pids, len(pids))
assert {os.getpid()} not in pids[:count]
"""
    # A command-line tool started by the engine should also stay out of sight,
    # even when the engine does not specify any special process flags.
    engine.write_text(console_probe + f"""
import subprocess, sys, time
from pathlib import Path
subprocess.run([sys.executable, "-c", {console_probe!r}], check=True, timeout=5)
print("synthetic diagnostic", file=sys.stderr)
if Path(sys.argv[1]).stem == "stop":
    Path("waiting").touch()
    time.sleep(30)
print("QA sample: PASS  (0 fail, 0 warn)")
""", encoding="utf8")
    tools = dict(python=sys.executable, engines=str(tmp_path))
    runner = Runner(tools=lambda: tools, ai=lambda *_: {}, consent=lambda *_: None)
    for name, expected in (("sample", "done"), ("stop", "cancelled")):
        job = runner.start("check", {"video": name + ".mp4"}, project=str(tmp_path))
        deadline = time.monotonic() + 12
        sent = False
        while runner.busy() and time.monotonic() < deadline:
            app.processEvents()
            if not sent and (tmp_path / "waiting").exists():
                job.cancel()
                sent = True
            QTest.qWait(10)
        assert job.status == expected, job.reason
        events = (Path(job.folder) / "events.log").read_text(encoding="utf8")
        assert "synthetic diagnostic" in (Path(job.folder) / "engine.log").read_text(encoding="utf8")
        if name == "stop":
            assert sent
            assert "CANCELLED" in events and "did not stop in time" not in events
        else:
            assert job.result["check"] == "PASS"


if __name__ == "__main__":
    import traceback

    folder = Path(os.environ["STUDIO_HOME"])
    try:
        _window_probe(folder)
    except Exception:
        result = traceback.format_exc()
    else:
        result = "ok"
    temp = folder / "reply.tmp"
    temp.write_text(result, encoding="utf8")
    temp.rename(folder / "result.txt")
