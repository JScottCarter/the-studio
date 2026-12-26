"""Cuts chosen as words: where they fall, what goes, and what is refused. SPDX-License-Identifier: GPL-3.0-or-later"""
import json

import pytest

from studio.jobs import word_cuts as wc

# text, t0, t1, start measured, end measured. "very" and "good" run together.
TALK = [("Hello", 1, 1.4, 1, 1), ("there.", 1.8, 2.2, 1, 1), ("This", 3.4, 3.6, 1, 1), ("is", 3.8, 3.95, 1, 1), ("very", 4.2, 4.5, 1, 0),
        ("good", 4.5, 4.8, 0, 1), ("um", 5.3, 5.5, 1, 1), ("news.", 5.9, 6.4, 1, 1), ("Bye.", 8, 8.4, 1, 1)]


def edit(root, talk=TALK, version=2, cuts=(), why=(), **more):
    work = root / "_build" / "take"; work.mkdir(parents=True)
    words = [dict(w=w, t0=a, t1=b) for w, a, b, *_ in talk]
    if version == 2:
        for w, (_, _, _, m0, m1) in zip(words, talk):
            w.update({"sure": .95, "from": "aligned", "cut_ok": bool(m0 and m1), "edge_ok": [bool(m0), bool(m1)]})
    data = dict(words=words, start=.5, end=9.0, heard=[], not_said=[], restarts=more.pop("restarts", []))
    if version == 2: data.update(version=2, repeats=more.pop("repeats", []), timing_note="")
    (work / "words.json").write_text(json.dumps(data), encoding="utf-8")
    plan = dict(start=.5, end=9.0, srt_start=.5, cuts=[list(c) for c in cuts], cut_why=list(why), **more)
    (root / "take_edit.json").write_text(json.dumps(plan), encoding="utf-8")
    return wc.load(root, "take")


def test_a_cut_falls_in_the_quiet_beside_the_words(tmp_path):
    w = edit(tmp_path)
    t0, t1, text, safe, why = wc.cut_for(w, 6, 6)
    assert (text, safe, why) == ("um", True, "")
    assert 4.8 + wc.AWAY <= t0 <= 5.3 - .02 and 5.5 + .02 <= t1 <= 5.9 - wc.AWAY
    assert .35 <= (t0 - 4.8) + (5.9 - t1) <= .45                       # one natural pause is left, not two and not none
    assert wc.removed_text(w, t0, t1) == "um"
    t0, t1, text, safe, _ = wc.cut_for(w, 2, 7)
    assert text == "This is very good um news." and safe and wc.removed_text(w, t0, t1) == text
    assert .6 <= (t0 - 2.2) + (8 - t1) <= .7                           # after a sentence the pause is longer


def test_words_that_run_together_are_never_called_safe(tmp_path):
    w = edit(tmp_path)
    cut = wc.cut_for(w, 5, 5)
    assert not cut.safe and "run together" in cut.why and "Listen first" in cut.why and abs(cut.t0 - 4.5) < .001
    assert wc.cut_for(w, 4, 5).safe                                    # both together have a silence on each side


def test_the_first_and_last_word_go_up_to_the_ends(tmp_path):
    w = edit(tmp_path)
    assert .5 <= wc.cut_for(w, 0, 0).t0 < 1 and 8.4 < wc.cut_for(w, 8, 8).t1 <= 9


def test_choices_that_make_no_sense_are_refused(tmp_path):
    w = edit(tmp_path, cuts=[(4.1, 4.85), (6.7, 7.6)], why=["asked", "pause"], pickups=[{"t0": 5.2, "t1": 5.6}])
    assert [r.state for r in w.rows] == ["kept"] * 4 + ["cut"] * 2 + ["kept"] * 2 + ["pause cut", "kept"]
    pause = next(r.index for r in w.rows if r.state == "pause cut")
    for first, last in ((3, 4), (4, 5), (0, 9), (pause, pause), (5, 3), (-1, 0), (0, 99), (6, 6)):
        with pytest.raises(wc.Refused) as e: wc.cut_for(w, first, last)
        assert str(e.value).endswith(".")


def test_a_cut_beside_a_cut_leaves_no_sliver(tmp_path):
    w = edit(tmp_path, cuts=[(4.1, 5.0)], why=["asked"])
    cut = wc.cut_for(w, 6, 6)
    assert cut.t0 == 5.0 and wc.merge([[4.1, 5.0]], cut) == [[4.1, cut.t1]]


def test_an_old_edit_works_and_asks_to_listen(tmp_path):
    w = edit(tmp_path, version=1, cuts=[(.6, .9)], why=["pause"], restarts=[[6.9, 7.9, "bye now"]])
    assert all(r.cut_ok is None and r.sure is None for r in w.rows)
    i = next(r.index for r in w.rows if r.text == "um")
    cut = wc.cut_for(w, i, i)
    assert cut.text == "um" and 4.8 < cut.t0 < 5.3 and not cut.safe and "Listen first" in cut.why
    assert [r["text"] for r in wc.repeats(w)] == ["bye now"]


def test_rough_times_are_not_safe(tmp_path):
    w = edit(tmp_path)
    for r in w.rows: r.source, r.sure, r.cut_ok, r.edges = "heard", None, None, (None, None)
    w.measured, w.note = False, "The exact word times could not be measured (no model). The rough times are used."
    assert not wc.cut_for(w, 6, 6).safe
    w = edit(tmp_path / "b"); w.rows[6].sure = .3
    assert not wc.cut_for(w, 6, 6).safe and not wc.cut_for(w, 5, 7).safe


