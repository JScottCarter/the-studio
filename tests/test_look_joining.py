"""Picture styles without Blender, from the job to the graded file. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest

from studio.core import paths
from studio.jobs import analysis_cache, api, fit_style, grade_timing, looks, procs, studio_edit, styles
from studio.jobs.adapters import make_video, replay
from studio.look import dark, grade as g, matte, parts
from studio.setup import packs
from test_fix_path import sha, world  # noqa: F401  (the stand-ins for the engine's steps)

ROOT = Path(__file__).resolve().parents[1]
FF = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FF or not shutil.which("ffprobe"), reason="local FFmpeg and ffprobe required")
NO_CHANGE = {"Sharpening": 0}
GRAY = "color=0x787878:s=96x64:r=30"


def make(path, source, *options, seconds=2):
    subprocess.run([FF, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-f", "lavfi", "-i", "sine=duration=9",
                    "-t", str(seconds), "-pix_fmt", "yuv420p", *options, str(path)], check=True, timeout=30)
    return path


def frames(path):
    """Every picture as FFmpeg shows it, upright."""
    w, h, *_ = g.facts(path, shutil.which("ffprobe"))
    raw = subprocess.check_output([FF, "-v", "error", "-i", str(path), "-vf", "scale=in_color_matrix=bt709:flags=accurate_rnd+full_chroma_int",
                                   "-f", "rawvideo", "-pix_fmt", "bgr24", "-"])
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)


def graded(take, folder, look=NO_CHANGE, **how):
    out = folder / "graded.mp4"
    said = []
    count = g.grade(take, look, out, say=said.append, **how)
    shown = frames(out)
    assert len(shown) == count and not list(folder.glob("*_part*"))
    return shown, said


# ---- the graded file
@needs_ffmpeg
def test_only_the_stretch_is_changed_and_the_length_stays(tmp_path):
    take = make(tmp_path / "Größe take.mp4", "testsrc2=s=192x108:r=30000/1001", "-crf", "10", "-vf", "scale=out_color_matrix=bt709", "-colorspace", "bt709")
    clock = grade_timing.timeline(take, 29.97)
    before = frames(take).astype(int)
    shown, said = graded(take, tmp_path, dict(NO_CHANGE, Exposure=1), only="0.5-1")
    off = np.abs(shown.astype(int) - before).mean((1, 2, 3))
    changed = np.flatnonzero(off > 8) + 1
    first, last = int(.5 * 30000 / 1001), int(1 * 30000 / 1001) + 2                # grade_take.py's own rule
    assert (changed[0], changed[-1], len(changed)) == (first, last, last - first + 1) and np.delete(off, changed - 1).max() < 6     # saving it again alone gives 4.5 with FFmpeg 9.1
    grade_timing.verify(tmp_path / "graded.mp4", clock)
    assert said[-2] == "GRADE %d / %d" % (clock[1], clock[1])


@needs_ffmpeg
def test_gain_comes_before_the_look_and_is_put_on_light(tmp_path):
    shown, _ = graded(make(tmp_path / "t.mp4", GRAY, seconds=.5), tmp_path, gain=[2, 1, 1])
    from studio.look import spec
    want = 255 * spec.grade(np.array([[0x78 / 255] * 3]), spec.clean(NO_CHANGE), gain=[2, 1, 1])[0]
    assert np.abs(shown[5].mean((0, 1))[::-1] - want).max() < 2.5


@needs_ffmpeg
@pytest.mark.parametrize("height, options", [
    (64, ["-vf", "scale=out_color_matrix=bt601", "-colorspace", "smpte170m"]), (64, ["-vf", "scale=out_color_matrix=bt601"]),
    (720, ["-vf", "scale=out_color_matrix=bt709"]), (64, ["-vf", "scale=out_color_matrix=bt709", "-colorspace", "bt709"]),
    (64, ["-vf", "scale=out_color_matrix=bt709:out_range=pc", "-colorspace", "bt709", "-color_range", "pc"])])
def test_colors_are_read_the_way_they_were_stored(tmp_path, height, options):
    take = make(tmp_path / "t.mp4", "color=0xC04020:s=%dx%d:r=30" % (height * 3 // 2, height), *options, seconds=.2)
    shown, _ = graded(take, tmp_path)
    assert np.abs(shown[2].mean((0, 1))[::-1] - (0xC0, 0x40, 0x20)).max() < 2.5


@needs_ffmpeg
def test_the_brightness_stays(tmp_path):
    """FFmpeg's quick way of turning colors around loses two levels."""
    take = make(tmp_path / "t.mp4", "testsrc2=s=1280x720:r=30", "-vf", "scale=out_color_matrix=bt709", "-crf", "8", seconds=.2)
    shown, _ = graded(take, tmp_path)
    assert abs(shown[2].mean() - frames(take)[2].mean()) < .4


@needs_ffmpeg
def test_a_phone_s_turned_picture_and_an_odd_size(tmp_path):
    flat = make(tmp_path / "flat.mp4", "color=black:s=96x64:r=30", "-vf", "drawbox=0:0:48:32:white:t=fill", seconds=.3)
    turned = tmp_path / "turned.mp4"
    subprocess.run([FF, "-v", "error", "-display_rotation", "90", "-i", str(flat), "-c", "copy", str(turned)], check=True)
    shown, _ = graded(turned, tmp_path)
    assert shown.shape[1:3] == (96, 64) and np.abs(shown[3].astype(int) - frames(turned)[3]).mean() < 3
    odd = tmp_path / "odd.mkv"
    make(odd, "color=0x787878:s=97x65:r=30", "-pix_fmt", "yuv444p", seconds=.3)          # .mkv: it does not say how long its picture is
    shown, _ = graded(odd, tmp_path)
    assert shown.shape == (9, 64, 96, 3)


