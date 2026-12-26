"""Read a project folder's facts from the disk. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_project.md section 5: the folder is the truth, project.json is the index plus the person's choices.
Nothing here writes, renames or moves a file. It only looks.
"""
import json
import os
import re
import time
import uuid

from studio.core import version

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".m4v", ".webm")
SHAPES = ("16x9", "9x16")
VARIANTS = ("plain", "broll", "music", "broll_music")
VARIANT_ORDER = ("broll_music", "music", "broll", "plain")        # section 6, rule 3: newest first
NOT_EDITS = ("takes", "finished", "watch", "jobs", "_build")
FINISHED_START = {"16x9": "YouTube - ", "9x16": "Shorts, Reels, TikTok - "}
CREDITS_NAME = "Credits to paste in the description.txt"          # one file for both shapes, as an older Studio wrote it
CREDITS_END = " - credits to paste in the description.txt"        # after the name of the video it belongs to
_TAKE = re.compile(r"_take_\d+", re.IGNORECASE)
_SOUND_TAKE = re.compile(r"_take_\d+(_BAD)?\.wav$", re.IGNORECASE)
_EDIT_V = re.compile(r"^edit_v\d{3,}(_r\d+(_dropped)?)?(_\d+)?$")
_BAD_STEM = re.compile(r"[^A-Za-z0-9_-]+")


def iso(seconds=None):
    """A time the way project.json keeps it: 2026-12-19T15:04:00Z."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def make_stem(name):
    """The stem made from a project name: letters, digits, _ and - only, 40 at most."""
    stem = _BAD_STEM.sub("_", name.strip()).strip("_")[:40].rstrip("_")
    return stem or "Video"


def take_stem(file_name):
    """The take's file name without its ending and without `_take_NN` (and a `_BAD` mark)."""
    base = os.path.splitext(os.path.basename(file_name))[0]
    if base.upper().endswith("_BAD"): base = base[:-4]
    return _TAKE.sub("", base)


def is_recorded_here(file_name):
    return bool(_TAKE.search(os.path.basename(file_name)))


def find_takes(folder):
    """Every video directly in takes/. A name ending _BAD is a rejected take."""
    takes_dir, out = os.path.join(folder, "takes"), []
    if not os.path.isdir(takes_dir): return out
    for name in sorted(os.listdir(takes_dir)):
        path = os.path.join(takes_dir, name)
        if not os.path.isfile(path) or not name.lower().endswith(VIDEO_EXT): continue
        bad = os.path.splitext(name)[0].upper().endswith("_BAD")
        out.append({"file": "takes/" + name, "seconds": None, "flag": "BAD" if bad else "",
                    "added": iso(os.path.getmtime(path))})
    return out


def find_sound_takes(folder):
    """Sound-only takes: `<stem>_take_NN.wav` directly in takes/. The extra voice tracks have another ending and don't count."""
    try: names = sorted(os.listdir(os.path.join(folder, "takes")))
    except OSError: return []
    out = []
    for name in names:
        path = os.path.join(folder, "takes", name)
        if not _SOUND_TAKE.search(name) or not os.path.isfile(path): continue
        out.append({"file": "takes/" + name, "seconds": None, "flag": "BAD" if name.upper().endswith("_BAD.WAV") else "",
                    "added": iso(os.path.getmtime(path))})
    return out


