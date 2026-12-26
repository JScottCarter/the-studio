"""The choices of pictures without a window: words to search with, places in the recording, files old and damaged.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path

import pytest

from studio.core import atomic
from studio.rooms import picture_choices as pc
from test_pictures_page import WORDS, describe, picture, project, put

VIDEO = "Talk_take_01_16x9"


def lines(*words): return [pc.Line(i * 3.0, i * 3.0 + 2.6, x) for i, x in enumerate(words)]
def named(*words): return pc.starters(lines(*words), 0, len(words) - 1)


@pytest.mark.parametrize("said, offered", [
    (["When Abraham Lincoln went to Gettysburg", "in November of 1863, he was tired."], ["Abraham Lincoln", "Gettysburg", "1863"]),
    (["Then we moved. The house was big", "and I met Dr. Martin Luther King there."], ["Dr Martin Luther King"]),
    (["The Library of Congress has 1500 photos of", "the Battle of Gettysburg. Lincoln's hat too."], ["Library of Congress", "Battle of Gettysburg"]),
    (["we flew on Apollo 11 to the Moon in July 1969. NASA filmed it."], ["Apollo 11", "Moon", "1969", "NASA"]),
    (["Jean-Luc O'Brien and Ulysses S. Grant", "played in the 1860s with Zoë Müller."], ["Jean-Luc O'Brien", "Ulysses S Grant", "1860s", "Zoë Müller"]),
    (["Coffee is good. Coffee comes from Ethiopia.", "People love coffee."], ["Ethiopia"]),
    (["WE WENT TO PARIS", "IN 1920 AND STAYED"], ["1920"]),
    (["So we went to Boston", "Then it rained", "And the train to Chicago", "Never came", "Because of the snow"], ["Boston", "Chicago"]),
    (["i bought 1999 apples", "and 2000 people came on Monday"], []),
    (["Photosynthesis is how a plant eats.", "Today I will show you."], []),
])
def test_names_places_and_years(said, offered):
    assert named(*said) == offered


def test_the_words_of_the_moment_come_first_and_a_capital_after_a_cut_line_is_no_start():
    talk = lines("We begin in Boston.", "Now the train leaves", "Chicago behind it and goes on.", "a", "b", "c.", "Far away is Denver")
    assert pc.starters(talk, 2, 2) == ["Chicago", "Boston"]
    assert pc.starters(talk, 6, 6) == ["Denver"]


def test_lines_from_the_description_else_from_the_srt(tmp_path):
    put(tmp_path / "_build" / (VIDEO + "_segs.json"), describe([0, 1]))
    (tmp_path / (VIDEO + ".srt")).write_bytes("\ufeff1\r\n00:00:01,500 --> 00:00:03,000\r\n<i>From</i> the\r\nfile\r\n\r\n2\r\nbroken\r\n\r\n3\r\n00:00:04.000 --> 00:00:05.000\r\nTwo\r\n".encode())
    assert [x.text for x in pc.caption_lines(str(tmp_path), VIDEO)] == WORDS[:2]
    put(tmp_path / "_build" / (VIDEO + "_segs.json"), {"segs": [["take", 1, 9]], "fps": 25})                  # an edit of version 1
    assert pc.caption_lines(str(tmp_path), VIDEO) == [pc.Line(1.5, 3.0, "From the file"), pc.Line(4.0, 5.0, "Two")]
    assert pc.pieces(pc.account(str(tmp_path), VIDEO)) == [pc.Piece("take", 1.0, 9.0, 0.0)]
    put(tmp_path / "_build" / (VIDEO + "_segs.json"), "{")
    assert len(pc.caption_lines(str(tmp_path), VIDEO)) == 2 and pc.pieces(pc.account(str(tmp_path), VIDEO)) == []


def test_times_of_the_recording():
    found = [pc.Piece("take", 10, 16, 0), pc.Piece("pick", 2, 5, 6), pc.Piece("take", 30, 40, 9)]
    assert pc.to_take(found, 0) == 10 and pc.to_take(found, 6, end=True) == 16 and pc.to_take(found, 6) is None and pc.to_take(found, 9) == 30 and pc.to_take(found, 99) is None
    assert pc.place(found, 11, 14) == (1, 4) and pc.place(found, 31, 33) == (10, 12)
    assert pc.place(found, 15, 20) is None                                     # only a fifth of it is left
    assert pc.place(found, 14, 32) is None                                     # a pickup now stands between its two ends
    assert pc.place([pc.Piece("take", 10, 13, 0), pc.Piece("take", 13.4, 20, 3)], 12, 15) == (2, 4.6)          # a pause taken out inside it


def test_bring_over(tmp_path):
    p = project(tmp_path, [range(8), [0, 1, 4, 5, 6, 7], range(8)])
    old = pc.Choices(p.path("edit_v001"), VIDEO)
    talk, found = pc.caption_lines(old.edit, VIDEO), pc.pieces(pc.account(old.edit, VIDEO))
    own = tmp_path / "me.png"; own.write_bytes(b"made up")
    mine = pc.own_picture(old.edit, str(own), (10, 10), "own")
    put(Path(old.edit) / "broll/thumbs/p1.png", "x")
    for i, c in ((1, picture(1)), (2, picture(2)), (5, mine)):
        old.add(talk[i].t0, talk[i].t1, talk[i].text, c, (pc.to_take(found, talk[i].t0), pc.to_take(found, talk[i].t1, end=True)), layout="full", motion="out")
    old.set_corner("left")
    assert [e["folder"] for e in pc.versions_with_pictures(p, "edit_v002")] == ["edit_v001"]
    new = pc.Choices(p.path("edit_v002"), VIDEO)
    placed, left = pc.bring_over(new, p, p.edit("edit_v001"))
    assert placed == 2 and len(left) == 1 and "picture 2" in left[0] and "not in this version" in left[0]
    kept = pc.Choices(new.edit, VIDEO)
    assert [(a["t0"], a["t1"], a["take0"], a["line"], a["layout"], a["motion"]) for a in kept.approved] == [
        (3.0, 5.6, 13.0, WORDS[1], "full", "out"), (9.0, 11.6, 25.0, WORDS[5], "full", "out")] and kept.corner == "left"
    assert (Path(new.edit) / "broll/thumbs/p1.png").is_file() and (Path(new.edit) / "broll" / mine["local"]).read_bytes() == b"made up"
    placed, left = pc.bring_over(new, p, p.edit("edit_v001"))                  # twice: nothing is laid over what is there
    assert placed == 0 and len(left) == 3 and "already a picture" in left[0]
    p.edit("edit_v003")["take"] = "takes/Talk_take_02.mp4"
    assert pc.bring_over(pc.Choices(p.path("edit_v003"), VIDEO), p, p.edit("edit_v001"))[0] == 0


def test_moments_do_not_overlap_and_move_by_whole_lines(tmp_path):
    talk, c = lines(*WORDS), pc.Choices(str(tmp_path), VIDEO)
    row = c.add(3.0, 5.6, "x", picture(1)); c.add(12.0, 14.6, "y", picture(2))
    with pytest.raises(pc.NotSaved, match="already a picture"): c.add(3.0, 8.6, "z", picture(3))
    with pytest.raises(pc.NotSaved, match="1 second"): c.add(20.0, 20.5, "z", picture(3))
    assert c.moved(row, talk, "start", "earlier") == (0.0, 5.6) and c.moved(row, talk, "start", "later") is None
    assert c.moved(row, talk, "end", "later") == (3.0, 8.6) and c.moved(row, talk, "end", "earlier") is None
    c.change(row, t1=11.6); assert c.moved(row, talk, "end", "later") is None                       # the next picture is there
    c.remove(row); c.add(6.0, 8.6, "z", picture(3))
    with pytest.raises(pc.NotSaved, match="another picture"): c.put_back()
    assert [a["candidate"]["id"] for a in pc.Choices(str(tmp_path), VIDEO).approved] == ["commons_3", "commons_2"]


def test_old_and_damaged_files_are_read_and_kept(tmp_path):
    file = tmp_path / "broll/approved.json"
    old = {"video": VIDEO, "approved": [{"t0": 3, "t1": 6, "line": "x", "candidate": {"source": "loc", "title": "Old", "licence": "pd"}}]}
    put(file, old); c = pc.Choices(str(tmp_path), VIDEO)
    assert c.approved == [] and "older" in c.notes[0]
    c.add(3.0, 6.0, "x", picture(1)); c.set_corner("left")
    assert json.loads((file.parent / "approved_old_1.json").read_text("utf-8")) == old and not (file.parent / "approved_old_2.json").exists()
    good = json.loads(file.read_text("utf-8")); assert good["version"] == 2 and good["corner"] == "left"
    rows = good["approved"]
    put(file, dict(good, approved=[*rows, 7, dict(rows[0], t0=5.0, t1=8.0), dict(rows[0], t0="9", t1=12), dict(rows[0], t0=9.0, t1=12.0, candidate=dict(picture(1), id="../../x")),
                                   dict(rows[0], t0=20.0, t1=23.0, layout="odd", motion=3, focus=[7, "a"], extra="kept")]))
    c = pc.Choices(str(tmp_path), VIDEO)
    assert [(a["t0"], a["layout"], a["motion"], a["focus"]) for a in c.approved] == [(3.0, "circle", "in", [0.5, 0.5]), (20.0, "circle", "in", [1.0, 0.5])] and "3 choices" in c.notes[0]
    c.save(); assert (file.parent / "approved_old_2.json").exists() and json.loads(file.read_text("utf-8"))["approved"][1]["extra"] == "kept"
    put(file, "{"); assert pc.Choices(str(tmp_path), VIDEO).approved
    os.remove(str(file) + ".bak"); assert pc.Choices(str(tmp_path), VIDEO).approved == []
    put(tmp_path / "broll/broll.json", {"video": VIDEO, "moments": [{"t0": 3, "t1": 6, "queries": ["hat"], "candidates": [{"id": "a", "source": "loc"}]}, {"t0": "x"}, 4]})
    (m,), was_old = pc.found(str(tmp_path)); assert was_old and m["candidates"] == [] and m["queries"] == ["hat"]


def test_a_list_where_a_word_belongs_does_no_harm(tmp_path):
    (tmp_path / "broll").mkdir(); c = {"id": "a", "source": "nasa", "licence": ["pd"]}
    assert pc.candidate(dict(c, source=["nasa"])) is None and pc.not_usable(pc.candidate(c), {"pd": {"pictures": True}})
    row = {"t0": 0, "t1": 3, "layout": ["full"], "motion": {}, "candidate": c}
    (tmp_path / "broll/approved.json").write_text(json.dumps({"version": 2, "approved": [row, dict(row, t0=5, t1=8, candidate=dict(c, source=[]))]}))
    got, = pc.Choices(str(tmp_path), "V").approved
    assert (got["layout"], got["motion"]) == ("circle", "in")


def test_a_choice_that_cannot_be_written_is_said_and_stays(tmp_path, monkeypatch):
    c = pc.Choices(str(tmp_path), VIDEO)
    def refuse(*_a, **_k): raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(atomic, "write_json", refuse)
    with pytest.raises(pc.NotSaved, match="Access is denied"): c.add(3.0, 6.0, "x", picture(1))
    assert len(c.approved) == 1 and not c.saved
    monkeypatch.undo(); c.save(); assert c.saved and len(pc.Choices(str(tmp_path), VIDEO).approved) == 1


def test_no_path_leads_out_of_the_folder(tmp_path):
    for bad in ("../x.png", "a/../../x", "/etc/passwd", "C:/x.png", "..\\x.png", "a//b", "", None, 5, "a\0b"): assert pc.inside(str(tmp_path), bad) is None
    assert pc.inside(str(tmp_path), "thumbs\\p 1.png") == os.path.join(str(tmp_path), "thumbs", "p 1.png")


def test_an_own_picture_needs_an_answer(tmp_path):
    src = tmp_path / "Été 1.JPG"; src.write_bytes(b"made up")
    by = {"id": "by-4.0", "name": "CC BY 4.0", "url": "https://x", "credit": True, "pictures": True}
    for args in ((None,), ("free",), ("permission",), ("free", "", "", by)):
        with pytest.raises(pc.NotSaved): pc.own_picture(str(tmp_path / "e"), str(src), (4, 3), *args)
    with pytest.raises(pc.NotSaved): pc.own_picture(str(tmp_path / "e"), str(tmp_path / "x.svg"), (4, 3), "own")
    assert not (tmp_path / "e").exists()
    c = pc.own_picture(str(tmp_path / "e"), str(src), (4, 3), "free", "Ann", "Photo: Ann", by)
    assert pc.candidate(c) == c and c["title"] == "Été 1" and c["credit_needed"] and (c["licence"], c["licence_name"]) == ("by-4.0", "CC BY 4.0")
    assert Path(pc.picture_file(str(tmp_path / "e"), c)).read_bytes() == b"made up"


def test_what_will_be_downloaded(tmp_path):
    c = pc.Choices(str(tmp_path), VIDEO); assert "at least one" in c.downloads()
    c.add(0.0, 2.0, "", picture(1)); c.add(3.0, 5.0, "", picture(1)); assert c.downloads() == "1 picture will be downloaded from Wikimedia Commons."
    c.add(6.0, 8.0, "", picture(2, source="nasa")); c.add(9.0, 11.0, "", picture(3, source="loc"))
    assert c.downloads() == "3 pictures will be downloaded: 1 from Wikimedia Commons, 1 from the Library of Congress and 1 from NASA."


def test_licenses_in_plain_words():
    known = {"by-sa-4.0": {"id": "by-sa-4.0", "share_alike": True, "credit": True, "pictures": True}, "pd": {"id": "pd", "pictures": True}}
    assert pc.licence_words(picture(1), known) == ("Free to use, no credit needed", "Public domain")
    assert pc.licence_words(picture(1, source="nasa", licence="nasa", licence_name="NASA media, not copyrighted"), known)[0] == "Free to use, name NASA as the source"
    assert "share-alike" in pc.licence_words(picture(1, licence="by-sa-4.0", licence_name="CC BY-SA 4.0"), known)[0]
    assert not pc.not_usable(picture(1), known) and pc.not_usable(picture(1, licence="nc"), known)


def test_seconds_that_were_set_come_over_too(tmp_path):
    p = project(tmp_path, [range(8), [0, 1, 3, 4, 5, 6, 7]]); old = pc.Choices(p.path("edit_v001"), VIDEO)
    found = pc.pieces(pc.account(old.edit, VIDEO)); put(Path(old.edit) / "broll/thumbs/p1.png", "x"); put(Path(old.edit) / "broll/thumbs/p2.png", "x")
    take = lambda a, b: (pc.to_take(found, a), pc.to_take(found, b, end=True))
    old.add(3.0, 7.2, "a", picture(1), take(3.0, 7.2), seconds_set=True)                       # its last 1.2 s of words are cut from version 2
    old.add(9.0, 13.3, "b", picture(2), take(9.0, 13.3), seconds_set=True)
    new = pc.Choices(p.path("edit_v002"), VIDEO); assert pc.bring_over(new, p, p.edit("edit_v001")) == (2, [])
    kept = pc.Choices(new.edit, VIDEO).approved
    assert [(a["t0"], a["t1"], a["seconds_set"]) for a in kept] == [(3.0, 6.0, True), (6.0, 10.3, True)]          # up to the next picture; the next one whole
    assert new.room(new.approved[0], 21.0) == (6.0, new.approved[1]) and new.room(new.approved[1], 21.0) == (21.0, None)
