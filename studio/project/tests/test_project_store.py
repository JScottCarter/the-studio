"""The project store: round trips, states, old folders, the finished files. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
import tempfile

import pytest

from studio.core import atomic, version
from studio.project import finished, scan, states
from studio.project.store import Project, ProjectError, list_projects


def tmp():
    return tempfile.mkdtemp(dir=os.environ.get("STUDIO_TEST_TMP"))


def put(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f: f.write(text)
    return path


def build(folder, edit, take="Talk_take_01", shapes=("16x9", "9x16"), qa=True, fails=0):
    """What a make_video leaves in a build folder, as small stand-in files."""
    for s in shapes:
        put(os.path.join(folder, edit, "%s_%s.mp4" % (take, s)), "video %s %s" % (edit, s))
        if qa: put(os.path.join(folder, edit, "%s_%s_QA.json" % (take, s)),
                   json.dumps({"fails": fails, "warns": 1, "results": [["WARN", "the head fills most of the frame"]]}))
    put(os.path.join(folder, edit, "%s_16x9.srt" % take), "1\n")


def snapshot(folder):
    out = {}
    for base, _, files in os.walk(folder):
        for f in files:
            p = os.path.join(base, f)
            out[os.path.relpath(p, folder)] = (os.path.getsize(p), os.path.getmtime(p))
    return out


def new_project(name="Talk"):
    p = Project.create(name, tmp())
    put(os.path.join(p.folder, "takes", "Talk_take_01.mp4"))
    p.refresh(); p.save()
    return p


# ---------------------------------------------------------------- round trips
def test_create_writes_the_contract_fields():
    p = Project.create("Gettysburg Address", tmp())
    d = atomic.read_json(p.file)
    for key in ("schema", "app_version", "id", "name", "stem", "created", "modified", "state", "script", "source",
                "takes", "chosen_take", "options", "edits", "kept_edit", "reviewed", "finished", "last_job"):
        assert key in d, key
    assert d["schema"] == version.PROJECT_SCHEMA and d["stem"] == "Gettysburg_Address" and d["state"] == "draft"
    assert d["finished"] == {"16x9": None, "9x16": None}
    raw = open(p.file, "rb").read()
    assert not raw.startswith(b"\xef\xbb\xbf") and b'\n  "schema"' in raw and raw.endswith(b"\n")


def test_round_trip_keeps_unknown_fields_and_bak():
    p = new_project()
    p.data["from_a_later_studio"] = {"x": [1, 2]}
    p.save()
    p.set_option("look", "style:evening")
    q = Project.open(p.folder)
    assert q.data["from_a_later_studio"] == {"x": [1, 2]} and q.data["options"]["look"] == "style:evening"
    assert q.data["id"] == p.data["id"]
    assert os.path.isfile(p.file + ".bak") and not os.path.exists(p.file + ".tmp")
    assert "takes/Talk_take_01.mp4" in json.dumps(q.data) and "\\\\" not in open(p.file, encoding="utf-8").read()


def test_stem_and_name_rules():
    assert scan.make_stem("Dana's bakery: day 1!") == "Dana_s_bakery_day_1"
    assert len(scan.make_stem("x" * 90)) == 40
    assert scan.take_stem("Gettysburg_Address_take_03.mp4") == "Gettysburg_Address"
    try: Project.create("   ", tmp()); assert False
    except ProjectError: pass
    parent = tmp()
    Project.create("Same", parent)
    try: Project.create("Same", parent); assert False
    except ProjectError: pass


def test_windows_path_limit_refuses_and_changes_nothing():
    parent = tmp()
    try:
        Project.create("n" * 120, parent, system="windows"); assert False
    except ProjectError as e:
        assert "too long" in str(e)
    assert os.listdir(parent) == []


def test_newer_schema_is_refused_and_untouched():
    p = new_project()
    d = atomic.read_json(p.file); d["schema"] = version.PROJECT_SCHEMA + 1
    atomic.write_json(p.file, d, keep_bak=False)
    before = open(p.file, "rb").read()
    try: Project.open(p.folder); assert False
    except ProjectError as e: assert "newer Studio" in str(e)
    assert open(p.file, "rb").read() == before


def test_broken_file_falls_back_to_bak():
    p = new_project()
    p.set_option("look", "none")
    with open(p.file, "w", encoding="utf-8") as f: f.write("{ this is not json")
    q = Project.open(p.folder)
    assert q.came_from == "bak" and q.name == "Talk" and q.data["id"] == p.data["id"]


def test_bring_in_copies_and_never_moves():
    p = Project.create("Phone", tmp())
    src = put(os.path.join(tmp(), "holiday clip.mp4"), "the person's own file")
    rel = p.bring_in(src)
    assert rel == "takes/holiday clip.mp4" and os.path.isfile(src) and open(src).read() == "the person's own file"
    assert p.data["source"] == "outside" and p.chosen_take() == rel and p.state == "recorded"
    assert p.bring_in(src) == "takes/holiday clip_2.mp4"
    try: p.bring_in(put(os.path.join(tmp(), "notes.docx"))); assert False
    except ProjectError: pass


def test_list_projects():
    parent = tmp()
    Project.create("One", parent); Project.create("Two", parent)
    os.makedirs(os.path.join(parent, "not a project"))
    assert sorted(s["name"] for s in list_projects(parent)) == ["One", "Two"]


# ---------------------------------------------------------------- the state table, every row
def test_state_draft_with_no_take_and_with_only_bad_takes():
    p = Project.create("Talk", tmp())
    assert p.state == "draft"
    put(os.path.join(p.folder, "takes", "Talk_take_01_BAD.mp4"))
    p.refresh()
    assert p.takes()[0]["flag"] == "BAD" and p.state == "draft"


def test_state_recorded_until_an_edit_is_kept():
    p = new_project()
    assert p.state == "recorded"
    build(p.folder, "edit_v001", qa=False)                    # a build with no check files is not an edit yet
    p.refresh(); p.data["kept_edit"] = "edit_v001"
    assert p.edit("edit_v001")["status"] == "interrupted" and p.state == "recorded"


def test_state_edited_needs_done_videos_and_check_files():
    p = new_project()
    build(p.folder, "edit_v001")
    p.record_edit("edit_v001", "20261219-153100-make_video", "done", "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"], "look": "none"})
    assert p.data["kept_edit"] == "edit_v001" and p.state == "edited"
    os.remove(os.path.join(p.folder, "edit_v001", "Talk_take_01_9x16_QA.json"))
    assert p.state == "recorded"                              # a state can go back


def test_state_reviewed_by_reading_the_check_and_by_an_answered_ai_review():
    p = new_project()
    build(p.folder, "edit_v001")
    p.record_edit("edit_v001", "j", "done", "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"]})
    p.mark_reviewed("check_read")
    assert p.state == "reviewed"
    rnd = "edit_v001/review/round_1"
    p.mark_reviewed("ai_review", rnd)
    assert p.state == "edited"                                # no findings.json yet
    finding = {"group": "yes", "t0": 12.34, "action": {"type": "cut", "t0": 12.34, "t1": 13.0}}
    put(p.path(rnd + "/findings.json"), json.dumps({"findings": [finding, {"group": "auto", "t0": 1, "action": {"type": "shot"}}]}))
    assert p.state == "edited"                                # a word-changing item has no answer
    put(p.path(rnd + "/decisions.json"), json.dumps({"decisions": [{"key": "cut@12.3", "answer": "no"}]}))
    assert p.state == "reviewed"


def test_state_ready_and_back_when_a_new_edit_is_kept():
    p = new_project()
    build(p.folder, "edit_v001")
    p.record_edit("edit_v001", "j", "done", "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"]})
    p.mark_reviewed("check_read")
    finished.this_is_the_one(p, "16x9")
    assert p.state == "reviewed"                              # one wanted shape still has no finished file
    finished.this_is_the_one(p, "9x16")
    assert p.state == "ready" and atomic.read_json(p.file)["state"] == "ready"
    build(p.folder, "edit_v002")
    p.record_edit("edit_v002", "j2", "done", "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"]})
    assert p.data["reviewed"] is None and p.state == "edited"
    assert states.finished_status(p.folder, p.data, "16x9") == "out_of_date"       # the files stay
    assert os.path.isfile(finished.finished_path(p, "16x9"))


def test_a_failing_check_does_not_block_ready():
    p = new_project()
    build(p.folder, "edit_v001", fails=2)
    p.record_edit("edit_v001", "j", "done", "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"]})
    assert p.kept()["videos"]["16x9"]["check"] == "FAIL"
    p.mark_reviewed("check_read")
    for s in ("16x9", "9x16"): finished.this_is_the_one(p, s)
    assert p.state == "ready"


# ---------------------------------------------------------------- old folders and lost files
def old_tools_folder():
    folder = os.path.join(tmp(), "Gettysburg")
    put(os.path.join(folder, "Gettysburg.txt"), "Four score and seven years ago")
    for n in (1, 2): put(os.path.join(folder, "takes", "Gettysburg_take_0%d.mp4" % n))
    put(os.path.join(folder, "takes", "takes_log.csv"))
    build(folder, "edit", take="Gettysburg_take_02")
    build(folder, "edit_auto_r1", take="Gettysburg_take_02", shapes=("16x9",))
    put(os.path.join(folder, "WATCH", "auto_r1 WIDE (YouTube) - Gettysburg_take_02.mp4"))
    return folder


def test_old_tools_folder_opens_without_moving_a_file():
    folder = old_tools_folder()
    before = snapshot(folder)
    p = Project.open(folder)
    after = snapshot(folder)
    assert set(after) - set(before) == {"project.json"}, set(after) - set(before)
    assert all(after[k] == before[k] for k in before)
    assert p.came_from == "rebuilt" and p.stem == "Gettysburg" and p.data["script"] == "Gettysburg.txt"
    assert p.data["source"] == "teleprompter" and len(p.takes()) == 2
    assert {e["folder"]: e["status"] for e in p.edits()} == {"edit": "imported", "edit_auto_r1": "imported"}
    assert p.data["kept_edit"] is None and p.state == "recorded"      # none is kept until the person picks one
    p.keep("edit")
    assert p.state == "edited" and p.next_edit_folder() == "edit_v001"
    again = snapshot(folder)
    assert set(again) - set(before) == {"project.json", "project.json.bak"}


def test_rebuild_a_lost_project_json():
    p = new_project()
    build(p.folder, "edit_v001")
    build(p.folder, "edit_v002", qa=False)
    put(os.path.join(p.folder, "edit_v003", "CANCELLED.txt"))
    p.record_edit("edit_v001", "j", "done", "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"]})
    p.mark_reviewed("check_read")
    finished.this_is_the_one(p, "16x9")
    os.remove(p.file); os.remove(p.file + ".bak")
    q = Project.open(p.folder)
    assert q.came_from == "rebuilt" and q.stem == "Talk" and [t["file"] for t in q.takes()] == ["takes/Talk_take_01.mp4"]
    assert {e["folder"]: e["status"] for e in q.edits()} == {"edit_v001": "done", "edit_v002": "interrupted", "edit_v003": "cancelled"}
    assert q.data["finished"]["16x9"]["file"] == "finished/YouTube - Talk - V001.mp4" and q.data["finished"]["9x16"] is None
    assert q.data["kept_edit"] is None and q.data["reviewed"] is None       # choices are asked again
    assert q.next_edit_folder() == "edit_v004" and os.path.isfile(q.file)


# ---------------------------------------------------------------- finished/
def test_finished_holds_one_file_per_shape_after_three_replaces():
    p = new_project("Dana's bakery")
    for n in (1, 2, 3):
        edit = "edit_v00%d" % n
        build(p.folder, edit)
        p.record_edit(edit, "j%d" % n, "done", "takes/Talk_take_01.mp4", {"shapes": ["16x9", "9x16"]})
        for s in ("16x9", "9x16"): finished.this_is_the_one(p, s, now=1797700000 + n)
    assert finished.videos_in_finished(p) == ["Shorts, Reels, TikTok - Dana's bakery - V003.mp4", "YouTube - Dana's bakery - V003.mp4"]
    assert os.path.isfile(p.path("finished/YouTube - Dana's bakery - V003.srt"))
    wide = p.data["finished"]["16x9"]
    assert wide["from"] == "edit_v003/Talk_take_01_16x9.mp4" and wide["captions"] == "finished/YouTube - Dana's bakery - V003.srt"
    assert open(p.path(wide["file"])).read() == "video edit_v003 16x9" and len(wide["sha1"]) == 40
    previous = os.listdir(p.path("finished/_previous"))
    assert len([n for n in previous if n.endswith(".mp4")]) == 4      # two shapes, replaced twice each: nothing deleted
    assert open(p.path("edit_v001/Talk_take_01_16x9.mp4")).read() == "video edit_v001 16x9"   # the engine's file stays
    assert not [n for n in os.listdir(p.path("finished")) if n.endswith(".tmp")]


def test_existing_unversioned_export_survives_and_is_archived():
    p = new_project()
    build(p.folder, "edit_v008")
    p.record_edit("edit_v008", "j", "done", "takes/Talk_take_01.mp4", {})
    put(p.path("finished/YouTube - Talk.mp4"), "older export")
    put(p.path("finished/YouTube - Talk.srt"), "older subtitles")
    legacy = scan.find_finished(p.folder)["16x9"]
    assert legacy["file"] == "finished/YouTube - Talk.mp4"
    assert finished.mode_for(legacy, "16x9") == "separate"
    finished.this_is_the_one(p, "16x9")
    assert finished.videos_in_finished(p) == ["YouTube - Talk - V008.mp4"]
    archive = p.path("finished/_previous")
    assert {open(os.path.join(archive, n)).read() for n in os.listdir(archive)} == {"older export", "older subtitles"}


def test_this_is_the_one_needs_a_kept_edit():
    p = new_project()
    try: finished.this_is_the_one(p, "16x9"); assert False
    except ProjectError: pass
    assert not os.path.exists(p.path("finished"))


def test_no_project_in_a_working_folder(tmp_path):
    folder = tmp_path / "_build"                         # short: Windows allows 100 letters in all
    folder.mkdir()
    with pytest.raises(ProjectError, match="working folder"): Project.open(str(folder))
    assert not list(folder.iterdir())
    Project.create("Speech", str(tmp_path))                 # one that was opened there before still opens
    (folder / "project.json").write_bytes((tmp_path / "Speech" / "project.json").read_bytes())
    assert Project.open(str(folder)).name == "Speech"
