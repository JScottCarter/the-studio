"""Each reviewer can have its own model: the pick, the send, the question and the result.
SPDX-License-Identifier: GPL-3.0-or-later

Every server here is a stand-in on this computer. No AI is reached."""
import json
import os
from pathlib import Path
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication

from studio.core.fakes.fake_providers import FakeProviders
from studio.jobs import runner
from studio.jobs.adapters import base, make, replay
from studio.jobs.host import Host
from studio.providers import api, cost
from studio.providers.tests.standin import Standin
from studio.settings.keys import Keys, MemoryBackend
from studio.settings.store import Settings

app = QApplication.instance() or QApplication([])
ENGINES = str(Path(__file__).resolve().parents[1] / "engines" / "takeeditor")


def _until(ready, seconds=5.0):
    end = time.time() + seconds
    while not ready() and time.time() < end:
        app.processEvents(); time.sleep(0.005)
    assert ready(), "timed out"


def _providers(**settings):
    return api.Providers(settings, Keys(MemoryBackend()))


@pytest.mark.parametrize("make_set", [lambda s: _providers(**s), FakeProviders])
def test_a_pick_belongs_to_one_reviewer_and_one_ai(make_set):
    p = make_set({"ai.provider": "claude_code", "ai.model": "sonnet"})
    assert p.reviewer_models() == {}
    p.choose_reviewer_model("colorist", "opus"); p.choose_reviewer_model("qa", "haiku")
    assert p.reviewer_models() == {"colorist": "opus", "qa": "haiku"}
    p.choose("codex", "default")
    assert p.reviewer_models() == {}                              # a Claude name never reaches Codex
    p.choose_reviewer_model("colorist", "gpt-6-luna")
    p.choose("claude_code", "sonnet")
    assert p.reviewer_models() == {"colorist": "opus", "qa": "haiku"}      # and comes back with Claude
    p.choose_reviewer_model("colorist"); p.choose_reviewer_model("qa"); p.choose_reviewer_model("qa")
    assert p.reviewer_models() == {} and p.settings.get("ai.reviewer_models") == {"codex": {"colorist": "gpt-6-luna"}}


def test_the_store_keeps_good_picks_and_refuses_bad_ones(tmp_path):
    file = str(tmp_path / "settings.json")
    good = {"local": {"qa": "hf.co/some-one/a.model:Q4_K_M"}, "claude_code": {"colorist": "sonnet[1m]"}}
    s = Settings(file); s.set("ai.reviewer_models", good)
    assert Settings(file).get("ai.reviewer_models") == good
    for bad in ({"skynet": {}}, {"codex": {"gaffer": "x"}}, {"codex": {"qa": "--full-auto"}}, {"codex": {"qa": "a b"}},
                {"codex": {"qa": ""}}, {"codex": {"qa": "a&b"}}, {"codex": {"qa": None}}, {"codex": "x"}, None, []):
        with pytest.raises(ValueError): s.set("ai.reviewer_models", bad)
    assert s.get("ai.reviewer_models") == good


def test_the_models_on_this_computer_are_listed_without_being_typed():
    with Standin() as srv:
        p = _providers()
        p.settings.set("ai.base_url", srv.url + "/v1"); p.choose("local", "llava:13b")
        _until(lambda: len(p.models()) > 1)
        assert [m.id for m in p.models()] == ["llava:13b", "stand-in-model"]
        assert not srv.posts()                                    # asking for the list sends nothing
        p.settings.set("ai.base_url", "http://127.0.0.1:9/v1")    # another program: the old list is not shown for it
        assert [m.id for m in p.models()] == ["llava:13b"]


def test_the_question_names_the_models_and_only_the_reviewers_that_run():
    p = FakeProviders({"ai.provider": "claude_code", "ai.model": "sonnet"})
    p.choose_reviewer_model("colorist", "opus")
    names = runner.reviewer_names(p, "sonnet", ["copy-editor", "colorist"], "pictures", p.reviewer_picks())
    assert names == {"copy-editor": "Sonnet", "colorist": "Opus"}
    assert base.send_question({"reviewer_models": names}, [], 1)["models"] == "Sonnet: copy-editor. Opus: colorist."
    text = runner.reviewer_names(p, "sonnet", None, "text", p.reviewer_picks())
    assert set(text) == {"showrunner", "copy-editor", "mastering-engineer"} and base.models_words(text) == "Sonnet"
    assert "models" not in base.send_question({}, [], 1)


