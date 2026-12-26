"""The podcast's music: before, between and after the parts, and quietly under the voice. SPDX-License-Identifier: GPL-3.0-or-later"""
import os

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QSpinBox

from studio.shell import widgets as w

from . import podcast_plan as plan
from .podcast_fields import calm

SLOTS = (("intro", "Intro", "Heard before the first part."),
         ("between", "Between parts", "Heard on its own between two parts."),
         ("outro", "Outro", "Heard after the last part."),
         ("bed", "Quiet music under your voice", "Plays softly while you talk, over and over until you stop."))
LOUD = [(-8, "Softer than your voice"), (-2, "About as loud as your voice"), (2, "Louder than your voice")]
BED = [(-30, "Very quiet"), (-24, "Quiet"), (-18, "Easy to hear")]
DIP = [(0, "Stays the same"), (3, "Comes up a little"), (6, "Comes up"), (10, "Comes up a lot")]
BEFORE = [(0, "Starts when you stop"), (30, "Comes in quietly 30 s before you stop"), (60, "Comes in quietly 60 s before you stop"),
          (90, "Comes in quietly 90 s before you stop")]


def spin(low, high, suffix, name, special=""):
    s = calm(QSpinBox()); s.setRange(low, high); s.setSuffix(suffix); s.setObjectName(name); s.setMinimumWidth(120)
    if special: s.setSpecialValueText(special)
    return s


def pick(options, name):
    c = calm(QComboBox()); c.setObjectName(name)
    for value, words in options: c.addItem(words, value)
    return c


def show_value(box, value):
    """Choose a value in a list. A number that is not in it was typed under More, and is shown as such."""
    i = box.findData(value)
    own = box.findText("My own number")
    if i >= 0 and i != own:
        if own >= 0: box.removeItem(own)
        i = box.findData(value)
    else:
        if own < 0: box.addItem("My own number", value); own = box.count() - 1
        box.setItemData(own, value); i = own
    box.setCurrentIndex(i)


