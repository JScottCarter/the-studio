"""A voice that comes back from another program (voice_return.py): accepted, moved into place, or refused with the reason.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import sys
import wave

import numpy as np
import pytest

import test_true_timing as base      # puts the engine's folder on the path
import voice_return as vr
from studio.jobs import timeline
from test_render_description import edit, material

FS = 48000


def voice(seconds, seed):
    """syllables of noise and buzz with uneven lengths and pauses, over a quiet room"""
    rng = np.random.default_rng(seed); n = int(seconds * FS); x = rng.normal(0, 3e-4, n); i = int(.3 * FS)
    while i < n - FS // 2:
        d = int(rng.uniform(.08, .35) * FS); t = np.arange(d) / FS; f = rng.uniform(90, 170); k = rng.uniform(300, 2500)
        s = np.sign(np.sin(2 * np.pi * f * t)) * np.sin(2 * np.pi * k * t) + rng.normal(0, .5, d)
        x[i:i + d] += .15 * rng.uniform(.4, 1) * np.hanning(d) * s; i += d + int(rng.choice([.03, .08, .3, .9], p=[.5, .3, .15, .05]) * FS)
    return x


def worked_on(x):
    """what a clean-up does to it: noise gate, tone, heavy compression, another level, 25 ms late as FFmpeg's noise filter makes it"""
    X = np.fft.rfft(x); f = np.fft.rfftfreq(len(x), 1 / FS); y = np.fft.irfft(X * (f > 100) * (1 + 1.5 * (f > 3000)) / (1 + (f / 9000) ** 4), len(x))
    e = np.sqrt(np.convolve(y ** 2, np.ones(960) / 960, "same")); y = y * np.clip(e / .004 - .5, 0, 1) * (e + 1e-3) ** -.6 * .1
    return late(y, .025)


def late(x, s): k = int(round(s * FS)); return np.concatenate([np.zeros(k), x]) if k >= 0 else x[-k:]


def other_rate(x, by): return np.interp(np.arange(int(len(x) * by)) / by, np.arange(len(x)), x)


X = voice(40, 1)
HALF = 20 * FS
CASES = [("untouched", X, "accept", 0), ("quieter", X * .05, "accept", 0), ("upside down", -X, "accept", 0), ("cleaned hard", worked_on(X), "shift", .025),
         ("37 ms late", late(X, .037), "shift", .037), ("cleaned and 120 ms late", late(worked_on(X), .12), "shift", .145), ("3 s of lead", late(X, 3), "shift", 3.0),
         ("a little early", late(X, -.1), "shift", -.1)]
NOT = [("another recording", voice(40, 2), "other"), ("cut in the middle", np.concatenate([X[:HALF], X[HALF + 5760:]]), "cut"), ("a gap put in", np.concatenate([X[:HALF], np.zeros(FS), X[HALF:]]), "cut"),
       ("0.05% slow", other_rate(X, 1.0005), "drift"), ("0.05% fast", other_rate(X, .9995), "drift"), ("silent", X * 0, "silent"), ("the first half", X[:HALF], "short"),
       ("a stretch of another one", np.concatenate([X[:HALF], voice(40, 3)[HALF:HALF + 8 * FS], X[HALF + 8 * FS:]]), "part"), ("nothing", X[:100], "silent"), ("a second of it", X[FS:2 * FS], "")]


