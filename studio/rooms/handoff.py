"""Send a finished version to another editor: which program, which clips, and what came out.
SPDX-License-Identifier: GPL-3.0-or-later

The files are made by the `hand_off` job (amendment 19). This page only asks and then shows the folder and the notes.
"""
import json
import os
from pathlib import Path

from PySide6.QtWidgets import QCheckBox

from studio.project import versions
from studio.shell import widgets as w

from .base import SHAPE_SHORT

PROGRAMS = [("resolve", "DaVinci Resolve", "Free and Studio"),
            ("premiere", "Premiere", "Adobe"),
            ("finalcut", "Final Cut Pro", "Apple"),
            ("kdenlive", "Kdenlive", "Free"),
            ("shotcut", "Shotcut", "Free"),
            ("other", "Another editor", "A plain list of the cuts (EDL)")]
NAMES = {value: name for value, name, _ in PROGRAMS}


def program_name(value):
    return "another editor" if value == "other" else NAMES.get(value, "another editor")


def clip_sizes(project, edit, shape):
    """(bytes of the camera files, bytes of the graded ones or None when this version has none), or None for what cannot be
    told. Reads the edit's own account, so it runs away from the window's thread."""
    video = Path(project.path(edit["videos"][shape]["file"]))
    account = video.parent / "_build" / (video.stem + "_segs.json")
    try:
        parts = json.loads(account.read_text(encoding="utf-8-sig"))["parts"]
        raw = {p["src"] for p in parts}
        graded = {p.get("graded") or p["src"] for p in parts}
        size = lambda files: sum(os.path.getsize(f) for f in files)
        return size(raw), size(graded) if graded != raw else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


