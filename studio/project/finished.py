"""The one finished file per shape. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_project.md section 6. `finished/` holds at most one video per shape, with a name that says where it
goes. Only this module writes there, and only when the person chooses Export. It is a copy: the
engine's own file stays where it is. What a finished file replaces is moved to `finished/_previous/` with the
time in its name. The app never deletes a video.
"""
import hashlib
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from studio.core import atomic, paths

from . import caption_export, scan, states, versions
from .store import ProjectError, _BAD_NAME

FOLDER, PREVIOUS = "finished", "_previous"
PLACE = {"16x9": "YouTube", "9x16": "Shorts, Reels, TikTok"}
SHAPE_WORDS = {"16x9": "Wide, for YouTube", "9x16": "Tall, for TikTok, Reels and Shorts"}


def file_name(project_name, shape, ext=".mp4", folder=None):
    tag = versions.tag(folder)
    suffix = " - " + tag if tag else ""
    return "%s - %s%s%s" % (PLACE[shape], _BAD_NAME.sub(" ", project_name).strip(), suffix, ext)


def mode_for(entry, shape):
    if entry.get("caption_mode") in ("embedded", "burned", "separate", "none"):
        return entry["caption_mode"]
    if shape == "9x16":
        return "burned"
    return "separate" if entry.get("captions") else "unknown"


def caption_file(project, edit, shape):
    if shape == "16x9":
        video = Path(project.path(states.accepted_source(edit, shape)))
        srt = video.with_suffix(".srt")
        if srt.is_file():
            return srt
    return None


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    return h.hexdigest()


def _set_aside(folder, name, stamp):
    """Move finished/<name> into finished/_previous/ with the time in its name. Never deletes."""
    src = os.path.join(folder, name)
    if not os.path.isfile(src): return None
    prev = paths.ensure(os.path.join(folder, PREVIOUS))
    base, ext = os.path.splitext(name)
    dst, n = os.path.join(prev, "%s %s%s" % (base, stamp, ext)), 1
    while os.path.exists(dst):
        n += 1; dst = os.path.join(prev, "%s %s (%d)%s" % (base, stamp, n, ext))
    os.replace(src, dst)
    return dst


