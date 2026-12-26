"""make_video: make_edit.py (CONTRACT_jobs.md 9.1). On the Phase 1 gate. SPDX-License-Identifier: GPL-3.0-or-later

params: take, out, shapes ["16x9","9x16"], look ("none", a look's name or file, or "style:<name>"),
        source ("teleprompter" | "outside"), noisy_room, voice_cleanup, voice_strength, remove_echo
        (amendment 18), and optionally cut, pickup, voice, take_seconds,
        pauses, fix, caption_words (amendment 19), caption_fixes (amendment 32), look_version, look_settings, look_light (amendment 25),
        one_size (amendment 27).

look_version 2: the Studio draws the picture style itself (studio/look). Missing or 1: Blender does, as in the version
it belongs to. A style is then a file of sliders before make_edit.py starts, and no depth pictures are made.

Steps, counted before the engine starts: Evaluate, Plan, Look (only when a look is on), Render (one for each
shape), Check (one for each shape). A step is counted when it starts, so the bar only moves forward:
`--look style:<name>` fits the look before the evaluation, and then "Fitting the look" is step 1.
With `fix`, "Looking for faults" follows the plan. Steps that only sometimes happen (fixing the plan, making the video
once more) are added when they start: until then nobody knows whether they are needed.

Only the engine's standard output is turned into lines. Its error stream carries Blender's own warnings and,
when it stops, a copy of the last lines it already printed: both go to the log, and the last sentence of the
error stream becomes FAILED.
"""
import os
import re
import shutil
import time
import json
import sys
from pathlib import Path

from . import base
from .. import analysis_cache, first_video, fit_style, looks, review_fixes, style_device, styles
from ...rooms import mic_settings, voice_tracks

FROM_OUTSIDE = "This video was not recorded in the Studio, so its lip sync and microphone sound are left as they came."
MAKING = {base.WIDE: "Making the wide video", base.TALL: "Making the tall video"}
CHECKING = {base.WIDE: "Checking the wide video", base.TALL: "Checking the tall video"}
AGAIN = "again_"                            # steps of the second video, when there is one: timed on their own (timings.py)
DOING = {"plan_edit": "planning the cuts", "edit_take": "making the video", "qa_edit": "checking the video",
         "grade_take": "putting the look on", "depth_take": "finding depth", "focus_track": "following the face",
         "fit_look": "fitting the look", "grade": "putting the look on"}
STEP_DOING = {"evaluate": "looking at the recording", "plan": "planning the cuts", "look": "putting the look on"}
NO_BLUR = "The background stays sharp, because the part that finds the person is not on this computer. You can get it in Settings, under The Studio's parts."

NETWORK_NOISE = True                        # the trained noise step: the owner chose it in a blind listening test (Dec 25, 2026)
FIT_SECONDS = 180                           # a style is fitted to a few pictures in seconds; a hang must not hold the video
VOICE_SECONDS = 300                         # measuring takes a few seconds; a hang must not hold the video

TRACK_SECONDS = 3600                        # lining up 20 minutes took half a minute here; a slow computer and an hour of talk need more
TRACK_FILE = ".studio-voice"                # in the version's _build, and taken away after the job (voice_clean.py uses it too)

_STOPPED = re.compile(r"The edit stopped at the step '(.+?)'\. What went wrong: (.*)\. Details: (.+)$")
_QA_HEAD = re.compile(r"^QA (\S+): (PASS|FAIL)  \((\d+) fail, (\d+) warn\)")
_QA_FINDING = re.compile(r"^QA   (FAIL|WARN|PASS|INFO)\s+(.*)$")
_QA_READ = re.compile(r"^QA (.+\.mp4): (PASS|FAIL) \(read (.+?)\)?$")


class QaLines:
    """The check's printed lines, shared by make_video, check and the review: who failed, with what."""

    def __init__(self):
        self.heads = {}                      # the video's name without .mp4 -> (check, fails, warns)

    def head(self, text):
        m = _QA_HEAD.match(text)
        if m: self.heads[m.group(1)] = (m.group(2), int(m.group(3)), int(m.group(4)))
        return m

    @staticmethod
    def finding(text):
        """-> (level, text) for a `QA   <LEVEL>  <text>` line, else None."""
        m = _QA_FINDING.match(text)
        return (m.group(1), m.group(2).strip()) if m else None


