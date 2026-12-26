"""The voice in edit_take.py: peaks rebuilt, a voice track made for the take, a returned voice's loudness, the pickup's level,
captions a person reworded, and the voice programs' lines passed on as they come. All sound here is made by the tests.
SPDX-License-Identifier: GPL-3.0-or-later"""
import ast
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np
import pytest

import test_true_timing as base      # puts the engine's folder on the path
import render_common
from render_common import wav_form
from studio.jobs import host, timeline
from test_render_description import edit, material
from test_render_voice_return import _wav, voice

FS = 48000
SRC = (base.ENGINE / "edit_take.py").read_text(encoding="utf-8")
blender = pytest.mark.skipif(not base.BLENDER.exists() or not shutil.which("ffmpeg"), reason="ffmpeg and Blender required")


def engine(*names, **known):
    """edit_take.py's own functions, without Blender"""
    ns = dict(np=np, math=math, os=os, re=re, json=json, subprocess=subprocess, tempfile=tempfile, FS=FS, HERE=str(base.ENGINE), wav_form=wav_form, find_ffmpeg=render_common.find_ffmpeg, **known)
    for n in ast.parse(SRC).body:
        if isinstance(n, ast.FunctionDef) and n.name in names: exec(ast.get_source_segment(SRC, n), ns)
    return ns


# ---- clipped peaks
def spoken(seconds, seed):
    """a buzz with three resonances and pauses: the shape of a voice's peaks, which noise does not have"""
    rng = np.random.default_rng(seed); n = int(seconds * FS); x = rng.normal(0, 3e-4, n); i = FS // 5
    while i < n - FS // 2:
        d = int(rng.uniform(.12, .4) * FS); t = np.arange(d) / FS; f0 = rng.uniform(95, 210); ph = 2 * np.pi * np.cumsum(f0 * (1 + .15 * np.sin(2 * np.pi * 3 * t))) / FS
        forms = [(rng.uniform(300, 800), 90, 1), (rng.uniform(900, 2200), 120, .6), (rng.uniform(2300, 3200), 180, .3)]
        s = sum((.01 + sum(g / (1 + ((k * f0 - c) / b) ** 2) for c, b, g in forms)) * np.sin(k * ph + .3 * k * k) for k in range(1, int(7000 / f0)))
        s *= np.hanning(d) ** .5; x[i:i + d] += s / np.abs(s).max() * rng.uniform(.3, 1); i += d + int(rng.choice([.02, .08, .3]) * FS)
    return x / np.abs(x).max()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
@pytest.mark.parametrize("over", [1.1, 1.4, 2.0])
def test_rebuilt_peaks_are_closer_to_the_voice_than_the_curve_alone(over):
    true = spoken(8, 4) * over; x = np.round(np.clip(true, -1, 1) * 32767) / 32768; hot = np.abs(x) >= np.abs(x).max() * .985
    ns = engine("declip", "rebuilt"); y, n = ns["declip"](x)
    ns["rebuilt"] = lambda x, runs: None; curve, m = ns["declip"](x)
    off = lambda v: np.sqrt(((v / .7 - np.clip(true, -1 / .7, 1 / .7))[hot] ** 2).mean())
    assert n == m > 5 and off(y) < off(curve) * .9 < off(x * .7)
    assert len(y) == len(x) and np.array_equal(y[~hot], x[~hot] * .7)                 # nothing else is touched, nothing moves


def test_without_ffmpeg_the_curve_is_still_drawn(monkeypatch):
    x = np.clip(spoken(4, 2) * 1.4, -1, 1); ns = engine("declip", "rebuilt")
    for broken in (None, sys.executable, "/no/such/program"):                         # not there; there and failing; gone
        ns["find_ffmpeg"] = lambda *a: broken
        y, n = ns["declip"](x); assert n > 3 and len(y) == len(x) and np.abs(y).max() > .72


