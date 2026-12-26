"""The Music page, offscreen, with made-up tracks. No sound is played and no job is run. SPDX-License-Identifier: GPL-3.0-or-later"""
from contextlib import contextmanager
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QLineEdit, QSlider, QWidget

from studio.rooms import music_choices as mc, music_page
from studio.shell import services, theme, widgets as w
from test_music_choices import LICENCES, make_folder, make_project, write_tracks


class Job(QObject):
    step = Signal(int, int, str); sub = Signal(int, int, str); eta = Signal(int); note = Signal(str, str); ask = Signal(str, object)
    artifact = Signal(str, str); not_answering = Signal(bool); finished = Signal(str, str, object)
    id = "job-1"
    def cancel(self): self.finished.emit("cancelled", "", None)
    def answer(self, *_): pass


class Win(QWidget):
    def __init__(self):
        super().__init__(); self.setObjectName("page"); self.job_room, self.said = None, []
    def say(self, text, kind="plain"): self.said.append(text)
    def job_started(self, room, job): self.job_room = room
    def job_ended(self, room, job, status): self.job_room = None
    def project_changed(self): pass


class Room:
    chosen_since = staticmethod(lambda p, version: [])


class Player(music_page.Sound):
    """Remembers what would be heard."""
    log = None
    def play(self, key, file):
        self.stop(); self.key = key; self.log.append(file); self.changed.emit(); return True
    def stop(self):
        if self.key is not None: self.key = None; self.log.append("stop"); self.changed.emit()


class World:
    def ideas(self):
        d = Path(self.p.path("edit_v002/music")); d.mkdir(exist_ok=True)
        cue = lambda role, t0, t1, rel, why: {"t0": t0, "t1": t1, "track": rel, "file": "", "role": role, "why": why, "mood": "", "seconds": 60, "under": 24}
        (d / "music.json").write_text(json.dumps({"version": 2, "video": "x", "length": 19, "folder": "", "note": "I could not hear the tracks.", "cues": [
            cue("opening", 0, 3.7, "intro/Morning Bells.mp3", "It sets a bright mood before the first point."),
            cue("ending", 11.2, 19, "ending/Last Light.mp3", "It carries the goodbye."), cue("bed", 4.1, 6.8, "calm/Gone.mp3", "Calm.")]}))
    def page_ideas(self): return mc.load_suggestions(self.page.info)[0]
    def finish(self, result=None, status="done", why=""): self.job.finished.emit(status, why, result)
    def finish_preview(self):
        Path(self.p.path("edit_v002/music")).mkdir(exist_ok=True); Path(self.p.path("edit_v002/music/preview.wav")).write_bytes(b"x")
        self.finish({"sound": "edit_v002/music/preview.wav"})
    def saved(self): return json.loads(Path(mc.choices_file(self.p.path("edit_v002"))).read_text(encoding="utf-8"))
    def button(self, name): return next(b for b in self.page.findChildren(QAbstractButton, name) if b.isVisibleTo(self.page))


@contextmanager
def world(root, listed=True):
    x = World()
    x.app = QApplication.instance() or QApplication([])
    old_player, old_rows = music_page.Sound, mc.licences
    x.heard = Player.log = []
    music_page.Sound = Player
    mc.licences = lambda path=None: [r for r in LICENCES["licences"] if r["music"]]
    x.p = make_project(root); x.folder = make_folder(root)
    if listed: write_tracks(x.p, "edit_v002", x.folder)
    x.svc = services.default(speed=0); x.svc.fake = False; x.svc.providers.ai_on = lambda: False; x.svc.job_busy = lambda: False
    x.svc.settings.set("music.folder", str(x.folder)); x.svc.settings.set("app.chime", False)
    x.calls, x.accepted = [], []
    def start(kind, params, project):
        x.job = Job(); x.calls.append((kind, params)); return x.job
    x.svc.start_job = start
    def accept(folder, shape, variant):
        x.accepted.append((folder, shape, variant)); x.p.edit(folder).setdefault("accepted", {})[shape] = variant; x.p.save()
    x.p.accept = accept
    x.win = Win(); x.room = Room(); x.room.project, x.room.services, x.room.win = x.p, x.svc, x.win
    x.page = music_page.MusicPage(x.room); x.made = []; x.page.made.connect(x.made.append)
    x.area = w.scroll_page(x.page)
    from PySide6.QtWidgets import QVBoxLayout
    lay = QVBoxLayout(x.win); lay.setContentsMargins(0, 0, 0, 0); lay.addWidget(x.area)
    try: yield x
    finally:
        music_page.Sound, mc.licences = old_player, old_rows
        x.win.close(); x.win.deleteLater(); x.app.processEvents()


