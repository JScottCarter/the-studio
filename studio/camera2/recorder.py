"""The second camera's own process: it opens the camera, shows small pictures and records without sound.

SPDX-License-Identifier: GPL-3.0-or-later

    python -m studio.camera2.recorder          one JSON object a line, in on stdin and out on stdout

In:  {"do": "open", "camera": id, "height": 1080}   {"do": "record", "folder": path, "delay": ...}   {"do": "stop"}
     {"do": "light", "on": true}                    {"do": "quit"}   (the end of stdin means: at once)
Out: {"is": "open", "name", "format"}  {"is": "picture", "jpeg", "width", "height"}  {"is": "recording"}
     {"is": "pace", "pace"}   pictures a second, every 2 seconds
     {"is": "count", "got", "lost"}  {"is": "light", "at": [[ns, level], ...]}  {"is": "saved", ...}  {"is": "problem", "text", "fatal"}

A driver that hangs or crashes here cannot stop the main take. When Studio goes away, stdin ends: a recording is
closed properly and the process ends. Every picture gets the computer's own clock as it arrives (perf_counter_ns, which is
the same in every process) and, where the driver gives one, the camera's time.
"""
import base64
from collections import deque
import json
import os
from pathlib import Path
import queue
import shutil
import statistics
import sys
import tempfile
import threading
import time

from PySide6.QtCore import QBuffer, QIODevice, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtMultimedia import (QCamera, QMediaCaptureSession, QMediaDevices, QMediaFormat, QMediaRecorder,
                                  QVideoFrame, QVideoFrameFormat, QVideoFrameInput, QVideoSink)

from studio.core import atomic
from studio.jobs import procs

PRETEND = "pretend:"                        # a made-up camera, for the tests
WAITING = 150                               # pictures kept while the encoder is busy: 5 s at 30 a second, for a slow start
WAITING_BYTES = 400 * 2 ** 20               # and no more memory than this
SLOW = 20                                   # pictures a second: fewer look jerky beside the main camera
PACE_EVERY = 2                              # seconds between two words about how many pictures a second come
PICTURE_EVERY = .2                          # seconds between the small pictures for the window
FIRST_PICTURE = 10                          # seconds a camera may take to deliver one
STALL = 1.5                                 # seconds between two looks, a quarter apart: this process was held up, not the camera
NO_PICTURE = 5                              # and may pause between two
STUTTER, ONE_PAUSE = 30, 10                 # held up again and again: seconds forgiven without a picture, and the most one pause counts
DRAIN_WITHIN = 25                           # seconds after the stop: a slow computer may still have pictures to take
STUCK = 12                                  # but not when it has taken none for this long
CLOSE_WITHIN = 10                           # and then to close the file
SCRAP = "studio_cam2_warm_"                 # folders that sweep() may clear away
WARM_WITHIN = 10                            # seconds the encoder may take to get ready before the first take
HURRY = 4, 6                                # both, when Studio itself goes away
JUMP = .5                                   # seconds: the camera's clock was set anew
JPEG = QVideoFrameFormat.PixelFormat.Format_Jpeg


def choose_format(formats, height):
    """The best of the camera's own formats at about 30 pictures a second, no taller than `height`.

    MJPEG first: two cameras share one USB line, and an uncompressed 720p picture alone fills it."""
    def rank(f):
        size, rate = f.resolution(), f.maxFrameRate()
        return (size.height() <= height, rate >= 24, size.height(), f.pixelFormat() == JPEG, -abs(rate - 30),
                -abs(size.width() / max(1, size.height()) - 16 / 9))
    return max(formats, key=rank, default=None)


def plain(exc):
    """What a person can use of a fault: never a path, nor the words of Qt or FFmpeg."""
    return (exc.strerror or "") if isinstance(exc, OSError) else str(exc) if isinstance(exc, ValueError) else ""