# ---- a voice track made for the take
def test_a_made_track_has_to_fit_the_take(tmp_path):
    made = engine("made_voice")["made_voice"]; x = voice(4, 1); f = tmp_path / "v.wav"

    def put(data, kind=3, ch=1, rate=FS, bits=32, extra=b""):
        fmt = struct.pack("<HHIIHH", kind, ch, rate, rate * ch * bits // 8, ch * bits // 8, bits) + extra
        f.write_bytes(b"RIFF" + struct.pack("<I", 0) + b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"LIST" + struct.pack("<I", 3) + b"abc\0" + b"data" + struct.pack("<I", len(data)) + data)
        return made(str(f), len(x))
    got, why = put(x.astype("<f4").tobytes()); assert why is None and np.abs(got - x).max() < 1e-6
    got, why = put((x[:-4000] * 32768).astype("<i2").tobytes(), 1, bits=16); assert why is None and len(got) == len(x) and not got[-4000:].any() and np.abs(got - x)[:-4000].max() < 1e-4
    got, why = put(np.concatenate([x, x[:4000]]).astype("<f4").tobytes(), 0xFFFE, extra=struct.pack("<HHIH", 22, 32, 4, 3) + bytes(14)); assert why is None and len(got) == len(x)
    for bad in (dict(ch=2), dict(rate=44100), dict(kind=1, bits=24)):
        got, why = put(x.astype("<f4").tobytes(), **bad); assert got is None and len(why) > 10
    got, why = put(x[:-6000].astype("<f4").tobytes()); assert got is None and "long" in why
    f.write_bytes(b"fLaC" + bytes(100)); assert made(str(f), 1)[0] is None and made(str(tmp_path / "gone.wav"), 1)[0] is None


def _sound_of(f, x):
    talk = f.with_name("t.wav"); _wav(talk, x); made = f.with_name("v.mov")
    base._run(["ffmpeg", "-v", "error", "-i", f, "-i", talk, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le", made]); made.replace(f)


def _read(path):
    with wave.open(str(path)) as w: return np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768


SAID = "EDIT sound: the voice comes from the track made for this take"


@blender
def test_the_made_track_is_heard_and_the_cut_stays(tmp_path, monkeypatch):
    pj = material(tmp_path); x, other = voice(14, 5), voice(14, 6)
    _sound_of(tmp_path / "clip/clip.mp4", x); before = timeline.load(edit(pj, "--no-render")[1]).data
    track = tmp_path / "made.wav"; _wav(track, other); monkeypatch.setenv("STUDIO_VOICE_TRACK", str(track))
    said, path = edit(pj, "--no-render"); S = timeline.load(path).data; assert SAID in said.splitlines()
    assert [(p["s0"], p["s1"], p["at"], p["n"]) for p in S["sound"]["pieces"]] == [(p["s0"], p["s1"], p["at"], p["n"]) for p in before["sound"]["pieces"]]
    p = S["sound"]["pieces"][0]; a, b = p["at"] + FS // 2, p["at"] + p["n"] - FS // 2; i = round(p["s0"] * FS) - p["at"]
    assert np.corrcoef(_read(S["voice_raw"])[a:b], other[a + i:b + i])[0, 1] > .999
    _wav(track, other[:-FS]); said, path = edit(pj, "--no-render")
    assert SAID not in said and "EDIT warning: the voice track made for this take was not used: it is 13.00 s long" in said
    assert np.corrcoef(_read(timeline.load(path).data["voice_raw"])[a:b], x[a + i:b + i])[0, 1] > .999


# ---- levels
@blender
def test_one_knock_does_not_move_the_pickups_level(tmp_path):
    """The plan's level is between the recordings as they are; one that touched full scale is turned down 3 dB afterwards."""
    pj = material(tmp_path); plan = json.loads(pj.read_text()); plan["pickups"][0]["match"] = {"gain_db": 0.0, "eq": []}; pj.write_text(json.dumps(plan))
    knock = voice(14, 5) * .4; knock[2 * FS:2 * FS + 40] = 1.0; calm = voice(14, 6) * .4
    for take, pick, want in ((knock, calm, -3.1), (calm, knock, 3.1), (calm, calm, 0)):
        _sound_of(tmp_path / "clip/clip.mp4", take); _sound_of(tmp_path / "again/clip.mp4", pick)
        S = timeline.load(edit(pj, "--no-render")[1]).data
        assert next(p for p in S["sound"]["pieces"] if p["kind"] == "pick")["gain_db"] == pytest.approx(want, abs=.05)


@blender
def test_a_returned_voice_gets_the_videos_loudness_and_is_a_wav(tmp_path):
    pj = material(tmp_path)
    for name, seed in (("clip", 5), ("again", 6)): _sound_of(tmp_path / name / "clip.mp4", voice(14, seed) * .4)
    raw = _read(timeline.load(edit(pj, "--no-render")[1]).data["voice_raw"]); given = tmp_path / "back.wav"; _wav(given, raw * .1, channels=2); was = given.read_bytes()
    said, path = edit(pj, "--no-render", "--voice", given); v = timeline.load(path).voice; loud = engine("loudness", "k_weight", "lfilter")["loudness"]
    with wave.open(v) as w: assert w.getnchannels() == 2
    used = _read(v).reshape(-1, 2).mean(axis=1) * 2 ** .5             # Blender plays two channels 3 dB louder than one, so they are stored that much lower
    assert abs(loud(used, FS) + 14) < 1 and np.abs(used).max() < 10 ** (-1.4 / 20) and given.read_bytes() == was
    assert "LUFS and is brought to -14" in said and float(re.search(r"EDIT audio .* -> (\S+) LUFS", said)[1]) == pytest.approx(loud(used, FS), abs=.1)
    flac = tmp_path / "back.flac"; base._run(["ffmpeg", "-v", "error", "-i", v, flac])                # right in every way, but not a WAV
    said, path = edit(pj, "--no-render", "--voice", flac); assert "it fits" in said and wav_form(timeline.load(path).voice)[:4] == (1, 2, FS, 16)


def test_the_filter_gives_the_same_whatever_the_stretch():
    ns = engine("lfilter"); x = np.random.default_rng(0).normal(0, .1, (1 << 20) + 5000); b, a = [1, -2, 1], [1, -1.99, .9901]
    y = ns["lfilter"](b, a, x); at = 1 << 20; k = np.arange(at - 3, at + 3)
    assert len(y) == len(x) and np.allclose(y[k], x[k] - 2 * x[k - 1] + x[k - 2] + 1.99 * y[k - 1] - .9901 * y[k - 2], atol=1e-12)


# ---- the voice programs
def test_lines_come_through_as_they_are_said_and_a_failure_is_noticed(tmp_path, capsys):
    prog = tmp_path / "p.py"; out = tmp_path / "out.wav"; heard = []
    ns = engine("voice_step", sound_python=lambda: sys.executable, print=lambda t, **k: heard.append((time.time(), t))); ns["HERE"] = str(tmp_path)
    prog.write_text("import sys, time\nprint('one'); time.sleep(1.5); print('two')\nsys.stderr.write('x' * 300000)\nopen(sys.argv[2], 'w').write('a')\n")
    assert ns["voice_step"]("p.py", "in", str(out)) and [t for _, t in heard] == ["EDIT one", "EDIT two"] and heard[1][0] - heard[0][0] > 1
    prog.write_text("import sys\nprint('one')\nopen(sys.argv[2], 'w').write('a')\nsys.exit('it broke')\n"); heard.clear()
    assert not ns["voice_step"]("p.py", "in", str(out)) and [t for _, t in heard] == ["EDIT one", "EDIT it broke"]
    prog.write_text("print('one')\n"); out.unlink(); assert not ns["voice_step"]("p.py", "in", str(out))


# ---- captions in the person's words
def captions(tmp_path, cuts, lines, t=6.0, words=True, fixes=None, sep=" "):
    said, talk, srt = [], [], []
    for n, (s, at) in enumerate([("We sell apples.", 1.0), ("So, we never sell pears.", 6.0), ("Thank you for watching.", 12.0)]):
        toks = s.split(); talk += [dict(w=w, t0=at + i * .5, t1=at + i * .5 + .4) for i, w in enumerate(toks)]
        srt.append("%d\n00:00:%06.3f --> 00:00:%06.3f\n%s\n" % (n + 1, at, at + len(toks) * .5, s))
    (tmp_path / "w.json").write_text(json.dumps({"words": talk})); (tmp_path / "c.srt").write_text("\n".join(srt))
    keep, at = [], 0.0
    for a, b in cuts: keep.append((at, a)); at = b
    keep.append((at, 16.0))

    def edit_time(t):
        e = 0
        for a, b in keep:
            if a <= t <= b: return e + t - a
            e += b - a
    ns = engine("srt_cues", plan={"cuts": cuts, "cut_why": ["asked"] * len(cuts), "words": str(tmp_path / "w.json")}, keep=keep, SRT_START=0.0, edit_time=edit_time, TOTAL=e_total(keep),
                FIX={"captions": fixes or [{"t": t, "lines": [lines], "words": words}]}, print=lambda s, **k: said.append(s))
    return [sep.join(c[2]) for c in ns["srt_cues"](str(tmp_path / "c.srt"))], [s for s in said if "your wording" in s]


ONE, TWO, THREE = "We sell apples.", "So, we never sell pears.", "Thank you for watching."
BREAK = {"t": 6.05, "lines": ["So, we never", "sell pears."], "kept": True}
WORDED = {"t": 6.0, "lines": ["Never sell pears!"], "words": True, "kept": True}
PAIR = [{"t": 6.05, "lines": ["So, we never"], "t0": 6.0, "t1": 7.46, "kept": True},
        {"t": 12.05, "lines": ["sell pears.", THREE], "t0": 7.5, "t1": 14.0, "kept": True}]


@pytest.mark.parametrize("cuts, fixes, want", [
    ([], [BREAK], [ONE, "So, we never|sell pears.", THREE]),
    ([(2.6, 5.5)], [BREAK], [ONE, "So, we never|sell pears.", THREE]),                             # the cuts are others, the words the same
    ([(0.8, 2.6)], [BREAK], ["So, we never|sell pears.", THREE]),
    ([(6.95, 7.45)], [BREAK], [ONE, "So, we sell pears.", THREE]),                                 # a word of it is cut: left out
    ([], [dict(BREAK, t=4.5)], [ONE, "So, we never|sell pears.", THREE]),                          # the words were timed a little otherwise then
    ([], [WORDED, BREAK], [ONE, "Never sell pears!", THREE]),                                      # it was made for other words
    ([], [BREAK, WORDED], [ONE, "Never sell pears!", THREE]),                                      # worded later
    ([], [dict(WORDED, lines=["So, we never sell", "pears."]), BREAK], [ONE, "So, we never|sell pears.", THREE]),           # broken otherwise later
    ([], [{"t": 6.05, "lines": ["So, we never"], "kept": True}], [ONE, "So, we never", "sell pears. " + THREE]),            # a phrase goes on to the next
    ([(12.4, 12.9)], [{"t": 6.05, "lines": ["So, we never sell", "pears. Thank"], "kept": True}], [ONE, "So, we never sell|pears. Thank", "for watching."]),
    ([], PAIR, [ONE, "So, we never", "sell pears.|Thank you for watching."]),
    ([], PAIR + [dict(WORDED, t=12.0, lines=["Sell pears! Thanks!"])], [ONE, "So, we never", "Sell pears! Thanks!"]),       # one half worded later
    ([(12.4, 12.9)], PAIR, [ONE, TWO, "Thank for watching."]),                                     # a word of the second half is cut: neither
    ([(12.4, 12.9)], PAIR + [dict(WORDED, lines=["So we NEVER"])], [ONE, TWO, "Thank for watching."]),      # nor what was typed for a half
    ([(12.4, 12.9)], [dict(WORDED, lines=["We never sell pears!"])] + PAIR, [ONE, "We never sell pears!", "Thank for watching."]),
    ([], [{"t": 6.05, "lines": ["Other words"], "t0": 6.5, "t1": 8, "kept": True}], [ONE, TWO, THREE])])
def test_a_line_break_from_before_holds_where_its_words_do(tmp_path, cuts, fixes, want):
    assert captions(tmp_path, cuts, None, fixes=fixes, sep="|")[0] == want


def e_total(keep): return sum(b - a for a, b in keep)


@pytest.mark.parametrize("cuts, lines, t, want, told", [
    ([], "So we NEVER sell pears", 6.0, ["We sell apples.", "So we NEVER sell pears", "Thank you for watching."], 0),
    ([(5.8, 8.6)], "So we NEVER sell pears", 6.0, ["We sell apples.", "Thank you for watching."], 1),                              # the whole sentence cut
    ([(5.8, 6.45)], "So we NEVER sell pears", 6.0, ["We sell apples.", "we never sell pears.", "Thank you for watching."], 1),      # its first word cut
    ([(6.95, 7.45)], "So we NEVER sell pears", 6.0, ["We sell apples.", "So, we sell pears.", "Thank you for watching."], 1),       # a word in its middle cut
    ([(5.8, 6.45)], "we never sell PEARS", 6.0, ["We sell apples.", "we never sell PEARS", "Thank you for watching."], 0),          # no cut word in it: it holds
    ([(5.8, 6.45)], "we never sell PEARS", 6.5, ["We sell apples.", "we never sell PEARS", "Thank you for watching."], 0),          # reworded after the cut
    ([(0.8, 2.6)], "So we NEVER sell pears", 6.0, ["So we NEVER sell pears", "Thank you for watching."], 0)])                       # another one cut
def test_your_wording_stays_with_its_own_caption(tmp_path, cuts, lines, t, want, told):
    got, warned = captions(tmp_path, cuts, lines, t); assert got == want and len(warned) == told


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_a_recordings_sound_starts_with_its_picture(tmp_path):
    x = np.zeros(2 * FS); x[FS:FS + 480] = .8 * np.sin(np.arange(480) * .4)            # a click one second in
    raw, clip, out = tmp_path / "x.raw", str(tmp_path / "a take.mp4"), str(tmp_path / "x.wav")
    raw.write_bytes((x * 32767).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(FS), "-ac", "1", "-i", str(raw), "-c:a", "aac", "-b:a", "128k", clip], check=True)
    assert render_common.own_clock(clip, out) == out
    with wave.open(out) as w: y = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
    assert abs(int(np.argmax(np.abs(np.convolve(y, x[FS:FS + 480][::-1], "valid")))) - FS) < 48
    silent = str(tmp_path / "no sound.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=1", silent], check=True)
    assert render_common.own_clock(silent, out + "2") == silent


def test_an_analysis_from_before_keeps_the_clock_it_was_made_with(tmp_path):
    work = str(tmp_path)
    assert not render_common.old_clock(work)                            # nothing there yet
    (tmp_path / "audio16k.wav").write_bytes(b"")
    assert render_common.old_clock(work)
    (tmp_path / "clock.txt").write_text("2")
    assert not render_common.old_clock(work)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
@pytest.mark.parametrize("fetched", [False, True])
def test_a_picture_that_begins_late_takes_its_sound_along(tmp_path, monkeypatch, fetched):
    x = np.zeros(2 * FS); x[FS:FS + 480] = .8 * np.sin(np.arange(480) * .4)
    raw, clip, out = tmp_path / "x.raw", str(tmp_path / "late.mkv"), str(tmp_path / "x.wav")
    raw.write_bytes((x * 32767).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(FS), "-ac", "1", "-i", str(raw), "-itsoffset", "0.2", "-f", "lavfi", "-i", "testsrc=s=64x64:r=25:d=1.5",
                    "-map", "1:v", "-map", "0:a", "-c:a", "pcm_s16le", clip], check=True)
    if fetched:                                                         # an installed Studio: its own ffmpeg, and none on the path
        env = host.engine_env({"tools": {"ffmpeg": shutil.which("ffmpeg")}})
        monkeypatch.setenv("PATH", str(tmp_path))
        for name in ("TAKEEDITOR_FFMPEG", "TAKEEDITOR_FFPROBE"):
            if name in env: monkeypatch.setenv(name, env[name])
    assert render_common.own_clock(clip, out) == out
    with wave.open(out) as w: y = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
    assert abs(int(np.argmax(np.abs(np.convolve(y, x[FS:FS + 480][::-1], "valid")))) - int(.8 * FS)) < 100


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_a_sound_clock_that_runs_off_is_followed_smoothly(tmp_path):
    marks = [1] + list(range(5, 60, 5)); x = np.zeros(61 * FS)
    for c in marks: x[c * FS:c * FS + 480] = .8 * np.sin(np.arange(480) * .4)
    raw, clip, out = tmp_path / "x.raw", str(tmp_path / "off.mkv"), str(tmp_path / "x.wav")
    raw.write_bytes((x * 32767).astype("<i2").tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=64x64:r=25:d=2", "-f", "s16le", "-ar", str(FS), "-ac", "1", "-i", str(raw), "-af", "asetpts=PTS*1.004",
                    "-map", "0:v", "-map", "1:a", "-c:a", "pcm_s16le", clip], check=True)
    assert render_common.own_clock(clip, out) == out
    with wave.open(out) as w: y = np.abs(np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768)
    for c in marks:
        at = int(c * 1.004 * FS); near = np.flatnonzero(y[at - 4800:at + 4800] > .25); assert len(near) and abs(near[0] - 4800) < .012 * FS, c


@pytest.mark.parametrize("name", ["audio16k.wav", "words.json"])
def test_words_carried_over_without_their_sound_keep_the_old_clock(tmp_path, name):
    (tmp_path / name).write_bytes(b"x"); assert render_common.old_clock(str(tmp_path))


def test_a_blocked_ffprobe_stops_nothing(tmp_path, monkeypatch):
    """Windows can refuse to start a file that is not signed"""
    probe = tmp_path / "ffprobe"; probe.write_text("no program"); clip = tmp_path / "a.mp4"; clip.write_bytes(b"x")
    monkeypatch.setenv("TAKEEDITOR_FFPROBE", str(probe))
    assert render_common.picture_offset(str(clip)) == 0
