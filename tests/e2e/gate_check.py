"""The Phase 1 gate, the automatic part. SPDX-License-Identifier: GPL-3.0-or-later

    python tests/e2e/gate_check.py [--out <result.json>] [--show] [--real setup,providers,jobs | --real all]
        [--edit <edit folder> [--golden <edit folder>]] [--own-folders]

The gate (WORKSTREAMS.md): a clean Windows PC and a clean Mac install the app, open it, pick an AI, and make one
video from a sample take. GATE.md beside this file is the hand steps. This is what a machine can check, with
the same step numbers as GATE.md, section "The steps".

Today most of it runs on the stand-ins of studio/core/fakes/, because the real layers have not landed. Every
step prints one line and says which it was:

    PASS real   checked against the real thing
    PASS fake   checked against a stand-in: the step is written and waits for the stream named
    WAIT        cannot be checked yet; says for whom it waits
    FAIL        wrong, with a sentence

Ends with exit code 1 when any step FAILs, else 0. A gate is only passed when no line says "fake" or "WAIT":
`gate_passed` in the result file says so, and today it is false by design.

--show   the app's window is really put on the screen in step 2 (the default is Qt's offscreen mode)
--real   use the real layer instead of its stand-in, for the layers named. Nothing is real unless it is asked
         for here: a half-built module that merely imports must not change what this script says. Each
         integration point adds its name to the command the build machines run
--edit   a finished edit folder from a real make_video (for example the golden): step 7 then judges the real
         files, and with --golden compares the two with tests/reference/compare.py
--own-folders   use the person's real settings and data folders. Without it (the default) STUDIO_HOME points at
         a temporary folder for the whole run, so this script can never change anybody's settings. Only the
         hand gate on a clean machine uses --own-folders

Where the real layers join (LAYERS below):
    setup      studio.setup.api       stream D   (integration point I4)
    providers  studio.providers.api   stream C   (I3)
    jobs       studio.jobs.api        stream B   (I1), then `python -m studio --selftest gate` from stream A
    project    studio.project.store   stream A   (not used yet)
"""
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TOOL_KEYS = ["python", "engines", "blender", "ffmpeg", "engine_site", "voice_tools", "matte", "hf_home", "depth", "cache"]

# layer -> (the real module, the stand-in, the stream it waits for). The real one is used only when --real names it.
REAL = set()
LAYERS = {"setup": ("studio.setup.api", "studio.core.fakes.fake_setup", "stream D (setup.api, I4)"),
          "providers": ("studio.providers.api", "studio.core.fakes.fake_providers", "stream C (providers.api, I3)"),
          "jobs": ("studio.jobs.api", "studio.core.fakes.fake_runner", "stream B (jobs.api, I1)")}


def layer(name):
    """-> (module, "real" | "fake", the stream it waits for)"""
    real, fake, who = LAYERS[name]
    if name in REAL: return importlib.import_module(real), "real", who
    return importlib.import_module(fake), "fake", who


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


class Gate:
    def __init__(self):
        self.steps = []

    def say(self, n, status, how, text, waits_for=""):
        row = {"step": n, "status": status, "how": how, "text": text, "waits_for": waits_for}
        self.steps.append(row)
        print("%-4s %-4s %d. %s%s" % (status, how, n, text, ("   [waits for %s]" % waits_for) if waits_for else ""), flush=True)
        return row

    def run(self, n, title, fn):
        try: fn()
        except Exception as e:                                    # a step that breaks is a FAIL with its reason, never a crash
            self.say(n, "FAIL", "", "%s: %s: %s" % (title, type(e).__name__, e))


def step_1_install(g):
    g.say(1, "WAIT", "", "Install: there is no installer yet, so nothing can be checked", "stream D (the installers, signing)")


