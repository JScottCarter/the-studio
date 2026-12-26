"""The project store: project.json and the folder around it. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_project.md. One video = one project = one folder. This module is the only writer of project.json
(always through core.atomic: temporary file, flush, swap, the copy before stays as .bak).

    p = Project.create("Gettysburg Address", parent_folder)
    p = Project.open(folder)          # also a folder made by the old tools, or one whose project.json is lost
    p.bring_in(path_to_a_video)       # a copy into takes/. The person's own file is never moved
    p.record_edit(...)                # after a job
    p.state                           # worked out from facts each time (states.py)
"""
import copy
import os
import re
import uuid

from studio.core import atomic, paths, version

from . import scan, states

FILE = "project.json"
MAX_FOLDER, MAX_STEM = 100, 40
_EDIT_N = re.compile(r"^edit_v(\d+)")
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _flag(found, old):
    """BAD by the person's mark, else by the file's name (the old way). Any other flag stays."""
    if old.get("marked_bad") is not None: return "BAD" if old["marked_bad"] else ""
    if found["flag"]: return found["flag"]
    return "" if old.get("flag") == "BAD" else old.get("flag", "")


class ProjectError(Exception):
    """Something the person is told in one plain sentence. Nothing was changed."""


def clean_name(name):
    """A project name that is also a folder name on Windows and on Mac."""
    name = _BAD_NAME.sub(" ", name or "").strip().rstrip(". ")
    return re.sub(r"\s+", " ", name)


def check_limits(folder, stem, system=None):
    """The Windows path limit of section 1: the engines stop when their longest file passes 255 characters."""
    if (system or paths.current_system()) != paths.WINDOWS: return
    if len(os.path.abspath(folder)) > MAX_FOLDER:
        raise ProjectError("This folder's path is too long for Windows (%d letters, the most is %d). "
                           "Use a shorter name, or choose another folder for your videos in Settings, nearer the top of the drive." % (len(os.path.abspath(folder)), MAX_FOLDER))
    if len(stem) > MAX_STEM:
        raise ProjectError("The file name for this video is too long (%d letters, the most is %d)." % (len(stem), MAX_STEM))


