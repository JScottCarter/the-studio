"""The script that drives the Studio on StudioTest, tried on the stand-ins. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import pytest

ROOT = Path(__file__).resolve().parents[1]
# the stand-ins at full speed; otherwise their made-up download and video take most of a minute
FAST = """import sys
sys.path[:0] = sys.argv[1:3]
import drive
from studio.shell import services
real = services.default
made = []
services.default = lambda: made.append(real(speed=0)) or made[0]
%s
code = drive.main(sys.argv[3:])
kept = made[0].settings.get
print("kept", [kept("folders.projects") or "", kept("app.theme")])
sys.exit(code)"""
# what goes wrong in the Studio -> (the code that does it, what the report must say)
FAULTS = {
    "bad video": ("from studio.core.fakes import fake_runner as f; build = f._BUILDERS['make_video']\n"
                  "f._BUILDERS['make_video'] = lambda p, w: [(t, x.replace('\"PASS\",\"fails\":0', '\"FAIL\",\"fails\":2'))"
                  " for t, x in build(p, w)]", "found 2 things to fix"),
    "broken page": ("from studio.rooms.publish import PublishRoom\n"
                    "def refresh(self): raise ValueError('broken page')\n"
                    "PublishRoom.refresh = refresh", "broken page"),
    "unreadable": ("from studio.shell import theme; theme._QSS = theme._QSS.replace('QMainWindow, QDialog,', 'QMainWindow,')",
                   "cannot be read in the dark look"),
    "folder taken": ("from studio.core import paths; paths.in_the_program = lambda *a: False", "waited too long for the refusal"),
    "disk full": ("def save(self): raise OSError('disk full')\ndrive.Drive.save = save", "disk full"),
}


def _drive(folder, app, out, *more, fault=""):
    home = folder / ("h_" + out); home.mkdir()
    env = dict(os.environ, STUDIO_HOME=str(home), QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-c", FAST % fault, str(ROOT / "tests" / "studiotest"), str(app), "--app", str(app), "--out",
                           str(folder / out), "--preview", *more], env=env, capture_output=True, text=True, errors="replace", timeout=60)
    report = folder / out / "report.json"
    return done, json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}


@pytest.fixture
def folder():
    """A short one: pytest's leaves no room for a project within the 100 letters the Studio allows on Windows."""
    with tempfile.TemporaryDirectory(prefix="st_", ignore_cleanup_errors=True) as short: yield Path(short)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    app = tmp_path_factory.mktemp("unzipped") / "app"
    shutil.copytree(ROOT / "studio", app / "studio", ignore=shutil.ignore_patterns("__pycache__", "tests"))
    if (ROOT / "engines").is_dir(): shutil.copytree(ROOT / "engines", app / "engines", ignore=shutil.ignore_patterns("__pycache__"))
    (app / "Studio.pyw").touch()                              # what marks an unzipped Studio
    return app


def test_the_studio_can_be_driven_without_a_mouse(folder, app):
    clip = folder / "clip.mp4"; clip.write_bytes(b"0" * 2000)
    done, report = _drive(folder, app, "all", "--parts", "--refuse", str(app), "--clip", str(clip), "--size", "1100x700", "--recorded")
    assert done.returncode == 0 and report["ok"], (report.get("problem"), done.stdout + done.stderr)
    steps = {s["step"]: s for s in report["steps"]}
    assert "Choose another folder." in steps["refused, dark look"]["words"] and "refused, light look" in steps
    video = next(s["video"] for s in report["steps"] if "video" in s)
    assert list(video) == ["16x9"] and "The check passed" in video["16x9"]["check"]
    assert len(report["pages"]) == 9
    assert all((folder / "all" / s["picture"]).stat().st_size > 1000 for s in report["steps"])

    done, report = _drive(folder, app, "none", "--clip", str(clip))
    assert done.returncode == 1 and not report["ok"] and "--parts" in report["problem"]


def test_a_fault_in_the_studio_fails_the_run_and_leaves_the_settings_alone(folder, app):
    clip = folder / "clip.mp4"; clip.write_bytes(b"0" * 2000)

    def run(name):
        return _drive(folder, app, str(list(FAULTS).index(name)), "--parts", "--refuse", str(app), "--clip", str(clip), fault=FAULTS[name][0])
    with ThreadPoolExecutor(3) as pool: results = dict(zip(FAULTS, pool.map(run, FAULTS)))
    for name, (done, report) in results.items():
        assert done.returncode == 1 and FAULTS[name][1] in done.stdout and not report.get("ok"), (name, done.stdout + done.stderr)
        assert "kept ['', 'dark']" in done.stdout, (name, done.stdout)
