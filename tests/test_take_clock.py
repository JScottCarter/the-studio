"""Offline checks of the take's clocks and of the repaired sound. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import shutil
import subprocess

import numpy as np
import pytest

from studio.rooms import take_clock as clock
from studio.rooms import take_repair as repair
from studio.rooms.take_clock import ClockLog, analyse, seconds

TOOLS = (shutil.which("ffmpeg"), shutil.which("ffprobe"))
media = pytest.mark.skipif(not all(TOOLS), reason="needs ffmpeg and ffprobe")
BASE = 7_000_000_000_000        # perf_counter_ns does not begin at zero
RATE = 48000


class Room:
    """A camera and a microphone in true seconds. The recorder is started at 2.0."""

    def __init__(self, length=20, mic=1.98, ppm=0, lost=(), stalls=(), jitter=.004, fps=30, camera_ppm=0,
                 slow=(), unlogged=(), unsaved=(), seed=1, first=0, blind=False, wave=False):
        rng = self.rng = np.random.default_rng(seed)
        self.mic, self.ppm, self.camera_ppm, self.lost, self.stalls, self.slow = mic, ppm, camera_ppm, lost, stalls, slow
        shots = np.arange(0, length + 3, 1 / fps)
        shots = shots + (.004 * np.sin(np.arange(len(shots)) * 1.7) if wave else rng.uniform(-jitter, jitter, len(shots)))
        delivered = shots + .001 + rng.exponential(.002, len(shots))
        own = np.round((shots * (1 + camera_ppm / 1e6) + 500) * 1e6).astype(np.int64)
        seen = self.ui(delivered)
        begin = int(np.searchsorted(delivered, 2.0)) + first
        self.begin = begin
        # None: the microphone opens with the first picture.
        self.mic = mic = shots[begin] if mic is None else mic
        saved = np.array([i for i in range(begin, np.searchsorted(shots, 2 + length)) if i - begin not in unsaved])
        self.pts = np.round((own[saved] - own[saved[0]]) / 1000) / 1000
        self.first = shots[saved[0]]
        reads = mic + np.cumsum(rng.uniform(.01, .04, int((length + 3) / .025)))
        reads = np.unique(self.ui(reads))
        reads = reads[reads < length + 2.03]
        self.counts = np.array([self.heard(t) for t in reads])
        self.samples = int(self.counts[-1]) // 1024 * 1024
        rows = [(t, "c", -1 if blind else own[i]) for i, t in enumerate(seen) if i - begin not in unlogged]
        rows += [(t + rng.exponential(.0003), "s", n) for t, n in zip(reads, self.counts)]
        rows += [(2.0 - 1e-6, "e", 0)]
        self.rows = sorted(rows, key=lambda r: r[0])

    def ui(self, times):
        times = np.array(times)
        for start, long in self.stalls:
            held = (times > start) & (times < start + long)
            times[held] = start + long + np.arange(held.sum()) * 1e-5
        return times

    def heard(self, now):
        """Samples read by `now`; the driver hands them over every 10 ms."""
        t = np.floor((now - self.mic) / .01) * .01
        for start, long, late in self.slow:         # delivered late, and caught up
            if start < now < start + long:
                t -= late * (1 - (now - start) / long)
        return max(0, round((t - sum(min(gap, max(0, t + self.mic - at)) for at, gap in self.lost)) * RATE * (1 + self.ppm / 1e6)))

    def true_time(self, n):
        """When sample(s) n were really heard."""
        t = self.mic + np.asarray(n) / (RATE * (1 + self.ppm / 1e6))
        for at, gap in self.lost:
            t = np.where(t >= at, t + gap, t)
        return t

    def write(self, log):
        for t, kind, value in self.rows:
            ns = BASE + round(t * 1e9)
            if kind == "c":
                log.camera(int(value), ns)
            elif kind == "s":
                log.sound(int(value), ns)
            else:
                log.event("record", ns)
        return log

    def timing(self, tmp_path):
        log = self.write(ClockLog(tmp_path / "clock.jsonl"))
        log.close()
        timing = analyse(ClockLog.read(log.path), self.pts.tolist(), self.samples)
        assert json.loads(json.dumps(timing)) == timing
        assert timing["camera_delay"] is None
        return timing

    def errors(self, timing):
        """How wrong the timing would place samples all along the take, in seconds."""
        n = np.linspace(0, self.samples - 1, 400).astype(int)
        placed = timing["start_offset"] + n / RATE / (1 + timing["drift_ppm"] / 1e6)
        for gap in timing["gaps"]:
            placed = placed + np.where(n >= gap["at_sample"], gap["seconds"], 0)
        near = np.zeros(len(n), dtype=bool)
        for gap in timing["gaps"]:              # the block that was being read may lie on either side
            near |= abs(n - gap["at_sample"]) < .05 * RATE
        return abs(placed - (self.true_time(n) - self.first) * (1 + self.camera_ppm / 1e6))[~near].max()


CASES = {
    "normal": dict(mic=None),
    "mic 0.6 s early": dict(mic=1.4),
    "mic 0.2 s late": dict(mic=2.2),
    "0.3 s lost": dict(lost=[(7, .3)]),
    "two gaps": dict(lost=[(6, .12), (13, .4)]),
    "two gaps close together": dict(lost=[(6, .12), (7.1, .05)]),
    "10 min +500 ppm": dict(length=600, ppm=500),
    "10 min -500 ppm": dict(length=600, ppm=-500),
    "10 min, gap and drift": dict(length=600, ppm=300, mic=1.5, lost=[(200, .2)], stalls=[(100, 1), (400, .7)]),
    "camera clock off too": dict(length=600, ppm=100, camera_ppm=-150),
    "1 s stall": dict(mic=None, stalls=[(8, 1.0)]),
    "5 s standstill": dict(length=30, mic=None, stalls=[(8, 5.0)], lost=[(10, 3.0)]),        # the microphone's buffer holds 2 s
    "11 s standstill": dict(length=40, mic=None, stalls=[(8, 11.0)], lost=[(10, 9.0)]),
    "slow catching up": dict(mic=None, slow=[(6, 6, .2)]),
    "stall while starting": dict(stalls=[(1.999, .5)], mic=1.4),
    "regular camera": dict(mic=None, jitter=0),
    "regular camera, stall while starting": dict(jitter=0, stalls=[(1.95, .6)]),
    "recorder begins 9 pictures late": dict(first=9),
    "pictures not in the log": dict(mic=None, unlogged=(0, 1, 2, 50, 51, 200)),
    "pictures not in the file": dict(mic=None, unsaved=(3, 90, 91, 92)),
    "60 fps": dict(mic=None, fps=60, jitter=.002),
}
LEFT_ALONE = {"normal", "1 s stall", "slow catching up", "regular camera", "60 fps", "pictures not in the log",
              "pictures not in the file"}


@pytest.mark.parametrize("name", CASES)
def test_clocks(tmp_path, name):
    room = Room(**CASES[name])
    timing = room.timing(tmp_path)
    wrong = room.errors(timing)
    print(f"{name}: {wrong * 1000:.1f} ms, stated {timing['uncertainty'] * 1000:.1f} ms, drift {timing['drift_ppm']}, "
          f"gaps {[(g['at'], g['seconds']) for g in timing['gaps']]}")
    assert timing["usable"]
    assert wrong < .012
    assert len(timing["gaps"]) == len(room.lost)
    for gap, (at, long) in zip(timing["gaps"], room.lost):
        assert abs(gap["seconds"] - long) < .01 and abs(gap["at"] + room.first - at) < .06
    assert abs(timing["drift_ppm"] - (room.ppm - CASES[name].get("camera_ppm", 0))) < 15
    assert timing["needs_repair"] == (name not in LEFT_ALONE)
    # Marks made on the same clock land on the picture.
    ns = BASE + round((room.first + 10) * 1e9)
    assert abs(seconds(timing, ns) - 10) < .012
    assert seconds(timing, BASE) == 0
    points = timing["clock_points"]
    assert len(points) >= 2 and all(a[0] < b[0] and a[1] < b[1] for a, b in zip(points, points[1:]))


@pytest.mark.parametrize("jump", [.3, .6, -.4])
def test_a_camera_clock_that_jumps_is_told(tmp_path, jump):
    room = Room(length=30, mic=None)
    room.rows = [(t, k, v + round(jump * 1e6) if k == "c" and t > 12 else v) for t, k, v in room.rows]
    room.pts = room.pts + np.where(room.pts > 12 - room.first, jump, 0)
    room.pts = room.pts[np.r_[True, np.diff(np.maximum.accumulate(room.pts)) > 0]]
    timing = room.timing(tmp_path)
    assert not timing["usable"] and not timing["needs_repair"] and timing["problems"]


@pytest.mark.parametrize("fps, ppm", [(25, 59.24), (25, -40), (25, 71), (60, 33), (30, -65)])
def test_a_camera_as_even_as_a_clock(tmp_path, fps, ppm):
    """Capture cards. Rounded to milliseconds, one picture looks like the next, and the sound was moved by seconds."""
    for seed, length in enumerate((12, 30, 60)):
        room = Room(length=length, mic=1.9, jitter=0, fps=fps, seed=seed, camera_ppm=ppm)
        timing = room.timing(tmp_path)
        assert timing["usable"] and room.errors(timing) < .03, (length, timing["start_offset"], timing["problems"])


@pytest.mark.parametrize("stall", [1, 3, 5])
def test_a_computer_that_is_busy_at_stop(tmp_path, stall):
    for seed in range(6):
        room = Room(length=22, mic=1.4, jitter=.002, seed=seed, stalls=[(24 - .1 * (seed + 2) * stall, stall)])
        room.rows = [r for r in room.rows if r[0] > 1.95 and (r[1] != "c" or r[2] / 1e6 - 500 < 24.3)]
        timing = room.timing(tmp_path)
        assert timing["usable"] and room.errors(timing) < .03, (seed, timing["problems"])


def test_every_seed_is_calm(tmp_path):
    for seed in range(5):
        room = Room(mic=None, length=30, seed=seed, stalls=[(5, .8), (20, .4)])
        timing = room.timing(tmp_path / str(seed)) if (tmp_path / str(seed)).mkdir() is None else None
        assert not timing["gaps"] and not timing["needs_repair"] and room.errors(timing) < .012


def test_a_loss_seen_by_two_reads_is_one(tmp_path):
    for seed in range(8):
        (tmp_path / str(seed)).mkdir()
        room = Room(seed=seed, lost=[(7, .08)])
        timing = room.timing(tmp_path / str(seed))
        assert len(timing["gaps"]) == 1 and room.errors(timing) < .012


def test_no_note_of_the_start(tmp_path):
    room = Room(jitter=0, mic=None)
    data = room.write(ClockLog(tmp_path / "c")).data() | {"events": []}
    keep = data["camera"][:, 1] >= BASE + 2_000_000_000
    timing = analyse(data | {"camera": data["camera"][keep]}, room.pts.tolist(), room.samples)
    assert timing["usable"] and not timing["needs_repair"]


def test_picture_facts():
    times = np.arange(600) / 30
    assert clock._picture(np.round(times, 3))[0]["rate"] == "30"
    assert clock._picture(np.round(times * 1.001, 3))[0]["rate"] == "30000/1001"
    assert clock._picture(np.round(np.arange(600) / 25, 3))[0]["rate"] == "25"
    assert clock._picture(np.round(np.arange(600) / 27.3, 3))[0]["rate"].startswith("27.3")
    facts = clock._picture(np.round(np.delete(times, [30, 31]), 3))[0]
    assert facts["rate"] == "30" and facts["longest_gap"] == .1
    (at, long), = facts["missing"]
    assert abs(at - 1) < .002 and abs(long - 2 / 30) < .002
    # A camera that slows down in the dark is not losing pictures.
    dark = np.r_[np.arange(300) / 30, 10 + np.arange(300) / 15]
    assert not clock._picture(np.round(dark, 3))[0]["missing"]


def test_not_enough_evidence(tmp_path):
    room = Room()
    empty = ClockLog.read(tmp_path / "missing.jsonl")
    assert empty["events"] == [] and len(empty["camera"]) == len(empty["sound"]) == 0
    for data in (empty, {}, room.write(ClockLog(tmp_path / "x")).data() | {"sound": []},
                 Room(blind=True).write(ClockLog(tmp_path / "y")).data()):
        timing = analyse(data, room.pts.tolist(), room.samples)
        assert not timing["usable"] and not timing["needs_repair"] and timing["problems"]
        assert seconds(timing, BASE) is None
        json.dumps(timing)
    data = room.write(ClockLog(tmp_path / "z")).data()
    assert not analyse(data, [], 0)["usable"] and not analyse(data, [1.0] * 9, room.samples)["usable"]
    other = np.cumsum(np.random.default_rng(5).uniform(.02, .05, 500))
    assert not analyse(data, other.tolist(), room.samples)["usable"]


def test_journal_after_a_crash(tmp_path):
    room = Room(mic=1.4)
    log = ClockLog(tmp_path / "clock.jsonl")
    everything = room.rows
    for i in range(0, len(everything), 60):
        room.rows = everything[i:i + 60]
        room.write(log)
        log.flush()
    whole = ClockLog.read(log.path)
    assert all(np.array_equal(whole[k], log.data()[k]) for k in ("camera", "sound"))
    assert whole["events"] == log.data()["events"]
    raw = log.path.read_bytes()
    log.path.write_bytes(raw[:-15])
    cut = ClockLog.read(log.path)
    less = [len(whole[k]) - len(cut[k]) for k in ("camera", "sound")]
    assert min(less) >= 0 and 0 < sum(less) <= 60
    timing = analyse(cut, room.pts.tolist(), room.samples)
    assert timing["usable"] and room.errors(timing) < .012
    # Half of the notes still correct the start, and say that they end early.
    log.path.write_bytes(raw[:len(raw) // 2])
    timing = analyse(ClockLog.read(log.path), room.pts.tolist(), room.samples)
    assert timing["usable"] and room.errors(timing) < .012 and "stop before" in timing["problems"][0]
    # Writing goes on after a line that a crash cut short.
    again = ClockLog(log.path)
    again.event("text", 5, 1.5)
    again.close()
    assert ClockLog.read(log.path)["events"][-1] == ["text", 5, 1.5]
    log.close()


def test_failed_write_is_kept_once(tmp_path, monkeypatch):
    log = ClockLog(tmp_path / "clock.jsonl")
    log.sound(1, 1)
    log.flush()
    log.sound(2, 2)
    monkeypatch.setattr(clock.os, "fsync", lambda _: (_ for _ in ()).throw(OSError("full")))
    for _ in range(2):
        with pytest.raises(OSError):
            log.flush()
    monkeypatch.undo()
    log.event("stop", 3)
    log.close()
    data = ClockLog.read(log.path)
    assert data["sound"].tolist() == [[1, 1], [2, 2]] and data["events"] == [["stop", 3]]


# Real files: a white picture and a beep at every whole second.

def make(tmp_path, codec, **options):
    room = Room(wave=True, **options)
    n = np.arange(room.samples)
    tone = (12000 * np.sin(n * .13) * (room.true_time(n) % 1 < .06)).astype("<i2")
    source, sound = tmp_path / "capture.mkv", tmp_path / "sound.raw"
    sound.write_bytes(tone.tobytes())
    frames = np.zeros((len(room.pts), 48 * 64), dtype=np.uint8)
    frames[(room.first + room.pts) % 1 < .1] = 255
    b = room.begin
    uneven = f"settb=1/1000,setpts='round(1000*(N/30+0.004*(sin((N+{b})*1.7)-sin({b}*1.7))))'"
    subprocess.run([TOOLS[0], "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "64x48", "-r", "30",
                    "-i", "pipe:0", "-f", "s16le", "-ar", "48000", "-ac", "1", "-i", str(sound), "-map", "0:v",
                    "-map", "1:a", "-vf", uneven, "-fps_mode", "passthrough", "-enc_time_base", "1/1000",
                    "-c:v", "mpeg4", "-q:v", "3", "-c:a", codec, str(source)], input=frames.tobytes(), check=True)
    return room, source


def distances(movie, zero):
    """[flash, beep - flash, beep - the whole second it was heard at] by decoding both. Zero: the first picture's time."""
    seen = repair.measure(movie, TOOLS)
    raw = subprocess.run([TOOLS[0], "-v", "error", "-i", str(movie), "-map", "0:v", "-fps_mode", "passthrough", "-f",
                          "rawvideo", "-pix_fmt", "gray", "-s", "64x48", "-"], capture_output=True, check=True).stdout
    bright = np.frombuffer(raw, np.uint8).reshape(-1, 48 * 64).mean(axis=1) > 128
    flashes = np.array(seen["video"])[np.flatnonzero(bright[1:] & ~bright[:-1]) + 1]
    raw = subprocess.run([TOOLS[0], "-v", "error", "-i", str(movie), "-map", "0:a", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    loud = np.flatnonzero(abs(np.frombuffer(raw, "<i2").astype(int)) > 3000)
    beeps = seen["sound_start"] + loud[np.r_[True, np.diff(loud) > 9600]] / RATE
    near = [beeps[abs(beeps - f).argmin()] for f in flashes]
    return np.array([(f, b - f, b + zero - round(b + zero)) for f, b in zip(flashes, near)])


FAULTS = {
    "early": dict(length=7, mic=1.4),
    "late": dict(length=7, mic=2.35),
    "early, lost and drifting": dict(length=26, mic=1.4, lost=[(12.3, .3), (20.6, .2)], ppm=2000, stalls=[(16, 1)]),
    "slow clock": dict(length=26, ppm=-2000),
}


@media
@pytest.mark.parametrize("codec,name", [("flac", name) for name in FAULTS] + [
    ("aac", "early"), ("aac", "early, lost and drifting")])
def test_repaired_movie(tmp_path, codec, name):
    room, source = make(tmp_path, codec, **FAULTS[name])
    before = source.read_bytes()
    pts, samples, rate, channels = repair.probe(source, TOOLS)
    assert np.allclose(np.array(pts) - pts[0], room.pts, atol=.0011) and (rate, channels) == (RATE, 1)
    assert abs(samples - room.samples) <= 1024
    log = room.write(ClockLog(tmp_path / "clock.jsonl"))
    timing = analyse(log.data(), pts, samples, rate)
    assert timing["usable"] and timing["needs_repair"], timing
    result = repair.save(source, tmp_path / "take.mp4", timing, TOOLS)
    apart = distances(tmp_path / "take.mp4", room.first)
    print(f"{codec} {name}: " + ", ".join(f"{1000 * d:+.1f} ms at {t:.0f} s" for t, d, _ in apart[[0, len(apart) // 2, -1]]),
          f"worst {1000 * abs(apart[:, 1]).max():.1f} ms, sound itself {1000 * abs(apart[:, 2]).max():.1f} ms, ends {result['start_difference']} {result['end_difference']}")
    # A flash can only be seen from the next picture on, 1/30 s later at most.
    assert len(apart) >= room.pts[-1] - 1 and abs(apart[:, 1]).max() < .04
    assert abs(apart[:, 2]).max() < .008
    assert result["repaired"] and abs(result["start_difference"]) < .05 and abs(result["end_difference"]) < .05
    assert abs(result["picture_start"]) < .001 and source.read_bytes() == before


@media
@pytest.mark.parametrize("codec", ["flac", "aac"])
def test_correct_take_is_left_alone(tmp_path, codec):
    room, source = make(tmp_path, codec, length=6, mic=None)
    pts, samples, rate, _ = repair.probe(source, TOOLS)
    timing = analyse(room.write(ClockLog(tmp_path / "c")).data(), pts, samples, rate)
    # An ordinary AAC file in Matroska begins 21 ms early, which is its encoder's lead-in.
    assert timing["usable"] and not timing["needs_repair"], timing
    result = repair.save(source, tmp_path / "take.mp4", timing, TOOLS)
    assert not result["repaired"] and abs(distances(tmp_path / "take.mp4", room.first)[:, 1]).max() < .04

    def packets(file):
        return subprocess.run([TOOLS[0], "-v", "error", "-i", str(file), "-map", "0:a" if codec == "aac" else "0:v", "-c",
                               "copy", "-f", "md5", "-"], capture_output=True, check=True).stdout
    assert packets(source) == packets(tmp_path / "take.mp4")


@media
def test_nothing_half_done_is_left(tmp_path):
    room, source = make(tmp_path, "flac", length=6, mic=1.4)
    pts, samples, rate, _ = repair.probe(source, TOOLS)
    good = analyse(room.write(ClockLog(tmp_path / "c")).data(), pts, samples, rate)
    movie = tmp_path / "take.mp4"
    for timing in (good, None):
        with pytest.raises(repair.Cancelled):
            repair.save(source, movie, timing, TOOLS, cancel=lambda: True)
        assert not movie.exists()
    calls = []
    with pytest.raises(repair.Cancelled):       # after the first look, while the sound is being written
        repair.save(source, movie, good, TOOLS, cancel=lambda: calls.append(1) or movie.exists() or len(calls) > 3)
    assert not movie.exists()
    (tmp_path / "broken.mkv").write_bytes(source.read_bytes()[:3000])
    with pytest.raises(ValueError):
        repair.save(tmp_path / "broken.mkv", movie, good, TOOLS)
    assert not movie.exists()
    movie.write_bytes(b"another take")
    with pytest.raises(ValueError):
        repair.save(source, movie, good, TOOLS)
    assert movie.read_bytes() == b"another take"


@media
def test_very_many_gaps(tmp_path):
    room, source = make(tmp_path, "flac", length=8, mic=1.98)
    pts, samples, rate, _ = repair.probe(source, TOOLS)
    timing = analyse(room.write(ClockLog(tmp_path / "c")).data(), pts, samples, rate)
    timing.update(needs_repair=True, gaps=[dict(at_sample=i * 380, at=0, seconds=.002) for i in range(1, 1000)])
    result = repair.save(source, tmp_path / "take.mp4", timing, TOOLS)
    assert abs(result["end_difference"]) < .05
