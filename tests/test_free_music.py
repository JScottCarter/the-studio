"""The free music: the list, the search, one piece, and its part of the Music page. No question leaves this computer.
SPDX-License-Identifier: GPL-3.0-or-later"""
import io
import json
import os
from pathlib import Path
import threading
import time

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton

from studio.rooms import free_music as fm, music_choices as mc
from studio.setup import download
from test_music_page import texts, world

CC = "https://creativecommons.org/licenses/by/4.0/"


def row(title, feel, genre=22, length="00:02:17", **more):
    return dict({"title": title, "filename": title + ".mp3", "length": length, "instruments": "Strings", "genre": genre, "bpm": "87", "description": "A small piece.",
                 "feel": feel, "uploaded": "2014-01-01", "isrc": "USUAN" + str(1000000 + sum(map(ord, title)) * 7), "license": CC,
                 "url": "https://incompetech.com/music/royalty-free/mp3-royaltyfree/%s.mp3" % title.replace(" ", "%20"),
                 "credit": '"%s" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0' % title}, **more)


ROWS = [row("Still Pond", "Calming, Relaxed", instruments="Piano"), row("Quiet Hall", "Calming, Dark, Eerie, Somber", instruments="Organ", length="00:06:30"),
        row("Bright Parade", "Bright, Bouncy", genre=7, instruments="Brass"), row("Dark Corner", "Dark, Eerie", description="With a soft piano."),
        row("Short Sting", "Bright", genre=7, length="00:00:09")]
GENRES = [{"id": 22, "name": "Soundtrack"}, {"id": 7, "name": "Funk"}]


class Site:
    """Answers in place of the music site, and remembers what was asked."""
    def __init__(self): self.rows, self.genres, self.asked, self.sound, self.down, self.gate = ROWS, GENRES, [], b"ID3" + b"\0" * 5000, False, None
    def open(self, request, timeout):
        assert threading.current_thread() is not threading.main_thread() or self.gate is None
        self.asked.append(request)
        if self.gate: self.gate.wait(5)
        if self.down: raise download.DownloadError("No answer.")
        body = json.dumps(self.rows).encode() if "pieces.json" in request.full_url else json.dumps(self.genres).encode() if "genre.json" in request.full_url else self.sound
        r = io.BytesIO(body); r.status = 200; r.headers = {"Content-Length": str(len(body))}; r.getheader = lambda k, d=None: r.headers.get(k, d)
        return r


@pytest.fixture
def site(tmp_path, monkeypatch):
    s = Site(); monkeypatch.setattr(fm, "_Opener", s); monkeypatch.setattr(fm, "home", lambda: str(tmp_path / "cache" / "free_music")); monkeypatch.setattr(fm, "WAITS", ())
    return s


def names(rows): return [p.title for p in rows]


# ---------------------------------------------------------------- the list
def test_only_pieces_that_are_surely_free_are_offered():
    bad = [row("Other licence", "Dark", license="https://creativecommons.org/licenses/by-nc/4.0/"), row("No licence", "Dark", license=""), row("No credit", "Dark", credit=" "),
           row("Elsewhere", "Dark", url="https://example.com/music/royalty-free/a.mp3"), row("Look alike", "Dark", url="https://incompetech.com.example.com/music/royalty-free/a.mp3"),
           row("Not secure", "Dark", url="http://incompetech.com/music/royalty-free/a.mp3"), row("Climbs", "Dark", url="https://incompetech.com/music/royalty-free/%2e%2e/a.mp3"),
           row("Not music", "Dark", url="https://incompetech.com/music/royalty-free/a.exe"), row("No length", "Dark", length="soon"), ROWS[0], None, 7, {}]
    library = fm.read({"fetched": 5, "pieces": ROWS + bad, "genres": GENRES})
    assert names(library.pieces) == [r["title"] for r in ROWS] and library.pieces[0].style == "Soundtrack" and library.pieces[0].seconds == 137
    assert library.moods[0] in ("Bright", "Calming", "Dark", "Eerie") and "Somber" not in library.moods
    for odd in (None, [], {"pieces": {}}, {"pieces": ["x"], "genres": 4}): assert fm.read(odd).pieces == []


@pytest.mark.parametrize("genres", [GENRES, {"22": "Soundtrack", "7": "Funk"}, {"genres": GENRES}, [{"genre_id": "22", "genre": "Soundtrack"}, {"genre_id": "7", "genre": "Funk"}]])
def test_the_names_of_the_styles_are_read_in_any_shape(genres): assert fm.read({"pieces": ROWS, "genres": genres}).styles == ["Soundtrack", "Funk"]


