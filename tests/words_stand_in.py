"""A made-up talk for tests of the window, with its files, and a small stand-in for studio/jobs/word_cuts.py.
SPDX-License-Identifier: GPL-3.0-or-later

The real module reads the same files. use() takes it when it is there, the stand-in when it is not."""
import json
from dataclasses import dataclass, field
from pathlib import Path
import shutil
import subprocess

from studio.project.store import Project

TALK = ("Hello and welcome to the workshop. Today we are going to build a small wooden boat. "
        "First you need a flat piece of pine, about as long as your arm. "
        "Then you mark the middle, then you mark the middle with a soft pencil and a ruler. "
        "I always, um, hold the saw with a loose hand. Let the weight of the blade do the work. "
        "When the hull is cut, sand every edge until it feels smooth. "
        "Drill one hole for the mast and test that it stands straight. "
        "That is all there is to it. Thank you for watching, and see you next week.")
CUT = ("um,",)


RUN_TOGETHER = ("sand", "every")


@dataclass
class Row:
    index: int
    text: str
    t0: float
    t1: float
    state: str = "kept"
    sure: float = 1.0
    cut_ok: bool = True


@dataclass
class Words:
    rows: list
    cuts: list = field(default_factory=list)
    measured: bool = True
    said_twice: list = field(default_factory=list)


def talk_words(start=1.0):
    t, rows = start, []
    for i, word in enumerate(TALK.split()):
        long = .12 + .045 * len(word)
        rows.append(Row(i, word, round(t, 3), round(t + long, 3), "cut" if word in CUT else "kept", cut_ok=word not in RUN_TOGETHER))
        t += long + (.55 if word[-1] == "." else .2 if word[-1] == "," or word == "ruler" else .13)
    um = next(r for r in rows if r.state == "cut")
    return Words(rows, [[um.t0 - .05, um.t1 + .05, "asked"]], said_twice=[
        {"t0": rows[30].t0 - .03, "t1": rows[34].t1 + .03, "text": "Then you mark the middle,", "kind": "repeat", "sure": .9, "cut_ok": True}])


def use():
    """The module for the window to work with."""
    import importlib
    import sys

    import studio.jobs
    try: return importlib.import_module("studio.jobs.word_cuts")
    except ImportError: pass
    sys.modules["studio.jobs.word_cuts"] = studio.jobs.word_cuts = sys.modules[__name__]
    return studio.jobs.word_cuts


def load(edit_folder, take_stem):
    if not (Path(edit_folder) / "_build" / take_stem / "words.json").is_file(): raise ValueError("no words")
    return talk_words()


def cut_for(words, first, last):
    rows = words.rows[first:last + 1]
    if any(r.state == "cut" for r in rows): raise ValueError("Some of these words are cut already.")
    safe = all(r.cut_ok for r in rows)
    return (rows[0].t0 - .03, rows[-1].t1 + .03, " ".join(r.text for r in rows), safe,
            "" if safe else "The words here run together. Listen first.")


def removed_text(words, t0, t1):
    return " ".join(r.text for r in words.rows if t0 <= (r.t0 + r.t1) / 2 <= t1)


def repeats(words):
    return [dict(r, done=False, cut=(r["t0"], r["t1"], removed_text(words, r["t0"], r["t1"]), True, "")) for r in words.said_twice]


def caption_rows(words, shape="16x9"):
    out, rows = [], [r for r in words.rows if r.state == "kept"]
    for i in range(0, len(rows), 8):
        some = rows[i:i + 8]
        out.append({"t": some[0].t0, "t0": round(some[0].t0 - 1, 3), "t1": round(some[-1].t1 - 1, 3),
                    "lines": [" ".join(r.text for r in some[:4]), " ".join(r.text for r in some[4:])] if len(some) > 4 else [" ".join(r.text for r in some)]})
    return out


def check_wording(words, t=None, lines=None):
    if len(lines) > 2: return False, "A caption has one or two lines."
    if any(len(x) > 46 for x in lines): return False, "This line is too long for the screen. A line has 46 characters at most."
    said = {r.text.lower().strip(".,") for r in words.rows}
    if any(x.lower().strip(".,") not in said for x in " ".join(lines).split()):
        return True, "This is not what is said there. People who listen and read will notice."
    return True, ""


