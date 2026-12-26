"""The question panel: a job asks, the person answers. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_jobs.md section 4 and CONTRACT_settings_providers.md section 6. The important one is `send`: who it
goes to, exactly what leaves this computer, what stays, the most it can be, what it costs, and yes or no.
Nothing is sent without a yes. No answer is no. There is no "always yes".
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QWidget

from . import widgets as w


def join(items):
    items = [str(i) for i in items or [] if str(i).strip()]
    if not items: return "Nothing."
    text = "; ".join(items)
    return text[0].upper() + text[1:] + "."


def cost_words(question):
    """Amendment 6: on a plan there is no price to show; `cost_basis` carries the plain line. With a key the
    figure comes first."""
    cost, basis = question.get("most_cost_usd"), (question.get("cost_basis") or "").strip()
    basis = (basis[0].upper() + basis[1:]) if basis else ""
    if basis and basis[-1] not in ".!?": basis += "."
    if cost is None: return basis or "The price is not known."
    if cost == 0: return basis or "Nothing."
    amount = "%d cents" % max(1, round(cost * 100)) if cost < 1 else "$%.2f" % cost
    return ("You pay for this one: at most about %s. %s" % (amount, basis)).strip()


def size_words(question):
    size = (question.get("size") or "").strip()
    if size: return size[0].upper() + size[1:] + ("" if size.endswith(".") else ".")
    n = question.get("most_tokens")
    if not n: return ""
    return "At most about {:,} word pieces. That is how an AI counts its work.".format(int(n))


class AskPanel(w.Box):
    """Shows one question and gives back one answer. `answered` carries (ask id, value)."""
    answered = Signal(str, str)

    def __init__(self):
        super().__init__("yesbox")
        self.ask_id, self.question = None, None
        self.buttons = {}
        self.hide()

    def is_open(self):
        return self.ask_id is not None

    def show_question(self, ask_id, question):
        self.clear()
        self.ask_id, self.question, self.buttons = ask_id, dict(question or {}), {}
        kind = self.question.get("kind")
        if kind == "send": self._send()
        elif kind == "choose": self._choose()
        else: self._confirm()
        self.show()

    def _table(self, rows):
        grid_w = QWidget(); grid = QGridLayout(grid_w)
        grid.setContentsMargins(0, 4, 0, 4); grid.setHorizontalSpacing(16); grid.setVerticalSpacing(8)
        self.rows = {}
        for i, (name, text) in enumerate(rows):
            grid.addWidget(w.rule(), 2 * i, 0, 1, 2)
            left, right = w.label(name, tone="dim"), w.label(text)
            grid.addWidget(left, 2 * i + 1, 0); grid.addWidget(right, 2 * i + 1, 1)
            self.rows[name] = text
        grid.setColumnStretch(0, 38); grid.setColumnStretch(1, 62)
        return grid_w

    def _send(self):
        q = self.question
        if q.get("search"): return self._search()
        self.add(w.label(q.get("title") or "Send this to your AI?", h=3))
        rows = [("Who it goes to", q.get("to") or "Your AI"),
                *([("Which model", q["models"])] if q.get("models") else []),
                ("What leaves this computer", join(q.get("what")))]
        if q.get("also"): rows.append(("It also goes to", join(q.get("also"))))
        rows.append(("What stays here", join(q.get("not_sent") or ["the video", "the sound"])))
        if size_words(q): rows.append(("How much is sent", size_words(q)))
        rows.append(("What it costs", cost_words(q)))
        self.add(self._table(rows))
        self.add(w.label("Nothing has been sent. Nothing is sent unless you press Yes. The Studio asks every time.", tone="dim", size="small"))
        self._buttons([("no", "Don't send", None), ("yes", "Yes, send it", "primary")])

    def _search(self):
        """A search of picture libraries: no AI, so no size and no price. Every search has a line of its own, outside the
        table: a tall text inside it was cut off, and nobody can say yes to words that cannot be seen."""
        q = self.question
        self.add(w.label(q.get("title") or "Search for pictures?", h=3))
        self.add(w.label("These search words leave this computer, with the web address of the Studio project, and nothing else:"))
        self.add(w.col(*[w.label(str(x)) for x in q.get("what") or []], spacing=4))
        self.add(self._table([("Where the words go", q.get("to") or "Picture libraries"),
                              ("What stays here", join(q.get("not_sent") or ["the video", "the sound", "the captions"]))]))
        self.add(w.label("Nothing has been searched. Small previews of what is found are fetched from the same libraries. "
                         "The Studio asks every time.", tone="dim", size="small"))
        self._buttons([("no", "Don't search", None), ("yes", "Yes, search", "primary")])

    def _confirm(self):
        q = self.question
        self.add(w.label(q.get("title") or "A question", h=3))
        if q.get("text"): self.add(w.label(q["text"]))
        self._buttons([("no", "No", None), ("yes", "Yes", "primary")])

    def _choose(self):
        q = self.question
        self.add(w.label(q.get("title") or "Pick one", h=3))
        if q.get("text"): self.add(w.label(q["text"]))
        self._buttons([(str(o.get("id")), str(o.get("label") or o.get("id")), None) for o in q.get("options") or []])

    def _buttons(self, items):
        made = []
        for value, text, kind in items:
            b = w.button(text, kind, on=lambda v=value: self.give(v))
            self.buttons[value] = b; made.append(b)
        self.add(w.row("stretch", *made))

    def give(self, value):
        """An answer was pressed. The panel closes; the room passes the answer to the job."""
        if self.ask_id is None: return
        ask_id, self.ask_id = self.ask_id, None
        self.hide()
        self.answered.emit(ask_id, str(value))

    def give_up(self):
        """Leaving without an answer is a no (or, for a pick, nothing)."""
        if self.ask_id is not None and (self.question or {}).get("kind") in ("send", "confirm"): self.give("no")
        self.ask_id = None
        self.hide()
