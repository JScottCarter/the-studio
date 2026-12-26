"""Carry a completed plan, or only the analysis under it, into a new edit, without linking writable files. The pictures
that the look was drawn on are the exception: they are large, and every step replaces such a file and never writes into it.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from studio.faces.track_face import which_detector


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _stat(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def pickup_files(params):
    """The recordings of lines read again, in the order given, relative to the project."""
    files = [p.partition("=")[2].strip() for p in params.get("pickups") or [] if isinstance(p, str)]
    return [re.sub(r"@[\d.]+-[\d.]+$", "", f) for f in files]


def inputs(take, pickups=()):
    """Every file the analysis reads. The same script and camera conventions as plan_edit.py. What an edit does not have
    is left out, so the lists of older versions still match."""
    stem = re.sub(r"_take_?\d+$", "", take.stem)
    script = take.parent.parent / (stem + ".txt")
    camera = take.parent / "cam2" / (re.sub(r"_BAD$", "", take.stem) + ".mp4")
    stat = take.stat()
    found = {"detector": which_detector(), "path": str(take.resolve()), "size": stat.st_size, "mtime": stat.st_mtime_ns,
             "script": hashlib.sha256(script.read_bytes()).hexdigest() if script.is_file() else None,
             "script_time": script.stat().st_mtime_ns if script.is_file() else None}
    if camera.exists():
        notes = camera.with_suffix(".json")
        found["camera2"] = _stat(camera) + (_stat(notes) if notes.is_file() else [])
    if pickups:
        found["pickups"] = {str(Path(f).resolve()): _stat(Path(f)) for f in pickups}
    return found


def prepare(job):
    """Run in the host, never on the UI thread. Replay jobs have no on-disk job folder."""
    if not job.get("id") or not job.get("params", {}).get("take"):
        return
    root = Path(job["project"])
    params = job["params"]
    folder = root / "jobs" / job["id"]
    if not (folder / "job.json").is_file():
        return
    try:
        signature = inputs(root / params["take"], [root / f for f in pickup_files(params)])
        (folder / "analysis_inputs.json").write_text(json.dumps(signature), encoding="utf8")
    except OSError:
        return
    return seed(root, params, signature)


# These come after the plan: with the same recording, the cuts stay as they were.
AFTER_PLAN = {"look", "out", "shapes", "reflection", "beauty", "custom", "voice_cleanup", "voice_strength", "remove_echo", "review_selection", "caption_words", "caption_fixes", "voice", "look_version", "look_settings", "look_light"}
# These change the cuts and nothing that was found in the recording.
PLAN_ONLY = {"pauses", "fix", "cuts", "pickups", "one_size"}
PICTURE = {"look", "beauty", "custom", "reflection", "look_version", "look_settings", "look_light"}


def cuts_now(folder):
    """The cuts a person chose for this version, with what a review cut and put back, or None: then its params say it."""
    try:
        cuts = read(Path(folder) / "cuts_now.json")
    except (OSError, ValueError):
        return None
    return cuts if isinstance(cuts, list) and all(isinstance(c, str) for c in cuts) else None


def review_left_out(project, params):
    """Was the version kept now changed in a review, and did the new one get none of that?"""
    try:
        index = read(Path(project) / "project.json")
        entry = next(e for e in index["edits"] if e["folder"] == index["kept_edit"])
        return (entry["take"] == params["take"] and (Path(project) / entry["folder"] / "review_fixes.json").is_file()
                and not (Path(project) / params["out"] / "review_fixes.json").is_file())
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return False


def _match(project, params, signature):
    """-> (the folder of the version kept now, whether its cuts still hold, its params), or None."""
    index = read(project / "project.json")
    folder = index.get("kept_edit")
    if not folder or not re.fullmatch(r"edit_v\d+", folder):
        return
    entry = next((e for e in index["edits"] if e["folder"] == folder), None)
    if not entry or entry.get("status") != "done" or entry.get("stand_in"):
        return
    jid = entry.get("job")
    if not jid or not re.fullmatch(r"[\w-]+", jid):
        return
    old = read(project / "jobs" / jid / "job.json")
    if old.get("kind") != "make_video" or old.get("status") != "done":
        return
    previous = dict(old["params"])
    if previous.get("out") != folder:
        return
    now = cuts_now(project / folder)
    if now is not None and "review_selection" not in params:       # a review asks with the params the version was made with
        previous["cuts"] = now
    differ = {k for k in previous.keys() | params.keys() if previous.get(k) != params.get(k)} - AFTER_PLAN
    differ -= {k for k in PLAN_ONLY if not previous.get(k) and not params.get(k)}      # an empty list is the same as none
    if differ - PLAN_ONLY:
        return
    saved = project / "jobs" / jid / "analysis_inputs.json"
    if not saved.is_file():
        return
    before = read(saved)
    if not isinstance(before, dict) or {**before, "pickups": None} != {**signature, "pickups": None}:
        return
    # Fixing may start from a plan made without it. The other way round, the plan holds repairs that are not wanted now.
    keep = before == signature and (not differ or differ == {"fix"} and bool(params.get("fix")))
    return project / folder, keep, previous, before.get("pickups") or {}


def plan_holds(project, params):
    """Would a new version with these params get the plan of the version kept now, with all that a review changed in it?"""
    try:
        root = Path(project)
        match = _match(root.resolve(), params, inputs(root / params["take"], [root / f for f in pickup_files(params)]))
        work = match[0] / "_build" / Path(params["take"]).stem
        return match[1] and read(work / "words.json").get("version", 1) >= 2
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return False


def heard_again(project, params):
    """Would a new version with these params have its words listened to again, because the kept one's are from before a word
    said twice was counted? seed() does that where the cuts are planned anew."""
    try:
        root = Path(project)
        match = _match(root.resolve(), params, inputs(root / params["take"], [root / f for f in pickup_files(params)]))
        folder = root / read(root / "project.json")["kept_edit"]
        script = (root / (re.sub(r"_take_?\d+$", "", Path(params["take"]).stem) + ".txt")).is_file()
        return script and not (match and match[1]) and not read(folder / "_build" / Path(params["take"]).stem / "words.json").get("counted")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return False


def _analysis(src, work, skip):
    """Everything found in the recording, without what was decided from it. `skip`: folders of recordings that changed."""
    decided = {"plan_written.json", "repairs.json", "repair.json", "repair_state.json", "given_fixes.json", "voice_profile.json", "focus.json"}
    for file in sorted((src / work).rglob("*")):
        part = file.relative_to(src / work)
        if (file.is_file() and part.name not in decided and part.suffix.lower() in (".json", ".txt", ".srt", ".wav", ".jpg")
                and part.parts[0] not in skip and not part.parts[0].startswith(("before_fix", "first_video", "source"))):
            yield work / part


def _repairs(file, previous, params, new_cuts=False):
    """The repairs the carried plan was made with. Changes to the light were measured on the earlier style."""
    data = read(file)
    if new_cuts:
        data["args"].pop("cut", None)
    if any(previous.get(k) != params.get(k) for k in PICTURE):
        data["args"] = {k: v for k, v in data["args"].items() if k not in ("look_tweak", "cam2_lift")}
    return data


def _review(file, previous, params):
    """What a review changed in the captions and the sound, for a version that keeps its plan. The person's newest wording is last."""
    data = read(file)
    if "caption_fixes" in params:               # the job names every caption fix that is still wanted
        return {"polish": {} if params.get("voice") else data.get("polish", {}), "captions": []}
    was, now = previous.get("caption_words") or [], params.get("caption_words") or []
    gone = [dict(c, words=True) for c in was if c not in now]
    captions = [c for c in data.get("captions", []) if c not in gone] + [dict(c, words=True) for c in now if c not in was]
    return {"polish": {} if params.get("voice") else data.get("polish", {}), "captions": captions}      # a finished voice is not worked on


