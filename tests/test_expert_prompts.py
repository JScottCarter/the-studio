"""The person's own prompt for each expert: saved, sent, seen in the result, and taken back.
SPDX-License-Identifier: GPL-3.0-or-later

Every server here is a stand-in on this computer. No AI is reached."""
import json
from pathlib import Path
import sys

import pytest
from PySide6.QtWidgets import QApplication

from studio.core.fakes.fake_providers import DEFAULT_SETTINGS as FAKE_DEFAULTS
from studio.jobs import studio_review
from studio.jobs.adapters import base, make, replay
from studio.jobs.host import Host
from studio.providers import api
from studio.providers.tests.standin import Standin
from studio.settings.keys import Keys, MemoryBackend
from studio.settings.store import DEFAULT_SETTINGS, LONGEST_PROMPT, REVIEWERS, Settings, expert_prompts
from studio.shell import services
from studio.shell.expert_prompt import ExpertPrompt
from tests.test_reviewer_models import ENGINES, _packet

app = QApplication.instance() or QApplication([])
MINE = "Look only for green faces. Ünïcode stays."


# ---- the setting
def test_own_prompts_are_checked_and_kept(tmp_path):
    s = Settings(tmp_path / "settings.json")
    assert expert_prompts(s) == {} and DEFAULT_SETTINGS["ai"].keys() == FAKE_DEFAULTS["ai"].keys()
    for bad in ({"director": "x"}, {"qa": "  "}, {"qa": 3}, {"qa": "x" * (LONGEST_PROMPT + 1)}, ["qa"], {"qa": "sk-ant-api03-" + "a" * 60}):
        with pytest.raises(ValueError): s.set("ai.expert_prompts", bad)
    s.set("ai.expert_prompts", {"colorist": MINE})
    assert expert_prompts(Settings(tmp_path / "settings.json")) == {"colorist": MINE}


def test_a_file_changed_by_hand_gives_only_the_prompts_that_can_be_used(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"schema": 1, "ai": {"expert_prompts": {"qa": "", "someone": "x", "colorist": MINE}}}))
    assert expert_prompts(Settings(path)) == {"colorist": MINE}
    path.write_text(json.dumps({"schema": 1, "ai": {"expert_prompts": "x"}}))
    assert expert_prompts(Settings(path)) == {}


def test_every_expert_has_an_original_that_fits():
    assert set(studio_review.ROLES) == set(REVIEWERS)
    for who in REVIEWERS: assert 0 < len(studio_review.original(who)) < LONGEST_PROMPT


# ---- what is sent
def _round(tmp_path):
    folder = tmp_path / "edit/review/round_1"; (folder / "briefs").mkdir(parents=True)
    (folder / "facts.json").write_text('{"video": "clip_16x9.mp4"}')
    for role in studio_review.ROLES: (folder / "briefs" / (role + ".md")).write_text("Old\n## This review\n- Use the schema")
    return folder


def test_an_own_prompt_replaces_only_the_experts_own_text(tmp_path):
    folder = _round(tmp_path)
    studio_review.refresh(folder, tmp_path / "edit", tmp_path, {"colorist": MINE})
    own, other = (folder / "PASTE_colorist.md").read_text(encoding="utf8"), (folder / "PASTE_qa.md").read_text(encoding="utf8")
    assert own.startswith(studio_review.COMMON) and own.index(MINE) < own.index("- Use the schema")
    assert studio_review.ROLES["colorist"] not in own and MINE not in other and studio_review.ROLES["qa"] in other
    assert not studio_review.prompts_changed(folder, {"colorist": MINE})
    assert studio_review.prompts_changed(folder, {}) and studio_review.prompts_changed(folder, {"colorist": "Other"})


def test_a_packet_that_was_only_half_made_is_never_used(tmp_path):
    folder = _round(tmp_path); (folder / "briefs/qa.md").write_text("no marker")
    with pytest.raises(ValueError): studio_review.refresh(folder, tmp_path / "edit", tmp_path, {"colorist": MINE})
    assert studio_review.prompts_changed(folder, {}) and studio_review.prompts_changed(folder, {"colorist": MINE})


