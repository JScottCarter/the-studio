"""What every room shares. SPDX-License-Identifier: GPL-3.0-or-later"""
import os

from PySide6.QtWidgets import QVBoxLayout, QWidget

from studio.core import paths
from studio.project import finished
from studio.shell import widgets as w

SHAPE_WORDS = finished.SHAPE_WORDS                     # the design's word list: never "16:9" on screen
SHAPE_SHORT = {"16x9": "wide", "9x16": "tall"}
COMING = "Coming in a later version"


class Room(QWidget):
    """A room shows one project. The window calls set_project() and then refresh() each time it is entered."""
    title = ""

    def __init__(self, win):
        super().__init__()
        self.win, self.services, self.project = win, win.services, None
        self.setObjectName("page")
        self.body = w.page_column()
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(w.scroll_page(self.body))
        self._work = None

    def copies(self):
        """The copies into the project that are under way. The window waits for them before it closes."""
        return [self._work] if self._work is not None else []

    def set_project(self, project):
        self.project = project

    def refresh(self):
        pass

    def bring_in_a_video(self, then="edit"):
        """Pick a video anywhere on the computer and copy it into this project. The file itself is not moved."""
        if self.project is None: return
        if any(room._work is not None for room in self.win.rooms.values()) or self.win.job_room is not None:
            self.win.say("Wait for the current task to finish before importing another video.", "warn")
            return
        path = self.services.pick_file()
        if not path: return
        self.win.say("Copying your video in. This can take a moment for a long one.")
        project = self.project

        def finish(rel, problem):
            if self.win.project is not project:
                return
            if problem: self.win.say(problem, "bad")
            else:
                self.win.go(then)
                self.win.say('"%s" is in. The file you picked was not moved or changed.' % os.path.basename(rel), "ok")
        self._work = w.Work(lambda: project.bring_in(path), self)
        self._work.done.connect(finish)
        self._work.finished.connect(self._copy_finished)
        self._work.start()
        return self._work

    def _copy_finished(self):
        self._work.deleteLater()
        self._work = None
        self.win.rooms["edit"].update_make()


def coming_card(title, text):
    """An honest placeholder for a part of the design that is not built yet."""
    return w.card(w.row((w.label(title, h=3), 1), w.Pill(COMING)), w.label(text, tone="dim", size="small"))


LOOK_NAMES = {"cinematic_D": "Soft cinematic"}                    # where the file's name says little


def _shipped_words(name): return LOOK_NAMES.get(name) or name.replace("_", " ").capitalize()


def picture_styles():
    """[(value for options.look, name on screen)]: None, every style that ships with the editor, then the person's own looks."""
    out = [("none", "None")]
    from studio.jobs.looks import STYLES
    for style in STYLES:
        out.append(("style:" + style.lower(), style))
    folder = os.path.join(paths.engines_dir(), "looks")
    try: names = sorted(n[:-5] for n in os.listdir(folder) if n.endswith(".json"))
    except OSError: names = []
    for n in names: out.append((n, _shipped_words(n)))
    try:
        from studio.look import looks
        out += [("saved:" + n, n) for n in looks.own()]              # the person's own
    except (ImportError, OSError): pass
    return out


def look_words(look):
    """A look's name on screen, also when it is not in the list any more."""
    return dict(picture_styles()).get(look) or _shipped_words(look.removeprefix("saved:").removeprefix("style:"))
