"""The arithmetic of music under a voice: levels, dips, loops and the voice itself. All sound is made here.
SPDX-License-Identifier: GPL-3.0-or-later"""
from functools import lru_cache
from pathlib import Path
import sys

import numpy as np
import pytest

ENGINE = Path(__file__).resolve().parents[1] / "engines" / "takeeditor"
sys.path.insert(0, str(ENGINE))
import music_mix as mm  # noqa: E402
import voice_master as vm  # noqa: E402

RATE = 48000
SPOKEN = [(3, 11), (12, 19), (25, 33)]             # a pause of 1 s, then one of 6 s
END = 40


def talk(spans, seconds, level=.1, seed=1):
    r = np.random.default_rng(seed)
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    turn = 2 * np.pi * np.cumsum(120 * (1 + .12 * np.sin(5 * t))) / RATE
    voice = sum(np.sin(turn * k + k) / k for k in range(1, 25)) + .1 * r.standard_normal(n)
    on = np.zeros(n)
    for a, b in spans:
        i = int(a * RATE)
        while i < int(b * RATE):
            j = min(int(b * RATE), i + int(RATE * r.uniform(.15, .3)))
            on[i:j] = r.uniform(.6, 1)
            i = j + int(RATE * r.uniform(.03, .08))
    soft = np.hanning(960)
    return (voice * np.convolve(on, soft / soft.sum(), "same") * level + r.standard_normal(n) * 1e-4).astype(np.float32)[:, None]


def stereo(v):
    return np.stack([v, v], 1).astype(np.float32) if v.ndim == 1 else v.astype(np.float32)


@lru_cache
def tracks(seconds=END):
    r = np.random.default_rng(5)
    n = seconds * RATE
    t = np.arange(n) / RATE
    noise = r.standard_normal(n)
    pink = np.fft.irfft(np.fft.rfft(noise) / np.sqrt(np.maximum(np.fft.rfftfreq(n, 1 / RATE), 20)), n)
    pink /= pink.std()
    beat = np.exp(-(t % .5) * 14)
    chord = sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330)) / 3
    return {
        "low tone": stereo(.3 * np.sin(2 * np.pi * 60 * t)),
        "high tone": stereo(.1 * np.sin(2 * np.pi * 5000 * t)),
        "white noise": stereo(.1 * noise),
        "pink noise, two different sides": np.stack([.1 * pink, .1 * np.roll(pink, 777)], 1).astype(np.float32),
        "beats": stereo(np.sin(2 * np.pi * 80 * t) * beat * .8 + .1 * noise * np.exp(-(t % .25) * 60)),
        "slow swell": stereo(pink * .2 * (.15 + .5 - .5 * np.cos(2 * np.pi * t / 11))),
        "louder and louder": stereo(chord * .5 * (t + 2) / (END + 2)),
        "very quiet": stereo(pink * .0004),
        "clipped": stereo(np.clip(chord * 6 + pink, -1, 1)),
        "one side only": np.stack([chord * .4, chord * 0], 1).astype(np.float32),
        "sparse notes": stereo(np.sin(2 * np.pi * 440 * t) * np.exp(-(t % 2) * 2) * .5),
        "chord and air": stereo(chord * .2 + noise * .01),
    }


def cue(**k):
    return dict({"t0": 0, "t1": END, "under": 20, "gap": 14, "dips": True, "fade_in": .5, "fade_out": 1, "loop": False}, **k)


@pytest.fixture(scope="module")
def voice():
    x = mm.Voice(talk(SPOKEN, END))
    spans = mm.heard(x)
    return x, spans, mm.voice_level(mm.tenths_of(x), spans)


def cut(x, *spans):
    return vm.measure(np.concatenate([x[int(a * RATE):int(b * RATE)] for a, b in spans]), RATE)["lufs"]


