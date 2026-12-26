"""Tries Record on StudioTest, which has no camera and no microphone. SPDX-License-Identifier: GPL-3.0-or-later

    files\\python\\python.exe -I record_try.py --app <folder with studio\\ and tests\\> --ffmpeg <folder with ffmpeg.exe> --out results

1. The real recording window opens, says plainly that there is no camera, and records nothing. One picture of it.
2. Whole takes with a made-up camera and microphone (tests/test_take_window.py), with this computer's own video encoder.
   "second" records a made-up second camera too, in its own process, and prepares its file.
3. How well the picture times in those files match the camera's own times. The timing repair rests on that.

On a computer with a real camera use --no-devices: steps 2 and 3 only, no camera and no microphone is opened.
report.json holds the answers. The exit code is 0 when all went well.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import types

PARTS = ("whole", "over", "lost", "sound", "practice", "keys", "late", "second", "killed")


def stand_ins():
    """The Studio's own Python has neither pytest nor QtTest. Waiting and pressing a key are enough here."""
    from PySide6.QtCore import QEvent, QEventLoop, Qt, QTimer
    from PySide6.QtGui import QKeyEvent, QKeySequence, QShortcut
    from PySide6.QtWidgets import QApplication

    class QTest:
        @staticmethod
        def qWait(ms):
            loop = QEventLoop()
            QTimer.singleShot(ms, loop.quit)
            loop.exec()

        @staticmethod
        def keyClick(widget, key):
            for shortcut in widget.window().findChildren(QShortcut):
                if shortcut.isEnabled() and shortcut.parent() is widget.window() and shortcut.key() == QKeySequence(key):
                    shortcut.activated.emit()
                    return
            for kind in (QEvent.KeyPress, QEvent.KeyRelease):
                QApplication.sendEvent(widget, QKeyEvent(kind, key, Qt.NoModifier))

    marks = types.SimpleNamespace(skipif=lambda *a, **k: lambda f: f, parametrize=lambda *a, **k: lambda f: f)
    sys.modules["pytest"] = types.SimpleNamespace(mark=marks)
    sys.modules["PySide6.QtTest"] = types.SimpleNamespace(QTest=QTest)


def one_part(name, folder):
    """In its own process: this file is started again for each part."""
    import test_take_window
    test_take_window.exercise(name, Path(folder))


def window(folder, picture):
    from PySide6.QtMultimedia import QMediaDevices, QMediaFormat
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    from studio.project.store import Project
    from studio.rooms import capture, take_files
    from studio.shell import theme
    app = QApplication([])
    app.setStyleSheet(theme.qss("dark"))
    parent = QWidget()
    parent.services = types.SimpleNamespace(settings={})
    project = Project.create("Demo", folder)
    take_files.save_script(project, "Today I want to share a story. It begins on a small farm.")
    d = capture.Capture(parent, project, {})
    d.show()
    QTest.qWait(1000)
    d.check.click()
    QTest.qWait(1000)
    fmt = QMediaFormat(QMediaFormat.Matroska)
    found = dict(cameras=len(QMediaDevices.videoInputs()), microphones=len(QMediaDevices.audioInputs()), said=d.status.text(),
                 phase=d.phase, can_record=d.start.isEnabled(), size=[d.width(), d.height()],
                 sound=[c.name for c in fmt.supportedAudioCodecs(QMediaFormat.Encode)],
                 picture=[c.name for c in fmt.supportedVideoCodecs(QMediaFormat.Encode)])
    d.grab().save(picture)
    d.kind.setCurrentIndex(1)
    d.start.click()
    QTest.qWait(1500)
    found["said_for_sound_only"], found["phase_for_sound_only"] = d.status.text(), d.phase
    d.reject()
    found["camera2"] = second_row(parent, project, picture.replace("window", "camera2"))
    found["files"] = [str(f.relative_to(project.folder)) for f in Path(project.folder).rglob("*.m[pk][4v]")]
    print("FOUND " + json.dumps(found))


