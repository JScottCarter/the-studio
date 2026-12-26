"""make_edit.py --fix: faults are looked for on paper, mended in the plan, and the video is made at most twice.

The steps it starts are played by small stand-ins, so no Blender, no model and no real video is needed. A stand-in's
"video" says which settings it was made with; the faults of a set of settings are given by each test.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import hashlib
import json
from pathlib import Path
import os
import runpy
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

ENGINE = Path(__file__).resolve().parents[1] / "engines/takeeditor/make_edit.py"
sys.path.insert(0, str(ENGINE.parent))
import repair  # noqa: E402
PAUSE = {"code": "dead_air", "level": "FAIL", "t0": 12.0, "t1": 14.0, "text": "A pause of 2 seconds."}
SHORT = {"code": "short_shot", "level": "WARN", "t0": 30.0, "t1": 31.0, "text": "A shot of 1 second."}
LEVEL = {"code": "pickup_level", "level": "FAIL", "t0": None, "t1": None, "text": "The new line is louder."}
WORDS = [dict(w="one", t0=1, t1=11.9), dict(w="two", t0=14.1, t1=60)]


class World:
    """Stand-ins for the steps. `paper(args)` and `final(args)` -> (problems, not measured) for the settings in force."""

    def __init__(self, folder, monkeypatch):
        self.root, self.commands, self.repairs, self.dies = folder, [], [], lambda name, args, nth: False
        self.paper = self.final = lambda args: ([], [])
        self.repeats, self.plain_plan, self.shapes = [], True, ["16x9", "9x16"]
        self.take = folder / "takes" / "Talk_take_01.mp4"
        self.take.parent.mkdir()
        self.take.write_bytes(b"take")
        self.out = folder / "edit_v001"
        self.engine = folder / "engine"
        self.engine.mkdir()
        self.script = self.engine / "make_edit.py"
        self.script.write_bytes(ENGINE.read_bytes())
        for name in ("qa_predict.py", "repair.py"): (self.engine / name).touch()
        (self.engine / "looks").mkdir()
        (self.engine / "looks" / "plain.json").write_text("{}")
        self.args = {}
        monkeypatch.setenv("TELEPROMPTER_BLENDER", sys.executable)
        monkeypatch.setenv("TELEPROMPTER_DEPTH", str(folder / "depth"))
        monkeypatch.delenv("STUDIO_VOICE_PROFILE", raising=False)
        monkeypatch.setattr(subprocess, "Popen", self.popen)
        self.monkeypatch = monkeypatch

    def names(self): return [name for name, _ in self.commands]

    def renders(self): return sum(name == "edit_take.py" and "--no-render" not in cmd for name, cmd in self.commands)

    def popen(self, cmd, **kwargs):
        name = next(Path(c).name for c in cmd if c.endswith(".py"))
        nth = self.names().count(name)
        self.commands.append((name, cmd))
        lines, code = [], 0
        if self.dies(name, cmd, nth): lines, code = ["Traceback", "RuntimeError: made to stop"], 1
        else:
            said = getattr(self, "do_" + name[:-3])(cmd)
            if isinstance(said, list): lines = said
        return SimpleNamespace(stdout=iter(line + "\n" for line in lines), wait=lambda: code)

    @staticmethod
    def after(cmd, option):
        for i, c in enumerate(cmd):
            if c == option: return cmd[i + 1]
            if c.startswith(option + "="): return c.split("=", 1)[1]

    def do_plan_edit(self, cmd):
        work = self.out / "_build" / self.take.stem
        self.args = {k: self.after(cmd, "--" + k.replace("_", "-")) for k in ("cut", "no_pause_cut", "join", "late_add", "shot_fix")}
        plan = self.out / "Talk_take_01_edit.json"
        (work / "words.json").write_text(json.dumps(dict(words=WORDS, repeats=self.repeats)))
        if plan.is_file() and self.stamp()["sha"] != sha(plan):
            return ["PLAN keeping the plan you changed by hand: x"]
        cuts = [[float(v) for v in c.split("-")] for c in (self.args["cut"] or "").split(",") if c]
        late = float((self.args["late_add"] or "1=0").split("=")[1])
        plan.write_text(json.dumps(dict(fps=30, size=[1920, 1080], start=0, end=60, words=str(work / "words.json"), cuts=cuts, picture_late=late,
                                        shots=[dict(t0=0, t1=60, size="wide", face=[1, 2, 3])], asked=self.args)))
        (work / "plan_written.json").write_text(json.dumps(dict(sha=sha(plan), asked=cmd[2:])))
        return ["PLAN 1 shots, %.1f s" % (60 - sum(b - a for a, b in cuts))]

    def stamp(self): return json.loads((self.out / "_build" / self.take.stem / "plan_written.json").read_text())

    def do_edit_take(self, cmd):
        shape = self.after(cmd, "--shape")
        plan = json.loads(Path(self.after(cmd, "--plan")).read_text())
        self.args = dict(plan["asked"], pick_gain=self.after(cmd, "--pick-gain"))
        edges = [0] + [v for c in plan["cuts"] for v in c] + [60]
        segs, at = [], 0
        for a, b in zip(edges[::2], edges[1::2]):
            segs.append(["take", a, b, None, None, at]); at += b - a
        rendered = "--no-render" not in cmd
        (self.out / "_build" / ("Talk_take_01_%s_segs.json" % shape)).write_text(json.dumps(dict(segs=segs, rendered=rendered)))
        if not rendered: return []
        video = self.out / ("Talk_take_01_%s.mp4" % shape)
        video.write_text(json.dumps(self.args))
        video.with_suffix(".srt").write_text("captions " + json.dumps(self.args))
        return ["EDIT wrote %s 1 MB" % video]

    def answer(self, file, given):
        problems, blind = given
        Path(file).write_text(json.dumps(dict(problems=[dict(shape=None, **p) for p in problems], not_measured=blind)))

    def do_qa_predict(self, cmd): self.answer(self.after(cmd, "--out"), self.paper(self.args))

    def do_qa_edit(self, cmd):
        video = next(c for c in cmd if c.endswith(".mp4"))
        self.answer(video[:-4] + "_QA.json", self.final(json.loads(Path(video).read_text())))

    def do_repair(self, cmd):
        files = cmd[cmd.index("--problems") + 1:cmd.index("--plan")]
        state = json.loads(Path(self.after(cmd, "--state")).read_text())["args"]
        seen = [p for f in files for p in json.loads(Path(f).read_text())["problems"]]
        self.repairs.append((state, seen))
        args, codes = {}, {p["code"] for p in seen}
        if "dead_air" in codes: args["cut"] = ",".join(filter(None, [state.get("cut"), "12.3-13.65"]))
        if "pickup_level" in codes: args["pick_gain"] = "1=-2.0"
        if "lip_sync" in codes: args["late_add"] = "1=0.05"
        can = [p for p in seen if p["code"] in ("dead_air", "pickup_level", "lip_sync")]
        row = lambda p: {"code": p["code"], "text": p["text"], "t": p["t0"], "about": p.get("data") or {}}
        Path(self.after(cmd, "--out")).write_text(json.dumps(dict(version=1, args=args, fixed=[row(p) for p in can],
                                                                 left=[dict(row(p), why="It needs you.") for p in seen if p not in can])))

    def do_grade_take(self, cmd):
        out = Path(self.after(cmd, "--out"))
        (out / (Path(self.after(cmd, "--take")).stem + "_graded.mp4")).write_text("graded %s %s" % (self.after(cmd, "--only"), self.after(cmd, "--tweak")))

    def run(self, *args, hooks=None):
        args = [str(self.script), str(self.take), "--out", str(self.out), "--no-watch", "--source", "teleprompter", "--shapes", ",".join(self.shapes), *args]
        with self.monkeypatch.context() as m:
            m.setattr(sys, "argv", args)
            m.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))      # the look at the recording as it came
            runpy.run_path(str(self.script), init_globals={"HOOKS": hooks} if hooks else None, run_name="__main__")

    def video(self, shape="16x9"): return json.loads((self.out / ("Talk_take_01_%s.mp4" % shape)).read_text())

    def list(self): return json.loads((self.out / "fixes.json").read_text())


def sha(path): return hashlib.sha1(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@pytest.fixture
def world(tmp_path, monkeypatch): return World(tmp_path, monkeypatch)


def pause_until_cut(args): return ([] if args.get("cut") else [PAUSE], [])


def test_without_fix_nothing_new_is_started(world):
    world.paper = world.final = pause_until_cut
    world.run("--no-grade")
    assert world.names() == ["plan_edit.py", "edit_take.py", "edit_take.py", "qa_edit.py", "qa_edit.py"]
    assert not (world.out / "fixes.json").exists()


def test_a_fault_is_mended_on_paper_and_the_video_made_once(world, capsys):
    world.paper = world.final = pause_until_cut
    world.run("--no-grade", "--fix")
    assert world.renders() == 2 and world.video()["cut"] == world.video("9x16")["cut"] == "12.3-13.65"
    told = world.list()
    assert [f["code"] for f in told["fixed"]] == ["dead_air"]                       # said once, though both shapes had it
    assert told["left"] == told["yours"] == [] and told["fixed"][0]["t"] == 12.0
    said = capsys.readouterr().out
    assert said.index("FIX looking for faults") < said.index("FIX fixing the plan") < said.index("EDIT 16x9...")
    assert "PLAN 1 shots, 58.6 s" in said or "PLAN 1 shots, 58.7 s" in said       # the length of the video that is made
    kept = json.loads((world.out / "_build/Talk_take_01/repairs.json").read_text())
    assert kept["args"] == {"cut": "12.3-13.65"}


def test_a_try_that_makes_more_faults_is_taken_back(world):
    world.paper = lambda args: ([SHORT, dict(PAUSE, t0=40.0)] if args.get("cut") else [dict(SHORT)] + [PAUSE], [])
    world.final = lambda args: ([PAUSE], [])
    world.run("--no-grade", "--fix")
    assert world.video()["cut"] is None and world.renders() == 2
    assert json.loads((world.out / "Talk_take_01_edit.json").read_text())["cuts"] == []
    assert world.stamp()["sha"] == sha(world.out / "Talk_take_01_edit.json")
    told = world.list()
    assert told["fixed"] == [] and len(told["left"]) == 1 and "did not make the video better" in told["left"][0]["why"]


def test_at_most_two_repairs_on_paper(world):
    count = []
    world.paper = lambda args: ([dict(PAUSE, code="lip_sync", t0=float(n)) for n in range(9 - len(count) // 2)], count.append(1) or [])
    world.do_repair = lambda cmd: Path(world.after(cmd, "--out")).write_text(json.dumps(dict(args={"late_add": "1=%.2f" % (len(count) / 100)}, fixed=[], left=[])))
    world.final = lambda args: ([], [])
    world.run("--no-grade", "--fix")
    assert world.names().count("plan_edit.py") == 3 and world.names().count("repair.py") == 2


def test_a_fault_that_can_no_longer_be_measured_is_not_mended(world):
    world.paper = lambda args: ([], [{"code": "dead_air", "why": "no voice"}]) if args.get("cut") else ([PAUSE], [])
    world.final = lambda args: ([PAUSE], [])
    world.run("--no-grade", "--fix")
    assert world.video()["cut"] is None and world.list()["fixed"] == []


def test_what_only_the_finished_video_shows_is_mended_with_one_more(world, capsys):
    world.final = lambda args: ([] if args["pick_gain"] else [LEVEL], [])
    world.run("--no-grade", "--fix")
    assert world.renders() == 4 and world.video()["pick_gain"] == "1=-2.0"
    assert world.names().count("plan_edit.py") == 1                       # the plan did not change: not made again
    assert [f["code"] for f in world.list()["fixed"]] and world.list()["left"] == []
    assert "FIX making the video once more" in capsys.readouterr().out
    assert not list((world.out / "_build/Talk_take_01").glob("first_video*"))


def test_never_a_third_video(world):
    faults = [LEVEL, dict(LEVEL, code="lip_sync"), dict(SHORT)]
    world.final = lambda args: (faults[1:] if args["pick_gain"] else faults, [])
    world.run("--no-grade", "--fix")
    assert world.renders() == 4
    left = {row["code"]: row["why"] for row in world.list()["left"]}
    assert left == {"lip_sync": "The video is made again only once.", "short_shot": "It needs you."}


def test_what_was_mended_is_said_beside_a_like_fault_that_stays(world):
    """another thing about the two cameras, and the head in the shot on the other side of the cut"""
    level, color = (dict(LEVEL, data={"what": w}, text=w) for w in ("level", "the room's sound"))
    world.final = lambda args: ([color] if args["pick_gain"] else [level, color], [])
    world.run("--no-grade", "--fix")
    told = world.list(); assert [r["text"] for r in told["fixed"]] == ["level"] and [r["text"] for r in told["left"]] == ["the room's sound"]
    assert "about" not in told["left"][0]


def test_a_fault_in_one_of_two_videos_says_which(world):
    real = world.answer
    world.answer = lambda file, given: real(file, given if "9x16" in str(file) else ([], []))
    world.final = lambda args: ([SHORT], [])
    world.run("--no-grade", "--fix")
    assert [r.get("shape") for r in world.list()["left"]] == ["9x16"]


def test_one_fault_with_a_figure_of_its_own_in_each_video_is_listed_once(world):
    real, soft = world.answer, lambda n: {"code": "other", "level": "WARN", "t0": None, "t1": None, "text": "face sharpness %.1f" % n, "data": {"what": "camera sharpness"}}
    world.answer = lambda file, given: real(file, given if not given[0] else ([soft(8.4 if "9x16" in str(file) else 8.1)], []))
    world.final = lambda args: ([soft(8)], [])
    world.run("--no-grade", "--fix")
    [row] = world.list()["left"]
    assert "sharpness" in row["text"] and not row.get("shape")


def test_a_repair_the_plan_did_not_take_is_not_called_fixed(world):
    head = dict(SHORT, code="head_edge", text="The head touches the top.", data={"framing": "close", "camera": 1})
    made = world.do_edit_take

    def edit_take(cmd):
        out = made(cmd); f = world.out / "_build" / ("Talk_take_01_%s_segs.json" % world.after(cmd, "--shape"))
        f.write_text(json.dumps(dict(json.loads(f.read_text()), fps=30, parts=[dict(rec=0, n=1800, size="close")]))); return out
    mend = world.do_repair

    def repair_(cmd):
        mend(cmd); f = Path(world.after(cmd, "--out")); d = json.loads(f.read_text())
        mine = [r for r in d["left"] if r["code"] == "head_edge"]
        if mine: d["args"]["shot_fix"] = "31.00=wide"; d["fixed"] += [dict(r, how="The shot is wider.") for r in mine]; d["left"] = [r for r in d["left"] if r not in mine]
        f.write_text(json.dumps(d))
    world.do_edit_take, world.do_repair = edit_take, repair_
    world.final = lambda args: ([head] if args["shot_fix"] or args["pick_gain"] else [head, LEVEL], [])
    world.run("--no-grade", "--fix")
    told = world.list()
    assert [r["code"] for r in told["fixed"]] == ["pickup_level"] and [r["code"] for r in told["left"]].count("head_edge") == 1


@pytest.mark.parametrize("how", ["worse", "fails", "half", "check fails"])
def test_the_first_video_comes_back(world, how):
    world.final = lambda args: ([LEVEL, SHORT] if args["pick_gain"] and how == "worse" else [LEVEL], [])
    made = []

    def dies(name, cmd, nth):
        rendering = name == "edit_take.py" and "--no-render" not in cmd
        if rendering: made.append(1)
        return (rendering and len(made) == {"fails": 3, "half": 4}.get(how)) or (how == "check fails" and name == "qa_edit.py" and nth == 3)
    world.dies = dies
    world.run("--no-grade", "--fix")
    for shape in world.shapes:
        assert world.video(shape)["pick_gain"] is None
        assert "pick_gain\": null" in (world.out / ("Talk_take_01_%s.srt" % shape)).read_text()
        assert json.loads((world.out / "_build" / ("Talk_take_01_%s_segs.json" % shape)).read_text())["rendered"]
        assert len(json.loads((world.out / ("Talk_take_01_%s_QA.json" % shape)).read_text())["problems"]) == 1
    told = world.list()
    assert told["fixed"] == [] and len(told["left"]) == 1 and "did not make the video better" in told["left"][0]["why"]


def test_a_repair_that_is_worse_on_paper_costs_no_second_video(world):
    world.paper = lambda args: ([PAUSE] if args["pick_gain"] else [], [])
    world.final = lambda args: ([LEVEL], [])
    world.run("--no-grade", "--fix")
    assert world.renders() == 2 and len(world.list()["left"]) == 1


def test_a_spoken_word_is_never_cut_by_a_repair(world):
    world.monkeypatch.setitem(WORDS[0], "t1", 12.6)
    world.paper = world.final = pause_until_cut
    world.run("--no-grade", "--fix")
    assert world.video()["cut"] is None and "spoken word" in world.list()["left"][0]["why"]


def test_the_persons_own_cut_stays_in_every_repair(world):
    world.paper = world.final = lambda args: ([] if "12.3" in (args.get("cut") or "") else [PAUSE], [])
    world.run("--no-grade", "--fix", "--cut", "50-55")
    assert world.video()["cut"] == "50-55,12.3-13.65"


def test_shots_changed_by_hand_are_left_alone(world):
    world.run("--no-grade")
    plan = world.out / "Talk_take_01_edit.json"
    mine = json.loads(plan.read_text()); mine["mine"] = 1; plan.write_text(json.dumps(mine))
    world.paper = world.final = pause_until_cut
    world.run("--no-grade", "--fix")
    assert json.loads(plan.read_text())["mine"] == 1 and "by hand" in world.list()["left"][0]["why"]


def test_a_carried_plan_can_be_mended(world):
    """analysis_cache.py marks the plan it carries over: plan_edit.py takes it for one changed by hand."""
    world.run("--no-grade")
    plan, stamp = world.out / "Talk_take_01_edit.json", world.out / "_build/Talk_take_01/plan_written.json"
    plan.write_text(plan.read_text() + "\n")
    stamp.write_text(json.dumps(dict(world.stamp(), carried=sha(plan))))
    world.paper = world.final = pause_until_cut
    world.run("--no-grade", "--fix")
    assert world.video()["cut"] == "12.3-13.65"


def test_repeats_are_the_persons_and_what_was_not_measured_is_said(world):
    world.repeats = [dict(t0=20, t1=22, text="so then", kind="repeat", sure=.9)]
    world.final = lambda args: ([], [{"code": "lip_sync", "why": "The mouth is too small in the picture."}])
    world.run("--no-grade", "--fix")
    told = world.list()
    assert told["yours"][0]["t"] == 20 and "so then" in told["yours"][0]["text"]
    assert told["left"] == [{"code": "lip_sync", "text": "Not measured: lips against sound", "t": None, "why": "The mouth is too small in the picture."}]


@pytest.mark.parametrize("cut, said", [(None, ['You say this 3 times and your script has it 2 times: "that"']), ("21.5-22.5", [])])
def test_a_word_said_too_often_is_told_as_counted(world, cut, said):
    world.repeats = [dict(t0=20, t1=22, text="that", kind="repeat", sure=.7, run=[20.2, 22.2, 23], over=1)]
    world.run("--no-grade", "--fix", *(["--cut", cut] if cut else []))
    assert [x["text"] for x in world.list()["yours"]] == said, "with one of them cut it is right"


@pytest.mark.parametrize("script", ["qa_predict.py", "repair.py"])
def test_a_broken_helper_does_not_stop_the_video(world, script):
    world.paper = world.final = pause_until_cut
    world.dies = lambda name, cmd, nth: name == script
    world.run("--no-grade", "--fix")
    assert world.renders() == 2 and world.list()["left"][0]["code"] == "dead_air"


def test_missing_helpers_are_said_and_the_video_is_made(world, capsys):
    (world.engine / "repair.py").unlink()
    world.run("--no-grade", "--fix")
    assert world.renders() == 2 and "FIX warning: a part of the editor is missing" in capsys.readouterr().out


def test_a_check_without_a_list_of_problems_is_not_a_pass(world):
    world.do_qa_edit = lambda cmd: Path(cmd[2][:-4] + "_QA.json").write_text('{"fails": 0}')
    world.run("--no-grade", "--fix")
    assert "could not be listed" in world.list()["left"][0]["text"]


# ---- the look is put on once
def test_a_small_move_of_the_picture_keeps_the_graded_picture(world):
    world.final = lambda args: ([] if args["late_add"] else [dict(LEVEL, code="lip_sync")], [])
    world.run("--look", "plain", "--fix")
    assert world.renders() == 4 and world.video()["late_add"] == "1=0.05"
    assert world.names().count("grade_take.py") == 1


def test_a_changed_look_is_graded_again_and_the_first_comes_back(world):
    world.final = lambda args: ([LEVEL], [])                             # nothing helps
    world.do_repair = lambda cmd: Path(world.after(cmd, "--out")).write_text(json.dumps(dict(
        args={"look_tweak": "Exposure=0.2"}, fixed=[{"code": "pickup_level", "text": "x", "t": None}], left=[])))
    world.run("--look", "plain", "--fix")
    picture = world.out / "Talk_take_01_graded_plain.mp4"
    assert world.names().count("grade_take.py") == 2 and picture.read_text().endswith("None")
    assert "tweak" not in json.loads(Path(str(picture) + ".json").read_text())


def test_repairs_of_the_version_before_are_in_force_from_the_start(world):
    file = world.root / "repairs.json"
    file.write_text(json.dumps(dict(version=1, args=dict(cut="12.3-13.65", pick_gain="1=-2.0"))))
    world.run("--no-grade", "--repairs", str(file), "--pauses", "tighter")
    assert world.video()["cut"] == "12.3-13.65" and world.video()["pick_gain"] == "1=-2.0"
    plan = world.commands[0][1]
    assert plan[plan.index("--pauses") + 1] == "tighter"


# ---- the places where another program's steps go in
def test_hooks_are_called_where_they_belong(world):
    calls = []

    class Hooks:
        python = "engine-python"
        def after_plan(self, edit, base, plan): calls.append(("plan", base, plan["fps"]))
        def main_picture(self, take, work, depth_root, fps, blur, look, run, engine, env):
            calls.append(("picture", Path(take).name, fps, blur))
            return dict(take="corrected.mp4", depth="masks", tweak="Focus Depth=80", stamp={"mine": 1}, timeline=(30, 1800))
        def picture_made(self, picture, timeline): calls.append(("made", Path(picture).name, timeline))

    world.final = lambda args: ([] if args["late_add"] else [dict(LEVEL, code="lip_sync")], [])
    world.do_grade_take = lambda cmd: (world.out / "Talk_take_01_graded.mp4").write_text("x")
    world.run("--look", "plain", "--fix", "--look-tweak", "Exposure=0.1", hooks=Hooks())
    grade = next(cmd for name, cmd in world.commands if name == "grade_take.py")
    assert world.after(grade, "--take") == "corrected.mp4" and world.after(grade, "--depth") == "masks"
    assert world.after(grade, "--tweak") == "Focus Depth=80,Exposure=0.1" and "--focus" not in grade
    assert json.loads((world.out / "Talk_take_01_graded_plain.mp4.json").read_text())["mine"] == 1
    made = ("made", "Talk_take_01_graded_plain.mp4", (30, 1800))
    assert calls == [("plan", "Talk_take_01", 30), ("picture", "Talk_take_01.mp4", 30, False), made, ("plan", "Talk_take_01", 30), made]
    assert world.commands[0][1][0] == "engine-python"


# ---- one bad repair, a stop, and what nobody measured
def keyed(world, rules):
    """The stand-in for repair.py, with the real one's keys, its `refused` and its way of writing the options"""
    asked = []

    def do(cmd):
        state = json.loads(Path(world.after(cmd, "--state")).read_text())
        args, fixed, left, keys = repair.read_args(state["args"]), [], [], []
        for f in cmd[cmd.index("--problems") + 1:cmd.index("--plan")]:
            for p in json.loads(Path(f).read_text())["problems"]:
                row, k = {"code": p["code"], "text": p["text"], "t": p["t0"]}, p["code"]
                if k in keys: continue
                if k in rules and k not in state["refused"]: rules[k](args); keys.append(k); fixed.append(row)
                else: left.append(dict(row, why="It needs you."))
        asked.append(keys)
        Path(world.after(cmd, "--out")).write_text(json.dumps(dict(version=1, args=repair.write_args(args), fixed=fixed, left=left, keys=keys)))
    world.do_repair = do
    return asked


