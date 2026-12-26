"""Exercise the local launcher before it reaches the editing tools.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
from pathlib import Path
import subprocess
import sys


def test_local_editor_lock(tmp_path):
    # A separate process keeps the GUI application isolated from Qt core tests.
    script = """
from unittest.mock import patch
from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QMessageBox
from studio import __main__ as entry
from studio.core import paths
from pathlib import Path

path = Path(paths.data_dir()) / "editor.lock"
path.parent.mkdir(parents=True, exist_ok=True)
other = QLockFile(str(path))
assert other.tryLock(0)
with patch.object(QMessageBox, "warning") as warning:
    assert entry.main(["--local-edit", "unused", "unused"]) == 2
    assert "other Studio window" in warning.call_args.args[2]
other.unlock()
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=20,
                   cwd=Path(__file__).resolve().parents[1],
                   env=dict(os.environ, STUDIO_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen"))
