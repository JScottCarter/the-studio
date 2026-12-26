"""The Music page's plain part: notes, places, the choices file and bringing over. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path

import pytest

from studio.project.store import Project
from studio.rooms import music_choices as mc

LINES = ["Good morning", "today we talk about bread", "it needs four things", "flour and water", "salt and time", "see you next week"]
CAPTIONS = [(round(.5 + 3.8 * i, 2), round(.5 + 3.8 * i + 3.4, 2), text) for i, text in enumerate(LINES)]     # ends at 22.9 of 24 s
LICENCES = {"version": 1, "licences": [
    {"id": "cc0", "name": "CC0 1.0", "credit": False, "share_alike": False, "pictures": True, "music": True, "names": ["cc0", "cc0 1.0"]},
    {"id": "cc-by-4", "name": "CC BY 4.0", "credit": True, "share_alike": False, "pictures": True, "music": True, "names": ["cc by 4.0"]},
    {"id": "cc-by-sa-4", "name": "CC BY-SA 4.0", "credit": True, "share_alike": True, "pictures": True, "music": False, "names": ["cc by-sa 4.0"]},
    {"id": "own", "name": "My own work", "credit": False, "share_alike": False, "pictures": True, "music": True, "names": ["my own work"]}]}
TRACKS = [("intro/Morning Bells.mp3", 6.0, None), ("calm/Slow River.mp3", 95.0, None),
          ("ending/Last Light.mp3", 40.0, None), ("calm/Paper Boats.mp3", 61.0, "there is no note beside it")]


def add_edit(p, folder, segs, captions=CAPTIONS, length=24, take="Talk_take_01", shapes=("16x9", "9x16")):
    d = Path(p.path(folder)); (d / "_build").mkdir(parents=True)
    for shape in shapes:
        name = "%s_%s" % (take, shape)
        (d / (name + ".mp4")).write_bytes(b"a video")
        (d / (name + "_QA.json")).write_text(json.dumps({"fails": 0, "warns": 0, "length": length, "results": []}))
        (d / "_build" / (name + "_segs.json")).write_text(json.dumps(
            {"version": 2, "shape": shape, "rate": [30, 1], "total_frames": round(length * 30), "segs": segs,
             "captions": {"cues": [{"t0": a, "t1": b, "lines": [t], "take": a} for a, b, t in captions]}}))
    p.record_edit(folder, "job", "done", "takes/%s.mp4" % take, {"shapes": list(shapes)})


def make_project(root):
    p = Project.create("Bread", str(root))
    add_edit(p, "edit_v001", [["take", 3.0, 27.0, None, None, 0.0]])
    # The next version loses the first line and the fourth: take 7.0 to 14.0, then 18.6 to 30.6.
    lines = [(.3, 3.7, LINES[1]), (4.1, 6.8, LINES[2]), (7.4, 10.8, LINES[4]), (11.2, 14.6, LINES[5])]
    add_edit(p, "edit_v002", [["take", 7.0, 14.0, None, None, 0.0], ["take", 18.6, 30.6, None, None, 7.0]], lines, 19)
    return p


def make_folder(root, tracks=TRACKS):
    folder = Path(root) / "My músic"
    for rel, _, why in tracks:
        f = folder / rel; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(b"sound")
        if not why: f.with_suffix(".txt").write_text("source: here\nlicense: CC0 1.0\ncredit: \n", encoding="utf-8")
    return folder


def write_tracks(p, edit, folder, tracks=TRACKS):
    d = Path(p.path(edit)) / "music"; d.mkdir(exist_ok=True)
    (d / "tracks.json").write_text(json.dumps({"version": 2, "folder": str(folder), "tracks": [
        {"rel": rel, "file": str(folder / rel), "mood": rel.split("/")[0], "seconds": s, "lufs": -14.0, "peak": -1.0,
         "note": {}, "licence": None if why else "cc0", "refused": why} for rel, s, why in tracks]}), encoding="utf-8")


@pytest.fixture
def p(tmp_path): return make_project(tmp_path)


@pytest.fixture
def folder(tmp_path): return make_folder(tmp_path)


def info(p, name="edit_v001"): return mc.edit_info(p, name)


def track(folder, rel="calm/Slow River.mp3", seconds=95.0):
    return {"rel": rel, "file": str(folder / rel), "mood": rel.split("/")[0], "seconds": seconds, "refused": None}


def test_the_note_keeps_other_lines_and_nothing_else_is_written(folder):
    t = folder / "calm/Paper Boats.mp3"
    note = t.with_suffix(".txt")
    note.write_bytes("Meine Notiz für später\r\nlicence: CC BY-NC\r\nsource: old\r\nLICENSE: again\r\nbpm: 90\r\n".encode("cp1252"))
    before = {f for f in folder.rglob("*")}
    mc.write_note(str(t), "https://example.org/a\nlicense: evil", "CC BY 4.0", '"Paper Boats" by Zoë')
    assert note.read_text(encoding="utf-8").splitlines() == [
        "Meine Notiz für später", "license: CC BY 4.0", "source: https://example.org/a license: evil", "bpm: 90", 'credit: "Paper Boats" by Zoë']
    assert mc.read_note(str(t))["license"] == "CC BY 4.0"
    assert {f for f in folder.rglob("*")} == before and t.read_bytes() == b"sound"
    with pytest.raises(mc.Refused): mc.write_note(str(folder / "calm/Gone.mp3"), "x", "CC0 1.0")
    assert not (folder / "calm/Gone.txt").exists()


def test_a_track_is_copied_and_never_meets_another_tracks_note(folder, tmp_path):
    mine = tmp_path / "Slow River.wav"; mine.write_bytes(b"other")
    rel = mc.add_track(str(mine), str(folder), "calm")
    assert rel == "calm/Slow River 2.wav" and (folder / rel).read_bytes() == b"other" and mine.is_file()
    assert mc.add_track(str(folder / rel), str(folder), "intro") == rel          # already in the folder: no second copy
    bad = tmp_path / "x.exe"; bad.write_bytes(b"")
    with pytest.raises(mc.Refused): mc.add_track(str(bad), str(folder), "calm")
    with pytest.raises(mc.Refused): mc.add_track(str(mine), str(folder), "../outside")


def test_licences_offered_are_only_those_music_may_have(tmp_path):
    f = tmp_path / "l.json"; f.write_text(json.dumps(LICENCES))
    rows = mc.licences(str(f))
    assert [r["id"] for r in rows] == ["cc0", "cc-by-4", "own"]
    assert mc.licence_of(" cc by  4.0", rows)["id"] == "cc-by-4" and mc.licence_of("free I think", rows) is None
    assert mc.licences(str(tmp_path / "none.json")) == []


def test_tracks_of_another_folder_or_outside_it_are_not_shown(p, folder, tmp_path):
    write_tracks(p, "edit_v001", folder, TRACKS + [("../../secret.mp3", 3, None)])
    edit = p.path("edit_v001")
    got = mc.load_tracks(edit, str(folder))
    assert len(got.rows) == 4 and len(got.good) == 3
    assert [m for m, _ in got.by_mood()] == ["calm", "intro", "ending"]
    assert got.for_role("opening")["rel"] == "intro/Morning Bells.mp3" and got.for_role("bed")["rel"] == "calm/Slow River.mp3"
    assert mc.load_tracks(edit, str(tmp_path / "other")) is None


def test_old_edits_are_read_too(p):
    d = Path(p.path("edit_v001"))
    for f in (d / "_build").iterdir(): f.write_text('{"segs": [["take", 3, 10], ["take", 12, 20]], "fps": 30}')
    (d / "Talk_take_01_16x9.srt").write_text("1\n00:00:00,500 --> 00:00:03,900\nGood morning\n", encoding="utf-8")
    got = info(p)
    assert got.length == 24 and got.captions == [(.5, 3.9, "Good morning")] and got.pieces == [("take", 3, 10, 0.0), ("take", 12, 20, 7)]
    for f in (d / "_build").iterdir(): f.write_text("broken")
    assert info(p).pieces == []


def test_places_end_on_a_caption_edge(p, folder):
    i = info(p)
    opening = mc.new_cue("opening", track(folder), i, [])
    assert (opening["t0"], opening["t1"]) == (0, 7.7) and (opening["under"], opening["gap"], opening["dips"]) == (20, 14, True)
    ending = mc.new_cue("ending", track(folder), i, [opening])
    assert ending["t0"] in [c[0] for c in CAPTIONS] and ending["t1"] == 24
    both = mc.place([opening], ending)
    whole = mc.new_cue("whole", track(folder, seconds=5.0), i, both)
    assert (whole["t0"], whole["t1"]) == (7.7, ending["t0"]) and whole["loop"]
    assert mc.new_cue("whole", track(folder), i, [])["loop"] is False
    with pytest.raises(mc.Refused): mc.new_cue("bed", track(folder), i, [dict(whole, t0=0, t1=24)])


def test_the_whole_talk_makes_room_and_takes_it_back(p, folder):
    i = info(p)
    whole = mc.new_cue("whole", track(folder), i, [])
    opening = mc.new_cue("opening", track(folder), i, [whole])
    cues = mc.place([whole], opening)
    assert [(c["role"], c["t0"], c["t1"]) for c in cues] == [("opening", 0, 7.7), ("whole", 7.7, 24)]
    assert mc.take_out(cues, cues[0])[0]["t0"] == 0
    bed = dict(opening, role="bed", t0=10, t1=12)
    with pytest.raises(mc.Refused, match="whole talk"): mc.place([whole], bed)
    with pytest.raises(mc.Refused, match="opening"): mc.place([opening], dict(bed, t0=5))
    assert len(mc.place([whole], dict(bed, role="effect"))) == 2


def test_moving_by_lines_and_half_seconds_stays_inside(p, folder):
    i = info(p)
    a, b = (dict(mc.new_cue("opening", track(folder), i, []), role="bed", t0=x, t1=y) for x, y in ((4.3, 7.7), (11.9, 15.3)))
    assert mc.line_edge(i, 7.7, True, 1) == 11.5 and mc.line_edge(i, 4.3, False, -1) == .5 and mc.line_edge(i, 0, False, -1) is None
    assert mc.moved([a, b], a, True, 14, 24)["t1"] == 11.9                 # up to the neighbor
    assert mc.moved([a, b], a, True, 2, 24)["t1"] == 5.3                   # a second at least
    assert mc.moved([a, b], b, False, 1, 24)["t0"] == 7.7
    assert mc.moved([a, b], b, True, 99, 24)["t1"] == 24


def test_limits_of_a_cue():
    c = mc.clean({"t0": 0, "t1": 3, "track": "a.mp3", "under": 12, "gap": 14, "fade_in": 2, "fade_out": 9}, 24)
    assert c["gap"] == 12 and c["fade_in"] + c["fade_out"] <= 3
    assert mc.clean({"t0": 0, "t1": 9, "track": "a.mp3", "db_under_voice": 26}, 24)["under"] == 26
    assert mc.clean({"t0": 5, "t1": 5.5, "track": "a.mp3"}, 24) is None and mc.clean({"t0": 0, "t1": "x", "track": "a"}, 24) is None
    assert [mc.loud_words(v) for v in (30, 25, 20, 12)] == ["Faint", "Quiet", "Medium", "Louder"]


def test_choices_survive_a_track_that_went_away(p, folder):
    i = info(p)
    cues = mc.place([mc.new_cue("opening", track(folder), i, [])], mc.new_cue("ending", track(folder, "ending/Last Light.mp3"), i, []))
    here = lambda c: bool(mc.found_file(c, str(folder)))
    assert mc.save_choices(i, str(folder), cues, here)
    file = Path(mc.choices_file(i.path)); first = file.stat().st_mtime_ns
    assert not mc.save_choices(i, str(folder), cues, here) and file.stat().st_mtime_ns == first       # unchanged: its age stays
    assert mc.load_choices(i.path, i.length, str(folder)) == cues
    (folder / "ending/Last Light.mp3").rename(folder / "away.mp3")
    got = mc.load_choices(i.path, i.length, str(folder))
    assert [c["file"] == "" for c in got] == [False, True]
    mc.save_choices(i, str(folder), got, here)
    saved = json.loads(file.read_text(encoding="utf-8"))
    assert saved["version"] == 2 and saved["video"] == "Talk_take_01_16x9"
    assert [c["role"] for c in saved["approved"]] == ["opening"] and [c["role"] for c in saved["set_aside"]] == ["ending"]
    (folder / "away.mp3").rename(folder / "ending/Last Light.mp3")
    assert all(here(c) for c in mc.load_choices(i.path, i.length, str(folder)))


def test_a_newer_or_broken_file_is_not_lost(p, folder):
    i = info(p); file = Path(mc.choices_file(i.path)); file.parent.mkdir()
    file.write_text('{"version": 3, "approved": []}')
    with pytest.raises(mc.Refused): mc.load_choices(i.path, i.length)
    with pytest.raises(mc.Refused): mc.save_choices(i, "", [mc.new_cue("opening", track(folder), i, [])], lambda c: True)
    assert '"version": 3' in file.read_text()
    file.write_text("{broken")
    assert mc.load_choices(i.path, i.length) == []
    cues, note, keep = mc.read_choices(i.path, i.length)
    assert cues == [] and keep and "could not be read" in note
    cue = mc.new_cue("opening", track(folder), i, [])
    mc.save_choices(i, "", [cue], lambda c: True, keep)
    assert (file.parent / "approved_old_1.json").read_text() == "{broken"
    file.write_text(json.dumps({"version": 2, "approved": [cue, 7, dict(cue, t0="x")]}))
    cues, note, keep = mc.read_choices(i.path, i.length); assert len(cues) == 1 and keep and "2 pieces" in note, note


def test_only_what_the_engine_takes_counts(tmp_path):
    for name, has, good in (("broll", mc.has_pictures, [2]), ("music", mc.has_music, [None, 1, 2])):
        (tmp_path / name).mkdir()
        for v in (None, 1, 2, 3):
            (tmp_path / name / "approved.json").write_text(json.dumps({"version": v, "approved": [{"t0": 1}]}))
            assert has(str(tmp_path)) == (v in good), (name, v)
    assert mc.included({}, "music") and mc.included({"accepted": {"16x9": "broll_music"}}, "music") and not mc.included({"accepted": {"16x9": "plain"}}, "music")


def test_the_piece_to_hear_holds_a_voice(p, folder):
    i = info(p)
    c = mc.new_cue("opening", track(folder), i, [])
    assert mc.preview_span(c, i) == (0, 12)
    a, b = mc.preview_span(dict(c, t0=17.0, t1=24.0), i); assert (a, b) == (12, 24)
    late = mc.EditInfo("e", "", "v", [], 60, [(40, 44, "late words")])
    a, b = mc.preview_span(dict(c, t0=0, t1=60), late); assert b - a == 12 and a < 40 < 44 <= b


def test_bring_over_by_role_and_by_words(p, folder):
    old, new = info(p), info(p, "edit_v002")
    make = lambda role, t0, t1, under=20: dict(mc.new_cue("opening", track(folder), old, []), role=role, t0=t0, t1=t1, under=under)
    cues = [make("opening", 0, 3.9, 25), make("bed", 8.1, 11.5), make("bed", 11.9, 15.3), make("ending", 19.5, 24)]
    # bed 1: take 11.1 to 14.5, kept to 14.0. bed 2: take 14.9 to 18.3, cut out.
    got, missed = mc.bring_over(old, cues, new, [])
    assert [(c["role"], c["t0"], c["t1"]) for c in got][:2] == [("opening", 0, 3.7), ("bed", 4.1, 7.0)]
    assert got[0]["under"] == 25 and got[-1]["role"] == "ending" and got[-1]["t1"] == 19
    assert len(missed) == 1 and missed[0][0] is cues[2] and "not in this version" in missed[0][1]
    new.take = "Another"
    assert "another recording" in mc.bring_over(old, cues[1:2], new, [])[1][0][1]


def test_only_versions_with_music_are_offered(p, folder):
    assert mc.others_with_music(p, "edit_v002") == []
    i = info(p); mc.save_choices(i, str(folder), [mc.new_cue("opening", track(folder), i, [])], lambda c: True)
    assert mc.others_with_music(p, "edit_v002") == ["edit_v001"] and mc.others_with_music(p, "edit_v001") == []


def test_what_the_person_is_told_afterwards(p):
    d = Path(p.path("edit_v001")); (d / "x_music_check.json").write_text(json.dumps(
        {"version": 1, "problems": [{"code": "clipping", "level": "WARN", "text": "The sound is too loud at 0:04."}, {"level": "INFO", "text": "no"}],
         "not_measured": [{"code": "loudness", "why": "the voice spans were missing"}]}))
    said = mc.outcome(p.path, {"videos": {"16x9": "edit_v001/x_music.mp4"}, "warnings": ["the sound is too loud"]},
                      [("info", "the finished sound is -14.2 LUFS, true peak -1.4 dB"), ("warn", "the sound is too loud")])
    assert said == ["The finished sound has the usual loudness for YouTube. (-14.2 LUFS)", "The sound is too loud", "The sound is too loud at 0:04.",
                    "Not checked: the voice spans were missing"]
    assert "not measured" in mc.outcome(p.path, {}, [])[0] and "louder" in mc.loudness_words(["-9.0 LUFS"])


def test_a_level_kept_for_the_voice_is_not_called_a_fault():
    said = mc.loudness_words(["the finished sound is -16.6 LUFS, true peak -1.6 dB, as quiet as the video without music, to keep the tone of the voice"])
    assert "without music" in said and "-16.6" in said and "quieter than most" in mc.loudness_words(["the finished sound is -16.6 LUFS, true peak -1.6 dB"])