CUT = {"dead_air": lambda st: st["cut"].append((12.3, 13.65))}
SIZE = {"short_shot": lambda st: st["shot_fix"].append((30.0, "wide"))}
GAIN = {"pickup_level": lambda st: st["pick_gain"].update({1: -2.0})}
JUMPS = [dict(PAUSE, code="jump", t0=50.0), dict(PAUSE, code="head_edge", t0=51.0)]


def faults(args):
    """The cut mends the pause, the gain mends the level, the other size makes two new faults."""
    return ([] if args.get("cut") else [PAUSE]) + (JUMPS if args.get("shot_fix") else [SHORT]), []


def test_a_bad_repair_does_not_sink_the_good_one(world):
    world.paper = world.final = faults
    keyed(world, {**CUT, **SIZE})
    world.run("--no-grade", "--fix")
    assert "12.3" in world.video()["cut"] and world.video()["shot_fix"] is None and world.renders() == 2
    told = world.list()
    assert [x["code"] for x in told["fixed"]] == ["dead_air"] and [x["code"] for x in told["left"]] == ["short_shot"]


def test_at_most_four_looks_before_the_video(world):
    world.shapes = ["16x9"]
    codes = ["dead_air", "short_shot", "pickup_level", "lip_sync", "black"]
    world.paper = world.final = lambda args: ([dict(PAUSE, code=c, t0=float(i)) for i, c in enumerate(codes + (["jump"] * 9 if args.get("cut") else []))], [])
    keyed(world, {c: lambda st, i=i: st["cut"].append((12.0 + i / 10, 12.05 + i / 10)) for i, c in enumerate(codes)})
    world.run("--no-grade", "--fix")
    first = next(i for i, (name, cmd) in enumerate(world.commands) if name == "edit_take.py" and "--no-render" not in cmd)
    assert world.names()[:first].count("qa_predict.py") == 4 and world.renders() == 1 and world.video()["cut"] is None