def second_row(parent, project, picture):
    """The row of the second camera on this screen, with this computer's letters. No camera is needed to look at it."""
    from PySide6.QtTest import QTest
    from studio.camera2 import panel
    from studio.rooms import capture
    real, panel.SecondCamera.inputs = panel.SecondCamera.inputs, lambda self: [("aa", "Webcam"), ("bb", "Side camera")]
    parent.services.settings["record.sound_only"] = False
    parent.services.settings["record.second_camera"] = {"id": "bb", "name": "Side camera"}
    d = capture.Capture(parent, project, {})
    d.show()
    d.second.say("Camera 2 is on, 1920 by 1080. Test both cameras once before your first take.")
    QTest.qWait(500)
    d.body.ensureWidgetVisible(d.second)
    QTest.qWait(300)
    d.grab().save(picture)
    room, need, shown = d.body.viewport().width(), d.second.minimumSizeHint().width(), d.second.isVisible()
    d.reject()
    panel.SecondCamera.inputs = real
    return dict(shown=shown, room=room, need=need, fits=need <= room)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--app", required=True); p.add_argument("--ffmpeg", required=True); p.add_argument("--out", required=True)
    p.add_argument("--only", nargs="+", help="these parts, for example: second")
    p.add_argument("--no-devices", action="store_true", help="leave out step 1: on a computer with a camera it would switch it on")
    p.add_argument("--part"); p.add_argument("--folder")
    o = p.parse_args()
    app = Path(o.app).resolve()
    sys.path[:0] = [str(app), str(app / "tests")]
    if o.part:
        stand_ins()
        return window(o.folder, str(Path(o.out).resolve() / "window.png")) if o.part == "window" else one_part(o.part, o.folder)
    out = Path(o.out).resolve()
    out.mkdir(parents=True)
    report = {}
    for part in o.only or (*(() if o.no_devices else ("window",)), *PARTS, "recover"):
        folder = out / ("killed" if part == "recover" else part)
        folder.mkdir(exist_ok=True)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1",
                   PATH=str(Path(o.ffmpeg).resolve()) + os.pathsep + os.environ["PATH"])
        env.pop("QT_QPA_PLATFORM", None)
        if part != "window" or os.name != "nt":
            env["QT_QPA_PLATFORM"] = "offscreen"
        for key in ("TEMP", "TMP", "STUDIO_HOME", "LOCALAPPDATA", "APPDATA"):
            env[key] = str(folder)
        began = time.monotonic()
        try:
            r = subprocess.run([sys.executable, "-I", "-B", __file__, "--app", str(app), "--ffmpeg", o.ffmpeg, "--out", str(out),
                                "--part", part, "--folder", str(folder)], env=env, capture_output=True, text=True,
                               encoding="utf8", errors="replace", timeout=200)
            said, code = r.stdout + r.stderr, r.returncode
        except subprocess.TimeoutExpired as exc:
            said, code = "timed out " + str(exc.stdout or "")[-3000:], None
        (out / (part + ".txt")).write_text(said, encoding="utf8")
        good = code == 0 and ("FOUND " in said or "take checks passed" in said) or part == "killed" and code not in (0, None)
        report[part] = dict(ok=good, seconds=round(time.monotonic() - began, 1))
        if "FOUND " in said:
            report[part].update(json.loads(said.split("FOUND ", 1)[1].splitlines()[0]))
        report[part]["takes"] = [
            {k: t.get(k) for k in ("usable", "first_picture", "start_offset", "end_offset", "problems")}
            for t in (json.loads(f.read_text(encoding="utf8")) for f in sorted(folder.rglob("timing.json"))) if "picture" in t]
        report[part]["camera2"] = report[part].get("camera2") or [
            json.loads(f.read_text(encoding="utf8")) for f in sorted(folder.rglob("cam2_done.json"))]
        print(part, "ok" if good else "FAILED", flush=True)
        (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf8")
    return 0 if all(r["ok"] for r in report.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
