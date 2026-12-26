"""The engines are copied in as they are and nobody edits them. SPDX-License-Identifier: GPL-3.0-or-later

This fails when any file under engines/takeeditor/ differs from HASHES.txt, is missing, or was added.
Stream E's face-detector patch is the one allowed change: it must update HASHES.txt and list each changed
line in engines/PATCHES.md in the same change.
"""
import hashlib
import os
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINES = os.path.join(os.path.dirname(HERE), "engines", "takeeditor")
IGNORED_DIRS = {"__pycache__"}


def _listed():
    out = {}
    with open(os.path.join(ENGINES, "HASHES.txt"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    for line in lines[1:]:
        if line.startswith("#") or not line.strip(): continue
        digest, _, path = line.partition("  ")
        out[path] = digest
    return lines[0], out


def _on_disk():
    out = set()
    for folder, dirs, files in os.walk(ENGINES):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for f in files:
            rel = os.path.relpath(os.path.join(folder, f), ENGINES).replace("\\", "/")
            if rel != "HASHES.txt" and not rel.endswith(".pyc"): out.add(rel)
    return out


def test_the_first_line_names_the_source_commit():
    first, listed = _listed()
    assert first.startswith("# source: Take Editor commit e7a4e03"), first
    assert len(listed) >= 70


def test_no_engine_file_has_changed():
    _, listed = _listed()
    changed = []
    for path, digest in sorted(listed.items()):
        full = os.path.join(ENGINES, *path.split("/"))
        if not os.path.isfile(full): changed.append("missing: " + path); continue
        with open(full, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != digest: changed.append("changed: " + path)
    assert not changed, "engines/takeeditor differs from HASHES.txt:\n  " + "\n  ".join(changed)


def test_no_file_was_added_or_left_out():
    _, listed = _listed()
    extra = sorted(_on_disk() - set(listed))
    assert not extra, "files in engines/takeeditor that HASHES.txt does not list: %s" % extra


def test_what_must_not_be_copied_is_not_there():
    here = _on_disk()
    tops = {p.split("/")[0] for p in here}
    for name in ("LICENSE", "editor_settings.json", ".git", "_review", "_to_delete", "tts", "voice"):
        assert name not in tops, name + " must not be in engines/takeeditor"


def test_the_entry_points_of_the_jobs_contract_are_there():
    here = _on_disk()
    for name in ("make_edit.py", "qa_edit.py", "agent_edit.py", "review_run.py", "review_packet.py", "broll_find.py",
                 "broll_apply.py", "broll_blender.py", "music_find.py", "music_apply.py", "plan_edit.py", "edit_take.py",
                 "fit_look.py", "track_face.ps1", "render_common.py", "fonts/Geist-Bold.ttf", "fonts/Geist-OFL-LICENSE.txt"):
        assert name in here, name


def test_what_runs_inside_blender_needs_only_what_blender_brings():
    """Blender's own Python has numpy, and no Pillow, OpenCV or scipy: one import at the top of a shared file stops every video."""
    import ast
    import sys
    engine = Path(__file__).resolve().parents[1] / "engines/takeeditor"

    def at_the_top(file):
        """The modules that are imported when the file is, so not those inside a function."""
        found, left = set(), list(ast.parse(file.read_text(encoding="utf-8-sig")).body)
        while left:
            node = left.pop()
            if isinstance(node, ast.Import): found |= {n.name.split(".")[0] for n in node.names}
            elif isinstance(node, ast.ImportFrom): found.add((node.module or "").split(".")[0])
            elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)): left += ast.iter_child_nodes(node)
        return found

    inside = [f for f in engine.glob("*.py") if "bpy" in at_the_top(f)]
    assert "edit_take.py" in [f.name for f in inside]
    foreign, seen = [], set()
    while inside:
        file = inside.pop()
        if file in seen: continue
        seen.add(file)
        for name in at_the_top(file):
            ours = engine / (name + ".py")
            if ours.is_file(): inside.append(ours)
            elif name not in sys.stdlib_module_names | {"bpy", "bmesh", "mathutils", "numpy"}: foreign.append((file.name, name))
    assert not foreign, foreign
