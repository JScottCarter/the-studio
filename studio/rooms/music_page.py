"""Music under the talk, a page of the Edit room. SPDX-License-Identifier: GPL-3.0-or-later

docs/PICTURES_AND_MUSIC.md. Everything works with no AI. A choice is saved the moment it is made, the finished video is
never changed, and what the choices mean is worked out in music_choices.py.
"""
import os

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QLineEdit, QScrollArea,
                               QSizePolicy, QSlider, QVBoxLayout, QWidget)

from shiboken6 import isValid

from studio.jobs.adapters.broll import up_to_date
from studio.project import states, versions
from studio.project.store import ProjectError
from studio.shell import widgets as w

from . import free_music as fm, music_choices as mc, picture_choices as pc
from .base import SHAPE_SHORT
from .free_music_card import FreeMusicCard
from .job_view import JobView
from .not_yet import NotYet

FEW = 6                      # tracks shown for a mood before "Show all"
NO_SOUND = "This computer has no speakers or headphones that the Studio can use, so nothing can be played here."
CLAIMS = ("A site can still claim a track, whatever its license says. Upload the video as unlisted first and see if a claim comes. "
          "Then make it public. Always paste the credits into the description: most claims on credited music come when they are missing. "
          "If a claim comes on music you may use, dispute it. On YouTube, do so within 5 days, so that income is held for you from the first day.")
MOOD_WORDS = {"(no mood folder)": "No mood folder"}


class Sound(QObject):
    """The one player of the page, so two things never sound at once."""
    changed = Signal()
    trouble = Signal(str)
    moved = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.key, self.player, self.audio = None, None, None

    def make(self):
        """(player, output), or None when this computer cannot play sound."""
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
        except ImportError:
            return None
        if QMediaDevices.defaultAudioOutput().isNull(): return None
        return QMediaPlayer(self), QAudioOutput(self)

    def play(self, key, file):
        self.stop()
        made = self.make()
        if made is None: self.trouble.emit(NO_SOUND); return False
        if not os.path.isfile(file): self.trouble.emit("That sound is not there any more."); return False
        self.player, self.audio = made
        p, self.key = self.player, key
        p.setAudioOutput(self.audio)
        p.positionChanged.connect(lambda ms: self.moved.emit(ms, p.duration()) if self.player is p else None)
        p.mediaStatusChanged.connect(lambda s: QTimer.singleShot(0, self.stop) if self.player is p and s == type(p).EndOfMedia else None)
        p.errorOccurred.connect(lambda _, text: self._failed(text) if self.player is p else None)
        p.setSource(QUrl.fromLocalFile(file)); p.play()
        self.changed.emit()
        return True

    def _failed(self, text):
        QTimer.singleShot(0, self.stop)
        self.trouble.emit("This sound could not be played. " + text)

    def stop(self):
        """Also lets go of the file: Windows keeps an open one from being replaced."""
        p, audio, self.player, self.audio, self.key = self.player, self.audio, None, None, None
        if p is None: return
        p.stop(); p.setSource(QUrl()); p.setAudioOutput(None); p.deleteLater(); audio.deleteLater()
        self.changed.emit()


class _NoWheel(QObject):
    """Scrolling the page must not turn a slider or a list that happens to be under the pointer."""
    def eventFilter(self, thing, event):
        if event.type() == QEvent.Wheel: event.ignore(); return True
        return False


def named(widget, name, words):
    widget.setObjectName(name); widget.setAccessibleName(words)
    return widget


def combo(name, words):
    box = named(QComboBox(), name, words)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon); box.setMinimumContentsLength(12)
    box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return box


def fill(box, items, value):
    """New lines in a list without telling anyone it changed."""
    box.blockSignals(True)
    if [(box.itemText(i), box.itemData(i)) for i in range(box.count())] != list(items):
        box.clear()
        for text, data in items: box.addItem(text, data)
    box.setCurrentIndex(max(-1, box.findData(value))); box.blockSignals(False)


class NoteForm(w.Box):
    """What the person says about one track: the licence, where it came from, the credit line."""
    saved = Signal(str)
    closed = Signal()

    def __init__(self, folder, rel, why, rows):
        super().__init__("banner", "plain")
        self.rel, self.track, self.rows = rel, mc.track_path(folder, rel), rows
        old = mc.read_note(self.track)
        name = mc.title(rel)
        self.licence = combo("note_licence", "License of " + name)
        known = mc.licence_of(old["license"], rows)
        fill(self.licence, [("Choose the license", None)] + [(r["name"], r["id"]) for r in rows], known["id"] if known else None)
        self.source = named(QLineEdit(old["source"]), "note_source", "Where %s came from" % name)
        self.source.setPlaceholderText("The address of the page, or: my own recording")
        self.credit = named(QLineEdit(old["credit"]), "note_credit", "Credit line for " + name)
        self.credit.setPlaceholderText('"Track name" by Artist')
        self.credit_part = w.col(w.label("The credit line this license asks for", size="small"), self.credit, spacing=4)
        self.message = w.label("", tone="warn", size="small"); self.message.hide()
        self.licence.currentIndexChanged.connect(self._picked)
        words = "What do you know about \"%s\"?" % name
        self.add(w.label(words, h=3))
        if why: self.add(w.label("It cannot be used yet: " + why.rstrip(".") + ".", size="small", tone="warn"))
        if old["license"] and not known: self.add(w.label("The note says: " + old["license"], size="small", tone="dim"))
        self.add(w.label("Copy this from the page where you got the track. The Studio writes down what you say. It cannot check it. "
                         "If the page says personal use only, NC or ND, this track cannot be used.", size="small", tone="dim"),
                 w.label("License", size="small"), self.licence, w.label("Where it came from", size="small"), self.source, self.credit_part,
                 self.message)
        if not rows: self._say("The Studio's list of licenses is missing, so no license can be chosen. Install the Studio again.")
        self.save = w.button("Save", "primary", on=self._save, name="note_save"); self.save.setEnabled(bool(rows))
        self.add(w.flow(self.save, w.button("Cancel", on=self.closed.emit, name="note_cancel")))
        self._picked()

    def _say(self, text):
        self.message.setText(text); self.message.setVisible(bool(text))

    def _row(self):
        return next((r for r in self.rows if r["id"] == self.licence.currentData()), None)

    def _picked(self, *_):
        r = self._row()
        self.credit_part.setVisible(bool(r and r.get("credit")))
        if r and r["id"] == "own" and not self.source.text().strip(): self.source.setText("my own recording")

    def _save(self):
        r = self._row()
        source, credit = self.source.text().strip(), self.credit.text().strip()
        if not r: self._say("Choose the license first."); return
        if not source: self._say("Say where the track came from."); self.source.setFocus(); return
        if r.get("credit") and not credit: self._say("This license asks for a credit line."); self.credit.setFocus(); return
        # An older credit stays in the note when this licence needs none: it may still be a wish of the maker.
        try: mc.write_note(self.track, source, r["name"], credit)
        except mc.Refused as e: self._say(str(e)); return
        except OSError: self._say("The note could not be written. Check that the music folder can be changed."); return
        self.saved.emit(self.rel)


