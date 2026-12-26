"""First run: the download, pick an AI, open the sample. SPDX-License-Identifier: GPL-3.0-or-later

DESIGN.md section b. The side bar is hidden; Back and Next walk the steps; a download bar sits on top of every
step: how much is done, about how long is left, Pause, and "it picks up where it stopped".

The tour covers setup, optional AI and starting a video.
    1  Welcome. The Studio needs its parts.          what is fetched, from where, and why. A press starts it
    2  Want a helper?                                 the Claude app, the Codex app, or No AI
    3  Make your first video.                         open the sample, when this copy has one
"""
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QProgressBar, QStackedWidget, QVBoxLayout, QWidget

from . import download, sample, widgets as w
from .ai_page import AiPage

STEPS = 3


class DownloadBar(w.Box):
    """The bar on top of every first-run step."""

    def __init__(self, downloader, fake=False):
        super().__init__("banner", "work", pad=12)
        self.dl, self.fake = downloader, fake
        self.text = w.label("", h=3)
        self.left = w.label("", tone="dim", size="small", wrap=False)
        self.btn = w.button("Get the parts", small=True, on=self.press, name="pause")
        self.bar = QProgressBar(); self.bar.setTextVisible(False); self.bar.setRange(0, 1000)
        self.note = w.label("", tone="dim", size="tiny")
        self.add(w.row((self.text, 1), self.left, self.btn), self.bar, self.note)
        self.dl.changed.connect(self.draw)
        self.draw()

    def press(self):
        if self.dl.state == download.WORKING and not self.dl.pausing: self.dl.pause()
        else: self.dl.resume()

    def draw(self):
        d, state = self.dl, self.dl.state
        total, done = d.total_bytes(), d.done_bytes()
        amount = "%s of %s" % (w.size_words(done), w.size_words(total))
        if d.unknown(): amount += ", plus %s (size not known yet)" % " and ".join(d.unknown())
        self.bar.setValue(round(1000 * done / total) if total else (1000 if d.all_here() else 0))
        self.btn.setVisible(state not in (download.DONE, download.CHECKING))
        self.set_style("banner", "ok" if state == download.DONE else "bad" if state == download.FAILED else "plain" if state == download.IDLE else "work")
        note = "Carry on while this runs. If the connection drops or you close the Studio, press the button again and it picks up where it stopped."
        if state == download.DONE:
            self.text.setText("All of the Studio's parts are here."); self.left.setText(""); self.bar.setValue(1000); note = ""
        elif state == download.CHECKING:
            self.text.setText("Checking that the Studio's parts work on this computer."); self.left.setText(""); self.bar.setValue(1000)
            note = "This can take a few minutes the first time."
        elif state == download.IDLE:
            self.text.setText(("The Studio still needs its parts: " if done else "The Studio needs its parts: ") + amount)
            self.left.setText(""); self.btn.setText("Carry on" if done else "Get the parts")
            note = "Nothing is fetched until you press the button."
        elif state == download.FAILED and d.all_here():
            self.text.setText("The Studio's parts do not work on this computer yet."); self.left.setText("")
            self.btn.setText("Check again"); note = d.check.problem
        elif state == download.PAUSED:
            self.text.setText("Paused: " + amount); self.left.setText(""); self.btn.setText("Carry on")
            note = "Nothing is being fetched now. It carries on from here when you press the button, also after the Studio was closed."
        elif state == download.FAILED:
            self.text.setText("The download stopped: " + amount); self.left.setText("What was fetched is kept."); self.btn.setText("Try again")
            note = d.problem
        elif d.pausing:
            self.text.setText("Pausing: " + amount); self.left.setText(""); self.btn.setText("Do not pause")
            if d.unpacking: note = "It pauses as soon as the part it is unpacking is done. On a slow computer that can take 15 minutes or more."
            else: note = "It pauses in a moment."
        elif d.unpacking:
            self.text.setText("Checking and unpacking the Studio's parts: " + amount)
            self.left.setText(""); self.btn.setText("Pause")
            note = "On a slow computer this can take 15 minutes or more, and the numbers may stand still meanwhile. " + note
        else:
            self.text.setText("Fetching the Studio's parts: " + amount)
            self.left.setText(w.time_left(d.seconds_left()) or "Measuring your connection"); self.btn.setText("Pause")
        if self.fake and state != download.DONE:
            note = (note + " " if note else "") + "(A stand-in for now: nothing is really being downloaded.)"
        self.note.setText(note); self.note.setVisible(bool(note))