def project(root, *, video=True, name="Wooden boat"):
    """A project with one finished version of the made-up talk. `video`: real, playable files made by FFmpeg."""
    p = Project.create(name, str(root))
    words = talk_words(); rows, out = words.rows, words.cuts[0]
    seconds = rows[-1].t1 + 1.5
    take = Path(p.path("takes/Wooden_boat_take_01.mp4"))
    extra = Path(p.path("takes/Wooden_boat_take_02.mp4"))
    edit = Path(p.path("edit_v001"))
    work = edit / "_build" / take.stem
    work.mkdir(parents=True)
    if video:
        subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=#35506b:s=480x270:r=25:d=%.2f" % seconds,
                        "-f", "lavfi", "-i", "sine=frequency=300:duration=%.2f" % seconds, "-c:v", "libx264", "-preset", "ultrafast",
                        "-c:a", "aac", "-pix_fmt", "yuv420p", str(take)], check=True, timeout=60)
    else: take.write_bytes(b"x" * 100)
    shutil.copyfile(take, extra)
    p.refresh()
    end = round(rows[-1].t1 + .9, 3)
    (work / "words.json").write_text(json.dumps({"version": 2, "start": 1.0, "end": end, "restarts": [], "repeats": words.said_twice, "words": [
        {"w": r.text, "t0": r.t0, "t1": r.t1, "sure": .95, "from": "aligned", "cut_ok": r.cut_ok,
         "edge_ok": [r.text != "every", r.text != "sand"]} for r in rows]}), encoding="utf-8")
    (edit / (take.stem + "_edit.json")).write_text(json.dumps({"start": 1.0, "end": end, "srt_start": 1.0, "cuts": [out[:2]], "cut_why": ["asked"]}),
                                                   encoding="utf-8")
    (work / "voice_raw.wav").write_bytes(b"x" * 100)
    moved = lambda t: round(t - (out[1] - out[0] if t > out[0] else 0), 3)
    captions = {"burned": True, "cues": [{"take": c["t"], "t0": moved(c["t0"]), "t1": moved(c["t1"]), "lines": c["lines"]} for c in caption_rows(words)]}
    videos = {}
    for shape, size in (("16x9", [1920, 1080]), ("9x16", [1080, 1920])):
        file = edit / (take.stem + "_%s.mp4" % shape)
        shutil.copyfile(take, file)
        (edit / (file.stem + "_QA.json")).write_text(json.dumps({"fails": 0, "warns": 0, "results": []}), encoding="utf-8")
        total = round((seconds - 1 - (out[1] - out[0])) * 25)
        first = round((out[0] - 1) * 25)
        (edit / "_build" / (file.stem + "_segs.json")).write_text(json.dumps({
            "version": 2, "shape": shape, "captions": captions, "fps": 25, "rate": [25, 1], "frame": size, "total_frames": total, "voice_raw": str(work / "voice_raw.wav"),
            "parts": [{"kind": "take", "in": 25, "n": first, "rec": 0, "src": str(take), "graded": None},
                      {"kind": "take", "in": round(out[1] * 25), "n": total - first, "rec": first, "src": str(take), "graded": None}],
            "segs": [["take", 1.0, out[0], None, None, 0], ["take", out[1], round(1 + total / 25 + out[1] - out[0], 3), None, None, out[0] - 1]]}), encoding="utf-8")
        videos[shape] = {"file": "edit_v001/" + file.name, "check": "PASS", "fails": 0, "warns": 0}
    (edit / (take.stem + "_16x9.srt")).write_text("1\n00:00:00,000 --> 00:00:02,000\nHello and welcome\n", encoding="utf-8")
    (edit / "fixes.json").write_text(json.dumps({
        "fixed": [{"code": "jump", "text": "softened a jump between two shots", "t": 8.2}, {"code": "dead_air", "text": "shortened a silence of 3 seconds", "t": 12.6}],
        "left": [{"code": "camera_light", "text": "the picture gets darker", "t": 17.0, "why": "a lamp or a cloud changed the light"}],
        "yours": [{"code": "other", "text": "“then you mark the middle” is said twice", "t": 9.4}]}, ensure_ascii=False), encoding="utf-8")
    p.record_edit("edit_v001", "job-1", "done", "takes/" + take.name, {"shapes": ["16x9", "9x16"], "look": "style:natural", "beauty": 20,
                                                                      "pauses": "tidy", "fix": True, "cuts": ["%.3f-%.3f" % tuple(out[:2])]}, {"videos": videos})
    p.data["source"] = "teleprompter"
    p.save()
    return p