class CueCard(w.Box):
    """One piece of music: its track, its place and its loudness. It tells the page what the person did."""

    def __init__(self, page, cue):
        super().__init__("card")
        self.page, self.cue, role = page, cue, mc.ROLES[cue["role"]]
        self.head, self.place = w.label(role, h=3), w.label("", size="small", tone="dim")
        self.trouble = w.label("", size="small", tone="warn")
        self.more = w.button("Change", small=True, on=lambda: page.open_card(self), name="cue_open")
        self.play = w.button("Play the track", small=True, on=lambda: page.play_track(self.cue["track"]), name="cue_play")
        self.remove = w.button("Take out", small=True, on=lambda: page.remove(self), name="cue_remove")
        self.remove.setAccessibleName("Take out the music: " + role)
        self.add(w.row((self.head, 1), self.more, self.remove), self.place, self.trouble)

        self.track = combo("cue_track", "Track for " + role)
        self.track.currentIndexChanged.connect(self._track)
        self.loop = named(QCheckBox("Repeat the track until the end"), "cue_loop", "Repeat the track until the end")
        self.loop.toggled.connect(lambda on: self._set(loop=on))
        self.first = combo("cue_first", "First caption line"); self.last = combo("cue_last", "Last caption line")
        lines = [("%s  %s" % (mc.when(c[0]), c[2]), i) for i, c in enumerate(page.info.captions)]
        self.lines = w.col(w.label("Which words?", h=3), w.row(w.label("From", wrap=False), (self.first, 1)), w.row(w.label("To", wrap=False), (self.last, 1)))
        for box in (self.first, self.last):
            fill(box, lines, None); box.activated.connect(self._words)
        self.lines.setVisible(cue["role"] in ("bed", "effect") and bool(lines))
        self.start = self._mover(False, "Starts"); self.end = self._mover(True, "Ends")

        self.under = self._slider("cue_under", "Loudness under your voice", mc.UNDER)
        self.under_words, self.under_number = w.label("", wrap=False), w.label("", size="tiny", tone="dim")
        self.close = w.label("This is loud. Listen and check that every word is clear.", size="small", tone="warn")
        self.faint = w.label("This is very quiet. On a phone or a laptop people may not hear it at all. The usual start is %d dB." % mc.UNDER[2], size="small", tone="warn")
        self.dips = named(QCheckBox("Comes up when nobody speaks"), "cue_dips", "Comes up when nobody speaks")
        self.dips.toggled.connect(lambda on: self._set(dips=on))
        self.gap = self._slider("cue_gap", "Loudness when nobody speaks", mc.GAP)
        self.gap_words, self.gap_number = w.label("", wrap=False), w.label("", size="tiny", tone="dim")
        self.gap_part = w.col(w.row((self.gap, 1), self.gap_words), self.gap_number, spacing=4)
        self.fade_in = combo("cue_fade_in", "Fade in"); self.fade_out = combo("cue_fade_out", "Fade out")
        self.fade_in.activated.connect(lambda _: self._set(fade_in=self.fade_in.currentData()))
        self.fade_out.activated.connect(lambda _: self._set(fade_out=self.fade_out.currentData()))
        for box in (self.fade_in, self.fade_out): box.setMinimumContentsLength(9); box.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        ends = w.row(w.label("Quieter", size="tiny", tone="dim"), "stretch", w.label("Louder", size="tiny", tone="dim"))
        self.inside = w.col(
            w.rule(), w.label("Track", h=3), w.row((self.track, 1), self.play), self.loop, self.lines,
            w.label("When", h=3), self.start, self.end,
            w.label("Under your voice", h=3), w.row((self.under, 1), self.under_words), ends, self.under_number, self.close, self.faint, self.dips, self.gap_part,
            w.label("Beginning and end", h=3),
            w.flow(w.row(w.label("Fade in", wrap=False), self.fade_in), w.row(w.label("Fade out", wrap=False), self.fade_out), spacing=24),
            w.row(w.button("Hear it", on=lambda: page.hear(self), name="cue_hear"),
                  (w.label("Makes a short piece with your voice and this music, about 12 seconds.", size="small", tone="dim"), 1)))
        self.add(self.inside)
        for thing in (self.track, self.first, self.last, self.under, self.gap, self.fade_in, self.fade_out): thing.installEventFilter(page.no_wheel)
        self.show_cue()

    def _slider(self, name, words, limits):
        s = named(QSlider(Qt.Horizontal), name, words)
        s.setRange(-limits[1], -limits[0]); s.setPageStep(2); s.setMinimumHeight(28)       # to the right is louder
        s.valueChanged.connect(lambda v: self._set(**{"under" if name == "cue_under" else "gap": -v}))
        return s

    def _mover(self, end, words):
        """The time, and the four ways to move it."""
        at = w.label("", wrap=False); at.setMinimumWidth(56)
        head = w.label(words, wrap=False); head.setMinimumWidth(48)
        for lab in (head, at): lab.setMinimumHeight(36)              # as high as the buttons, so they stand in one line
        what = "end" if end else "start"
        row = w.flow(head, at)
        row.buttons = {}
        for key, text, say in (("line-", "‹ One line", "one caption line earlier"), ("-", "− 0.5 s", "half a second earlier"),
                               ("+", "+ 0.5 s", "half a second later"), ("line+", "One line ›", "one caption line later")):
            b = w.button(text, small=True, on=lambda k=key: self._move(end, k), name="cue_%s_%s" % (what, key))
            b.setAccessibleName("Move the %s %s" % (what, say)); b.setToolTip(b.accessibleName())
            row.buttons[key] = b; row.layout().addWidget(b)
        row.at = at
        return row

    def show_cue(self):
        """The cue as it is now, without a word to the page."""
        c, page = self.cue, self.page
        track = page.tracks.get(c["track"]) if page.tracks else None
        long = c["t1"] - c["t0"]
        self.place.setText("%s  ·  %s to %s  ·  %.1f seconds" % (mc.title(c["track"]), mc.when(c["t0"]), mc.when(c["t1"]), long))
        for row, key in ((self.start, "t0"), (self.end, "t1")):
            row.at.setText(mc.when(c[key]))
            row.at.setAccessibleName(("Ends at " if key == "t1" else "Starts at ") + mc.when(c[key]))
            for k, way in (("line-", -1), ("line+", 1)):
                row.buttons[k].setEnabled(bool(page.info.captions) and mc.line_edge(page.info, c[key], key == "t1", way) is not None)
        good = page.tracks.good if page.tracks else []
        items = [("%s (%s)" % (mc.title(t["rel"]), w.clock(t["seconds"])), t["rel"]) for t in good]
        if not any(t["rel"] == c["track"] for t in good): items.insert(0, (mc.title(c["track"]), c["track"]))
        fill(self.track, items, c["track"])
        short = bool(track and track["seconds"] and track["seconds"] < long - 0.05)
        self.loop.setVisible(short or c["loop"])
        why = page.why_not(c)
        if not why and short and not c["loop"]: why = "The track lasts %s, so it stops before the end. Tick the box to repeat it." % w.clock(track["seconds"])
        self.trouble.setText(why); self.trouble.setVisible(bool(why))
        lines = page.info.captions
        if lines:
            near = lambda i, t: min(range(len(lines)), key=lambda n: abs(lines[n][i] - t))
            for box, i, key in ((self.first, 0, "t0"), (self.last, 1, "t1")):
                box.blockSignals(True); box.setCurrentIndex(near(i, c[key])); box.blockSignals(False)
        for thing, value in ((self.loop, c["loop"]), (self.dips, c["dips"])):
            thing.blockSignals(True); thing.setChecked(value); thing.blockSignals(False)
        for slider, words, number, value, where in ((self.under, self.under_words, self.under_number, c["under"], "while you speak"),
                                                    (self.gap, self.gap_words, self.gap_number, c["gap"], "when nobody speaks")):
            slider.blockSignals(True); slider.setValue(-round(value)); slider.blockSignals(False)
            words.setText(mc.loud_words(value)); words.setMinimumWidth(64)
            number.setText("The music is %g dB quieter than your voice %s." % (value, where))
            slider.setAccessibleDescription(number.text())
        self.close.setVisible(c["under"] < 14); self.faint.setVisible(c["under"] >= mc.FAINT)
        self.gap_part.setVisible(c["dips"])
        for box, key in ((self.fade_in, "fade_in"), (self.fade_out, "fade_out")):
            fill(box, [("None" if v == 0 else "%g s" % v, v) for v in sorted({0, 0.5, 1, 2, 3, 5, c[key]})], c[key])

    def set_open(self, on):
        self.inside.setVisible(on)
        self.more.setText("Close" if on else "Change")
        self.more.setAccessibleName(("Close the settings of: " if on else "Change the music: ") + self.head.text())

    def _set(self, **new): self.page.change(self, dict(self.cue, **new))

    def _track(self, _i):
        rel = self.track.currentData()
        track = self.page.tracks.get(rel) if self.page.tracks else None
        if track:
            whole = self.cue["role"] == "whole" and track["seconds"] < self.cue["t1"] - self.cue["t0"]
            self._set(track=track["rel"], file=track["file"], loop=whole)

    def _move(self, end, how):
        page, now = self.page, self.cue["t1" if end else "t0"]
        way = -1 if "-" in how else 1
        to = mc.line_edge(page.info, now, end, way) if how.startswith("line") else now + way * 0.5
        if to is not None: page.change(self, mc.moved(page.cues, self.cue, end, to, page.info.length))

    def _words(self, _i):
        a, b = self.first.currentData(), self.last.currentData()
        if b < a: a = b = a if self.sender() is self.first else b
        self.page.change(self, dict(self.cue, t0=self.page.info.captions[a][0], t1=self.page.info.captions[b][1]))


