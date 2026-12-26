"""The sound check: measuring, choosing, blending, and the program that runs it for the window. All sound is made here.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import wave

import numpy as np
import pytest

from test_voice_cleanup import RATE, echoing, room, talk

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ROOT / "engines/takeeditor"


def write(path, sound):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())


def read(path):
    with wave.open(str(path)) as f:
        return np.frombuffer(f.readframes(f.getnframes()), "<i2") / 32768


@pytest.fixture(scope="module")
def engine():
    pytest.importorskip("scipy")
    sys.path.insert(0, str(ENGINES))
    try:
        import sound_check, voice_blend, voice_chain
    finally:
        sys.path.pop(0)
    return dict(check=sound_check, blend=voice_blend, chain=voice_chain)


def reading(seconds=12, noise=.0004, **how):
    """three seconds of the room, then a voice"""
    return np.concatenate([np.zeros(3 * RATE), talk(seconds, fade_ms=20, **how)]) + room(3 + seconds, noise)


def lowpass(x, hz):
    F = np.fft.rfft(x); f = np.fft.rfftfreq(len(x), 1 / RATE)
    return np.fft.irfft(F / np.sqrt(1 + (f / hz) ** 24), len(x))


def moved(x, ms, ppm=0):
    """the same sound from a microphone that starts later or earlier and whose clock is a little off"""
    n = len(x); fine = np.fft.irfft(np.fft.rfft(x), 8 * n) * 8
    return np.interp((np.arange(n) - ms * RATE / 1000) * (1 + ppm * 1e-6) * 8, np.arange(8 * n), fine, left=0, right=0)


def run(folder, sounds, *extra, env=None):
    rows = []
    for n, (mic, mode, level, sound) in enumerate(sounds, 1):
        if isinstance(sound, bytes): (folder / f"chk_{n}.wav").write_bytes(sound)
        elif sound is not None: write(folder / f"chk_{n}.wav", sound)
        rows.append([n, mic, mode, level])
    clean = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_VOICE")}
    ran = subprocess.run([sys.executable, str(ENGINES / "sound_check.py"), "--dir", str(folder), "--desc", json.dumps(rows), *extra],
                         capture_output=True, text=True, env=dict(clean, **(env or {})))
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout.splitlines()[-1])


def level_db(x): return 10 * np.log10(np.mean(x ** 2) + 1e-20)


def bands(x):
    P = np.abs(np.fft.rfft(x)) ** 2; f = np.fft.rfftfreq(len(x), 1 / RATE)
    return np.array([10 * np.log10(P[(f >= a) & (f < 2 * a)].sum() + 1e-20) for a in (125, 250, 500, 1000, 2000, 4000)])


# ---- choosing
def test_bad_recordings_are_left_out_and_named(tmp_path):
    pytest.importorskip("scipy")
    n = 15 * RATE
    late = reading(); late[:2 * RATE] = 0                                  # this microphone opened two seconds late
    result = run(tmp_path, [("Good | ~ mic", "raw", 60, reading()), ("Good | ~ mic", "default", 60, None), ("Empty", "raw", 60, b""), ("Silent", "raw", 60, np.zeros(n)),
                            ("Noise", "raw", 60, room(15, .05)), ("Short", "raw", 60, reading()[:5 * RATE]), ("Late", "raw", None, late), ("Long", "raw", 60, reading(20))])
    assert {c["mic"] for c in result["candidates"]} == {"Good | ~ mic", "Late", "Long"}
    assert len({round(c["snr"] / 6) for c in result["candidates"]}) <= 2          # the late one's digital silence is not a quiet room
    assert {o["mic"] for o in result["left_out"]} == {"Good | ~ mic", "Empty", "Silent", "Noise", "Short"}
    told = " ".join(result["advice"])
    assert all("Left out: " + name in told for name in ("Empty", "Silent", "Noise", "Short")) and "Left out: Good" not in told
    assert json.loads((tmp_path / "result.json").read_text()) == result and not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("sounds, words", [
    ([np.zeros(15 * RATE), None], "No microphone recorded any sound"),
    ([room(15, .05)], "could hardly hear a voice"),
    ([reading()[:5 * RATE]], "Read the whole passage")])
def test_nothing_to_go_by_is_said_plainly(tmp_path, sounds, words):
    pytest.importorskip("scipy")
    assert words in run(tmp_path, [("M%d" % i, "raw", 50, s) for i, s in enumerate(sounds)])["error"]


@pytest.mark.parametrize("m, old, fixed, level, again, words", [
    (dict(clipped=100, top=0), 80, False, 56, True, "goes from 80 to 56"),
    (dict(clipped=5000, top=0), 80, False, 40, True, "goes from 80 to 40"),
    (dict(clipped=100, top=0), 5, False, 5, False, "lowest level"),
    (dict(clipped=100, top=0), 80, True, 80, True, "down in your computer's sound settings"),
    (dict(clipped=100, top=-6), 60, False, 60, True, "inside the microphone itself"),
    (dict(clipped=0, top=-30), 40, False, 65, True, "goes from 40 to 65"),
    (dict(clipped=0, top=-30), 100, False, 100, False, "highest level"),
    (dict(clipped=0, top=-30), None, False, None, True, "up in your computer's sound settings"),
    (dict(clipped=0, top=-10), 40, True, 40, False, None)])
def test_the_microphone_s_level(engine, m, old, fixed, level, again, words):
    got = engine["check"].new_level(dict(m=m, top=m["top"], level=old), fixed)
    assert got[:2] == (level, again) and (got[2] is None if words is None else words in got[2] and "dBFS" not in got[2])


def test_a_voice_cut_flat_is_noticed_at_any_volume(engine):
    x = reading(noise=.001); x = x / np.abs(x).max(); step = lambda v: np.rint(v * 32767) / 32768
    counts = lambda v: [engine["chain"].measure(step(v * volume), RATE)["clipped"] for volume in (.95, .6, .2)]
    assert max(counts(x)) <= 20 < min(counts(np.clip(x * 3, -1, 1)))


def test_a_microphone_that_went_silent_is_told_and_costs_it(engine, tmp_path):
    whole = reading(noise=.002); gap = whole.copy(); gap[6 * RATE:9 * RATE] = 0
    result = run(tmp_path, [("Gap", "raw", 60, gap), ("Whole", "default", 60, whole * .9)])
    assert result["mic"] == "Whole"
    result = run(tmp_path, [("Gap", "raw", 60, gap), ("Whole", "default", 60, whole * .9)], "--pick", "1")
    assert "went silent" in result["advice"][0]


def test_what_a_person_hears_is_what_a_take_gets(tmp_path):
    """The same recording through the sound check and through voice_clean.py with the saved profile."""
    pytest.importorskip("scipy")
    sound = reading(noise=.006)
    result = run(tmp_path, [("M", "raw", 60, sound)])
    assert "auto" not in result["profiles"]["jazz"] and result["profiles"]["jazz"]["noise"] > 5
    (tmp_path / "p.json").write_text(json.dumps(dict(taste="jazz", profile=result["profiles"]["jazz"])))
    write(tmp_path / "take.wav", sound[3 * RATE:])
    subprocess.run([sys.executable, str(ENGINES / "voice_clean.py"), str(tmp_path / "take.wav"), str(tmp_path / "o.wav"), "--profile", str(tmp_path / "p.json")],
                   check=True, capture_output=True, env={k: v for k, v in os.environ.items() if not k.startswith("STUDIO_VOICE")})
    heard, got = read(tmp_path / "after_jazz.wav"), read(tmp_path / "o.wav")
    assert len(heard) == len(got) and level_db(heard - got) < level_db(heard) - 30 and np.abs(bands(heard) - bands(got)).max() < .2


def test_an_older_pick_s_blend_does_not_stay(tmp_path):
    pytest.importorskip("scipy")
    (tmp_path / "blend_natural.wav").write_bytes(b"old")
    assert run(tmp_path, [("M", "raw", 60, reading())])["blend"] is None and not (tmp_path / "blend_natural.wav").exists()


# ---- two microphones
@pytest.fixture(scope="module")
def voice():
    x = talk(24, fade_ms=20, seed=5) * 1.0
    hiss = np.random.default_rng(6).standard_normal(len(x)) * np.convolve(np.abs(x), np.ones(960) / 960, "same") * .3      # speech has breath in its top end
    return x + hiss


@pytest.mark.parametrize("ms, ppm, gain", [(37, 0, 1), (-250, 50, .05), (20, -50, -1)])
def test_a_second_microphone_is_lined_up_and_adds_only_the_top(engine, voice, ms, ppm, gain):
    main = lowpass(voice, 7600) + room(24, .00005)
    mix, info = engine["blend"].blend(main, moved(voice, ms, ppm) * gain + room(24, .00005), RATE)
    assert info["ok"], info
    assert abs(info["lag_ms"] - ms) <= 2 and abs(info["drift_ms"] - abs(ppm) * 20e-3) < .3 and abs(info["gain_db"] + 20 * np.log10(abs(gain))) < 1
    part = slice(6 * RATE, 18 * RATE); f = np.fft.rfftfreq(12 * RATE, 1 / RATE)
    A, B, M = (np.fft.rfft(v[part]) for v in (mix, voice, main))
    low, seam, top = f < 4000, (f > 5500) & (f < 7400), (f > 8500) & (f < 12000)
    power = lambda S, band: (np.abs(S[band]) ** 2).sum()
    assert power(A - M, low) < 1e-3 * power(M, low)                       # the main microphone's voice is untouched
    assert power(A - B, seam) < .1 * power(B, seam) and power(A - B, top) < .2 * power(B, top)      # in step where they meet, no hollow sound


def test_a_second_microphone_that_would_not_help_changes_nothing(engine, voice):
    main = lowpass(voice, 7600) + room(24, .00005)
    others = dict(performance=talk(24, fade_ms=20, seed=9), silence=np.zeros(len(main)), noise=room(24, .05), noisy=moved(voice, 10) + room(24, .03), scrap=voice[:RATE], nothing=np.zeros(0))
    for name, air in others.items():
        mix, info = engine["blend"].blend(main, air, RATE)
        assert mix is main and not info["ok"] and info["why"], name


def test_where_the_second_microphone_has_a_gap_the_first_keeps_its_own_top(engine, voice):
    main = lowpass(voice, 7600) + room(24, .00005); air = moved(voice, 10); air[12 * RATE:] = 0
    for second in (air, air[:12 * RATE]):
        mix, info = engine["blend"].blend(main, second, RATE)
        assert info["ok"] and np.allclose(mix[14 * RATE:-RATE], main[14 * RATE:-RATE], atol=2e-4)


def test_the_second_microphone_stays_when_a_fan_comes_on(monkeypatch):
    """One decision for the whole take, or the voice turns dull halfway."""
    sys.path.insert(0, str(ENGINES))
    try:
        import voice_blend
        from studio.jobs import voice_track
    finally:
        sys.path.pop(0)
    def fake(x, air, rate, cross, clear_at):
        return (x + .1, dict(ok=True)) if air[0] * 100 >= clear_at else (x, dict(ok=False))
    monkeypatch.setattr(voice_blend, "blend", fake); monkeypatch.setattr(voice_track, "PIECE", 1000); monkeypatch.setattr(voice_track, "LAP", 10)
    main = np.zeros(4000, np.int16); out = np.zeros(4000, np.int16)
    clear = lambda *dB: np.repeat([round(v / 100 * 32768) + 1 for v in dB], 1000).astype(np.int16)
    assert voice_track.blend(main, np.roll(clear(20, 20, 20, 12), -10), out, None) and out[3500] > 3000
    assert voice_track.blend(main, np.roll(clear(20, 20, 20, 5), -10), out, None) and out[3500] == 0
    assert not voice_track.blend(main, np.roll(clear(20, 12, 12, 12), -10), out, None)


# ---- the program that runs it
@pytest.fixture
def measure(tmp_path):
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication
    app = QCoreApplication.instance() or QApplication([])
    from studio.rooms import sound_check_run
    engines = tmp_path / "engine"; engines.mkdir(); folder = tmp_path / "check"; folder.mkdir()

    def go(code, limit=20, until=None, **how):
        (engines / "sound_check.py").write_text(code)
        run = sound_check_run.Measure(dict(python=sys.executable, engines=str(engines), voice_tools="V")); run.limit = limit; heard = []
        for name in ("progress", "done", "failed"): getattr(run, name).connect(lambda value, name=name: heard.append((name, value)))
        run.start(folder, [(1, 'A "mic" | ~ é', "raw", 60), (2, "B", "default", None)], **how)
        assert not heard                                            # the answer never comes before start() returns
        end = time.monotonic() + 15
        while time.monotonic() < end and run.running() and not (until and until()): app.processEvents(); time.sleep(.01)
        return run, heard
    return go, folder, sound_check_run


ECHO = """import json, os, sys
print("SOUND Listening", flush=True); print("SOUND detail secret", flush=True)
print(json.dumps(dict(argv=sys.argv[1:], tools=os.environ.get("STUDIO_VOICE_TOOLS"), noise=os.environ.get("STUDIO_VOICE_NOISE"), echo=os.environ.get("STUDIO_VOICE_ECHO"), profile=os.environ.get("STUDIO_VOICE_PROFILE"))))
"""


def test_the_window_gets_progress_and_the_result(measure, monkeypatch):
    go, folder, _ = measure
    monkeypatch.setenv("STUDIO_VOICE_ECHO", "1"); monkeypatch.setenv("STUDIO_VOICE_PROFILE", "x")
    run, heard = go(ECHO, pick=2, fixed_level=True)
    assert [h[0] for h in heard] == ["progress", "done"] and heard[0][1] == "Listening"
    got = heard[1][1]; argv = got["argv"]
    assert json.loads(argv[argv.index("--desc") + 1]) == [[1, 'A "mic" | ~ é', "raw", 60], [2, "B", "default", None]]
    assert argv[argv.index("--pick") + 1] == "2" and "--fixed-level" in argv
    assert (got["tools"], got["noise"], got["echo"], got["profile"]) == ("V", "1", None, None)


@pytest.mark.parametrize("code, name", [("print('{\"error\": \"Too short.\"}')", None), ("raise OSError(28, 'No space left on device')", "NO_ROOM"), ("1/0", "BROKE"), ("print('hello')", "BROKE")])
def test_a_failure_is_a_plain_sentence(measure, code, name):
    go, folder, module = measure
    run, heard = go(code)
    assert heard == [("failed", getattr(module, name) if name else "Too short.")] and not run.running()


CHILD = """import subprocess, sys, time, os
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open("pids.new", "w").write("%d %d" % (os.getpid(), p.pid)); os.rename("pids.new", "pids"); open("after_natural.wav.part", "w").close(); time.sleep(60)
"""


@pytest.mark.parametrize("limit", [20, 3])
def test_stopping_and_the_time_limit_leave_nothing_running(measure, limit):
    go, folder, module = measure
    from studio.jobs import procs
    run, heard = go(CHILD, limit=limit, until=(folder / "pids").exists if limit == 20 else None)
    pids = [int(v) for v in (folder / "pids").read_text().split()]
    if limit == 20:
        assert run.running(); run.stop()
    assert heard == ([] if limit == 20 else [("failed", module.TOO_LONG)])
    end = time.monotonic() + 5
    while time.monotonic() < end and any(procs.alive(p) for p in pids): time.sleep(.05)
    assert not any(procs.alive(p) for p in pids) and not run.running() and not list(folder.glob("*.part"))


def test_without_the_editing_tools_it_says_so(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from studio.rooms import sound_check_run
    run = sound_check_run.Measure(dict(python=None, engines=str(ENGINES))); heard = []
    run.failed.connect(heard.append); run.start(tmp_path, [(1, "A", "raw", 60)])
    end = time.monotonic() + 5
    while not heard and time.monotonic() < end: app.processEvents(); time.sleep(.01)
    assert heard == [sound_check_run.NO_TOOLS]
