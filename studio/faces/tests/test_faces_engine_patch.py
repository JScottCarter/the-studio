"""The prepared engine patch: five lines, and nothing else. SPDX-License-Identifier: GPL-3.0-or-later"""
import ast
import os
import shutil
import tempfile

from studio.faces import apply_engine_patch as ap

HERE = os.path.dirname(os.path.abspath(__file__))
FACES = os.path.dirname(HERE)
ENGINES = os.path.join(os.path.dirname(os.path.dirname(FACES)), "engines", "takeeditor")
FILES = ["plan_edit.py", "qa_edit.py", "fit_look.py"]


def _copy():
    d = tempfile.mkdtemp(prefix="patch_", dir=os.environ.get("STUDIO_TEST_TMP"))
    for name in FILES: shutil.copy(os.path.join(ENGINES, name), os.path.join(d, name))
    return d


def _applied(folder):
    """True when every patched line is already in the folder's files"""
    for name, number, before, after in ap.PATCH:
        with open(os.path.join(folder, name), encoding="utf-8", newline="") as f: lines = f.read().split("\n")
        if lines[number - 1].rstrip("\r") != after: return False
    return True


def test_the_patch_is_five_lines_in_three_files():
    assert len(ap.PATCH) == 5
    assert sorted({p[0] for p in ap.PATCH}) == sorted(FILES)
    assert [(p[0], p[1]) for p in ap.PATCH] == [("plan_edit.py", 163), ("plan_edit.py", 236), ("plan_edit.py", 426), ("qa_edit.py", 146),
                                                 ("fit_look.py", 96)]
    for name, number, before, after in ap.PATCH:
        assert "track_face.ps1" in before or 'job["track_face"]' in before
        assert "powershell" not in after and "track_face.ps1" not in after
        swapped = before.replace('"powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",', 'os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable,')
        swapped = swapped.replace('os.path.join(HERE, "track_face.ps1")', 'os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py")')
        assert swapped == after, "only the program and the script may change, never the arguments after them"


def test_no_other_engine_line_names_the_old_script_in_a_call():
    """every place an engine runs track_face.ps1 is in the patch (comments and docstrings aside)"""
    listed = {(p[0], p[1]) for p in ap.PATCH}
    for name in sorted(os.listdir(ENGINES)):
        if not name.endswith(".py"): continue
        with open(os.path.join(ENGINES, name), encoding="utf-8") as f: lines = f.read().split("\n")
        for i, line in enumerate(lines, 1):
            code = line.split("#")[0]
            if ('"track_face.ps1"' in code or 'job["track_face"]' in code) and (name, i) not in listed:
                raise AssertionError("%s line %d runs the old script and is not in the patch: %s" % (name, i, line.strip()))


def test_the_patch_applies_to_a_copy_and_changes_only_its_lines():
    d = _copy()
    try:
        if _applied(d):                                          # the producer has applied it: the way back must give the old lines
            assert ap.main(["--reverse", "--engines", d]) == 0
        before = {n: open(os.path.join(d, n), "rb").read() for n in FILES}
        assert ap.main(["--check", "--engines", d]) == 0
        assert before == {n: open(os.path.join(d, n), "rb").read() for n in FILES}, "--check wrote something"
        assert ap.main(["--apply", "--engines", d]) == 0
        changed = 0
        for n in FILES:
            a, b = before[n].split(b"\n"), open(os.path.join(d, n), "rb").read().split(b"\n")
            assert len(a) == len(b)
            diff = [i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y]
            assert diff == [p[1] for p in ap.PATCH if p[0] == n], (n, diff)
            changed += len(diff)
            ast.parse(open(os.path.join(d, n), encoding="utf-8").read())      # still Python
        assert changed == 5 and _applied(d)
        assert ap.main(["--apply", "--engines", d]) == 1         # a second time: refused, nothing written
        assert ap.main(["--reverse", "--engines", d]) == 0
        assert before == {n: open(os.path.join(d, n), "rb").read() for n in FILES}
    finally: shutil.rmtree(d, ignore_errors=True)


def test_the_diff_file_says_the_same_as_the_table():
    with open(os.path.join(FACES, "engine_patch.diff"), encoding="utf-8", newline="") as f: text = f.read()
    minus = [l[1:].rstrip("\r") for l in text.split("\n") if l.startswith("-") and not l.startswith("---")]
    plus = [l[1:].rstrip("\r") for l in text.split("\n") if l.startswith("+") and not l.startswith("+++")]
    assert minus == [p[2] for p in ap.PATCH]
    assert plus == [p[3] for p in ap.PATCH]


def test_the_patched_lines_point_at_a_script_that_is_there():
    target = os.path.normpath(os.path.join(ENGINES, "..", "..", "studio", "faces", "track_face.py"))
    assert os.path.isfile(target), target
    for name, number, before, after in ap.PATCH:
        if name != "broll_blender.py": assert 'os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py")' in after