class MusicPage(QWidget):
    back = Signal()
    stopped = Signal()
    made = Signal(str)

    def __init__(self, room):
        super().__init__()
        self.room, self.services = room, room.services
        self.info, self.tracks, self.folder, self.cues, self.cards = None, None, "", [], []
        self.locked, self.selected, self.outcome = "", None, []
        self.job, self._kind, self._after, self._again, self._heard, self.form = None, "", None, None, None, None
        self.last_job = None
        self._copies, self._keep_old, self._pictures = [], False, ""          # _pictures: what making the video says about them
        self._wanted = None
        self.pick_sound = self._pick_sound              # () -> path or "". A test stands in for it
        self.no_wheel = _NoWheel(self)
        self.sound = Sound(self)
        self.sound.changed.connect(self._show_playing); self.sound.trouble.connect(lambda t: self.say(t, "warn"))
        self.setMaximumWidth(940)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(16)
        self.lay = lay
        self.back_btn = w.button("Back to the video", on=self._go_back, name="music_back")
        self.heading = w.label("Music", h=1)
        lay.addWidget(w.row((self.heading, 1), self.back_btn))
        lay.addWidget(w.label("Your voice and your finished video stay as they are. The Studio makes a new video beside it.", tone="dim"))
        self.message = w.label(""); self.notice = w.banner("plain", self.message); self.notice.hide()
        lay.addWidget(self.notice)
        self.not_yet = NotYet(room); lay.addWidget(self.not_yet)

        self.view = JobView("Music", "Stopping changes nothing of yours.")
        self.view.title.setProperty("h", "2")
        self.view.layout().takeAt(self.view.layout().count() - 1)                 # its stretch belongs to a page of its own
        self.view.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.view.ended.connect(self._ended)
        self.view.try_again.connect(lambda: self._again and self._again())
        self.view.back.connect(self._job_closed)

        self.folder_card = w.Box("card")
        self.folder_text = w.label("", size="small", tone="dim")
        self.choose = w.button("Choose a folder", on=self.choose_folder, name="music_choose")
        self.make_folder = w.button("Make a music folder", on=self.make_a_folder, name="music_make_folder")
        self.look = w.button("Look again", on=self.look_again, name="music_look")
        self.add_btn = w.button("Add a track", on=self.add_a_track, name="music_add")
        self.track_list = w.col(spacing=4)
        self.form_place = w.col(spacing=0); self.form_place.hide()
        self.folder_card.add(w.label("1. Your music", h=2), self.folder_text,
                             w.flow(self.look, self.add_btn, self.choose, self.make_folder), self.form_place, self.track_list)
        self.shown_all = set()
        lay.addWidget(self.folder_card)

        self.free_card, self._signs = FreeMusicCard(self), set()
        lay.addWidget(self.free_card)

        self.where_card = w.Box("card")
        self.adders = {}
        for role, words in (("opening", "At the opening"), ("ending", "At the ending"), ("whole", "Under the whole talk"), ("bed", "Under some words")):
            b = w.button(words, on=lambda r=role: self.add_cue(r), name="music_add_" + role)
            b.setAccessibleName("Add music: " + words.lower()); self.adders[role] = b
        self.where_note = w.label("", size="small", tone="dim")
        self.bring = combo("music_bring", "Version to bring the music over from")
        self.bring_btn = w.button("Bring over", on=self.bring_over, name="music_bring_over")
        self.bring_row = w.row((w.label("You chose music for another version.", size="small"), 1), (self.bring, 1), self.bring_btn)
        self.cue_list = w.col(spacing=12)
        self.where_card.add(w.label("2. Where it plays", h=2), self.where_note, w.flow(*self.adders.values()), self.bring_row, self.cue_list)
        self.heard = w.banner("ok")
        self.heard_words = w.label("", h=3)
        self.heard_play = w.button("Play", on=self._play_heard, name="heard_play")
        self.heard_seek = named(QSlider(Qt.Horizontal), "heard_seek", "Place in the short piece")
        self.heard_seek.setRange(0, 0); self.heard_seek.installEventFilter(self.no_wheel)
        self.heard_seek.sliderMoved.connect(lambda ms: self.sound.player.setPosition(ms) if self.sound.key == "heard" else None)
        self.sound.moved.connect(self._heard_moved)
        self.heard.add(self.heard_words, w.row(self.heard_play, (self.heard_seek, 1))); self.heard.hide()
        self.where_card.add(self.heard)
        lay.addWidget(self.where_card)

        self.ai_card = w.Box("card")
        self.ai_btn = w.button("Suggest with my AI", on=self.suggest, name="music_suggest")
        self.ai_list = w.col(spacing=8)
        self.ai_card.add(w.row((w.label("Ideas from your AI", h=2), 1), self.ai_btn),
                         w.label("It reads your captions and the names of your tracks. It cannot hear them. It asks before anything is sent, "
                                 "and nothing is used until you add it.", size="small", tone="dim"), self.ai_list)
        lay.addWidget(self.ai_card)

        self.make_card = w.Box("card")
        self.make = w.button("Make the video with music", "primary", on=self.make_video, name="music_make")
        self.without = w.button("Use the video without music", on=self.use_without, name="music_without")
        self.make_note = w.label("", size="small", tone="dim")
        self.with_pictures = named(QCheckBox("Include my pictures"), "with_pictures", "Include my pictures")
        self.with_pictures.toggled.connect(lambda _: self._show_make())
        self.result = w.col(spacing=4)
        self.make_card.add(w.label("3. Make the video", h=2), self.with_pictures, self.make_note, w.label(CLAIMS, size="small"),
                           w.flow(self.make, self.without), self.result)
        lay.addWidget(self.make_card)
        lay.addStretch(1)
        self.view.hide(); lay.insertWidget(lay.indexOf(self.folder_card) + 1, self.view)
        self.parts = (self.folder_card, self.free_card, self.where_card, self.ai_card, self.make_card)

    @property
    def project(self): return self.room.project

    # ---------------------------------------------------------------- coming and going
    def open(self, folder):
        """Show one version. Asked again while a job of this page runs, it stays as it is."""
        if self.view.running(): return
        self.sound.stop(); self.free_card.stop(); self._forget_heard(); self.view.reset(); self.view.hide(); self.say(""); self._close_form()
        old = self.info
        self.info, self.locked, self.cues, self.tracks, self.selected, self._keep_old = None, "", [], None, None, False
        self.heading.setText("Music for " + versions.label(folder))
        try: self.info = mc.edit_info(self.project, folder)
        except mc.Refused as e: self.say(str(e), "warn")
        for part in self.parts: part.setVisible(self.info is not None)
        self.free_card.setVisible(self.info is not None and not self.services.fake)          # the preview asks nobody
        if self.info is None: self.not_yet.hide(); return
        if old is None or old.path != self.info.path: self.outcome = []; self.shown_all = set()
        self.folder = mc.folder_in_use(self.services.settings.get("music.folder"))
        self._load_tracks(); self._load_pictures()
        note = ""
        try: self.cues, note, self._keep_old = mc.read_choices(self.info.path, self.info.length, self.folder)
        except mc.Refused as e: self.locked = str(e); self.say(self.locked, "warn")
        notes = [note] if note else []
        notes += ["%s: %s It is left out of the video for now." % (mc.title(c["track"]), self.why_not(c)) for c in self.cues if self.why_not(c)]
        if notes: self.say("\n".join(notes), "warn")
        self.refresh(); self.free_card.open()

    def refresh(self):
        self.not_yet.show_for(self.project if self.info else None, self.info and self.info.folder)
        if self.info is None: return
        self._show_folder(); self._show_cues(); self._show_ideas(); self._show_make()

    def _load_pictures(self):
        """The tick, and what the picture libraries will be asked for when it is on."""
        e, there = self.project.edit(self.info.folder) or {}, mc.has_pictures(self.info.path)
        chosen = pc.Choices(self.info.path, self.info.video) if there else None
        names = [os.path.splitext(os.path.basename(v["file"]))[0] for v in (e.get("videos") or {}).values()]
        fresh = there and all(up_to_date(self.info.path, n) for n in names)          # then the pictures are laid already
        self._pictures = " " + chosen.downloads() if there and chosen.approved and not fresh else ""
        self.with_pictures.blockSignals(True)
        self.with_pictures.setVisible(there); self.with_pictures.setChecked(there and mc.included(e, "broll"))
        self.with_pictures.blockSignals(False)

    def running(self): return self.view.running()

    def copies(self): return list(self._copies)

    # ---------------------------------------------------------------- what the Edit room asks of this page
    def info_folder(self): return os.path.basename(self.info.path) if self.info is not None else self.room.shown_edit

    def said(self): return list(self.outcome)

    def away_words(self, job, status):
        if job is not self.last_job: return None
        title = versions.label(self.info_folder())
        good, bad = {"music_apply": ("%s with music is ready. Open Edit to watch or export it." % title, "The music could not be added to %s." % title),
                     "music_find": ("The ideas for music are there.", "The search for music ideas did not work."),
                     "music_preview": ("The music is ready to be heard.", "The music could not be prepared for listening."),
                     "music_list": ("The music folder has been read.", "The music folder could not be read.")}.get(self._kind, ("The Music page is ready.", "The Music page's job did not work."))
        return good + ("" if "Open Edit" in good else " Open Edit to see it.") if status == "done" else bad + " Open Edit to see why."

    def leaving(self):
        """The page is left. The choices were already saved; the sound stops."""
        self.sound.stop(); self.free_card.stop()
        if self.info is not None and self.project is not None: self._save()

    def leaving_app(self):
        self.sound.stop(); self.free_card.stop()
        if self.view.running(): self.view.cancel()

    def hideEvent(self, event):
        self.sound.stop(); super().hideEvent(event)

    def _go_back(self):
        self.leaving(); self.back.emit()

    def say(self, text, kind="plain"):
        self.message.setText(text); self.notice.set_style("banner", kind); self.notice.setVisible(bool(text))
        if text: self._into_view(self.notice)

    def _into_view(self, thing):
        def scroll():
            area = self.parentWidget()
            while area is not None and not isinstance(area, QScrollArea): area = area.parentWidget()
            if area is not None and thing is self._wanted and isValid(thing) and thing.isVisible(): area.ensureWidgetVisible(thing, 0, 24)
        self._wanted = thing
        for ms in (50, 250): QTimer.singleShot(ms, self, scroll)       # a long page takes more than one turn to lay itself out

    # ---------------------------------------------------------------- 1. the folder
    def _show_folder(self):
        have = bool(self.folder) and os.path.isdir(self.folder)
        if have: self.folder_text.setText(w.path_words(self.folder))
        elif self.folder: self.folder_text.setText("Your music folder is not there now: %s. If it is on another drive, plug that in." % w.path_words(self.folder))
        else: self.folder_text.setText("Pick the folder where your music is, or let the Studio make one. No music of your own? "
                                       "Look for free music below.")
        for b in (self.look, self.add_btn): b.setVisible(have)
        self.choose.setText("Use another folder" if self.folder else "Choose a folder")
        self.make_folder.setVisible(not have)
        self.look.setText("Look again" if self.tracks else "Look in this folder")
        w.set_kind(self.look, None if self.tracks else "primary")
        lay = self.track_list.layout()
        w.clear_layout(lay)
        self.play_buttons = {}
        if not have or self.tracks is None: return
        if not self.tracks.rows: lay.addWidget(w.label("There are no tracks in this folder yet. Look for free music below, or press Add a track for a file of your own.", size="small")); return
        bad = len(self.tracks.rows) - len(self.tracks.good)
        if bad: lay.addWidget(w.label("%d of %d tracks cannot be used yet. Each needs a few words about where it came from." % (bad, len(self.tracks.rows)), size="small", tone="warn"))
        for mood, rows in self.tracks.by_mood():
            words = MOOD_WORDS.get(mood, mood[:1].upper() + mood[1:])
            lay.addWidget(w.label(words, h=3))
            shown = rows if mood in self.shown_all else rows[:FEW]
            for t in shown: lay.addWidget(self._track_row(t))
            if len(shown) < len(rows):
                b = w.button("Show all %d" % len(rows), small=True, on=lambda m=mood: self._show_all(m), name="tracks_all")
                b.setAccessibleName("Show all %d tracks in %s" % (len(rows), words)); lay.addWidget(b)
        self._show_playing()

    def _show_all(self, mood):
        self.shown_all.add(mood); self._show_folder()

    def _track_row(self, t):
        name = mc.title(t["rel"])
        play = w.button("Play", small=True, on=lambda: self.play_track(t["rel"]), name="track_play")
        play.setMinimumWidth(68)
        self.play_buttons[t["rel"]] = play
        words = w.label(name)
        middle = w.col(words, spacing=0)
        if t["refused"]: middle.layout().addWidget(w.label(t["refused"][:1].upper() + t["refused"][1:], size="small", tone="warn"))
        note = w.button("Fix this" if t["refused"] else "Note", small=True, on=lambda: self.open_form(t["rel"]), name="track_note")
        note.setMinimumWidth(84)
        note.setAccessibleName(("Fix the note of " if t["refused"] else "Show the note of ") + name)
        return w.row(play, (middle, 1), w.label(w.clock(t["seconds"]) if t["seconds"] else "", size="small", tone="dim", wrap=False), note, margins=(0, 2, 0, 2))

    def _load_tracks(self):
        self.tracks = mc.load_tracks(self.info.path, "" if self.services.fake else self.folder)
        if self.services.fake and self.tracks: self.folder = self.tracks.folder         # the preview lists made-up tracks of its own
        self._signs = {fm.sign(mc.read_note(t["file"])) for t in self.tracks.rows} if self.tracks else set()
        self.free_card._show()

    def choose_folder(self):
        folder = self.services.pick_folder("Choose your music folder")
        if folder: self._use_folder(folder); self.look_again()

    def _use_folder(self, folder):
        self.folder = os.path.abspath(folder)
        self.services.settings.set("music.folder", self.folder)
        self._load_tracks()
        for c in self.cues: c["file"] = mc.found_file(c, self.folder)
        self._save(); self.refresh()

    def make_a_folder(self):
        def ready(result):
            self._use_folder(result.get("folder") or self.folder or mc.default_folder())
            self.say("Your music folder is ready. Press Add a track to put your first one in it.", "ok")
        self._start("music_find", dict({"make_folder": True}, **({"folder": self.folder} if self.folder else {})),
                    "Making your music folder", self.folder_card, ready, self.make_a_folder)

    def look_again(self, then=None):
        def looked(_result):
            self._load_tracks()
            if self.tracks is None: self.say("The Studio looked in the folder, but the list could not be read. Try again.", "warn")
            for c in self.cues: c["file"] = mc.found_file(c, self.folder)
            self._save(); self.refresh()
            if callable(then) and self.tracks is not None: then()
        self._start("music_list", dict({"edit": self.info.folder}, **({"folder": self.folder} if self.folder else {})),
                    "Listening to your music", self.folder_card, looked, self.look_again)

    def _pick_sound(self):
        from PySide6.QtCore import QStandardPaths
        place = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation)
        path, _ = QFileDialog.getOpenFileName(self, "Add a track", place, "Sound (*%s)" % " *".join(mc.SOUNDS))
        return path

    def add_a_track(self):
        path = self.pick_sound()
        if not path: return
        self._close_form()
        mood = combo("add_mood", "Mood of the track")
        fill(mood, [(m[:1].upper() + m[1:], m) for m in list(dict.fromkeys(mc.moods(self.folder) + list(mc.MOODS)))], "calm")
        mood.installEventFilter(self.no_wheel)
        copy = w.button("Copy it in", "primary", on=lambda: self._copy_in(path, mood.currentData(), copy), name="add_copy")
        self._show_form(w.banner("plain", w.label("Which mood fits \"%s\"?" % mc.title(path), h=3),
                                 w.label("A copy goes in that folder. Your own file is not moved.", size="small", tone="dim"), mood,
                                 w.flow(copy, w.button("Cancel", on=self._close_form, name="add_cancel"))))

    def _copy_in(self, path, mood, button):
        button.setEnabled(False)
        folder, page = self.folder, self.info

        def done(rel, problem):
            if self.info is not page or self.folder != folder: return
            if problem or not rel:
                if isValid(button): button.setEnabled(True)            # Cancel took it away
                self.say(problem if isinstance(problem, str) and problem.endswith(".") else "The track could not be copied. " + problem, "warn"); return
            self.open_form(rel)
        copy = w.Work(lambda: mc.add_track(path, folder, mood), self)

        def copied():
            self._copies.remove(copy); copy.deleteLater()
        self._copies.append(copy)
        copy.done.connect(done); copy.finished.connect(copied); copy.start()

    def _show_form(self, form):
        w.clear_layout(self.form_place.layout())
        self.form_place.layout().addWidget(form); self.form_place.show(); self._into_view(form)

    def _close_form(self):
        w.clear_layout(self.form_place.layout()); self.form_place.hide(); self.form = None

    def open_form(self, rel):
        t = self.tracks.get(rel) if self.tracks else None
        self.form = NoteForm(self.folder, t["rel"] if t else rel, t["refused"] if t else "", mc.licences())
        self.form.licence.installEventFilter(self.no_wheel)
        self.form.closed.connect(self._close_form); self.form.saved.connect(self._note_saved)
        self._show_form(self.form); self.form.licence.setFocus()

    def _note_saved(self, _rel):
        self._close_form()
        if self._why_wait(): self.say("The note is saved. Press Look again when the Studio is free.", "ok")
        else: self.look_again()

    # ---------------------------------------------------------------- free music
    def notes(self):
        """What the notes of the tracks in the folder say, to know a piece that is there already."""
        return self._signs

    def free_folder(self):
        """Where a piece goes. The folder is made when the person has none yet."""
        if self.folder and not os.path.isdir(self.folder): raise mc.Refused("Your music folder is not there now. Choose another folder first.")
        if not self.folder:
            folder = mc.default_folder(); os.makedirs(folder, exist_ok=True)
            self.folder = folder; self.services.settings.set("music.folder", folder)
        return self.folder

    def free_used(self, piece, rel, folder):
        if self.info is None or self.folder != folder: return                  # it is in the folder that was asked for
        self._signs.add((piece.page, piece.credit))
        words = '"%s" is in your music, with its license and its credit line.' % mc.title(rel)
        if self.isVisible() and not self._why_wait():
            self.look_again(lambda: (self.say(words + " Now choose where it plays.", "ok"), self._into_view(self.where_card)))
        else: self._show_folder(); self.say(words + " Press Look again when no job is running. Then choose where it plays.", "ok")

    # ---------------------------------------------------------------- sound
    def play_track(self, rel):
        if self.sound.key == ("track", rel): self.sound.stop(); return
        t = self.tracks.get(rel) if self.tracks else None
        file = t["file"] if t else mc.track_path(self.folder, rel)
        if self.notice.isVisible(): self.say("")
        self.sound.play(("track", rel), file)

    def _show_playing(self):
        for rel, b in getattr(self, "play_buttons", {}).items():
            on = self.sound.key == ("track", rel)
            b.setText("Stop" if on else "Play"); b.setAccessibleName(("Stop " if on else "Play ") + mc.title(rel))
        for card in self.cards: card.play.setText("Stop the track" if self.sound.key == ("track", card.cue["track"]) else "Play the track")
        self.free_card._labels()
        self.heard_play.setText("Stop" if self.sound.key == "heard" else "Play")
        if self.sound.key != "heard": self.heard_seek.setValue(0)

    # ---------------------------------------------------------------- 2. where it plays, and 3. how loud
    def why_not(self, cue):
        """Why this piece cannot go into the video now, or ""."""
        t = self.tracks.get(cue["track"]) if self.tracks else None
        if t and t["refused"]: return "This track cannot be used yet. " + t["refused"][:1].upper() + t["refused"][1:].rstrip(".") + "."
        file = mc.found_file(cue, self.folder)
        return "" if file else "This track is no longer in your music folder."

    def _save(self):
        if self.locked: return
        for c in self.cues: c["file"] = mc.found_file(c, self.folder) or c["file"]
        try:
            if mc.save_choices(self.info, self.folder, self.cues, lambda c: not self.why_not(c), self._keep_old): self._keep_old = False
        except (OSError, mc.Refused) as e: self.say(str(e) if isinstance(e, mc.Refused) else "Your music choices could not be saved. Check that the disk is not full.", "bad")

    def _show_cues(self):
        ready = bool(self.tracks and self.tracks.good) and not self.locked
        for b in self.adders.values(): b.setEnabled(ready)
        self.where_note.setText("Pick a place. You can change the track, the times and the loudness afterwards." if ready else
                                "First choose a track: find free music above, or add one of your own.")
        others = mc.others_with_music(self.project, self.info.folder) if not self.locked else []
        fill(self.bring, [(versions.label(n), n) for n in others], others[0] if others else None)
        self.bring.setVisible(len(others) > 1)
        self.bring_btn.setText("Bring over from " + versions.label(others[0]) if len(others) == 1 else "Bring over")
        self.bring_row.setVisible(bool(others) and not self.cues)
        w.clear_layout(self.cue_list.layout())
        self.cards = []
        for cue in self.cues:
            card = CueCard(self, cue)
            card.set_open(cue is self.selected); card.setEnabled(not self.locked)
            self.cards.append(card); self.cue_list.layout().addWidget(card)
        for role in ("opening", "ending", "whole"):
            self.adders[role].setEnabled(ready and not any(c["role"] == role for c in self.cues))

    def _changed(self, rebuild=True):
        """After any choice: saved at once, and what was heard or made before is no longer the latest."""
        self._save(); self._forget_heard()
        if rebuild: self._show_cues()
        self._show_make()

    def add_cue(self, role):
        track = self.tracks.for_role(role)
        try: cue = mc.new_cue(role, track, self.info, self.cues); cues = mc.place(self.cues, cue)
        except mc.Refused as e: self.say(str(e), "warn"); return
        self.say("")
        self.cues, self.selected = cues, cue
        self._changed()
        card = next(c for c in self.cards if c.cue is cue)
        card.track.setFocus(); self._into_view(card.head)

    def open_card(self, card):
        on = not card.inside.isVisibleTo(card)
        self.selected = card.cue if on else None
        for c in self.cards: c.set_open(on and c is card)
        if on: self._into_view(card.head)

    def remove(self, card):
        self.cues, self.selected = mc.take_out(self.cues, card.cue), None
        self._changed()
        next((b for b in self.adders.values() if b.isEnabled()), self.back_btn).setFocus()

    def change(self, card, new):
        """One control was used. The card stays, so the keyboard stays where it is."""
        new = mc.clean(new, self.info.length)
        # Music for the whole talk may make room, so other cues can come back changed: each carries its number through it.
        numbered = [dict(c, number=i) for i, c in enumerate(self.cues)]
        here = next(i for i, c in enumerate(self.cues) if c is card.cue)
        try:
            if new is None: raise mc.Refused("Music has to play for at least one second.")
            cues = mc.place(mc.take_out(numbered, numbered[here]), new)
        except mc.Refused as e:
            self.say(str(e), "warn"); card.show_cue(); return
        if self.notice.isVisible(): self.say("")
        now = {c.pop("number", here): c for c in cues}
        was = {id(c): now[i] for i, c in enumerate(self.cues)}
        if self.selected is not None: self.selected = was.get(id(self.selected))
        for each in self.cards: each.cue = was[id(each.cue)]
        self.cues = cues
        for other in self.cards:
            if other is not card: other.show_cue()
        card.show_cue(); self._changed(rebuild=False)

    def bring_over(self):
        name = self.bring.currentData()
        try: old = mc.edit_info(self.project, name); cues = mc.load_choices(old.path, old.length, self.folder)
        except mc.Refused as e: self.say(str(e), "warn"); return
        self.cues, missed = mc.bring_over(old, cues, self.info, self.cues)
        self.selected = None
        self._changed()
        came = len(cues) - len(missed)
        text = "%d of %d pieces came over from %s." % (came, len(cues), versions.label(name))
        for cue, why in missed: text += "\nNot placed: %s, %s, %s to %s. %s" % (mc.title(cue["track"]), mc.ROLES[cue["role"]].lower(), mc.when(cue["t0"]), mc.when(cue["t1"]), why)
        self.say(text, "warn" if missed else "ok")

    # ---------------------------------------------------------------- 4. hear it
    def hear(self, card):
        why = self.why_not(card.cue)
        if why: self.say(why, "warn"); return
        self._save(); cue = card.cue
        t0, t1 = mc.preview_span(cue, self.info)

        def ready(result):
            file = self.project.path(result.get("sound") or "")
            if not result.get("sound") or not os.path.isfile(file): self.say("The short piece was made, but its file is not there. Try again.", "warn"); return
            self._heard = file
            self.heard_words.setText("%s, %s to %s, with your voice" % (mc.title(cue["track"]), mc.when(t0), mc.when(t1)))
            self.heard.show(); self._into_view(self.heard)
            if self.isVisible(): self._play_heard()                # in another room nobody asked for a sound now
        self._start("music_preview", {"edit": self.info.folder, "video": self.info.video, "t0": t0, "t1": t1},
                    "Making a short piece to hear", self.where_card, ready, lambda: self.hear(card))

    def _play_heard(self):
        if self.sound.key == "heard": self.sound.stop(); return
        if self._heard: self.sound.play("heard", self._heard)

    def _heard_moved(self, ms, total):
        if self.sound.key == "heard" and not self.heard_seek.isSliderDown():
            self.heard_seek.setRange(0, max(0, total)); self.heard_seek.setValue(ms)

    def _forget_heard(self):
        if self.sound.key == "heard": self.sound.stop()
        self._heard = None; self.heard.hide()

    # ---------------------------------------------------------------- 5. ideas from the AI
    def suggest(self):
        def answered(result):
            if result.get("sent") is False: self.say("Nothing was sent."); return
            self._show_ideas(); self._into_view(self.ai_list)
            if not mc.load_suggestions(self.info)[0] and not mc.load_searches(self.info): self.say("Your AI suggested no music for this video. You can still look for some yourself: see Find free music above.")
        self._start("music_find", dict({"edit": self.info.folder, "video": self.info.video}, free=True, **({"folder": self.folder} if self.folder else {})),
                    "Asking your AI about music", self.ai_card, answered, self.suggest)

    def _show_ideas(self):
        self.ai_card.setVisible(self.services.providers.ai_on())
        self.ai_btn.setEnabled(not self.locked)
        self.free_card.show_ideas(mc.load_searches(self.info) if self.services.providers.ai_on() else [])
        lay = self.ai_list.layout(); w.clear_layout(lay)
        ideas, note = mc.load_suggestions(self.info)
        if note and (ideas or mc.load_searches(self.info)): lay.addWidget(w.label("Your AI says: " + note, size="small"))
        for cue in ideas:
            track = self.tracks.get(cue["track"]) if self.tracks else None
            used = any(c["track"] == cue["track"] and c["role"] == cue["role"] and c["t0"] < cue["t1"] and c["t1"] > cue["t0"] for c in self.cues)
            why = "" if track and not track["refused"] else "This track is not in your list, so it cannot be used."
            b = w.button("Added" if used else "Add this", small=True, on=lambda c=cue: self.add_idea(c), name="idea_add")
            b.setEnabled(not used and not why and not self.locked); b.setAccessibleName("Add the idea: %s, %s" % (mc.ROLES[cue["role"]], mc.title(cue["track"])))
            words = w.col(w.label("%s  ·  %s  ·  %s to %s" % (mc.ROLES[cue["role"]], mc.title(cue["track"]), mc.when(cue["t0"]), mc.when(cue["t1"]))),
                          w.label(why or cue["why"] or "No reason was given.", size="small", tone="warn" if why else "dim"), spacing=2)
            lay.addWidget(w.row((words, 1), b))

    def add_idea(self, idea):
        cue = {k: v for k, v in idea.items() if k != "why"}
        track = self.tracks.get(cue["track"])
        cue.update(track=track["rel"], file=track["file"])
        try: cues = mc.place(self.cues, cue)
        except mc.Refused as e: self.say(str(e), "warn"); return
        self.cues, self.selected = cues, None
        self._changed(); self._show_ideas()

    # ---------------------------------------------------------------- 6. the video
    def _with_music(self):
        return [s for s in self.info.shapes if "music" in str(((self.project.edit(self.info.folder) or {}).get("accepted") or {}).get(s) or "")]

    def _show_make(self):
        e = self.project.edit(self.info.folder) or {}
        sample = e.get("stand_in") and not self.services.fake
        usable = [c for c in self.cues if not self.why_not(c)]
        on = self._with_music()
        self.make.setEnabled(bool(usable) and not self.locked and not sample)
        self.without.setVisible(bool(on))
        shapes = " and the ".join(SHAPE_SHORT[s] for s in self.info.shapes)
        text = ("This is a sample, so no video with music can be made from it." if sample else
                "Pick at least one place for music first." if not usable else
                "%d piece%s of music, for the %s video.%s" % (len(usable), "" if len(usable) == 1 else "s", shapes,
                                                            " Your pictures are in it too." + self._pictures if self._pictures_on() else ""))
        if on:
            old = False
            for s in on:
                file = self.project.path(states.variant_file(e["videos"][s]["file"], e["accepted"][s]))
                try: old = old or os.path.getmtime(file) < os.path.getmtime(mc.choices_file(self.info.path))
                except OSError: pass
            text += " You changed the music since the video was made. Make it again to hear the change." if old else " The video with music is the one in use."
        self.make_note.setText(text)
        w.clear_layout(self.result.layout())
        for i, line in enumerate(self.outcome if on else []):
            self.result.layout().addWidget(w.label(line, size="small", tone=None if i == 0 else "warn"))

    def _pictures_on(self): return self.with_pictures.isChecked() and mc.has_pictures(self.info.path)

    def make_video(self, shapes=None):
        self._save(); shapes = [s for s in self.info.shapes if not shapes or s in shapes]
        pictures = self._pictures_on()

        def done(result):
            folder, each, variant = self.info.folder, result.get("variants") or {}, result.get("variant") or ("broll_music" if pictures else "music")
            made = [s for s in shapes if s in (result.get("videos") or {})]
            try:
                for shape in made: self.project.accept(folder, shape, each.get(shape) or variant)
            except (ProjectError, OSError) as e: self._not_switched(e); return
            self.outcome = mc.outcome(self.project.path, result, self.view.notes)
            left = [SHAPE_SHORT[s] for s in shapes if s not in made]
            if left: self.outcome.insert(1, "The %s video was not made with music." % " and the ".join(left))
            self.room.win.project_changed(); self._show_make()
            if made: self.made.emit(folder)
            else: self.stopped.emit()
        self._start("music_apply", {"edit": self.info.folder, "shapes": shapes, "pictures": pictures},
                    "Making the video with music", self.make_card, done, lambda: self.make_video(shapes))

    def _not_switched(self, e):
        self.say(str(e) if isinstance(e, ProjectError) else "The Studio could not switch to that video. %s." % (e.strerror or "The disk refused"), "bad"); self.stopped.emit()

    def use_without(self):
        if self._why_wait(): self.say(self._why_wait(), "warn"); return
        e = self.project.edit(self.info.folder)
        try:
            for shape in self._with_music():
                pictures = states.variant_file(e["videos"][shape]["file"], "broll")
                keep = e["accepted"][shape] == "broll_music" and os.path.isfile(self.project.path(pictures))
                self.project.accept(self.info.folder, shape, "broll" if keep else "plain")
        except (ProjectError, OSError) as err: self._not_switched(err); return
        self.outcome = []                                     # it told of the video that is not in use now
        self.sound.stop(); self.room.win.project_changed(); self._show_make()
        self.made.emit(self.info.folder)

    # ---------------------------------------------------------------- jobs
    def _why_wait(self):
        busy = self.view.running() or self.services.job_busy() or self.room.win.job_room is not None
        return "Wait until the current job finishes." if busy else ""

    def _start(self, kind, params, words, card, after, again):
        """One job, shown right under the part it belongs to."""
        self.sound.stop()
        if self._why_wait(): self.say(self._why_wait(), "warn"); return
        self.say(""); self._forget_heard()
        try: job = self.services.start_job(kind, params, self.project.folder)
        except Exception as e: self.say("Could not start this job. %s" % e, "warn"); return
        self.job, self._kind, self._after, self._again = job, kind, after, again
        self.last_job = job
        self.lay.removeWidget(self.view); self.lay.insertWidget(self.lay.indexOf(card) + 1, self.view)
        self.view.title.setText(words); self.view.show()
        for part in self.parts: part.setEnabled(False)
        self.view.watch(job); self.room.win.job_started(self.room, job)
        self.back_btn.setEnabled(False)                       # its question and Stop are here
        self._into_view(self.view)

    def _ended(self, status, _reason, result):
        for part in (*self.parts, self.back_btn): part.setEnabled(True)
        job, self.job = self.job, None
        if job is not None:
            if self._kind == "music_apply": self.project.record_job(job.id, self._kind, status)
            self.room.win.job_ended(self.room, job, status)
        if status != "done":
            self.stopped.emit()
            self.view.kept_text.setText("Your choices and your finished video are as they were.")
            if status == "cancelled": self.view.end_text.setText("Your choices are kept.")
            self._into_view(self.view); return
        self.view.hide()
        if self._kind == "music_apply" and self.services.settings.get("app.chime", True): QApplication.beep()
        self._after(result if isinstance(result, dict) else {})
        if self._kind in ("music_find", "music_preview") and self.view.warnings(): self.say("\n".join(self.view.warnings()), "warn")

    def _job_closed(self):
        self.view.reset(); self.view.hide()
