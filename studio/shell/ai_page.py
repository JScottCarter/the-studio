"""Your AI: use an AI app you already have, or none. SPDX-License-Identifier: GPL-3.0-or-later

DESIGN.md section d and amendment 1 of the contracts. First row: Claude Code CLI, Codex CLI, No AI, with the
same weight. No key and no password is typed for those. Under Advanced: an AI that runs on this computer, and
"Paste a key (pay as you go)" with the spending warning shown before a key can be saved.
The page never sees a key after the paste box hands it to keys.save: the box clears itself.
"""
import sys
from urllib.parse import urlsplit

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QLineEdit, QVBoxLayout, QWidget

from . import widgets as w
from .ask_panel import AskPanel

APP = {"claude_code": ("Claude Code CLI", "Anthropic", "Claude"), "codex": ("Codex CLI", "OpenAI", "ChatGPT")}   # app, maker, plan
RUNS_OUT = {
    "claude_code": "The AI review stops and the Studio says so. The Studio's own check still works. One exception: if you turned on usage "
                   "credits in your Claude account, Claude goes on with those, and the Studio cannot see it. You can turn them off under Usage in Claude's settings.",
    "codex": "The AI review stops and the Studio says so. The Studio's own check still works. Codex can spend ChatGPT credits you hold without "
             "asking, so the Studio checks what is left before every request. If you hold credits, it stops at 80% of a daily or shorter limit and 90% of a longer one.",
}
KEY_COMPANIES = [("anthropic", "Anthropic (Claude)"), ("openai_compat", "OpenAI"), ("gemini", "Google (Gemini)")]
SPENDING_WARNING = ("With a key, the AI company charges your card for every use, with no monthly ceiling unless you "
                    "set one on their site. A busy week can cost real money. Most people should use Claude Code CLI or "
                    "Codex CLI instead.")
WITH_AND_WITHOUT = [
    ("Write a script and add cues", "By hand", "By hand"),
    ("Prompter and recording",) + (("Yes, with ffmpeg",) if sys.platform == "darwin" else ("Yes",)) * 2,
    ("Picture check before recording", "Yes", "Yes"),
    ("Cut, captions, clean sound", "Yes", "Yes"),
    ("The Studio's own check", "Yes", "Yes"), ("Change cuts and captions by the words", "Yes", "Yes"),
    ("Pictures and music", "You choose", "It can suggest some"), ("A podcast from your recordings", "Yes", "Yes"),
    ("Reviewers who watch for you", "No", "Yes"),
    ("Title and description", "Not yet", "Not yet"),
]


def chip_words(providers):
    """(words, pill kind) for the AI chip at the top of the window."""
    cur = providers.current()
    if cur.id == "none": return "No AI", "plain"
    if cur.id in APP: return "Using %s" % APP[cur.id][0], "ok"
    if cur.id == "local": return "AI on this computer", "ok"
    return "Pay-as-you-go key", "ok"


def ai_name(providers):
    """Who a send goes to, for the question panel."""
    cur = providers.current()
    if cur.id in APP: return "%s on this computer" % APP[cur.id][0]
    return cur.name


def _is_local(url):
    try:
        parts = urlsplit(url)
        return (parts.scheme in ("http", "https") and parts.hostname in ("localhost", "127.0.0.1", "::1")
                and parts.username is None and parts.password is None and parts.port != 0
                and not parts.query and not parts.fragment)
    except ValueError:
        return False


def found_words(state):
    return {"ready": "Found.", "needs_sign_in": "Found, but not signed in.", "not_installed": "Not found.",
            "cannot_reach": "Found, but it cannot be reached right now."}.get(state, "Not found.")


