"""Version numbers, in one place. SPDX-License-Identifier: GPL-3.0-or-later"""

APP_NAME = "The Studio"          # shown to the person (the window title)
FOLDER_NAME = "Studio"           # the name of our folders on disk (CONTRACT_settings_providers.md section 1)
__version__ = "1.0.0"            # "app_version" in project.json. Keep in step with pyproject.toml

LICENSE = "GPL-3.0-or-later"

PROTOCOL = 1                     # the job protocol (CONTRACT_jobs.md): "HELLO 1 <job id>", job.json "protocol"
PROJECT_SCHEMA = 1               # project.json "schema" (CONTRACT_project.md section 3)
SETTINGS_SCHEMA = 1              # settings.json "schema" (CONTRACT_settings_providers.md section 2)
CONTRACTS = 1                    # docs/contracts, frozen. Changes are in docs/contracts/AMENDMENTS.md
AMENDMENTS = 1                   # the newest amendment the code follows

ENGINES_COMMIT = "e7a4e03"       # the Take Editor commit in engines/takeeditor (see its HASHES.txt)
BLENDER_SERIES = "5.2"           # ARCHITECTURE.md: Blender must be 5.2.x


def version_tuple(text=None):
    """'0.1.0' -> (0, 1, 0). Only the digits a part starts with count: '3rc1' is 3."""
    out = []
    for part in (text or __version__).split("."):
        digits = ""
        for ch in part:
            if not ch.isdigit(): break
            digits += ch
        out.append(int(digits) if digits else 0)
    return tuple(out)


def schema_ok(found, ours):
    """The rule both contracts give: open the same or an older schema, refuse a newer one."""
    return isinstance(found, int) and not isinstance(found, bool) and 1 <= found <= ours
