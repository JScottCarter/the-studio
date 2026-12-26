"""One reading strip, docked in Capture or floating under the lens. SPDX-License-Identifier: GPL-3.0-or-later"""
import math
import sys

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QDialog, QSizePolicy, QVBoxLayout, QWidget

from studio.camera2.marks import row_cameras
from studio.core import log
from studio.shell import widgets as w

from . import prompt_keys, take_files
from .prompter import phrases, sentence_step
from .prompt_options import StripOptions
from .prompt_scroll import ReadingArea
from .prompt_settings import FONT, LIMITS, StripSettings

LETTERS_CM = 1.6        # the text size that is chosen by itself, where the lines fit: easy to read from a desk's distance
DOCKED = (3, 56)        # most lines inside Record, and the size that always fits it
ROOM = (330, .36)       # pixels, or this share of the screen, for the words inside Record: its buttons must stay on the screen
TALL = .6               # of the screen's height, the most for the words of the floating strip
STEP = 4                # pixels for one press of A+
EDGE = 6                # pixels at the sides that resize the strip


def pixels_per_cm(screen):
    """Of the size Windows reports for the screen. Some screens report nonsense, and then the usual 96 dots an inch hold."""
    dots = screen.physicalDotsPerInchX()
    return (dots if 60 <= dots <= 240 else 96) / 2.54


