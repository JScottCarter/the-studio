"""How far away things behind the person are. SPDX-License-Identifier: GPL-3.0-or-later

The room hardly changes while someone talks, so there is no depth for every frame: `measure` looks at the take once a
second, asks the depth model a few times for each place the camera stands, and combines the answers into one steady map.
The model (Depth Anything V2 Small) runs in the engine's Python: engines/takeeditor/depth_take.py --serve.
"""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import stat
import subprocess
import tempfile
from threading import Lock, Thread
import time

import cv2 as cv
import numpy as np

SCRIPT = Path(__file__).resolve().parents[2] / "engines" / "takeeditor" / "depth_take.py"
WIDE = 240                                  # width of the maps
SENT = 640                                  # width of the pictures the model gets
EVERY = 1.0                                 # seconds between two looks at the take
ENOUGH = 9                                  # answers for one place: more do not make the map any better
WAIT_START, WAIT_ONE = 240, 90              # seconds the model may take to load, and for one picture
NAMED = "studio_room_"                      # its folder in the temporary one, with a picture of the person in it
OLD = 24 * 3600                             # seconds after which such a folder was left by a Studio that was ended by force


class Room:
    """`at(k)`: the depth for frame k (from 1), as float32 from 0 (far) to 1 (near) at any small size, or None when it is not
    known, which means everything behind the person is equally out of focus."""

    def __init__(self, keys=()):
        self.keys = sorted(keys, key=lambda key: key[0])       # (frame, map); between two of them one fades into the other
        self.frames = [k for k, _ in self.keys]

    def at(self, k):
        if not self.keys: return None
        i = int(np.searchsorted(self.frames, k, "right"))
        if i == 0: return self.keys[0][1]
        (a, one), (b, two) = self.keys[i - 1], self.keys[min(i, len(self.keys) - 1)]
        if one is two or a == b: return one
        share = (k - a) / (b - a)
        return cv.addWeighted(one, 1 - share, two, share, 0)

    def look(self, k, image, person):
        """Called with every frame that is shown. Only the live view's room makes use of it."""

    def save(self, path):
        maps = {id(m): m for _, m in self.keys}
        order = list(maps)
        np.savez_compressed(path, frames=np.array(self.frames, np.int64), which=np.array([order.index(id(m)) for _, m in self.keys], np.int64),
                            maps=np.array([np.rint(m * 65535) for m in maps.values()], np.uint16))

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as f:
            maps = [m.astype(np.float32) / 65535 for m in f["maps"]]
            return cls([(int(k), maps[i]) for k, i in zip(f["frames"], f["which"])])


# ---- one place the camera stands

def _view(image, person):
    """A small grey picture, and where in it the background is (True)."""
    h = max(8, round(WIDE * image.shape[0] / image.shape[1]))
    grey = cv.cvtColor(cv.resize(image, (WIDE, h), interpolation=cv.INTER_AREA), cv.COLOR_BGR2GRAY).astype(np.float32)
    free = np.ones(grey.shape, bool)
    if person is not None:
        # the model's depth runs over the person's outline by a few pixels, so stay clear of it
        near = cv.dilate(cv.resize(person, (WIDE, h), interpolation=cv.INTER_AREA), np.ones((13, 13), np.uint8))
        free = near < .1
    free &= grey.mean(0) > 8                                    # a camera's black side bars
    return cv.GaussianBlur(grey, (0, 0), 2), free


def _moved(old, new):
    """Did the camera move, or much of the room change? The person and a change of light do not count."""
    (a, free), (b, also) = old, new
    if a.shape != b.shape: return True
    free = free & also
    if free.mean() < .08: return False                          # nothing to tell it by
    d = b * (a[free].mean() + 1) / (b[free].mean() + 1) - a
    if (np.abs(d[free]) > 20).mean() > .08: return True
    x, y = np.gradient(a, axis=1)[free], np.gradient(a, axis=0)[free]
    n = len(x) * .05                                            # a bare wall says nothing about small moves
    xy = (x * y).sum()
    shift = np.linalg.solve([[(x * x).sum() + n, xy], [xy, (y * y).sum() + n]], [(x * d[free]).sum(), (y * d[free]).sum()])
    return float(np.hypot(*shift)) > WIDE * .005


