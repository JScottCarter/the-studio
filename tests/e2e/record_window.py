"""Offline Studio Local entry point with synthetic devices. Run as a separate process.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import traceback
import subprocess
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def main():
    work = Path(tempfile.mkdtemp(prefix="studio-rec-", dir=ROOT / "out"))
    print("Synthetic workspace", work, flush=True)
    os.chdir(work)
    for name in ("TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "STUDIO_HOME"):
        folder = work / name
        folder.mkdir()
        os.environ[name] = str(folder)
    tempfile.tempdir = os.environ["TEMP"]
    os.environ.update(QT_QPA_PLATFORM="offscreen", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", BLENDER_USER_CONFIG=str(work / "blender-config"),
                      BLENDER_USER_SCRIPTS=str(work / "blender-scripts"), CUDA_CACHE_PATH=str(work / "cuda"),
                      TORCH_HOME=str(work / "torch"), HF_TOKEN_PATH=str(work / "unused-token"),
                      QT_FFMPEG_DECODING_HW_DEVICE_TYPES=",", QT_FFMPEG_ENCODING_HW_DEVICE_TYPES=",",
                      QT_QUICK_BACKEND="software", QT_OPENGL="software", PYTHONDONTWRITEBYTECODE="1")
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtMultimedia import (QVideoFrameInput, QVideoFrame, QAudioBufferInput,
                                      QAudioBuffer, QAudioFormat, QMediaRecorder)
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox, QLabel
    from studio import __main__ as entry
    from studio.shell import window
    from studio.providers import api as providers
    from studio.jobs import api as jobs
    from studio.rooms import capture, playback, take_card, take_files
    from studio.settings import api as settings
    from studio.settings.keys import MemoryBackend, Keys
    from studio.project.store import Project
    from studio.core import atomic

    render = "--render" in sys.argv
    words = "First sentence. Second sentence. Third sentence."
    speech = None
    if render:
        words += " Today we are checking the sound and picture of this short recording. Thank you for watching."
        # Installed Windows desktop speech only. Output goes directly to a test WAV.
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SetOutputToWaveFile((Join-Path (Get-Location) 'synthetic.wav'))
$voice.Speak('First sentence. Second sentence. Third sentence. Today we are checking the sound and picture of this short recording. Thank you for watching.')
$voice.Dispose()
"""], check=True, timeout=20)
        speech = take_files.run(take_files.media_tools()[0], "-v", "error", "-i", str(work / "synthetic.wav"),
                                "-ar", "48000", "-ac", "1", "-f", "s16le", "-")
        assert len(speech) > 3 * 96000

    real_write = atomic.write_json
    checkpoint_errors = []

    def inject(path, *args, **kwargs):
        if Path(path).name == "prompt.json" and not checkpoint_errors:
            checkpoint_errors.append(str(path))
            raise OSError("synthetic checkpoint failure")
        return real_write(path, *args, **kwargs)

    atomic.write_json = inject

    def forbidden(*args, **kwargs):
        raise AssertionError("Unexpected external provider or capture device request")

    memory_keys = Keys(MemoryBackend())
    settings.default_keys = lambda: memory_keys
    settings.keys = memory_keys
    settings.system_backend = forbidden
    providers.Providers.refresh = lambda self: None
    providers.Providers.check = forbidden
    providers.Providers.new_relay = forbidden
    capture.QCamera = capture.QAudioSource = capture.QMediaDevices = forbidden
    playback.QAudioOutput = lambda parent: None
    # Qt can deliver failures inside callbacks. Make them fail the process.
    def error(kind, value, tb):
        traceback.print_exception(kind, value, tb)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)

    class Generated:
        late = False

        def __init__(self, d):
            self.d = d
            self.video = QVideoFrameInput(d)
            self.fmt = QAudioFormat()
            self.fmt.setSampleRate(48000)
            self.fmt.setChannelCount(1)
            self.fmt.setSampleFormat(QAudioFormat.Int16)
            self.audio = QAudioBufferInput(self.fmt, d)
            self.blocks = capture.AudioBlocks(self.fmt, self.send)
            self.timer = QTimer(d, interval=40)
            self.timer.setTimerType(Qt.PreciseTimer)
            self.timer.timeout.connect(self.feed)
            self.tick = self.audio_start = self.supplied = 0
            self.picture_accepted = False
            self.attempts = []
            self.live = False

        def preview(self):
            # Preview never enters the encoder. The first capture timestamp is zero.
            self.timer.start()

        def attach_audio(self):
            self.d.session.setVideoFrameInput(self.video)
            self.d.session.setAudioBufferInput(self.audio)
            self.live = True
            return True

        def send(self, buf):
            stamp = round(buf.startTime()*48000/1000000)
            ok = self.audio.sendAudioBuffer(buf)
            self.attempts.append(("audio", stamp, ok))
            if ok:
                self.audio_start += buf.frameCount()
            return ok

        def feed(self):
            image = QImage(640, 360, QImage.Format_RGBA8888)
            image.fill(Qt.darkCyan if render else (Qt.red if self.tick % 25 == 0 else Qt.blue))
            frame = QVideoFrame(image)
            if not self.live:
                self.d.sink.setVideoFrame(frame)
                return
            if self.d.phase not in capture.BUSY:
                return
            # Offer both streams at startup. Qt may need the first picture to open
            # its encoder before it can accept audio. Only retry refused buffers.
            end = (self.tick+1)*1920
            if not self.picture_accepted:
                frame.setStartTime(self.tick*40000)
                frame.setEndTime((self.tick+1)*40000)
                self.picture_accepted = self.video.sendVideoFrame(frame)
                self.d.frame(frame)
                self.attempts.append(("video", self.tick*1920, self.picture_accepted))
            if render:
                raw = speech[2*self.supplied:2*end].ljust(2*(end-self.supplied), b"\0")
            else:
                raw = b"".join(struct.pack("<h", int(5000*math.sin(j*math.pi/24)) if j%48000 < 1920 else 0)
                               for j in range(self.supplied, end))
            self.supplied = end
            self.blocks.push(raw, starting=self.d.phase == "starting")
            self.d.clock.sound(self.supplied, time.perf_counter_ns())
            if self.picture_accepted and self.audio_start + 1024 > end:
                self.tick += 1
                self.picture_accepted = False

        def end_take(self):
            self.live = False

        def stop_preview(self):
            pass

        def close(self):
            self.timer.stop()
            if self.attempts:
                (work / "clock.json").write_text(json.dumps(self.attempts))
                for kind, stride in (("audio", 1024), ("video", 1920)):
                    accepted = [n for k, n, ok in self.attempts if k == kind and ok]
                    refused = [n for k, n, ok in self.attempts if k == kind and not ok]
                    print(kind, len(accepted), "accepted, refused at", refused[:10], "total", len(refused), flush=True)
                    assert accepted == list(range(0, len(accepted)*stride, stride))
                assert abs(self.audio_start - self.tick*1920) < 2048
            self.d.session.setVideoFrameInput(None)
            self.d.session.setAudioBufferInput(None)

    capture.TakeCard = lambda parent: take_card.TakeCard(parent, audio=None)
    capture.Devices = Generated
    result = []

    class Window(window.MainWindow):
        def __init__(self, svc, **kwargs):
            sys.excepthook = error
            assert svc.jobs is jobs and not svc.fake and not svc.providers.ai_on()
            assert Path(svc.projects_dir()).resolve().is_relative_to(work)
            svc.settings.set("app.chime", False)
            super().__init__(svc, **kwargs)
            QTimer.singleShot(0, self.exercise)
            QTimer.singleShot(600000 if render else 35000, self.timeout)

        def timeout(self):
            raise TimeoutError("Synthetic window timed out")

        def exercise(self):
            tour = " ".join(label.text() for label in self.first.findChildren(QLabel))
            assert "This is a simulated preview" not in tour and "Check picture" in tour
            self.library.new_btn.click()
            QTest.keyClicks(self.library.name_box, "Synthetic")
            self.library.findChild(QPushButton, "create").click()
            p = self.project
            assert p and self.view == "script" and self.windowTitle() == "Studio Local"
            p.set_option("shapes", ["16x9"])
            p.set_option("look", "none")
            script = self.rooms["script"]
            assert script.words.isVisible() and script.words.isEnabled() and not script.words.isReadOnly()
            QTest.keyClicks(script.words, words)
            script.findChild(QPushButton, "to_record").click()
            assert self.view == "record" and take_files.read_script(Project.open(p.folder)) == words
            self.record = self.rooms["record"]
            self.step = 0
            self.driver = QTimer(self, interval=80)
            self.driver.timeout.connect(self.drive)
            self.driver.start()
            self.record.open_camera.click()
            self.driver.stop()
            assert self.step == 5 and self.view == "edit"
            take = p.chosen_take()
            assert take == "takes/Synthetic_take_01.mp4"
            assert self.rooms["edit"].take_box.currentData() == take
            assert self.rooms["edit"].make.isEnabled()
            assert p.takes()[0]["source"] == "teleprompter"
            assert len(checkpoint_errors) == 1 and p.takes()[0]["prompt_warning"]
            movie = Path(p.path(take))
            tools = take_files.media_tools(self.services.setup.tools(), self.services.settings.get("folders.ffmpeg"))
            print("Checked MP4", tools, take_files.validate(movie, tools), flush=True)
            stage = Path(p.path(p.takes()[0]["recording"])).parent
            assert (stage / "indexed.json").exists() and (stage / "capture.mkv").exists()
            silent = work / "silent.mp4"
            take_files.run(tools[0], "-v", "error", "-n", "-i", str(movie), "-af", "volume=0",
                           "-c:v", "copy", "-c:a", "aac", str(silent))
            try:
                take_files.validate(silent, tools)
            except ValueError as exc:
                assert "No audible" in str(exc), exc
            else:
                raise AssertionError("Silent file passed")
            assert take_files.validate(silent, tools, manual=True)["unverified"]
            # The warning must guard the actual Make button. Do not submit a job
            # in this decision test. The optional real job below uses the original.
            edit = self.rooms["edit"]
            with patch.dict(p.takes()[0], unverified=True, capture_warnings=["Synthetic offset"]):
                with patch.object(self.services, "start_job", side_effect=RuntimeError("intercepted")) as start:
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as confirm:
                        edit.make.click()
                        confirm.assert_called_once()
                        assert "out-of-sync" in confirm.call_args.args[2]
                        start.assert_not_called()
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                        edit.make.click()
                        start.assert_called_once()
                        assert start.call_args.args[1]["source"] == "teleprompter"
            print("PASS checkpoint warning and unverified Make No/Yes (job intercepted)", flush=True)
            if render:
                jobs.signals().step.connect(lambda *args: print("Local step", *args, flush=True))
                jobs.signals().finished.connect(lambda *_: QTimer.singleShot(200, lambda: self.rendered(p, stage)))
                edit.make.click()
                assert jobs.current(), edit.make_msg.text()
                return
            # Exercise Review with an explicit local fixture, not a simulated render job.
            folder = Path(p.folder) / "edit_v001"
            folder.mkdir()
            (folder / "synthetic_16x9.mp4").write_bytes(movie.read_bytes())
            (folder / "synthetic_16x9_QA.json").write_text(json.dumps(
                dict(warns=1, fails=0, results=[["WARN", "Synthetic test finding"]])))
            p.record_edit(folder.name, "fixture", "done", take, {})
            self.review_result(p, stage)

        def rendered(self, p, stage):
            edit = self.rooms["edit"]
            assert p.kept() and not p.kept().get("stand_in"), jobs.info(edit.job.id).reason
            assert edit.stack.currentWidget() is edit.done
            video = p.kept()["videos"]["16x9"]
            movie = Path(p.path(video["file"]))
            assert movie.is_file()
            report = json.loads((movie.parent / (movie.stem + "_QA.json")).read_text(encoding="utf-8-sig"))
            findings = report["results"]
            assert any(level in ("WARN", "FAIL") and "no face found" in message for level, message in findings)
            assert report["fails"] == sum(level == "FAIL" for level, _ in findings)
            assert video["check"] == ("FAIL" if report["fails"] else "PASS")
            self.expected_findings = report["fails"] + report["warns"]
            print("QA findings", [row for row in findings if row[0] in ("WARN", "FAIL")], flush=True)
            assert (movie.parent / "Synthetic_take_01.srt").is_file()
            print("REAL EDIT", movie, video, flush=True)
            self.review_result(p, stage)

        def review_result(self, p, stage):
            self.go("review")
            review = self.rooms["review"]
            assert review.total == (self.expected_findings if render else 1) and review.ai_btn.isHidden()
            review.looked.click()
            assert Project.open(p.folder).data["reviewed"]
            review.to_publish.click()
            assert self.view == "publish"
            self.go("record")
            assert any("Prompt backup failed" in label.text() for label in self.record.takes.findChildren(QLabel))
            assert not self.record.findChildren(QPushButton, "recover_take")
            QTimer.singleShot(150, self.interrupt)
            self.record.open_camera.click()
            assert len(Project.open(p.folder).takes()) == 1
            # Simulate interruption between writing the MKV and building the MP4.
            pending, target, _ = take_files.prepare(p)
            (pending / "capture.mkv").write_bytes((stage / "capture.mkv").read_bytes())
            (pending / "clock.jsonl").write_bytes((stage / "clock.jsonl").read_bytes())
            (pending / "prompt.json").write_bytes((stage / "prompt.json").read_bytes())
            self.record.refresh()
            self.record.findChild(QPushButton, "recover_take").click()
            self.wait_recovery(p, pending, target)

        def wait_recovery(self, p, pending, target):
            if self.record._work:
                QTimer.singleShot(50, lambda: self.wait_recovery(p, pending, target))
                return
            assert target.exists() and (pending / "indexed.json").exists(), self.notice_text.text()
            assert (pending / "capture.mkv").exists()
            info = json.loads((pending / "recording.json").read_text())
            assert info["events"][0][1] == "pause" and info["read_percent"] > 0
            assert len(Project.open(p.folder).takes()) == 2
            print("PASS silent audio rejection, original retained, recovery with prompt metadata", flush=True)
            result.append(True)
            print("PASS local launcher, capture, playback, selection,",
                  "actual QA" if render else "fixture", "Review and failure handling", flush=True)
            self.rail["script"].click()
            editor = self.rooms["script"].words
            editor.selectAll()
            QTest.keyClicks(editor, "A new draft for another take.")
            assert editor.document().isModified() and self.close()
            reopened = Project.open(p.folder)
            assert take_files.read_script(reopened) == "A new draft for another take."
            assert Path(p.folder, "Synthetic.txt").read_text(encoding="utf8") == words
            print("PASS autosave on leaving Script and closing window, original script retained", flush=True)

        def interrupt(self):
            d = self.record.dialog
            d.phase = "stopping"
            d.stopping = time.monotonic()-16
            d.monitor()
            assert not d.saved and d.phase == "failed" and not d.start.isEnabled()
            assert "Stop timed out" in d.status.text()
            d.reject()

        def drive(self):
            d = self.record.dialog
            if isinstance(d, capture.Capture):
                assert not d.problem, d.status.text()
                if self.step == 0:
                    assert d.current.text() == "First sentence." and d.upcoming.text() == "Second sentence."
                    d.check.click()
                    self.step = 1
                elif self.step == 1 and d.phase == "ready":
                    assert d.start.text() == "Record anyway"
                    d.options["countdown"] = d.options["tail"] = 0
                    d.start.click()
                    self.step = 2
                elif self.step == 2 and d.phase == "recording":
                    assert not self.close()
                    assert d.close_notice.isVisible() and d.phase == "recording"
                    assert d.rec.recorderState() == QMediaRecorder.RecordingState
                    d.last_frame = time.monotonic()-3.5
                    d.monitor()
                    assert d.phase == "recording" and "stalled" in d.status.text()
                    d.last_frame = time.monotonic()
                    QTest.keyClick(d, Qt.Key_Space)
                    assert d.paused and "still recording" in d.status.text()
                    self.step = 3
                elif self.step == 3 and d.rec.duration() >= (len(speech)//96 + 400 if render else 2400):
                    assert d.index == 0 and d.rec.recorderState() == QMediaRecorder.RecordingState
                    d.progress()
                    assert "Prompt backup failed" in d.status.text()
                    d.next.click()
                    d.back.click()
                    assert d.index == 0
                    d.stop.click()
                    self.step = 4
                elif self.step == 4 and d.carded and d.card.player.player.position() == 0 and d.card.player.ready:
                    assert "Prompt backup failed" in d.card.warnings.text()
                    assert d.card.player.player.hasVideo() and d.card.player.player.hasAudio()
                    self.step = 5
                    d.card.edit_button.click()

    window.MainWindow = Window
    blender = ROOT.parents[1] / "Blender"
    assert "Studio Local.vbs" in (ROOT / "Studio Local.bat").read_text()      # the BAT only hands over to the VBS
    launcher = (ROOT / "Studio Local.vbs").read_text()
    assert "-m studio --local-edit" in launcher
    rc = entry.main(["--local-edit", str(blender), str(blender / "blender-5.2.3/blender.exe")])
    assert not rc and result


if __name__ == "__main__":
    main()
