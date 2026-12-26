"""The edit description (docs/EDIT_DESCRIPTION.md). SPDX-License-Identifier: GPL-3.0-or-later"""
from copy import deepcopy
from fractions import Fraction
import json
import os

import pytest

from studio.jobs import timeline

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "edit_description.json")


@pytest.fixture
def data():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


def test_the_difficult_edit_reads_back(data):
    t = timeline.parse(data)
    assert t.rate == Fraction(30000, 1001) and t.total_frames == 600 and t.samples == round(600 * 48000 * 1001 / 30000)
    assert [p["kind"] for p in t.parts] == ["take", "take", "pick", "take"]
    assert t.parts[1]["soft"]["n"] == 5 and t.parts[2]["src_fps"] == 25
    assert t.voice.endswith("_voice_polished.wav") and len(t.cues) == 4


def test_times_go_there_and_back(data):
    t = timeline.parse(data)
    for p in t.pieces:
        if p.kind == "take":
            middle = (p.start + p.end) / 2
            assert t.to_take(t.to_edit(middle)) == pytest.approx(middle, abs=1e-6)
    gone = t.cuts()[0]
    assert t.to_edit(sum(gone) / 2) is None
    pick = next(p for p in t.pieces if p.kind == "pick")
    assert t.to_take(pick.at + 0.5) is None
    assert t.to_take(t.seconds + 1) is None


def test_an_older_account_still_reads(data):
    old = {k: v for k, v in data.items() if k in ("fps", "frame", "parts", "segs", "soft", "voice", "voice_raw", "start", "total", "notes")}
    t = timeline.parse(old)
    assert t.version == 1 and t.rate == Fraction(30000, 1001) and t.cues is None and t.voice == old["voice"]


@pytest.mark.parametrize("damage", [
    lambda d: d.update(version=3),
    lambda d: d.update(rate=[0, 1]),
    lambda d: d.update(total_frames=599),
    lambda d: d["parts"][1].update(rec=d["parts"][1]["rec"] + 1),
    lambda d: d["parts"].clear(),
    lambda d: d["captions"]["cues"][0].update(t1=-1),
    lambda d: d["captions"]["cues"].reverse(),
    lambda d: d["sound"]["pieces"][0].update(n=5),
    lambda d: d["segs"][0].__setitem__(2, 0),
    lambda d: d.update(shape="1x1"),
])
def test_a_damaged_account_is_refused(data, damage):
    d = deepcopy(data)
    damage(d)
    with pytest.raises(timeline.Unreadable):
        timeline.parse(d)


def test_a_frame_belongs_to_one_piece(data):
    t = timeline.parse(data)
    assert t.part_at(0)["id"] == "p000" and t.part_at(t.parts[1]["rec"] - 1)["id"] == "p000"
    assert t.part_at(t.parts[1]["rec"])["id"] == "p001" and t.part_at(600) is None
    assert t.frame_at(0) == 0 and t.frame_at(99) == 599
    assert t.frame_at(1.001) == 30


def test_the_rules_of_the_engine_and_the_studio_agree():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "engines", "takeeditor"))
    try:
        from true_timing import exact_rate
    finally:
        sys.path.pop(0)
    for fps in (23.976, 24, 25, 29.97002997, 29.97, 30, 59.94005994, 12.5, 17.3):
        assert timeline.exact(fps) == exact_rate(fps), fps