def test_the_picture_reviewers_match_the_engines_own_list():
    line = next(l for l in open(os.path.join(ENGINES, "review_run.py"), encoding="utf-8") if l.startswith("TIERS = "))
    tiers = eval(line.split("=", 1)[1])
    assert tuple(r for r, t in tiers.items() if t == "pictures") == runner.PICTURE_REVIEWERS
    assert set(tiers) == set(api.REVIEWERS)


def test_a_reviewer_that_fails_is_noted_with_its_model_and_the_reason():
    line = "REVIEW colorist        FAILED: the service answered 502: there is no model named opsu  3s, ? tokens in, ? out"
    assert base.no_answer("colorist", line, {"colorist": "opsu"}) == \
        "the colorist gave no usable answer with opsu: there is no model named opsu"
    assert base.no_answer("qa", "REVIEW qa FAILED", None) == "the final checker gave no usable answer"


def test_a_review_with_no_answer_says_the_reason_they_share():
    job = dict(kind="review", project="/p", params={"edit": "edit"}, tools={"python": sys.executable, "engines": ENGINES},
               ai=dict(provider="codex", relay_url="http://127.0.0.1:1", model="default"))
    first = (["REVIEW will send to x: 2 reviewer(s), text only, about 5 words (counts that as about 9 tokens).", ("REVIEW nothing sent", "err")], 1)
    none = ("REVIEW no reviewer gave a usable answer (qa, colorist), so there is no review.", "err")
    said = "No reviewer gave a usable answer, so there is no review. Nothing in the edit was changed."
    fail = "REVIEW %-15s FAILED: the service answered 502: %s  3s, ? tokens in, ? out"
    for second, tail in (("The plan is used up.", " The reason: The plan is used up."), ("Another fault.", "")):
        out = replay.run(job, [first, ([fail % ("qa", "The plan is used up."), fail % ("colorist", second), none], 1)], answers=["yes"])
        assert said + tail in repr(out)
        assert tail or "The reason" not in repr(out)
    out = replay.run(job, [(["REVIEW already answered, not sent again: qa, colorist", none], 1)])      # it ends before the question
    assert said in repr(out)


def test_a_second_look_that_was_refused_is_said():
    job = dict(kind="review", project="/p", params={"edit": "edit"}, tools={"python": sys.executable, "engines": ENGINES},
               ai=dict(provider="codex", relay_url="http://127.0.0.1:1", model="default"))
    first = (["REVIEW will send to x: 1 reviewer(s), text only, about 5 words (counts that as about 9 tokens).", ("REVIEW nothing sent", "err")], 1)
    second = (["REVIEW colorist (full frames) FAILED: the service answered 502: The plan is used up.  3s, ? tokens in, ? out"], 1)
    assert "the colorist did not get its second look at full-size frames: The plan is used up." in repr(replay.run(job, [first, second], answers=["yes"]))


def _packet(project):
    rnd = project / "edit" / "review" / "round_1"
    (rnd / "briefs").mkdir(parents=True); (rnd / "evidence").mkdir()
    (project / "edit" / "sample_16x9.mp4").touch()
    (rnd / "facts.json").write_text('{"video": "sample_16x9.mp4", "length_seconds": 10}')
    (rnd / "transcript.txt").write_text("A test.")
    (rnd / "findings_schema.json").write_text('{"actions": {}}')
    for who in ("copy-editor", "colorist"):
        (rnd / "briefs" / (who + ".md")).write_text("Check it."); (rnd / ("PASTE_%s.md" % who)).write_text("Check it.")
    return rnd


def test_a_real_review_sends_each_reviewer_to_its_own_model(tmp_path):
    """The real host, engine and relay. Only the AI is a stand-in."""
    rnd = _packet(tmp_path)
    with Standin(reply='{"findings": []}') as srv:
        p = _providers(**{"ai.provider": "local", "ai.base_url": srv.url + "/v1", "ai.model": "small"})
        p.choose_reviewer_model("colorist", "big")
        opened = p.open_job("job1", project=str(tmp_path))
        p.choose_reviewer_model("copy-editor", "changed-after-the-job-opened")
        spec = dict(kind="review", id="job1", project=str(tmp_path), params={"edit": "edit"},
                    tools={"python": sys.executable, "engines": ENGINES},
                    ai=dict(provider="local", model=opened.model, relay_token=opened.relay_token,
                            relay_url=opened.relay_url.removesuffix("/v1"), reviewers=["copy-editor", "colorist"],
                            reviewer_models={"copy-editor": "small", "colorist": "big"}))
        host = Host(spec, str(tmp_path), out=open(tmp_path / "out.txt", "wb"))
        asked = []
        host.ask = lambda q: (asked.append(q), p.allow("job1"), "yes")[-1]
        try: make(spec, host).run()
        finally: p.close_job("job1")
        assert host.final == "DONE", (tmp_path / "engine.log").read_text(encoding="utf-8")
        assert asked[0]["models"] == "small: copy-editor. big: colorist."
        assert sorted(r["body"]["model"] for r in srv.posts()) == ["big", "small"]
    uses = {u["purpose"]: u["model"] for u in cost.read_use(str(tmp_path))["uses"]}
    assert uses == {"review:copy-editor": "small", "review:colorist": "big"}
    assert json.loads((rnd / "models.json").read_text()) == {"copy-editor": "small", "colorist": "big"}