def step_2_open(g, tmp, show):
    out = os.path.join(tmp, "selftest_start.json")
    env = dict(os.environ)
    if not show: env["QT_QPA_PLATFORM"] = "offscreen"
    p = subprocess.run([sys.executable, "-m", "studio", "--selftest", "start", "--out", out], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=90)
    if p.returncode != 0 or not os.path.isfile(out):
        g.say(2, "FAIL", "", "Open: the app did not start (exit code %s): %s" % (p.returncode, (p.stderr or p.stdout).strip()[-300:])); return
    with open(out, encoding="utf-8") as f: got = json.load(f)
    if not (got.get("ok") and got.get("window_visible") and got.get("window_title") == "The Studio"):
        g.say(2, "FAIL", "", "Open: the window did not come up as it should: %s" % got); return
    g.say(2, "PASS", "real", "Open: the window \"%s\" came up %d ms after the start (Python %s, PySide6 %s, %s). Run from the source tree, not from an installed app"
          % (got["window_title"], got["ms_to_window"], got.get("python"), got.get("pyside6"), got.get("system")),
          "stream D (the same from the installed app); stream A (the real window)")
    return got


def step_3_first_run(g):
    setup, how, who = layer("setup")
    states = [(s.name, s.state) for s in setup.status()]
    tools = setup.tools()
    if sorted(tools) != sorted(TOOL_KEYS):
        g.say(3, "FAIL", how, "First run: tools() gives %s, the job host needs exactly %s" % (sorted(tools), sorted(TOOL_KEYS))); return
    not_ready = [n for n, st in states if st != "ready"]
    if not_ready:
        g.say(3, "FAIL", how, "First run: not ready: %s" % ", ".join(not_ready)); return
    never_none = [k for k in ("python", "engines", "depth", "cache") if not tools.get(k)]
    if never_none:
        g.say(3, "FAIL", how, "First run: tools() has no %s" % ", ".join(never_none)); return
    g.say(3, "PASS", how, "First run: %d packs, all ready (%s); tools() names the %d places the job host needs"
          % (len(states), ", ".join(n for n, _ in states), len(tools)), who if how == "fake" else "")


def step_4_pick_ai(g):
    providers, how, who = layer("providers")
    ids = [c.id for c in providers.choices()]
    for want in ("none", "claude_code", "codex"):
        if want not in ids:
            g.say(4, "FAIL", how, "Pick an AI: \"%s\" is not among the choices %s" % (want, ids)); return
    if ids.index("none") > 2:
        g.say(4, "FAIL", how, "Pick an AI: \"No AI\" must be among the first choices, it is number %d (amendment 1)" % (ids.index("none") + 1)); return
    before = providers.current().id
    try:
        providers.choose("none")
        if providers.ai_on() or providers.current().id != "none":
            g.say(4, "FAIL", how, "Pick an AI: \"No AI\" was chosen and the app still says an AI is on"); return
    finally:
        if how == "fake": providers.choose(before)
    g.say(4, "PASS", how, "Pick an AI: %d choices (%s); \"No AI\" can be chosen and then no AI job is offered" % (len(ids), ", ".join(ids)),
          who if how == "fake" else "")


def step_5_bring_in(g, tmp):
    """-> (project folder, the take's path relative to it)"""
    project = os.path.join(tmp, "Gate_sample")
    os.makedirs(os.path.join(project, "takes"), exist_ok=True)
    take = "takes/Sample.mp4"
    with open(os.path.join(project, *take.split("/")), "w", encoding="utf-8") as f:
        f.write("This is not a video. It stands in for the sample take in tests/e2e/gate_check.py.\n")
    g.say(5, "PASS", "fake", "Bring in the sample take: a made-up project folder with a stand-in take (%s). No project store was used, and the sample take itself does not exist yet" % take,
          "stream A (project store, \"Bring in a video\"); the owner (the sample take, 30 to 45 seconds, cleared for shipping)")
    return project, take


