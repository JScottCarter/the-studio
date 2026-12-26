"""Where someone speaks, and which pauses may be shortened. All sound here is made by the tests.
SPDX-License-Identifier: GPL-3.0-or-later"""
from pathlib import Path
import sys
import wave

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engines" / "takeeditor"))
import voice_spans as vs  # noqa: E402

SR = 16000


def noise(n, seed=1.0):
    """the same on every machine"""
    return (np.modf(np.abs(np.sin(np.arange(n) * 12.9898 + seed)) * 43758.5453)[0] - .5) * .003


def voice(seconds):
    """a buzz through three moving resonances, in syllables: enough like a voice for the detector"""
    n = int(seconds * SR); t = np.arange(n) / SR; f0 = 120 + 15 * np.sin(2 * np.pi * .7 * t); ph = np.cumsum(f0) / SR; y = np.zeros(n)
    f1 = 500 + 250 * np.sin(2 * np.pi * 1.9 * t); f2 = 1500 + 500 * np.sin(2 * np.pi * 1.3 * t + 1)
    for k in range(1, 40):
        f = k * f0
        y += (1 / (1 + ((f - f1) / 90) ** 2) + .6 / (1 + ((f - f2) / 130) ** 2) + .25 / (1 + ((f - 2600) / 200) ** 2)) * np.sin(2 * np.pi * k * ph) * (f < 7500)
    return y / np.abs(y).max() * .4 * np.clip(1.3 * np.sin(np.pi * 3.3 * t) ** 2, .05, 1) + noise(n)


def write(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return str(path)


TALK = np.concatenate([noise(SR), voice(3), noise(SR, 2.0)]).astype(np.float32)
# every eighth figure of the maker's own model file (silero_vad 6.3, silero_vad.onnx, run with onnxruntime) on TALK
MAKERS = [0.1169, 0.0099, 0.0099, 0.0064, 0.9171, 0.9793, 0.9308, 0.9701, 0.9929, 0.9713, 0.9937, 0.9498, 0.9427, 0.9875, 0.9892, 0.9721, 0.0285, 0.0047, 0.0065, 0.0075]


def test_the_detector_gives_the_makers_own_figures():
    assert np.abs(vs.chances(TALK)[::8] - MAKERS).max() < .002
    (a, b), = vs.spans_from(vs.chances(TALK), 5)
    assert .9 < a < 1.1 and 3.9 < b < 4.2


@pytest.mark.parametrize("level", [1.0, .03, .003])
def test_a_quiet_recording_is_heard_too(tmp_path, level):
    d = vs.find(write(tmp_path / "a b.wav", TALK * level))
    assert d["by"] == "silero" and len(d["spans"]) == 1 and abs(d["spans"][0][0] - 1) < .15, d


def test_without_the_model_the_level_is_used_and_said(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(vs, "_weights", lambda: (_ for _ in ()).throw(OSError("no file")))
    d = vs.find(write(tmp_path / "a.wav", TALK), [(0.0, 1.0), (4.0, 5.0)])
    assert d == {"spans": [[1.0, 4.0]], "by": "level"} and "could not run" in capsys.readouterr().out


def test_an_empty_or_silent_sound_has_no_voice(tmp_path):
    assert vs.find(write(tmp_path / "a.wav", np.zeros(SR * 2)))["spans"] == []
    assert vs.find(write(tmp_path / "b.wav", np.zeros(0)))["spans"] == []


# ---- pauses
def test_quiet_speech_inside_a_pause_is_taken_out_of_it():
    pauses = [(2.0, 6.0), (9.0, 10.0)]
    assert vs.sure_pauses(pauses, [[0, 2.05], [3.5, 4.5], [5.95, 9.04]]) == [(2.0, 3.5), (4.5, 6.0), (9.0, 10.0)]
    assert vs.sure_pauses(pauses, [[0, 2.4]]) == [(2.4, 6.0), (9.0, 10.0)]                    # a quiet ending
    assert vs.sure_pauses(pauses, [], [{"t0": 9.2, "t1": 9.6, "from": "aligned", "sure": .9}, {"t0": 3, "t1": 4}]) == [(2.0, 6.0), (9.0, 9.2), (9.6, 10.0)]


def test_a_voice_at_the_level_of_the_room_does_not_count():
    x = noise(SR * 6); x[3 * SR:int(3.5 * SR)] *= 4
    louder = vs.over_room(x)
    assert vs.sure_pauses([(1.0, 5.0)], [[1.0, 2.0], [3.0, 3.5]], (), louder) == [(1.0, 3.0), (3.5, 5.0)]


def _before(p0, p1, last, slack=.6):
    """the rule as it stood in plan_edit.py"""
    keep = 0.65 if last in ".?!" else 0.40
    need = keep + slack if last in ".?!,;:" else 2.0
    return (round(p0 + keep * 0.45, 2), round(p1 - keep * 0.55, 2)) if p1 - p0 >= need else None


def test_tidy_is_the_rule_as_it_was():
    for last in (".", "?", ",", ":", "", "a"):
        for n in np.arange(.2, 4, .07):
            got = vs.tighten(3.21, 3.21 + n, last, "tidy")
            assert (got and got[:2]) == _before(3.21, 3.21 + n, last), (last, n)


def test_tighter_shortens_more_and_never_below_the_floor():
    more = 0
    for last in (".", ",", "a"):
        for n in np.arange(.2, 4, .07):
            tidy, tight = (vs.tighten(1.0, 1.0 + n, last, r) for r in ("tidy", "tighter"))
            assert not tidy or tight; more += bool(tight) and not tidy
            if tight:
                left = (tight[0] - 1.0) + (1.0 + n - tight[1])
                assert left >= vs.FLOOR - .011 and tight[0] - 1.0 >= .13 and 1.0 + n - tight[1] >= .16 and tight[1] - tight[0] >= .28
    assert more > 10 and vs.tighten(1.0, 2.1, "a", "tighter") is None                        # a pause inside a phrase stays


def test_quiet_speech_counts_when_the_microphone_mutes_between_the_words():
    x = np.zeros(SR * 8); x[SR:3 * SR] = noise(2 * SR) * 100; x[5 * SR:7 * SR] = noise(2 * SR, 2.0) * 100; x[int(3.8 * SR):int(4.4 * SR)] = noise(int(.6 * SR), 3.0) * 4
    voices = [[1, 3], [3.8, 4.4], [5, 7]]; louder = vs.over_room(x)
    assert vs.sure_pauses([(3.0, 5.0)], voices, (), louder) == [(3.0, 3.8), (4.4, 5.0)]
    y = np.concatenate([noise(SR * 6), np.zeros(SR * 3)])                    # a muted end is not the room: its own noise is no voice
    assert vs.sure_pauses([(1.0, 5.0)], [[2.0, 3.0]], (), vs.over_room(y)) == [(1.0, 5.0)]
