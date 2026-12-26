"""Voice clean-up, the microphone check, and styles on a computer without working graphics. All sound is made here.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import numpy as np
import pytest

from studio.jobs import api, host, looks, style_device
from studio.jobs.adapters import replay
from studio.rooms import mic_check

ROOT = Path(__file__).resolve().parents[1]
RATE = 48000


def talk(seconds, level=.2, fade_ms=8, seed=1):
    """Words of a third of a second with short gaps: enough like speech to be measured."""
    r = np.random.default_rng(seed)
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    turn = 2 * np.pi * np.cumsum(130 * (1 + .15 * np.sin(2 * np.pi * .8 * t) + .05 * np.sin(2 * np.pi * 2.3 * t))) / RATE      # speech is no steady tone
    voice = sum(np.sin(turn * k + k) / k for k in range(1, 40)) + .05 * r.standard_normal(n)
    on = np.zeros(n)
    at = 0
    while at < n:
        length = int(RATE * r.uniform(.22, .4))
        on[at:at + length] = 1
        at += length + int(RATE * r.uniform(.15, .3))
    shape = np.empty(n)
    now, k = 0.0, np.exp(-1 / (RATE * fade_ms / 1000))
    for i, v in enumerate(on.tolist()):
        now = 1.0 if v else now * k
        shape[i] = now
    soft = np.hanning(int(RATE * .06))                 # a mouth opens and closes; it does not switch
    shape = np.convolve(shape, soft / soft.sum(), "same")[:n] if n > len(soft) else shape
    return voice / np.abs(voice).max() * shape * level


def room(seconds, level, seed=2):
    return np.random.default_rng(seed).standard_normal(int(seconds * RATE)) * level


def said(voice, quiet):
    return " ".join(mic_check.advice(mic_check.measure(quiet, voice)))


# ---- the microphone check
def test_a_good_microphone_gets_no_advice():
    assert said(talk(9, fade_ms=20) + room(9, .0004), room(3, .0004)) == ""


@pytest.mark.parametrize("voice, noise, words", [
    (dict(level=.2), .02, "The room is loud"),
    (dict(level=.03), .0001, "Too quiet"),
    (dict(level=4), .0004, "Too loud"),
    (dict(level=0), .0004, "could hardly hear a voice")])
def test_each_problem_is_named(voice, noise, words):
    sound = np.clip(talk(9, **voice) + room(9, noise), -1, 1)
    assert words in said(sound, room(3, noise))


# ---- the clean-up in a job
def job(folder, _voice_tools=None, **params):
    take = folder / "takes" / "Talk_take_01.mp4"
    take.parent.mkdir(exist_ok=True)
    take.write_bytes(b"take")
    tools = {"python": "python", "engines": "E", "ffmpeg": "ffmpeg", "voice_tools": _voice_tools}
    return dict(id="j", kind="make_video", project=str(folder), tools=tools,
                params={"take": "takes/Talk_take_01.mp4", "out": "edit_v001", "shapes": ["16x9"], "look": "none",
                        "source": "teleprompter", **params})


def finished(folder, *lines):
    return ([*lines, "EDIT 16x9...", "EDIT wrote %s 1 MB" % (folder / "edit_v001/Talk_take_01_16x9.mp4")], 0)


CLEANED = "EDIT voice_clean: sound check profile, -20.0 -> -14.0 LUFS, peak -1.5 dBFS"


def play(folder, passes, **params):
    """Replay the engines. A measuring run that ends well also leaves its file, as the real one does."""
    class Io(replay.ReplayIO):
        def engine(self, argv, on_line, stdin=False, limit=None):
            code = super().engine(argv, on_line, stdin, limit)
            if "voice_profile.py" in str(argv[2]) and code == 0:
                Path(argv[-1]).write_text("{}")
            return code
    io = Io(passes)
    adapter = replay.make(job(folder, **params), io)
    adapter.run()
    return adapter, io


def test_a_recording_is_measured_and_cleaned(tmp_path):
    adapter, io = play(tmp_path, [(["VOICE measured: fine"], 0), finished(tmp_path, CLEANED)], voice_cleanup=True)
    profile = tmp_path / "edit_v001/_build/Talk_take_01/voice_profile.json"
    assert io.env["STUDIO_VOICE_PROFILE"] == str(profile) and io.commands[0][-1] == str(profile)
    assert adapter.outcome == "done" and not adapter.warnings
    assert not (tmp_path / "takes/voice_profile.json").exists()


def test_a_sound_check_s_own_settings_come_first(tmp_path):
    (tmp_path / "takes").mkdir()
    (tmp_path / "takes/voice_profile.json").write_text("{}")
    adapter, io = play(tmp_path, [finished(tmp_path, CLEANED)], voice_cleanup=True)
    assert io.env["STUDIO_SOUND_PYTHON"] == "python"
    assert "STUDIO_VOICE_PROFILE" not in io.env and len(io.commands) == 1 and not adapter.warnings


def test_off_means_off_even_beside_a_sound_check(tmp_path):
    (tmp_path / "takes").mkdir()
    (tmp_path / "takes/voice_profile.json").write_text("{}")
    adapter, io = play(tmp_path, [finished(tmp_path)], voice_cleanup=False)
    assert io.env["STUDIO_VOICE_PROFILE"] and not os.path.exists(io.env["STUDIO_VOICE_PROFILE"])
    assert len(io.commands) == 1 and not adapter.warnings


@pytest.mark.parametrize("params", [{}, dict(voice_cleanup=True, source="outside")])
def test_older_jobs_and_videos_from_elsewhere_are_left_alone(tmp_path, params):
    adapter, io = play(tmp_path, [finished(tmp_path)], **params)
    assert io.env == {} and len(io.commands) == 1 and not adapter.warnings


@pytest.mark.parametrize("passes, words", [
    ([(["VOICE there is too little speech to measure"], 3)], "too little speech"),
    ([(["Traceback"], 1)], "could not be measured"),
    ([([], 0)], "did not run")])
def test_a_voice_that_is_not_cleaned_still_gives_a_video_and_says_so(tmp_path, passes, words):
    adapter, io = play(tmp_path, passes + [finished(tmp_path)], voice_cleanup=True)
    assert adapter.outcome == "done"
    assert len(adapter.warnings) == 1 and words in adapter.warnings[0]


def test_make_edit_passes_on_that_the_clean_up_ran():
    """make_edit.py prints only some of a step's lines. Without this one every cleaned video got a false warning."""
    import ast
    tree = ast.parse((ROOT / "engines/takeeditor/make_edit.py").read_text(encoding="utf-8"))
    run = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run")
    assert CLEANED.startswith(ast.literal_eval(run.args.defaults[0]))
    source = (ROOT / "engines/takeeditor/voice_clean.py").read_text(encoding="utf-8")
    assert 'print("' + CLEANED[5:].split(",")[0] in source