def test_the_second_video_is_made_with_the_half_that_is_good_on_paper(world):
    world.paper = lambda args: (JUMPS if args.get("shot_fix") else [], [])
    world.final = lambda args: ([] if args["pick_gain"] else [LEVEL], []) if args["shot_fix"] else (([] if args["pick_gain"] else [LEVEL]) + [SHORT], [])
    keyed(world, {**SIZE, **GAIN})
    world.run("--no-grade", "--fix")
    assert world.renders() == 4 and world.video()["pick_gain"] == "1=-2.0" and world.video()["shot_fix"] is None
    assert json.loads((world.out / "Talk_take_01_edit.json").read_text())["asked"]["shot_fix"] is None
    assert [x["code"] for x in world.list()["fixed"]] == ["pickup_level"]


GONE = {"code": "dead_air", "why": "The sound could not be read."}


@pytest.mark.parametrize("how", ["second video", "paper", "no list"])
def test_what_the_finished_video_does_not_confirm_is_not_called_fixed(world, how):
    if how == "second video":
        world.final = lambda args: ([], [GONE]) if args["pick_gain"] else ([LEVEL, PAUSE], [])
    else:
        world.paper = pause_until_cut
        world.final = lambda args: ([], [GONE])
    if how == "no list": world.do_qa_edit = lambda cmd: None
    world.run("--no-grade", "--fix")
    told = world.list()
    assert [x["code"] for x in told["fixed"]] == (["pickup_level"] if how == "second video" else [])
    assert len(told["left"]) == 1 and world.video()