def test_the_search():
    library = fm.read({"pieces": ROWS, "genres": GENRES}); s = lambda *a, **k: names(fm.search(library, *a, **k))
    assert s("Calming") == ["Still Pond", "Quiet Hall"] and s(style="Funk") == ["Bright Parade", "Short Sting"] and s(length=(0, 60)) == ["Short Sting"]
    assert s(words="PIANO") == ["Still Pond", "Dark Corner"] and s(words="dark piano") == ["Dark Corner"] and s(words="zither") == [] and len(s()) == 5
    assert s(words="(") and s("Dark", "Funk") == []


def test_the_list_is_kept_and_a_broken_one_never_replaces_it(site):
    assert fm.saved() is None and len(fm.fetch_list().pieces) == 5 and len(fm.saved().pieces) == 5 and time.time() - fm.saved().fetched < 60
    assert {r.host for r in site.asked} == {"incompetech.com"} and all(r.get_header("User-agent") == fm.AGENT for r in site.asked)
    site.rows = "sorry"
    with pytest.raises(download.DownloadError): fm.fetch_list()
    assert len(fm.saved().pieces) == 5 and sorted(os.listdir(fm.home())) == ["list.json"]


def test_another_address_is_never_asked():
    stay = fm._Stay(); import urllib.request
    ask = urllib.request.Request(fm.BASE + "pieces.json")
    for to in ("https://example.com/music/royalty-free/x", "http://incompetech.com/music/royalty-free/x", "https://incompetech.com/users/", "https://me@incompetech.com/music/royalty-free/x"):
        with pytest.raises(download.DownloadError): stay.redirect_request(ask, None, 302, "", {}, to)
    assert stay.redirect_request(ask, None, 302, "", {}, "https://www.incompetech.com/music/royalty-free/x")


# ---------------------------------------------------------------- one piece
def test_a_piece_is_fetched_once_and_must_be_music(site):
    a, b = fm.read({"pieces": ROWS}).pieces[:2]
    file = fm.fetch(a); assert os.path.basename(file) == "Still Pond.mp3" and fm.fetch(a) == file and len(site.asked) == 1
    site.sound = b"<html>busy</html>"
    with pytest.raises(download.DownloadError): fm.fetch(b)
    site.sound = b"\xff\xfb\x90\x00" + b"\0" * 99; assert os.path.isfile(fm.fetch(b))


def test_only_the_newest_pieces_stay_in_the_cache(site, monkeypatch):
    monkeypatch.setattr(fm, "KEPT", 2); pieces = fm.read({"pieces": ROWS}).pieces
    for i, p in enumerate(pieces[:3]): f = fm.fetch(p); os.utime(os.path.dirname(f), (1000 + i, 1000 + i))
    assert not os.path.isdir(os.path.join(fm.home(), "pieces", pieces[0].id)) and os.path.isdir(os.path.join(fm.home(), "pieces", pieces[2].id))


def test_a_used_piece_has_its_note_and_is_not_copied_twice(site, tmp_path):
    music = tmp_path / "music"; still, _, parade, corner, sting = fm.read({"pieces": ROWS}).pieces
    assert fm.use(still, fm.fetch(still), str(music)) == "calm/Still Pond.mp3" == fm.use(still, fm.fetch(still), str(music))
    assert fm.use(parade, fm.fetch(parade), str(music)) == "upbeat/Bright Parade.mp3" and fm.use(corner, fm.fetch(corner), str(music)) == "dramatic/Dark Corner.mp3" and fm.use(sting, fm.fetch(sting), str(music)) == "intro/Short Sting.mp3"
    note = mc.read_note(str(music / "calm/Still Pond.mp3"))
    assert note["source"].startswith("https://incompetech.com/music/royalty-free/index.html?isrc=USUAN") and "Kevin MacLeod" in note["credit"]
    assert mc.licence_of(note["license"], mc.licences())["id"] == "cc-by-4.0"


@pytest.mark.parametrize("title, name", [("What? No: <this>", "What No this.mp3"), ("CON", "Track CON.mp3"), ("...", "Track.mp3"), ("a/b\\c", "a b c.mp3")])
def test_any_title_makes_a_file_name(title, name): assert fm._file_name(title) == name


# ---------------------------------------------------------------- the page
@pytest.fixture
def x(tmp_path, site):
    with world(tmp_path) as got: got.site = site; got.win.resize(1000, 700); got.win.show(); got.page.open("edit_v002"); got.card = got.page.free_card; yield got


def until(what):
    end = time.time() + 5
    while not what() and time.time() < end: QTest.qWait(10)
    assert what()


def said(x): QTest.qWait(20); return texts(x.card)