def test_prompts_that_cannot_be_read_stop_the_review(tmp_path):
    assert studio_review.own_prompts() == {}
    with pytest.raises(OSError): studio_review.own_prompts(tmp_path / "none.json")
    (tmp_path / "bad.json").write_text('{"director": "x"}')
    with pytest.raises(ValueError): studio_review.own_prompts(tmp_path / "bad.json")


def _review(tmp_path, own, reply='{"findings": []}', name="job1"):
    """The real host, engine and relay. Only the AI is a stand-in."""
    folder = tmp_path / "jobs" / name; folder.mkdir(parents=True)
    with Standin(reply=reply) as srv:
        s = Settings(start={"ai.provider": "local", "ai.base_url": srv.url + "/v1", "ai.model": "small"})
        p = api.Providers(s, Keys(MemoryBackend()))
        opened = p.open_job(name, project=str(tmp_path))
        spec = dict(kind="review", id=name, project=str(tmp_path), params={"edit": "edit"}, tools={"python": sys.executable, "engines": ENGINES},
                    ai=dict(provider="local", model=opened.model, relay_token=opened.relay_token, relay_url=opened.relay_url.removesuffix("/v1"),
                            reviewers=["copy-editor", "colorist"], reviewer_models={"copy-editor": "small", "colorist": "small"}, expert_prompts=own))
        asked = []
        with open(folder / "out.txt", "wb") as out:
            host = Host(spec, str(folder), out=out)
            host.ask = lambda q: (asked.append(q), p.allow(name), "yes")[-1]
            try: make(spec, host).run()
            finally: p.close_job(name)
        return host, asked, [json.dumps(r["body"], ensure_ascii=False) for r in srv.posts()], (folder / "engine.log").read_text(encoding="utf-8")


def test_a_prompt_that_did_not_change_continues_the_unfinished_round(tmp_path):
    rnd = _packet(tmp_path)
    (rnd / "expert_prompts.json").write_text(json.dumps({"colorist": MINE}), encoding="utf-8")
    host, asked, _sent, log = _review(tmp_path, {"colorist": MINE})
    assert host.final == "DONE", log
    assert "your own prompt for: colorist" in json.dumps(asked[0]) and (rnd / "findings.json").is_file()
    assert json.loads((tmp_path / "jobs/job1/expert_prompts.json").read_text(encoding="utf-8")) == {"colorist": MINE}


def _edit(project):
    """As little of a finished edit as the engine makes its own packet from. The check is there already, so no video is read."""
    edit = project / "edit"; edit.mkdir()
    (edit / "sample_16x9.mp4").touch()
    (edit / "sample_edit.json").write_text('{"start": 0, "end": 5, "shots": [{"t0": 0, "t1": 5, "size": "wide"}], "cuts": [], "cut_why": []}')
    (edit / "sample_16x9.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nA test.\n")
    (edit / "sample_16x9_QA.json").write_text('{"length": 5, "seconds": 5, "problems": [], "facts": {}, "fails": 0, "warns": 0, "results": []}')
    return edit


@pytest.mark.parametrize("before,now", [({}, {"colorist": MINE}), ({"colorist": "An older text."}, {"colorist": MINE}), ({"colorist": MINE}, {})])
def test_a_changed_prompt_makes_a_new_round_with_the_engines_own_packet(tmp_path, before, now):
    """The engine makes both packets. The first round stays unfinished: the AI's answers cannot be read."""
    edit = _edit(tmp_path)
    host, _asked, sent, log = _review(tmp_path, before, reply="no")
    assert host.final != "DONE" and sent and not (edit / "review/round_1/findings.json").exists(), log
    assert any(MINE in body for body in sent) == (before == {"colorist": MINE})
    host, _asked, sent, log = _review(tmp_path, now, name="job2")
    assert host.final == "DONE" and (edit / "review/round_2/findings.json").is_file(), log
    assert len(sent) == 2 and sum(MINE in body for body in sent) == len(now) and not any("An older text." in body for body in sent)
    assert sum(studio_review.ROLES["colorist"].splitlines()[1] in body for body in sent) == (not now)
    assert (edit / "review/round_2/expert_prompts.json").exists() == bool(now)