def test_another_camera_that_cannot_be_measured_any_more_is_not_better(world):
    lips, two = dict(LEVEL, code="lip_sync"), {"code": "lip_sync", "why": "The second camera's lips could not be read at 0:12.0."}
    one = {"code": "lip_sync", "why": "The main camera's lips could not be read."}
    world.final = lambda args: ([], [two, one]) if args["late_add"] else ([lips], [two])
    world.run("--no-grade", "--fix")
    assert world.video()["late_add"] is None and world.list()["fixed"] == []


def test_the_same_reason_at_another_second_is_no_new_reason(world):
    lips, two = dict(LEVEL, code="lip_sync"), "The second camera's lips could not be read at 0:%s."
    world.final = lambda args: ([], [{"code": "lip_sync", "why": two % "10.5"}]) if args["late_add"] else ([lips], [{"code": "lip_sync", "why": two % "12.0"}])
    world.run("--no-grade", "--fix")
    assert world.video()["late_add"] == "1=0.05"


def test_what_only_the_plan_knows_reaches_the_person(world):
    color = dict(SHORT, code="pickup_color", text="The background does not match.", data={"paper_only": True})
    quiet = {"code": "other", "why": "Very quiet speech could not be looked for.", "paper_only": True}
    dark = {"code": "black", "why": "Shows only in the finished picture."}
    world.paper = lambda args: ([color, dict(PAUSE, data={})], [quiet, dark])
    keyed(world, {})
    world.run("--no-grade", "--fix")
    assert [(x["code"], x["why"]) for x in world.list()["left"]] == [("pickup_color", "It needs you."), ("other", quiet["why"])]


