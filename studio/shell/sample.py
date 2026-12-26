"""The sample project that first run opens. SPDX-License-Identifier: GPL-3.0-or-later

The real sample take (30 to 45 seconds, recorded by the owner and cleared for shipping) is stream F's and is
not in the repository yet. It is looked for in `<app>/sample/`. Until it is there, and only while the app runs
on the stand-ins, a small placeholder file is put in its place and says so on every screen that shows it.
"""
import os

from studio.core import paths
from studio.project import scan
from studio.project.store import Project, ProjectError

NAME = "Sample video"
STAND_IN = "This is not a video. It stands in for the sample recording, which is not in this copy of the Studio yet.\n"


def shipped_sample():
    folder = os.path.join(paths.app_root(), "sample")
    try: found = sorted(n for n in os.listdir(folder) if n.lower().endswith(scan.VIDEO_EXT))
    except OSError: return None
    return os.path.join(folder, found[0]) if found else None


def available(services):
    """Can the sample be opened? Not in the real app until the recording ships: never offer what is not there."""
    return bool(services.fake or shipped_sample())


def open_sample(services):
    """Open the sample project, making it the first time. Returns (project, is the take a stand-in?)."""
    parent = paths.ensure(services.projects_dir())
    folder = os.path.join(parent, NAME)
    if os.path.isdir(folder):
        p = Project.open(folder)
        if p.usable_takes(): return p, bool(p.data.get("sample_stand_in"))
    else:
        p = Project.create(NAME, parent)
    real = shipped_sample()
    if real:
        p.bring_in(real)
        p.data["sample_stand_in"] = False
    elif services.fake:
        take = os.path.join(paths.ensure(os.path.join(p.folder, "takes")), "Sample_video_take_01.mp4")
        with open(take, "w", encoding="utf-8") as f: f.write(STAND_IN)
        p.refresh()
        p.data.update({"chosen_take": "takes/Sample_video_take_01.mp4", "source": "teleprompter", "sample_stand_in": True})
    else:
        raise ProjectError("The sample recording is not in this copy of the Studio.")
    p.save()
    return p, bool(p.data.get("sample_stand_in"))
