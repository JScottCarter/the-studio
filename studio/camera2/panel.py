"""The second camera in the Record window: choose it, see it, test it. SPDX-License-Identifier: GPL-3.0-or-later

Record calls main_camera(), main_frame(), record(), stop() and close(). None of them raises or waits: whatever happens to
this camera, the take goes on with one.
"""
from collections import deque
from functools import wraps
from pathlib import Path
import shutil
import tempfile
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import QComboBox, QLabel, QMessageBox, QSizePolicy, QVBoxLayout, QWidget

from studio.core import log
from studio.shell import widgets as w
from . import flash, known
from .after import after
from .link import Link
from .recorder import SCRAP, SLOW, brightness

SETTING = "record.second_camera"
FULL, LOW = 1080, 720
TEST_SECONDS = 10
ALONE = 3                               # seconds the main camera runs by itself first, to know its usual pace
WAITS = 3                               # times to wait that long once more, when the main camera has sent too few pictures
TEST_FOLDER = "studio-camera-test-"
BEHIND = 15                             # pictures still waiting at the end of the test: more, and a long take would lose some
KEEPS_UP = .92                          # of the pictures that should have come
STOPPED = "Camera 2 stopped before the end of this take, so some or all of its picture is missing."
OFF = "None: record one camera"


def quiet(method):
    """A fault here is written down and shown, and never reaches the take."""
    @wraps(method)
    def safe(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:
            log.get("camera2").exception("%s failed", method.__name__)
            try:
                self.say(f"The second camera had a problem. {exc}", "warn")
            except Exception:
                pass
            return None
    return safe


def sweep():
    """What a test left behind when the Studio itself was stopped."""
    temp = Path(tempfile.gettempdir())
    for folder in (*temp.glob(TEST_FOLDER + "*"), *temp.glob(SCRAP + "*")):
        try:
            if not folder.is_symlink() and time.time() - folder.stat().st_mtime > 3600:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def pace(arrivals):
    """Pictures a second from the times they came, or None when there are too few to tell."""
    if len(arrivals) < 20:
        return None
    return (len(arrivals) - 1) / max(1e-6, (arrivals[-1] - arrivals[0]) / 1e9)


def verdict(second, main, main_before, height):
    """(whether both kept up, a sentence). `second` and `main`: pictures a second during the test, `main_before`: alone."""
    main_ok = not (main and main_before) or main >= KEEPS_UP * main_before
    if second["whole"] >= KEEPS_UP and second.get("behind", 0) <= BEHIND and main_ok:
        text = "Both cameras keep up together."
        if second["pace"] < 24:
            text += f" Camera 2 gives only {round(second['pace'])} pictures a second. More light usually helps."
        return True, text
    who = "The main camera slows down" if not main_ok else "Camera 2 loses pictures"
    return False, (f"{who} when both run." + (" Trying camera 2 with a smaller picture." if height > LOW else
                                             " Plug the two cameras into different USB sockets, not into one hub, and test again."))


class SecondCamera(QWidget):
    def __init__(self, parent=None, settings=None, link=None):
        super().__init__(parent)
        self.settings = settings
        self.link = link or Link(self)
        self.main = ""                          # the main camera's id
        self.frames = deque(maxlen=300)         # when its last pictures came
        self.waits = 0
        self.alone = None                       # its pace without the second camera
        self.lights = None                      # {"main": [...], "second": [...]} during a flash test
        self.window_ = self.test = self.leftover = self.next_ = None
        self.height, self.recording, self.framing = FULL, False, False
        self.names = {}
        self.awake = False                      # the main camera is on, so this one may be too
        self.allowed = True
        self.taking = False                     # a take runs: whatever this camera does, it is not opened or changed now
        self.missed = False
        self.folder, self.troubles = "", {}     # this take's folder, and what went wrong in each: for the take's card
        sweep()
        self.devices = QMediaDevices(self)
        self.devices.videoInputsChanged.connect(self.fill)
        self.box = QComboBox()
        self.box.setObjectName("second_camera")
        self.box.setAccessibleName("Second camera")
        self.check = w.button("Test both cameras", small=True, on=self.start_test, name="test_cameras")
        self.check.setToolTip("Ten seconds. Finds out whether this computer takes both pictures without losing any.")
        self.line_up = w.button("Line up with the screen", small=True, on=self.ask_flash, name="line_up_cameras")
        self.line_up.setToolTip("Only needed when the Studio says that it could not measure camera 2's delay.")
        self.picture = QLabel()
        self.picture.setFixedSize(160, 90)
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setAccessibleName("Camera 2's picture")
        self.note = w.label("", size="small")
        self.note.setObjectName("second_camera_note")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.box.setMinimumWidth(120)           # Windows draws letters a third wider: the row must not push the window off a small screen
        self.controls = w.SideBySide(w.row(w.label("Second camera", wrap=False), (self.box, 1)), w.row(self.check, self.line_up, "stretch"), spacing=8)
        self.controls.lay.setStretch(0, 1)
        self.controls.lay.setStretch(1, 0)
        self.controls.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.slow = w.label("", tone="warn", size="small")
        self.slow.setObjectName("second_camera_slow")
        self.slow.hide()
        layout.addWidget(w.row(self.picture, (w.col(self.controls, self.note, self.slow), 1)))
        self.link.opened.connect(self.opened)
        self.link.picture.connect(self.show_picture)
        self.link.counted.connect(self.counted)
        self.link.light.connect(self.second_light)
        self.link.pace.connect(self.show_pace)
        self.link.saved.connect(self.saved)
        self.link.trouble.connect(self.trouble)
        self.wanted = self.saved_choice()
        self.fill()
        self.box.activated.connect(lambda _: self.choose())
        self.wake = QTimer(self, singleShot=True)
        self.wake.timeout.connect(self.open)

    # ---- which camera
    def saved_choice(self):
        found = self.settings.get(SETTING) if self.settings else None
        if isinstance(found, dict) and isinstance(found.get("id"), str) and found["id"]:
            return found["id"], str(found.get("name") or "Second camera")
        return "", ""

    def inputs(self):
        return [(bytes(d.id()).hex(), d.description()) for d in self.devices.videoInputs()]

    @quiet
    def main_camera(self, device):
        """The main camera goes on with this device, or off with None. This one goes on and off with it."""
        self.frames.clear()
        self.alone = None
        self.awake = device is not None
        if not self.awake:
            self.wake.stop()
            self.end_flash(False)
            if self.test is not None:
                self.drop_test()
            self.link.close(self.unwanted())
            self.recording = False
            self.clear_picture()
            self.say("")
        self.beside(device)
        self.fill()

    @quiet
    def beside(self, device, shown=True):
        """Which main camera is chosen, on or not, and whether there is room for this one's row now."""
        main = bytes(device.id()).hex() if device else self.main
        changed, self.main = main != self.main, main
        if self.wanted[0] and self.wanted[0] == self.main:
            self.link.close(self.unwanted())       # one camera cannot be both
            self.wanted, changed = ("", ""), True
        self.allowed = shown
        self.setVisible(shown and self.box.count() > 1)
        if changed:
            self.fill()

    @quiet
    def fill(self):
        """The list as it is now. A chosen camera that is away stays chosen, and comes back by itself."""
        self.names = dict(self.inputs())
        self.box.clear()
        self.box.addItem(OFF, "")
        for identity, name in self.names.items():
            if identity != self.main:
                self.box.addItem(name, identity)
        identity, name = self.wanted
        if identity and identity not in self.names and not identity.startswith("pretend:"):
            self.box.addItem(name + " (not connected)", identity)
        self.box.setCurrentIndex(max(0, self.box.findData(identity)))
        self.setVisible(self.allowed and self.box.count() > 1)
        self.show_state()
        if identity and identity not in self.names and not identity.startswith("pretend:"):
            self.clear_picture()
            self.say(f"{name} is not connected. Takes record one camera until it is plugged in.", "warn")
        elif identity and self.awake and not self.link.live and not self.recording and not self.wake.isActive():
            if self.taking:
                return
            self.say("Starting the second camera...")
            self.wake.start(0 if self.alone else ALONE * 1000)

    @quiet
    def choose(self):
        identity = self.box.currentData() or ""
        if self.recording or identity == self.wanted[0] and self.link.live:
            return
        self.wanted = identity, self.names.get(identity, self.box.currentText().removesuffix(" (not connected)")) if identity else ""
        if self.settings:
            self.settings.set(SETTING, {"id": identity, "name": self.wanted[1]})
        self.link.close(self.unwanted())
        self.clear_picture()
        self.say("")
        self.fill()

    @quiet
    def open(self):
        if self.taking or not self.awake or not self.wanted[0]:
            return
        if self.alone is None:
            self.alone = pace(self.frames)
            if self.alone is None and self.waits < WAITS:           # a slow computer: the main camera has hardly begun
                self.waits += 1
                self.wake.start(ALONE * 1000)
                return
        self.waits = 0
        self.framing = True
        small = known.get(self.main, self.wanted[0], LOW).get("check")
        self.height = LOW if isinstance(small, dict) and small.get("needed") else FULL
        self.link.open(self.wanted[0], self.height)

    # ---- its picture and its words
    def say(self, text, tone=None):
        self.note.setText(text)
        self.note.setProperty("tone", tone or "dim")
        w.restyle(self.note)
        self.note.setVisible(bool(text))

    def clear_picture(self):
        self.picture.clear()
        self.show_pace(None)

    def show_pace(self, pace):
        """Few pictures a second cannot be mended after the take, so it is said before it."""
        self.slow.setText(f"Camera 2 gives only {round(pace)} pictures a second, so it will look jerky. More light usually helps."
                          if pace and pace < SLOW else "")
        self.slow.setVisible(bool(self.slow.text()))

    def show_state(self):
        free = self.link.live and not self.recording and not self.taking and self.test is None and self.lights is None
        self.check.setEnabled(free)
        self.line_up.setEnabled(free)
        self.box.setEnabled(not self.recording and not self.taking and self.test is None and self.lights is None)
        self.picture.setVisible(bool(self.wanted[0]))
        self.check.setVisible(bool(self.wanted[0]))
        self.line_up.setVisible(bool(self.wanted[0]))

    def opened(self, name, form):
        text = f"Camera 2 is on, {form.get('width')} by {form.get('height')}."
        if not known.get(self.main, self.wanted[0], self.height).get("check"):
            text += " Test both cameras once before your first take."
        if self.test is not None:
            QTimer.singleShot(1500, self, self.run_test)            # let its light settle first
        elif not self.taking:
            self.say(text)
        self.show_state()

    def show_picture(self, image, width, height):
        self.picture.setPixmap(QPixmap.fromImage(image.scaled(self.picture.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)))
        if self.framing and self.test is None and not self.recording and not self.taking:
            self.framing = False
            self.look_at_framing(image)

    @quiet
    def look_at_framing(self, image):
        """Its picture is easy to forget during a take, so a head that is cut off is said now."""
        import numpy as np
        from studio.faces.track_face import detect_raw, make_detector
        rgb = image.convertToFormat(QImage.Format_RGB888)
        raw = np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
        face = detect_raw(make_detector(), raw[:, :rgb.width() * 3].reshape(rgb.height(), rgb.width(), 3)[:, :, ::-1].copy())
        if face and face[1] / rgb.height() < .06:
            self.say("Camera 2 cuts off the top of your head. Tilt that camera up, or sit lower.", "warn")

    def trouble(self, text, gone):
        self.end_flash(False)
        if self.test is not None:
            self.drop_test()
        if gone:
            if self.recording and self.taking:
                self.troubles[self.folder] = STOPPED
            self.recording = False
            self.clear_picture()
        self.say(text, "warn")
        self.show_state()

    # ---- a take
    @quiet
    def main_frame(self, frame, arrival_ns=None):
        arrival = arrival_ns if arrival_ns is not None else flash.now()
        self.frames.append(arrival)
        if self.lights is not None:
            image = frame.toImage()
            if not image.isNull():
                self.lights["main"].append([arrival, brightness(image)])

    @quiet
    def record(self, folder):
        after().hold(True)
        self.taking, self.missed = True, False
        self.wake.stop()
        self.end_flash(False)
        if self.test is not None:
            self.drop_test()
        self.next_ = None
        if not self.wanted[0]:
            return
        if self.link.live and self.link.busy:
            self.next_ = folder                 # "Start over": the last file is still being closed. saved() goes on from here
            return
        if self.link.record(folder, known.delay(self.main, self.wanted[0], self.height)):
            self.recording, self.folder = True, str(folder)
            self.say("Camera 2 is recording.")
        else:
            self.say("Camera 2 is not ready, so this take has one camera.", "warn")
        self.show_state()

    @quiet
    def stop(self):
        after().hold(False)
        self.missed = self.missed or bool(self.next_)
        self.next_ = None
        if self.recording:
            self.link.stop()
        if self.taking:
            self.taking = False
            self.show_state()
            if not self.link.live and self.awake:
                self.fill()

    def counted(self, got, lost):
        if self.recording and lost:
            self.say(f"Camera 2 is recording. {lost} of {got} pictures lost.", "warn" if lost > got / 100 else None)

    @quiet
    def saved(self, info):
        if self.test is not None:
            self.judge(info)
            return
        leftover, self.leftover = self.leftover, None
        if leftover:
            shutil.rmtree(leftover, ignore_errors=True)
        self.recording = False
        if info.get("problem") and not leftover:
            self.troubles.setdefault(self.folder, "Camera 2: " + info["problem"])
        if self.next_:
            self.record(self.next_)
            return
        if leftover:
            self.show_state()
            return
        self.framing = True
        if self.missed:
            self.say("The last take was stopped before camera 2 was ready again, so it has one camera.", "warn")
        elif info.get("problem"):
            self.say("Camera 2: " + info["problem"], "warn")
        elif info.get("lost"):
            self.say(f"Camera 2 lost {info['lost']} of {info['got']} pictures in this take. The rest stays in time.",
                     "warn" if info["lost"] > info["got"] / 100 else None)
        else:
            self.say("Camera 2 recorded every picture that came.")
        self.show_state()
        if not self.link.live:
            self.fill()

    @quiet
    def trouble_in(self, folder):
        """What the card of the take in this folder says about camera 2, or nothing."""
        text, file = self.troubles.get(str(folder), ""), Path(folder) / "cam2.mkv"
        still_open = self.link.busy and self.folder == str(folder)
        if text and not still_open and not (file.is_file() and file.stat().st_size):
            return "Camera 2 recorded nothing in this take."
        return text

    def unwanted(self):
        """A test's folder that goes away with the process: nothing of a test is kept."""
        folder, self.leftover = self.leftover, None
        return folder

    @quiet
    def close(self):
        self.taking = False
        after().hold(False)
        self.awake = False
        self.wake.stop()
        self.end_flash(False)
        if self.test is not None:
            self.drop_test()
        self.link.close(self.unwanted())
        return super().close()

    # ---- ten seconds with both
    @quiet
    def start_test(self):
        if not self.link.live or self.recording or self.test is not None:
            return
        self.test = {"folder": None}
        self.show_state()
        self.run_test()

    @quiet
    def run_test(self):
        if self.test is None or self.test["folder"]:
            return
        self.test["folder"] = tempfile.mkdtemp(prefix=TEST_FOLDER)
        if not self.link.record(self.test["folder"]):
            self.drop_test()
            self.say("Camera 2 is not ready. Try the test again in a moment.", "warn")
            return
        self.frames.clear()
        self.test["began"] = time.monotonic()
        self.say(f"Testing both cameras for {TEST_SECONDS} seconds. Nothing is kept.")
        QTimer.singleShot(TEST_SECONDS * 1000, self, self.end_test)

    def end_test(self):
        if self.test is not None and self.test.get("began") and time.monotonic() - self.test["began"] >= TEST_SECONDS - .5:
            self.test["main"] = pace(self.frames)
            self.link.stop()

    def judge(self, info):
        second = _read_test(Path(self.test["folder"]), info)
        main = self.test.get("main")
        self.drop_test()
        if second is None:
            self.say("The test did not work. " + (info.get("problem") or "Camera 2 recorded nothing."), "warn")
            return
        good, text = verdict(second, main, self.alone, self.height)
        self.say(text, None if good else "warn")
        if good:
            known.put(self.main, self.wanted[0], self.height, check={"needed": self.height == LOW, "pace": round(second["pace"], 1)})
        elif self.height > LOW:
            self.test, self.height = {"folder": None}, LOW
            self.link.open(self.wanted[0], LOW)                     # opened() starts the test again
        self.show_state()

    def drop_test(self):
        test, self.test = self.test, None
        if test and test["folder"]:
            if self.link.busy:                                      # its files are open: saved() clears them away
                self.link.stop()
                self.leftover = test["folder"]
            else:
                shutil.rmtree(test["folder"], ignore_errors=True)
        self.show_state()

    # ---- the flash
    @quiet
    def ask_flash(self):
        if not self.link.live or self.recording or self.test is not None or self.lights is not None:
            return
        if pace(self.frames) is None or flash.now() - self.frames[-1] > 1e9:
            self.say("Press Check picture first: both cameras must be on.", "warn")
            return
        yes = QMessageBox.question(self, "Line up both cameras", flash.WARNING + " Turn your screen's brightness up, sit where you "
                                   "will record and keep still.", QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Cancel)
        if yes == QMessageBox.Ok:
            self.start_flash()

    def start_flash(self):
        self.lights = {"main": [], "second": []}
        self.link.watch_light(True)
        self.window_ = flash.Flash(self)
        self.window_.done.connect(self.end_flash)
        self.window_.begin(self.screen())
        self.show_state()

    def second_light(self, at):
        if self.lights is not None:
            self.lights["second"] += at

    @quiet
    def end_flash(self, whole):
        if self.lights is None:
            return
        lights, self.lights = self.lights, None
        window, self.window_ = self.window_, None
        self.link.watch_light(False)
        if window:
            window.end(False)
            window.deleteLater()
        self.show_state()
        if not whole:
            self.say("Stopped. Nothing was measured.")
            return
        found = flash.compare(lights["main"], lights["second"])
        if found is None:
            self.say("The cameras could not see the screen's light clearly enough. Make the room darker or sit closer, and try again.", "warn")
            return
        known.put(self.main, self.wanted[0], self.height, delay=dict(found, how="flash"))
        ms = round(found["after_main"] * 1000)
        self.say("Camera 2 " + (f"is {abs(ms)} ms {'behind' if ms > 0 else 'ahead of'} the main camera." if ms else "and the main camera agree.")
                 + " The Studio remembers this for these two cameras.")


def _read_test(folder, info):
    """{"whole": the share of pictures that came, "pace"}, from the test's own time record."""
    import numpy as np
    try:
        rows = (folder / "cam2_frames.csv").read_text(encoding="utf-8").splitlines()[1:]
        at = np.array([int(r.split(",")[2]) for r in rows if r.count(",") == 3])
    except (OSError, ValueError):
        return None
    if info.get("problem") or len(at) < 30:
        return None
    steps = np.diff(at) / 1e9
    usual = float(np.median(steps))
    holes = int(np.maximum(np.rint(steps / usual) - 1, 0).sum()) + int(info.get("lost") or 0)
    return {"whole": len(at) / (len(at) + holes), "pace": 1 / usual, "behind": info.get("behind") or 0}
