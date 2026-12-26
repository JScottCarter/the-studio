"""Runs the engine's make_edit.py with the Studio's own steps in it: caption repair, frame timing, the shirt
reflection, portrait adjustments and soft depth. make_edit.py names the places (HOOKS, at its top).

`Hooks` is for the videos of before look version 2 (docs/contracts/AMENDMENTS.md, 25): Blender puts the look on.
`LookHooks` hands every look to studio/look/grade.py: no depth pictures, no second movie for the face.

make_edit.py runs in Studio Python here, for OpenCV. The steps it starts keep their own Python.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import hashlib
import json
from pathlib import Path
import runpy
import statistics
import subprocess
import sys

if __package__:
    from . import soft_depth, caption_repair, grade_timing
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import soft_depth
    import caption_repair
    import grade_timing


MOST_LOOKED_AT = 12                         # frames of a camera


def pairs(text):
    """"Name=value,Name=value" -> {name: number}"""
    return {k.strip(): float(v) for k, sep, v in (kv.partition("=") for kv in (text or "").split(",")) if sep}


def face_near(rows, second, rate):
    """the face of an account of faces (face.json) at that second of the file, as shares of the picture, or None"""
    f = min(rows, key=lambda f: abs((f["f"] - 1) / rate - second), default=None)
    return f if f and abs((f["f"] - 1) / rate - second) <= .6 else None


def shown_frames(told, plan, cam, faces=()):
    """[file, second in it, x, y, w, h (the part shown, as shares), the face where one was found there] for the middle of each of a camera's shots, as qa_edit.py
    looks at them. A line read again is left out: it is short, and has colors of its own."""
    segs, rate, (wide, high) = [g for g in told["segs"] if g[0] == "take"], told["fps"], told["frame"]

    def at(t):
        for _, s0, s1, _, _, e0 in segs:
            if t <= s1: return e0 + max(0.0, t - s0)
        return segs[-1][5] + segs[-1][2] - segs[-1][1]
    out = []
    for shot in plan["shots"] if segs else []:
        if "pick" in shot or (shot.get("cam") == 2) != (cam == 2): continue
        frame = int((at(shot["t0"]) + at(shot["t1"])) / 2 * rate)
        p = next((p for p in told["parts"] if p["rec"] <= frame < p["rec"] + p["n"]), None)
        if not p or p["kind"] == "pick": continue
        w, h = wide / p["scale"] / p["W"], high / p["scale"] / p["H"]
        x, y = p["cx"] / p["W"] - w / 2, p["cy"] / p["H"] - h / 2
        x0, y0 = max(0.0, x), max(0.0, y)
        second = (p["in"] + frame - p["rec"]) / p["src_fps"]
        out.append([p["src"], second, x0, y0, min(1.0, x + w) - x0, min(1.0, y + h) - y0])
        f = face_near(faces, second, p["src_fps"])       # never the plan's own: where no face was found, that one is a guess
        if f:
            k = 960 / p["W"]                                     # the faces were looked for in pictures this wide
            out[-1].append([(f["x"] + f["w"] / 2) / k / p["W"], (f["y"] + f["h"] / 2) / k / p["H"], f["h"] / k / p["H"]])
    return out


def after_plan(edit, base, plan):
    count = caption_repair.repair(edit, base, plan)
    if count:
        print(f"PLAN Removed {count} repeated caption words with collapsed timings.", flush=True)


def grade_depth(raw, work, look, run, engine, python):
    if not soft_depth.sliders(look):
        return raw, ""
    face = Path(work) / "face.json"
    track = Path(work) / "focus.json"
    if not face.is_file() or not Path(raw).is_dir():
        return raw, ""
    count = sum(1 for _ in Path(raw).glob("*.png"))
    focus = []
    if track.is_file() and track.stat().st_mtime_ns >= face.stat().st_mtime_ns:
        focus = json.loads(track.read_text())["focus"]
    if not focus or len(focus) != count:
        code = run([python, str(Path(engine) / "focus_track.py"), "--face", str(face),
                    "--depth", raw, "--out", str(track)], ok_codes=(0, 1))
        if code:
            print("FOCUS Too few face samples. Using the original depth.", flush=True)
            return raw, ""
        focus = json.loads(track.read_text())["focus"]
    path = soft_depth.prepare(raw, focus)
    return str(path), ",".join(f"{k}={v}" for k, v in soft_depth.sliders(look).items())


def grade_source(take, depth_root, stamp):
    if __package__:
        from . import reflection
    else:
        import reflection
    data = reflection.profile(take)
    if not data:
        raise ValueError("The saved reflection track no longer matches this take.")
    print("FOCUS Preparing the shirt reflection correction", flush=True)
    source = reflection.prepared(take, Path(depth_root).parent, data)
    stamp["studio_reflection"] = Path(source).parent.name
    return source


class Hooks:
    """What make_edit.py calls. `portrait`: (beauty, glamour, fill), or None."""

    def __init__(self, python, reflection=False, portrait=None):
        self.python, self.reflection, self.portrait = python, reflection, portrait

    def after_plan(self, edit, base, plan):
        after_plan(edit, base, plan)

    def main_picture(self, take, work, depth_root, fps, blur, look, run, engine, env):
        source, depth, timeline = grade_timing.prepare(take, depth_root, fps, blur, run,
                                                       [self.python, str(Path(engine) / "depth_take.py")], env)
        stamp = {"studio_timeline": list(timeline)}
        masks, tweak = grade_depth(depth, work, look, run, engine, self.python)
        if masks != depth:
            stamp["studio_mask"] = 1
        if self.reflection:
            source = grade_source(take, depth_root, stamp)
        if self.portrait:
            source = self.adjust_portrait(source, work, depth_root, stamp)
        grade_timing.verify(source, timeline)
        return dict(take=source, depth=masks, tweak=tweak, stamp=stamp, timeline=timeline)

    def adjust_portrait(self, source, work, depth_root, stamp):
        if __package__:
            from . import portrait
        else:
            import portrait
        return portrait.prepare(source, work, depth_root, stamp, *self.portrait)

    def picture_made(self, picture, timeline):
        grade_timing.verify(picture, timeline)


class LookHooks(Hooks):
    """Look version 2. `matte`: the network that finds the person, or None for a look without blur."""

    def __init__(self, python, reflection=False, portrait=None, matte=None):
        super().__init__(python, reflection, portrait)
        self.matte, self.dark = matte, {}

    def main_picture(self, take, work, depth_root, fps, blur, look, run, engine, env):
        timeline = grade_timing.timeline(take, fps)
        stamp = {"studio_timeline": list(timeline)}
        source = grade_source(take, depth_root, stamp) if self.reflection else str(take)
        return dict(take=source, depth="", tweak="", stamp=stamp, timeline=timeline)

    def _face(self, face):
        return face if face and self.portrait and any(self.portrait) and Path(face).is_file() else None

    def grade_command(self, args, rate, face=None):
        # -X utf8: with -I the job's PYTHONIOENCODING is not read. sys.executable: the Studio's Python, for OpenCV
        cmd = [sys.executable, "-I", "-X", "utf8", "-u", str(Path(__file__).resolve().parents[1] / "look" / "grade.py"), *args]
        if rate: cmd += ["--rate", str(grade_timing.true_timing.exact_rate(rate))]
        if self.matte: cmd += ["--matte", self.matte, "--engine-python", self.python]
        if self._face(face):
            beauty, glamour, fill = self.portrait
            cmd += ["--face", face, "--beauty", str(beauty)] + ["--glamour"] * bool(glamour) + ["--fill"] * bool(fill)
        return cmd

    def too_dark(self, accounts, plan, look, tweak, cam2_tweak, cam2_lift, work):
        """The faults that qa_edit.py would find in the finished videos if this look makes too much of them black, or one
        camera's face brighter than the other's, from a few frames (studio/look/dark.py). Else the whole look is drawn, found too dark, and drawn once more. `accounts`: the
        descriptions of the videos (docs/EDIT_DESCRIPTION.md). Raises when it cannot be measured."""
        cam2, jobs = plan.get("cam2") or {}, []
        for account in accounts:
            told = json.loads(Path(account).read_text(encoding="utf-8"))
            for cam in (1, 2):
                seen = Path(work, *["cam2"] * (cam == 2), "face.json")
                frames = shown_frames(told, plan, cam, json.loads(seen.read_text(encoding="utf-8-sig")) if seen.is_file() else ())
                if not frames or cam == 2 and not cam2.get("file"): continue
                job = dict(take=frames[0][0], look=dict(look, **pairs(tweak)), frames=[f[1:] for f in frames][::-(-len(frames) // MOST_LOOKED_AT)],
                           tall=told["frame"][1] > told["frame"][0], matte=self.matte)
                if cam == 2:
                    match = cam2.get("contrast") or {}
                    job.update(look=dict(look, **pairs(cam2_tweak)), sat=cam2.get("sat"), gain=[v * cam2_lift for v in cam2.get("gain", [1, 1, 1])],
                               contrast=match and [match["c"]] + [v * cam2_lift for v in match["pivot_linear"]] or None)
                jobs.append((account, len(frames), job))
        asked = json.dumps([job for _, _, job in jobs])
        if asked not in self.dark:
            file = Path(work) / "dark.json"
            file.write_text(asked, encoding="utf-8")
            said = subprocess.run([sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve().parents[1] / "look" / "dark.py"), str(file)],
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=180,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if said.returncode: raise ValueError("the look's darkness was not measured: " + said.stderr[-300:])
            self.dark[asked] = json.loads(said.stdout.splitlines()[-1])
        found = []
        for account in accounts:
            # as many rows of a camera as it has shots: the middle one of all of them is the video's
            cams = [(n, got) for (which, n, _), got in zip(jobs, self.dark[asked]) if which == account]
            if not cams: continue
            fault = lambda level, share, text, **data: found.append(dict(code="black", level=level, shape=None, t0=None, t1=None, measured=share, by="predicted", text=text, data=data))
            if len(cams) == 2:
                most = max(statistics.median(look for look, *_ in got) for _, got in cams)
                b1, b2 = (statistics.median([row[2] for row in got if len(row) > 2 and row[2] is not None] or [0]) for _, got in cams)
                # the check allows 0.07: a little less here, so that a few frames that say yes are not a video that says no
                if b1 and b2 and abs(b1 - b2) > .05:
                    found.append(dict(code="camera_light", level="FAIL" if abs(b1 - b2) > .07 else "WARN", shape=None, t0=None, t1=None, measured=b2 - b1, by="predicted",
                                      text="the two cameras' faces would differ in brightness: camera 1 %.2f, camera 2 %.2f" % (b1, b2), data=dict(what="two cameras", b1=b1, b2=b2)))
                if most > .30: fault("FAIL", most, "%.0f%% of one camera's picture would be pure black with this look" % (100 * most), limit=.30)
            share, recording = (statistics.median(sorted(row[i] for n, got in cams for row in got for _ in range(max(1, round(MOST_LOOKED_AT * n / len(got)))))) for i in (0, 1))
            if share > .25: fault("FAIL" if share > .35 else "WARN", share, "%.0f%% of the picture would be pure black with this look, the recording has %.0f%%" % (100 * share, 100 * recording),
                                  limit=.35, recording=recording)
        return found

    def grade_stamp(self, face=None):
        """An older renderer's picture never has "look_version", so it is never taken for one of these. A new version of a video
        takes over the pictures of the one before while this is the same: a change of studio/look that draws the same sliders
        differently must add a "drawn" number here."""
        stamp = {"look_version": 2, "studio_matte": Path(self.matte).name if self.matte else None}
        if self._face(face):
            beauty, glamour, fill = self.portrait
            stamp["studio_portrait"] = dict(key=hashlib.sha256(Path(face).read_bytes()).hexdigest()[:24],
                                            beauty=beauty, glamour=glamour, fill=fill)
        return stamp


def run(driver, hooks, args):
    old = sys.argv
    sys.argv = [str(driver), *args]
    try:
        runpy.run_path(str(driver), init_globals={"HOOKS": hooks}, run_name="__main__")
    finally:
        sys.argv = old


if __name__ == "__main__":
    _, python, driver, *args = sys.argv
    reflection_on = args[-1:] == ["--studio-reflection"]
    if reflection_on:
        args.pop()
    portrait = None
    if args[-3:-2] == ["--studio-portrait"]:
        beauty, glamour = int(args[-2]), bool(int(args[-1]))
        del args[-3:]
        fill = args[-1:] == ["--studio-fill"]
        if fill:
            args.pop()
        portrait = beauty, glamour, fill
    hooks = Hooks(python, reflection_on, portrait)
    if args[-2:-1] == ["--studio-look"]:
        matte = args[-1] if args[-1] != "none" else None
        del args[-2:]
        hooks = LookHooks(python, reflection_on, portrait, matte)
    run(driver, hooks, args)
