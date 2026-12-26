"""What a person can pick from a review: words, pauses, shots, the level of a line read again, the second camera's light.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from types import ModuleType, SimpleNamespace

import pytest

import studio.jobs
from studio.jobs import analysis_cache, review_fixes, review_plan, timeline
from test_review_fixes import put

FPS = 30
TEXT = "one two three four. five six seven eight. nine ten eleven twelve. more words to say here. then the last line."


def stand_in():
    """word_cuts.py as far as these pages use it, until the real one is here"""
    mod = ModuleType("studio.jobs.word_cuts")

    def load(folder, stem):
        plan = json.loads((Path(folder) / f"{stem}_edit.json").read_text(encoding="utf-8"))
        words = json.loads((Path(folder) / "_build" / stem / "words.json").read_text(encoding="utf-8"))["words"]
        gone = lambda w: any(c[0] <= w["t0"] and w["t1"] <= c[1] for c, y in zip(plan["cuts"], plan["cut_why"]) if y == "asked")
        return SimpleNamespace(rows=[SimpleNamespace(text=w["w"], t0=w["t0"], t1=w["t1"], state="cut" if gone(w) else "kept", source="aligned", ok=w.get("cut_ok", True)) for w in words])

    def cut_for(words, first, last):
        rows = words.rows[first:last + 1]
        return SimpleNamespace(t0=rows[0].t0 - .1, t1=rows[-1].t1 + .1, text=" ".join(r.text for r in rows), safe=all(r.ok for r in rows), why="")

    mod.load, mod.cut_for = load, cut_for
    mod.removed_text = lambda words, a, b: " ".join(r.text for r in words.rows if a <= (r.t0 + r.t1) / 2 <= b)
    mod.check_wording = lambda words, t, lines: (len(lines) <= 2 and all(0 < len(s) <= 46 for s in lines), "")
    return mod


try:
    from studio.jobs import word_cuts  # noqa: F401
except ImportError:
    @pytest.fixture(autouse=True)
    def words_module(monkeypatch):
        mod = stand_in()
        monkeypatch.setitem(sys.modules, "studio.jobs.word_cuts", mod)
        monkeypatch.setattr(studio.jobs, "word_cuts", mod, raising=False)


def spoken():
    """A word every half second from second 1, a pause of 2 s after each sentence"""
    out, t = [], 1.0
    for w in TEXT.split():
        out.append({"w": w, "t0": round(t, 3), "t1": round(t + .3, 3), "sure": .9, "cut_ok": True, "edge_ok": [True, True], "from": "aligned"})
        t += .5 + 2 * w.endswith(".")
    return out


def plan_of(root, folder, cam2=True, pickup=True):
    # sentences: 1-2.8, 5-6.8, 9-10.8, 13-15.3, 17.5-19.3 (about)
    words, stem = spoken(), "Talk_take_01"
    s = [w["t0"] for i, w in enumerate(words) if i == 0 or words[i - 1]["w"].endswith(".")]
    e = [w["t1"] for w in words if w["w"].endswith(".")]
    face, face2 = [960, 500, 300], [900, 480, 280]
    cuts, why = [[e[0] + .3, s[1] - .35], [e[1] + .3, s[2] - .35]], ["pause", "pause"]
    shots = [dict(t0=.7, t1=cuts[0][0], size="wide", cam=1, face=face), dict(t0=cuts[0][1], t1=cuts[1][0], size="medium", cam=2 if cam2 else 1, face=face2 if cam2 else face)]
    plan = dict(take=str(root / "takes" / (stem + ".mp4")), fps=FPS, size=[1920, 1080], picture=[0, 0, 1920, 1080], picture_late=0.0, start=.7, end=round(e[4] + 1, 3), srt_start=.7,
                srt=str(folder / (stem + ".srt")), words=str(folder / "_build" / stem / "words.json"))
    if pickup:
        a, b = round(e[2] + .9, 3), round(e[3] + .4, 3)
        plan["pickups"] = [dict(file=str(root / "takes/again.mp4"), t0=a, t1=b, p0=2.0, p1=2.0 + b - a, fps=FPS, size=[1920, 1080], picture=[0, 0, 1920, 1080], picture_late=0.0, face=face, map=[])]
        cuts.append([a, b])
        why.append("pickup")
        shots += [dict(t0=cuts[1][1], t1=a, size="wide", cam=1, face=face), dict(t0=a, t1=b, size="medium", cam=1, pick=0, face=face), dict(t0=b, t1=plan["end"], size="wide", cam=1, face=face)]
    else:
        shots += [dict(t0=cuts[1][1], t1=plan["end"], size="wide", cam=1, face=face)]
    if cam2:
        plan["cam2"] = dict(file=str(root / "takes/cam2.mp4"), fps=FPS, lag=0.0, picture_late=0.0, size=[1920, 1080], gain=[1, 1, 1])
    snap = lambda t: review_plan.on_frame(plan, t)
    for c in cuts: c[:] = map(snap, c)
    for x in shots + plan.get("pickups", []): x.update(t0=snap(x["t0"]), t1=snap(x["t1"]))
    plan["start"], plan["end"] = snap(plan["start"]), snap(plan["end"])
    plan.update(cuts=cuts, cut_why=why, shots=shots)
    return plan


def describe(root, folder, plan, shape, args=None, own=()):
    """What edit_take.py would write for this plan (docs/EDIT_DESCRIPTION.md), and the light beside the graded picture"""
    args, stem = args or {}, "Talk_take_01"
    size = [1920, 1080] if shape == "16x9" else [1080, 1920]
    parts, rec, last = [], 0, None
    lift = float(args.get("cam2_lift", 1))
    graded = str(folder / f"{stem}_cam2_graded_x.mp4")
    for p in review_plan.pictures(plan):
        shot = plan["shots"][p["shot"]]
        n = round(p["t1"] * FPS) - round(p["t0"] * FPS)
        scale = {"wide": 1.0, "medium": 1.38, "close": 1.6}[shot["size"]] * (1 if shape == "16x9" else 1.9)
        soft = dict(n=shot.get("soft", 5)) if shot.get("join") and p["opens"] and last is not None and p["kind"] != "pick" and "pick" not in plan["shots"][last] else None
        parts.append(dict(id="p%03d" % len(parts), kind=p["kind"], src="x.mp4", graded=graded if p["kind"] == "cam2" else None, n=n, src_fps=FPS, rec=rec, frames=9999, size=shot["size"],
                          scale=scale, cx=shot["face"][0], cy=shot["face"][1], W=1920, H=1080, soft=soft, color=None, **{"in": round(p["t0"] * FPS)}))
        rec, last = rec + n, p["shot"]
    segs, sound, at = [], [], 0
    gains = review_fixes._numbers(args.get("pick_gain"))
    for p in review_plan.pieces(plan):
        n = (round(p["t1"] * FPS) - round(p["t0"] * FPS)) * 48000 // FPS
        gap = [plan["pickups"][p["pickup"]][k] for k in ("t0", "t1")] if p["kind"] == "pick" else None
        segs.append([p["kind"], p["t0"], p["t1"], p["pickup"], gap, p["at"]])
        sound.append(dict(kind=p["kind"], src="x", s0=p["t0"], s1=p["t1"], at=at, n=n, gain_db=1.5 + gains.get(p["pickup"] + 1, 0) if p["kind"] == "pick" else 0.0, eq=[], lead=0, tail=0))
        at += n
    data = dict(version=2, shape=shape, rate=[FPS, 1], fps=FPS, frame=size, total_frames=rec, parts=parts, segs=segs, soft=[dict(p["soft"], rec=p["rec"]) for p in parts if p["soft"]],
                sound=dict(rate=48000, pieces=sound, voice_final="v.wav", voice_kind="made"))
    account, cues = timeline.parse(dict(data, captions=None)), []
    group = []
    for w in spoken():
        t = account.to_edit(w["t0"] + .001)
        pick = next((p for p in plan.get("pickups", []) if p["t0"] <= w["t0"] < p["t1"]), None)
        if pick: t = next(p.at for p in account.pieces if p.kind == "pick") + w["t0"] - pick["t0"]
        if t is not None: group.append((t, w))
        if w["w"].endswith(".") and group:
            cues.append(dict(t0=round(group[0][0], 3), t1=round(group[-1][0] + .4, 3), lines=[" ".join(g["w"] for _, g in group)], take=group[0][1]["t0"]))
            group = []
    for c in own:
        for q in cues:
            if abs(q["take"] - c["t"]) < .3: q["lines"] = list(c["lines"])
    put(folder / f"_build/{stem}_{shape}_segs.json", dict(data, captions=dict(cues=cues, burned=shape == "9x16")))
    put(Path(graded + ".json"), dict(gain=[round(lift, 3)] * 3, tweak=args.get("look_tweak", "")))
    return timeline.load(folder / f"_build/{stem}_{shape}_segs.json")


def make(root, findings, shapes=("16x9", "9x16"), extra=None, facts=None, args=None, change=None, **kind):
    """A finished, reviewed version -> (its entry in the project, its plan, its description)"""
    stem, folder = "Talk_take_01", root / "edit_v001"
    plan = plan_of(root, folder, **kind)
    if change: change(plan)
    put(root / "takes" / (stem + ".mp4"), "take")
    put(folder / f"_build/{stem}/words.json", dict(version=2, words=spoken(), repeats=[]))
    put(folder / f"{stem}_edit.json", plan)
    if args: put(folder / f"_build/{stem}/repairs.json", dict(version=1, args=args))
    for shape in shapes:
        put(folder / f"{stem}_{shape}.mp4", "video")
        account = describe(root, folder, plan, shape, args)
        quiet = [[p, q] for p, q in zip([c["t0"] + .3 for c in account.cues], [c["t0"] for c in account.cues[1:]])]
        ends = [[a["t1"] - .1, b["t0"]] for a, b in zip(account.cues, account.cues[1:])]
        put(folder / f"{stem}_{shape}_QA.json", dict(pauses=[g for g in ends if g[1] - g[0] >= .6] or quiet))
    params = dict(take=f"takes/{stem}.mp4", out="edit_v001", source="outside", shapes=list(shapes), **{"look": "none", **(extra or {})})
    put(root / "jobs/base/job.json", dict(kind="make_video", status="done", params=params))
    files = [root / f for f in analysis_cache.pickup_files(params)]
    for f in files: put(f, "again")
    put(root / "jobs/base/analysis_inputs.json", analysis_cache.inputs(root / params["take"], files))
    rnd = folder / "review/round_1"
    put(rnd / "facts.json", dict(facts or {}, video=f"{stem}_{shapes[0]}.mp4"))
    put(rnd / "findings.json", dict(findings=findings(account) if callable(findings) else findings))
    entry = dict(folder="edit_v001", status="done", take=params["take"], job="base", videos={s: dict(file=f"edit_v001/{stem}_{s}.mp4") for s in shapes}, reviews=[dict(round="edit_v001/review/round_1")])
    put(root / "project.json", dict(kept_edit="edit_v001", edits=[entry]))
    return entry, plan, account


def engine(root, review, choices, spoil=None):
    """The new version as make_video makes it: the plan carried over, the changes written, then the engine. `spoil`: a mistake"""
    old, new, stem = root / "edit_v001", root / "edit_v002", "Talk_take_01"
    shutil.rmtree(new, ignore_errors=True)
    put(new / f"{stem}_edit.json", json.loads((old / f"{stem}_edit.json").read_text(encoding="utf-8")))
    fixes = json.loads(Path(review_fixes.write(new, review, choices)).read_text(encoding="utf-8"))
    (new / f"_build/{stem}_log.txt").parent.mkdir(parents=True, exist_ok=True)
    (new / f"_build/{stem}_log.txt").write_text("PLAN keeping the plan you changed by hand\n", encoding="utf-8")
    plan = json.loads((new / f"{stem}_edit.json").read_text(encoding="utf-8"))
    args = review_fixes._args(new, stem)
    if spoil: spoil(plan, args, fixes)
    for shape in review.params["shapes"]:
        describe(root, new, plan, shape, args, fixes["captions"])
    return new


def pick(root, entry, word):
    """The one choice whose title says this -> (review, [choice])"""
    shutil.rmtree(root / "edit_v002", ignore_errors=True)
    review = review_fixes.load(root, entry)
    [i] = [i for i, c in review.choices.items() if word in c.title]
    params = review.request([i], "edit_v002")
    assert params["review_selection"]["selected"] == [i]
    return review_fixes.resolve(root, params)


def cut_finding(account):
    t = next(c["t0"] for c in account.cues if "nine" in c["lines"][0])
    return [dict(group="yes", t0=t, action=dict(type="cut", t0=t + .45, t1=t + 1.4), what="Drop two words")]


@pytest.mark.parametrize("shapes", [("16x9",), ("9x16",), ("16x9", "9x16")])
def test_words_are_cut_only_as_shown_and_the_cut_is_proved(tmp_path, shapes):
    entry, plan, _ = make(tmp_path, cut_finding, shapes)
    review, [choice] = pick(tmp_path, entry, "Cut these words")
    assert choice.before == "ten eleven"
    new = engine(tmp_path, review, [choice])
    after = json.loads((new / "Talk_take_01_edit.json").read_text(encoding="utf-8"))
    assert len(after["cuts"]) == len(plan["cuts"]) + 1 and all(c in after["cuts"] for c in plan["cuts"])
    assert after["pickups"] == plan["pickups"] and after["shots"][1] == plan["shots"][1]
    review_fixes.verify(new, review, [choice])


@pytest.mark.parametrize("mistake, says", [
    (lambda plan, args, fixes: (plan["cuts"][0].__setitem__(0, 2.8), plan["shots"][0].update(t1=2.8)), "sound"),
    (lambda plan, args, fixes: plan["shots"][0].update(size="close"), "size"),
    (lambda plan, args, fixes: plan["shots"][0].update(face=[700, 500, 300]), "framing")])
def test_a_change_nobody_picked_is_named(tmp_path, mistake, says):
    entry, _, _ = make(tmp_path, cut_finding, pickup=False)
    review, chosen = pick(tmp_path, entry, "Cut these words")
    with pytest.raises(review_fixes.MissingAdjustment, match=says):
        review_fixes.verify(engine(tmp_path, review, chosen, mistake), review, chosen)


def test_captions_that_still_show_cut_words_are_named(tmp_path):
    entry, _, _ = make(tmp_path, cut_finding)
    review, chosen = pick(tmp_path, entry, "Cut these words")
    new = engine(tmp_path, review, chosen)
    file = new / "_build/Talk_take_01_16x9_segs.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data["captions"]["cues"][0]["lines"] = ["one two four."]
    put(file, data)
    with pytest.raises(review_fixes.MissingAdjustment, match="missing from the captions"):
        review_fixes.verify(new, review, chosen)


def test_no_cut_where_nobody_measured_the_words_or_with_a_voice_file(tmp_path):
    entry, _, _ = make(tmp_path, cut_finding, extra=dict(voice="voice/mine.wav"))
    assert not review_fixes.load(tmp_path, entry).choices
    words = spoken()
    for w in words: w.update(cut_ok=False, edge_ok=[False, False])
    entry, _, _ = make(tmp_path / "b", cut_finding)
    put(tmp_path / "b/edit_v001/_build/Talk_take_01/words.json", dict(version=2, words=words, repeats=[]))
    assert not review_fixes.load(tmp_path / "b", entry).choices


@pytest.mark.parametrize("title, stays", [("0.65", .65), ("0.3 s", .3)])
def test_a_pause_gets_shorter_and_keeps_every_word(tmp_path, title, stays):
    # the pause after the third sentence, with no cut in it
    ask = lambda account: [dict(group="auto", action=dict(type="trim_pause", t=next(c["t1"] for c in account.cues if "nine" in c["lines"][0]) + .8), what="Long pause")]
    entry, plan, account = make(tmp_path, ask, pickup=False)
    review = review_fixes.load(tmp_path, entry)
    assert [d.title for d in review.decisions][0].startswith("Pause at")
    review, [choice] = pick(tmp_path, entry, title)
    new = engine(tmp_path, review, [choice])
    review_fixes.verify(new, review, [choice])
    shorter = timeline.load(new / "_build/Talk_take_01_16x9_segs.json")
    said = lambda a: [w for c in a.cues for line in c["lines"] for w in line.split()]
    assert said(shorter) == said(account) and account.seconds - shorter.seconds == pytest.approx(2.2 - stays, abs=.1)


def test_a_cut_is_put_back(tmp_path):
    ask = lambda account: [dict(group="auto", action=dict(type="uncut", t=account.pieces[1].at), what="Give it back")]
    entry, plan, account = make(tmp_path, ask)
    review, [choice] = pick(tmp_path, entry, "Put the pause back")
    new = engine(tmp_path, review, [choice])
    review_fixes.verify(new, review, [choice])
    assert timeline.load(new / "_build/Talk_take_01_16x9_segs.json").cuts() == account.cuts()[1:]


def test_words_that_come_back_are_shown(tmp_path):
    ask = lambda account: [dict(group="yes", action=dict(type="uncut", t=account.pieces[2].at), what="Give it back")]
    entry, _, _ = make(tmp_path, ask, pickup=False, change=lambda plan: review_plan.cut(plan, 5.4, 6.4))
    review, [choice] = pick(tmp_path, entry, "Put these words back")
    assert choice.after == "six seven"
    review_fixes.verify(engine(tmp_path, review, [choice]), review, [choice])


def test_framing_with_a_second_camera_and_a_line_read_again(tmp_path):
    ask = lambda account: [dict(group="auto", action=dict(type="shot_size", t=.5, size="close"), what="Closer"),
                           dict(group="auto", action=dict(type="shot_size", t=.5, size="wide"), what="It is wide already"),
                           dict(group="auto", action=dict(type="shot_size", t=.5, size="giant"), what="No such size")]
    entry, plan, _ = make(tmp_path, ask)
    review, [choice] = pick(tmp_path, entry, "Close shot")
    assert len(review.choices) == 1
    new = engine(tmp_path, review, [choice])
    assert [s["size"] for s in json.loads((new / "Talk_take_01_edit.json").read_text(encoding="utf-8"))["shots"]] == ["close"] + [s["size"] for s in plan["shots"][1:]]
    review_fixes.verify(new, review, [choice])
    with pytest.raises(review_fixes.MissingAdjustment, match="size"):
        review_fixes.verify(engine(tmp_path, review, [choice], lambda plan, args, fixes: plan["shots"][0].update(size="wide")), review, [choice])


def test_a_join_in_a_tall_video_has_choices(tmp_path):
    ask = lambda account: [dict(group="person", action=dict(type="none"), t0=account.pieces[1].at, t1=account.pieces[1].at, what="Jump at this cut")]
    same = lambda plan: plan["shots"][1].update(size="wide")
    entry, _, _ = make(tmp_path, ask, ("9x16",), cam2=False, pickup=False, change=same)
    for title in ("Dissolve", "Medium shot"):
        review, chosen = pick(tmp_path, entry, title)
        review_fixes.verify(engine(tmp_path, review, chosen), review, chosen)
    review, chosen = pick(tmp_path, entry, "Dissolve")
    with pytest.raises(review_fixes.MissingAdjustment, match="dissolve"):
        review_fixes.verify(engine(tmp_path, review, chosen, lambda plan, args, fixes: plan["shots"][1].pop("join")), review, chosen)


def test_new_caption_words_in_both_shapes(tmp_path):
    ask = lambda account: [dict(group="yes", action=dict(type="caption_text", t=account.cues[1]["t0"], text="five six\nseven ate."), what="Wrong word"),
                           dict(group="yes", action=dict(type="caption_text", t=account.cues[0]["t0"], text="x" * 60), what="Too long")]
    entry, _, _ = make(tmp_path, ask)
    review, [choice] = pick(tmp_path, entry, "New words")
    assert len(review.choices) == 1 and choice.before == "five six seven eight." and choice.after == "five six\nseven ate."
    new = engine(tmp_path, review, [choice])
    assert json.loads((new / "review_fixes.json").read_text(encoding="utf-8"))["captions"] == [dict(choice.caption, words=True)]
    review_fixes.verify(new, review, [choice])
    with pytest.raises(review_fixes.MissingAdjustment, match="captions"):
        review_fixes.verify(engine(tmp_path, review, [choice], lambda plan, args, fixes: fixes.update(captions=[])), review, [choice])


def test_the_level_of_a_line_read_again(tmp_path):
    ask = lambda account: [dict(group="auto", action=dict(type="gain_span", t0=account.pieces[3].at, t1=account.pieces[4].at, db=9), what="Too quiet"),
                           dict(group="auto", action=dict(type="gain_span", t0=.2, t1=1.5, db=2), what="Not a line read again")]
    entry, _, _ = make(tmp_path, ask, args={"pick_gain": "1=+1.0", "join": "3.00"})
    review, [choice] = pick(tmp_path, entry, "louder")
    assert len(review.choices) == 1 and choice.gain == (1, 6)                      # 9 dB asked, 6 at most
    new = engine(tmp_path, review, [choice])
    assert review_fixes._args(new, "Talk_take_01") == {"pick_gain": "1=+7.0", "join": "3.00"}
    review_fixes.verify(new, review, [choice])
    with pytest.raises(review_fixes.MissingAdjustment, match="level"):
        review_fixes.verify(engine(tmp_path, review, [choice], lambda plan, args, fixes: args.update(pick_gain="1=+1.0")), review, [choice])


def test_the_light_of_the_second_camera_is_bounded(tmp_path):
    ask = [dict(group="auto", action=dict(type="cam2_tweak", slider="Exposure", value=9.0), what="Too dark"), dict(group="auto", action=dict(type="cam2_tweak", slider="Tint", value=9.0), what="Green")]
    entry, _, _ = make(tmp_path, ask, facts=dict(look_sliders={"Exposure": 0.0}), args={"cam2_lift": 1.3})
    review = review_fixes.load(tmp_path, entry)
    assert [round(1.3 * c.lift, 2) for c in review.choices.values()] == [1.4]
    review, chosen = pick(tmp_path, entry, "brighter")
    new = engine(tmp_path, review, chosen)
    review_fixes.verify(new, review, chosen)
    with pytest.raises(review_fixes.MissingAdjustment, match="light"):
        review_fixes.verify(engine(tmp_path, review, chosen, lambda plan, args, fixes: args.update(cam2_lift=1.3)), review, chosen)


def test_two_changes_of_one_place_are_refused_and_two_places_go_together(tmp_path):
    def ask(account):
        t = account.cues[2]["t0"]
        return [*cut_finding(account), dict(group="yes", action=dict(type="caption_text", t=t, text="Nine and twelve."), what="Reword"),
                dict(group="yes", action=dict(type="caption_text", t=account.cues[0]["t0"], text="One, two, three, five."), what="Reword"), cut_finding(account)[0]]
    entry, _, _ = make(tmp_path, ask)
    review = review_fixes.load(tmp_path, entry)
    cut = next(i for i, c in review.choices.items() if c.cut)
    near, far = [next(i for i, c in review.choices.items() if c.after.startswith(w)) for w in ("Nine", "One")]
    with pytest.raises(ValueError, match="same place"):
        review.request([cut, near], "edit_v002")
    review, chosen = review_fixes.resolve(tmp_path, review.request([cut, far], "edit_v002"))
    review_fixes.verify(engine(tmp_path, review, chosen), review, chosen)
    # two reviewers asked for one cut: one decision
    assert sum(any(review.choices[o].cut for o in d.options) for d in review.decisions) == 1


def test_all_the_settings_of_a_version_can_be_reviewed(tmp_path):
    from studio.jobs import api
    extra = dict(pauses="tidy", fix=True, cuts=["1.0-1.2"], pickups=["12-14=takes/again.mp4"], caption_words=[dict(t=1.0, lines=["One two"])])
    entry, _, _ = make(tmp_path, cut_finding, extra=extra)
    review, _ = pick(tmp_path, entry, "Cut these words")
    assert review.params["cuts"] == ["1.0-1.2"] and set(extra) <= review_fixes.PARAMS and set(api.PARAMS["make_video"][1]) <= review_fixes.PARAMS | {"review_selection"}


def test_an_order_from_a_reviewer_is_never_passed_through(tmp_path):
    wild = [dict(group="auto", action=a, what="x") for a in (
        dict(type="cut", t0="0", t1=9), dict(type="cut", t0=5, t1=2), dict(type="cut", t0=float("inf"), t1=1), dict(type="trim_pause", t=None), dict(type="uncut", t=[1]),
        dict(type="caption_text", t=1, text=["a"]), dict(type="gain_span", t0=0, t1=1, db="loud"), dict(type="cam2_tweak", slider="Exposure", value="9"), dict(type="shot_size", t=1, size=7), dict(type="run", cmd="x"))]
    entry, _, _ = make(tmp_path, wild)
    assert not review_fixes.load(tmp_path, entry).choices
    # a finding another reviewer overruled, or one outside its reviewer's work, offers nothing
    entry, _, _ = make(tmp_path / "b", lambda a: [dict(cut_finding(a)[0], group=g) for g in ("overruled", "lane", "repeat", "person")])
    assert not review_fixes.load(tmp_path / "b", entry).choices


# ---- the plan itself
def test_a_cut_across_shots_keeps_the_others(tmp_path):
    plan = plan_of(tmp_path, tmp_path, cam2=False, pickup=False)
    before = deepcopy(plan)
    review_plan.cut(plan, 5.6, 9.6)                       # from inside the second shot into the third, over the cut between them
    assert len(plan["cuts"]) == 2 and plan["cut_why"] == ["pause", "asked"]
    assert plan["shots"][0] == before["shots"][0] and [s["t0"] for s in plan["shots"]][1:] == [before["shots"][1]["t0"], 9.6]
    review_plan.restore(plan, *plan["cuts"][1])
    assert plan["cuts"] == before["cuts"][:1] and plan["shots"][2]["t0"] == 5.6


def test_a_cut_inside_a_shot_is_hidden_and_a_short_rest_blends(tmp_path):
    plan = plan_of(tmp_path, tmp_path, cam2=False, pickup=False)
    long = deepcopy(plan)
    review_plan.cut(long, 13.5, 14.4)
    assert [s["size"] for s in long["shots"]] == ["wide", "medium", "wide", "medium"]
    review_plan.cut(plan, 9.4, 10.2)                      # the first half would be under 3 s
    assert plan["shots"][3]["join"] and plan["shots"][3]["size"] == plan["shots"][2]["size"] and plan["shots"][3]["soft"] == 5


def test_a_line_read_again_and_the_whole_video_are_never_cut(tmp_path):
    plan = plan_of(tmp_path, tmp_path)
    for a, b in ((plan["pickups"][0]["t0"] - .1, plan["pickups"][0]["t0"] + .2), (-1, 2), (plan["end"] - 1, plan["end"] + 1)):
        with pytest.raises(review_plan.Impossible):
            review_plan.cut(deepcopy(plan), a, b)


def test_the_text_a_person_reads_is_plain():
    for file in ("review_fixes.py", "review_plan.py"):
        assert "\u2014" not in Path(review_fixes.__file__).with_name(file).read_text(encoding="utf-8")


def test_words_put_back_or_cut_in_a_review_hold_for_the_next_version(tmp_path):
    from studio.rooms import changes
    ask = lambda a: [dict(group="yes", action=dict(type="uncut", t=a.pieces[2].at), what="Give it back")]
    entry, _, _ = make(tmp_path, ask, pickup=False, change=lambda p: review_plan.cut(p, 5.4, 6.4), extra=dict(cuts=["0.900-1.200", "5.380-6.420"]))
    review, [choice] = pick(tmp_path, entry, "Put these words back")
    new = engine(tmp_path, review, [choice])
    params = review.request([0], "edit_v002")
    assert params["cuts"] == ["0.900-1.200", "5.380-6.420"]                      # the plan was made with these
    p = SimpleNamespace(path=lambda f: str(tmp_path / f))
    now = changes.in_force(p, dict(folder="edit_v002", options=params))
    assert now["cuts"] == ["0.900-1.200"] and changes.in_force(p, dict(folder="edit_v001", options=params)) == params
    review_fixes._write_cuts(new, SimpleNamespace(params=params, folder="edit_v002"), [SimpleNamespace(back=None, cut=(9.0, 9.5, "asked"))])
    assert analysis_cache.cuts_now(new) == ["0.900-1.200", "9.000-9.500"]


@pytest.mark.parametrize("change", ["old camera", "old reading", "moved", None])
def test_a_review_offers_nothing_that_would_be_refused(tmp_path, change):
    root = tmp_path / "p"
    entry, _, _ = make(root, cut_finding, extra=dict(pickups=["12-14=takes/again.mp4"]))
    saved = root / "jobs/base/analysis_inputs.json"
    if change == "old camera": put(saved, None)
    if change == "old reading": put(saved, {k: v for k, v in json.loads(saved.read_text()).items() if k != "pickups"})
    if change == "moved": root = root.rename(tmp_path / "renamed")
    review = review_fixes.load(root, entry)
    assert bool(review.choices) is (change is None) and ("Make a new version first" in review.note) is (change is not None)
    assert review.findings


# ---- what a real review asked for and could not get (Dec 26, 2026)
def one_camera(plan):
    """Wide, medium and close follow each other on one camera, and the picture only changes size at 5.9: nothing is cut there"""
    first, second, last = plan["shots"]
    first["t1"], second["size"] = plan["cuts"][0][0], "medium"
    cut = second["t1"]
    middle = review_plan.on_frame(plan, 5.9)
    plan["shots"] = [first, dict(second, t1=middle), dict(second, t0=middle, t1=cut, size="close"), last]


def test_sizes_that_only_go_together_are_offered_together(tmp_path):
    def ask(account):
        a, b = account.pieces[1].at + .2, account.pieces[1].at
        return [dict(group="auto", t0=b, action=dict(type="shot_size", t=a, size="wide"), what="This cut jumps"),
                dict(group="auto", t0=0, action=dict(type="shot_size", t=.5, size="medium"), what="Then this one changes too")]
    entry, plan, _ = make(tmp_path, ask, cam2=False, pickup=False, change=one_camera)
    review = review_fixes.load(tmp_path, entry)
    [decision] = review.decisions
    assert len(decision.rows) == 2 and [review.choices[o].title for o in decision.options] == ["2 shots change size together"]
    review, [choice] = review_fixes.resolve(tmp_path, review.request(decision.options, "edit_v002"))
    assert "Wide shot" in choice.before and "Medium shot" in choice.after
    new = engine(tmp_path, review, [choice])
    assert [s["size"] for s in json.loads((new / "Talk_take_01_edit.json").read_text(encoding="utf-8"))["shots"]] == ["medium", "wide", "close", "wide"]
    review_fixes.verify(new, review, [choice])


def test_a_shot_never_takes_the_size_of_the_shot_beside_it(tmp_path):
    """The Studio offered "Close shot" beside a close shot. It was picked, and the check then called it a jump."""
    plan = plan_of(tmp_path, tmp_path, cam2=False, pickup=False)
    one_camera(plan)
    for i, size in ((1, "close"), (2, "medium"), (0, "medium")):
        with pytest.raises(review_plan.Impossible): review_plan.resize(deepcopy(plan), i, size)
    review_plan.resize(plan, 0, "close")
    ask = lambda account: [dict(group="auto", t0=account.pieces[1].at, action=dict(type="shot_size", t=account.pieces[1].at + .2, size="wide"), what="This cut jumps")]
    entry, _, _ = make(tmp_path / "b", ask, cam2=False, pickup=False, change=one_camera)
    assert not [c.title for c in review_fixes.load(tmp_path / "b", entry).choices.values() if c.shot and c.shot[1:] == ("size", "close")]


def test_the_size_asked_for_stands_first_at_the_cut_it_is_about(tmp_path):
    def ask(account):
        t = account.pieces[1].at
        return [dict(group="auto", t0=t, action=dict(type="shot_size", t=t, size="medium"), what="The cut repeats the close shot")]
    same = lambda plan: plan["shots"][1].update(size="wide")
    entry, _, account = make(tmp_path, ask, ("9x16",), cam2=False, pickup=False, change=same)
    review = review_fixes.load(tmp_path, entry)
    [decision] = review.decisions
    titles = [review.choices[o].title for o in decision.options]
    assert titles[0] == "Medium shot" and len(titles) == len(set(titles)) and decision.title == "Cut at " + review_fixes._clock(account.pieces[1].at)


def test_the_colorists_order_can_be_picked_and_is_bounded(tmp_path):
    ask = [dict(group="auto", action=dict(type="look_tweak", slider=s, value=v), what="Too dark") for s, v in
           (("Blacks", -10), ("Highlights", -30), ("Clarity", 16), ("Vignette", 5), ("Contrast", "9"), ("Exposure", float("nan")))]
    entry, _, _ = make(tmp_path, ask, extra=dict(look="style:dramatic", look_version=2), facts=dict(look_sliders={"Blacks": -30, "Highlights": -18, "Clarity": 16, "Vignette": 0, "Contrast": 54, "Exposure": 0}),
                       args={"look_tweak": "Highlights=-18.0", "cam2_lift": 1.1})
    review = review_fixes.load(tmp_path, entry)
    assert [c.look for c in review.choices.values()] == [("Blacks", -15), ("Highlights", -30)]
    assert "asked for -10" in review.choices[0].detail and review.choices[0].title == "Lighter black areas"
    review, chosen = review_fixes.resolve(tmp_path, review.request([0, 1], "edit_v002"))
    new = engine(tmp_path, review, chosen)
    assert review_fixes._args(new, "Talk_take_01") == {"look_tweak": "Blacks=-15,Highlights=-30", "cam2_lift": 1.1}
    review_fixes.verify(new, review, chosen)
    with pytest.raises(review_fixes.MissingAdjustment, match="look"):
        review_fixes.verify(engine(tmp_path, review, chosen, lambda plan, args, fixes: args.update(look_tweak="Highlights=-30")), review, chosen)
    entry, _, _ = make(tmp_path / "b", ask, facts=dict(look_sliders={"Blacks": -30}))                # no style: nothing to move
    assert not review_fixes.load(tmp_path / "b", entry).choices


def test_no_preview_offers_the_size_of_the_shot_after_it(tmp_path):
    def three(plan):
        one_camera(plan); plan["shots"][1]["size"], plan["shots"][2]["size"] = "wide", "medium"
    ask = lambda account: [dict(group="person", action=dict(type="none"), t0=account.pieces[1].at, t1=account.pieces[1].at, what="Jump at this cut")]
    entry, plan, _ = make(tmp_path, ask, ("16x9",), cam2=False, pickup=False, change=three)
    sizes = lambda review: [c.join.proposed.size if c.join else c.shot[2] for c in review.choices.values() if c.join or c.shot[1] == "size"]
    assert "medium" not in sizes(review_fixes.load(tmp_path, entry))
    data = json.loads((tmp_path / "edit_v001/_build/Talk_take_01_16x9_segs.json").read_text(encoding="utf-8"))
    at = data["parts"][1]["rec"] / FPS
    from studio.jobs import review_picture
    assert "medium" not in [j.proposed.size for j in review_picture.alternatives(plan, data, at)]
    plan["shots"][2]["size"] = "close"; data["parts"][2]["size"] = "close"
    assert "medium" in [j.proposed.size for j in review_picture.alternatives(plan, data, at)]


def test_one_picture_size_is_never_changed_by_an_expert(tmp_path):
    ask = [dict(group="auto", action=dict(type="shot_size", t=t, size=z), what="x") for t, z in ((.5, "medium"), (2.5, "close"))]
    def one(plan):
        plan["one_size"] = True
        for s in plan["shots"]: s["size"] = "wide"
    entry, _, _ = make(tmp_path, ask, cam2=False, pickup=False, change=one)
    assert all(c.join and c.join.proposed.size == "wide" for c in review_fixes.load(tmp_path, entry).choices.values())      # a dissolve is no other size


def test_an_older_look_offers_only_what_reaches_both_cameras(tmp_path):
    ask = [dict(group="auto", t0=t, action=dict(type="look_tweak", slider=s, value=v), what="x") for t, s, v in ((1, "Contrast", 60), (2, "Contrast", 40), (3, "Exposure", .2))]
    facts = dict(look_sliders={"Contrast": 54, "Exposure": 0})
    entry, _, _ = make(tmp_path, ask, extra=dict(look="style:dramatic"), facts=facts)
    assert [c.look[0] for c in review_fixes.load(tmp_path, entry).choices.values()] == ["Exposure"]
    entry, _, _ = make(tmp_path / "b", ask, extra=dict(look="style:dramatic", look_version=2), facts=facts)
    review = review_fixes.load(tmp_path / "b", entry)
    assert "Contrast at 0:01.00" in [d.title for d in review.decisions]
    with pytest.raises(ValueError): review.request([0, 1], "edit_v002")
