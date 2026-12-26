"""Every choice for the script strip, in one small window. SPDX-License-Identifier: GPL-3.0-or-later"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QSpinBox, QVBoxLayout, QWidget

from studio.shell import widgets as w

from .prompt_settings import LIMITS


class StripOptions(QDialog):
    def __init__(self, strip):
        super().__init__(strip.owner, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.strip = strip
        self.setWindowTitle("Studio • Strip options")
        self.setObjectName("page")
        self.width_cm = QSpinBox(suffix=" cm")
        self.phrase = QSpinBox(singleStep=2, suffix=" letters")
        self.lines = QSpinBox()
        self.background = QSpinBox(singleStep=5, suffix=" %")
        for box, name in ((self.width_cm, "width_cm"), (self.phrase, "phrase_chars"), (self.lines, "lines"),
                          (self.background, "background")):
            box.setRange(*LIMITS[name])
            box.setKeyboardTracking(False)
            box.setAccessibleName({"width_cm": "Strip width", "phrase_chars": "Longest line", "lines": "Lines shown",
                                   "background": "Background"}[name])
        self.follow = QCheckBox("Move the strip to camera 2 at its lines")
        self.second_place = w.button("", small=True, on=self.place_second, name="second_place")
        self.larger = w.button("Larger words", small=True, on=lambda: strip.zoom(4))
        self.smaller = w.button("Smaller words", small=True, on=lambda: strip.zoom(-4))
        self.listen_on = QComboBox()
        self.listen_on.setAccessibleName("Microphone that moves the words")
        self.listen_on.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)     # some names are very long
        self.listen_on.setMinimumContentsLength(12)
        self.fit = w.button("Fit text to the strip", small=True, on=lambda: strip.set_font(0))
        self.centre = QCheckBox("Center the lines")
        self.mirror = QCheckBox("Mirror the words, for a glass prompter")
        self.buttons = QCheckBox("Show the buttons on the floating strip")
        self.click = QCheckBox("Let the mouse through the strip (F11)")
        self.hide_capture = QCheckBox("Hide the floating strip from recordings")
        self.keys_on = QCheckBox("Keys work in other programs too")
        self.note = w.label("", tone="warn", size="small")
        self.keys = w.label("", tone="dim", size="small")
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(w.flow(self.larger, self.smaller, self.fit))
        layout.addWidget(w.setrow("Width", "Narrow keeps your eyes near the lens.", self.width_cm))
        layout.addWidget(w.setrow("Longest line", "Short lines move your eyes less.", self.phrase))
        layout.addWidget(w.setrow("Lines shown", "The one you read, and those after it. Inside Record, 3 at most.", self.lines))
        layout.addWidget(w.setrow("Background", "Lower lets the screen show through. The words stay solid.", self.background))
        layout.addWidget(w.flow(w.button("Snap to the top of the screen", small=True, on=strip.snap), self.second_place))
        layout.addWidget(self.follow)
        layout.addWidget(w.setrow("Follow my voice with", "Used from the next take or test. The recording keeps its own microphone.", self.listen_on))
        for box in (self.centre, self.mirror, self.buttons, self.click, self.hide_capture, self.keys_on):
            layout.addWidget(box)
        layout.addWidget(self.note)
        layout.addWidget(self.keys)
        layout.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(w.scroll_page(body), 1)
        outer.addWidget(w.row("stretch", w.button("Close", on=self.close), margins=(12, 4, 12, 12)))
        for button in self.findChildren(type(self.fit)):
            button.setAutoDefault(False)
        self.width_cm.valueChanged.connect(lambda v: strip.set_width(v))
        self.phrase.valueChanged.connect(self.change_phrase)
        self.lines.valueChanged.connect(lambda v: strip.set_lines(v))
        self.background.valueChanged.connect(lambda v: strip.set_background(v))
        self.listen_on.activated.connect(self.choose_mic)
        self.centre.toggled.connect(lambda on: strip.set_look("centre", on))
        self.mirror.toggled.connect(lambda on: strip.set_look("mirror", on))
        self.buttons.toggled.connect(strip.set_buttons)
        self.click.toggled.connect(strip.set_click_through)
        self.hide_capture.toggled.connect(strip.set_hidden_from_capture)
        self.finished.connect(lambda _: strip.placing and strip.place_for_second(False))
        self.follow.toggled.connect(self.change_follow)
        self.keys_on.toggled.connect(strip.set_global_keys)
        w.fit_dialog(self, 620, 720)
        self.refresh()

    def stand_below(self, box):
        """Every choice shows on the strip at once, so the strip stays in sight where the screen has room."""
        area, top = box.screen().availableGeometry(), box.frameGeometry().bottom() + 8
        room = area.bottom() - top - 40                     # 40: the window's own title bar
        if room >= 150:
            self.resize(self.width(), min(self.height(), room))
            self.move(max(area.left(), min(area.right() - self.width(), box.x())), top)

    def change_phrase(self, value):
        if not self.strip.set_phrase(value):
            self.phrase.setValue(self.strip.settings["phrase_chars"])
            self.strip.tell("The line length cannot change during a take. After one, open Record again to change it.")

    def change_follow(self, on):
        self.strip.settings["follow_camera"] = on
        self.strip.update_state()

    def place_second(self):
        strip = self.strip
        if not strip.place_for_second(not strip.placing):
            strip.tell("Its place for camera 2 can be chosen after this take.")
        else:
            strip.tell("Drag the strip to right under camera 2. Then press “Done, back to camera 1”." if strip.placing else "")

    def choose_mic(self, index):
        self.strip.settings["follow_mic"] = self.listen_on.itemData(index)

    def fill_mics(self):
        """The recording microphone, or one of the others. One that is not connected stays chosen and is named."""
        box, mics, chosen = self.listen_on, self.strip.owner.mics, self.strip.settings["follow_mic"]
        names = [mics.itemText(i) for i in range(mics.count())]
        box.clear()
        box.addItem("Recording mic", "")
        for name in names:
            box.addItem(name, name)
        if chosen and chosen not in names:
            box.addItem(chosen + " (not connected)", chosen)
        box.setCurrentIndex(max(0, box.findData(chosen)))

    def refresh(self):
        """Show what is so, whoever changed it."""
        strip, chosen = self.strip, self.strip.settings
        for box, value in ((self.width_cm, round(chosen["width_cm"])), (self.phrase, chosen["phrase_chars"]),
                           (self.lines, chosen["lines"]), (self.background, chosen["background"])):
            if box.lineEdit().hasFocus() and box.lineEdit().isModified() and strip.isVisible():
                continue                        # being typed in
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        for box, on in ((self.centre, chosen["centre"]), (self.mirror, chosen["mirror"]), (self.buttons, chosen["buttons"]),
                        (self.click, strip.click_through), (self.hide_capture, chosen["hide_from_capture"]),
                        (self.keys_on, chosen["global_keys"]), (self.follow, chosen["follow_camera"])):
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)
        self.fill_mics()
        self.click.setEnabled(strip.floating)
        self.second_place.setText("Done, back to camera 1" if strip.placing else "Choose its place for camera 2")
        self.larger.setEnabled(strip.larger.isEnabled())
        self.smaller.setEnabled(strip.smaller.isEnabled())
        self.fit.setEnabled(bool(chosen["font_px"]))
        self.hide_capture.setVisible(strip.can_hide)
        self.keys_on.setEnabled(not strip.closed)
        self.keys_on.setVisible(strip.keys.available)
        self.note.setText(strip.message)
        self.note.setVisible(bool(strip.message))
        self.keys.setText("Keys\n" + "\n".join(
            f"{label}: {keys}" + (f"\n    {note}" if note else "") for label, keys, note in strip.keys.rows()))
