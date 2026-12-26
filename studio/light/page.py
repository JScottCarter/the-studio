"""The light page: check, screens, screen as a light, camera lock. SPDX-License-Identifier: GPL-3.0-or-later

One fault is shown at a time, the most important one, with what to do about it. What could not be measured is said.
"""
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLabel, QSizePolicy, QVBoxLayout

from studio.core import log
from studio.shell import widgets as w

from . import advice, measure, screen_light
from .backdrop import Cover
from .kit import NOTHING_LIT, picture_of

PAPER_SECONDS = 12
PICTURE_EVERY = .1                  # the little picture need not be smoother than this
NO_PICTURE = 4.0                    # seconds without a picture before the page says so
FACE_EVERY = .25


def sharpness(bgr, box):
    import cv2
    part = measure._inner(bgr, box)
    return float(cv2.Laplacian(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var()) if part.size else None


def face_color(bgr, box):
    import numpy as np
    part = measure._inner(bgr, box)
    if not part.size: return None
    blue, green, red = np.median(measure.to_linear(part[::4, ::4]).reshape(-1, 3), axis=0)
    return (float(red / green), float(blue / green)) if green > .002 else None


class LightPage(QDialog):
    def __init__(self, parent, kit, clock=time.monotonic):
        super().__init__(parent, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.kit, self.clock = kit, clock
        self.setWindowTitle("Studio | Light")
        self.setObjectName("page")
        self.job = None                                                 # "check", "paper", "test" or "lock"
        self.reading = self.meter = self.test = self.before = None
        self.covers = []                                                # of the screen test
        self.found, self.place, self.done_ones = [], 0, set()
        self.last_picture = self.last_search = 0.0
        self.last_frame = clock()
        self.face_was = None                                            # for the camera lock
        self._build()
        self.watch = QTimer(self, interval=500)
        self.watch.timeout.connect(self._monitor)
        self.watch.start()
        kit.sink.videoFrameChanged.connect(self.frame)
        kit.changed.connect(self.show_choices)
        self.finished.connect(self._leave)
        self.changed_since_lock = False
        self.lock_said.setText(kit.lock.said if kit.lock is not None else kit.restored)
        if "could not" not in kit.restored: kit.restored = ""            # told once is enough
        kit.add_key(self)
        self.show_choices()
        self.show_advice()

    @property
    def testing(self): return self.job == "test"

    # ---- how it looks
    def _build(self):
        self.picture = QLabel("Waiting for the camera.")
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setMinimumSize(240, 135)
        self.picture.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.picture.setFixedHeight(210)
        self.legend = w.label("Green: your face. Orange: places so bright that they show no detail, as a lamp, a window or a reflection.",
                              tone="dim", size="small")
        self.legend.hide()
        self.title = w.label("", h=2)
        self.text = w.label("")
        self.more = w.label("", tone="dim", size="small")
        self.again = w.button("Check my light", "primary", on=self.start_check, name="light_check")
        self.skip = w.button("Next hint", on=self.next_hint, name="light_next")
        self.paper = w.button("Check the color with white paper", on=self.start_paper, name="light_paper")
        check = w.card(self.title, self.text, w.flow(self.again, self.skip, self.paper), self.more)

        self.black = QCheckBox("Black during takes")
        self.every = QCheckBox("All screens, not only the one with the words")
        self.now_black = w.button("Black now", small=True, on=self.kit.toggle_black, name="black_now")
        for box, name in ((self.black, "black_takes"), (self.every, "all_screens")):
            box.clicked.connect(lambda on, n=name: self.choose(n, bool(on)))
        screens = w.card(w.label("Dark screens", h=3), w.label(
            "A bright screen lights your face from below and shows in glass behind you. While this page is open, the screens "
            "look as they will in a take. The key L shows them again.", tone="dim", size="small"),
            self.black, self.every, w.flow(self.now_black))

        self.use = QCheckBox("Light my face with the screens during takes")
        self.use.clicked.connect(lambda on: self.choose("screen_light", bool(on)))
        self.style_box, self.side = QComboBox(), QComboBox()
        for key, style in screen_light.STYLES.items(): self.style_box.addItem(style.name, key)
        for key, name in (("auto", "Brighter side: automatic"), ("left", "Brighter side: your left"), ("right", "Brighter side: your right")):
            self.side.addItem(name, key)
        self.style_box.setAccessibleName("Light style"); self.side.setAccessibleName("Brighter side")
        self.style_box.activated.connect(lambda _: self.choose("style", self.style_box.currentData()))
        self.side.activated.connect(lambda _: self.choose("key_side", self.side.currentData()))
        self.about = w.label("", size="small")
        self.try_screen = w.button("Test the screens", on=self.start_test, name="screen_test")
        self.screen_said = w.label("", size="small")
        light = w.card(w.label("Light box: the screens as a light", h=3), self.about, w.flow(self.style_box, self.side), w.label(
            "The test takes about 20 seconds. The screens go black and white a few times. First set each screen to full "
            "brightness and turn Night Light off.", tone="dim", size="small"), w.flow(self.try_screen), self.screen_said, self.use)

        self.hold = w.button("Lock the camera", on=self.toggle_lock, name="camera_lock")
        self.mains = QComboBox()
        for value, name in ((0, "Lamp flicker setting: leave as it is"), (60, "Lamp flicker setting: 60 Hz (Americas)"),
                            (50, "Lamp flicker setting: 50 Hz (Europe and most others)")):
            self.mains.addItem(name, value)
        self.mains.setAccessibleName("Lamp flicker setting")
        self.mains.activated.connect(lambda _: self.choose("mains", self.mains.currentData()))
        self.color = QCheckBox("Suit the color to the light style, while the light box is on")
        self.color.clicked.connect(lambda on: self.choose("style_color", bool(on)))
        self.lock_said = w.label("", size="small")
        lock = w.card(w.label("Camera lock", h=3), w.label(
            "Keeps brightness, color and focus from changing during a take. Set your light first. Everything goes back "
            "as it was when you close the recording window.", tone="dim", size="small"), w.flow(self.hold, self.mains), self.color, self.lock_said)

        self.error = w.label("", tone="bad", size="small")
        self.error.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.box_card = light
        self.scroller = w.scroll_page(w.page_column(self.picture, self.legend, self.error, check, w.SideBySide(w.page_column(screens, lock, "stretch"),
                                                                                                 w.page_column(light, "stretch"))))
        layout.addWidget(self.scroller, 1)
        layout.addWidget(w.row("stretch", w.button("Close", on=self.reject, name="light_close"), margins=(16, 8, 16, 12)))
        for button in self.findChildren(type(self.again)): button.setAutoDefault(False)
        w.fit_dialog(self, 1000, 860)

    def show_light_box(self):
        """Bring its card into view, with the test at hand."""
        if self.kit.get("screen_light") and self.kit.tested() and not self.kit.levels(): self.screen_said.setText(NOTHING_LIT)
        QTimer.singleShot(0, self, lambda: (self.scroller.ensureWidgetVisible(self.box_card), self.try_screen.setFocus()))

    def choose(self, name, value):
        problem = self.kit.set(name, value)
        self.error.setText(problem and "This choice was not kept. " + problem)
        self.error.setVisible(bool(problem))
        if name in ("style", "key_side") and self.kit.levels():
            self.screen_said.setText("Worked out from your last test. Test the screens again to measure this choice.")
        if name not in ("mains", "style_color"): self._light_changed()
        self.show_choices()

    def _light_changed(self):
        if self.kit.lock is None or self.kit.lock.state != "locked": return
        self.changed_since_lock = True
        self._tell_lock()

    def _tell_lock(self):
        lock = self.kit.lock
        said = [lock.said]
        if self.changed_since_lock: said.append("You changed the light after the lock. Unlock the camera and lock it again.")
        if lock.drift is not None and abs(lock.drift) > .1:
            said.append("The light on your face is now %d%% %s than at the lock." % (
                round(100 * abs(lock.drift)), "brighter" if lock.drift > 0 else "darker"))
        self.lock_said.setText(" ".join(said))

    def show_choices(self):
        kit = self.kit
        self.black.setChecked(bool(kit.get("black_takes")))
        self.color.setChecked(bool(kit.get("style_color")))
        self.every.setChecked(bool(kit.get("all_screens")))
        self.now_black.setText("Show the screen again" if kit.backdrop.covers else "Black now")
        for box, name in ((self.style_box, "style"), (self.side, "key_side"), (self.mains, "mains")):
            box.setCurrentIndex(max(0, box.findData(kit.get(name))))
        style = screen_light.STYLES[self.style_box.currentData()]
        self.about.setText(style.about)
        found = kit.get("map")
        here = isinstance(found, dict) and found.get("where") == kit.where()
        self.use.setEnabled(here)
        self.use.setChecked(bool(here and kit.get("screen_light")))
        if not self.screen_said.text():
            self.screen_said.setText("Tested before with this camera and these screens." if here else "Not tested yet with this camera and these screens.")
        idle = self.job is None
        locked = kit.lock is not None and kit.lock.state == "locked"
        for button in (self.again, self.paper, self.try_screen): button.setEnabled(idle)
        self.paper.setEnabled(idle and self.reading is not None and self.reading.face is not None)
        self.hold.setEnabled(idle or self.job == "lock")
        self.hold.setText("Stop" if self.job == "lock" else "Unlock the camera" if locked else "Lock the camera")
        self.mains.setEnabled(idle and not locked)
        self.color.setEnabled(idle and not locked)
        for box in (self.style_box, self.side, self.black, self.every, self.now_black): box.setEnabled(idle)
        self.use.setEnabled(here and idle)
        if self.job == "lock" and self._light_now() != self.light_was:      # by the key L, for one
            self.toggle_lock()
            self.lock_said.setText("The light changed, so the lock was stopped. " + self.lock_said.text())

    # ---- the check, one hint at a time
    def show_advice(self):
        r = self.reading
        self.skip.setVisible(False)
        if r is None:
            self.title.setText("How is your light?")
            self.text.setText("Sit as you will for the take, look at the camera and press Check my light. It takes two seconds.")
            self.more.setText("")
            return
        gaps = advice.not_measured(r)
        if not self.found:
            self.title.setText(advice.summary(r)); self.text.setText("You can record.")
        elif self.place >= len(self.found):
            self.title.setText("That was the last hint"); self.text.setText("Change what you can and check again.")
        else:
            hint = self.found[self.place]
            self.title.setText(hint.title); self.text.setText(hint.text)
            self.skip.setVisible(True)
            self.skip.setText("Next hint" if self.place + 1 < len(self.found) else "Leave it")
        notes = (["Hint %d of %d." % (self.place + 1, len(self.found))] if self.place < len(self.found) > 1 else []) + gaps
        self.more.setText(" ".join(notes))
        self.again.setText("Check again")

    def next_hint(self):
        self.place += 1
        self.show_advice()

    def start_check(self):
        if self.job: return
        self.meter = measure.Meter()
        self.last_frame = self.clock()
        self._go("check")
        self.title.setText("Looking..."); self.text.setText("Keep still and look at the camera."); self.more.setText("")
        self.skip.hide()

    def start_paper(self):
        if self.job or self.reading is None or self.reading.face is None: return
        self.before, self.paper_since = None, self.clock()
        self._go("paper")
        self.title.setText("Hold a white sheet of paper beside your face")
        self.text.setText("Not in front of it, and turned to the same light."); self.more.setText("")
        self.skip.hide()

    # ---- the screen as a light
    def start_test(self):
        if self.job: return
        held = bool(self.kit.lock and "exposure" in self.kit.lock.locked and self.kit.lock.state == "locked")
        home = self.kit.home()
        places = sorted(self.kit.places(), key=lambda place: place[0] != home)      # the one with the words first
        self.tested_screens = [name for name, _ in places][:1 + screen_light.OTHERS]
        self.tested_where = self.kit.where()
        self.test = screen_light.ScreenTest(self.kit.get("style"), self.kit.get("key_side"), held, len(self.tested_screens) - 1)
        self.last_frame = self.clock()
        self._go("test")
        self.covers = [Cover(screen, self.stop_test, self) for _, screen in places]
        self._show_test()
        for cover in reversed(self.covers): cover.show(); cover.raise_()
        self.covers[0].activateWindow()

    def _show_test(self):
        said = self.test.said + " %d%%. Esc stops." % round(100 * self.test.progress)
        for cover, levels, tints in zip(self.covers, screen_light.by_screen(self.test.levels), screen_light.by_screen(self.test.tints)):
            cover.set(levels, tints, said if cover is self.covers[0] else "")

    def screens_changed(self): self._fail("A screen was connected or taken away. Test again.")

    def stop_test(self):
        if self.test: self.test.stop()
        self._end_test()

    def _end_test(self):
        if self.job != "test": return
        test, self.test = self.test, None
        covers, self.covers = self.covers, []
        for cover in covers:
            cover.stop = None
            cover.hide(); cover.deleteLater()
        self._go(None)
        if test.state == "done":
            found = dict(test.map, where=self.tested_where, screens=self.tested_screens) if test.map else None
            try: self.kit.settings.set("light.map", found)
            except Exception as exc:
                self.error.setText("The result was not kept. %s" % exc); self.error.show()
            self.kit.set("screen_light", bool(test.worked))
            self._light_changed()
        told = " Next, lock the camera: its color is then suited to this style." if test.worked and self.kit.warmth() else ""
        self.screen_said.setText(test.said + told)
        self.kit.apply()
        self.show_choices()
        self.raise_(); self.activateWindow()

    # ---- the camera lock
    def _light_now(self): return [(c.levels, c.tints) for c in self.kit.backdrop.covers]

    def toggle_lock(self):
        kit = self.kit
        if kit.lock is not None and (self.job == "lock" or kit.lock.state == "locked"):
            kit.unlock()
            self._go(None)
            self.lock_said.setText(kit.last_said)
            return
        if self.job == "lock":                                          # the camera went meanwhile, and the lock with it
            self._go(None)
            self.lock_said.setText(kit.last_said)
            return
        if self.job: return
        self.changed_since_lock = False
        self.light_was = self._light_now()
        lock = kit.start_lock(self.clock())
        self.last_frame = self.clock()
        self._go("lock" if lock.state in ("settling", "checking") else None)
        self.lock_said.setText(lock.said)

    # ---- pictures
    def _go(self, job):
        self.job = job
        self.show_choices()

    def frame(self, frame):
        now = self.clock()
        if self.job is None and now - self.last_picture < PICTURE_EVERY: return
        try: bgr = picture_of(frame)
        except Exception as exc:
            log.get("light").warning("a picture could not be read: %s", exc)
            return
        if bgr is None: return
        self.last_frame = now
        if now - self.last_picture >= PICTURE_EVERY and self.job != "test":
            self.last_picture = now
            self._show(frame, bgr if self.reading is not None and self.job is None else None, now)
        if self.job:
            try: getattr(self, "_" + self.job)(bgr, now)
            except Exception as exc:
                log.get("light").exception("the light page")
                self._fail("This did not work. %s" % exc)

    def _show(self, frame, marked, now):
        """With `marked`, the picture's numbers: where the face and the bright spots are, from the first check on."""
        image = frame if not hasattr(frame, "toImage") else frame.toImage()
        ratio = self.devicePixelRatioF()
        small = QPixmap.fromImage(image.scaled(int(self.picture.width() * ratio), int(self.picture.height() * ratio),
                                               Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.legend.setVisible(marked is not None)
        if marked is not None:
            box, (down, across) = self._face(marked, now), marked.shape[:2]
            painter = QPainter(small)
            shapes = [("#FF9F2E", s) for s in measure.bright_spots(marked, box)]
            if box: shapes.append(("#3DDC84", (box[0] / across, box[1] / down, box[2] / across, box[3] / down)))
            for shade, (x, y, wide, high) in shapes:
                painter.setPen(QPen(QColor(shade), 2 * ratio))
                painter.drawRect(QRectF(x * small.width(), y * small.height(), wide * small.width(), high * small.height()))
            painter.end()
        small.setDevicePixelRatio(ratio)
        self.picture.setPixmap(small)

    def _face(self, bgr, now):
        search = now - self.last_search >= FACE_EVERY or self.job is not None and self.kit._box is None
        if search: self.last_search = now
        return self.kit.face(bgr, search)

    def _check(self, bgr, now):
        self.meter.add(bgr, now)
        if not self.meter.done: return
        self.reading, self.meter = self.meter.result(), None
        self.found, self.place = advice.advise(self.reading), 0
        self._go(None)
        self.show_advice()

    def _paper(self, bgr, now):
        box = self._face(bgr, now)
        if self.before is None: self.before = bgr; return
        paper = measure.find_paper(bgr, box, self.before) if box and now == self.last_search else None
        if not paper and now - self.paper_since < PAPER_SECONDS: return
        self.before = None
        if paper:
            measure.with_paper(self.reading, paper)
            hints = [a for a in advice.advise(self.reading) if a.key == "cast"]
            self.found = hints + [a for a in self.found if a.key != "cast"]
            self.place = 0
        self._go(None)
        self.show_advice()
        if not paper:
            self.title.setText("The paper was not seen clearly")
            self.text.setText("Nothing was changed. Hold the sheet flat beside your face, away from windows and white walls, and try again.")
        elif not hints:
            self.title.setText("The color is good"); self.text.setText("The white sheet looks white.")

    def _test(self, bgr, now):
        self.test.feed(screen_light.look(bgr, self._face(bgr, now)), now)
        if self.test.state == "running": self._show_test()
        else: self._end_test()

    def _lock(self, bgr, now):
        box, lock = self._face(bgr, now), self.kit.lock
        if box: self.face_was = box
        if lock.searching:                                              # too dark to find a face: where it was a moment ago
            lock.feed(measure.face_level(bgr, self.face_was) if self.face_was else None, now)
        elif box: lock.feed(measure.face_level(bgr, box), now, face_color(bgr, box), sharpness(bgr, box))
        else: lock.feed(None, now)
        self.lock_said.setText(lock.said)
        if lock.state not in ("settling", "checking"): self._go(None)

    def _monitor(self):
        """The camera may stop sending while a job waits for pictures."""
        now = self.clock()
        if self.job and now - self.last_frame > NO_PICTURE: self._fail("No picture comes from the camera. Close this page, press Check picture, "
                                                                        "and open it again.")
        lock = self.kit.lock
        if self.job is None and lock and lock.state == "locked": self._tell_lock()

    def _fail(self, why):
        job = self.job
        if job == "test":
            self.test._stop(why); self._end_test()
        elif job == "lock":
            self.kit.unlock(); self._go(None); self.lock_said.setText(why + " " + self.kit.last_said)
        else:
            self.meter = self.before = None
            self._go(None)
            self.title.setText("The check stopped"); self.text.setText(why)

    def _leave(self, *_):
        self.watch.stop()
        for signal, slot in ((self.kit.sink.videoFrameChanged, self.frame), (self.kit.changed, self.show_choices)):
            try: signal.disconnect(slot)
            except (RuntimeError, TypeError): pass
        if self.job == "test": self.stop_test()
        elif self.job == "lock": self.kit.unlock()
        self.job = None
