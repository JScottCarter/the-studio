"""Edit, "Cuts and captions": change a finished version by its words. SPDX-License-Identifier: GPL-3.0-or-later

Nothing on this page touches a version or a recording. It collects changes, and "Make" turns them into one new make_video.
"""
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QListWidget, QListWidgetItem, QPlainTextEdit, QScrollArea, QSizePolicy, QStackedWidget)

from studio.project import versions
from studio.shell import theme, widgets as w

from . import changes as ch, join_sound, voice_track
from .not_yet import NotYet
from .pages import Pages
from .talk import NoWords, open_talk
from .word_view import WordView

SIDE, SIDE_SMALL, SMALL = 368, 290, 700        # the right column, and on a page narrower than SMALL
HOW = "Click a word, or drag over several. Then choose what to do with them."


def quote(text, most=220):
    """The exact words. A long stretch keeps its beginning and its end, which are what matters for a cut."""
    if len(text) > most:
        words = text.split()
        text = " ".join(words[:14]) + " […%d words…] " % max(0, len(words) - 24) + " ".join(words[-10:]) if len(words) > 30 else text
    return "“%s”" % text


def _scroll(inner):
    area = QScrollArea(); area.setWidgetResizable(True); area.setWidget(inner)
    area.setFrameShape(QScrollArea.NoFrame)
    area.viewport().setAutoFillBackground(False); inner.setAutoFillBackground(False)
    return area


