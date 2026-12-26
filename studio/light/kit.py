"""The light, as the recording window sees it. SPDX-License-Identifier: GPL-3.0-or-later

    self.light = LightKit(self, settings, sink, camera, strip)
    layout.addWidget(self.light.button)      # opens the light page
    layout.addWidget(self.light.box)         # "Light box: off": the screen as a light, one press for on and off
    layout.addWidget(self.light.uncover)     # "Show the screen (L)", there only while screens are covered
    self.light.picture = lambda: ...         # whether the camera's picture runs. When it does not, the two buttons emit
                                             # needs_picture first, and ready() then opens the page that was asked for
    self.light.note()                        # a sentence to show before a take, or ""
    self.light.take(True) ... take(False)    # black screens, or the screen as a light, for as long as a take runs
    self.light.details()                     # for the take's own record, also after the take and after close()
    self.light.camera_off()                  # before the picture is stopped while the window stays open
    self.light.warning                       # after a take: a sentence for its card, or ""
    self.light.close()                       # before the camera is stopped: its own settings come back

`sink` is the QVideoSink the camera's picture goes through, not mirrored. `camera()` is the chosen QCameraDevice.
`strip()` is the window that holds the words. All screens are covered in a take, black or lit, whichever of them has the
words; with `all_screens` off only the one that has them when the take starts, and one they move to. What a screen shows
does not depend on where the words are, so they can move to another screen in a take.
"""
from pathlib import Path
import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage, QShortcut

from studio.core import log, paths
from studio.shell import widgets as w

from . import measure, screen_light
from .backdrop import WHITE, Backdrop
from .camera_controls import open_controls
from .camera_lock import CameraLock, restore_leftover

PATIENCE = 15                       # seconds that a page waits for the camera's picture
HELP_SECONDS = 5                    # the covered screen says how to get it back for this long
HELP = "L shows the screen again."
NOTHING_LIT = "In this style the light box stays dark, going by your last test. Choose another style under Light, or test again."
DRIFT_EVERY = 1.0                   # seconds between two looks at the face while the camera is locked


def picture_of(frame):
    """A camera frame as OpenCV has it (blue, green, red), or None."""
    import numpy as np
    image = frame if isinstance(frame, QImage) else frame.toImage() if frame.isValid() else QImage()
    if image.isNull(): return None
    image = image.convertToFormat(QImage.Format_BGR888)
    raw = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return raw[:, :image.width() * 3].reshape(image.height(), image.width(), 3).copy()