class Project:
    def __init__(self, folder, data):
        self.folder, self.data = os.path.abspath(folder), data
        self.came_from = "file"          # "file", "bak" (the older copy was used), "rebuilt", "new"

    # ---------------------------------------------------------------- making and opening
    @classmethod
    def create(cls, name, parent, system=None):
        name = clean_name(name)
        if not name: raise ProjectError("Give the video a name first.")
        folder = os.path.join(os.path.abspath(parent), name)
        if os.path.exists(folder): raise ProjectError('There is already a video named "%s". Pick another name.' % name)
        stem = scan.make_stem(name)
        check_limits(folder, stem, system)
        os.makedirs(os.path.join(folder, "takes"))
        data = scan.rebuild(folder)
        data.update({"name": name, "stem": stem, "source": "outside"})
        p = cls(folder, data)
        p.came_from = "new"
        p.save()
        return p

    @classmethod
    def open(cls, folder, system=None):
        """Open a project folder. With no project.json (lost, or a folder made by the old tools) one is built
        from what is in the folder and added to it; no other file is touched."""
        folder = os.path.abspath(folder)
        if not os.path.isdir(folder): raise ProjectError("That folder is not there any more: %s" % folder)
        file = os.path.join(folder, FILE)
        data, came = atomic.read_json_or_bak(file, None)
        if data is not None and not isinstance(data, dict): data, came = None, "default"
        if data is not None:
            found = data.get("schema")
            if isinstance(found, int) and not isinstance(found, bool) and found > version.PROJECT_SCHEMA:
                raise ProjectError("This project was made by a newer Studio. Nothing was changed. Update the Studio to open it.")
            if not version.schema_ok(found, version.PROJECT_SCHEMA): data["schema"] = version.PROJECT_SCHEMA
        if data is None:
            if os.path.basename(folder) == "_build":
                raise ProjectError("That is a working folder of an earlier edit, and another run may empty it. Choose the "
                                   "folder that holds your recordings, or bring in the video itself.")
            data, came = scan.rebuild(folder), "rebuilt"
        check_limits(folder, data.get("stem") or "", system)
        p = cls(folder, data)
        p.came_from = "bak" if came == "bak" else came
        p._fill_gaps()
        before = copy.deepcopy(p.data)
        p.refresh()
        if came != "file" or p.data != before: p.save()
        return p

    def _fill_gaps(self):
        """An older or hand-made file may lack fields. Unknown fields are kept as they are."""
        blank = scan.rebuild(self.folder) if not self.data.get("id") else None
        defaults = {"schema": version.PROJECT_SCHEMA, "name": os.path.basename(self.folder), "takes": [], "edits": [],
                    "kept_edit": None, "reviewed": None, "last_job": None, "script": None, "chosen_take": None,
                    "source": "outside", "created": scan.iso(), "finished": {s: None for s in scan.SHAPES},
                    "options": {"shapes": list(scan.SHAPES), "look": "none", "noisy_room": False, "cuts": [], "pickups": [], "voice": None}}
        for k, v in (blank or defaults).items(): self.data.setdefault(k, v)
        self.data.setdefault("id", str(uuid.uuid4()))
        self.data.setdefault("stem", scan.make_stem(self.data["name"]))
        for s in scan.SHAPES: self.data["finished"].setdefault(s, None)

    # ---------------------------------------------------------------- reading
    @property
    def name(self): return self.data.get("name") or os.path.basename(self.folder)
    @property
    def stem(self): return self.data.get("stem") or ""
    @property
    def state(self): return states.work_out(self.folder, self.data)
    @property
    def file(self): return os.path.join(self.folder, FILE)

    def path(self, relative):
        return paths.from_project_path(self.folder, relative)

    def rel(self, path):
        return paths.to_project_path(self.folder, path)

    def takes(self): return list(self.data.get("takes") or [])
    def sound_takes(self):
        """Recordings without a picture, for a podcast. No video is made from them, so they are not among takes()."""
        return list(self.data.get("sound_takes") or [])
    def usable_takes(self): return states.usable_takes(self.folder, self.data)
    def edits(self): return list(self.data.get("edits") or [])
    def edit(self, name): return states.edit_named(self.data, name)
    def kept(self): return states.kept_edit(self.folder, self.data)

    def chosen_take(self):
        usable = [t["file"] for t in self.usable_takes()]
        chosen = self.data.get("chosen_take")
        return chosen if chosen in usable else (usable[-1] if usable else None)

    # ---------------------------------------------------------------- writing
    def save(self):
        self.data["modified"] = scan.iso()
        self.data["app_version"] = version.__version__
        self.data["state"] = self.state
        atomic.clean_leftovers(self.file)
        atomic.write_json(self.file, self.data)

    def refresh(self):
        """Bring the index in step with the folder: takes that appeared or went, build folders the index does
        not know. Choices (kept edit, reviewed, finished) are left alone. Does not save."""
        known = {t.get("file"): t for t in self.data.get("takes") or []}
        takes = []
        for t in scan.find_takes(self.folder):
            old = known.get(t["file"])
            if old: old["flag"] = _flag(t, old); takes.append(old)
            else: takes.append(t)
        self.data["takes"] = takes
        known = {t.get("file"): t for t in self.data.get("sound_takes") or []}
        sounds = [dict(known.get(t["file"], t), flag=_flag(t, known.get(t["file"], {}))) for t in scan.find_sound_takes(self.folder)]
        if sounds or known: self.data["sound_takes"] = sounds
        have = {e.get("folder") for e in self.data.get("edits") or []}
        for e in scan.find_edits(self.folder):
            if e["folder"] not in have: self.data.setdefault("edits", []).append(e)
        self.data["state"] = self.state

    def set_option(self, key, value):
        self.data.setdefault("options", {})[key] = value
        self.save()

    def choose_take(self, relative):
        self.data["chosen_take"] = relative
        self.save()

    def mark_take(self, relative, bad):
        """Bad, or not bad after all. The file keeps its name, so the mark can be taken back."""
        for t in self.takes() + self.sound_takes():
            if t["file"] == relative: t["marked_bad"], t["flag"] = bool(bad), "BAD" if bad else ""
        self.save()

    def bring_in(self, source_path):
        """Copy a video from anywhere into takes/, under its own name. The person's file is not moved or
        changed. Returns the take's path in the project."""
        if not os.path.isfile(source_path): raise ProjectError("That file is not there: %s" % source_path)
        if not source_path.lower().endswith(scan.VIDEO_EXT):
            raise ProjectError("That is not a video the Studio can read. Use a file ending in " + ", ".join(scan.VIDEO_EXT) + ".")
        takes_dir = paths.ensure(os.path.join(self.folder, "takes"))
        base, ext = os.path.splitext(os.path.basename(source_path))
        base = base[:MAX_STEM - 3].rstrip() or "video"           # the copy's name is ours to choose: keep it short
        name, n = base + ext, 1
        while os.path.exists(os.path.join(takes_dir, name)):
            n += 1; name = "%s_%d%s" % (base, n, ext)
        atomic.copy_file(source_path, os.path.join(takes_dir, name))
        rel = "takes/" + name
        if not self.usable_takes() and not scan.is_recorded_here(name): self.data["source"] = "outside"
        self.refresh()
        # A project can contain both native recordings and copied video files.
        for take in self.takes():
            if take["file"] == rel:
                take["source"] = "outside"
        self.data["chosen_take"] = rel
        self.save()
        return rel

    def next_edit_folder(self):
        """`edit_vNNN`, one past the highest that is in the folder or in the index."""
        top = 0
        names = [e.get("folder") or "" for e in self.data.get("edits") or []]
        try: names += os.listdir(self.folder)
        except OSError: pass
        for name in names:
            m = _EDIT_N.match(name)
            if m: top = max(top, int(m.group(1)))
        return "edit_v%03d" % (top + 1)

    def record_job(self, job_id, kind, status):
        """A note only. A disk that is full or a file that is held must not stop the window as a job ends: the note
        stays in memory, and the next save writes it."""
        self.data["last_job"] = {"id": job_id, "kind": kind, "status": status}
        try: self.save()
        except OSError: pass

    def record_edit(self, folder, job_id, status, take, options, result=None):
        """One `edits[]` entry for a build. A good build becomes the kept edit: that clears `reviewed`, and the
        finished files fall to "from an earlier edit" by themselves (states.finished_status)."""
        found_videos, variants = scan.videos_in(self.folder, folder)
        videos = {}
        for shape, v in ((result or {}).get("videos") or {}).items():
            videos[shape] = {"file": v.get("file"), "check": v.get("check"), "fails": int(v.get("fails") or 0), "warns": int(v.get("warns") or 0)}
        for shape, v in found_videos.items(): videos.setdefault(shape, v)
        entry = {"folder": folder, "made": scan.iso(), "job": job_id, "status": status, "take": take,
                 "options": copy.deepcopy(options), "videos": videos, "variants": variants or {s: ["plain"] for s in videos},
                 "reviews": [], "from": None}
        if result and result.get("warnings"): entry["warnings"] = list(result["warnings"])
        edits = [e for e in self.data.get("edits") or [] if e.get("folder") != folder]
        self.data["edits"] = edits + [entry]
        if status == "done":
            self.data["kept_edit"], self.data["reviewed"] = folder, None
        self.data["last_job"] = {"id": job_id, "kind": "make_video", "status": status}
        self.save()
        return entry

    def keep(self, edit_folder):
        """The person picks which edit is the one to go on with."""
        e = self.edit(edit_folder)
        if not e or e.get("status") not in states.KEEPABLE: raise ProjectError("That version cannot be used: it was not finished.")
        if self.data.get("kept_edit") != edit_folder:
            self.data["kept_edit"], self.data["reviewed"] = edit_folder, None
        self.save()

    def accept(self, edit_folder, shape, variant="plain"):
        """The person's version of one shape: "plain", "broll", "music" or "broll_music" (contract, section 6, rule 3). It
        is what is watched, exported and posted. The kept edit is the same, so `reviewed` stays; an export of another
        version falls to "out of date" by itself (states.finished_status). -> the file, relative to the project."""
        e = self.edit(edit_folder)
        if not e or e.get("status") not in states.KEEPABLE: raise ProjectError("That version cannot be used: it was not finished.")
        video = (e.get("videos") or {}).get(shape)
        if variant not in scan.VARIANTS or not video: raise ProjectError("That version has no such video.")
        file = states.variant_file(video["file"], variant)
        path = self.path(file)
        if not os.path.isfile(path) or not os.path.getsize(path): raise ProjectError("That video is not there any more. Make it again.")
        e["variants"] = scan.videos_in(self.folder, edit_folder)[1] or e.get("variants") or {}
        e["accepted"] = dict(e.get("accepted") or {}, **{shape: variant})
        self.save()
        return file

    def mark_reviewed(self, how, round_rel=None):
        if not self.kept(): raise ProjectError("There is no finished edit to review yet.")
        self.data["reviewed"] = {"how": how, "round": round_rel, "at": scan.iso(), "edit": self.data.get("kept_edit")}
        self.save()

    def add_review(self, edit_folder, round_rel, counts):
        e = self.edit(edit_folder)
        if e is None: return
        rounds = [r for r in e.setdefault("reviews", []) if r.get("round") != round_rel]
        e["reviews"] = rounds + [dict(counts, round=round_rel, at=scan.iso())]
        self.save()


