"""What a new version takes over from the one before: pictures and music. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path

from studio.rooms import carry, music_choices as mc, picture_choices as pc
from test_picture_choices import VIDEO
from test_pictures_page import picture, project, put


def chosen(p, folder, rows=((3.0, 5.6, 1), (15.0, 17.6, 2)), laid=True, media=True):
    c = pc.Choices(p.path(folder), VIDEO); found = pc.pieces(pc.account(c.edit, VIDEO))
    for a, b, n in rows:
        c.add(a, b, "x", picture(n), (pc.to_take(found, a), pc.to_take(found, b, end=True)))
        if media: put(Path(c.edit) / ("broll/media/commons_%d.bin" % n), "original"); put(Path(c.edit) / ("broll/media/commons_%d.json" % n), picture(n))
    if laid: put(p.path(folder + "/Talk_take_01_16x9_broll.mp4"), "x"); p.accept(folder, "16x9", "broll")
    return c


def test_pictures_come_along_with_what_the_cuts_did_to_them(tmp_path):
    p = project(tmp_path, [range(8), [0, 1, 3, 4, 5, 6, 7], [0, 3, 4, 5, 6, 7]]); chosen(p, "edit_v001", rows=((3.0, 8.6, 1), (15.0, 17.6, 2)))
    got = carry.take_over(p, "edit_v001", "edit_v002", ""); text = "\n".join(got["said"])
    assert got["lay"] == ["broll"] and text.startswith("Taken over: 2 pictures from Version 1.") and '"A made-up picture 1" is shorter now' in text and '"A made-up picture 2" to 0:12' in text
    assert (Path(p.path("edit_v002")) / "broll/media/commons_1.bin").read_text() == "original"                 # no library is asked again
    got = carry.take_over(p, "edit_v001", "edit_v003", ""); assert "Not placed: " in "\n".join(got["said"]) and "1 picture from" in got["said"][0]


def test_only_what_was_in_the_video_goes_in_by_itself(tmp_path):
    p = project(tmp_path, [range(8)] * 2); chosen(p, "edit_v001", laid=False)
    got = carry.take_over(p, "edit_v001", "edit_v002", ""); assert got["lay"] == [] and len(pc.Choices(p.path("edit_v002"), VIDEO).approved) == 2
    p = project(tmp_path / "b", [range(8)] * 2); chosen(p, "edit_v001", media=False)          # a library would have to be asked: that needs the person's press
    assert carry.take_over(p, "edit_v001", "edit_v002", "")["lay"] == []


def test_a_plain_version_in_between_loses_nothing(tmp_path):
    p = project(tmp_path, [range(8)] * 4); chosen(p, "edit_v001")
    assert "from Version 1" in carry.take_over(p, "edit_v003", "edit_v004", "")["said"][0]
    # taken out on purpose stays out; a version of another recording gives nothing
    p = project(tmp_path / "b", [range(8)] * 4); chosen(p, "edit_v001"); c = chosen(p, "edit_v002"); c.approved.clear(); c.save()
    assert carry.take_over(p, "edit_v003", "edit_v004", "") is None
    p.edit("edit_v004")["take"] = "takes/Talk_take_02.mp4"; assert carry.take_over(p, "edit_v001", "edit_v004", "") is None
    assert carry.take_over(p, None, "edit_v004", "") is None and carry.take_over(p, "edit_v004", "edit_v004", "") is None


def test_music_comes_along_and_a_lost_track_is_said(tmp_path):
    p = project(tmp_path, [range(8), range(6), range(6)]); music = tmp_path / "music"; put(music / "calm/River.mp3", "x"); put(music / "intro/Bells.mp3", "x")
    old = mc.edit_info(p, "edit_v001"); t = lambda rel: {"rel": rel, "file": str(music / rel), "seconds": 90.0}
    whole = mc.new_cue("whole", t("calm/River.mp3"), old, []); cues = mc.place([dict(whole, under=28)], mc.new_cue("opening", t("intro/Bells.mp3"), old, [whole]))
    mc.save_choices(old, str(music), cues, lambda c: True); put(p.path("edit_v001/music/tracks.json"), {"version": 2})
    put(p.path("edit_v001/Talk_take_01_16x9_music.mp4"), "x"); p.accept("edit_v001", "16x9", "music")
    got = carry.take_over(p, "edit_v001", "edit_v002", str(music)); new = mc.edit_info(p, "edit_v002"); kept = mc.load_choices(new.path, new.length, str(music))
    assert got["lay"] == ["music"] and got["said"] == ["Taken over: the music from Version 1."] and [c["role"] for c in kept] == ["opening", "whole"]
    assert kept[1]["under"] == 28 and kept[1]["t1"] == new.length < old.length and os.path.isfile(p.path("edit_v002/music/tracks.json"))
    os.remove(music / "intro/Bells.mp3"); got = carry.take_over(p, "edit_v001", "edit_v003", str(music)); assert "no longer in your music folder" in got["said"][1]


def test_choices_that_cannot_be_read_are_said_and_stop_nothing(tmp_path, monkeypatch):
    p = project(tmp_path, [range(8)] * 2); chosen(p, "edit_v001"); monkeypatch.setattr(pc, "bring_over", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    got = carry.take_over(p, "edit_v001", "edit_v002", ""); assert got["lay"] == [] and "press Bring over" in got["said"][0]


def test_music_times_the_person_set_stay(tmp_path):
    p = project(tmp_path, [range(8), range(8), [0, 1, 3, 4, 5, 6, 7]]); music = tmp_path / "music"; put(music / "calm/River.mp3", "x"); old = mc.edit_info(p, "edit_v001")
    t = {"rel": "calm/River.mp3", "file": str(music / "calm/River.mp3"), "seconds": 90.0}
    def carried(role, t0, t1, to="edit_v002"):
        mc.save_choices(old, str(music), [dict(mc.new_cue("whole", t, old, []), role=role, t0=t0, t1=t1)], lambda c: True); Path(p.path(to + "/music/approved.json")).unlink(missing_ok=True)
        got = carry.take_over(p, "edit_v001", to, str(music)); new = mc.edit_info(p, to); c, = mc.load_choices(new.path, new.length, str(music)); return (c["t0"], c["t1"]), got["said"]
    n = old.length
    for role, a, b in (("whole", 9.0, 15.0), ("opening", 0, 17.6), ("ending", 3.0, n), ("bed", 3.0, 14.6)): assert carried(role, a, b) == ((a, b), ["Taken over: the music from Version 1."]), role
    span, said = carried("opening", 0, 14.6, "edit_v003"); assert span == (0, 11.6) and "plays 11.6 seconds now, not 14.6" in said[1]
    assert len(carried("whole", 0, n, "edit_v003")[1]) == 1                    # from start to end: it goes with the video


def test_a_picture_that_a_library_would_be_asked_for_is_not_laid_by_itself(tmp_path):
    p = project(tmp_path, [range(8)] * 2); c = chosen(p, "edit_v001"); page = Path(c.edit) / "broll/media/commons_1.json"
    put(page, dict(picture(1), checked="2020-01-01T00:00:00Z")); assert carry.take_over(p, "edit_v001", "edit_v002", "")["lay"] == []


def test_originals_that_cannot_be_copied_do_not_keep_a_picture_away(tmp_path):
    p = project(tmp_path, [range(8)] * 2); chosen(p, "edit_v001"); put(p.path("edit_v002/broll/media"), "a file in the way")
    assert pc.bring_over(pc.Choices(p.path("edit_v002"), VIDEO), p, p.edit("edit_v001")) == (2, [])


def test_damaged_choices_are_said(tmp_path):
    p = project(tmp_path, [range(8)] * 2); put(p.path("edit_v001/broll/approved.json"), "{damaged")
    got = carry.take_over(p, "edit_v001", "edit_v002", ""); assert got["lay"] == [] and "could not be read" in got["said"][0]
