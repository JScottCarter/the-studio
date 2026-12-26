"""What was found out about a pair of cameras, kept on this computer. SPDX-License-Identifier: GPL-3.0-or-later"""
from datetime import date
import os

from studio.core import atomic, paths


def _file():
    return os.path.join(paths.data_dir(), "camera_pairs.json")


def _key(main, second, height):
    return f"{main}|{second}|{height}"


def get(main, second, height):
    """{"delay": {...}, "check": {...}} for this pair at this picture size, or {}."""
    data, _ = atomic.read_json_or_bak(_file(), {})
    found = data.get(_key(main, second, height)) if isinstance(data, dict) else None
    return found if isinstance(found, dict) else {}


def put(main, second, height, **found):
    data, _ = atomic.read_json_or_bak(_file(), {})
    data = data if isinstance(data, dict) else {}
    entry = data.setdefault(_key(main, second, height), {})
    for name, value in found.items():
        entry[name] = dict(value, when=date.today().isoformat())
    os.makedirs(os.path.dirname(_file()), exist_ok=True)
    atomic.write_json(_file(), data)


def delay(main, second, height):
    """For a take: what an earlier test measured, marked as remembered."""
    found = get(main, second, height).get("delay")
    if not isinstance(found, dict) or not isinstance(found.get("after_main"), (int, float)):
        return None
    return dict(found, how="remembered")
