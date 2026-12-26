# SPDX-License-Identifier: GPL-3.0-or-later
"""Manual offline integration check: render_window.py <blender> <engine python> <project folder>. The folder is copied, not changed."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QTimer
    from studio.shell import services
    from studio.shell.window import MainWindow
    from studio.jobs import api
    from studio.project.store import Project

    blender = Path(sys.argv[1]).resolve()
    (ROOT / "out").mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="window-", dir=ROOT / "out"))
    print(work, flush=True)
    os.environ.update(HF_HUB_OFFLINE="1", LOCALAPPDATA=str(work / "local"), QT_QPA_PLATFORM="offscreen")
    os.environ["STUDIO_HOME"] = str(work / "home")
    target = work / "project"
    shutil.copytree(Path(sys.argv[3]).resolve(), target)
    app = QApplication([])
    svc = services.local(blender, sys.argv[2])
    svc.settings.set("app.chime", False)
    window = MainWindow(svc, show_first_run=False)
    project = Project.open(str(target))
    project.data["source"] = "teleprompter"
    project.set_option("shapes", ["16x9"])
    project.set_option("look", "none")
    window.set_project(project)
    window.show()
    room = window.rooms["edit"]
    room.make.click()
    if not api.current():
        raise RuntimeError(room.make_msg.text() or "No job started")
    job_id = api.current()
    api.signals().step.connect(lambda *args: print(*args, flush=True))
    api.signals().finished.connect(lambda *_: QTimer.singleShot(100, app.quit))
    QTimer.singleShot(1200000, lambda: api.cancel(job_id))
    app.exec()
    record = api.info(job_id)
    print(record.state, record.reason, record.result, flush=True)
    if record.state != "done" or room.stack.currentWidget() != room.done or "16x9" not in room.shape_rows:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