def _drawn(src, name, pickups):
    """The pictures the look was drawn on, each with the .json that says of what and how. make_edit.py compares that, and draws
    again what does not fit, so nothing is decided here."""
    for kind in ["", "_cam2"] + ["_pickup*"] * pickups:
        for picture in sorted(src.glob(glob.escape(name) + kind + "_graded_*.mp4")):
            side = picture.with_name(picture.name + ".json")
            if (side.is_file() and picture.stat().st_size and all(f.resolve().parent == src.resolve() for f in (picture, side))
                    and not read(side).get("less")):             # drawn without its blur: the next version tries again
                yield picture, side


def _link(file, there):
    """The same file under a second name, or a copy where the disk knows no such thing. Taking one away leaves the other."""
    try:
        os.rename(file, file)                 # Windows refuses this while another program holds the file: a link could not be replaced then
        os.link(file, there)
    except OSError:
        shutil.copy2(file, there)


def seed(project, params, signature):
    """Return the version reused, or None. Never use a half-built or incompatible edit. The new folder gets the earlier
    plan only when nothing that plan depends on has changed; else only the analysis, and the engine plans again."""
    if not signature or not re.fullmatch(r"edit_v\d+", params["out"]):
        return
    root = Path(project).resolve()
    dest = root / params["out"]
    if dest.exists():
        return
    try:
        match = _match(root, params, signature)
        if not match:
            return
        src, keep, previous, old_pickups = match
        if src.resolve().parent != root:
            return
        take = Path(signature["path"])
        name = take.stem
        work = Path("_build") / name
        plan_file = Path(name + "_edit.json")
        captions = Path(name + ".srt")
        transcript = Path(name + "_transcript.txt")
        words = work / "words.json"
        report = work / "source" / (name + "_QA.json")
        stamp = work / "plan_written.json"
        required = [plan_file, captions, words, report, stamp, work / "face.json"]
        if any(not (src / f).is_file() or not (src / f).resolve().is_relative_to(src.resolve())
               or not (src / f).stat().st_size for f in required):
            return
        if read(src / words).get("version", 1) < 2 and "review_selection" not in params:      # timed by the older method: heard again, except when what was picked belongs to that very cut
            return
        # Older jobs have no signature. Require outputs newer than their inputs,
        # and distinguish an auto-transcript from a script removed since the edit.
        if (src / transcript).exists() != (signature["script"] is None):
            return
        if min((src / f).stat().st_mtime_ns for f in required) < signature["mtime"]:
            return
        if (signature["script_time"] or 0) > (src / words).stat().st_mtime_ns:
            return
        plan = read(src / plan_file)
        if (Path(plan["take"]).resolve() != take or not plan["shots"]
                or bool(plan.get("cam2")) > ("camera2" in signature) or not read(src / words) or not read(src / report)["results"]):
            return
        if keep and len(plan.get("pickups") or []) != len(params.get("pickups") or []):
            return
        if not float(plan["end"]) > float(plan["start"]):
            return
        if not isinstance(read(src / work / "face.json"), list):
            return
        written = read(src / stamp)
        if not written["sha"] or not isinstance(json.loads(written["asked"]), list):
            return
        for shot in plan["shots"]:
            if not (float(shot["t0"]) < float(shot["t1"]) and len(shot["face"]) == 3
                    and shot["size"] in ("wide", "medium", "close")):
                return
        # Rebasing both paths makes this a custom plan. The stamp keeps the engine's own mark, so the engine validates
        # and keeps our cuts, and gets the new one beside it, so a repair can tell this plan from one changed by hand.
        plan["srt"], plan["words"] = str(dest / captions), str(dest / words)
        text = json.dumps(plan, indent=2).encode("utf8")
        was = hashlib.sha1((src / plan_file).read_bytes().replace(b"\r\n", b"\n")).hexdigest()      # as plan_edit.py counts it
        ours = was in (written["sha"], written.pop("carried", None))
        if ours:
            written["carried"] = hashlib.sha1(text).hexdigest()
        written.pop("review", None)
        if "review_selection" in params:
            written["review"] = True             # plan_edit.py leaves the second camera's colors alone then
        new_cuts = keep and cuts_now(src) is not None and "review_selection" not in params
        if new_cuts:
            # A review changed the cuts in the plan only. The engine keeps a plan while the same cuts are asked for.
            asked = json.loads(written["asked"])
            if len(asked) > 1:
                asked[1] = ",".join(params.get("cuts") or []) or None        # as plan_edit.py has it without --cut
                written["asked"] = json.dumps(asked)
        extras = [transcript, Path(name + "_notes.txt")]
        if (src / work / "focus.json").is_file():
            focus = read(src / work / "focus.json")
            if isinstance(focus, dict) and focus.get("focus"):
                extras.append(work / "focus.json")
        extras += [work / f for f in ("sync.json", "sync_events.json", "hands.json", "voice.json")]
        extras += [f.relative_to(src) for f in (src / work).rglob("clock.txt")]                # which clock the words are on
        same = {p for p, stat in (signature.get("pickups") or {}).items() if old_pickups.get(p) == stat}
        # a line read again before that file was made: its words say that they are on the older clock
        extras += [work / n / "words.json" for n in sorted("pick_" + Path(p).stem for p in same) if not (src / work / n / "clock.txt").is_file()]
        # the tracks that retouching and the light on a face follow
        extras += [work / n / "face.json" for n in ["cam2"] + sorted("pick_" + Path(p).stem for p in same)]
        if plan.get("cam2") and "short" not in plan["cam2"]:       # its colors may be measured anew (cam2_match.py)
            extras += [f.relative_to(src) for folder in (work, work / "cam2") for f in sorted((src / folder / "frames").glob("*.jpg"))]
        if not keep or params.get("fix"):
            skip = {f.name for f in (src / work).glob("pick_*")} - {"pick_" + Path(p).stem for p in same}
            extras += [f for f in _analysis(src, work, skip) if f not in extras and f not in required]
        if not keep:
            # Words from before patch 23 miss a word said once more than it is written. The cuts are planned anew here, so they are heard again.
            again = (words, captions) if signature["script"] and not read(src / words).get("counted") else ()
            required = [f for f in required if f not in (plan_file, stamp, *again)]
            extras = [f for f in extras if f not in (Path(name + "_notes.txt"), *again)]
        with tempfile.TemporaryDirectory(dir=root, prefix=".reuse-") as tmp:
            staged = Path(tmp) / "edit"
            for f in required + extras:
                if f in (plan_file, stamp) or not (src / f).is_file():
                    continue
                if not (src / f).resolve().is_relative_to(src.resolve()):
                    return
                (staged / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / f, staged / f)
            if keep:
                (staged / plan_file).write_bytes(text)
                (staged / stamp).write_text(json.dumps(written), encoding="utf8")
                if (src / work / "repairs.json").is_file():
                    (staged / work / "repairs.json").write_text(json.dumps(_repairs(src / work / "repairs.json", previous, params, new_cuts)), encoding="utf8")
                if (src / "review_fixes.json").is_file() and "review_selection" not in params:
                    (staged / "review_fixes.json").write_text(json.dumps(_review(src / "review_fixes.json", previous, params), indent=2), encoding="utf8")
            if all(previous.get(k) == params.get(k) for k in PICTURE):
                for picture, side in _drawn(src, name, bool(params.get("pickups")) and same == set(old_pickups)):
                    try:
                        _link(picture, staged / picture.name)
                        shutil.copy2(side, staged / side.name)       # written again in place, so never linked
                    except OSError:                                  # a full disk: then it is drawn again
                        for f in (picture, side): (staged / f.name).unlink(missing_ok=True)
            # Sync clients can briefly hold a newly copied folder open on Windows.
            for delay in (0, .1, .3, .6):
                if delay:
                    time.sleep(delay)
                if dest.exists():
                    return
                try:
                    staged.rename(dest)
                    break
                except PermissionError:
                    if delay == .6:
                        raise
        return src.name
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