class CutsPage(w.Box):
    def __init__(self, room):
        super().__init__("page_part", pad=0, spacing=12)
        self.room, self.folder, self.shape, self.take = room, None, None, None
        self.talk, self.draft, self.worker, self.opening = None, None, None, 0
        self.choice, self.heard = None, set()                # the cut that is being looked at, and those listened to
        self.sound = join_sound.JoinSound(room.services, self)
        self.sound.said.connect(self._sound_said)
        self.sound.heard.connect(self._sound_heard)
        self.pending_heard = None

        self.title = w.label("Cuts and captions", h=1, wrap=False)
        self.tabs = w.Seg([("words", "Words"), ("repeats", "Repeats"), ("captions", "Captions"), ("voice", "Voice track")])
        self.tabs.changed.connect(self.show_tab)
        self.add(w.flow(self.title, self.tabs, spacing=24))
        self.note = w.label("", tone="dim", size="small")
        self.add(self.note)
        self.not_yet = NotYet(room); self.add(self.not_yet)

        # ---- left: one page for each tab
        self.view = WordView()
        self.view.picked.connect(self._picked)
        self.view.pressed_enter.connect(self._enter)
        self.view.pressed_space.connect(self.hear_cut)
        self.legend = w.label("Crossed out: not in the video. Dotted line: the Studio is not sure where the word begins and ends, so listen "
                              "before you cut there.", tone="dim", size="tiny")
        self.repeat_list = w.col(spacing=12)
        self.caption_list = QListWidget(); self.caption_list.setObjectName("caption_list")
        self.caption_list.setAccessibleName("Captions"); self.caption_list.setWordWrap(True)
        self.caption_list.setTextElideMode(Qt.ElideNone); self.caption_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.caption_list.setResizeMode(QListWidget.Adjust)
        self.caption_list.currentRowChanged.connect(self._caption_picked)
        self.caption_at, self.caption_ok = None, False       # the caption in the box, and may its wording be used
        self.voice = voice_track.VoicePanel(self)
        self.left = QStackedWidget()
        for page in (w.col(self.view, self.legend), _scroll(w.col(self.repeat_list, "stretch")), self.caption_list, _scroll(self.voice)):
            self.left.addWidget(page)
        self.left.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # ---- right: what is picked, and everything asked so far
        self.side = Pages()
        self._build_pick(); self._build_again(); self._build_caption()
        self.side_note = w.label("", tone="dim", size="small")
        self.side_note_card = w.card(self.side_note)
        self.side.addWidget(self.side_note_card)
        self._build_changes()
        self.right = _scroll(w.col(self.side, self.changes_card, "stretch", spacing=12))
        self.right.setFixedWidth(SIDE)
        self.middle = w.row((self.left, 1), self.right, spacing=16)
        self.add(self.middle)

        self.msg = w.label("", tone="dim", size="small")
        self.make = w.button("Make a new version", "primary", on=self.make_it, name="make_changes")
        self.add(w.row(w.button("Back", on=self.back, name="cuts_back"), (self.msg, 1), self.make))

    # ---------------------------------------------------------------- building
    def _build_pick(self):
        self.pick_title = w.label("", h=3)
        self.pick_text = w.label("")
        self.pick_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.pick_why = w.label("", tone="warn", size="small")
        self.pick_sound = w.label("", tone="dim", size="small")
        self.hear = w.button("Hear the cut", small=True, on=self.hear_cut, name="hear_cut")
        self.hear.setToolTip("Plays a few seconds around it, without these words")
        self.hear_all = w.button("Hear the recording", small=True, on=self.hear_recording, name="hear_recording")
        self.cut = w.button("Cut these words", small=True, on=self.cut_words, name="cut_words")
        self.put_back = w.button("Put them back", small=True, on=self.put_words_back, name="put_back")
        self.again = w.button("Read this line again", small=True, on=self.open_again, name="read_again")
        self.take_out = w.button("Take the new reading out", small=True, on=self.take_reading_out, name="take_reading_out")
        self.take_out.setToolTip("The words are heard as they are in this recording again")
        self.pick_sound.hide()
        self.pick_buttons = w.col(w.flow(self.hear, self.hear_all), self.pick_sound, w.flow(self.cut, self.put_back, self.again, self.take_out))
        self.pick_card = w.card(self.pick_title, self.pick_text, self.pick_why, self.pick_buttons)
        self.side.addWidget(self.pick_card)

    def _build_again(self):
        self.again_line = w.label("")
        self.again_line.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.again_takes = QComboBox(); self.again_takes.setObjectName("again_take")
        self.again_takes.setAccessibleName("The recording with the line read again")
        self.again_takes.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.again_none = w.label("There is no other recording in this video yet.", tone="dim", size="small")
        self.again_use = w.button("Use this recording", on=self.use_again, name="use_again")
        self.again_record = w.button("Record it now", on=self.record_again, name="record_again")
        self.again_card = w.card(
            w.label("Read this line again", h=3), self.again_line,
            w.label("Say exactly these words. A whole sentence joins best. The Studio finds them in the other recording and matches "
                    "its level, tone and color.", tone="dim", size="small"),
            self.again_takes, self.again_none, w.flow(self.again_use, self.again_record, w.button("Cancel", on=self.close_again, name="cancel_again")))
        self.side.addWidget(self.again_card)

    def _build_caption(self):
        self.caption_time = w.label("", h=3)
        self.caption_box = QPlainTextEdit(); self.caption_box.setFixedHeight(84)
        self.caption_box.setAccessibleName("The wording of this caption"); self.caption_box.setTabChangesFocus(True)
        self.caption_box.textChanged.connect(self._caption_typed)
        self.caption_note = w.label("", tone="warn", size="small")
        self.caption_sound = w.label("", tone="dim", size="small"); self.caption_sound.hide()
        self.caption_use = w.button("Use this wording", on=self.use_caption, name="use_caption")
        self.caption_hear = w.button("Hear it", on=self.hear_caption, name="hear_caption")
        self.caption_card = w.card(self.caption_time, self.caption_box, self.caption_note, w.flow(self.caption_use, self.caption_hear),
                                   self.caption_sound,
                                   w.label("This changes what people read, not what they hear. One or two lines.", tone="dim", size="tiny"))
        self.side.addWidget(self.caption_card)

    def _build_changes(self):
        self.changes_title = w.label("Your changes", h=3)
        self.change_list = w.col(spacing=4)
        self.pauses = w.Seg([("keep", "Keep all"), ("tidy", "Tidy"), ("tighter", "Tighter")])
        for b in self.pauses.buttons.values(): b.setAccessibleName("Pauses: " + b.text())
        self.pauses.changed.connect(self._pauses_picked)
        self.changes_card = w.card(self.changes_title, self.change_list, w.label("Pauses", size="small"), self.pauses)

    # ---------------------------------------------------------------- opening a version
    def open(self, folder, again=None, make=False):
        """Show a version. `again`: (first row, last row, take file or None) when the person comes back from Record. `make`: start
        its video as soon as the page is there."""
        self.leave(); self.starts = make
        p = self.room.project
        edit = p.edit(folder)
        same = self.folder == folder and self.owner is p and self.draft is not None
        self.owner, self.folder = p, folder
        self.shape = versions.review_shape(edit)
        self.take = ch.take_of(p, edit)
        self.title.setText("Cuts and captions")
        if not same:
            self.draft = ch.Changes(ch.in_force(p, edit), reviewed=os.path.isfile(p.path(folder + "/review_fixes.json")))
            kept = (p.data.get("options") or {}).get("changes")
            if isinstance(kept, dict): self.draft.restore(kept.get(folder), lambda rel: os.path.isfile(p.path(rel)))
            self.choice, self.heard, self.talk, self.caption_at = None, set(), None, None
        else:                                              # what was decided in another version since then counts here too
            self.draft.items = [i for i in self.draft.items if not i.get("brought")]
            self.brought = None
        self.pauses.set(self.draft.pauses)
        self.voice.open(p, edit, self.shape)
        self.tabs.set("words")
        self.come_back = again
        if self.talk is None: self._read()
        else: self._opened(self.talk, "")
        self.show_changes()

    owner, come_back, brought, had, starts = None, None, None, (), False

    def _read(self):
        self.opening += 1
        n, p = self.opening, self.owner
        if self.take is None:
            self._opened(None, "The recording this version was made from is not in this video any more, so nothing can be changed here.")
            return
        folder, stem, shape = p.path(self.folder), os.path.splitext(os.path.basename(self.take))[0], self.shape
        self.note.setText("Reading the words…")
        self.middle.setEnabled(False)
        work = w.Work(lambda: open_talk(folder, stem, shape), self).wait_at_quit()
        work.done.connect(lambda talk, problem: self._opened(talk, problem) if n == self.opening else None)
        work.finished.connect(work.deleteLater)
        self.worker = work
        work.start()

    def _opened(self, talk, problem):
        self.talk = talk
        make, self.starts = self.starts, False
        self.middle.setEnabled(talk is not None or self.take is not None)
        usable = talk is not None
        for key in ("words", "repeats", "captions"): self.tabs.buttons[key].setEnabled(usable)
        self.plain_note = "%s. Nothing changes until you make a new version, and this one stays." % versions.label(self.folder)
        self.note.setText(problem or self.plain_note)
        if usable and not talk.words.measured:
            self.note.setText(self.note.text() + " The exact times of its words were not measured, so listen before each cut.")
        self.repeats, self.captions = [], []
        if usable:
            # Repeats and captions are extras: a fault in either must not take the words away.
            try: self.repeats = talk.repeats()
            except Exception: pass
            try: self.captions = talk.captions()
            except Exception: pass
            self._bring_cuts()
            self.set_theme(self.room.win.theme)
            self.view.show_words(talk.rows, self._looks(), lambda row: talk.when(row.t0))
        else:
            self.view.show_words([], [])
        self._fill_repeats(); self._fill_captions()
        if not usable and self.take is not None: self.tabs.set("voice")
        self.show_tab(self.tabs.value())
        back, self.come_back = self.come_back, None
        if usable and back:
            self.view.pick(back[0], back[1]); self.open_again(back[2])
        elif usable: self._picked(-1, -1)
        self.show_changes()
        if make: self.make_it()

    def fit(self, height):
        """The words take the height the window has, so the buttons below them stay in sight."""
        small = self.width() < SMALL
        self.right.setFixedWidth(SIDE_SMALL if small else SIDE)
        self.legend.setVisible(not small)                    # the words need its place; it is said for each word as well
        if small != self.small: self.small = small; self._place_not_yet()
        crowded = small and self.note.isVisibleTo(self) and self.not_yet.isVisibleTo(self)          # two lines above the words
        self.middle.setFixedHeight(max(110 if crowded else 160 if small else 280, height))

    small, also, plain_note = False, "", ""

    def _place_not_yet(self):
        """What this version does not have yet. In a small window it stands beside the page's own button, which makes that video."""
        found = self.not_yet.found or {}
        beside = self.small and found.get("way") == "cuts" and self.make.isEnabled()
        self.not_yet.setVisible(bool(found) and not beside)
        if found: self.not_yet.words.setText(found.get("short", found["text"]) if self.small else found["text"])
        self.not_yet.words.setToolTip(w.plain_tip(found["text"]) if found else "")
        self.note.setVisible(not (self.small and self.note.text() == self.plain_note and self.not_yet.isVisibleTo(self)))
        self.msg.setText((found["text"] + " " + self.also).strip() if beside else self.also)

    def set_theme(self, name):
        self.view.set_theme(name)
        c = theme.tokens(name)                             # the app's style sheet has no lists yet
        self.caption_list.setStyleSheet(
            "QListWidget { background: %(bg)s; border: 1px solid %(line)s; border-radius: 10px; padding: 6px; outline: none; }"
            "QListWidget:focus { border-color: %(accent)s; }"
            "QListWidget::item { color: %(text)s; padding: 7px 8px; border-radius: 8px; }"
            "QListWidget::item:selected { background: %(accent_soft)s; color: %(text)s; }" % c)

    # ---------------------------------------------------------------- the tabs
    def show_tab(self, tab):
        self.leave()
        self.left.setCurrentIndex(["words", "repeats", "captions", "voice"].index(tab))
        if tab == "words": self.side.setCurrentWidget(self.pick_card)
        elif tab == "captions" and self.captions:
            self.side.setCurrentWidget(self.caption_card)
            if self.caption_list.currentRow() < 0: self.caption_list.setCurrentRow(0)
        else:
            self.side_note.setText({
                "repeats": "Lines that were said twice, or started and begun again. They stay in the video until you cut them.",
                "captions": "This version has no captions to change.",
                "voice": "Use this when you want to finish the voice in a sound program of your own."}[tab])
            self.side.setCurrentWidget(self.side_note_card)

    def _bring_cuts(self):
        """What the person cut from this recording before, and this version still has, is asked for already."""
        if self.brought is self.draft: return
        self.brought = self.draft
        cuts, left = ch.remembered(self.owner, self.take)
        for i in self.draft.of("cut"):                                           # picked here once, and put back in another version since
            if not ch.outside([(i["t0"], i["t1"])], left): self.draft.remove(i)
        self.had = self.draft.spans("cut")
        if self.draft.base.get("voice") or self.draft.of("voice"): return        # a finished voice fits its own cuts only
        out = self.had + [(c[0], c[1]) for c in self.talk.words.cuts]
        for t0, t1 in cuts:
            if not ch.outside([(t0, t1)], out, .05): continue
            try: self.draft.add({"kind": "cut", "t0": t0, "t1": t1, "text": self.talk.removed(t0, t1) or "a piece without words", "brought": True})
            except ValueError: pass                                              # that line was read again in this version
        self.had = self.draft.spans("cut")

    def _decide(self, left=()):
        """Keep with the recording what was cut and put back here, for every version to come. `left`: what stays in."""
        if self.take is None or self.brought is not self.draft: return
        cuts, stay = ch.remembered(self.owner, self.take)
        now = self.draft.spans("cut")
        gone, new = ch.outside(self.had, now), ch.outside(now, self.had)
        self.had = now
        kept = self.owner.kept()                                                 # it may have the cut still: then this is a no to that
        there = ch.cuts_of(self.owner, kept) if kept and ch.take_of(self.owner, kept) == self.take else []
        left = list(left) + [g for g in gone if any(ch.overlaps(g, s) for s in there)]
        ch.remember(self.owner, self.take, ch.outside(cuts, gone) + new, ch.outside(stay, new) + list(left))

    # ---------------------------------------------------------------- words
    def _looks(self):
        again = self.draft.spans("pickup")
        self.talk.ask(self.draft.spans("cut"), self.draft.before(), again)
        inside = lambda row, spans: any(a <= (row.t0 + row.t1) / 2 < b for a, b in spans)
        out = []
        for i, row in enumerate(self.talk.rows):
            was, will = self.talk.out(i), self.talk.will_be_out(i)
            if inside(row, again): look = {"again"}
            elif will: look = {"cut"} if was else {"new"}
            elif was: look = {"back"}
            else: look = set()
            if row.cut_ok is False and not look & {"cut", "new"}: look.add("unsure")
            out.append(frozenset(look))
        return out

    def _picked(self, first, last):
        self.sound.stop()
        self.pick_sound.hide()
        if self.tabs.value() == "words" and self.side.currentWidget() is not self.pick_card: self.side.setCurrentWidget(self.pick_card)
        self.choice = None
        none = first < 0 or self.talk is None
        self.pick_text.setVisible(not none); self.pick_buttons.setVisible(not none); self.pick_why.hide()
        if none:
            self.pick_title.setText(HOW)
            return
        talk, looks = self.talk, self.view.looks[first:last + 1]
        n = last - first + 1
        self.pick_title.setText("%s at %s" % ("1 word" if n == 1 else "%d words" % n, w.clock(int(talk.when(talk.rows[first].t0)))))
        readings = self._readings(first, last)
        self.take_out.setVisible(bool(readings)); self.hear.setVisible(not readings)
        if readings:
            whole = all("again" in look for look in looks)
            self.pick_text.setText(("Read again: " if whole else "") + quote(talk.text(first, last)))
            self.pick_why.setText("Part of this was read again. Take the new reading out first, then cut these words or read them again.")
            self.pick_why.setVisible(not whole)
            for b in (self.cut, self.put_back, self.again): b.hide()
            self.hear_all.setEnabled(True)
            self.choice = {"first": first, "last": last, "t0": talk.rows[first].t0, "t1": talk.rows[last].t1, "text": talk.text(first, last), "safe": True, "why": ""}
            return
        gone = all(look & {"cut", "new"} for look in looks)
        try: t0, t1, text, safe, why = self._cut_there(first, last) if gone else talk.cut(first, last)
        except Exception as e:                               # a fault in the timing of a few words must not close the page
            self.pick_text.setText(quote(talk.text(first, last)))
            self.pick_why.setText(str(e) if isinstance(e, ValueError) and str(e) else "These words cannot be cut: their time is not known.")
            self.pick_why.show()
            for b in (self.cut, self.hear, self.hear_all, self.again): b.setEnabled(False)
            self.cut.show(); self.again.show(); self.put_back.hide()
            return
        self.choice = {"first": first, "last": last, "t0": t0, "t1": t1, "text": text, "safe": bool(safe) or gone, "why": why or ""}
        self.pick_text.setText(("Not in the video: " if gone else "") + quote(text))
        self.cut.setVisible(not gone); self.put_back.setVisible(gone)
        self.again.setVisible(not gone)
        for b in (self.hear, self.hear_all, self.again, self.put_back): b.setEnabled(True)
        self._weigh()

    def _readings(self, first, last):
        """The lines read again that these words are in."""
        rows = self.talk.rows[first:last + 1]
        return [s for s in self.draft.spans("pickup") if any(s[0] <= (r.t0 + r.t1) / 2 < s[1] for r in rows)]

    def take_reading_out(self):
        c = self.choice
        if not c: return
        for s in self._readings(c["first"], c["last"]):
            now = next((i for i in self.draft.of("pickup") if (i["t0"], i["t1"]) == s), None)
            if now: self.draft.remove(now)
            else: self.draft.add({"kind": "unpick", "t0": s[0], "t1": s[1], "text": self.talk.removed(*s) or c["text"]})
        self._changed()
        self.view.pick(c["first"], c["last"])

    def _cut_there(self, first, last):
        """The chosen cut these words are in, whole: a part of it has no measured place to begin again."""
        rows = self.talk.rows[first:last + 1]
        spans = [s for s in self.draft.spans("cut") if any(s[0] <= (r.t0 + r.t1) / 2 < s[1] for r in rows)]
        if not spans:
            raise ValueError("The Studio shortened a pause here. Choose Keep all under Pauses to leave them as they were."
                             if all(r.state == "pause cut" for r in rows) else
                             "The Studio left this out: it was started again, or it is before the beginning or after the end. "
                             "It cannot be put back here.")
        t0, t1 = spans[0][0], spans[-1][1]
        return t0, t1, self.talk.removed(t0, t1) or self.talk.text(first, last), True, ""

    def _weigh(self):
        """An unsure cut can be pressed only once it was heard."""
        c = self.choice
        if not c: return
        ready = c["safe"] or (c["t0"], c["t1"]) in self.heard
        self.cut.setEnabled(ready)
        self.pick_why.setVisible(not c["safe"])
        if not c["safe"]:
            self.pick_why.setText((c["why"] + " " if c["why"] else "") + ("You heard it. It is your choice." if ready else
                                  "Press Hear the cut first, then decide."))

    def _enter(self):
        if self.take_out.isVisible(): self.take_reading_out()
        elif self.put_back.isVisible() and self.put_back.isEnabled(): self.put_words_back()
        elif self.cut.isVisible() and self.cut.isEnabled(): self.cut_words()
        elif self.choice: self._sound_said("Press Space to hear this cut first.")

    def cut_words(self):
        c = self.choice
        if c and self._add({"kind": "cut", "t0": c["t0"], "t1": c["t1"], "text": c["text"]}): self.view.pick(c["first"], c["last"])

    def put_words_back(self):
        c = self.choice
        if not c: return
        here = c["t0"], c["t1"]
        for item in self.draft.of("cut"):
            if ch.overlaps((item["t0"], item["t1"]), here): self.draft.remove(item)
        for old in self.draft.before():
            if ch.overlaps(old, here) and any(ch.overlaps(old, s) for s in self.draft.spans("cut")):
                if not self._add({"kind": "back", "t0": old[0], "t1": old[1], "text": self.talk.removed(*old) or c["text"]}): return
                self._decide([old])
        self._changed()
        self.view.pick(c["first"], c["last"])

    # ---------------------------------------------------------------- hearing it
    def _removed(self):
        gone = [tuple(g) for g in self.talk.gone]
        for old in self.draft.before() + [(i["t0"], i["t1"]) for i in self.draft.of("unpick")]: gone = ch.without(gone, old)
        return ch.union(gone + self.draft.spans("cut"))

    def hear_cut(self):
        if self.choice and not self.hear.isHidden(): self._hear_join(self.choice)

    def _hear_join(self, cut):
        self.pending_heard = (cut["t0"], cut["t1"])
        parts = join_sound.pieces(cut["t0"], cut["t1"], self._removed(), self.talk.end)
        self.sound.play(self.owner.path(self.take), parts, "This is how it sounds without them.",
                        sum(b - a for a, b in parts if b <= cut["t0"] + .001))

    def hear_recording(self):
        c = self.choice
        if not c: return
        self.pending_heard = None
        self._hear_plain(c["t0"], c["t1"], "This is the recording as it is.")

    def _hear_plain(self, t0, t1, words):
        a = max(0.0, t0 - join_sound.AROUND / 2)
        self.sound.play(self.owner.path(self.take), [(round(a, 3), round(t1 + join_sound.AROUND / 2, 3))], words)

    def _sound_said(self, text):
        line = self.caption_sound if self.tabs.value() == "captions" else self.pick_sound if self.tabs.value() == "words" else self.msg
        line.setText(text); line.show()

    def _sound_heard(self):
        if self.pending_heard:
            self.heard.add(self.pending_heard); self.pending_heard = None
            self._weigh(); self._weigh_repeats()

    # ---------------------------------------------------------------- repeats
    def _fill_repeats(self):
        lay = self.repeat_list.layout()
        w.clear_layout(lay)
        self.repeat_rows = []
        if not self.repeats:
            lay.addWidget(w.card(w.label("No repeats were found.", h=3),
                                 w.label("A line you said twice can still be cut in Words.", tone="dim", size="small")))
        for n, r in enumerate(self.repeats):
            t0, t1, text, safe, why = r.cut
            cut = {"t0": t0, "t1": t1, "text": text, "safe": bool(safe), "run": r.run}
            note = w.label("", tone="warn", size="small")
            hear = w.button("Hear the cut", small=True, on=lambda c=cut: self._hear_join(c), name="hear_repeat_%d" % n)
            go = w.button("Cut this one", small=True, on=lambda c=cut: self._cut_repeat(c), name="cut_repeat_%d" % n)
            show = w.button("Show it in Words", "quiet", small=True, on=lambda r=r: self._show_repeat(r), name="show_repeat_%d" % n)
            when = w.clock(int(self.talk.when(t0)))
            stay = w.button("Leave it in", small=True, on=lambda c=cut: self._leave_in(c), name="leave_repeat_%d" % n)
            for b in (hear, go, stay, show): b.setAccessibleName("%s, %s: %s" % (b.text(), when, text))
            lay.addWidget(w.card(w.row((w.label("%s at %s" % (r.title, when), h=3), 1)), w.label(quote(text)), note, w.flow(hear, go, stay, show)))
            self.repeat_rows.append((cut, note, hear, go, stay))
        self._weigh_repeats()

    def _weigh_repeats(self):
        rows = getattr(self, "repeat_rows", [])
        left = ch.remembered(self.owner, self.take)[1] if rows else []
        open_ = 0
        for cut, note, _, go, stay in rows:
            asked = any(i["t0"] <= cut["t0"] + .01 and cut["t1"] - .01 <= i["t1"] for i in self.draft.of("cut"))
            ready = cut["safe"] or (cut["t0"], cut["t1"]) in self.heard
            go.setText("Undo this cut" if asked else "Cut this one")
            stays = not asked and self._left_in(cut, left)
            stay.setText("Undecided again" if stays else "Leave it in"); stay.setVisible(not asked)
            run = cut["run"]
            right = not asked and run and sum(any(a <= t < b for a, b in self.draft.spans("cut")) for t in run[0]) >= run[1]
            go.setEnabled(bool(asked or ready and not right))
            open_ += not asked and not stays and not right
            note.setVisible(bool(stays or right or not ready and not asked))
            note.setText("You left this in. That is kept for the next versions." if stays else
                         "You cut another one of these already, so it is said as often as your script has it. To cut this one, put the other back first." if right else
                         "The Studio is not sure where these words begin and end. Hear the cut first, then decide.")
        self.tabs.buttons["repeats"].setText("Repeats (%d)" % open_ if open_ else "Repeats")

    @staticmethod
    def _left_in(cut, left):
        return sum(b - a for a, b in ch.outside([(cut["t0"], cut["t1"])], left)) < .5 * (cut["t1"] - cut["t0"])

    def _leave_in(self, cut):
        cuts, left = ch.remembered(self.owner, self.take)
        here = cut["t0"], cut["t1"]
        ch.remember(self.owner, self.take, cuts, ch.outside(left, [here]) if self._left_in(cut, left) else left + [here])
        self._weigh_repeats()

    def _cut_repeat(self, cut):
        for i in self.draft.of("cut"):
            if i["t0"] <= cut["t0"] + .01 and cut["t1"] - .01 <= i["t1"]:
                self.draft.remove(i); self._changed(); return
        self._add({"kind": "cut", "t0": cut["t0"], "t1": cut["t1"], "text": cut["text"]})

    def _show_repeat(self, r):
        self.tabs.set("words"); self.show_tab("words")
        self.view.pick(r.first, r.last); self.view.setFocus()

    # ---------------------------------------------------------------- captions
    def _fill_captions(self):
        self.caption_list.blockSignals(True)
        self.caption_list.clear()
        for c in self.captions:
            item = QListWidgetItem(); self.caption_list.addItem(item)
        self.caption_list.setCurrentRow(-1); self.caption_at = None
        self.caption_list.blockSignals(False)
        self._mark_captions()

    def _wording(self, c):
        return next((i["lines"] for i in self.draft.of("caption") if abs(i["t"] - c.t) <= .05), c.lines)

    def _mark_captions(self):
        for n, c in enumerate(self.captions):
            lines = self._wording(c)
            item = self.caption_list.item(n)
            item.setText("%s   %s%s" % (w.clock(int(c.start)), " / ".join(lines), "   (changed)" if lines != c.lines else ""))

    def _caption_picked(self, n):
        self.leave(); self.caption_sound.hide()
        if not 0 <= n < len(self.captions): return
        self.caption_at = n
        self._show_caption()

    def _show_caption(self):
        c = self.captions[self.caption_at]
        self.caption_time.setText("Caption at " + w.clock(int(c.start)))
        self.caption_box.setPlainText("\n".join(self._wording(c)))
        self._caption_typed()

    def _typed(self):
        return [" ".join(line.split()) for line in self.caption_box.toPlainText().splitlines() if line.strip()]

    def _caption_typed(self):
        if self.caption_at is None: return
        c, lines = self.captions[self.caption_at], self._typed()
        ok, note = False, "Write the words people should read."
        if lines:
            try: ok, note = self.talk.check(c, lines)
            except Exception: ok, note = False, "This wording could not be checked."
        self.caption_note.setText(note); self.caption_note.setVisible(bool(note))
        self.caption_ok = bool(ok)
        self.caption_use.setEnabled(self.caption_ok and lines != self._wording(c))

    def keep_typed(self):
        """Take up a wording that was typed and not yet used. False when it cannot be used: caption_note says why."""
        if self.draft is None or self.caption_at is None: return True
        if self._typed() == [" ".join(line.split()) for line in self._wording(self.captions[self.caption_at])]: return True
        if self.caption_ok: self.use_caption()
        return self.caption_ok

    def use_caption(self):
        c, lines = self.captions[self.caption_at], self._typed()
        for i in self.draft.of("caption"):
            if abs(i["t"] - c.t) <= .05: self.draft.remove(i)
        if lines != c.lines: self._add({"kind": "caption", "t": c.t, "lines": lines, "text": " / ".join(lines)})
        else: self._changed()
        self._caption_typed()

    def hear_caption(self):
        n = self.caption_list.currentRow()
        if 0 <= n < len(self.captions):
            c = self.captions[n]
            self.pending_heard = None
            self._hear_plain(c.t, c.t + c.seconds, "This is what is said there.")

    # ---------------------------------------------------------------- a line read again
    def open_again(self, chosen=None):
        c = self.choice
        if not c: return
        self.sound.stop()
        self.again_line.setText(quote(c["text"], 600))
        self.again_takes.clear()
        for t in reversed(self.owner.usable_takes()):
            if t["file"] != self.take:
                self.again_takes.addItem(("Unverified - " if t.get("unverified") else "") + os.path.basename(t["file"]), t["file"])
        if chosen: self.again_takes.setCurrentIndex(max(0, self.again_takes.findData(chosen)))
        some = self.again_takes.count() > 0
        self.again_takes.setVisible(some); self.again_none.setVisible(not some); self.again_use.setVisible(some)
        self.side.setCurrentWidget(self.again_card)
        (self.again_takes if some else self.again_record).setFocus()

    def close_again(self):
        self.side.setCurrentWidget(self.pick_card); self.view.setFocus()

    def use_again(self):
        c, file = self.choice, self.again_takes.currentData()
        if c and file and self._add({"kind": "pickup", "t0": c["t0"], "t1": c["t1"], "text": c["text"], "file": file}): self.close_again()

    def record_again(self):
        c = self.choice
        if c: self.room.read_line_again(c["first"], c["last"], c["text"])

    # ---------------------------------------------------------------- everything asked so far
    def _add(self, item):
        try: self.draft.add(item)
        except ValueError as e:
            self._sound_said(str(e)); self.room.win.say(str(e), "warn")
            return False
        self._changed()
        return True

    def add_voice(self, file):
        # It fits the cuts of this version. What waits from other versions goes on waiting.
        self.draft.items = [i for i in self.draft.items if not i.get("brought")]
        self.had = self.draft.spans("cut")
        self._add({"kind": "voice", "file": file, "text": os.path.basename(file)})

    def undo(self, item):
        try: self.draft.remove(item)
        except ValueError as e:
            self._sound_said(str(e)); self.room.win.say(str(e), "warn")
            return
        self._changed()
        if item["kind"] == "caption" and self.caption_at is not None: self._show_caption()

    def _pauses_picked(self, value):
        self.draft.pauses = value; self._changed()

    def _changed(self):
        p = self.owner
        self._decide()
        kept = self.draft.saved()
        p.set_option("changes", dict(self._others(), **({self.folder: kept} if kept["items"] or self.draft.pauses != self.draft.base_pauses else {})))
        if self.talk:
            self.view.restyle_words(self._looks()); self._weigh_repeats(); self._mark_captions()
            if self.view.picks()[0] >= 0 and self.side.currentWidget() is self.pick_card: self._picked(*self.view.picks())
        self.show_changes()

    def _others(self):
        """What is asked of other versions and not made yet."""
        kept = (self.owner.data.get("options") or {}).get("changes")
        return {k: v for k, v in kept.items() if k != self.folder} if isinstance(kept, dict) else {}

    def show_changes(self):
        lay = self.change_list.layout()
        w.clear_layout(lay)
        items = self.draft.items
        names = {"cut": "Cut", "back": "Put back", "caption": "Caption", "pickup": "Read again", "unpick": "Reading taken out", "voice": "Voice track"}
        for item in items:
            line = w.label("%s: %s" % (names[item["kind"]], quote(item["text"], 60) if item["kind"] != "voice" else item["text"]), size="small")
            full = "%s: %s" % (names[item["kind"]], item["text"])
            line.setText(line.text() if len(line.text()) < 90 else line.text()[:86] + "…”"); line.setToolTip(w.plain_tip(full))
            undo = w.button("Undo", "quiet", small=True, on=lambda i=item: self.undo(i), name="undo_change")
            undo.setAccessibleName("Undo. " + full)
            lay.addWidget(w.row((line, 1), undo))
        self.changes_title.setText("Your changes (%d)" % len(items) if items else "Your changes")
        if not items: lay.addWidget(w.label("None yet.", tone="dim", size="small"))
        self.not_yet.show_for(self.owner, self.folder)
        self.update_make()

    def update_make(self):
        if self.draft is None: return
        self.not_yet.wake()
        services, why = self.room.services, self.draft.problem()
        if self.take is None: why = "The recording is missing."
        if not why and services.job_busy(): why = "The Studio is busy with another job. Wait for it, or stop it first."
        if not why and not services.parts_ready(): why = services.parts_sentence()
        self.make.setEnabled(not why)
        self.make.setText("Make " + versions.label(self.owner.next_edit_folder()))
        breaks = ch.with_captions(self.owner, {"take": self.take, "caption_words": self.draft.base.get("caption_words")},
                                  self.owner.edit(self.folder))["caption_fixes"] if self.take else []
        keeps = [ch.said({k: v for k, v in dict(self.draft.base, pickups=self.draft.kept_pickups(), caption_fixes=breaks).items() if k != "voice" or not self.draft.drops_voice()})]
        also = "It also keeps %s from %s." % (keeps[0], versions.label(self.folder)) if keeps[0] else ""
        if self.draft.drops_voice(): also += " Your finished voice track is left out, because it no longer fits these cuts."
        if self.draft.reviewed: also += (" The fixes you picked in Review stay." if self._same_plan() else
                                          " The cuts are planned again, so of the fixes you picked in Review only those to the captions are taken over.")
        self.also = why or also.strip()
        self._place_not_yet()

    def _same_plan(self):
        """Only the version selected for review hands its plan on, and only to a version with the same cuts."""
        return not self.draft.moves() and self.owner.data.get("kept_edit") == self.folder

    def make_it(self):
        if not self.keep_typed():
            self.room.win.say("The new wording of this caption cannot be used yet. " + self.caption_note.text(), "warn")
            return
        self.update_make()
        if self.make.isEnabled(): self.room.make_changes(self)

    def back(self):
        self.leave(); self.room.show_done(self.folder)

    def leave(self):
        self.sound.stop(); self.starts = False
        if not self.keep_typed():
            self.room.win.say("What you typed for the caption at %s was not used. %s" % (w.clock(int(self.captions[self.caption_at].start)), self.caption_note.text()), "warn")
            self._show_caption()

    def made(self):
        """The new version is there: these changes are done with."""
        if self.owner is not None: self.owner.set_option("changes", self._others())
        self.draft, self.talk, self.folder, self.caption_at = None, None, None, None