def test_a_second_try_of_a_round_keeps_the_model_an_earlier_answer_had(tmp_path):
    rnd = tmp_path / "edit" / "review" / "round_1"; rnd.mkdir(parents=True)
    (rnd / "models.json").write_text('{"copy-editor": "Haiku"}')
    first = (["REVIEW will send to x: 1 reviewer(s), text only, about 5 words (counts that as about 9 tokens).",
              ("REVIEW nothing sent", "err")], 1)
    second = (["REVIEW already answered, not sent again: copy-editor", "REVIEW colorist        ok  1s, 5 tokens in, 5 out",
               "REVIEW wrote " + str(rnd / "REVIEW.md")], 0)
    job = dict(kind="review", project=str(tmp_path), params={"edit": "edit"}, tools={"python": sys.executable, "engines": ENGINES},
               ai=dict(provider="claude_code", relay_url="http://127.0.0.1:1", model="sonnet",
                       reviewer_models={"copy-editor": "Sonnet", "colorist": "Opus"}))
    replay.run(job, [first, second], answers=["yes"])
    assert json.loads((rnd / "models.json").read_text()) == {"copy-editor": "Haiku", "colorist": "Opus"}


# ---- the page
def _page(**settings):
    from studio.shell import services
    from studio.shell.settings_page import SettingsPage
    svc = services.default(speed=0)
    codex = svc.providers.provider("codex"); codex.installed = codex.signed_in = True
    for path, value in settings.items(): svc.settings.set(path.replace("__", "."), value)
    return svc, SettingsPage(svc)


def test_the_settings_page_picks_a_model_for_one_reviewer():
    svc, page = _page(ai__provider="claude_code", ai__model="sonnet")
    box = page.reviewer_model_boxes["colorist"]
    assert [box.itemText(i) for i in range(box.count())] == ["Usual (Sonnet)", "", "Claude Code: Sonnet", "Claude Code: Opus", "Claude Code: Haiku", "", "Codex: Codex default", "Codex: GPT-6.3 Astra",
                                                                 "Codex: GPT-6.2 Sol", "Codex: GPT-6.1 Terra", "Codex: GPT-6 Luna"]
    assert box.isEnabled() and not box.isEditable()
    box.setCurrentIndex(3); box.activated.emit(3)
    assert svc.providers.reviewer_models() == {"colorist": "opus"} and box.currentText() == "Claude Code: Opus"
    svc.settings.set("ai.model", "haiku")
    assert box.currentText() == "Claude Code: Opus" and page.reviewer_model_boxes["qa"].currentText() == "Usual (Haiku)"
    page.reviewer_boxes["colorist"].setChecked(False)
    assert not box.isEnabled() and svc.providers.reviewer_models() == {"colorist": "opus"}     # off, and remembered
    page.reviewer_boxes["colorist"].setChecked(True)
    box.setCurrentIndex(0); box.activated.emit(0)
    assert svc.providers.reviewer_models() == {}


def test_typing_usual_goes_back_to_the_usual_model():
    svc, page = _page(ai__provider="codex", ai__model="default")
    p = svc.providers
    box = page.reviewer_model_boxes["colorist"]
    first = box.itemText(0)
    for typed in ("Usual", "usual", " USUAL ", first.lower()):
        p.choose_reviewer_model("colorist", "gpt-6-luna")
        page._refresh_reviewer_models()
        box.setEditText(typed); box.lineEdit().editingFinished.emit()
        assert p.reviewer_models() == {} and box.currentText() == first, typed


