"""A moving picture with a look on it, before and after. SPDX-License-Identifier: GPL-3.0-or-later

LookView shows frames of a recording (show_take) or of a camera (show_frame), drawn by the same chain as the finished
video. One thread does the work, and only the newest frame and the newest slider values count: nothing queues up, and the
window never waits. While it is out of sight it does nothing, and the model for the depth is not kept in memory.

A live camera needs four lines:

    self.look = LookView(self)                                         # a widget; put it where the picture is
    self.look.set_tools(services.setup.tools())                        # once: where the blur's part is
    self.look.set_look(settings, beauty=20, style="Dramatic")          # at the start, and whenever a slider moves
    self.look.show_frame(bgr)                                          # each frame: a numpy picture (or frame_of(QImage))

and close_view() when its window closes. show_frame only notes the picture down, so it may be called for every frame. The
array must not be written to afterwards.
"""
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
from threading import Condition, Lock, Thread
from time import monotonic

import numpy as np
from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from studio.look import PersonLost, spec

LONG = 960                                  # the longer side of the largest picture that is drawn
STEP = 160                                  # a small window gets a smaller one, in these steps: less work
MOST = 30                                   # pictures a second, also for a recording that has 60
SLOW = .6                                   # below this share of the pictures the person is told
NO_PART = ("Background blur is not shown, because the part that finds you in the picture is missing. "
           "You can get it in Settings, under The Studio's parts.")
NO_START = "Background blur is not shown, because the part that finds you in the picture did not start on this computer."
TOO_SLOW = "This computer cannot show the preview at full speed, so it shows fewer pictures. The finished video has them all."
UNREADABLE = "This recording could not be opened for the preview."


def frame_of(image):
    """A QImage as the picture show_frame wants."""
    image = image.convertToFormat(QImage.Format_BGR888)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 3] \
        .reshape(image.height(), image.width(), 3).copy()


def picture_of(bgr):
    h, w = bgr.shape[:2]
    return QImage(np.ascontiguousarray(bgr).data, w, h, w * 3, QImage.Format_BGR888).copy()


def smaller(bgr, long=LONG):
    import cv2 as cv                        # here and below: loaded with the first picture, not when the app starts
    h, w = bgr.shape[:2]
    k = long / max(w, h)
    return bgr if k >= 1 else cv.resize(bgr, (round(w * k / 2) * 2, round(h * k / 2) * 2), interpolation=cv.INTER_AREA)


def _as_hd():
    """BGR that was read with the colour rule of old television, to BGR read with the one of HD."""
    def rule(red, blue):
        green = 1 - red - blue
        return np.array([[blue, green, red], [.5, -.5 * green / (1 - blue), -.5 * red / (1 - blue)],
                         [-.5 * blue / (1 - red), -.5 * green / (1 - red), .5]])
    return np.linalg.inv(rule(.2126, .0722)) @ rule(.299, .114)


class TakeFrames:
    """The frames of a recording by number, from 0. `probe` (ffprobe) tells how its colours are stored. `fix(i, image)` may
    change a full-size frame in place before anything else."""

    def __init__(self, path, probe=None, fix=None):
        import cv2 as cv
        self.cv, self.video = cv, cv.VideoCapture(str(path))
        self.count, self.fps = int(self.video.get(cv.CAP_PROP_FRAME_COUNT)), self.video.get(cv.CAP_PROP_FPS)
        if not self.video.isOpened() or self.count < 1: raise ValueError(UNREADABLE)
        if not 1 <= self.fps <= 240: self.fps = 30.0
        self.fix, self.next, self.colours, self.long = fix, 0, None, LONG
        if probe:
            from studio.look import grade
            # OpenCV reads a large recording without a note about its colors the old way; grade.py reads it as HD
            large = min(self.video.get(cv.CAP_PROP_FRAME_WIDTH), self.video.get(cv.CAP_PROP_FRAME_HEIGHT)) > 576
            try:
                if large and grade.facts(path, probe)[-1] in (None, "", "unknown"): self.colours = _as_hd()
            except Exception: pass

    def read(self, i):
        """Frame i, small, or None past the end."""
        if not self.next <= i <= self.next + 2 * self.fps:
            self.video.set(self.cv.CAP_PROP_POS_FRAMES, i)
            self.next = i
        while self.next < i:
            if not self.video.grab(): return None
            self.next += 1
        ok, image = self.video.read()
        if not ok: return None
        self.next += 1
        if self.fix: self.fix(i, image)
        image = smaller(image, self.long)
        return image if self.colours is None else self.cv.transform(image, self.colours)

    def close(self):
        self.video.release()


