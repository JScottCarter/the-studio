"""A stop while the Studio makes a video once more must not cost the finished one. The engine puts that one aside
(_build/<take>/first_video, with a list of its files); this brings it back. The list lies in a project folder, which may come
from anywhere, so a name in it is used only when it stays inside its version's folder. No program is started for it.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
import os
import shutil
import time
from pathlib import Path

LIST = "_build/*/first_video/names.json"
BACK = "back.json"                    # the list's name once its files are back, until the job says so too


def waiting(folder):
    return any(p for name in ("names.json", BACK) for p in Path(folder).glob("_build/*/first_video/" + name))


def settle(folder):
    """The job is written down as finished: nothing has to say any more that its video came back."""
    for file in Path(folder).glob("_build/*/first_video/" + BACK): shutil.rmtree(file.parent, ignore_errors=True)


def _keep_plan(place, kept, work):
    """A shot list changed by hand after the stop is not lost: it goes beside the other working files."""
    if place.name.endswith("_edit.json") and place.is_file() and kept.is_file() and place.read_bytes() != kept.read_bytes():
        shutil.copy2(place, work / (place.stem + time.strftime("_set_aside_%Y%m%d_%H%M%S.json")))


def _rows(file, edit):
    """[(the file's place, where it waits or None)], or ValueError when the list names anything it should not."""
    if file.stat().st_size > 1_000_000: raise ValueError("too long")
    rows, base = [], edit.resolve()
    if base not in file.resolve().parents: raise ValueError("outside")
    for name, there, _copied in json.loads(file.read_text(encoding="utf-8"))["files"]:
        if not isinstance(name, str) or there is not None and not isinstance(there, str): raise ValueError("no name")
        place = edit / name
        if place.resolve() in file.resolve().parents: raise ValueError("its own folder")
        if base not in place.resolve().parents or there and (Path(there).name != there or there in (".", "..") or ":" in there or "\\" in there): raise ValueError("outside")
        rows.append((place, file.parent / there if there else None))
    return rows


def _patient(do, until):
    while True:
        try: return do()
        except OSError:
            if time.monotonic() > until: raise
            time.sleep(0.1)


def bring_back(folder, seconds=10.0):
    """-> True when the finished video is in its place again. `seconds`: how long to wait for a file another program holds.
    When it cannot be done the list stays, and the next try goes on from there."""
    edit, until = Path(folder), time.monotonic() + seconds
    for file in sorted(edit.glob(LIST)):
        try:
            for place, kept in _rows(file, edit):
                if kept and not kept.exists(): continue                     # it is back already
                if kept: _keep_plan(place, kept, file.parent.parent)
                if place.is_dir() and not place.is_symlink(): _patient(lambda: shutil.rmtree(place), until)
                if kept: _patient(lambda: os.replace(kept, place), until)
                elif place.is_file(): _patient(place.unlink, until)
            os.replace(file, file.with_name(BACK))
        except (OSError, ValueError, KeyError, TypeError):
            return False
    return any(edit.glob("_build/*/first_video/" + BACK))
