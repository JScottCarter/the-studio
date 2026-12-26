"""How much of the picture a look would make black, from a few frames, before a whole video is drawn with it.
SPDX-License-Identifier: GPL-3.0-or-later

    python dark.py <list.json>

The list: [{"take", "look": {slider: value}, "frames": [[second in the file, x, y, w, h], ...], "tall", "matte", "gain", "sat",
"contrast"}]. x, y, w, h: the part of the picture that the edit shows, as shares of it; after them may come the face, [its
middle across, its middle down, its height], as shares too. Prints one JSON line: for each, a row for each frame, [the share
with the look, the share in the recording], and with a face how bright its middle is with the look, 0 to 1. The same rule as the check of the finished video
(qa_edit.py): stored light under 4%, in the picture as it is framed, with its darkened corners.
"""
import json
from pathlib import Path
import sys

import cv2 as cv
import numpy as np

if __package__: from . import parts, spec
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from studio.look import parts, spec
from studio.look.chain import Chain
from studio.look.frame import vignette

BLACK, WIDE = .04, 960                      # qa_edit.py's limit, and the width it looks at


def share(image):
    b, g, r = cv.split(image)
    return float((r * .2126 + g * .7152 + b * .0722 < BLACK * 255).mean())


def brightness(image, face, x, y, w, h):
    """the middle of the face, where qa_edit.py looks: from the brow to the mouth, half as wide as the head"""
    (fx, fy, fh), (rows, cols) = face, image.shape[:2]
    tall = fh / h * rows; top, left = (fy - y) / h * rows - tall / 2, (fx - x) / w * cols
    part = image[max(0, int(top + .30 * tall)):max(0, int(top + .75 * tall)), max(0, int(left - .18 * tall)):max(0, int(left + .18 * tall))]
    if not part.size: return None
    b, g, r = cv.split(part)
    return round(float(np.median(r * .2126 + g * .7152 + b * .0722)) / 255, 4)


def measure(take, look, frames, tall=False, matte=None, gain=None, sat=None, contrast=None):
    look = dict(spec.clean(look), **{"Noise Reduction": 0})
    shown = (WIDE * 9 // 16, WIDE) if tall else (WIDE, WIDE * 9 // 16)
    corners = vignette(*shown, look["Vignette"], look["Vignette Feather"]) if look["Vignette"] else None
    video, person = cv.VideoCapture(str(take)), parts.person(matte) if matte else None
    seen, chain, size = [], None, None
    try:
        for t, x, y, w, h, *face in frames:
            video.set(cv.CAP_PROP_POS_MSEC, max(0, t) * 1000)
            ok, image = video.read()
            if not ok: raise ValueError("no picture at %.1f s of %s" % (t, Path(take).name))
            image = cv.resize(image, (WIDE, max(16, round(WIDE * image.shape[0] / image.shape[1] / 2) * 2)), interpolation=cv.INTER_AREA)
            if size != image.shape:
                size = image.shape
                chain = Chain(look, size[1], size[0], gain=gain, blues=sat, contrast=contrast, person=person, live=True)
            chain.jump()
            try: out = chain(1, image)
            except parts.PersonLost:
                person = chain.person = None
                out = chain(1, image)
            rows, cols = (slice(int(at * n), max(int(at * n) + 1, round((at + part) * n))) for at, part, n in ((y, h, size[0]), (x, w, size[1])))
            row = [cv.resize(picture[rows, cols], shown, interpolation=cv.INTER_AREA) for picture in (out, image)]
            if corners is not None: row[0] = np.rint(row[0] * corners[:, :, None]).astype(np.uint8)
            seen.append([round(share(picture), 4) for picture in row] + [brightness(row[0], f, x, y, w, h) for f in face])
    finally: video.release()
    return seen


if __name__ == "__main__":
    print(json.dumps([measure(**job) for job in json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))]))