def test_a_models_name_can_be_typed_for_codex_and_a_bad_one_is_explained():
    svc, page = _page()
    assert not page.reviewer_model_boxes["qa"].isEnabled()                 # No AI
    svc, page = _page(ai__provider="codex", ai__model="default")
    box = page.reviewer_model_boxes["qa"]
    assert box.isEditable()
    box.lineEdit().setText("gpt-6.3-astra"); box.lineEdit().editingFinished.emit()
    assert svc.providers.reviewer_models() == {"qa": "gpt-6.3-astra"} and box.currentText() == "Codex: GPT-6.3 Astra"
    svc.providers.choose_reviewer_model = lambda *_: (_ for _ in ()).throw(ValueError("That is not a model's name."))
    box.lineEdit().setText("two words"); box.lineEdit().editingFinished.emit()
    assert "not a model's name" in page.model_note.text() and box.currentText() == "Codex: GPT-6.3 Astra"


def test_one_review_can_use_claude_code_and_codex():
    svc, page = _page(ai__provider="claude_code", ai__model="sonnet")
    p, box = svc.providers, page.reviewer_model_boxes["colorist"]
    i = box.findData("codex:gpt-6.3-astra"); box.setCurrentIndex(i); box.activated.emit(i)
    assert p.reviewer_picks() == {"colorist": ("codex", "gpt-6.3-astra")} and "both" in page.model_note.text()
    p.choose("codex", "default")
    assert p.reviewer_picks() == {"colorist": ("codex", "gpt-6.3-astra")}      # the pick stays, whichever AI is in use
    p.choose("none"); assert p.reviewer_picks() == {} and not box.isEnabled()
    p.choose("claude_code", "sonnet")
    p.provider("codex").forced = "not_installed"; page.refresh()
    assert box.currentText() == "Codex: gpt-6.3-astra" and "Codex is not ready" in page.model_note.text()
    box.setCurrentIndex(0); box.activated.emit(0)
    assert p.reviewer_picks() == {} and svc.settings.get("ai.reviewer_ai") == {} == svc.settings.get("ai.reviewer_models")
    p.choose("codex", "default"); assert p.reviewer_picks() == {}              # and no old pick comes back


@pytest.mark.parametrize("make_p", [lambda: _providers(), FakeProviders])
def test_an_expert_can_only_be_tied_to_claude_code_or_codex(make_p):
    p = make_p(); p.choose("claude_code", "sonnet")
    if not isinstance(p, FakeProviders):
        with pytest.raises(ValueError): p.choose_reviewer_model("qa", "sonnet", "anthropic")          # billed by use
    p.choose_reviewer_model("qa", "opus"); p.choose_reviewer_model("qa", "gpt-6-luna", "codex")
    assert p.reviewer_picks() == {"qa": ("codex", "gpt-6-luna")} and "claude_code" not in p.settings.get("ai.reviewer_models")


def _two_programs(tmp_path, codex_mode="ok"):
    from studio.providers import kinds
    program = str(Path(kinds.__file__).parent / "tests" / "fake_program.py")
    p, records = _providers(**{"ai.provider": "claude_code", "ai.model": "sonnet"}), {}
    for pid, cls, name in (("claude_code", kinds.ClaudeCode, "claude"), ("codex", kinds.Codex, "codex")):
        records[pid] = tmp_path / (name + ".json")
        p._all[pid] = cls(p, command=[sys.executable, program, str(records[pid]), name, codex_mode if name == "codex" else "ok"])
        p._known[pid] = True, True
    return p, records


def _ask(job, who):
    import urllib.error
    import urllib.request
    body = json.dumps({"model": job.model, "messages": [{"role": "user", "content": "The captions."}]}).encode()
    req = urllib.request.Request(job.relay_url + "/chat/completions", body, {"Authorization": "Bearer " + job.relay_token, "X-Studio-Purpose": "review:" + who})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=60) as r: return r.status
    except urllib.error.HTTPError as e: return e.code


def test_the_relay_sends_each_expert_to_its_own_ai(tmp_path):
    p, records = _two_programs(tmp_path)
    p.choose_reviewer_model("colorist", "gpt-6.3-astra", "codex")
    job = p.open_job("j", project=str(tmp_path))
    try:
        assert _ask(job, "colorist") == 401 and not records["codex"].exists()          # no yes yet
        p.allow("j")
        p.choose_reviewer_model("copy-editor", "gpt-6.3-astra", "codex")               # too late for this job
        assert _ask(job, "copy-editor") == 200 and records["claude_code"].exists() and not records["codex"].exists()
        assert _ask(job, "colorist") == 200 and "gpt-6.3-astra" in json.loads(records["codex"].read_text())["args"]
    finally: p.close_job("j")
    uses = {u["purpose"]: (u["provider"], u["model"]) for u in cost.read_use(str(tmp_path))["uses"]}
    assert uses == {"review:copy-editor": ("claude_code", "sonnet"), "review:colorist": ("codex", "gpt-6.3-astra")}


