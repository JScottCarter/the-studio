"""First-pass edit of a take, start to finish: plan, look, both shapes. Edit Take.bat runs this.

    <tts>\\.venv\\Scripts\\python.exe make_edit.py <take.mp4> [<take.mp4> ...] [--cut 45.6-51.1] [--no-grade]
        [--shapes 16x9,9x16] [--redo]

For each take, into <takes>\\..\\edit\\:
1. plan_edit.py: face track, word timings, trim, subtitles (<take>.srt), shot list (<take>_edit.json)
2. depth_take.py (only if the look blurs the background and the depth is not there yet)
3. grade_take.py with the look picked in the Look window (looks\\_active.txt, or --look office) -> <take>_graded.mp4 (made again when the take or the look is newer)
4. edit_take.py --plan: <take>_16x9.mp4 (subtitles beside it as <take>_16x9.srt, for YouTube) and
   <take>_9x16.mp4 (captions burned in, for Shorts, Reels and TikTok), each with an editable .blend.
To change the shots, edit <take>_edit.json and run this again: steps 1-3 are reused.

With --fix, faults are looked for before the video is made (edit_take.py --no-render, then qa_predict.py) and mended in
the plan (repair.py), keeping only what leaves fewer of them. Repairs that are no better together are tried in halves, so
a bad one does not sink the others: at most four looks in all. After the check of the finished video it may be mended and
made once more. The better one is kept, and <edit>\\fixes.json says what was fixed and what was not. While the second one
is made, the first waits in _build\\<take>\\first_video. After a stop, --put-back <edit> or the next start brings it back.

A program that runs this one can hand it HOOKS (runpy.run_path(..., init_globals={"HOOKS": ...})), an object with:
    python                                  the Python for the other steps
    after_plan(edit, base, plan)            called after every plan
    main_picture(take, work, depth_root, fps, blur, look, run, engine, env) -> {"take", "depth", "tweak", "stamp", "timeline"}:
                                            the file to grade, its depth, more slider changes, what else the graded picture depends on
    picture_made(picture, timeline)         called with the graded picture, new or used again
    grade_command(args, rate, face)         optional. The command that puts the look on, instead of Blender with grade_take.py: the
                                            same options, less --depth and --focus. It finds the background by itself.
                                            rate: the recording's in the plan. face: its tracked face (.json), or None
    grade_stamp(face)                       comes with it: what else such a graded picture depends on
    too_dark(accounts, plan, look, tweak, cam2_tweak, cam2_lift, work)
                                            optional. Faults named "black", as qa_edit.py writes them, that the look would make
"""
import argparse, collections, glob, json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = globals().get("HOOKS")
PY = HOOKS.python if HOOKS else sys.executable
OWN = HOOKS if getattr(HOOKS, "grade_command", None) else None          # it draws the looks itself


def active_look():
    """looks\\_active.txt names the look in use (the Look window sets it); default evening"""
    d = os.path.join(HERE, "looks")
    try: name = open(os.path.join(d, "_active.txt"), encoding="utf-8").read().strip() or "evening"
    except OSError: name = "evening"
    return os.path.join(d, (name if name.endswith(".json") else name + ".json"))


def patient(what, *args):
    for wait in (0.1, 0.3, 1.0, 3.0, None):              # a sync program or a scanner can hold a new file for a moment
        try: what(*args); return
        except PermissionError:
            if wait is None: raise
            time.sleep(wait)


def put_back(folder, copies=True):
    """The files Kept put aside, where they were again. Its list was written before each of them moved, so this also works
    after a stop at any moment, and twice. `copies`: also the ones that had stayed in their place too -> what is still held"""
    with open(os.path.join(folder, "names.json"), encoding="utf-8") as f: rows = json.load(f)["files"]
    edit = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(folder)))); stuck = []
    for name, there, _ in rows:                                   # the list lies in a folder that may come from anywhere
        if not os.path.realpath(os.path.join(edit, name)).startswith(os.path.realpath(edit) + os.sep) or there and os.path.basename(there) != there \
                or os.path.realpath(folder).startswith(os.path.realpath(os.path.join(edit, name)) + os.sep): raise ValueError("its list names a file outside this edit")
    for name, there, copied in rows:
        path, there = os.path.join(edit, name), there and os.path.join(folder, there)
        if copied and not copies or there and not os.path.exists(there): continue      # it never left, or is back already
        try:
            if os.path.isdir(path): shutil.rmtree(path)
            if there: patient(os.replace, there, path)
            elif os.path.isfile(path): os.remove(path)
        except OSError:
            if there: stuck.append(path)
    return stuck


ap = argparse.ArgumentParser()
ap.add_argument("takes", nargs="*")
ap.add_argument("--cut", help="stretches to remove, take seconds: 45.6-51.1[,70.2-71.0] (one take only)")
ap.add_argument("--look", help="a look name or file (default: the one picked in the Look window)")
ap.add_argument("--no-grade", action="store_true", help="cut the take as recorded (no look)")
ap.add_argument("--shapes", default="16x9,9x16")
ap.add_argument("--cam2-tweak", default="Sharpening=15,Clarity=8,Shadows=25,Blacks=-4,Contrast=40", help="look sliders changed for the second camera only (Name=value,...); '' for none")
ap.add_argument("--look-tweak", default="", help="look sliders changed for this edit only, every camera (Name=value,...): the review loop's small corrections. The look file is not changed")
ap.add_argument("--cam2-tweak-add", default="", help="more slider changes for the second camera, on top of --cam2-tweak (the review loop)")
ap.add_argument("--cam2-lift", type=float, default=1.0, help="second camera brighter (over 1) or darker before the look, when the check says the two faces differ in brightness")
ap.add_argument("--pickup", action="append", default=[], help="t0-t1=<file.mp4>[@p0-p1]: replace take seconds t0-t1 with the same words from another "
                "recording (a line read again later). The words are found in it, or give its seconds after @. Repeatable; one take only")
ap.add_argument("--no-pause-cut", default="", help="passed to plan_edit.py (the fix loop)")
ap.add_argument("--late-add", default="", help="passed to plan_edit.py (the fix loop)")
ap.add_argument("--pick-gain", default="", help="passed to edit_take.py (the fix loop)")
ap.add_argument("--join", default="", help="passed to plan_edit.py (the fix loop): take seconds of cuts the shot is carried through")
ap.add_argument("--shot-fix", default="", help="passed to plan_edit.py (the review loop): 123.4=wide,200.1=cam1")
ap.add_argument("--fixes", help="passed to edit_take.py (the review loop): a JSON file of caption and level fixes")
ap.add_argument("--voice", help="a finished voice track to use as it is (fixed in another program from handoff\\<name>_voice_raw.wav); same length as the edit")
ap.add_argument("--plan-only", action="store_true", help="stop after the plan (the fix loop tries a change on paper before rendering it)")
ap.add_argument("--no-watch", action="store_true", help="do not copy the finished videos to the WATCH folder (trial rounds of the fix loop)")
ap.add_argument("--redo", action="store_true", help="make the plan's steps again (face, words)")
ap.add_argument("--out", help="the edit folder (default: <takes>\\..\\edit). A new folder keeps an earlier edit to compare with")
ap.add_argument("--pauses", choices=["keep", "tidy", "tighter"], help="passed to plan_edit.py: every pause as recorded, the long ones shortened (as without this), or more of them")
ap.add_argument("--one-size", action="store_true", help="passed to plan_edit.py: the picture keeps one size from start to end, no closer shots at the cuts")
ap.add_argument("--fix", action="store_true", help="look for faults before the video is made and mend them in the plan; make it at most once more after the check. Never touches a spoken word")
ap.add_argument("--repairs", help="a repairs.json an earlier --fix wrote (<edit>\\_build\\<take>): start from the changes it had made")
ap.add_argument("--put-back", metavar="EDIT", help="after a stop while a video was made once more: bring the finished first one back into this edit folder, and do nothing else. Ends with 0 when it is back, 2 when there was none")
ap.add_argument("--no-tighten", action="store_true", help="leave every pause as recorded")
ap.add_argument("--no-check", action="store_true", help="skip the quality check at the end")
ap.add_argument("--source", choices=["auto", "teleprompter", "outside"], default="auto", help="where the take comes from. teleprompter: recorded here, so the look, the Sound check's settings for your microphone and the lip sync correction apply. outside: a finished recording from somewhere else (a studio, a phone, another program): no look unless --look names one, no microphone settings, lip sync left alone. auto (default): outside when the file name has no _take_NN in it")
ap.add_argument("--force-wide", action="store_true", help="make the wide video from an upright take anyway (it keeps only a strip across the middle)")
ap.add_argument("--deep-clean", action="store_true", help="a noisy room: take the room noise out of the voice with DeepFilterNet (needs deep-filter.exe in ..\\TakeEditor_tools\\deepfilter)")
a = ap.parse_args()
if a.put_back:
    lists = glob.glob(os.path.join(glob.escape(os.path.abspath(a.put_back)), "_build", "*", "first_video", "names.json"))
    if not lists: print("FIX no video is waiting to be put back", flush=True); sys.exit(2)
    for l_ in lists:
        try: held = put_back(os.path.dirname(l_))
        except (OSError, ValueError, KeyError, TypeError) as e: sys.exit("The finished video could not be put back (%s). It is safe in %s." % (e, os.path.dirname(l_)))
        if held: sys.exit("The finished video could not be put back, because another program holds %s. It is safe in %s." % (os.path.basename(held[0]), os.path.dirname(l_)))
        os.remove(l_); shutil.rmtree(os.path.dirname(l_), ignore_errors=True)
    print("FIX the finished video is back in its place", flush=True); sys.exit(0)