@needs_ffmpeg
def test_an_uneven_camera_keeps_its_timing(tmp_path):
    take = tmp_path / "t.mp4"
    subprocess.run([FF, "-v", "error", "-f", "lavfi", "-i", "color=black:s=96x64:r=1000/33", "-vf",
                    "drawbox=c=white:t=fill:enable='eq(n,31)',settb=1/16000,setpts=512*N+256*floor(N/12)", "-fps_mode", "passthrough",
                    "-enc_time_base:v", "1/16000", "-frames:v", "60", "-c:v", "libx264", str(take)], check=True)
    shown, _ = graded(take, tmp_path, rate="30")
    assert np.flatnonzero(shown.mean((1, 2, 3)) > 200).tolist() == [31]               # the flash at 1.02 s, as grade_timing's own test has it
    grade_timing.verify(tmp_path / "graded.mp4", grade_timing.timeline(take, 30))


@needs_ffmpeg
def test_a_picture_that_comes_twice_is_drawn_once(tmp_path, monkeypatch):
    """A camera that says 60 a second and gives 30, or an edit at twice the recording's rate."""
    take = make(tmp_path / "take.mp4", "testsrc2=s=320x180:r=15", seconds=2)
    drawn, draw = [], g.Chain.draw
    monkeypatch.setattr(g.Chain, "draw", lambda self, k, seen: drawn.append(k) or draw(self, k, seen))
    out, _ = graded(take, tmp_path, {"Exposure": .5, "Noise Reduction": 25}, rate="30")
    assert len(out) == 60 and len(drawn) == 30
    drawn.clear()
    out, _ = graded(take, tmp_path, {"Exposure": .5}, rate="30", only="1.0-1.5")
    assert len(out) == 60 and len(drawn) == 10                  # a stretch starts anew, also in the middle of a pair


@needs_ffmpeg
def test_a_frame_too_few_is_made_up_for_and_half_a_recording_is_not(tmp_path, monkeypatch):
    take = make(tmp_path / "t.mp4", "testsrc2=s=96x64:r=30", seconds=1)
    monkeypatch.setattr(grade_timing, "timeline", lambda *a: (30, 31))
    assert len(graded(take, tmp_path)[0]) == 31
    monkeypatch.setattr(grade_timing, "timeline", lambda *a: (30, 90))
    with pytest.raises(g.Problem, match=r"stops after 1.0 of 3.0 seconds"): graded(take, tmp_path)


@needs_ffmpeg
def test_the_room_is_measured_in_the_file_s_own_frames(tmp_path, monkeypatch):
    from studio.look import room
    take = make(tmp_path / "t.mp4", "testsrc2=s=96x64:r=60", seconds=1)
    asked = []

    class Room:
        def __init__(self, keys): self.keys = keys
    monkeypatch.setattr(room, "Room", Room)
    monkeypatch.setattr(room, "measure", lambda take, spans, person, start, stop=None, say=print: asked.append(spans) or Room([(1, "a"), (31, "b")]), raising=False)
    own, rate = g.Fraction(60), g.Fraction(30)
    assert [k for k, _ in g._measure_room(take, [(4, 16)], rate, own, "person", "py", print).keys] == [1, 16] and asked == [[(7, 31)]]
    assert [k for k, _ in g._measure_room(take, None, own, own, "person", "py", print).keys] == [1, 31] and asked[1] is None
    assert g._measure_room(take, None, own, own, "person", None, print) is None


@needs_ffmpeg
def test_a_fault_in_any_step_ends_everything_at_once(tmp_path):
    take = make(tmp_path / "t.mp4", "testsrc2=s=640x360:r=30", seconds=4)
    before = threading.active_count()

    def broken(k, image):
        if k == 40: raise ValueError("the face step broke")

    class Lost:
        def reset(self): pass
        def __call__(self, image): raise RuntimeError("out of memory")

    blur = {"Background Blur": 50}
    for error, how in (((ValueError, "face step"), dict(face=broken)), ((parts.PersonLost, "memory"), dict(matte=parts._Person(Lost()), look=blur)),
                       ((g.Problem, "could not be written"), dict(encoder=["-c:v", "no_such_encoder"]))):
        began = time.monotonic()
        with pytest.raises(error[0], match=error[1]): graded(take, tmp_path, **how)
        assert time.monotonic() - began < 8 and not list(tmp_path.glob("*graded*"))
    time.sleep(.3)
    assert threading.active_count() <= before


def test_a_full_disk_is_named(monkeypatch, tmp_path):
    words = lambda *lines: SimpleNamespace(words=list(lines))
    assert "disk is full" in g._why(words("Error writing trailer: No space left on device"), tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda f: SimpleNamespace(free=1000))
    assert "disk is full" in g._why(words("Invalid argument"), tmp_path)                 # what Windows' FFmpeg may say
    monkeypatch.setattr(shutil, "disk_usage", lambda f: SimpleNamespace(free=1 << 40))
    assert "could not be written" in g._why(words("Invalid argument"), tmp_path)


def command(take, look, out, *more):
    return [sys.executable, "-I", "-X", "utf8", "-u", str(ROOT / "studio/look/grade.py"), "--take", str(take), "--look", str(look), "--out", str(out), *more]


@needs_ffmpeg
def test_as_a_program_it_ends_in_one_sentence(tmp_path):
    look = tmp_path / "look.json"
    look.write_text('{"Background Blur": 50}')
    (tmp_path / "bad.mp4").write_bytes(b"no video")
    got = subprocess.run(command(tmp_path / "bad.mp4", look, tmp_path), capture_output=True, encoding="utf-8")
    assert got.returncode == 1 and got.stdout.splitlines()[-1] == "GRADE The recording bad.mp4 has no picture that can be read."
    # a damaged network: the video is made without blur, and that is said
    (tmp_path / "net.onnx").write_bytes(b"x")
    take = make(tmp_path / "日本 take.mp4", GRAY, seconds=.2)
    got = subprocess.run(command(take, look, tmp_path, "--matte", str(tmp_path / "net.onnx")), capture_output=True, encoding="utf-8")
    assert got.returncode == 0 and "GRADE " + g.NO_BLUR in got.stdout.splitlines() and (tmp_path / "日本 take_graded.mp4").is_file()


