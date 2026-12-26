"""Write a script in the current project. SPDX-License-Identifier: GPL-3.0-or-later"""

import os

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QPlainTextEdit

from studio.shell import widgets as w

from . import script_files
from .base import Room
from .take_files import read_script, save_script, script_path

WORDS_A_MINUTE = 150


class ScriptRoom(Room):
    title = "Script"

    def __init__(self, win):
        super().__init__(win)
        lay = self.body.layout()
        lay.addWidget(w.label("Script", h=1))
        lay.addWidget(w.label("The words you will say, and the marks that help you say them well.", tone="dim"))
        lay.addWidget(w.row((w.label("Already have a recording? You need no script: bring it in."), 1),
                            w.button("Bring in a video", on=self.import_video, name="bring_in")))
        self.open_button = w.button("Open a script", on=self.choose_script, name="open_script")
        lay.addWidget(w.row((w.label("Already have it written? Open a text, Markdown, Word or OpenDocument file."), 1),
                            self.open_button))
        self.words = QPlainTextEdit()
        self.words.setMinimumHeight(200)
        self.words.setPlaceholderText("Write or paste your script here. Leave it blank to speak freely.")
        self.words_note = w.label("", tone="dim")
        self.words.textChanged.connect(self.count)
        self.loaded = None

        lay.addWidget(w.label("Use // to pause. Put private cues in {braces}. Changes save when you leave this page."))
        lay.addWidget(self.words, 1)
        lay.addWidget(self.words_note)
        lay.addWidget(w.row(w.button("Save script", on=self.save, name="save_script"),
                            w.button("Mark lines for camera 2", on=self.mark_lines, name="mark_lines"),
                            w.button("Go to Record", "primary", on=lambda: self.win.go("record"), name="to_record"), "stretch"))

    def import_video(self):
        if self.save():
            self.bring_in_a_video()

    def choose_script(self):
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        kinds = " ".join("*" + kind for kind in script_files.KINDS)
        path, _ = QFileDialog.getOpenFileName(self, "Open a script", folder, f"Scripts ({kinds})")
        if path:
            self.open_script(path)

    def open_script(self, path):
        """Put a file's words in the editor, as one change that Ctrl+Z takes back. The file is only read."""
        if self.loaded is None or self.words.isReadOnly():
            self.win.say("This video's own script could not be loaded, so another cannot be opened over it.", "warn")
            return False
        name = os.path.basename(path)
        try:
            text, notes = script_files.read(path)
        except ValueError as exc:
            self.win.say(f'"{name}" was not opened. {exc}', "bad")
            return False
        if not self.save():             # the next save keeps a backup of them
            return False
        cursor = self.words.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.words.setTextCursor(cursor)
        self.words.setFocus()
        n = len(text.split())
        self.win.say(" ".join([f'"{name}" is open: {n} {"word" if n == 1 else "words"}.', *notes,
                               "Ctrl+Z brings the earlier words back."]), "warn" if notes else "ok")
        return True

    def count(self):
        n = len(self.words.toPlainText().split())
        self.words_note.setText(f"{n} words, about {round(n * 60 / WORDS_A_MINUTE)} seconds at 150 words per minute.")

    def mark_lines(self):
        """Tick the lines read to the second camera. Undo in the editor takes the marks back."""
        if self.loaded is None:
            return
        from studio.camera2.lines_page import LinesPage
        before = self.words.toPlainText()
        page = LinesPage(self, before)
        text = page.text() if page.exec() == QDialog.Accepted else before
        page.deleteLater()
        if text != before:
            cursor = self.words.textCursor()
            cursor.select(QTextCursor.Document)
            cursor.insertText(text)

    def refresh(self):
        if self.loaded is self.project and self.words.document().isModified():
            return
        try:
            text = read_script(self.project)
        except (OSError, ValueError) as exc:
            self.loaded = None
            self.words.clear()
            self.words.setReadOnly(True)
            self.open_button.setEnabled(False)
            self.words_note.setText(f"Could not load this script. {exc}")
            return
        self.words.setReadOnly(False)
        self.open_button.setEnabled(True)
        if self.loaded is not self.project or text != self.words.toPlainText():
            self.words.setPlainText(text)       # this forgets what Ctrl+Z would bring back
        self.loaded = self.project
        self.original = text
        self.count()

    def resolve_conflict(self):
        box = QMessageBox(self)
        box.setWindowTitle("Script changed outside Studio")
        box.setText("The script on disk changed while you were writing.")
        box.setInformativeText("Save your draft as the project's new script and keep the other file untouched, "
                               "or stay here to keep editing.")
        version = box.addButton("Save as new version", QMessageBox.AcceptRole)
        stay = box.addButton("Keep editing", QMessageBox.RejectRole)
        box.setDefaultButton(stay)
        box.setEscapeButton(stay)
        box.exec()
        return box.clickedButton() is version

    def save(self, *, closing=False):
        if self.loaded is None or not self.words.document().isModified():
            return True
        if self.win.job_room or self._work:
            self.win.say("Wait for the current job before saving the script.", "warn")
            return False
        text = self.words.toPlainText()
        try:
            original_name = script_path(self.loaded).name
            try:
                conflict = read_script(self.loaded) not in (self.original, text)
            except UnicodeDecodeError:
                conflict = True
            if conflict and not self.resolve_conflict():
                self.words.setFocus()
                return False
            save_script(self.loaded, text, new_version=conflict)
        except (OSError, ValueError) as exc:
            self.win.say(f"Script not saved. {exc}", "bad")
            if closing:
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Warning)
                box.setWindowTitle("Script not saved")
                box.setText("Studio could not save your latest words.")
                box.setInformativeText("Keep editing to copy your words or try saving again. "
                                       "Closing without saving will lose your unsaved changes.")
                box.setDetailedText(str(exc))
                keep = box.addButton("Keep editing", QMessageBox.RejectRole)
                discard = box.addButton("Close without saving", QMessageBox.DestructiveRole)
                box.setDefaultButton(keep)
                box.setEscapeButton(keep)
                box.exec()
                if box.clickedButton() is discard:
                    return True
                self.words.setFocus()
            return False
        self.original = text
        self.words.document().setModified(False)
        if conflict:
            QMessageBox.information(self, "Both scripts kept",
                                    f"Your draft is now the project script, {self.loaded.data['script']}. "
                                    f"The externally changed file, {original_name}, remains separate and untouched.")
        else:
            self.win.say("Script saved.", "ok")
        return True
