"""Read take settings without loading OpenCV in the job host.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
from pathlib import Path

VERSION = 1


def profile_path(take):
    take = Path(take)
    return take.with_name(take.name + ".studio.json")


def signature(take):
    stat = Path(take).stat()
    return [stat.st_size, stat.st_mtime_ns]


def profile(take):
    path = profile_path(take)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if (not isinstance(data, dict) or data.get("version") != VERSION
                or data.get("source") != signature(take)
                or not isinstance(data.get("dramatic"), dict)
                or not isinstance(data.get("track"), list) or not data["track"]
                or not isinstance(data.get("sha256"), str)):
            return None
    except (OSError, ValueError):
        return None
    return data
