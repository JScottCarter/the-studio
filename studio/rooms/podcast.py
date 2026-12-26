"""The podcast: recordings in, one sound file out, ready to post. SPDX-License-Identifier: GPL-3.0-or-later

The page collects the choices and writes the request (podcast_plan.py), the job `podcast` makes it, and the finished page
(podcast_done.py) reads the podcast's own account. docs/PODCAST.md is the form of both. Nothing is uploaded, and nothing the
person picks is moved: music and cover pictures are copied into podcast/sounds/, recordings into takes/.
"""
import copy
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QLabel, QLineEdit, QScrollArea, QSpinBox

from studio.project import scan
from studio.shell import widgets as w

from . import podcast_plan as plan
from .base import Room
from .job_view import JobView
from .pages import Pages
from .podcast_done import DonePage
from .podcast_fields import Hundredths, Words, calm
from .podcast_files import copy_in, cover_problem
from .podcast_music import MusicCard
from .podcast_parts import PartsCard, Sound
from .take_files import media_tools, script_path

MUSIC, COVERS = "Music (*.wav *.mp3 *.m4a *.flac *.aac *.ogg)", "Pictures (*.jpg *.jpeg *.png)"
RECORDINGS = "Recordings (%s)" % " ".join("*" + x for x in scan.VIDEO_EXT + plan.SOUND_EXT)
PAUSES = (("sentence", "After a sentence"), ("comma", "After a comma"), ("hesitation", "Inside a phrase"))


