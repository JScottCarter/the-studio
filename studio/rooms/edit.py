"""Room 3, Edit: pick the take, pick the shapes, make the video. SPDX-License-Identifier: GPL-3.0-or-later

The take, the shapes, the picture and the pauses, "Make the video", progress, Stop, and the finished panel with what was
fixed, the check's verdict, playback, comparison and local export. From a finished version, "Cuts and captions"
(cuts_page.py) changes it by its words and "Send to another editor" (handoff.py) writes a timeline for another program.
No folder is ever opened as the sign that a job is done.
"""
import json
import os
import re

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QSpinBox, QDoubleSpinBox, QScrollArea
from studio.jobs import analysis_cache, review_fixes
from studio.jobs.adapters.broll import up_to_date
from studio.jobs.styles import CUSTOM

from studio.camera2 import lines_page
from studio.camera2.after import after
from studio.project import finished, states, versions
from . import carry, changes, music_choices as mc, not_yet, version_export, version_player
from studio.project.store import ProjectError
from studio.shell import widgets as w

from .base import SHAPE_SHORT, SHAPE_WORDS, Room, look_words, picture_styles
from .cuts_page import CutsPage
from .fixes_card import FixesCard
from .handoff import HandOffPage
from .job_view import JobView
from .look_page import LookPage, light_of, plain
from .music_page import MusicPage
from .pages import Pages
from .podcast_fields import calm
from .pictures import PicturesPage

STATUS_WORDS = {"done": "Finished", "imported": "Made with the old tools", "failed": "Did not finish",
                "cancelled": "Stopped", "interrupted": "Interrupted", "dropped": "Set aside by the editor", "running": "Working"}


def row_with(rows, text):
    """The strip's row where these words begin, or 0."""
    plain = lambda t: re.sub(r"[^\w ]", "", t.lower()).split()
    want, said = plain(text)[:6], [(word, n) for n, row in enumerate(rows) for word in plain(row)]
    for i in range(len(said) - len(want) + 1):
        if want and [word for word, _ in said[i:i + len(want)]] == want: return said[i][1]
    return 0


def verdict(video):
    """The check's verdict for one video, as (pill kind, words)."""
    check, fails, warns = video.get("check"), int(video.get("fails") or 0), int(video.get("warns") or 0)
    things = lambda n: "%d thing%s" % (n, "" if n == 1 else "s")
    if check is None: return "plain", "Not checked"
    if fails: return "bad", "The check found %s to fix" % things(fails) + (" and %s to look at" % things(warns) if warns else "")
    if warns: return "warn", "The check passed, with %s to look at" % things(warns)
    return "ok", "The check passed"