def test_a_failed_expert_names_the_own_prompt():
    line = "REVIEW colorist        FAILED: not JSON  1s, 5 tokens in, 5 out"
    assert base.no_answer("colorist", line, {}, {"colorist": MINE}) == "the colorist gave no usable answer, using your own prompt: not JSON"
    assert "prompt" not in base.no_answer("colorist", line, {}, {})


def test_the_question_leaves_out_an_expert_that_answered_before(tmp_path):
    first = (["REVIEW already answered, not sent again: colorist",
              "REVIEW will send to x: 1 reviewer(s), text only, about 5 words (counts that as about 9 tokens).", ("REVIEW nothing sent", "err")], 1)
    job = dict(kind="review", id="j", project=str(tmp_path), params={"edit": "edit"}, tools={"python": sys.executable, "engines": ENGINES},
               ai=dict(provider="claude_code", relay_url="http://127.0.0.1:1", model="sonnet", reviewer_models={"colorist": "Opus", "qa": "Opus"},
                       expert_prompts={"colorist": MINE, "qa": MINE}))
    (tmp_path / "jobs/j").mkdir(parents=True)
    said = json.dumps(replay.run(job, [first], answers=["no"]), default=str)
    assert "your own prompt for: final checker" in said


def test_no_answer_at_all_says_which_own_prompt_was_used(tmp_path):
    first = (["REVIEW will send to x: 1 reviewer(s), text only, about 5 words (counts that as about 9 tokens).", ("REVIEW nothing sent", "err")], 1)
    second = (["REVIEW colorist        FAILED: not JSON  1s, 5 tokens in, 5 out", ("REVIEW no reviewer gave a usable answer (colorist)", "err")], 1)
    job = dict(kind="review", id="j", project=str(tmp_path), params={"edit": "edit"}, tools={"python": sys.executable, "engines": ENGINES},
               ai=dict(provider="claude_code", relay_url="http://127.0.0.1:1", model="sonnet", reviewer_models={"colorist": "Opus"},
                       expert_prompts={"colorist": MINE, "qa": MINE}))
    (tmp_path / "jobs/j").mkdir(parents=True)
    got = replay.run(job, [first, second], answers=["yes"])
    said = json.dumps(got, default=str)
    assert "Your own prompt was used for: colorist. You can go back to the original in Settings." in said


# ---- the window
def _dialog(who="colorist", **start):
    svc = services.default(speed=0)
    if start: svc.settings.set("ai.expert_prompts", start)
    return svc, ExpertPrompt(svc.settings, who)


def test_a_prompt_is_changed_saved_and_taken_back():
    svc, d = _dialog()
    assert d.text() == studio_review.original("colorist") and not d.back_btn.isEnabled()
    d.box.setPlainText("  "); assert not d.save_btn.isEnabled()
    d.box.setPlainText("x" * (LONGEST_PROMPT + 1)); assert not d.save_btn.isEnabled() and "8,000" in d.note.text()
    d.box.setPlainText(MINE); d.save_btn.click()
    assert d.result() == ExpertPrompt.Accepted and expert_prompts(svc.settings) == {"colorist": MINE}
    d = ExpertPrompt(svc.settings, "colorist"); assert d.text() == MINE
    d.back_btn.click(); assert expert_prompts(svc.settings) == {"colorist": MINE}       # not before Save
    d.save_btn.click(); assert expert_prompts(svc.settings) == {}


def test_a_save_that_fails_keeps_the_window_and_the_text(monkeypatch):
    svc, d = _dialog(); d.show()
    def full(*_a): raise OSError("full")
    monkeypatch.setattr(svc.settings, "set", full)
    d.box.setPlainText(MINE); d.save_btn.click()
    assert d.isVisible() and d.text() == MINE and "could not be saved" in d.note.text()
    monkeypatch.setattr(d, "_throw_away", lambda: True); d.reject()


def test_the_window_fits_a_small_laptop_and_enter_does_not_save():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    for who in REVIEWERS:
        _svc, d = _dialog(who); d.show(); app.processEvents()
        assert d.minimumSizeHint().height() <= 560, (who, d.minimumSizeHint().height())
        QTest.keyClick(d.added, Qt.Key_Return); assert d.isVisible()
        d.reject()