def test_codex_is_not_asked_past_its_allowance_when_another_ai_is_in_use(tmp_path):
    left = tmp_path / "left.json"
    left.write_text(json.dumps({"rateLimits": {"primary": {"usedPercent": 97, "windowDurationMins": 300}, "credits": {"hasCredits": True, "unlimited": False}}}))
    p, records = _two_programs(tmp_path, "allowance=%s" % left)
    p.choose_reviewer_model("colorist", "gpt-6.3-astra", "codex")
    job = p.open_job("j"); p.allow("j")
    try: assert _ask(job, "colorist") == 502 and not records["codex"].exists() and _ask(job, "qa") == 200
    finally: p.close_job("j")


def test_the_codex_on_this_computer_says_which_models_it_has(tmp_path):
    p, records = _two_programs(tmp_path)
    p.refresh(); _until(p.codex_said, 20)
    assert [(m.id, m.label) for m in p.models("codex")] == [("default", "Codex default (GPT-6.3-Astra)"), ("gpt-6.3-astra", "GPT-6.3-Astra"), ("gpt-6.2-sol", "GPT-6.2-Sol")]
    assert not any(r.exists() for r in records.values())                               # nothing was sent
    (tmp_path / "old.json").write_text('"old program"')
    p, _ = _two_programs(tmp_path, "allowance=%s" % (tmp_path / "old.json"))
    assert p.get("codex").ask_names() == () and "gpt-6.3-astra" in [m.id for m in p.models("codex")]


def test_the_job_names_every_ai_it_asks_and_refuses_one_that_is_not_ready(tmp_path, monkeypatch):
    from studio.settings import api as settings_api
    p, _ = _two_programs(tmp_path)
    for name in ("current", "choices", "models", "reviewer_picks", "open_job"): monkeypatch.setattr(api, name, getattr(p, name))
    monkeypatch.setattr(settings_api, "get", p.settings.get)
    p.settings.set("ai.reviewers", ["copy-editor", "colorist"])
    p.choose_reviewer_model("qa", "gpt-6.3-astra", "codex")                            # not asked, so Codex gets nothing
    ai = runner.default_ai("a", "review"); p.close_job("a")
    assert ai["name"] == "Claude Code CLI" and ai["reviewer_models"] == {"copy-editor": "Sonnet", "colorist": "Sonnet"}
    p.choose_reviewer_model("colorist", "gpt-6.3-astra", "codex")
    ai = runner.default_ai("b", "review"); p.close_job("b")
    q = base.send_question(ai, [], 1)
    assert q["to"] == "Claude Code CLI and Codex CLI" and q["models"] == "Claude Code, Sonnet: copy-editor. Codex, GPT-6.3 Astra: colorist."
    ai = runner.default_ai("c", "broll_find"); p.close_job("c")
    assert ai["name"] == "Claude Code CLI"                                             # only a review has experts
    p._known["codex"] = False, None
    with pytest.raises(ValueError, match="Codex CLI is picked for: colorist"): runner.default_ai("d", "review")
    p.choose_reviewer_model("copy-editor", "gpt-6.3-astra", "codex")
    p._known["codex"], p._known["claude_code"] = (True, True), (False, None)
    ai = runner.default_ai("e", "review"); p.close_job("e")
    assert ai["name"] == "Codex CLI"                                                   # the AI in use gets nothing, so it need not be ready


def test_review_and_your_ai_lead_to_the_experts_in_settings():
    """The owner could not find the model picks (Dec 26, 2026): nothing but Settings named them, and the lists had no arrow."""
    import os
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QPushButton
    from studio.shell import services, theme
    from studio.shell.window import MainWindow
    svc = services.default(speed=0)
    svc.settings.set("ai.provider", "claude_code"); svc.settings.set("first_run_done", True)
    win = MainWindow(svc); win.resize(1200, 700); win.show()
    try:
        page = win.settings_view
        for start in (lambda: win.rooms["review"].experts, lambda: win.ai_view.findChild(QPushButton, "to_experts")):
            win.go("ai"); start().click()
            for _ in range(5): QApplication.processEvents()              # a page shown for the first time settles in steps
            y = page.experts_title.mapTo(page.area.viewport(), QPoint(0, 0)).y()
            assert win.view == "settings" and 0 <= y < 120, y
        assert os.path.isfile(theme.ARROW) and theme.ARROW in theme.qss("dark") and "@" not in theme.qss("light").replace(theme.ARROW, "")
    finally: win.close()


