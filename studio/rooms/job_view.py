"""One job on screen: working, asking, and how it ended. SPDX-License-Identifier: GPL-3.0-or-later

The one job pattern of the design (DESIGN.md section c), fed by the job signals of CONTRACT_jobs.md section 2:
    working   "Step 3 of 5: Framing the picture", a bar, about how long is left, the step list, Stop
    asking    the question panel, above everything
    failed    red, one sentence, Try again, what was kept
    stopped   grey, "Stopped. Nothing of yours was changed."
The finished (green) state is drawn by the room, because what comes next differs per room.
"""
from time import monotonic

from PySide6.QtCore import Signal, QTimer
from PySide6.QtWidgets import QProgressBar, QWidget, QVBoxLayout

from studio.shell import widgets as w
from studio.shell.ask_panel import AskPanel


class JobView(QWidget):
    ended = Signal(str, str, object)       # "done" | "failed" | "cancelled", the reason, the RESULT or None
    try_again = Signal()
    back = Signal()

    def __init__(self, title="Making your video", stop_note="", made="video"):
        """made: what the job makes, in one word, for the sentences about what is kept."""
        super().__init__()
        self.made = made
        stop_note = stop_note or "Stopping changes nothing of yours. Your last finished %s stays." % made
        self.job, self.steps, self.notes, self.artifacts = None, [], [], []
        self.status = "idle"
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.started_at, self.deadline = monotonic(), None
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(16)
        self.title = w.label(title, h=1); lay.addWidget(self.title)
        self.ask = AskPanel(); self.ask.answered.connect(self._answer); lay.addWidget(self.ask)

        # ---- working
        self.step_text = w.label("Getting ready", h=3)
        self.left_text = w.label("", tone="dim", size="small", wrap=False)
        self.bar = QProgressBar(); self.bar.setTextVisible(False); self.bar.setRange(0, 100)
        self.sub_text = w.label("", tone="dim", size="small")
        self.sub_bar = QProgressBar(); self.sub_bar.setTextVisible(False); self.sub_bar.setProperty("thin", "true"); self.sub_bar.setRange(0, 0)
        self.step_list = w.col(spacing=2)
        self.quiet = w.banner("warn", w.label("The work has gone quiet. It may still be busy. You can wait, or press Stop."))
        self.quiet.hide()
        self.note_list = w.col(spacing=2)
        self.stop = w.button("Stop", on=self.cancel, name="stop")
        self.work = w.card(
            w.row((self.step_text, 1), self.left_text), self.bar, self.sub_text, self.sub_bar, self.step_list, self.quiet,
            self.note_list,
            w.row((w.label("You can go to another room while it works.", tone="dim", size="small"), 1), self.stop),
            w.label(stop_note, tone="dim", size="tiny"))
        lay.addWidget(self.work)

        # ---- ended badly, or stopped
        self.end_title = w.label("", h=2)
        self.end_text = w.label("")
        self.kept_text = w.label("", tone="dim", size="small")
        self.retry = w.button("Try again", "primary", on=self.try_again.emit, name="try_again")
        self.details_btn = w.button("Show the details", on=self._toggle_details, name="details")
        self.back_btn = w.button("Back", on=self.back.emit, name="back")
        self.details = w.label("", tone="dim", size="small"); self.details.hide()
        self.end = w.banner("bad", self.end_title, self.end_text, self.kept_text,
                            w.row(self.retry, self.details_btn, self.back_btn, "stretch"), self.details)
        lay.addWidget(self.end)
        lay.addStretch(1)
        self.end.hide(); self.work.hide()

    # ---------------------------------------------------------------- a job starts
    def watch(self, job):
        self.job, self.steps, self.notes, self.artifacts = job, [], [], []
        self.status, self.stopping = "running", False
        self.started_at, self.deadline = monotonic(), None
        self.timer.start()
        self.step_text.setText("Getting ready"); self.left_text.setText(""); self.sub_text.setText("")
        self.bar.setRange(0, 0); self.sub_bar.setRange(0, 0)
        w.clear_layout(self.step_list.layout()); w.clear_layout(self.note_list.layout())
        self.quiet.hide(); self.end.hide(); self.details.hide(); self.ask.give_up()
        self.stop.setEnabled(True); self.stop.setText("Stop")
        self.title.show(); self.work.show()
        job.step.connect(self._step); job.sub.connect(self._sub); job.eta.connect(self._eta)
        job.note.connect(self._note); job.ask.connect(self._ask); job.artifact.connect(self._artifact)
        job.not_answering.connect(self._not_answering); job.finished.connect(self._finished)

    def running(self):
        return self.status == "running"

    def cancel(self):
        if self.job is not None and self.status == "running":
            self.ask.give_up()
            self.stopping = True; self.stop.setEnabled(False); self.stop.setText("Stopping...")
            self.job.cancel()

    # ---------------------------------------------------------------- lines from the job
    def _step(self, n, total, text):
        if self.steps and self.steps[-1][0] == n: self.steps[-1] = (n, text)
        else: self.steps.append((n, text))
        self.total = total
        self.step_text.setText("Step %d of %d: %s" % (n, total, text))
        self._eta(-1)
        self.sub_text.setText(""); self.sub_bar.setRange(0, 0)
        w.clear_layout(self.step_list.layout())
        for i, (num, words) in enumerate(self.steps):
            now = i == len(self.steps) - 1
            lab = w.label(("▸  " if now else "✓  ") + words)
            lab.setProperty("step", "now" if now else "done")
            self.step_list.layout().addWidget(lab)
        if total > n:
            more = w.label("·  %d more step%s after this" % (total - n, "" if total - n == 1 else "s"))
            more.setProperty("step", "todo"); self.step_list.layout().addWidget(more)

    def _sub(self, n, total, text):
        self.sub_text.setText(text)
        if total > 0: self.sub_bar.setRange(0, total); self.sub_bar.setValue(n)
        else: self.sub_bar.setRange(0, 0)                    # not known: the thin bar moves without a number

    def _eta(self, seconds):
        self.deadline = monotonic() + seconds if seconds > 0 else None
        self._tick()

    def _tick(self):
        now = monotonic()
        elapsed = max(0, int(now - self.started_at))
        left = round(self.deadline - now) if self.deadline else -1
        text = f"{elapsed // 60}:{elapsed % 60:02d} elapsed"
        if left > 0:
            text += f"  /  About {left // 60}:{left % 60:02d} left"
            self.bar.setRange(0, 1000)
            self.bar.setValue(min(990, round(1000 * elapsed / (elapsed + left))))
        else:
            self.bar.setRange(0, 0)
            text += "  /  Estimating time"
        self.left_text.setText(text)

    def _note(self, level, text):
        self.notes.append((level, text))
        lab = w.label(("Look at this: " if level == "warn" else "") + text, tone="warn" if level == "warn" else "dim", size="small")
        self.note_list.layout().addWidget(lab)

    def _artifact(self, role, path):
        self.artifacts.append((role, path))

    def _ask(self, ask_id, question):
        self.ask.show_question(ask_id, question)

    def _answer(self, ask_id, value):
        if self.job is not None: self.job.answer(ask_id, value)

    def _not_answering(self, quiet):
        self.quiet.setVisible(bool(quiet))

    def _finished(self, status, reason, result):
        self.timer.stop()
        self.status = status
        self.ask.give_up()
        self.work.hide()
        if status == "done":
            self.bar.setRange(0, 1000)
            self.bar.setValue(1000)
        elif status == "cancelled":
            self.end.set_style("banner", "plain")
            self.end_title.setText("Stopped. Nothing of yours was changed.")
            self.end_text.setText("The half-made version is set aside. Your last finished %s stays." % self.made)
            self.kept_text.setText("")
            self.details_btn.hide(); self.details.hide(); self.end.show()
        else:
            self.end.set_style("banner", "bad")
            self.end_title.setText("That did not work.")
            sentence = (reason or "The job could not finish").strip()
            self.end_text.setText(sentence[0].upper() + sentence[1:] + ("" if sentence.endswith(".") else "."))
            self.kept_text.setText("What was kept: your recording, your settings and your last finished %s. Nothing of yours was changed." % self.made)
            lines = ["What happened, in order:"] + ["  " + t for _, t in self.steps] + ["  " + t for _, t in self.notes]
            logs = [p for r, p in self.artifacts if r == "log"]
            if logs: lines.append("The full record is kept in: " + logs[-1])
            self.details.setText("\n".join(lines))
            self.details_btn.show(); self.details_btn.setText("Show the details"); self.details.hide(); self.end.show()
        self.ended.emit(status, reason, result)

    def _toggle_details(self):
        self.details.setVisible(not self.details.isVisible())
        self.details_btn.setText("Hide the details" if self.details.isVisible() else "Show the details")

    def warnings(self):
        return [t for level, t in self.notes if level == "warn"]

    def reset(self):
        self.timer.stop()
        self.status = "idle"
        self.work.hide(); self.end.hide(); self.ask.give_up()
