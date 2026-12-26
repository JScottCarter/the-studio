"""What a sound check chose, kept for each microphone and beside each take. SPDX-License-Identifier: GPL-3.0-or-later

    settings = {mic, mic_id, mode ("raw" | "default"), level, taste, saved, profile, measured, advice,
                blend: null | {mic, mic_id, mode, profile, info}}

One file for each microphone, in the Studio's data folder: it belongs to this computer, not to a video. A take keeps its own
copy, `<take stem>.voice.json`, so a later sound check never changes how an older take sounds. No Qt here: jobs read it too.
"""
import hashlib
from pathlib import Path
import re

from studio.core import atomic, paths
from studio.project.scan import iso


def _folder():
    return Path(paths.data_dir()) / "voice"


def _file(mic_id):
    return _folder() / (hashlib.sha256(mic_id.encode("utf-8")).hexdigest()[:24] + ".json")       # Windows' ids hold { and .


def last_folder():
    """Where the last sound check is. Whoever records one makes the folder."""
    return Path(paths.data_dir()) / "sound_check" / "last"


def _usable(got):
    """A half-written or hand-changed file counts as no settings. It never stops a recording or a video."""
    if not (isinstance(got, dict) and isinstance(got.get("profile"), dict) and got.get("mode") in ("raw", "default")):
        return None
    second = got.get("blend")
    if not (isinstance(second, dict) and isinstance(second.get("profile"), dict) and isinstance(second.get("mic_id"), str)):
        got["blend"] = None
    return got


def load(mic_id):
    if not mic_id:
        return None
    got = _usable(atomic.read_json_or_bak(_file(mic_id))[0])
    return got if got and got.get("mic_id") == mic_id else None


def newest(mic_ids):
    """The one of these microphones whose settings were saved last, or None."""
    found = []
    for mic_id in mic_ids:
        try: got = load(mic_id)
        except (OSError, ValueError): got = None
        if got: found.append((str(got.get("saved") or ""), mic_id))
    return max(found)[1] if found else None


def save(mic_id, settings):
    settings = dict(settings, mic_id=mic_id)
    settings["saved"] = settings.get("saved") or iso()
    if not _usable(dict(settings)):
        raise ValueError("These settings are not complete.")
    paths.ensure(str(_folder()))
    atomic.write_json(_file(mic_id), settings)


def beside(take):
    """The take's `.voice.json`, or None. A take marked as bad (`_BAD`) finds the one from before its new name."""
    take = Path(take)
    for stem in (take.stem, re.sub(r"_BAD$", "", take.stem, flags=re.I)):
        file = take.with_name(stem + ".voice.json")
        if file.is_file():
            return file
    return None


def for_take(take_path):
    file = beside(take_path)
    try:
        return _usable(atomic.read_json(file)) if file else None
    except (OSError, ValueError):
        return None
