"""`python -m studio`, from an empty computer to a finished job, through the window. SPDX-License-Identifier: GPL-3.0-or-later

Real: the entry point, the window, the downloader, the unpacking, the part check's child process, the job runner
and its host. Made up: the parts (a few KB from a server on this computer), Blender's answer, and the engine,
which prints an engine's lines and writes small files. It proves the joins, not the real parts and not a video.
"""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ENGINE = '''
import os, sys
out = sys.argv[sys.argv.index("--out") + 1]
os.makedirs(out, exist_ok=True)
import torch                                   # only in the downloaded folder: PYTHONPATH must reach the engine
print("EVALUATE looking at the recording as it came (about a minute)...")
print("PLAN reading frames and audio...")
for shape in ("16x9", "9x16"):
    file = os.path.join(out, "input_%s.mp4" % shape)
    print("EDIT %s..." % shape)
    open(file, "wb").write(b"made by the test engine, torch " + torch.version.encode())
    for end, text in ((".txt", "checked"), (".json", '{"fails": 0, "warns": 0}')):      # a video is kept only with its check
        open(file[:-4] + "_QA" + end, "w").write(text)
    print("EDIT wrote %s 1 MB" % file)
'''


def test_first_run_to_video(tmp_path):
    # The made-up home goes one folder up: a project's path may be 100 letters at most (store.MAX_FOLDER), and a Windows
    # build machine's own temporary folder uses half of them.
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", STUDIO_TEST_TMP=str(tmp_path.parent),
               STUDIO_HOME=str(tmp_path / "unused"), QT_QPA_PLATFORM="offscreen", QT_OPENGL="software")
    proc = subprocess.run([sys.executable, "-B", __file__], capture_output=True, timeout=90, env=env, text=True, errors="replace")
    assert proc.returncode == 0 and "path passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


def _until(done, seconds=20):
    import time
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + seconds
    while not done():
        QApplication.processEvents()
        assert time.monotonic() < end, "the window did not get there"
        time.sleep(.002)


def _walk(win, world):
    """What a person does, in order."""
    import json
    import time
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton
    svc = win.services
    assert win.windowTitle() == "The Studio" and not svc.fake
    assert win.root.currentIndex() == 0, "first run did not open"
    assert win.first.sample_card.isHidden()                       # no sample ships, so none is offered
    bar = win.first.bar
    assert bar.btn.text() == "Get the parts" and "until you press" in bar.note.text()
    win.first.go(1); win.first.go(1)
    end = time.monotonic() + .3
    while time.monotonic() < end: QApplication.processEvents()
    assert world.server.log == [] and not svc.setup.busy()        # nothing is fetched before the press
    win.end_first_run("library")
    assert win.parts_holder.isVisible()

    win.library.new_btn.click()
    QTest.keyClicks(win.library.name_box, "First")
    win.library.findChild(QPushButton, "create").click()
    assert win.project is not None, win.library.name_msg.text()
    source = Path(world.home) / "input.mp4"
    source.write_bytes(b"a recording" * 1000)
    svc.pick_file = lambda: str(source)
    win.go("record")
    win.rooms["record"].capture()                                 # no ffmpeg yet: said before a take, not after
    assert "FFmpeg" in win.notice_text.text() and win.rooms["record"].dialog is None
    win.rooms["record"].bring_in_a_video()
    _until(lambda: win.view == "edit")
    editor = win.rooms["edit"]
    assert not editor.make.isEnabled() and "Get the parts" in editor.make_msg.text()
    try: svc.start_job("make_video", {}, win.project.folder)
    except RuntimeError as e: assert "parts" in str(e)
    else: raise AssertionError("a job started without its parts")

    win.parts_bar.btn.click()
    _until(svc.parts_ready)
    assert sorted({path for path, _ in world.server.log}) == ["/blender.zip", "/config.json", "/model.safetensors", "/numpy.whl", "/torch.whl"]
    assert win.parts_holder.isHidden() and editor.make.isEnabled(), editor.make_msg.text()

    editor.style_box.setCurrentIndex(1)                           # a style needs ffmpeg: say so before, not after
    assert not editor.make.isEnabled() and "ffmpeg" in editor.make_msg.text()
    editor.style_box.setCurrentIndex(editor.style_box.findData("none"))
    editor.make.click()
    assert svc.job_busy(), editor.make_msg.text()
    _until(lambda: not svc.job_busy())
    kept = win.project.kept()
    logs = "".join(f.read_text(encoding="utf8", errors="replace") for f in (Path(win.project.folder) / "jobs").glob("*/*.log"))
    assert kept and not kept.get("stand_in"), logs
    video = Path(win.project.folder) / win.project.data["kept_edit"] / "input_16x9.mp4"
    assert video.read_bytes().endswith(b"torch 2.8.0")
    job = json.loads(next((Path(win.project.folder) / "jobs").glob("*/job.json")).read_text(encoding="utf8"))
    data = os.path.join(world.home, "data")
    assert job["status"] == "done" and all(job["tools"][k].startswith(data) for k in ("engine_site", "hf_home", "blender"))