def _onto(depth, goal, where):
    """The model's scale floats: near and far mean something else in every answer. Brings `depth` onto `goal`'s scale."""
    x, y = depth[where], goal[where]
    if len(x) < 200: return depth
    keep = np.ones(len(x), bool)
    a, b = 1.0, 0.0
    for _ in range(4):
        u, v = x[keep], y[keep]
        # held toward "same scale" a little, for a room that is all one distance. A plain fit would shrink the range a
        # bit each time, which adds up when the camera moves a lot
        a = float(np.clip(np.sqrt((v.var() + 2e-4) / (u.var() + 2e-4)), .4, 2.5))
        b = float(v.mean() - a * u.mean())
        off = np.abs(a * x + b - y)
        keep = off <= max(.01, 2.5 * np.median(off))
    return a * depth + b


def _alike(one, two, where):
    """Do these show the same room?"""
    x, y = one[where], two[where]
    return len(x) >= 200 and np.mean((x - x.mean()) * (y - y.mean())) + 1e-4 > .6 * (x.std() * y.std() + 1e-4)


def _fill(depth, known):
    """Unknown places get the depth around them, from ever further away."""
    out = np.where(known, depth, 0).astype(np.float32)
    have = known.astype(np.float32)
    for size in (1, 2, 4, 8, 16, 32, 64, 128):
        weight = cv.GaussianBlur(have, (0, 0), size)
        near = cv.GaussianBlur(out * have, (0, 0), size) / np.maximum(weight, 1e-6)
        fill = (have < 1) & (weight > .02)
        out = np.where(fill, near, out)
        have = np.where(fill, 1, have).astype(np.float32)
        if have.all(): return out
    return np.where(have > 0, out, np.median(depth[known]) if known.any() else 0).astype(np.float32)


