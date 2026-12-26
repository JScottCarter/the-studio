"""The second camera's clock and its lined-up file, on made-up recordings. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import shutil
import subprocess
import threading

import numpy as np
import pytest

from studio.camera2 import finish as fin, marks as script_marks
from studio.camera2.clock_map import ClockMap, ClockProblem

FF, PROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FF and PROBE), reason="needs ffmpeg and ffprobe")
ZERO = 8_000_000_000_000                    # the computer's clock at the take's second 0
POINTS = [[ZERO, 0.0], [ZERO + 10**9, 1.0]]
W, H, BITS = 128, 32, 12


def _camera(seconds, start=0., fps=30., ppm=0., lose=0., jitter=.004, seed=1):
    """(true seconds of the frames that got through, the camera's own microseconds, arrival)"""
    rng = np.random.default_rng(seed)
    true = start + np.arange(int(seconds * fps)) / fps
    true = true[rng.random(len(true)) >= lose]
    camera = 77_000_000 + np.rint((true - start) * (1 + ppm / 1e6) * 1e6)
    arrival = ZERO + ((true + .010 + rng.exponential(jitter, len(true))) * 1e9).astype(np.int64)
    return true, camera, np.maximum.accumulate(arrival)


def _error(clock, true):
    return clock.times - true - .010        # 10 ms: the shortest delay. Nothing here can see it


def test_ten_minutes_of_drift_jitter_and_losses():
    true, camera, arrival = _camera(600, start=1.3, ppm=180, lose=.02)
    clock = ClockMap(camera, arrival, POINTS)
    assert clock.how == "camera" and abs(clock.drift_ppm - 180) < 3
    assert np.abs(_error(clock, true)).max() < .001 and clock.error_ms < 2
    assert clock.got == len(true) and abs(clock.lost - (18000 - len(true))) <= 2


def test_the_takes_own_clock_is_followed():
    true, camera, arrival = _camera(60)
    points = [[ZERO, .5], [ZERO + 30 * 10**9, 30.5 + .003], [ZERO + 60 * 10**9, 60.5 + .003]]
    clock = ClockMap(camera, arrival, points)
    want = np.interp(true + .010, [0, 30, 60], [.5, 30.503, 60.503])
    inside = true + .010 < 60
    assert np.abs(clock.times - want)[inside].max() < .001
    early = ClockMap(camera, arrival - 5 * 10**9, points)
    assert abs(early.times[0] - (-4.49)) < .002


@pytest.mark.parametrize("jump", [-9.0, 40.0])
def test_a_camera_clock_set_anew(jump):
    true, camera, arrival = _camera(120, ppm=60)
    camera[1500:] += jump * 1e6
    clock = ClockMap(camera, arrival, POINTS)
    assert clock.how == "camera" and np.abs(_error(clock, true)).max() < .003
    assert not clock.gaps(120)


@pytest.mark.parametrize("step", [-.45, .1, .3, .45])
@pytest.mark.parametrize("at", [60, 300])
def test_a_small_step_of_the_camera_clock_is_never_a_wrong_sync(step, at):
    true, camera, arrival = _camera(600, ppm=60)
    camera[int(at * 30):] += step * 1e6
    clock = ClockMap(camera, arrival, POINTS)
    off = _error(clock, true)
    assert np.percentile(np.abs(off - np.median(off)), 99) < .03, (clock.how, clock.error_ms)


def test_a_computer_that_hesitates_is_not_a_new_clock():
    true, camera, arrival = _camera(60)
    held = (true > 20) & (true < 21.5)
    arrival[held] = np.maximum(arrival[held], ZERO + int(21.5e9))
    clock = ClockMap(camera, arrival, POINTS)
    assert np.abs(_error(clock, true)).max() < .001 and clock.lost == 0


@pytest.mark.parametrize("camera", ["none", "stuck", "half speed"])
def test_without_a_camera_clock_arrivals_are_used(camera):
    true, own, arrival = _camera(60)
    own = {"none": np.full(len(true), np.nan), "stuck": np.zeros(len(true)), "half speed": own / 2}[camera]
    clock = ClockMap(own, arrival, POINTS)
    assert clock.how == "arrival" and clock.drift_ppm is None and np.median(np.abs(_error(clock, true))) < .006 and clock.error_ms > 3


def test_poor_light_is_not_a_loss_and_a_gap_is_said():
    bright, dark = np.arange(300) / 30, 10 + np.arange(150) / 15
    true = np.concatenate([bright, dark, 21.2 + bright])
    clock = ClockMap(true * 1e6, ZERO + (true * 1e9).astype(np.int64), POINTS)
    (a, b), = clock.gaps(30)
    assert abs(a - 19.97) < .05 and abs(b - 21.2) < .01
    assert clock.covers(30) == [0, 30] and clock.longest_gap_ms > 1200
    before = ClockMap(true[:450] * 1e6, ZERO + (true[:450] * 1e9).astype(np.int64), POINTS)
    assert before.lost <= 1


def test_steady_choice_of_frames():
    """Half a frame off, with jitter: nearest alone would repeat one and drop the next all the time."""
    times = np.arange(3000) / 30 + 1 / 60 + np.random.default_rng(2).normal(0, .002, 3000)
    clock = ClockMap(np.full(3000, np.nan), ZERO + (times * 1e9).astype(np.int64), POINTS)
    steps = np.diff(clock.pick(2990, 30))
    assert (steps != 1).sum() <= 2


@pytest.mark.parametrize("points", [None, [], [[ZERO, 0]], [[ZERO, 0], [ZERO, 1]], [[ZERO, 1], [ZERO + 10**9, 0]],
                                    [[ZERO, 0], [ZERO + 10**9, 3]]])
def test_a_take_without_a_usable_clock_is_refused(points):
    _, camera, arrival = _camera(5)
    with pytest.raises(ClockProblem):
        ClockMap(camera, arrival, points)


def test_marked_stretches_keep_out_of_gaps():
    assert script_marks.clip([[0, 5], [8, 14], [20, 21.2]], [1, 20.5], [[10, 11], [13.5, 15]]) == [[1, 5], [8, 10], [11, 13.5]]


# ---- the file

def _pictures(numbers):
    """Each number as black and white bars, which no encoder can blur away."""
    bits = (np.asarray(numbers)[:, None] >> np.arange(BITS)) & 1
    bars = np.repeat(np.pad(bits, ((0, 0), (0, W // 8 - BITS))), 8, axis=1).astype(np.uint8) * 200 + 25
    return np.repeat(bars[:, None, :], H, axis=1)


def _numbers(path):
    raw = subprocess.run([FF, "-v", "error", "-i", str(path), "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    y = np.frombuffer(raw, np.uint8).reshape(-1, H, W)
    return ((y[:, H // 2, 4:4 + 8 * BITS:8] > 125) << np.arange(BITS)).sum(1)


def _encode(path, numbers, rate, *extra):
    subprocess.run([FF, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", rate, "-i", "-",
                    *extra, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)],
                   input=_pictures(numbers).tobytes(), check=True)


def _take(tmp_path, true, camera, arrival, rate="30", seconds=20, records=None):
    """Picture i of the second camera carries its true time, in 1/100 s, as a number."""
    takes = tmp_path / "a project" / "takes"
    staged = takes / "Demo_take_01-abc"
    staged.mkdir(parents=True)
    target = takes / "Demo_take_01.mp4"
    _encode(target, np.zeros(round(seconds * eval(rate)), int), rate)
    _encode(staged / "cam2.mkv", np.rint((true + 5) * 100).astype(int), "30")
    # The file's own times are not used when each picture has its record, only their order.
    lines = ["n,camera_us,arrival_ns,stamp_us"] + [f"{i},{int(c)},{a},{i * 1000000 // 30}" for i, (c, a) in enumerate(zip(camera, arrival))]
    (staged / "cam2_frames.csv").write_text("\n".join(lines[:records]) + "\n", encoding="utf-8")
    (staged / "cam2.json").write_text(json.dumps({"camera": {"id": "x", "name": "Side"}, "lost": 1}), encoding="utf-8")
    return staged, target


@pytest.fixture
def marks(monkeypatch):
    monkeypatch.setattr(script_marks, "spans", lambda script, cues, end, counts=None: ([[1.0, 6.0]], [{"text": "Hi", "from": 1.0, "to": 6.0, "camera": 2}]))


@needs_ffmpeg
@pytest.mark.parametrize("start,rate", [(-1.4, "30"), (2.2, "30000/1001"), (-.3, "25")])
def test_every_frame_shows_its_moment(tmp_path, marks, start, rate):
    true, camera, arrival = _camera(17.5, start=start, ppm=400, lose=.01)
    staged, target = _take(tmp_path, true, camera, arrival, rate)
    original = (staged / "cam2.mkv").read_bytes()
    said = []
    info = fin.finish(staged, target, rate, POINTS, [], "Hi", (FF, PROBE), progress=lambda *a: said.append(a))
    assert "problem" not in info, info
    out = target.parent / "cam2" / target.name
    streams = json.loads(subprocess.run([PROBE, "-v", "error", "-show_streams", "-of", "json", str(out)],
                                        capture_output=True, check=True).stdout)["streams"]
    fps = eval(rate)
    assert [s["codec_type"] for s in streams] == ["video"] and streams[0]["r_frame_rate"] == (rate if "/" in rate else rate + "/1")
    assert float(streams[0]["start_time"]) == 0
    shown = _numbers(out) / 100 - 5
    assert len(shown) == round(20 * fps) == said[-1][0] == said[-1][1]
    moment = np.arange(len(shown)) / fps
    covered = (moment >= info["covers"][0] + 1 / fps) & (moment <= info["covers"][1] - 2 / fps)
    off = np.abs(shown + .010 - moment)[covered]
    assert off.max() < 2 / 30 and np.percentile(off, 95) < 1 / 30 + .005 and np.median(off) < .025
    assert abs(info["covers"][0] - max(0, start + .010)) < .01 and info["spans"][0][0] == max(1, info["covers"][0])
    assert json.loads(out.with_suffix(".json").read_text(encoding="utf-8")) == info
    assert info["lag"] == 0 and info["sound"] is False and info["delay"] is None and info["camera"]["name"] == "Side"
    assert (staged / "cam2.mkv").read_bytes() == original and not list(staged.glob("cam2-*"))
    # The same recording may be prepared again, and keeps what the person chose meanwhile
    chosen = [dict(info["lines"][0], camera=1), {"text": "Yes", "from": 8.0, "to": 10.0, "camera": 2}]
    out.with_suffix(".json").write_text(json.dumps(dict(info, lines=chosen, spans_from=script_marks.CHOSEN)), encoding="utf-8")
    again = fin.finish(staged, target, rate, POINTS, [], "Hi", (FF, PROBE))
    assert again["lines"] == chosen and again["spans"] == [[8.0, 10.0]] and again["spans_from"] == "your choices"


@needs_ffmpeg
def test_pictures_and_records_that_do_not_pair_up(tmp_path, marks):
    true, camera, arrival = _camera(12)
    staged, target = _take(tmp_path, true, camera, arrival, seconds=10)
    # five more pictures were taken than the file holds: the first three and the last two
    _encode(staged / "cam2.mkv", np.rint((true[3:-2] + 5) * 100).astype(int), "30", "-output_ts_offset", "0.1")
    info = fin.finish(staged, target, "30", POINTS, [], "", (FF, PROBE))
    shown = _numbers(target.parent / "cam2" / target.name) / 100 - 5
    assert np.abs(shown + .010 - np.arange(300) / 30)[5:].max() < 1 / 30 + .006, info
    # The power went: neither file nor record has its end
    movie = staged / "cam2.mkv"
    movie.write_bytes(movie.read_bytes()[:movie.stat().st_size // 2])
    info = fin.finish(staged, target, "30", POINTS, [], "", (FF, PROBE))
    assert "problem" not in info and info["covers"][1] < 9
    assert len(_numbers(target.parent / "cam2" / target.name)) == 300


@needs_ffmpeg
def test_pictures_the_main_camera_lost_do_not_shorten_the_take(tmp_path, monkeypatch):
    true, camera, arrival = _camera(12)
    staged, target = _take(tmp_path, true, camera, arrival, seconds=10)
    whole = tmp_path / "whole.mp4"
    target.replace(whole)
    subprocess.run([FF, "-v", "error", "-i", str(whole), "-vf", "select='mod(n,5)+eq(n,295)'", "-fps_mode", "passthrough", str(target)], check=True)
    info = fin.finish(staged, target, "30", POINTS, [], "", (FF, PROBE))
    assert "problem" not in info and info["covers"][1] > 9.9
    assert [x["text"] for x in info["lines"]] == ["0:00 to 0:10"] and info["lines"][0]["camera"] == 1 and info["spans"] == []


def test_a_hole_in_the_middle_of_the_file_is_no_torn_end(monkeypatch):
    pts = np.arange(10) / 30
    answer = lambda at: json.dumps({"frames": [{"pts_time": str(t)} for t in at]})
    monkeypatch.setattr(fin.take_files, "run", lambda *a: answer(pts[:8]))
    fin._torn("probe", "file", pts, 8)
    monkeypatch.setattr(fin.take_files, "run", lambda *a: answer(np.delete(pts, 4)))
    with pytest.raises(fin.Problem):
        fin._torn("probe", "file", pts, 9)


@needs_ffmpeg
def test_nothing_is_replaced_and_nothing_is_left_behind(tmp_path, marks):
    true, camera, arrival = _camera(8)
    staged, target = _take(tmp_path, true, camera, arrival, seconds=8)
    out = target.parent / "cam2" / target.name

    def attempt(points=POINTS, **more):
        info = fin.finish(staged, target, "30", points, [], "", (FF, PROBE), **more)
        assert not list(staged.glob("cam2-*")) and target.is_file() and "\u2014" not in info["problem"]
        return info
    stop = threading.Event()
    stop.set()
    assert attempt(cancel=stop)["stopped"] and not out.exists()
    assert "clock record" in attempt(points=[])["problem"] and not out.exists()
    late = [[ZERO + 100 * 10**9, 0], [ZERO + 101 * 10**9, 1]]
    assert "did not run" in attempt(points=late)["problem"] and not out.exists()
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(b"from the old Teleprompter")
    assert "already has the name" in attempt()["problem"] and out.read_bytes() == b"from the old Teleprompter"


def test_no_second_camera(tmp_path):
    ask = lambda: fin.finish(tmp_path, tmp_path / "x.mp4", "30", POINTS, [], "", ("ffmpeg", "ffprobe"))
    assert ask() is None
    (tmp_path / "cam2.json").write_text("{}", encoding="utf-8")
    assert "recorded nothing" in ask()["problem"]


@needs_ffmpeg
def test_an_empty_or_torn_file_is_never_called_safe_and_no_ffmpeg_words_are_shown(tmp_path, marks, monkeypatch):
    true, camera, arrival = _camera(4)
    staged, target = _take(tmp_path, true, camera, arrival, seconds=4)
    ask = lambda: fin.finish(staged, target, "30", POINTS, [], "", (FF, PROBE))["problem"]
    (staged / "cam2.mkv").write_bytes(b"")
    assert ask() == "The second camera recorded nothing. The take itself is safe."
    (staged / "cam2.mkv").write_bytes(b"torn" * 99)
    assert ask() == "The second camera's recording could not be read. The take itself is safe."
    monkeypatch.setattr(fin, "_closed", lambda *_: (_ for _ in ()).throw(ValueError("[matroska @ 0x55] /home/x")))
    assert ask() == "The second camera's picture could not be prepared." + fin.KEPT
