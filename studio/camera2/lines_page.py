"""Choose the lines for the second camera, before a take and after it. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import re
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QScrollArea, QVBoxLayout

from studio.core import atomic
from studio.shell import widgets as w
from . import facing, marks

WORDS_A_MINUTE = 150


class _Text(QCheckBox):
    """The tick. Up and Down move between lines."""
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            self.window().step(self, 1 if event.key() == Qt.Key_Down else -1)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        self.setStyleSheet("text-decoration: underline;")      # Qt style sheets cannot change text on :focus
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.setStyleSheet("")
        super().focusOutEvent(event)


class _Lines(QDialog):
    """A list of lines with a tick for each. Shift ticks a whole range."""
    def __init__(self, parent, title, advice, accept):
        super().__init__(parent)
        self.setObjectName("page")
        self.setWindowTitle("Studio | " + title)
        self.ticks, self.words, self.last = [], [], 0
        self.list = w.Box("card", spacing=4, pad=12)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFocusPolicy(Qt.NoFocus)
        self.area.setWidget(self.list)
        self.note = w.label("", tone="dim")
        self.note.setObjectName("lines_note")
        self.clear = w.button("Clear all", on=self.clear_all, name="clear_lines")
        self.ok = w.button(accept, "primary", on=self.accept, name="use_lines")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(w.label(title, h=2))
        layout.addWidget(w.label(advice, tone="dim"))
        layout.addWidget(self.area, 1)
        layout.addWidget(self.note)
        layout.addWidget(w.row(self.clear, "stretch", w.button("Cancel", on=self.reject), self.ok))
        w.fit_dialog(self, 860, 660)

    def add(self, text, camera, sub="", hint="", enabled=True):
        index = len(self.ticks)
        tick = _Text("Camera 2")
        tick.setChecked(camera == 2)
        tick.setEnabled(enabled)
        tick.setAccessibleName("Camera 2: " + text)
        tick.clicked.connect(lambda on: self.clicked(index, on))
        words = [w.label(text, tone=None if enabled else "dim")]
        if sub:
            words.append(w.label(sub, tone="dim", size="small"))
        if hint:
            words.append(w.label(hint, tone="warn", size="small"))
        if enabled:
            for lab in words:
                lab.mousePressEvent = lambda event, t=tick: (t.setFocus(), t.click())
        self.ticks.append(tick)
        self.words.append(w.col(*words, spacing=2))
        self.list.lay.addWidget(w.row(tick, (self.words[-1], 1), spacing=16, margins=(4, 6, 4, 6)))

    def ready(self, empty):
        if not self.ticks:
            self.list.add(w.label(empty, tone="dim"))
        self.list.lay.addStretch(1)
        self.ok.setEnabled(bool(self.ticks))
        first = next((t for t in self.ticks if t.isEnabled()), None)
        if first:
            first.setFocus()
        self.count()

    def clicked(self, index, on):
        if QApplication.keyboardModifiers() & Qt.ShiftModifier:
            self.set_range(self.last, index, on)
        self.last = index
        self.count()

    def set_range(self, first, last, on):
        for tick in self.ticks[min(first, last):max(first, last) + 1]:
            if tick.isEnabled():
                tick.setChecked(on)
        self.count()

    def clear_all(self):
        self.set_range(0, len(self.ticks), False)

    def step(self, tick, way):
        at = self.ticks.index(tick) + way
        while 0 <= at < len(self.ticks) and not self.ticks[at].isEnabled():
            at += way
        if 0 <= at < len(self.ticks):
            self.ticks[at].setFocus()
            self.area.ensureWidgetVisible(self.ticks[at], 0, 60)

    def chosen(self):
        return {i for i, tick in enumerate(self.ticks) if tick.isChecked()}


class LinesPage(_Lines):
    """Before a take. text() is the script with the marks."""
    def __init__(self, parent, script):
        super().__init__(parent, "Lines for camera 2",
                         "Mark whole sentences. When you record, turn to the other camera in the pause before a marked line, "
                         "and turn back in the pause after it. Hold Shift to tick everything from your last tick to this one.",
                         "Use these lines")
        self.script = script
        self.entries = marks.lines(script)
        for entry in self.entries:
            self.add(entry.text, entry.camera)
        self.ready("Write your script first. Then you can choose lines here.")

    def count(self):
        chosen = self.chosen()
        words = sum(self.entries[i].words for i in chosen)
        self.note.setText(f"{len(chosen)} of {len(self.entries)} sentences for camera 2, about "
                          f"{round(words * 60 / WORDS_A_MINUTE)} seconds at {WORDS_A_MINUTE} words per minute.")

    def text(self):
        return marks.mark(self.script, self.chosen())


class TakeLines(_Lines):
    """After a take: the lines with their times. result_lines() is (spans, lines). Suggestions only show, they tick nothing."""
    def __init__(self, parent, info, suggestions=()):
        super().__init__(parent, "Camera for each line",
                         "Tick a line to show it from camera 2. The recordings themselves do not change.", "Use these choices")
        self.said = [dict(line) for line in info.get("lines") or []]
        self.covers, self.gaps = info.get("covers"), info.get("gaps") or []
        # A short line can share a shot with the one beside it, so only a line without any picture is out.
        self.filmed = [marks.clip([[line["from"], line["to"]]], self.covers, self.gaps, .1) for line in self.said]
        for i, line in enumerate(self.said):
            whole = line["to"] - line["from"]
            some = sum(b - a for a, b in self.filmed[i])
            sub = f"{w.clock(line['from'])} to {w.clock(line['to'])}"
            if not some:
                sub += ". Camera 2 did not film this line."
            elif some < whole - .05:
                sub += ". Camera 2 filmed only part of this line."
            self.add(line["text"], line["camera"] if some else 1, sub, enabled=bool(some))
        self.looking = w.label("", tone="dim", size="small")
        self.layout().insertWidget(self.layout().indexOf(self.note), self.looking)
        self.looking.hide()
        self.ready("There are no timed lines for this take, so none can be chosen here.")
        self.add_hints(suggestions)

    def say(self, text):
        self.looking.setText(text)
        self.looking.setVisible(bool(text))

    def add_hints(self, suggestions):
        """[{"line": index, "text": ...}], also while the page is open. Nothing is ticked by it."""
        for one in suggestions:
            if self.ticks[one["line"]].isEnabled():
                self.words[one["line"]].layout().addWidget(w.label(one["text"], tone="warn", size="small"))

    def count(self):
        stretches, said = self.result_lines()
        short = len(marks.clip(marks.join(said), self.covers, self.gaps, .1)) > len(stretches)
        self.note.setText(f"{len(self.chosen())} of {len(self.said)} lines from camera 2, "
                          f"{round(sum(b - a for a, b in stretches))} seconds in all."
                          + (" Pieces under a second are left out: a shot needs more." if short else ""))

    def result_lines(self):
        chosen = self.chosen()
        said = [dict(line, camera=2 if i in chosen else 1) for i, line in enumerate(self.said)]
        return marks.clip(marks.join(said), self.covers, self.gaps), said


def notes_file(take):
    """The .json beside the second camera's file of this take."""
    folder, name = os.path.split(os.path.abspath(take))
    return os.path.join(folder, "cam2", re.sub(r"_BAD$", "", os.path.splitext(name)[0]) + ".json")