def shown(x, name="free_play"):
    QTest.qWait(20)                                       # what was just added is shown by the next event
    return [b for b in x.card.list.findChildren(QAbstractButton, name) if b.isVisibleTo(x.card)]


def have_list(x): x.button("free_get").click(); until(lambda: x.card.library)


def test_nothing_is_asked_before_a_press(x):
    QTest.qWait(30); assert x.site.asked == [] and not x.card.search.isVisibleTo(x.card)
    assert "incompetech.com" in said(x) and "Nothing about you or your video is sent" in said(x)
    have_list(x); assert len(shown(x)) == 5 and "5 tracks found" in said(x) and len(x.site.asked) == 2
    x.page.open("edit_v002"); assert len(x.site.asked) == 2 and len(shown(x)) == 5


def test_listen_first_then_use(x):
    have_list(x); x.card.mood.setCurrentIndex(x.card.mood.findData("Calming")); assert len(shown(x)) == 2
    assert shown(x)[0].accessibleName() == "Play Still Pond"
    play = shown(x)[0]; play.click(); assert play.text() == "Loading…"          # read at once: a quick machine has the piece within milliseconds
    until(lambda: x.heard and x.heard[-1].endswith("Still Pond.mp3")); assert shown(x)[0].text() == "Stop" and not (x.folder / "calm/Still Pond.mp3").exists()
    shown(x)[0].click(); assert x.heard[-1] == "stop" and shown(x)[0].text() == "Play"
    shown(x, "free_use")[0].click(); until(lambda: (x.folder / "calm/Still Pond.mp3").exists())
    until(lambda: x.calls and x.calls[-1][0] == "music_list")


def test_the_first_track_makes_the_music_folder(x, tmp_path, monkeypatch):
    x.page.folder = None; new = tmp_path / "Mine" / "Video Music"; monkeypatch.setattr(mc, "default_folder", lambda: str(new))
    have_list(x); shown(x, "free_use")[0].click(); until(lambda: new.is_dir() and x.svc.settings.get("music.folder") == str(new) and list(new.rglob("*.mp3")))


def test_it_works_while_a_job_runs_and_says_what_is_next(x):
    have_list(x); x.svc.job_busy = lambda: True; shown(x, "free_use")[0].click(); until(lambda: "in your music" in x.page.message.text())
    assert "Look again" in x.page.message.text() and not [c for c in x.calls if c[0] == "music_list"]


def test_a_failure_is_said_and_can_be_tried_again(x):
    x.site.down = True; x.button("free_get").click(); until(lambda: "did not give the file" in said(x))
    assert x.button("free_get").isEnabled(); x.site.down = False; have_list(x); assert "did not give" not in said(x)


def test_leaving_the_page_stops_the_question(x):
    have_list(x); x.site.gate = threading.Event(); shown(x)[0].click(); until(lambda: len(x.site.asked) == 3)
    x.page.leaving(); x.site.gate.set(); QTest.qWait(150)
    assert x.heard == [] and shown(x)[0].text() == "Play"
    x.site.gate = None; shown(x)[0].click(); until(lambda: x.heard)


def test_the_ai_names_what_to_look_for(x):
    x.svc.providers.ai_on = lambda: True; d = Path(x.p.path("edit_v002/music")); d.mkdir(exist_ok=True)
    (d / "music.json").write_text(json.dumps({"version": 2, "cues": [], "look_for": [{"mood": "Calming", "words": "organ", "why": "It fits a quiet talk."}, 5, {"why": "x"}]}))
    x.page.open("edit_v002"); assert "It fits a quiet talk." in said(x) and x.site.asked == []
    x.button("free_idea").click(); until(lambda: x.card.library)
    assert [b.accessibleName() for b in shown(x)] == ["Play Quiet Hall"]


def test_an_empty_folder_points_to_the_search(tmp_path, site):
    import shutil
    with world(tmp_path, listed=False) as x:
        shutil.rmtree(x.folder); x.folder.mkdir(); (Path(x.p.path("edit_v002")) / "music").mkdir(exist_ok=True)
        x.page.open("edit_v002"); said = texts(x.page); assert "free music" in said and "never downloads" not in said


# ---------------------------------------------------------------- found by the review
def test_a_used_track_is_not_lost_when_another_is_played(x):
    have_list(x); x.site.gate = threading.Event(); shown(x, "free_use")[0].click(); first = shown(x)[0].accessibleName()[5:]
    assert shown(x, "free_use")[0].text() == "Fetching…"
    shown(x)[1].click(); x.page.leaving(); x.site.gate.set()
    until(lambda: list(x.folder.rglob(first + ".mp3")))