@needs_ffmpeg
def test_stopping_the_job_ends_its_ffmpegs(tmp_path):
    take = make(tmp_path / "t.mp4", "testsrc2=s=1280x720:r=30", "-preset", "ultrafast", seconds=9)
    look = tmp_path / "look.json"
    look.write_text("{}")
    tree = procs.Tree(command(take, look, tmp_path), env=dict(os.environ))
    try:
        assert tree.stdout.readline().startswith(b"GRADE 100 / 270")
        children = procs.descendants(tree.pid)
        assert len(children) >= 2 and tree.kill()          # the two FFmpegs; Windows counts its own helpers too
        running = lambda pid: procs.alive(pid) and not (os.path.isdir("/proc") and (not os.path.exists(f"/proc/{pid}") or ") Z " in Path(f"/proc/{pid}/stat").read_text()))
        until = time.monotonic() + 5                       # Windows ends a program a moment after it is told to
        while any(running(c) for c in children) and time.monotonic() < until: time.sleep(.05)
        assert not any(running(c) for c in children) and not (tmp_path / "t_graded.mp4").exists()
    finally:
        tree.close()


def test_the_face_step_uses_the_track_of_that_recording(tmp_path, capsys):
    file = tmp_path / "face.json"
    file.write_text(json.dumps([dict(f=1, x=100, y=50, w=100, h=120), dict(f=16, x=100, y=50, w=100, h=120)]))
    image = np.random.default_rng(1).integers(90, 130, (270, 480, 3), np.uint8)
    changed = image.copy()
    g.face_change(file, 30.0, 480, 0, False, True)(8, changed)
    rows = np.flatnonzero((changed != image).any((1, 2)))
    assert len(rows) and rows.min() >= 25 and rows.max() < 85                       # the track is for a picture 960 wide
    assert g.face_change(file, 30.0, 480, 0, False, False) is None
    file.write_text("[]")
    assert g.face_change(file, 30.0, 480, 20, False, False) is None and "note: The face was not adjusted" in capsys.readouterr().out


# ---- make_edit.py with the Studio's own grade
def whole_plan(world):
    """A plan with a second camera at 25 frames a second and a pickup."""
    first = world.do_plan_edit
    cam2, pick = world.root / "takes/cam2/Talk_take_01.mp4", world.root / "takes/pick.mp4"
    cam2.parent.mkdir()
    for f in (cam2, pick): f.write_bytes(b"video")

    def plan(cmd):
        said = first(cmd)
        file = world.out / "Talk_take_01_edit.json"
        data = json.loads(file.read_text())
        data["shots"].append(dict(t0=10, t1=20, size="wide", face=[1, 2, 3], cam=2))
        data.update(cam2=dict(file=str(cam2), lag=1.0, fps=25.0, gain=[1.1, 1, .9], sat=.7),
                    pickups=[dict(file=str(pick), p0=2, p1=4, t0=5, t1=7, fps=29.97003, match=dict(color_linear=[1.2, 1, 1]))])
        file.write_text(json.dumps(data))
        work = world.out / "_build" / world.take.stem
        (work / "pick_pick").mkdir(exist_ok=True)
        (work / "cam2").mkdir(exist_ok=True)
        for folder in (work, work / "cam2", work / "pick_pick"): (folder / "face.json").write_text('[{"f": 1}]')
        (work / "plan_written.json").write_text(json.dumps(dict(sha=sha(file), asked=[])))
        return said
    world.do_plan_edit = plan
    (world.engine / "looks/plain.json").write_text('{"Background Blur": 40}')


def test_the_three_grades_go_to_the_studio_and_nothing_measures_depth(world, monkeypatch):
    whole_plan(world)
    monkeypatch.setattr(grade_timing, "timeline", lambda take, rate: (30, 1800))
    monkeypatch.setattr(grade_timing, "verify", lambda path, clock: None)

    def do_grade(cmd):
        (Path(world.after(cmd, "--out")) / (Path(world.after(cmd, "--take")).stem + "_graded.mp4")).write_text("graded")
    world.do_grade = do_grade
    hooks = studio_edit.LookHooks("engine-python", portrait=(20, False, True), matte="net.onnx")
    world.run("--look", "plain", hooks=hooks)
    main, second, pickup = (cmd for name, cmd in world.commands if name == "grade.py")
    assert not {"grade_take.py", "depth_take.py", "focus_track.py"} & set(world.names())
    for cmd in (main, second, pickup):
        assert cmd[:2] == [sys.executable, "-I"] and "--depth" not in cmd and "--focus" not in cmd and world.after(cmd, "--matte") == "net.onnx"
        assert vars(g.options(cmd[cmd.index("--take"):]))["take"]                    # every option is one that grade.py has
    assert [world.after(c, "--rate") for c in (main, second, pickup)] == ["30", "25", "30000/1001"]
    assert "--no-blur" not in second and world.after(second, "--gain") == "1.1,1,0.9" and world.after(second, "--sat") == "0.7"
    assert world.after(second, "--face") == str(world.out / "_build" / world.take.stem / "cam2" / "face.json")       # the whole look, as the main camera has it
    assert world.after(second, "--beauty") == "20" and "--fill" in second
    assert world.after(pickup, "--gain") == "1.2,1,1" and "pick_pick" in world.after(pickup, "--face") and "--fill" in pickup and "--glamour" not in pickup
    assert world.after(main, "--beauty") == "20" and world.after(main, "--only") and "--no-blur" not in main
    stamps = [json.loads(p.read_text()) for p in world.out.glob("*_graded_*.json")]
    assert len(stamps) == 3 and all(s["look_version"] == 2 and s["studio_matte"] == "net.onnx" for s in stamps)
    world.commands.clear()
    world.run("--look", "plain", hooks=hooks)
    assert "grade.py" not in world.names()                                          # used again
    world.run("--look", "plain", hooks=studio_edit.LookHooks("engine-python", portrait=(20, False, True)))
    assert world.names().count("grade.py") == 3                                     # the network is gone: not the blurred ones


