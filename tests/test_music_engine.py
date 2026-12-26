"""The music step on real files: the folder, the AI's question and answer, and the finished video. All sound and picture
is made here. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import wave

import numpy as np
import pytest

ENGINE = Path(__file__).resolve().parents[1] / "engines" / "takeeditor"
sys.path.insert(0, str(ENGINE))
import extras_common as ec  # noqa: E402
import music_apply  # noqa: E402
import music_find  # noqa: E402
import music_mix as mm  # noqa: E402
import voice_master as vm  # noqa: E402

RATE = 48000
V = "Talk_take_01_16x9"
SECONDS = 20
SPOKEN = [(3, 8), (11.5, 16)]
pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg is not on this computer")


def talk(seed=1):
    r = np.random.default_rng(seed)
    n = SECONDS * RATE
    t = np.arange(n) / RATE
    turn = 2 * np.pi * np.cumsum(120 * (1 + .12 * np.sin(5 * t))) / RATE
    voice = sum(np.sin(turn * k + k) / k for k in range(1, 25)) + .1 * r.standard_normal(n)
    on = np.zeros(n)
    for a, b in SPOKEN:
        i = int(a * RATE)
        while i < int(b * RATE):
            j = min(int(b * RATE), i + int(RATE * r.uniform(.15, .3)))
            on[i:j] = r.uniform(.6, 1)
            i = j + int(RATE * r.uniform(.03, .08))
    soft = np.hanning(960)
    return vm.master((voice * np.convolve(on, soft / soft.sum(), "same") * .1 + r.standard_normal(n) * 1e-4).astype(np.float32), RATE)[0]


def write(path, y, rate=RATE):
    y = np.asarray(y)
    y = y[:, None] if y.ndim == 1 else y
    with wave.open(str(path), "wb") as w:
        w.setnchannels(y.shape[1])
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())


def read(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, "<f4").reshape(-1, 2)


def beats(seconds, rate=RATE):
    t = np.arange(int(seconds * rate)) / rate
    return .5 * np.sin(2 * np.pi * 90 * t) * np.exp(-(t % .5) * 8) + .02 * np.random.default_rng(4).standard_normal(len(t))


def run(script, *args, env=None):
    p = subprocess.run([sys.executable, str(ENGINE / script), *map(str, args)], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8", **(env or {})))
    return p.returncode, p.stdout, p.stderr


def note(track, licence="My own work", source="made here", credit=""):
    track.with_suffix(".txt").write_text("source: %s\nlicense: %s\ncredit: %s\n" % (source, licence, credit), encoding="utf-8")


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("é m")
    edit = root / "edit v001"
    (edit / "_build" / "Talk_take_01").mkdir(parents=True)
    voice = edit / "_build" / (V + "_voice_final.wav")
    write(voice, talk())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30000/1001:d=%d" % SECONDS, "-i", str(voice), "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-b:a", "192k", "-ac", "2", str(edit / (V + ".mp4"))], check=True)
    (edit / "_build" / (V + "_segs.json")).write_text(json.dumps({
        "version": 2, "shape": "16x9", "rate": [30000, 1001], "fps": 29.97, "frame": [1920, 1080], "total_frames": 599, "parts": [], "segs": [],
        "sound": {"rate": RATE, "voice_final": str(voice), "pieces": [{"kind": "take", "src": "X:\\takes\\Talk_take_01.mp4", "s0": 5.0, "s1": 5.0 + SECONDS, "at": 0, "n": SECONDS * RATE}]},
        "captions": {"cues": [{"t0": a, "t1": b, "lines": ["Some words"]} for a, b in SPOKEN], "burned": False}}), encoding="utf-8")
    (edit / "_build" / "Talk_take_01" / "words.json").write_text(json.dumps({"words": [{"w": "a", "t0": 5 + a, "t1": 5 + b} for a, b in SPOKEN]}), encoding="utf-8")
    folder = root / "My Music"
    for name, y, rate in (("calm/Morning Walk.wav", np.stack([beats(6), beats(6)], 1), RATE), ("upbeat/old mono é.wav", beats(30, 44100) * .02, 44100)):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        write(folder / name, y, rate)
        note(folder / name)
    return root


@pytest.fixture
def project(made, tmp_path):
    shutil.copytree(made, tmp_path / "p é")
    root = tmp_path / "p é"
    d = root / "edit v001" / "_build" / (V + "_segs.json")
    d.write_text(d.read_text(encoding="utf-8").replace(json.dumps(str(made))[1:-1], json.dumps(str(root))[1:-1]), encoding="utf-8")
    return root / "edit v001", root / "My Music"


def approve(edit, folder, *cues):
    (edit / "music").mkdir(exist_ok=True)
    full = [dict({"t0": 0, "t1": 60, "track": "calm/Morning Walk.wav", "role": "whole", "under": 20, "gap": 14, "dips": True, "fade_in": 1, "fade_out": 2, "loop": True}, **c) for c in cues]
    for c in full:
        c.setdefault("file", str(folder / c["track"]))
    (edit / "music" / "approved.json").write_text(json.dumps({"version": 2, "video": V, "folder": str(folder), "approved": full}), encoding="utf-8")


# ---- the finished video
def test_the_picture_is_copied_and_the_sound_is_measured_in_the_finished_file(project):
    edit, folder = project
    mp4 = edit / (V + ".mp4")
    before = mp4.read_bytes()
    (edit / (V + ".srt")).write_text("1\n00:00:03,000 --> 00:00:08,000\nSome words\n", encoding="utf-8")
    approve(edit, folder, {})
    code, said, err = run("music_apply.py", edit, "--video", V)
    assert code == 0, err + said
    new = edit / (V + "_music.mp4")
    assert "MUSIC laying 1 piece(s) of music" in said and "MUSIC wrote %s" % new in said and "MUSIC credits: " in said
    assert "taken from the video itself" not in said
    m = re.search(r"MUSIC the finished sound is (-?[\d.]+) LUFS, true peak (-?[\d.]+) dB", said)
    ebur = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(new), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8").stderr
    loud = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", ebur)[-1])
    peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", ebur)[-1])
    assert abs(loud + 14) <= .4 and abs(float(m.group(1)) - loud) <= .2 and peak <= -1 and abs(float(m.group(2)) - peak) <= .3
    # the picture, packet for packet, and at the same times
    packets = lambda f: subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-map", "0:v:0", "-c", "copy", "-f", "framemd5", "-"], capture_output=True, check=True).stdout
    assert packets(mp4) == packets(new)
    assert mp4.read_bytes() == before
    old, now = read(mp4), read(new)
    lag, like = mm.lag_of(now, old)
    assert abs(lag) <= RATE // 1000 and like > .95
    assert abs(len(now) - len(old)) <= RATE // 20
    assert json.loads((edit / (V + "_music_check.json")).read_text(encoding="utf-8")) == {"version": 1, "problems": [], "not_measured": []}
    assert (edit / (V + "_music.srt")).read_bytes() == (edit / (V + ".srt")).read_bytes()
    assert "Morning Walk" in (edit / (V + "_music_CREDITS.txt")).read_text(encoding="utf-8")
    assert ec.up_to_date(str(edit), V, "music")
    row = json.loads((edit / "_build" / (V + "_layers.json")).read_text(encoding="utf-8"))["music"]["layers"][0]
    x = read(folder / "calm" / "Morning Walk.wav"); assert (row["in"], row["in"] + row["length"]) == mm.bounds(x) and 0 < row["cross"] < row["length"]
    assert not list((edit / "music" / "work").glob("*.f32")) and not list((edit / "_build").glob("*making*"))
    # what was added is the music as it was mixed: as far under the voice as asked where he speaks, and where he does not
    voice = np.repeat(talk()[:, None], 2, 1)
    spans = mm.heard(voice)
    layer = mm.Layer(dict(t0=0, t1=60, under=20, gap=14, dips=True, fade_in=1, fade_out=2, loop=True), np.stack([beats(6)] * 2, 1).astype(np.float32), len(voice), spans)
    layer.set_level(mm.voice_level(mm.tenths_of(voice), spans))
    music = layer.sound(0, len(layer))
    part = lambda x, a, b: vm.measure(x[int(a * RATE):int(b * RATE)], RATE)["lufs"]
    assert part(voice, 3, 8) - part(music, 3, 8) == pytest.approx(20, abs=1)
    for a, b in SPOKEN:
        i, j = int(a * RATE), int(b * RATE)
        both = np.stack([voice[i:j].ravel(), music[i:j].ravel()], 1).astype(np.float64)
        v, m = np.linalg.lstsq(both, now[i:j].ravel().astype(np.float64), rcond=None)[0]
        assert abs(20 * np.log10(m / v)) < 1
    quiet = np.concatenate([now[int(a * RATE):int(b * RATE)] for a, b in ((1, 2.4), (9.2, 10.9), (17.2, 17.9))])
    assert part(now, 3, 8) - vm.measure(quiet, RATE)["lufs"] == pytest.approx(14, abs=1)


def test_the_preview_sounds_as_the_video_will(project):
    edit, folder = project
    approve(edit, folder, {"under": 12, "gap": 8})
    wav = edit / "music" / "preview.wav"
    code, said, err = run("music_apply.py", edit, "--video", V, "--preview", 6, 13, "--out", wav)
    assert code == 0 and "MUSIC wrote %s" % wav in said, err + said
    assert not (edit / (V + "_music.mp4")).exists()
    again = run("music_apply.py", edit, "--video", V, "--preview", 6, 13, "--out", wav)      # from what was measured before
    assert again[0] == 0
    code, said, err = run("music_apply.py", edit, "--video", V)
    assert code == 0, err + said
    a, b = read(wav), read(edit / (V + "_music.mp4"))[6 * RATE:13 * RATE]
    assert abs(len(a) - 7 * RATE) <= 1
    lag, like = mm.lag_of(b, a, reach=2400, window=5 * RATE)
    assert abs(lag) <= 2 and like > .98
    for t in range(7):
        x, y = (vm.measure(v[t * RATE:(t + 1) * RATE], RATE)["lufs"] for v in (a, b))
        assert abs(x - y) < .5, t


def test_music_goes_on_the_pictures_version_and_keeps_its_credits(project):
    edit, folder = project
    shutil.copyfile(edit / (V + ".mp4"), edit / (V + "_broll.mp4"))
    (edit / "broll").mkdir()
    (edit / "broll" / "approved.json").write_text("{}", encoding="utf-8")
    ec.write_extras(str(edit), V + "_broll", ec.stamp(str(edit / (V + "_broll.mp4")), str(edit / "broll" / "approved.json")),
                    pictures=[{"t0": 4, "t1": 6, "layout": "full", "candidate": {"title": "A bridge", "source": "loc", "licence_name": "Public domain"}}])
    approve(edit, folder, {})
    code, said, err = run("music_apply.py", edit, "--video", V, "--on", V + "_broll")
    assert code == 0, err + said
    text = (edit / (V + "_broll_music_CREDITS.txt")).read_text(encoding="utf-8")
    assert (edit / (V + "_broll_music.mp4")).exists() and "A bridge" in text and "Morning Walk" in text


def test_an_edit_changed_since_uses_the_sound_that_is_in_the_video(project):
    edit, folder = project
    write(edit / "_build" / (V + "_voice_final.wav"), talk(seed=8))
    approve(edit, folder, {})
    code, said, err = run("music_apply.py", edit, "--video", V)
    assert code == 0 and "the voice is taken from the video itself: it is not the sound that is in the video" in said, err + said


def test_a_video_from_before_the_description_and_the_old_list(project):
    edit, folder = project
    shutil.rmtree(edit / "_build")
    approve(edit, folder, {})
    d = json.loads((edit / "music" / "approved.json").read_text(encoding="utf-8"))
    c = d["approved"][0]
    d = {"video": V, "approved": [{"t0": c["t0"], "t1": 12, "track": c["track"], "file": c["file"], "db_under_voice": 26, "fade_in": 1, "fade_out": 2}]}
    (edit / "music" / "approved.json").write_text(json.dumps(d), encoding="utf-8")
    code, said, err = run("music_apply.py", edit)
    assert code == 0 and "26 LU under the voice (" in said, err + said
    assert "MUSIC check WARN calm/Morning Walk.wav is shorter than its place: it ends at 6.0 s." in said


@pytest.mark.parametrize("sound", [False, True])
def test_a_video_without_a_voice_says_what_it_could_not_measure(project, sound):
    edit, folder = project
    shutil.rmtree(edit / "_build")
    silent = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest"] if sound else []
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=8", *silent, "-c:v", "libx264", "-preset", "ultrafast", str(edit / (V + ".mp4"))], check=True)
    approve(edit, folder, {})
    code, said, err = run("music_apply.py", edit, "--video", V)
    assert code == 0 and "MUSIC not measured: How loud the voice is" in said and "MUSIC not measured: Whether the sound starts" in said, err + said
    assert abs(vm.measure(read(edit / (V + "_music.mp4")), RATE)["lufs"] + 14) < .5


def test_a_refused_choice_is_in_the_check_and_a_changed_note_makes_the_video_old(project):
    from studio.jobs.adapters import broll as adapter
    edit, folder = project
    approve(edit, folder, {}, {"track": "calm/gone.wav"})
    code, said, err = run("music_apply.py", edit, "--video", V)
    assert code == 0 and "MUSIC check WARN calm/gone.wav was left out: the file is gone." in said, err + said
    assert "gone.wav was left out" in (edit / (V + "_music_check.json")).read_text(encoding="utf-8")
    now = lambda: {ec.up_to_date(str(edit), V, "music"), adapter.up_to_date(str(edit), V, "music")}
    assert now() == {True}
    note(folder / "calm" / "Morning Walk.wav", "Free for personal use only"); assert now() == {False}


def test_a_sound_read_half_way_is_not_used(tmp_path, monkeypatch):
    monkeypatch.setattr(music_find, "ffmpeg", lambda: sys.executable); raw = tmp_path / "x.f32"
    class Half: returncode = 1
    monkeypatch.setattr(music_find.subprocess, "run", lambda *a, **k: raw.write_bytes(bytes(8000)) and Half)
    assert len(music_find.decode("a.mp4", str(raw))) == 0 and not raw.exists()
    work = music_apply.Work(str(tmp_path)); monkeypatch.setattr(work, "sound", lambda *a, **k: np.zeros((RATE, 2), np.float32)); mp4 = tmp_path / "a.mp4"; mp4.write_bytes(b"x")
    with pytest.raises(SystemExit, match="only up to 1.0 of 9.0 seconds"): music_apply.read_voice(work, str(tmp_path), V, str(mp4), {"voice": None}, 9, True, {"seconds": 9})


def test_a_refused_choice_and_nothing_left(project):
    edit, folder = project
    note(folder / "calm" / "Morning Walk.wav", "Free for personal use only")
    approve(edit, folder, {}, {"track": "calm/gone.wav"})
    code, said, err = run("music_apply.py", edit, "--video", V)
    assert code == 1 and err.strip() == "MUSIC no approved track can be used, so the video stays as it is."
    assert "MUSIC refused calm/Morning Walk.wav: " in said and "MUSIC refused calm/gone.wav: the file is gone" in said
    assert not (edit / (V + "_music.mp4")).exists()


def test_a_file_that_is_too_loud_once_encoded_is_made_once_more(project, monkeypatch, capsys):
    edit, folder = project
    real, asked = vm.master, []
    def off(x, sr, lufs, peak):                                             # as an encoder that adds a dB would
        asked.append((lufs, peak))
        return real(x, sr, lufs + 1, peak + 1)
    monkeypatch.setattr(music_apply.vm, "master", off)
    approve(edit, folder, {})
    monkeypatch.setattr(sys, "argv", ["music_apply.py", str(edit), "--video", V])
    music_apply.main()
    assert len(asked) == 2 and asked[0] == (-14, -1.5) and asked[1][0] == pytest.approx(-15, abs=.15)
    assert "made once more" in capsys.readouterr().out
    assert abs(vm.measure(read(edit / (V + "_music.mp4")), RATE)["lufs"] + 14) < .3


def test_words_in_seconds_of_the_recording_become_seconds_of_the_video(tmp_path):
    b = tmp_path / "_build"
    for n, w in (("T", [{"w": "a", "t0": 11, "t1": 11.4}, {"w": "b", "t0": 31, "t1": 39}, {"w": "gone", "t0": 25, "t1": 26}]), ("P", [{"w": "p", "t0": 2.5, "t1": 3}])):
        (b / n).mkdir(parents=True)
        (b / n / "words.json").write_text(json.dumps({"words": w}), encoding="utf-8")
    (b / "T" / "voice.json").write_text(json.dumps({"spans": [[12, 13]], "by": "silero"}), encoding="utf-8")
    pieces = [{"kind": "take", "src": "C:\\x\\T.mp4", "s0": 10, "s1": 20, "at": 0, "n": 480000}, {"kind": "pick", "src": "C:/x/P.mp4", "s0": 2, "s1": 4, "at": 480000, "n": 96000},
              {"kind": "take", "src": "C:\\x\\T.mp4", "s0": 30, "s1": 40, "at": 576000, "n": 480000}]
    (b / "T_16x9_segs.json").write_text(json.dumps({"version": 2, "sound": {"rate": 48000, "pieces": pieces}}), encoding="utf-8")
    spans, by = music_apply.speech(str(tmp_path), "T_16x9", ec.description(str(tmp_path), "T_16x9"))
    assert by == "words" and [(round(x, 2), round(y, 2)) for x, y in spans] == [(1, 1.4), (2, 3), (10.5, 11), (13, 14.5)]
    (b / "T_16x9_segs.json").write_text(json.dumps({"segs": [["take", 10, 20, None, None], ["pick", 2, 4, 0, [20, 30]], ["take", 30, 40, None, None]]}), encoding="utf-8")
    spans, by = music_apply.speech(str(tmp_path), "T_16x9", ec.description(str(tmp_path), "T_16x9"))
    assert by == "words" and [(round(x, 2), round(y, 2)) for x, y in spans] == [(1, 1.4), (2, 3), (10, 12), (13, 14.5)]      # whose words the pickup has is not known: all of it


# ---- the folder
def test_the_folder_is_listened_to_once(project):
    edit, folder = project
    t = folder / "calm"
    write(t / "no note.wav", beats(2))
    write(t / "silent.wav", np.zeros(RATE))
    note(t / "silent.wav")
    (t / "broken.mp3").write_bytes(b"not sound")
    note(t / "broken.mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(t / "Morning Walk.wav"), str(t / "small.mp3")], check=True)
    note(t / "small.mp3", "CC BY 4.0", "https://example.org/x", "\"Small\" by Somebody")
    code, said, err = run("music_find.py", edit, "--list", "--folder", folder)
    assert code == 0, err
    assert "MUSIC listening to calm/Morning Walk.wav (" in said and said.strip().endswith("MUSIC listed 6 track(s), 3 usable")
    d = json.loads((edit / "music" / "tracks.json").read_text(encoding="utf-8"))
    by = {x["rel"]: x for x in d["tracks"]}
    assert d["version"] == 2 and d["folder"] == str(folder)
    assert set(by["calm/small.mp3"]) == {"rel", "file", "mood", "seconds", "lufs", "peak", "note", "licence", "refused"}
    assert by["calm/small.mp3"]["mood"] == "calm" and by["calm/small.mp3"]["licence"] and by["calm/small.mp3"]["refused"] is None
    assert by["upbeat/old mono é.wav"]["seconds"] == pytest.approx(30, abs=.01)
    assert by["calm/Morning Walk.wav"]["lufs"] == pytest.approx(vm.measure(np.stack([beats(6)] * 2, 1), RATE)["lufs"], abs=.1)
    assert "note" in by["calm/no note.wav"]["refused"] and "no sound" in by["calm/silent.wav"]["refused"] and "damaged" in by["calm/broken.mp3"]["refused"]
    code, said, _ = run("music_find.py", edit, "--list", "--folder", folder)
    assert "listening" not in said and "listed 6 track(s), 3 usable" in said
    write(t / "Morning Walk.wav", beats(3) * .1)
    code, said, _ = run("music_find.py", edit, "--list", "--folder", folder)
    assert said.count("listening") == 1


@pytest.mark.parametrize("words, credit, ok", [
    ("My own work", "", True), ("CC0 1.0", "", True), ("CC BY 4.0", "\"X\" by Y", True), ("cc by 4.0", "\"X\" by Y", True),
    ("CC BY 4.0", "", False), ("CC BY-SA 4.0", "\"X\" by Y", False), ("CC BY-NC 4.0", "\"X\" by Y", False), ("by-nc_4.0", "", False), ("CC BY-ND 4.0", "x", False),
    ("Free for personal use only, no commercial use", "", False), ("I don't know", "", False), ("free", "", False), ("royalty free", "", False), ("not CC0", "", False)])
def test_only_a_license_on_the_list_is_accepted(tmp_path, words, credit, ok):
    track = tmp_path / "a.wav"
    note(track, words, credit=credit)
    n, licence, why = music_find.judge(str(track))
    assert (why is None) == ok, why
    if ok:
        assert licence["music"]
    else:
        assert len(why) > 20                                                 # a reason somebody can act on


def test_the_folder_is_made_with_the_names_that_are_accepted(tmp_path):
    folder = tmp_path / "Music é"
    code, said, err = run("music_find.py", "--make-folder", "--folder", folder)
    assert code == 0 and said.strip() == "MUSIC the folder is ready: %s" % folder, err
    text = (folder / "READ ME.txt").read_text(encoding="utf-8")
    assert "My own work" in text and "CC BY 4.0   (needs the credit line)" in text and "BY-SA" not in text
    assert "Content ID" in text and "YouTube Audio Library" in text and "unlisted" in text and "claim-free" not in text.lower()
    assert (folder / "calm").is_dir() and (folder / "effects").is_dir()
    shutil.copyfile(folder / "_EXAMPLE note.txt", tmp_path / "t.txt")
    assert music_find.judge(str(tmp_path / "t.mp3"))[2] is None
    (folder / "READ ME.txt").write_text("mine", encoding="utf-8")
    run("music_find.py", "--make-folder", "--folder", folder)
    assert (folder / "READ ME.txt").read_text(encoding="utf-8") == "mine"


# ---- the AI
def test_the_question_and_the_answer(project):
    edit, folder = project
    code, said, err = run("music_find.py", edit, "--video", V, "--folder", folder, "--ai", "manual")
    assert code == 0 and "MUSIC nothing was sent. Paste " in said, err
    asked = (edit / "music" / "PASTE_music.md").read_text(encoding="utf-8")
    assert re.search(r"- calm/Morning Walk\.wav   \(calm, 0:06, -\d+ LUFS, rises to \d+ dB above that\)", asked) and '"dips"' in asked and "Some words" in asked
    reply = edit / "reply.txt"
    reply.write_text("Here you are:\n```json\n" + json.dumps({"note": "I could not hear them.", "cues": [
        {"t0": 0.2, "t1": 7.6, "track": "calm/morning walk.wav", "role": "opening", "under": 3, "gap": 30, "loop": True, "why": "A calm start."},
        {"t0": 5, "t1": 16, "track": "upbeat/old mono é.wav", "role": "bed"},
        {"t0": 5.21, "t1": 6, "track": "upbeat/old mono é.wav", "role": "effect"},
        {"t0": 11, "t1": 20, "track": "invented.mp3"}, "nonsense"]}) + "\n```", encoding="utf-8")
    code, said, err = run("music_find.py", edit, "--video", V, "--folder", folder, "--ai", "manual", "--reply", reply)
    assert code == 0, err
    d = json.loads((edit / "music" / "music.json").read_text(encoding="utf-8"))
    assert d["version"] == 2 and d["video"] == V and d["folder"] == str(folder) and d["length"] == pytest.approx(20, abs=.05)
    first, effect = d["cues"]
    assert set(first) == {"t0", "t1", "track", "file", "role", "under", "gap", "dips", "fade_in", "fade_out", "loop", "why", "mood", "seconds"}
    assert (first["t0"], first["t1"], first["under"], first["gap"], first["dips"], first["loop"]) == (0, 8, 10, 10, True, True)
    assert (effect["t0"], effect["t1"], effect["role"]) == (5.21, 6, "effect")
    assert "MUSIC left out the suggestion at 5.0 s: it starts before" in said and "MUSIC left out the suggestion at 11.0 s: \"invented.mp3\"" in said
    assert "MUSIC 0:00.0 to 0:08.0  calm/Morning Walk.wav, 10 dB under the voice: A calm start." in said and "MUSIC 2 suggestion(s). " in said
    reply.write_text("I would rather not.", encoding="utf-8")
    code, said, err = run("music_find.py", edit, "--video", V, "--folder", folder, "--ai", "manual", "--reply", reply)
    assert code == 1 and "could not be read" in err


# ---- what is missing is said
def test_missing_things_are_one_sentence(project, tmp_path):
    edit, folder = project
    code, said, err = run("music_apply.py", edit, "--video", V)
    assert code == 1 and err.startswith("MUSIC nothing has been approved in ") and len(err.splitlines()) == 1
    code, said, err = run("music_find.py", edit, "--list", "--folder", tmp_path / "nowhere")
    assert code == 1 and err.startswith("MUSIC there is no music folder yet ")
    code, said, err = run("music_find.py", edit, "--list", "--folder", folder, env={"PATH": str(tmp_path)})
    assert code == 1 and "FFmpeg is needed" in err and len(err.splitlines()) == 1


def test_music_needs_no_blender():
    for name in ("music_find.py", "music_apply.py", "music_mix.py"):
        assert "blender" not in (ENGINE / name).read_text(encoding="utf-8").lower()
    assert not (ENGINE / "music_blender.py").exists()


def test_what_the_ai_would_look_for_is_kept_to_the_known_moods():
    import music_find
    got = music_find.searches({"look_for": [{"mood": "calming", "words": "solo piano, 2 <b>", "why": " a  b "}, {"mood": "Sad", "words": ""}, "x", {"words": "strings"}, {"mood": "Dark"}, {"mood": "Epic"}]})
    assert got == [{"mood": "Calming", "words": "solo piano b", "why": "a b"}, {"mood": "", "words": "strings", "why": ""}, {"mood": "Dark", "words": "", "why": ""}]
    assert music_find.searches({"look_for": "x"}) == [] == music_find.searches({})
    with_free, without = music_find.question(9.0, [(0, 2, ["Hello"])], [], True), music_find.question(9.0, [(0, 2, ["Hello"])], [])
    assert "never empty" in with_free and "look_for" in with_free and "Uplifting" in with_free and "(none yet)" in with_free and "look_for" not in without


def test_half_an_emoji_in_a_reply_does_no_harm():
    import music_find
    d = music_find.parse('{"note": "a \\ud83d b", "look_for": [{"mood": "Dark", "why": "\\ud83d\\ude00"}]}')
    assert d["note"] == "a ? b" and d["look_for"][0]["why"] == "\U0001f600"


def test_a_voice_held_lower_to_keep_its_tone_stays_there_with_music_and_says_so(project):
    edit, folder = project; (edit / "_build" / (V + "_level.json")).write_text('{"lufs": -17.0, "asked": -14.0}'); approve(edit, folder, {})
    code, said, err = run("music_apply.py", edit, "--video", V); assert code == 0, err + said
    m = re.search(r"finished sound is (-?[\d.]+) LUFS.*as quiet as the video without music", said); assert m and abs(float(m[1]) + 17) <= .5 and "it should be" not in said