class FloatingWindow(QDialog):
    """A bare window, so that no title bar pushes the words away from the lens."""
    def __init__(self, strip):
        # Qt.Tool also activates the owner's window shortcuts, making identical
        # keys ambiguous. A modeless child dialog has its own shortcut scope.
        super().__init__(strip.owner, Qt.Dialog | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.strip = strip
        self.back = 1.0
        self.setWindowTitle("Studio • Prompt")
        self.setObjectName("strip")
        self.setStyleSheet("#strip QLabel { color: #eceae6; }")         # on the strip's own dark background in both themes
        self.setSizeGripEnabled(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(EDGE, 0, EDGE, EDGE)
        self.setMouseTracking(True)
        self.settle = QTimer(self, singleShot=True, interval=500)
        self.settle.timeout.connect(strip.settled)

    def _edges(self, spot):
        edges = Qt.Edges()
        if spot.x() < EDGE:
            edges |= Qt.LeftEdge
        elif spot.x() >= self.width() - EDGE:
            edges |= Qt.RightEdge
        return edges | Qt.BottomEdge if spot.y() >= self.height() - EDGE else edges

    def mouseMoveEvent(self, event):
        edges = self._edges(event.position())
        side, bottom = edges & (Qt.LeftEdge | Qt.RightEdge), edges & Qt.BottomEdge
        self.setCursor(Qt.ArrowCursor if not edges else Qt.SizeVerCursor if not side else Qt.SizeHorCursor if not bottom
                       else Qt.SizeBDiagCursor if edges & Qt.LeftEdge else Qt.SizeFDiagCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and (edges := self._edges(event.position())) and self.windowHandle():
            self.windowHandle().startSystemResize(edges)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:        # Record decides what Escape does
            event.accept()
        else:
            super().keyPressEvent(event)

    def set_background(self, percent):
        """True when Windows has to make the window anew, which the caller does by showing it again."""
        self.back = percent / 100
        clear = percent < 100
        self.update()
        if self.testAttribute(Qt.WA_TranslucentBackground) == clear:
            return False
        self.hide()
        self.setAttribute(Qt.WA_TranslucentBackground, clear)
        self.setAttribute(Qt.WA_NoSystemBackground, clear)
        self.destroy()
        return True

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(Qt.NoPen)
        # Fully clear parts would let clicks fall through to the program behind.
        painter.setBrush(QColor(16, 18, 22, max(1, round(255 * self.back))))
        painter.drawRect(self.rect()) if self.back == 1 else painter.drawRoundedRect(QRectF(self.rect()), 10, 10)

    def moveEvent(self, event):
        super().moveEvent(event)
        self.settle.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.settle.start()


class PromptStrip(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.settings = StripSettings(getattr(getattr(owner.parent(), "services", None), "settings", None))
        self.window_box = FloatingWindow(self)
        self.window_box.finished.connect(self.dock)
        self.setCursor(Qt.ArrowCursor)          # not the resizing one of the edges around it
        self.click_through = self.closed = False
        self.asked_width = self.fitted = None
        self.away = False                       # it stands at camera 2 now
        self.was_docked = False                 # and goes back into Record after that
        self.put = QPoint()                     # where the Studio itself put the middle of its top edge
        self.at = None                          # the screen the floating strip is on
        self.placing = False                    # the person is choosing its place for camera 2
        self.stay = False                       # docked by hand at camera 2: no more moves in this take
        self.cams_of, self.row_cams = None, []
        self.can_hide = sys.platform == "win32"
        self.message = ""
        self.options = None
        self.wheel_delta = 0
        self.screen_area = ReadingArea(owner.rows)
        self.screen_area.setObjectName("readingArea")
        self.screen_area.setToolTip("Wheel moves one line. Ctrl + wheel changes text size. Drag moves the floating strip.")
        self.screen_area.set_look(lines=min(DOCKED[0], self.settings["lines"]), mirror=self.settings["mirror"], centre=self.settings["centre"])
        self.counter = w.label("", size="small", wrap=False)
        self.state = w.label("", size="small")
        self.state.hide()
        self.first = w.button("Start over", small=True, on=owner.start_over)
        self.prev = w.button("↑ Back", small=True, on=lambda: owner.seek(owner.index - 1))
        self.next = w.button("Next ↓", small=True, on=lambda: owner.seek(owner.index + 1))
        self.pause = w.button("Pause words", small=True, on=owner.toggle)
        self.pause.setEnabled(False)
        self.smaller = w.button("A−", small=True, on=lambda: self.zoom(-STEP))
        self.larger = w.button("A+", small=True, on=lambda: self.zoom(STEP))
        self.more = w.button("Strip options", small=True, on=self.show_options, name="strip_options")
        self.detach = w.button("Float prompt", small=True, on=self.toggle_window)
        self.first.setToolTip("Home · Return to the first line. In a take: saves it and begins a new one")
        self.prev.setToolTip("Up · Previous line     Page Up · Sentence back")
        self.next.setToolTip("Down · Next line     Page Down · Next sentence")
        self.pause.setToolTip("Space · Pause or resume the words only")
        self.smaller.setToolTip("Minus · Smaller words")
        self.larger.setToolTip("Plus · Larger words. A floating strip gets wider when they need it")
        self.smaller.setAccessibleName("Decrease text size")
        self.larger.setAccessibleName("Increase text size")
        self.detach.setToolTip("Put the words right under the camera, apart from the picture")
        self.more.setToolTip("Ctrl+O · Width, line length, background, mirror, keys and more")
        # Stays in Record while the strip floats: the way back when the mouse goes through the strip.
        self.way_out = w.button("Mouse passes through the strip. Turn off", "primary",
                                on=lambda: self.set_click_through(False), name="click_through_off")
        self.way_out.hide()
        self.aside = w.flow(self.way_out, w.button("Strip options", small=True, on=self.show_options, name="strip_options_aside"))
        self.aside.hide()
        self.controls = w.flow(self.first, self.prev, self.pause, self.next, self.counter,
                               self.smaller, self.larger, self.more, self.detach)
        # Its size hint is one button to a line. Only the height for the width it really gets may count.
        policy = self.controls.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Preferred)
        self.controls.setSizePolicy(policy)
        self.counter.setMinimumHeight(36)              # as the small buttons, in the middle of the row of buttons
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.screen_area, 1)
        layout.addWidget(self.controls)
        layout.addWidget(self.state)
        self.set_font(self.settings["font_px"])
        for window in (owner, self.window_box):
            for key, action in (("Up", self.prev.click), ("Down", self.next.click),
                                ("Left", lambda: self.sentence(-1)), ("Right", lambda: self.sentence(1)),
                                ("PgUp", lambda: self.sentence(-1)), ("PgDown", lambda: self.sentence(1)),
                                ("Home", self.first.click), ("Space", self.pause.click),
                                ("+", self.larger.click), ("-", self.smaller.click),
                                ("Ctrl+O", self.show_options),
                                ("Ctrl+Shift+Down", lambda: self.set_lines(self.settings["lines"] + 1)),
                                ("Ctrl+Shift+Up", lambda: self.set_lines(self.settings["lines"] - 1))):
                shortcut = QShortcut(QKeySequence(key), window)
                shortcut.setAutoRepeat(False)
                shortcut.activated.connect(action)
        self.keys = prompt_keys.GlobalKeys((owner, self.window_box))
        self.keys.changed = self.refresh_options
        self.add_global_action("click_through", "Mouse through the strip, on or off", "F11, Ctrl+Alt+T",
                               lambda: self.set_click_through(not self.click_through), lambda: self.floating)
        self.add_global_action("pause_words", "Pause or resume the words", "Ctrl+Alt+P", self.pause.click)
        steady = lambda: owner.mode.currentIndex() == 0
        self.add_global_action("faster", "Steady words faster", "Ctrl+Up", lambda: self.change_pace(5), steady)
        self.add_global_action("slower", "Steady words slower", "Ctrl+Down", lambda: self.change_pace(-5), steady)
        self.add_global_action("record", "Record, then pause or resume the words", "F8, Ctrl+Alt+R", owner.record_or_pause)
        self.add_global_action("stop", "Stop and save", "F10, Ctrl+Alt+S", owner.press_stop)
        self.add_global_action("start_over", "Save this take and start over", "F9, Ctrl+Alt+N", owner.start_over)
        self.add_global_action("marker", "Put a marker in the take", "F7, Ctrl+Alt+M", owner.drop_marker)
        owner.mode.currentIndexChanged.connect(lambda _: self.keys.sync())
        owner.cameras.currentIndexChanged.connect(self.camera_changed)
        QTimer.singleShot(0, self, self.opened)

    # ------------------------------------------------------------ what others use
    def add_global_action(self, name, label, keys, function, when=None):
        """A key, or several with commas between, that also works while another program is in front, as long as `when()`."""
        self.keys.add(name, label, keys, function, when)

    def close_strip(self):
        """Record ends: give the keys back to other programs."""
        self.closed = True
        self.keys.stop()
        if self.options:
            self.options.close()
        if self.window_box.settle.isActive():
            self.window_box.settle.stop()
            self.remember_place()

    def opened(self):
        """Record's window is up. Continue as the person left it."""
        if self.closed or not self.owner.isVisible():
            return
        if self.settings["global_keys"]:
            self.keys.start()
        if self.settings["floating"] and self.owner.rows and not self.floating:
            self.toggle_window(activate=False)

    def event(self, event):
        # Record calls close() when it lets go of its devices.
        if event.type() == event.Type.Close:
            self.close_strip()
            event.ignore()                      # its window stays open to tell how the take ended
            return True
        return super().event(event)

    # ------------------------------------------------------------ the words
    def change_pace(self, step):
        if self.owner.mode.currentIndex() == 0:
            self.owner.pace.setValue(self.owner.pace.value() + step)

    def sentence(self, direction):
        d = self.owner
        d.seek(sentence_step(d.rows, d.index, direction))

    def set_phrase(self, letters):
        """Break the script again. The same words stay in front of the person. False while a take runs."""
        d = self.owner
        rows = phrases(take_files.read_script(d.project), letters)
        area = self.screen_area
        old = d.rows

        def place(row):
            read, now = sum(len(r.split()) for r in old[:row]), 0
            while now + 1 < len(rows) and len(rows[now].split()) <= read:
                read -= len(rows[now].split())
                now += 1
            return now
        index, first = place(d.index), place(d.first)
        before, area.rows = area.rows, rows or ["Speak freely"]
        if not d.set_rows(rows, index):
            area.rows = before
            return False
        d.first = first                         # where a line that is read again begins
        d.phrase_chars = self.settings["phrase_chars"] = letters
        self.set_font(self.settings["font_px"])
        area.set_look()                         # new words, even where the size stays
        d.show_words(reset=True)
        return True

    @property
    def labels(self):
        """The confirmed cue and two upcoming text layouts, independent of visual lag."""
        return [self.screen_area.cue(self.owner.index + i) for i in range(3)]

    def display(self, *, reset=False):
        d = self.owner
        count = len(d.rows)
        self.screen_area.follow(d.index, d.paused, reset)
        self.counter.setText(f"{d.index + 1} / {count}" if count else "")
        self.first.setEnabled(d.index > 0 or d.phase in ("countdown", "recording", "tail"))
        self.prev.setEnabled(d.index > 0)
        self.next.setEnabled(d.index + 1 < count)
        self.detach.setEnabled(bool(count))
        if self.floating and self.screen_area.minimumHeight() != self.fitted:
            self.fit_height()                   # a line that is broken in two needs more, for as long as it is shown
        self.update_state()

    def update_state(self):
        d = self.owner
        self.follow_camera()
        if d.phase == "recording":
            text = "Words paused, still recording" if d.paused else "Recording"
            if d.prompt_warning:
                text += "  •  Prompt backup failed. See Record."
        elif d.phase in ("countdown", "tail"):
            text = "Recording, countdown" if d.phase == "countdown" else "Recording the last seconds"
        elif d.phase == "rehearsing":
            text = ("Microphone check" if d.checking_mic else "Practice" if d.practicing else "Voice test") + "  •  No recording"
            if d.paused:
                text += "  •  Words paused"
        elif d.phase in ("starting", "stopping"):
            text = "Starting recorder…" if d.phase == "starting" else "Finishing recording…"
        else:
            text = "Not recording"
        if d.voice and not d.voice.ready:
            text += "  •  Loading local speech recognition"
        self.state.setText(text)

    # ------------------------------------------------------------ its look
    @property
    def font_px(self):
        return self.screen_area.typeface.pixelSize()

    def set_font(self, pixels):
        """0: as large as the longest line allows."""
        self.settings["font_px"] = pixels
        self.fit_font()
        self.refresh_options()

    def fit_font(self):
        """The chosen size, or the usual one, as far as every line stays whole. The strip may be on a smaller screen now."""
        area, floats = self.screen_area, self.window() is self.window_box
        screen = floats and self.at or self.owner.screen()
        most = self.floating_most(screen) if floats else self.docked_most()
        usual = round(LETTERS_CM * pixels_per_cm(screen))
        if not floats:                          # all the chosen lines stay in sight until the person wants larger words
            usual = min(DOCKED[1], usual)
        chosen = self.settings["font_px"]
        pixels = min(most, chosen if chosen and not floats else area.largest_font(chosen or usual, FONT[0]))
        if pixels != self.font_px:
            area.set_font_size(pixels)
        self.fit_lines()
        self.smaller.setEnabled(pixels > FONT[0])
        self.larger.setEnabled(pixels < most)
        self.updateGeometry()

    def floating_most(self, screen):
        """The largest text with which the lines fit the screen."""
        area, size = self.screen_area, screen.availableGeometry().size()
        tall = (TALL * size.height() / self.settings["lines"] - area.gap - 1) * self.font_px / area.line_height
        wide = FONT[1] * (size.width() - 2 * EDGE - 2 * area.margin - 2) / (area.width_for(FONT[1]) - 2 * area.margin - 2)
        return int(max(FONT[0], min(FONT[1], tall, wide)))

    def docked_room(self):
        return max(ROOM[0], round(ROOM[1] * self.owner.screen().availableGeometry().height()))

    def docked_most(self):
        """The largest text inside Record: the line being read and the next one fit its height, and no line is broken."""
        area = self.screen_area
        tall = int((self.docked_room() / 3 - area.gap - 1) * self.font_px / area.line_height)
        return max(DOCKED[1], min(FONT[1], tall, area.largest_font(FONT[1], FONT[0])))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit_font()

    def zoom(self, change):
        if change < 0 or self.larger.isEnabled():
            most = self.floating_most(self.at) if self.floating else FONT[1]
            pixels = max(FONT[0], min(most, self.font_px + change))
            if self.floating and change > 0:    # wider rather than broken lines
                box, screen = self.window_box, self.window_box.screen()
                wide = min(screen.geometry().width(), self.screen_area.width_for(pixels) + 2 * EDGE)
                if wide > box.width():
                    self.set_width(math.ceil(10 * wide / pixels_per_cm(screen)) / 10)
            self.set_font(pixels)
        self.fit_height()

    def set_look(self, name, on):
        self.settings[name] = on
        self.screen_area.set_look(**{name: on})
        self.refresh_options()

    def set_lines(self, lines):
        self.settings["lines"] = lines
        self.fit_font()
        self.fit_height()
        self.refresh_options()

    def fit_lines(self):
        lines = self.settings["lines"]
        if self.window() is not self.window_box:
            area = self.screen_area
            fit = self.docked_room() // (area.line_height + area.gap) - 1       # one more stands above the line being read
            lines = min(DOCKED[0], lines, max(2, fit))
        if lines != self.screen_area.lines:
            self.screen_area.set_look(lines=lines)

    def set_background(self, percent):
        self.settings["background"] = percent
        if self.floating:
            place = self.window_box.pos()
            if self.window_box.set_background(percent):
                self.window_box.move(place)
                self.show_floating(activate=False)      # the keys stay with the window in use

    def set_buttons(self, shown):
        self.settings["buttons"] = shown
        if self.floating:
            self.controls.setVisible(shown)
            self.fit_height()
        self.refresh_options()

    def wheelEvent(self, event):
        self.wheel_delta += event.angleDelta().y()
        if abs(self.wheel_delta) >= 120:
            direction = 1 if self.wheel_delta > 0 else -1
            self.wheel_delta = 0
            if event.modifiers() & Qt.ControlModifier:
                self.zoom(STEP * direction)
            else:
                self.owner.seek(self.owner.index - direction)
        event.accept()

    def mousePressEvent(self, event):
        # Reaches the strip from the reading area, which takes no clicks itself.
        if self.floating and event.button() == Qt.LeftButton and (handle := self.window_box.windowHandle()):
            handle.startSystemMove()
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        self.show_options()

    # ------------------------------------------------------------ options
    def show_options(self):
        if self.options is None:
            self.options = StripOptions(self)
        self.message = ""
        self.options.refresh()
        if self.floating and not self.options.isVisible():
            self.options.stand_below(self.window_box)
        self.options.show()
        self.options.raise_()
        self.options.activateWindow()

    def refresh_options(self):
        if getattr(self, "options", None):
            self.options.refresh()

    def tell(self, text):
        self.message = text
        self.refresh_options()

    def set_global_keys(self, on):
        self.settings["global_keys"] = on
        self.keys.start() if on and not self.closed else self.keys.stop()
        self.refresh_options()

    def set_hidden_from_capture(self, hidden):
        self.settings["hide_from_capture"] = hidden
        self.message = ""
        self.apply_hidden()
        self.refresh_options()

    def apply_hidden(self):
        """Ask Windows, and say so when it refuses: a person who shares the screen relies on this."""
        if not self.floating or not self.can_hide:
            return
        hidden = self.settings["hide_from_capture"]
        if not prompt_keys.hide_from_capture(self.window_box, hidden) and hidden:
            self.message = "Windows did not agree to hide the strip. It will be seen in screen recordings and shared screens."
            self.settings["hide_from_capture"] = False
            self.refresh_options()
            self.show_options_for_message()

    def show_options_for_message(self):
        message = self.message
        self.show_options()
        self.tell(message)

    def set_click_through(self, on):
        """The mouse reaches the program behind. Never kept for next time, and Record always has the button to end it."""
        on = bool(on) and self.floating
        self.click_through = on
        handle = self.window_box.windowHandle()
        if handle:
            changed = bool(handle.flags() & Qt.WindowTransparentForInput) != on
            handle.setFlag(Qt.WindowTransparentForInput, on)
            if changed and not on and self.window_box.isVisible():
                # Windows goes on giving the clicks to the program behind until the window is shown anew (StudioTest, Dec 25).
                self.window_box.hide()
                self.show_floating(activate=False)
        self.way_out.setVisible(on)
        self.refresh_options()

    # ------------------------------------------------------------ under the lens
    @property
    def floating(self):
        return self.window() is self.window_box and self.window_box.isVisible()

    def toggle_window(self, activate=True):
        if self.floating:
            self.window_box.close()
            return
        self.owner.layout().removeWidget(self)
        self.window_box.layout().addWidget(self)
        self.owner.layout().insertWidget(0, self.aside)
        self.aside.show()
        self.detach.setText("Dock prompt")
        self.owner.dock_prompt.show()
        self.first.hide()
        self.pause.setMinimumWidth(self.pause.sizeHint().width())       # "Resume words" is wider
        self.controls.setVisible(self.settings["buttons"])
        self.state.show()
        self.update_state()
        self.screen_area.set_look(on_top=True, back=0)                  # the window paints the background for all of it
        self.fit_lines()
        self.show()
        self.window_box.set_background(self.settings["background"])
        self.place()
        self.show_floating(activate)
        self.fit_font()
        self.fit_height()
        if not self.away:
            self.settings["floating"] = True
        self.keys.sync()

    def show_floating(self, activate=True):
        if self.can_hide and self.settings["hide_from_capture"]:
            prompt_keys.hide_from_capture(self.window_box, True)        # before it is seen for the first time
        self.window_box.setAttribute(Qt.WA_ShowWithoutActivating, not activate)
        self.window_box.show()
        self.window_box.raise_()
        if activate:
            self.window_box.activateWindow()
        if self.click_through:                  # a window made anew has lost it
            self.set_click_through(True)
        self.apply_hidden()

    def fit_height(self):
        """As tall as the chosen lines need. It grows downward, so the line being read stays under the lens."""
        if self.window() is self.window_box:
            layout = self.window_box.layout()
            for each in (self.layout(), layout):        # the new height counts now, not after the next event
                each.invalidate()
                each.activate()
            width = self.window_box.width()
            height = layout.minimumHeightForWidth(width) if layout.hasHeightForWidth() else layout.minimumSize().height()
            self.window_box.resize(width, height)
            self.fitted = self.screen_area.minimumHeight()

    def _screen_name(self, screen):
        """Two screens of one kind have the same name in Windows. Their places tell them apart."""
        name, corner = screen.name(), screen.geometry().topLeft()
        twins = [other.name() for other in QGuiApplication.screens()].count(name) > 1
        return f"{name} at {corner.x()},{corner.y()}" if twins else name

    def _screens(self):
        return {self._screen_name(screen): screen for screen in QGuiApplication.screens()}

    def _place_name(self, screen):
        size = screen.geometry()
        camera = "camera 2" if self.away else self.owner.cameras.currentText()
        return f"{self._screen_name(screen)} {size.width()}x{size.height()} | {camera}"

    def place(self):
        """Where the person had it for this screen and camera. Otherwise at the middle of the top edge, where most
        cameras sit."""
        screen = self.there if self.away else self._screens().get(self.settings["screen"]) or self.owner.screen()
        area = screen.geometry()
        width = self._pixels_wide(screen)
        spot = self.settings["places"].get(self._place_name(screen))
        middle, y = spot or (area.width() // 2, 0)
        self.at = screen
        x = middle - width // 2
        self.asked_width = width
        # First onto the screen: one with another scaling changes the size of a window that arrives.
        self.window_box.move(area.topLeft())
        self.window_box.resize(width, self.window_box.height())
        # A part of it always stays on the screen, whatever was saved.
        self.window_box.move(area.topLeft() + QPoint(max(60 - width, min(area.width() - 60, x)),
                                                     max(0, min(area.height() - 60, y))))
        self.put = self.middle()
        QTimer.singleShot(0, self, self.placed)

    def middle(self):
        return self.window_box.pos() + QPoint(self.window_box.width() // 2, 0)

    def placed(self):
        if self.window() is self.window_box:
            if self.window_box.width() != self.asked_width:             # not the person's doing
                self.window_box.resize(self.asked_width, self.window_box.height())
            self.fit_font()
            self.fit_height()

    def camera_changed(self, *_):
        if self.floating:
            self.place()

    def settled(self):
        """The person has moved the strip or changed its size."""
        screen = self.at = self.window_box.screen()
        if self.floating and self.window_box.width() == self.asked_width != self._pixels_wide(screen):
            self.set_width(self.settings["width_cm"])                   # as wide on this screen as on the other
        self.remember_place()
        if self.floating:
            self.fit_font()
            self.fit_height()

    def _pixels_wide(self, screen):
        self.window_box.setMinimumWidth(round(LIMITS["width_cm"][0] * pixels_per_cm(screen)))
        return min(screen.geometry().width(), round(self.settings["width_cm"] * pixels_per_cm(screen)))

    def remember_place(self):
        if self.window() is not self.window_box:
            return
        box, screen = self.window_box, self.window_box.screen()
        corner = box.pos() + QPoint(box.width() // 2, 0) - screen.geometry().topLeft()
        moved = (self.middle() - self.put).manhattanLength() > 8
        if moved or not self.away:              # at camera 2, only where the person dragged it is kept
            places = self.settings["places"]
            places[self._place_name(screen)] = [corner.x(), corner.y()]
            self.settings["places"] = places
            self.settings["second_screen" if self.away else "screen"] = self._screen_name(screen)
        wide = round(box.width() / pixels_per_cm(screen), 1)
        low, high = LIMITS["width_cm"]
        if box.width() != self.asked_width and low <= wide <= high:
            self.settings["width_cm"], self.asked_width = wide, box.width()
        self.refresh_options()

    def set_width(self, cm):
        self.settings["width_cm"] = float(cm)
        if self.floating:
            box = self.window_box
            width = self.asked_width = self._pixels_wide(box.screen())
            box.move(box.x() + (box.width() - width) // 2, box.y())     # the middle stays under the lens
            box.resize(width, box.height())
            QTimer.singleShot(0, self, self.fit_height)

    def snap(self):
        """Straight up to the top edge of the screen it is on, where the camera sits."""
        if not self.floating:
            self.toggle_window()
        box, area = self.window_box, self.window_box.screen().geometry()
        x = max(area.left(), min(area.right() + 1 - box.width(), box.x()))
        box.move(x, area.top())

    # ------------------------------------------------------------ the second camera
    def follow_camera(self):
        """At the lines for camera 2 the strip stands under that camera, as in the old Teleprompter."""
        d = self.owner
        second = getattr(d, "second", None)
        taking = d.phase in ("countdown", "recording", "tail")
        if self.placing and (taking or d.phase == "rehearsing"):
            self.end_placing()
        if not taking:
            self.stay = False
        # A take without camera 2 has nobody there to look at. Practice and a voice test show the move too.
        films = second is not None and (second.recording if taking else d.phase == "rehearsing" and not d.checking_mic
                                        and second.link.live)
        want = self.placing or bool(films) and not self.stay and self.settings["follow_camera"] and self.camera_now() == 2
        if want != self.away and not self.closed:
            try:
                self.go_to_camera(2 if want else 1)
            except Exception:                   # the take matters more than where the strip is
                log.get("prompt").exception("the strip could not move")
                self.stay = True

    def camera_now(self):
        """The camera of the line being read."""
        d = self.owner
        if self.cams_of is not d.rows:
            self.cams_of = d.rows
            try:
                self.row_cams = row_cameras(take_files.read_script(d.project), d.phrase_chars) if d.rows else []
            except (OSError, ValueError):
                self.row_cams = []
            if len(self.row_cams) != len(d.rows):       # the script was changed since. Record does not start then
                self.row_cams = []
        return self.row_cams[d.index] if d.index < len(self.row_cams) else 1

    def second_screen(self):
        """Where the person put the strip for camera 2, or another screen than this one. None: there is only one."""
        screens = self._screens()
        if self.settings["second_screen"] in screens:
            return screens[self.settings["second_screen"]]
        here = self.at if self.floating else self.owner.screen()
        return next((screen for screen in screens.values() if screen is not here), None)

    def go_to_camera(self, number):
        if number == 2:
            screen = self.second_screen()
            if screen is None and not self.placing:
                return                          # it stays, and says "Look at camera 2"
            if self.floating:
                self.window_box.settle.stop()
                self.remember_place()
            self.there = screen or (self.at if self.floating else self.owner.screen())
            self.away, self.was_docked = True, not self.floating
            self.toggle_window(activate=False) if self.was_docked else self.place()
        else:
            self.window_box.settle.stop()
            self.remember_place()
            self.away = False
            self.window_box.close() if self.was_docked else self.place()
        if self.floating:
            self.window_box.raise_()            # above the screens that are kept black or lit in a take

    def end_placing(self):
        self.placing = False
        self.message = ""
        self.refresh_options()
        return False

    def place_for_second(self, on):
        """The person drags it to where camera 2 is. False during a take."""
        if on and self.owner.phase in ("starting", "countdown", "recording", "tail", "stopping"):
            return False
        self.placing = True if on else self.end_placing()
        self.follow_camera()
        self.refresh_options()
        return True

    def dock(self):
        if self.click_through:
            self.set_click_through(False)
        if self.window_box.settle.isActive():
            self.window_box.settle.stop()
            self.remember_place()
        self.stay = self.away and self.owner.phase in ("countdown", "recording", "tail") and self.camera_now() == 2
        self.away = self.was_docked = False
        if self.placing:
            self.end_placing()
        self.window_box.layout().removeWidget(self)
        self.owner.layout().removeWidget(self.aside)
        self.aside.hide()
        self.owner.layout().insertWidget(0, self)
        self.owner.dock_prompt.hide()
        self.state.hide()
        self.detach.setText("Float prompt")
        for extra in (self.first, self.controls):
            extra.show()
        self.screen_area.set_look(on_top=False, back=1.0)
        self.fit_lines()
        self.fit_font()
        self.setVisible(not self.owner.carded)          # the take just made has the room now
        if not self.closed:                     # Record closing with a floating strip opens with one again
            self.settings["floating"] = False
        self.keys.sync()
