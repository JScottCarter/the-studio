"""Files a podcast takes in: copied into the project, never moved. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import re

from PySide6.QtGui import QImageReader

from studio.core import atomic, paths
from studio.project.store import MAX_STEM

from .take_files import space_ok


def copy_in(source, folder):
    """Copy a file into a folder of the project under a short, free name. The same file is not copied twice."""
    if os.path.normcase(os.path.dirname(os.path.abspath(source))) == os.path.normcase(os.path.abspath(folder)): return os.path.basename(source)
    if not os.path.isfile(source): raise ValueError("That file is not there: %s" % source)
    paths.ensure(folder)
    if not space_ok(folder, os.path.getsize(source)): raise ValueError("There is not enough free space to copy %s." % os.path.basename(source))
    base, ext = os.path.splitext(os.path.basename(source))
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", base)               # a Mac allows names that Windows does not
    base = base[:MAX_STEM - 3].rstrip(" .") or "sound"
    if base.upper().endswith("_BAD"): base = base[:-4].rstrip(" .") or "sound"          # here that ending means "a rejected take"
    name, n = base + ext, 1
    while os.path.exists(os.path.join(folder, name)):
        there = os.path.join(folder, name)
        if os.path.getsize(there) == os.path.getsize(source) and _alike(there, source): return name
        n += 1; name = "%s_%d%s" % (base, n, ext)
    target = os.path.join(folder, name)
    try: atomic.copy_file(source, target)
    except OSError:
        atomic.clean_leftovers(target)
        raise
    return name


def _alike(a, b):
    with open(a, "rb") as x, open(b, "rb") as y:
        while block := x.read(1 << 20):
            if block != y.read(1 << 20): return False
    return True


def cover_problem(path):
    """What may be wrong with a cover picture, in words. It is only said: the picture is used all the same."""
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    size, kind = reader.size(), bytes(reader.format().data()).decode("ascii", "replace")
    if not size.isValid(): return "This picture could not be read. Choose a JPG or PNG picture."
    wrong = []
    if size.width() != size.height(): wrong.append("it is not square (%d x %d)" % (size.width(), size.height()))
    if min(size.width(), size.height()) < 1400: wrong.append("it is smaller than 1400 x 1400")
    if kind not in ("jpeg", "png"): wrong.append("it is not a JPG or PNG inside")
    elif kind == "png" and reader.read().hasAlphaChannel(): wrong.append("it has transparent parts")
    return "This picture may be refused: " + ", and ".join(wrong) + "." if wrong else ""