@pytest.fixture
def x(tmp_path):
    with world(tmp_path) as got:
        got.page.open("edit_v002"); yield got


def texts(widget): return "\n".join(l.text() for l in widget.findChildren(QLabel) if l.isVisibleTo(widget))


def test_the_page_without_any_ai_places_and_saves_music(x):
    page = x.page
    assert "Slow River" in texts(page.folder_card) and "1 of 4 tracks cannot be used yet" in texts(page.folder_card)
    assert not page.ai_card.isVisibleTo(page) and not page.make.isEnabled()
    QTest.mouseClick(page.adders["opening"], Qt.LeftButton)
    c = x.saved()["approved"][0]
    assert (c["track"], c["role"], c["t0"], c["t1"], c["under"], c["gap"]) == ("intro/Morning Bells.mp3", "opening", 0, 3.7, 20, 14)     # the track lasts 6 s
    assert c["file"] == str(x.folder / "intro/Morning Bells.mp3") and page.make.isEnabled() and not page.adders["opening"].isEnabled()
    card = page.cards[0]
    QTest.mouseClick(x.button("cue_end_line+"), Qt.LeftButton); assert x.saved()["approved"][0]["t1"] == 6.8
    QTest.mouseClick(x.button("cue_end_line-"), Qt.LeftButton); assert x.saved()["approved"][0]["t1"] == 3.7
    QTest.mouseClick(x.button("cue_end_+"), Qt.LeftButton); assert x.saved()["approved"][0]["t1"] == 4.2
    card.under.setValue(-12); c = x.saved()["approved"][0]
    assert c["under"] == 12 and c["gap"] == 12 and card.under_words.text() == "Louder" and "12 dB quieter" in card.under_number.text()
    assert card.close.isVisibleTo(card)
    card.dips.click(); assert x.saved()["approved"][0]["dips"] is False and not card.gap_part.isVisibleTo(card)
    card.track.setCurrentIndex(card.track.findData("calm/Slow River.mp3")); assert x.saved()["approved"][0]["track"] == "calm/Slow River.mp3"
    assert page.cards[0] is card                                     # the card stays, and so does the keyboard's place
    page.open("edit_v002"); assert len(page.cards) == 1 and page.cues[0]["under"] == 12
    QTest.mouseClick(x.button("cue_remove"), Qt.LeftButton); assert x.saved()["approved"] == [] and not page.make.isEnabled()


def test_whole_talk_repeats_a_short_track_and_makes_room(x):
    page = x.page
    page.add_cue("whole"); card = page.cards[0]
    card.track.setCurrentIndex(card.track.findData("intro/Morning Bells.mp3"))
    assert x.saved()["approved"][0]["loop"] is True and card.loop.isVisibleTo(card)
    card.loop.click(); assert "stops before the end" in card.trouble.text()
    page.add_cue("opening")
    assert [(c["role"], c["t0"]) for c in page.cues] == [("opening", 0), ("whole", 3.7)]
    opening = page.cards[0]
    opening._move(True, "line+")
    assert page.cards[1].cue["t0"] == 6.8 == x.saved()["approved"][1]["t0"] and page.cards[1].cue is page.cues[1]
    page.remove(page.cards[0]); assert page.cues[0]["t0"] == 0