@pytest.mark.parametrize("sound, verdict, by", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_the_same_voice_is_taken_and_put_in_its_place(sound, verdict, by):
    r = vr.compare(sound, [X], FS)
    assert r["verdict"] == verdict and abs(r["late"] - by) < .001 and r["matched"] > .95, r
    back = vr.in_place(sound, r["late"], len(X), FS); assert len(back) == len(X)
    again = vr.compare(back, [X], FS); assert again["verdict"] == "accept", again


@pytest.mark.parametrize("sound, code", [c[1:] for c in NOT], ids=[c[0] for c in NOT])
def test_anything_else_is_refused_and_says_why(sound, code):
    r = vr.compare(sound, [X], FS)
    assert r["verdict"] == "refuse" and r["code"] == (code or r["code"]) and len(r["text"]) > 10 and "\u2014" not in r["text"], r


def _put(x, t0, t1, y): x = x.copy(); x[int(t0 * FS):int(t1 * FS)] = y; return x


LONG = voice(120, 1)
@pytest.mark.parametrize("sound, code", [(_put(LONG, 50, 58, 0), "part"), (_put(LONG, 50, 56, voice(120, 7)[50 * FS:56 * FS]), "part"), (_put(LONG, 112, 120, 0), "part"),
                                         (np.concatenate([LONG[:118 * FS], np.zeros(FS // 2), LONG[118 * FS:]]), "cut"), (np.concatenate([LONG[:118 * FS], LONG[int(118.5 * FS):]]), "cut")],
                         ids=["muted", "other speech", "muted at the end", "a gap at the end", "a cut at the end"])
def test_a_few_seconds_in_a_long_voice_are_seen(sound, code):
    r = vr.compare(sound, [LONG], FS); assert (r["verdict"], r["code"]) == ("refuse", code), r


def test_one_place_alone_is_taken_and_told():
    r = vr.compare(_put(LONG, 50, 54, voice(120, 7)[50 * FS:54 * FS]), [LONG], FS)
    assert r["verdict"] == "accept" and "Listen near 0:52.0" in r["text"], r


def test_a_tail_that_was_only_quiet_may_be_missing():
    x = np.concatenate([X, np.random.default_rng(0).normal(0, 3e-4, 2 * FS)])
    assert vr.compare(X, [x], FS)["verdict"] == "accept" and len(vr.in_place(X, 0, len(x), FS)) == len(x)


def test_the_finished_voice_can_vouch_for_it():
    """The raw voice drowned in noise, the finished one not: one of the two is enough."""
    noisy = X + np.random.default_rng(9).normal(0, .5, len(X))
    assert vr.compare(X, [noisy, X * .5], FS)["verdict"] == "accept"


def _wav(path, x, rate=FS, channels=1):
    y = np.repeat(np.clip(x, -1, 1)[:, None], channels, 1)
    with wave.open(str(path), "wb") as w: w.setnchannels(channels); w.setsampwidth(2); w.setframerate(rate); w.writeframes((y * 32767).astype("<i2").tobytes())


def test_the_edit_takes_moves_and_refuses_a_voice(tmp_path):
    pj = material(tmp_path); plan = json.loads(pj.read_text()); talk = tmp_path / "talk.wav"; _wav(talk, voice(14, 5))
    for name in ("clip", "again"):                                  # a voice in the place of the test tone
        f = tmp_path / name / "clip.mp4"; made = f.with_name("v.mp4")
        base._run(["ffmpeg", "-v", "error", "-i", f, "-i", talk, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", made]); made.replace(f)
    pj.write_text(json.dumps(plan)); _, path = edit(pj, "--no-render"); raw = timeline.load(path).data["voice_raw"]
    with wave.open(raw) as w: x = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
    back = tmp_path / "back from the other program.wav"
    n = int(len(x) * 44100 / FS); _wav(back, np.interp(np.arange(n) * FS / 44100, np.arange(len(x)), late(x, .08)[:len(x)]), 44100, 2)
    said, path = edit(pj, "--no-render", "--voice", back); t = timeline.load(path)
    assert "80 ms late everywhere and was moved into place" in said and t.data["sound"]["voice_kind"] == "given"
    with wave.open(t.voice) as w: assert (w.getnchannels(), w.getnframes()) == (2, t.samples)
    with wave.open(timeline.load(path).data["sound"]["voice_final"]) as w: done = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, 2)[:, 0] / 32768
    done = done * 2 ** .5                                          # as one channel, which is played 3 dB lower
    _wav(back, done * .95); said, path = edit(pj, "--no-render", "--voice", back)
    assert "it fits" in said and timeline.load(path).voice == str(back)            # nothing to correct: the file itself
    # moved, but as loud as the video wants it: one channel and two must play equally loud (Blender: two are 3 dB louder)
    for channels in (1, 2):
        _wav(back, late(done, .08)[:len(done)] * .95, channels=channels); _, path = edit(pj, "--no-render", "--voice", back)
        with wave.open(timeline.load(path).voice) as w: two = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels()) / 32768
        assert two.shape[1] == 2 and abs(20 * np.log10(np.std(two[:, 0]) / np.std(done * .95)) + 3.01) < .5, channels
    _wav(back, voice(len(x) / FS, 8)[:len(x)])
    with pytest.raises(AssertionError, match="was not used: it does not sound like"): edit(pj, "--no-render", "--voice", back)
