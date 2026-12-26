"""Local playback. Switching videos never changes the project's selected edit. SPDX-License-Identifier: GPL-3.0-or-later"""
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QSlider, QVBoxLayout

from studio.project import finished, states, versions
from studio.shell import widgets as w
from .base import SHAPE_SHORT


@dataclass(frozen=True)
class Clip:
    title: str
    path: Path
    mode: str
    srt: Path | None = None


def render_clip(project, edit, shape):
    path = Path(project.path(states.shown_file(project.folder, edit, shape)))
    srt = path.with_suffix(".srt")
    title = versions.label(edit["folder"]) + " · " + SHAPE_SHORT[shape]
    if shape == "9x16":
        return Clip(title, path, "burned")
    return Clip(title, path, "separate", srt) if srt.is_file() else Clip(title, path, "none")


def export_clip(project, shape):
    entry = project.data["finished"][shape]
    folder = (entry.get("from") or "").split("/")[0]
    title = "Export · " + versions.label(folder) + " · " + SHAPE_SHORT[shape]
    srt = Path(project.path(entry["captions"])) if entry.get("captions") else None
    return Clip(title, Path(project.path(entry["file"])), finished.mode_for(entry, shape), srt)


def clock(ms):
    return f"{ms // 60000}:{ms // 1000 % 60:02d}"


