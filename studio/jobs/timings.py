"""How long things take on this computer: the history behind ETA. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_jobs.md section 7. The engines print almost no estimates, so the host keeps its own:
`<data>/timings.json` holds, for each step of each kind of job, the seconds it took for each minute of take.

    {"version": 1, "steps": {"make_video/plan": {"per_minute": 41.2, "runs": 3}, ...}}

    clock = timings.Clock("make_video", minutes=2.1)
    clock.plan(["evaluate", "plan", "render_16x9", "check_16x9"])
    clock.start("evaluate")           # at each STEP
    clock.left()                      # seconds for the whole job still to come, or -1 when not known
    clock.record()                    # at DONE: the measured steps go into the history

First run on a computer: the READ ME's figure, three minutes for each minute of video with no look, shared
out over the steps below. Grading and depth use this machine's measurements only.

An estimate is never a promise: the window says "about".
"""
from datetime import datetime
import os
from pathlib import Path
import re
import threading
import time

from ..core import atomic, paths

VERSION = 1
# seconds for each minute of take, before anything has been measured here
FIRST_RUN = {
    "make_video/evaluate": 20.0, "make_video/plan": 40.0,
    "make_video/predict": 10.0,
    "make_video/render_16x9": 45.0, "make_video/render_9x16": 45.0,
    "make_video/check_16x9": 15.0, "make_video/check_9x16": 15.0,        # no look, both shapes: 180 = three minutes
    "check/check": 15.0,
    "podcast/voice": 90.0, "podcast/join": 4.0, "podcast/level": 4.0, "podcast/save": 6.0,
}
WEIGHT_NEW = 0.5                      # a new measurement counts as much as all the earlier ones together


def load(path=None):
    path = path or paths.timings_file()
    try:
        data = atomic.read_json(path, None)
    except (ValueError, OSError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("steps"), dict): data = {"version": VERSION, "steps": {}}
    return data


def per_minute(history, kind, key):
    """Seconds for each minute of take, for one step. None when nothing is known."""
    row = (history.get("steps") or {}).get("%s/%s" % (kind, key))
    if isinstance(row, dict) and isinstance(row.get("per_minute"), (int, float)) and row["per_minute"] > 0:
        return float(row["per_minute"])
    if key.startswith("again_"): return per_minute(history, kind, key[len("again_"):])      # a second video takes as long as the first
    return FIRST_RUN.get("%s/%s" % (kind, key))


def save(kind, measured, minutes, path=None):
    """Mix measured step times (seconds) into the history. Returns the history, or None when nothing was kept."""
    if not minutes or minutes <= 0 or not measured: return None
    path = path or paths.timings_file()
    history = load(path)
    for key, seconds in measured.items():
        if seconds is None or seconds <= 0: continue
        name, new = "%s/%s" % (kind, key), seconds / minutes
        row = history["steps"].get(name)
        if isinstance(row, dict) and isinstance(row.get("per_minute"), (int, float)) and row["per_minute"] > 0:
            row = {"per_minute": round(row["per_minute"] * (1 - WEIGHT_NEW) + new * WEIGHT_NEW, 2), "runs": int(row.get("runs", 1)) + 1}
        else:
            row = {"per_minute": round(new, 2), "runs": 1}
        history["steps"][name] = row
    history["version"] = VERSION
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic.write_json(path, history, keep_bak=False)
    except OSError:
        return None
    return history


def previous_grade(job):
    """Older Studio grouped depth and grading. Recover just the grade from a local finished run."""
    root = Path(job["project"])
    try:
        index = atomic.read_json(str(root / "project.json"))
        entry = next(e for e in index["edits"] if e["folder"] == index["kept_edit"])
        jid = entry["job"]
        if entry["status"] != "done" or not re.fullmatch(r"[\w-]+", jid):
            return
        folder = root / "jobs" / jid
        old = atomic.read_json(str(folder / "job.json"))
        if old["status"] != "done" or old["params"]["take"] != job["params"]["take"]:
            return
        if old["tools"].get("cache") != job["tools"].get("cache"):
            return
        start = None
        with (folder / "events.log").open(encoding="utf8") as events:
            for line in events:
                match = re.search(r" < SUB 0/0 applying the look .*? to the (\d+) s of the take", line)
                if match:
                    start = datetime.fromisoformat(line.split()[0])
                    length = int(match[1])
                elif start and " < STEP " in line and "Making the " in line:
                    elapsed = (datetime.fromisoformat(line.split()[0]) - start).total_seconds()
                    if length and elapsed > 0:
                        return elapsed * 60 / length
    except (OSError, StopIteration, ValueError, TypeError, KeyError, AttributeError):
        return


class Clock:
    """The steps of one job: which are planned, which has started and when."""

    def __init__(self, kind, minutes=None, history=None, path=None, now=time.monotonic):
        self.kind, self.minutes, self.path, self.now = kind, minutes, path, now
        self.history = history if history is not None else load(path)
        self.keys, self.current, self.began = [], None, None
        self.measured = {}
        self._lock = threading.RLock()
        self._sample = self._prediction = self._rate = None

    def plan(self, keys):
        self.keys = list(keys)

    def set_minutes(self, minutes):
        with self._lock:
            if minutes and minutes > 0: self.minutes = minutes

    def _close(self):
        if self.current is not None and self.began is not None:
            self.measured[self.current] = self.measured.get(self.current, 0.0) + (self.now() - self.began)

    def start(self, key, later=None):
        """A step has started. `later` are the planned steps still to come after it."""
        with self._lock:
            self._close()
            self.current, self.began = key, self.now()
            self._sample = self._prediction = self._rate = None
            if later is not None: self.keys = [key] + list(later)

    def progress(self, done, total):
        """Predict from actual work, excluding startup. Give more weight to recent throughput."""
        with self._lock:
            if not 0 < done <= total:
                return
            now = self.now()
            if self._sample:
                last, count, size = self._sample
                if size == total and done > count and now > last:
                    rate = (now - last) / (done - count)
                    self._rate = rate if self._rate is None else 0.65 * rate + 0.35 * self._rate
                    self._prediction = now + (total - done) * self._rate
            self._sample = now, done, total

    def left(self):
        """Never report just the later steps while this one is still running."""
        with self._lock:
            if not self.minutes or self.current is None: return -1
            now, total = self.now(), 0.0
            for key in self.keys:
                if key == self.current and self._prediction is not None:
                    need = self._prediction - now
                else:
                    if key.startswith("cached_") and key != self.current: continue          # used again: seconds
                    rate = per_minute(self.history, self.kind, key)
                    if rate is None: return -1
                    need = rate * self.minutes
                    if key == self.current:
                        need -= now - self.began + self.measured.get(key, 0.0)
                if need <= 0: return -1
                total += need
            return max(1, round(total))

    def record(self):
        """Keep cached reads out of the estimates for a full analysis."""
        with self._lock:
            self._close()
            self.current = self.began = None
            measured = {k: v for k, v in self.measured.items() if not k.startswith("cached_")}
            return save(self.kind, measured, self.minutes, self.path)
