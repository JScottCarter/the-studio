"""Every recorded transcript says how it was made, or is listed as legacy. SPDX-License-Identifier: GPL-3.0-or-later

RISKS.md risk 8 and CONTRACT_jobs.md section 10: the adapters read the engines' printed sentences, and the
transcripts are the only guard. A transcript is only a guard when it is known which command made it, from which
engine version, and with which exit code. So each `<case>.txt` under tests/transcripts/ has either

  - `<case>.meta.json` beside it: {"command": [...], "exit_code": n, "engine_commit": "...", "date": "YYYY-MM-DD",
    "streams": "...", "environment": {...}, "placeholders": {...}}, or
  - a line in transcripts_legacy.txt (beside this file): "legacy, no command line". Step 0's eight files are there.
    That list may only get shorter.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
TRANSCRIPTS = os.path.join(os.path.dirname(HERE), "transcripts")
LEGACY = os.path.join(HERE, "transcripts_legacy.txt")
LEGACY_AT_STEP_0 = 8


def _transcripts():
    out = []
    for folder, _, files in os.walk(TRANSCRIPTS):
        for f in sorted(files):
            if f.endswith(".txt") and not f.endswith(".expected.txt"):
                out.append(os.path.relpath(os.path.join(folder, f), TRANSCRIPTS).replace("\\", "/"))
    return sorted(out)


def _legacy():
    with open(LEGACY, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")]


def _meta_path(rel):
    return os.path.join(TRANSCRIPTS, *rel[:-4].split("/")) + ".meta.json"


def _exit_of(rel):
    with open(os.path.join(TRANSCRIPTS, *rel.split("/")), encoding="utf-8") as f:
        last = [l for l in f.read().split("\n") if l][-1]
    m = re.fullmatch(r"EXIT (-?\d+)", last)
    assert m, "%s does not end with 'EXIT <n>'" % rel
    return int(m.group(1))


def test_every_transcript_has_a_meta_file_or_is_listed_as_legacy():
    legacy = _legacy()
    bare = [t for t in _transcripts() if not os.path.isfile(_meta_path(t)) and t not in legacy]
    assert not bare, "no .meta.json beside it and not in transcripts_legacy.txt: %s" % bare


def test_the_legacy_list_names_only_files_that_are_there_and_never_grows():
    legacy, there = _legacy(), _transcripts()
    assert not [t for t in legacy if t not in there], "transcripts_legacy.txt names a file that is gone"
    assert len(legacy) == len(set(legacy)) and len(legacy) <= LEGACY_AT_STEP_0, "a new transcript needs a .meta.json, not a line in the legacy list"
    both = [t for t in legacy if os.path.isfile(_meta_path(t))]
    assert not both, "has a .meta.json now, so take it off the legacy list: %s" % both


def test_every_meta_file_says_command_exit_code_commit_and_date():
    for rel in _transcripts():
        path = _meta_path(rel)
        if not os.path.isfile(path): continue
        with open(path, encoding="utf-8") as f: meta = json.load(f)
        cmd = meta.get("command")
        assert isinstance(cmd, list) and len(cmd) >= 2 and all(isinstance(c, str) for c in cmd), rel
        assert isinstance(meta.get("exit_code"), int) and meta["exit_code"] == _exit_of(rel), rel
        assert re.fullmatch(r"[0-9a-f]{7,40}", meta.get("engine_commit") or ""), rel
        assert re.fullmatch(r"\d{4}-\d\d-\d\d", meta.get("date") or ""), rel
        assert meta.get("streams"), rel
        assert meta.get("kind") == rel.split("/")[0], rel
        text = json.dumps(meta)
        assert not re.search(r"(?i)[A-Z]:[\\/]+Users[\\/]", text) and not re.search(r"(?i)/(Users|home)/[a-z]", text), "%s holds a person's folder" % path


def test_every_meta_file_belongs_to_a_transcript():
    for folder, _, files in os.walk(TRANSCRIPTS):
        for f in files:
            if f.endswith(".meta.json"):
                assert os.path.isfile(os.path.join(folder, f[:-len(".meta.json")] + ".txt")), f
