"""The blur behind the person: outline, softness and the map of the room. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Event
import time

import cv2 as cv
import numpy as np
import pytest

from studio.look import room as rooms
from studio.look.frame import Look
from studio.look.matte import tidy

W, H = 1920, 1080
SERVER = Path(__file__).parent / "fakes" / "depth_server.py"


def look(blur, width=W, **more):
    return Look({"Background Blur": blur, "Focus Depth": 80, "Focus Falloff": 70, **more}, width, width * 9 // 16)


def shape(x=960, scale=1.0):
    """A drawn person, 0 to 1, with an outline as soft as a camera's."""
    m = np.zeros((H, W), np.uint8)
    cv.ellipse(m, (x, round(460)), (round(150 * scale), round(200 * scale)), 0, 0, 360, 255, -1)
    cv.ellipse(m, (x, 1080), (round(480 * scale), round(400 * scale)), 0, 0, 360, 255, -1)
    return cv.GaussianBlur(m, (0, 0), 1.5).astype(np.float32) / 255


def pattern():
    """A room with shelves, boxes and two lamps."""
    rng = np.random.default_rng(4)
    r = np.full((H, W, 3), 90, np.uint8)
    for _ in range(160):
        x, y = int(rng.integers(0, W)), int(rng.integers(0, H))
        cv.rectangle(r, (x, y), (x + int(rng.integers(20, 200)), y + int(rng.integers(20, 160))), rng.integers(10, 230, 3).tolist(), -1)
    for x in (300, 1500): cv.circle(r, (x, 120), 14, (255, 255, 255), -1)
    return r


def over(person, room, color):
    a = person[:, :, None]
    return np.rint(room * (1 - a) + np.array(color, np.float32) * a).astype(np.uint8)


# ---- the outline

def test_a_still_outline_stays_still_and_a_moving_one_is_followed():
    rng = np.random.default_rng(0)
    still = cv.resize(shape(), (640, 360), interpolation=cv.INTER_AREA)
    edge = (still > .05) & (still < .95)
    raw = [np.clip(still + rng.normal(0, .02, still.shape), 0, 1).astype(np.float32) for _ in range(12)]
    out, last = [], None
    for r in raw: out.append(last := tidy(r, last))
    flicker = lambda all_: np.mean([np.abs(b - a)[edge].mean() for a, b in zip(all_[4:], all_[5:])])
    assert flicker(out) < flicker(raw) * .6
    moved = cv.resize(shape(1100), (640, 360), interpolation=cv.INTER_AREA)
    assert np.abs(tidy(moved, last) - tidy(moved)).max() < .1


def test_specks_go_but_a_hand_and_a_second_person_stay():
    m = cv.resize(shape(1300), (640, 360), interpolation=cv.INTER_AREA)
    cv.circle(m, (60, 60), 4, 1, -1)                        # a speck
    cv.circle(m, (200, 100), 18, 1, -1)                     # a hand, arm not in the picture
    cv.ellipse(m, (110, 300), (50, 90), 0, 0, 360, 1, -1)   # someone else
    got = tidy(m)
    assert got[60, 60] == 0 and got[100, 200] == 1 and got[300, 110] == 1


def test_small_unsure_holes_close_and_a_real_gap_stays_open():
    m = cv.resize(shape(), (640, 360), interpolation=cv.INTER_AREA)
    cv.circle(m, (320, 150), 3, .7, -1)                     # half-seen: a reflection in glasses
    cv.circle(m, (320, 310), 20, 0, -1)                     # the room, between arm and body
    got = tidy(m)
    assert got[150, 320] > .95 and got[310, 320] == 0


# ---- the softness

@pytest.mark.parametrize("color, level", [((250, 250, 250), 40), ((5, 5, 5), 200), ((20, 20, 240), 110)])
@pytest.mark.parametrize("blur", [15, 100])
def test_no_halo_around_the_person(color, level, blur):
    room = np.full((H, W, 3), level, np.uint8)
    person = shape()
    seen = cv.erode(person, np.ones((5, 5)))                # the network's outline, a little too tight
    got = look(blur)._behind(over(person, room, color), seen, None).astype(int)
    ring = (cv.dilate(person, np.ones((81, 81))) > .02) & (person < .004)
    assert np.abs(got[ring] - level).max() <= 2


def test_the_person_is_not_touched():
    person = shape()
    image = over(person, pattern(), (90, 120, 200))
    got = look(100)._behind(image, person, None)
    assert (got[person == 1] == image[person == 1]).all()


def ramp():
    return np.tile(np.linspace(0, .9, 128, dtype=np.float32), (72, 1))