def test_a_picture_graded_by_blender_is_never_taken_for_a_new_one(world, monkeypatch):
    monkeypatch.setattr(grade_timing, "timeline", lambda take, rate: (30, 1800))
    monkeypatch.setattr(grade_timing, "verify", lambda path, clock: None)
    world.do_grade = world.do_grade_take
    world.run("--look", "plain")
    cmd = next(cmd for name, cmd in world.commands if name == "grade_take.py")
    assert cmd[1:7] == ["-b", "--factory-startup", "--python-exit-code", "1", "-P", str(world.engine / "grade_take.py")] and cmd[7:9] == ["--", "--take"] and "--depth" in cmd
    world.run("--look", "plain", hooks=studio_edit.LookHooks("p"))
    assert world.names().count("grade.py") == 1
    world.run("--look", "plain")
    assert world.names().count("grade_take.py") == 2


# ---- the job
def play(folder, passes, tools=None, settings=None, **params):
    take = folder / "takes/a_take_01.mp4"
    take.parent.mkdir(exist_ok=True)
    take.write_bytes(b"take")

    class Io(replay.ReplayIO):
        def engine(self, argv, on_line, stdin=False, limit=None):
            code = super().engine(argv, on_line, stdin, limit)
            if fit_style.__file__ in argv and settings is not None: Path(argv[argv.index(fit_style.__file__) + 3]).write_text(json.dumps(settings))
            return code
    io = Io(passes)
    job = dict(id="j", kind="make_video", project=str(folder), tools=dict(python="python", engines="E", depth="D", **(tools or {})),
               params=dict(dict(take="takes/a_take_01.mp4", out="edit_v001", shapes=["16x9"], look="style:dramatic", source="teleprompter", beauty=20, look_version=2), **params))
    adapter = replay.make(job, io)
    adapter.run()
    return adapter, io


VIDEO = (["EVALUATE good sound", "PLAN 1 shots, 60 s", "GRADE applying the look 'Dramatic' to the 60 s of the take the edit uses (about 2 min)...",
          "DEPTH 4 / 11", "DEPTH the room is known, from 3 pictures", "GRADE 100 / 1800", "GRADE 200 / 1800", "EDIT 16x9...", "EDIT wrote video_16x9.mp4 1 MB"], 0)


def test_a_new_version_draws_its_style_itself(tmp_path):
    adapter, io = play(tmp_path, [(["LOOK exposure set from the face"], 0), VIDEO], dict(matte="net.onnx", blender="B"), {"Background Blur": 40}, reflection=False)
    fit, edit = io.commands
    assert fit[fit.index("--matte") + 1] == "net.onnx" and "style:dramatic" in fit
    file = tmp_path / "edit_v001/_build/a_take_01/look/Dramatic.json"
    assert edit[edit.index("--look") + 1] == str(file) and edit[edit.index("--studio-look") + 1] == "net.onnx"
    assert edit[-7:] == ["--cam2-tweak=", "--studio-look", "net.onnx", "--studio-fill", "--studio-portrait", "20", "0"]
    assert "STUDIO_STYLE_DEVICE" not in io.env and adapter.outcome == "done" and not adapter.warnings
    # studio_edit.py itself, in front of a stand-in for make_edit.py: it takes every option of its own, and hands on the rest
    stand_in = tmp_path / "stand_in.py"; stand_in.write_text("import sys; print(type(HOOKS).__name__, *sys.argv[1:], sep=chr(10))")
    at = next(i for i, x in enumerate(edit) if str(x).endswith("studio_edit.py"))
    came = subprocess.run([*map(str, edit[:at + 2]), str(stand_in), *map(str, edit[at + 3:])], capture_output=True, text=True, check=True).stdout.splitlines()
    assert came[0] == "LookHooks" and "--cam2-tweak=" in came and not any(x.startswith("--studio-") for x in came)
    said = [line for line in io.out if line.startswith(("STEP", "SUB", "NOTE"))]
    assert "SUB 200/1800 Picture style on 200 of 1,800 frames" in said and any("Applying the picture style" in s for s in said)
    assert "SUB 4/11 Looking at the room behind you" in said
    assert not any("epth" in s or "Blender" in s or "stays sharp" in s for s in said)


def test_without_the_network_there_is_one_plain_note(tmp_path):
    noted = lambda io: sum(line.startswith("NOTE") and "stays sharp" in line for line in io.out)
    adapter, io = play(tmp_path, [([], 0), VIDEO], settings={"Background Blur": 40})
    assert noted(io) == 1 and io.commands[1][io.commands[1].index("--studio-look") + 1] == "none" and adapter.outcome == "done"
    assert noted(play(tmp_path, [([], 0), VIDEO], settings={"Background Blur": 0})[1]) == 0
    # sliders the person set themselves: nothing is fitted
    adapter, io = play(tmp_path, [VIDEO], look="style:glamour", look_settings={"Background Blur": 10})
    file = Path(io.commands[0][io.commands[0].index("--look") + 1])
    assert noted(io) == 1 and file.name == "Glamour.json" and json.loads(file.read_text()) == {"Background Blur": 10} and io.commands[0][-1] == "1"
    lines, code = VIDEO
    adapter, io = play(tmp_path, [([], 0), (["GRADE " + g.NO_BLUR] * 2 + lines, code)], dict(matte="m"), settings={"Background Blur": 40})
    assert noted(io) == 1 and len(adapter.warnings) == 1