def _blocked_part():
    """Windows refuses a part: the window says which, and nothing can be made until the check passes."""
    from studio.setup.load_check import LoadCheck
    from studio.setup.refusals import BLOCKED, sentence
    from studio.shell import services
    from studio.shell.window import MainWindow
    svc = services.default(speed=0)
    answers = [sentence("PyTorch", BLOCKED), ""]
    svc.check = LoadCheck(svc.setup, trial=lambda tools, child: answers.pop(0))
    win = MainWindow(svc, show_first_run=False)
    win.show()
    win.parts_bar.btn.click()
    _until(lambda: svc.check.state == "failed")
    assert win.parts_bar.btn.text() == "Check again" and "Windows blocked PyTorch" in win.parts_bar.note.text()
    assert not svc.parts_ready() and svc.parts_sentence().startswith("Windows blocked PyTorch")
    win.parts_bar.btn.click()
    _until(svc.parts_ready)
    assert win.parts_holder.isHidden()
    win.close()


def _voice_finds_the_downloaded_engine():
    from types import SimpleNamespace
    from PySide6.QtCore import QProcess, QTimer
    from studio.rooms.voice import Voice
    for site in ("downloaded", None):
        voice = Voice.__new__(Voice)
        voice.process, voice.timeout, voice.fallback = QProcess(), QTimer(), lambda *_: None
        voice.read = lambda: None
        note = SimpleNamespace(note=SimpleNamespace(setText=lambda text: None))
        voice.d = SimpleNamespace(panel=note, tools={"python": sys.executable, "hf_home": "models", "engine_site": site},
                                  prompt=SimpleNamespace(settings={"follow_mic": ""}))
        voice.begin()
        assert voice.process.processEnvironment().value("PYTHONPATH") == (site or os.environ["PYTHONPATH"])
        voice.process.kill(); voice.process.waitForFinished(5000)


def _main():
    from unittest.mock import patch
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from studio import __main__ as entry
    from studio.rooms import take_files
    from studio.setup import api as setup, load_check
    from studio.setup.tests import test_setup_api as made_up
    from studio.shell import services
    from studio.shell.window import MainWindow

    made_up.TORCH = made_up._zip_bytes([("torch/__init__.py", b"version = '2.8.0'")])
    made_up.FILES["/torch.whl"] = made_up.TORCH
    with made_up.World() as world:
        os.environ["STUDIO_HOME"] = world.home
        engines = Path(world.home) / "engines"; engines.mkdir()
        (engines / "make_edit.py").write_text(ENGINE, encoding="utf8")
        setup._default = world.setup
        layout = world.setup.tools
        # depth is left out so that the adapter runs this engine as it is: its hooks fit only the real make_edit.py
        world.setup.tools = lambda: dict(layout(), engines=str(engines), depth=None)
        run, started, problems = load_check._Child.run, [], []

        def child(self, argv, env, cwd, seconds):
            started.append(argv[0])
            return run(self, argv, env, cwd, seconds) if argv[0] == sys.executable else (0, "STUDIO_BLENDER_OK")

        show = MainWindow.show

        def shown(win):
            show(win)

            def go():
                try: _walk(win, world)
                except BaseException as e: problems.append(e)
                win.close(); QApplication.instance().quit()
            QTimer.singleShot(0, go)

        with patch.object(load_check, "LIBRARIES", (("numpy", "import numpy"), ("PyTorch", "import torch"))), \
                patch.object(load_check._Child, "run", child), patch.object(take_files.shutil, "which", lambda name: None), \
                patch.object(MainWindow, "show", shown):
            assert entry.main([]) == 0
            if problems: raise problems[0]
            assert len(started) == 2 and started[0] == sys.executable

            # The next start: no tour, no download, no second check.
            asked = len(world.server.log)
            win = MainWindow(services.real())
            show(win)
            assert win.root.currentIndex() == 1 and win.services.parts_ready() and win.parts_holder.isHidden()
            assert len(world.server.log) == asked and len(started) == 2
            win.close()
        _blocked_part()
        _voice_finds_the_downloaded_engine()
    print("path passed")


if __name__ == "__main__":
    _main()
