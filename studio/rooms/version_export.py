"""Caption choices for a local finished copy. SPDX-License-Identifier: GPL-3.0-or-later"""
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QProgressBar, QVBoxLayout

from studio.project import finished, versions
from studio.shell import widgets as w

from .podcast_fields import calm

MODES = {
    "separate": ("Separate SRT", "MP4 and SRT together. Some players require you to open the SRT yourself."),
    "embedded": ("Selectable in MP4", "One MP4. Turn subtitles on in a compatible player. Picture and sound are copied."),
    "burned": ("Permanent in picture", "Always visible in every player. Re-encodes the picture and can take several minutes."),
    "none": ("No captions", "No separate captions were found for this video."),
    "unknown": ("Check captions", "This older export has no recorded caption setting."),
}


def choices(project, edit, shape):
    box = calm(QComboBox())
    box.setObjectName("caption_mode_" + shape)
    if shape == "9x16":
        box.addItem("Already in picture", "burned")
    elif finished.caption_file(project, edit, shape):
        for mode in ("separate", "embedded", "burned"):
            box.addItem(MODES[mode][0], mode)
    else:
        box.addItem("No captions", "none")
    box.setEnabled(box.count() > 1 and not edit.get("stand_in"))
    return box


class Export(QDialog):
    """Keep the room and project fixed while the local copy is being made."""
    progressed = Signal(float)                    # sent from the working thread, shown on the window's thread

    def __init__(self, parent, task, folder):
        super().__init__(parent)
        self.setObjectName("page")
        self.setWindowTitle("Export " + versions.label(folder))
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.setMinimumWidth(400)
        layout = QVBoxLayout(self)
        self.head = w.label("Preparing your local copy of " + versions.label(folder) + "…", h=3)
        layout.addWidget(self.head)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        layout.addWidget(self.bar)
        self.stop_btn = w.button("Stop", on=self.stop, name="stop_export")
        layout.addWidget(w.row("stretch", self.stop_btn))
        self.cancel = threading.Event()
        self.progressed.connect(self.show_progress)
        self.entry, self.problem = None, ""
        self.worker = w.Work(lambda: task(self.cancel, self.progressed.emit), self)
        self.worker.done.connect(self.result_ready)
        self.worker.finished.connect(self.finish)

    def result_ready(self, result, error):
        self.entry, self.problem = result, error

    def finish(self):
        self.worker.wait()
        super().accept()

    def show_progress(self, part):
        if self.cancel.is_set(): return
        self.bar.setRange(0, 100)
        self.bar.setValue(round(part * 100))

    def stop(self):
        """Stop ends FFmpeg within a moment. Nothing is installed, so earlier exports stay as they were."""
        self.cancel.set()
        self.stop_btn.setEnabled(False)
        self.bar.setRange(0, 0)
        self.head.setText("Stopping…")

    def reject(self):                                   # Esc: the same as Stop while it works
        if self.worker.isFinished():
            super().reject()
        elif not self.cancel.is_set():
            self.stop()


def export(parent, project, shape, folder, mode):
    tools = None
    if shape == "16x9" and mode in ("embedded", "burned"):
        from .take_files import media_tools
        services = parent.services
        try:
            problem = services.media_problem()
            tools = media_tools(services.setup.tools(), services.settings.get("folders.ffmpeg"))
        except (ValueError, OSError, AttributeError):
            raise ValueError("For this caption option, check the FFmpeg folder in Settings.") from None
        if problem: raise ValueError(problem)

    def task(cancel, on_progress):
        return finished.this_is_the_one(project, shape, expected=folder, mode=mode, tools=tools,
                                        cancel=cancel, on_progress=on_progress)

    dialog = Export(parent, task, folder)
    dialog.worker.start()
    dialog.exec()
    dialog.deleteLater()
    if dialog.problem:
        raise ValueError(dialog.problem)
    return dialog.entry
