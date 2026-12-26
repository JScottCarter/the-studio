"""Run all Studio tests, or select file/function names with optional words and -v.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
from pathlib import Path
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parents[1]


def main(argv):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if os.name == "nt": os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))     # else each letter is a wide box
    args = ["-v" if "-v" in argv else "-q", "-rs", str(ROOT / "tests"), str(ROOT / "studio")]
    names = [word for word in argv if word != "-v"]
    if names:
        args.extend(["-k", " or ".join(names)])
    # Separate scratch folders let independent test runs coexist.
    scratch = ROOT / "tests" / "_tmp"
    scratch.mkdir(exist_ok=True)
    # pytest's own temporary folder is long ("pytest-of-<user>/pytest-0/<test name>"), and a project folder may
    # be at most 100 letters on Windows. A short one keeps the tests inside that limit on any machine.
    with tempfile.TemporaryDirectory(dir=scratch) as folder, tempfile.TemporaryDirectory(prefix="st_") as short:
        os.environ["STUDIO_TEST_TMP"] = folder
        return pytest.main(args + ["--basetemp", os.path.join(short, "t")])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
