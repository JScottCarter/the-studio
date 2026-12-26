"""Lines for the second camera: marks in the script, times in the take, and their pages. SPDX-License-Identifier: GPL-3.0-or-later"""
import random
import re

import pytest

from studio.camera2 import marks
from studio.rooms.prompter import phrases

SCRIPT = ("Good morning. This is the first [smile] paragraph, and it runs on for a while. // {look up} Dr. Hale is here!\r\n"
          "\r\n{camera 2} Now a secret.  It has two parts.\r\n[note. only] {point} Goodbye.\r\n//\r\nThe end")


def bare(text):
    """Everything but the marks and the white space."""
    return re.sub(r"\{\s*cam(era)? (1|2|one|two)\s*\}|\s", "", text, flags=re.I)


def test_one_entry_for_each_sentence():
    got = [(x.number, x.text, x.camera) for x in marks.lines(SCRIPT)]
    assert got == [(0, "Good morning.", 1), (0, "This is the first paragraph, and it runs on for a while. //", 1),
                   (0, "{look up} Dr. Hale is here!", 1), (2, "Now a secret.", 2), (2, "It has two parts.", 2),
                   (3, "{point} Goodbye.", 1), (5, "The end", 1)]
    assert marks.lines(SCRIPT)[2].words == 4


def test_a_sentence_in_a_paragraph_gets_its_own_line():
    out = marks.mark(SCRIPT, {1})
    assert out == ("Good morning. \r\n{camera 2} This is the first [smile] paragraph, and it runs on for a while. // \r\n"
                   "{look up} Dr. Hale is here!\r\n\r\nNow a secret.  It has two parts.\r\n[note. only] {point} Goodbye.\r\n//\r\nThe end")
    assert [x.camera for x in marks.lines(out)] == [1, 2, 1, 1, 1, 1, 1]


def test_the_same_choice_changes_nothing_and_a_mark_comes_off_whole():
    assert marks.mark(SCRIPT, {3, 4}) == SCRIPT
    once = marks.mark("  One.\nTwo.", {0})
    assert once == "  {camera 2} One.\nTwo." and marks.mark(once, set()) == "  One.\nTwo."
    assert marks.mark("One.\n{CAM two} Two.", {1}) == "One.\n{CAM two} Two."
    assert marks.mark("[a] {Camera  2} One. Two.", {1}) == "[a] One. \n{camera 2} Two."


def test_a_mark_inside_a_line_holds_until_the_other_one_or_the_end():
    text = "One, now {cam 2} two and. Three. {Camera One} Four.\nFive."
    assert [(x.text, x.camera) for x in marks.lines(text)] == [("One, now", 1), ("two and.", 2), ("Three.", 2), ("Four.", 1), ("Five.", 1)]
    assert marks.row_cameras(text) == [1, 2, 2, 2, 1, 1, 1]
    assert marks.mark(text, {1, 2}) == text
    assert marks.mark(text, {0, 3}) == "{camera 2} One, now \ntwo and. Three. \n{camera 2} Four.\nFive."
    assert marks.mark(text, set()) == "One, now two and. Three. Four.\nFive."
    assert [x.camera for x in marks.lines("{camera 3} One. {my camera 2} Two.")] == [1, 1]


def test_any_script_keeps_its_words_and_lines_up_with_the_strip():
    rng = random.Random(4)
    bits = ["One", "two,", "three.", "Four!", "//", "{look up}", "{camera 2}", "{cam one}", "{Camera Two}", "[a. note]", "mid[x]word", "Mr.", "why?", "and", "\n", "\n",
            "\r\n", "  ", "[open", "end]", "{half", "e.g.", "then:", "...", "...\"", "x" * 50, "\n{camera 2} "]
    for _ in range(3000):
        script = "".join(rng.choice(bits) + rng.choice([" ", " ", ""]) for _ in range(rng.randint(0, 25)))
        rows = phrases(script)
        assert len(marks.row_cameras(script)) == len(rows), repr(script)
        chars = rng.randint(10, 80)
        assert len(marks.row_cameras(script, chars)) == len(phrases(script, chars)), (chars, script)
        found = marks.lines(script)
        assert sum(x.words for x in found) == sum(words for *_, words in marks._rows(script))
        if "{half" in script:                # an open brace swallows words up to the next one: not a script to mark
            continue
        chosen = {i for i in range(len(found)) if rng.random() < .4}
        out = marks.mark(script, chosen)
        assert bare(out) == bare(script)
        # word by word: a sentence that no longer changes cameras halfway is one entry again
        assert [x.camera for x in marks.lines(out) for _ in range(x.words)] == [
            2 if i in chosen else 1 for i, x in enumerate(found) for _ in range(x.words)], repr(script)
        assert marks.mark(out, {i for i, x in enumerate(marks.lines(out)) if x.camera == 2}) == out


THREE = "First line.\n{camera 2} Second line.\n{camera 2} Third line.\nLast line."      # rows 0, 1-2, 3-4, 5


def test_neighbors_merge_and_the_turn_starts_at_the_mark():
    assert marks.row_cameras(THREE) == [1, 2, 2, 2, 2, 1]
    got, said = marks.spans(THREE, [[0, 0], [2, 1], [2.3, 2], [5, 3], [5.2, 4], [8, 5]], 10)
    assert got == [[2.0, 8.0]]
    assert [(x["text"], x["from"], x["to"], x["camera"]) for x in said] == [
        ("First line.", 0, 2, 1), ("Second line.", 2, 5, 2), ("Third line.", 5, 8, 2), ("Last line.", 8, 10, 1)]


