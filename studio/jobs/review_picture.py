"""Single-camera comparisons based on the rendered timeline. SPDX-License-Identifier: GPL-3.0-or-later"""
from dataclasses import dataclass
import subprocess

from .review_plan import beside
from .timeline import exact

LONGEST_DISSOLVE = 1 / 3                # seconds: the engine makes about a sixth of one


@dataclass
class Framing:
    size: str
    dissolve: int
    scale: float
    cx: float
    cy: float

    @property
    def name(self):
        transition = f"{self.dissolve}-frame dissolve" if self.dissolve else "Straight cut"
        return f"{transition} · {self.size} shot"


@dataclass
class Join:
    index: int
    time: float
    fps: float
    before: dict
    after: dict
    frame: list
    original: Framing
    proposed: Framing

    def apply(self, plan):
        shot = plan["shots"][self.index]
        if shot["size"] != self.original.size or bool(shot.get("join")) != bool(self.original.dissolve):
            raise ValueError("The join changed.")
        shot["size"] = self.proposed.size
        if self.proposed.dissolve:
            shot["join"], shot["soft"] = True, self.proposed.dissolve
        else:
            shot.pop("join", None)
            shot.pop("soft", None)
        same = self.proposed.size == plan["shots"][self.index - 1]["size"]
        shot["join_look"] = "dissolve" if self.proposed.dissolve else "cut" if same else "punch"
        shot["join_why"] = "chosen in the review"
        shot["why"] = "Chosen in Studio review. " + self.proposed.name

    def verify(self, timeline):
        part = timeline["parts"][self.index]
        actual = framing(part, timeline)
        if (part["rec"] != self.after["rec"] or part["in"] != self.after["in"]
                or part["n"] != self.after["n"] or actual.size != self.proposed.size
                or actual.dissolve != self.proposed.dissolve
                or any(abs(getattr(actual, k) - getattr(self.proposed, k)) > .001 for k in ("scale", "cx", "cy"))):
            raise ValueError("The chosen framing or transition was not applied.")


def framing(part, timeline):
    frames = next((d["n"] for d in timeline["soft"] if d["rec"] == part["rec"]), 0)
    return Framing(part["size"], frames, part["scale"], part["cx"], part["cy"])


def _medium(plan, shot, part, frame):
    """Match edit_take.framing for a 16x9 medium shot, including its enlargement and headroom limits."""
    width, height = frame
    x0, y0, x1, y1 = plan.get("picture", [0, 0, part["W"], part["H"]])
    x, y, h = shot["face"]
    if h <= 0 or x1 <= x0 or y1 <= y0:
        return
    floor = max(width / (x1-x0), height / (y1-y0))
    top = max(1.75, floor)
    wide = min(top, max(floor, height * .30 / h))
    scale = min(top, wide * 1.38, max(floor, height * .62 / h))
    if scale < part["scale"] * 1.04:
        return  # The source is already too tight for a visibly different framing.
    cw, ch = width / scale, height / scale
    cx = min(max(x, x0 + cw/2), x1 - cw/2)
    cy = min(y - .40*ch + ch/2, y - h/2 - .17*ch + ch/2)
    return Framing("medium", 0, scale, cx, min(max(cy, y0 + ch/2), y1 - ch/2))