class Face:
    """The skin and light of the face for the preview: the finished video's own (studio/look/face.py), with a face looked
    for a few times a second."""
    EVERY = 8

    def __init__(self):
        self.want, self.detector, self.last, self.box, self.fps, self.change = (0, False, False), None, None, None, 30.0, None

    def on(self):
        return any(self.want)

    def forget(self):
        self.last = self.change = None

    def __call__(self, k, image):
        from studio.faces import track_face
        from studio.look import face
        if self.last is None or not self.last <= k < self.last + self.EVERY:
            if self.detector is None: self.detector = track_face.make_detector()
            raw, was = track_face.detect_raw(self.detector, image), self.box if self.last is not None else None
            box = track_face.correct_box(*raw[:4], image.shape[1], image.shape[0]) if raw else None
            self.box = tuple(round((a + b) / 2) for a, b in zip(box, was)) if box and was else box
            self.last = k
        if self.box is None: return
        if self.change is None: self.change = face.Face(None, self.fps, 960)     # 960: the track is in this picture's own pixels
        self.change.beauty, self.change.glamour, self.change.fill = self.want
        self.change.track = [dict(zip("xywh", self.box), f=k)]
        self.change(k, image)


class _Painter(Thread):
    """Everything slow. The window writes down what it wants under `turn`; this takes the newest of it. While one picture is
    drawn, a helper already reads the next one and finds the person in it: that is half of the work."""

    def __init__(self, view):
        super().__init__(daemon=True, name="look view")
        self.view, self.turn = view, Condition()
        self.ended = self.seen_by_person = False
        self.new_take = self.goto = self.new_look = self.new_frame = None    # what is asked for and not done yet
        self.playing = False
        self.tools = {}
        self.frames = self.chain = self.person = self.room = None
        self.depth = self.room_gone = None                                   # of a room that was closed: its last map, and its thread
        self.again = self.resized = False                                    # draw once more; the picture's place has another size
        self.going = None                                                    # the frame a jump goes to
        self.person_problem = ""
        self.settings, self.face = spec.clean({}), Face()
        self.raw, self.seen, self.k = None, None, 0                          # the picture in sight
        self.helper, self.ahead = None, None                                 # ahead: a Future of the next (k, raw, seen)
        self.asked, self.cycle = 0.0, 0.0
        self.pace(0)

    # ---- asked by the window
    def ask(self, **what):
        with self.turn:
            for name, value in what.items(): setattr(self, name, value)
            self.turn.notify()

    # ---- the thread
    def run(self):
        self.helper = ThreadPoolExecutor(1, thread_name_prefix="look ahead")
        while True:
            with self.turn:
                while not self.ended and (not self.seen_by_person or not self._due()):
                    if not self.seen_by_person: self._close_room()
                    self.turn.wait(self._delay())
                if self.ended: break
                take, self.new_take = self.new_take, None
                goto, self.goto = self.goto, None
                look, self.new_look = self.new_look, None
                frame, self.new_frame = self.new_frame, None
                playing, asked, again, self.again = self.playing, self.asked, self.again, False
                resized, self.resized = self.resized, False
            # between two jumps, so it never takes the place of one
            if resized and goto is None and take is None and self.frames and self.frames.long != self.view.long: goto = self.k
            if again and look is None: look = self.settings, self.face.want
            t = monotonic()
            try: self._work(take, goto, look, frame, playing, asked)
            except PersonLost: self._person_lost()
            except Exception as problem:
                self.view._tell(str(problem) if isinstance(problem, ValueError) else "The preview stopped at this picture.")
                self._drop_ahead(); self._stop_playing()
            self.cycle = monotonic() - t
            # the window needs its turn too, most of all on a slow computer
            with self.turn:
                if not self.ended and playing: self.turn.wait(max(.004, min(.05, self.cycle * .1)))
        self._drop_ahead()
        self.helper.shutdown()
        if self.frames: self.frames.close()
        self._close_room()
        if self.room_gone: self.room_gone.join(6)       # it ends the program, also one that was just being started, and clears its folder

    def _close_room(self):
        """Its program holds much memory. The next picture that needs it makes a new one, which starts from the same map."""
        room, self.room = self.room, None
        if room: self.depth, self.room_gone = room.at(), room.thread; room.close()

    def _person_lost(self):
        """The network that finds the person stopped: the preview goes on without blur."""
        self._drop_ahead()
        self.person, self.person_problem = None, NO_START
        if self.chain: self.chain.person = None
        with self.turn:
            self.again = True
            if self.goto is None and self.new_take is None: self.goto = self.going
            self.going = None

    def _due(self):
        if self.again or self.resized or any(x is not None for x in (self.new_take, self.goto, self.new_look)): return True
        ready = self.ahead is None or self.ahead.done()
        if self.new_frame is not None: return ready
        if self.frames is None: return self.ahead is not None and ready       # the camera's last picture
        return self.playing and monotonic() >= self.due

    def _delay(self):
        return max(.001, self.due - monotonic()) if self.seen_by_person and self.playing and self.frames else None

    def pace(self, k):
        """Playing counts from here."""
        self.from_k, self.from_t, self.due = k, monotonic(), 0.0
        self.count_t, self.shown, self.came, self.bad = monotonic(), 0, 0, False

    def _stop_playing(self):
        with self.turn: self.playing = False
        self.view._tell_slow(False)
        self.view._emit(self.view.played, False)

    # ---- the next picture, while this one is drawn
    def _look_ahead(self, k, raw=None):
        def look():
            image = raw if raw is not None else self.frames.read(k) if k < self.frames.count else None
            return None if image is None else (k, image, self.chain.see(k + 1, image))

        def tell(_):
            with self.turn: self.turn.notify()
        self.ahead = self.helper.submit(look)
        self.ahead.add_done_callback(tell)

    def _settle(self):
        """The helper has stopped touching the recording and the chain."""
        if self.ahead: self.ahead.exception()

    def _take_ahead(self):
        ahead, self.ahead = self.ahead, None
        return ahead.result()

    def _drop_ahead(self):
        self._settle(); self.ahead = None

    def _work(self, take, goto, look, frame, playing, asked):
        changed = look is not None
        if changed or take or goto is not None: self._settle()
        if changed: self.settings, self.face.want = look
        if take is not None:
            self._drop_ahead()
            if self.frames: self.frames.close()
            self.frames = self.raw = self.chain = self.going = None
            self.frames = TakeFrames(*take[:3])
            self.face.fps = self.frames.fps
            self.face.forget()
            self.depth = None
            if self.room: self.room.forget()
            self.view._emit(self.view.opened, self.frames.count, self.frames.fps)
            if goto is None: goto = round((self.frames.count - 1) * take[3])
        got = None                          # the new picture as (k, raw, seen)
        if self.frames is None:
            got = self._camera(frame, changed)
        elif goto is not None:
            got = self._jump(goto, changed)
        elif playing:
            if self.due == 0.0: self.pace(self.k)
            got = self._play(changed)
            if got is None:
                self._stop_playing()
                self.again = True           # with the newest depth, not on its way to it
        if got is not None: self.k, self.raw, self.seen = got
        elif self.raw is None or not changed: return
        else:
            self._settle()                  # a camera's next picture may just have been given to the helper
            noise = self.chain.noise if self.chain else None
            self._ready(self.raw, True)
            if self.chain.noise is not noise: self.seen = self.chain.noise(self.raw), self.seen[1]      # the person stays known
            self._find_person()
        # a picture that stands still is looked at even when the last look was a moment ago; if the model is busy, after it
        if self.frames and not playing and self.chain.room and self.room.given != self.k + 1:
            self.room.look(self.k + 1, self.raw, self.seen[1], True)
        # Only now that the chain has its new values
        if got is not None and self.next is not None: self._look_ahead(*self.next)
        self.view._deliver(picture_of(self.raw), picture_of(self.chain.draw(self.k + 1, self.seen)), self.k, self)
        self._count(playing, frame is not None or self.frames is None)
        if changed: self.view.took = (monotonic() - asked) * 1000

    next = None

    def _camera(self, frame, changed):
        ahead = self._take_ahead() if self.ahead and (frame is not None or self.ahead.done()) else None
        self.next = None
        if frame is not None:
            self.next = (ahead[0] if ahead else self.k) + 1, smaller(frame, self.view.long)
            # the first one, the one before is in sight already, or the camera changed its size
            if ahead is None or self.next[1].shape != ahead[1].shape:
                self._ready(self.next[1], changed)
                self._look_ahead(*self.next); self.next = None
                return None
        if ahead: self._ready(ahead[1], changed)
        return ahead and self._with_person(ahead)

    def _jump(self, k, changed):
        self._drop_ahead()
        self.next = None
        k = self.going = max(0, min(self.frames.count - 1, k))
        self.frames.long = self.view.long
        raw = self.frames.read(k)
        if raw is None and k:               # the length a file tells can be a little too long
            k = max(0, k - round(self.frames.fps))
            raw = self.frames.read(k)
        if raw is None:
            self.going = None
            raise ValueError(UNREADABLE)
        self._ready(raw, changed)
        self.chain.jump(); self.face.forget()
        self.pace(k)
        seen = self.chain.see(k + 1, raw)
        self.going = None
        return k, raw, seen

    def _play(self, changed):
        step = max(1, round(self.frames.fps / MOST))
        if self.ahead is None: self._look_ahead(self.k + step)
        got = self._take_ahead()
        if got is None: return None
        self._ready(got[1], changed)
        # the next picture will be in sight about one round from now: what lies before it is left out
        k = max(got[0] + step, self.from_k + int((monotonic() + self.cycle - self.from_t) * self.frames.fps))
        self.next, self.due = (k,), self.from_t + (k - self.from_k) / self.frames.fps
        return self._with_person(got)

    # ---- drawing
    def _ready(self, raw, changed):
        """The chain, with the values and parts that count now."""
        from studio.look.chain import Chain
        size, who = (raw.shape[1], raw.shape[0]), self._person()
        if self.chain is None or self.chain.size != size:
            self.chain = Chain(self.settings, *size, person=who, live=True, corners=True)
        elif changed: self.chain.change(self.settings)
        self.chain.person, self.chain.room = who, self._room() if who else None
        self.chain.face = self.face if self.face.on() else None

    def _with_person(self, got):
        """A picture that was looked at before blur was wanted has no person yet."""
        k, raw, seen = got
        if self.chain.person and seen[1] is None:
            self.chain.person.reset()       # what it remembers is long past
            seen = self.chain.see(k + 1, raw)
        return k, raw, seen

    def _find_person(self):
        self.k, self.raw, self.seen = self._with_person((self.k, self.raw, self.seen))

    def _person(self):
        """What finds the person, or None: not wanted, missing, or not able to start."""
        if self.settings["Background Blur"] <= 0:
            self.view._tell_blur(""); return None
        model = self.tools.get("matte")
        if self.person is None and not self.person_problem:
            if not model or not os.path.isfile(model): self.person_problem = NO_PART
            else:
                from studio.look import matte, parts
                self.person = parts.person(model, size=matte.LIVE)
                if self.person is None: self.person_problem = NO_START
        self.view._tell_blur(self.person_problem)
        return self.person

    def _room(self):
        """How far away things are, as in the finished video, or None when the engine's parts are not here."""
        if self.ended: return self.room                 # the preview is closing: no program is started any more
        if self.room is None and self.tools.get("python") and self.tools.get("hf_home"):
            from studio.jobs import procs
            from studio.jobs.host import engine_env
            from studio.look import room
            command, env = [self.tools["python"], "-u"], engine_env({"tools": self.tools})
            # after the picture itself: the depth may come a moment later
            flags = sum(getattr(subprocess, name, 0) for name in ("CREATE_NO_WINDOW", "BELOW_NORMAL_PRIORITY_CLASS"))
            self.room = room.Live(lambda argv: procs.tied(command + argv, flags, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                          stderr=subprocess.DEVNULL, env=env), told=self._room_known)
            self.room.new, self.depth = self.depth, None
        if self.room: self.room.fade = 0 if self.frames and not self.playing else .6
        return self.room

    def _room_known(self):
        """Called from the room's thread. A picture that stands still is drawn once more with it."""
        with self.turn:
            if self.frames is None or self.playing: return
            self.again = True
            self.turn.notify()

    def _count(self, playing, live):
        self.shown += 1
        spent = monotonic() - self.count_t
        if not playing and not live: self.count_t, self.shown = monotonic(), 0; return
        if spent < 2: return
        with self.turn: came, self.came = self.came, 0
        wanted = came if live else min(MOST, self.frames.fps) * spent
        bad = self.shown < wanted * SLOW
        if bad == self.bad or not bad: self.view._tell_slow(bad)            # one slow moment is no news
        self.bad = bad
        self.count_t, self.shown = monotonic(), 0