def test_a_style_that_cannot_be_read_says_so(tmp_path):
    adapter, io = play(tmp_path, [(["LOOK failed: There is no saved look called Mine."], 1)], look="saved:Mine")
    assert io.out[-1] == "FAILED There is no saved look called Mine." and len(io.commands) == 1
    mine = tmp_path / "looks/Mine.json"
    mine.parent.mkdir()
    mine.write_text('{"Contrast": 5}')
    adapter, io = play(tmp_path, [VIDEO], look="looks/Mine.json")
    assert io.commands[0][io.commands[0].index("--look") + 1] == str(mine) and adapter.outcome == "done"


def test_a_fit_that_hangs_or_crashes_does_not_cost_the_video(tmp_path):
    adapter, io = play(tmp_path, [([], 1), VIDEO])
    used = json.loads((tmp_path / "edit_v001/_build/a_take_01/look/Dramatic.json").read_text())
    assert used == styles.recipe(fit_style.PLAIN, "Dramatic", look_version=2) and adapter.outcome == "done"
    assert sum("used as it is" in line for line in io.out if line.startswith("NOTE")) == 1
    for style in ("cinematic", "even"): assert play(tmp_path, [([], 1), VIDEO], look="style:" + style)[0].outcome == "done"
    assert play(tmp_path, [([], 1)], look="style:gone")[1].out[-1].startswith("FAILED The picture style could not be read")
    (tmp_path / "looks").mkdir(); (tmp_path / "looks/Mine.json").write_text("{")
    _, io = play(tmp_path, [], look="looks/Mine.json")
    assert io.out[-1].startswith("FAILED The picture style could not be read")


def test_a_look_made_of_a_style_keeps_its_light_on_the_face(tmp_path):
    from studio.look import looks as own
    for light, options in (("glamour", ["--studio-portrait", "20", "1"]), ("dramatic", ["--studio-fill", "--studio-portrait", "20", "0"]), ("", ["none", "--studio-portrait", "20", "0"])):
        own.save("Mine", {"Contrast": 5}, light)
        _, io = play(tmp_path, [VIDEO], look="saved:Mine", look_settings={"Contrast": 5})
        assert io.commands[0][-len(options):] == options


def test_the_light_named_in_the_job_goes_first_and_a_look_s_name_harms_no_file(tmp_path):
    work = tmp_path / "edit_v001/_build/a_take_01"; work.mkdir(parents=True)
    (work / "face.json").write_text("[]")
    _, io = play(tmp_path, [VIDEO], look="saved:face", look_settings={"Contrast": 5}, look_light="glamour")     # not there any more
    assert io.commands[0][-2:] == ["20", "1"] and (work / "face.json").read_text() == "[]"
    _, io = play(tmp_path, [VIDEO], look="style:glamour", look_settings={"Contrast": 5}, look_light="")
    assert io.commands[0][-2:] == ["20", "0"]


def test_the_reason_a_style_stopped_reaches_the_person(tmp_path):
    line = "The edit stopped at the step 'grade'. What went wrong: %s. Details: /x/log.txt"
    _, io = play(tmp_path, [([], 0), ([line % "The disk is full, so the picture style could not be put on"], 1)], settings={})
    assert io.out[-1] == "FAILED The disk is full, so the picture style could not be put on"
    _, io = play(tmp_path, [([], 0), ([line % "ValueError: x"], 1)], settings={})
    assert "while putting the look on" in io.out[-1]


@pytest.mark.parametrize("version", [None, 1])
def test_an_older_version_is_made_as_before(tmp_path, monkeypatch, version):
    asked = []
    monkeypatch.setattr(make_video.style_device, "graphics_work", lambda *a: asked.append(1) or False)
    params = {} if version is None else dict(look_version=version)
    take = tmp_path / "takes/a_take_01.mp4"
    take.parent.mkdir()
    take.write_bytes(b"take")
    job = dict(id="j", kind="make_video", project=str(tmp_path), tools=dict(python="python", engines=str(ROOT / "engines/takeeditor"), depth="D"),
               params=dict(take="takes/a_take_01.mp4", out="edit_v001", shapes=["16x9"], look="evening", source="teleprompter", beauty=20, **params))
    io = replay.ReplayIO([VIDEO])
    replay.make(job, io).run()
    assert asked and io.env["STUDIO_STYLE_DEVICE"] == "CPU" and "--studio-look" not in io.commands[0]
    assert io.commands[0][:3] == [sys.executable, "-I", "-X"] and io.commands[0][-3:] == ["--studio-portrait", "20", "0"]


def test_the_driver_picks_the_renderer(monkeypatch):
    import runpy
    seen = []
    monkeypatch.setattr(runpy, "run_path", lambda path, init_globals=None, run_name=None: seen.append((init_globals["HOOKS"], sys.argv)))
    source = compile((ROOT / "studio/jobs/studio_edit.py").read_text(encoding="utf-8"), str(ROOT / "studio/jobs/studio_edit.py"), "exec")
    monkeypatch.setattr(sys, "path", list(sys.path))
    for more, name, kept in ((["--studio-look", "net.onnx", "--studio-fill", "--studio-portrait", "20", "0", "--studio-reflection"], "LookHooks", "net.onnx"),
                             (["--studio-look", "none"], "LookHooks", None), (["--studio-portrait", "20", "0"], "Hooks", None)):
        monkeypatch.setattr(sys, "argv", ["studio_edit.py", "py", "make_edit.py", "take.mp4", *more])
        exec(source, {"__name__": "__main__", "__file__": str(ROOT / "studio/jobs/studio_edit.py"), "__package__": None})
        hooks, argv = seen[-1]
        assert type(hooks).__name__ == name and getattr(hooks, "matte", None) == kept and argv == ["make_edit.py", "take.mp4"]
        assert hooks.reflection == ("--studio-reflection" in more)