# ---- levels
@pytest.mark.parametrize("name, under, gap", [(n, 20, 14) for n in tracks(1)] + [("beats", 28, 10), ("slow swell", 10, 6), ("very quiet", 34, 34)])
def test_every_kind_of_track_lies_as_far_under_the_voice_as_was_asked(name, under, gap, voice):
    x, spans, level = voice
    said = cut(x[:], *SPOKEN)
    assert abs(level - said) < .5                                            # over speech only: the pauses do not count
    layer = mm.Layer(cue(under=under, gap=gap), tracks()[name], END * RATE, spans)
    assert layer.set_level(level)
    y = layer.sound(0, len(layer))
    assert said - cut(y, (3.1, 18.9), (25.1, 32.9)) == pytest.approx(under, abs=1)
    assert said - cut(y, (20.6, 24.2)) == pytest.approx(gap, abs=1 if name != "slow swell" else 1.5)      # a swell is held back, so a little quieter


def loudest(layer, level, seconds, a, b):
    """how far under the voice the music is where it comes nearest, over windows of so many seconds"""
    e = layer.energy()[int(a * 10):int(b * 10)]; p = np.concatenate([[0], np.cumsum(e)]); n = int(seconds * 10)
    return level + .691 - float(mm.db((p[n:] - p[:-n]) / n / (RATE / 10)).max())


def noise(seconds, gain):
    y = np.random.default_rng(5).standard_normal((seconds * RATE, 2)).astype(np.float32) * .03
    return y * np.interp(np.arange(len(y)) / RATE, *zip(*gain))[:, None].astype(np.float32)


@pytest.mark.parametrize("what, busy, gain, asked, a, b", [
    ("five loud seconds in two minutes of speech", [(1, 119)], [(0, 1), (60, 1), (60.01, 5), (65, 5), (65.01, 1)], 20, 2, 118),
    ("a slow swell of 24 dB", [(1, 119)], [(0, .1), (30, .2), (60, .4), (90, .8), (118, 1.6)], 20, 2, 118),
    ("a loud hit in a short pause", [(1, 20), (22.5, 60)], [(0, 1), (21, 1), (21.01, 6), (21.8, 6), (21.81, 1)], 14, 20, 22.5),
    ("a drop one second before the first word", [(10, 60)], [(0, .1), (9, .1), (9.01, 3)], 14, 5, 9.5)])
def test_a_part_that_is_louder_than_the_rest_is_held_back(what, busy, gain, asked, a, b):
    layer = mm.Layer(cue(t1=120, fade_in=.5), noise(120, gain), 120 * RATE, busy)
    assert layer.set_level(-20)
    assert loudest(layer, -20, 1, a, b) > asked - 4.1
    assert b - a < 5 or loudest(layer, -20, 3, a, b) > asked - 2.1
    assert loudest(layer, -20, 3, busy[-1][0], min(busy[-1][1], 118)) > 20 - 2.1
    assert np.abs(np.diff(layer.turn(np.arange(0, len(layer), mm.TICK)))).max() < 1       # it glides, also where it is held


def test_a_steady_track_is_not_touched():
    layer = mm.Layer(cue(t1=60), noise(60, [(0, 1)]), 60 * RATE, [(3, 20), (25, 58)]); assert layer.set_level(-20)
    assert not layer._too_loud(-20).any()


def test_a_silent_track_is_not_turned_up_and_a_silent_part_only_so_far(voice):
    x, spans, level = voice
    assert not mm.Layer(cue(), np.zeros((END * RATE, 2), np.float32), END * RATE, spans).set_level(level)
    t = tracks()["pink noise, two different sides"].copy()
    t[20 * RATE:25 * RATE] *= .001
    layer = mm.Layer(cue(), t, END * RATE, spans)
    assert layer.set_level(level)
    assert layer.high[2200] - layer.low[1000] < 20 and [(o[0], round(o[2])) for o in layer.off] == [("gap", 20)]