def step_6_make(g, project, take):
    """-> the RESULT, or None"""
    try:
        from PySide6.QtCore import QCoreApplication
    except ImportError:
        g.say(6, "FAIL", "", "Make the video: PySide6 is not installed, so not even the stand-in runner can be driven"); return None
    app = QCoreApplication.instance() or QCoreApplication([])
    jobs, how, who = layer("jobs")
    runner = jobs.FakeRunner(speed=0) if how == "fake" else jobs
    sig = runner.signals if how == "fake" else jobs.signals()
    seen = {"steps": [], "warns": [], "end": None}
    on_step = lambda job_id, n, total, text: seen["steps"].append(text)
    on_note = lambda job_id, level, text: seen["warns"].append(text) if level == "warn" else None
    on_end = lambda job_id, state, reason: seen.__setitem__("end", (state, reason))
    sig.step.connect(on_step); sig.note.connect(on_note); sig.finished.connect(on_end)
    # the gate's sample take is "from somewhere else" (RISKS.md risk 7): no look, no depth. One shape keeps it short
    params = {"take": take, "out": "edit_v001", "shapes": ["16x9"], "look": "none", "source": "outside"}
    try:
        job_id = runner.start(project, "make_video", params)
        limit = time.time() + (30 if how == "fake" else 3600)
        while seen["end"] is None and time.time() < limit:
            app.processEvents(); time.sleep(0.002)
        app.processEvents()
        info = runner.info(job_id)
    finally:
        sig.step.disconnect(on_step); sig.note.disconnect(on_note); sig.finished.disconnect(on_end)
    if seen["end"] is None:
        g.say(6, "FAIL", how, "Make the video: the job did not end in time (last step: %s)" % (seen["steps"][-1:] or ["none"])[0]); return None
    state, reason = seen["end"]
    if state != "done":
        g.say(6, "FAIL", how, "Make the video: the job ended %s: %s" % (state, reason or "no reason given")); return None
    result = info.result or {}
    if sorted(result.get("videos", {})) != ["16x9"]:
        g.say(6, "FAIL", how, "Make the video: the result names the videos %s, asked for 16x9" % sorted(result.get("videos", {}))); return None
    g.say(6, "PASS", how, "Make the video: job %s ended done after %d steps (%s)" % (job_id, len(seen["steps"]), "; ".join(seen["steps"])),
          (who + "; stream A (`python -m studio --selftest gate`, the same from the window)") if how == "fake" else "")
    return result


def judge_edit(folder):
    """-> (ok, sentence, facts) for a finished edit folder: every video the check looked at is there and read."""
    import glob
    facts = {}
    for qa in sorted(glob.glob(os.path.join(glob.escape(folder), "*_QA.json"))):
        name = os.path.basename(qa)[:-len("_QA.json")]
        with open(qa, encoding="utf-8") as f: data = json.load(f)
        mp4 = os.path.join(folder, name + ".mp4")
        facts[name] = {"video": os.path.isfile(mp4), "bytes": os.path.getsize(mp4) if os.path.isfile(mp4) else 0,
                       "check": "PASS" if not data.get("fails") else "FAIL", "fails": data.get("fails"), "warns": data.get("warns"),
                       "length": data.get("length"), "made_up": bool(data.get("fake"))}
    if not facts: return False, "no <video>_QA.json in %s: no video was checked" % folder, facts
    gone = [n for n, v in facts.items() if not v["video"]]
    if gone: return False, "the check's report is there but the video is not: %s" % ", ".join(gone), facts
    said = ", ".join("%s: check %s (%s fail, %s warn)%s" % (n, v["check"], v["fails"], v["warns"],
                     ", %s s, %.0f MB" % (v["length"], v["bytes"] / 1e6) if not v["made_up"] else ", made up") for n, v in facts.items())
    return True, said, facts


