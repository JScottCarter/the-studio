"""Local, feathered portrait adjustments. Never move facial features.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from bisect import bisect_left
from contextlib import ExitStack
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import cv2 as cv
import numpy as np


def box(track, frame, fps, width):
    """Interpolate 960-wide detector samples. Avoid tracking through long gaps."""
    if not track:
        return None
    i = bisect_left(track, frame, key=lambda row: row["f"])
    a, b = track[max(0, i-1)], track[min(i, len(track)-1)]
    if min(abs(t["f"]-frame) for t in (a, b)) > fps * .55:
        return None
    if b["f"] - a["f"] > fps * 1.1:
        a = b = min((a, b), key=lambda t: abs(t["f"]-frame))
    r = (frame-a["f"]) / max(1, b["f"]-a["f"])
    return tuple(round((a[k]+r*(b[k]-a[k]))*width/960) for k in ("x", "y", "w", "h"))


def adjust(image, rect, beauty, glamour, fill=False):
    if not rect or not (beauty or glamour or fill):
        return
    x, y, w, h = rect
    if min(w, h) < 12 or x < 0 or y < 0:
        return
    roi = image[y:y+h, x:x+w]
    if not roi.size:
        return
    yy, xx = np.ogrid[:roi.shape[0], :roi.shape[1]]
    u, v = xx.astype("f") / w - .5, yy.astype("f") / h
    feather = np.clip((1 - (u/.50)**2 - ((v-.46)/.46)**2)*3, 0, 1)
    lum, cr, cb = cv.split(cv.cvtColor(roi, cv.COLOR_BGR2YCrCb).astype("f"))
    skin = np.clip((cr-126)/10, 0, 1) * np.clip((138-cb)/13, 0, 1)
    skin = cv.GaussianBlur(skin, (0, 0), 2)
    eyes = np.clip(1-((np.abs(u)-.19)/.18)**2-((v-.38)/.115)**2, 0, 1)
    detail = lum - cv.GaussianBlur(lum, (0, 0), max(1., w/125))
    # Suppress low-contrast texture only. Protect glasses, lips and strong edges.
    smooth = -detail * np.clip(1-np.abs(detail)/16, 0, 1) * (1-eyes)
    shine = np.maximum(0, lum-155) * .32
    change = (smooth*.85 - shine) * skin + eyes*np.clip(detail, -10, 10)*.35
    change *= beauty / 100
    if fill:
        # Soft frontal fill below the forehead. Fade at deep blacks (glasses,
        # pupils) and bright skin so the key light retains its shape.
        ramp = np.clip((lum-10)/55, 0, 1) * np.clip((165-lum)/65, 0, 1)
        region = np.clip((v-.18)/.14, 0, 1) * np.clip((.90-v)/.16, 0, 1)
        change += 19 * ramp * region * (.70 + .30*skin)
    if glamour:
        glow = cv.GaussianBlur(np.maximum(lum-125, 0), (0, 0), max(2., w/26))
        change += .12 * glow * (1-lum/255)
    roi[:] = np.clip(np.rint(roi + (change*feather)[:, :, None]), 0, 255).astype("uint8")


def prepare(source, work, root, stamp, beauty, glamour, fill=False):
    face = Path(work) / "face.json"
    track = json.loads(face.read_text(encoding="utf-8-sig")) if face.exists() else []
    if not track:
        print("FOCUS Portrait adjustment not applied. No tracked face.", flush=True)
        return source
    path = Path(source)
    identity = [2, str(path.resolve()), path.stat().st_mtime_ns, path.stat().st_size, track, beauty, glamour, fill]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
    folder = Path(root).parent / "portrait" / key
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / path.name
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            temp = Path(tmp) / path.name
            encode(path, temp, track, beauty, glamour, fill)
            temp.replace(dest)
    stamp["studio_portrait"] = dict(key=key, beauty=beauty, glamour=glamour, fill=fill)
    return str(dest)


def video_clock(probe, path):
    """Packet PTS in display order, including recordings with reordered frames."""
    raw = subprocess.check_output(
        [str(probe), "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=time_base:packet=pts", "-of", "json", str(path)],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    info = json.loads(raw)
    ticks = sorted(int(p["pts"]) for p in info["packets"])
    return info["streams"][0]["time_base"], ticks


def encode(path, temp, track, beauty, glamour, fill=False):
    cv.setNumThreads(2)
    with ExitStack() as resources:
        cap = cv.VideoCapture(str(path))
        resources.callback(cap.release)
        fps = cap.get(cv.CAP_PROP_FPS)
        count = int(cap.get(cv.CAP_PROP_FRAME_COUNT))
        width, height = (int(cap.get(k)) for k in (cv.CAP_PROP_FRAME_WIDTH, cv.CAP_PROP_FRAME_HEIGHT))
        if not count or fps <= 0:
            raise ValueError("Cannot read portrait input.")
        # Send only the region swept out by the face. Transparent pixels keep source YUV.
        scale = width / 960
        x = max(0, int(min(t["x"] for t in track)*scale)-2) & ~1
        y = max(0, int(min(t["y"] for t in track)*scale)-2) & ~1
        w = (min(width, int(max(t["x"]+t["w"] for t in track)*scale)+4) & ~1)-x
        h = (min(height, int(max(t["y"]+t["h"] for t in track)*scale)+4) & ~1)-y
        binary = shutil.which(os.environ.get("TAKEEDITOR_FFMPEG") or "ffmpeg")
        if not binary:
            raise FileNotFoundError("Cannot find FFmpeg for portrait adjustment.")
        ff = Path(binary).resolve()
        probe = ff.with_name("ffprobe" + ff.suffix)
        unit, ticks = video_clock(probe, path)
        if len(ticks) != count or any(b <= a for a, b in zip(ticks, ticks[1:])):
            raise ValueError("Cannot match portrait layers to the recording's frames.")
        # Raw frames have sequential timestamps. Give each layer the original
        # camera PTS before overlay, so a long frame cannot skip the next layer.
        sync = ""
        layer_input = "1:v"
        scratch = resources.enter_context(tempfile.TemporaryDirectory(dir=Path(temp).parent))
        if ticks[0] or any(b-a != ticks[1] for a, b in zip(ticks, ticks[1:])):
            # A relative filter filename avoids escaping drive letters and punctuation.
            with (Path(scratch) / "clock.txt").open("w", encoding="ascii", newline="\n") as clock:
                for i, t in enumerate(ticks):
                    clock.write(f"{i} {t} {unit}\n")
            sync = "[1:v]fsync=file=clock.txt[layer];"
            layer_input = "layer"
        args = [str(ff), "-nostdin", "-v", "error", "-copyts",
                "-threads", "2", "-i", str(Path(path).resolve()), "-f", "rawvideo", "-pix_fmt", "bgra",
                "-s", f"{w}x{h}", "-framerate", str(fps), "-i", "-",
                "-filter_complex", sync + f"[0:v][{layer_input}]overlay={x}:{y}:shortest=1:format=yuv420[v]",
                "-fps_mode:v", "passthrough", "-enc_time_base:v", "filter",
                "-map", "[v]", "-map", "0:a:0?", "-c:a", "copy", "-c:v", "libx264",
                "-preset", "ultrafast", "-qp", "0", "-threads", "3", str(Path(temp).resolve())]
        with subprocess.Popen(args, stdin=subprocess.PIPE, cwd=scratch,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                for i in range(1, count+1):
                    ok, image = cap.read()
                    if not ok:
                        raise ValueError(f"Cannot read portrait frame {i}.")
                    roi = image[y:y+h, x:x+w]
                    layer = cv.cvtColor(roi, cv.COLOR_BGR2BGRA)
                    adjust(image, box(track, i, fps, width), beauty, glamour, fill)
                    layer[:, :, 3] = cv.cvtColor(cv.absdiff(roi, layer[:, :, :3]), cv.COLOR_BGR2GRAY) > 0
                    layer[:, :, 3] *= 255
                    layer[:, :, :3] = roi
                    proc.stdin.write(layer.tobytes())
                    if i % 100 == 0 or i == count:
                        print(f"FOCUS Applying portrait adjustments {i} / {count}", flush=True)
                proc.stdin.close()
                if proc.wait():
                    raise RuntimeError("Could not prepare the portrait grade.")
            except BaseException:
                proc.kill()
                raise
    check = cv.VideoCapture(str(temp))
    try:
        if check.get(cv.CAP_PROP_FRAME_COUNT) != count or abs(check.get(cv.CAP_PROP_FPS)-fps) > .001:
            raise ValueError("Portrait adjustment changed video timing.")
    finally:
        check.release()
    out_unit, out_ticks = video_clock(probe, temp)
    ratio = Fraction(unit) / Fraction(out_unit)
    if len(out_ticks) != count or any(a * ratio != b for a, b in zip(ticks, out_ticks)):
        raise ValueError("Portrait adjustment changed the frame timestamps.")
