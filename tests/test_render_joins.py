"""Where two pieces of the sound meet (sound_join.py): as long as before, no hole, no click, and nothing of a removed word.
SPDX-License-Identifier: GPL-3.0-or-later"""
import sys

import numpy as np
import pytest

import test_true_timing as base      # puts the engine's folder on the path
import sound_join as sj

FS = 48000
ROOM = 10 ** (-60 / 20)


def talk(words, seconds, room=ROOM, voice=.2):
    """room noise with a buzzing voice at the given (start, end) seconds. Returns (sound, the voice alone)."""
    rng = np.random.default_rng(3); t = np.arange(int(seconds * FS)) / FS; v = np.zeros(len(t))
    for t0, t1 in words:
        i, j = int(t0 * FS), int(t1 * FS); env = np.minimum(1, np.minimum(np.arange(j - i), np.arange(j - i)[::-1]) / (.01 * FS))
        v[i:j] = voice * env * np.sin(2 * np.pi * 140 * t[i:j]) * (1 + .5 * np.sin(2 * np.pi * 900 * t[i:j]))
    return v + rng.normal(0, room, len(t)), v


def piece(x, t0, t1, words=(), **more):
    return dict({"x": x, "i0": round(t0 * FS), "n": round(t1 * FS) - round(t0 * FS), "src": "take", "quiet": sj.quiet_line(x, FS),
                 "words": [{"t0": a, "t1": b} for a, b in words], "spans": None}, **more)


def level(v): return 20 * np.log10(np.sqrt((v ** 2).mean()) + 1e-12)


def old_fades(ps):
    """the 12 ms down and up it had before"""
    out = [p["x"][p["i0"]:p["i0"] + p["n"]].copy() for p in ps]; n = int(.012 * FS)
    for k, p in enumerate(out):
        if k: p[:n] *= np.linspace(0, 1, n)
        if k < len(out) - 1: p[-n:] *= np.linspace(1, 0, n)
    return np.concatenate(out)


WORDS = [(.3, 1.0), (1.5, 2.2), (2.7, 3.4)]                 # the middle one is taken out


def test_in_a_pause_the_room_stays_steady_and_the_length_does_not_change():
    x, _ = talk(WORDS, 4); ps = [piece(x, 0, 1.25, WORDS), piece(x, 2.45, 4, WORDS)]
    out, ends = sj.join(ps, FS)
    assert len(out) == sum(p["n"] for p in ps) and ends == [(0, 720), (720, 0)]
    at = ps[0]["n"]; dips = lambda y: min(level(y[i:i + 240]) for i in range(at - 1440, at + 1200, 120)) - level(x[round(1.1 * FS):round(1.4 * FS)])
    assert dips(out) > -1.5 and dips(old_fades(ps)) < -8                       # 5 ms at a time: no hole where there was one
    assert np.abs(np.diff(out[at - 1000:at + 1000])).max() < 8 * ROOM            # and no step
    keep = np.r_[0:at - 720, at + 720:len(out)]
    np.testing.assert_array_equal(out[keep], np.concatenate([p["x"][p["i0"]:p["i0"] + p["n"]] for p in ps])[keep])


@pytest.mark.parametrize("known", [True, False])
def test_nothing_of_a_removed_word_comes_back(known):
    """The cut lies 5 ms before the removed word and 5 ms after it, with and without the times of the words."""
    x, v = talk(WORDS, 4); w = WORDS if known else []
    ps = [piece(x, 0, 1.495, w), piece(x, 2.205, 4, w)]
    only = [dict(p, x=v) for p in ps]                      # the same joins on the voice alone
    out, ends = sj.join(ps, FS)
    assert ends[0][1] <= .005 * FS and ends[1][0] <= .005 * FS
    # what could be heard of the removed word: the borrowed samples of the voice alone
    for p, step in ((only[0], 1), (only[1], -1)):
        n = ends[0][1] if step > 0 else ends[1][0]; e = p["i0"] + p["n"] if step > 0 else p["i0"]
        assert np.abs(v[e:e + n] if step > 0 else v[e - n:e]).max(initial=0) < 1e-3
    assert len(out) == sum(p["n"] for p in ps)