def test_repeats_come_with_a_cut_and_are_shown_as_words(tmp_path):
    said = [dict(t0=2.5, t1=3.35, text="this is", kind="restart", sure=.7, cut_ok=True), dict(t0=6.8, t1=7.9, text="by", kind="repeat", sure=.3, cut_ok=False),
            dict(t0=4.1, t1=4.95, text="very good", kind="restart", sure=.95, cut_ok=True)]
    w = edit(tmp_path, repeats=said, cuts=[(4.0, 5.0)], why=["restart"])
    one, two, three = wc.repeats(w)
    assert one["cut"] == (2.5, 3.35, "this is", True, "") and not one["done"]
    assert two["done"] and two["cut"] is None                          # taken out by the engine already
    assert not three["cut"].safe
    i = next(r.index for r in w.rows if r.text == "this is")
    assert w.rows[i].state == "kept" and wc.cut_for(w, i, i)[:4] == (2.5, 3.35, "this is", True)
    assert [r.index for r in w.rows] == list(range(len(w.rows)))
    assert wc.cut_for(w, i + 1, i + 1).t0 == 3.35                      # beside it: the same point


def test_merge_and_restore():
    cuts = wc.merge(wc.merge([], (5, 6)), (1, 2))
    assert cuts == [[1, 2], [5, 6]] and wc.merge(cuts, (1.5, 5.2)) == [[1, 6]]
    assert wc.restore(cuts, 0) == [[5, 6]] and cuts == [[1, 2], [5, 6]]
    for bad in ((3, 3), (4, 2), (float("nan"), 3)):
        with pytest.raises(wc.Refused): wc.merge(cuts, bad)
    with pytest.raises(wc.Refused): wc.restore(cuts, 2)


def _account(root, **more):
    d = dict(fps=30, frame=[1920, 1080], parts=[dict(kind="take", **{"in": 0, "n": 180, "rec": 0})],
             segs=[["take", .5, 3.0, None, None, 0], ["take", 5.0, 8.5, None, None, 2.5]], **more)
    (root / "_build" / "take_16x9_segs.json").write_text(json.dumps(d), encoding="utf-8")


def test_captions_of_an_old_and_a_new_edit(tmp_path):
    w = edit(tmp_path)
    (tmp_path / "take.srt").write_text("1\n00:00:00,500 --> 00:00:01,900\nHello there.\n\n2\n00:00:02,900 --> 00:00:06,000\nThis is very\ngood um news.\n", encoding="utf-8")
    assert [c["t"] for c in wc.caption_rows(w)] == [1.0, 3.4]          # no account of the video at all
    _account(tmp_path)
    old = wc.caption_rows(w)
    assert old[0] == {"t": 1.0, "t0": .5, "t1": 1.9, "lines": ["Hello there."]}
    assert old[1]["t"] == 3.4 and old[1]["t0"] == 2.5 and old[1]["t1"] == 4.0 and old[1]["lines"] == ["This is very", "good um news."]
    _account(tmp_path, version=2, shape="16x9", rate=[30, 1], total_frames=180,
             captions={"cues": [{"t0": .5, "t1": 1.9, "lines": ["Hi there."], "take": 1.0}], "burned": True})
    assert wc.caption_rows(w) == [{"t": 1.0, "t0": .5, "t1": 1.9, "lines": ["Hi there."]}]


def test_wording(tmp_path):
    assert wc.check_wording(["Hello there."]) == (True, "")
    for bad in ([], [""], ["a", ""], ["a", "b", "c"], ["x" * 47], ["a\tb"], "a\nb\nc"):
        ok, why = wc.check_wording(bad)
        assert not ok and why.endswith(".")
    w = edit(tmp_path)
    (tmp_path / "take.srt").write_text("1\n00:00:00,500 --> 00:00:01,900\nHello there.\n\n2\n00:00:02,900 --> 00:00:06,000\nThis is very good um news.\n", encoding="utf-8")
    assert wc.check_wording(w, 1.0, ["Hello,", "there"]) == (True, "")
    ok, why = wc.check_wording(w, 1.0, ["Goodbye there."])
    assert ok and "not what is said" in why


def test_what_was_heard_and_is_in_no_caption_has_its_own_rows(tmp_path):
    w = edit(tmp_path)
    path = tmp_path / "_build" / "take" / "words.json"; data = json.loads(path.read_text(encoding="utf-8"))
    data["heard"] = [["Hello", 1, 1.4], ["there", 1.8, 2.2], ["wait", 2.6, 2.9], ["This", 3.4, 3.6], ["is", 3.8, 3.95], ["very", 4.2, 4.5], ["good", 4.5, 4.8],
                     ["um", 5.3, 5.5], ["news", 5.9, 6.4], ["so", 7, 7.2], ["Bye", 8, 8.4]]
    path.write_text(json.dumps(data), encoding="utf-8")
    plan = json.loads((tmp_path / "take_edit.json").read_text()); plan.update(cuts=[[6.8, 7.4]], cut_why=["asked"]); (tmp_path / "take_edit.json").write_text(json.dumps(plan))
    w = wc.load(tmp_path, "take")
    assert [(r.text, r.state) for r in w.rows if r.source == "extra"] == [("wait", "kept"), ("so", "cut")] and len(w.rows) == 11
    cut = wc.cut_for(w, 1, 1)
    assert cut.t1 < 2.6 and cut.text == "there." and not cut.safe
    cut = wc.cut_for(w, 1, 3)
    assert cut.text == "there. wait This" and not cut.safe                # chosen with the words around it, it is named and heard first
    # the captions are right as they are: they do not have to hold the aside
    (tmp_path / "take.srt").write_text("1\n00:00:00,500 --> 00:00:01,900\nHello there.\n\n2\n00:00:02,900 --> 00:00:06,000\nThis is very good um news.\n", encoding="utf-8")
    assert wc.check_wording(w, 1.0, ["Hello there."]) == (True, "")