def format_words(size, rate, jpeg):
    return {"width": size.width(), "height": size.height(), "rate": round(float(rate), 3), "compressed": bool(jpeg)}


class Stamps:
    """The time written into the file for each picture, in microseconds from the first. The camera's own clock runs
    smoothly, so it is used while it agrees with the arrivals; the exact times are worked out after the take."""
    def __init__(self):
        self.last = -1
        self.zero = self.shift = None

    def next(self, camera_us, arrival_ns):
        if self.zero is None:
            self.zero = arrival_ns
        arrived = (arrival_ns - self.zero) // 1000
        if camera_us is None:
            stamp = arrived
        else:
            if self.shift is None or abs(camera_us - self.shift - arrived) > JUMP * 1e6:
                self.shift = camera_us - arrived
            stamp = camera_us - self.shift
        self.last = stamp if self.last < 0 else max(self.last + 1000, stamp)       # the file counts in whole milliseconds
        return self.last


class Pretend(QObject):
    """Pictures as a camera would send them: a clock of its own, some jitter, and any that the test wants missing."""
    def __init__(self, parent, spec, send):
        super().__init__(parent)
        known = dict(p.split("=") for p in spec.split(",") if "=" in p)
        self.missing = {int(n) for n in known.get("missing", "").split("+") if n}
        self.speed, self.dies = 1 + float(known.get("ppm", 0)) / 1e6, int(known.get("dies", 0))
        self.hangs, self.rate = int(known.get("hangs", 0)), float(known.get("rate", 30))
        self.n, self.start, self.send = 0, time.perf_counter(), send
        self.picture = QImage(320, 180, QImage.Format_RGB32)
        self.timer = QTimer(self, interval=5, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def tick(self):
        while time.perf_counter() - self.start >= self.n / self.rate:
            self.n += 1
            if self.dies and self.n == self.dies:
                os._exit(3)
            if self.hangs and self.n == self.hangs:
                time.sleep(3600)
            if self.n in self.missing:
                continue
            level = 235 if self.n % 30 < 3 else 40
            self.picture.fill(QColor(level, level, level))
            frame = QVideoFrame(self.picture)
            frame.setStartTime(int(5_000_000 + self.n / self.rate * 1e6 * self.speed))
            self.send(frame)

    def stop(self):
        self.timer.stop()


class Recorder(QObject):
    command = Signal(dict)

    def __init__(self, app, out):
        super().__init__()
        self.app, self.lines = app, queue.SimpleQueue()
        self.writer = threading.Thread(target=self.write, args=(out,), daemon=True)
        self.writer.start()
        self.camera = self.pretend = self.rec = self.input = self.log = None
        self.name, self.identity, self.format = "", "", {}
        self.quitting = self.light = self.stopping = self.sending = self.hurry = False
        self.closing = self.warm = None
        self.warmed = self.unsaid = False                          # unsaid: the camera is on, and Studio is told after the warm-up
        self.scrap = None
        self.lights = []
        self.shown = self.counted = self.paced = 0.
        self.came = deque(maxlen=60)                                # when the last pictures came
        self.opened = self.last_picture = self.looked = None
        self.stood, self.detail = 0, ""                             # detail: Qt's own words, for cam2.json only
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self.frame)
        self.session = QMediaCaptureSession(self)
        self.session.setVideoSink(self.sink)
        self.devices = QMediaDevices(self)
        self.command.connect(self.do)
        self.watch = QTimer(self, interval=250)
        self.watch.timeout.connect(self.look)
        self.watch.start()
        self.push = QTimer(self, interval=15)                       # empties the queue also when no picture and no word comes
        self.push.timeout.connect(self.send)

    def say(self, kind, **more):
        self.lines.put(json.dumps({"is": kind, **more}) + "\n")

    def write(self, out):
        """In a thread of its own: a Studio that is busy for a while must not hold up the camera."""
        while (line := self.lines.get()) is not None:
            try:
                out.write(line)
                out.flush()
            except (OSError, ValueError):
                pass                                                # Studio is gone; stdin ends too

    def problem(self, text, fatal=False):
        self.say("problem", text=text, fatal=fatal)

    def do(self, message):
        try:
            what = message.get("do")
            if what == "open": self.open(str(message["camera"]), int(message.get("height", 1080)))
            elif what == "record": self.record(Path(message["folder"]), message.get("delay"))
            elif what == "stop": self.stop()
            elif what == "light": self.light, self.lights = bool(message.get("on")), []
            elif what == "quit": self.quit(bool(message.get("hurry")))
        except Exception as exc:
            if message.get("do") == "record":
                self.dropped(f"Camera 2 could not be recorded. {plain(exc)}".strip())
            else:
                self.problem(f"The second camera could not do that. {plain(exc)}".strip())

    # ---- the camera
    def open(self, identity, height):
        if self.rec:
            return
        self.shut()
        self.identity, self.opened, self.last_picture = identity, time.monotonic(), None
        if identity.startswith(PRETEND):
            self.name, self.format = "Pretend camera", format_words(QSize(320, 180), 30, False)
            self.pretend = Pretend(self, identity[len(PRETEND):], self.frame)
        else:
            device = next((d for d in self.devices.videoInputs() if bytes(d.id()).hex() == identity), None)
            if device is None:
                self.opened = None
                self.problem("The second camera is not connected.", fatal=True)
                return
            self.name = device.description()
            self.camera = QCamera(device, self)
            chosen = choose_format(device.videoFormats(), height)
            if chosen is not None:
                self.camera.setCameraFormat(chosen)
                self.format = format_words(chosen.resolution(), chosen.maxFrameRate(), chosen.pixelFormat() == JPEG)
            self.camera.errorOccurred.connect(self.camera_error)
            self.session.setCamera(self.camera)
            self.camera.start()

    def camera_error(self, _error, text):
        self.detail = text
        self.gone("The second camera stopped. Another program may be using it.")

    def gone(self, text):
        self.opened = self.last_picture = None
        self.unsaid = False
        self.problem(text, fatal=True)
        if self.rec:
            self.fault = self.fault or text
            self.stop()

    def shut(self):
        self.unsaid = False
        if self.camera:
            self.camera.stop()
            self.session.setCamera(None)
            self.camera.deleteLater()
            self.camera = None
        if self.pretend:
            self.pretend.stop()
            self.pretend.deleteLater()
            self.pretend = None

    def frame(self, frame):
        arrival = time.perf_counter_ns()
        if not frame.isValid():
            return
        if self.last_picture is None:
            self.format.update(width=frame.width(), height=frame.height())
            self.came.clear()
            self.unsaid = True
            if not self.quitting:                                   # it was given up and is back: watch it again
                self.opened = self.opened or time.monotonic()
        self.last_picture, self.stood = time.monotonic(), 0
        self.came.append(arrival)
        if not self.warmed:
            self.warm_up(frame)
        if self.unsaid and not self.warm:
            self.unsaid = False
            self.say("open", name=self.name, format=self.format)
        # Qt gives -1 for no time. A driver that always says 0 has no clock either.
        camera_us = frame.startTime() if frame.startTime() > 0 else None
        if self.rec and not self.stopping:
            self.keep(frame, camera_us, arrival)
        due = self.last_picture - self.shown >= PICTURE_EVERY
        if due or self.light:
            image = frame.toImage()
            if image.isNull():
                return
            if self.light:
                self.lights.append([arrival, brightness(image)])
                if len(self.lights) >= 10:
                    self.say("light", at=self.lights)
                    self.lights = []
            if due and self.lines.qsize() < 3:
                self.shown = self.last_picture
                self.show_picture(image)

    def show_picture(self, image):
        small = image.scaled(480, 270, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        store = QBuffer()
        store.open(QIODevice.WriteOnly)
        small.save(store, "JPG", 80)
        self.say("picture", jpeg=base64.b64encode(bytes(store.data())).decode("ascii"), width=image.width(), height=image.height())

    # ---- the encoder's first start
    def warm_up(self, frame):
        """The first recording of a process can take seconds to begin, while Windows looks for an encoder (seen on StudioTest:
        2.6). So a tiny one is made before Studio hears that the camera is on, and thrown away. A fault in it says nothing."""
        self.warmed = True
        film, input_, rec = QMediaCaptureSession(self), QVideoFrameInput(self), QMediaRecorder(self)
        folder = self.scrap = tempfile.mkdtemp(prefix=SCRAP)
        self.warm = film, input_, rec, folder
        film.setVideoFrameInput(input_)
        film.setRecorder(rec)
        self.set_up(rec, Path(folder) / "warm.mkv")
        sent, until = [0], time.monotonic() + WARM_WITHIN
        ticks = QTimer(rec, interval=20)

        def feed():
            if not self.warm or self.warm[2] is not rec:
                return
            if sent[0] < 3:
                one = QVideoFrame(frame)
                one.setStartTime(sent[0] * 33333)
                one.setEndTime(sent[0] * 33333 + 33333)
                sent[0] += input_.sendVideoFrame(one)
            elif rec.duration() > 0 or time.monotonic() > until - WARM_WITHIN / 2:
                rec.stop()
            if time.monotonic() > until or rec.error() != QMediaRecorder.NoError or \
                    sent[0] == 3 and rec.recorderState() == QMediaRecorder.StoppedState:
                self.cool()
        ticks.timeout.connect(feed)
        rec.record()
        ticks.start()

    def cool(self):
        if self.warm:
            (film, input_, rec, folder), self.warm = self.warm, None
            rec.stop()
            film.setRecorder(None)
            for thing in (rec, input_, film):
                thing.deleteLater()
            QTimer.singleShot(1000, self, lambda: shutil.rmtree(folder, ignore_errors=True))

    def set_up(self, rec, file):
        kind = QMediaFormat(QMediaFormat.Matroska)
        kind.setVideoCodec(QMediaFormat.VideoCodec.H264)
        rec.setMediaFormat(kind)
        rec.setQuality(QMediaRecorder.VeryHighQuality)
        rec.setOutputLocation(QUrl.fromLocalFile(str(file)))

    # ---- a recording
    def record(self, folder, delay=None):
        if self.rec:
            return
        if self.last_picture is None:
            raise ValueError("It has no picture yet.")
        self.cool()
        self.folder, self.delay = folder, delay
        self.got = self.lost = self.written = self.behind = self.begin_ms = 0
        self.closing = None
        self.fault, self.detail, self.stamps, self.queue = "", "", Stamps(), deque()
        self.log = (folder / "cam2_frames.csv").open("w", encoding="utf-8", newline="\n")
        self.log.write("n,camera_us,arrival_ns,stamp_us\n")
        self.note(done=False)
        self.film = QMediaCaptureSession(self)
        self.input = QVideoFrameInput(self)
        self.input.readyToSendVideoFrame.connect(self.send)
        self.film.setVideoFrameInput(self.input)
        self.rec = QMediaRecorder(self)
        self.film.setRecorder(self.rec)
        self.set_up(self.rec, folder / "cam2.mkv")
        self.rec.errorOccurred.connect(self.record_error)
        self.rec.recorderStateChanged.connect(self.state)
        begun = time.perf_counter()
        self.rec.record()
        self.begin_ms = round(1000 * (time.perf_counter() - begun))  # how long a slow computer stood still here
        self.push.start()

    def keep(self, frame, camera_us, arrival):
        self.got += 1
        self.send()                                                 # ask again: the encoder does not always say that it has room
        if len(self.queue) >= self.most_waiting(frame):
            self.lost += 1                                          # counted, and its place in time stays empty
            return
        stamp = self.stamps.next(camera_us, arrival)
        copy = QVideoFrame(frame)
        copy.setStartTime(stamp)
        copy.setEndTime(stamp + round(1e6 / (self.format.get("rate") or 30)))
        self.queue.append((copy, camera_us, arrival, stamp))
        self.send()

    @staticmethod
    def most_waiting(frame):
        """The size of a picture in memory, at the most: a compressed one is far smaller than 4 bytes a point."""
        size = frame.width() * frame.height() * (.5 if frame.pixelFormat() == JPEG else 4)
        return max(1, min(WAITING, int(WAITING_BYTES / max(1, size))))

    def send(self):
        if self.sending:                                            # the encoder asked from inside sendVideoFrame
            return
        while self.queue and self.input:
            frame, camera_us, arrival, stamp = self.queue[0]
            self.sending = True
            try:
                taken = self.input.sendVideoFrame(frame)
            finally:
                self.sending = False
            if not taken:
                break
            self.queue.popleft()
            self.moved = time.monotonic()
            self.keep_log(lambda: self.log.write(f"{self.written},{'' if camera_us is None else camera_us},{arrival},{stamp}\n"))
            self.written += 1
        if self.stopping and not self.queue:
            self.finish_file()

    def keep_log(self, do):
        """A full disk must not keep the recording from being closed and spoken of."""
        try:
            do()
        except (OSError, ValueError) as exc:
            self.fault = self.fault or f"Camera 2's time record could not be written. {plain(exc)}".strip()

    def state(self, state):
        if state == QMediaRecorder.RecordingState:
            self.say("recording")
        elif state == QMediaRecorder.StoppedState and self.rec:
            self.fault = self.fault or ("" if self.stopping else "The second camera's recording stopped too early.")
            QTimer.singleShot(0, self, self.saved)

    def record_error(self, _error, text):
        self.fault, self.detail = "The second camera could not be recorded.", text
        if self.rec and self.rec.recorderState() == QMediaRecorder.StoppedState:
            QTimer.singleShot(0, self, self.saved)

    def stop(self):
        if not self.rec or self.stopping:
            return
        self.stopping = True
        self.stop_asked = self.moved = time.monotonic()
        self.behind = len(self.queue)
        self.send()

    def finish_file(self):
        self.closing = self.closing or time.monotonic()
        if self.rec and self.rec.recorderState() != QMediaRecorder.StoppedState:
            self.rec.stop()

    def dropped(self, text):
        """It never began. Say so where the take looks for it, and be ready for the next one."""
        self.rec = self.input = None
        self.push.stop()
        self.stopping = False
        if self.log:
            self.keep_log(self.log.close)
        self.say("saved", got=0, lost=0, problem=text)

    def note(self, done):
        data = {"camera": {"id": self.identity, "name": self.name}, "format": self.format, "done": done,
                "got": self.got, "lost": self.lost, "written": self.written, "delay": self.delay, "begin_ms": self.begin_ms,
                "problem": self.fault, "detail": self.detail}
        atomic.write_json(str(self.folder / "cam2.json"), data, keep_bak=False)
        return data

    def saved(self):
        if not self.rec:
            return
        self.lost += len(self.queue)
        rec, film, self.rec, self.stopping = self.rec, self.film, None, False
        self.queue.clear()
        self.push.stop()
        self.keep_log(self.log.close)
        self.input = None
        try:
            data = self.note(done=True)
        except OSError as exc:
            data = {"got": self.got, "lost": self.lost, "problem": f"The second camera's notes could not be saved. {plain(exc)}".strip()}
        rec.deleteLater()
        film.deleteLater()
        self.say("saved", got=data["got"], lost=data["lost"], behind=self.behind, problem=data["problem"])
        if self.quitting:
            self.quit()

    # ---- watching
    def look(self):
        now, before = time.monotonic(), self.looked
        self.looked = now
        held = now - before if before else 0
        if held > STALL and self.stood < STUTTER:                   # what came meanwhile is still waiting to be read
            self.stood += min(held, ONE_PAUSE)
            self.opened = self.opened and min(now, self.opened + held)
            self.last_picture = self.last_picture and min(now, self.last_picture + held)
            return
        if self.opened and self.last_picture is None and now - self.opened > FIRST_PICTURE:
            self.opened = None
            self.problem("The second camera sends no picture. Close other programs that use it, or plug it into another USB socket.", fatal=True)
        elif self.opened and self.last_picture is not None and now - self.last_picture > NO_PICTURE:
            self.gone("The second camera stopped sending pictures.")
        if self.opened and now - self.paced > PACE_EVERY and (pace := usual_pace(self.came)):
            self.paced = now
            self.say("pace", pace=pace)
        if self.rec:
            if now - self.counted > 1:
                self.counted = now
                self.keep_log(self.log.flush)
                self.say("count", got=self.got, lost=self.lost)
            drain, close = HURRY if self.hurry else (DRAIN_WITHIN, CLOSE_WITHIN)
            if self.stopping and not self.closing and (now - self.stop_asked > drain or now - self.moved > STUCK):
                self.finish_file()                                  # what the encoder never took is counted as lost
            if self.closing and now - self.closing > close:
                self.fault = self.fault or "The second camera's file was not closed in time."
                self.saved()

    def quit(self, hurry=False):
        """The camera goes off now. A recording is still closed properly, in a few seconds when Studio itself goes away."""
        if self.rec:
            self.stop()
        if hurry and not self.hurry:
            self.hurry, self.stop_asked = True, time.monotonic()
            self.closing = self.closing and self.stop_asked
        self.quitting, self.opened = True, None
        self.shut()
        self.cool()
        if self.rec:
            return
        self.app.quit()


def usual_pace(came):
    """Pictures a second, by the usual step between them: one that came late does not count. None before 1.5 seconds."""
    if len(came) < 10 or came[-1] - came[0] < 1.5e9:
        return None
    came = list(came)
    return round(1e9 / max(1, statistics.median(b - a for a, b in zip(came, came[1:]))), 1)


def brightness(image):
    """0 to 255, the middle of the picture as a whole. A lamp or a white screen moves all of it."""
    small = image.scaled(16, 9, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_Grayscale8)
    data, line = bytes(small.constBits()), small.bytesPerLine()
    return round(sum(sum(data[y * line:y * line + 16]) for y in range(9)) / 144, 2)


def commands(fd=0):
    """The lines on this input, the last one also without its line end. Not `for line in sys.stdin`: on Windows a read that
    waits can hang a library that is loaded meanwhile (see read_input)."""
    rest = b""
    while chunk := procs.read_input(fd):
        *lines, rest = (rest + chunk).split(b"\n")
        yield from lines
    if rest:
        yield rest


def main():
    app = QGuiApplication(sys.argv[:1])
    recorder = Recorder(app, sys.stdout)

    def listen():
        # Not a Qt notifier: Windows has none for pipes.
        for line in commands():
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                recorder.command.emit(message)
        recorder.command.emit({"do": "quit", "hurry": True})
        time.sleep(sum(HURRY) + 5)
        os._exit(1)                                                 # a driver that hangs must not keep the camera on
    threading.Thread(target=listen, daemon=True).start()
    app.exec()
    for _ in range(10):                                             # Windows deletes no file that is still open
        if not recorder.scrap or not os.path.isdir(recorder.scrap):
            break
        shutil.rmtree(recorder.scrap, ignore_errors=True)
        time.sleep(.1 * os.path.isdir(recorder.scrap))
    recorder.lines.put(None)
    recorder.writer.join(2)
    os._exit(0)                                                     # a camera driver may still hold a thread


if __name__ == "__main__":
    main()