class LightKit(QObject):
    changed = Signal()
    needs_picture = Signal()

    def __init__(self, owner, settings, sink, camera, strip=None, *, opener=open_controls, store=None):
        super().__init__(owner)
        self.owner, self.settings, self.sink, self.camera = owner, settings, sink, camera
        self.strip = strip or (lambda: owner)
        self.opener = opener
        self.store = Path(store) if store else Path(paths.data_dir()) / "camera_settings_to_restore.json"
        self.backdrop = Backdrop(self)
        self.backdrop.screens_changed.connect(self._screens_changed)
        self.page = self.lock = None
        self._plan = None, None                                         # what the levels were worked out from, and they
        self._home = None                                               # the screen with the words when the take began
        self.taking = self.black_now = self.lifted = self.closed = False
        self._detector = None
        self._box = None                                                # the face, as the last search found it
        self._seen = 0.0
        self.button = w.button("Light", on=self.open_page, name="light_page")
        self.button.setToolTip("Check the light on your face, darken the screens, or use the screens as a light")
        self.box = w.button("Light box: off", on=self.light_box, name="light_box")
        self.box.setToolTip("Light your face with your screens during takes. The first time, the Studio tests how they light you")
        self.picture = lambda: True
        self._asked = None                                              # (page's place, when) while the camera starts
        self.uncover = w.button("Show the screen (L)", on=self.toggle_black, name="light_uncover")
        self.uncover.hide()
        self._keyed = []
        self._record = None                                             # what the last take had
        self.warning = self._ended = ""                                 # a lock that was lost, for the take and for note()
        self.add_key(owner)
        self.help = QTimer(self, singleShot=True, interval=HELP_SECONDS * 1000)
        self.help.timeout.connect(lambda: self.backdrop.say(""))
        self.follow = QTimer(self, interval=500)                        # the words may move to another screen
        self.follow.timeout.connect(self._follow)
        QCoreApplication.instance().aboutToQuit.connect(self.close)
        self.restored = ""
        try: self.restored = restore_leftover(self.store, opener) if self.store.exists() else ""
        except Exception as exc: log.get("light").warning("camera settings of an earlier session: %s", exc)
        sink.videoFrameChanged.connect(self._watch)
        self.show_box()

    # ---- choices
    def get(self, name):
        from studio.settings.store import DEFAULT_SETTINGS
        got = self.settings.get("light." + name)
        return DEFAULT_SETTINGS["light"][name] if got is None else got

    def set(self, name, value):
        """Returns a sentence when the choice could not be kept."""
        try: self.settings.set("light." + name, value)
        except Exception as exc: return str(exc)
        self.apply()
        return ""

    def where(self):
        """An earlier screen test holds for this camera and these screens."""
        camera = self.camera()
        return "%s|%s|%s" % (camera.description() if camera else "", "all" if self.get("all_screens") else self.home(),
                             ";".join(sorted(self.screens())))

    def tested(self):
        found = self.get("map")
        return isinstance(found, dict) and found.get("where") == self.where()

    def show_box(self):
        self.box.setText("Light box: on" if self.levels() else "Light box: off")

    def light_box(self):
        """The other way than the button says now. Without a test of this camera and these screens, or when nothing would
        light up, the page opens at the test, which switches it on."""
        if self.taking or self.closed: return
        wanted = not self.box.text().endswith("on")
        problem = self.set("screen_light", wanted) if self.tested() or not wanted else ""
        if problem: log.get("light").warning("the light box: %s", problem)
        if problem or wanted and not self.levels(): self.open_page("box")

    def levels(self):
        """What the screens show in a take, as screen_light plans it, or None when they are not to be a light."""
        found = self.get("map")
        if not self.get("screen_light") or not isinstance(found, dict) or found.get("where") != self.where(): return None
        names, usable = found.get("screens"), found.get("usable")
        if not isinstance(names, list) or not isinstance(usable, list) or len(usable) != screen_light.COUNT + len(names) - 1: return None
        asked = repr((found, self.get("style"), self.get("key_side")))
        if asked != self._plan[0]: self._plan = asked, screen_light.plan_for(found, self.get("style"), self.get("key_side"))
        got = self._plan[1]
        return got if got and any(got) else None

    def lit(self):
        """{screen: (its six levels, their colors)}, empty when they are not to be a light."""
        levels, found = self.levels(), self.get("map")
        if not levels: return {}
        colors = screen_light.colors_for(found, self.get("style"), self.get("key_side"))
        return dict(zip(found["screens"], zip(screen_light.by_screen(levels), screen_light.by_screen(colors))))

    def note(self):
        """What the person should know before a take, or nothing."""
        said = [self.restored] if "could not" in self.restored else []
        if self.get("screen_light") and self.get("map") and self.levels() is None:
            said.append(NOTHING_LIT if self.tested() else"The light box was tested with another camera or other screens. Test it again under Light, or the screens stay dark.")
        if self.lock is not None and self.lock.said.startswith("No longer"): said.append(self.lock.said)
        elif self._ended: said.append(self._ended)
        return " ".join(said)

    # ---- the screens
    @staticmethod
    def screens():
        """{name: screen}. Two of the same make and size are told apart by their places."""
        found = {}
        for screen in sorted(QGuiApplication.screens(), key=lambda s: s.geometry().topLeft().toTuple()):
            name = "%s %dx%d" % ((screen.name(),) + tuple(round(v * screen.devicePixelRatio()) for v in screen.size().toTuple()))
            found[name if name not in found else "%s #%d" % (name, len(found) + 1)] = screen
        return found

    def _words_on(self, screens):
        """The name of the screen that has the words now."""
        window = self.strip() or self.owner
        for wanted in (window.screen(), QGuiApplication.primaryScreen()):
            for name, screen in screens.items():
                if screen is wanted: return name
        return next(iter(screens), "")

    def home(self):
        """The screen that has the words, in a take the one that had them when it began."""
        screens = self.screens()
        return self._home if self._home in screens else self._words_on(screens)

    def places(self):
        """[(name, screen)] of all that is to be covered, in an order that does not depend on the words."""
        screens = self.screens()
        wanted = screens if self.get("all_screens") else (self.home(), self._words_on(screens))
        return [(name, screen) for name, screen in screens.items() if name in wanted]

    def apply(self):
        """Cover the screens, or uncover them, as things stand now."""
        if self.closed: return
        self.show_box()
        testing = self.page is not None and self.page.testing
        during = self.taking or self.page is not None
        lit = self.lit() if during else {}
        had = bool(self.backdrop.covers)
        if testing: pass                                                # it has its own covers, on top of these
        elif self.black_now or (during and not self.lifted and (self.get("black_takes") or lit)):
            self.backdrop.show([(screen, lit.get(name, (screen_light.BLACK, WHITE))) for name, screen in self.places()],
                               (self.owner, self.strip(), self.page))
            self.add_key(self.strip())
            if not had:
                self.backdrop.say(HELP); self.help.start()
        else: self.backdrop.hide()
        covered = bool(self.backdrop.covers)
        self.uncover.setVisible(covered)
        self.follow.start() if covered else self.follow.stop()
        if self.taking: self._note_take()
        self.changed.emit()

    @property
    def covered(self): return bool(self.backdrop.covers)

    def toggle_black(self):
        """Covered screens are shown again, for the rest of the take too: one press is always the way out. Otherwise the
        screens go black until the next press."""
        if self.closed: return
        during = self.taking or self.page is not None
        if self.backdrop.covers: self.black_now, self.lifted = False, during
        else:
            self.lifted = False
            self.black_now = not (during and (self.get("black_takes") or self.levels()))
        self.apply()

    def _follow(self):
        if self.page is not None and self.page.testing: return
        if self.backdrop.stale([screen for _, screen in self.places()], self.strip()): self.apply()

    def _screens_changed(self):
        if self.closed: return
        if self.page is not None and self.page.testing: self.page.screens_changed()
        elif self.backdrop.covers: self.apply()
        else: self.show_box()

    def add_key(self, window):
        """L in this window. Once for each: two shortcuts on one key cancel each other."""
        if window is None or any(window is known for known in self._keyed): return
        self._keyed.append(window)
        shortcut = QShortcut("L", window)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(self.toggle_black)

    def take(self, running):
        if self.closed or bool(running) == self.taking: return
        if running:
            if self.page is not None: self.page.reject()
            self._record, self.warning, self._ended = None, "", ""
            if self.lock is not None and self.lock.state == "locked" and not self.lock.confirm():
                self.warning = self.lock.said                           # it may have been unplugged since
        else:
            self._note_take()
            self.black_now = False                                      # the take is shown next
        self._home = self._words_on(self.screens()) if running else None
        self.taking, self.lifted = bool(running), False
        for button in (self.button, self.box): button.setEnabled(not self.taking)
        self.apply()

    # ---- the face
    def face(self, bgr, search=True):
        """The face's box in this picture, searched for, or the last one."""
        if search:
            if self._detector is None:
                from studio.faces.track_face import make_detector
                self._detector = make_detector()
            self._box = measure.find_face(self._detector, bgr)
        return self._box

    # ---- the camera's own settings
    def start_lock(self, now):
        self.unlock()
        self._ended = ""
        camera = self.camera()
        controls = self.opener(bytes(camera.id()), camera.description()) if camera else None
        self.lock = CameraLock(controls, self.store)
        self.lock.start(now, self.get("mains") or None, self.warmth())
        return self.lock

    def warmth(self):
        """How the light style wants the skin's color, or None: as the camera has it."""
        if not self.get("style_color") or not self.levels(): return None
        return screen_light.STYLES.get(self.get("style"), screen_light.STYLES["natural"]).warmth

    def unlock(self):
        """Everything as it was. True when the camera confirmed it, or nothing was changed."""
        lock, self.lock = self.lock, None
        if lock is None: return True
        try: ok = lock.undo()
        finally:
            if lock.controls: lock.controls.close()
        self.last_said = lock.said
        return ok

    last_said = ""

    def camera_off(self):
        """The picture stops, and a lock with it. The person is told with the next picture."""
        self._asked, lock = None, self.lock
        ours = lock is not None and lock.state == "locked" and lock.locked - lock.already
        if not self.unlock(): self._ended = self.last_said
        elif ours: self._ended = "The camera is no longer locked. Lock it again under Light."

    def _watch(self, frame):
        """With the camera locked, look once a second whether the face's light is still what it was."""
        now = time.monotonic()
        if self.lock is None or self.lock.state != "locked" or now - self._seen < DRIFT_EVERY: return
        self._seen = now
        try:
            bgr = picture_of(frame)
            if bgr is None: return
            box = self.face(bgr)
            self.lock.feed(measure.face_level(bgr, box) if box else None, now)
        except Exception as exc:                                        # never a reason to lose a take
            log.get("light").warning("watching the light: %s", exc)

    def details(self):
        """During a take as it is now; afterwards as it was."""
        if self.taking and not self.closed: self._note_take()
        return dict(self._record) if self._record else self._now()

    def _note_take(self):
        now = self._now()
        if self._record:
            now["shown_again"] = self._record["shown_again"] or now["shown_again"]
            if now["face_light_change"] is None:                        # looking away at the end does not undo a measurement
                now["face_light_change"] = self._record["face_light_change"]
        self._record = now

    def _now(self):
        lock = self.lock if self.lock and self.lock.state == "locked" else None
        covers = self.backdrop.covers
        levels = self.levels() if any(any(cover.levels) for cover in covers) else None
        return dict(locked=sorted(lock.locked) if lock else [], face_light_change=lock.drift if lock else None,
                    screen_light=list(levels) if levels else None, style=self.get("style") if levels else None,
                    black=bool(covers and not levels),
                    shown_again=self.lifted)

    # ---- the page
    def ready(self):
        """The camera's picture runs now."""
        asked, self._asked = self._asked, None
        if asked and time.monotonic() - asked[1] < PATIENCE and self.picture(): self.open_page(asked[0])

    def open_page(self, at=""):
        """`at` "box" shows the part about the screen as a light."""
        if self.page is not None or self.taking or self.closed: return
        if not self.picture():
            self._asked = at, time.monotonic()
            self.needs_picture.emit()
            return
        from .page import LightPage
        self.page = LightPage(self.owner, self)
        self.page.finished.connect(self._page_closed)
        self.apply()
        self.page.open()
        if at == "box": self.page.show_light_box()

    def _page_closed(self, *_):
        page, self.page = self.page, None
        self.lifted = False
        if page: page.deleteLater()
        self.apply()
        if self.owner.isVisible(): self.owner.activateWindow()          # the keys of a take go there

    def close(self):
        if self.closed: return
        if self.taking: self._note_take()
        if self.page is not None: self.page.reject()
        self.follow.stop(); self.help.stop()
        self.button.setEnabled(False); self.box.setEnabled(False); self.uncover.hide()
        self.closed, self.taking, self.black_now = True, False, False
        try: self.sink.videoFrameChanged.disconnect(self._watch)
        except (RuntimeError, TypeError): pass
        self.backdrop.hide()
        self.unlock()
