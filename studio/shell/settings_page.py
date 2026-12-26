"""Settings: everything that used to live in a file. SPDX-License-Identifier: GPL-3.0-or-later

The owner's rule: a setting that can only be changed by editing a file counts as missing. So every value the
settings layer holds has a control on this page (test_shell_ui checks the list against the store):

    first_run_done                  Help: "Show me" the first-time tour
    ai.provider, ai.model           Your AI: Change, Which model
    ai.base_url                     Your AI (Advanced: an AI on this computer) and Advanced on this page
    ai.reviewers                    Your AI: who reviews
    ai.reviewer_models              Your AI: the model beside each reviewer
    ai.review_pictures              Your AI: send small still pictures
    ai.second_look                  Your AI: a second look
    ai.most_tokens_per_review       Your AI: the most one review may use
    edit.shapes, edit.look          Editing: shapes and picture style for new videos
    broll.with_credit               Editing: pictures and music that need a credit line
    music.folder                    Editing: your music folder
    folders.projects/blender/ffmpeg This app, and Advanced
    advanced.ai_command             Advanced
    migrated_from, schema           This app: shown, not changed by hand (they are facts, not choices)
    app.theme, app.chime            This app, Editing (this app's own additions to the store)
"""
import os

from PySide6.QtCore import QPoint, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from studio.core import paths, version
from studio.jobs.adapters.base import reviewer_words
from studio.jobs.runner import AI_NAMES
from studio.settings.store import PLAN_AIS, expert_prompts
from studio.setup import packs

from . import widgets as w
from .ai_page import chip_words
from .expert_prompt import ExpertPrompt

REVIEWERS = [("showrunner", "The whole video: does it hold together"), ("copy-editor", "The words and the captions"),
             ("mastering-engineer", "The sound"), ("picture-editor", "The cuts and the framing"),
             ("colorist", "Colour and brightness"), ("qa", "A last check for faults")]
MOST = [(50000, "Small"), (100000, "Medium"), (200000, "Large (the usual)"), (400000, "Very large")]
YES_NO = [(True, "Yes"), (False, "No")]
# the parts a video can do without: names, what the person reads, and what it is called while it is fetched
EXTRAS = [(packs.VOICE_CLEANER, "Voice cleaner, %s: takes room noise and echo out of a voice.", "the voice cleaner"),
          ((packs.VOICE_FOLLOWER,), "Following your voice, %s: lets the script strip follow your voice faster on a computer without a graphics card.",
           "the part for following your voice"),
          (("matte_model",), "Background blur, %s: softens what is behind you.", "background blur")]


class _Pick(QComboBox):
    """A model list. Scrolling the page over it must not change the pick."""
    def wheelEvent(self, event): event.ignore()


