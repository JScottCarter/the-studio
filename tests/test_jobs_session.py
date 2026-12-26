"""Exercise the room bridge and a real host in an isolated Qt session. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from unittest.mock import patch
from pathlib import Path
import subprocess
import sys
import tempfile


def test_room_job_session():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir=os.getenv("STUDIO_TEST_TMP")) as folder:
        proc = subprocess.run([sys.executable, __file__, folder], cwd=root,
                              env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(root)),
                              capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0 and "session passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


def test_a_video_from_elsewhere_is_not_a_warning():
    """A beginner read "Look at this: your microphone's Sound check settings are not applied" as a fault."""
    from studio.jobs.adapters import make_video
    import re
    told = []
    one = make_video.MakeVideo.__new__(make_video.MakeVideo)
    one.tail, one.err, one.keep = False, [], lambda text: None
    one.note = lambda level, text, once=False: told.append((level, text))
    engine = (Path(__file__).resolve().parents[1] / "engines/takeeditor/make_edit.py").read_text(encoding="utf-8")
    lines = [line for line in re.findall(r'print\("(SOURCE [^"]+)"', engine) if "no look" not in line]
    assert len(lines) == 2                               # the engine's own words: a change there shows here
    for line in lines: one.line(line, "out")
    assert set(told) == {("info", make_video.FROM_OUTSIDE)} and "_take_" not in make_video.FROM_OUTSIDE


if __name__ == "__main__":
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton
    from studio.jobs import api
    from studio.jobs.runner import artifact_path
    from studio.shell import services
    from studio.shell.window import MainWindow

    app = QApplication([])
    project = sys.argv[1]
    assert artifact_path(project, "../outside") is None
    assert artifact_path(project, project.replace(chr(92), "/") + "/inside") is None
    svc = services.default(speed=0)
    svc._projects_dir = project
    svc.settings.set("app.chime", False)
    win = MainWindow(svc)
    win.show()
    app.processEvents()
    assert not svc.setup.busy() and not svc.parts_ready()      # nothing is fetched before the press
    win.first.bar.btn.click()
    win.end_first_run("library")

    def until(predicate):
        from time import monotonic
        limit = monotonic() + 8
        while not predicate() and monotonic() < limit:
            app.processEvents()
        assert predicate()

    until(svc.parts_ready)
    win.library.new_btn.click()
    QTest.keyClicks(win.library.name_box, "Sample")
    win.library.findChild(QPushButton, "create").click()
    video = win.project
    assert video and win.view == "script"
    words = win.rooms["script"].words
    assert words.isVisible() and words.isEnabled() and not words.isReadOnly()
    QTest.keyClicks(words, "My first draft.")
    win.rail["library"].click()
    draft = Path(video.path(video.data["script"]))
    assert draft.read_text(encoding="utf8") == "My first draft."
    win.library.cards[os.path.normcase(video.folder)].open_btn.click()
    assert win.view == "script" and words.toPlainText() == "My first draft."
    win.rooms["script"].findChild(QPushButton, "to_record").click()
    assert win.view == "record" and not win.rooms["record"].open_camera.isEnabled()
    source = Path(project) / "input.mp4"
    source.write_bytes(b"placeholder" * 10000)
    svc.pick_file = lambda: str(source)
    record_room = win.rooms["record"]
    record_room.bring_in_a_video()
    until(lambda: record_room._work is None)
    editor = win.rooms["edit"]
    assert win.view == "edit" and editor.make.isEnabled()
    assert Path(video.path(video.chosen_take())).read_bytes() == source.read_bytes()
    assert editor.sound_card.isHidden()                     # a video from elsewhere keeps its sound
    sent = []
    with patch.object(editor, "_start_video", lambda params, message, dropped=False: sent.append(params)):
        editor.make.click()
        next(t for t in video.takes() if t["file"] == video.chosen_take())["source"] = "teleprompter"
        editor.update_make()
        assert not editor.sound_card.isHidden() and editor.voice_cleanup.isChecked()
        editor.make.click()
        editor.voice_cleanup.click()
        assert video.data["options"]["voice_cleanup"] is False
        editor.make.click()
        editor.voice_cleanup.click()
    assert [p.get("voice_cleanup") for p in sent] == [None, True, False]
    next(t for t in video.takes() if t["file"] == video.chosen_take())["source"] = "outside"
    editor.make.click()
    until(lambda: not svc.job_busy())
    assert editor.stack.currentWidget() == editor.done and video.kept()
    editor.shape_rows["16x9"]["one"].click()
    assert video.data["finished"]["16x9"]
    win.go("review")
    win.rooms["review"].i_have_looked()
    win.go("publish")
    win.go("ai")
    ai = win.ai_view
    ai.pick("local")
    ai.local_url.setText("https://localhost.example.com/v1")
    ai.local_model.setText("test")
    ai.use_btn.click()
    assert svc.providers.current().id == "none"
    ai.local_url.setText("http://127.0.0.1:11434/v1")
    ai.use_btn.click()
    assert svc.providers.current().id == "local"
    ai.pick("none")
    ai.use_btn.click()
    assert svc.providers.current().id == "none"
    win.rail["script"].click()
    words.selectAll()
    QTest.keyClicks(words, "Saved when the window closes.")
    assert words.document().isModified() and win.close()
    from studio.project.store import Project
    from studio.rooms.take_files import read_script
    assert read_script(Project.open(video.folder)) == "Saved when the window closes."

    def run(kind, params, expected):
        loop = QEventLoop()
        results = []
        job = svc.start_job(kind, params, project)
        assert svc.job_busy()
        job.finished.connect(lambda *args: (results.append(args), loop.quit()))
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(10000)
        loop.exec()
        assert len(results) == 1 and results[0][0] == expected, results
        assert not svc.job_busy()
        return job.id

    run("make_video", dict(take="take.mp4", out="edit", shapes=["16x9"],
                           look="none", source="outside"), "done")
    svc.jobs, svc.job_signals = api, api.signals()
    api._runner().tools = lambda: {}
    api._runner().ai = lambda *_: {}
    api._runner().consent = lambda *_: None
    jid = run("check", {"video": "missing.mp4"}, "failed")
    snapshot = api.info(jid)
    assert snapshot.ended and snapshot.reason
    snapshot.params.clear()
    assert api.info(jid).params == {"video": "missing.mp4"}
    print("session passed")


def test_the_runner_gives_the_ai_hook_the_project_folder(tmp_path, monkeypatch):
    """Without the folder the relay cannot write ai_use.json (note 23, fault 1)."""
    import types
    from studio.jobs import runner
    from studio.providers import api as providers
    from studio.settings import api as settings
    seen = {}
    monkeypatch.setattr(providers, "current", lambda: types.SimpleNamespace(
        id="claude_code", state="ready", billing="plan", name="Claude Code CLI", cost_line="plan"))
    monkeypatch.setattr(providers, "choices", lambda: [providers.current()])
    monkeypatch.setattr(settings, "get", lambda key: {"ai.reviewers": None, "ai.review_pictures": False,
                                                       "ai.most_tokens_per_review": 1000,
                                                       "ai.expert_prompts": {"colorist": "Mine.", "qa": ""}}.get(key))
    def open_job(job_id, project=None, purpose="review"):
        seen.update(job=job_id, project=project)
        return types.SimpleNamespace(provider="claude_code", model="m", relay_url="http://127.0.0.1:1/v1", relay_token="t")
    monkeypatch.setattr(providers, "open_job", open_job)
    monkeypatch.setattr(providers, "models", lambda *_: [types.SimpleNamespace(id="m", label="M")])
    monkeypatch.setattr(providers, "reviewer_picks", lambda: {"qa": ("codex", "x")})
    kind = sorted(runner.AI_KINDS)[0]
    got = runner.default_ai("job-1", kind, str(tmp_path))
    assert seen == {"job": "job-1", "project": str(tmp_path)} and got["relay_url"] == "http://127.0.0.1:1"
    assert got["reviewer_models"] == {"showrunner": "M", "copy-editor": "M", "mastering-engineer": "M"}      # text only: no qa
    assert got["expert_prompts"] == {"colorist": "Mine."}