LOOK_GIVEN = bool(a.look)
if a.look and a.look.lower().startswith("style:"):
    # One of the five starting styles, fitted to this take (fit_look.py): its colour balanced, the style put on, the
    # exposure set from the face. Fitted once for a take and kept, so every round of the fix loop uses the same look.
    _st = a.look.split(":", 1)[1].strip().lower()
    if not a.takes or not os.path.isfile(a.takes[0]): sys.exit("Give me a take: make_edit.py <take.mp4>.")
    _tk = os.path.abspath(a.takes[0])                        # several takes at once: all get the look fitted to the first
    _lf = os.path.join(os.environ.get("LOCALAPPDATA", os.path.dirname(_tk)), "Teleprompter", "fitted_looks", os.path.splitext(os.path.basename(_tk))[0], _st.capitalize() + ".json")
    if not os.path.isfile(_lf) or os.path.getmtime(_lf) < os.path.getmtime(_tk):
        print("LOOK fitting the %s style to this take (about a minute)..." % _st, flush=True)
        _r = subprocess.run([PY, os.path.join(HERE, "fit_look.py"), _tk, "--style", _st, "--out", _lf], capture_output=True, text=True, encoding="utf-8", errors="replace")
        print((_r.stdout or "").strip(), flush=True)
        if _r.returncode != 0 or not os.path.isfile(_lf): sys.exit("LOOK the %s style could not be fitted to this take. %s" % (_st, ((_r.stderr or "") + (_r.stdout or "")).strip()[-600:]))
    a.look = _lf
if not a.look: a.look = active_look()
elif not os.path.isfile(a.look): a.look = os.path.join(HERE, "looks", a.look + ("" if a.look.endswith(".json") else ".json"))
lookname = os.path.splitext(os.path.basename(a.look))[0]

# ---- what was asked for is checked before any work starts: a wrong word ends in one sentence, not minutes later
import re
VIDEO = (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm")
if not a.takes: sys.exit("Give me a take: make_edit.py <take.mp4>. For the options, add --help.")
for t_ in a.takes:
    if not os.path.isfile(t_): sys.exit("I cannot find that take: %s. Drag the take's .mp4 onto Edit Take.bat." % os.path.abspath(t_))
    if not t_.lower().endswith(VIDEO): sys.exit("This file is not a video I can read: %s. A take is an .mp4 from the takes folder." % os.path.basename(t_))
for s_ in a.shapes.split(","):
    if s_ not in ("16x9", "9x16"): sys.exit('--shapes: "%s" is not a shape I can make. Use 16x9 (wide), 9x16 (tall), or both: --shapes 16x9,9x16.' % s_)
for part in (a.cut.split(",") if a.cut else []):
    m_ = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*", part)
    if not m_ or float(m_.group(1)) >= float(m_.group(2)):
        sys.exit('--cut: "%s" is not a stretch of the take. Give seconds from-to, for example --cut 45.6-51.1 (several: 45.6-51.1,70.2-71.0).' % part.strip())
if len(a.takes) > 1 and (a.cut or a.pickup):
    sys.exit("--cut and --pickup belong to one take: its seconds mean nothing in another. Run one take at a time with them.")
# A take the Teleprompter did not record is a finished recording from somewhere else. Nothing is known about its room,
# camera or microphone, so nothing made for this PC's camera and microphone is put on it (Dec 7: a studio video got the
# webcam's look, the headset's EQ and a lip sync shift, and came out worse than it went in).
OUTSIDE = a.source == "outside" or (a.source == "auto" and all(not re.search(r"_take_\d+", os.path.basename(t_)) for t_ in a.takes))
if OUTSIDE:
    print("SOURCE not recorded with the Teleprompter (no _take_NN in the name): treated as a finished recording from somewhere else.", flush=True)
    print("SOURCE   your microphone's Sound check settings are not applied, and the lip sync is left as it is.", flush=True)
    if not LOOK_GIVEN and not a.no_grade:
        a.no_grade = True; print("SOURCE   no look is applied: the picture stays as it came. Pick a look by name to add one.", flush=True)
if not a.no_grade:
    if not os.path.isfile(a.look):
        try: names = sorted(os.path.splitext(f)[0] for f in os.listdir(os.path.join(HERE, "looks")) if f.endswith(".json"))
        except OSError: names = []
        sys.exit('There is no look named "%s". The looks are: %s. Give one with --look <name>, pick one in the Look window, or use --no-grade for no look.' % (lookname, ", ".join(names) or "(none found)"))
    try:
        if not isinstance(json.load(open(a.look, encoding="utf-8")), dict): raise ValueError("it is not a list of sliders")
    except ValueError as e:
        sys.exit('The look file %s cannot be read (%s). Save the look again from the Look window, or pick another with --look <name>.' % (a.look, e))

blender = next((c for c in (os.environ.get("TELEPROMPTER_BLENDER", ""),
                            os.path.join(HERE, "..", "Blender", "blender-5.2.3", "blender.exe")) if c and os.path.exists(c)), None)
if not blender:
    sys.exit("Blender was not found. It should be in the Blender folder beside the TakeEditor folder (or set TELEPROMPTER_BLENDER to blender.exe).")
blender = os.path.abspath(blender)
fast = os.path.abspath(os.path.join(HERE, "..", "Blender", "tools", "run_fast.ps1"))
tts = next((c for c in (os.environ.get("TELEPROMPTER_TTS", ""), os.path.join(HERE, "tts"), os.path.join(HERE, "..", "tts"),
                        os.path.join(HERE, "..", "Blender", "tts")) if c and os.path.exists(os.path.join(c, "hf-cache"))), None)
env = dict(os.environ, HF_HUB_OFFLINE="1")
if tts: env["HF_HOME"] = os.path.abspath(os.path.join(tts, "hf-cache"))


def blend(*args):
    # without the exit code Blender ends well after a script that stopped, and half a video would count as a whole one
    cmd = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P"] + list(args)
    if os.path.exists(fast):
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", fast] + cmd
    return cmd


HOLD = None                              # a list: what a try on paper says is kept back until the try is


def tell(text):
    if HOLD is None: print(text, flush=True)
    else: HOLD.append(text)


def grade(args, rate, face=None):
    """put the look on one recording"""
    run(OWN.grade_command(args, rate, face) if OWN else blend(os.path.join(HERE, "grade_take.py"), "--", *args))


WARNED = []                              # every "warning:" line a step printed, said again at the end where it is seen
LOG = None                               # <edit>\_build\<take>_log.txt: everything every step printed, so a failure can be read afterwards


def log(text):
    if LOG:
        with open(LOG, "a", encoding="utf-8", errors="replace") as f: f.write(text + "\n")


def run(cmd, show=("PLAN", "  ", "EDIT shot", "EDIT wrote", "EDIT frames", "EDIT sound", "EDIT voice_clean", "GRADE", "DEPTH", "FOCUS", "QA"), ok_codes=(0,)):
    """run a step, echo its own report lines, keep all of it in the log, stop on failure"""
    log("\n---- %s  %s" % (time.strftime("%H:%M:%S"), " ".join('"%s"' % c if " " in c else c for c in cmd)))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, text=True,
                         encoding="utf-8", errors="replace")
    tail = []
    for line in p.stdout:
        tail = (tail + [line.rstrip()])[-25:]
        if " warning: " in line and line.rstrip() not in WARNED: WARNED.append(line.rstrip())
        if not any(k in line for k in ("append frame", "Append frame", "Fra:", "Saved:", " Time:", "| Rendering", "| Finished")): log(line.rstrip())
        if line.startswith(show) or " not applied" in line:
            tell(line.rstrip())
    code = p.wait()
    if code not in ok_codes:
        log("STEP FAILED (exit %d)" % code)
        # the plain sentence goes last: the Teleprompter's window shows the last line
        step = next((os.path.basename(c)[:-3] for c in cmd if c.endswith(".py")), os.path.basename(cmd[0]))
        said = [l.strip() for l in tail if l.strip()]
        crashed = any(l.startswith("Traceback") for l in said)       # a program fault: its last "...Error:" line is the reason
        own = ([l for l in said if "Error" in l] if crashed else []) or \
            [l for l in said if l.startswith(("PLAN ", "EDIT ", "QA ", "GRADE ", "DEPTH ", "FOCUS ", "PREP "))] or said or ["it gave no reason"]
        sys.exit("\n".join(tail) + "\nThe edit stopped at the step '%s'. What went wrong: %s. Details: %s" % (step, re.sub(r"^(PLAN|EDIT|QA|GRADE|DEPTH|FOCUS|PREP) ", "", own[-1])[:300].rstrip("."), LOG))
    return code