def test_a_very_short_sound_gets_a_level_too(voice):
    x, spans, level = voice
    knock = stereo(np.sin(np.arange(int(.25 * RATE)) * .2) * np.exp(-np.arange(int(.25 * RATE)) / 3000))
    layer = mm.Layer(cue(t0=5, t1=8, fade_in=.02, fade_out=.05), knock, END * RATE, spans)
    assert layer.set_level(level) and np.isfinite(layer.sound(0, len(layer))).all() and -40 < layer.levels[0] < 10


# ---- dips
def at(layer_open, t, t0=0):
    return layer_open[int((t - t0) * 100)]


def test_the_music_is_down_before_the_first_word_and_comes_up_only_in_long_pauses():
    o = mm.openness([(3, 11), (12, 19), (25, 33)], 0, 40, 4000)
    assert at(o, 1) == 1 and at(o, 2.45) == 1 and 0 < at(o, 2.75) < 1
    assert o[300:1900].max() < 1e-3                                          # the pause of 1 s is not a pause for the music
    assert at(o, 19.1) == 0 and 0 < at(o, 19.7) < 1 and at(o, 20.5) == 1 and at(o, 24.4) == 1
    assert o[2500:3300].max() < 1e-3 and at(o, 39) == 1
    assert np.abs(np.diff(o)).max() < .04                                    # smooth: under a quarter of a dB in 10 ms for 6 dB
    turns = np.sum(np.diff(np.sign(np.diff(o)[np.diff(o) != 0])) != 0)
    assert turns == 4 - 1                                                     # down, up, down, up, and nothing in between


def test_the_edge_of_a_pause():
    busy = [(0, 5), (6.5, 9), (10.6, 12)]
    o = mm.openness(busy, 0, 12, 1200)
    assert o[500:650].max() == 0 and o[900:1060].max() > .5


def test_no_dips_means_one_level_and_no_words_means_up():
    assert mm.openness([(3, 11)], 0, 20, 2000, dips=False).max() == 0
    assert mm.openness([(30, 40)], 0, 1, 100).min() == 1
    assert mm.openness([(1, 4)], 0, 10, 1000)[:100].max() == 0              # a second before the first word: not worth coming up


def test_a_word_nobody_wrote_down_is_heard():
    x = talk([(2, 6), (10, 10.4), (15, 20)], 22)
    spans = mm.heard(x)
    assert any(a <= 10.05 and b >= 10.35 for a, b in spans)
    assert not any(a < 14.8 and b > 10.8 for a, b in spans) and not any(a < 9.8 and b > 6.3 for a, b in spans)
    assert mm.heard(np.zeros((RATE * 5, 1), np.float32)) == []
    assert mm.heard(np.random.default_rng(1).standard_normal((RATE * 5, 1)).astype(np.float32) * 1e-4) == []


def test_speech_is_found_over_a_noisy_room():
    x = talk([(2, 6), (12, 16)], 20) + np.random.default_rng(2).standard_normal((20 * RATE, 1)).astype(np.float32) * .004
    spans = mm.join(mm.heard(x), .5)
    assert [(round(a), round(b)) for a, b in spans] == [(2, 6), (12, 16)]


