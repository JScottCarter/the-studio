"""No NEW Windows-only call gets into the engines unseen. SPDX-License-Identifier: GPL-3.0-or-later

RISKS.md, risk 6 ("Engines assume Windows in small ways"): a search of engines/ for powershell, .exe, Scripts,
LOCALAPPDATA, notepad, startfile and tasklist runs in the test suite and fails on any hit not on an allowed list.

The allowed list is windows_only_allowed.txt beside this file: every hit there was on the day the list was
written, one per line as `kind <tab> file <tab> the line of code, stripped`. Line numbers are left out on
purpose, so moving code does not fail the test; a new line, or a changed line that still holds one of the words,
does. Then a person reads it, decides whether the Mac build can live with it, and adds it to the list:

    python tests/reference/test_engines_windows_only.py --write     write the list again from what is there now
    python tests/reference/test_engines_windows_only.py --count     hits by kind and by file
    python tests/reference/test_engines_windows_only.py --stale     lines on the list that are no longer in the code

What is searched: every .py file under engines/. Those are what the job host starts on both systems.
Files that are Windows-only as a whole (.ps1, .bat, .cmd, .cs, .vbs) are not searched line by line: each is on the
list once, as `file`, so a new one fails too. The Mac build must not need any of them.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ENGINES = os.path.join(ROOT, "engines")
ALLOWED = os.path.join(HERE, "windows_only_allowed.txt")
WHOLE_FILE = (".ps1", ".bat", ".cmd", ".cs", ".vbs")
SKIP_DIRS = {"__pycache__"}

# kind -> what marks a hit. "Scripts" and "LOCALAPPDATA" are matched as written (the word "scripts" is everywhere)
KINDS = (("powershell", re.compile(r"powershell|pwsh", re.I)),
         (".exe", re.compile(r"\.exe\b", re.I)),
         ("Scripts", re.compile(r"\bScripts\b")),
         ("LOCALAPPDATA", re.compile(r"LOCALAPPDATA")),
         ("notepad", re.compile(r"notepad", re.I)),
         ("startfile", re.compile(r"startfile", re.I)),
         ("tasklist", re.compile(r"tasklist", re.I)))
HEADER = """# Windows-only calls in engines/ that are known and allowed. Stream F owns this file (RISKS.md, risk 6).
# One hit per line: kind <tab> file under engines/ <tab> the line of code, stripped. No line numbers.
# A hit that is not here fails tests/reference/test_engines_windows_only.py. Read the new line, decide whether the
# Mac build can live with it, then add it (or run the test file with --write and read the difference).
# `file` lines are files that are Windows-only as a whole (.ps1, .bat, .cs): never needed by the Mac build.
"""


def hits():
    """-> [(kind, file, text)] for everything found now, in a fixed order."""
    out = []
    for folder, dirs, files in os.walk(ENGINES):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, ENGINES).replace("\\", "/")
            if name.lower().endswith(WHOLE_FILE):
                out.append(("file", rel, "the whole file is Windows-only")); continue
            if not name.endswith(".py"): continue
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    text = " ".join(line.split())
                    for kind, rx in KINDS:
                        if rx.search(text): out.append((kind, rel, text))
    return out


def allowed():
    out = []
    with open(ALLOWED, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line.strip() or line.startswith("#"): continue
            parts = line.split("\t", 2)
            if len(parts) == 3: out.append(tuple(parts))
    return out


def _minus(a, b):
    """what is in list a beyond what list b holds, counting repeats"""
    left = list(b); out = []
    for x in a:
        if x in left: left.remove(x)
        else: out.append(x)
    return out


def counts(found):
    by = {}
    for kind, _, _ in found: by[kind] = by.get(kind, 0) + 1
    return by


def test_the_allowed_list_is_there_and_not_empty():
    assert os.path.isfile(ALLOWED), "windows_only_allowed.txt is missing: run this file with --write and read what it found"
    assert len(allowed()) > 10


def test_no_new_windows_only_call_in_the_engines():
    new = _minus(hits(), allowed())
    assert not new, "%d Windows-only line(s) in engines/ that are not on the allowed list:\n%s" % (
        len(new), "\n".join("  %s  %s: %s" % (k, f, t[:200]) for k, f, t in new[:40]))


def test_the_search_finds_what_risk_6_names():
    # the calls RISKS.md read by hand must be among the hits, or the search itself is broken
    found = hits()
    def has(kind, file, word): return any(k == kind and f == file and word in t for k, f, t in found)
    assert has("powershell", "takeeditor/make_edit.py", "run_fast") or has("powershell", "takeeditor/make_edit.py", "fast")
    assert has("LOCALAPPDATA", "takeeditor/make_edit.py", "TELEPROMPTER_DEPTH")
    assert has("LOCALAPPDATA", "takeeditor/qa_edit.py", "work")
    assert has("Scripts", "takeeditor/edit_take.py", "python.exe")
    assert any(k == "file" and f == "takeeditor/track_face.ps1" for k, f, _ in found)


def test_every_kind_is_searched_for():
    assert [k for k, _ in KINDS] == ["powershell", ".exe", "Scripts", "LOCALAPPDATA", "notepad", "startfile", "tasklist"]
    for kind, rx in KINDS:
        sample = {"powershell": 'subprocess.run(["powershell", "-File", x])', ".exe": 'os.path.join(d, "blender.exe")',
                  "Scripts": 'os.path.join(v, "Scripts", "python")', "LOCALAPPDATA": 'os.environ["LOCALAPPDATA"]',
                  "notepad": 'Popen(["notepad", f])', "startfile": "os.startfile(f)", "tasklist": 'run(["tasklist"])'}[kind]
        assert rx.search(sample), kind
    assert not KINDS[2][1].search("the script's words and the scripts folder")


def _main(argv):
    found = hits()
    if "--write" in argv:
        with open(ALLOWED, "w", encoding="utf-8", newline="\n") as f:
            f.write(HEADER)
            for row in found: f.write("\t".join(row) + "\n")
        print("wrote %d line(s) to %s" % (len(found), ALLOWED))
    if "--stale" in argv:
        for k, f_, t in _minus(allowed(), found): print("no longer there: %s  %s: %s" % (k, f_, t[:160]))
    by = counts(found)
    print("Windows-only hits in engines/: %d" % len(found))
    for kind in ["powershell", ".exe", "Scripts", "LOCALAPPDATA", "notepad", "startfile", "tasklist", "file"]:
        print("  %-13s %d" % (kind, by.get(kind, 0)))
    if "--count" in argv:
        files = {}
        for k, f_, _ in found:
            if k != "file": files[f_] = files.get(f_, 0) + 1
        for f_, n in sorted(files.items(), key=lambda x: -x[1]): print("  %4d  %s" % (n, f_))
    new = _minus(found, allowed()) if os.path.isfile(ALLOWED) else found
    print("not on the allowed list: %d" % len(new))
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