def check_of(video, qa, rel):
    """One video's entry for RESULT: from `<video>_QA.json` when it is there, else from the printed lines."""
    stem = video[:-4] if video.lower().endswith(".mp4") else video
    name = base.base_name(stem)
    data = base.read_json(stem + "_QA.json")
    if isinstance(data, dict) and isinstance(data.get("fails"), int):
        fails, warns = data["fails"], int(data.get("warns") or 0)
    elif name in qa.heads:
        _, fails, warns = qa.heads[name]
    else:
        return {"file": rel(video), "check": None, "fails": None, "warns": None, "report": None, "sheet": None}
    return {"file": rel(video), "check": "FAIL" if fails else "PASS", "fails": fails, "warns": warns,
            "report": rel(stem + "_QA.txt"), "sheet": rel(stem + "_QA.jpg")}


class MakeVideo(base.Adapter):
    kind = "make_video"

    def run(self):
        p = self.params
        self.shapes = [s for s in (p.get("shapes") or [base.WIDE, base.TALL]) if s in (base.WIDE, base.TALL)] or [base.WIDE]
        look_on = (p.get("look") or "none") != "none"
        self.own_look = look_on and p.get("look_version") == 2
        # timed apart: Blender takes many times as long
        self.look_step = "style" if self.own_look else "grade"
        # What a review changed was chosen on that very version: nothing else may change, so it is not repaired again.
        self.fixing = bool(p.get("fix")) and "review_selection" not in p
        self.plan = (["evaluate", "plan"] + (["predict"] if self.fixing else []) + ([self.look_step] if look_on else []) + ["render_" + s for s in self.shapes]
                     + ["check_" + s for s in self.shapes])
        self.qa, self.made, self.tail, self.err = QaLines(), {}, False, []
        self.seconds, self.log, self.t0 = None, None, time.time()
        self.cleaning = self.cleaned = self.again = self.tracked = False
        self.checked, self.first_checked, self.checking_shape = {}, None, None
        if p.get("take_seconds"): self.io.length(float(p["take_seconds"]))
        self.out = self.abs(p.get("out") or "edit")
        self.revision = None
        if "review_selection" in p:
            try:
                self.revision = review_fixes.resolve(self.project, p)
            except review_fixes.INVALID:
                return self.failed(review_fixes.STALE)
        self.reused = analysis_cache.prepare(self.job)
        if self.revision:
            review, selected = self.revision
            if self.reused != review.folder or not self.kept_plan():
                return self.failed("The recording, script or saved cuts no longer match the review. Your earlier version is safe.")
            try:
                fixes = review_fixes.write(self.out, review, selected)
            except review_fixes.INVALID:
                return self.failed("Could not prepare the selected changes. Your reviewed version is safe.")
            for choice in selected:
                self.note("info", choice.title)
        kept = self.kept_plan()
        if self.reused and not kept:
            self.plan[0] = "cached_evaluate"
            self.note("info", "Reusing the recording check, face tracking and word timings from " + self.reused + ". The cuts are planned again.")
        elif self.reused:
            self.plan[:2] = ["cached_evaluate", "cached_plan"]
            self.io.length(float(kept["end"]) - float(kept["start"]))
            self.note("info", "Reusing the recording check, face tracking, captions and cuts from " + self.reused + ".")
        if look_on and self.look_step in self.plan and any(Path(self.out).glob("*_graded_*.mp4")):       # drawn for the version before, and most likely used again
            self.plan[self.plan.index(self.look_step)] = "cached_look"
        if not self.revision and analysis_cache.review_left_out(self.project, p):
            self.note("warn", "The cuts are planned again, so pauses, framing, %ssound and false starts you picked in Review are not in "
                              "this version. Review it to pick them again." % ("" if "caption_fixes" in p else "captions, "))
        take = Path(self.abs(p.get("take") or ""))
        try: code = self.make(p, take, look_on, fixes if self.revision else None)
        finally: self.tidy()                                 # also when the person stops it
        if code is not None: self.end(code)

    def make(self, p, take, look_on, fixes):
        """The engine's exit code, or None when it has already been said why there is no video."""
        calibrated, kept = None, self.kept_plan()
        self.clean_voice(take)
        if look_on and not self.own_look:
            self.choose_device()
        if look_on and take.is_file() and self.tools.get("depth"):
            from ..take_profile import profile
            calibrated = profile(take)
        light = p.get("look_light")                           # a changed or saved look keeps the light of its style
        if light is None:
            from ...look.looks import light as light_of
            light = light_of(p.get("look") or "")
        glamour, fill = light == "glamour", light == "dramatic"
        beauty = max(0, min(100, int(p.get("beauty", 0)))) if look_on else 0
        # Pre-portrait jobs retain their original fitted look when replayed.
        legacy = "beauty" not in p and p.get("look") in ("style:dramatic", "style:natural", "style:beauty")
        fill = fill and not legacy
        if self.own_look:
            p = self.style_file(p, take)
            if p is None: return
        elif not legacy and styles.creative(p.get("look", "")) and self.tools.get("cache") and take.is_file():
            style = p["look"][6:].capitalize()
            fitted = looks.fitted_file(take, "style:natural", self.tools)
            work = Path(self.out) / "_build" / take.stem
            work.mkdir(parents=True, exist_ok=True)
            neutral = base.read_json(str(fitted))
            if not isinstance(neutral, dict) or "Temperature" not in neutral:
                self.on_LOOK("fitting the neutral exposure", "")
                temp = work / "neutral_fit.json"
                code = self.io.engine(self.py("fit_look.py", str(take), "--style", "natural", "--out", str(temp)), self.line)
                if code:
                    self.failed("The picture style could not be made. Your recording is safe. This computer's graphics may not be able to "
                                "draw it, or Windows may have stopped Blender. Try once more, or choose no picture style.")
                    return
                neutral = base.read_json(str(temp))
                from ...core.atomic import write_json
                fitted.parent.mkdir(parents=True, exist_ok=True)
                write_json(str(fitted), neutral, keep_bak=False)
            output = work / (style + ".json")
            output.write_text(json.dumps(styles.recipe(neutral, style, p.get("custom"))), encoding="utf8")
            p = dict(p, look=str(output))
        elif calibrated and p.get("look") == "style:dramatic":
            fitted = Path(self.out) / "_build" / take.stem / "Dramatic.json"
            fitted.parent.mkdir(parents=True, exist_ok=True)
            fitted.write_text(json.dumps(calibrated["dramatic"]), encoding="utf8")
            p = dict(p, look=str(fitted))
            self.note("info", "Using the saved Dramatic exposure for this recording.")
        elif p.get("look", "").startswith("style:") and self.tools.get("cache"):
            try:
                fitted = looks.fitted_file(self.abs(p["take"]), p["look"], self.tools)
                if fitted and fitted.is_file() and isinstance(base.read_json(str(fitted)), dict):
                    p = dict(p, look=str(fitted))
                    self.note("info", "Using the picture style fitted during preview.")
            except OSError:
                pass
        argv = self.py("make_edit.py", self.abs(p.get("take") or ""), "--out", self.out, "--shapes", ",".join(self.shapes),
                       "--no-watch", *base.make_options(p, self.project))
        carried = Path(self.out) / "review_fixes.json"
        fixes = self.words_too(fixes if self.revision else carried if kept and carried.is_file() else None, take)
        if fixes:
            argv += ["--fixes", str(fixes)]
        repairs = Path(self.out) / "_build" / take.stem / "repairs.json"
        if kept and repairs.is_file():                       # the plan carried over was made with these
            argv += ["--repairs", str(repairs)]
        if self.fixing:
            argv += ["--fix"]
        if self.own_look or self.tools.get("python") and self.tools.get("depth") and Path(argv[2]).is_file():
            driver = Path(__file__).resolve().parents[1] / "studio_edit.py"
            argv = [sys.executable, "-I", "-X", "utf8", "-u", str(driver), argv[0], *argv[2:]]      # utf8: a folder or a look may have a name in any language
            if self.own_look:                                # the second camera gets the same sliders: its own set was made for Blender's looks
                argv += ["--cam2-tweak=", "--studio-look", self.tools.get("matte") or "none"]      # studio_edit.py takes its own options off the end
            if fill:
                argv.append("--studio-fill")
            if beauty or glamour or fill:
                argv += ["--studio-portrait", str(beauty), str(int(glamour))]
            if calibrated and p.get("reflection", True):
                argv.append("--studio-reflection")
                self.note("info", "Using the reviewed shirt reflection track before grading.")
        try: return self.io.engine(argv, self.line)
        except base.Cancelled:
            if not first_video.bring_back(self.out): raise
            self.checked = self.first_checked or self.checked
            self.note("info", "Stopped while the video was made once more. The first video is kept.")
            return 0

    def tidy(self):
        """The take's voice track, and what the clean-up keeps for the second shape."""
        shutil.rmtree(Path(self.out) / "_build" / TRACK_FILE, ignore_errors=True)

    def kept_plan(self):
        """The shot list carried over from the earlier version, or None when the cuts are planned again."""
        name = os.path.splitext(base.base_name(self.params.get("take") or ""))[0]
        return base.read_json(os.path.join(self.out, name + "_edit.json")) if self.reused else None

    def words_too(self, fixes, take):
        """The person's own caption words, in one file with what a review changed. Words first: a review only broke lines."""
        words, all_ = self.params.get("caption_words") or [], self.params.get("caption_fixes")
        if not (words if all_ is None else all_):
            return fixes
        given = json.loads(Path(fixes).read_text(encoding="utf-8-sig")) if fixes else {}
        # `caption_fixes` has the wordings too, in the order they were chosen. The others hold only where the words still are the same.
        mine = [{"t": c["t"], "lines": [line.strip() for line in c["lines"]], "words": True} for c in words] if all_ is None else [dict(c, kept=True) for c in all_]
        path = Path(self.out) / "_build" / take.stem / "given_fixes.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(given, captions=mine + given.get("captions", [])), ensure_ascii=False), encoding="utf-8")
        return path

    def clean_voice(self, take):
        """Name the settings that clean this voice, for the engine. Without the param nothing changes (older jobs)."""
        if "voice_cleanup" not in self.params or self.params.get("source") == "outside":
            return
        beside, kept = take.parent / "voice_profile.json", mic_settings.for_take(take)
        if not self.params["voice_cleanup"]:
            self.io.env["STUDIO_VOICE_PROFILE"] = str(take.parent / "voice clean-up is off")      # a name that is never there
            if kept: self.note("info", "Voice clean-up is off, so this video has the take's normal sound, without the settings of your sound check.")
            return
        self.cleaning = True
        ffmpeg, python = self.tools.get("ffmpeg") or shutil.which("ffmpeg"), self.tools.get("python")
        if python: self.io.env["STUDIO_SOUND_PYTHON"] = python
        echo, tools = bool(self.params.get("remove_echo")), self.tools.get("voice_tools")
        self.io.env["STUDIO_VOICE_STRENGTH"] = self.params.get("voice_strength") or "auto"
        if tools and (NETWORK_NOISE or echo): self.io.env["STUDIO_VOICE_TOOLS"] = tools
        if tools and NETWORK_NOISE: self.io.env["STUDIO_VOICE_NOISE"] = "1"
        if echo:
            self.io.env["STUDIO_VOICE_ECHO"] = "1"
            if tools: self.note("info", "Taking the echo out can take longer than the recording lasts.")
        if kept and self.checked_voice(take, kept): return    # the sound check's settings, kept with this take
        if beside.is_file():                                 # a sound check chose the settings for this microphone
            return
        if not (ffmpeg and python and take.is_file()):
            self.no_cleaning("FFmpeg is missing")
            return
        self.step("voice", "Listening to your voice", drop_skipped=False)
        profile = Path(self.out) / "_build" / take.stem / "voice_profile.json"
        profile.parent.mkdir(parents=True, exist_ok=True)
        said = []
        script = Path(__file__).resolve().parents[1] / "voice_profile.py"
        code = self.io.engine([python, "-u", str(script), self.tools["engines"], ffmpeg, str(take), str(profile)],
                              lambda text, stream: said.append(text[6:]) if text.startswith("VOICE ") else None, limit=VOICE_SECONDS)
        if code == 0 and profile.is_file():
            self.io.env["STUDIO_VOICE_PROFILE"] = str(profile)
        else:
            self.no_cleaning(said[-1] if said and code == 3 else "the sound could not be measured")

    def checked_voice(self, take, kept):
        """Use the settings a sound check chose for this take, and its extra recordings. False: this take must be measured."""
        if self.params.get("voice"): return False                # another sound file: these settings are for the microphone
        raw, second, there = kept["mode"] == "raw", kept["blend"], voice_tracks.track_files(take)
        got = {}
        if (raw or second) and (self.params.get("pickups") or self.params.get("pickup")):
            # a line read again is only there in its normal sound: beside the other one the voice would change in the middle
            self.note("info", "This video has a line that was read again, so all of it has your microphone's normal sound and one voice.")
            if raw: return False
            second = None
        if raw or second:
            wanted = {k: str(f) for k, f in there.items() if k == ("raw" if raw else "") or (k == "second" and second)}
            if "raw" in wanted or not raw: got = self.make_track(take, wanted, second)
            if raw and got.get("main") != "raw":                  # settings for the raw sound do not fit the processed one
                self.note("warn", "The extra recording of your microphone could not be lined up with this take, so the video has the take's normal sound.")
                return False
            if second and not got.get("second"):
                self.note("warn", "Your second microphone is left out: it could not be lined up with this take, or it hears too much of the room.")
            if got.get("filled", 0) >= .5:
                self.note("info", "The extra recording of your microphone misses %.1f seconds. The take's normal sound is used there." % got["filled"])
        profile = Path(self.out) / "_build" / take.stem / "voice_profile.json"
        profile.parent.mkdir(parents=True, exist_ok=True)
        chosen = second["profile"] if got.get("second") else kept["profile"]
        profile.write_text(json.dumps({"mic": kept.get("mic"), "taste": kept.get("taste"), "profile": chosen}), encoding="utf-8")
        self.io.env["STUDIO_VOICE_PROFILE"] = str(profile)
        return True

    def make_track(self, take, wanted, second):
        """One voice track in time with the take, for STUDIO_VOICE_TRACK. {} when there is none: then nothing changes."""
        ffmpeg, python = self.tools.get("ffmpeg") or shutil.which("ffmpeg"), self.tools.get("python")
        if not (wanted and ffmpeg and python and take.is_file()): return {}
        self.step("track", "Lining up your microphone's own recording", drop_skipped=False)
        out = Path(self.out) / "_build" / TRACK_FILE / "track.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        said = []
        argv = [python, "-u", str(Path(__file__).resolve().parents[1] / "voice_track.py"), self.tools["engines"], ffmpeg, str(take), str(out)]
        for kind, file in sorted(wanted.items()): argv += ["--" + kind, file]
        cross = ((second or {}).get("info") or {}).get("cross")
        if cross: argv += ["--cross", "%g" % cross]
        code = self.io.engine(argv, lambda text, stream: said.append(text[6:]) if text.startswith("TRACK {") else None, limit=TRACK_SECONDS)
        try: got = json.loads(said[-1]) if code == 0 and said else None
        except ValueError: got = None
        if not (isinstance(got, dict) and out.is_file()):         # too little memory for both: the clean recording alone is still the better one
            return self.make_track(take, {"raw": wanted["raw"]}, None) if len(wanted) > 1 and "raw" in wanted else {}
        self.io.env["STUDIO_VOICE_TRACK"] = str(out)
        return got

    def no_cleaning(self, why):
        self.cleaning = False
        self.note("warn", "Your voice was not cleaned up: %s. The video still gets %s, at an even loudness."
                  % (why, "the sound file you gave it" if self.params.get("voice") else "your sound as recorded"))

    def style_file(self, p, take):
        """Look version 2: the style as a file of sliders -> the params with it, or None when the job has failed."""
        look, code, fitting = p["look"], 0, []
        file = self.abs(look)
        given = p.get("look_settings")
        work = Path(self.out) / "_build" / take.stem / "look"      # its own folder: a look may be called "face" or "words"
        if given or look.startswith(("style:", "saved:")) or not os.path.isfile(file):
            file = work / (fit_style.file_name(look) + ".json")
            work.mkdir(parents=True, exist_ok=True)
            file.unlink(missing_ok=True)
        else: given = base.read_json(file) or {}
        if given is not None:
            file = str(file)
            if p.get("look_settings"): Path(file).write_text(json.dumps(given), encoding="utf-8")
        else:
            argv = [sys.executable, "-I", "-X", "utf8", "-u", fit_style.__file__, str(take), look, str(file)]
            if (work.parent / "face.json").is_file(): argv += ["--faces", str(work.parent / "face.json")]      # from the version before
            if self.tools.get("matte"): argv += ["--matte", self.tools["matte"]]
            if p.get("custom"): argv += ["--custom", json.dumps(p["custom"])]
            if look.startswith("style:"): self.on_LOOK("fitting the style to this recording", "")
            code = self.io.engine(argv, self.line, limit=FIT_SECONDS)
            fitting, self.lines, self.err = self.lines, [], []      # its faults are not the video's
        settings = base.read_json(str(file))
        if (code or not isinstance(settings, dict)) and look.startswith("style:"):
            try: settings, code = styles.recipe(fit_style.PLAIN, look[6:].capitalize(), p.get("custom"), look_version=2), 0
            except ValueError: pass                           # there is no such style
            else:
                Path(file).write_text(json.dumps(settings), encoding="utf-8")
                self.note("warn", "The style could not be fitted to this recording, so it is used as it is.", once=True)
        if code or not isinstance(settings, dict):
            said = next((t.partition("failed: ")[2] for t in reversed(fitting) if t.startswith("LOOK failed: ")), None)
            self.failed(said or "The picture style could not be read. Your recording is safe. Choose another one, or no picture style.")
            return None
        if settings.get("Background Blur", 0) > 0 and not self.tools.get("matte"): self.note("info", NO_BLUR)
        return dict(p, look=str(file))

    def choose_device(self):
        """Styles go to the processor when this computer's graphics cannot draw them."""
        works = style_device.graphics_work(self.tools, lambda argv, folder: self.io.engine(argv, lambda *_: None, limit=style_device.SECONDS))
        if works is False:
            self.io.env[style_device.NAME] = "CPU"
            self.note("info", style_device.NOTE)

    # ---- the engine's lines
    def line(self, text, stream):
        self.keep(text)
        if stream == "err" or self.tail:
            self.err.append(text); return
        if text.startswith("STEP FAILED"):                   # the old engine's mark: what follows is a copy of the tail
            self.tail = True
            m = re.search(r"the full log is (.+?)\)", text)
            if m: self.log = m.group(1)
            return
        if text.startswith("SOURCE") and ("no _take_NN" in text or "Sound check settings are not applied" in text):
            self.note("info", FROM_OUTSIDE, once=True); return
        if " not applied" in text:
            self.note("warn", self.plain(re.sub(r"^[A-Z]+ ", "", text.strip())), once=True); return
        if not text.strip() or text[0] in " \t": return      # Blender's own warnings, the plan's table: log only
        word, _, rest = text.partition(" ")
        handler = getattr(self, "on_" + word, None) if word.isalpha() and word.isupper() else None
        if handler: handler(rest, text)

    def on_SOURCE(self, rest, text):
        self.note("info", rest)

    def on_LOOK(self, rest, text):
        if "fit" not in self.plan:
            self.plan.insert(0, "fit")
        if rest.startswith("note: "): self.note("warn", rest[len("note: "):], once=True); return
        if rest.startswith("failed: "): return                    # style_file() says it
        self.step("fit", "Fitting the look to your face", drop_skipped=False)
        if not rest.startswith("fitting the"): self.sub(self.plain(rest))

    def on_EVALUATE(self, rest, text):
        self.step_once("cached_evaluate" if self.reused else "evaluate", "Using the previous recording check" if self.reused else "Looking at your recording")
        if rest.startswith("looking at the recording"): return
        m = re.match(r"^(good|NOTE|FIX) +(.*)$", rest)
        if m: self.note("warn" if m.group(1) == "FIX" else "info", m.group(2))
        elif rest.startswith("the recording could not be evaluated"): self.note("warn", rest)
        else: self.note("info", rest)

    def on_PLAN(self, rest, text):
        cached = "cached_plan" in self.plan
        self.step_once("cached_plan" if cached else "plan", "Keeping the previous cuts" if cached else "Planning the cuts")
        if self.reused and rest.startswith("keeping the plan"):
            self.sub("Using the previous shot list and word timings.")
            return
        if rest.startswith("warning:"):
            self.note("warn", rest[len("warning:"):], once=True); return
        m = re.match(r"^\d+ shots?, ([\d.]+) s\b", rest)
        if m: self.io.length(float(m.group(1)))
        self.sub(self.plain(rest))

    def on_SHAPE(self, rest, text):
        self.note("warn", rest)
        if base.WIDE in self.shapes:                         # make_edit.py: no wide video from an upright take
            self.shapes = [s for s in self.shapes if s != base.WIDE] or [base.TALL]
            keep = ["render_" + s for s in self.shapes] + ["check_" + s for s in self.shapes]
            self.plan = [k for k in self.plan if not k.startswith(("render_", "check_"))] + keep

    def on_DEPTH(self, rest, text):
        if self.own_look:                                     # a few pictures of the room, not one for every frame
            self.step(self.key(self.look_step), "Applying the picture style" + self.once_more())
            m = re.match(r"^(\d+) / (\d+)\b", rest)
            self.sub("Looking at the room behind you", *(map(int, m.groups()) if m else ()))
            return
        self.before_grade("depth", "Mapping background depth")
        m = re.match(r"^(\d+) / (\d+)\b", rest)
        if m:
            done, total = map(int, m.groups())
            self.io.frame_progress(done, total)
            self.sub(f"Depth mapped for {done:,} of {total:,} frames", done, total)
        elif rest.startswith("finding depth"):
            self.sub("Preparing frames for background blur")
        else:
            self.sub(self.plain(rest))

    def on_GRADE(self, rest, text):
        if rest.startswith("applying the look"):
            match = re.search(r" to the (\d+) s of the take", rest)
            if match:
                self.io.length(float(match[1]))
        if self.again and rest.startswith("reusing"): return
        if rest.startswith("note: "): self.note("warn", rest[len("note: "):], once=True); return
        if rest.startswith("reusing"):                          # a step of its own, so that it never counts as the time it takes to draw
            if self.look_step not in self.started: self.step("cached_look", "Applying the picture style"); self.sub("Using the pictures that are drawn already")
            return
        self.step(self.key(self.look_step), "Applying the picture style" + self.once_more())
        done = re.fullmatch(r"(\d+) / (\d+)", rest.strip())
        if done:
            done, total = map(int, done.groups())
            self.io.frame_progress(done, total)
            self.sub(f"Picture style on {done:,} of {total:,} frames", done, total)
            return
        # The engine prints a fixed 14 fps estimate irrespective of hardware.
        self.sub(self.plain(re.sub(r" ?\(about \d+ min\)\.\.\.$", "", rest)))

    def on_FOCUS(self, rest, text):
        progress = re.fullmatch(r"Applying portrait adjustments (\d+) / (\d+)", rest)
        if progress:
            self.before_grade("portrait", "Adjusting the face")
            done, total = map(int, progress.groups())
            self.io.frame_progress(done, total)
            self.sub(f"Portrait adjustments on {done:,} of {total:,} frames", done, total)
            return
        self.sub(self.plain(rest))

    def on_EDIT(self, rest, text):
        m = re.match(r"^(16x9|9x16)\.\.\.$", rest)
        if m:
            self.step(self.key("render_" + m.group(1)), MAKING[m.group(1)] + self.once_more()); return
        m = re.match(r"^wrote (.+\.mp4) \d+ MB$", rest)
        if m:
            video = m.group(1); shape = base.shape_of(base.base_name(video))
            if shape in self.made: return                    # the same file, made once more
            self.made[shape] = video
            self.artifact("video_" + shape, video)
            if os.path.isfile(video[:-4] + ".srt"): self.artifact("captions", video[:-4] + ".srt")
            return
        if rest.startswith("sound: the voice comes from"): self.tracked = True
        if rest.startswith("voice_clean: sound check profile"): self.cleaned = True
        if rest.startswith("voice_clean: note: "): self.note("warn", "Your voice: " + rest[len("voice_clean: note: "):], once=True)
        if rest.startswith("sound: the recording clipped"): self.note("warn", rest, once=True)

    def on_QA(self, rest, text):
        m = re.match(r"^checking (.+)\.\.\.$", rest)
        if m:
            shape = base.shape_of(m.group(1))
            self.step(self.key("check_" + shape), CHECKING[shape] + self.once_more())
            self.checking_shape, self.checked[shape] = shape, []; return
        if self.qa.head(text): return
        found = self.qa.finding(text)
        if found:
            if found[0] in ("FAIL", "WARN"):
                if self.fixing: self.checked.setdefault(self.checking_shape, []).append(found[1])      # said at the end, for the video that is kept
                else: self.note("warn", found[1])
            return
        m = _QA_READ.match(text)
        if m and not self.again:
            self.artifact("check_report", m.group(3))
            self.artifact("check_sheet", re.sub(r"_QA\.txt$", "_QA.jpg", m.group(3)))

    def on_FIX(self, rest, text):
        if rest.startswith("warning:"): self.note("warn", rest[len("warning:"):], once=True)
        elif rest.startswith("looking for faults"): self.step("predict", "Looking for faults before the video is made")
        elif rest.startswith("fixing the plan"): self.step("repair", "Fixing the plan")
        elif rest.startswith("fixing what the check found"): self.step(AGAIN + "repair", "Fixing what the check found")
        elif rest.startswith("making the video once more"):
            self.again, self.first_checked = True, dict(self.checked)
            last = [AGAIN + "render_" + s for s in self.shapes] + [AGAIN + "check_" + s for s in self.shapes]
            self.plan = [k for k in self.plan if k in self.started] + last
            self.sub("Making the video once more, with the repairs")
        elif rest.startswith("the first video is kept"):
            if self.again: self.checked = self.first_checked
            self.note("info", "A change was tried and did not make the video better, so the first one is kept.")
        elif rest.startswith("the video made again is better"): self.note("info", "The video was made once more, and the check of it is better.")
        else: self.sub(self.plain(rest))

    def key(self, name):
        return AGAIN + name if self.again else name

    def once_more(self):
        return " once more" if self.again else ""

    def before_grade(self, name, text):
        """A step that not every video with a look needs: counted just before the look goes on."""
        key, grade = self.key(name), self.key(self.look_step)
        if key not in self.plan and grade in self.plan:
            self.plan.insert(self.plan.index(grade), key)
        self.step(key, text + self.once_more())

    def on_CHECK(self, rest, text):
        if rest.startswith("THIS before you publish: "): self.note("warn", rest[len("THIS before you publish: "):], once=True)

    def on_DONE(self, rest, text):
        m = re.match(r"^.+ in (\d+) s  \(log: (.+)\)$", rest)
        if m: self.seconds, self.log = int(m.group(1)), m.group(2)

    def step_once(self, key, text):
        if key not in self.started: self.step(key, text)

    # ---- the end
    def end(self, code):
        missing = [s for s in self.shapes if s not in self.made]
        if code == 0 and self.made and not missing:
            self.artifact("log", self.log or self.engine_log())
            if self.revision:
                try:
                    review_fixes.verify(self.out, *self.revision)
                except review_fixes.MissingAdjustment as exc:
                    return self.failed(f"{exc} The reviewed version is still selected.")
                except review_fixes.INVALID:
                    return self.failed("Studio could not verify the selected changes. The reviewed version is still selected.")
            if self.io.env.get("STUDIO_VOICE_TRACK") and not self.tracked:
                self.note("warn", "The extra recordings of your voice could not be put into the video, so it has the take's normal sound.")
            if self.cleaning and not self.cleaned: self.no_cleaning("the clean-up did not run")
            for shape in self.shapes if self.fixing else ():
                for text in self.checked.get(shape, []): self.note("warn", text)
            videos = {shape: check_of(video, self.qa, self.rel) for shape, video in self.made.items()}
            result = {"edit": self.rel(self.out), "videos": videos, "warnings": list(self.warnings),
                      "seconds": self.seconds if self.seconds is not None else int(round(time.time() - self.t0))}
            told = os.path.join(self.out, "fixes.json")
            if self.fixing and os.path.isfile(told): result["fixes"] = self.rel(told)
            self.done(result)
            return
        reason, log = self.why(code)
        self.artifact("log", log or self.log or self.engine_log())
        whole = [v for v in self.made.values() if os.path.isfile(v)]
        if whole and not self.fixing: reason += " Finished before that: %s." % " and ".join(self.rel(v) for v in whole)
        self.failed(reason)

    def why(self, code):
        """-> (one plain sentence, the engine's own log or None)."""
        for text in reversed(self.err + self.lines):
            m = _STOPPED.search(text)
            if m:
                said = m.group(2).strip()
                if re.match(r"^\w*(Error|Exception)\b", said) or said == "it gave no reason":
                    return self.fault(DOING.get(m.group(1), "working")), m.group(3).strip()
                return base.capital(said), m.group(3).strip()
        if code == 0: return "The engine ended without making %s." % ("every video" if self.made else "a video"), None
        last = next((t.strip() for t in reversed(self.err + self.lines) if t.strip()), "")
        if not last or self.crashed() or re.match(r"^\w+(Error|Exception)\b", last):
            return self.fault(STEP_DOING.get(self.current, DOING.get("edit_take") if (self.current or "").startswith("render_")
                                             else "checking the video" if (self.current or "").startswith("check_") else "starting")), None
        return base.sentence(last), None
