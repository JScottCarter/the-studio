"""Record and compare takes inside Studio. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from PySide6.QtWidgets import QProgressDialog, QPushButton, QMessageBox
from PySide6.QtCore import Qt

from studio.camera2 import lines_page
from studio.camera2.after import after
from studio.shell import widgets as w

from .base import Room
from .take_files import follow_again, mark_bad, read_script, media_tools, recover, register, unfinished_captures


class RecordRoom(Room):
    title = "Record"

    def __init__(self, win):
        super().__init__(win)
        self.dialog = None
        self.no_media = ""                      # what the person was told while ffmpeg was missing
        lay = self.body.layout()
        lay.addWidget(w.label("Record", h=1))
        self.summary = w.label("")
        self.open_camera = w.button("Check camera and microphone", "primary", on=self.capture, name="check_camera")
        self.open_sound = w.button("Sound check", on=self.sound_check, name="sound_check")
        self.open_sound.setToolTip("Finds your best microphone and the settings that suit your voice. About two minutes.")
        lay.addWidget(w.card(self.summary, w.flow(self.open_camera, self.open_sound, w.button("Bring in a video", on=self.bring_in_a_video, name="bring_in"),
                                                  w.button("Write or change script", on=lambda: self.win.go("script")))))
        self.takes = w.Box("card")
        lay.addWidget(self.takes)
        after().changed.connect(self.prepared)
        lay.addStretch(1)

    def set_project(self, project):
        opened = project is not None and project is not self.project
        super().set_project(project)
        if opened:
            try: follow_again(project)
            except (OSError, ValueError): pass  # an extra recording is no reason to keep a project closed

    def refresh(self):
        p = self.project
        if not p:
            return
        p.refresh()
        self.open_sound.setEnabled(not self.services.fake)
        try:
            words = read_script(p).split()
            self.summary.setText((f"{len(words)} words ready. " if words else "Speak freely or add a script. ") +
                                 "Check the picture first. Recording begins only when you press Record.")
            self.open_camera.setEnabled(not self.services.fake)
            if self.services.fake:
                self.summary.setText("Open the Studio itself to record. This is a simulated preview.")
        except (OSError, ValueError) as exc:
            self.summary.setText(str(exc))
            self.open_camera.setEnabled(False)
        after().visit(p, self.services)
        self.preparing = {}
        self.takes.clear()
        self.takes.add(w.label("Your takes", h=3))
        for t in reversed(p.takes()):
            take = t["file"]
            name = w.label(os.path.basename(take))
            if t.get("flag") == "BAD":
                undo = [w.button("Not a bad take", small=True, on=lambda f=take: self.mark(f, False), name="not_bad")]
                self.takes.add(w.row((name, 1), w.Pill("Bad take"), *undo))
            else:
                tag = "Selected" if take == p.chosen_take() else ""
                if t.get("unverified"):
                    tag = "Unverified copy. " + " ".join(t.get("capture_warnings", []))
                if t.get("quiet_end"):
                    tag += " Check quiet ending"
                if t.get("prompt_warning"):
                    tag += " Prompt backup failed. Check the recorded cues."
                if t.get("prompt_origin") in ("default", "bak"):
                    tag += " Prompt history may be incomplete."
                if t.get("voice_note"):
                    tag += " " + t["voice_note"]
                two = after().note(p, t)
                if os.path.isfile(lines_page.notes_file(p.path(take))[:-5] + ".mp4"):
                    tag = (tag.rstrip(".") + ". " if tag else "") + "Two cameras."
                    if two.get("lost"):
                        tag += f" Camera 2 lost {two['lost']} of {two['got'] + two['lost']} pictures."
                    if two.get("pace"):
                        tag += f" Camera 2 gave only {round(two['pace'])} pictures a second."
                    if two.get("marks_lost"):
                        tag += " When the lines for camera 2 were read is not known. Choose them in Edit, under Camera for each line."
                elif after().state(p.path(take)) is not None:
                    before = tag.rstrip(".") + ". " if tag else ""
                    tag = before + f"Preparing camera 2, {after().state(p.path(take))}%."
                elif two.get("problem"):
                    tag = (tag.rstrip(".") + ". " if tag else "") + two["problem"]
                self.takes.add(name)
                if tag:
                    words = w.label(tag, tone="dim", size="small")
                    self.takes.add(words)
                    if "Preparing camera 2" in tag:
                        self.preparing[p.path(take)] = words, before
                self.takes.add(w.flow(
                    w.button("Watch and review", on=lambda f=take: self.watch(f), name="watch_take"),
                    w.button("Edit this take", on=lambda f=take: self.use(f)),
                    w.button("Bad take", on=lambda f=take: self.mark(f, True), name="mark_bad")))
        if p.sound_takes():
            self.takes.add(w.label("Sound only", h=3))
        for t in reversed(p.sound_takes()):
            take, bad = t["file"], t.get("flag") == "BAD"
            self.takes.add(w.row((w.label(os.path.basename(take)), 1), *([w.Pill("Bad take")] if bad else []),
                                 w.button("Listen", small=True, on=lambda f=take: self.watch(f), name="listen_take"),
                                 w.button("Not a bad take" if bad else "Bad take", small=True, on=lambda f=take, b=bad: self.mark(f, not b))))
        if not p.takes() and not p.sound_takes():
            self.takes.add(w.label("No takes yet. You can record again without replacing an earlier take."))
        for file in unfinished_captures(p.folder):
            self.takes.add(w.card(w.label(f"Unverified recording: {file.parent.name}"),
                w.flow(w.button("Watch original", on=lambda f=file: self.watch(p.rel(str(f)), True)),
                       w.button("Check and recover", on=lambda f=file: self.recover_take(f.parent), name="recover_take"),
                       w.button("Keep unverified copy...", on=lambda f=file: self.recover_take(f.parent, True)))))

    def prepared(self, path):
        """Camera 2 got further, or is done."""
        if self.project and self.isVisible() and self.dialog is None and path in [self.project.path(t["file"]) for t in self.project.takes()]:
            percent, row = after().state(path), self.preparing.get(path)
            if percent is not None and row:     # only the number: a new list would take a button away under the mouse
                row[0].setText(row[1] + f"Preparing camera 2, {percent}%.")
            else:
                self.refresh()

    def mark(self, take, bad):
        try:
            mark_bad(self.project, take, bad)
        except OSError as exc:
            self.win.say(f"The mark could not be saved. {exc}", "bad")
        self.refresh()

    def parts_changed(self):
        """The parts came: a message that they are missing goes away by itself."""
        if self.no_media and self.services.parts_here():
            if self.win.notice_text.text() == self.no_media: self.win.say("")
            self.no_media = ""

    def explain_close(self):
        """Keep the take and its dialog alive when the parent receives a close request."""
        dialog = self.dialog
        if isinstance(dialog, QProgressDialog):
            dialog.setLabelText("Wait for recovery to finish before closing Studio. Your original stays in place.")
        else:
            if hasattr(dialog, "close_text"):
                text = dialog.close_text
            elif hasattr(dialog, "phase"):
                text = ("Finish or close the recording window before closing Studio. "
                        "Press Stop if a take is running.")
            else:
                text = "Choose Back to takes or Use this take in Edit before closing Studio."
            if not hasattr(dialog, "close_notice"):
                dialog.close_notice = w.label(text)
                dialog.layout().insertWidget(0, dialog.close_notice)
            dialog.close_notice.show()
        dialog.raise_()
        dialog.activateWindow()

    def recover_take(self, staged, manual=False):
        if manual and QMessageBox.question(
                self, "Keep an unverified copy?",
                "The copy may have missing sound or poor synchronization. It will be marked unverified. "
                "The original stays in place. Continue?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        ) != QMessageBox.Yes:
            return
        if self.win.job_room or any(r._work for r in self.win.rooms.values()):
            self.win.say("Wait for the current job to finish.", "warn")
            return
        if self.services.media_problem():
            self.win.say(self.services.media_problem(), "bad")
            return
        try:
            tools = media_tools(self.services.setup.tools(), self.services.settings.get("folders.ffmpeg"))
        except ValueError as exc:
            self.win.say(str(exc), "bad")
            return
        self.dialog = QProgressDialog("Checking recording. Original stays in place.", None, 0, 0, self)
        self.dialog.setWindowModality(Qt.ApplicationModal)
        self.dialog.setWindowFlags(self.dialog.windowFlags() & ~Qt.WindowCloseButtonHint)
        self.dialog.show()
        self.recovery_folder = staged
        self.recovery_project = self.project
        self._work = w.Work(lambda: recover(staged, tools, manual), self)
        self._work.done.connect(self.recovered)
        self._work.start()

    def recovered(self, result, problem):
        self._work.wait()
        self._work.deleteLater()
        self._work = None
        self.dialog.close()
        self.dialog.deleteLater()
        self.dialog = None
        if problem:
            self.win.say("Recovery failed. Original retained. " + problem, "bad")
            return
        target, info = result
        try:
            register(self.recovery_project, target, self.recovery_folder, info)
        except (OSError, ValueError, StopIteration) as exc:
            self.win.say(f"Could not index {target}. Original retained. {exc}", "bad")
            return
        self.refresh()
        if info.get("unverified"):
            self.win.say("Unverified copy retained. Check sound and timing before editing.", "warn")
        else:
            self.win.say("Recovered a checked copy. Watch it before editing.", "ok")

    def capture(self):
        if self.win.job_room or any(r._work for r in self.win.rooms.values()):
            self.win.say("Wait for the current job to finish.", "warn")
            return
        if self.services.media_problem():
            self.win.say(self.services.media_problem(), "bad")
            return
        from .capture import Capture
        try: media_tools(self.services.setup.tools(), self.services.settings.get("folders.ffmpeg"))      # before a take, not after
        except ValueError as exc:
            self.win.say(str(exc), "bad")
            self.no_media = str(exc)
            return
        try:
            dialog = Capture(self, self.project, self.services.setup.tools())
        except (OSError, ValueError) as exc:
            self.win.say(str(exc), "bad")
            return
        self.dialog = dialog
        self.win.rooms["edit"].before_recording(dialog)
        dialog.exec()
        self.dialog = None
        if not dialog.waiting_for_stop:
            dialog.deleteLater()
        self.refresh()
        if dialog.edit_take:
            self.use(dialog.edit_take)

    def sound_check(self):
        """Compare the microphones and keep the best one's settings. It needs no take and changes none."""
        if self.dialog is not None:
            return
        if self.win.job_room or any(r._work for r in self.win.rooms.values()):
            self.win.say("Wait for the current job to finish.", "warn")
            return
        from .sound_check_window import SoundCheck
        self.dialog = dialog = SoundCheck(self, self.services)
        dialog.exec()
        self.dialog = None
        dialog.deleteLater()
        if dialog.saved_for:
            self.win.say(dialog.saved_for, "ok")
        elif dialog.last_word:
            self.win.say(dialog.last_word)

    def watch(self, take, original=False):
        from .playback import Playback
        entry = next((t for t in self.project.takes() + self.project.sound_takes() if t["file"] == take), {})
        try:
            tools = media_tools(self.services.setup.tools(), self.services.settings.get("folders.ffmpeg"))
        except ValueError:
            tools = None                        # it still plays, without a word about the sound
        player = Playback(self, self.project.path(take), {k: entry[k] for k in ("markers", "text_starts") if entry.get(k)}, tools)
        if entry.get("prompt_warning"):
            player.message.setText("Prompt backup failed. Check the recorded cues. The original recording is retained.")
        if entry.get("unverified"):
            player.message.setText("Unverified copy. Check synchronization and sound. " +
                                   " ".join(entry.get("capture_warnings", ())))
        if original or take.endswith(".wav"):
            player.findChild(QPushButton, "use_take").hide()
        if original:
            player.message.setText("Unverified original. Check picture and sound before recovery.")
        self.dialog = player
        ok = player.exec()
        self.dialog = None
        player.deleteLater()
        if ok and not original:
            self.use(take)

    def use(self, take):
        self.project.choose_take(take)
        self.win.rooms["edit"].new_take()
        self.win.go("edit")