def test_a_stereo_microphone_that_distorts_on_one_side():
    from types import SimpleNamespace
    heard = []
    check = mic_check.MicCheck(SimpleNamespace(tell_mic=lambda text: None), heard.append)
    check.begin()
    left = np.concatenate([room(3.5, .0004), np.clip(talk(9.2, level=4), -1, 1)])
    both = np.stack([left, left * .1], axis=1)
    data = (both * 32767).astype("<i2").tobytes()
    for at in range(0, len(data), 40000):
        check.feed(data[at:at + 40000], 2)
    assert len(heard) == 1 and "Too loud" in heard[0]


def test_the_param_is_on_or_off(tmp_path):
    params = job(tmp_path)["params"]
    api._validate(str(tmp_path), "make_video", dict(params, voice_cleanup=True))
    with pytest.raises(ValueError):
        api._validate(str(tmp_path), "make_video", dict(params, voice_cleanup="yes"))


def test_only_the_job_chooses_the_settings():
    env = host.engine_env({}, {"STUDIO_VOICE_PROFILE": "x", "STUDIO_STYLE_DEVICE": "CPU"})
    assert not {"STUDIO_VOICE_PROFILE", "STUDIO_STYLE_DEVICE"} & set(env)


def test_a_real_profile_from_a_made_up_take(tmp_path):
    pytest.importorskip("scipy")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg required")
    from studio.jobs import voice_profile
    def measured(sound):
        with wave.open(str(tmp_path / "t.wav"), "wb") as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
            f.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
        out = tmp_path / "p.json"
        out.unlink(missing_ok=True)
        code = voice_profile.main(str(ROOT / "engines/takeeditor"), ffmpeg, str(tmp_path / "t.wav"), str(out))
        return code, json.loads(out.read_text())["profile"] if out.exists() else None
    noisy, clean = (measured(talk(12) + room(12, level)) for level in (.01, .00005))
    assert noisy[0] == clean[0] == 0 and noisy[1]["noise"] > clean[1]["noise"]
    assert measured(room(12, .01)) == (3, None) and measured(talk(2)) == (3, None)