class AiPage(QWidget):
    changed = Signal()             # another AI is in use now
    carry_on = Signal()            # the person is done here

    experts = Signal()             # to the experts and their models, in Settings

    def __init__(self, services, heading="Your AI", to_experts=False):
        super().__init__()
        self.to_experts = to_experts   # not in the first-time tour, which has no Settings to go to
        self.services, self.providers = services, services.providers
        self.setObjectName("page")
        self.picked = None
        body = w.page_column()
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.addWidget(w.scroll_page(body))
        self._checking = None
        services.provider_signals.checked.connect(self._checked)
        services.provider_signals.choices_changed.connect(self._choices_changed)
        self._using = False            # this page itself is changing the AI in use
        services.settings_signals.changed.connect(self._setting_changed)
        lay = body.layout()
        lay.addWidget(w.label(heading, h=1))
        lay.addWidget(w.label("The Studio makes videos without any AI. If you already use a supported command-line tool on this computer, "
                              "the Studio can ask it for help. No key. No bill from the Studio.", tone="dim"))
        first = [p for p in self.providers.choices() if getattr(p, "group", "") != "advanced"]
        self.first = w.ChoiceGroup([(p.id, self._title(p.id), "") for p in first], columns=3)
        self.first.changed.connect(self.pick)
        lay.addWidget(self.first)
        self.adv_btn = w.button("Advanced: other ways to connect", "quiet", on=self.toggle_advanced, name="advanced")
        lay.addWidget(w.row(self.adv_btn, "stretch"))
        self.advanced = w.ChoiceGroup([
            ("local", "An AI that runs on this computer", "Free and private. Slower. Needs a strong computer, and you set it up yourself."),
            ("key", "Paste a key (pay as you go)", "For people who already have a developer account. You are billed for every use.")], columns=2)
        self.advanced.buttons["key"].setEnabled(False)
        self.advanced.buttons["key"].set_text(sub="Unavailable until the Studio can verify the cost before each review.")
        self.advanced.changed.connect(self.pick)
        self.advanced.hide()
        lay.addWidget(self.advanced)
        # one exclusive pick across both rows
        for b in self.advanced.buttons.values(): self.advanced.group.removeButton(b); self.first.group.addButton(b)

        self.panel = w.Box("card")
        table = w.Box("card")
        table.add(w.label("What works with and without an AI", h=3))
        grid_w = QWidget(); grid = QGridLayout(grid_w); grid.setContentsMargins(0, 0, 0, 0); grid.setVerticalSpacing(6); grid.setHorizontalSpacing(12)
        for c, head in enumerate(("", "No AI", "With an AI")): grid.addWidget(w.label(head, h=3 if head else None, size="small"), 0, c)
        for r, cells in enumerate(WITH_AND_WITHOUT, 1):
            for c, text in enumerate(cells): grid.addWidget(w.label(text, size="small", tone=None if c == 0 else "dim"), r, c)
        grid.setColumnStretch(0, 5); grid.setColumnStretch(1, 3); grid.setColumnStretch(2, 4)
        table.add(grid_w)
        table.add(w.label('Every time something would be sent, the Studio stops and asks first, showing what leaves. There is no "always yes".', tone="dim", size="tiny"))
        table.lay.addStretch(1)
        lay.addWidget(w.SideBySide(self.panel, table))
        lay.addStretch(1)
        self.refresh()

    # ---------------------------------------------------------------- the choices
    def _title(self, pid):
        if pid in APP: return "Use %s on this computer" % APP[pid][0]
        return "No AI"

    def _sub(self, pid):
        if pid in APP: return "%s Uses your %s plan." % (found_words(next(c for c in self.providers.choices() if c.id == pid).state), APP[pid][2])
        return "Nothing is sent to an AI. Still makes a video."

    def current_choice(self):
        cur = self.providers.current().id
        if cur in APP or cur == "none": return cur
        return "local" if cur == "local" else "key"

    def _choices_changed(self):
        for pid, button in self.first.buttons.items():
            button.set_text(sub=self._sub(pid))
        if self.picked in APP and self._checking is None:
            self.pick(self.picked)

    def _setting_changed(self, path, _value):
        """Another AI was chosen elsewhere, as in the tour, which has a page of its own."""
        if path == "ai.provider" and not self._using: self.pick(self.current_choice())

    def refresh(self):
        """Called on entering: shows the AI in use. A page that is on screen keeps what the person is looking at."""
        for pid, b in self.first.buttons.items(): b.set_text(sub=self._sub(pid))
        self.pick(self.picked if self.picked and self.isVisible() else self.current_choice())

    def toggle_advanced(self, show=None):
        show = (not self.advanced.isVisible()) if show is None else show
        self.advanced.setVisible(show)

    def pick(self, choice):
        if choice == "key":
            choice = "none"
        self.picked = choice
        if choice in ("local", "key"): self.toggle_advanced(True)
        for v, b in list(self.first.buttons.items()) + list(self.advanced.buttons.items()): b.setChecked(v == choice)
        self.panel.clear()
        self.note = w.label("", size="small"); self.note.hide()
        {"none": self._none_panel, "local": self._local_panel, "key": self._key_panel}.get(choice, lambda: self._app_panel(choice))()
        self.panel.add(self.note)
        self.panel.lay.addStretch(1)

    def say(self, text, tone="ok"):
        self.note.setProperty("tone", tone); w.restyle(self.note)
        self.note.setText(text); self.note.show()

    def _use(self, provider_id, model=""):
        if not model:
            models = self.providers.models(provider_id)
            model = models[0].id if models else ""
        self._using = True
        try: self.providers.choose(provider_id, model)
        finally: self._using = False
        self.changed.emit()
        for pid, b in self.first.buttons.items(): b.set_text(sub=self._sub(pid))

    # ---------------------------------------------------------------- the panels
    def _none_panel(self):
        in_use = self.providers.current().id == "none"
        self.panel.add(w.label("No AI", h=3))
        if in_use: self.panel.add(w.row(w.Pill("In use now", "ok"), "stretch"))
        self.panel.add(w.label("Nothing is sent to an AI. A picture search sends only your search words and the Studio's web address, "
                               "after you say yes. You can still record, check your sound and picture, edit, caption, review and publish. "
                               "The list on this page shows what an AI would add.", tone="dim", size="small"))
        self.use_btn = w.button("Carry on without an AI", "primary", on=self._use_none, name="use")
        self.panel.add(w.row(self.use_btn, "stretch"))

    def _use_none(self):
        self._use("none")
        self.carry_on.emit()

    def _app_panel(self, pid):
        app, maker, plan = APP[pid]
        st = next(c for c in self.providers.choices() if c.id == pid)
        self.panel.add(w.label("Use %s on this computer" % app, h=3))
        if st.state == "ready":
            self.panel.add(w.row(w.Pill("Signed in" if st.signed_in else "Found. Try a test sentence to check sign-in.", "ok"), "stretch"))
        elif st.state == "cannot_reach":
            self.panel.add(w.row(w.Pill(st.sentence, "warn"), "stretch"))
        elif st.state == "needs_sign_in":
            self.panel.add(w.row(w.Pill("Found, but not signed in", "warn"), "stretch"))
            self.panel.add(w.label('Sign in with %s. Then come back and press "Look again". The Studio never sees your password.' % app, tone="dim", size="small"))
        else:
            self.panel.add(w.row(w.Pill("Not found on this computer", "warn"), "stretch"))
            self.panel.add(w.label('Install %s from %s and sign in to it there. Then come back and press "Look again". The Studio never sees your password.' % (app, maker), tone="dim", size="small"))
        box = w.Box("yesbox")
        grid_w = QWidget(); grid = QGridLayout(grid_w); grid.setContentsMargins(0, 0, 0, 0); grid.setVerticalSpacing(8); grid.setHorizontalSpacing(12)
        rows = [("How it connects", "Studio uses your existing %s sign-in. You do not need to enter a key or password here." % app),
                ("What it costs", "Nothing from the Studio. It counts toward your %s plan, the same as when you use the tool yourself." % plan),
                ("If your plan runs out", RUNS_OUT[pid]),
                ("What leaves this computer", "The written words of your video or script, measurements of it, and a few small still pictures. For music ideas, also the names of your tracks. Only when you press Yes, every time."),
                ("What never leaves", "The video, your voice, your other videos, your files.")]
        for r, (name, text) in enumerate(rows):
            grid.addWidget(w.label(name, tone="dim", size="small"), r, 0); grid.addWidget(w.label(text, size="small"), r, 1)
        grid.setColumnStretch(0, 38); grid.setColumnStretch(1, 62)
        box.add(grid_w)
        self.panel.add(box)
        self.try_box = AskPanel(); self.try_box.answered.connect(lambda _id, v, p=pid: self._tried(p, v))
        self.panel.add(self.try_box)
        if st.state == "ready":
            in_use = self.providers.current().id == pid
            self.use_btn = w.button("Use %s" % app, None if in_use else "primary", on=lambda: self._use_app(pid), name="use")
            if in_use: self.panel.add(w.banner("ok", w.label("Using %s. It is signed in on this computer. The Studio will still ask before every send." % app, size="small")))
            self.panel.add(w.flow(self.use_btn, w.button("Try it (one test sentence)", on=lambda: self._try(pid), name="try")))
            if in_use: self._add_to_experts()
        else:
            self.panel.add(w.row(w.button("Look again", "primary", on=self.providers.refresh, name="look_again"), "stretch"))

    def _use_app(self, pid):
        self._use(pid)
        self.pick(pid)

    def _try(self, pid):
        """"Check my AI" needs its own yes, like every send."""
        self.try_box.show_question("test", {"kind": "send", "title": "Ask %s one test sentence?" % APP[pid][0],
                                            "to": "%s on this computer" % APP[pid][0],
                                            "what": ['one sentence: "Reply with the word ready."'],
                                            "not_sent": ["your videos", "your words", "your files"], "most_tokens": None,
                                            "most_cost_usd": None, "cost_basis": next(c.cost_line for c in self.providers.choices() if c.id == pid)})

    def _tried(self, pid, value):
        if value != "yes":
            self.say("Nothing was sent.", "dim"); return
        self._checking = pid
        self.providers.check(pid, yes=True)

    def _checked(self, result):
        if result.provider != self._checking: return
        self._checking = None
        self.say(result.sentence, "ok" if result.ok else "bad")

    def _local_panel(self):
        self.panel.add(w.label("An AI that runs on this computer", h=3))
        self.panel.add(w.label("Nothing is sent to an AI company and it costs nothing. It is slower and its advice is plainer.", tone="dim", size="small"))
        self.panel.add(w.label("The Studio does not fetch one for you yet. If you already run one (for example with Ollama), give its address here.", tone="dim", size="small"))
        self.local_url = QLineEdit(self.services.settings.get("ai.base_url") if _is_local(self.services.settings.get("ai.base_url") or "") else "")
        self.local_url.setPlaceholderText("http://localhost:11434/v1"); self.local_url.setObjectName("local_url")
        self.local_model = QLineEdit(self.services.settings.get("ai.model") if self.providers.current().id == "local" else "")
        self.local_model.setPlaceholderText("The model's name, as your AI program shows it"); self.local_model.setObjectName("local_model")
        self.panel.add(w.label("Its address on this computer", tone="dim", size="small"), self.local_url,
                       w.label("Which model", tone="dim", size="small"), self.local_model)
        self.use_btn = w.button("Use it", "primary", on=self._use_local, name="use")
        self.panel.add(w.row(self.use_btn, "stretch"))
        if self.providers.current().id == "local": self._add_to_experts()

    def _add_to_experts(self):
        if self.to_experts:
            self.panel.add(w.row(w.button("Set the AI, model and prompt of each expert", "quiet", on=self.experts.emit, name="to_experts"), "stretch"))

    def _use_local(self):
        url = self.local_url.text().strip()
        if not _is_local(url):
            self.say("That is not an address on this computer. It should start with http://localhost or http://127.0.0.1.", "bad"); return
        if not self.local_model.text().strip():
            self.say("Enter the model name shown in your local AI program.", "bad"); return
        self.services.settings.set("ai.base_url", url)
        self._use("local", self.local_model.text().strip())
        self.say("Local AI selected. The connection has not been tested yet.", "ok")

    def _key_panel(self):
        self.panel.add(w.label("Paste a key (pay as you go)", h=3))
        self.panel.add(w.banner("warn", w.label("Read this first.", h=3), w.label(SPENDING_WARNING, size="small")))
        self.panel.add(w.label("A key is a long password an AI company gives to developers.", tone="dim", size="small"))
        self.company = QComboBox(); self.company.setObjectName("company")
        for pid, words in KEY_COMPANIES: self.company.addItem(words, pid)
        cur = self.providers.current().id
        if cur in dict(KEY_COMPANIES): self.company.setCurrentIndex(self.company.findData(cur))
        self.company.currentIndexChanged.connect(lambda _i: self._key_state())
        self.read_it = QCheckBox("I have read this. I know I am billed for every use."); self.read_it.setObjectName("read_it")
        self.read_it.toggled.connect(lambda _on: self._key_state())
        self.key_box = QLineEdit(); self.key_box.setEchoMode(QLineEdit.Password); self.key_box.setObjectName("key_box")
        self.key_box.setPlaceholderText("Paste your key here")
        self.key_box.textChanged.connect(lambda _t: self._key_state())
        self.save_key = w.button("Save this key", on=self._save_key, name="save_key")
        self.forget_key = w.button("Forget the saved key", "quiet", on=self._forget_key, name="forget_key")
        self.key_state = w.label("", tone="dim", size="small")
        self.use_btn = w.button("Use this key", "primary", on=self._use_key, name="use")
        self.panel.add(w.label("Which company", tone="dim", size="small"), self.company, self.read_it,
                       w.row((self.key_box, 1), self.save_key), self.key_state,
                       w.label("The key is kept in this computer's own password store, not in a file. Every send still asks first and shows its price.", tone="dim", size="tiny"),
                       w.row(self.use_btn, self.forget_key, "stretch"))
        self._key_state()

    def _key_state(self):
        pid = self.company.currentData()
        has = self.services.keys.has(pid)
        self.key_box.setEnabled(self.read_it.isChecked())
        self.save_key.setEnabled(self.read_it.isChecked() and bool(self.key_box.text().strip()))
        self.use_btn.setEnabled(has); self.forget_key.setVisible(has)
        self.key_state.setText("A key is saved for this company." if has else
                               ("Tick the box above before you paste a key." if not self.read_it.isChecked() else "No key is saved for this company yet."))

    def _save_key(self):
        pid = self.company.currentData()
        try: self.services.keys.save(pid, self.key_box.text())
        except Exception as e: self.say(str(e), "bad"); return
        self.key_box.clear()                       # the box hands the text straight on and clears itself
        self._key_state()
        self.say("The key is saved in this computer's password store.", "ok")

    def _forget_key(self):
        pid = self.company.currentData()
        self.services.keys.forget(pid)
        if self.providers.current().id == pid: self._use("none")
        self._key_state()
        self.say("The key is forgotten.", "dim")

    def _use_key(self):
        pid = self.company.currentData()
        if pid == "openai_compat": self.services.settings.set("ai.base_url", "")
        self._use(pid)
        self.say("Connected. Pay-as-you-go key. The Studio will still ask before every send, and shows its price.", "ok")
