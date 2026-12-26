"""Stream E's engine patch: the lines that call track_face.ps1 call studio/faces/track_face.py instead.
SPDX-License-Identifier: GPL-3.0-or-later

    python apply_engine_patch.py --check              say what would change; write nothing (the default)
    python apply_engine_patch.py --apply              change the five lines, then print each file's new SHA-256
    python apply_engine_patch.py --reverse            put the five lines back as they were
    python apply_engine_patch.py --write-diff         write engine_patch.diff beside this file from the table below
    [--engines <folder>]                              default: ../../engines/takeeditor

There were seven. The two in the b-roll programs went when those were rewritten (engines/PATCHES.md, patch 10).
The table below is the patch. engine_patch.diff is the same change as a unified diff (made from this table), and
engines/PATCHES.md lists it in words. Nothing is written unless every one of the five lines is found exactly as
expected, at its line number; the files' line ends are kept byte for byte.

This script does NOT touch engines/takeeditor/HASHES.txt: tests/test_engine_hashes.py fails after --apply until
whoever applies the patch puts the printed hashes there (the same change, as PATCHES.md says).
"""
import argparse
import difflib
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINES = os.path.join(HERE, "..", "..", "engines", "takeeditor")

_OLD_CALL = '["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "track_face.ps1"),'
_NEW_CALL = '[os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"),'

# (file, line number, the line before, the line after). Lines are given without their line end.
PATCH = [
    ("plan_edit.py", 163,
     '    run(' + _OLD_CALL,
     '    run(' + _NEW_CALL),
    ("plan_edit.py", 236,
     '        run(' + _OLD_CALL,
     '        run(' + _NEW_CALL),
    ("plan_edit.py", 426,
     '        run(' + _OLD_CALL,
     '        run(' + _NEW_CALL),
    ("qa_edit.py", 146,
     'rf = subprocess.run(' + _OLD_CALL + ' work, fj],',
     'rf = subprocess.run(' + _NEW_CALL + ' work, fj],'),
    ("fit_look.py", 96,
     '    subprocess.run(' + _OLD_CALL + ' pd, fj], capture_output=True, text=True)',
     '    subprocess.run(' + _NEW_CALL + ' pd, fj], capture_output=True, text=True)'),
]


def _split(data):
    """the file as lines, each with its own line end kept"""
    return data.decode("utf-8").splitlines(keepends=True)


def _body(line):
    return line.rstrip("\r\n")


def patched(engines, reverse=False):
    """{file: (bytes now, bytes after)}; raises ValueError naming the first line that is not as expected"""
    out = {}
    for name in dict.fromkeys(p[0] for p in PATCH):
        with open(os.path.join(engines, name), "rb") as f: now = f.read()
        lines = _split(now)
        for _, number, before, after in (p for p in PATCH if p[0] == name):
            want, put = (after, before) if reverse else (before, after)
            if number > len(lines) or _body(lines[number - 1]) != want:
                state = "already has the other form (nothing to do?)" if number <= len(lines) and _body(lines[number - 1]) == put else "is not what the patch expects"
                raise ValueError("%s line %d %s:\n  found:    %s\n  expected: %s" % (name, number, state, _body(lines[number - 1]) if number <= len(lines) else "(no such line)", want))
            lines[number - 1] = put + lines[number - 1][len(_body(lines[number - 1])):]
        out[name] = (now, "".join(lines).encode("utf-8"))
    return out


def diff_text(engines):
    parts = []
    for name, (now, new) in patched(engines).items():
        a, b = _split(now), _split(new)
        parts += list(difflib.unified_diff(a, b, "a/engines/takeeditor/" + name, "b/engines/takeeditor/" + name, n=3, lineterm="\n"))
    return "".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description="the face detector patch to engines/takeeditor (five lines)")
    ap.add_argument("--engines", default=ENGINES)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true"); g.add_argument("--apply", action="store_true")
    g.add_argument("--reverse", action="store_true"); g.add_argument("--write-diff", action="store_true")
    a = ap.parse_args(argv)
    engines = os.path.abspath(a.engines)
    try:
        if a.write_diff:
            with open(os.path.join(HERE, "engine_patch.diff"), "w", encoding="utf-8", newline="") as f: f.write(diff_text(engines))
            print("PATCH wrote %s" % os.path.join(HERE, "engine_patch.diff")); return 0
        files = patched(engines, reverse=a.reverse)
    except (ValueError, OSError) as e:
        print("PATCH not possible, nothing was written: %s" % e, file=sys.stderr); return 1
    write = a.apply or a.reverse
    for name, (now, new) in files.items():
        if write:
            with open(os.path.join(engines, name), "wb") as f: f.write(new)
        print("PATCH %s  %s  %d line(s)  sha256 %s -> %s" % ("changed" if write else "would change", name, sum(1 for p in PATCH if p[0] == name),
                                                             hashlib.sha256(now).hexdigest()[:12], hashlib.sha256(new).hexdigest()))
    print("PATCH %d lines in %d files%s" % (len(PATCH), len(files), "" if write else " (nothing written: --apply does it)"))
    if a.apply: print("PATCH now put the new hashes into engines/takeeditor/HASHES.txt, and mark the patch applied in engines/PATCHES.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