def test_in_your_music_follows_the_folder(x, tmp_path):
    have_list(x); x.card.words.setText("still"); x.card._again(); shown(x, "free_use")[0].click(); until(lambda: [b.text() for b in shown(x, "free_use")][:1] == ["In your music"])          # the rows are made anew in between
    assert not shown(x, "free_use")[0].isEnabled()
    x.job.finished.emit("cancelled", "", None); (tmp_path / "other").mkdir(); x.page._use_folder(str(tmp_path / "other"))
    assert shown(x, "free_use")[0].text() == "Use this track" and shown(x, "free_use")[0].isEnabled()


def test_what_sounds_keeps_its_stop_button(x):
    have_list(x); x.card.words.setText("still"); x.card._again(); shown(x)[0].click(); until(lambda: x.heard)
    x.card.words.setText("brass"); x.card._again(); assert [b.accessibleName() for b in shown(x)] == ["Stop Still Pond", "Play Bright Parade"]


def test_a_missing_folder_is_said_before_anything_is_fetched(x):
    have_list(x); x.page.folder = str(x.folder) + " gone"; n = len(x.site.asked); shown(x, "free_use")[0].click()
    assert "not there now" in said(x) and len(x.site.asked) == n and shown(x, "free_use")[0].text() == "Use this track"


@pytest.mark.parametrize("feel, folder", [("Aggressive, Intense", "dramatic"), ("Dark, Eerie, Mysterious", "dramatic"), ("Calming, Dark, Eerie, Somber", "calm"), ("Dark, Driving, Grooving", "upbeat"), ("", "calm")])
def test_tense_music_is_not_filed_as_calm(feel, folder): assert fm.folder_for(fm.read({"pieces": [row("A", feel)]}).pieces[0]) == folder


def test_half_a_file_of_before_is_not_carried_on(site):
    p = fm.read({"pieces": ROWS}).pieces[0]; d = Path(fm.home()) / "pieces" / p.id; d.mkdir(parents=True); (d / "Still Pond.mp3.part").write_bytes(b"ID3" + b"\1" * 999)
    assert Path(fm.fetch(p)).read_bytes() == site.sound and site.asked[0].get_header("Range") is None


def test_no_copy_stays_without_its_note(site, tmp_path, monkeypatch):
    p = fm.read({"pieces": ROWS}).pieces[0]; file = fm.fetch(p)
    def full(*_): raise OSError("full")
    monkeypatch.setattr(mc, "write_note", full)
    with pytest.raises(OSError): fm.use(p, file, str(tmp_path / "m"))
    assert not list((tmp_path / "m").rglob("*.mp3")) and os.path.isfile(file)


def test_the_words_of_a_failure_name_no_file(site):
    def gone(*_, **__): raise ConnectionResetError("reset")
    site.open = gone
    with pytest.raises(download.DownloadError) as e: fm.fetch_list()
    assert "music site" in str(e.value) and ".json" not in str(e.value) and "kept" not in str(e.value)


def test_closing_the_studio_lets_a_download_go(x):
    have_list(x); x.site.gate = threading.Event(); shown(x, "free_use")[0].click(); shown(x)[1].click()
    from studio.shell import widgets as w
    x.card.stop_all(); x.site.gate.set(); assert all(t.wait(3000) for t in x.card.findChildren(w.Work))
    QTest.qWait(30); assert not list(x.folder.rglob("Dark Corner.mp3")) and x.heard == []


# ---------------------------------------------------------------- after the first try on Windows
def test_lengths_that_suit_the_video_come_first():
    long, short, right = row("Piano Hours", "Calming", length="00:24:50", uploaded="2020-01-01"), row("Piano Sting", "Calming", length="00:00:04"), row("Piano Walk", "Calming")
    library = fm.read({"pieces": [long, short, right]})
    assert names(fm.search(library, "Calming", words="piano", video=19)) == ["Piano Walk", "Piano Hours", "Piano Sting"]
    assert names(fm.search(library, "Calming", words="piano", video=1200))[0] == "Piano Hours" and names(fm.search(library, words="piano"))[0] == "Piano Hours"


def test_the_button_says_how_far_the_track_is(x, monkeypatch):
    go, at = threading.Event(), threading.Event()
    def slow(piece, progress): progress(0, 0); progress(40, 100); at.set(); go.wait(5); assert progress(50, 100) is not False; return "x.mp3"
    have_list(x); monkeypatch.setattr(fm, "fetch", slow); b = shown(x)[0]; b.click(); assert at.wait(3)
    until(lambda: b.text() == "Loading 40%"); go.set(); until(lambda: x.heard == ["x.mp3"]); assert b.text() == "Stop" and not x.card.moving.isActive()
