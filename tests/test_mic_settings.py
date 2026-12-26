"""A sound check's settings, the extra recordings of a take, and the voice track made from them. All sound is made here.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import types
import wave

import numpy as np
import pytest

from studio.jobs import host
from studio.jobs.adapters import replay
from studio.project.store import Project
from studio.rooms import mic_settings, take_files, voice_tracks

ROOT = Path(__file__).resolve().parents[1]
RATE = 48000
MIC = "{0.0.1.00000000}.{abc}"


def settings(mode="raw", blend=True, **more):
    second = dict(mic="Laptop", mic_id="two", profile={"noise": 2}, info={"cross": 7000}) if blend else None
    return dict(mic="Headset", mic_id=MIC, mode=mode, level=70, taste="warm", profile={"noise": 1}, measured={}, advice=[], blend=second, **more)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "home"))


# ---- the settings of a microphone
def test_settings_are_kept_for_each_microphone():
    assert mic_settings.load(MIC) is None
    mic_settings.save(MIC, settings())
    mic_settings.save("two", dict(settings("default", False), mic="Laptop"))
    got = mic_settings.load(MIC)
    assert got["saved"] and got["profile"] == {"noise": 1} and got["blend"]["mic_id"] == "two"
    assert mic_settings.load("two")["mic"] == "Laptop" and mic_settings.load("three") is None
    assert not mic_settings.last_folder().exists()
    assert mic_settings.newest([MIC, "three"]) == MIC and mic_settings.newest(["three", ""]) is None
    mic_settings.save("two", dict(settings("default", False), saved="2999-01-01T00:00:00"))
    assert mic_settings.newest([MIC, "two"]) == "two"


@pytest.mark.parametrize("broken", ["", "{", "[]", '{"profile": 3, "mode": "raw"}', '{"profile": {}, "mode": "loud"}'])
def test_a_damaged_file_means_no_settings(tmp_path, broken):
    mic_settings.save(MIC, settings())
    file, = (tmp_path / "home/data/voice").glob("*.json")
    file.write_text(broken)
    assert mic_settings.load(MIC) is None
    take = tmp_path / "A_take_01.mp4"
    take.with_name("A_take_01.voice.json").write_text(broken)
    assert mic_settings.for_take(take) is None
    with pytest.raises(ValueError):
        mic_settings.save(MIC, {"mode": "raw"})


# ---- recording
@pytest.fixture
def mics(monkeypatch):
    import studio.rooms
    m = types.ModuleType("studio.rooms.mics")
    m.made, m.levels, m.fails, m.broken = [], {MIC: 40}, {}, False

    class Recorder:
        def __init__(self, items):
            if m.broken: raise OSError("no sound service")
            self.items, self.errors, self.stopped = items, {}, 0
            m.made.append(self)

        def start(self):
            for i, (mic, mode, path) in enumerate(self.items):
                if i in m.fails: self.errors[i] = m.fails[i]
                else: Path(path).write_bytes(mode.encode())

        def stop(self): self.stopped += 1

    m.Recorder, m.level, m.can_raw = Recorder, m.levels.get, lambda mic: mic == "two"
    m.set_level = lambda mic, value: m.levels.update({mic: value}) or True
    monkeypatch.setitem(sys.modules, "studio.rooms.mics", m)
    monkeypatch.setattr(studio.rooms, "mics", m, raising=False)
    return m


def record(project, kept, monkeypatch, crash=False):
    monkeypatch.setattr(take_files.take_repair, "save", lambda source, movie, *_: movie.write_bytes(b"checked"))
    monkeypatch.setattr(take_files, "validate", lambda *args, **kw: dict(seconds=3))
    staged, target, _ = take_files.prepare(project)
    (staged / "capture.mkv").write_bytes(b"original")
    tracks = voice_tracks.VoiceTracks(staged, kept)
    tracks.start()
    if crash:
        return staged, target, tracks
    tracks.look(); tracks.stop(); tracks.stop(); tracks.wait()
    info = take_files.finish(staged, target, {"read_percent": 0}, ("ffmpeg", "ffprobe"))
    take_files.register(project, target, staged, info)
    return staged, target, tracks


@pytest.mark.parametrize("system", ["windows", "mac"])
def test_the_extra_files_follow_the_take_and_are_no_takes(tmp_path, mics, monkeypatch, system):
    monkeypatch.setattr(voice_tracks.paths, "current_system", lambda: system)
    p = Project.create("Talk", str(tmp_path))
    staged, take, tracks = record(p, settings(), monkeypatch)
    assert mics.levels[MIC] == 40 and mics.made[0].stopped == 1 and not tracks.problem
    assert mics.made[0].items == [(MIC, "raw", str(staged / "voice_raw.wav")), ("two", "raw", str(staged / "voice_second.wav"))]
    got = voice_tracks.track_files(take)
    assert {k: f.name for k, f in got.items()} == {"raw": "Talk_take_01.voice_raw.wav", "second": "Talk_take_01.voice_second.wav"}
    assert mic_settings.for_take(take)["taste"] == "warm" and (staged / "voice.json").is_file()
    assert [t["file"] for t in Project.open(p.folder).takes()] == ["takes/Talk_take_01.mp4"]
    # A later sound check changes nothing here. A bad take keeps its files, and a deleted one keeps its number.
    mic_settings.save(MIC, dict(settings(), taste="bright"))
    bad = take.rename(take.with_name("Talk_take_01_BAD.mp4"))
    assert mic_settings.for_take(bad)["taste"] == "warm" and len(voice_tracks.track_files(bad)) == 2
    bad.unlink(); shutil.rmtree(staged)
    assert take_files.next_take(p).name == "Talk_take_02.mp4"


def test_the_saved_level_is_set_and_said_and_a_level_that_was_wrong_is_not(mics, monkeypatch):
    assert voice_tracks.apply_level(settings()) == "Its level is now 70, as in your sound check." and mics.levels[MIC] == 70
    mics.levels[MIC] = 68                                                     # as near as this microphone's steps allow
    assert voice_tracks.apply_level(settings()) == "" and mics.levels[MIC] == 68
    mics.levels[MIC] = 40
    assert voice_tracks.apply_level(dict(settings(), level=None)) == "" and mics.levels[MIC] == 40
    mics.set_level = lambda *_: False
    assert "should be 70" in voice_tracks.apply_level(settings())
    mics.level = lambda _: 1 / 0
    assert voice_tracks.apply_level(settings()) == ""


def test_a_recovered_take_gets_its_extra_files_too(tmp_path, mics, monkeypatch):
    p = Project.create("Talk", str(tmp_path))
    staged, target, _ = record(p, settings(), monkeypatch, crash=True)
    assert not list(target.parent.glob("*.voice*"))
    move = voice_tracks.atomic._replace
    monkeypatch.setattr(voice_tracks.atomic, "_replace", lambda a, b: (_ for _ in ()).throw(PermissionError()) if "second" in str(a) else move(a, b))
    _, info = take_files.recover(staged, ("ffmpeg", "ffprobe"))
    assert target.is_file() and "without it" in info["voice_note"] and mic_settings.for_take(target) and list(voice_tracks.track_files(target)) == ["raw"]
    monkeypatch.setattr(voice_tracks.atomic, "_replace", move)
    _, info = take_files.recover(staged, ("ffmpeg", "ffprobe"))
    assert "voice_note" not in info and len(voice_tracks.track_files(target)) == 2 and mic_settings.for_take(target)


def test_a_track_that_was_held_is_moved_when_the_project_is_opened_again(tmp_path, mics, monkeypatch):
    p = Project.create("Talk", str(tmp_path))
    staged, target, tracks = record(p, settings(), monkeypatch, crash=True)
    real, held = voice_tracks.os.replace, lambda a, b: (_ for _ in ()).throw(PermissionError()) if "raw" in str(a) else real(a, b)
    monkeypatch.setattr(voice_tracks.os, "replace", held)
    monkeypatch.setattr(voice_tracks.atomic.time, "sleep", lambda _: None)
    take_files.register(p, target, staged, take_files.finish(staged, target, {"read_percent": 0}, ("ffmpeg", "ffprobe")))
    p = Project.open(p.folder)
    assert staged.name in p.takes()[0]["voice_note"] and list(voice_tracks.track_files(target)) == ["second"]
    take_files.follow_again(p)
    assert p.takes()[0]["voice_note"]
    monkeypatch.setattr(voice_tracks.os, "replace", real)
    take_files.follow_again(p)
    assert len(voice_tracks.track_files(target)) == 2 and "voice_note" not in Project.open(p.folder).takes()[0]


def test_a_broken_track_never_stops_a_take(tmp_path, mics, monkeypatch):
    p = Project.create("Talk", str(tmp_path))
    mics.fails = {0: "This microphone was unplugged."}
    _, take, tracks = record(p, settings(), monkeypatch)
    assert take.is_file() and tracks.problem == voice_tracks.PROBLEM and list(voice_tracks.track_files(take)) == ["second"]
    assert json.loads(mic_settings.beside(take).read_text())["notes"] == ["This microphone was unplugged."]
    mics.broken = True
    _, take, tracks = record(p, settings(), monkeypatch)
    assert take.is_file() and tracks.problem and not voice_tracks.track_files(take) and mic_settings.for_take(take)
    mics.broken = False
    made = len(mics.made)
    _, take, tracks = record(p, settings("default", False), monkeypatch)
    assert len(mics.made) == made and not tracks.problem and mic_settings.for_take(take)["mode"] == "default"


# ---- the job
def play(folder, passes, kept=None, tracks=("raw", "second"), says=None, tools=None, **params):
    take = folder / "takes/Talk_take_01.mp4"
    take.parent.mkdir(exist_ok=True)
    take.write_bytes(b"take")
    if kept:
        take.with_name("Talk_take_01.voice.json").write_text(json.dumps(kept))
        for kind in tracks: take.with_name("Talk_take_01.voice_%s.wav" % kind).write_bytes(b"wav")

    class Io(replay.ReplayIO):
        def engine(self, argv, on_line, stdin=False, limit=None):
            if "voice_track.py" in str(argv[2]):
                self.commands.append(list(argv))
                if (says or {}).get("alone") and "--second" in argv: return 1          # too little memory for both
                if says and says["main"]: Path(argv[6]).write_bytes(b"wav")
                on_line("TRACK " + json.dumps(says) if says else "Traceback", "out")
                return 0 if says else 1
            if "voice_profile.py" in str(argv[2]): Path(argv[-1]).write_text("{}")
            elif self.env.get("STUDIO_VOICE_TRACK"): assert Path(self.env["STUDIO_VOICE_TRACK"]).is_file()
            return super().engine(argv, on_line, stdin, limit)
    io = Io(passes)
    job = dict(id="j", kind="make_video", project=str(folder), tools=tools or {"python": "python", "engines": "E", "ffmpeg": "ffmpeg"},
               params={"take": "takes/Talk_take_01.mp4", "out": "edit_v001", "shapes": ["16x9"], "look": "none", "source": "teleprompter",
                       "voice_cleanup": True, **params})
    adapter = replay.make(job, io)
    adapter.run()
    assert adapter.outcome == "done" and not (folder / "edit_v001/_build/.studio-voice").exists()
    return adapter, io


CLEANED = "EDIT voice_clean: sound check profile, -20.0 -> -14.0 LUFS, peak -1.5 dBFS"
TRACKED = "EDIT sound: the voice comes from the track made for this take"
MEASURED = (["VOICE measured: fine"], 0)


def finished(folder, *lines):
    return ([*lines, "EDIT 16x9...", "EDIT wrote %s 1 MB" % (folder / "edit_v001/Talk_take_01_16x9.mp4")], 0)


@pytest.mark.parametrize("second", [True, False])
def test_the_video_uses_the_track_and_the_profile_that_fits_it(tmp_path, second):
    says = dict(main="raw", second=second, filled=.1)
    adapter, io = play(tmp_path, [finished(tmp_path, TRACKED, CLEANED)], settings(), says=says)
    assert io.env["STUDIO_VOICE_TRACK"].endswith("track.wav") and io.commands[0][-6::2] == ["--raw", "--second", "--cross"]
    assert json.loads(Path(io.env["STUDIO_VOICE_PROFILE"]).read_text())["profile"] == {"noise": 2 if second else 1}
    assert len(adapter.warnings) == (not second)
    # An engine that does not know the track: the video has another sound than the person expects, so it is said.
    adapter, io = play(tmp_path, [finished(tmp_path, CLEANED)], settings(), says=dict(says, second=True))
    assert len(adapter.warnings) == 1 and "normal sound" in adapter.warnings[0]


def test_without_memory_for_two_microphones_the_clean_one_is_still_used(tmp_path):
    adapter, io = play(tmp_path, [finished(tmp_path, TRACKED, CLEANED)], settings(), says=dict(main="raw", second=False, filled=0, alone=True))
    assert io.env["STUDIO_VOICE_TRACK"].endswith("track.wav") and "--second" not in io.commands[1] and "--raw" in io.commands[1]
    assert len(adapter.warnings) == 1 and "second microphone is left out" in adapter.warnings[0]


@pytest.mark.parametrize("says, tracks", [(None, ("raw",)), (dict(main=None), ("raw",)), (None, ())])
def test_without_a_raw_track_the_take_itself_is_measured(tmp_path, says, tracks):
    adapter, io = play(tmp_path, [MEASURED, finished(tmp_path, CLEANED)], settings(), tracks, says)
    assert "STUDIO_VOICE_TRACK" not in io.env and Path(io.env["STUDIO_VOICE_PROFILE"]).read_text() == "{}"
    assert len(adapter.warnings) == 1 and "normal sound" in adapter.warnings[0]


def test_settings_without_extra_tracks_and_before_an_older_profile(tmp_path):
    (tmp_path / "takes").mkdir()
    (tmp_path / "takes/voice_profile.json").write_text("{}")
    adapter, io = play(tmp_path, [finished(tmp_path, CLEANED)], settings("default", False), ())
    assert len(io.commands) == 1 and "STUDIO_VOICE_TRACK" not in io.env and not adapter.warnings
    assert json.loads(Path(io.env["STUDIO_VOICE_PROFILE"]).read_text())["profile"] == {"noise": 1}


@pytest.mark.parametrize("mode", ["raw", "default"])
def test_a_video_with_a_line_read_again_has_one_voice(tmp_path, mode):
    passes = [finished(tmp_path, CLEANED)]
    adapter, io = play(tmp_path, passes if mode == "default" else [MEASURED, *passes], settings(mode), pickups=["1.0-2.0=takes/Talk_take_02.mp4"])
    assert "STUDIO_VOICE_TRACK" not in io.env and not adapter.warnings and not any("voice_track.py" in str(c) for c in io.commands)
    profile = json.loads(Path(io.env["STUDIO_VOICE_PROFILE"]).read_text())
    assert profile == {} if mode == "raw" else profile["profile"] == {"noise": 1}


def test_another_voice_file_does_not_get_the_microphone_s_settings(tmp_path):
    adapter, io = play(tmp_path, [MEASURED, finished(tmp_path, CLEANED)], settings(), voice="voice.wav")
    assert "STUDIO_VOICE_TRACK" not in io.env and Path(io.env["STUDIO_VOICE_PROFILE"]).read_text() == "{}" and not adapter.warnings


def test_a_stop_while_the_style_is_fitted_leaves_no_track(tmp_path, monkeypatch):
    from studio.jobs.adapters import Cancelled
    real = replay.ReplayIO.engine

    def engine(self, argv, *args, **kw):
        if "fit_look.py" not in str(argv): return real(self, argv, *args, **kw)
        assert (tmp_path / "edit_v001/_build/.studio-voice/track.wav").is_file()
        raise Cancelled()
    monkeypatch.setattr(replay.ReplayIO, "engine", engine)
    with pytest.raises(Cancelled):
        play(tmp_path, [], settings(), says=dict(main="raw", second=True, filled=0), look="style:glamour", beauty=10,
             tools={"python": "python", "engines": str(ROOT / "engines/takeeditor"), "ffmpeg": "ffmpeg", "cache": str(tmp_path / "cache")})
    assert not (tmp_path / "edit_v001/_build/.studio-voice").exists()


def test_clean_up_off_uses_the_take_s_own_sound(tmp_path):
    adapter, io = play(tmp_path, [finished(tmp_path)], settings(), voice_cleanup=False)
    assert len(io.commands) == 1 and "STUDIO_VOICE_TRACK" not in io.env and not Path(io.env["STUDIO_VOICE_PROFILE"]).exists()
    assert any("clean-up is off" in line for line in io.out) and not adapter.warnings
    assert "STUDIO_VOICE_TRACK" not in host.engine_env({}, {"STUDIO_VOICE_TRACK": "x"})


# ---- lining up. The sound is known, so the error can be measured
def voice(seconds, seed=1):
    r = np.random.default_rng(seed)
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    turn = 2 * np.pi * np.cumsum(130 * (1 + .15 * np.sin(5 * t) + .08 * np.sin(.2 * t) + .05 * np.sin(14 * t))) / RATE
    step = RATE // 5
    out = .15 * r.standard_normal(n)
    for k in (1, 2, 3, 5, 8, 12, 17):
        out += np.sin(turn * k + k) / k ** .7 * np.interp(np.arange(n) / step, np.arange(n // step + 2), r.uniform(.05, 1, n // step + 2))
    on = np.repeat(r.random(n // step + 1) < .7, step)[:n].astype(float)
    ramp = np.concatenate([[0], np.cumsum(on)]); k = RATE // 50
    out *= (ramp[np.minimum(n, np.arange(n) + k)] - ramp[np.maximum(0, np.arange(n) - k)]) / (2 * k)
    return .4 * out / np.abs(out).max()


def save(path, x):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def errors(track, truth):
    """Milliseconds the track is off, for each second with speech."""
    out, reach = [], RATE // 25
    for i in range(RATE, len(truth) - 2 * RATE, RATE):
        a, b = truth[i:i + RATE], track[i - reach:i + RATE + reach]
        if np.sqrt(np.mean(a ** 2)) < .02: continue
        c = np.fft.irfft(np.fft.rfft(b, 1 << 17) * np.conj(np.fft.rfft(a, 1 << 17)))[:2 * reach]
        out.append(abs(int(np.argmax(np.abs(c))) - reach) * 1000 / RATE)
    return out


@pytest.mark.parametrize("delay, ppm, gap, noise, filled", [
    (.4, 50, 0, .0005, 0),                       # the usual: it starts before the take and its clock runs fast
    (-1.7, -50, 0, .0005, 1.7),                  # a late start
    (.4, 50, .7, .02, .7),                       # sound that was lost, in a loud room
    (.4, 300, 0, .002, 0)])                      # a poor clock
def test_a_recording_is_lined_up_within_5_ms(tmp_path, delay, ppm, gap, noise, filled):
    pytest.importorskip("scipy")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg: pytest.skip("ffmpeg required")
    from studio.jobs import voice_track
    seconds = 45
    world, r = voice(seconds + 4), np.random.default_rng(3)
    truth = world[2 * RATE:-2 * RATE]
    save(tmp_path / "own.wav", truth * 1.5 + .002 * r.standard_normal(len(truth)))
    subprocess.run([ffmpeg, "-v", "error", "-i", str(tmp_path / "own.wav"), "-c:a", "aac", "-b:a", "160k", str(tmp_path / "take.m4a")], check=True)
    where = (2 - delay) * RATE + np.arange(int((seconds + delay) * RATE)) / (1 + ppm * 1e-6)
    extra = np.interp(where, np.arange(len(world)), world) * .5
    if gap:
        at = int((26 + delay) * RATE)
        extra = np.delete(extra, slice(at, at + int(gap * RATE)))
    save(tmp_path / "raw.wav", extra + noise * r.standard_normal(len(extra)))
    said = subprocess.run([sys.executable, voice_track.__file__, str(ROOT / "engines/takeeditor"), ffmpeg, str(tmp_path / "take.m4a"),
                           str(tmp_path / "out.wav"), "--raw", str(tmp_path / "raw.wav")], capture_output=True, text=True)
    got = json.loads(said.stdout.strip().splitlines()[-1][6:])
    assert got["main"] == "raw" and abs(got["filled"] - filled) < .4, said.stdout + said.stderr
    with wave.open(str(tmp_path / "out.wav")) as f: track = np.frombuffer(f.readframes(f.getnframes()), "<i2") / 32768
    assert 0 <= len(track) - len(truth) < 1024                                    # AAC ends in whole blocks
    off = errors(track, truth)
    assert len(off) > 20 and max(off) < 5, off


def test_another_recording_is_not_lined_up_with_the_take():
    pytest.importorskip("scipy")
    from studio.jobs import voice_track
    a, b = voice(40)[::6], voice(40, seed=2)[::6]
    assert voice_track.line_up(a, b) is None and voice_track.line_up(a, np.zeros(len(a))) is None
    assert voice_track.line_up(a, a[:len(a) // 2]) is None and voice_track.line_up(a, a)["filled"] < .2


def test_a_clock_that_is_far_off_is_refused_rather_than_out_of_step():
    pytest.importorskip("scipy")
    from studio.jobs import voice_track
    a = voice(45)[::6]
    where = np.arange(len(a)) * (1 + 1400e-6)
    assert voice_track.line_up(a, np.interp(where, np.arange(len(a)), a)) is None


@pytest.mark.skipif("STUDIO_LONG_TESTS" not in __import__("os").environ, reason="20 minutes of sound: set STUDIO_LONG_TESTS")
def test_twenty_minutes_at_50_ppm():
    from studio.jobs import voice_track
    a = voice(1200)[::6]
    b = np.interp(np.arange(len(a) + 3200) / (1 + 50e-6) - 3200, np.arange(len(a)), a)
    plan = voice_track.line_up(a, b)
    t = np.arange(0, len(a), 8000)
    where = np.array([next(line for x, y, line in plan["stretches"] if i < y)(i) for i in t])
    assert np.abs(where - ((t + 3200) * (1 + 50e-6) - t)).max() < 5 * 8 and not plan["filled"] > .2