def _credits_written(video):
    """Did the engine write the credits of this making of the video? It takes its stamp away before it replaces the video."""
    try: said = json.loads((video.parent / "_build" / (video.stem + "_extras.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError): return False
    return isinstance(said, dict) and said.get("credits", True) is True


def _others_credits(project, shape):
    """Does the export of another shape still need the one credits file an older Studio wrote for both?"""
    for other, f in (project.data.get("finished") or {}).items():
        if other == shape or not f or "credits" in f or not f.get("file") or not os.path.isfile(project.path(f["file"])): continue
        if os.path.splitext(f.get("from") or "")[0].endswith(tuple("_" + v for v in scan.VARIANTS if v != "plain")): return True
    return False


def this_is_the_one(project, shape, now=None, *, mode=None, tools=None, expected=None, cancel=None, on_progress=None):
    """Stage first. Archive replaced exports only after the new files pass their checks.
    `cancel` (a threading.Event) stops it before anything is installed; `on_progress(0..1)` reports a re-encode."""
    if shape not in PLACE: raise ProjectError("The Studio knows no shape named %s." % shape)
    edit = project.kept()
    if not edit or (expected and edit["folder"] != expected):
        raise ProjectError("The selected version changed. Open Edit again.")
    source_rel = states.accepted_source(edit, shape)
    if not source_rel or not os.path.isfile(project.path(source_rel)):
        raise ProjectError("This video is missing. Check the selected version.")
    source = project.path(source_rel)
    sidecar = caption_file(project, edit, shape)
    default = "burned" if shape == "9x16" else "separate" if sidecar else "none"
    mode = mode or default
    if mode != default and (not sidecar or mode not in ("embedded", "burned") or not tools):
        raise ProjectError("That caption option is unavailable for this video.")
    out = Path(paths.ensure(os.path.join(project.folder, FOLDER)))
    name = file_name(project.name, shape, folder=edit["folder"])
    start = scan.FINISHED_START[shape]
    stamp = time.strftime("%Y-%m-%d %H.%M.%S", time.localtime(now))
    was = states.file_is(source)                             # before the copy: a source made again meanwhile is then seen as newer
    with TemporaryDirectory(prefix=".export-", dir=out, ignore_cleanup_errors=True) as temp:
        stage = Path(temp)
        dest = stage / name
        if mode != default:
            caption_export.make(source, sidecar, dest, mode, tools, cancel, on_progress)
        else:
            atomic.copy_file(source, dest)
        entry = {"file": FOLDER + "/" + name, "captions": None, "from": source_rel, "source": was, "credits": None,
                 "caption_mode": mode, "sha1": _sha1(dest), "made": scan.iso(now)}
        if mode == "separate":
            atomic.copy_file(sidecar, dest.with_suffix(".srt"))
            entry["captions"] = FOLDER + "/" + dest.with_suffix(".srt").name
        credits = Path(source).with_name(Path(source).stem + "_CREDITS.txt")      # what is in this very file
        added = source_rel != edit["videos"][shape]["file"]
        if added and Path(source).with_name(Path(source).stem + "_check.json").is_file():          # this engine: it says whether the credits are of this very file
            if not credits.is_file() or not _credits_written(Path(source)):
                raise ProjectError("The credits of the pictures and music in this video are missing or old. Close the credits file if it is open, make the video with pictures or music again, then export it.")
        elif not credits.is_file(): credits = Path(project.folder) / edit["folder"] / "DESCRIPTION_CREDITS.txt"      # an older engine
        extra = added and credits.is_file()
        text = stage / (dest.stem + scan.CREDITS_END)         # it starts as the video does, so it is set aside with it
        if extra:
            atomic.copy_file(credits, text)
            entry["credits"] = FOLDER + "/" + text.name
        if cancel is not None and cancel.is_set():
            raise caption_export.Stopped()
        if project.data.get("kept_edit") != edit["folder"] or states.accepted_source(edit, shape) != source_rel:
            raise ProjectError("The selected version changed during export. Choose the video again.")
        files = [dest]
        if entry["captions"]: files.append(dest.with_suffix(".srt"))
        if extra: files.append(text)
        current = project.data.setdefault("finished", {})
        previous = current.get(shape)
        previous_state = project.data.get("state")
        shared = not _others_credits(project, shape)          # the one file an older Studio kept for both shapes
        archived, installed = [], []
        try:
            for old in sorted(out.iterdir()):
                if old.name.startswith(start) or (shared and old.name == scan.CREDITS_NAME):
                    moved = _set_aside(out, old.name, stamp)
                    if moved: archived.append((moved, old))
            for item in files:
                target = out / item.name
                if target.exists(): raise ProjectError("Another file appeared during export.")
                item.rename(target)
                installed.append(target)
            current[shape] = entry
            project.save()
        except Exception:
            current[shape] = previous
            project.data["state"] = previous_state
            for target in reversed(installed):
                _set_aside(out, target.name, stamp)
            for moved, old in archived:
                os.rename(moved, old)
            raise
    return entry


def videos_in_finished(project):
    """The video files directly in finished/ (not in _previous). For the rule "at most one per shape"."""
    out = os.path.join(project.folder, FOLDER)
    try: return sorted(n for n in os.listdir(out) if n.lower().endswith(".mp4") and os.path.isfile(os.path.join(out, n)))
    except OSError: return []


def finished_path(project, shape):
    """The existing copy that Publish plays and reveals, or None."""
    f = (project.data.get("finished") or {}).get(shape)
    if not f or not f.get("file"): return None
    path = project.path(f["file"])
    return path if os.path.isfile(path) else None