def test_the_new_param_is_checked_and_carried():
    params = dict(take="t.mp4", out="edit_v001", shapes=["16x9"], look="none", source="outside")
    api._validate(str(ROOT), "make_video", dict(params, look_version=2))
    for bad in (3, "2", True, 2.0):
        with pytest.raises(ValueError): api._validate(str(ROOT), "make_video", dict(params, look_version=bad))
    api._validate(str(ROOT), "make_video", dict(params, look_version=2, look_settings={"Exposure": -.5}))
    for bad in ({"Exposure": 9}, {"Nothing": 1}, {"Exposure": True}, {}, [1]):
        with pytest.raises(ValueError): api._validate(str(ROOT), "make_video", dict(params, look_version=2, look_settings=bad))
    with pytest.raises(ValueError): api._validate(str(ROOT), "make_video", dict(params, look_settings={"Exposure": 0}))
    from studio.jobs import review_fixes
    assert {"look_version", "look_settings"} <= analysis_cache.AFTER_PLAN & analysis_cache.PICTURE & review_fixes.PARAMS


# ---- the style as sliders
def test_a_style_is_fitted_or_used_as_it_is(tmp_path, monkeypatch, capsys):
    given = []

    def resolve(look, take, custom=None, faces=None, model=None):
        given.append((look, take, custom, faces, model))
        if look == "saved:none": raise LookupError("There is no saved look called none.")
        if look == "style:beauty": raise RuntimeError("no picture")
        return {"Contrast": 1.0}, ["exposure set"]
    import studio.look
    module = SimpleNamespace(resolve=resolve, recipe=lambda base, name, custom=None: dict(base, name=name))
    monkeypatch.setitem(sys.modules, "studio.look.looks", module)
    monkeypatch.setattr(studio.look, "looks", module, raising=False)
    out, faces = tmp_path / "x.json", tmp_path / "face.json"
    faces.write_text('[{"f": 1}]')
    assert fit_style.main(["t.mp4", "style:custom", str(out), "--matte", "m", "--custom", '{"Contrast": 30}', "--faces", str(faces)]) == 0
    assert json.loads(out.read_text()) == {"Contrast": 1.0} and given == [("style:custom", "t.mp4", {"Contrast": 30}, [{"f": 1}], "m")]
    assert fit_style.main(["t.mp4", "style:beauty", str(out)]) == 0 and json.loads(out.read_text())["name"] == "Beauty"
    assert "LOOK note: The style could not be fitted" in capsys.readouterr().out
    assert fit_style.main(["t.mp4", "saved:none", str(out)]) == 1 and "LOOK failed: There is no saved look called none." in capsys.readouterr().out
    assert fit_style.file_name("style:beauty") == "Beauty" and fit_style.file_name("saved:a/b: Größe?") == "a_b_ Größe_" and fit_style.file_name("saved:Con") == "Con_"


# ---- the optional part
def test_the_network_is_used_only_with_what_runs_it(tmp_path, monkeypatch):
    from studio.setup import work
    model = packs.load().pack("matte_model").build_for("windows_cpu")
    assert model.probe == (matte.NAME,) and Path(paths.matte_model()).name == matte.NAME
    onnx = packs.load().pack("voice_tools").build_for("windows_cpu").target
    file = tmp_path / model.target / matte.NAME
    assert parts.runtime(file) == (tmp_path / onnx).resolve()                       # both parts agree on where that is
    monkeypatch.setattr(work.Work, "status", lambda self: [SimpleNamespace(name=n, label=n, sentence="", state="ready" if n in here else "missing") for n in packs.load().names()])
    for here, voice, blur in ((packs.VOICE_CLEANER, True, False), (packs.MATTE, False, True), (("matte_model",), False, False), (packs.OPTIONAL, True, True)):
        tools = work.Work.__new__(work.Work)
        tools._manifest, tools._machine, tools._machine_sentence = packs.load(), "windows_cpu", ""
        tools._where, tools._folders = (None, {}, str(tmp_path)), dict
        tools.blender_report = lambda ask=False: SimpleNamespace(path=None, problems=[], unasked=[])
        layout, problems, *_ = tools.tools_report()
        assert (bool(layout["voice_tools"]), bool(layout["matte"])) == (voice, blur)
        assert not any("matte" in p or "voice" in p for p in problems)
    rows = [SimpleNamespace(name=n, state="missing") for n in packs.OPTIONAL]
    assert packs.ready(rows) and [r.name for r in packs.extras(rows, packs.VOICE_CLEANER)] == list(packs.VOICE_CLEANER)


def test_a_person_finder_that_does_not_start_is_no_error(tmp_path, capsys):
    assert parts.person(None) is None and parts.person(tmp_path / "none.onnx") is None
    (tmp_path / "bad.onnx").write_bytes(b"x")
    assert parts.person(tmp_path / "bad.onnx") is None and "could not be started" in capsys.readouterr().err


