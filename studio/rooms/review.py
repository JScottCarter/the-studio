"""Room 4, Review. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
import time

from PySide6.QtWidgets import QCheckBox

from studio.core import atomic
from studio.jobs import review_fixes
from studio.jobs.adapters.base import reviewer_words
from studio.jobs.studio_review import UNFINISHED
from studio.project import scan, states, versions
from studio.settings.store import REVIEWERS
from . import version_player
from studio.shell import widgets as w

from .base import SHAPE_SHORT, Room
from .job_view import JobView


def ask_sentence(finding):
    """The sentence beside a tick box, as review_decide.ps1 writes it."""
    a = finding.get("action") or {}
    clock = lambda t: "%d:%04.1f" % (int(float(t or 0) // 60), float(t or 0) % 60)
    kind = a.get("type")
    if kind == "cut": return "Cut %s to %s out of the video" % (clock(a.get("t0")), clock(a.get("t1")))
    if kind == "caption_text": return "Change the caption at %s to: %s" % (clock(a.get("t")), str(a.get("text") or "").replace("\n", " / "))
    if kind == "pickup_needed": return "Record %s to %s again (it is only noted: you record it)" % (clock(a.get("t0")), clock(a.get("t1")))
    return str(kind or "a change")


def models_used(folder):
    """{reviewer: model} of one review round, or {} for a review made before this was kept."""
    try:
        with open(os.path.join(folder, "models.json"), "r", encoding="utf-8") as f: got = json.load(f)
    except (OSError, ValueError): return {}
    return {r: m for r, m in got.items() if isinstance(m, str)} if isinstance(got, dict) else {}


def stopped_before(folder):
    """What a review lacks because it was stopped: {"missing", "failed", "closer"}, each a list of experts. {} for a whole review."""
    try:
        with open(os.path.join(folder, UNFINISHED), "r", encoding="utf-8") as f: got = json.load(f)
    except (OSError, ValueError): return {}
    if not isinstance(got, dict): return {}
    return {k: [r for r in REVIEWERS if r in got[k]] if isinstance(got.get(k), list) else [] for k in ("missing", "failed", "closer")}


VERDICTS = {"ship": "It can go out.", "first_pass": "A good first pass, not finished.", "no": "It should not go out yet."}


def what_each_expert_said(folder, findings):
    """[(reviewer, its headline, its own summary, tone)] for all six, from the files of one review round: also an expert that found
    nothing, gave no usable answer, or was not asked. Nobody should have to guess who took part."""
    def read(name, kind):
        try:
            with open(os.path.join(folder, name), "r", encoding="utf-8-sig") as f: got = json.load(f)
        except (OSError, ValueError): return kind()
        return got if isinstance(got, kind) else kind()
    result, own, used = read("findings.json", dict), read("expert_prompts.json", dict), models_used(folder)
    verdicts, silent = result.get("verdicts") or {}, result.get("no_answer") or []
    out, lacks = [], stopped_before(folder)
    for r in REVIEWERS:
        extra = [x for x in (used.get(r), "your own prompt" if r in own else "") if x]
        said = read("findings_%s.json" % r, dict)
        if r in verdicts:                                     # with a verdict, "no_answer" only means that its second look failed
            n, kept = len(said.get("findings") or []), sum(r in (row.get("by") or []) for row in findings)
            words = "%d finding%s" % (n, "" if n == 1 else "s") if n else "found nothing to report"
            if n > kept: words += " (%d in the list below: the rest repeat another line, or give no usable time)" % kept
            says = " ".join(x for x in (VERDICTS.get(verdicts[r], ""), str(said.get("summary") or "").strip()) if x)
            out.append((r, " · ".join([words] + extra), says, "dim"))
        elif r in silent or r in lacks.get("failed", ()): out.append((r, " · ".join(["no usable answer, so its part is missing"] + extra), "A new review asks all the experts you ticked again.", "warn"))
        elif r in lacks.get("missing", ()): out.append((r, "no answer yet: the review was stopped first", "", "dim"))
        else: out.append((r, "not asked", "", "dim"))
    return out


class ReviewRoom(Room):
    title = "Review"

    def __init__(self, win):
        super().__init__(win)
        self.round_rel, self.boxes, self.job, self.elsewhere = None, [], None, 0
        lay = self.body.layout()
        self.heading = w.label("Review", h=1)
        lay.addWidget(self.heading)
        self.target = None
        self.watch = w.button("", on=self.watch_target, name="watch_review")
        self.source = w.label("", size="small", tone="dim")
        self.changes = w.label("", size="small")
        self.history = w.label("", size="small", tone="dim")
        self.export = w.button("Export options", on=self.open_export, name="export_review")
        self.preview = w.card(w.row(self.watch, self.export, "stretch"), self.source, self.changes, self.history)
        lay.addWidget(self.preview)
        lay.addWidget(w.label("A list of things worth a second look, from the Studio's own check. Read them, then decide if the video is good to go.", tone="dim"))
        self.empty = w.card(w.label("There is nothing to review yet.", h=3),
                            w.label("Make the video first. The check runs by itself at the end.", tone="dim", size="small"),
                            w.row(w.button("Go to Edit", "primary", on=lambda: self.win.go("edit"), name="to_edit"), "stretch"))
        lay.addWidget(self.empty)

        self.count = w.label("", h=3)
        self.ai_hint = w.label("", tone="dim", size="small")
        self.ai_btn = w.button("Review with my AI", on=self.review_with_my_ai, name="ai_review")
        self.pick_ai = w.button("Your AI", "quiet", on=lambda: self.win.go("ai"), name="pick_ai")
        self.experts = w.button("Experts, models and prompts", "quiet", on=lambda: self.win.show_experts(), name="experts")
        self.top = w.banner("plain", w.col(self.count, self.ai_hint, w.flow(self.ai_btn, self.pick_ai, self.experts), spacing=6))      # under the words: a narrow window squeezed them
        lay.addWidget(self.top)

        self.view = JobView("Your AI is reviewing", "Stopping changes nothing of yours. The answers that have come are kept.")
        self.view.title.setProperty("h", "2")
        self.view.ended.connect(self._review_ended)
        self.view.try_again.connect(self.review_with_my_ai)
        self.view.back.connect(self._at_rest); self.failed_for = None
        lay.addWidget(self.view)
        self.ai_result = w.Box("card"); lay.addWidget(self.ai_result); self.ai_result.hide()

        self.mend_words = w.label("", size="small")
        self.mend_btn = w.button("", "primary", on=lambda: self.win.rooms["edit"].mend(), name="mend")
        self.new_btn = w.button("", "primary", on=lambda: self.win.rooms["edit"].make_as_chosen(), name="make_as_chosen")
        self.mend = w.banner("plain", self.mend_words, w.flow(self.new_btn, self.mend_btn)); lay.addWidget(self.mend); self.mend.hide()
        self.findings = w.col(spacing=12); lay.addWidget(self.findings)
        self.looked_msg = w.label("", tone="dim", size="small")
        self.looked = w.button("I have looked at what the check found", "primary", on=self.i_have_looked, name="looked")
        self.to_publish = w.button("Go to Publish", on=lambda: self.win.go("publish"), name="to_publish")
        self.bottom = w.row((self.looked_msg, 1), self.looked, self.to_publish)
        lay.addWidget(self.bottom)
        lay.addStretch(1)

    def refresh(self):
        p = self.project
        if p is None: return
        kept = p.kept()
        self.heading.setText("Review")
        self.target = None
        for part in (self.preview, self.top, self.findings, self.bottom): part.setVisible(bool(kept))
        self.empty.setVisible(not kept)
        self.mend.hide()
        if not kept:
            self._at_rest(); self.ai_result.hide(); return
        self._target_info(kept)
        if not self.view.running():
            if self.view.status != "failed" or self.failed_for != (p.folder, kept["folder"]): self._at_rest()
            self._saved_review(kept)
        w.clear_layout(self.findings.layout())
        found = [(level, shape, text) for shape, v in kept["videos"].items()
                 for level, text in scan.check_findings(p.folder, v["file"]) if level in ("FAIL", "WARN")]
        for level, shape, text in sorted(found, key=lambda row: row[0] != "FAIL"):      # what is wrong before what to watch
            pill = w.Pill("Fix this", "bad") if level == "FAIL" else w.Pill("Needs you", "warn")
            where = w.label("In the %s video, found by the Studio's check" % SHAPE_SHORT.get(shape, shape), tone="dim", size="small")
            self.findings.layout().addWidget(w.card(w.row(pill, (where, 1)), w.label(text)))
        self.total = total = len(found)
        # A version made from picked suggestions, or without the mending, still has faults that the Studio never tried to mend.
        options = kept.get("options") or {}
        picked = "review_selection" in options
        if any(level == "FAIL" for level, _, _ in found) and (picked or not options.get("fix")) and kept.get("job") and not kept.get("stand_in"):
            edit, name, now = self.win.rooms["edit"], versions.label(kept["folder"]), versions.label(p.next_edit_folder())
            holds, same, heard, waits = edit.ways_on(p, kept)
            words = [("This version changed only what you picked in the review, so the faults below are still in it." if picked else
                      "This version was made without \"Find and fix faults\", so the faults below are still in it.")]
            # What was chosen in Edit since then would be left out by a mend: so a video with the choices of now comes first.
            since = edit.chosen_since(p, kept)
            anew = "keeps the cuts and what you picked in the review, and mends what it can. Every version so far stays." if same and "another recording" not in since else "plans the cuts anew and mends what it can. Of what you picked in the review it takes over the captions only. Every version so far stays."
            if since:
                words = ["You chose something else in Edit since %s was made: %s. \"Make %s with my choices\" uses that, %s" % (name, ", ".join(since), now, anew)]
            elif holds:
                words.append("The Studio can make a new version and mend what it can: mostly light and darkness, and the shots only where you did not change them. "
                             "What you chose stays, and this version stays too.")
            else:
                words.append("It cannot be mended as it is: something it was made from has changed, such as the script or a camera, or an older Studio made it. "
                             "\"Make %s with my choices\" uses what is chosen in Edit, %s" % (now, anew))
            if heard and (since or not holds) and "another recording" not in since:
                words.append("It also listens to the words again, which can find a word said twice." + (" Only mending %s does not." % name if holds else ""))
            if waits: words.append("What you changed on Cuts and captions (%s) is left out here. To have it, make a version there." % waits)
            self.mend_words.setText(" ".join(words))
            self.new_btn.setText("Make %s with my choices" % now); self.new_btn.setVisible(bool(since) or not holds)
            self.mend_btn.setText("Keep the settings of %s and only mend" % name if since else "Mend these in " + now)
            self.mend_btn.setVisible(holds); w.set_kind(self.mend_btn, "" if since else "primary")
            self.mend.show()
        if total: self.count.setText("%s came from the Studio's own check." % ("This 1" if total == 1 else "These %d" % total))
        else: self.count.setText("The Studio's own check found nothing to look at.")
        ai_on = self.services.providers.ai_on()
        self.ai_btn.setVisible(ai_on); self.experts.setVisible(ai_on); self.pick_ai.setVisible(not ai_on)
        self.ai_hint.setText("Your AI can also look at the pacing, the words and the pictures. It asks before anything is sent." if ai_on
                             else "Your AI could also look at the pacing, the words and the pictures. No AI is in use. This works without one.")
        self._show_looked()

    def _target_info(self, kept):
        shape = versions.review_shape(kept)
        relative = kept["videos"][shape]["file"]
        self.target = self.project, kept["folder"], shape, relative
        title = versions.label(kept["folder"])
        self.heading.setText("Review " + title)
        self.source.setText(SHAPE_SHORT[shape].capitalize() + " video · " + w.path_words(relative))
        self.ai_btn.setText("Review " + title + " with my AI")
        self.watch.setText("Watch " + title + (" and compare" if len(versions.playable(self.project, shape)) > 1 else ""))
        self.watch.setEnabled(not kept.get("stand_in"))
        self.changes.setText(versions.summary(self.project, kept, shape) if not kept.get("stand_in") else "Sample only")
        self.history.setText(versions.review_history(self.project, kept, self.services.providers.ai_on()))
        self.history.setVisible(bool(self.history.text()))

    def _current_target(self):
        p = self.project
        kept = p.kept() if p else None
        if kept:
            shape = versions.review_shape(kept)
            if self.target == (p, kept["folder"], shape, kept["videos"][shape]["file"]):
                return kept
        self.refresh()
        self.win.say("The selected video changed. Check the version before continuing.", "warn")
        return None

    def watch_target(self):
        kept = self._current_target()
        if kept and not kept.get("stand_in"):
            return version_player.watch(self, self.project, kept, self.target[2])

    def open_export(self):
        kept = self._current_target()
        if kept and self.win.job_room is None:
            self.win.go("edit")
            self.win.rooms["edit"].show_done(kept["folder"])
        elif kept:
            self.win.say("Wait for the current job to finish before exporting.", "warn")

    def _show_looked(self):
        p = self.project
        done = states.is_reviewed(p.folder, p.data)
        self.looked.setVisible(not done); self.to_publish.setVisible(done)
        w.set_kind(self.to_publish, "primary" if done else None)
        self.looked_msg.setText("You have looked at these. The video is ready to be picked for posting." if done else
                                "A failing check does not stop you. You decide.")

    def i_have_looked(self):
        if not self._current_target(): return
        self.project.mark_reviewed("check_read")
        self.win.project_changed()
        self._show_looked()

    # ---------------------------------------------------------------- the AI review
    def review_with_my_ai(self):
        p = self.project
        kept = self._current_target()
        if not kept or not self.services.providers.ai_on() or self.services.job_busy(): return
        _, folder, shape, relative = self.target
        suffix = "_" + shape + ".mp4"
        name = os.path.basename(relative)
        if not name.endswith(suffix) or relative != folder + "/" + name or len(name) <= len(suffix):
            self.win.say("Studio could not identify the review file. Nothing was sent.", "warn")
            return
        params = {"edit": folder, "shape": shape, "take": name[:-len(suffix)]}
        try:
            job = self.services.start_job("review", params, p.folder)
        except Exception as e:
            self.win.say("Could not start this job. %s" % e, "warn"); return
        self.job, self.reviewed_folder = job, kept["folder"]
        self.ai_result.hide()
        self.view.title.setText("Your AI is reviewing " + versions.label(folder) + " · " + SHAPE_SHORT[shape])
        self.view.title.show(); self.view.watch(job)
        self.ai_btn.setEnabled(False)
        self.win.job_started(self, job)

    def _at_rest(self):
        """Nothing is being reviewed, so nothing says that it is."""
        self.view.reset(); self.view.title.hide()

    def _review_ended(self, status, reason, result):
        p, job = self.project, self.job
        self.ai_btn.setEnabled(True)
        if job is not None:
            p.record_job(job.id, "review", status)
            self.win.job_ended(self, job, status)
        self.view.title.hide(); self.failed_for = (p.folder, self.reviewed_folder)
        if status == "cancelled" and result and result.get("round"): self._at_rest(); self.view.end.hide(); self.failed_for = None      # the answers that came are shown
        elif status != "done": return
        self.ai_result.clear(); self.ai_result.show()
        result = result or {}
        if not result.get("sent", True):
            self.ai_result.add(w.label("Nothing was sent.", h=3), w.label("You said no, so nothing left this computer. The check's own list below still stands.", tone="dim", size="small"))
            return
        self.round_rel = result.get("round")
        counts = {k: int(result.get(k) or 0) for k in ("findings", "editor_can_fix", "need_your_yes", "for_a_person", "cannot_fix")}
        p.add_review(self.reviewed_folder, self.round_rel, counts)
        self._saved_review(p.kept())
        if p.kept(): self._target_info(p.kept())
        if self.win.view == "edit": self.win.rooms["edit"].refresh()

    def _saved_review(self, kept):
        self.ai_result.clear(); self.ai_result.hide()
        self.boxes, self.round_rel = [], None
        if not kept or not kept.get("reviews"):
            return
        self.ai_result.show()
        try:
            self.round_rel = kept["reviews"][-1]["round"]
        except (KeyError, IndexError, TypeError):
            self.ai_result.add(w.label("This review could not be opened. Your video is safe.", tone="warn"))
            return
        if self.services.fake or kept.get("stand_in"):
            self.ai_result.add(w.label("This is a sample review. No AI was asked and nothing was sent.", tone="warn"))
            self._tick_boxes()
            return
        try:
            review = review_fixes.load(self.project.folder, kept)
        except review_fixes.INVALID:
            self.ai_result.add(w.label("This saved review could not be matched to the current version. "
                                       "No fixes have been applied.", tone="warn"))
            return
        n, count = len(review.findings), len(review.decisions)
        self.ai_result.add(w.label(f"AI review of {versions.label(kept['folder'])}  ·  {count} decision{'s' if count != 1 else ''} from "
                                   f"{n} finding{'s' if n != 1 else ''}", h=3))
        used, lacks = models_used(self.project.path(self.round_rel)), stopped_before(self.project.path(self.round_rel))
        name = lambda who: ", ".join(reviewer_words(r).replace("-", " ") for r in who)
        if lacks.get("missing"):
            self.ai_result.add(w.label("This review is unfinished, because it was stopped. The answers that came are below. Still missing: %s. A new review of this version "
                                       "asks only those, if your experts, their prompts and the video are the same." % name(lacks["missing"]), tone="warn"))
        if lacks.get("closer"):
            self.ai_result.add(w.label("The review was stopped before the closer look that was asked for by: %s. Their unsure points are below as they were." % name(lacks["closer"]), tone="warn"))
        self.ai_result.add(self._experts(review.findings))
        if review.choices:
            self.ai_result.add(w.row(
                w.button("Send to Edit", "primary", on=lambda: self._send_to_edit(review), name="send_to_edit"),
                (w.label("Compare options and choose changes for a new version. Nothing is selected yet.",
                         tone="dim", size="small"), 1)))
        else:
            self.ai_result.add(w.label(review.note or "There are no supported fixes for this version.", tone="dim"))
        for decision in review.decisions:
            count = len(decision.rows)
            title = decision.title + (f"  ·  {count} findings" if count > 1 else "")
            head = w.row(w.Pill(decision.category), (w.label(title, h=3), 1))
            if decision.loudness:
                from .review_preview import compare
                head.layout().addWidget(w.button("Check loudness", on=lambda: compare(review, self.services, self),
                                                 name="check_loudness"))
            self.ai_result.add(w.col(head, w.label(decision.detail, size="small", tone="dim"), spacing=4))
        if any(row.get("group") == "yes" for row in review.findings):
            self._tick_boxes(review.choices)
        if n:
            details = w.col(spacing=8)
            labels = {"person": "For you to check", "yes": "Needs your answer", "limit": "Recording limitation",
                      "auto": "Manual edit needed", "disagree": "Reviewers disagree"}
            for i, row in enumerate(review.findings):
                kind = "Available in Edit" if i in review.choices else labels.get(row.get("group"), "Set aside")
                by = row.get("by")
                authors = ", ".join(reviewer_words(name) + (" (%s)" % used[name] if name in used else "") for name in map(str, by)) if isinstance(by, list) else ""
                details.layout().addWidget(w.label(f"{i+1}. {kind}" + (" · " + authors if authors else ""), h=3))
                details.layout().addWidget(w.label(str(row.get("what") or "No explanation provided."), size="small"))
            details.hide()
            show_text = "Show finding" if n == 1 else f"Show all {n} findings"
            toggle = w.button(show_text, name="review_details")
            toggle.setCheckable(True)
            toggle.toggled.connect(details.setVisible)
            toggle.toggled.connect(lambda open_: toggle.setText("Hide findings" if open_ else show_text))
            self.ai_result.add(w.row(toggle, "stretch"), details)

    def _experts(self, findings):
        """Who took part, always in sight. What each one wrote as its summary opens with a button."""
        rows = what_each_expert_said(self.project.path(self.round_rel), findings)
        box, says = w.col(spacing=4), []
        for reviewer, headline, summary, tone in rows:
            box.layout().addWidget(w.label("%s: %s" % (reviewer_words(reviewer).replace("-", " ").capitalize(), headline), size="small", tone="warn" if tone == "warn" else ""))
            if summary: says.append(w.label(summary, tone=tone, size="small")); says[-1].setVisible(tone == "warn"); box.layout().addWidget(says[-1])
        toggle = w.button("Show what each expert said", "quiet", name="experts_said"); toggle.setCheckable(True)
        def show(open_):
            for line in says: line.setVisible(open_ or line.property("tone") == "warn")
            toggle.setText("Hide what each expert said" if open_ else "Show what each expert said")
        toggle.toggled.connect(show)
        box.layout().addWidget(w.flow(toggle, w.button("Experts, models and prompts", "quiet", on=lambda: self.win.show_experts(), name="see_prompts")))
        return box

    def _send_to_edit(self, review):
        if self.services.job_busy() or self.win.job_room is not None:
            self.win.say("Wait for the current job to finish before choosing fixes.", "warn")
            return
        if self.project.data.get("kept_edit") != review.folder:
            self.refresh()
            return
        self.win.go("edit")
        self.win.rooms["edit"].show_review(review)

    def _tick_boxes(self, choices=()):
        """The fixes that change words and that Edit cannot make: a note of what the person agrees with. Written to
        decisions.json (CONTRACT_jobs.md section 6). The ones in `choices` are picked in Edit instead."""
        self.boxes, self.elsewhere = [], 0
        path = self.project.path(self.round_rel + "/findings.json") if self.round_rel else ""
        try:
            with open(path, "r", encoding="utf-8-sig") as f: rows = [(i, x) for i, x in enumerate(json.load(f).get("findings") or []) if x.get("group") == "yes"]
        except (OSError, ValueError, AttributeError):
            self.ai_result.add(w.label("The list of fixes is not on this computer, so there is nothing to tick yet.", tone="dim", size="small"))
            return
        items = [x for i, x in rows if i not in choices]
        self.elsewhere = len(rows) - len(items)
        if self.elsewhere:
            self.ai_result.add(w.label("%s would change your words. You can pick them in Edit: nothing changes until you do."
                                       % ("1 suggestion" if self.elsewhere == 1 else "%d suggestions" % self.elsewhere), size="small"))
            if not items: return
        if not items:
            self.ai_result.add(w.label("Nothing needs your yes.", tone="dim", size="small")); return
        self.ai_result.add(w.label("These would change your words. The Studio does not make these for you, and Send to Edit leaves them out. Tick the ones you agree with to keep a note.", h=3))
        old = {}
        try:
            with open(self.project.path(self.round_rel + "/decisions.json"), "r", encoding="utf-8-sig") as f:
                old = {d.get("key"): d.get("answer") for d in json.load(f).get("decisions") or []}
        except (OSError, ValueError, AttributeError): pass
        for item in items:
            words, _, caption = ask_sentence(item).partition(" to: ")        # a check box cannot wrap, and a caption is long
            box = QCheckBox(words + (" to:" if caption else "")); box.setAccessibleDescription(caption); box.setChecked(old.get(states.decision_key(item)) == "yes")
            self.boxes.append((box, item)); self.ai_result.add(box)
            if caption: self.ai_result.add(w.label(caption))
            if item.get("why"): self.ai_result.add(w.label(str(item["why"]), tone="dim", size="small"))
        self.saved_msg = w.label("", tone="ok", size="small")
        self.ai_result.add(w.row(w.button("Save my notes", on=self.save_answers, name="save_answers"), (self.saved_msg, 1)))

    def save_answers(self):
        decisions = [{"key": states.decision_key(item), "answer": "yes" if box.isChecked() else "no",
                      "ask": ask_sentence(item), "action": item.get("action")} for box, item in self.boxes]
        path = self.project.path(self.round_rel + "/decisions.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic.write_json(path, {"decided": time.strftime("%Y-%m-%d %H:%M"), "decisions": decisions}, keep_bak=False)
        # A round counts as answered only with every item answered. The ones for Edit are not answered here.
        if self.elsewhere: self.project.mark_reviewed("check_read")
        else: self.project.mark_reviewed("ai_review", self.round_rel)
        self.win.project_changed()
        yes = sum(1 for d in decisions if d["answer"] == "yes")
        self.saved_msg.setText("Saved: %d yes, %d no. Kept as notes with this review. The Studio cannot make these changes yet." % (yes, len(decisions) - yes))
        self._show_looked()
        return path

    def leaving_app(self):
        if self.view.running(): self.view.cancel()