def summary(folder):
    """What the project list shows for one folder, read from project.json only (fast). None if it is not one."""
    data, _ = atomic.read_json_or_bak(os.path.join(folder, FILE), None)
    if not isinstance(data, dict): return None
    return {"folder": os.path.abspath(folder), "name": data.get("name") or os.path.basename(folder),
            "state": data.get("state") or "draft", "modified": data.get("modified") or "",
            "takes": len([t for t in data.get("takes") or [] if t.get("flag") != "BAD"]),
            "sound_takes": len([t for t in data.get("sound_takes") or [] if t.get("flag") != "BAD"]),
            "last_job": data.get("last_job"), "kept_edit": data.get("kept_edit"),
            "finished": [s for s, f in (data.get("finished") or {}).items() if f]}


def list_projects(parent, also=()):
    """Every project directly in `parent`, plus the folders in `also` (opened from elsewhere), newest first."""
    seen, out = set(), []
    folders = []
    try: folders = [os.path.join(parent, n) for n in os.listdir(parent)]
    except OSError: pass
    for folder in folders + list(also):
        key = os.path.normcase(os.path.abspath(folder))
        if key in seen or not os.path.isdir(folder): continue
        seen.add(key)
        s = summary(folder)
        if s: out.append(s)
    return sorted(out, key=lambda s: s["modified"], reverse=True)
