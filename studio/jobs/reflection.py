"""Detect and attenuate the small amber reflection on dark fabric in a calibrated take.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from pathlib import Path
import json
import os
import subprocess
import tempfile

import cv2 as cv
import numpy as np

# Calibration is in source pixels. Do not scale it onto unrelated recordings.
LEFT, TOP, WIDTH, HEIGHT = 720, 760, 480, 320
if __package__:
    from .take_profile import VERSION, profile, profile_path, signature
else:
    from take_profile import VERSION, profile, profile_path, signature

Y,X=np.mgrid[-36:37,-48:49].astype(np.float32)
radius=np.hypot(X/33,(Y+4)/24)
ring=(radius>=1.05)&(radius<1.42)
core=radius<.25
def detect(im):
    z=cv.GaussianBlur(im[:,:,2].astype(np.float32),(0,0),3)
    contrast=z-cv.GaussianBlur(z,(0,0),15)
    peaks=(contrast==cv.dilate(contrast,np.ones((13,13),np.uint8)))&(contrast>18)
    candidates=[]
    for y,x in zip(*np.where(peaks)):
        if not (110<x<370 and 115<y<277):continue
        a=im[y-36:y+37,x-48:x+49].astype(np.float32)
        b,g,r=a[core].mean(axis=0)
        if not (r>g>b+6 and r-b>19 and r<160):continue
        rim=a[ring,2]
        if np.percentile(rim,90)>49 or np.median(rim)>30:continue
        if r-np.median(rim)<25:continue
        candidates.append((float(contrast[y,x]),int(x),int(y)))
    return max(candidates,default=None)

def correct(im,point):
    _,x,y=point
    res=im.copy()
    patch=res[y-36:y+37,x-48:x+49]
    p=patch.astype(np.float32)
    # Estimate local fabric from an annulus, with a low-frequency plane for folds.
    basis=np.stack([np.ones_like(X),X,Y],axis=-1)
    valid=ring&(p[:,:,2]<np.median(p[ring,2])+16)
    coefs=np.linalg.lstsq(basis[valid],p[valid],rcond=None)[0]
    fabric=np.maximum(0,basis@coefs)
    excess=cv.GaussianBlur(p,(0,0),1.25)-fabric
    feather=np.clip((1.12-radius)/.48,0,1)
    feather=feather*feather*(3-2*feather)
    # Subtract the warm light and damp compression noise in its brightest core.
    weight=feather*np.clip((excess[:,:,2]+1)/5,0,1)
    fixed=p-weight[:,:,None]*(np.maximum(0,excess)+.65*(p-cv.GaussianBlur(p,(0,0),1.25)))
    patch[:]=np.clip(np.rint(fixed),0,255).astype('uint8')
    return res


def supported(hits, i):
    """Require at least three detections in a seven-frame window, including this frame."""
    pt = hits[i]
    if not pt:
        return None
    near = sum(1 for v in hits[max(0, i-3):i+4]
               if v and np.hypot(v[1]-pt[1], v[2]-pt[2]) < 8)
    return [pt[1], pt[2]] if near >= 3 else None


def crop(frame):
    return frame[TOP:TOP+HEIGHT, LEFT:LEFT+WIDTH]


def scan(take):
    """Read only. Return a frame-aligned track for inspection before enabling it."""
    cap = cv.VideoCapture(str(take))
    try:
        count = int(cap.get(cv.CAP_PROP_FRAME_COUNT))
        if (cap.get(cv.CAP_PROP_FRAME_WIDTH), cap.get(cv.CAP_PROP_FRAME_HEIGHT),
                cap.get(cv.CAP_PROP_FPS)) != (1920, 1080, 30):
            raise ValueError("This reflection calibration needs 1080p at 30 fps.")
        hits = []
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            hits.append(detect(crop(frame)))
        if not count or len(hits) != count:
            raise ValueError("Incomplete recording. Cannot align reflection samples.")
        return [supported(hits, i) for i in range(count)]
    finally:
        cap.release()


def calibrate(take, dramatic, track):
    """Persist a reviewed, take-specific fit outside the disposable render cache."""
    import hashlib
    with Path(take).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    data = dict(version=VERSION, source=signature(take), sha256=digest,
                dramatic=dramatic, track=track)
    with profile_path(take).open("x", encoding="utf8") as f:
        json.dump(data, f, separators=(",", ":"))


def apply(frame, point):
    if point:
        x, y = point
        if not (110 < x < 370 and 115 < y < 277):
            raise ValueError("Reflection coordinates are outside the calibrated area.")
        region = crop(frame)
        region[:] = correct(region, (0, x, y))


def overlay(frame, point):
    """Transparent except for changed pixels. FFmpeg retains original YUV elsewhere."""
    layer = np.zeros((HEIGHT, WIDTH, 4), np.uint8)
    if point:
        before = crop(frame).copy()
        apply(frame, point)
        after = crop(frame)
        layer[:, :, :3] = after
        layer[:, :, 3] = np.any(before != after, axis=2) * 255
    return layer


def encode(take, dest, track):
    """Make a lossless grading input. Keep original audio and source timebase."""
    ffmpeg = os.environ.get("TAKEEDITOR_FFMPEG") or "ffmpeg"
    args = [ffmpeg, "-nostdin", "-v", "error", "-threads", "2", "-i", str(take),
            "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{WIDTH}x{HEIGHT}", "-r", "30", "-i", "-",
            "-filter_complex", f"[0:v][1:v]overlay={LEFT}:{TOP}:shortest=1:format=yuv420[v]",
            "-map", "[v]", "-map", "0:a:0", "-c:a", "copy", "-c:v", "libx264", "-preset", "ultrafast",
            "-qp", "0", "-threads", "3", "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", str(dest)]
    cap = cv.VideoCapture(str(take))
    try:
        if (cap.get(cv.CAP_PROP_FRAME_WIDTH), cap.get(cv.CAP_PROP_FRAME_HEIGHT),
                cap.get(cv.CAP_PROP_FPS), cap.get(cv.CAP_PROP_FRAME_COUNT)) != (1920, 1080, 30, len(track)):
            raise ValueError("The recording no longer matches the reflection track.")
        with subprocess.Popen(args, stdin=subprocess.PIPE,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            try:
                for i, point in enumerate(track, 1):
                    ok, frame = cap.read()
                    if not ok:
                        raise ValueError(f"Could not read source frame {i}.")
                    proc.stdin.write(overlay(frame, point).tobytes())
                    if i % 100 == 0 or i == len(track):
                        print(f"FOCUS Removing shirt reflection {i} / {len(track)}", flush=True)
                proc.stdin.close()
                if proc.wait():
                    raise RuntimeError("Could not prepare the corrected recording.")
            except BaseException:
                proc.kill()
                raise
    finally:
        cap.release()
    check = cv.VideoCapture(str(dest))
    try:
        if check.get(cv.CAP_PROP_FRAME_COUNT) != len(track) or check.get(cv.CAP_PROP_FPS) != 30:
            raise ValueError("The reflection correction changed the video timing.")
    finally:
        check.release()


def prepared(take, cache, data):
    import hashlib
    take = Path(take)
    with take.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if data["sha256"] != digest:
        raise ValueError("The recording changed since the reflection was tracked.")
    key = hashlib.sha256(json.dumps([VERSION, digest, data["track"]]).encode()).hexdigest()[:24]
    folder = Path(cache) / "reflection" / key
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / take.name
    if not dest.is_file():
        cv.setNumThreads(2)
        with tempfile.TemporaryDirectory(dir=folder) as stage:
            temp = Path(stage) / take.name
            encode(take, temp, data["track"])
            temp.replace(dest)
    return str(dest)