# ---- styles without working graphics
def fake_blender(tmp_path):
    (tmp_path / "blender").write_bytes(b"")
    return {"blender": str(tmp_path / "blender"), "engines": str(ROOT / "engines/takeeditor")}


@pytest.mark.parametrize("code, size, works", [(0, 20000, True), (0, 900, False), (0, 0, False), (-11, 20000, False)])
def test_a_crash_or_a_blank_picture_means_the_graphics_do_not_work(tmp_path, code, size, works):
    def run(argv, folder):
        assert "--no-render" in argv and Path(argv[argv.index("--image") + 1]).read_bytes().startswith(b"\x89PNG")
        if size:
            (Path(folder) / "test_grade_0.jpg").write_bytes(b"x" * size)
        return code
    assert style_device.graphics_work(fake_blender(tmp_path), run) is works
    assert style_device.graphics_work({"blender": str(tmp_path / "none"), "engines": "E"}, run) is None


@pytest.mark.parametrize("works", [True, False])
def test_the_job_and_the_preview_use_the_processor_only_when_they_must(tmp_path, monkeypatch, works):
    asked = []
    monkeypatch.setattr(style_device, "graphics_work", lambda tools, run: asked.append(1) or works)
    adapter, io = play(tmp_path, [finished(tmp_path)], look="evening")
    assert io.env == ({} if works else {"STUDIO_STYLE_DEVICE": "CPU"})
    assert any(style_device.NOTE in line for line in io.out) is not works
    monkeypatch.setattr(looks, "_graphics", {})
    tools = fake_blender(tmp_path)
    for _ in range(2):
        env = {}
        looks._device(tools, env, None)
        assert env == io.env
    assert len(asked) == 2                                  # once by the job, once by the session's previews


# ---- echo, strength and the last loudness step
def echoing(sound, seconds=.9, seed=4):
    n = int(RATE * seconds)
    tail = np.random.default_rng(seed).standard_normal(n) * 10 ** (-3 * np.arange(n) / n)
    tail[:200] = 0
    tail /= np.sqrt((tail ** 2).sum())
    size = 1 << int(np.ceil(np.log2(len(sound) + n)))
    out = np.fft.irfft(np.fft.rfft(sound, size) * np.fft.rfft(tail, size), size)[:len(sound)]
    return sound + out


def test_an_echo_lowers_the_swing_of_a_voice():
    dry = talk(9, fade_ms=20)
    assert mic_check.swing(echoing(dry)) < mic_check.swing(dry) - 3
    assert "echo" in said(echoing(dry) + room(9, .0001), room(3, .0001))


def test_too_little_talk_or_too_much_noise_is_not_called_dry():
    words = said(talk(9, fade_ms=20) + room(9, .03), room(3, .03))
    assert "could not tell whether the room echoes" in words