class Slot(w.Box):
    changed = Signal()

    def __init__(self, key, title, about, choose, listen):
        super().__init__("card", "false", pad=0)
        self.key, self.values, self.parts, self.loading = key, {}, 0, False
        bed = key == "bed"
        self.name = w.label("", size="small")
        self.choose = w.button("Choose...", small=True, on=lambda: choose(key), name="choose_" + key)
        self.none = w.button("None", small=True, on=self.clear_file, name="none_" + key)
        self.listen = w.button("Listen", small=True, on=lambda: listen(self), name="listen_" + key)
        for b, words in ((self.choose, "Choose music: "), (self.none, "No music: "), (self.listen, "Listen: ")): b.setAccessibleName(words + title)
        self.add(w.label(title, h=3), w.label(about, tone="dim", size="small"), self.name, w.flow(self.choose, self.listen, self.none))
        self.more, self.boxes = w.button("More", "quiet", small=True, on=self._more, name="more_" + key), []
        self.level = pick(BED if bed else LOUD, "loud_" + key)
        self.level_db = spin(-50, 6, " dB", "level_" + key)
        self.level.activated.connect(lambda _: self.level_db.setValue(self.level.currentData()))
        self.level_db.valueChanged.connect(lambda v: show_value(self.level, v))
        rows, more = [], [w.setrow("Loudness against your voice, as a number", "0 is as loud as your voice. Lower is quieter.", self.level_db)]
        if bed:
            self.dip = pick(DIP, "dip")
            self.under = w.flow()
            rows += [w.setrow("How quiet", "", self.level), w.setrow("When you pause", "The music can fill the gaps between your sentences.", self.dip),
                     w.setrow("Under which parts", "", w.col(self.under))]
            self.under_row = rows[-1]
            self.fields = {"level": self.level_db, "dip": self.dip}
        else:
            self.start = spin(0, 3600, " s", "start_" + key)
            self.length = spin(0, plan.WHOLE, " s", "length_" + key, "All of it")
            self.fields = {"start": self.start, "length": self.length, "level": self.level_db}
            if key == "between":
                self.after = calm(QComboBox()); self.after.setObjectName("after")
                self.after.activated.connect(lambda _: self._where())
                rows.append(w.setrow("Where", "", self.after))
            rows += [w.setrow("Play it from", "Skip a slow start.", self.start),
                     w.setrow("How long you hear it on its own", "0 is all of it, up to ten minutes.", self.length), w.setrow("How loud", "", self.level)]
            if key != "intro":
                self.before = pick(BEFORE, "before_" + key); self.fields["under_before"] = self.before
                rows.append(w.col(w.label("Before you stop talking"), self.before, spacing=4))
            if key != "outro":
                self.on = spin(0, 120, " s", "goes_on_" + key, "Stops"); self.fields["under_after"] = self.on
                rows.append(w.setrow("When your voice comes in", "It can go on quietly under your voice for some seconds.", self.on))
            self.under_level = spin(-50, 0, " dB", "under_level_" + key); self.fields["under_level"] = self.under_level
            more.append(w.setrow("Loudness while it is under your voice", "", self.under_level))
        for control in self.fields.values():
            (control.activated if isinstance(control, QComboBox) else control.valueChanged).connect(lambda _: self._edited())
        self.body, self.extra = w.col(*rows, spacing=0), w.col(*more, spacing=0)
        self.extra.hide()
        self.add(self.body, self.extra, w.row(self.more, "stretch"))

    def _more(self):
        self.extra.setVisible(self.extra.isHidden())
        self.more.setText("Less" if not self.extra.isHidden() else "More")

    def _edited(self):
        if self.loading: return
        for key, control in self.fields.items():
            self.values[key] = control.currentData() if isinstance(control, QComboBox) else control.value()
        self.changed.emit()

    def _where(self):
        self.values["after"] = self.after.currentData() or 1
        self.changed.emit()

    def fill(self, values):
        self.values, self.loading = values, True
        for key, control in self.fields.items():
            if isinstance(control, QComboBox): show_value(control, values[key])
            else: control.setValue(int(values[key]))
        show_value(self.level, self.level_db.value())
        self.loading = False
        self.show_state()

    def file(self): return self.values.get("file") or self.values.get("outside") or ""

    def show_state(self):
        file = self.file()
        self.name.setText(w.path_words(os.path.basename(file)) if file else "None")
        self.name.setProperty("tone", "" if file else "dim"); w.restyle(self.name)
        self.body.setVisible(bool(file)); self.more.setVisible(bool(file)); self.none.setVisible(bool(file)); self.listen.setVisible(bool(file))
        if not file: self.extra.hide(); self.more.setText("More")

    def set_file(self, file, outside=""):
        self.values.update(file=file, outside=outside)
        self.show_state(); self.changed.emit()

    def clear_file(self): self.set_file("")

    def set_parts(self, count):
        """How many parts are ticked now."""
        if count == self.parts: return
        self.parts = count
        if self.key == "between":
            self.after.clear()
            for n in range(1, count): self.after.addItem("After part %d" % n, n)
            if count < 2: self.after.addItem("Tick two parts first", 0)
            self.after.setEnabled(count > 1)
            self.after.setCurrentIndex(max(0, min(int(self.values.get("after", 1)), count - 1) - 1))
        elif self.key == "bed":
            w.clear_layout(self.under.layout())
            self.boxes = []
            for n in range(1, count + 1):
                b = QCheckBox("Part %d" % n); b.setObjectName("under_%d" % n); b.setChecked(n not in self.values.get("off", []))
                b.clicked.connect(lambda on, n=n: self._under(n, on))
                self.boxes.append(b); self.under.layout().addWidget(b); b.show()
            self.under_row.setVisible(count > 1)

    def _under(self, n, on):
        off = set(self.values["off"]) - {n}
        self.values["off"] = sorted(off if on else off | {n})
        self.changed.emit()


class MusicCard(w.Box):
    changed = Signal()

    def __init__(self, choose, listen):
        super().__init__("card", spacing=12)
        self.add(w.col(w.label("Music", h=3), w.label("All of this is optional. Only use music you have the right to use.", tone="dim", size="small"), spacing=4))
        self.slots = {}
        for key, title, about in SLOTS:
            self.slots[key] = s = Slot(key, title, about, choose, listen)
            s.changed.connect(self.changed)
            self.add(w.rule(), s)

    def fill(self, choices):
        for key, s in self.slots.items():
            s.parts = -1                                             # the lists of parts are made again
            s.fill(choices["bed"] if key == "bed" else choices["music"][key])

    def set_parts(self, count):
        for s in self.slots.values(): s.set_parts(count)