def graded(picture, stamp, make, need, kept=None):
    """Reuse a graded picture only if it was made from the same take, look and focus, and has every stretch the edit shows
    (its .json says). `need` is those stretches with less to spare than is graded: a repair that moves the picture by a
    few frames does not ask for the grade again. `kept`: the one replaced goes there."""
    side = picture + ".json"

    def spans(v): return [[float(x) for x in p.split("-")] for p in v.split(",") if "-" in p]
    try:
        old = json.load(open(side, encoding="utf-8"))
        same = os.path.exists(picture) and {k: v for k, v in old.items() if k not in ("only", "less")} == {k: v for k, v in stamp.items() if k != "only"} and \
            all(any(o0 <= n0 + 0.05 and n1 - 0.05 <= o1 for o0, o1 in spans(old.get("only", ""))) for n0, n1 in spans(need))
    except (OSError, ValueError, KeyError): same = False
    if same:
        print("GRADE reusing", picture, flush=True); return
    if kept: kept.aside(picture); kept.aside(side)
    less = make() + ".less"                                  # studio/look/grade.py: something in the look did not work this time
    if os.path.exists(less): os.remove(less); stamp = dict(stamp, less=True)
    json.dump(stamp, open(side, "w", encoding="utf-8"))


SPARE = 0.35                             # what the edit can show beyond a shot: a dissolve's frames, a small move of the picture


def used(pl, cam, shift=0.0, pad=0.75):
    """the stretches of a camera's file the edit shows, as grade_take's --only (seconds in that file)"""
    spans = []
    for s in pl["shots"]:
        if (s.get("cam", 1) == 2) != (cam == 2) or "pick" in s: continue
        t0, t1 = max(0.0, s["t0"] - shift - pad), s["t1"] - shift + pad
        if spans and t0 <= spans[-1][1]: spans[-1][1] = t1
        else: spans.append([t0, t1])
    return ",".join("%.2f-%.2f" % tuple(s) for s in spans)


look = json.load(open(a.look, encoding="utf-8")) if os.path.isfile(a.look) and not a.no_grade else {}


def tweaks(*parts):
    """Name=value lists joined; a later one wins on the same slider"""
    d = {}
    for p in parts:
        for kv in (p or "").split(","):
            if "=" in kv: d[kv.split("=")[0].strip()] = kv.split("=")[1].strip()
    return ",".join("%s=%s" % kv for kv in d.items())


# ---- fixing (--fix): what is in force, what was found, and which try is better
SPANS = ("cut", "no_pause_cut", "join", "shot_fix", "late_add")          # these change the plan; the others only the video
SETTINGS = SPANS + ("pick_gain", "cam2_lift", "look_tweak")
NAMES = {"dead_air": "long pauses", "short_shot": "short shots", "jump": "jumps at the cuts", "lip_sync": "lips against sound",
         "camera_light": "light in the two cameras", "black": "black pictures", "pickup_level": "loudness of the line you read again",
         "pickup_color": "color of the line you read again", "caption_time": "caption times", "caption_fit": "caption size",
         "caption_words": "caption words", "head_edge": "room around the head", "loudness": "loudness", "clipping": "distorted sound",
         "missing_frames": "missing pictures"}


def settle(now, new):
    """The settings in force, with these put over them. Only the ones this program knows."""
    d = dict(now)
    for k, v in (new or {}).items():
        if k not in SETTINGS or v is None: log("FIX the setting %s is not one of mine, left out" % k); continue
        if k == "cam2_lift": d[k] = min(2.0, max(0.5, float(v)))
        else: d[k] = ",".join(str(x) for x in v) if isinstance(v, list) else str(v)
    return d


def plain(v):
    """A setting without the way it is written: 45.6-51.1 and 45.600-51.100 are the same cut"""
    return sorted(re.sub(r"\+?(\d+(?:\.\d+)?)", lambda m: "%.2f" % float(m.group(1)), p.strip()) for p in str(v).split(",") if p.strip())


def in_force(now): return {k: v for k, v in now.items() if v not in ("", 1.0)}


def found(files):
    """Every fault and everything not measured, for all the shapes. None when one of the files does not say: half an answer
    would make a video look better than it is."""
    got = {"problems": [], "blind": []}
    for f in files:
        try: d = json.load(open(f, encoding="utf-8"))
        except (OSError, ValueError): return None
        if not isinstance(d, dict) or not isinstance(d.get("problems"), list): return None
        got["problems"] += [dict(p, in_=f) for p in d["problems"] if isinstance(p, dict) and p.get("level") in ("FAIL", "WARN")]
        got["blind"] += [dict(b, in_=f) for b in d.get("not_measured") or [] if isinstance(b, dict)]
    return got


def score(now, before=None):
    """(faults, warnings): smaller is better. A fault that cannot be measured any more is not a fault mended: it still counts."""
    rows = list(now["problems"])
    if before:
        # a reason counts by its words: the seconds in it move with the edit
        count = lambda d: collections.Counter((b["in_"], b.get("code"), re.sub(r"\d[\d:.]*", "#", str(b.get("why")))) for b in d["blind"])
        blind = {(f, c) for f, c, _why in count(now) - count(before)}
        rows += [p for p in before["problems"] if (p["in_"], p.get("code")) in blind]
    return sum(p["level"] == "FAIL" for p in rows), sum(p["level"] == "WARN" for p in rows)


def number(v): return isinstance(v, (int, float)) and not isinstance(v, bool)