@needs_ffmpeg
def test_a_picture_without_its_blur_is_marked(tmp_path):
    take = tmp_path / "take.mp4"
    subprocess.run([FF, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=0.3", "-pix_fmt", "yuv420p", str(take)], check=True)
    (tmp_path / "bad.onnx").write_bytes(b"x"); less = tmp_path / "take_graded.mp4.less"
    for blur, marked in ((60, True), (0, False)):
        (tmp_path / "look.json").write_text(json.dumps({"Background Blur": blur, "Contrast": 5}))
        assert g.main(["--take", str(take), "--look", str(tmp_path / "look.json"), "--out", str(tmp_path), "--matte", str(tmp_path / "bad.onnx")]) == 0
        assert less.exists() is marked


def test_what_is_marked_as_less_is_written_down(world, monkeypatch):
    whole_plan(world)
    monkeypatch.setattr(grade_timing, "timeline", lambda take, rate: (30, 1800)); monkeypatch.setattr(grade_timing, "verify", lambda path, clock: None)

    def draw(cmd):
        out = Path(world.after(cmd, "--out")) / (Path(world.after(cmd, "--take")).stem + "_graded.mp4")
        out.write_text("graded"); Path(str(out) + ".less").write_text("no blur")
    world.do_grade = draw
    world.run("--look", "plain", hooks=studio_edit.LookHooks("engine-python"))
    sides = list(world.out.glob("*_graded_plain.mp4.json"))
    assert sides and all(json.loads(f.read_text())["less"] for f in sides) and not list(world.out.rglob("*.less"))


# ---- too dark, known before a whole video is drawn
@needs_ffmpeg
def test_the_black_a_look_makes_is_the_black_of_the_finished_video(tmp_path):
    ramp = np.repeat(np.linspace(0, 255, 960).astype(np.uint8)[None, :, None], 540, 0).repeat(3, 2)
    ramp[:, :120] = ramp[:, 840:] = 0                           # a camera's own bars, which the edit cuts away
    cv.imwrite(str(tmp_path / "ramp.png"), ramp)
    take = tmp_path / "take.mp4"
    subprocess.run([FF, "-v", "error", "-loop", "1", "-i", str(tmp_path / "ramp.png"), "-t", "2", "-r", "30", "-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p", str(take)], check=True)
    look = styles.recipe({}, "Dramatic", look_version=2)
    look.update({"Background Blur": 0, "Vignette": 0})
    shown, _ = graded(take, tmp_path, look)
    (share, recording), = dark.measure(take, look, [[.7, 0, 0, 1, 1]])
    assert share == pytest.approx(dark.share(shown[20]), abs=.015) and .25 <= recording < share
    (framed, recording), = dark.measure(take, look, [[.7, .125, .125, .75, .75]])
    assert framed == pytest.approx(dark.share(shown[20][68:472, 120:840]), abs=.015) and recording < .02 and framed < share - .15
    assert dark.measure(take, dict(look, Blacks=0, Shadows=0), [[.7, .125, .125, .75, .75]])[0][0] < framed
    assert dark.measure(take, dict(look, Vignette=-100), [[.7, .125, .125, .75, .75]], tall=True)[0][0] > framed
    with pytest.raises(ValueError): dark.measure(tmp_path / "none.mp4", look, [[.5, 0, 0, 1, 1]])


def told(tmp_path, *cams):
    """The plan and the description of shots of 10 s, with 2 s cut out of the first one."""
    shots = [dict(t0=10 * i, t1=10 * i + 10, cam=cam) for i, cam in enumerate(cams)]
    end = 10 * len(cams)
    parts = [dict(kind="take", src="take.mp4", rec=0, n=120, **{"in": 0}), dict(kind="take", src="take.mp4", rec=120, n=120, **{"in": 180})]
    parts += [dict(kind="cam2" if cam == 2 else "take", src="c2.mp4" if cam == 2 else "take.mp4", rec=300 * i - 60, n=300, **{"in": 300 * i + (60 if cam == 2 else 0)}) for i, cam in enumerate(cams) if i]
    for p in parts: p.update(src_fps=30, scale=2.0, cx=960, cy=540, W=1920, H=1080)
    account = tmp_path / "segs.json"
    account.write_text(json.dumps(dict(fps=30, frame=[1920, 1080], parts=parts, segs=[["take", 0, 4, None, None, 0], ["take", 6, end, None, [4, 6], 4]])))
    return [str(account)], dict(shots=shots, cam2=dict(file="c2.mp4", gain=[1, 2, 3], sat=.8, contrast=dict(c=1.2, pivot_linear=[.1, .2, .3])))


def test_too_dark_looks_at_what_the_check_of_the_finished_video_will(tmp_path, monkeypatch):
    asked, answer = [], [[[.45, .2]] * 2, [[.27, .1]]]

    def run(cmd, **how):
        asked.append(json.loads(Path(cmd[-1]).read_text()))
        return SimpleNamespace(returncode=0, stdout=json.dumps(answer), stderr="")
    monkeypatch.setattr(studio_edit.subprocess, "run", run)
    new = lambda: studio_edit.LookHooks("python", matte="net.onnx")
    more = ({"Blacks": -30}, "Shadows=0", "Shadows=0,Blacks=-5", 1.5, tmp_path)
    hooks, both = new(), told(tmp_path, 1, 2, 1)
    one_camera, whole = hooks.too_dark(*both, *more)
    assert (one_camera["code"], one_camera["level"], one_camera["measured"], one_camera["data"]) == ("black", "FAIL", .45, dict(limit=.3))
    assert (whole["level"], whole["measured"], whole["data"]) == ("FAIL", .45, dict(limit=.35, recording=.2))
    one, two = asked[0]
    # the middle of the first shot is 4 s into the edit: just after the cut
    assert one["frames"] == [[6.0, .25, .25, .5, .5], [25.0, .25, .25, .5, .5]] and one["look"] == {"Blacks": -30, "Shadows": 0} and "gain" not in one
    assert two["frames"] == [[17.0, .25, .25, .5, .5]] and two["take"] == "c2.mp4" and two["look"] == {"Blacks": -5, "Shadows": 0}
    assert two["gain"] == [1.5, 3, 4.5] and two["contrast"] == pytest.approx([1.2, .15, .3, .45]) and two["sat"] == .8 and one["tall"] is False
    hooks.too_dark(*both, *more); assert len(asked) == 1         # the same question is not asked twice
    alone = told(tmp_path, 1)
    levels = {}
    for dark_share in (.2, .3, .4):
        answer[:] = [[[dark_share, .1]]]
        levels[dark_share] = [(p["level"], p["data"]["limit"]) for p in new().too_dark(*alone, *more)]
    assert levels == {.2: [], .3: [("WARN", .35)], .4: [("FAIL", .35)]}
    monkeypatch.setattr(studio_edit.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="no"))
    with pytest.raises(ValueError): new().too_dark(*alone, *more)


BLACK = dict(code="black", level="FAIL", t0=None, t1=None, text="dark", measured=.45, data=dict(limit=.35, recording=.2))


def test_the_two_faces_are_compared_before_anything_is_drawn(tmp_path, monkeypatch):
    answer = [[[.1, .1, .47], [.1, .1, None]], [[.1, .1, .37]]]
    asked = []

    def run(cmd, **how):
        asked.append(json.loads(Path(cmd[-1]).read_text()))
        return SimpleNamespace(returncode=0, stdout=json.dumps(answer), stderr="")
    monkeypatch.setattr(studio_edit.subprocess, "run", run)
    accounts, plan = told(tmp_path, 1, 2, 1)
    for shot in plan["shots"]: shot["face"] = [960, 270, 540]                     # a guess: never looked at
    (tmp_path / "cam2").mkdir()
    (tmp_path / "face.json").write_text(json.dumps([dict(f=f, x=380, y=0, w=200, h=270) for f in (1, 181)]))
    (tmp_path / "cam2/face.json").write_text(json.dumps([dict(f=1, x=380, y=0, w=200, h=270)]))
    say = lambda: studio_edit.LookHooks("python").too_dark(accounts, plan, {}, "", "", 1.0, tmp_path)
    [row] = say()
    assert (row["code"], row["level"], row["data"]) == ("camera_light", "FAIL", dict(what="two cameras", b1=.47, b2=.37))
    assert asked[0][0]["frames"][0] == [6.0, .25, .25, .5, .5, [.5, .25, .5]]
    assert [len(f) for f in asked[0][0]["frames"]] == [6, 5] and [len(f) for f in asked[0][1]["frames"]] == [5]
    sys.path.insert(0, str(Path(studio_edit.__file__).parents[2] / "engines/takeeditor"))
    import repair
    from test_checks_repair import ONE
    assert repair.propose([row], *ONE)["args"] == {"cam2_lift": 1.27}
    answer[1] = [[.1, .1, .41]]; assert [r["level"] for r in say()] == ["WARN"]
    answer[1] = [[.1, .1, .43]]; assert say() == []
    answer[1] = [[.1, .1, None]]; assert say() == []


def test_a_face_is_as_bright_as_its_middle(tmp_path):
    image = np.zeros((540, 960, 3), np.uint8); cv.ellipse(image, (480, 270), (80, 110), 0, 0, 360, (128, 128, 128), -1)
    assert dark.brightness(image, [.5, .5, 220 / 540], 0, 0, 1, 1) == pytest.approx(.5, abs=.01)
    # the same face in a closer picture of it
    assert dark.brightness(cv.resize(image[135:405, 240:720], (960, 540)), [.5, .5, 220 / 540], .25, .25, .5, .5) == pytest.approx(.5, abs=.01)
    assert dark.brightness(image, [1.5, .5, .4], 0, 0, 1, 1) is None


def dark_world(world, monkeypatch, too_dark):
    from test_fix_path import keyed
    whole_plan(world)
    monkeypatch.setattr(grade_timing, "timeline", lambda take, rate: (30, 1800)); monkeypatch.setattr(grade_timing, "verify", lambda path, clock: None)
    world.do_grade = lambda cmd: (Path(world.after(cmd, "--out")) / (Path(world.after(cmd, "--take")).stem + "_graded.mp4")).write_text("graded")
    asked = keyed(world, {"black": lambda st: st["look_tweak"].update(Blacks=0.0)})
    monkeypatch.setattr(studio_edit.LookHooks, "too_dark", lambda self, accounts, plan, look, tweak, *more: too_dark(tweak))
    world.run("--look", "plain", "--fix", hooks=studio_edit.LookHooks("engine-python"))
    return asked, [world.after(cmd, "--tweak") for name, cmd in world.commands if name == "grade.py" and world.after(cmd, "--take") == str(world.take)]


def test_a_look_that_is_too_dark_is_softened_before_it_is_drawn(world, monkeypatch):
    asked, tweaks = dark_world(world, monkeypatch, lambda tweak: [] if "Blacks" in tweak else [BLACK])
    assert tweaks == ["Blacks=0"] and ["black"] in asked and [f["code"] for f in world.list()["fixed"]] == ["black"]


def test_a_softer_look_that_does_not_help_is_not_drawn_at_all(world, monkeypatch, capfd):
    world.final = lambda args: ([BLACK], [])
    _, tweaks = dark_world(world, monkeypatch, lambda tweak: [BLACK])
    assert len(tweaks) == 1 and "Blacks=0" not in (tweaks[0] or "") and world.renders() == 2
    assert world.list()["fixed"] == [] and [p["code"] for p in world.list()["left"]] == ["black"]
    # it is said before the long part, while there is still time to stop
    said = capfd.readouterr().out
    assert said.count("Not mended before the video is made: " + BLACK["text"]) == 1 and said.index("Not mended before") < said.index("EDIT wrote")


def test_a_look_that_cannot_be_tried_costs_no_video_and_is_no_mend(world, monkeypatch):
    def too_dark(tweak):
        if "Blacks" in tweak: raise ValueError("no picture")
        return [BLACK]
    _, tweaks = dark_world(world, monkeypatch, too_dark)
    assert len(tweaks) == 1 and "Blacks=0" not in (tweaks[0] or "") and world.renders() == 2 and world.list()["fixed"] == []