class EditRoom(Room):
    title = "Edit"

    def __init__(self, win):
        super().__init__(win)
        self.job, self.job_edit, self.job_take, self.job_options, self.job_base = None, None, None, None, None
        self.then_review = False                # "Make and review": the review's own question follows the video
        self.other = None                       # a job that is not a new video: (what to call at its end, its page)
        self.again, self.came_from, self.pauses_picked = None, None, None
        self.reading = None                     # a line that is being recorded again: see read_line_again()
        self.dropped = None                     # the version whose changes the person does not want to keep
        self.shown_edit = None
        self.stack = Pages()
        self.stack.currentChanged.connect(self._top_of_page)
        self.body.layout().addWidget(self.stack); self.body.layout().addStretch(1)
        self._build_setup(); self._build_work(); self._build_done()
        self.revision = None
        self.review_page = w.page_column()
        self.stack.addWidget(self.review_page)
        self.cuts, self.hand_off = CutsPage(self), HandOffPage(self)
        self.stack.addWidget(self.cuts); self.stack.addWidget(self.hand_off)
        self.look, self.look_project = LookPage(self.services), None
        self.look.used.connect(self._look_used); self.look.left.connect(self.show_setup)
        self.stack.addWidget(self.look)
        self.pictures, self.music = PicturesPage(self), MusicPage(self)          # laid on the finished video: docs/PICTURES_AND_MUSIC.md
        self.laying = None                      # (project, version, what came with it) while its pictures and music are put in by themselves
        self.added = {}                         # what the last pictures or music job said: {(project's folder, version): sentences}
        for page in (self.pictures, self.music):
            self.stack.addWidget(page)
            page.back.connect(lambda page=page: self.show_done(page.info_folder()))
            page.stopped.connect(self._extras_stopped)
            page.made.connect(lambda folder, page=page: self._extras_made(folder, page))
        self.stack.currentChanged.connect(self._page_changed)
        self.scroll = self.findChild(QScrollArea)
        self.scroll.viewport().installEventFilter(self); self.cuts.installEventFilter(self)
        self.stack.setCurrentWidget(self.setup)
        self._page_changed()

    def _page_changed(self, _=0):
        if self.stack.currentWidget() is not self.cuts: self.cuts.leave()
        if self.stack.currentWidget() is not self.look: self.look.leave()
        for page in (self.pictures, self.music):
            if self.stack.currentWidget() is not page: page.leaving()
        self._fit_cuts()
        QTimer.singleShot(0, self, self._fit_cuts)        # and once its own width is known

    def _fit_cuts(self):
        page = self.stack.currentWidget()
        if page in (self.cuts, self.look):              # these two fill the window
            lay = page.lay
            tall = lambda page: page.heightForWidth(self.stack.width()) if page.hasHeightForWidth() else page.sizeHint().height()
            parts = [lay.itemAt(i).widget() for i in range(lay.count())]
            page.fit(self.scroll.viewport().height() - 48 - sum(tall(x) for x in parts if x is not page.middle)
                     - lay.spacing() * (len(parts) - 1) - self.body.layout().spacing())

    def eventFilter(self, thing, event):
        if thing is self.scroll.viewport() and event.type() == QEvent.Resize: self._fit_cuts()
        if thing is getattr(self, "cuts", None) and event.type() in (QEvent.LayoutRequest, QEvent.Resize): self._fit_cuts()     # its sentence took another line, or a scroll bar its width
        return super().eventFilter(thing, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and hasattr(self, "look"):
            for page in (self.cuts, self.look): page.set_theme(getattr(self.win, "theme", "dark"))

    def _top_of_page(self, _):
        # Returning from the controls at the bottom of setup should show the new title.
        bar = self.layout().itemAt(0).widget().verticalScrollBar()
        QTimer.singleShot(0, bar, lambda: bar.setValue(0))

    # ---------------------------------------------------------------- the three states
    def _build_setup(self):
        self.take_box = w.narrow(QComboBox()); self.take_box.setObjectName("take")
        self.take_box.currentIndexChanged.connect(self._take_picked)
        self.bring = w.button("Bring in a video", on=self.bring_in_a_video, name="bring_in")
        after().changed.connect(lambda _: self.update_make() if self.project and self.isVisible() else None)
        self.line_cameras = w.button("Camera for each line", on=self.choose_cameras, name="line_cameras")
        self.no_take = w.label("There is no recording in this video yet. Bring one in to start.", tone="dim", size="small")
        take_card = w.card(w.label("Which take?", h=3),
                           w.label("Each try at recording is called a take. Pick the one you like best.", tone="dim", size="small"),
                           w.row((self.take_box, 1), self.bring), w.row(self.line_cameras, "stretch"), self.no_take)

        self.shapes = w.ChoiceGroup([("16x9", "Wide, for YouTube", "Like a TV screen"),
                                     ("9x16", "Tall, for TikTok, Reels and Shorts", "Like a phone held upright")],
                                    exclusive=False, columns=2)
        self.shapes.changed.connect(self._shapes_picked)
        shape_card = w.card(w.label("Which shape?", h=3), w.label("Pick one or both.", tone="dim", size="small"), self.shapes)

        self.voice_cleanup = QCheckBox("Clean up my voice")
        self.voice_cleanup.setObjectName("voice_cleanup")
        self.voice_cleanup.toggled.connect(self._cleanup_picked)
        self.voice_strength = QComboBox(); self.voice_strength.setObjectName("voice_strength")
        for value, words in (("auto", "Room noise: automatic"), ("light", "Room noise: light"), ("strong", "Room noise: strong")):
            self.voice_strength.addItem(words, value)
        self.voice_strength.currentIndexChanged.connect(lambda _: self._sound_picked("voice_strength", self.voice_strength.currentData()))
        self.remove_echo = QCheckBox("Take out room echo (slow)")
        self.remove_echo.setObjectName("remove_echo")
        self.remove_echo.toggled.connect(lambda on: self._sound_picked("remove_echo", on))
        self.echo_note = w.label("", tone="dim", size="small")
        self.sound_card = w.card(w.label("Sound", h=3), self.voice_cleanup,
                                 w.label("Turns down room noise and hum and evens out your voice, with the settings of your sound check, or with "
                                         "settings measured from this recording.",
                                         tone="dim", size="small"),
                                 self.voice_strength, self.remove_echo,
                                 self.echo_note)

        self.style_box = w.narrow(QComboBox()); self.style_box.setObjectName("style")
        self._fill_styles()
        self.style_box.currentIndexChanged.connect(self._style_picked)
        self.preview = w.button("Preview look", on=self.preview_look, name="preview_look")
        self.reflection = QCheckBox("Remove the tracked shirt reflection before grading")
        self.reflection.setObjectName("shirt_reflection")
        self.reflection.hide()
        self._profile_take = None
        self.beauty = QSpinBox()
        self.beauty.setRange(0, 100)
        self.beauty.setSuffix("%")
        self.beauty.setObjectName("beauty")
        self.custom = {}
        items = []
        for key, (lo, hi, default) in CUSTOM.items():
            control = QDoubleSpinBox() if key == "Exposure" else QSpinBox()
            if key == "Exposure":
                control.setRange(lo/100, hi/100)
                control.setSingleStep(.05)
            else:
                control.setRange(lo, hi)
            control.setValue(default)
            self.custom[key] = control
            items.append(w.row(w.label(key, wrap=False), control))
            control.valueChanged.connect(self._save_picture)
        self.custom_row = w.flow(*items)
        self.custom_row.hide()
        self.beauty.valueChanged.connect(self._save_picture)
        self.look_note = w.row((w.label("Uses the sliders from Preview look.", tone="dim", size="small"), 1),
                               w.button("Back to the plain style", small=True, on=self._plain_style, name="plain_style"))
        style_card = w.card(w.label("Picture style", h=3),
                            w.label("Beauty strength softens skin texture and reduces shine. "
                                    "Choose None for the original picture.", tone="dim", size="small"),
                            w.row((self.style_box, 1), self.preview), self.look_note,
                            w.row(w.label("Beauty strength"), self.beauty, "stretch"), self.custom_row,
                            self.reflection)

        self.pauses = w.Seg([("keep", "Keep all"), ("tidy", "Tidy long ones"), ("tighter", "Tighter")], "tidy")
        for b in self.pauses.buttons.values(): b.setAccessibleName("Pauses: " + b.text())
        self.pauses.changed.connect(lambda v: self.project and self.project.set_option("pauses", v))
        self.one_size = w.Seg([("one", "Stays the same"), ("changes", "Closer at some cuts")], "one")
        self.one_size.setObjectName("one_size")
        for b in self.one_size.buttons.values(): b.setAccessibleName("Picture size: " + b.text())
        self.one_size.changed.connect(lambda v: self.project and self.project.set_option("one_size", v == "one"))
        self.fix = QCheckBox("Find and fix faults")
        self.fix.setObjectName("fix")
        self.fix.toggled.connect(lambda v: self.project and self.project.set_option("fix", v))
        self.keep_changes = QCheckBox("")
        self.keep_changes.setObjectName("keep_changes")
        self.keep_changes.clicked.connect(self._keep_picked)
        self.kept_list = w.label("", tone="dim", size="small")          # a check box does not wrap
        self.review_note = w.label("", tone="dim", size="small")
        cut_card = w.card(w.label("Cuts", h=3),
                          w.setrow("Pauses", "Tidy shortens only the long silences. Tighter leaves less room between sentences.", self.pauses),
                          w.setrow("Picture size", "Where a pause is cut out and you moved, the picture jumps a little. A closer picture hides that, "
                                   "but it looks like zooming in and out.", self.one_size),
                          self.fix,
                          w.label("Looks for jumps, dead air, dark or black pictures and sound that is off, repairs what it can, and lists "
                                  "the rest for you. It never cuts a word.", tone="dim", size="small"),
                          self.keep_changes, self.kept_list, self.review_note)

        self.make = w.button("Make the video", "primary", on=self.make_the_video, name="make")
        self.make_and_review = w.button("Make and review", on=self.make_then_review, name="make_and_review")
        self.make_and_review.setToolTip("Makes the video, then asks before anything is sent to your AI")
        self.make_msg = w.label("", tone="dim", size="small")
        self.last_card = w.Box("card"); self.versions = w.Box("card")
        extras = w.card(w.label("Pictures and music", h=3),
                        w.label("Pictures over your talk, from your own files or from free libraries, and your own music under it. Make the video "
                                "first, then press Pictures or Music.", tone="dim", size="small"))
        self.setup = w.page_column(
            w.label("Edit", h=1),
            w.label("The Studio cuts off the start and the end, takes out a line you broke off and started again, evens out the "
                    "sound and adds captions. Lines you said twice are listed for you. No AI is needed for this.", tone="dim"),
            self.last_card, take_card, shape_card, self.sound_card, cut_card, style_card,
            w.row((self.make_msg, 1), self.make_and_review, self.make), self.versions, extras)
        self.stack.addWidget(self.setup)

    def _build_work(self):
        self.view = JobView("Making your video")
        self.view.ended.connect(self._job_ended)
        self.view.try_again.connect(lambda: self.again() if self.again else self.make_the_video())
        self.view.back.connect(self._back_from_job)
        self.view.setMaximumWidth(640)
        self.stack.addWidget(self.view)

    def _build_done(self):
        self.done_title = w.label("", h=1)
        self.done_banner = w.banner("ok", self.done_title)
        self.done_note = w.label("", tone="dim", size="small")
        self.added_words = w.label("")
        self.added_card = w.banner("plain", self.added_words)
        self.carried_words = w.label("")
        self.carried_btn = w.button("Use the video without them", on=self._with_or_without, name="carried")
        self.carried_card = w.banner("plain", self.carried_words, w.flow(self.carried_btn))
        self.fixes = FixesCard(self.play_moment)
        self.done_cards = w.col(spacing=16)
        self.check_over = w.button("Review", "primary", on=lambda: self.win.go("review"), name="check_over")
        self.to_cuts = w.button("Cuts and captions", on=lambda: self.show_cuts(self.shown_edit), name="to_cuts")
        self.to_pictures = w.button("Pictures", on=lambda: self.show_extras(self.pictures), name="to_pictures")
        self.to_music = w.button("Music", on=lambda: self.show_extras(self.music), name="to_music")
        self.to_hand_off = w.button("Send to another editor", on=lambda: self.show_hand_off(self.shown_edit), name="to_hand_off")
        self.done = w.page_column(
            self.done_banner, self.done_note, self.carried_card, self.added_card, self.fixes, self.done_cards,
            w.flow(self.check_over, self.to_cuts, self.to_pictures, self.to_music, self.to_hand_off, w.button("Skip to Publish", on=lambda: self.win.go("publish"), name="to_publish"),
                   w.button("Other versions and settings", on=lambda: self.show_setup(), name="change")),
            "stretch")
        self.done.setMaximumWidth(940)
        self.stack.addWidget(self.done)
        self.shape_rows = {}

    # ---------------------------------------------------------------- filling the set-up page
    def refresh(self):
        if self.project is None: return
        if self.view.running(): self.stack.setCurrentWidget(self.view); return
        if self.view.status == "failed" and self.stack.currentWidget() is self.view: return      # why it failed stays until Back or a new try
        for page in (self.pictures, self.music):          # its job may have a question
            if page.running(): self.stack.setCurrentWidget(page); return
        if self.reading and self._line_was_read(): return
        page = self.stack.currentWidget()
        if page is self.look and self.look_project is self.project: return
        if page is self.cuts and self.cuts.owner is self.project and self.project.edit(self.cuts.folder or ""):
            self.cuts.open(self.cuts.folder, make=self.cuts.starts); return      # a video asked for on another page still comes
        if page in (self.pictures, self.music) and page.project is self.project and self.project.edit(page.info_folder() or ""):
            self.update_extras(); return
        if page is self.hand_off and self.shown_project is self.project and self.project.edit(self.hand_off.folder or ""):
            self.hand_off.update_page(); return
        if (self.stack.currentWidget() is self.done and self.shown_edit
                and self.project is self.shown_project and self.project.edit(self.shown_edit)):
            self.show_done(self.shown_edit)
            return
        self.show_setup()

    def copies(self): return super().copies() + self.pictures.copies() + self.music.copies()

    def update_extras(self):
        """What can be pressed on the Pictures or the Music page changes when a job ends elsewhere."""
        page = self.stack.currentWidget()
        if page in (self.pictures, self.music): page.refresh()

    def show_setup(self):
        p = self.project
        after().visit(p, self.services)
        if p is None: return
        self.revision = None
        p.refresh()
        self.take_box.blockSignals(True); self.take_box.clear()
        for t in p.usable_takes():
            warning = "Unverified - " if t.get("unverified") else ""
            self.take_box.addItem(warning + os.path.basename(t["file"]), t["file"])
        chosen = p.chosen_take()
        if chosen: self.take_box.setCurrentIndex(max(0, self.take_box.findData(chosen)))
        self.take_box.blockSignals(False)
        has_take = self.take_box.count() > 0
        self.take_box.setVisible(has_take); self.no_take.setVisible(not has_take)
        opts = p.data.get("options") or {}
        self.shapes.set(opts.get("shapes") or ["16x9", "9x16"])
        self.voice_cleanup.blockSignals(True)
        self.voice_cleanup.setChecked(opts.get("voice_cleanup", True))
        self.voice_cleanup.blockSignals(False)
        self.pauses.set(opts.get("pauses") if opts.get("pauses") in changes.PAUSES else "tidy")
        self.one_size.set("changes" if opts.get("one_size") is False else "one")
        self.fix.blockSignals(True)
        # On for a new video. One that already has versions goes on as it was made, until the person says otherwise.
        self.fix.setChecked(bool(opts.get("fix", not p.edits())))
        self.fix.blockSignals(False)
        self._show_kept_changes()
        for box in (self.voice_strength, self.remove_echo): box.blockSignals(True)
        self.voice_strength.setCurrentIndex(max(0, self.voice_strength.findData(opts.get("voice_strength") or "auto")))
        self.remove_echo.setChecked(bool(opts.get("remove_echo")))
        for box in (self.voice_strength, self.remove_echo): box.blockSignals(False)
        self._sound_choices()
        self.style_box.blockSignals(True)
        self._fill_styles(opts.get("look") or "none")
        self.style_box.blockSignals(False)
        self.beauty.blockSignals(True)
        self.beauty.setValue(opts.get("beauty", 0))
        self.beauty.blockSignals(False)
        for key, control in self.custom.items():
            value = (opts.get("custom") or {}).get(key, CUSTOM[key][2])
            control.blockSignals(True)
            control.setValue(value/100 if key == "Exposure" else value)
            control.blockSignals(False)
        self._show_picture()
        self._last_and_versions()
        self.update_make()
        self.stack.setCurrentWidget(self.setup)

    def preparing(self):
        """How far this take's second camera is, or None when there is nothing to wait for."""
        take = self.take_box.currentData()
        return after().state(self.project.path(take)) if self.project and take else None

    def update_make(self):
        """The button wakes when there is a take, a shape, the Studio's parts, and no other job."""
        why = ""
        if self.take_box.count() == 0: why = "Bring in a video first."
        elif not self.shapes.values(): why = "Pick at least one shape."
        elif not self.services.parts_ready(): why = self.services.parts_sentence()
        elif any(room._work is not None for room in self.win.rooms.values()): why = "Wait for the recording to finish copying."
        elif self.services.job_busy(): why = "The Studio is busy with another job. Wait for it, or stop it first."
        elif self.preparing() is not None: why = "Camera 2 of this take is being prepared, %d%%. Wait for it." % self.preparing()
        else: why = self.services.style_problem(self.style_box.currentData())
        self.preview.setEnabled(bool(self.take_box.count()) and not self.services.fake
                                and not self.services.job_busy()
                                and not any(room._work is not None for room in self.win.rooms.values()))
        take = self.take_box.currentData()
        path = self.project.path(take) if self.project and take else None
        if path != self._profile_take:
            self._profile_take = path
            calibrated = bool(path and not self.services.fake and os.path.isfile(str(path) + ".studio.json"))
            if calibrated:
                from studio.jobs.take_profile import profile
                calibrated = bool(profile(path))
            self.reflection.setVisible(calibrated)
            self.reflection.setChecked(calibrated)
        self.reflection.setEnabled(self.style_box.currentData() != "none")
        self.line_cameras.setVisible(bool(path) and lines_page.take_notes(path) is not None)
        self.line_cameras.setEnabled(not self.services.job_busy())
        self.sound_card.setVisible(bool(take) and self._source(take) != "outside")
        self._sound_choices()
        self.make.setEnabled(not why); self.make_and_review.setEnabled(not why)
        self.make_and_review.setVisible(self.services.providers.ai_on())
        self.make_msg.setText(why)
        if self.stack.currentWidget() is self.cuts: self.cuts.update_make()
        elif self.stack.currentWidget() is self.hand_off: self.hand_off.update_page()

    def choose_cameras(self):
        """Which camera shows each line of this take. It counts for the next video that is made."""
        take = self.take_box.currentData()
        if not take: return
        try:
            changed = lines_page.choose_lines(self, self.project.path(take), (self.services.setup.tools() or {}).get("ffmpeg"))
        except OSError as exc:
            self.win.say("Your choices were not saved. %s" % exc, "bad")
            return
        if changed: self.win.say("Saved. Make the video again to see it.", "ok")

    def _kept_changes(self):
        """What the person changed by hand in the version they are on, when it was made from the recording picked here, and every
        cut they chose for that recording, made into a video or not."""
        p = self.project
        kept, take = p.kept() if p else None, self.take_box.currentData()
        if not take: return {}
        found = changes.carried(changes.in_force(p, kept)) if kept and changes.take_of(p, kept) == take else {}
        read_again = [changes.pickup(x)[0] for x in found.get("pickups", [])]
        found["cuts"] = [c for c in changes.wanted_cuts(p, take, kept) if not any(changes.overlaps(changes.span(c), s) for s in read_again)]
        found.update({k: v for k, v in changes.with_captions(p, {"take": take, "caption_words": found.get("caption_words")}, kept).items() if k != "take"})
        return {k: v for k, v in found.items() if v}

    def _show_kept_changes(self):
        found = self._kept_changes()
        # A finished voice track fits one set of cuts. Settings here can move them.
        found.pop("voice", None)
        self.keep_changes.setVisible(bool(found))
        name = versions.label(self.project.data.get("kept_edit"))
        kept = self.project.kept()
        same = kept and changes.take_of(self.project, kept) == self.take_box.currentData()
        self.keep_changes.setText("Keep my changes from " + name if same else "Keep what I chose for this recording")
        self.keep_changes.setChecked(bool(found) and self.dropped != (self.project.data.get("kept_edit") or "none yet"))
        self.kept_list.setText((lambda s: s[:1].upper() + s[1:])(changes.said(found)) + "."); self.kept_list.setVisible(bool(found))
        self.review_note.setVisible(bool(same) and os.path.isfile(self.project.path(kept["folder"] + "/review_fixes.json")))
        self.review_note.setText("Caption fixes you picked in Review stay. Its other fixes for %s stay only when the pauses, the cuts and the fixing stay the same." % name)

    def _keep_picked(self, on):
        self.dropped = None if on else self.project.data.get("kept_edit") or "none yet"

    def _last_and_versions(self):
        p = self.project
        self.last_card.clear(); self.versions.clear()
        kept = p.kept()
        self.last_card.setVisible(bool(kept))
        if kept:
            self.last_card.add(w.row((w.col(w.label(versions.label(kept["folder"]) + " · selected for review", h=3),
                                            w.label("Watch, compare or export this version.", tone="dim", size="small"), spacing=2), 1),
                                     w.button("Open " + versions.label(kept["folder"]), on=lambda: self.show_done(kept["folder"]), name="see_last")))
        edits = [e for e in p.edits() if e.get("folder") != (kept or {}).get("folder")]
        self.versions.setVisible(bool(edits))
        if edits:
            self.versions.add(w.label("Other versions", h=3))
            for e in reversed(edits):
                words = STATUS_WORDS.get(e.get("status"), e.get("status") or "")
                shapes = ", ".join(SHAPE_SHORT.get(s, s) for s in (e.get("videos") or {}))
                line = w.label("%s: %s%s" % (versions.label(e["folder"]), words, (" (%s)" % shapes) if shapes else ""), size="small")
                if e.get("status") in states.KEEPABLE and e.get("videos"):
                    self.versions.add(w.row((line, 1), w.button("Select for review", small=True, on=lambda f=e["folder"]: self.use_version(f), name="use_" + e["folder"])))
                else:
                    self.versions.add(line)

    def use_version(self, folder):
        if self.services.job_busy() or self.win.job_room is not None:
            self.win.say("Wait until the current job finishes before switching versions.", "warn")
            return
        try: self.project.keep(folder)
        except ProjectError as e: self.win.say(str(e), "bad"); return
        self.win.project_changed()
        self.show_done(folder)

    def _take_picked(self, _i):
        if self.project is not None and self.take_box.currentData(): self.project.choose_take(self.take_box.currentData())
        # Sliders that were only fitted belong to the other recording. The ones set by hand stay.
        if self.project is not None and not self._option("look_changed"): self._forget_sliders()
        if self.project is not None: self._show_kept_changes()
        self.update_make()

    def _source(self, take):
        """"teleprompter" for a recording made here, "outside" for a video brought in: its sound is left alone."""
        selected = next((t for t in self.project.takes() if t["file"] == take), {})
        return selected.get("source") or self.project.data.get("source") or "outside"

    def _cleanup_picked(self, on):
        self._sound_choices()
        self._sound_picked("voice_cleanup", on)

    def _sound_choices(self):
        """What can be chosen now. Echo needs a part that a video can do without, so it may not be here."""
        on, here = self.voice_cleanup.isChecked(), not self.services.extras_missing()
        self.voice_strength.setEnabled(on); self.remove_echo.setEnabled(on and here)
        self.echo_note.setText("Only for a room that echoes: it can dull a voice that has no echo. It can take longer than the recording lasts."
                               if here else "Taking out echo needs the voice cleaner. " + self.services.extras_place())

    def _sound_picked(self, name, value):
        if self.project is not None: self.project.set_option(name, value)

    def _shapes_picked(self, _v):
        if self.project is not None and self.shapes.values(): self.project.set_option("shapes", self.shapes.values())
        self.update_make()

    def _show_picture(self):
        sliders = bool(self._option("look_settings"))
        self.look_note.setVisible(sliders)
        self.custom_row.setVisible(self.style_box.currentData() == "style:custom" and not sliders)
        self.beauty.setEnabled(self.style_box.currentData() != "none")

    def _custom_values(self):
        return {k: round(c.value()*100) if k == "Exposure" else c.value() for k, c in self.custom.items()}

    def _save_picture(self, value):
        if self.project is not None:
            if self.sender() is self.beauty:
                self.project.set_option("beauty", self.beauty.value())
            else:
                self.project.set_option("custom", self._custom_values())

    def _option(self, name):
        return (self.project.data.get("options") or {}).get(name) if self.project else None

    def _fill_styles(self, look="none"):
        self.style_box.blockSignals(True); self.style_box.clear()
        for value, words in picture_styles(): self.style_box.addItem(words, value)
        # one of the person's own that was deleted: its sliders are still in this video
        # or renamed or deleted from another video: then Make says so
        if self.style_box.findData(look) < 0 and (self._option("look_settings") or look.startswith("saved:")): self.style_box.addItem(look_words(look), look)
        self.style_box.setCurrentIndex(max(0, self.style_box.findData(look)))
        self.style_box.blockSignals(False)

    def _forget_sliders(self):
        if self._option("look_settings"): self.project.set_option("look_settings", None)
        if self._option("look_light") is not None: self.project.set_option("look_light", None)
        if self._option("look_changed"): self.project.set_option("look_changed", False)
        self._show_picture()

    def _plain_style(self):
        self._forget_sliders()
        self._fill_styles(self.style_box.currentData()); self._style_picked(0)

    def preview_look(self):
        take = self.take_box.currentData()
        if not self.project or not take or self.services.job_busy(): return
        path = self.project.path(take)
        choice = {"look": self.style_box.currentData() or "none", "look_settings": self._option("look_settings"), "look_light": self._option("look_light"),
                  "look_changed": bool(self._option("look_changed")), "beauty": self.beauty.value(), "custom": self._custom_values()}
        self.look_project = self.project
        self.look.set_theme(getattr(self.win, "theme", "dark"))
        self.stack.setCurrentWidget(self.look)
        self.look.open_take(path, choice, fix=self._without_reflection(path))

    def _without_reflection(self, path):
        """What takes the tracked shirt reflection out of a frame, when that is on, or None."""
        if self.reflection.isHidden() or not self.reflection.isChecked(): return None
        from studio.jobs import reflection
        from studio.jobs.take_profile import profile
        track = (profile(path) or {}).get("track") or []
        return lambda i, image: reflection.apply(image, track[i]) if i < len(track) else None

    def _look_used(self, choice):
        if self.project is self.look_project:
            for name in ("look", "look_settings", "look_light", "look_changed", "beauty"): self.project.set_option(name, choice[name])
        self.show_setup()

    def _style_picked(self, _i):
        if self.project is not None:
            self.project.set_option("look", self.style_box.currentData() or "none")
            self._forget_sliders()
        self._show_picture()
        self.reflection.setEnabled(self.style_box.currentData() != "none")
        self.update_make()

    # ---------------------------------------------------------------- changes from a saved review
    def show_review(self, review):
        self.revision, self.fix_boxes = review, {}
        layout = self.review_page.layout()
        w.clear_layout(layout)
        layout.addWidget(w.label("Choose fixes from " + versions.label(review.folder), h=1))
        look = look_words(review.params["look"])
        layout.addWidget(w.label(f"{os.path.basename(review.params['take'])}  ·  {look}", h=3))
        layout.addWidget(w.label("Leave any decision unchanged or pick one option. The original recording, "
                                 "reviewed version stay as they are. No AI is contacted.", tone="dim"))
        self.fix_menus = []
        for decision in review.decisions:
            if not decision.options:
                continue
            index = decision.options[0]
            choice = review.choices[index]
            if len(decision.options) > 1 or choice.join:
                layout.addWidget(self._alternatives(review, decision))
                continue
            box = QCheckBox(choice.title)
            box.setObjectName(f"review_fix_{index}")
            box.toggled.connect(self._selection_changed)
            self.fix_boxes[index] = box
            layout.addWidget(w.card(box, *self._what_changes(choice)))
        self.revision_msg = w.label("", tone="dim", size="small")
        self.make_revision = w.button("Make the video", "primary", on=self._make_revision, name="make_revision")
        layout.addWidget(w.row(w.button("Back to Review", on=lambda: self.win.go("review"), name="back_to_review"),
                               (self.revision_msg, 1), self.make_revision))
        layout.addStretch(1)
        self._selection_changed()
        self.stack.setCurrentWidget(self.review_page)
        self.findChild(QScrollArea).verticalScrollBar().setValue(0)

    @staticmethod
    def _what_changes(choice):
        """Before and after side by side for any choice that has them, and its explanation."""
        after = getattr(choice, "after", "") or ""
        about = choice.detail
        if choice.before and not after: after, about = choice.detail, ""       # a new line break: its detail is the new text
        out = []
        if choice.before or after:
            out.append(w.row((w.col(w.label("Current", size="small", tone="dim"), w.label(choice.before or "Nothing")), 1),
                             (w.col(w.label("Proposed", size="small", tone="dim"), w.label(after)), 1)))
        if about: out.append(w.label(about, tone="dim"))
        return out

    def _alternatives(self, review, decision):
        from .review_preview import compare
        menu = calm(QComboBox())
        menu.setObjectName(f"review_options_{decision.rows[0]}")
        menu.addItem("Leave unchanged", None)
        for i in decision.options:
            menu.addItem(review.choices[i].title, i)
        self.fix_menus.append(menu)
        first = review.choices[decision.options[0]]
        note = w.label(decision.detail, tone="dim", size="small")
        controls = w.row((w.label(decision.title, h=3), 1), menu)
        card = w.card(controls, note)
        current, proposed = w.label(), w.label()
        def option():
            key = menu.currentData()
            return review.choices[key] if key is not None else first

        if first.join:
            controls.layout().addWidget(w.button("Preview alternatives", name=f"preview_join_{decision.rows[0]}",
                                                 on=lambda: compare(review, self.services, self, option().join)))
        else:
            card.add(w.row((w.col(w.label("Current", size="small", tone="dim"), current), 1),
                           (w.col(w.label("Proposed", size="small", tone="dim"), proposed), 1)))

        def changed():
            choice = option()
            if first.join:
                note.setText(decision.detail if menu.currentData() is None else
                             f"Current · {first.join.original.name}. {choice.detail}")
            else:
                current.setText(choice.before)
                proposed.setText((getattr(choice, "after", "") or choice.detail) if menu.currentData() is not None else "Leave unchanged")
        changed()
        menu.currentIndexChanged.connect(changed)
        menu.currentIndexChanged.connect(self._selection_changed)
        return card

    def _selection_changed(self):
        self.make_revision.setEnabled(False)
        if self.revision is None: return
        ids = [i for i, box in self.fix_boxes.items() if box.isChecked()]
        ids.extend(menu.currentData() for menu in self.fix_menus if menu.currentData() is not None)
        try:
            params = self.revision.request(ids, self.project.next_edit_folder())
        except ValueError as e:
            self.revision_msg.setText(str(e))
            return
        self.make_revision.setEnabled(True)
        version = self.project.edit(self.revision.folder)
        has = [changes.span(c) for c in changes.carried(changes.in_force(self.project, version)).get("cuts", [])]
        wait = changes.outside(changes.remembered(self.project, changes.take_of(self.project, version))[0], has)
        self.revision_msg.setText(f"{len(ids)} selected" + (". This version changes only these. %s you chose in Cuts and captions %s for the next Make the video."
                                  % (("A cut", "waits") if len(wait) == 1 else ("%d cuts" % len(wait), "wait")) if wait else ""))
        self.make_revision.setText("Make " + versions.label(params["out"]))
        return params

    def _make_revision(self):
        params = self._selection_changed()
        if not params: return
        if self.services.job_busy() or not self.services.parts_ready() or any(r._work is not None for r in self.win.rooms.values()):
            self.win.say("Wait for Studio to finish its current task.", "warn")
            return
        if self.project.data.get("kept_edit") != self.revision.folder:
            self.win.say(review_fixes.STALE, "warn")
            return
        try:
            review_fixes.resolve(self.project.folder, params)
        except review_fixes.INVALID:
            self.win.say(review_fixes.STALE, "warn")
            self.stack.setCurrentWidget(self.review_page)
            return
        self.stack.setCurrentWidget(self.review_page)
        self._goes_with(self.review_page, self._make_revision)
        self._start_video(params, self.revision_msg)

    # ---------------------------------------------------------------- the job
    def make_then_review(self):
        self.make_the_video(review=True)

    def make_the_video(self, review=False):
        p = self.project
        if p is None: return
        self.update_make()
        if not self.make.isEnabled():
            self.stack.setCurrentWidget(self.setup); return
        take, shapes, look = self.take_box.currentData(), self.shapes.values(), self.style_box.currentData() or "none"
        out = p.next_edit_folder()
        params = {"take": take, "out": out, "shapes": shapes, "look": look,
                  "source": self._source(take),
                  "noisy_room": bool((p.data.get("options") or {}).get("noisy_room")),
                  "pauses": self.pauses.value(), "one_size": self.one_size.value() == "one", "fix": self.fix.isChecked()}
        if self.keep_changes.isChecked():
            kept = self._kept_changes(); kept.pop("voice", None)
            params.update(kept)
        params.setdefault("caption_fixes", [])                 # named, so that "none" is an answer too
        if params["source"] != "outside":
            params["voice_cleanup"] = self.voice_cleanup.isChecked()
            if params["voice_cleanup"]:
                params["voice_strength"], params["remove_echo"] = self.voice_strength.currentData(), self.remove_echo.isChecked() and self.remove_echo.isEnabled()
        if look != "none":
            params["beauty"] = self.beauty.value()
        if look == "style:custom":
            params["custom"] = self._custom_values()
        params["look_version"] = 2                              # drawn without Blender; versions from before go on as they were
        settings = self._option("look_settings")
        light = self._option("look_light") if settings else None
        if look.startswith("saved:") and not settings:
            try: settings = plain(look)
            except ValueError as e: self.make_msg.setText(str(e) + " Pick another picture style."); return
        if settings and look != "none":                         # every slider: they win over the name
            params["look_settings"], params["look_light"] = dict(settings), light_of(look) if light is None else light
        if not self.reflection.isHidden():
            params["reflection"] = self.reflection.isChecked() and look != "none"
        # Written down now: "on for a new video" must not turn into "off" once this one has a version.
        p.data.setdefault("options", {}).update(pauses=params["pauses"], one_size=params["one_size"], fix=params["fix"])
        self._goes_with(self.setup, lambda: self.make_the_video(review), review)
        self._start_video(params, self.make_msg, dropped=bool(self._kept_changes()) and not self.keep_changes.isChecked())

    def make_changes(self, page):
        """The changes collected on the Cuts and captions page, as one new version. The old one stays."""
        p, version = self.project, self.project.edit(page.folder)
        params = page.draft.params(version, page.take, self._source(page.take), p.next_edit_folder())
        params = changes.with_captions(p, params, version, page.draft.of("caption"))
        self._goes_with(page, page.make_it)
        if page.draft.pauses != page.draft.base_pauses: self.pauses_picked = page.draft.pauses
        self._start_video(params, page.msg)

    def chosen_since(self, p, kept):
        """In words: what was chosen on this page since that version was made. "Mend these" would leave it out. What a review
        changed in the version is no choice made here."""
        was, take = kept.get("options") or {}, changes.take_of(p, kept)
        now, selection = dict(p.data.get("options") or {}), was.get("review_selection")
        source = p.edit(str((selection if isinstance(selection, dict) else {}).get("round") or "").split("/")[0]) or {}
        if now.get("remove_echo") and self.services.extras_missing(): now["remove_echo"] = False         # it cannot be in the next one either
        before = source.get("options") if isinstance(source.get("options"), dict) else was
        usual = {"pauses": "tidy", "look": "none", "voice_strength": "auto"}
        get = lambda options, key: options.get(key) or usual.get(key)

        def differs(*keys):
            return any(key in now and get(now, key) != get(was, key) and get(was, key) == get(before, key) for key in keys)
        out, look = [], now.get("look") or "none"
        if p.chosen_take() and take != p.chosen_take(): out.append("another recording")
        if differs("one_size"): out.append("the picture stays the same size" if now["one_size"] else "the picture comes closer at some cuts")
        if differs("pauses"): out.append("other pauses")
        if differs("look") or look != "none" and differs("beauty") or look == "style:custom" and differs("custom") or \
                not look.startswith("saved:") and differs("look_settings", "look_light"): out.append("another picture style")
        if p.data.get("source") != "outside" and (differs("voice_cleanup") or now.get("voice_cleanup") and differs("voice_strength", "remove_echo")):
            out.append("another voice clean-up")
        if "shapes" in now and sorted(now["shapes"]) != sorted(was.get("shapes") or kept.get("videos") or []): out.append("other video shapes")
        has = changes.union(changes.cuts_of(p, kept))
        if take and [changes.words(*c) for c in has] != changes.wanted_cuts(p, take, kept): out.append("other cuts")
        return out

    def make_as_chosen(self):
        """From Review: a new video with what is chosen here now, and "Find and fix faults" on."""
        if self.services.job_busy() or not self.services.parts_ready() or self.win.job_room is not None:
            self.win.say("Wait for Studio to finish its current task.", "warn")
            return
        self.win.go("edit")
        self.show_setup(); self.stack.setCurrentWidget(self.setup)
        self.fix.setChecked(True)
        self.make_the_video()

    def _mending(self, p, kept):
        """The params that make that version once more with "Find and fix faults" on, or None when its own cannot be read."""
        try:
            with open(p.path("jobs/%s/job.json" % kept["job"]), encoding="utf-8-sig") as f: params = dict(json.load(f)["params"])
            read_again = [changes.pickup(x)[0] for x in params.get("pickups") or [] if changes.pickup(x)]
        except (OSError, ValueError, KeyError, TypeError): return None
        params.pop("review_selection", None)
        params["cuts"] = [c for c in changes.wanted_cuts(p, params.get("take"), kept) if not any(changes.overlaps(changes.span(c), s) for s in read_again)]
        return dict(changes.with_captions(p, params, kept), out=p.next_edit_folder(), fix=True)

    def ways_on(self, p, kept):
        """For Review -> (whether mend() can still make that version once more; of a new video with what is chosen here now, whether
        it keeps the cuts with what a review changed, and whether its words are listened to again; what still waits on the Cuts and
        captions page, in words)."""
        params, options = self._mending(p, kept), p.data.get("options") or {}
        holds = params is not None and analysis_cache.plan_holds(p.folder, params)
        new = dict(params or {}, **{k: options[k] for k in ("pauses", "one_size", "noisy_room") if k in options})
        if self.dropped == kept["folder"]: new = {k: v for k, v in new.items() if k not in changes.CARRIED}
        return holds, analysis_cache.plan_holds(p.folder, new), analysis_cache.heard_again(p.folder, new), changes.waiting(p, kept)

    def mend(self):
        """The version kept now, made once more with "Find and fix faults" on. All that was chosen for it stays."""
        p = self.project; kept = p.kept() if p else None
        if not kept or not kept.get("job"): return
        if self.services.job_busy() or not self.services.parts_ready() or self.win.job_room is not None:
            self.win.say("Wait for Studio to finish its current task.", "warn")
            return
        params = self._mending(p, kept)
        if params is None:
            self.win.say("The settings of this version are not on this computer. Make the video again in Edit.", "warn")
            return
        if not analysis_cache.plan_holds(p.folder, params):
            self.win.say("Something changed since this version was made, so what you chose in it cannot be carried over. Make the video again in Edit.", "warn")
            return
        self.win.go("edit")
        self._goes_with(self.setup, self.mend)
        self._start_video(params, self.make_msg)

    def _goes_with(self, page, again, review=False, other=None):
        """What belongs to the next job: the page it came from, how to try again, and what follows."""
        self.came_from, self.again, self.then_review, self.other = page, again, review, other
        self.pauses_picked = None                                # on the Cuts and captions page, for this version

    def _start_video(self, params, message, dropped=False):
        p = self.project
        source = p.edit(p.data.get("kept_edit") or "") if "review_selection" in params else None
        take, out, shapes, look = (params[k] for k in ("take", "out", "shapes", "look"))
        selected = next((t for t in p.usable_takes() if t["file"] == take), None)
        if not selected:
            message.setText("This recording is no longer available.")
            return
        if selected.get("unverified"):
            from PySide6.QtWidgets import QMessageBox
            warnings = " ".join(selected.get("capture_warnings") or [])
            if QMessageBox.question(
                    self, "Make a video from an unverified take?",
                    f"{warnings}\nThe finished video may still have missing or out-of-sync sound. "
                    "Editing is not guaranteed to correct this. Continue with this unverified copy?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        try:
            job = self.services.start_job("make_video", params, p.folder)
        except Exception as e:                       # the runner's Busy: one job at a time, not queued
            message.setText("Could not start this job. %s" % e)
            return
        self.job, self.job_edit, self.job_take = job, out, take
        self.job_base = self.cuts.folder if self.came_from is self.cuts else p.data.get("kept_edit")          # the version this one is made from
        self.job_decided = {"source": source, "dropped": dropped}
        self.job_options = {"shapes": list(shapes), "look": look}
        self.job_options.update({k: params[k] for k in ("beauty", "custom", "look_version", "look_settings", "look_light", "review_selection", "noisy_room", "voice_cleanup", "voice_strength", "remove_echo", *changes.CARRIED, "pauses", "one_size", "fix") if k in params})
        if "reflection" in params:
            self.job_options["reflection"] = params["reflection"]
        p.record_job(job.id, "make_video", "running")
        self.view.title.setText("Making " + versions.label(out))
        self.view.watch(job)
        self.stack.setCurrentWidget(self.view)
        self.win.job_started(self, job)

    def start_job_page(self, kind, params, message, *, title, ended, page):
        """A job that makes something from a version but no new version. `ended(status, reason, result)` fills its own page."""
        try:
            job = self.services.start_job(kind, params, self.project.folder)
        except Exception as e:
            message.setText("Could not start this job. %s" % e)
            return
        self.job, self.job_kind = job, kind
        self._goes_with(page, page.start, other=(ended, page))
        self.project.record_job(job.id, kind, "running")
        self.view.title.setText(title)
        self.view.watch(job)
        self.stack.setCurrentWidget(self.view)
        self.win.job_started(self, job)

    def _back_from_job(self):
        page = self.came_from
        if page is self.cuts and self.cuts.draft: self.cuts.open(self.cuts.folder)
        elif page is self.hand_off: self.hand_off.update_page()
        elif page is None or page is self.setup or (page is self.review_page and not self.revision): self.show_setup(); return
        self.stack.setCurrentWidget(page)

    def _other_ended(self, status, reason, result):
        ended, page = self.other
        self.project.record_job(self.job.id, self.job_kind, status)
        away = self.win.view != "edit"
        self.win.job_ended(self, self.job, status)
        ended(status, reason, result)
        if status == "done": self.stack.setCurrentWidget(page)
        if away and status != "cancelled":               # the window's own line speaks of a new video
            self.win.say("The files for the other editor are ready. Open Edit to see them." if status == "done"
                         else "Making the files did not work. Open Edit to see why.", "ok" if status == "done" else "bad")

    def _job_ended(self, status, reason, result):
        p, job = self.project, self.job
        if p is None or job is None: return
        if self.other: self._other_ended(status, reason, result); return
        folder, before = (result or {}).get("edit") or self.job_edit, self.job_base
        unsaved = carried = None
        if status == "done" and self.pauses_picked:          # the newest choice, so the next new video has it too. Saved with the version
            p.data.setdefault("options", {})["pauses"] = self.pauses_picked
        try:
            if status == "done" or os.path.isdir(p.path(folder)):
                p.record_edit(folder, job.id, status, self.job_take, self.job_options, result if status == "done" else None)
            else:
                p.record_job(job.id, "make_video", status)
            if status == "done" and result and result.get("fake"):
                e = p.edit(folder); e["stand_in"] = True; p.save()
            if status == "done": changes.version_made(p, p.edit(folder), **self.job_decided)
            if status == "done" and not p.edit(folder).get("stand_in"): carried = self._take_over(p, before, folder)
        except OSError as e: unsaved = e                     # it is known here, and the next save writes it: the window must go on
        self.win.job_ended(self, job, status)
        if unsaved: self.win.say("The project file could not be saved (%s). Free some space, or close the program that holds it." % (unsaved.strerror or type(unsaved).__name__), "bad")
        if status == "done":
            if self.services.settings.get("app.chime", True): QApplication.beep()
            if self.came_from is self.cuts: self.cuts.made()
            self.show_done(folder, warnings=self.view.warnings())
            if carried and carried["lay"] and not self.view.stopping:
                self.laying = (p, folder, self.then_review); self.then_review = False
                QTimer.singleShot(0, self, lambda: self._lay(p, folder, carried["lay"], carried["shapes"]))
            if self.then_review and not self.view.stopping:            # Stop also stops what would have come next
                self.then_review = False
                QTimer.singleShot(0, self, lambda: self._review_now(p, folder))

    def _take_over(self, p, before, folder):
        """The pictures and the music of the version before, chosen for the new one too (carry.py)."""
        got = carry.take_over(p, before, folder, mc.folder_in_use(self.services.settings.get("music.folder")))
        if got: p.edit(folder)["carried"] = {k: got[k] for k in ("from", "said", "what")}; p.save()
        return got

    def _lay(self, p, folder, what, shapes):
        """The new version's video with what was taken over: the job of the Pictures or the Music page, as if pressed there."""
        if self.laying is None or self.laying[:2] != (p, folder): return
        if self.project is not p or p.data.get("kept_edit") != folder or self.win._closing or not self.win.isVisible() or self.services.job_busy() or self.win.job_room is not None: self.laying = None; return
        page = self.pictures if "broll" in what else self.music
        page.open(folder)
        both = page.with_music if page is self.pictures else page.with_pictures
        both.setChecked(not both.isHidden() and {"broll", "music"} <= set(what))
        self.stack.setCurrentWidget(page); page.make_video(shapes)
        if page.running(): return
        review, self.laying = self.laying[2], None                # it could not start: the card says what to press
        self.show_done(folder)
        if review: self._review_now(p, folder)

    def _extras_stopped(self):
        """Stopped or failed. The page says so, and a review that was to follow does not start by itself."""
        self.laying = None

    def _with_or_without(self):
        """The one choice about what was taken over: the video without it, or with it again. Nothing is made or lost."""
        p, folder = self.shown_project, self.shown_edit
        if p is not self.project or not self._free(): return
        e = p.edit(folder); got = e["carried"]; now = {k: v for k, v in (e.get("accepted") or {}).items()}
        in_it = {s: v for s, v in now.items() if set(v.split("_")) & set(got["what"])}
        lost = []
        if in_it:
            got["left_out"] = dict(self._left_out(p, e), **in_it)       # first, so that the way back is known whatever happens next
            want = {}
            for shape, v in in_it.items():
                other = "_".join(x for x in v.split("_") if x not in got["what"])          # what the person added to this version stays
                name = os.path.splitext(os.path.basename(e["videos"][shape]["file"]))[0]
                want[shape] = other if other and other != "plain" and up_to_date(p.path(folder), name, other) else "plain"
                if other and other != "plain" and want[shape] == "plain": lost.append(other)
        else: want = self._left_out(p, e)
        try:
            for shape, variant in want.items(): p.accept(folder, shape, variant)
        except (ProjectError, OSError) as err: self.win.say("The video could not be switched. %s" % err, "bad")
        self.added.pop((p.folder, folder), None)
        if lost: self.win.say("There is no video yet with your %s alone. Open %s to make it." % (("music", "Music") if lost[0] == "music" else ("pictures", "Pictures")), "warn")
        self.win.project_changed(); self.show_done(folder)

    @staticmethod
    def _left_out(p, e):
        """{shape: the video with them} of the shapes that are without them now and whose file is still there."""
        now, videos = e.get("accepted") or {}, e.get("videos") or {}
        what = set((e.get("carried") or {}).get("what") or [])
        return {s: v for s, v in ((e.get("carried") or {}).get("left_out") or {}).items() if s in videos and not what & set(str(now.get(s)).split("_"))
                and os.path.isfile(p.path(states.variant_file(videos[s]["file"], v)))}

    def _show_carried(self, p, e):
        got = e.get("carried") or {}
        self.carried_card.setVisible(bool(got.get("said")))
        if not got.get("said"): return
        inside = {x for v in (e.get("accepted") or {}).values() for x in str(v).split("_")}
        what, left = got.get("what") or [], self._left_out(p, e)
        more = []
        for x, page, has in (("broll", "Pictures", mc.has_pictures), ("music", "Music", mc.has_music)):
            if x not in what or x in inside or not has(p.path(e["folder"])): continue
            name, verb = ("pictures", "are") if x == "broll" else ("music", "is")
            out = any(x in v.split("_") for v in left.values())
            more.append("The %s %s left out of this video now." % (name, verb) if out else "The %s %s chosen, but not in this video yet. Open %s to make it with %s." % (name, verb, page, "them" if x == "broll" else "it"))
        self.carried_words.setText("\n".join(got["said"] + more))
        in_it = bool(inside & set(what))
        them = "it" if what == ["music"] else "them"
        self.carried_btn.setText("Use the video %s %s" % ("without" if in_it else "with", them)); self.carried_btn.setVisible(in_it or bool(left))

    def _review_now(self, project, folder):
        """After "Make and review". The review asks its own question first: this sends nothing."""
        if self.project is not project or project.data.get("kept_edit") != folder or self.win._closing: return
        if not self.services.providers.ai_on() or self.services.job_busy(): return
        review = self.win.rooms["review"]
        if self.win.view == "edit": self.win.go("review")
        else: review.set_project(project); review.refresh()
        review.review_with_my_ai()

    # ---------------------------------------------------------------- changing a finished version
    def _free(self):
        if self.services.job_busy() or self.win.job_room is not None:
            self.win.say("Wait until the current job finishes.", "warn")
            return False
        return True

    def show_cuts(self, folder, again=None, make=False):
        if not self.project.edit(folder or ""): return
        if self.stack.currentWidget() is not self.cuts: self.stack.setCurrentWidget(self.cuts)
        self.cuts.open(folder, again, make)

    def make_not_yet(self, folder):
        """The button beside "is not in Version 6 yet": the one video that has it, from whichever page it was pressed."""
        found = not_yet.look(self.project, folder, self.chosen_since)
        if not found or not self._free(): return
        if found["way"] == "cuts":
            if self.stack.currentWidget() is self.cuts and self.cuts.folder == folder and self.cuts.talk is not None: self.cuts.make_it()
            else: self.show_cuts(folder, make=True)
        elif found["way"] == "edit":
            self.show_setup()
            self.keep_changes.setChecked(True)                  # this version with what was chosen: its cuts are not to be forgotten
            self.make_the_video()

    def show_hand_off(self, folder):
        if not self._free(): return
        self.shown_project = self.project
        self.hand_off.open(folder)
        self.stack.setCurrentWidget(self.hand_off)

    def show_extras(self, page):
        """The Pictures or the Music page of the version in sight."""
        if self.shown_project is not self.project: return
        if page.running(): self.stack.setCurrentWidget(page); return          # its own job: its question, Stop and its end are there
        if not self._free(): return
        page.open(self.shown_edit)
        self.stack.setCurrentWidget(page)

    def _extras_made(self, folder, page):
        said = page.said()
        if said: self.added[(self.project.folder, folder)] = said
        else: self.added.pop((self.project.folder, folder), None)
        self.show_done(folder)
        laid, self.laying = self.laying, None
        if laid and laid[:2] == (self.project, folder) and laid[2]: QTimer.singleShot(0, self, lambda: self._review_now(laid[0], folder))

    def away_words(self, job, status):
        """What the window says when a job of the Pictures or Music page ends and the person is in another room."""
        for page in (self.pictures, self.music):
            words = page.away_words(job, status)
            if words: return words

    def play_moment(self, seconds):
        """A time in the list of fixes was pressed."""
        e = self.project.edit(self.shown_edit)
        if self.shown_project is self.project and e and e.get("videos"):
            return version_player.watch(self, self.project, e, versions.review_shape(e), at=seconds)

    def read_line_again(self, first, last, text):
        """Go to Record with the line in sight. refresh() brings the person back here with what they recorded."""
        p = self.project
        self.reading = {"project": p, "folder": self.cuts.folder, "rows": (first, last), "text": text, "take": p.chosen_take(),
                        "had": sorted(t["file"] for t in p.usable_takes())}
        # Saving a recording makes it the main one. Kept with the project, so that is put right after the app was closed too.
        p.set_option("reading", {k: v for k, v in self.reading.items() if k != "project"})
        self.win.go("record")
        self.win.say("Read this line again: “%s” Then choose “Use this take in Edit”, or open Edit to come back." % text)

    def _saved_reading(self, project):
        """The line that was being recorded again when the app was closed, if a recording of it was saved."""
        r = (project.data.get("options") or {}).get("reading") if project else None
        if not isinstance(r, dict): return None
        rows, good = r.get("rows"), all(isinstance(r.get(k), str) for k in ("folder", "text"))
        if (not good or not isinstance(rows, (list, tuple)) or len(rows) != 2 or not all(type(n) is int for n in rows) or not isinstance(r.get("had"), list)
                or all(t["file"] in r["had"] for t in project.usable_takes())): return None
        return dict(r, project=project, take=r.get("take") if isinstance(r.get("take"), str) else None)

    def _forget_reading(self):
        r, self.reading = self.reading, None
        if r: r["project"].set_option("reading", None)
        return r

    def new_take(self):
        """Record hands over a recording for the whole video: the set-up page is next, not the version that was open."""
        self.shown_edit = None
        if not self.reading:
            if self.project: self.project.set_option("reading", None)      # a line given up earlier is not what was recorded now
            self.stack.setCurrentWidget(self.setup)

    def before_recording(self, dialog):
        """Record opened its window. If a line is to be read again, start the strip there and show the line."""
        if not self.reading or self.reading["project"] is not self.project: return
        row = row_with(dialog.rows, self.reading["text"])
        dialog.first = row                      # where the strip goes back to after a test
        if row: dialog.seek(row)
        words = self.reading["text"].split()    # the strip has them all: a long line here would make the window too tall
        said = " ".join(words if len(words) <= 14 else words[:8] + ["…"] + words[-4:])

        def other():
            self._forget_reading(); line.hide()
            dialog.first = 0; dialog.seek(0)
        line = w.row((w.label("Read this line again: “%s”" % said), 1),
                     w.button("Record something else", "quiet", small=True, on=other, name="not_this_line"))
        dialog.layout().insertWidget(1, line)

    def _line_was_read(self):
        r, p = self._forget_reading(), self.project
        if r["project"] is not p or not p.edit(r["folder"]): return False
        # "Use this take in Edit" picks the new recording for the whole video. Here it is only one line of it.
        if r["take"]: p.choose_take(r["take"])
        new = [t["file"] for t in p.usable_takes() if t["file"] not in r["had"]]
        self.show_cuts(r["folder"], (*r["rows"], new[-1] if new else None))
        return True

    # ---------------------------------------------------------------- the finished panel
    def show_done(self, folder, warnings=None):
        p = self.project
        e = p.edit(folder)
        if not e: return
        self.shown_edit, self.shown_project, self.revision = folder, p, None
        title = versions.label(folder)
        is_kept = p.data.get("kept_edit") == folder
        self.done_title.setText(title + (" · sample" if e.get("stand_in") else " is ready"))
        if e.get("stand_in"):
            note = "This is a stand-in. The files are placeholders and cannot play."
        elif is_kept:
            note = "Selected for review · " + SHAPE_SHORT[versions.review_shape(e)] + ". " + versions.review_history(p, e, self.services.providers.ai_on())
        else:
            note = "Preview only. Select this version in Edit to review or export it."
        self.done_note.setText(note)
        self.check_over.setEnabled(is_kept)
        self.check_over.setText("Review " + title)
        real = not e.get("stand_in") and bool(e.get("videos"))
        for b in (self.to_cuts, self.to_pictures, self.to_music, self.to_hand_off): b.setEnabled(real)
        self._show_carried(p, e)
        said = self.added.get((p.folder, folder)) or []
        self.added_words.setText("\n".join(said)); self.added_card.setVisible(bool(said))
        self.fixes.show_edit(p.path(folder), can_play=real)
        w.clear_layout(self.done_cards.layout())
        self.shape_rows = {}
        for shape, v in (e.get("videos") or {}).items():
            kind, words = verdict(v)
            pill = w.Pill(words, kind)
            found = [t for level, t in self._findings(v) if level in ("FAIL", "WARN")]
            found_lab = w.label("\n".join("· " + t for t in found), size="small", tone="dim")
            found_lab.setVisible(bool(found))
            watch = w.button("Watch " + title, "primary", on=lambda s=shape: self.watch(s), name="watch_" + shape)
            compare = len(versions.playable(p, shape)) > 1
            if compare:
                watch.setText("Watch " + title + " and compare")
            watch.setEnabled(not e.get("stand_in"))
            one = w.button("", "ok", on=lambda s=shape: self.this_is_the_one(s), name="one_" + shape)
            mode = version_export.choices(p, e, shape)
            saved = w.label("", size="small", tone="ok")
            hint = w.label("", size="small", tone="dim")
            changes = w.label(versions.summary(p, e, shape) if not e.get("stand_in") else "", size="small")
            with_, file = states.ADDED.get((e.get("accepted") or {}).get(shape) or "plain"), states.shown_file(p.folder, e, shape)
            gone = with_ and file != states.accepted_source(e, shape) and not e.get("stand_in")
            source = w.label("Preview file · " + w.path_words(file) + (". The video %s is not there any more. Make it again." % with_ if gone else " · " + with_ if with_ else ""),
                             size="small", tone="warn" if gone else "dim")
            source.setObjectName("source_" + shape)
            c = w.card(w.row((w.label(SHAPE_WORDS.get(shape, shape), h=3), 1), pill),
                       changes, found_lab, w.row(watch, (source, 1)),
                       w.flow(w.row(w.label("Export captions", wrap=False), mode), one), hint, saved)
            self.done_cards.layout().addWidget(c)
            self.shape_rows[shape] = {"pill": pill, "watch": watch, "one": one, "saved": saved, "video": v,
                                      "findings": found, "mode": mode, "hint": hint, "changes": changes}
            entry = (p.data.get("finished") or {}).get(shape)
            if entry and states.finished_status(p.folder, p.data, shape) == "ready" and is_kept:
                mode.setCurrentIndex(max(0, mode.findData(finished.mode_for(entry, shape))))
            mode.currentIndexChanged.connect(lambda _, s=shape: self._show_chosen(s))
            self._show_chosen(shape)
        self.stack.setCurrentWidget(self.done)

    def _findings(self, video):
        from studio.project import scan
        return scan.check_findings(self.project.folder, video["file"])

    def _show_chosen(self, shape):
        p, r = self.project, self.shape_rows[shape]
        entry = (p.data.get("finished") or {}).get(shape)
        valid = self.shown_project is p and p.data.get("kept_edit") == self.shown_edit
        ready = valid and entry and states.finished_status(p.folder, p.data, shape) == "ready"
        mode = r["mode"].currentData()
        same = bool(ready and finished.mode_for(entry, shape) == mode)
        if same and versions.tag(self.shown_edit):
            # A previously chosen, unnumbered copy must still be exportable with its version in the name.
            same = os.path.basename(entry["file"]) == finished.file_name(p.name, shape, folder=self.shown_edit)
        if same and mode == "separate":
            same = bool(entry.get("captions") and os.path.isfile(p.path(entry["captions"])))
        r["one"].setText(("Exported " if same else "Export ") + (versions.label(self.shown_edit) if versions.tag(self.shown_edit) else "copy"))
        r["one"].setEnabled(valid and not same)
        hint = "Tall videos already have permanent captions." if shape == "9x16" else version_export.MODES[mode][1]
        if entry and not same:
            hint += " The previous export moves to finished/_previous."
        r["hint"].setText(hint)
        if ready:
            r["saved"].setText("Exported · " + w.path_words(entry["file"]) + " · " + version_export.MODES[finished.mode_for(entry, shape)][0])
        else:
            r["saved"].setText("Will export as · " + w.path_words(finished.file_name(p.name, shape, folder=self.shown_edit)))

    def this_is_the_one(self, shape):
        if self.shown_project is not self.project or self.services.job_busy() or self.win.job_room is not None:
            self.win.say("Open the selected version after the current job finishes.", "warn")
            return
        try:
            entry = version_export.export(self, self.project, shape, self.shown_edit,
                                          self.shape_rows[shape]["mode"].currentData())
        except (ProjectError, ValueError, OSError) as exc:
            self.win.say("Export failed. " + str(exc), "bad")
            return None
        self._show_chosen(shape)
        return entry

    def watch(self, shape):
        if self.shown_project is not self.project:
            return None
        edit = self.project.edit(self.shown_edit)
        if edit and not edit.get("stand_in"):
            return version_player.watch(self, self.project, edit, shape)

    def set_project(self, project):
        if project is not self.project:
            self.cuts.leave(); self.look.leave()
            self.reading, self.dropped = self._saved_reading(project), None
        super().set_project(project)

    def leaving_app(self):
        self.cuts.leave(); self.cuts.sound.close(); self.look.leave(wait=True)
        self.pictures.leaving_app(); self.music.leaving_app()
        self.then_review, self.laying = False, None
        if self.view.running(): self.view.cancel()
