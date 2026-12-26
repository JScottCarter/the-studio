"""What was cut or left in belongs to the recording, so it is there for the next version. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path

from studio.jobs import word_cuts
from studio.rooms import changes as ch, talk

import words_stand_in

TAKE, OTHER = "takes/Wooden_boat_take_01.mp4", "takes/Wooden_boat_take_02.mp4"


def version(p, n, cuts=(), take=TAKE):
    folder = "edit_v%03d" % n
    Path(p.path(folder)).mkdir(exist_ok=True)
    return p.record_edit(folder, "j%d" % n, "done", take, {"cuts": list(cuts)})


def test_cuts_stay_with_the_recording(tmp_path):
    p = words_stand_in.project(tmp_path, video=False)
    p.data["edits"], p.data["kept_edit"] = [], None
    one = version(p, 1)
    # a project from before: a pick that was never made into a video, and the version after it
    p.set_option("changes", {"edit_v001": {"pauses": "tidy", "items": [{"kind": "cut", "t0": 4, "t1": 5, "text": "that"}]}})
    two = version(p, 2)
    assert ch.wanted_cuts(p, TAKE, two) == ["4.000-5.000"] and ch.wanted_cuts(p, OTHER) == []
    ch.version_made(p, two)
    assert ch.wanted_cuts(p, TAKE, two) == ["4.000-5.000"], "a version from picked suggestions does not have it, and it still waits"
    # a review cuts one line and puts another back
    three = version(p, 3, ["4.000-5.000", "7.000-8.000"]); ch.version_made(p, three)
    four = version(p, 4, ["4.000-5.000", "7.000-8.000"])
    Path(p.path("edit_v004/cuts_now.json")).write_text(json.dumps(["7.000-8.000", "9.000-9.500"]))
    ch.version_made(p, four, source=three)
    assert ch.remembered(p, TAKE) == ([(7, 8), (9, 9.5)], [(4, 5)])
    assert ch.wanted_cuts(p, TAKE, three) == ["7.000-8.000", "9.000-9.500"], "what was put back does not come in again with an older version"
    # made without them, on purpose
    ch.version_made(p, version(p, 5), dropped=True)
    assert ch.wanted_cuts(p, TAKE, p.edit("edit_v005")) == []
    q = type(p).open(p.folder)
    assert ch.remembered(q, TAKE)[1] == [(4, 5), (7, 8), (9, 9.5)], "kept with the project"
    p.set_option("decided", {TAKE: {"cuts": 3, "left": ["x"]}}); assert ch.remembered(p, TAKE) == ([], [])


def test_a_cut_put_back_before_the_update_stays_back(tmp_path):
    p = words_stand_in.project(tmp_path, video=False)
    p.data["edits"], p.data["kept_edit"] = [], None
    version(p, 1, ["4-5"]); two = version(p, 2)
    assert ch.wanted_cuts(p, TAKE, two) == []


def test_neighbours_stay_two_cuts_and_go_out_as_one(tmp_path):
    p = words_stand_in.project(tmp_path, video=False)
    p.data["edits"], p.data["kept_edit"] = [], None
    ch.remember(p, TAKE, [(5, 6), (4, 5)], [])
    ch.version_made(p, version(p, 1, ["4.000-6.000"]))
    assert ch.remembered(p, TAKE)[0] == [(4, 5), (5, 6)] and ch.wanted_cuts(p, TAKE) == ["4.000-6.000"]


def test_the_words_of_a_run_reach_the_page():
    rows = [word_cuts.Row(n, "that", 1 + n, 1.4 + n) for n in range(3)]
    row = {"t0": 1, "t1": 2, "text": "that", "sure": .9, "cut_ok": True}
    get = lambda more: word_cuts.repeats(word_cuts.Words(rows, [], said_twice=[dict(row, **more)]))[0]["run"]
    assert get({"run": [1.2, 2.2, 3.2], "over": 1}) == ((1.2, 2.2, 3.2), 1) and get({}) is None and get({"run": [1, "x"], "over": 1}) is None
    title = lambda more: talk.Talk(word_cuts, word_cuts.Words(rows, [], said_twice=[dict(row, **more)])).repeats()[0].title
    assert title({}) == "Said twice" and title({"run": [1.2, 2.2, 3.2], "over": 1}) == "Said 3 times, and your script has it 2 times,"
    assert title({"run": [1.2, 2.2], "over": 1}) == "Said 2 times, and your script has it once,"


def ticked(p, n, fixes, typed=(), **more):
    v = version(p, n); v["options"].update(caption_words=[dict(c) for c in typed], **more)
    Path(p.path("edit_v%03d/review_fixes.json" % n)).write_text(json.dumps({"polish": {}, "captions": fixes}))
    return v


BREAK, OTHER_BREAK = {"t": 6.05, "lines": ["So, we never", "sell pears."]}, {"t": 20.05, "lines": ["one two", "three"], "t0": 20, "t1": 22}


def test_caption_fixes_from_a_review_stay_with_the_recording(tmp_path):
    p = words_stand_in.project(tmp_path, video=False)
    p.data["edits"], p.data["kept_edit"] = [], None
    get = lambda typed=(), v=None, now=(): ch.with_captions(p, {"take": TAKE, "caption_words": list(typed)}, v, now)["caption_fixes"]
    word = lambda c: dict(c, words=True)
    assert get() == []
    # a project from before: ticked for version 1, and lost in version 2
    ticked(p, 1, [BREAK, OTHER_BREAK]); two = version(p, 2)
    p.set_option("decided", {TAKE: {"cuts": ["4-5"], "left": []}})
    assert get() == [BREAK, OTHER_BREAK] and ch.with_captions(p, {"take": OTHER})["caption_fixes"] == []
    ch.version_made(p, two); assert get() == [BREAK, OTHER_BREAK]
    # typed now is the newest, and a review of that version is newer still
    mine = {"t": 6.0, "lines": ["So, we never sell", "pears."]}
    given = get([mine], two, [mine]); assert given == [BREAK, OTHER_BREAK, word(mine)]
    three = ticked(p, 3, [dict(BREAK, t=6.1)], typed=[mine], caption_fixes=given); ch.version_made(p, three)
    assert get([mine], three) == given + [dict(BREAK, t=6.1)]
    # what was typed first is typed again: newest again, and the break made for the first one stays before it
    assert get([mine], three, [mine]) == given + [dict(BREAK, t=6.1), word(mine)]
    # two reviews, one after the other, reword one caption: the second holds
    one, second = {"t": 30, "lines": ["one"], "words": True}, {"t": 30, "lines": ["second"], "words": True}
    ch.version_made(p, ticked(p, 4, [one])); ch.version_made(p, ticked(p, 5, [one, second]))
    assert get()[-2:] == [one, second]
    q = type(p).open(p.folder); assert ch.with_captions(q, {"take": TAKE})["caption_fixes"] == get(), "kept with the project"
    ch.remember(p, TAKE, [], []); assert second in get(), "a cut does not take them away"
    assert ch.said({"caption_words": [mine], "caption_fixes": [word(mine), BREAK]}) == "1 caption in your words, 1 caption fix from before"
    # the person did not want them; an older version that has them brings them back
    six = version(p, 6); six["options"]["caption_fixes"] = []; ch.version_made(p, six, dropped=True)
    assert get() == [] == get((), six) and get((), p.edit("edit_v005")) == [one, second]
    Path(p.path("edit_v006/review_fixes.json")).write_text('{"captions": [{"t": "x"}, 3, {"t": 1, "lines": [""]}]}')
    ch.version_made(p, six); assert get() == []


def test_two_lists_of_caption_fixes_become_one():
    word = lambda t, *lines: {"t": t, "lines": list(lines), "words": True}
    w, w2, x, other = word(6, "one two"), word(6, "three"), {"t": 1, "lines": ["a", "b"]}, {"t": 20, "lines": ["c"]}
    pair = [{"t": 6.05, "lines": ["one"], "t0": 6, "t1": 7}, {"t": 9, "lines": ["two c"], "t0": 7.04, "t1": 10}]
    assert ch._after([w, *pair], [w, x]) == [w, *pair, x], "the moved phrase was made for that wording"
    assert ch._after([other, w, *pair], [w, x]) == [other, w, *pair, x]
    assert ch._after([w, w2, other], [w, x]) == [w, other, x], "the version that is reviewed again is newer than the other wording"
    line = {"t": 6, "lines": ["on", "e"]}
    assert ch._after([line, *pair], [line]) == [line], "both halves go"
    assert ch._after([w, x], [x, w]) == [x, w] and ch._after([], [w]) == [w] == ch._after([w], [])
    assert ch._after([w], [x, w, line]) == [x, w, line], "the newer list keeps its own order"