@pytest.mark.parametrize("params, tools, expected", [
    ({}, "V", dict(STUDIO_VOICE_STRENGTH="auto", STUDIO_VOICE_TOOLS="V", STUDIO_VOICE_NOISE="1")),
    (dict(voice_strength="strong"), None, dict(STUDIO_VOICE_STRENGTH="strong")),
    (dict(remove_echo=True), "V", dict(STUDIO_VOICE_STRENGTH="auto", STUDIO_VOICE_ECHO="1", STUDIO_VOICE_TOOLS="V", STUDIO_VOICE_NOISE="1")),
    (dict(remove_echo=True), None, dict(STUDIO_VOICE_STRENGTH="auto", STUDIO_VOICE_ECHO="1"))])
def test_the_job_tells_the_engine_how_to_clean(tmp_path, params, tools, expected):
    adapter, io = play(tmp_path, [(["VOICE measured: fine"], 0), finished(tmp_path, CLEANED)], voice_cleanup=True, _voice_tools=tools, **params)
    assert {k: v for k, v in io.env.items() if k in ("STUDIO_VOICE_STRENGTH", "STUDIO_VOICE_ECHO", "STUDIO_VOICE_TOOLS", "STUDIO_VOICE_NOISE")} == expected
    assert ("longer than the recording" in str(io.__dict__)) == bool(params.get("remove_echo") and tools)


def test_the_scraps_of_the_clean_up_do_not_stay(tmp_path):
    build = tmp_path / "edit_v001" / "_build"
    for name in (".studio-voice", "voice_over_take_01"): (build / name).mkdir(parents=True)      # the second belongs to a video named "voice over"
    play(tmp_path, [(["VOICE measured: fine"], 0), finished(tmp_path, CLEANED)], voice_cleanup=True)
    assert not (build / ".studio-voice").exists() and (build / "voice_over_take_01").is_dir()


def test_what_the_clean_up_could_not_do_is_said(tmp_path):
    line = "EDIT voice_clean: note: the echo was not taken out, because the voice cleaner is not installed."
    adapter, io = play(tmp_path, [(["VOICE measured: fine"], 0), finished(tmp_path, line, CLEANED)], voice_cleanup=True, remove_echo=True)
    assert "the echo was not taken out" in str(io.__dict__)


def master(x, **how):
    import sys
    sys.path.insert(0, str(ROOT / "engines/takeeditor"))
    try:
        import voice_master
    finally:
        sys.path.pop(0)
    return voice_master, *voice_master.master(x.astype(np.float32), RATE, **how)


def test_the_last_step_gives_the_loudness_and_holds_the_true_peak():
    x = talk(8, level=.3) + room(8, .0005)
    x[RATE:RATE + 40] = .99
    vm, y, report = master(x)
    measured = vm.measure(y, RATE)
    assert abs(measured["lufs"] + 14) < .15 and measured["true_peak"] <= -1.5 and report["reached"]
    assert y.shape == x.shape and y.dtype == np.float32
    both = vm.master(np.stack([x, .5 * x], 1).astype(np.float32), RATE)[0]
    assert both.shape == (len(x), 2) and np.allclose(both[:, 1], both[:, 0] / 2, atol=1e-6)       # one gain for both sides


def test_the_last_step_leaves_silence_and_scraps_alone():
    for x in (np.zeros(RATE), np.zeros(0), talk(.01)):
        _, y, report = master(x)
        assert np.array_equal(y, x.astype(np.float32)) and not report["reached"]
    with pytest.raises(ValueError):
        master(np.full(RATE, np.nan))