class LookView(QWidget):
    """The picture. Drag the line to compare, or hold the picture's before() on. Left and right arrows move the line."""
    opened = Signal(int, float)             # frames, frames a second
    moved = Signal(int)                     # the frame in sight
    played = Signal(bool)                   # playing or not
    note = Signal(str)                      # what the person should know, or ""
    _ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("look_view")
        self.setAccessibleName("Preview of the look")
        self.setAccessibleDescription("The left and right arrow keys move the line between before and after when it is shown.")
        self.setMinimumSize(240, 136)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.before = self.after = None     # QImage
        self.empty = "Opening the recording…"
        self.split, self.comparing, self.holding, self.dragging = .5, False, False, False
        self.long = LONG                    # the longer side of the pictures that fit here
        self.took = 0.0                     # ms from the last slider change to its picture
        self.words = {"trouble": "", "blur": "", "slow": ""}
        self._said, self._next, self._hand = None, None, Lock()
        self._ready.connect(self._show_next)
        self.painter, self.leaving = None, []       # leaving: those that were told to stop

    # ---- what to show
    def set_tools(self, tools):
        self._thread().ask(tools=dict(tools or {}), person_problem="")

    def set_look(self, settings, beauty=0, style=""):
        """style: "Glamour" and "Dramatic" also change the light on the face, as in the finished video."""
        style = style.lower()
        self._thread().ask(new_look=(spec.clean(settings), (beauty, style == "glamour", style == "dramatic")), asked=monotonic())

    def show_take(self, path, probe=None, at=.5, fix=None):
        """A recording, still, at this share of its length."""
        self.before = self.after = None
        self.empty = "Opening the recording…"
        self.words = {"trouble": "", "blur": "", "slow": ""}; self._say()
        self._thread().ask(new_take=(path, probe, fix, at), goto=None, new_frame=None, playing=False)
        self.update()

    def show_frame(self, bgr):
        """The newest frame of a camera."""
        p = self._thread()
        with p.turn:
            p.new_frame, p.came, p.playing = bgr, p.came + 1, False
            p.turn.notify()

    def _thread(self):
        if self.painter is None:
            self.painter = _Painter(self)
            self.painter.seen_by_person = self.isVisible()
            self.painter.start()
        return self.painter

    # ---- moving about in a recording
    def playing(self):
        return bool(self.painter and self.painter.playing)

    def play(self):
        p = self._thread()
        with p.turn:
            if p.frames is None: return
            if p.k >= p.frames.count - 2: p.goto = 0
            p.playing, p.due = True, 0.0
            p.turn.notify()
        self.played.emit(True)

    def pause(self):
        if not self.playing(): return
        self.painter.ask(playing=False, again=True)
        self.words["slow"] = ""; self._say()
        self.played.emit(False)

    def seek(self, k):
        self._thread().ask(goto=int(k))

    def close_view(self, wait=False):
        """Stop and let go of the recording. The next show_take or show_frame starts again. wait: until the thread is gone, also
        one from before."""
        p, self.painter = self.painter, None
        if p:
            p.ask(ended=True)
            self.leaving = [x for x in self.leaving if x.is_alive()] + [p]
        if wait:
            end = monotonic() + 10
            for x in self.leaving: x.join(max(0, end - monotonic()))
        self.before = self.after = self._next = None
        self.update()

    # ---- called from the thread
    def _deliver(self, before, after, k, painter):
        if painter is not self.painter: return      # closed meanwhile
        with self._hand: waiting, self._next = self._next, (before, after, k)
        if self.words["trouble"]: self._tell("")
        if waiting is None: self._emit(self._ready)

    def _tell(self, text, key="trouble"):
        if self.words[key] != text:
            self.words[key] = text
            self._say()

    def _tell_blur(self, text): self._tell(text, "blur")
    def _tell_slow(self, on): self._tell(TOO_SLOW if on else "", "slow")

    def _say(self):
        text = next((t for t in self.words.values() if t), "")
        if text != self._said:
            self._said = text
            self._emit(self.note, text)

    @staticmethod
    def _emit(signal, *what):
        try: signal.emit(*what)
        except RuntimeError: pass           # the window has gone

    def _show_next(self):
        with self._hand: got, self._next = self._next, None
        if got is None: return
        self.before, self.after, k = got
        self.moved.emit(k)
        self._fit_size()
        self.update()

    def _fit_size(self):
        """Pictures as large as they are shown: a new size asks for the one in sight again."""
        area = self.picture_area()
        need = max(area.width(), area.height()) * self.devicePixelRatioF()
        # sizes are rounded, so the need changes a little with the picture: not smaller again for that
        if self.long - STEP - 4 <= need <= self.long: return
        long = min(LONG, max(1, -int(-need // STEP)) * STEP)
        if long == self.long: return
        self.long = long
        if self.painter: self.painter.ask(resized=True)

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange: self._fit_size()       # moved to another screen
        return super().event(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_size()

    # ---- before and after
    def compare(self, on):
        self.comparing = bool(on); self.update()

    def hold_before(self, on):
        self.holding = bool(on); self.update()

    def picture_area(self):
        if self.after is None: return QRectF(self.rect())
        k = min(self.width() / self.after.width(), self.height() / self.after.height())
        w, h = self.after.width() * k, self.after.height() * k
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _line(self):
        area = self.picture_area()
        return area.x() + area.width() * self.split

    def _move_line(self, x):
        area = self.picture_area()
        self.split = min(.98, max(.02, (x - area.x()) / max(1, area.width())))
        self.update()

    def mousePressEvent(self, event):
        if self.comparing and event.button() == Qt.LeftButton:
            self.dragging = True; self._move_line(event.position().x())

    def mouseMoveEvent(self, event):
        near = self.comparing and abs(event.position().x() - self._line()) < 12
        self.setCursor(Qt.SplitHCursor if near or self.dragging else Qt.ArrowCursor)
        if self.dragging: self._move_line(event.position().x())

    def mouseReleaseEvent(self, event):
        self.dragging = False

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -.02, Qt.Key_Right: .02}.get(event.key())
        if step and self.comparing: self.split = min(.98, max(.02, self.split + step)); self.update()
        else: super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.painter: self.painter.ask(seen_by_person=True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.pause()
        self.holding = self.dragging = False
        if self.painter: self.painter.ask(seen_by_person=False)

    def sizeHint(self): return QSize(LONG, 540)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#101215"))
        area = self.picture_area()
        font = QFont(self.font()); font.setPixelSize(13); font.setWeight(QFont.DemiBold); p.setFont(font)
        if self.after is None:
            p.setPen(QColor("#d6d8da"))
            p.drawText(area.adjusted(16, 16, -16, -16), Qt.AlignCenter | Qt.TextWordWrap, self.words["trouble"] or self.empty)
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(area, self.before if self.holding else self.after)
        if self.holding: self._tag(p, area, "Before", Qt.AlignLeft)
        elif self.comparing:
            x = self._line()
            left = QRectF(area.x(), area.y(), x - area.x(), area.height())
            p.drawImage(left, self.before, QRectF(0, 0, self.before.width() * self.split, self.before.height()))
            p.setPen(QPen(QColor(0, 0, 0, 140), 4)); p.drawLine(x, area.top(), x, area.bottom())
            p.setPen(QPen(QColor("white"), 2)); p.drawLine(x, area.top(), x, area.bottom())
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(QColor("white")); p.setPen(QPen(QColor(0, 0, 0, 140), 1))
            p.drawEllipse(QRectF(x - 9, area.center().y() - 9, 18, 18))
            self._tag(p, area, "Before", Qt.AlignLeft); self._tag(p, area, "After", Qt.AlignRight)
        if self.hasFocus() and self.comparing:
            p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor("#FF8066"), 2)); p.drawRect(area.adjusted(1, 1, -1, -1))

    def _tag(self, p, area, text, side):
        wide = p.fontMetrics().horizontalAdvance(text) + 20
        x = area.x() + 10 if side == Qt.AlignLeft else area.right() - 10 - wide
        box = QRectF(x, area.y() + 10, wide, 26)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 170)); p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor("white")); p.drawText(box, Qt.AlignCenter, text)