# ---- places
def test_a_short_track_is_played_again_without_a_hole_or_a_click(voice):
    x, spans, level = voice
    t = tracks(7)["pink noise, two different sides"]
    layer = mm.Layer(cue(loop=True, dips=False), t, END * RATE, spans)
    layer.set_level(level)
    y = layer.sound(0, len(layer))[RATE:-2 * RATE]
    assert len(layer) == END * RATE
    each = 10 * np.log10((y[:len(y) // 4800 * 4800].reshape(-1, 4800, 2) ** 2).mean(axis=(1, 2)))
    assert each.max() - each.min() < 6
    tone = mm.Layer(cue(loop=True, dips=False), tracks(7)["low tone"], END * RATE, spans)
    raw = tone[0:len(tone)]
    assert np.abs(np.diff(raw[:, 0])).max() < 3 * np.abs(np.diff(raw[:RATE, 0])).max()
    once = mm.Layer(cue(), t, END * RATE, spans)
    assert len(once) == 7 * RATE and np.abs(once.gain(len(once) - 1, len(once))).max() < 1e-3      # it ends, faded


def test_silence_at_a_tracks_ends_is_not_part_of_the_loop():
    t = np.concatenate([np.zeros((3000, 2)), np.ones((5000, 2)) * .5, np.zeros((60000, 2))]).astype(np.float32)
    assert mm.bounds(t) == (3000, 8000)


def test_music_past_the_end_is_cut_with_its_fade(voice):
    x, spans, level = voice
    layer = mm.Layer(cue(t0=30, t1=60, fade_out=3), tracks()["beats"], END * RATE, spans)
    assert layer.at + len(layer) == END * RATE
    g = layer.gain(0, len(layer))
    assert g[-1] < 1e-3 * g.max() and g[-3 * RATE] > .9 * g[-3 * RATE - 100]


def test_the_mix_is_the_same_whatever_the_blocks_and_the_voice_is_only_added_to(voice):
    x, spans, level = voice
    layers = [mm.Layer(cue(t0=.3, t1=22.2, loop=True), tracks(5)["beats"], END * RATE, spans),
              mm.Layer(cue(t0=5.05, t1=6, dips=False, fade_in=.02, fade_out=.2), tracks(2)["chord and air"], END * RATE, spans)]      # a sound over music
    for l in layers:
        assert l.set_level(level)
    whole = mm.mix(x, layers, 0, len(x))
    parts = np.concatenate([mm.mix(x, layers, a, min(len(x), a + 77777)) for a in range(0, len(x), 77777)])
    assert np.array_equal(whole, parts)
    music = np.zeros_like(whole)
    for l in layers:
        music[l.at:l.at + len(l)] += l.sound(0, len(l))
    assert np.abs(whole - music - x[:]).max() < 1e-6
    # through the last step: one slowly changing gain for voice and music alike, so no sample of the voice is bent
    y, report = vm.master(whole, RATE)
    on = np.abs(whole).min(axis=1) > .01
    gain = (y[on] / whole[on]).mean(axis=1)
    assert np.abs(gain / 10 ** (report["gain"] / 20) - 1).max() <= 1 - 10 ** (-report["limited"] / 20) + 1e-3
    assert np.abs(np.diff(y[on] / whole[on], axis=1)).max() < 1e-4


def test_the_loudness_foretold_for_a_preview_is_that_of_the_whole(voice):
    x, spans, level = voice
    layer = mm.Layer(cue(under=10, gap=6), tracks()["beats"], END * RATE, spans)
    layer.set_level(level)
    assert mm.expected(mm.tenths_of(x), [layer]) == pytest.approx(vm.measure(mm.mix(x, [layer], 0, len(x)), RATE)["lufs"], abs=.2)


# ---- is the voice file what the video plays?
def test_the_voice_file_is_found_in_the_video_to_the_sample():
    v = talk([(1, 9), (11, 19)], 20)
    for shift in (0, 37, -1024, 4000):
        video = np.repeat(np.roll(v, shift, axis=0), 2, 1) * .8 + np.random.default_rng(3).standard_normal((len(v), 2)).astype(np.float32) * 1e-4
        assert mm.same_sound(video, v) == (shift, None)
        assert np.abs(mm.Voice(v, shift, len(v))[RATE * 2:RATE * 8] * .8 - video[RATE * 2:RATE * 8]).max() < .01


def test_a_voice_file_from_another_version_of_the_edit_is_not_used():
    v = talk([(1, 9), (11, 19)], 20)
    video = np.repeat(v, 2, 1)
    moved = video.copy()
    moved[12 * RATE:] = np.roll(moved[12 * RATE:], 900, axis=0)              # a cut that was changed later
    louder = video.copy()
    louder[14 * RATE:16 * RATE] *= 1.5
    for other in (moved, louder, np.repeat(talk([(1, 9), (11, 19)], 20, seed=9), 2, 1), video[:-RATE]):
        lag, why = mm.same_sound(other, v)
        assert lag is None and why