def test_a_finished_recording_is_not_squashed():
    x = talk(8, level=.2) + room(8, .0005)
    x[::RATE // 2] = .9
    _, y, report = master(x, squash=3)
    assert report["limited"] <= 3.2 and report["lufs"] < -14 and not report["reached"]


def test_the_clean_up_without_its_networks_still_cleans(tmp_path):
    pytest.importorskip("scipy")
    import subprocess
    import sys
    folder = ROOT / "engines/takeeditor"
    with wave.open(str(tmp_path / "i.wav"), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes((np.clip(talk(12) + room(12, .01), -1, 1) * 32767).astype("<i2").tobytes())
    code = "import sys, json; sys.path.insert(0, %r); import voice_chain as v; x, sr = v.read_wav(sys.argv[1]); print(json.dumps(v.design(v.measure(x, sr))))" % str(folder)
    profile = json.loads(subprocess.run([sys.executable, "-c", code, str(tmp_path / "i.wav")], capture_output=True, text=True, check=True).stdout)
    (tmp_path / "p.json").write_text(json.dumps({"auto": True, "profile": profile}))
    ran = subprocess.run([sys.executable, str(folder / "voice_clean.py"), str(tmp_path / "i.wav"), str(tmp_path / "o.wav"), "--profile", str(tmp_path / "p.json")],
                         capture_output=True, text=True, env=dict(os.environ, STUDIO_VOICE_TOOLS=str(tmp_path / "none"), STUDIO_VOICE_ECHO="1"))
    assert ran.returncode == 0, ran.stderr
    assert "note: the echo was not taken out" in ran.stdout and "voice_clean: sound check profile" in ran.stdout
    assert (tmp_path / "o.wav").stat().st_size == (tmp_path / "i.wav").stat().st_size


def test_echo_is_taken_out_once_for_both_shapes_and_the_older_noise_step_stays(tmp_path):
    """The networks are played by a stand-in: it counts how often it runs, and with which settings."""
    pytest.importorskip("scipy")
    import shutil
    import subprocess
    import sys
    folder = tmp_path / "engine"; folder.mkdir()
    for name in ("voice_clean.py", "voice_chain.py", "voice_master.py"): shutil.copy(ROOT / "engines/takeeditor" / name, folder)
    (folder / "voice_denoise.py").write_text("NOISE = ECHO = ''\ndef missing(folder, echo=False): return None\n"
        "if __name__ == '__main__':\n import sys, numpy as np\n np.save(sys.argv[2], np.load(sys.argv[1]))\n"
        " open(%r, 'a').write(' '.join(sys.argv[3:]) + '\\n')\n" % str(tmp_path / "ran.txt"))
    with wave.open(str(tmp_path / "i.wav"), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes((np.clip(np.concatenate([np.zeros(3 * RATE), talk(9)]) + room(12, .01), -1, 1) * 32767).astype("<i2").tobytes())
    (tmp_path / "p.json").write_text(json.dumps({"profile": dict(highpass=80, noise=10, eq=[0] * 23, deess=0, ratio=2, drive=0, air=0, tone=0)}))

    def clean(out, **env):
        ran = subprocess.run([sys.executable, str(folder / "voice_clean.py"), str(tmp_path / "i.wav"), str(tmp_path / out), "--profile", str(tmp_path / "p.json")],
                             capture_output=True, text=True, env=dict(os.environ, STUDIO_VOICE_TOOLS="t", **env))
        assert ran.returncode == 0, ran.stderr
        return (tmp_path / out).read_bytes()
    runs = lambda: [line.split()[line.split().index("--limit") + 1] for line in (tmp_path / "ran.txt").read_text().splitlines()]
    wide, tall = clean("wide.wav", STUDIO_VOICE_ECHO="1"), clean("tall.wav", STUDIO_VOICE_ECHO="1")
    assert wide == tall and runs() == ["0"]                              # the trained noise step was not asked for
    trained = clean("trained.wav", STUDIO_VOICE_NOISE="1", STUDIO_VOICE_STRENGTH="strong")
    assert runs() == ["0", "18"] and trained != wide                     # and then the older step does not run as well


def test_a_sound_without_a_voice_is_left_as_it_is(tmp_path):
    pytest.importorskip("scipy")
    engine, sound, out = ROOT / "engines/takeeditor/voice_clean.py", tmp_path / "s.wav", tmp_path / "o.wav"
    with wave.open(str(sound), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE); f.writeframes(b"\0\0" * RATE * 6)
    (tmp_path / "p.json").write_text('{"auto": true, "profile": {"noise": 6}}')
    ran = subprocess.run([sys.executable, str(engine), str(sound), str(out), "--profile", str(tmp_path / "p.json")], capture_output=True, text=True)
    assert ran.returncode and ran.stderr.strip().endswith("no voice could be heard in it, so it is left as it is") and not out.exists()