class FirstRun(QWidget):
    finished = Signal(str)             # where to go next: "library" or "sample"
    theme_toggle = Signal()

    def __init__(self, services, downloader):
        super().__init__()
        self.services, self.dl = services, downloader
        self.setObjectName("page")
        self.i = 0
        outer = QHBoxLayout(self); outer.setContentsMargins(24, 24, 24, 24)
        mid = QWidget(); mid.setMaximumWidth(980)
        outer.addStretch(1); outer.addWidget(mid, 8); outer.addStretch(1)
        lay = QVBoxLayout(mid); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(16)

        self.count = w.label("", tone="dim", size="small", wrap=False)
        lay.addWidget(w.row((w.label("The Studio", h=3), 1), self.count,
                            w.button("Light / dark", small=True, on=self.theme_toggle.emit, name="theme"),
                            w.button("Skip the tour", "quiet", small=True, on=lambda: self.finished.emit("library"), name="skip")))
        self.dots = [QProgressBar() for _ in range(STEPS)]
        for d in self.dots: d.setProperty("thin", "true"); d.setTextVisible(False); d.setRange(0, 1)
        lay.addWidget(w.row(*[(d, 1) for d in self.dots], spacing=6))
        self.bar = DownloadBar(downloader, services.fake); lay.addWidget(self.bar)

        self.stack = QStackedWidget(); lay.addWidget(self.stack, 1)
        self.stack.addWidget(self._welcome())
        self.ai = AiPage(services, "Want a helper?")
        self.ai.carry_on.connect(lambda: self.go(1))
        self.stack.addWidget(self.ai)
        self.stack.addWidget(self._sample())

        self.back = w.button("Back", on=lambda: self.go(-1), name="back")
        self.moved = QTimer(self); self.moved.setSingleShot(True)
        self.next = w.button("Next", "primary", on=self.go_on, name="next")
        lay.addWidget(w.row(self.back, "stretch", self.next))
        self.dl.changed.connect(self._parts_changed)
        self.show_step(0)

    # ---------------------------------------------------------------- the steps
    def _welcome(self):
        self.welcome, self.size_line, self.how = w.label("", h=1), w.label(""), w.label("", tone="dim")
        self.packs, self._shown = w.Box("card", spacing=6), None
        page = w.page_column(
            self.welcome, self.size_line, self.how,
            self.packs, "stretch")
        self._fill_packs()
        return w.scroll_page(page, 980)

    def _fill_packs(self):
        need = self.services.setup.need()
        todo, unknown = need.bytes_to_fetch, need.unknown_sizes
        here = self.services.parts_here()
        self.welcome.setText("Welcome. The Studio has its parts." if here else "Welcome. The Studio needs its parts.")
        self.how.setText("Press Next to pick a helper and start a project." if here else
                         "Press the button above when you are ready. You do not have to wait: while it downloads you can pick a helper "
                         "and start a project. Recording and making the video need the parts.")
        if here:
            self.size_line.setText("Everything the Studio needs is already on this computer. Nothing to fetch.")
        elif not todo and not unknown:
            self.size_line.setText("Everything is fetched. What is left is to unpack it, which needs no internet.")
        else:
            extra = (", plus %d part%s whose size is not known yet" % (unknown, "" if unknown == 1 else "s")) if unknown else ""
            self.size_line.setText("This is the big one: %s%s. The time left is measured on your connection and shown above. You only do this once." % (w.size_words(todo), extra))
            if not need.enough_room and not self.services.setup.busy():      # while it unpacks, the room goes as planned
                self.size_line.setText(self.size_line.text() + " There is not enough room on this computer: %s is needed and %s is free."
                                       % (w.size_words(need.room_needed_bytes), w.size_words(need.free_bytes)))
        parts = self.services.setup.status()
        shown = [(p.name, p.label, p.size_bytes, p.state) for p in parts]
        if shown == self._shown: return        # progress arrives many times a second and changes none of these rows
        self._shown = shown
        self.packs.clear()
        self.packs.add(w.label("What is fetched, from where, and why", h=3))
        self.packs.add(w.label("Nothing of yours is sent. These are the Studio's own parts.", tone="dim", size="small"))
        for p in parts:
            size = w.size_words(p.size_bytes) if p.size_bytes >= 0 else "size not known yet"
            state = {"ready": ("Here", "ok"), "broken": ("Damaged", "bad"), "downloading": ("Fetching now", "work"),
                     "checking": ("Checking it", "work"), "paused": ("Paused", "plain")}.get(p.state, ("To fetch", "plain"))
            text = w.col(w.label(p.label, size="small"),
                         w.label("%s, from %s. Needed for %s." % (size, p.source, p.needed_for), tone="dim", size="tiny"), spacing=0)
            self.packs.add(w.rule(), w.row((text, 1), w.Pill(*state)))

    def _sample(self):
        self.sample_btn = w.button("Open the sample", "primary", on=lambda: self.finished.emit("sample"), name="open_sample")
        self.sample_msg = w.label("", tone="dim", size="small")
        has_sample = self.has_sample = sample.available(self.services)
        recording_help = ('This is a simulated preview. Open the Studio itself to record with your camera and microphone.'
                          if self.services.fake else
                          'In Record, choose "Check camera and microphone", select your devices, then choose "Check picture".')
        if self.services.check is not None and not any(p.name == "ffmpeg" for p in self.services.setup.status()):
            recording_help += (' Recording needs ffmpeg, which the Studio does not supply for this computer: choose its folder in '
                               'Settings, under Advanced.')
        self.sample_card = w.card(
            w.label("The sample", h=3),
            w.label("One person, one short script. It is put in My videos as \"Sample video\", so you can come back to it.", tone="dim", size="small"),
            w.row(self.sample_btn, "stretch"))
        self.sample_card.setVisible(has_sample)
        page = w.page_column(
            w.label("Make your first video.", h=1),
            w.label('In My videos, choose "New video", name it and write or paste your script. '
                    'Choose "Go to Record" to continue. You can leave the script blank to speak freely.', tone="dim"),
            self.sample_card,
            w.card(w.label("Your own video", h=3),
                   w.label(recording_help + ' You can also choose "Bring in a video" to use an existing recording.',
                           tone="dim", size="small")),
            self.sample_msg, "stretch")
        return w.scroll_page(page, 980)

    def _parts_changed(self):
        self._fill_packs()
        self.sample_msg.setText("" if self.services.parts_ready() else
                                "You can start now. The Make the video button wakes when the Studio's parts are here and work.")

    # ---------------------------------------------------------------- moving
    def go(self, by):
        self.show_step(max(0, min(STEPS - 1, self.i + by)))

    def go_on(self):
        if self.i < STEPS - 1:
            self.go(1); self.moved.start(QApplication.doubleClickInterval())
        elif not self.moved.isActive():                         # the second half of a double click on Next is not "I am done"
            self.finished.emit("library")

    def show_step(self, i):
        self.i = i
        if i == 1: self.ai.refresh()                              # before it is shown: a page that is on screen keeps its pick
        self.stack.setCurrentIndex(i)
        self.count.setText("Step %d of %d" % (i + 1, STEPS))
        for n, d in enumerate(self.dots): d.setValue(1 if n <= i else 0)
        self.back.setVisible(i > 0)
        last = i == STEPS - 1                                     # always in sight, where the page itself may have to be scrolled
        self.next.setText("Go to My videos" if last else "Next")
        # one coral button per screen: step 2's is in its panel, and the sample's comes first where there is one
        w.set_kind(self.next, "primary" if i == 0 or last and not self.has_sample else None)
        self._parts_changed()