@pytest.mark.parametrize("blur", [15, 60, 100])
@pytest.mark.parametrize("depth", [None, ramp()], ids=["even", "deep"])
def test_live_and_final_agree(blur, depth):
    person = shape()
    image = over(person, pattern(), (90, 120, 200))
    half = lambda x: cv.resize(x, (960, 540), interpolation=cv.INTER_AREA)
    final = half(look(blur)._behind(image, person, depth))
    live = look(blur, 960)._behind(half(image), half(person), depth)
    off = cv.absdiff(final, live)
    assert off.mean() <= 1 and np.percentile(off, 99) <= 5


def test_softness_grows_smoothly_with_distance():
    rng = np.random.default_rng(2)
    noise = np.repeat(cv.resize(rng.integers(0, 255, (H // 6, W // 6), np.uint8), (W, H), interpolation=cv.INTER_NEAREST)[:, :, None], 3, 2)
    got = look(100)._behind(noise, np.zeros((H, W), np.float32), ramp())[:, :, 0].astype(np.float32)
    left = np.array([got[:, x:x + 60].std() for x in range(60, 1800, 60)])      # far to near
    before = noise[:, :, 0].std()
    assert left[0] < before * .15 and left[-1] > before * .95
    assert (np.diff(left) > -before * .02).all() and np.diff(left).max() < before * .25


def test_what_is_in_focus_does_not_glow_into_what_is_not():
    image = np.full((H, W, 3), 30, np.uint8)
    image[:, 1000:] = 240                                   # near, in focus
    depth = np.zeros((108, 192), np.float32)
    depth[:, 100:] = 1
    got = look(100)._behind(image, np.zeros((H, W), np.float32), depth)
    assert got[540, 960:980].max() <= 36 and got[540, 1040:].min() >= 238


def test_a_lamp_becomes_a_round_disc():
    image = np.full((H, W, 3), 20, np.uint8)
    cv.circle(image, (800, 400), 10, (255, 255, 255), -1)
    got = look(100)._behind(image, np.zeros((H, W), np.float32), None)[:, :, 0].astype(int)
    reach = [np.argmax([got[round(400 + r * np.sin(a)), round(800 + r * np.cos(a))] < 80 for r in range(60)]) for a in np.arange(0, 6.28, .26)]
    assert max(reach) - min(reach) <= 3 and 25 <= np.mean(reach) <= 38
    assert got[400, 800] - got[400, 815] < 25               # flat, not a bell


def test_smooth_walls_show_no_bands():
    wall = np.repeat(np.linspace(40, 46, W)[None, :, None], H, 0).repeat(3, 2)
    image = np.clip(np.rint(wall + np.random.default_rng(1).normal(0, 2, (H, W, 1))), 0, 255).astype(np.uint8)
    got = look(60)._behind(image, np.zeros((H, W), np.float32), None)[:, :, 0].astype(np.float32).mean(0)
    column = cv.blur(got[None], (65, 1))[0][100:-100]
    assert np.abs(np.diff(column[::64])).max() < .45        # in bands, it stands still and then leaps by a whole level


def test_the_slider_starts_from_nothing():
    person, image = np.zeros((H, W), np.float32), pattern()
    off = [cv.absdiff(look(b)._behind(image, person, None), image).mean() for b in (1, 4, 8, 12)]
    assert off[0] < 1 and off == sorted(off)


# ---- the room

def view(shift=0, x=640, person=True):
    """A room whose green says how near things are: far left, near right, a cabinet; and someone (blue) in front."""
    green = np.tile(np.linspace(20, 150, 1400), (720, 1))
    green[200:500, 200:330] = 190
    red = np.random.default_rng(3).integers(0, 2, (18, 35)).repeat(40, 0).repeat(40, 1) * 60 + 20
    room = np.stack([np.full_like(green, 30), green, red], -1).astype(np.uint8)[:, shift:shift + 1280]
    if person: cv.ellipse(room, (x, 720), (200, 520), 0, 0, 360, (255, 255, 30), -1)
    return room


class Blue:
    """In place of the network."""
    def reset(self): pass

    def __call__(self, image): return cv.resize((image[:, :, 0] > 128).astype(np.float32), (640, 360), interpolation=cv.INTER_AREA)


def film(path, pictures, each=60):
    ff = shutil.which("ffmpeg")
    p = subprocess.Popen([ff, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "1280x720", "-r", "30", "-i", "-",
                          "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", str(path)], stdin=subprocess.PIPE)
    for one in pictures: p.stdin.write(one.tobytes() * each)
    p.stdin.close()
    assert p.wait() == 0
    return path


def starter(mode, count, started=None):
    def start(argv):
        assert Path(argv[0]).name == "depth_take.py" and Path(argv[0]).exists() and "--serve" in argv
        p = subprocess.Popen([sys.executable, str(SERVER), mode, str(count), *argv[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        if started is not None: started.append(p)
        return p
    return start


def true_depth(shift):
    return cv.resize(view(shift, person=False)[:, :, 1], (240, 135), interpolation=cv.INTER_AREA).astype(np.float32) / 255


def test_one_steady_map_from_answers_on_different_scales(tmp_path):
    take = film(tmp_path / "a take.mp4", [view(x=x) for x in (640, 640, 500, 640, 800, 640)])
    started = []
    room = rooms.measure(take, None, Blue(), starter("good", tmp_path / "n", started), say=lambda t: None)
    assert started[0].poll() is not None                    # nothing is left running
    maps = [room.at(k) for k in (1, 90, 200, 350, 9999)]
    assert all(m is maps[0] for m in maps)                  # the camera stood still: nothing flickers
    truth = true_depth(0)
    a, b = np.polyfit(truth[:, :50].ravel(), maps[0][:, :50].ravel(), 1)
    calm = cv.erode((cv.Laplacian(cv.GaussianBlur(truth, (0, 0), 2), cv.CV_32F) < .01).astype(np.uint8), np.ones((9, 9))) > 0
    calm[:, 100:140] = False                                # always hidden
    assert np.abs(maps[0] - (a * truth + b))[calm].max() < .08
    assert .1 < maps[0][100, 120] < .7                      # behind the person: like the room around, not near like they are


def test_a_moved_camera_gets_a_new_map_and_the_change_is_soft(tmp_path):
    take = film(tmp_path / "take.mp4", [view(0), view(0), view(100), view(100)])
    room = rooms.measure(take, [(1, 240)], Blue(), starter("good", tmp_path / "n"), say=lambda t: None)
    first, last = room.at(1), room.at(240)
    edge = lambda m: int(np.argmax(np.diff(cv.GaussianBlur(m, (0, 0), 1)[65, 5:75])))
    assert 14 <= edge(first) - edge(last) <= 24             # the cabinet: 100 of 1280 pixels are 19 of 240
    steps = [np.abs(room.at(k + 1) - room.at(k)).max() for k in range(1, 240)]
    assert max(steps) < .05
    room.save(tmp_path / "room.npz")
    again = rooms.Room.load(tmp_path / "room.npz")
    assert np.abs(again.at(100) - room.at(100)).max() < 1e-4 and again.at(240).dtype == np.float32


@pytest.mark.parametrize("mode", ["gone", "bad", "no Python"])
def test_without_depth_the_blur_is_even_and_the_video_goes_on(tmp_path, mode):
    take = film(tmp_path / "take.mp4", [view()], 300)
    said = []

    def none(argv): raise FileNotFoundError("no Python")
    room = rooms.measure(take, None, Blue(), none if mode == "no Python" else starter(mode, tmp_path / "n"), say=said.append)
    assert room.at(1) is None and "same blur" in said[-1]


def test_closing_ends_a_model_that_does_not_listen_yet():
    """While it loads, it does not see its input close; and when the app closes, no thread of ours gets another turn."""
    started = []

    def start(argv):
        started.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.PIPE, stdout=subprocess.PIPE))
        return started[-1]
    live = rooms.Live(start)
    end = time.monotonic() + 10
    while live.model is None and time.monotonic() < end: time.sleep(.01)
    live.close()
    assert started[0].wait(3) is not None
    live.thread.join(5); assert not live.thread.is_alive()


def test_a_tied_helper_ends_when_the_program_dies_before_it_is_in_the_job():
    """As when the Studio closes while Windows is still starting the helper: nothing may be left that never ran."""
    code = ("import os, sys; sys.path.insert(0, %r); from studio.jobs import procs; import subprocess\n"
            "old = subprocess.Popen\n"
            "def start(*a, **k):\n"
            "    p = old(*a, **k); print(p.pid, flush=True); os._exit(0)\n"
            "if procs.WINDOWS: procs._helpers = procs._new_job()\n"
            "subprocess.Popen = start\n"
            "procs.tied([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)\n" % str(Path(__file__).parents[1]))
    pid = int(subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30, check=True).stdout)
    from studio.jobs import procs
    end = time.monotonic() + 15
    while procs.alive(pid) and time.monotonic() < end: time.sleep(.05)
    assert not procs.alive(pid)


@pytest.mark.parametrize("how", ["tied", "Tree"])
def test_the_program_waits_for_a_start_that_is_under_way(how):
    """Windows can need seconds to start a program, longer than closing waits for the preview's thread."""
    code = ("import sys, time; sys.path.insert(0, %r); from studio.jobs import procs; import subprocess, threading\n"
            "old, inside = subprocess.Popen, threading.Event()\n"
            "def slow(*a, **k):\n"
            "    inside.set(); time.sleep(1.5); p = old(*a, **k); time.sleep(.5); print(p.pid, flush=True); return p\n"
            "subprocess.Popen = slow\n"
            "argv = [sys.executable, '-c', 'import sys; sys.stdin.read()']\n"
            "start = lambda: (procs.tied(argv, stdin=-1, stdout=-3) if %r == 'tied' else procs.Tree(argv))\n"
            "threading.Thread(target=start, daemon=True).start(); inside.wait()\n" % (str(Path(__file__).parents[1]), how))
    pid = int(subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=40, check=True).stdout)
    from studio.jobs import procs
    end = time.monotonic() + 15
    while procs.alive(pid) and time.monotonic() < end: time.sleep(.05)
    assert not procs.alive(pid)


def test_a_preview_that_is_closing_starts_no_program():
    from studio.rooms.look_view import _Painter
    p = _Painter.__new__(_Painter)
    p.ended, p.room, p.tools = True, None, dict(python="python", hf_home="models")
    assert p._room() is None


def test_folders_of_a_crash_are_removed_after_a_day(tmp_path, monkeypatch):
    monkeypatch.setattr(rooms.tempfile, "tempdir", str(tmp_path / "temp")); monkeypatch.setattr(rooms, "_cleared", False)
    kept = tmp_path / "elsewhere"; long_ago = time.time() - 2 * 24 * 3600
    for folder in (kept, *(tmp_path / "temp" / n for n in ("studio_room_old", "studio_room_new", "other_old"))): folder.mkdir(parents=True); (folder / "view.jpg").write_bytes(b"x")
    (tmp_path / "temp/studio_room_file").write_bytes(b"x")
    if os.name != "nt": (tmp_path / "temp/studio_room_link").symlink_to(kept); os.utime(tmp_path / "temp/studio_room_link", (long_ago, long_ago), follow_symlinks=False)
    for folder in (kept, *(tmp_path / "temp" / n for n in ("studio_room_old", "other_old", "studio_room_file"))): os.utime(folder, (long_ago, long_ago))
    def none(argv): raise FileNotFoundError("no Python")
    rooms.Live(none).thread.join(10)
    left = {f.name for f in (tmp_path / "temp").iterdir()} - {"studio_room_link"}
    assert left == {"studio_room_new", "other_old", "studio_room_file"} and (kept / "view.jpg").exists()


def test_a_tied_helper_works_and_does_not_outlive_the_program_on_windows(tmp_path):
    from studio.jobs import procs
    p = procs.tied([sys.executable, "-c", "print(input())"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert p.communicate(b"hello\n", timeout=30)[0].strip() == b"hello" and p.returncode == 0
    if sys.platform != "win32": return
    code = ("import os, sys; sys.path.insert(0, %r); from studio.jobs import procs; "
            "p = procs.tied([sys.executable, '-c', 'import time; time.sleep(60)']); print(p.pid, flush=True); os._exit(0)" % str(Path(__file__).parents[1]))
    pid = int(subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30, check=True).stdout)
    end = time.monotonic() + 10
    while procs.alive(pid) and time.monotonic() < end: time.sleep(.05)
    assert not procs.alive(pid)


def test_stopping_ends_the_model(tmp_path):
    take = film(tmp_path / "take.mp4", [view()], 300)
    stop, started = Event(), []
    stop.set()
    began = time.monotonic()
    rooms.measure(take, None, Blue(), starter("good", tmp_path / "n", started), stop=stop, say=lambda t: None)
    assert time.monotonic() - began < 8 and started[0].poll() is not None


def test_the_live_room_never_waits(tmp_path):
    started = []
    live = rooms.Live(starter("good", tmp_path / "n", started), every=.05, fade=.05)
    image, person, slowest = view(), Blue()(view()), 0
    try:
        end = time.monotonic() + 15
        while live.at(1) is None and time.monotonic() < end:
            t = time.monotonic()
            live.look(1, image, person)
            live.at(1)
            slowest = max(slowest, time.monotonic() - t)
            time.sleep(.005)
        assert live.at(1).shape == (135, 240) and slowest < .1
    finally: live.close()
    live.thread.join(8)
    assert not live.thread.is_alive() and started[0].poll() is not None


def test_the_live_room_takes_another_shape_and_another_recording(tmp_path):
    live = rooms.Live(starter("good", tmp_path / "n", []), fade=5)

    def seen(image, shape):
        end = time.monotonic() + 15
        while time.monotonic() < end and (live.at() is None or live.at().shape != shape):
            live.look(1, image, Blue()(image), True)
            time.sleep(.01)
        assert live.at().shape == shape and not live.over
    try:
        seen(view(), (135, 240))
        seen(cv.resize(view(), (400, 160)), (96, 240))
        live.forget()
        assert live.at() is None
    finally: live.close()