def test_a_quiet_start_of_a_removed_word_is_kept_out_by_its_time():
    """A breathy "h" is hardly louder than the room: only the word's own time says it is there."""
    x, _ = talk(WORDS, 4); rng = np.random.default_rng(5); i, j = round(1.49 * FS), round(1.55 * FS); x[i:j] += rng.normal(0, 2 * ROOM, j - i)
    a, b = piece(x, 0, 1.485, [(1.49, 2.2)]), piece(x, 2.45, 4, [(1.49, 2.2)])
    assert sj.join([a, b], FS)[1][0][1] == 0
    assert sj.join([piece(x, 0, 1.485), b], FS)[1][0][1] > 0        # without the times the sound alone would have let it through


def test_touching_words_get_a_short_fade_and_no_click():
    x, _ = talk([(.2, 3.8)], 4); ps = [piece(x, 0, 1.5), piece(x, 2.5, 4)]
    out, ends = sj.join(ps, FS); at = ps[0]["n"]
    assert ends == [(0, 0), (0, 0)] and np.abs(np.diff(out[at - 480:at + 480])).max() <= np.abs(np.diff(x[FS:2 * FS])).max() * 1.1
    changed = np.flatnonzero(out != np.concatenate([p["x"][p["i0"]:p["i0"] + p["n"]] for p in ps]))
    assert changed.min() >= at - 240 and changed.max() < at + 240              # 5 ms at each side, not 12


def test_an_uncertain_word_beside_a_cut_and_a_voice_across_it_borrow_nothing():
    x, _ = talk([(3, 3.8)], 4)
    unsure = piece(x, 0, 1.2); unsure["words"] = [{"t0": .8, "t1": 1.19, "cut_ok": False}]
    assert sj.join([unsure, piece(x, 2.4, 4)], FS)[1][0][1] == 0
    assert sj.join([piece(x, 0, 1.2, spans=[[.5, 1.6]]), piece(x, 2.4, 4)], FS)[1][0][1] == 0
    assert sj.join([piece(x, 0, 1.2, spans=[[.5, 1.21]]), piece(x, 2.4, 4)], FS)[1][0][1] == 720


def test_a_cut_of_a_few_frames_is_never_heard_twice():
    x, _ = talk([(1.6, 1.9)], 2); ps = [piece(x, 0, 1.0), piece(x, 1.005, 2)]
    assert sj.join(ps, FS)[1] == [(0, 240), (240, 0)]
    assert sj.join([piece(x, 0, 1.0), piece(x, 1.0, 2)], FS)[1] == [(0, 0), (0, 0)]


def test_the_ends_of_a_file_and_very_short_pieces():
    x, _ = talk([(1.6, 1.9)], 2)
    out, ends = sj.join([piece(x, .5, 2.0), piece(x, 0, .5, src="other"), piece(x, .7, .71), piece(x, 1, 1.5)], FS)
    assert len(out) == round(2.51 * FS) and ends[0][1] == 0 and ends[1][0] == 0 and np.isfinite(out).all()
    assert ends[1][1] + ends[3][0] <= 480 and sum(ends[1]) > 0


@pytest.mark.parametrize("hz", [300, 1000, 5000])
def test_the_tone_match_moves_its_band_by_what_was_asked_and_delays_nothing(hz):
    x = np.random.default_rng(1).normal(0, .1, FS * 4); y = sj.tone(x, FS, [[hz, 3.0]])
    X, Y = np.abs(np.fft.rfft(x)), np.abs(np.fft.rfft(y)); f = np.fft.rfftfreq(len(x), 1 / FS)
    gain = lambda lo, hi: 10 * np.log10((Y[(f > lo) & (f < hi)] ** 2).sum() / (X[(f > lo) & (f < hi)] ** 2).sum())
    assert abs(gain(hz * .97, hz * 1.03) - 3) < .15 and abs(gain(hz / 8, hz / 6)) < .3
    assert np.argmax(np.correlate(y[1000:9000], x[1000:9000], "full")) == 7999