class VersionPlayer(QDialog):
    def __init__(self, parent, clips, note, *, audio=True, start=0):
        super().__init__(parent)
        self.begin = start                      # milliseconds: where the first video opens
        self.setObjectName("page")
        w.fit_dialog(self, 920, 660)
        self.clips = clips
        self.want_cc = True
        self.player = None
        self.audio = QAudioOutput(self) if audio else None
        self.screen = QVideoWidget()
        self.screen.setStyleSheet("background: black")
        self.which = QComboBox()
        self.which.addItems([c.title for c in clips])
        self.which.setToolTip("Compare at this time without changing the review selection")
        self.which.setVisible(len(clips) > 1)
        self.which.currentIndexChanged.connect(self.switch)
        self.title = w.label("", h=2)
        self.info = w.label("", tone="dim", size="small")
        self.cc = QCheckBox("Captions")
        self.cc.clicked.connect(self.toggle_cc)
        self.caption = w.label("")
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.setStyleSheet("background:#11151b; color:white; font-size:20px; font-weight:600; padding:5px")
        self.caption.setMinimumHeight(66)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(self.seek_to)
        self.seek.sliderReleased.connect(lambda: self.seek_to(self.seek.value()))
        self.time = w.label("", wrap=False)
        self.play = w.button("Play", on=self.toggle)
        self.play.setAutoDefault(False)
        self.status = w.label("", tone="dim", size="small")
        layout = QVBoxLayout(self)
        self.compare = w.label("Compare", wrap=False)
        self.compare.setVisible(len(clips) > 1)
        layout.addWidget(w.row((self.title, 1), self.compare, self.which))
        layout.addWidget(w.label(note, size="small"))
        layout.addWidget(self.screen, 1)
        layout.addWidget(self.caption)
        layout.addWidget(w.row((self.seek, 1), self.time))
        layout.addWidget(w.row(self.play, w.button("From start", on=self.restart),
                               self.cc, (self.status, 1), w.button("Close", on=self.reject)))
        layout.addWidget(self.info)
        self.finished.connect(self.release)
        self.switch(0)

    def release(self, *_):
        p, self.player = self.player, None
        if p:
            p.stop()
            p.setVideoOutput(None)
            p.setAudioOutput(None)
            p.setSource(QUrl())
            p.deleteLater()

    def switch(self, index):
        if self.player is None:
            self.pending = (self.begin, True)
        elif self.pending is None:
            self.pending = (self.player.position(), self.player.isPlaying())
        self.release()
        self.clip = clip = self.clips[index]
        self.title.setText("Watching " + clip.title)
        self.setWindowTitle(self.title.text())
        self.info.setText(str(clip.path.parent.name + " / " + clip.path.name))
        self.cues = sorted(versions.captions(clip.srt)) if clip.srt else []
        self.starts = [round(c[0] * 1000) for c in self.cues]
        self.caption.clear()
        self.caption.setVisible(bool(self.cues))
        self.cc.setVisible(False)
        self.status.setText("Opening video…")
        self.seek.setEnabled(False)
        self.play.setEnabled(False)
        self.player = p = QMediaPlayer(self)
        if self.audio:
            p.setAudioOutput(self.audio)
        p.setVideoOutput(self.screen)
        p.positionChanged.connect(lambda ms: self.position(ms) if self.player is p else None)
        p.durationChanged.connect(lambda ms: self.seek.setRange(0, ms) if self.player is p else None)
        p.playingChanged.connect(lambda on: self.play.setText("Pause" if on else "Play") if self.player is p else None)
        p.errorOccurred.connect(lambda _, msg: self.status.setText("Playback failed. " + msg) if self.player is p else None)
        p.mediaStatusChanged.connect(lambda status: self.loaded(status) if self.player is p else None)
        p.setSource(QUrl.fromLocalFile(str(clip.path)))

    def loaded(self, status):
        if status != QMediaPlayer.LoadedMedia or self.pending is None:
            return
        position, playing = self.pending
        self.pending = None
        p = self.player
        self.seek.setEnabled(True)
        self.play.setEnabled(True)
        self.seek.setRange(0, p.duration())
        self.embedded = bool(p.subtitleTracks()) and not self.cues and self.clip.mode != "burned"
        can_toggle = bool(self.cues or self.embedded)
        self.cc.setVisible(can_toggle)
        self.cc.setChecked(can_toggle and self.want_cc)
        self.toggle_cc(self.want_cc)
        if self.clip.mode == "burned":
            self.status.setText("Captions are permanent in this picture.")
        elif self.embedded:
            self.status.setText("Selectable MP4 subtitles")
        elif self.cues:
            self.status.setText("Captions from the separate SRT file")
        else:
            self.status.setText("No readable subtitle track or SRT.")
        self.seek_to(min(position, max(0, p.duration() - 1)))
        if playing:
            p.play()
        else:
            p.pause()

    def toggle_cc(self, enabled):
        self.want_cc = enabled
        self.cc.setText("Captions on" if enabled else "Captions off")
        self.player.setActiveSubtitleTrack(0 if enabled and self.embedded else -1)
        self.position(self.player.position())

    def position(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        self.time.setText(clock(ms) + " / " + clock(self.player.duration()))
        i = bisect_right(self.starts, ms) - 1
        lines = self.cues[i][2] if self.want_cc and i >= 0 and ms < round(self.cues[i][1] * 1000) else []
        self.caption.setText("\n".join(lines))

    def seek_to(self, ms):
        self.player.setPosition(ms)
        self.position(ms)

    def toggle(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            if self.player.mediaStatus() == QMediaPlayer.EndOfMedia:
                self.seek_to(0)
            self.player.play()

    def restart(self):
        if self.pending is None:
            self.seek_to(0)
            self.player.play()


def watch(parent, project, edit, shape, *, exported=False, at=0):
    """`at`: edit seconds. A moment opens a little before it, so what leads up to it is heard too."""
    if exported:
        clips = [export_clip(project, shape)]
        note = "Playing the exported copy in the finished folder."
    else:
        clips = [render_clip(project, edit, shape)]
        clips += [render_clip(project, other, shape) for other in versions.playable(project, shape)
                  if other["folder"] != edit["folder"]]
        note = "Changing the preview keeps your place in time. " if len(clips) > 1 else ""
        kept = project.kept()
        if kept:
            note += "Review stays on " + versions.label(kept["folder"]) + " · " + SHAPE_SHORT[versions.review_shape(kept)] + "."
    if not clips[0].path.is_file():
        parent.win.say("This video is no longer in the project.", "warn")
        return None
    dialog = VersionPlayer(parent, clips, note, start=max(0, round(at * 1000) - 1500))
    dialog.exec()
    dialog.deleteLater()
    return str(clips[0].path)