def moment(t, segs):
    """A second of the edit -> (which recording, its second there)"""
    for kind, s0, s1, i_, gap, e0 in segs:
        if number(t) and e0 - 1e-6 <= t < e0 + s1 - s0: return kind, i_, s0 + t - e0
    return None


def when(m, segs):
    """...and back: the second of another edit. A moment that was cut out is where that cut is now."""
    if not m: return None
    same = [g for g in segs if g[0] == m[0] and g[3] == m[1]] if m[0] == "pick" else [g for g in segs if g[0] == "take"]
    for kind, s0, s1, i_, gap, e0 in same:
        if m[2] < s1: return round(e0 + max(0.0, m[2] - s0), 2)
    return None


def like(p, q):
    """Do these two speak of the same fault?"""
    a_, b_ = p.get("t", p.get("t0")), q.get("t", q.get("t0"))
    if p.get("code") != q.get("code"): return False
    one, two = (d if isinstance(d, dict) else {} for d in (p.get("about") or p.get("data"), q.get("about") or q.get("data")))
    if any(k in one and k in two and one[k] != two[k] for k in ("camera", "pickup", "what", "part")): return False      # another camera, or another thing about it
    # two shots meet at a cut: the head in the one beside it is a fault of its own
    if p.get("code") == "head_edge" and one.get("framing") and two.get("framing") and one["framing"] != two["framing"]: return False
    if number(a_) and number(b_): return abs(a_ - b_) < 1.5
    return a_ is None and b_ is None and (p.get("code") != "other" or bool(one.get("what") and two.get("what")) or p.get("text") == q.get("text"))


def cut_list(text): return [[float(x) for x in p.split("-")] for p in (text or "").split(",") if "-" in p]


def cuts_words(new, old, words):
    """Does this list of cuts take out a word that the person's own list leaves in, or put back what it takes out?"""
    new, old = cut_list(new), cut_list(old)
    if any(not any(n0 <= o0 + 0.01 and o1 - 0.01 <= n1 for n0, n1 in new) for o0, o1 in old): return True
    hit = lambda w, spans_: any(min(w["t1"], c1) - max(w["t0"], c0) > 0.02 for c0, c1 in spans_)
    return any(hit(w, new) and not hit(w, old) for w in words)


def attempt(what, *args):
    """A try that may fail: the reason goes to the log and the edit goes on without it."""
    try: return what(*args)
    except SystemExit as e: log("FIX this try stopped: %s" % e)
    except Exception as e: log("FIX this try stopped: %s: %s" % (type(e).__name__, e))
    return None


class Kept:
    """Files of an edit put aside while others are made in their place. They come back if those are no better."""

    def __init__(self, folder, holds="The finished video"):
        self.folder, self.holds, self.rows, self.warned = folder, holds, [], list(WARNED)
        if os.path.isdir(folder): os.replace(folder, folder + time.strftime("_%Y%m%d_%H%M%S"))      # left by a run that was stopped: it may hold a video
        os.makedirs(folder)

    def aside(self, path, copy=False):
        if any(path == p for p, _t, _c in self.rows): return
        there = "%03d%s" % (len(self.rows), os.path.splitext(path)[1]) if os.path.exists(path) else None
        self.rows.append((path, there, copy))
        names, edit = os.path.join(self.folder, "names.json"), os.path.dirname(os.path.dirname(os.path.dirname(self.folder)))
        with open(names + ".new", "w", encoding="utf-8") as f: json.dump({"version": 1, "files": [(os.path.relpath(p, edit), t, c) for p, t, c in self.rows]}, f)
        patient(os.replace, names + ".new", names)           # first the list, then the move: a stop between them loses nothing
        there = there and os.path.join(self.folder, there)
        if there and copy: patient(shutil.copy2, path, there + ".part"); patient(os.replace, there + ".part", there)
        elif there: patient(os.replace, path, there)

    def back(self):
        WARNED[:] = self.warned
        stuck = put_back(self.folder) if self.rows else []
        if stuck: sys.exit("%s could not be put back in its place, because another program holds %s. It is safe in %s." % (self.holds, os.path.basename(stuck[0]), self.folder))
        self.drop()

    def drop(self):
        try: patient(os.remove, os.path.join(self.folder, "names.json"))      # first the list, or a stop here would bring back half of it
        except OSError as e: log("FIX the list of files put aside is still there: %s" % e)
        shutil.rmtree(self.folder, ignore_errors=True)