class HandOffPage(w.Box):
    def __init__(self, room):
        super().__init__("page_part", pad=0, spacing=16)
        self.room, self.folder, self.sizes, self.worker = room, None, None, None
        self.result = None
        self.title = w.label("Send to another editor", h=1)
        self.add(self.title,
                 w.label("The Studio writes a file that the other program opens as a timeline, so you can go on editing there. "
                         "Your version here stays as it is.", tone="dim"))
        self.programs = w.ChoiceGroup(PROGRAMS, columns=3)
        self.programs.changed.connect(lambda v: (self.remember("program", v), self.update_page()))
        self.untested = w.label("", tone="warn", size="small")
        self.program_card = w.card(w.label("Which program?", h=3), self.programs, self.untested)
        self.add(self.program_card)

        self.shape = w.Seg([("16x9", "Wide"), ("9x16", "Tall")])
        for b in self.shape.buttons.values(): b.setAccessibleName("Shape: " + b.text())
        self.shape.changed.connect(lambda _: self.look_up_sizes())
        self.shape_row = w.setrow("Shape", "", self.shape)
        self.picture = w.Seg([(False, "With my picture style"), (True, "As the camera recorded it")])
        for b in self.picture.buttons.values(): b.setAccessibleName("Picture: " + b.text())
        self.picture.changed.connect(lambda v: (self.remember("raw", v), self.update_page()))
        self.picture_row = w.turning_setrow("Picture", "Choose the camera files if you want to color the video yourself.", self.picture)
        self.copy = QCheckBox("Copy the clips into the folder")
        self.copy.setObjectName("copy_clips")
        self.copy.toggled.connect(lambda v: (self.remember("copy_clips", v), self.update_page()))
        self.copy_note = w.label("", tone="dim", size="small")
        self.files_card = w.card(w.label("Which files?", h=3), self.shape_row, self.picture_row, self.copy, self.copy_note)
        self.add(self.files_card)

        self.done_title = w.label("", h=3)
        self.done_file = w.label("", size="small")
        self.done_notes = w.col(spacing=4)
        self.show_folder = w.button("Show me the folder", "primary", on=self.show_me, name="show_hand_off")
        self.done_card = w.banner("ok", self.done_title, self.done_file, self.done_notes, w.row(self.show_folder, "stretch"))
        self.add(self.done_card)

        self.msg = w.label("", tone="dim", size="small")
        self.go = w.button("Make the files", "primary", on=self.start, name="make_hand_off")
        self.add(w.row(w.button("Back", on=self.back, name="hand_off_back"), (self.msg, 1), self.go))
        self.lay.addStretch(1)

    # ---- filling
    def open(self, folder):
        p = self.room.project
        edit = p.edit(folder) or {}
        self.folder, self.sizes, self.result = folder, None, None
        self.title.setText("Send " + versions.label(folder) + " to another editor")
        kept = (p.data.get("options") or {}).get("hand_off")
        kept = kept if isinstance(kept, dict) else {}
        self.programs.set(kept.get("program") if kept.get("program") in NAMES else None)
        shapes = list(edit.get("videos") or {})
        for value, b in self.shape.buttons.items(): b.setVisible(value in shapes)
        self.shape.set(versions.review_shape(edit) if shapes else "16x9")
        self.shape_row.setVisible(len(shapes) > 1)
        self.styled = ((edit.get("options") or {}).get("look") or "none") != "none"
        self.picture_row.setVisible(self.styled)
        self.picture.set(bool(kept.get("raw")))
        self.copy.blockSignals(True); self.copy.setChecked(bool(kept.get("copy_clips", True))); self.copy.blockSignals(False)
        self.look_up_sizes()
        self.update_page()

    def remember(self, key, value):
        p = self.room.project
        if p is None: return
        kept = (p.data.get("options") or {}).get("hand_off")
        p.set_option("hand_off", dict(kept if isinstance(kept, dict) else {}, **{key: value}))
        self.result = None                               # what was made is no longer what is asked for

    def look_up_sizes(self):
        self.sizes = None
        p, folder, shape = self.room.project, self.folder, self.shape.value()
        edit = p.edit(folder)
        if not edit or shape not in (edit.get("videos") or {}): return
        work = w.Work(lambda: clip_sizes(p, edit, shape), self).wait_at_quit()

        def got(sizes, _problem):
            if (self.room.project, self.folder, self.shape.value()) == (p, folder, shape):
                self.sizes = sizes
                self.update_page()
        work.done.connect(got)
        work.finished.connect(work.deleteLater)
        work.start()

    def raw(self):
        return bool(self.picture.value()) or not self.styled

    def update_page(self):
        program, made = self.programs.value(), self.result is not None
        self.untested.setText(("We have not tried a cut list in other editors yet." if program == "other" else "We have not tried this file in %s yet." % program_name(program)) +
                              " Look the timeline over there before you rely on it.")
        self.untested.setVisible(bool(program))
        size = None
        if self.sizes: size = self.sizes[0] if self.raw() else self.sizes[1] or self.sizes[0]
        about = " It takes about %s." % w.size_words(max(size, 1_000_000)) if size else ""
        self.copy_note.setText("The folder then works on another computer too, and after a file here has moved." + about if self.copy.isChecked()
                               else "The other program reads the clips from this video's own folder. Do not move that folder.")
        why = ""
        if not program: why = "Pick a program first."
        elif self.room.services.job_busy(): why = "The Studio is busy with another job. Wait for it, or stop it first."
        elif not self.room.services.parts_ready(): why = self.room.services.parts_sentence()
        self.go.setEnabled(not why); self.msg.setText(why)
        self.go.setText("Make the files again" if made else "Make the files")
        w.set_kind(self.go, None if made else "primary")
        self.done_card.setVisible(made)

    # ---- the job
    def params(self):
        out = {"edit": self.folder, "shape": self.shape.value(), "program": self.programs.value(), "copy_clips": self.copy.isChecked()}
        if self.styled: out["raw"] = self.raw()
        return out

    def start(self):
        self.update_page()
        if self.go.isEnabled():
            self.room.start_job_page("hand_off", self.params(), self.msg, title="Making the files for " + program_name(self.programs.value()),
                                     ended=self.ended, page=self)

    def ended(self, status, _reason, result):
        if status != "done": return
        self.result = result if isinstance(result, dict) else {}
        shape = self.shape.value()
        self.done_title.setText("The files for %s are ready" % program_name(self.programs.value()))
        file = self.result.get("file")
        self.done_file.setText(("Open this file in the other program: " + w.path_words(os.path.basename(str(file)))
                                + " (%s)" % SHAPE_SHORT.get(shape, shape)) if file else "Everything is in the folder.")
        w.clear_layout(self.done_notes.layout())
        notes = self.result.get("notes")
        notes = [n for n in notes if isinstance(n, str) and n.strip()] if isinstance(notes, list) else []
        if notes: self.done_notes.layout().addWidget(w.label("Good to know", h=3))
        for note in notes: self.done_notes.layout().addWidget(w.label("· " + note, size="small"))
        self.update_page()

    def show_me(self):
        p, target = self.room.project, None
        for key in ("file", "folder"):
            value = (self.result or {}).get(key)
            if isinstance(value, str) and value:
                target = target or next((x for x in (p.path(value),) if os.path.exists(x)), None)
        if target: self.room.services.show_file(target)
        else: self.room.win.say("That folder is no longer there. Make the files again.", "warn")
        return target

    def back(self):
        self.room.show_done(self.folder)
