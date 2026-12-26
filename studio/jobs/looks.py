"""Fit and preview picture styles using the editor's own Blender grading engine.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from queue import Queue, Empty
import tempfile
from threading import Thread
from time import monotonic

from .procs import Tree
from . import soft_depth, style_device

from .styles import STYLES, creative, recipe


def fitted_file(take, look, tools):
    if not look.startswith("style:") or not tools.get("cache"):
        return None
    style = look[6:].capitalize()
    if style not in STYLES:
        raise ValueError("Unknown adaptive style.")
    path = Path(take).resolve()
    engines = Path(tools["engines"])
    from studio.faces.track_face import which_detector
    identity = [str(path), which_detector()]
    for file in (path, engines / "fit_look.py", engines / "grade_take.py", engines / "looks/cinematic_D.json"):
        stat = file.stat()
        identity.extend([stat.st_size, stat.st_mtime_ns])
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
    return Path(tools["cache"]) / "fitted_looks" / key / (style + ".json")


@contextmanager
def _process(argv, env, folder, stop):
    """Read progress without blocking cancellation. Own only this preview's child tree."""
    tree = Tree([str(a) for a in argv], env=env, cwd=str(folder))
    lines = Queue()
    def drain(stream, output):
        try:
            for raw in iter(stream.readline, b""):
                if output:
                    lines.put(raw.decode("utf8", "replace").strip())
        finally:
            if output:
                lines.put(None)

    for stream, output in ((tree.stdout, True), (tree.stderr, False)):
        Thread(target=drain, args=(stream, output), daemon=True).start()
    def wait(prefix=None):
        limit = monotonic() + 180
        while monotonic() < limit:
            if stop.is_set():
                raise InterruptedError("Preview cancelled.")
            try:
                line = lines.get(timeout=0.1)
            except Empty:
                continue
            if line is None:
                if prefix is None and tree.wait(5) == 0:
                    return
                raise RuntimeError("The preview engine stopped. Check that the take opens in Blender.")
            if line.startswith("ERR "):
                raise RuntimeError(line[4:])
            if prefix and line.startswith(prefix):
                return line
        raise TimeoutError("Preview timed out. Try another frame or look.")
    try:
        yield tree.stdin, wait
    finally:
        tree.close()


def _preview_focus(take):
    project = take.parent.parent
    try:
        kept = json.loads((project / "project.json").read_text(encoding="utf8"))["kept_edit"]
        if not kept or Path(kept).name != kept:
            return []
        folder = project / kept
        plan = json.loads((folder / (take.stem + "_edit.json")).read_text(encoding="utf8"))
        track = folder / "_build" / take.stem / "focus.json"
        if Path(plan["take"]).resolve() == take and track.stat().st_mtime_ns >= take.stat().st_mtime_ns:
            return json.loads(track.read_text(encoding="utf8"))["focus"]
    except (ValueError, KeyError, TypeError, OSError):
        pass
    return []


_graphics = {}                              # what this session found: (blender, its date) -> True or False


def _device(tools, env, stop):
    """Draw with the processor when this computer's graphics cannot. Asked once in a session."""
    try: key = tools["blender"], Path(tools["blender"]).stat().st_mtime_ns
    except OSError: return
    if key not in _graphics:
        def run(argv, folder):
            try:
                with _process(argv, env, folder, stop) as (_, wait):
                    wait()
                return 0
            except (RuntimeError, TimeoutError):
                return 1
        _graphics[key] = style_device.graphics_work(tools, run)
    if _graphics[key] is False:
        env[style_device.NAME] = "CPU"


def preview(take, look, tools, stop):
    from .host import engine_env
    take = Path(take).resolve()
    engines = Path(tools["engines"])
    env = engine_env({"tools": tools})
    fit = "style:natural" if creative(look) else look
    fitted = fitted_file(take, fit, tools)
    with tempfile.TemporaryDirectory(prefix="studio-preview-") as tmp:
        folder = Path(tmp)
        env.update(TMP=tmp, TEMP=tmp, LOCALAPPDATA=tmp)
        _device(tools, env, stop)
        from .take_profile import profile
        calibrated = profile(take)
        if calibrated and look == "style:dramatic" and not fitted:
            source = folder / "Dramatic.json"
            source.write_text(json.dumps(calibrated["dramatic"]), encoding="utf8")
        elif fitted:
            if not fitted.is_file():
                temp = folder / "fit.json"
                command = [tools["python"], engines / "fit_look.py", take, "--style", fit[6:], "--out", temp]
                with _process(command, env, folder, stop) as (_, wait):
                    wait()
                data = json.loads(temp.read_text(encoding="utf8"))
                if not isinstance(data, dict) or "Contrast" not in data:
                    raise ValueError("The style could not be fitted to this take.")
                fitted.parent.mkdir(parents=True, exist_ok=True)
                from ..core.atomic import write_json
                write_json(str(fitted), data, keep_bak=False)
            source = fitted
            if creative(look):
                name = look[6:].capitalize()
                source = folder / (name + ".json")
                base = json.loads(fitted.read_text(encoding="utf8"))
                source.write_text(json.dumps(recipe(base, name, tools.get("custom"))), encoding="utf8")
        else:
            if Path(look).name != look:
                raise ValueError("Choose a saved picture style.")
            source = engines / "looks" / (look + ".json")
        depth = Path(tools["depth"]) / (take.stem + "_depth")
        samples = []
        settings = soft_depth.sliders(json.loads(source.read_text(encoding="utf8")))
        focus = _preview_focus(take) if settings else []
        track = calibrated["track"] if calibrated and tools.get("reflection", True) else None
        tools = dict(tools, glamour=look == "style:glamour", fill=look == "style:dramatic")
        if track or tools.get("beauty") or tools["glamour"] or tools["fill"]:
            return _corrected_samples(take, track, source, depth, settings, focus,
                                      tools, folder, env, stop)
        masks = folder / "soft"
        command = [tools["blender"], "-b", "--factory-startup", "-t", "2", "-P", engines / "grade_take.py",
                   "--", "--take", take, "--out", folder, "--serve", "--look", source, "--depth", depth]
        with _process(command, env, folder, stop) as (pipe, wait):
            _, frames, fps, mode = wait("READY ").split()
            # Load the original sequence length, then switch to a sparse sequence
            # containing only the requested stills and its first frame.
            if mode == "depth" and focus:
                masks.mkdir()
                soft_depth.soften(depth / "00001.png", masks / "00001.png", focus[0])
            for part in (.25, .5, .75):
                seconds = (int(frames) - 1) * part / float(fps)
                if masks.is_dir():
                    if stop.is_set():
                        raise InterruptedError("Preview cancelled.")
                    k = round(seconds * float(fps)) + 1
                    name = f"{k:05}.png"
                    if k > len(focus) or not (depth / name).is_file():
                        raise ValueError("Saved depth is incomplete for this preview.")
                    soft_depth.soften(depth / name, masks / name, focus[k-1])
                pair = []
                for before in (True, False):
                    file = folder / f"{len(samples)}-{int(before)}.jpg"
                    request = {"t": seconds, "before": before, "out": str(file)}
                    if masks.is_dir() and not samples and before:
                        request.update(depth=str(masks / "00001.png"), look=settings)
                    pipe.write((json.dumps(request) + "\n").encode())
                    pipe.flush()
                    wait("OK ")
                    pair.append(file.read_bytes())
                samples.append((seconds, *pair))
            pipe.write(b'{"quit":true}\n')
            pipe.flush()
            wait()
        return samples, mode == "depth"

