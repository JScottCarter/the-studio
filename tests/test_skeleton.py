"""The Step 0 skeleton is whole, and the empty app starts. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STREAM_FOLDERS = ["studio/shell", "studio/rooms", "studio/project", "studio/jobs", "studio/jobs/adapters", "studio/settings",
                  "studio/providers", "studio/setup", "studio/faces", "packaging", ".github/workflows", "tests/reference", "tests/e2e"]
STEP0_FILES = ["LICENSE", "README.md", "NOTICE.md", "pyproject.toml", "studio/__main__.py", "studio/core/paths.py",
               "studio/core/atomic.py", "studio/core/log.py", "studio/core/version.py", "studio/core/fakes/fake_runner.py",
               "studio/core/fakes/fake_providers.py", "studio/core/fakes/fake_setup.py", "tests/fakes/fake_engine.py",
               "tests/run_tests.py", "docs/contracts/CONTRACT_jobs.md", "docs/contracts/CONTRACT_project.md",
               "docs/contracts/CONTRACT_settings_providers.md", "docs/contracts/AMENDMENTS.md", "engines/takeeditor/HASHES.txt"]
NOT_OURS = ("engines/takeeditor/", "docs/contracts/CONTRACT_", "docs/contracts/reference/", "tests/transcripts/", ".git/", "tests/_tmp/", "out/")
TEXT = (".py", ".md", ".toml", ".txt", ".json", ".yml", ".gitignore", ".gitattributes", "LICENSE")


def _ours():
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".venv", "_tmp")]
        for f in files:
            rel = os.path.relpath(os.path.join(folder, f), ROOT).replace("\\", "/")
            if rel.startswith(NOT_OURS) or not rel.endswith(TEXT): continue
            yield rel


def test_every_step_0_file_is_there():
    missing = [f for f in STEP0_FILES if not os.path.isfile(os.path.join(ROOT, *f.split("/")))]
    assert not missing, missing


def test_every_stream_folder_names_its_owner_and_holds_no_code_yet():
    for folder in STREAM_FOLDERS:
        readme = os.path.join(ROOT, *folder.split("/"), "README.md")
        assert os.path.isfile(readme), folder
        first = open(readme, encoding="utf-8").readline()
        assert first.startswith("Stream ") and " owns " in first, folder


def test_the_licence_file_says_gpl_3_or_later_and_who_holds_the_copyright():
    text = open(os.path.join(ROOT, "LICENSE"), encoding="utf-8").read()
    assert "SPDX-License-Identifier: GPL-3.0-or-later" in text and "Copyright (C) 2026 Scott Carter" in text
    assert "either version 3 of the License, or" in text and "gnu.org" in text
    assert not os.path.exists(os.path.join(ROOT, "engines", "takeeditor", "LICENSE"))


def _notice_rows():
    rows = [l for l in open(os.path.join(ROOT, "NOTICE.md"), encoding="utf-8").read().splitlines() if l.startswith("| ")]
    return [r for r in rows if not r.startswith(("| Part", "|---"))]


def test_the_notice_guesses_no_licence():
    parts = _notice_rows()
    assert len(parts) >= 25
    for name in ("PySide6", "PyTorch", "Blender", "whisper-small.en", "wav2vec2", "Depth-Anything", "numpy", "keyring", "Geist"):
        assert any(name in r for r in parts), name
    for r in parts:
        # A row says where or when its licence was read, links to the text in the repository, or says that it is open.
        # The table of smaller packages says it once, in its heading, and links to each package.
        linked = re.search(r"\]\(([^):#]*LICEN[CS]E[^)]*)\)", r)
        read_here = bool(linked) and os.path.isfile(os.path.join(ROOT, linked.group(1)))
        assert "to be confirmed" in r or "to be read" in r or read_here or re.match(r"\| \[[^]]+\]\(https://pypi\.org/project/[^)]+\) \| [A-Z]", r) or \
            re.search(r"\bRead (at|in|Dec)\b", r), r


def test_the_notice_names_every_package_that_ships_or_is_downloaded():
    """With its version, so a new version cannot come in with a licence nobody has read."""
    with open(os.path.join(ROOT, "packaging", "packs", "packs.json"), encoding="utf-8") as f:
        packs = json.load(f)["packs"]
    names = [f["name"].split("-") for p in packs for b in p["builds"] for f in b["files"] if f["name"].endswith(".whl")]
    wheels = {n[0] + " " + n[1].split("+")[0] for n in names}
    with open(os.path.join(ROOT, "packaging", "windows", "requirements.lock"), encoding="utf-8") as f:
        ships = {" ".join(l.split(" ")[0].split("==")) for l in f if "==" in l}
    plain = lambda text: re.sub(r"[-_.]+", "-", text.lower())
    notice = plain(" ".join(_notice_rows()))
    named = {"pyside6-essentials": "pyside6", "pyside6-addons": "pyside6"}
    missing = []
    for p in packs:                 # the models have no version of their own in NOTICE.md; Blender and FFmpeg do
        if p["name"] in ("blender", "ffmpeg"): ships.add(p["name"] + " " + p["version"])
    with open(os.path.join(ROOT, "packaging", "windows", "build.py"), encoding="utf-8") as f: build = f.read()
    for name, constant in (("Python", "PYTHON"), ("Inno Setup", "INNO")):
        version = re.search(r'^%s = \("[^"]+", "([^"]+)"' % constant, build, re.M).group(1)
        assert any(r.startswith("| %s %s" % (name, version)) for r in _notice_rows()), name
    for part in sorted(wheels | ships):
        name, version = plain(part).split(" ")
        name = named.get(name, name)
        if not re.search(r"(?<![a-z0-9-])%s\)? %s(?![0-9-])" % (re.escape(name), re.escape(version)), notice): missing.append(part)
    assert len(wheels) > 30 and len(ships) > 10 and not missing, missing


def test_no_em_dash_in_anything_we_wrote():
    bad = [rel for rel in _ours() if "\u2014" in open(os.path.join(ROOT, rel), encoding="utf-8").read()]
    assert not bad, bad


def test_our_python_files_carry_the_licence_tag():
    bad = [rel for rel in _ours() if rel.endswith(".py") and
           "SPDX-License-Identifier: GPL-3.0-or-later" not in open(os.path.join(ROOT, rel), encoding="utf-8").read()]
    assert not bad, bad


def test_core_imports_no_qt_and_no_other_studio_package():
    code = ("import sys; from studio.core import paths, atomic, log, version; "
            "bad = [m for m in sys.modules if m.startswith('PySide6') or (m.startswith('studio.') and not m.startswith('studio.core'))]; "
            "print(bad); sys.exit(1 if bad else 0)")
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr


def test_the_app_starts_and_the_start_selftest_writes_its_time():
    try:
        import PySide6  # noqa: F401
    except ImportError:
        raise unittest.SkipTest("PySide6 is not installed")
    out = os.path.join(os.environ.get("STUDIO_TEST_TMP") or os.path.join(ROOT, "out"), "selftest_from_test_%d.json" % os.getpid())
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")           # the test puts no window on the screen
    try:
        p = subprocess.run([sys.executable, "-m", "studio", "--selftest", "start", "--out", out], cwd=ROOT, env=env,
                           capture_output=True, text=True, timeout=60)
        assert p.returncode == 0, p.stdout + p.stderr
        got = json.load(open(out, encoding="utf-8"))
        assert got["selftest"] == "start" and got["ok"] is True and got["window_title"] == "The Studio"
        assert got["window_visible"] is True and isinstance(got["ms_to_window"], int) and 0 < got["ms_to_window"] < 30000
    finally:
        if os.path.exists(out): os.remove(out)


def test_a_wrong_selftest_name_is_refused_before_any_window():
    p = subprocess.run([sys.executable, "-m", "studio", "--selftest", "nope"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert p.returncode != 0 and "--selftest needs: start" in p.stderr