class SettingsPage(QWidget):
    theme_picked = Signal(str)
    show_tour = Signal()
    go_ai = Signal()

    def __init__(self, services):
        super().__init__()
        self.services, self.s = services, services.settings
        self.setObjectName("page")
        self.controls = {}                 # settings path -> the control that changes it
        body = w.page_column()
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); self.area = w.scroll_page(body); outer.addWidget(self.area)
        lay = body.layout()
        lay.addWidget(w.label("Settings", h=1))
        left = w.page_column(self._recording(), self._ai(), self._help(), "stretch")
        right = w.page_column(self._editing(), self._app(), self._advanced(), "stretch")
        lay.addWidget(w.SideBySide(left, right))
        lay.addStretch(1)
        services.settings_signals.changed.connect(lambda _path, _value: self.refresh())
        services.provider_signals.choices_changed.connect(self._refresh_reviewer_models)      # the models on this computer were found
        self.refresh()

    def show_experts(self):
        """Bring the experts and their models into view: Review and Your AI send the person here."""
        def bring(): self.area.verticalScrollBar().setValue(self.experts_title.mapTo(self.area.widget(), QPoint(0, 0)).y() - 24)
        bring(); QTimer.singleShot(0, self, bring)            # again once a page shown for the first time has its sizes

    # ---------------------------------------------------------------- pieces
    def _seg(self, path, options, default=None):
        seg = w.Seg(options, self.s.get(path, default))
        seg.changed.connect(lambda v, p=path: self.s.set(p, v))
        self.controls[path] = seg
        return seg

    def _combo(self, path, options):
        box = QComboBox()
        for value, words in options: box.addItem(words, value)
        box.activated.connect(lambda _i, p=path, b=box: self.s.set(p, b.currentData()))
        self.controls[path] = box
        return box

    def _text(self, path, placeholder=""):
        line = QLineEdit(); line.setPlaceholderText(placeholder); line.setMinimumWidth(220)
        line.editingFinished.connect(lambda p=path, e=line: self.s.set(p, e.text().strip()))
        self.controls[path] = line
        return line

    def _folder(self, path, title, usual):
        shown = w.label("", tone="dim", size="small")
        change = w.button("Change", small=True, on=lambda: self._pick_folder(path, title))
        back = w.button("Use the usual place", "quiet", small=True, on=lambda: self.s.set(path, ""))
        holder = w.row(change, back)
        holder.shown, holder.usual, holder.change, holder.back = shown, usual, change, back
        self.controls[path] = holder
        return shown, holder

    def _pick_folder(self, path, title):
        folder = self.services.pick_folder(title)
        if not folder: return
        old = self.services.projects_dir() if path == "folders.projects" else None
        self.s.set(path, folder)
        if old: self.services.moved_from(old)

    # ---------------------------------------------------------------- the cards
    def _recording(self):
        text = ('Open the Studio itself to record. This preview cannot access your camera or microphone.'
                if self.services.fake else
                'In Record, choose "Check camera and microphone" to select your devices and set the reading pace. '
                'Choose "Check picture" to preview the camera. Press Record to start a take.')
        return w.card(w.label("Recording", h=3), w.label(text, tone="dim", size="small"))

    def _editing(self):
        shapes = w.row(); self.shape_boxes = {}
        for value, words in (("16x9", "Wide, for YouTube"), ("9x16", "Tall, for phones")):
            box = QCheckBox(words); box.toggled.connect(lambda _on: self._shapes_changed())
            self.shape_boxes[value] = box; shapes.layout().addWidget(box)
        self.controls["edit.shapes"] = shapes
        from studio.rooms.base import picture_styles
        music_shown, music = self._folder("music.folder", "Choose your music folder", "None chosen")
        return w.card(
            w.label("Editing", h=3),
            w.setrow("Shapes for new videos", "", shapes), w.rule(),
            w.setrow("Picture style for new videos", "Colour, brightness and how soft the background is.", self._combo("edit.look", picture_styles())), w.rule(),
            w.setrow("Pictures and music that need a credit line", "More choice. The Studio writes the credit for you.",
                     self._seg("broll.with_credit", [(True, "Offer them"), (False, "Don't")])), w.rule(),
            w.setrow("Your music folder", "", music), music_shown, w.rule(),
            w.setrow("Play a chime when a job finishes", "", self._seg("app.chime", YES_NO, True)))

    def _ai(self):
        self.ai_now = w.label("")
        self.model_box = QComboBox(); self.model_box.activated.connect(lambda _i: self.s.set("ai.model", self.model_box.currentData()))
        self.controls["ai.model"] = self.model_box
        change = w.button("Change", small=True, on=self.go_ai.emit, name="change_ai")
        self.controls["ai.provider"] = change
        self.reviewer_boxes, self.reviewer_model_boxes, self.expert_words = {}, {}, {}
        who = w.col(spacing=4)
        for value, words in REVIEWERS:
            box = QCheckBox(reviewer_words(value).replace("-", " ").capitalize()); box.setAccessibleDescription(words); box.toggled.connect(lambda _on: self._reviewers_changed())
            self.reviewer_boxes[value] = box
            pick = _Pick(); pick.setObjectName("model_" + value); pick.setMinimumWidth(215); pick.setMaximumWidth(290)
            pick.setAccessibleName("Model for the " + reviewer_words(value).replace("-", " "))
            pick.setInsertPolicy(QComboBox.NoInsert)
            pick.activated.connect(lambda _i, r=value: self._reviewer_model(r))
            self.reviewer_model_boxes[value] = pick
            edit = w.button("Prompt", small=True, on=lambda r=value: self.edit_prompt(r), name="prompt_" + value)
            edit.setAccessibleName("Prompt for the " + reviewer_words(value).replace("-", " "))
            who.layout().addWidget(w.row((box, 1), (pick, 3), edit))      # the list takes the room that the names leave
            self.expert_words[value] = w.label(words, tone="dim", size="small")
            who.layout().addWidget(self.expert_words[value])      # under it: a check box cannot wrap its text
        self.controls["ai.reviewers"] = self.controls["ai.reviewer_models"] = who
        self.model_note = w.label("", tone="dim", size="small")
        self.experts_title = w.label("Your AI experts: the AI, the model and the prompt of each", h=3)
        return w.card(
            w.label("Your AI", h=3),
            w.setrow("In use", "", w.row(self.ai_now, change)), w.rule(),
            w.setrow("The usual model", "For every expert without its own below. Bigger ones are slower and use more of your plan's allowance.", self.model_box), w.rule(),
            self.experts_title,
            w.label("Each one reviews one side of your video. Pick its AI and model in the list. Press Prompt to read or change what it looks for. Review then shows the model beside each finding, so you can compare. Fewer experts use less of your plan's allowance.", tone="dim", size="small"),
            who, self.model_note, w.rule(),
            w.setrow("Send small still pictures with a review", "Without them the AI reads only the words and the measurements.", self._seg("ai.review_pictures", YES_NO)), w.rule(),
            w.setrow("A second look", "After the fixes are made, ask the reviewers once more.", self._seg("ai.second_look", YES_NO)), w.rule(),
            w.setrow("The most one review may use", "The Studio stops a review that passes this, and says so.", self._combo("ai.most_tokens_per_review", MOST)),
            w.label("Nothing is ever sent without your yes. A setting is never a yes.", tone="dim", size="tiny"))

    def _app(self):
        self.parts = w.label("", tone="dim", size="small")
        self._extras_why = ""
        self.extras = w.label("", tone="dim", size="small")
        self.get_extras = w.button("Get it", small=True, on=self._get_extras, name="get_extras")
        for signal in (self.services.setup_signals.pack_changed, self.services.setup_signals.finished): signal.connect(self._show_parts)
        if self.services.check is not None: self.services.check.changed.connect(self._show_parts)      # it can end while this page is open
        proj_shown, proj = self._folder("folders.projects", "Choose where your videos are kept", w.path_words(paths.projects_dir("")))
        self.facts = w.label("", tone="dim", size="tiny")
        theme = self._seg("app.theme", [("dark", "Dark"), ("light", "Light")], "dark")
        theme.changed.connect(self.theme_picked.emit)
        return w.card(
            w.label("This app", h=3),
            w.setrow("Look", "", theme), w.rule(),
            w.setrow("Where your videos are kept", "If Windows keeps Documents in OneDrive, your recordings are copied to OneDrive too. You can choose another folder.", proj), proj_shown, w.rule(),
            w.label("The Studio's parts"), self.parts, w.row((self.extras, 1), self.get_extras), self.facts)

    def _help(self):
        tour = w.button("Show me", small=True, on=self._tour, name="tour")
        self.controls["first_run_done"] = tour
        return w.card(
            w.label("Help", h=3),
            w.setrow("How it works: the first-time tour", "", tour), w.rule(),
            w.setrow("Diagnostics", "Find the app log on this computer.",
                     w.button("Show log", small=True, on=self._show_log, name="show_log")), w.rule(),
            w.setrow("About", "Free and open source. Version %s. Licence: %s." % (version.__version__, version.LICENSE), w.label("")))

    def _show_log(self):
        path = paths.app_log()
        if not os.path.isfile(path) or not self.services.show_file(path):
            QMessageBox.information(self, "Studio", "The app log is unavailable. Its usual location is\n" + path)

    def _tour(self):
        self.s.set("first_run_done", False)
        self.show_tour.emit()

    def _advanced(self):
        blender_shown, blender = self._folder("folders.blender", "Choose the folder Blender is in", "The Studio's own copy")
        ffmpeg_shown, ffmpeg = self._folder("folders.ffmpeg", "Choose the folder ffmpeg is in", "None chosen" if paths.current_system() == paths.MAC else "The Studio's own copy")
        return w.card(
            w.label("Advanced", h=3),
            w.label("Most people never need these.", tone="dim", size="small"),
            w.setrow("Use my own Blender", "", blender), blender_shown, w.rule(),
            w.setrow("Use my own ffmpeg", "", ffmpeg), ffmpeg_shown, w.rule(),
            w.setrow("Address of an AI on this computer or another service", "Leave empty unless you set one up yourself.",
                     self._text("ai.base_url", "http://localhost:11434/v1")), w.rule(),
            w.setrow("My own command for the AI app", "Replaces the command the Studio runs. Leave empty for the usual one.",
                     self._text("advanced.ai_command", "The usual one")))

    # ---------------------------------------------------------------- store -> controls
    def refresh(self):
        s = self.s
        for path, ctl in self.controls.items():
            value = s.get(path)
            for obj in [ctl] + ctl.findChildren(QWidget): obj.blockSignals(True)
            if isinstance(ctl, w.Seg): ctl.set(value if value is not None else {"app.theme": "dark", "app.chime": True}.get(path))
            elif isinstance(ctl, QComboBox) and path != "ai.model":
                i = ctl.findData(value)
                if i < 0 and value not in (None, ""): ctl.addItem(str(value), value); i = ctl.count() - 1
                ctl.setCurrentIndex(max(0, i))
            elif isinstance(ctl, QLineEdit):
                if not ctl.hasFocus(): ctl.setText(value or "")
            elif hasattr(ctl, "shown"):
                ctl.shown.setText(w.path_words(value) if value else ctl.usual); ctl.back.setVisible(bool(value))
            for obj in [ctl] + ctl.findChildren(QWidget): obj.blockSignals(False)
        shapes = s.get("edit.shapes") or []
        for value, box in self.shape_boxes.items():
            box.blockSignals(True); box.setChecked(value in shapes); box.blockSignals(False)
        chosen = s.get("ai.reviewers")
        for value, box in self.reviewer_boxes.items():
            box.blockSignals(True); box.setChecked(chosen is None or value in chosen); box.blockSignals(False)
        own, kept = expert_prompts(s), s.get("ai.expert_prompts")
        for value, words in REVIEWERS:
            self.expert_words[value].setText(words + (". Your own prompt." if value in own else
                                                      ". Your own prompt cannot be used, so the original is." if isinstance(kept, dict) and value in kept else ""))
        providers = self.services.providers
        self.ai_now.setText(chip_words(providers)[0])
        self.model_box.blockSignals(True); self.model_box.clear()
        for m in providers.models(): self.model_box.addItem(m.label, m.id)
        model = s.get("ai.model") or ""
        if model and self.model_box.findData(model) < 0: self.model_box.addItem(model, model)
        self.model_box.setCurrentIndex(max(0, self.model_box.findData(model)))
        self.model_box.setEnabled(self.model_box.count() > 0)
        self.model_box.blockSignals(False)
        self._refresh_reviewer_models()
        self._show_parts()
        came = s.get("migrated_from")
        self.facts.setText("Your settings were brought over from the old tools: %s" % w.path_words(came) if came else ""); self.facts.setVisible(bool(came))

    def _show_parts(self, *said):
        """said: what the setup sends when it has ended, (ok, sentence)."""
        setup = self.services.setup
        need = setup.need()
        todo, unknown = need.bytes_to_fetch, need.unknown_sizes
        here, missing = self.services.parts_here(), self.services.extras_missing(packs.OPTIONAL)
        if here: self.parts.setText(self.services.parts_sentence() or ("All that a video needs is here." if missing else "All here."))
        else: self.parts.setText("Still to fetch: %s%s." % (w.size_words(todo), " and %d part%s of unknown size" % (unknown, "" if unknown == 1 else "s") if unknown else ""))
        if len(said) == 2: self._extras_why = "" if said[0] else said[1]
        offer = here and bool(missing) and hasattr(setup, "install")      # before that, the button at the top fetches these too
        self.extras.setVisible(offer); self.get_extras.setVisible(offer)
        if not offer: return
        busy, paused = setup.busy(), any(p.state == "paused" for p in missing)
        found = [(says, called, parts) for names, says, called in EXTRAS if (parts := [p for p in missing if p.name in names])]
        text = " ".join(says % w.size_words(sum(max(0, p.size_bytes - p.done_bytes) for p in parts)) for says, _, parts in found)
        text += " Videos can be made without %s." % ("it" if len(found) == 1 else "them")
        if busy:
            what = " and ".join(called for _, called, _ in found)
            text = "Fetching %s is paused." % what if paused else "Fetching %s. You can carry on meanwhile." % what
        elif self._extras_why: text = self._extras_why + " " + text
        self.extras.setText(text); self.get_extras.setText("Carry on" if busy and paused else "Get it" if len(found) == 1 else "Get them")
        if busy and not paused: self.get_extras.clearFocus()     # or Qt moves on to the next control and the page jumps there
        self.get_extras.setEnabled(paused or not busy)

    def _get_extras(self):
        if self.services.setup.busy():
            self.services.setup.resume(); self._show_parts(); return
        try: self.services.setup.install([p.name for p in self.services.extras_missing(packs.OPTIONAL)])
        except Exception as e:                               # NoRoom carries a plain sentence; Busy means that it is running
            self._show_parts(False, "" if e.__class__.__name__ == "Busy" else str(e))
        else: self._show_parts()

    def _refresh_reviewer_models(self):
        """The AI and model beside each expert: every model of the AI in use, of Claude Code and of Codex, when they are on this
        computer. A line's data is "<AI>:<model>". An AI on this computer, and an old Codex, may not say which models they
        have, so for those a name can also be typed."""
        providers = self.services.providers
        choices = {c.id: c for c in providers.choices()}
        current, own = providers.current().id, providers.reviewer_picks()
        called = lambda pid: AI_NAMES.get(pid) or ("This computer" if pid == "local" else choices[pid].name)
        offered = [pid for pid in dict.fromkeys((current, *PLAN_AIS)) if pid != "none" and (pid == current or choices[pid].state == "ready")]
        models = {pid: [m for m in providers.models(pid) if m.id != "typed"] for pid in offered}
        now = models.get(current, [])
        usual_id = self.s.get("ai.model") or (now[0].id if now else "")
        usual = next((m.label for m in now if m.id == usual_id), usual_id)
        typed = current == "local" or current == "codex" and not providers.codex_said()
        for reviewer, box in self.reviewer_model_boxes.items():
            if box.isEditable() and box.lineEdit().hasFocus() and box.lineEdit().isModified(): continue      # being typed in
            box.blockSignals(True); box.clear()
            box.addItem("Usual (%s)" % usual if usual else "Usual", "")
            mine = "%s:%s" % own[reviewer] if reviewer in own else ""
            for pid in offered:
                box.insertSeparator(box.count())
                for m in models[pid]: box.addItem("%s: %s" % (called(pid), m.label), "%s:%s" % (pid, m.id))
            if mine and box.findData(mine) < 0: box.addItem("%s: %s" % (called(own[reviewer][0]), own[reviewer][1]), mine)
            if typed != box.isEditable():
                box.setEditable(typed)
                if typed: box.lineEdit().editingFinished.connect(lambda r=reviewer: self._reviewer_model(r))
            box.setCurrentIndex(max(0, box.findData(mine)))
            box.view().setMinimumWidth(box.view().sizeHintForColumn(0) + 24)      # the open list shows whole names
            box.setToolTip(w.plain_tip(box.currentText()))
            if typed: box.lineEdit().setCursorPosition(0)              # a long name shows its start
            box.setEnabled(current != "none" and self.reviewer_boxes[reviewer].isChecked())
            box.blockSignals(False)
        both = all(pid in offered for pid in PLAN_AIS)
        gone = [AI_NAMES[pid] for pid in PLAN_AIS if pid not in offered]
        notes = ["No AI is in use, so the lists are off. Press Change above and pick one. Each expert can then have its own."] if current == "none" else [
            "One review can use both Claude Code and Codex. Each gets only what its own experts need, and the question before sending names both." if both else
            "%s is not ready on this computer, so its models are not in the lists." % " or ".join(gone)]
        if current == "local": notes.append("On a computer with little memory, keep to one or two local models: each different one may have to be loaded in turn. "
                                            "The picture editor, colorist and final checker need one that can see pictures.")
        if typed and current != "none": notes.append("You can also type a model's name%s." % (" of the AI on this computer" if current == "local" else " for Codex"))
        self.model_note.setText(" ".join(notes))
        self.model_note.setVisible(bool(self.model_note.text()))

    def _reviewer_model(self, reviewer):
        box, providers = self.reviewer_model_boxes[reviewer], self.services.providers
        text, current = box.currentText().strip(), providers.current().id
        i = box.findText(text) if text else 0          # emptied by hand: back to the usual one. A line between two AIs has no text either
        if i >= 0: pid, _, model = str(box.itemData(i) or "").partition(":")
        elif text.lower() == "usual" or text.lower().startswith("usual ("): pid = model = ""       # the first line, typed by hand
        else:
            pid, model = "local" if current == "local" else "codex", text
            for known, name in AI_NAMES.items():              # Claude Code takes only the models of its list
                if text.lower().startswith(name.lower() + ":"): pid, model = known, text[len(name) + 1:].strip()
        if box.isEditable(): box.lineEdit().setModified(False)
        if (pid, model) == providers.reviewer_picks().get(reviewer, ("", "")):
            if not model: self._refresh_reviewer_models()
            return
        try: providers.choose_reviewer_model(reviewer, model, pid if pid in PLAN_AIS else None)
        except ValueError as e:
            self._refresh_reviewer_models()
            self.model_note.setText(str(e)); self.model_note.show()
        else:
            if not model: self._refresh_reviewer_models()      # the box says "Usual" in full again

    def edit_prompt(self, reviewer):
        ExpertPrompt(self.s, reviewer, self).exec()

    def _shapes_changed(self):
        picked = [v for v, box in self.shape_boxes.items() if box.isChecked()]
        if not picked:                             # at least one shape: put the last one back
            self.refresh(); return
        self.s.set("edit.shapes", picked)

    def _reviewers_changed(self):
        picked = [v for v, box in self.reviewer_boxes.items() if box.isChecked()]
        self.s.set("ai.reviewers", None if len(picked) == len(self.reviewer_boxes) else picked)