def take_notes(take):
    """What is known about this take's second camera, or None when its lines cannot be changed here."""
    try:
        info = atomic.read_json(notes_file(take))
        lines = info["lines"]
        usable = (info["schema"] == 2 and lines and os.path.isfile(notes_file(take)[:-5] + ".mp4")
                  and all(isinstance(x["text"], str) and x["to"] > x["from"] >= 0 and x["camera"] in (1, 2) for x in lines))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return info if usable else None


def choose_lines(parent, take, ffmpeg=None):
    """The page for one take. True when the person saved other choices. Raises OSError when they could not be saved."""
    info = take_notes(take)
    if not info:
        return False
    page, stop, work = TakeLines(parent, info), threading.Event(), None
    if ffmpeg:
        page.say("Looking at which camera you faced. You can choose already.")
        second = notes_file(take)[:-5] + ".mp4"
        work = w.Work(lambda: facing.compare(take, second, info["lines"], ffmpeg, stop), page)

        def seen(found, problem):
            if stop.is_set():
                return
            if problem:
                page.say("The Studio could not tell which camera you faced.")
                return
            other, unsure = found
            page.add_hints([{"line": i, "text": facing.FACED} for i in sorted(other)])
            page.say(f"The Studio could not tell which camera you faced in {len(unsure)} of {len(info['lines'])} lines." if unsure else
                     "" if other else "You faced the chosen camera in every line, as far as the Studio can tell.")
        work.done.connect(seen)
        work.start()
    try:
        accepted = page.exec() == QDialog.Accepted
    finally:
        stop.set()
        if work:
            work.wait()
    spans, lines = page.result_lines()
    page.deleteLater()
    if not accepted or [x["camera"] for x in lines] == [x["camera"] for x in info["lines"]]:
        return False
    now = take_notes(take)                   # the file may have been made again meanwhile
    if not now or [x["from"] for x in now["lines"]] != [x["from"] for x in lines]:
        raise OSError("The second camera's file changed while you were choosing. Open the page again.")
    atomic.write_json(notes_file(take), dict(now, spans=spans, lines=lines, spans_from=marks.CHOSEN), keep_bak=False)
    return True