class _Place:
    def __init__(self, view, before=None):
        self.view = view
        # the map of the place before, for the same scale
        self.before = None if before is None else before.before if before.map is None else before.map
        self.seen = []                                          # (depth, where the background was)
        self.map = None

    def wants(self, view, looks):
        """Is another answer worth it, so many looks after the last? Soon at first, then further and further apart; and
        when the person has uncovered a part of the room that was never seen."""
        done = len(self.seen)
        if done >= ENOUGH * 2: return False
        if done == 0 or done < ENOUGH and looks >= done: return True
        return (view[1] & ~np.any([f for _, f in self.seen], 0)).mean() > .015

    def add(self, depth, view):
        self.seen.append((cv.resize(depth, view[1].shape[::-1], interpolation=cv.INTER_AREA).astype(np.float32), view[1]))
        self.map = self._combined()

    def _combined(self):
        # the answer with the middle spread is the one the others are brought onto
        spread = [float(np.std(d[f])) if f.any() else 0 for d, f in self.seen]
        goal, free = self.seen[int(np.argsort(spread)[len(spread) // 2])]
        if self.before is not None and self.before.shape == goal.shape and _alike(goal, self.before, free): goal = _onto(goal, self.before, free)
        maps = np.array([_onto(d, goal, f & free) for d, f in self.seen])
        known = np.array([f for _, f in self.seen])
        some = known.any(0)
        middle = np.zeros(goal.shape, np.float32)
        if some.any(): middle[some] = np.nanmedian(np.where(known, maps, np.nan)[:, some], 0)
        full = _fill(middle, some) if some.any() else np.median(maps, 0)
        return np.clip(cv.GaussianBlur(full.astype(np.float32), (0, 0), 1.5), 0, 1)


# ---- the model, in its own process

_cleared = False


def clear_old():
    """Remove what a crash left behind, once in a run: real folders of ours in the temporary folder, never through a link."""
    global _cleared
    if _cleared: return
    _cleared = True
    try:
        with os.scandir(tempfile.gettempdir()) as found: found = [f for f in found if f.name.startswith(NAMED)]
    except OSError: return
    for f in found:
        try:
            s = f.stat(follow_symlinks=False)
            link = getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT       # Windows has more kinds than symlinks
            if stat.S_ISDIR(s.st_mode) and not link and time.time() - s.st_mtime > OLD: shutil.rmtree(f.path, ignore_errors=True)
        except OSError: pass


class _Model:
    """start(argv) -> a process with stdin and stdout as pipes. argv is the script and its options, without the Python.
    Its stderr must not be a pipe nobody reads."""

    def __init__(self, start):
        self.folder = tempfile.TemporaryDirectory(prefix=NAMED, ignore_cleanup_errors=True)
        self.lines, self.ready, self.process, self.count = Queue(), False, None, 0
        try:
            self.process = start([str(SCRIPT), "--serve", "--size", str(SENT)])
            Thread(target=self._read, args=(self.process.stdout,), daemon=True).start()
        except BaseException:
            self.close()
            raise

    def _read(self, pipe):
        try:
            for line in pipe: self.lines.put(line.decode("utf-8", "replace") if isinstance(line, bytes) else line)
        except (OSError, ValueError): pass
        self.lines.put(None)

    def _answer(self, words, seconds, stop):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not (stop and stop.is_set()):
            try: line = self.lines.get(timeout=.1)
            except Empty: continue
            if line is None: break
            if line.startswith(words): return line
        raise RuntimeError("The depth model did not answer.")

    def depth(self, image, stop=None):
        """0 far to 1 near, or None if this picture did not work. Raises when the model is gone."""
        if not self.ready:
            self._answer(("READY",), WAIT_START, stop)
            self.ready = True
        self.count += 1
        base = Path(self.folder.name)
        sent, got = base / "view.jpg", base / f"{self.count}.png"
        h = round(SENT * image.shape[0] / image.shape[1] / 2) * 2
        ok, data = cv.imencode(".jpg", cv.resize(image, (SENT, h), interpolation=cv.INTER_AREA), [cv.IMWRITE_JPEG_QUALITY, 95])
        sent.write_bytes(data.tobytes())                        # not cv.imwrite: it fails in folders with other letters
        line = json.dumps({"image": str(sent), "out": str(got)}) + "\n"
        pipe = self.process.stdin
        try: pipe.write(line.encode("ascii"))
        except TypeError: pipe.write(line)
        pipe.flush()
        self._answer(("OK", "ERR"), WAIT_ONE, stop)
        # The file counts, not the word: a console that cannot spell the folder's name reports an error after saving
        if not got.exists(): return None
        depth = cv.imdecode(np.frombuffer(got.read_bytes(), np.uint8), cv.IMREAD_GRAYSCALE)
        got.unlink(missing_ok=True)
        return None if depth is None else depth.astype(np.float32) / 255

    def close(self):
        self.end()
        if self.process:
            try: self.process.wait(timeout=5)                   # it can hold a picture open until it is gone
            except Exception: pass
        self.folder.cleanup()

    def end(self):
        """Ended by force: it has nothing to save, and while it loads, which can take minutes, it does not listen."""
        try: self.process.kill()
        except Exception: pass


# ---- a recorded take

def _pictures(take, spans, every, stop):
    """(frame number, picture) about every so many seconds of the stretches."""
    from .grade import _HIDDEN, facts, programs
    ff, probe = programs()
    w, h, rate, seconds, _ = facts(take, probe)
    rate = float(rate)
    joined = []                                                 # stretches with little between them are read in one go
    for a, b in sorted(spans) if spans else [(1, max(1, round(seconds * rate)))]:
        if joined and a - joined[-1][1] < rate * every * 2: joined[-1][1] = max(b, joined[-1][1])
        else: joined.append([a, b])
    joined = [(max(1, a), min(b, round(seconds * rate))) for a, b in joined]
    high = round(SENT * h / w / 2) * 2
    total = sum(max(1, int((b - a) / rate / every) + 1) for a, b in joined)
    for a, b in joined:
        p = subprocess.Popen([ff, "-nostdin", "-v", "error", "-ss", f"{(a - 1) / rate:.4f}", "-t", f"{max(1, b - a + 1) / rate:.4f}", "-i", str(take),
                              "-map", "0:v:0", "-vf", f"select=isnan(prev_selected_t)+gte(t-prev_selected_t\\,{every - .01}),scale={SENT}:{high}",
                              "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, **_HIDDEN)
        try:
            i = 0
            while not (stop and stop.is_set()):
                data = p.stdout.read(SENT * high * 3)
                if len(data) < SENT * high * 3: break
                yield round(a + i * every * rate), total, np.frombuffer(data, np.uint8).reshape(high, SENT, 3)
                i += 1
        finally:
            p.kill()
            p.stdout.close()
            p.wait()


def measure(take, spans, person, start, stop=None, say=print):
    """The room behind the person for the stretches used: [(first frame, last frame), ...], counted from 1, or None for all.

    person: matte.Person or None. start: see _Model. Whatever goes wrong here, the video is still made: with the depth
    known so far, or with the same blur everywhere."""
    keys, model, place = [], None, None
    failed = last = 0
    try:
        model = _Model(start)
        if person: person.reset()
        for i, (k, total, image) in enumerate(_pictures(take, spans, EVERY, stop)):
            view = _view(image, person(image) if person else None)
            if place is None or _moved(place.view, view): place = _Place(view, place)
            if place.wants(view, i - last):
                depth = model.depth(image, stop)
                last = i
                if depth is not None: place.add(depth, view)
                else:
                    failed += 1
                    if failed > 5: raise RuntimeError("The depth model could not read the pictures.")
            keys.append((k, place))
            # one answer can take ten seconds without a graphics card: the count moves with each
            if last == i or len(keys) % 10 == 0: say(f"DEPTH {len(keys)} / {total}")
    except Exception as problem:
        if not (stop and stop.is_set()): say(f"DEPTH stopped: {problem}")
    finally:
        if model: model.close()
        if person: person.reset()
    room = Room([(k, p.map) for k, p in keys if p.map is not None])
    say(f"DEPTH the room is known, from {sum(len(p.seen) for p in {id(p): p for _, p in keys}.values())} pictures" if room.keys
        else "DEPTH not known: the same blur everywhere behind the person")
    return room


# ---- the live view

class Live(Room):
    """The same for a live camera. `look` hands over a picture now and then and returns at once; `at` gives the newest map.
    Until there is one, and if the model fails, the blur is the same everywhere. told: called from the thread when there is
    a new map. fade: seconds from one map to the next; 0 for a still picture."""

    def __init__(self, start, every=EVERY, fade=.6, told=None):
        super().__init__()
        self.every, self.fade, self.told = every, fade, told
        self.given, self.take = None, 0                         # the frame that was looked at last; which recording
        self.box, self.lock, self.busy, self.over = Queue(1), Lock(), False, False
        self.asked, self.old, self.new, self.since = -1e9, None, None, 0
        self.model = None
        self.thread = Thread(target=self._work, args=(start,), daemon=True, name="room")
        self.thread.start()

    def look(self, k, image, person, at_once=False):
        now = time.monotonic()
        if self.busy or self.over or person is None or now - self.asked < self.every and not at_once: return
        self.busy, self.asked, self.given = True, now, k
        self.box.put_nowait((cv.resize(image, (SENT, max(16, round(SENT * image.shape[0] / image.shape[1]))), interpolation=cv.INTER_AREA), person.copy()))

    def forget(self):
        """Another recording: what is known of the room is of no use."""
        with self.lock:
            self.old = self.new = None
            self.take += 1
        self.asked, self.given = -1e9, None

    def at(self, k=None):
        with self.lock: old, new, since = self.old, self.new, self.since
        if new is None or old is None: return new
        share = (time.monotonic() - since) / self.fade if self.fade else 1
        return new if share >= 1 else cv.addWeighted(old, 1 - share, new, share, 0)

    def _work(self, start):
        model, place, looks, known = None, None, 0, 0
        try:
            clear_old()
            if self.over: return
            model = self.model = _Model(start)
            while True:
                item = self.box.get()
                if item is None or self.over: break
                image, person = item
                view = _view(image, person)
                take = self.take
                if take != known: place, known = None, take
                if place is None or _moved(place.view, view): place = _Place(view, place)
                looks += 1
                if place.wants(view, looks):
                    looks = 0
                    depth = model.depth(image, self)
                    if depth is not None:
                        place.add(depth, view)
                        shown = self.at()
                        if shown is None: shown = np.zeros_like(place.map)      # from the same blur everywhere
                        elif shown.shape != place.map.shape: shown = cv.resize(shown, place.map.shape[::-1])
                        with self.lock:
                            if take == self.take: self.old, self.new, self.since = shown, place.map, time.monotonic()
                self.busy = False
                if self.told: self.told()
        except Exception: pass                                  # the view goes on with what it has
        finally:
            self.over = True
            if model: model.close()

    def is_set(self): return self.over                          # what _Model asks its `stop`

    def close(self):
        """Ends the model's process, here and now: when the app closes, the thread may not get another turn."""
        self.over = True
        if self.model: self.model.end()
        try: self.box.put_nowait(None)
        except Exception: pass
