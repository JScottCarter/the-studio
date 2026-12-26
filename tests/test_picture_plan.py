"""plan_edit.py itself, run on a made-up take whose frames, faces, words and sound are given: no Blender, no Whisper.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from test_picture_voice import SR, noise, write

Image = pytest.importorskip("PIL.Image")
ENGINE = Path(__file__).resolve().parents[1] / "engines" / "takeeditor"
QUIET = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
TALK = [(1.0, 11.0), (12.8, 24.0), (26.0, 37.0), (37.7, 48.0), (50.0, 60.0)]        # who speaks when; the pauses are 1.8, 2.0, 0.7, 2.0
AS_BEFORE = [[11.29, 12.44], [24.29, 25.64], [48.29, 49.64]]                         # what the rule always took out of them


def make(root, voice=None, words=None):
    work = root / "my edit/_build/t"; (work / "frames").mkdir(parents=True); (root / "takes").mkdir()
    take = root / "takes/t.mp4"; take.write_bytes(b"not a real video"); os.utime(take, (1e9, 1e9))
    x = noise(62 * SR)
    for a, b in TALK: i, j = int(a * SR), int(b * SR); x[i:j] = noise(j - i, a) * 90
    write(work / "audio16k.wav", x)
    (work / "prep.txt").write_text("PREP 30.000000 1920 1080"); faces = []
    im = Image.fromarray(np.full((54, 96, 3), 90, np.uint8)).resize((960, 540))
    for f in range(1, 62 * 30, 15): im.save(work / "frames" / ("%04d.jpg" % f)); faces.append(dict(f=f, x=420, y=140, w=120, h=160))
    (work / "face.json").write_text(json.dumps(faces)); (work / "voice.json").write_text(json.dumps({"spans": voice or TALK, "by": "silero"}))
    if words is None:
        words = [dict(w="word" + ("." if i == int((b - a) / .5) - 1 else ""), t0=round(a + i * .5, 2), t1=round(a + i * .5 + .45, 2)) for a, b in TALK for i in range(int((b - a) / .5))]
    (work / "words.json").write_text(json.dumps(dict(words=words, start=0, end=62))); (root / "my edit/t.srt").write_text("")
    return root


def plan(root, *more, code=0):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", STUDIO_ENGINE_PYTHON=sys.executable, PYTHONIOENCODING="cp1252")
    r = subprocess.run([sys.executable, str(ENGINE / "plan_edit.py"), "--take", str(root / "takes/t.mp4"), "--out", str(root / "my edit"), "--no-sync", *more],
                       capture_output=True, text=True, env=env, timeout=100, **QUIET)
    assert r.returncode == code, (r.stdout + r.stderr)[-3000:]
    return json.loads((root / "my edit/t_edit.json").read_text(encoding="utf-8")), r.stdout


def measures(root, looks):
    """what jump_look.py would have found at each cut, put where the plan reads it"""
    p = root / "my edit/_build/t/jump_look.json"; job = json.loads((p.parent / "jump_job.json").read_text(encoding="utf-8"))["cuts"]; out = []
    for c, (mark, area, move) in zip(job, looks):
        size = dict.fromkeys(("wide", "medium", "close"), area)
        out.append(dict(id=c["id"], c0=round(c["c0"] * 30) + move, c1=round(c["c1"] * 30) + move, landmarks=mark, area=size, opposite=False, eyes=False, hands=False, speed_step=0.0,
                        moved=[move, move], soft=dict(n=5, landmarks=mark, area=size, eyes=False)))
    p.write_text(json.dumps({"cuts": out}), encoding="utf-8")


frames = lambda cuts: [[round(a * 30), round(b * 30)] for a, b in cuts]


def test_with_no_new_option_the_cuts_are_as_before(tmp_path):
    p, out = plan(make(tmp_path))
    assert frames(p["cuts"]) == frames(AS_BEFORE) and p["pauses"] == "tidy"
    assert all(abs(v * 30 - round(v * 30)) < .02 for c in p["cuts"] for v in c)            # every edge on a frame
    # the pictures could not be read: another size of shot at every cut, as before, and it is said
    after = [s for s in p["shots"] if s.get("join_look")]
    assert [s["join_look"] for s in after] == ["punch"] * 3 and all("could not be compared" in s["join_why"] for s in after)
    assert all(a["size"] != b["size"] for a, b in zip(p["shots"], p["shots"][1:])) and not any(s.get("join") for s in p["shots"])
    assert sum(n["code"] == "jump" for n in p["not_measured"]) == 3


def test_the_pauses_control(tmp_path):
    root = make(tmp_path)
    assert plan(root, "--pauses", "keep")[0]["cuts"] == [] == plan(root, "--no-tighten")[0]["cuts"]
    more = plan(root, "--pauses", "tighter")[0]["cuts"]
    assert len(more) == 3 and all(m[1] - m[0] > c[1] - c[0] for m, c in zip(more, AS_BEFORE))
    for (a, b), c in zip(((11, 12.8), (24, 26), (48, 50)), more): assert (c[0] - a) + (b - c[1]) >= .29


def test_the_frames_decide_what_the_picture_does(tmp_path):
    root = make(tmp_path); plan(root, "--max", "40")
    measures(root, [(.01, .01, 2), (.03, .02, 0), (.09, .2, 0)])
    p, _ = plan(root, "--max", "40"); by = {s["join_look"]: s for s in p["shots"] if "join_look" in s}
    i = p["shots"].index(by["cut"]); j = p["shots"].index(by["dissolve"])
    assert set(by) == {"cut", "dissolve", "punch"} and frames(p["cuts"])[0] == [v + 2 for v in frames(AS_BEFORE)[0]]
    assert "join" not in by["cut"] and by["cut"]["size"] == p["shots"][i - 1]["size"] and by["cut"]["face"] == p["shots"][i - 1]["face"]
    assert by["dissolve"]["join"] is True and by["dissolve"]["soft"] == 5 and by["dissolve"]["size"] == p["shots"][j - 1]["size"]
    k = p["shots"].index(by["punch"]); assert by["punch"]["size"] != p["shots"][k - 1]["size"] and by["punch"]["join_measure"]["landmarks"] == .09
    assert p["shots"][i]["t0"] == p["cuts"][0][1] and p["shots"][i - 1]["t1"] == p["cuts"][0][0]


def test_a_shot_does_not_run_on_for_ever_and_the_last_one_is_wide(tmp_path):
    root = make(tmp_path); plan(root); measures(root, [(.01, .01, 0)] * 3)
    s = [s for s in plan(root)[0]["shots"] if "join_look" in s]
    assert s[0]["join_look"] == "cut" and s[1]["join_look"] == "punch" and "would run over 30 s" in s[1]["join_why"]
    assert plan(root)[0]["shots"][-1]["size"] == "wide"


def test_one_size_only_and_no_match_is_said_to_be_left(tmp_path):
    root = make(tmp_path); plan(root, "--max-size", "wide"); measures(root, [(.01, .01, 0), (.03, .02, 0), (.09, .2, 0)])
    p, out = plan(root, "--max-size", "wide")
    assert [s.get("join_look") for s in p["shots"]] == [None, "cut", "dissolve", "left"] and "stays to be seen" in out
    assert {s["size"] for s in p["shots"]} == {"wide"} and [bool(s.get("join")) for s in p["shots"]] == [False, False, True, False]


def test_a_join_that_was_asked_for_dissolves_or_is_refused(tmp_path):
    root = make(tmp_path); plan(root); measures(root, [(.01, .01, 0), (.09, .2, 0), (.01, .01, 0)])
    p, out = plan(root, "--join", "11.3,24.3"); s = [s for s in p["shots"] if "join_look" in s]
    assert s[0]["join"] and s[0]["soft"] == 5 and "join" not in s[1] and s[1]["join_refused"] == .2 and "not carried" in out


def test_quiet_speech_in_a_pause_is_never_cut(tmp_path):
    p, out = plan(make(tmp_path, voice=[TALK[0], (12.0, 24.0), *TALK[2:]]))
    assert "very quiet" not in out and frames(p["cuts"])[0][1] <= 12.44 * 30                        # the room alone: nothing to lose
    work = tmp_path / "my edit/_build/t"; import wave
    with wave.open(str(work / "audio16k.wav")) as w: x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32768
    x[int(11.7 * SR):int(12.3 * SR)] *= 2.2; write(work / "audio16k.wav", x)                        # a few words under the line
    (work / "voice.json").write_text(json.dumps({"spans": [TALK[0], (11.7, 12.3), *TALK[1:]], "by": "silero"}))
    p, out = plan(tmp_path)
    assert "very quiet speech" in out and not any(a < 12.3 and b > 11.7 for a, b in p["cuts"]), p["cuts"]


def test_no_cut_beside_a_word_whose_place_is_a_guess(tmp_path):
    root = make(tmp_path); f = root / "my edit/_build/t/words.json"; d = json.loads(f.read_text())
    n = next(i for i, w in enumerate(d["words"]) if w["t0"] > 11.5); d["words"].insert(n, {"w": "lost", "t0": 11.6, "t1": 11.9, "from": "script", "sure": 0.0, "cut_ok": False})
    f.write_text(json.dumps(d)); p, _ = plan(root)
    assert frames(p["cuts"]) == frames(AS_BEFORE)[1:] and len(p["left_alone"]) == 1 and "lost" in p["left_alone"][0][2]
    assert "lost" in (root / "my edit/t_notes.txt").read_text(encoding="utf-8")


def test_an_asked_cut_moves_to_the_edge_of_a_measured_word_and_no_further(tmp_path):
    root = make(tmp_path); f = root / "my edit/_build/t/words.json"; d = json.loads(f.read_text())
    for w in d["words"]: w.update({"from": "aligned", "sure": .9, "cut_ok": True})
    f.write_text(json.dumps(d)); p, _ = plan(root, "--pauses", "keep", "--cut", "5.03-7.2")
    assert frames(p["cuts"]) == [[150, 216]]                                                        # 5.0 is a word's start; 7.2 is deep in one: as asked


def test_a_plan_changed_by_hand_before_there_was_a_choice_is_kept(tmp_path):
    root = make(tmp_path); plan(root); f = root / "my edit/t_edit.json"; stamp = root / "my edit/_build/t/plan_written.json"
    old = json.loads(json.loads(stamp.read_text())["asked"]); assert len(old) == 18 and old[12] is False   # the form older versions wrote
    f.write_text(f.read_text(encoding="utf-8").replace('"medium"', '"close"'), encoding="utf-8")
    p, out = plan(root); assert "keeping the plan you changed by hand" in out
    p, out = plan(root, "--pauses", "tighter"); assert "other options were given" in out and list((root / "my edit").glob("*by_hand*"))


def test_a_review_choice_reaches_the_plan_with_its_length():
    from studio.jobs import review_picture as rp
    part = dict(kind="take", size="wide", scale=1.5, cx=640, cy=360, W=1280, H=720)
    shots = [dict(t0=1, t1=3, size="wide", face=[640, 288, 216]), dict(t0=4, t1=10, size="wide", face=[640, 288, 216], join_look="left")]
    line = dict(fps=59.94, frame=[1920, 1080], soft=[], parts=[dict(part, rec=0, n=120, **{"in": 60}), dict(part, rec=120, n=360, **{"in": 240})],
                segs=[["take", 1.001, 3.003, None, None, 0], ["take", 4.004, 10, None, None, 2.002]])
    p = dict(picture=[0, 0, 1280, 720], shots=shots); options = rp.alternatives(p, line, 2.0)
    assert [o.proposed.dissolve for o in options] == [10, 0]
    options[0].apply(p); s = shots[1]; assert (s["join"], s["soft"], s["join_look"]) == (True, 10, "dissolve")
    line["soft"] = [dict(rec=120, n=10, **{"in": 180})]; back = rp.alternatives(p, line, 2.0)
    options[0].verify(line); back[0].apply(p); assert "join" not in s and "soft" not in s and s["join_look"] == "cut"


def test_a_file_at_another_rate_shown_by_its_time_is_in_step():
    from true_timing import picture_drift
    S = {"fps": 30, "parts": [{"kind": "pick", "rec": 0, "n": 150, "in": 50, "src_fps": 25}], "segs": [["pick", 2.0, 7.0, 0, None, 0.0]]}
    pick = [{"fps": 25, "picture_late": 0.0}]
    assert picture_drift(S, 30, 30, pickups=pick)[0] > 0.9                         # an older video: one frame for each frame, a second ahead
    assert abs(picture_drift(dict(S, version=2), 30, 30, pickups=pick)[0]) < 0.001
    late = dict(S, version=2, parts=[dict(S["parts"][0], **{"in": 60})])
    assert abs(picture_drift(late, 30, 30, pickups=pick)[0] - 0.4) < 0.001         # one placed wrong is still found


def test_no_face_is_said_and_no_other_size_is_claimed(tmp_path):
    root = make(tmp_path); (root / "my edit/_build/t/face.json").write_text("[]"); p, _ = plan(root)
    after = [s for s in p["shots"] if s.get("join_look")]
    assert len(after) == 3 and all(s["size"] == "wide" for s in p["shots"]) and {s["join_look"] for s in after} == {"left"}
    assert [n["code"] for n in p["not_measured"]] == ["jump"] * 3 and "no face" in p["not_measured"][0]["why"]


def test_a_take_without_speech_is_refused_in_plain_words(tmp_path):
    root = make(tmp_path, words=[])
    env = dict(os.environ, STUDIO_ENGINE_PYTHON=sys.executable, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, str(ENGINE / "plan_edit.py"), "--take", str(root / "takes/t.mp4"), "--out", str(root / "my edit"), "--no-sync"], capture_output=True, text=True, env=env, timeout=100, **QUIET)
    assert r.returncode and "no speech was found" in r.stderr and "Traceback" not in r.stderr


def test_a_cut_does_not_slide_up_to_a_word_whose_edge_is_not_certain(tmp_path):
    root = make(tmp_path); f = root / "my edit/_build/t/words.json"; d = json.loads(f.read_text())
    last = [w for w in d["words"] if w["t0"] < 11][-1]; last.update({"t1": 11.1, "from": "aligned", "sure": .6, "cut_ok": False}); f.write_text(json.dumps(d)); plan(root)
    job = json.loads((f.parent / "jump_job.json").read_text())["cuts"]
    assert job[0]["room0"][0] >= 11.25 - 1e-6 and abs(job[0]["room0"][1] - job[0]["c0"] - .2) < 1e-6          # towards the word it stops, away from it not
    assert all(abs(c["c0"] - c["room0"][0] - .2) < .002 for c in job[1:])


def test_a_second_camera_whose_clock_runs_apart_is_compared_at_its_own_moment(tmp_path):
    import shutil, wave
    root = make(tmp_path); work = root / "my edit/_build/t"; (root / "takes/cam2").mkdir()
    with wave.open(str(work / "audio16k.wav")) as w: x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32768
    x = np.convolve(np.concatenate([x, x * .9, x * .8, x * .7]), np.ones(20) / 20, "same"); write(work / "audio16k.wav", x)
    shutil.copytree(work, work / "cam2"); at = np.arange(int(len(x) / 1.0003)) * 1.0003; write(work / "cam2/audio16k.wav", np.interp(at, np.arange(len(x)), x))     # 18 ms a minute
    c2 = root / "takes/cam2/t.mp4"; c2.write_bytes(b"not a real video"); os.utime(c2, (1e9, 1e9)); c2.with_suffix(".json").write_text(json.dumps({"spans": [[37.4, 61]]}))
    p, _ = plan(root, "--cut", "48.3-49.6"); [c] = [c for c in json.loads((work / "jump_job.json").read_text())["cuts"] if "shift" in c]
    assert p["cam2"]["drift_measured"] and p["cam2"]["drift"] > .03
    near = np.interp(c["c0"], *zip(*p["cam2"]["lag_map"])); assert abs(-c["shift"] - near) < .0011 and abs(p["cam2"]["lag"] - near) > .002


def test_an_old_lip_reading_is_not_used_untested(tmp_path):
    root = make(tmp_path); work = root / "my edit/_build/t"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", STUDIO_ENGINE_PYTHON=sys.executable, TELEPROMPTER_BLENDER=sys.executable, PYTHONIOENCODING="cp1252")     # a "Blender" that can only fail
    def go(r):
        (work / "sync.json").write_text(json.dumps(r)); (root / "my edit/t_edit.json").unlink(missing_ok=True)
        return subprocess.run([sys.executable, str(ENGINE / "plan_edit.py"), "--take", str(root / "takes/t.mp4"), "--out", str(root / "my edit")], capture_output=True, text=True, env=env, timeout=100, **QUIET)
    saved = lambda: json.loads((root / "my edit/t_edit.json").read_text(encoding="utf-8"))
    old = {"late": .413, "words": 24, "depth": 2.51}; r = go(old); assert r.returncode and "step failed" in r.stderr, r.stdout          # it is measured again
    r = go(dict(old, chance=.001, holds=.95, reading=.413)); assert r.returncode == 0, r.stderr
    assert saved()["picture_late"] == .413 and saved()["picture_late_measured"]
    r = go(dict(old, late=None, chance=.2, holds=.4, reading=.413)); assert r.returncode == 0, r.stderr
    assert saved()["picture_late"] == 0 and not saved()["picture_late_measured"] and saved()["not_measured"][0]["code"] == "lip_sync"