@pytest.mark.parametrize("cut", ["45.6-51.1", "50.000-52.000,12.000-14.500"])
def test_the_persons_cuts_written_another_way_are_no_repair(world, cut):
    world.final = lambda args: ([SHORT], [])
    keyed(world, {})
    world.run("--no-grade", "--fix", "--cut", cut)
    assert world.renders() == 2 and world.video()["cut"] == cut


def test_a_held_file_costs_the_repair_and_not_the_video(world, monkeypatch):
    world.paper = world.final = pause_until_cut

    def held(*args, **kwargs): raise PermissionError(13, "used by another program")
    monkeypatch.setattr(shutil, "copy2", held)
    monkeypatch.setattr("time.sleep", lambda s: None)
    world.run("--no-grade", "--fix")
    assert world.renders() == 2 and len(world.list()["left"]) == 1


def test_a_repair_step_that_stopped_is_said(world):
    world.final = lambda args: ([PAUSE], [])
    world.dies = lambda name, cmd, nth: name == "repair.py"
    world.run("--no-grade", "--fix")
    assert "repairs stopped" in world.list()["left"][0]["why"]


def stopped_in_the_second_video(world):
    """The edit folder as it is on the disk while the second video is made: a program that is ended cleans nothing up."""
    seen, there = [], world.root / "stopped" / "edit_v001"

    def dies(name, cmd, nth):
        if name == "edit_take.py" and "--no-render" not in cmd:
            seen.append(1)
            if len(seen) == 4: shutil.copytree(world.out, there)            # the wide one is made already, the tall one not
    world.dies, world.final = dies, lambda args: ([] if args["pick_gain"] else [LEVEL], [])
    world.run("--no-grade", "--fix")
    world.dies = lambda *a: False
    assert not (there / "Talk_take_01_9x16.mp4").exists() and "-2.0" in (there / "Talk_take_01_16x9.mp4").read_text()
    world.out = there
    return there


