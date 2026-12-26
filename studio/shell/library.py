"""My videos: every video, its state, its one next step. SPDX-License-Identifier: GPL-3.0-or-later"""
import os

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QLineEdit, QScrollArea, QVBoxLayout, QWidget

from studio.project import store, versions
from studio.rooms.take_files import unfinished_captures

from . import sample, widgets as w

# state -> (pill words, pill kind, the next step in one sentence, button words, room, is it the primary?)
CARDS = {
    "draft": ("No recording yet", "plain", "Write or edit your script, then go to Record.", "Open script", "script", False),
    "recorded": ("Recorded, not edited", "plain", "Next: pick the take you like and make the video.", "Carry on", "edit", False),
    "edited": ("Needs you", "warn", "The video is made. Look at what the check found.", "Review video", "review", True),
    "reviewed": ("Needs you", "warn", "Export the selected version for each place you post.", "Go to Edit", "edit", True),
    "ready": ("Finished", "ok", "The finished files are ready to post.", "Open in Publish", "publish", False),
}


def when(iso):
    return ("changed " + iso[:10]) if iso else ""


class Library(QWidget):
    open_project = Signal(str, str)        # the folder, the room to go to
    new_project = Signal(str)              # the name
    open_folder = Signal()
    open_sample = Signal()

    def __init__(self, services):
        super().__init__()
        self.services = services
        self.setObjectName("page")
        self.working = None                # (folder, words, room) while a job runs
        body = w.page_column()
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.addWidget(w.scroll_page(body))
        lay = body.layout()
        self.new_btn = w.button("New video", "primary", on=self.ask_name, name="new_video")
        self.folder_btn = w.button("Open a folder", on=self.open_folder.emit, name="open_folder")
        lay.addWidget(w.row((w.label("My videos", h=1), 1), self.folder_btn, self.new_btn))
        self.msg = w.Box("banner", "plain", pad=12); self.msg_text = w.label(""); self.msg.add(self.msg_text); self.msg.hide()
        lay.addWidget(self.msg)

        self.name_box = QLineEdit(); self.name_box.setPlaceholderText("For example: How we make sourdough"); self.name_box.setObjectName("new_name")
        self.name_box.returnPressed.connect(self.create)
        self.name_msg = w.label("", tone="bad", size="small"); self.name_msg.hide()
        self.name_card = w.card(w.label("Name of this video", h=3), self.name_box, self.name_msg,
                                w.row(w.button("Create it", on=self.create, name="create"),
                                      w.button("Not now", "quiet", on=lambda: self.name_card.hide(), name="not_now"), "stretch"))
        self.name_card.hide()
        lay.addWidget(self.name_card)

        self.grid_w = w.CardGrid()
        lay.addWidget(self.grid_w)
        sample_row = w.row(w.button("Open the sample", on=self.open_sample.emit, name="sample"), "stretch")
        sample_row.setVisible(sample.available(services))
        self.empty = w.card(w.label("No videos yet.", h=3),
                            w.label('Choose "New video" to write a script. Then choose "Go to Record" '
                                    'to set up your camera. You can also bring in an existing video.',
                                    tone="dim", size="small"),
                            sample_row)
        lay.addWidget(self.empty)
        self.where = w.label("", tone="dim", size="tiny"); lay.addWidget(self.where)
        lay.addStretch(1)
        self.cards = {}

    def say(self, text, kind="plain"):
        self.msg_text.setText(text); self.msg.set_style("banner", kind); self.msg.setVisible(bool(text))

    def place(self): return self.findChild(QScrollArea).verticalScrollBar().value()

    def set_place(self, value):
        """Qt scrolls to whatever takes the keyboard when the page comes up, which left the heading half hidden."""
        bar = self.findChild(QScrollArea).verticalScrollBar()
        bar.setValue(value); QTimer.singleShot(0, bar, lambda: bar.setValue(value))

    def ask_name(self):
        self.name_card.show(); self.name_msg.hide(); self.name_box.setFocus()

    def create(self):
        name = self.name_box.text().strip()
        if not name:
            self.name_msg.setText("Give the video a name first."); self.name_msg.show(); return
        self.new_project.emit(name)

    def created(self, problem=""):
        if problem: self.name_msg.setText(problem); self.name_msg.show()
        else: self.name_box.clear(); self.name_card.hide(); self.set_place(0)

    def refresh(self):
        self.cards = {}
        folder = self.services.projects_dir()
        items = store.list_projects(folder, self.services.recent())
        for s in items: self.cards[os.path.normcase(s["folder"])] = self._card(s)
        self.grid_w.fill(self.cards.values())
        self.empty.setVisible(not items); self.grid_w.setVisible(bool(items))
        self.where.setText("Your videos are kept in: %s" % w.path_words(folder))

    def _card(self, s):
        words, kind, step, btn_words, room, primary = CARDS.get(s["state"], CARDS["draft"])
        job = s.get("last_job") or {}
        unfinished = next(unfinished_captures(s["folder"]), None) is not None
        if self.working and os.path.normcase(self.working[0]) == os.path.normcase(s["folder"]):
            words, kind, step, btn_words, room, primary = self.working[1], "work", "The Studio is working on it. You can open it and watch.", "Open", self.working[2], False
        elif s["state"] == "draft" and unfinished:
            words, kind = "Unfinished recording", "warn"
            step = "Review the original in Record and check whether it can be recovered."
            btn_words, room, primary = "Review recording", "record", True
        elif s["state"] == "draft" and s.get("sound_takes") and job.get("status") != "failed":
            words, step, btn_words, room = "Sound recorded", "Make a podcast from it, or record with the camera for a video.", "Open podcast", "podcast"
        elif job.get("status") == "failed" and s["state"] in ("draft", "recorded"):
            words, kind, step = "Stopped: something went wrong", "bad", "The last try did not finish. Nothing of yours was changed. Try again in Edit."
            if job.get("kind") == "podcast": step, room = "The last try did not finish. Nothing of yours was changed. Try again in Podcast.", "podcast"
        pill = w.Pill(words, kind)
        open_btn = w.button(btn_words, "primary" if primary else None, on=lambda f=s["folder"], r=room: self.open_project.emit(f, r))
        count = s["takes"] + s.get("sound_takes", 0)
        takes = "%d take%s" % (count, "" if count == 1 else "s")
        selected = versions.label(s["kept_edit"]) if s.get("kept_edit") and s["state"] in ("edited", "reviewed", "ready") else ""
        card = w.card(w.picture_place(selected or ("Not made yet" if s["state"] in ("draft", "recorded") else "Made"), 110),
                      w.label(s["name"], h=3), w.label(", ".join(x for x in (takes, when(s["modified"])) if x), tone="dim", size="small"),
                      w.row(pill, "stretch"), w.label(step, tone="dim", size="small"), w.row(open_btn, "stretch"))
        card.pill, card.open_btn, card.summary = pill, open_btn, s
        if unfinished and room != "record":
            card.add(w.label("Unfinished recording", h=3),
                     w.button("Review recording", on=lambda: self.open_project.emit(s["folder"], "record"),
                              name="review_unfinished"))
        return card