def test_unsaved_changes_are_not_lost_without_asking(monkeypatch):
    _svc, d = _dialog(); d.show(); answers = [False, True]
    monkeypatch.setattr(d, "_throw_away", lambda: answers.pop(0))
    d.box.setPlainText(MINE)
    d.close(); assert d.isVisible() and d.text() == MINE
    d.reject(); assert not d.isVisible() and not answers
    d.box.setPlainText(d.saved); d.show(); d.reject(); assert not d.isVisible()


def test_settings_marks_the_expert_with_an_own_prompt(monkeypatch):
    from studio.shell import settings_page
    svc = services.default(speed=0); page = settings_page.SettingsPage(svc); opened = []
    monkeypatch.setattr(settings_page.ExpertPrompt, "exec", lambda d: opened.append(d.reviewer))
    page.findChild(settings_page.w.QPushButton, "prompt_qa").click(); assert opened == ["qa"]
    svc.settings.set("ai.expert_prompts", {"qa": MINE})
    assert page.expert_words["qa"].text().endswith("Your own prompt.") and "own" not in page.expert_words["colorist"].text()
    monkeypatch.setitem(svc.settings._d["ai"], "expert_prompts", {"qa": ""}); page.refresh()       # changed by hand in the file
    assert "cannot be used" in page.expert_words["qa"].text()
    svc.settings.set("ai.expert_prompts", {}); assert "own" not in page.expert_words["qa"].text()


# ---- the result
def test_review_says_what_every_expert_said(tmp_path):
    from studio.rooms.review import what_each_expert_said
    def put(name, value): (tmp_path / name).write_text(json.dumps(value), encoding="utf-8")
    assert [row[1] for row in what_each_expert_said(tmp_path, [])] == ["not asked"] * 6
    put("expert_prompts.json", {"colorist": MINE, "qa": MINE}); put("models.json", {"colorist": "Codex, GPT-6.3-Astra"})
    put("findings.json", {"verdicts": {"colorist": "ship", "copy-editor": "no", "picture-editor": None}, "no_answer": ["colorist", "qa"]})
    put("findings_colorist.json", {"findings": [], "summary": "The face is well lit."})
    put("findings_copy-editor.json", {"findings": [{}, {}, {}], "summary": "Two captions run long."})
    rows = {r: (head, says) for r, head, says, _tone in what_each_expert_said(tmp_path, [{"by": ["copy-editor", "colorist"]}, {"by": ["copy-editor"]}])}
    assert rows["colorist"] == ("found nothing to report · Codex, GPT-6.3-Astra · your own prompt", "It can go out. The face is well lit.")
    assert rows["copy-editor"][0].startswith("3 findings (2 in the list below") and rows["copy-editor"][1].startswith("It should not go out yet.")
    assert rows["qa"][0] == "no usable answer, so its part is missing · your own prompt" and rows["picture-editor"][0] == "found nothing to report"
    assert rows["showrunner"][0] == "not asked"


def test_an_expert_who_asks_for_the_full_size_frame_in_words_gets_it():
    """The four requests of the owner's two reviews (Dec 26, 2026) were sentences, and only a plain `true` counted."""
    from studio.jobs import studio_review
    asks = lambda said: studio_review.cannot_tell({"cannot_tell": said})
    assert all(map(asks, (True, "A full-resolution frame at 49.13 seconds would settle it.", "The small sheet cannot resolve the eyes.", "Nothing here shows the rims.", "No way to tell from the small sheet.", "None of the pictures show the eyes.", "true")))
    assert not any(map(asks, (False, None, "", " ", "false", "False.", "No", "no, it is plain to see", "none", "null", "N/A", "0", 1, ["x"]))) and not studio_review.cannot_tell({})
    code = Path(studio_review.__file__).resolve().parents[2] / "engines" / "takeeditor" / "review_run.py"
    assert code.read_text(encoding="utf-8").count('f.get("cannot_tell") is True') == 1
    studio_review.bind(code)                             # raises when a line it changes is not there