def test_a_stretch_is_chosen_by_caption_lines(x):
    page = x.page
    page.add_cue("bed"); card = page.cards[0]
    assert card.first.count() == 4 and "bread" in card.first.itemText(0)
    card.first.setCurrentIndex(1); card.last.setCurrentIndex(2); card.last.activated.emit(2)
    assert [(c["t0"], c["t1"]) for c in x.saved()["approved"]] == [(4.1, 10.8)]
    page.add_cue("opening"); assert [c["t1"] for c in page.cues] == [3.7, 10.8]      # up to the words that have music already
    page.remove(page.cards[0]); card = page.cards[0]; card.first.setCurrentIndex(0); card.first.activated.emit(0)
    page.add_cue("opening"); assert "already plays" in page.message.text() and len(page.cues) == 1


def test_a_refused_track_is_repaired_with_the_form(x):
    page, t = x.page, x.folder / "calm/Paper Boats.mp3"
    before = set(x.folder.rglob("*"))
    page.open_form("calm/Paper Boats.mp3"); f = page.form
    assert [f.licence.itemText(i) for i in range(1, f.licence.count())] == ["CC0 1.0", "CC BY 4.0", "My own work"]
    f.save.click(); assert "license first" in f.message.text()
    f.licence.setCurrentIndex(2); assert f.credit_part.isVisibleTo(f)
    f.source.setText("https://example.org/boats"); f.save.click(); assert "credit line" in f.message.text() and not t.with_suffix(".txt").exists()
    f.credit.setText('"Paper Boats" by Ana'); f.save.click()
    assert t.with_suffix(".txt").read_text(encoding="utf-8") == 'source: https://example.org/boats\nlicense: CC BY 4.0\ncredit: "Paper Boats" by Ana\n'
    assert set(x.folder.rglob("*")) - before == {t.with_suffix(".txt")}
    assert x.calls[-1] == ("music_list", {"edit": "edit_v002", "folder": str(x.folder)})
    write_tracks(x.p, "edit_v002", x.folder, [("calm/Paper Boats.mp3", 61.0, None)]); x.finish({"tracks": 1, "usable": 1})
    assert "cannot be used" not in texts(page.folder_card) and page.adders["bed"].isEnabled()


def test_adding_a_track_copies_it_and_opens_the_form(x, tmp_path):
    mine = tmp_path / "Kettle Song.wav"; mine.write_bytes(b"mine")
    x.page.pick_sound = lambda: str(mine); x.page.add_a_track()
    x.button("add_copy").click(); work, = x.page.copies()
    for _ in range(100):
        if x.page.form: break
        QTest.qWait(20)
    assert (x.folder / "calm/Kettle Song.wav").read_bytes() == b"mine" and mine.is_file()
    assert x.page.form.rel == "calm/Kettle Song.wav"
    x.page.form.licence.setCurrentIndex(3); assert x.page.form.source.text() == "my own recording"


def test_making_and_choosing_the_folder(tmp_path):
    with world(tmp_path, listed=False) as x:
        x.svc.settings.set("music.folder", ""); keep, mc.default_folder = mc.default_folder, lambda: str(tmp_path / "none")
        try:
            x.page.open("edit_v002")
            assert not x.page.adders["opening"].isEnabled() and x.button("music_make_folder")
            x.button("music_make_folder").click(); assert x.calls == [("music_find", {"make_folder": True})]
            x.finish({"folder": str(x.folder)}); assert x.svc.settings.get("music.folder") == str(x.folder)
            assert x.page.look.isVisibleTo(x.page) and "ready" in x.page.message.text()
            x.svc.pick_folder = lambda title: str(x.folder); x.button("music_choose").click()
            assert x.calls[-1][0] == "music_list"
        finally: mc.default_folder = keep


def test_hear_it_asks_for_a_short_piece_and_a_change_makes_it_old(x):
    page = x.page
    x.win.show()
    page.play_track("calm/Slow River.mp3"); assert x.heard == [str(x.folder / "calm/Slow River.mp3")]
    page.add_cue("opening"); page.hear(page.cards[0])
    assert x.heard[-1] == "stop" and x.calls[-1] == ("music_preview", {"edit": "edit_v002", "video": "Talk_take_01_16x9", "t0": 0.0, "t1": 12.0})
    assert not page.where_card.isEnabled() and page.view.running()
    page.make_video(); assert len(x.calls) == 1 and "Wait" in page.message.text()
    x.finish_preview()
    assert page.heard.isVisibleTo(page) and x.heard[-1].endswith("preview.wav") and page.where_card.isEnabled()
    page.play_track("calm/Slow River.mp3"); assert x.heard[-2:] == ["stop", str(x.folder / "calm/Slow River.mp3")]
    page.cards[0].under.setValue(-26); assert not page.heard.isVisibleTo(page)
    page.leaving(); assert x.heard[-1] == "stop"