def _qa(path):
    """(check, fails, warns, findings) from a `_QA.json`, or (None, 0, 0, []) when it is missing or broken."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f: q = json.load(f)
    except (OSError, ValueError):
        return None, 0, 0, []
    fails, warns = int(q.get("fails") or 0), int(q.get("warns") or 0)
    found = []
    for r in q.get("results") or []:
        if isinstance(r, dict): level, text = r.get("level", ""), r.get("text", "")
        elif isinstance(r, (list, tuple)) and len(r) >= 2: level, text = r[0], r[1]
        else: continue
        found.append((str(level).upper(), str(text)))
    return ("FAIL" if fails else "PASS"), fails, warns, found


def videos_in(folder, edit_name):
    """The plain videos of one build folder, by shape, in the form `edits[].videos` keeps."""
    path, videos, variants = os.path.join(folder, edit_name), {}, {}
    try: names = sorted(os.listdir(path))
    except OSError: return videos, variants
    for shape in SHAPES:
        plain = [n for n in names if n.lower().endswith("_%s.mp4" % shape)]
        if not plain: continue
        name = plain[0]
        base = os.path.splitext(name)[0]
        check, fails, warns, _ = _qa(os.path.join(path, base + "_QA.json"))
        videos[shape] = {"file": "%s/%s" % (edit_name, name), "check": check, "fails": fails, "warns": warns}
        have = ["plain"]
        for v in ("broll", "music", "broll_music"):
            if base + "_" + v + ".mp4" in names: have.append(v)
        variants[shape] = have
    return videos, variants


def check_findings(folder, video_rel):
    """What the check wrote about one video: [(level, text)], read from its `_QA.json`. What is wrong comes first."""
    base = os.path.splitext(os.path.join(folder, *video_rel.split("/")))[0]
    return sorted(_qa(base + "_QA.json")[3], key=lambda row: {"FAIL": 0, "WARN": 1}.get(row[0], 2))


def has_check(folder, video_rel):
    base = os.path.splitext(os.path.join(folder, *video_rel.split("/")))[0]
    return os.path.isfile(base + "_QA.json")


def find_edits(folder):
    """Every folder directly in the project that holds a `*_16x9.mp4` or `*_9x16.mp4`, plus every `edit_v*`
    folder. A folder the app named (edit_vNNN) is `done`, `cancelled` or `interrupted`; a folder with any other
    name came from the old tools and is `imported`."""
    out = []
    try: names = sorted(os.listdir(folder))
    except OSError: return out
    for name in names:
        path = os.path.join(folder, name)
        if not os.path.isdir(path) or name.lower() in NOT_EDITS: continue
        ours = bool(_EDIT_V.match(name))
        videos, variants = videos_in(folder, name)
        if not videos and not ours: continue
        if not ours: status = "imported"
        elif os.path.isfile(os.path.join(path, "CANCELLED.txt")): status = "cancelled"
        elif name.endswith("_dropped"): status = "dropped"
        elif videos and all(v["check"] for v in videos.values()): status = "done"
        else: status = "interrupted"
        take = ""
        for v in videos.values():
            base = os.path.splitext(os.path.basename(v["file"]))[0]
            take = base.rsplit("_", 1)[0]
            break
        out.append({"folder": name, "made": iso(os.path.getmtime(path)), "job": None, "status": status,
                    "take": take, "options": {"shapes": sorted(videos, key=SHAPES.index)},
                    "videos": videos, "variants": variants, "reviews": [], "from": None})
    return out


def find_finished(folder):
    """finished/: at most one video per shape, known by the start of its name."""
    out, path = {s: None for s in SHAPES}, os.path.join(folder, "finished")
    try: names = sorted(os.listdir(path))
    except OSError: return out
    for shape, start in FINISHED_START.items():
        for name in names:
            if name.startswith(start) and name.lower().endswith(".mp4"):
                srt = os.path.splitext(name)[0] + ".srt"
                out[shape] = {"file": "finished/" + name, "captions": ("finished/" + srt) if srt in names else None,
                              "from": None, "sha1": None, "made": iso(os.path.getmtime(os.path.join(path, name)))}
                break
    return out


def find_script(folder, takes):
    """(stem, script file or None). The .txt at the top of the folder gives both; with no .txt the first
    take's name gives the stem, and with no take the folder's name does."""
    take_stems = [take_stem(t["file"]) for t in takes]
    try: texts = sorted(n for n in os.listdir(folder) if n.lower().endswith(".txt") and os.path.isfile(os.path.join(folder, n)))
    except OSError: texts = []
    texts = [n for n in texts if n != CREDITS_NAME and not n.endswith(CREDITS_END) and not n.upper().startswith("READ")]
    for name in texts:
        if os.path.splitext(name)[0] in take_stems: return os.path.splitext(name)[0], name
    if take_stems: return take_stems[0], None
    if len(texts) == 1: return os.path.splitext(texts[0])[0], texts[0]
    return make_stem(os.path.basename(os.path.normpath(folder))), None


def rebuild(folder):
    """A whole project.json made from what is in the folder. The choices that lived only in the file (the kept
    edit, reviewed) come back empty: the person is asked again."""
    folder = os.path.abspath(folder)
    takes = find_takes(folder)
    stem, script = find_script(folder, takes)
    now = iso()
    usable = [t for t in takes if t["flag"] != "BAD"]
    return {
        "schema": version.PROJECT_SCHEMA, "app_version": version.__version__, "id": str(uuid.uuid4()),
        "name": os.path.basename(os.path.normpath(folder)), "stem": stem, "created": now, "modified": now,
        "state": "draft", "script": script,
        "source": "teleprompter" if any(is_recorded_here(t["file"]) for t in takes) or not takes else "outside",
        "takes": takes, "chosen_take": usable[-1]["file"] if usable else None,
        "options": {"shapes": list(SHAPES), "look": "none", "noisy_room": False, "cuts": [], "pickups": [], "voice": None},
        "edits": find_edits(folder), "kept_edit": None, "reviewed": None,
        "finished": find_finished(folder), "last_job": None,
    }