# depth frames live outside OneDrive (a 12-minute take is 22,000 of them); TELEPROMPTER_DEPTH moves them (tests)
DEPTH = os.environ.get("TELEPROMPTER_DEPTH") or os.path.join(os.environ.get("LOCALAPPDATA", ""), "Teleprompter", "depth")
for take in a.takes:
    t_start = time.time()
    take = os.path.abspath(take)
    base = os.path.splitext(os.path.basename(take))[0]
    edit = os.path.abspath(a.out) if a.out else os.path.join(os.path.dirname(os.path.dirname(take)), "edit")
    work = os.path.join(edit, "_build", base)
    os.makedirs(work, exist_ok=True)
    LOG = os.path.join(edit, "_build", base + "_log.txt")
    log("\n\n======== %s  %s  look %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), take, a.look))
    print("\n==== %s" % base, flush=True)

    # First: what is this recording like as it came? The same check the finished video gets, run on the source. It says
    # what needs correcting, and the edit is then held against it (qa_edit.py --source-check): nothing may come out worse.
    src_dir = os.path.join(work, "source"); src_q = os.path.join(src_dir, base + "_QA.json")
    if not a.no_check and not a.plan_only:
        if not (os.path.exists(src_q) and os.path.getmtime(src_q) >= os.path.getmtime(take)):
            print("EVALUATE looking at the recording as it came (about a minute)...", flush=True)
            subprocess.run([PY, os.path.join(HERE, "qa_edit.py"), take, "--out-dir", src_dir], capture_output=True, text=True, env=env)
        try:
            for lv_, tx_ in json.load(open(src_q, encoding="utf-8"))["results"]:
                if "checked without a plan" in tx_ or "captions" in tx_ or "caption" in tx_: continue
                print("EVALUATE %-4s %s" % ({"FAIL": "FIX", "WARN": "NOTE", "PASS": "good", "INFO": ""}.get(lv_, lv_), tx_), flush=True)
        except (OSError, ValueError, KeyError): print("EVALUATE the recording could not be evaluated, so the edit will not be compared with it", flush=True)
    cmd = [PY, os.path.join(HERE, "plan_edit.py"), "--take", take, "--out", edit]
    # A correction chosen from the evaluation: a face that already fills the recording leaves no room to go closer
    # (Dec 8: the studio video's "medium" shot put the hair on the top edge and softened the eyes, 3.9 to 3.2).
    try: face_ = float((json.load(open(src_q, encoding="utf-8")).get("pic") or {}).get("size") or 0)
    except (OSError, ValueError, TypeError): face_ = 0.0
    if a.one_size: cmd += ["--one-size"]
    elif face_ > 0.42:
        cmd += ["--max-size", "wide"]
        print("EVALUATE FIX  the face already fills %.0f%% of the picture's height, so no closer shots are made: the whole video keeps the recording's framing" % (100 * face_), flush=True)
    WARNED.clear()
    if a.no_tighten: cmd += ["--no-tighten"]
    if a.pauses: cmd += ["--pauses", a.pauses]
    if OUTSIDE: cmd += ["--no-sync"]
    if len(a.takes) == 1:
        for p_ in a.pickup: cmd += ["--pickup", p_]
    plan = os.path.join(edit, base + "_edit.json"); stamp_file = os.path.join(work, "plan_written.json")
    now = {k: getattr(a, k) or "" for k in SETTINGS}; now["cam2_lift"] = float(a.cam2_lift)
    if len(a.takes) > 1: now["cut"] = ""
    if a.repairs:
        try: now = settle(now, json.load(open(a.repairs, encoding="utf-8"))["args"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e: sys.exit("The list of earlier repairs cannot be read (%s): %s." % (a.repairs, e))

    def make_plan(now, redo=False):
        c_ = cmd + (["--redo"] if redo else []) + ["--%s=%s" % (k.replace("_", "-"), now[k]) for k in SPANS if now[k]]
        run(c_)
        pl_ = json.load(open(plan, encoding="utf-8"))
        if HOOKS: HOOKS.after_plan(edit, base, pl_)
        return pl_

    first = os.path.join(work, "first_video")
    if os.path.isfile(os.path.join(first, "names.json")):          # a run was stopped while it made its second video
        try: held = put_back(first, copies=False)                   # not the plan: it is made again, and may be changed by hand by now
        except (OSError, ValueError, KeyError, TypeError) as e: held = [str(e)]
        if held: print("FIX warning: an earlier finished video could not be put back (%s). It is safe in %s." % (os.path.basename(held[0]), os.path.dirname(first)), flush=True)
        else:
            os.remove(os.path.join(first, "names.json")); shutil.rmtree(first, ignore_errors=True)
            print("FIX the video that was finished before the last stop is back in its place", flush=True)
    pl = make_plan(now, a.redo)
    if a.plan_only: continue
    shapes_ = a.shapes.split(","); size_ = pl.get("size") or [0, 0]
    if size_[1] > size_[0] * 1.15 and "16x9" in shapes_ and not a.force_wide:
        # an upright picture in a wide frame keeps a strip across the face and loses the rest (seen Dec 7: forehead and chin cut off)
        shapes_ = [s_ for s_ in shapes_ if s_ != "16x9"] or ["9x16"]
        print("SHAPE this take is upright (%d x %d). A wide video would keep only a strip across the middle and cut off the head, so the wide one is not made; the tall one is." % tuple(size_), flush=True)
    blur = look.get("Background Blur", 0) > 0
    minutes = lambda secs: "about %d min" % max(1, round(secs / 60.0))     # callers pass render seconds (about 14 frames a second here)

    def focus_for(face_json, depth_dir, out_json):
        """the focus follows his face (focus_track.py); None if it cannot be worked out"""
        if OWN or not (blur and os.path.isdir(depth_dir) and os.path.exists(face_json)): return None
        head = os.path.normpath(depth_dir) + "_head"
        newer = lambda p, q: os.path.exists(p) and os.path.exists(q) and os.path.getmtime(p) >= os.path.getmtime(q)
        if newer(out_json, face_json) and os.path.isdir(head) and len(os.listdir(head)) >= len(os.listdir(depth_dir)) and                 json.load(open(out_json)).get("head") == head:
            return out_json
        code = run([PY, os.path.join(HERE, "focus_track.py"), "--face", face_json, "--depth", depth_dir, "--out", out_json,
                    "--head", head], ok_codes=(0, 1))
        return out_json if code == 0 else None

    hooked = []

    def pictures(pl, now, kept=None):
        """The look on every recording the edit shows -> the pictures to cut: main camera, second camera, pickups"""
        picture = None
        if not a.no_grade:
            depth = os.path.join(DEPTH, base + "_depth")
            if blur and not HOOKS and not os.path.isdir(depth):
                print("DEPTH finding depth for the background blur (about as long as the take itself)...", flush=True)
                run([PY, os.path.join(HERE, "depth_take.py"), "--take", take, "--out", DEPTH])
            picture = os.path.join(edit, base + "_graded_" + lookname + ".mp4")
            late1 = -pl.get("picture_late", 0.0)
            only, need = used(pl, 1, late1), used(pl, 1, late1, SPARE)          # a late picture: the frames shown come later in the file
            stamp = {"take": [take, os.path.getmtime(take)], "look": {k: v for k, v in look.items() if not k.startswith("Vignette")}, "only": only, "focus": bool(blur), "v": 4}
            source, tweak = take, now["look_tweak"]
            if HOOKS:
                if not hooked: hooked.append(HOOKS.main_picture(take, work, DEPTH, pl["fps"], blur, look, run, HERE, env))      # once for a take: nothing in it depends on the plan
                source, depth, tweak = hooked[0]["take"], hooked[0]["depth"], tweaks(hooked[0]["tweak"], tweak)
                stamp.update(hooked[0]["stamp"])
            if tweak: stamp["tweak"] = tweak
            face1 = os.path.join(work, "face.json")
            if OWN: stamp.update(OWN.grade_stamp(face1))

            def make():
                fj = None if HOOKS else focus_for(os.path.join(work, "face.json"), depth, os.path.join(work, "focus.json"))
                secs = sum(float(p.split("-")[1]) - float(p.split("-")[0]) for p in only.split(","))
                print("GRADE applying the look '%s' to the %d s of the take the edit uses (%s)..." % (lookname, secs, minutes(secs * 30 / 14)), flush=True)
                cmd = ["--take", source, "--look", a.look, "--out", edit, "--only", only] + ([] if OWN else ["--depth", depth + "_head" if fj else depth])
                if fj: cmd += ["--focus", fj]
                if tweak: cmd += ["--tweak", tweak]
                grade(cmd, pl["fps"], face1)
                os.replace(os.path.join(edit, base + "_graded.mp4"), picture); return os.path.join(edit, base + "_graded.mp4")
            graded(picture, stamp, make, need, kept)
            if HOOKS: HOOKS.picture_made(picture, hooked[0]["timeline"])

        # the second camera gets the same look, if the plan cuts to it: matched to the main camera first, its own focus
        picture2 = None
        if picture and pl.get("cam2") and any(s.get("cam") == 2 for s in pl["shots"]):
            c2 = pl["cam2"]["file"]; b2 = os.path.join(work, "cam2")
            os.makedirs(b2, exist_ok=True)
            picture2 = os.path.join(edit, base + "_cam2_graded_" + lookname + ".mp4")
            d2 = os.path.join(DEPTH, "cam2")
            late2 = pl["cam2"]["lag"] - pl["cam2"].get("picture_late", 0.0)
            only2, need2 = used(pl, 2, late2), used(pl, 2, late2, SPARE)
            c2t = tweaks(now["look_tweak"], a.cam2_tweak, a.cam2_tweak_add) if (now["look_tweak"] or a.cam2_tweak_add) else a.cam2_tweak
            gain = [round(v * now["cam2_lift"], 3) for v in pl["cam2"].get("gain", [1, 1, 1])]
            stamp2 = {"take": [c2, os.path.getmtime(c2)], "look": {k: v for k, v in look.items() if not k.startswith("Vignette")}, "only": only2, "focus": bool(OWN and blur), "gain": gain, "sat": pl["cam2"].get("sat"), "tweak": c2t, "v": 4}
            k2 = pl["cam2"].get("contrast") or {}
            if k2: stamp2["contrast"] = [k2["c"]] + [round(v * now["cam2_lift"], 5) for v in k2["pivot_linear"]]
            face2 = os.path.join(b2, "face.json")
            if OWN: stamp2.update(OWN.grade_stamp(face2))

            def make2():
                # no background blur on the second camera with Blender: it is a side angle with a plain wall, the blur gained
                # nothing there and its edge ate into the speaker's hair, ear and hands. The Studio's own look finds the
                # person, so there both cameras get the whole look: blur, retouching and the light on the face
                secs = sum(float(p.split("-")[1]) - float(p.split("-")[0]) for p in only2.split(","))
                print("GRADE applying the look '%s' to the second camera's %d s (%s)..." % (lookname, secs, minutes(secs * 30 / (14 if OWN and blur else 45))), flush=True)
                cmd = ["--take", c2, "--look", a.look, "--out", b2,
                       "--only", only2, "--gain", ",".join("%g" % v for v in gain)] + ([] if OWN else ["--no-blur"])
                if k2: cmd += ["--contrast", ",".join("%g" % v for v in stamp2["contrast"])]
                if pl["cam2"].get("sat"): cmd += ["--sat", "%g" % pl["cam2"]["sat"]]
                if c2t: cmd += ["--tweak", c2t]
                grade(cmd, pl["cam2"].get("fps"), face2)
                os.replace(os.path.join(b2, base + "_graded.mp4"), picture2); return os.path.join(b2, base + "_graded.mp4")
            graded(picture2, stamp2, make2, need2, kept)

        # pickups get the same look as the main camera, each from its own file (its own depth and focus)
        pick_pics = []
        for n_, pk in enumerate(pl.get("pickups", []) if picture else []):
            pf = pk["file"]; pb = os.path.splitext(os.path.basename(pf))[0]; wkp = os.path.join(work, "pick_" + pb)
            depth_p = os.path.join(DEPTH, pb + "_depth")
            if blur and not OWN and not os.path.isdir(depth_p):
                print("DEPTH finding depth for the pickup's background blur...", flush=True)
                run([PY, os.path.join(HERE, "depth_take.py"), "--take", pf, "--out", DEPTH])
            pic = os.path.join(edit, "%s_pickup%d_graded_%s.mp4" % (base, n_ + 1, lookname))
            late = pk.get("picture_late", 0.0)
            only_p, need_p = ("%.2f-%.2f" % (max(0.0, pk["p0"] + late - pad), pk["p1"] + late + pad) for pad in (0.75, SPARE))
            stamp_p = {"take": [pf, os.path.getmtime(pf)], "look": {k: v for k, v in look.items() if not k.startswith("Vignette")}, "only": only_p, "focus": bool(blur), "v": 4}
            if now["look_tweak"]: stamp_p["tweak"] = now["look_tweak"]
            gain_p = (pk.get("match") or {}).get("color_linear")                 # brings it to the take's own color, before the look
            if gain_p: stamp_p["gain"] = gain_p
            face_p = os.path.join(wkp, "face.json")
            if OWN: stamp_p.update(OWN.grade_stamp(face_p))

            def make_p(pf=pf, pb=pb, wkp=wkp, depth_p=depth_p, pic=pic, only_p=only_p, gain_p=gain_p, face_p=face_p, rate_p=pk.get("fps")):
                fj = focus_for(face_p, depth_p, os.path.join(wkp, "focus.json"))
                print("GRADE applying the look '%s' to the pickup %s..." % (lookname, only_p), flush=True)
                cmd = ["--take", pf, "--look", a.look, "--out", wkp, "--only", only_p] + ([] if OWN else ["--depth", depth_p + "_head" if fj else depth_p])
                if fj: cmd += ["--focus", fj]
                if now["look_tweak"]: cmd += ["--tweak", now["look_tweak"]]
                if gain_p: cmd += ["--gain", ",".join("%g" % v for v in gain_p)]
                grade(cmd, rate_p, face_p)
                os.replace(os.path.join(wkp, pb + "_graded.mp4"), pic); return os.path.join(wkp, pb + "_graded.mp4")
            graded(pic, stamp_p, make_p, need_p, kept)
            pick_pics.append(pic)
        return picture, picture2, pick_pics

    profile = os.path.exists(os.environ.get("STUDIO_VOICE_PROFILE") or os.path.join(os.path.dirname(take), "voice_profile.json"))
    account = lambda shape: os.path.join(edit, "_build", "%s_%s_segs.json" % (base, shape))
    video = lambda shape: os.path.join(edit, "%s_%s.mp4" % (base, shape))

    def make_shape(shape, now, pics=None):
        """One video from the plan. Without its pictures only the account of it is written (docs/EDIT_DESCRIPTION.md)."""
        cmd = [os.path.join(HERE, "edit_take.py"), "--", "--take", take, "--plan", plan, "--shape", shape, "--out", edit]
        picture, picture2, pick_pics = pics or (None, None, [])
        if picture: cmd += ["--picture", picture]
        if picture2: cmd += ["--picture2", picture2]
        for p_ in pick_pics: cmd += ["--pick-picture", p_]
        if now["pick_gain"]: cmd += ["--pick-gain=" + now["pick_gain"]]
        if a.fixes: cmd += ["--fixes", os.path.abspath(a.fixes)]
        if a.voice: cmd += ["--voice", os.path.abspath(a.voice)]
        if not a.no_grade and look.get("Vignette", 0):   # the grade leaves the vignette out: it belongs on the framed shot
            cmd += ["--vignette=%g,%g" % (look["Vignette"], look.get("Vignette Feather", 50))]
        if shape == "9x16": cmd += ["--burn"]
        # No look means the picture as it came: without this edit_take.py lifts the mid-tones by 1.15 (a help for a dim
        # webcam once, and the reason a studio video came out brighter and less warm than its source, Dec 7).
        if a.no_grade or not pics: cmd += ["--gamma", "1.0"]
        if OUTSIDE: cmd += ["--max-squash", "3"]           # a finished recording keeps its dynamics
        # the Sound check's settings for this mic and room (EQ, compression, air), saved beside the takes
        if a.deep_clean: cmd += ["--deep-clean"]        # a noisy room: DeepFilterNet first, then the usual clean-up
        elif not OUTSIDE and profile: cmd += ["--clean"]
        if not pics: cmd += ["--no-render"]
        run(blend(*cmd))

    def make_videos(pl, now, kept=None):
        """The look, the videos and their checks -> the videos"""
        pics = pictures(pl, now, kept)
        for shape in shapes_:
            print("EDIT %s..." % shape, flush=True)
            make_shape(shape, now, pics)
        if a.no_check: return
        for mp4 in map(video, shapes_):
            print("QA checking %s..." % os.path.basename(mp4), flush=True)
            meant_ = ",".join(([] if a.no_grade else ["look"]) + (["sound"] if (a.deep_clean or a.voice or (a.fixes and json.load(open(a.fixes, encoding="utf-8")).get("polish")) or (not OUTSIDE and profile)) else []))
            code = run([PY, os.path.join(HERE, "qa_edit.py"), mp4, "--plan", plan] + (["--source-check", src_q, "--intended=" + meant_] if os.path.exists(src_q) else []), ok_codes=(0, 2))
            print("QA %s: %s (read %s)" % (os.path.basename(mp4), "PASS" if code == 0 else "FAIL", os.path.splitext(mp4)[0] + "_QA.txt"), flush=True)

    # ---- fixing
    guess = [os.path.join(edit, "_build", "%s_%s_predicted.json" % (base, s_)) for s_ in shapes_]
    checks = [video(s_)[:-4] + "_QA.json" for s_ in shapes_]
    refused_keys = []                                                 # the repairs in a try that was taken back: never proposed again
    fixed, refused, why_not = [], [], []                # what was mended; settings that were no better; why a fault is still there

    def by_hand():
        """Was the shot list changed by the person? A plan the Studio only carried over from an earlier version is not."""
        import hashlib
        try: st_ = json.load(open(stamp_file, encoding="utf-8"))
        except (OSError, ValueError): return True
        return hashlib.sha1(open(plan, "rb").read().replace(b"\r\n", b"\n")).hexdigest() not in (st_.get("sha"), st_.get("carried"))

    def replan(now):
        """A new plan with other settings. A carried plan is not taken for one changed by hand (plan_edit.py puts those aside)."""
        try:
            st_ = json.load(open(stamp_file, encoding="utf-8"))
            if st_.get("carried"):
                with open(stamp_file + ".new", "w", encoding="utf-8") as f: json.dump({"sha": st_["carried"], "asked": st_.get("asked")}, f)
                os.replace(stamp_file + ".new", stamp_file)
        except (OSError, ValueError): pass
        WARNED.clear()
        return make_plan(now)

    def look_ahead(now):
        """Write down both videos without making them, and look for faults in that"""
        for shape, out_ in zip(shapes_, guess):
            if os.path.exists(out_): os.remove(out_)
            make_shape(shape, now)
            run([PY, os.path.join(HERE, "qa_predict.py"), account(shape), "--plan", plan, "--out", out_], ok_codes=(0, 2))
        if look and hasattr(OWN, "too_dark"):              # minutes of drawing saved: the darkness of a look shows in a few frames
            rows = attempt(OWN.too_dark, [account(s_) for s_ in shapes_], json.load(open(plan, encoding="utf-8")), look, now["look_tweak"], tweaks(now["look_tweak"], a.cam2_tweak, a.cam2_tweak_add), now["cam2_lift"], work)
            if rows != [] and os.path.exists(guess[0]):
                with open(guess[0], encoding="utf-8") as f: d = json.load(f)
                if rows is None: d["not_measured"] += [{"code": c_, "why": "The look could not be tried on a few frames."} for c_ in ("black", "camera_light")]      # not a fault mended
                else: d["problems"] += rows
                with open(guess[0], "w", encoding="utf-8") as f: json.dump(d, f)
        return found(guess)

    def segs_now(): return json.load(open(account(shapes_[0]), encoding="utf-8"))["segs"]

    def ask_repair(files, now, others=()):
        """-> (the settings with its repairs, what it says they mend, what it leaves, the repairs' keys). `others`: not these"""
        state, out_ = os.path.join(work, "repair_state.json"), os.path.join(work, "repair.json")
        with open(state, "w", encoding="utf-8") as f: json.dump({"version": 1, "args": in_force(now), "refused": refused_keys + list(others),
                       "look": {k: v for k, v in look.items() if isinstance(v, (int, float))}}, f)
        if os.path.exists(out_): os.remove(out_)
        run([PY, os.path.join(HERE, "repair.py"), "--problems"] + files + ["--plan", plan, "--segs", account(shapes_[0]), "--state", state, "--out", out_])
        r = json.load(open(out_, encoding="utf-8")); new = settle(now, r.get("args")); new = {k: now[k] if plain(v) == plain(now[k]) else v for k, v in new.items()}; rows = [x for x in r.get("fixed") or [] if isinstance(x, dict)]
        if new["cut"] != now["cut"]:
            words_ = json.load(open(pl["words"], encoding="utf-8"))["words"]
            if cuts_words(new["cut"], now["cut"], words_):
                log("FIX a repair wanted to cut %s, which holds a word: not done" % new["cut"]); new["cut"] = now["cut"]
                why_not.extend(dict(x, why="Mending it would have cut a spoken word.") for x in rows)
        if by_hand() and any(new[k] != now[k] for k in SPANS):
            for k in SPANS: new[k] = now[k]
            why_not.extend(dict(x, why="The shots were changed by hand or in a review, so they were left as they are.") for x in rows)
        return new, rows, [x for x in r.get("left") or [] if isinstance(x, dict)], r.get("keys") or []

    def halves(keys):
        """The same repairs in two parts, each as what to leave out: one bad repair must not sink the others."""
        n = (len(keys) + 1) // 2
        return [keys[n:], keys[:n]] if len(keys) > 1 else []

    def put_aside(name, holds):
        """An empty place for files, or None: mending is a help, and must never cost the video"""
        try: return Kept(os.path.join(work, name), holds)
        except OSError as e: log("FIX nothing can be put aside in %s: %s" % (name, e))

    def framing_at(t, x):
        """the size of the shot at that second as it was really made: the plan can keep another than a repair asked for"""
        try:
            with open(account(shapes_[0]), encoding="utf-8") as f: made = json.load(f)
            f_ = int((t + 0.001) * made["fps"] + 0.01); size = next((q["size"] for q in made["parts"] if q["rec"] <= f_ < q["rec"] + q["n"]), None)
            if size: return size
        except (OSError, ValueError, KeyError, TypeError): pass
        return "medium" if "a little wider" in str(x.get("how")) else "wide"

    def mended(rows, segs_was, seen):
        """Of what a repair says it mends, what is really gone. Its moments are kept by the recording: the edit's seconds move."""
        segs_ = segs_now()
        for x in rows:
            m_ = moment(x.get("t"), segs_was); there = dict(x, t=when(m_, segs_))
            if x.get("code") == "head_edge": there["about"] = dict(x.get("about") or {}, framing=framing_at(there["t"], x))       # as that shot is now
            if not any(like(there, q) for q in seen["problems"] + [f_ for f_, _m in fixed]): fixed.append((there, m_))      # both shapes name it: once is enough

    if a.fix and not all(os.path.isfile(os.path.join(HERE, n_)) for n_ in ("qa_predict.py", "repair.py")):
        a.fix = False; print("FIX warning: a part of the editor is missing, so faults are only reported this time, not mended.", flush=True)
    seen, looks, LOOKS = None, 1, 4                    # looks on paper before the video is made, the first one too
    if a.fix:
        print("FIX looking for faults before the video is made...", flush=True)
        HOLD = []
        seen = attempt(look_ahead, now); HOLD = None
        if seen is None: print("FIX warning: the Studio could not look for faults before making the video. The finished video is still checked.", flush=True)
        rounds, parts = 0, []
        while seen and seen["problems"] and looks < LOOKS:
            whole = not parts; rounds += whole
            if rounds > 2 + 2 * any(p_["level"] == "FAIL" and p_["code"] == "black" for p_ in seen["problems"]): break      # a dark look has two steps more
            others = [] if whole else parts.pop(0)
            HOLD = []; got = attempt(ask_repair, guess, now, others); HOLD = None
            if not got or got[0] == now or got[0] in refused:
                if whole: break
                continue
            new, rows, _left, keys = got
            if whole: print("FIX fixing the plan before the video is made...", flush=True)
            kept = put_aside("before_fix", "The shot list")
            if not kept: break
            try:
                for f_ in [plan, stamp_file, os.path.join(edit, base + "_notes.txt")] + guess + [account(s_) for s_ in shapes_]: kept.aside(f_, copy=True)
            except OSError as e: log("FIX the shot list could not be copied: %s" % e); kept.drop(); break      # nothing was changed yet
            segs_was, HOLD = segs_now(), []; looks += 1
            pl2 = attempt(replan, new) if any(new[k] != now[k] for k in SPANS) else pl
            seen2 = attempt(look_ahead, new) if pl2 else None
            said, HOLD = HOLD, None
            if seen2 and score(seen2, seen) < score(seen):
                for l_ in said:
                    if l_.startswith(("PLAN ", "  ")) or " not applied" in l_: print(l_, flush=True)
                pl, now, seen = pl2, new, seen2; mended(rows, segs_was, seen); kept.drop()
            else:
                kept.back(); refused.append(new)
                why_not.extend(dict(x, why="A change was tried, and it did not make the video better.") for x in rows)
                parts = halves(keys) if whole else parts
                if not (whole and parts): refused_keys.extend(keys)
        # What is still there is said now, before the long part, while there is still time to stop and choose
        for p_ in {q["text"]: q for q in (seen or {"problems": []})["problems"] if q["level"] == "FAIL"}.values(): print("FIX warning: Not mended before the video is made: %s" % p_["text"], flush=True)
    if a.fix:                                              # what this plan was made with: a stop in the second video keeps this one
        with open(os.path.join(work, "repairs.json"), "w", encoding="utf-8") as f: json.dump({"version": 1, "args": in_force(now)}, f)
    make_videos(pl, now)

    if a.fix and not a.no_check:
        real, left, stopped = found(checks), [], False
        HOLD = []; got = attempt(ask_repair, checks, now) if real and real["problems"] else None; HOLD = None
        if real and real["problems"]: stopped = not got
        if got:
            new, rows, left, keys = got
            # what may go into the second video: all the repairs, or a half of them if that is no better on paper
            tries = [got]; HOLD = []
            if looks < LOOKS - 1: tries += [g for g in (attempt(ask_repair, checks, now, o_) for o_ in halves(keys)) if g]
            HOLD = None; tries = [g for g in tries if g[0] != now and g[0] not in refused][:max(1, LOOKS - looks)]
            kept = put_aside("first_video", "The finished video") if tries else None
            if kept:
                print("FIX fixing what the check found...", flush=True)
                segs_was, better, spans_ = segs_now(), None, now
                try:
                    for f_ in (plan, stamp_file, os.path.join(edit, base + "_notes.txt")): kept.aside(f_, copy=True)
                    for s_ in shapes_:
                        for d_ in (edit, os.path.join(edit, "_build")):
                            for f_ in sorted(glob.glob(os.path.join(glob.escape(d_), glob.escape("%s_%s" % (base, s_)) + "[._]*"))): kept.aside(f_)
                    pl2 = pl
                    for new, mends, *_ in tries:
                        HOLD = []
                        if pl2 is None or any(new[k] != spans_[k] for k in SPANS): pl2 = attempt(replan, new); spans_ = new
                        ahead = attempt(look_ahead, new) if pl2 else None; HOLD = None
                        # Seconds on paper before minutes of work: a repair that makes new faults is not worth a video.
                        if ahead is None or seen is not None and score(ahead, seen) > score(seen): continue
                        print("FIX making the video once more...", flush=True)
                        if attempt(lambda: make_videos(pl2, new, kept) or True): better = found(checks)
                        break
                except OSError as e: log("FIX the first video could not be put aside: %s" % e)
                finally:
                    HOLD = None
                    if better and score(better, real) < score(real):
                        pl, now, real, seen = pl2, new, better, ahead; mended(mends, segs_was, real); kept.drop()
                        print("FIX the video made again is better, and is kept", flush=True)
                        HOLD = []; got = attempt(ask_repair, checks, now) if real["problems"] else None; HOLD = None
                        left = got[2] + [dict(x, why="The video is made again only once.") for x in got[1]] if got else []
                    else:
                        kept.back(); print("FIX the first video is kept: the other one was no better, or could not be made", flush=True)
                        left = left + [dict(x, why="A change was tried, and it did not make the video better.") for x in rows]
            else:
                before = [x for x in why_not if any(like(x, q) for q in real["problems"])]
                why = "The first video could not be put aside, so no other was made." if tries else "A change was tried, and it did not make the video better."
                left = left + before + [dict(x, why=why) for x in rows if not any(like(x, q) for q in before)]
        # ---- the list for the person: every fault of the video that was kept is in it, with the reason
        segs_, rows = segs_now(), []
        no_way = "The step that looks for repairs stopped, so nothing was tried for this. Make the video again." if stopped else "The Studio has no safe repair for this."
        # what the finished video cannot show (qa_predict.py marks it) is still true of it
        paper = {k_: [q for q in (seen or {}).get(k_) or [] if (q.get("data") or q).get("paper_only")] for k_ in ("problems", "blind")}
        if paper["problems"]:
            HOLD = []; got = attempt(ask_repair, guess, now); HOLD = None
            if got: left = left + [x for x in got[2] if any(like(x, q) for q in paper["problems"])]
        for p_ in left + [{"code": q.get("code"), "text": q.get("text"), "t": q.get("t0"), "why": no_way, "about": q.get("data")} for q in (real or {"problems": []})["problems"] + paper["problems"]]:
            if not p_.get("text") or any(like(p_, q) for q in rows): continue
            row = {k_: p_.get(k_) for k_ in ("code", "text", "t", "why")}
            in_ = {q["in_"] for q in (real or {"problems": []})["problems"] if like(p_, q)}
            if len(shapes_) > 1 and len(in_) == 1 and not any(b_.get("code") == p_.get("code") and b_["in_"] not in in_ for b_ in real["blind"]):
                row["shape"] = dict(zip(checks, shapes_)).get(min(in_))          # in the one video only, and the other was looked at
            row["about"] = p_.get("about"); rows.append(row)
        blind = {b_.get("code"): b_ for b_ in (real or {"blind": []})["blind"]}
        rows += [{"code": c_, "text": "Not measured: %s" % NAMES.get(c_, "something the check looks at"), "t": None, "why": b_.get("why")} for c_, b_ in blind.items()]
        for b_ in paper["blind"]:
            if not any(x["why"] == b_.get("why") for x in rows): rows.append({"code": b_.get("code"), "text": "Not measured: %s" % NAMES.get(b_.get("code"), "something the check looks at"), "t": None, "why": b_.get("why")})
        if real is None: rows.append({"code": "other", "text": "The faults in the finished video could not be listed", "t": None, "why": "Read the check's own report."})
        yours = []
        try: repeats = json.load(open(pl["words"], encoding="utf-8")).get("repeats") or []
        except (OSError, ValueError, KeyError, AttributeError): repeats = []
        for r_ in repeats:
            if not (isinstance(r_, dict) and number(r_.get("t0")) and number(r_.get("t1"))): continue
            at_ = next((round(g[5] + r_["t0"] - g[1], 2) for g in segs_ if g[0] == "take" and g[1] <= r_["t0"] < g[2]), None)
            if at_ is None: continue                            # already out of the video
            told = "started this line again" if r_.get("kind") == "restart" else "say this twice"; quoted = r_.get("text", "")
            run_, over_ = r_.get("run"), r_.get("over")         # one word, counted against the script (align_words.py)
            if isinstance(run_, list) and run_ and all(number(t) for t in run_) and type(over_) is int and 0 < over_ < len(run_) and str(quoted).split():
                if sum(not any(g[0] == "take" and g[1] <= t < g[2] for g in segs_) for t in run_) >= over_: continue      # enough of them are out
                times_ = lambda n: "once" if n == 1 else "%d times" % n
                told, quoted = "say this %s and your script has it %s" % (times_(len(run_)), times_(len(run_) - over_)), quoted.split()[0]
            yours.append({"code": "repeat", "text": 'You %s: "%s"' % (told, quoted),
                          "t": at_, "why": "Cut it if you want to. The Studio is not sure it was a mistake, so it is still there.", "t0": r_["t0"], "t1": r_["t1"]})
        done_ = [dict({k_: x.get(k_) for k_ in ("code", "text", "how")}, t=when(m_, segs_)) for x, m_ in fixed
                 if real is not None and x.get("code") not in blind and not any(like(dict(x, t=when(m_, segs_)), q) for q in rows)]
        for x in rows: x.pop("about", None)
        with open(os.path.join(edit, "fixes.json.new"), "w", encoding="utf-8") as f: json.dump({"version": 1, "fixed": done_, "left": rows, "yours": yours}, f, indent=1)
        os.replace(os.path.join(edit, "fixes.json.new"), os.path.join(edit, "fixes.json"))
        with open(os.path.join(work, "repairs.json"), "w", encoding="utf-8") as f: json.dump({"version": 1, "args": in_force(now)}, f)
        print("FIX %d fixed, %d not fixed, %d for you to decide" % (len(done_), len(rows), len(yours)), flush=True)
    # The videos to watch, alone in one folder with names that say which is which. The edit folder is full of working
    # files with long names that a phone app cuts off in the middle, so it was hard to tell which
    # video to watch.
    for w_ in WARNED: print("CHECK THIS before you publish: " + re.sub(r"^[A-Z]+ warning: ", "", w_), flush=True)
    if a.no_watch:
        print("DONE %s in %.0f s  (log: %s)" % (base, time.time() - t_start, LOG), flush=True); continue
    watch = os.path.join(os.path.dirname(os.path.abspath(edit)), "WATCH"); os.makedirs(watch, exist_ok=True)
    ver = os.path.basename(os.path.abspath(edit)); ver = ver[5:] if ver.startswith("edit_") else "latest"
    for mp4 in map(video, shapes_):
        kind = "TALL (phone)" if mp4.endswith("_9x16.mp4") else "WIDE (YouTube)"
        try:
            shutil.copy2(mp4, os.path.join(watch, "%s %s - %s.mp4" % (ver, kind, base)))
            srt_ = mp4[:-4] + ".srt"
            if os.path.exists(srt_): shutil.copy2(srt_, os.path.join(watch, "%s %s - %s.srt" % (ver, kind, base)))
        except OSError as e: print("WATCH copy failed: %s" % e, flush=True)
    print("WATCH the videos to watch are in %s" % watch, flush=True)
    print("DONE %s in %.0f s  (log: %s)" % (base, time.time() - t_start, LOG), flush=True)