def step_7_find(g, project, result, edit=None, golden=None):
    if edit:
        ok, said, facts = judge_edit(edit)
        if not ok:
            g.say(7, "FAIL", "real", "Find the finished video: " + said); return
        small = [n for n, v in facts.items() if v["bytes"] < 1_000_000]
        if small:
            g.say(7, "FAIL", "real", "Find the finished video: too small to be a video: %s" % ", ".join(small)); return
        g.say(7, "PASS", "real", "Find the finished video, in %s: %s. A check that FAILS does not fail the gate: write its lines down" % (edit, said),
              "stream A (the finished panel and finished/, from the window)")
        if golden:
            compare = _load("reference_compare", os.path.join(ROOT, "tests", "reference", "compare.py"))
            rep = compare.compare(golden, edit, ffprobe=compare.find_ffprobe())
            print(compare.text(rep))
            g.say(7, "PASS" if rep["verdict"] == compare.SAME else "FAIL", "real", "Against the golden %s: %s" % (golden, rep["verdict"]))
        return
    if not result:
        g.say(7, "WAIT", "", "Find the finished video: step 6 made none"); return
    v = result["videos"]["16x9"]
    file = os.path.join(project, *v["file"].split("/"))
    if not os.path.isfile(file):
        g.say(7, "FAIL", "fake", "Find the finished video: the result names %s and it is not there" % v["file"]); return
    ok, said, _ = judge_edit(os.path.dirname(file))
    if not ok:
        g.say(7, "FAIL", "fake", "Find the finished video: " + said); return
    g.say(7, "PASS", "fake", "Find the finished video: %s is where the result says, with its check report (%s). It is a stand-in text file, not a video" % (v["file"], said),
          "stream B (a real video); stream A (the finished panel, \"Show me the file\", finished/)")


def main(argv):
    def val(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None
    if ROOT not in sys.path: sys.path.insert(0, ROOT)
    asked = (val("--real") or "").split(",")
    unknown = [a for a in asked if a and a != "all" and a not in LAYERS]
    if unknown: sys.exit("--real: there is no layer named %s (there are: %s, or all)" % (", ".join(unknown), ", ".join(LAYERS)))
    REAL.clear(); REAL.update(LAYERS if "all" in asked else [a for a in asked if a])
    tmp = tempfile.mkdtemp(prefix="gate_", dir=os.environ.get("STUDIO_TEST_TMP"))
    if "--own-folders" not in argv: os.environ["STUDIO_HOME"] = os.path.join(tmp, "studio_home")
    g = Gate()
    t0 = time.time()
    try:
        state = {}
        g.run(1, "Install", lambda: step_1_install(g))
        g.run(2, "Open", lambda: step_2_open(g, tmp, "--show" in argv))
        g.run(3, "First run", lambda: step_3_first_run(g))
        g.run(4, "Pick an AI", lambda: step_4_pick_ai(g))
        g.run(5, "Bring in the sample take", lambda: state.update(zip(("project", "take"), step_5_bring_in(g, tmp))))
        if state.get("project"):
            g.run(6, "Make the video", lambda: state.update(result=step_6_make(g, state["project"], state["take"])))
        g.run(7, "Find the finished video", lambda: step_7_find(g, state.get("project"), state.get("result"), val("--edit"), val("--golden")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    fails = [s for s in g.steps if s["status"] == "FAIL"]
    not_real = [s for s in g.steps if s["status"] == "WAIT" or s["how"] == "fake" or s["waits_for"]]
    passed = not fails and not not_real
    print("")
    if fails: print("GATE CHECK: %d step(s) FAILED." % len(fails))
    elif not_real: print("GATE CHECK: nothing failed. The gate is NOT passed: %d of %d lines ran on a stand-in or wait for a stream." % (len(not_real), len(g.steps)))
    else: print("GATE CHECK: every step passed on the real thing.")
    report = {"gate_check": 1, "when": time.strftime("%Y-%m-%d %H:%M:%S"), "system": sys.platform, "python": sys.version.split()[0],
              "seconds": round(time.time() - t0, 1), "failed": len(fails), "gate_passed": passed, "real_layers": sorted(REAL),
              "own_folders": "--own-folders" in argv, "steps": g.steps}
    if val("--out"):
        os.makedirs(os.path.dirname(os.path.abspath(val("--out"))), exist_ok=True)
        with open(val("--out"), "w", encoding="utf-8") as f: json.dump(report, f, indent=1)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
