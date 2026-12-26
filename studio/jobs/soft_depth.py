"""Face-relative foreground masks for Studio's preview and grade.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import hashlib
import json
from pathlib import Path
import tempfile


def sliders(look):
    amount = look.get("Background Blur", 0)
    if amount <= 0:
        return {}
    return {"Background Blur": round(amount * 6 / 7, 2), "Focus Depth": 80, "Focus Falloff": 70}


def soften(src, dest, focus):
    import cv2 as cv
    import numpy as np
    d = cv.imdecode(np.fromfile(src, dtype=np.uint8), cv.IMREAD_GRAYSCALE)
    if d is None or not 0 < focus <= 100:
        raise ValueError(f"Invalid depth or focus for {src.name}")
    d = d.astype(np.float32) / 255
    r = np.clip((d / (focus / 100) - .46) / .39, 0, 1)
    r = r * r * (3 - 2*r)
    r = cv.morphologyEx(r, cv.MORPH_CLOSE, cv.getStructuringElement(cv.MORPH_ELLIPSE, (5, 5)))
    r = cv.GaussianBlur(r, (0, 0), 1.85)
    mask = np.uint8(255 * (.08 + r * .9) + .5)
    cv.imencode(".png", mask, [cv.IMWRITE_PNG_COMPRESSION, 1])[1].tofile(dest)


def prepare(raw, focus):
    """Publish only a complete sequence. Neither raw nor legacy head masks are writable here."""
    raw = Path(raw)
    files = sorted(raw.glob("*.png"))
    if len(files) != len(focus) or not files:
        raise ValueError("Depth and focus frame counts differ.")
    key = hashlib.sha256(json.dumps(focus).encode())
    for k, file in enumerate(files, 1):
        if file.name != f"{k:05}.png":
            raise ValueError(f"Missing depth frame {k}")
        stat = file.stat()
        key.update(f"{stat.st_mtime_ns}:{stat.st_size};".encode())
    dest = raw.parent / (raw.name + "_soft_v1_" + key.hexdigest()[:16])
    if dest.is_dir() and all((dest / f.name).is_file() for f in files):
        return dest
    import cv2 as cv
    cv.setNumThreads(2)
    with tempfile.TemporaryDirectory(dir=raw.parent, prefix=".soft-") as tmp:
        stage = Path(tmp) / "frames"
        stage.mkdir()
        for k, (file, value) in enumerate(zip(files, focus), 1):
            soften(file, stage / file.name, value)
            if k % 100 == 0 or k == len(files):
                print(f"FOCUS Softening background edges {k} / {len(files)}", flush=True)
        try:
            stage.rename(dest)
        except OSError:
            if not all((dest / f.name).is_file() for f in files):
                raise
    return dest
