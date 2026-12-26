"""A finished podcast: hear it, leave slips out, name its chapters, make it again. SPDX-License-Identifier: GPL-3.0-or-later

Everything here is read from the podcast's own account (docs/PODCAST.md). Changes are collected and go into a new version;
the ones that are there are never touched.
"""
import os

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QVBoxLayout, QWidget

from studio.shell import widgets as w

from . import podcast_plan as plan
from .podcast_fields import calm
from .podcast_parts import PlayerBar

KINDS = {"restart": "You may have begun this line again.", "repeat": "You may have said this twice.",
         "script": "This differs from your script. That is often on purpose."}
FIRST = 8                                    # slips in sight, before "Show more"


class DonePage(QWidget):
    remake = Signal(object, bool)            # the request, whether the chapters in it are the person's own
    settings = Signal()
    draft_changed = Signal()
    picked = Signal(str)                     # another version, "podcast/vNNN"

    def __init__(self, services, sound, say):
        super().__init__()
        self.services, self.sound, self.say = services, sound, say
        self.project, self.version, self.account = None, "", None
        self.left_out, self.chapters, self.plays = set(), None, []
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(16)
        self.title = w.label("", h=1)
        self.which = calm(QComboBox()); self.which.setObjectName("version"); self.which.setAccessibleName("Version")
        self.which.activated.connect(lambda _: self.picked.emit(self.which.currentData()))
        self.summary, self.trouble = w.label(""), w.col(spacing=4)
        self.banner = w.banner("ok", self.title, self.summary, self.trouble)
        self.pick_row = w.row((w.label("Every version is kept. Pick one to listen to it.", tone="dim", size="small"), 1), self.which)
        self.bar = PlayerBar(sound)
        self.details = w.label("", tone="dim", size="tiny")
        self.show_file = w.button("Show me the file", on=self._show_file, name="show_file")
        self.copy_notes = w.button("Copy the show notes", on=self._copy_notes, name="copy_notes")
        self.change = w.button("Change parts, voice or music", on=self.settings.emit, name="change")
        self.bar.add(w.flow(self.show_file, self.copy_notes, self.change), self.details)
        self.slips, self.chapter_card = w.Box("card"), w.Box("card")
        self.changes = w.label("", size="small")
        self.make = w.button("Make it again", "primary", on=self._remake, name="make_again")
        self.undo = w.button("Undo these changes", on=self._undo, name="undo_changes")
        self.make_bar = w.card(self.changes, w.flow(self.make, self.undo))
        for x in (self.banner, self.pick_row, self.bar, self.slips, self.chapter_card, self.make_bar): lay.addWidget(x)
        lay.addStretch(1)
        sound.changed.connect(self._show_plays)

    # ---------------------------------------------------------------- opening one
    def open(self, project, version, draft=None):
        """Show "podcast/vNNN". draft: changes that were made to it earlier and are not in a podcast yet."""
        self.sound.stop()
        self.project, self.version = project, version
        found = plan.versions(project.folder)
        self.which.clear()
        for i, (n, folder) in enumerate(found): self.which.addItem("Version %d%s" % (n, " (newest)" if i == 0 and len(found) > 1 else ""), folder)
        self.which.setCurrentIndex(self.which.findData(version))
        self.pick_row.setVisible(len(found) > 1)
        name = "Version %d" % next((n for n, folder in found if folder == version), 0)
        w.clear_layout(self.trouble.layout())
        try: self.account = a = plan.read(project.folder, version)
        except ValueError as e:
            self.account = None
            self.banner.set_style("banner", "bad"); self.title.setText(name); self.summary.setText(str(e)); self.trouble.hide()
            for x in (self.slips, self.chapter_card, self.make_bar): x.hide()
            self.bar.show_file("", 0); self._can_play(False); self.copy_notes.setEnabled(False); self.details.setText("")
            return
        sound = self.file("mp3") or self.file("wav") or self.file("m4a")
        self.bar.show_file(sound, a["seconds"]); self._can_play(bool(sound))
        self.copy_notes.setEnabled(bool(self.file("notes")))
        good = a["check"]["ok"] and bool(sound)
        self.banner.set_style("banner", "ok" if good else "warn")
        self.title.setText("%s is ready" % name if good else "%s is made. Look at this first" % name)
        self.summary.setText(self._words(a))
        lines = ["" if sound else "The sound file was moved or removed."] + a["check"]["problems"] + a["warnings"]
        if not a["check"]["ok"] and not a["check"]["problems"]: lines.append("The finished file did not pass its check. Listen to all of it before you share it.")
        for text in filter(None, lines): self.trouble.layout().addWidget(w.label("Look at this: " + text, size="small"))
        self.trouble.setVisible(any(lines))
        c = a["check"]
        self.details.setText("   ".join(x for x in (
            "Details:", "%.1f LUFS" % c["lufs"] if c["lufs"] is not None else "", "true peak %.1f dB" % c["true_peak"] if c["true_peak"] is not None else "",
            os.path.basename(sound) if sound else "") if x))
        self._load(draft if isinstance(draft, dict) and draft.get("of") == version else None)

    def _can_play(self, on):
        for b in (self.bar.button, self.bar.back, self.bar.slider): b.setEnabled(on)

    @staticmethod
    def _words(a):
        target = {"inside": "That is the length you asked for.", "short": "That is shorter than you asked for.",
                  "long": "That is longer than you asked for."}.get(a["target"], "")
        n, s = int(a["pauses"]["count"]), a["pauses"]["seconds"]
        saved = plan.clock(s) + " minutes" if s >= 90 else "1 second" if round(s) == 1 else "%d seconds" % round(s)
        pauses = "%d long pause%s made shorter%s." % (n, " was" if n == 1 else "s were", ", which saved " + saved if round(s) else "") if n else ""
        return " ".join(x for x in ("%s long." % plan.clock(a["seconds"]), target, pauses) if x)

    def file(self, key):
        """The whole path of one of the finished files, or "" when it is not there."""
        name = ((self.account or {}).get("files") or {}).get(key)
        path = self.project.path(self.version + "/" + name) if name else ""
        return path if path and os.path.isfile(path) else ""

    def _show_file(self):
        self.services.show_file(self.file("mp3") or self.file("wav") or self.file("m4a") or self.project.path(self.version + "/" + plan.ACCOUNT))

    def _copy_notes(self):
        try:
            with open(self.file("notes"), encoding="utf-8-sig") as f: text = f.read()
        except (OSError, ValueError):
            self.say("The show notes could not be read.", "warn"); return
        QGuiApplication.clipboard().setText(text)
        self.say("Copied. Paste the show notes where you post the podcast.", "ok")

    # ---------------------------------------------------------------- changes that are not in a podcast yet
    def _load(self, draft):
        a = self.account
        self.left_out = {i for i, s in enumerate(a["slips"]) if s["cut"]}
        self.chapters = None
        if draft:
            want = [i for i in draft.get("left_out") or [] if type(i) is int and 0 <= i < len(a["slips"]) and a["slips"][i]["end"] is not None]
            self.left_out = set(want)
            rows = draft.get("chapters")
            if isinstance(rows, list):
                self.chapters = [{"title": str(x.get("title") or ""), "part": x["part"], "at": plan.moment(x.get("at"))} for x in rows
                                 if isinstance(x, dict) and type(x.get("part")) is int and 1 <= x["part"] <= len(a["parts"])]
        self._fill_slips(); self._fill_chapters(); self._show_changes()

    def draft(self):
        """What is changed here, to be kept until it is in a podcast. None when nothing is."""
        if self.account is None or not (self.slips_changed() or self.chapters is not None): return None
        return {"of": self.version, "left_out": sorted(self.left_out), "chapters": self.chapters}

    def slips_changed(self):
        return self.account is not None and self.left_out != {i for i, s in enumerate(self.account["slips"]) if s["cut"]}

    def _changed(self):
        self._show_changes(); self.draft_changed.emit()

    def _show_changes(self):
        self.make_bar.show()
        cut = {i for i, s in enumerate(self.account["slips"]) if s["cut"]}
        out, back = len(self.left_out - cut), len(cut - self.left_out)
        said = [x for x in ("%d slip%s left out" % (out, "" if out == 1 else "s") if out else "",
                            "%d brought back" % back if back else "", "your chapters" if self.chapters is not None else "") if x]
        self.make.setText("Make it again without these" if out else "Make it again")
        w.set_kind(self.make, "primary" if said else ""); w.set_kind(self.bar.button, "" if said else "primary")       # one next step at a time
        self.make.setEnabled(not self.services.job_busy()); self.undo.setVisible(bool(said))
        if self.services.job_busy(): self.changes.setText("The Studio is busy with another job. Wait for it, or stop it first."); return
        self.changes.setText("Changed: %s. This goes into the file when you make it again, as a new version. Everything else stays as it is." % ", ".join(said)
                             if said else "Nothing is changed yet. Slips and chapters go into the file when you make it again.")

    def _undo(self):
        self._load(None); self.draft_changed.emit()

    def _remake(self):
        if self.draft() is None: self.say("Nothing is changed yet. Tick a slip, or change a chapter first.", "warn"); return
        try: episode = plan.again(self.account, self.left_out, self.chapters)
        except ValueError as e: self.say(str(e), "bad"); return
        self.sound.stop()
        self.remake.emit(episode, self.chapters is not None)

    # ---------------------------------------------------------------- the slips
    def _fill_slips(self):
        card, rows = self.slips, self.account["slips"]
        card.clear(); self.plays = []
        card.add(w.label("Possible slips", h=3))
        if not rows:
            card.add(w.label("None were found.", tone="dim", size="small")); card.show(); return
        card.add(w.label("Places where you may have misspoken. Listen, and tick what should go. The Studio only guesses, and never cuts one by itself.",
                         tone="dim", size="small"))
        lines = [self._slip(i, s) for i, s in enumerate(rows)]
        for line in lines[:FIRST]: card.add(line)
        if len(lines) > FIRST:
            rest = w.col(*lines[FIRST:]); rest.hide()
            more = w.button("Show %d more" % (len(lines) - FIRST), "quiet", small=True, name="more_slips")
            more.clicked.connect(lambda _=False: (rest.setVisible(rest.isHidden()),
                                                  more.setText("Show %d more" % (len(lines) - FIRST) if rest.isHidden() else "Show fewer")))
            card.add(rest, w.row(more, "stretch"))
        card.show()

    def _slip(self, i, s):
        cut = s["at"] is None
        play = w.button("", small=True, on=lambda: self._play_slip(i, s), name="play_slip")
        time = "Left out" if cut else plan.clock(s["at"])
        play.setAccessibleName("Listen: " + (s["text"] or time))
        play.setToolTip("Play the recording here" if cut else "Play from 2 seconds before")
        self.plays.append((play, ("slip", i), time))
        play.setText("▶ " + time)
        about = KINDS.get(s["kind"], "Something may be wrong here.") + (" Two checks heard it." if s["sure"] else "")
        words = w.col(w.label(("%s" if s["kind"] == "script" else "“%s”") % s["text"] if s["text"] else about, size="small"), spacing=2)
        if s["text"]: words.layout().addWidget(w.label(about, tone="dim", size="tiny"))
        items = [play, (words, 1)]
        if s["end"] is not None:
            tick = QCheckBox("Leave this out"); tick.setObjectName("leave_out"); tick.setChecked(i in self.left_out)
            tick.clicked.connect(lambda on: self._leave_out(i, on))
            items.append(tick)
        return w.row(*items, spacing=12)

    def _leave_out(self, i, on):
        (self.left_out.add if on else self.left_out.discard)(i)
        self._changed()

    def _play_slip(self, i, s):
        key = ("slip", i)
        if self.sound.on(key): self.sound.pause(); return
        if s["at"] is not None: self.bar.play_at(max(0.0, s["at"] - 2), key); return
        take = self.project.path(self.account["parts"][s["part"] - 1]["take"])         # not in the podcast: from the recording itself
        if os.path.isfile(take): self.sound.play(take, max(0.0, s["start"] - 2), key)
        else: self.say("That recording is no longer in the project.", "warn")

    def _show_plays(self):
        for button, key, time in self.plays: button.setText(("■ " if self.sound.on(key) else "▶ ") + time)

    # ---------------------------------------------------------------- the chapters
    def rows(self):
        """The chapters in order: [{"title", "part", "at", "seconds"}]."""
        if self.chapters is None: return self.account["chapters"]
        rows = [dict(x, seconds=plan.to_podcast(x["part"], x["at"], self.account["parts"])) for x in self.chapters]
        return sorted(rows, key=lambda x: x["seconds"])

    def _fill_chapters(self, note="", focus=None):
        card = self.chapter_card
        for box in card.findChildren(QLineEdit): box.blockSignals(True)          # one that loses the focus now must not write into the new list
        card.clear()
        self.plays = [p for p in self.plays if p[1][0] != "chapter"]
        self.note = w.label(note, tone="warn", size="small"); self.note.setVisible(bool(note))
        card.add(w.label("Chapters", h=3), w.label("Listeners can jump to these. Change a name or a time, and press “Make it again” below to put them in the file.",
                                                   tone="dim", size="small"))
        for i, x in enumerate(self.rows()): card.add(self._chapter(i, x, i == focus))
        if not self.rows(): card.add(w.label("No chapters.", tone="dim", size="small"))
        card.add(self.note, w.flow(w.button("Add a chapter at the moment you hear", small=True, on=self._add_chapter, name="add_chapter")))
        card.show()

    def _chapter(self, i, x, focus):
        time = QLineEdit(plan.clock(x["seconds"])); time.setObjectName("chapter_time"); time.setFixedWidth(92); time.setAccessibleName("Time, minutes and seconds")
        title = QLineEdit(x["title"]); title.setObjectName("chapter_title"); title.setPlaceholderText("Name"); title.setAccessibleName("Chapter name")
        title.setMaxLength(200)
        time.editingFinished.connect(lambda: self._retime(i, time)); title.textEdited.connect(lambda _: self._rename(i, title))
        play = w.button("▶ Listen", small=True, on=lambda: self._play_chapter(i, x["seconds"]), name="play_chapter")
        self.plays.append((play, ("chapter", i), "Listen"))
        gone = w.button("Delete", small=True, on=lambda: self._delete(i), name="delete_chapter")
        gone.setAccessibleName("Delete the chapter " + x["title"])
        if focus: title.setFocus(); title.selectAll()
        return w.row(time, (title, 1), play, gone)

    def _own(self):
        """The list to change: the person's own, begun from the one that is shown."""
        self.chapters = [{k: x[k] for k in ("title", "part", "at")} for x in self.rows()]
        return self.chapters

    def _rename(self, i, box):
        if box.text().strip() == self.rows()[i]["title"]: return
        self._own()[i]["title"] = box.text().strip()
        self._changed()

    def _retime(self, i, box):
        was = plan.clock(self.rows()[i]["seconds"])
        if box.text().strip() == was: return
        seconds = plan.typed(box.text())
        if seconds is None or seconds > self.account["seconds"]:
            box.setText(was)
            self.note.setText("Type a time as minutes and seconds, such as 1:30, inside the podcast's %s." % plan.clock(self.account["seconds"])); self.note.show()
            return
        self._put(i, seconds)

    def _put(self, i, seconds):
        chapters = self._own()
        part, at = plan.to_take(seconds, self.account["parts"])
        chapters[i].update(part=part, at=at)
        real = plan.to_podcast(part, at, self.account["parts"])
        moved = abs(real - seconds) >= 1 and "A chapter begins with your voice, so this one was moved to %s." % plan.clock(real)
        QTimer.singleShot(0, self, lambda: self._fill_chapters(moved or ""))         # not from inside the box that is being left
        self._changed()

    def _add_chapter(self):
        part, at = plan.to_take(self.bar.at(), self.account["parts"])
        new = {"title": "New chapter", "part": part, "at": at}
        self._own().append(new)
        rows = self.rows()
        self._fill_chapters(focus=max(i for i, x in enumerate(rows) if all(x[k] == new[k] for k in new)))
        self._changed()

    def _delete(self, i):
        del self._own()[i]
        self._fill_chapters(); self._changed()

    def _play_chapter(self, i, seconds):
        if self.sound.on(("chapter", i)): self.sound.pause()
        else: self.bar.play_at(seconds, ("chapter", i))