@pytest.mark.parametrize("make_p", [lambda: _providers(), FakeProviders])
def test_no_typed_name_reaches_a_claude_model_that_may_be_billed(make_p):
    p = make_p(); p.choose("codex", "default")
    for name in ("fable", "claude-fable-5-2", "opus[1m]", "best"):
        with pytest.raises(ValueError, match="from the list"): p.choose_reviewer_model("qa", name, "claude_code")
    assert p.reviewer_picks() == {}


def test_a_claude_model_written_into_the_settings_file_is_not_sent(tmp_path):
    p, records = _two_programs(tmp_path)
    p.settings.set("ai.reviewer_ai", {"qa": "claude_code"}); p.settings.set("ai.reviewer_models", {"claude_code": {"qa": "fable"}})
    job = p.open_job("j"); p.allow("j")
    try: assert _ask(job, "qa") == 502 and not records["claude_code"].exists()
    finally: p.close_job("j")


def test_a_typed_name_can_be_cleared_and_a_paid_ai_is_not_called_this_computer():
    svc, page = _page(ai__provider="codex", ai__model="default")
    p, box = svc.providers, page.reviewer_model_boxes["qa"]
    p.choose_reviewer_model("qa", "gpt-6-luna", "codex"); page.refresh()
    if not box.isEditable(): box.setEditable(True)
    box.setEditText(""); page._reviewer_model("qa")
    assert p.reviewer_picks() == {}
    p.choose("anthropic"); page.refresh()
    names = [box.itemText(i) for i in range(box.count())]
    assert not any(n.startswith("This computer") for n in names) and len(names) > 2


def test_a_review_that_goes_on_names_only_the_ai_that_still_gets_something():
    from studio.jobs.adapters.review import Review
    r = Review.__new__(Review)
    r.ai = {"name": "Claude Code CLI and Codex CLI", "cost_basis": "a b", "reviewer_models": {"qa": "Claude Code, Sonnet", "colorist": "Codex, GPT-6.3 Astra"},
            "asks": {"qa": {"name": "Claude Code CLI", "cost_basis": "a"}, "colorist": {"name": "Codex CLI", "cost_basis": "b"}}}
    r.figures, r.project, r.params, r.own, r.before = {"tokens": 5}, "", {"edit": "edit_v001"}, {}, ["colorist"]
    r.abs = lambda path: path
    q = r.question()
    assert (q["to"], q["cost_basis"], q["models"]) == ("Claude Code CLI", "a", "Claude Code, Sonnet")
    r.before = []
    assert r.question()["to"] == "Claude Code CLI and Codex CLI"


# ---- what a review says while it runs, and what a stop leaves (Dec 26, 2026: the owner stopped a review that looked stuck)
def _review_job(p, project, reviewers):
    opened = p.open_job("job1", project=str(project))
    spec = dict(kind="review", id="job1", project=str(project), params={"edit": "edit"}, tools={"python": sys.executable, "engines": ENGINES},
                ai=dict(provider="local", model=opened.model, relay_token=opened.relay_token, relay_url=opened.relay_url.removesuffix("/v1"), reviewers=reviewers,
                        reviewer_models=dict.fromkeys(reviewers, "small")))
    host = Host(spec, str(project), out=open(project / "out.txt", "wb"))
    host.questions = []
    host.ask = lambda q: (host.questions.append(q), p.allow("job1"), "yes")[-1]
    return spec, host


def test_a_running_review_says_who_answered_and_why_one_is_asked_twice(tmp_path):
    rnd = _packet(tmp_path)
    broken = '{"findings": [{"what": "He said "nine" here"}]}'
    replies = iter([broken, '{"findings": [{"severity": "note", "t0": 1, "what": "a\nb", "action": {"type": "none"}}]}'])
    class InTurn(Standin): reply = property(lambda self: next(replies), lambda self, _: None)
    with InTurn() as srv:
        p = _providers(**{"ai.provider": "local", "ai.base_url": srv.url + "/v1", "ai.model": "small"})
        spec, host = _review_job(p, tmp_path, ["copy-editor"])
        try: make(spec, host).run()
        finally: p.close_job("job1")
    out = (tmp_path / "out.txt").read_text(encoding="utf-8")
    assert host.final == "DONE", (tmp_path / "engine.log").read_text(encoding="utf-8")
    assert "0 of 1 answered. Working now: copy-editor" in out and "asked once more: its answer was not in the form" in out
    assert "The copy-editor answered after 0 s: 1 finding." in out and "1 of 1 answered" in out
    assert (rnd / "unreadable_copy-editor_1.txt").read_text(encoding="utf-8") == broken
    assert json.loads((rnd / "findings.json").read_text())["findings"][0]["what"].split() == ["a", "b"]      # a line break in the words is no fault