def first_video_is_there(world):
    for shape in world.shapes:
        assert world.video(shape)["pick_gain"] is None
        assert json.loads((world.out / ("Talk_take_01_%s_QA.json" % shape)).read_text())["problems"][0]["code"] == "pickup_level"


def test_after_a_stop_the_first_video_can_be_put_back(world):
    there = stopped_in_the_second_video(world)

    def ask():
        with world.monkeypatch.context() as m:
            m.setattr(sys, "argv", [str(world.script), "--put-back", str(there)])
            with pytest.raises(SystemExit) as end: runpy.run_path(str(world.script), run_name="__main__")
        return end.value.code
    assert ask() == 0
    first_video_is_there(world)
    assert not (there / "_build/Talk_take_01/first_video").exists() and ask() == 2


def test_the_studio_puts_the_engines_first_video_back(world):
    """the same list, read by the Studio when it opens a project"""
    from studio.jobs import first_video
    there = stopped_in_the_second_video(world)
    asked = json.loads((there / "_build/Talk_take_01/repairs.json").read_text())["args"]
    assert first_video.bring_back(there) and first_video.bring_back(there); first_video.settle(there); assert not first_video.bring_back(there)
    world.out = there
    first_video_is_there(world)
    assert not (there / "_build/Talk_take_01/first_video").exists() and "pick_gain" not in asked


