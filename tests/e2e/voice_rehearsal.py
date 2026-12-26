"""Opt-in Windows smoke check with desktop synthesis and cached Whisper, CPU only.
Run with the Studio venv and a fresh, empty working folder passed as argument.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import wave

ROOT = Path(__file__).resolve().parents[2]


def main(work):
    work = work.resolve()
    if not work.is_relative_to((ROOT / "out").resolve()) or any(work.iterdir()):
        raise ValueError("Use an empty, isolated working folder under out.")
    os.chdir(work)
    for key in ("TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "STUDIO_HOME",
                "HF_HOME", "TORCH_HOME"):
        (work / key).mkdir()
        os.environ[key] = str(work / key)
    tts = ROOT.parents[1] / "Blender" / "tts"
    os.environ.update(QT_QPA_PLATFORM="offscreen", QT_OPENGL="software", CUDA_VISIBLE_DEVICES="-1",
                      OMP_NUM_THREADS="4", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
                      HF_TOKEN_PATH=str(work / "unused-token"), PYTHONDONTWRITEBYTECODE="1",
                      HF_HUB_CACHE=str(tts / "hf-cache/hub"))
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication
    from studio.rooms import capture

    def forbidden(*args, **kwargs):
        raise AssertionError("Physical camera, microphone and recording are forbidden")

    capture.QCamera = capture.QAudioSource = capture.QMediaDevices = forbidden
    capture.take_files.prepare = forbidden

    class Generated(capture.Devices):
        def __init__(self, dialog):
            self.dialog = dialog
            self.audio = self.stream = None

        def attach_audio(self):
            assert self.dialog.phase == "rehearsing"
            self.stream = SimpleNamespace(readAll=lambda: self.data)
            self.channels = 1
            self.last_audio = time.monotonic()
            return True

        def stop_audio(self):
            self.stream = None

    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(48000,
    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
    [System.Speech.AudioFormat.AudioChannel]::Mono)
try {
    $s.SetOutputToWaveFile((Join-Path (Get-Location) 'hello.wav'), $format)
    $s.Speak('Hello.')
    $s.SetOutputToWaveFile((Join-Path (Get-Location) 'sentence.wav'), $format)
    $s.Speak('Today I want to share a story.')
} finally { $s.Dispose() }
"""], check=True, timeout=20)
    project_dir = work / "Synthetic"
    project_dir.mkdir()
    script = project_dir / "Practice.txt"
    text = "Hello.\nToday I want to\nshare a story.\nThank you."
    script.write_text(text, encoding="utf8")
    project = SimpleNamespace(folder=str(project_dir), data={"script": script.name})
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    tools = dict(python=str(tts / ".venv/Scripts/python.exe"), hf_home=os.environ["HF_HOME"])
    d = capture.Capture(None, project, tools, Generated)
    d.show()
    d.mode.setCurrentText("Voice (local)")
    d.panel.show_heard.click()
    started = time.monotonic()
    d.panel.test.click()
    last = None

    def pump(data):
        nonlocal last
        QCoreApplication.processEvents()
        assert d.phase == "rehearsing", (d.panel.note.text(), d.status.text())
        d.source.data = data
        d.source.read_audio()
        state = d.panel.note.text(), d.panel.heard.text(), d.current.text()
        if state != last:
            print(round(time.monotonic() - started, 2), *state, flush=True)
            last = state
        time.sleep(.04)

    frame = 3840  # 40 ms of 48 kHz mono PCM
    try:
        while not d.voice.ready and time.monotonic() - started < 95:
            pump(bytes(frame))
        assert d.voice.ready
        for name, expected in (("hello.wav", 1), ("sentence.wav", 3)):
            with wave.open(name) as f:
                assert (f.getframerate(), f.getsampwidth(), f.getnchannels()) == (48000, 2, 1)
                pcm = f.readframes(f.getnframes())
            for i in range(0, len(pcm), frame):
                pump(pcm[i:i+frame].ljust(frame, b"\0"))
            end = time.monotonic() + 12
            while d.index != expected and time.monotonic() < end:
                pump(bytes(frame))
            assert d.index == expected, (name, d.index, d.panel.heard.text())
        d.panel.test.click()
        assert d.phase == "setup" and d.index == 0 and d.voice is None
        assert list(project_dir.iterdir()) == [script] and script.read_text() == text
        print("PASS local speech rehearsal, no take created", flush=True)
    finally:
        d.reject()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
