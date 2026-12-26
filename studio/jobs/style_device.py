"""Can this computer's graphics draw a picture style? SPDX-License-Identifier: GPL-3.0-or-later

Blender draws styles on the graphics card unless it is told not to, and stops at once when the card has no working
driver. So one small picture is drawn first, with the editor's own look. When that fails, the styles are drawn by the
processor: the same picture, slower. The answer is not kept on disk, because a driver can come or go.
"""
import os
from pathlib import Path
import struct
import tempfile
import zlib

NAME = "STUDIO_STYLE_DEVICE"                # read by grade_take.py (engines/PATCHES.md, patch 8)
SECONDS = 180                               # the first start of Blender can be slow
NOTE = ("This computer's graphics could not draw the picture style, so the processor draws it. "
        "It looks the same but takes much longer.")
WIDTH, HEIGHT = 320, 180
LEAST_BYTES = 6000                          # a blank picture of this size is far smaller as a JPEG


def _test_picture(path):
    """Coloured squares, as a PNG, with nothing but the standard library."""
    rows = b"".join(b"\0" + b"".join(bytes(((x // 8 * 37 + y // 8 * 91) % 200 + 30, (x // 8 * 71 + y // 8 * 23) % 200 + 30,
                                            (x // 8 * 13 + y // 8 * 57) % 200 + 30)) for x in range(WIDTH)) for y in range(HEIGHT))
    def chunk(kind, data): return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def graphics_work(tools, run):
    """run(argv, folder) -> the exit code. None when there is no Blender to ask."""
    blender, engines = tools.get("blender"), tools.get("engines")
    if not blender or not engines or not os.path.isfile(blender):
        return None
    with tempfile.TemporaryDirectory(prefix="studio-graphics-", ignore_cleanup_errors=True) as folder:
        picture = Path(folder) / "test.png"
        _test_picture(picture)
        code = run([blender, "-b", "--factory-startup", "-P", str(Path(engines) / "grade_take.py"), "--", "--image", str(picture),
                    "--look", str(Path(engines) / "looks" / "cinematic_D.json"), "--out", folder, "--still", "0", "--no-render"], folder)
        drawn = list(Path(folder).glob("*_grade_0.jpg"))
        return code == 0 and bool(drawn) and drawn[0].stat().st_size >= LEAST_BYTES