def test_the_engine_refuses_a_list_that_names_a_file_elsewhere(world):
    there = stopped_in_the_second_video(world); mine = there.parent / "mine.txt"; mine.write_text("mine")
    names = there / "_build/Talk_take_01/first_video/names.json"
    names.write_text(json.dumps({"files": [["../mine.txt", None, False]]}))
    with world.monkeypatch.context() as m:
        m.setattr(sys, "argv", [str(world.script), "--put-back", str(there)])
        with pytest.raises(SystemExit) as end: runpy.run_path(str(world.script), run_name="__main__")
    assert "could not be put back" in str(end.value.code) and mine.read_text() == "mine"


def test_the_next_start_puts_the_first_video_back(world, capsys):
    there = stopped_in_the_second_video(world)
    plan = there / "Talk_take_01_edit.json"
    plan.write_text(json.dumps(dict(json.loads(plan.read_text()), mine=1)))         # changed by hand after the stop
    world.run("--no-grade", "--plan-only")
    first_video_is_there(world)
    assert "back in its place" in capsys.readouterr().out and json.loads(plan.read_text())["mine"] == 1


def test_a_stop_before_a_file_moved_leaves_it_alone(world):
    there = stopped_in_the_second_video(world)
    folder = there / "_build/Talk_take_01/first_video"
    names = json.loads((folder / "names.json").read_text())
    [there_] = [t for name, t, _ in names["files"] if name == "Talk_take_01_16x9.mp4"]
    os.replace(folder / there_, there / "Talk_take_01_16x9.mp4")
    world.run("--no-grade", "--plan-only")
    first_video_is_there(world)
