"""Room 5, Publish: the finished files, where they are and how to post them by hand. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_project.md section 6, rule 5: every button here points at `finished/` and nowhere else.
The Studio uploads nothing: the steps are in upload_steps.py, and a link opens the site in the person's own browser.
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

from studio.project import finished, states, versions
from . import upload_steps, version_player
from studio.shell import widgets as w

from .base import SHAPE_WORDS, Room, coming_card


class PublishRoom(Room):
    title = "Publish"

    def __init__(self, win):
        super().__init__(win)
        lay = self.body.layout()
        lay.addWidget(w.label("Publish", h=1))
        lay.addWidget(w.label("One finished file for each shape. The Studio does not upload anything: you post the file yourself, with the steps below.", tone="dim"))
        self.cards = w.col(spacing=16); lay.addWidget(self.cards)
        self.parts = {}
        for shape in ("16x9", "9x16"):
            pill = w.Pill("Not made")
            name, note = w.label("", size="small"), w.label("", tone="dim", size="small")
            where = w.label("", tone="dim", size="small")
            for text in (name, where): text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            show = w.button("Show me the file", small=True, on=lambda s=shape: self.show_me_the_file(s), name="show_" + shape)
            copy = w.button("Copy its location", small=True, on=lambda s=shape: self.copy_location(s), name="copy_" + shape)
            watch = w.button("Watch", small=True, on=lambda s=shape: self.watch(s), name="watch_" + shape)
            go = w.button("Go to Edit", small=True, on=lambda: self.win.go("edit"), name="edit_" + shape)
            c = w.card(w.row((w.label(SHAPE_WORDS[shape], h=3), 1), pill),
                       name, where, note, w.flow(watch, show, copy, go))
            how = w.Box(spacing=10); c.add(how)
            self.cards.layout().addWidget(c, 1)
            self.parts[shape] = {"pill": pill, "name": name, "where": where, "note": note, "show": show, "copy": copy, "watch": watch,
                                 "go": go, "how": how}
        lay.addWidget(coming_card("Title, description and cover picture",
                                  "A title and a description with chapters and credits filled in, a cover picture, and square videos."))
        lay.addStretch(1)

    def refresh(self):
        p = self.project
        if p is None: return
        for shape, part in self.parts.items():
            status = states.finished_status(p.folder, p.data, shape)
            path = finished.finished_path(p, shape)
            entry = (p.data.get("finished") or {}).get(shape) or {}
            source = (entry.get("from") or "").split("/")[0]
            part["watch"].setText("Watch " + versions.label(source) if source else "Watch export")
            part["name"].setText(os.path.basename(path) if path else "")
            part["where"].setText("It is in " + os.path.dirname(path) if path else "")
            for b in ("name", "where", "show", "copy", "watch"): part[b].setVisible(bool(path))
            part["go"].setVisible(status != "ready")
            if status == "ready":
                part["pill"].set("Ready", "ok")
                mode = finished.mode_for(entry, shape)
                note = {"separate": "Upload the matching SRT for captions. Some players need it opened separately.",
                        "embedded": "Selectable subtitles in the MP4. Enable them in your player.",
                        "burned": "Captions are permanently in the picture.",
                        "none": "This export has no captions.",
                        "unknown": "No caption setting was saved for this older export."}[mode]
                if mode == "separate" and not (entry.get("captions") and os.path.isfile(p.path(entry["captions"]))):
                    note = "The separate SRT is missing. Export it again in Edit."
                    part["go"].show()
                part["note"].setText(note)
            elif status == "out_of_date":
                part["pill"].set("Different version selected", "warn")
                selected = p.kept()
                if selected:
                    title = versions.label(selected["folder"])
                    part["note"].setText(f"Review is on {title}. To replace this copy, export the selected version in Edit.")
                else:
                    part["note"].setText("Select a version in Edit to review or export it.")
            elif status == "missing":
                part["pill"].set("The file is gone", "bad")
                part["note"].setText('The finished file was moved or removed. Export the selected version in Edit to make it again.')
            elif shape in (p.kept() or {}).get("videos", {}):
                part["pill"].set("Not exported yet", "plain")
                part["note"].setText("Choose Export in Edit.")
            else:
                part["pill"].set("Not made", "plain")
                part["note"].setText('Make the video in Edit, then choose Export.')
            self._how_to_post(shape, path, entry)

    def _how_to_post(self, shape, path, entry):
        """The steps for each place this shape goes to. None for a file that is not there or is only a stand-in."""
        box = self.parts[shape]["how"]
        box.clear()
        source = self.project.edit((entry.get("from") or "").split("/")[0])
        shown = bool(path) and not (source or {}).get("stand_in")
        box.setVisible(shown)
        if not shown: return
        captions = entry.get("captions")
        srt = os.path.basename(captions) if captions and os.path.isfile(self.project.path(captions)) else ""
        for i, place in enumerate(upload_steps.PLACES[shape]):
            if i: box.add(w.rule())
            box.add(w.label("Post it on " + place.name, h=3))
            for n, step in enumerate(upload_steps.steps(place, finished.mode_for(entry, shape), srt), 1):
                box.add(w.label("%d. %s" % (n, step), size="small"))
            box.add(w.label(place.note, tone="dim", size="small"),
                    w.flow(w.button("Open " + place.name.split()[0], small=True, on=lambda p=place: self.open_page(p.site), name="site_" + place.key),
                           w.button(place.name.split()[0] + "'s help page", small=True, on=lambda p=place: self.open_page(p.help), name="help_" + place.key)))
        box.add(w.label("These steps follow each site's own help pages, read on %s. The sites change, so a button may have another "
                        "name by now." % upload_steps.READ_ON, tone="dim", size="tiny"))

    def open_page(self, address):
        if not self.services.open_link(address):
            self.win.say("Your browser did not open. The address is " + address, "warn")

    def copy_location(self, shape):
        """The whole path, to paste into the window where a site asks for a file."""
        path = finished.finished_path(self.project, shape)
        if path:
            QGuiApplication.clipboard().setText(os.path.normpath(path))
            self.win.say("Copied. When a site asks for the file, you can paste this as the file's name.", "ok")

    def show_me_the_file(self, shape):
        path = finished.finished_path(self.project, shape)
        if path: self.services.show_file(path)
        return path

    def watch(self, shape):
        path = finished.finished_path(self.project, shape)
        if not path: return None
        entry = self.project.data["finished"][shape]
        source = self.project.edit((entry.get("from") or "").split("/")[0])
        if source and source.get("stand_in"):
            self.parts[shape]["note"].setText("This is a stand-in file, not a video. There is nothing to play yet.")
            return None
        return version_player.watch(self, self.project, source, shape, exported=True)