class PodcastRoom(Room):
    title = "Podcast"

    def __init__(self, win):
        super().__init__(win)
        self.job, self.job_out, self.job_request, self.again = None, "", None, None
        self.choices, self.filling = plan.choices(None), False
        self.pick = self._pick                           # (title, filter, several) -> [paths]: a test stands in for it
        self.sound = Sound(self)
        self.sound.failed.connect(self._not_played)
        self.keep = QTimer(self); self.keep.setSingleShot(True); self.keep.setInterval(600); self.keep.timeout.connect(self.save)
        self.stack = Pages()
        self.body.layout().addWidget(self.stack); self.body.layout().addStretch(1)
        self._build_setup()
        self.sound.changed.connect(self._show_music)
        self.view = JobView("Making your podcast", made="podcast"); self.view.setMaximumWidth(640)
        self.view.ended.connect(self._job_ended)
        self.view.try_again.connect(lambda: self.again and self.again())
        self.view.back.connect(self._back)
        self.done = DonePage(self.services, self.sound, win.say); self.done.setMaximumWidth(940)
        self.done.remake.connect(self._remake); self.done.settings.connect(self._to_settings); self.done.draft_changed.connect(self._drafted); self.done.picked.connect(self.show_done)
        self.stack.addWidget(self.view); self.stack.addWidget(self.done)
        self.stack.currentChanged.connect(self._top)
        self.services.job_signals.finished.connect(self._some_job_ended)
        QApplication.instance().aboutToQuit.connect(self._let_go)

    def _top(self, _=0):
        bar = self.findChild(QScrollArea).verticalScrollBar()
        QTimer.singleShot(0, bar, lambda: bar.setValue(0))

    # ---------------------------------------------------------------- the page of choices
    def _build_setup(self):
        self.last = w.Box("card")
        self.parts = PartsCard(self.sound, self.add_recordings); self.parts.changed.connect(self._parts_changed)
        self.music = MusicCard(self.choose_music, self._listen_music); self.music.changed.connect(self._changed)

        self.clean = self._check("Clean up my voice", "clean")
        self.strength = w.Seg([("auto", "Automatic"), ("light", "Light"), ("strong", "Strong")], "auto")
        for b in self.strength.buttons.values(): b.setAccessibleName("Room noise: " + b.text())
        self.strength.changed.connect(lambda v: self._set("strength", v))
        self.echo = self._check("Take out room echo (slow)", "echo")
        self.echo_note = w.label("", tone="dim", size="small")
        self.blend = self._check("Blend in the second microphone", "blend")
        self.blend_note = w.label("A second microphone was recorded too. It adds the high tones the first one misses.", tone="dim", size="small")
        self.tighten = QCheckBox("Shorten long pauses"); self.tighten.setObjectName("pauses")
        self.tighten.clicked.connect(lambda on: self._pause("on", on))
        self.lengths = {key: Hundredths(500, "pause_" + key) for key, _ in PAUSES}
        for key, box in self.lengths.items(): box.valueChanged.connect(lambda v, k=key: self._pause(k, v / 100))
        self.gap = Hundredths(1000, "gap"); self.gap.valueChanged.connect(lambda v: self._set("gap", v / 100))
        self.length_rows = w.col(*[w.setrow(words, "", self.lengths[key]) for key, words in PAUSES], spacing=0)
        voice = w.card(w.label("Voice", h=3), self.clean,
                       w.label("Turns down room noise and hum and evens out your voice.", tone="dim", size="small"),
                       w.setrow("Room noise", "", self.strength), self.echo, self.echo_note, self.blend, self.blend_note, w.rule(),
                       self.tighten, w.label("A pause is only made shorter, never longer. This is the longest one that stays:", tone="dim", size="small"),
                       self.length_rows, w.setrow("Silence between two parts", "", self.gap))

        self.texts = {}
        about = w.card(w.label("About the episode", h=3))
        for key, words, hint in (("title", "Title", ""), ("show", "Name of the show", "Optional"), ("author", "Who made it", "Optional")):
            box = QLineEdit(); box.setPlaceholderText(hint); box.setMaxLength(200)
            about.add(self._text(key, words, box))
        box = Words(); box.setFixedHeight(104); box.setTabChangesFocus(True); box.setPlaceholderText("What is it about? This goes into the show notes.")
        about.add(self._text("description", "Description", box))
        self.cover_name, self.cover_note = w.label("", size="small"), w.label("", tone="warn", size="small")
        self.cover_picture = QLabel(); self.cover_picture.setFixedSize(72, 72)
        self.cover_none = w.button("None", small=True, on=lambda: self._cover(""), name="none_cover")
        self.target_on = QCheckBox("Tell me whether the length fits"); self.target_on.setObjectName("target")
        self.target_on.clicked.connect(lambda _: self._target())
        self.low, self.high = calm(QSpinBox()), calm(QSpinBox())
        for s, name in ((self.low, "target_from"), (self.high, "target_to")):
            s.setRange(1, 600); s.setSuffix(" min"); s.setObjectName(name); s.editingFinished.connect(self._target); s.valueChanged.connect(lambda _: self._target(False))
        self.target_row = w.row(w.label("From", wrap=False), self.low, w.label("to", wrap=False), self.high, "stretch")
        self.m4a = self._check("Also save an M4A file", "m4a")
        self.chapter_note = w.label("", size="small")
        self.chapter_row = w.row((self.chapter_note, 1), w.button("Use suggested ones", small=True, on=self._suggest, name="suggest_chapters"))
        about.add(w.rule(), w.label("Cover picture"),
                  w.row(self.cover_picture, (w.col(self.cover_name, w.flow(w.button("Choose...", small=True, on=self.choose_cover, name="choose_cover"), self.cover_none),
                                                   spacing=4), 1), spacing=12),
                  self.cover_note, w.label("Apple asks for a square JPG or PNG of 3000 x 3000, with nothing transparent.", tone="dim", size="tiny"),
                  w.rule(), self.target_on, self.target_row, self.m4a,
                  w.label("You always get an MP3. An M4A is the same podcast for players that prefer it.", tone="dim", size="small"), self.chapter_row)

        self.make = w.button("Make the podcast", "primary", on=self.make_the_podcast, name="make_podcast")
        self.make_msg = w.label("", tone="dim", size="small")
        self.setup = w.page_column(
            w.label("Podcast", h=1),
            w.label("Your recordings as one sound file. The Studio trims the ends, cleans your voice, shortens long pauses, adds music if you want it, "
                    "and saves an MP3 at the right loudness. Nothing is uploaded.", tone="dim"),
            self.last, self.parts, voice, self.music, about, w.row((self.make_msg, 1), self.make))
        self.stack.addWidget(self.setup)

    def _check(self, words, key):
        box = QCheckBox(words); box.setObjectName(key)
        box.clicked.connect(lambda on: self._set(key, on))
        return box

    def _text(self, key, words, box):
        box.setObjectName("podcast_" + key); box.setAccessibleName(words)
        box.editingFinished.connect(lambda: self._set(key, box.toPlainText() if isinstance(box, Words) else box.text().strip()))
        self.texts[key] = box
        return w.col(w.label(words, size="small"), box, spacing=4)

    # ---------------------------------------------------------------- the choices
    def _set(self, key, value):
        if self.filling or self.choices[key] == value: return
        self.choices[key] = value
        self._changed()

    def _pause(self, key, value):
        if self.filling: return
        self.choices["pauses"][key] = value
        self._changed()

    def _target(self, whole=True):
        if self.filling: return
        if whole and self.high.value() < self.low.value(): self.high.setValue(self.low.value())
        self.choices["target"] = {"on": self.target_on.isChecked(), "from": self.low.value(), "to": max(self.low.value(), self.high.value())}
        self._changed()

    def _suggest(self):
        self.choices["chapters"] = None
        self._changed()

    def _parts_changed(self):
        c = self.choices
        c["parts"], c["touched"], c["ordered"], c["cuts"] = self.parts.values(), self.parts.touched, self.parts.ordered, self.parts.cuts
        self._changed()

    def _changed(self):
        if self.filling: return
        self.keep.start()
        self.update_make()

    def _drafted(self):
        self.choices["draft"] = self.done.draft(); self.keep.start()

    def save(self):
        """Write the choices down. A moment after the last change, so that turning a number does not write a file for each step."""
        self.keep.stop()
        if self.project is None: return
        try: self.project.set_option("podcast", copy.deepcopy(self.choices))
        except OSError as e: self.win.say("Your choices for the podcast could not be saved. %s" % e, "warn")

    def _flush(self):
        for key, box in self.texts.items():
            if box.hasFocus(): self._set(key, box.toPlainText() if isinstance(box, Words) else box.text().strip())
        if self.keep.isActive(): self.save()

    def set_project(self, project):
        if project is self.project: return
        self._flush(); self.sound.stop(); self.parts.empty()
        super().set_project(project)
        saved = (project.data.get("options") or {}).get("podcast")
        self.choices = plan.choices(saved)
        if saved is None: self._last_used()
        self.done.project = None
        self.stack.setCurrentWidget(self.setup)

    def _last_used(self):
        """A new podcast begins with the show, the name and the music of the last one."""
        last = self.services.settings.get("podcast.last")
        if not isinstance(last, dict): return
        known = plan.choices({k: last.get(k) for k in ("show", "author", "music", "bed")})
        for k in ("show", "author", "music", "bed"): self.choices[k] = known[k]
        self.choices["bed"]["off"] = []
        for m in self._slots():
            m["file"] = ""                               # in another project. It is copied when this podcast is made
            if not os.path.isfile(m["outside"]): m["outside"] = ""

    def _remember(self):
        last = {k: copy.deepcopy(self.choices[k]) for k in ("show", "author", "music", "bed")}
        for m in (*last["music"].values(), last["bed"]):
            if m["file"]: m["outside"] = self.project.path(m["file"])
            m["file"] = ""
        try: self.services.settings.set("podcast.last", last)
        except Exception: pass                           # a settings file from a newer Studio, or a disk problem: this project keeps its own

    def _slots(self): return [*self.choices["music"].values(), self.choices["bed"]]

    # ---------------------------------------------------------------- filling the page
    def refresh(self):
        if self.project is None: return
        if self.view.running(): self.stack.setCurrentWidget(self.view); return
        if self.stack.currentWidget() is self.view and self.view.status == "failed": return         # why it failed is still to be read
        if self.stack.currentWidget() is self.done and self.done.project is self.project:
            if any(folder == self.done.version for _, folder in plan.versions(self.project.folder)): self.show_done(self.done.version); return
        self.show_setup()

    def show_setup(self):
        p, c = self.project, self.choices
        p.refresh()
        gone = ["“%s”" % os.path.basename(t) for t in self.parts.fill(p, c)]
        for m in self._slots():
            if m["file"] and not os.path.isfile(p.path(m["file"])): gone.append("“%s”" % os.path.basename(m["file"])); m["file"] = ""
            if m["outside"] and not os.path.isfile(m["outside"]): gone.append("“%s”" % os.path.basename(m["outside"])); m["outside"] = ""
        if c["cover"] and not os.path.isfile(p.path(c["cover"])): gone.append("“%s”" % os.path.basename(c["cover"])); c["cover"] = ""
        self.parts.say("")
        if gone: self.parts.say("No longer in this project, so not used: " + ", ".join(gone) + ".")
        self.filling = True
        for key, box in (("clean", self.clean), ("echo", self.echo), ("blend", self.blend), ("m4a", self.m4a)): box.setChecked(c[key])
        self.strength.set(c["strength"])
        self.tighten.setChecked(c["pauses"]["on"])
        for key, box in self.lengths.items(): box.setValue(round(c["pauses"][key] * 100))
        self.gap.setValue(round(c["gap"] * 100))
        for key, box in self.texts.items():
            if isinstance(box, Words): box.setPlainText(c[key])
            else: box.setText(c[key])
        self.texts["title"].setPlaceholderText(p.name)
        self.target_on.setChecked(c["target"]["on"]); self.low.setValue(int(c["target"]["from"])); self.high.setValue(int(c["target"]["to"]))
        self.music.fill(c)
        self.filling = False
        self._show_cover()
        self._show_last()
        c["parts"] = self.parts.values()
        if gone: self.save()
        self.update_make()
        self.stack.setCurrentWidget(self.setup)

    def _measure(self):
        if all(self.parts.marks.get(r.path) for r in self.parts.rows) or self.services.media_problem() or self.view.running(): return
        try: self.parts.measure(media_tools(self.services.setup.tools(), self.services.settings.get("folders.ffmpeg")))
        except ValueError: pass                          # no ffmpeg yet: no marks, and nothing else is missing

    def _show_last(self):
        self.last.clear()
        found = plan.versions(self.project.folder)
        self.last.setVisible(bool(found))
        if found:
            n, folder = found[0]
            self.last.add(w.row((w.col(w.label("Version %d is here" % n, h=3), w.label("Listen to it, leave slips out or name its chapters.", tone="dim", size="small"),
                                       spacing=2), 1), w.button("Open version %d" % n, on=lambda: self.show_done(folder), name="open_last")))

    def update_make(self):
        """What can be chosen now, and why the podcast cannot be made yet."""
        if self.project is None: return
        c, count, here = self.choices, self.parts.count(), not self.services.extras_missing()
        self.strength.setEnabled(c["clean"]); self.echo.setEnabled(c["clean"] and here)
        self.echo_note.setText("Only for a room that echoes. It can take longer than the recording lasts." if here else
                               "Taking out echo needs the voice cleaner. " + self.services.extras_place())
        for x in (self.blend, self.blend_note): x.setVisible(self._second_mic())
        self.length_rows.setEnabled(c["pauses"]["on"])
        self.target_row.setEnabled(c["target"]["on"])
        self.music.set_parts(count)
        self.chapter_row.setVisible(c["chapters"] is not None)
        self.chapter_note.setText("Chapters: your own %d from an earlier version." % len(c["chapters"]) if c["chapters"] else "Chapters: none, as you chose.")
        why = self._why_not(count)
        self.make.setEnabled(not why); self.make_msg.setText(why)
        self._measure()                                  # ffmpeg may have come since the page was opened

    def _why_not(self, count):
        if not self.parts.rows: return "Record something or add a recording first."
        if not count: return "Tick at least one recording first."
        if not self.services.parts_ready(): return self.services.parts_sentence()
        if any(room._work is not None for room in self.win.rooms.values()): return "Wait for the file to finish copying."
        if self.services.job_busy(): return "The Studio is busy with another job. Wait for it, or stop it first."
        return self.services.media_problem()

    def _second_mic(self):
        return any(os.path.isfile(self.project.path(f)) for r in self.parts.rows
                   for f in (os.path.splitext(r.take)[0] + ".voice_second.wav", "takes/air/" + os.path.basename(r.take)))

    def _scripts(self):
        """{take: the text it was read from}: the one of its own name, or else the video's."""
        try: own = script_path(self.project).name
        except ValueError: own = ""
        out = {}
        for r in self.parts.rows:
            for name in (scan.take_stem(r.take) + ".txt", own):
                if name and os.path.isfile(self.project.path(name)): out[r.take] = name; break
        return out

    # ---------------------------------------------------------------- files from somewhere else
    def _pick(self, title, kinds, several=False):
        from PySide6.QtCore import QStandardPaths as Places
        place = {MUSIC: Places.StandardLocation.MusicLocation, COVERS: Places.StandardLocation.PicturesLocation}.get(kinds, Places.StandardLocation.MoviesLocation)
        folder = Places.writableLocation(place)
        got = (QFileDialog.getOpenFileNames if several else QFileDialog.getOpenFileName)(self, title, folder if os.path.isdir(folder) else "", kinds)[0]
        return list(got) if several else [got] if got else []

    def _copy(self, sources, folder, finish):
        """Copy files into the project beside the window. finish([names]) runs when all of them are there."""
        if not sources: return
        if any(room._work is not None for room in self.win.rooms.values()):
            self.win.say("Wait for the file before this one to finish copying.", "warn"); return
        project, into = self.project, self.project.path(folder)

        def ended(names, problem):
            if self.project is not project: return
            if problem: self.win.say("The file could not be copied. " + problem, "bad")
            else: finish(names)
        self.win.say("Copying. This can take a moment for a long file.")
        self._work = w.Work(lambda: [copy_in(s, into) for s in sources], self)
        self._work.done.connect(ended); self._work.finished.connect(self._copy_finished)
        self._work.start()
        self.update_make()
        return self._work

    def _copy_finished(self):
        super()._copy_finished()
        if not self.win._closing: self.update_make()

    def add_recordings(self):
        def finish(names):
            before = self.project.data.get("chosen_take")
            takes = {"takes/" + n for n in names}
            self.project.refresh()
            for t in self.project.data["takes"]:
                if t["file"] in takes: t.setdefault("source", "outside")
            self.project.data["chosen_take"] = before     # the video in Edit stays as the person left it
            self.project.save()
            self.parts.fill(self.project, dict(self.choices, parts=self.parts.values()))
            self.parts.use(takes)
            self._measure()
            left = [os.path.basename(t) for t in takes if t not in {r.take for r in self.parts.rows}]
            if left: self.win.say("Marked as a bad take in this project, so not used: “%s”." % "”, “".join(sorted(left)), "warn")
            else: self.win.say("Added. The files you picked were not moved or changed.", "ok")
        return self._copy(self.pick("Add recordings", RECORDINGS, True), "takes", finish)

    def choose_music(self, key):
        def finish(names):
            self.music.slots[key].set_file(plan.SOUNDS + "/" + names[0])
            self.win.say("The music is in. Your own file was not moved or changed.", "ok")
        return self._copy(self.pick("Choose music", MUSIC), plan.SOUNDS, finish)

    def choose_cover(self):
        def finish(names):
            self._cover(plan.SOUNDS + "/" + names[0]); self.win.say("")
        return self._copy(self.pick("Choose a cover picture", COVERS), plan.SOUNDS, finish)

    def _cover(self, file):
        self._set("cover", file); self._show_cover()

    def _show_cover(self):
        file = self.choices["cover"]
        path = self.project.path(file) if file else ""
        reader = QImageReader(path)
        reader.setDecideFormatFromContent(True)
        if path and reader.size().isValid(): reader.setScaledSize(reader.size().scaled(72, 72, Qt.KeepAspectRatio))
        self.cover_picture.setPixmap(QPixmap.fromImage(reader.read()) if path else QPixmap())
        self.cover_picture.setVisible(bool(path)); self.cover_none.setVisible(bool(path))
        self.cover_name.setText(w.path_words(os.path.basename(file)) if file else "None")
        problem = cover_problem(path) if path else ""
        self.cover_note.setText(problem); self.cover_note.setVisible(bool(problem))

    def _listen_music(self, slot):
        key = ("music", slot.key)
        if self.sound.on(key): self.sound.stop(); return
        path = self.project.path(slot.values["file"]) if slot.values["file"] else slot.values["outside"]
        self.sound.play(path, float(slot.values.get("start", 0)), key)

    def _show_music(self):
        for key, slot in self.music.slots.items(): slot.listen.setText("Stop" if self.sound.on(("music", key)) else "Listen")

    def _not_played(self, text):
        if self.isVisible() and self.stack.currentWidget() is self.setup: self.win.say(text, "warn")

    # ---------------------------------------------------------------- making it
    def make_the_podcast(self):
        if self.project is None: return
        self._flush()
        self.update_make()
        if not self.make.isEnabled(): return
        self._use_draft()
        outside = [(m, m["outside"]) for m in self._slots() if m["outside"] and not m["file"]]
        if outside:                                      # last time's music, now that it is really used
            def finish(names):
                for (m, path), name in zip(outside, names):
                    if m["outside"] == path: m.update(file=plan.SOUNDS + "/" + name, outside="")
                self.save(); self.win.say("")
                QTimer.singleShot(0, self, self._make_when_copied)
            self._copy([path for _, path in outside], plan.SOUNDS, finish)
            return
        self.again = self.make_the_podcast
        self._start(plan.request(self.choices, self.parts.starts(), self._second_mic(), not self.services.extras_missing(), self._scripts()), self.make_msg.setText)

    def _make_when_copied(self):
        if self._work is not None: QTimer.singleShot(20, self, self._make_when_copied)
        elif not self.win._closing: self.make_the_podcast()

    def _remake(self, episode, own_chapters):
        """The podcast that is open, with only its slips and chapters changed."""
        gone = {f: what for f, what in plan.files_in(episode) if not os.path.isfile(self.project.path(f))}
        takes = [os.path.basename(f) for f, what in gone.items() if what == "take"]
        if takes: self.win.say("It cannot be made again: “%s” is no longer in the project." % "”, “".join(takes), "bad"); return
        if gone:
            episode = plan.without(episode, gone)
            self.win.say("No longer in this project, so not used: “%s”." % "”, “".join(os.path.basename(f) for f in gone), "warn")
        plan.adopt(self.choices, episode, own_chapters)
        self.again = lambda: self._start(episode, lambda text: self.win.say(text, "bad"))
        self.again()

    def _start(self, episode, tell):
        self.sound.stop(); self.parts.marks.stop()
        p, out = self.project, plan.next_folder(self.project.folder)
        self.save()
        try: job = self.services.start_job("podcast", {"out": out, "episode": episode}, p.folder)
        except Exception as e:                           # the runner's Busy: one job at a time, not queued
            tell("Could not start this job. %s" % e)
            return
        self._remember()
        self.job, self.job_out = job, out
        self._record(job, "running")
        self.view.watch(job)
        self.stack.setCurrentWidget(self.view)
        self.win.job_started(self, job)

    def _record(self, job, status):
        """Say in the project what became of the job. A full disk must not stop the page from following it."""
        try: self.project.record_job(job.id, "podcast", status)
        except OSError as e: self.win.say("This could not be written into the project. %s" % e, "warn")

    def _job_ended(self, status, reason, result):
        p, job = self.project, self.job
        if p is None or job is None: return
        self._record(job, status)
        if status == "done": self.choices["draft"] = None; self.save()
        closing = self.win._closing
        self.win.job_ended(self, job, status)
        if closing: return
        if self.win.view == "edit": self.win.rooms["edit"].update_make()
        if status != "done": return
        if self.services.settings.get("app.chime", True): QApplication.beep()
        account = (result or {}).get("account")
        self.show_done(account.rsplit("/", 1)[0] if isinstance(account, str) and account.startswith(plan.FOLDER + "/v") else self.job_out)

    def ended_words(self, status):
        return "The podcast is ready. Open Podcast to listen to it." if status == "done" else "Making the podcast did not work. Open Podcast to see why."

    def show_done(self, folder):
        self.done.open(self.project, folder, self.choices["draft"])
        self.stack.setCurrentWidget(self.done)

    def _to_settings(self):
        """Back to the choices. What was changed on the finished page comes along, so that nothing has to be done twice."""
        self.sound.stop()
        self._use_draft()
        self.show_setup()

    def _use_draft(self):
        """Slips ticked and chapters named on the finished page go into the choices, once. The page keeps showing them."""
        draft = self.choices["draft"]
        if not isinstance(draft, dict) or draft.get("used"): return
        try: plan.adopt(self.choices, plan.again(plan.read(self.project.folder, draft["of"]), draft["left_out"], draft["chapters"]), draft["chapters"] is not None)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError): return             # a damaged file, or a version that was deleted
        draft["used"] = True
        self.save()

    def _back(self):
        if self.done.project is self.project and self.again != self.make_the_podcast: self.show_done(self.done.version)
        else: self.show_setup()

    # ---------------------------------------------------------------- leaving
    def _some_job_ended(self, *_):
        QTimer.singleShot(0, self, self._look_again)

    def _look_again(self):
        if self.project is None or not self.isVisible(): return
        self.update_make()
        if self.stack.currentWidget() is self.done and self.done.account: self.done._show_changes()

    def hideEvent(self, event):
        if not event.spontaneous(): self.sound.stop(); self._flush()          # not when the window is only made small
        super().hideEvent(event)

    def _let_go(self):
        self.parts.marks.stop(); self.sound.stop()

    def leaving_app(self):
        self._let_go()
        if self.view.running(): self.view.cancel()
