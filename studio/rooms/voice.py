"""Optional offline speech tracking. SPDX-License-Identifier: GPL-3.0-or-later"""
import math
from pathlib import Path
import time

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer
from PySide6.QtMultimedia import QAudioFormat, QAudioSource
from PySide6.QtWidgets import QCheckBox, QProgressBar, QSizePolicy, QVBoxLayout, QWidget

from studio.shell import widgets as w
from .prompter import VoiceCursor
from .speech_worker import BLOCK_BYTES


class VoicePanel(QWidget):
    """Transient feedback only. Neither the meter nor transcripts go into the project."""
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.test = w.button("Test voice", on=dialog.toggle_rehearsal, name="test_voice")
        self.meter = QProgressBar()
        self.meter.setAccessibleName("Microphone level")
        self.meter.setRange(0, 60)
        self.meter.setTextVisible(False)
        self.level = w.label("Mic off", wrap=False)
        self.note = w.label()
        self.show_heard = QCheckBox("Show recognized words")
        self.rewind = QCheckBox("Allow voice rewind")
        self.rewind.setToolTip("Optional. Start this sentence or the one before again to go back. "
                               "Leave off to move backward only with the controls.")
        self.heard = w.label(size="small")
        self.show_heard.toggled.connect(self.transcript)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.meter.setFixedWidth(160)
        self.level.setMinimumWidth(self.level.fontMetrics().horizontalAdvance("Mic -00 dBFS") + 8)      # the others stay in place
        sound = w.row(self.level, self.meter)
        for item in (sound, self.rewind, self.show_heard):
            item.setMinimumHeight(44)                           # as the button, so that all stand in the middle of the line
        row = w.flow(self.test, sound, self.rewind, self.show_heard)       # two lines on a small screen
        policy = row.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Preferred)         # its size hint is one item to a line
        row.setSizePolicy(policy)
        layout.addWidget(row)
        layout.addWidget(self.note)
        layout.addWidget(self.heard)
        self.reset()

    def reset(self):
        self.meter.setValue(0)
        self.level.setText("Mic off")
        self.next_update = self.peak = 0
        self.transcript()

    def transcript(self, words=""):
        self.heard.clear()
        if self.show_heard.isChecked() and isinstance(words, str) and words:
            self.heard.setText("Heard  " + words[-160:])
        self.heard.setVisible(bool(self.heard.text()))

    def measure(self, data):
        """Peak of the actual signed 16-bit input over each UI refresh interval."""
        import numpy as np
        if len(data) < 2:
            return
        samples = np.frombuffer(data, dtype="<i2", count=len(data) // 2)
        self.peak = max(self.peak, int(samples.max()), -int(samples.min()))
        now = time.monotonic()
        if now < self.next_update:
            return
        db = round(20 * math.log10(max(1, self.peak) / 32768))
        self.meter.setValue(max(0, 60 + db))
        self.level.setText("Mic quiet" if db < -50 else f"Mic {db} dBFS")
        self.next_update, self.peak = now + .08, 0


class FollowMicrophone:
    """A microphone that only moves the words. Its sound goes to the local recognizer and nowhere else."""
    def __init__(self, dialog, name, hear, lost):
        self.source = self.stream = None
        self.hear, self.lost = hear, lost
        index = dialog.mics.findText(name)
        if index < 0:
            raise ValueError(f"{name}, the microphone that moves the words, is not connected.")
        device, fmt = dialog.mics.itemData(index), QAudioFormat()
        fmt.setSampleFormat(QAudioFormat.Int16)
        fmt.setSampleRate(48000)
        for self.channels in (1, 2):
            fmt.setChannelCount(self.channels)
            if device.isFormatSupported(fmt):
                break
        else:
            raise ValueError(f"{name} cannot be used to move the words. Choose another microphone.")
        self.source = QAudioSource(device, fmt, dialog)
        self.source.setBufferSize(fmt.sampleRate() * fmt.bytesPerFrame())
        self.stream = self.source.start()
        if self.stream is None:
            self.close()
            raise ValueError(f"Could not open {name}, the microphone that moves the words.")
        self.stream.readyRead.connect(self.read)
        self.last = time.monotonic()
        self.watch = QTimer(self.source, interval=1000)
        self.watch.timeout.connect(self.check)
        self.watch.start()

    def read(self):
        if self.stream is not None and (data := bytes(self.stream.readAll())):
            self.last = time.monotonic()
            self.hear(data, self.channels)

    def check(self):
        self.read()                             # first: a busy window may have kept the sound waiting
        if time.monotonic() - self.last > 4:
            self.lost()

    def close(self):
        if self.stream is not None:
            self.stream.readyRead.disconnect(self.read)
            self.stream = None
        if self.source is not None:
            self.source.stop()
            self.source.deleteLater()
            self.source = None


class Voice:
    def __init__(self, dialog):
        self.d = dialog
        self.process = QProcess(dialog)
        self.generation = -1
        self.ready = self.closed = False
        self.mic = None                 # set when another microphone than the recording one moves the words
        self.realign()
        self.timeout = QTimer(self.process, singleShot=True)
        self.timeout.timeout.connect(lambda: self.fallback("Speech recognition took too long to load."))

    def begin(self):
        d = self.d
        d.panel.note.setText("Loading local speech recognition. Wait for Listening before speaking.")
        if not d.tools.get("python") or not d.tools.get("hf_home"):
            self.fallback("The local speech tools are missing.")
            return
        name = d.prompt.settings["follow_mic"]
        if name and name != d.mics.currentText():
            try:
                self.mic = FollowMicrophone(d, name, self.hear, lambda: self.fallback(
                    f"{name}, the microphone that moves the words, went silent."))
            except ValueError as exc:
                self.fallback(str(exc))
                return
        env = QProcessEnvironment.systemEnvironment()
        env.insert("HF_HOME", d.tools["hf_home"])
        if d.tools.get("engine_site"):         # the downloaded PyTorch and Transformers, as jobs get them
            env.insert("PYTHONPATH", d.tools["engine_site"])
        env.insert("HF_HUB_OFFLINE", "1")
        env.insert("TRANSFORMERS_OFFLINE", "1")
        env.insert("HF_HUB_DISABLE_TELEMETRY", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        self.process.setProcessEnvironment(env)
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.readyReadStandardOutput.connect(self.read)
        self.process.errorOccurred.connect(lambda error: self.fallback(
            "Could not start the speech process." if error == QProcess.FailedToStart else ""))
        self.process.finished.connect(self.fallback)
        self.timeout.start(180000)            # 92 s was seen on a slow virtual machine
        self.process.start(d.tools["python"], ["-B", "-u", str(Path(__file__).with_name("speech_worker.py"))])

    def realign(self):
        """Discard partial blocks, queued results and matching history after manual input."""
        self.generation += 1
        self.tail = b""
        self.told = False
        self.cursor = VoiceCursor(allow_restart=self.d.panel.rewind.isChecked())
        self.d.panel.transcript()
        if self.ready:
            self.d.panel.note.setText("Words paused." if self.d.paused else
                                      "Listening locally. Read the highlighted words.")

    def feed(self, data, channels):
        """Sound of the recording microphone."""
        if self.mic is None:
            self.hear(data, channels)

    def hear(self, data, channels):
        if self.closed or not self.ready or self.d.paused:
            return
        # Average three 48 kHz frames per 16 kHz sample, across all channels.
        import numpy as np
        data = self.tail + data
        stride = BLOCK_BYTES * 3 * channels
        length = len(data) // stride * stride
        self.tail = data[length:]
        for offset in range(0, length, stride):
            if self.process.state() != QProcess.Running or self.process.bytesToWrite() >= 128000:
                break
            pcm = np.frombuffer(data[offset:offset+stride], dtype="<i2").reshape(-1, 3 * channels)
            self.process.write(self.generation.to_bytes(4, "little") + pcm.mean(axis=1).astype("<i2").tobytes())

    def read(self):
        d = self.d
        while not self.closed and self.process.canReadLine():
            text = bytes(self.process.readLine()).decode("utf8", errors="replace").strip()
            if d.phase not in ("rehearsing", "countdown", "recording", "tail"):
                continue
            if text == "ready":
                self.timeout.stop()
                self.ready = True
                d.panel.note.setText("Listening locally. Read the highlighted words.")
                d.prompt.update_state()
            elif d.phase not in ("rehearsing", "recording") or d.count.running:
                continue                        # the words wait in the countdown and stay in the last seconds
            elif self.ready and text.startswith("quiet ") and not d.paused:
                if text[6:] == str(self.generation):
                    index = self.cursor.silence(d.rows, d.index)
                    if d.index != index:
                        d.index = index
                        d.show_words()
                    if self.cursor.done and not self.told:
                        self.told = True        # once: the person may go on after the last word
                        d.words_done()
            elif self.ready and text.startswith("heard ") and not d.paused:
                tag, _, words = text[6:].partition(" ")
                if tag != str(self.generation) or not words.strip():
                    continue
                d.panel.transcript(words)
                old = d.index
                d.index = self.cursor.update(d.rows, old, words)
                d.panel.note.setText("Following your voice." if old != d.index else
                                     "Speech detected. Waiting for the next script match.")
                if d.index < old and d.phase == "recording":
                    d.events.append([d.rec.duration(), "voice restart", d.index])
                    d.checkpoint()
                if d.index != old:
                    d.show_words()

    def fallback(self, reason="", *_):
        if self.closed or self.d.phase not in ("rehearsing", "countdown", "recording", "tail"):
            return
        if not isinstance(reason, str) or not reason:
            reason = ("Speech recognition stopped." if self.ready else
                      "Could not load local speech recognition. Check the parts for speech in Settings.")
        self.d.voice_failed(reason)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timeout.stop()
        if self.mic is not None:
            self.mic.close()
            self.mic = None
        if self.process.state() != QProcess.NotRunning:
            self.process.kill()
            self.process.waitForFinished(2000)
        self.process.deleteLater()
