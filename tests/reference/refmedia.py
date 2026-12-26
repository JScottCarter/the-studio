"""Where the reference media is, and whether it is there. SPDX-License-Identifier: GPL-3.0-or-later

The big files (takes, golden videos) are not in the repository. MANIFEST.json beside this file lists them. They
live in one folder, found in this order:
    1. the variable STUDIO_REFERENCE_MEDIA
    2. `reference_media` beside the repository folder (on the owner's PC: Studio\\reference_media)
A test that needs a file calls need(); when the file is not there the test is SKIPPED with a sentence that says
which file and where it was looked for, so the suite still passes on a build machine with no media.
"""
import hashlib
import json
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MANIFEST = os.path.join(HERE, "MANIFEST.json")


def manifest():
    with open(MANIFEST, encoding="utf-8") as f: return json.load(f)


def media_root():
    return os.path.abspath(os.environ.get("STUDIO_REFERENCE_MEDIA") or os.path.join(os.path.dirname(ROOT), "reference_media"))


def path(relative):
    return os.path.join(media_root(), *relative.replace("\\", "/").split("/"))


def need(relative):
    """-> the full path, or the test is skipped"""
    p = path(relative)
    if not os.path.exists(p):
        raise unittest.SkipTest("reference media not here: %s (looked in %s; set STUDIO_REFERENCE_MEDIA to the folder that holds it)" % (relative, media_root()))
    return p


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""): h.update(block)
    return h.hexdigest()