def test_a_stopped_review_keeps_its_answers_and_the_next_asks_only_the_rest(tmp_path):
    from studio.rooms.review import what_each_expert_said
    rnd, both, first = _packet(tmp_path), ["copy-editor", "colorist"], iter([True])
    class OneAnswers(Standin):
        def _reply(self):
            if not next(first, False):
                while not self.over: time.sleep(.02)
            return '{"verdict": "ship", "findings": []}'
        reply, over = property(_reply, lambda self, _: None), False
    with OneAnswers() as srv:
        p = _providers(**{"ai.provider": "local", "ai.base_url": srv.url + "/v1", "ai.model": "small"})
        spec, host = _review_job(p, tmp_path, both)
        adapter, live = make(spec, host), []
        heard = adapter.studio
        def studio(words):
            heard(words)
            if words[0] == "answered":
                live.append(words[1]); other = next(r for r in both if r != words[1])
                (rnd / ("findings_%s.json" % other)).write_text('{"findings": [')          # cut off by the stop
                host.stop.set()
        adapter.studio = studio
        with pytest.raises(base.Cancelled): adapter.run()
        p.close_job("job1"); host.out.close()
        out = (tmp_path / "out.txt").read_text(encoding="utf-8")
        missing = next(r for r in both if r != live[0])
        assert json.loads((rnd / "unfinished.json").read_text()) == {"missing": [missing], "failed": [], "closer": []} and '"unfinished"' in out
        assert list(json.loads((rnd / "findings.json").read_text())["verdicts"]) == live[:1] and list(json.loads((rnd / "models.json").read_text())) == live[:1]
        said = {r: head for r, head, _s, _t in what_each_expert_said(str(rnd), [])}
        assert said[missing].startswith("no answer yet") and said["qa"] == "not asked" and said[live[0]].startswith("found nothing")

        srv.over, before = True, len(srv.posts())
        spec, host = _review_job(p, tmp_path, both)
        try: make(spec, host).run()
        finally: p.close_job("job1"); host.out.close()
        assert host.final == "DONE" and len(srv.posts()) == before + 1 and len(host.questions) == 1
    assert sorted(json.loads((rnd / "findings.json").read_text())["verdicts"]) == sorted(both) and not (rnd / "unfinished.json").exists()
    assert not (rnd.parent / "round_2").exists()


def test_a_stopped_round_goes_on_only_for_an_expert_who_is_asked_now(tmp_path):
    from studio.jobs.studio_review import finished
    assert not finished(tmp_path, None, "pictures")
    (tmp_path / "findings.json").write_text("{}"); assert finished(tmp_path, None, "pictures")
    (tmp_path / "unfinished.json").write_text('{"missing": ["qa"]}')
    assert not finished(tmp_path, None, "pictures") and finished(tmp_path, None, "text")
    assert not finished(tmp_path, "colorist,qa", "pictures") and finished(tmp_path, "colorist", "pictures")
    (tmp_path / "unfinished.json").write_text('{"missing": []}'); assert finished(tmp_path, None, "pictures")
    (tmp_path / "unfinished.json").write_text('{"missing": ["qa"]}'); (tmp_path / "findings_qa.json").write_text("{}")            # it answered since
    assert finished(tmp_path, None, "pictures")


def test_stop_in_the_app_hands_over_the_answers_that_came(tmp_path):
    """The real runner, host, engine and relay: Stop is pressed while the second expert is still working."""
    rnd, waits = _packet(tmp_path), iter([0, 30])
    class Slow(Standin):
        def _reply(self):
            end = time.time() + next(waits)
            while time.time() < end and not self.over: time.sleep(.02)
            return '{"verdict": "ship", "findings": []}'
        reply, over = property(_reply, lambda self, _: None), False
    with Slow() as srv:
        p = _providers(**{"ai.provider": "local", "ai.base_url": srv.url + "/v1", "ai.model": "small"})
        def ai(job_id, kind, project):
            opened = p.open_job(job_id, project=project)
            return dict(provider="local", model=opened.model, relay_token=opened.relay_token, relay_url=opened.relay_url.removesuffix("/v1"),
                        reviewers=["copy-editor", "colorist"], reviewer_models={"copy-editor": "small", "colorist": "small"})
        run = runner.Runner(tools=lambda: {"python": sys.executable, "engines": ENGINES}, ai=ai, consent=lambda j, yes: p.allow(j) if yes else p.close_job(j))
        job, ended = run.start("review", {"edit": "edit"}, project=str(tmp_path)), []
        job.ask.connect(lambda i, q: job.answer(i, "yes"))
        job.note.connect(lambda level, text: job.cancel() if " answered after " in text else None)
        job.finished.connect(lambda *a: ended.append(a))
        _until(lambda: ended, 30); srv.over = True
    status, _, result = ended[0]
    assert status == "cancelled" and result["round"] == "edit/review/round_1" and len(result["unfinished"]) == 1, (Path(job.folder) / "events.log").read_text(encoding="utf-8")
    assert "did not stop in time" not in (Path(job.folder) / "events.log").read_text(encoding="utf-8") and (rnd / "findings.json").exists()


