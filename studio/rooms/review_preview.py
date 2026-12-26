"""Local, on-demand review checks. SPDX-License-Identifier: GPL-3.0-or-later"""
import re
import subprocess
from threading import Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

from studio.jobs import review_picture
from studio.shell import widgets as w


def measure(ffmpeg, video):
    """Run an independent EBU R128 measurement on the export, never the microphone."""
    if not video.is_file() or video.resolve() != video or video.suffix.lower() != ".mp4":
        raise ValueError("The reviewed video is missing.")
    result = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-protocol_whitelist", "file,pipe",
                             "-i", str(video), "-map", "0:a:0", "-af", "ebur128=framelog=verbose",
                             "-f", "null", "-"], capture_output=True, timeout=90,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    summary = result.stderr.decode("utf-8", "replace").rpartition("Summary:")[2]
    match = re.search(r"Integrated loudness:\s+I:\s*(-?\d+(?:\.\d+)?)\s+LUFS", summary)
    if result.returncode or not match or float(match[1]) <= -70:
        raise ValueError("No reliable playback loudness could be measured. Check the audio track and FFmpeg.")
    return float(match[1])


class Comparison(QDialog):
    def __init__(self, review, services, parent, join=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.join = join
        self.stop = Event()
        self.frames = []
        self.cursor = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.step)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        self.setWindowTitle("Compare the cut" if join else "Check playback loudness")
        layout.addWidget(w.label(self.windowTitle(), h=2))
        if join:
            self.resize(940, 450)
            layout.addWidget(w.row((w.label("Current · " + join.original.name), 1),
                                   (w.label("Alternative · " + join.proposed.name), 1)))
            self.screen = QLabel()
            self.screen.setMinimumSize(448, 126)
            self.screen.setAlignment(Qt.AlignCenter)
            layout.addWidget(self.screen, 1)
            self.pause = w.button("Pause", on=self.toggle, name="pause_preview")
            self.pause.setEnabled(False)
            self.status = w.label("Reading the original frames…", size="small")
        else:
            self.setMinimumWidth(480)
            self.status = w.label("Measuring the finished video on this computer. The audio will stay unchanged.")
            self.pause = None
        from .take_files import media_tools
        try:
            ff, _ = media_tools(services.setup.tools(), services.settings.get("folders.ffmpeg"))
            if join:
                task = lambda: review_picture.preview(review.take, join, self.stop, ff)
            else:
                task = lambda: measure(ff, review.export)
        except (AttributeError, ValueError, OSError):
            task = None
        layout.addWidget(self.status)
        close = w.button("Close", on=self.reject)
        layout.addWidget(w.row(*([self.pause] if self.pause else []), "stretch", close))
        self.worker = None
        if task is None:
            self.status.setText("Check the FFmpeg folder in Settings. No changes were made.")
            return
        self.worker = w.Work(task, self)
        self.worker.done.connect(self.display)
        self.worker.finished.connect(self.finished_work)
        self.worker.start()

    def display(self, result, problem):
        if self.stop.is_set():
            return
        if problem:
            self.status.setText("This check could not finish. " + problem)
        elif self.join:
            self.frames = result
            self.status.setText("Silent loop from the original recording. Compares framing and transition only. "
                                "Final grading and background blur are not shown.")
            self.pause.setEnabled(True)
            self.step()
            self.timer.start(round(1000/self.join.fps))
        else:
            delta = result + 14
            note = ("Within 1 LU of Studio’s −14 LUFS target." if abs(delta) <= 1 else
                    f"{abs(delta):.1f} LU {'above' if delta > 0 else 'below'} Studio’s −14 LUFS target.")
            self.status.setText(f"Finished video · {result:.1f} LUFS integrated (EBU R128)\n{note}\n"
                                "This measurement used the playback channels. No gain was applied.")

    def step(self):
        data = self.frames[self.cursor]
        h, width, _ = data.shape
        img = QImage(data.data, width, h, data.strides[0], QImage.Format_BGR888)
        self.screen.setPixmap(QPixmap.fromImage(img))
        self.cursor = (self.cursor + 1) % len(self.frames)

    def toggle(self):
        if self.timer.isActive():
            self.timer.stop()
            self.pause.setText("Play")
        else:
            self.timer.start()
            self.pause.setText("Pause")

    def finished_work(self):
        self.worker.deleteLater()
        self.worker = None
        if self.stop.is_set():
            super().reject()

    def reject(self):
        self.timer.stop()
        if self.worker is not None:
            self.stop.set()
            self.status.setText("Waiting for the local check to finish…")
            return
        super().reject()


def compare(review, services, parent, join=None):
    dialog = Comparison(review, services, parent, join)
    dialog.exec()
    dialog.deleteLater()
