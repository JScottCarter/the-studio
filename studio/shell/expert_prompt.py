"""One expert's prompt: read it, change it, go back to the original. SPDX-License-Identifier: GPL-3.0-or-later

Only what the expert looks for can be changed. The common rules, the facts of the video and the form of the answer are added
by the Studio (studio/jobs/studio_review.py), because the Studio reads the answers with a program.
"""
from PySide6.QtWidgets import QDialog, QMessageBox, QPlainTextEdit, QVBoxLayout

from studio.jobs import studio_review
from studio.jobs.adapters.base import reviewer_words
from studio.settings.store import LONGEST_PROMPT, SettingsRefused, expert_prompts

from . import widgets as w

ADDED = ("Before your text: " + " ".join(studio_review.COMMON.split()) + "\n\n"
         "After your text, for each review: how captions may be laid out, the picture size you chose, which part of the video is this expert's job, your house "
         "rules, the list of fixes the Studio can make, the form the answer must have, and the captions and measurements of the video.")


class ExpertPrompt(QDialog):
    def __init__(self, settings, reviewer, parent=None):
        super().__init__(parent)
        self.settings, self.reviewer = settings, reviewer
        self.original = studio_review.original(reviewer)
        self.saved = expert_prompts(settings).get(reviewer, self.original)
        name = reviewer_words(reviewer).replace("-", " ")
        self.setObjectName("page"); self.setWindowTitle("Studio • Prompt for the " + name)
        self.box = QPlainTextEdit(self.saved); self.box.setMinimumHeight(90); self.box.setTabChangesFocus(True)
        self.box.setAccessibleName("What the %s looks for" % name)
        self.note = w.label("", size="small", tone="dim")
        self.save_btn = w.button("Save", "primary", on=self.save, name="save_prompt")
        self.back_btn = w.button("Back to the original", on=lambda: self.box.setPlainText(self.original), name="original_prompt")
        self.added = QPlainTextEdit(ADDED); self.added.setReadOnly(True); self.added.setMinimumHeight(60); self.added.setMaximumHeight(130)      # it scrolls: a small screen must show the buttons
        self.added.setTabChangesFocus(True); self.added.setAccessibleName("Always added by the Studio")
        lay = QVBoxLayout(self); lay.setContentsMargins(24, 24, 24, 24); lay.setSpacing(12)
        lay.addWidget(w.label("What the %s looks for" % name, h=2))
        lay.addWidget(w.label("Your text is used for every video and every AI, from the next review on.", tone="dim", size="small"))
        lay.addWidget(self.box, 3)
        lay.addWidget(self.note)
        lay.addWidget(w.label("Always added by the Studio, and not changed here", h=3))
        lay.addWidget(self.added, 1)
        buttons = (self.save_btn, w.button("Cancel", on=self.reject, name="cancel_prompt"), self.back_btn)
        for b in buttons: b.setAutoDefault(False)              # Enter in the text that cannot be changed must not save
        lay.addWidget(w.row(*buttons, "stretch"))
        self.box.textChanged.connect(self._typed); self._typed()
        w.fit_dialog(self, 720, 620)

    def text(self): return self.box.toPlainText().strip()

    def _typed(self):
        text = self.text()
        self.save_btn.setEnabled(0 < len(text) <= LONGEST_PROMPT)
        self.back_btn.setEnabled(text != self.original)
        self.note.setText("A prompt cannot be empty. Go back to the original instead." if not text else
                          "%s letters. The most is %s." % (format(len(text), ","), format(LONGEST_PROMPT, ",")) if len(text) > LONGEST_PROMPT else
                          "This is the Studio's original text." if text == self.original else
                          "This is your own text. The Studio cannot tell if it gives better advice: compare what the expert finds.")

    def save(self):
        every, text = expert_prompts(self.settings), self.text()
        if text == self.original: every.pop(self.reviewer, None)
        else: every[self.reviewer] = text
        try: self.settings.set("ai.expert_prompts", every)
        except (ValueError, SettingsRefused, OSError) as e:    # such as a key pasted by mistake
            self.note.setText("Your prompt could not be saved. Check that the disk is not full, then try again." if isinstance(e, OSError) else str(e)); return
        self.saved = text
        self.accept()

    def reject(self):
        """Cancel, Escape and the window's own cross: a changed text is not thrown away without asking."""
        if self.text() != self.saved and not self._throw_away(): return
        super().reject()

    def _throw_away(self):
        return QMessageBox.question(self, "Studio", "Close without saving your changes to this prompt?",
                                    QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Discard