def _corrected_samples(take, track, source, depth, settings, focus, tools, folder, env, stop):
    """Use Blender's still server so preview never creates a corrected movie."""
    from . import portrait, reflection
    import cv2 as cv

    samples = []
    faces = []
    try:
        project = take.parent.parent
        kept = json.loads((project / "project.json").read_text(encoding="utf8"))["kept_edit"]
        file = project / kept / "_build" / take.stem / "face.json"
        if kept and Path(kept).name == kept and file.stat().st_mtime_ns >= take.stat().st_mtime_ns:
            plan = json.loads((project / kept / (take.stem + "_edit.json")).read_text(encoding="utf8"))
            if Path(plan["take"]).resolve() == take:
                faces = json.loads(file.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError, TypeError, KeyError):
        pass
    cap = cv.VideoCapture(str(take))
    try:
        fps = cap.get(cv.CAP_PROP_FPS)
        count = int(cap.get(cv.CAP_PROP_FRAME_COUNT))
        indices = [round((count-1)*part) for part in (.25, .5, .75)]
        for i in indices:
            if stop.is_set():
                raise InterruptedError("Preview cancelled.")
            cap.set(cv.CAP_PROP_POS_FRAMES, i)
            ok, image = cap.read()
            if not ok:
                raise ValueError("Could not read a preview frame.")
            original = cv.imencode(".jpg", image)[1].tobytes()
            if track:
                reflection.apply(image, track[i])
            if tools.get("beauty") or tools["glamour"] or tools["fill"]:
                rows = faces
                if not rows:
                    detect = folder / "detect"
                    detect.mkdir(exist_ok=True)
                    small = cv.resize(image, (960, round(960*image.shape[0]/image.shape[1])))
                    jpg = detect / f"{i+1}.jpg"
                    cv.imencode(".jpg", small)[1].tofile(jpg)
                    result = folder / "face.json"
                    command = [env["STUDIO_ENGINE_PYTHON"], Path(__file__).resolve().parents[1]
                               / "faces" / "track_face.py", detect, result]
                    with _process(command, env, folder, stop) as (_, wait):
                        wait()
                    rows = json.loads(result.read_text(encoding="utf-8-sig"))
                    jpg.unlink()
                portrait.adjust(image, portrait.box(rows, i+1, fps, image.shape[1]),
                                tools.get("beauty", 0), tools["glamour"], tools["fill"])
            still = folder / f"frame-{i}.png"
            cv.imencode(".png", image)[1].tofile(still)
            raw = depth / f"{i+1:05}.png"
            mask = None
            if settings and raw.is_file():
                mask = raw
                if focus:
                    mask = folder / f"depth-{i}.png"
                    soft_depth.soften(raw, mask, focus[i])
            samples.append((i, original, still, mask))
    finally:
        cap.release()
    command = [tools["blender"], "-b", "--factory-startup", "-t", "2", "-P",
               Path(tools["engines"]) / "grade_take.py", "--", "--image", samples[0][2],
               "--out", folder, "--serve", "--look", source]
    have_depth = all(s[3] for s in samples)
    if have_depth:
        command.extend(["--depth-image", samples[0][3]])
    result = []
    with _process(command, env, folder, stop) as (pipe, wait):
        wait("READY ")
        for i, original, still, mask in samples:
            file = folder / f"graded-{i}.jpg"
            request = {"image": str(still), "out": str(file)}
            if have_depth:
                request["depth"] = str(mask)
                if focus:
                    request["look"] = settings
            pipe.write((json.dumps(request) + "\n").encode())
            pipe.flush()
            wait("OK ")
            result.append((i/fps, original, file.read_bytes()))
        pipe.write(b'{"quit":true}\n')
        pipe.flush()
        wait()
    return result, have_depth