def alternatives(plan, timeline, seconds):
    """Only offer a cut we can map to one whole shot and reproduce on a copy."""
    if plan.get("cam2") or plan.get("pickups") or not timeline.get("parts") or "soft" not in timeline:
        return []
    shots, parts = plan["shots"], timeline["parts"]
    fps, frame = float(exact(timeline["fps"])), timeline["frame"]
    if len(parts) != len(shots) or not 1 <= fps <= 120 or frame != [1920, 1080]:
        return []
    candidates = [i for i, p in enumerate(parts) if i and abs(p["rec"]/fps - seconds) <= .08]
    if len(candidates) != 1:
        return []
    i = candidates[0]
    a, b = parts[i-1:i+1]
    prev, shot = shots[i-1:i+1]
    if (a["kind"] != "take" or b["kind"] != "take" or a["size"] != b["size"]
            or shot["size"] != b["size"] or prev["size"] != a["size"]
            or (i+1 < len(shots) and (shots[i+1].get("join") or shots[i+1].get("join_look") in ("cut", "left")))
            or any(p["n"] < .6*fps or p["in"] < 0 or p["scale"] <= 0 for p in (a,b))
            or (a["W"], a["H"]) != (b["W"], b["H"]) or a["rec"] + a["n"] != b["rec"]
            or not any(abs(s[5]*fps - b["rec"]) < 1 and abs(s[1] - shot["t0"]) <= 1/fps
                       and s[0] == "take" for s in timeline["segs"])):
        return []
    old = framing(b, timeline)
    if bool(shot.get("join")) != bool(old.dissolve) or not 0 <= old.dissolve <= LONGEST_DISSOLVE*fps:
        return []
    length = max(3, round(fps/6))
    options = []
    # A dissolve needs real frames from the removed pause, in the same framing.
    if old.dissolve or (b["in"] - (a["in"] + a["n"]) >= length and prev["face"] == shot["face"]):
        options.append(Framing(old.size, 0 if old.dissolve else length, old.scale, old.cx, old.cy))
    if b["size"] == "wide" and not plan.get("one_size") and not (beside(plan, i+1) and shots[i+1]["size"] == "medium"):
        medium = _medium(plan, shot, b, frame)
        if medium:
            options.append(medium)
    return [Join(i, b["rec"]/fps, fps, a, b, frame, old, opt) for opt in options]


def preview(take, join, stop, ffmpeg):
    """Short silent A/B loop from the *same* original frames. No temp files or capture devices."""
    import cv2
    import numpy as np
    if not take.is_file() or take.resolve() != take or take.suffix.lower() not in (".mp4", ".mov", ".mkv"):
        raise ValueError("The original recording is unavailable.")
    a, b = join.before, join.after
    count = min(round(join.fps * .8), a["n"], b["n"], 48)
    width = join.frame[0]
    def crop(image, view):
        s = view.scale * 448 / width
        transform = np.float32([[s*a["W"]/896, 0, 224 - s * view.cx], [0, s*a["H"]/504, 126 - s * view.cy]])
        return cv2.warpAffine(image, transform, (448, 252), borderMode=cv2.BORDER_REPLICATE)

    def read_at(start, n):
        # Like grade_timing, sample by presentation timestamp. Raw camera frame
        # numbers drift on variable-rate recordings. Seek one second early.
        lead = min(start, round(join.fps))
        seek = (start - lead) / join.fps
        filters = f"fps={join.fps}:start_time=0:round=near,trim=start_frame={lead},scale=896:504"
        if stop.is_set():
            return
        proc = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-threads", "3", "-ss", f"{seek:.9f}",
                               "-protocol_whitelist", "file,pipe", "-i", str(take), "-map", "0:v:0",
                               "-vf", filters, "-frames:v", str(n), "-fps_mode", "passthrough",
                               "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"],
                              capture_output=True, timeout=25,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode or len(proc.stdout) != n*896*504*3:
            raise ValueError("The frames at this cut could not be read.")
        for im in np.frombuffer(proc.stdout, dtype=np.uint8).reshape(n, 504, 896, 3):
            if stop.is_set():
                return
            yield im

    old = Framing(a["size"], 0, a["scale"], a["cx"], a["cy"])
    overlap = max(join.original.dissolve, join.proposed.dissolve)
    left = [crop(im, old) for im in read_at(a["in"] + a["n"] - count, count + overlap)]
    result = [np.hstack((im, im)) for im in left[:count]]
    for i, im in enumerate(read_at(b["in"], count)):
        def blend(view):
            shot = crop(im, view)
            if i >= view.dissolve:
                return shot
            f = i/view.dissolve
            return cv2.addWeighted(left[count+i], 1-f, shot, f, 0)
        result.append(np.hstack((blend(join.original), blend(join.proposed))))
    return result