def test_a_piece_ready_while_the_person_is_elsewhere_is_silent_and_stopping_says_so(x):
    page = x.page; page.add_cue("opening"); page.hear(page.cards[0])
    assert not page.back_btn.isEnabled()                     # the question and Stop stay in reach
    x.finish_preview(); assert page.heard.isVisibleTo(page) and not [h for h in x.heard if h.endswith("preview.wav")] and page.back_btn.isEnabled()
    page.hear(page.cards[0]); page.view.cancel()
    assert "half-made" not in texts(page.view) and "Your choices are kept." in texts(page.view)


def test_a_copy_that_fails_after_cancel(x, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent
    page = x.page; page.pick_sound = lambda: str(tmp_path / "gone.mp3")
    page.add_a_track(); x.button("add_copy").click(); assert len(page.copies()) == 1
    page._close_form(); QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    for _ in range(200):
        if not page.copies(): break
        QTest.qWait(10)
    assert not page.copies() and page.message.text()


def test_a_change_moves_no_other_card(x):
    """Two short sounds that start together: each card keeps its own."""
    page = x.page; page.add_cue("whole")
    one = dict(page.cues[0], role="effect", t0=4.0, t1=6.0, under=20, loop=False)
    page.cues = mc.order(page.cues + [one, dict(one, under=30)]); page._show_cues()
    under = [c.cue["under"] for c in page.cards]; i = next(i for i, c in enumerate(page.cards) if c.cue["role"] == "whole")
    page.cards[i].under.setValue(-22); under[i] = 22
    assert [c.cue["under"] for c in page.cards] == under and all(any(c.cue is q for q in page.cues) for c in page.cards)
    assert all("number" not in c for c in page.cues)


def test_a_disk_that_refuses_the_switch_is_said(x):
    page = x.page; page.add_cue("ending"); page.make_video()
    def refuse(*_): raise PermissionError(13, "Access is denied")
    x.p.accept = refuse; x.finish({"videos": {"16x9": "a.mp4"}, "variant": "music", "warnings": []})
    assert "Access is denied" in page.message.text() and not x.made


def test_no_sound_output_is_said(x, tmp_path, monkeypatch):
    from PySide6.QtMultimedia import QMediaDevices
    class None_:
        def isNull(self): return True
    monkeypatch.setattr(QMediaDevices, "defaultAudioOutput", staticmethod(lambda: None_()))
    real = music_page.Sound.__bases__[0](x.page); said = []
    real.trouble.connect(said.append)
    assert real.play("k", str(x.folder / "calm/Slow River.mp3")) is False and said == [music_page.NO_SOUND]


def test_making_the_video_and_going_back(x):
    page = x.page
    page.add_cue("ending"); page.make_video()
    assert x.calls[-1] == ("music_apply", {"edit": "edit_v002", "shapes": ["16x9", "9x16"], "pictures": False})
    x.job.note.emit("info", "the finished sound is -14.1 LUFS, true peak -1.5 dB")
    x.finish({"videos": {s: "edit_v002/Talk_take_01_%s_music.mp4" % s for s in ("16x9", "9x16")}, "variant": "music", "warnings": ["The music covers a word at 0:12."]})
    assert x.accepted == [("edit_v002", "16x9", "music"), ("edit_v002", "9x16", "music")] and x.made == ["edit_v002"]
    assert "usual loudness" in texts(page.result) and "covers a word" in texts(page.result)
    page.open("edit_v002"); assert "usual loudness" in texts(page.result)
    x.button("music_without").click()
    assert x.accepted[2:] == [("edit_v002", "16x9", "plain"), ("edit_v002", "9x16", "plain")] and not page.without.isVisibleTo(page)


def test_with_pictures_the_music_goes_on_them(x):
    d = Path(x.p.path("edit_v002/broll")); d.mkdir(); (d / "approved.json").write_text('{"version": 2, "approved": [{"t0": 1}]}')
    for s in ("16x9", "9x16"): Path(x.p.path("edit_v002/Talk_take_01_%s_broll.mp4" % s)).write_bytes(b"v")
    x.page.open("edit_v002"); assert x.page.with_pictures.isChecked() and "in it too" not in x.page.make_note.text()
    x.page.add_cue("ending"); x.page.with_pictures.setChecked(False); x.page.make_video(); assert x.calls[-1][1]["pictures"] is False
    x.finish(None, "failed"); x.page.with_pictures.setChecked(True); assert "in it too" in x.page.make_note.text()
    x.page.make_video(); assert x.calls[-1][1]["pictures"] is True
    x.finish({"videos": {"16x9": "a.mp4"}, "variant": "broll_music", "variants": {"16x9": "broll_music"}, "warnings": []})
    assert x.accepted == [("edit_v002", "16x9", "broll_music")] and "tall video was not made" in texts(x.page.result)
    x.page.use_without(); assert x.accepted[-1] == ("edit_v002", "16x9", "broll") and x.page.said() == []
    x.p.accept("edit_v002", "16x9", "plain"); x.page.open("edit_v002"); assert not x.page.with_pictures.isChecked()       # "without pictures" is remembered


def test_the_libraries_that_will_be_asked_are_named(x):
    d = Path(x.p.path("edit_v002/broll")); d.mkdir()
    c = {"id": "commons_1", "source": "commons", "title": "A picture", "licence": "pd"}
    (d / "approved.json").write_text(json.dumps({"version": 2, "approved": [{"t0": 1, "t1": 4, "candidate": c}]}))
    x.page.open("edit_v002"); x.page.add_cue("ending")
    assert "1 picture will be downloaded from Wikimedia Commons." in x.page.make_note.text()


def test_a_failed_job_keeps_the_choices(x):
    page = x.page
    page.add_cue("opening"); was = x.saved(); page.make_video()
    x.finish(None, "failed", "the disk is full")
    assert x.saved() == was and page.view.isVisibleTo(page) and "The disk is full" in texts(page.view) and not x.accepted
    assert page.where_card.isEnabled()
    x.button("try_again").click(); assert [k for k, _ in x.calls] == ["music_apply"] * 2


def test_a_failure_is_scrolled_into_view(x):
    x.win.resize(900, 600); x.win.show(); x.page.add_cue("opening"); QTest.qWait(80); x.page.make_video(); x.finish(None, "failed", "the disk is full")
    QTest.qWait(150); top = x.page.view.end_title.mapTo(x.area.viewport(), QPoint(0, 0)).y()
    assert 0 <= top < x.area.viewport().height()


def test_a_vanished_track_is_said_and_left_out(x):
    x.page.add_cue("opening"); x.page.add_cue("ending")
    (x.folder / "ending/Last Light.mp3").unlink(); x.page.open("edit_v002")
    assert "Last Light" in x.page.message.text() and "left out" in x.page.message.text()
    assert len(x.page.cards) == 2 and "1 piece" in x.page.make_note.text()
    x.page.make_video(); assert [c["role"] for c in x.saved()["approved"]] == ["opening"]


def test_ideas_from_the_ai_are_added_one_by_one(x):
    x.svc.providers.ai_on = lambda: True; x.page.open("edit_v002"); x.button("music_suggest").click()
    assert x.calls[-1] == ("music_find", {"edit": "edit_v002", "video": "Talk_take_01_16x9", "free": True, "folder": str(x.folder)})
    x.ideas(); x.finish({"list": "edit_v002/music/music.json", "suggestions": 3})
    assert "bright mood" in texts(x.page.ai_card) and x.page.cues == []
    first, _, third = x.page.ai_card.findChildren(QAbstractButton, "idea_add")
    assert not third.isEnabled(); first.click()
    assert [c["role"] for c in x.saved()["approved"]] == ["opening"] and "why" not in x.saved()["approved"][0]
    x.page.suggest(); x.finish({"sent": False}); assert x.page.message.text() == "Nothing was sent."


def test_bring_over_lists_what_had_no_place(x):
    old = mc.edit_info(x.p, "edit_v001"); t = {"rel": "calm/Slow River.mp3", "file": str(x.folder / "calm/Slow River.mp3"), "seconds": 95.0}
    opening = mc.new_cue("opening", t, old, [])
    mc.save_choices(old, str(x.folder), [dict(opening, t1=3.9), dict(opening, role="bed", t0=11.9, t1=15.3)], lambda c: True)
    x.page.open("edit_v002"); b = x.button("music_bring_over"); assert b.text() == "Bring over from Version 1"
    b.click()
    assert [c["role"] for c in x.saved()["approved"]] == ["opening"] and "1 of 2 pieces" in x.page.message.text() and "Not placed: Slow River" in x.page.message.text()


def test_the_words_on_screen_and_for_a_screen_reader(x):
    x.svc.providers.ai_on = lambda: True; x.ideas(); x.page.open("edit_v002"); x.page.add_cue("bed"); x.page.open_form("calm/Paper Boats.mp3")
    everything = texts(x.page) + music_page.CLAIMS
    assert "unlisted" in everything and "claim-free" not in everything.lower() and "\u2014" not in everything
    for thing in x.page.findChildren(QWidget):
        if isinstance(thing, (QComboBox, QSlider, QLineEdit)): assert thing.accessibleName(), thing.objectName()
        if isinstance(thing, QAbstractButton): assert thing.accessibleName() or thing.text(), thing.objectName()
    plays = [b.accessibleName() for b in x.page.findChildren(QAbstractButton, "track_play")]
    assert "Play Slow River" in plays and len(set(plays)) == len(plays)


def test_scrolling_the_page_turns_nothing(x):
    x.win.resize(900, 600); x.win.show(); x.page.add_cue("opening"); s = x.page.cards[0].under; was = s.value()
    QApplication.sendEvent(s, QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    assert s.value() == was


@pytest.mark.parametrize("name", ["dark", "light"])
def test_it_fits_a_small_window(x, name):
    keep = x.app.styleSheet(); x.app.setStyleSheet(theme.qss(name))
    try:
        x.svc.providers.ai_on = lambda: True; x.ideas(); x.win.resize(900 - theme.RAIL_WIDTH, 600); x.win.show(); x.page.open("edit_v002")
        x.page.add_cue("bed"); x.page.open_form("calm/Paper Boats.mp3"); QTest.qWait(50)
        assert x.area.horizontalScrollBar().maximum() == 0
    finally: x.app.setStyleSheet(keep)


def test_music_that_may_not_be_heard_is_said(x):
    x.page.add_cue("whole"); card = x.page.cards[0]; assert card.cue["under"] == 20 and card.faint.isHidden()
    card.under.setValue(-28); assert not x.page.cards[0].faint.isHidden() and x.page.cards[0].under_words.text() == "Faint"
    x.page.cards[0].under.setValue(-24); assert x.page.cards[0].faint.isHidden() and x.page.cards[0].under_words.text() == "Quiet"


def test_music_for_the_whole_talk_comes_over_before_the_folder_is_looked_at_again(tmp_path):
    with world(tmp_path, listed=False) as x:
        old = mc.edit_info(x.p, "edit_v001"); t = {"rel": "calm/Slow River.mp3", "file": str(x.folder / "calm/Slow River.mp3"), "seconds": 6.0}
        mc.save_choices(old, str(x.folder), [dict(mc.new_cue("whole", t, old, []), under=22)], lambda c: True)
        x.page.open("edit_v002"); assert x.page.tracks is None; x.button("music_bring_over").click(); c = x.saved()["approved"][0]
        assert (c["role"], c["under"], c["loop"], c["t0"], c["t1"]) == ("whole", 22, True, 0, x.page.info.length) and x.page.make.isEnabled()
