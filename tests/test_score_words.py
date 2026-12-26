"""The scoring of word times against marks made by hand, on made-up numbers. SPDX-License-Identifier: GPL-3.0-or-later"""
import importlib.util
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("score_words", Path(__file__).resolve().parent / "reference" / "score_words.py")
sw = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(sw)

LABELS = "1.0\t1.3\tWe\n1.3\t1.6\twent\n2.0\t2.4\thome.\n8.0\t8.4\tThe?\n"
CSV = "word,start,end,before,after\nWe,1.0,1.3,s\nwent,1.3,1.6\nhome.,2.0,2.4,,s\nThe?,8.0,8.4\n"


def _word(w, t0, t1, sure=.9, how="aligned", edges=(True, True)): return dict(w=w, t0=t0, t1=t1, sure=sure, cut_ok=all(edges), edge_ok=list(edges), **{"from": how})


WORDS = dict(words=[_word("we", 1.01, 1.36, edges=(True, False)), _word("went", 1.36, 1.62, edges=(False, True)), _word("home", 2.0, 2.3),
                    _word("the", 5.0, 5.2), _word("the", 8.2, 8.4, .2, "heard", (False, False))])


@pytest.mark.parametrize("text", [LABELS, CSV])
def test_edges_beside_silence_and_touching_words_are_apart(tmp_path, text):
    (tmp_path / "m.txt").write_text(text, encoding="utf-8")
    hand = sw.marks(tmp_path / "m.txt"); s = sw.score(hand, WORDS); g = s["groups"]
    assert [m["w"] for m in hand] == ["We", "went", "home.", "The"] and s["found"] == 4 and s["uncertain"] == .25
    assert g["touching words"]["edges"] == 2 and round(g["touching words"]["median"], 3) == .06 and g["touching words"]["within"] == 0
    quiet = 4 if text is CSV else 2
    assert g["beside a silence"]["edges"] == quiet and g["all edges"]["edges"] == 6
    assert round(g["all edges"]["median"], 3) == .04 and round(g["all edges"]["p95"], 3) == .09 and round(g["all edges"]["within"], 2) == .5
    assert g["called safe to cut"]["edges"] == 4 and g["disputed marks"]["edges"] == 2


def test_the_program_prints_and_says_when_it_cannot_compare(tmp_path, capsys):
    (tmp_path / "m.txt").write_text(LABELS, encoding="utf-8"); (tmp_path / "w.json").write_text(json.dumps(WORDS), encoding="utf-8")
    old = dict(words=[dict(w=w["w"], t0=w["t0"], t1=w["t1"]) for w in WORDS["words"]])
    (tmp_path / "old.json").write_text(json.dumps(old), encoding="utf-8")
    assert sw.main([str(tmp_path / "m.txt"), str(tmp_path / "w.json"), str(tmp_path / "old.json")]) == 0
    out = capsys.readouterr().out
    assert "uncertain words: 25.0%" in out and "these words were not measured" in out and "touching words" in out
    (tmp_path / "none.json").write_text('{"words": []}', encoding="utf-8")
    assert sw.main([str(tmp_path / "m.txt"), str(tmp_path / "none.json")]) == 2
    (tmp_path / "bad.txt").write_text("1.0\t1.3\tWe\nx\ty\tz\n", encoding="utf-8")
    assert sw.main([str(tmp_path / "bad.txt"), str(tmp_path / "w.json")]) == 2
