"""How fast can this computer put a picture style on? SPDX-License-Identifier: GPL-3.0-or-later

    python look_trial.py --take take.mp4 --matte rvm_mobilenetv3_fp32.onnx --out <folder>
                         [--blender blender.exe] [--torch-python python.exe] [--cores 4]

The take should be a 1920x1080 recording with a person in it; ten seconds are used. Prints one line for each
measurement and writes them all to <folder>/look_trial.json. Not a test: nothing passes or fails here.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
TORCH = r'''
import sys, time, numpy as np, torch, torch.nn.functional as F
im = np.random.default_rng(0).integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
for dev in ["cpu"] + (["cuda"] if torch.cuda.is_available() else []):
    lut = torch.rand(1, 3, 33, 33, 33, device=dev)
    k = torch.ones(3, 1, 1, 13, device=dev) / 13
    def f():
        x = torch.from_numpy(im).to(dev).float().div_(127.5).sub_(1)[None, None]
        y = F.grid_sample(lut, x, align_corners=True)[:, :, 0]
        for a in (k, k.transpose(2, 3)):
            y = y * 1.4 - .4 * F.conv2d(y, a, padding=(a.shape[2] // 2, a.shape[3] // 2), groups=3)
        return (y[0].clamp(0, 1) * 255).byte().permute(1, 2, 0).cpu().numpy()
    f(); f(); t = time.perf_counter()
    for _ in range(10): f()
    name = torch.cuda.get_device_name() if dev == "cuda" else "processor"
    print("RESULT %s|%.1f" % (name, 10 / (time.perf_counter() - t)))
'''


def few_cores(n):
    """This process and all it starts keep to n logical processors."""
    if hasattr(os, "sched_setaffinity"): os.sched_setaffinity(0, range(n))
    elif sys.platform == "win32":
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.SetProcessAffinityMask(k.GetCurrentProcess(), (1 << n) - 1)
    os.environ["OMP_NUM_THREADS"] = str(n)


def main():
    ap = argparse.ArgumentParser()
    for name in ("--take", "--matte", "--out"): ap.add_argument(name, required=True)
    ap.add_argument("--blender")
    ap.add_argument("--torch-python")
    ap.add_argument("--cores", type=int)
    a = ap.parse_args()
    if a.cores: few_cores(a.cores)
    import cv2 as cv
    import numpy as np
    import onnxruntime
    from studio.look import grade as g, spec
    from studio.look.chain import Chain
    from studio.look.frame import Look
    from studio.look.matte import FINAL, LIVE, Person
    if a.cores: cv.setNumThreads(a.cores)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    result = {}

    def say(name, value, unit):
        result[name] = round(value, 2)
        print(f"TRIAL {name}: {value:.2f} {unit}", flush=True)

    print("TRIAL", platform.processor(), os.cpu_count(), "logical processors", f"(limited to {a.cores})" if a.cores else "")
    ff, _ = g.programs()
    clip = out / "clip.mp4"
    if not clip.exists():
        subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-ss", "20", "-t", "10", "-i", a.take, "-vf", "scale=1920:1080,fps=30",
                        "-an", "-c:v", "libx264", "-crf", "16", "-preset", "veryfast", str(clip)], check=True)
    look = json.loads((ROOT / "engines/takeeditor/looks/evening.json").read_text(encoding="utf-8"))
    quiet = lambda text: None

    def rate(work):
        t = time.perf_counter()
        n = work()
        return n / (time.perf_counter() - t)

    # ---- the finished video, reading and writing included
    say("final, plain look", rate(lambda: g.grade(clip, look, out / "plain.mp4", say=quiet)), "frames a second")
    threads = min(a.cores or 8, 8, os.cpu_count())
    who = Person(a.matte, FINAL, max(2, threads // 2))
    say("final, with blur", rate(lambda: g.grade(clip, look, out / "blur.mp4", matte=who, say=quiet)), "frames a second")
    cube = out / "look.cube"
    with cube.open("w", encoding="ascii") as f:
        f.write(f"LUT_3D_SIZE {spec.SIZE}\n")
        f.writelines("%f %f %f\n" % tuple(v) for v in spec.table(spec.clean(look)).reshape(-1, 3))

    def ffmpeg():
        subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-i", str(clip), "-vf", "lut3d=look.cube,unsharp=5:5:0.8:5:5:0,format=yuv420p",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "ffmpeg.mp4"], check=True, cwd=out)
        return 300
    say("final, FFmpeg table and sharpening only", rate(ffmpeg), "frames a second")

    # ---- the live view, 960 wide
    cap = cv.VideoCapture(str(clip))
    full = [cap.read()[1] for _ in range(60)]
    small = [cv.resize(f, (960, 540), interpolation=cv.INTER_AREA) for f in full]
    live = Look(look, 960, 540, fine=False)
    who = Person(a.matte, LIVE)

    def show(blur):
        """As the window does it: the next picture is read and the person found in it while this one is drawn."""
        chain = Chain(look, 960, 540, person=who if blur else None, live=True, corners=True)
        chain.jump()
        with ThreadPoolExecutor(1) as helper:
            ahead = helper.submit(chain.see, 1, small[0])
            for k in range(1, len(small) + 1):
                seen = ahead.result()
                if k < len(small): ahead = helper.submit(chain.see, k + 1, small[k])
                chain.draw(k, seen)
        return len(small)
    say("live, plain look", rate(lambda: show(False)), "frames a second")
    say("live, with blur", rate(lambda: show(True)), "frames a second")
    waits = []
    seen = np.clip(cv.resize(who(small[0]), (960, 540)), 0, 1)          # a still picture: who is in it is known
    for i in range(12):
        t = time.perf_counter()
        fresh = Look(dict(look, Exposure=i / 20), 960, 540, fine=False)
        fresh.apply(small[0], seen)
        waits.append((time.perf_counter() - t) * 1000)
    say("slider moved to picture changed, slowest of 12", max(waits), "ms")
    final = Look(look, 1920, 1080)
    who.reset()
    off = []
    for f, s in zip(full[::10], small[::10]):
        p = np.clip(who(f), 0, 1)
        one = cv.resize(final.apply(f, cv.resize(p, (1920, 1080))), (960, 540), interpolation=cv.INTER_AREA)
        off.append(cv.absdiff(one, live.apply(s, cv.resize(p, (960, 540)))))
    say("live against final, average", float(np.mean(off)), "levels of 255")
    say("live against final, 99 of 100 pixels", float(np.percentile(off, 99)), "levels of 255")

    if a.torch_python:
        r = subprocess.run([a.torch_python, "-c", TORCH], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            if line.startswith("RESULT "):
                name, value = line[7:].split("|")
                say(f"PyTorch, table and two blurs, {name} (no reading or writing)", float(value), "frames a second")
        if r.returncode: print("TRIAL PyTorch failed:", r.stderr[-400:])
    if a.blender:
        for device, count in (("CPU", 20), ("GPU", 300)):
            part = out / f"clip_{device}.mp4"
            subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-i", str(clip), "-frames:v", str(count), "-c:v", "libx264", "-crf", "16", str(part)], check=True)
            env = dict(os.environ)
            env.pop("STUDIO_STYLE_DEVICE", None)
            if device == "CPU": env["STUDIO_STYLE_DEVICE"] = "CPU"
            t = time.perf_counter()
            r = subprocess.run([a.blender, "-b", "--factory-startup", "-P", str(ROOT / "engines/takeeditor/grade_take.py"), "--", "--take", str(part),
                                "--look", str(ROOT / "engines/takeeditor/looks/evening.json"), "--out", str(out), "--no-blur"], env=env, capture_output=True)
            if r.returncode or not (out / f"clip_{device}_graded.mp4").exists(): print(f"TRIAL Blender {device} failed with code {r.returncode}")
            else: say(f"Blender, plain look, {device}, start included", count / (time.perf_counter() - t), "frames a second")
    (out / "look_trial.json").write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