def test_a_line_started_again_is_used_each_time():
    got, said = marks.spans(THREE, [[0, 0], [2, 2], [4, 0], [6, 2], [8, 5], [9, 2]], 11)
    assert got == [[2, 4], [6, 8], [9, 11]]
    assert [x["text"] for x in said].count("Second line.") == 3


def test_the_rows_are_those_the_strip_had():
    """A person can choose longer lines, and the cues name the rows of that take."""
    script = "One two three four five six seven eight.\n{camera 2} Nine ten eleven twelve thirteen fourteen.\nThe very end."
    for chars in (12, 18, 44, 80):
        rows = phrases(script, chars)
        turn = next(i for i, row in enumerate(rows) if "camera 2" in row)
        last = next(i for i, row in enumerate(rows) if row.startswith("The"))
        got, _ = marks.spans(script, [[0, 0], [4, turn], [8, last]], 10, [len(row.split()) for row in rows])
        assert got == [[4, 8]], chars
    assert marks.spans(script, [[0, 0], [4, 1]], 10, [1, 2, 3]) == ([], [])       # not this script's rows: no guess


def test_cues_that_are_missing_or_wrong():
    assert marks.spans(THREE, [], 10) == ([], []) == marks.spans(THREE, None, 10) == marks.spans(THREE, [[0, 0]], 0)
    got, said = marks.spans(THREE, [["x", 1], [3, 99], [float("nan"), 2], [8, 5], [4, 2]], 10)
    assert said[0]["from"] == 0 and got == [[4, 8.0]]       # out of order, and the strip opens on the first row
    # one row the strip stepped over was read, two or more were skipped by the person
    got, _ = marks.spans("One two.\n{camera 2} Three four.\nFive.", [[0, 0], [4, 3]], 6)
    assert got == [[2, 4]]
    assert marks.spans(THREE, [[0, 0], [4, 5]], 6)[0] == []


def test_a_line_only_passed_over_is_not_a_shot():
    got, said = marks.spans(THREE, [[0, 0], [4, 2], [4.1, 5]], 8)
    assert got == [] and [x["text"] for x in said] == ["First line.", "Last line."]


def test_only_what_was_filmed():
    assert marks.clip([[0, 4], [5, 9]], [1, 8], [[2, 3], [5, 5.2]]) == [[1, 2], [3, 4], [5.2, 8]]
    assert marks.clip([[0, 4]], [3.2, 9]) == [] and marks.clip([[1, 2]]) == [[1, 2]]


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_page_marks_a_range(app):
    from studio.camera2.lines_page import LinesPage
    page = LinesPage(None, "One is here. Two. Three. Four.")
    assert not page.chosen() and page.text() == page.script
    page.set_range(2, 0, True)
    assert page.note.text().startswith("3 of 4 sentences for camera 2, about 2 seconds")
    assert page.text() == "{camera 2} One is here. Two. Three. \nFour."
    page.clear_all()
    assert page.text() == page.script
    assert not LinesPage(None, "").ok.isEnabled()


def test_a_takes_lines_can_change_and_a_suggestion_ticks_nothing(app):
    from PySide6.QtWidgets import QLabel
    from studio.camera2.lines_page import TakeLines
    _, said = marks.spans(THREE, [[0, 0], [2, 1], [5, 3], [8, 5]], 12)
    page = TakeLines(None, {"lines": said, "covers": [1, 11], "gaps": [[5, 8]]},
                     [{"line": 0, "text": "You faced the other camera here."}])
    texts = [x.text() for x in page.findChildren(QLabel)]
    assert "You faced the other camera here." in texts and any("did not film this line" in t for t in texts)
    assert page.chosen() == {1} and not page.ticks[2].isEnabled()
    assert page.result_lines()[0] == [[2, 5]]
    page.ticks[0].click()
    stretches, changed = page.result_lines()
    assert stretches == [[1, 5]] and [x["camera"] for x in changed] == [2, 2, 1, 1]
    assert [x["camera"] for x in said] == [1, 2, 2, 1]                # what was given is not touched


def test_marking_in_the_script_room_can_be_undone(app, monkeypatch):
    from types import SimpleNamespace
    from studio.camera2 import lines_page
    from studio.rooms.script import ScriptRoom
    room = ScriptRoom(SimpleNamespace(services=None, rooms={}))
    room.loaded = object()
    room.words.setPlainText("One. Two.")
    room.words.document().setModified(False)

    def pick(page):
        page.ticks[1].click()
        return lines_page.QDialog.Accepted
    monkeypatch.setattr(lines_page.LinesPage, "exec", pick)
    room.mark_lines()
    assert room.words.toPlainText() == "One. \n{camera 2} Two." and room.words.document().isModified()
    room.words.undo()
    assert room.words.toPlainText() == "One. Two."


def test_the_prompt_says_where_to_look_and_a_take_without_a_script_has_pieces():
    assert marks.shown("{camera 2}") == "Look at camera 2" and marks.shown("{Cam one}") == "Look at camera 1"
    assert marks.shown("{smile} now") == "{smile} now"
    got = marks.pieces(23.4)
    assert [x["text"] for x in got] == ["0:00 to 0:10", "0:10 to 0:23"] and got[-1]["to"] == 23.4
    assert [x["to"] for x in marks.pieces(4)] == [4.0] and marks.pieces(0) == []


def test_marks_that_cannot_be_placed_are_said(tmp_path):
    from studio.camera2 import finish
    none = tmp_path / "none.json"
    assert finish._lines(none, THREE, [[0, 0], [2, 1]], 20, [9, 9])[2] == marks.LOST
    assert finish._lines(none, "No marks here.", [[0, 0]], 20, [9, 9])[2] != marks.LOST
    assert finish._lines(none, THREE, [[0, 0], [2, 1], [5, 3], [8, 5]], 20)[2] == "script marks"