def _run_again(tmp_path, srv, reviewers):
    p = _providers(**{"ai.provider": "local", "ai.base_url": srv.url + "/v1", "ai.model": "small"})
    spec, host = _review_job(p, tmp_path, reviewers)
    try: make(spec, host).run()
    finally: p.close_job("job1"); host.out.close()
    return host, (tmp_path / "out.txt").read_text(encoding="utf-8")


def test_answers_that_were_never_sorted_are_sorted_without_asking(tmp_path):
    """The app closed after the last answer: nobody is left to ask, and every later review failed."""
    rnd = _packet(tmp_path)
    for r in ("copy-editor", "colorist"): (rnd / ("findings_%s.json" % r)).write_text('{"verdict": "ship", "findings": []}')
    (rnd / "unfinished.json").write_text('{"missing": ["colorist"]}')
    with Standin() as srv:
        host, out = _run_again(tmp_path, srv, ["copy-editor", "colorist"])
        assert host.final == "DONE" and not srv.posts() and not host.questions, out
    assert not (rnd / "unfinished.json").exists() and (rnd / "findings.json").exists()


def test_a_review_that_goes_on_still_says_what_it_lacks(tmp_path):
    rnd = _packet(tmp_path)
    (rnd / "briefs" / "qa.md").write_text("Check it."); (rnd / "PASTE_qa.md").write_text("Check it.")
    (rnd / "findings_colorist.json").write_text(json.dumps({"verdict": "no", "findings": [{"severity": "warn", "t0": 1, "what": "soft", "cannot_tell": "The eyes are too small.", "action": {"type": "none"}}]}))
    (rnd / "findings.json").write_text("{}"); (rnd / "unfinished.json").write_text('{"missing": ["qa", "copy-editor"]}')
    with Standin(reply='{"verdict": "ship", "findings": []}') as srv:
        host, out = _run_again(tmp_path, srv, ["colorist", "qa"])                       # the copy editor is not ticked any more
        assert host.final == "DONE" and len(srv.posts()) == 1, out
    assert json.loads((rnd / "unfinished.json").read_text()) == {"missing": ["copy-editor"], "failed": [], "closer": ["colorist"]}
    assert "The closer look that the colorist asked for was not made" in out


def test_an_expert_that_fails_says_why_at_once_and_only_once(tmp_path):
    _packet(tmp_path)
    with Standin(fail=500) as srv:
        host, out = _run_again(tmp_path, srv, ["copy-editor"])
    assert out.count("NOTE warn the copy-editor gave no usable answer") == 1 and "told to fail" in out
    from studio.rooms.review import what_each_expert_said
    (tmp_path / "unfinished.json").write_text('{"missing": ["qa", "colorist"], "failed": ["qa"], "closer": []}')
    said = {r: head for r, head, _s, _t in what_each_expert_said(str(tmp_path), [])}
    assert said["qa"].startswith("no usable answer") and said["colorist"].startswith("no answer yet")


def test_odd_replies_do_not_stop_the_review(tmp_path, capsys):
    from studio.jobs.studio_review import asked
    ask = lambda text, frames=0: asked("colorist", 1, frames, tmp_path, lambda: ({"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}, None))[0]["choices"][0]["message"]["content"]
    assert ask("half an emoji \ud83d") == "" and ask('{"findings": null}') == ""                 # both are asked once more
    assert "STUDIO answered" not in capsys.readouterr().out and not (tmp_path / "findings_colorist.json").exists()
    ask('{"findings": [{}]}', frames=2); assert not (tmp_path / "findings_colorist.json").exists()   # the engine joins those itself
    ask('Here: {"a": 1} {"findings": [{}]}'); assert json.loads((tmp_path / "findings_colorist.json").read_text()) == {"findings": [{}]}
    assert capsys.readouterr().out.splitlines()[-1].endswith(" 1 first")
