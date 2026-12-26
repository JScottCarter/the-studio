"""Local, feathered changes to a face's skin and eyes. Never moves features. SPDX-License-Identifier: GPL-3.0-or-later

What studio/jobs/portrait.py does for older versions, but every limit follows the face's own brightness: a fixed one took
all light skin for shine, and never found any on dark skin.
"""
import cv2 as cv
import numpy as np

from ..jobs.portrait import box

USUAL = 120.0                               # the skin brightness portrait.py's numbers were chosen for


class Face:
    """Call it with a frame's number (from 1) and the picture, which is changed in place. track: face.json's rows.
    beauty: 0 to 100. glamour: a soft glow. fill: light from the front, below the forehead.
    gain: r, g, b on linear light that the colors get afterward (the second camera): what is skin is judged with it."""

    def __init__(self, track, fps, width, beauty=0, glamour=False, fill=False, gain=None):
        self.track, self.fps, self.width = track, fps, width
        self.beauty, self.glamour, self.fill = beauty, glamour, fill
        self.gain = None if gain is None else np.float32(gain[::-1]) ** (1 / 2.2)
        self.bright, self.last, self.shape = None, 0, None

    def _follow(self, k, now):
        """The skin's brightness, followed slowly: a limit that jumps would make the face flicker."""
        if self.bright is None or not 0 <= k - self.last <= self.fps: self.bright = now
        elif k != self.last: self.bright += (now - self.bright) * min(1, 2 / self.fps)
        self.last = k
        return self.bright

    def _shapes(self, w, h):
        """Where the face, the eyes and the filled part are in a box of this size."""
        if self.shape != (w, h):
            v, u = np.ogrid[:h, :w]
            u, v = u.astype(np.float32) / w - .5, v.astype(np.float32) / h
            self.feather = np.clip((1 - (u / .5) ** 2 - ((v - .46) / .46) ** 2) * 3, 0, 1)
            self.eyes = np.clip(1 - ((np.abs(u) - .19) / .18) ** 2 - ((v - .38) / .115) ** 2, 0, 1)
            self.region = np.clip((v - .18) / .14, 0, 1) * np.clip((.90 - v) / .16, 0, 1)
            self.shape = w, h

    def __call__(self, k, image):
        if not (self.beauty or self.glamour or self.fill): return
        rect = box(self.track, k, self.fps, self.width)
        if not rect: return
        x, y, w, h = rect
        # a face half outside the picture is measured inside it only
        x0, y0, x1, y1 = max(0, x), max(0, y), min(image.shape[1], x + w), min(image.shape[0], y + h)
        if min(w, h) < 12 or x1 - x0 < 12 or y1 - y0 < 12: return
        self._shapes(w, h)
        part = slice(y0 - y, y1 - y), slice(x0 - x, x1 - x)
        feather, eyes = self.feather[part], self.eyes[part]
        roi = image[y0:y1, x0:x1]
        lum, cr, cb = cv.split(cv.cvtColor(roi, cv.COLOR_BGR2YCrCb).astype(np.float32))
        middle = lum[feather > .9]
        if not middle.size: return
        level = self._follow(k, float(np.median(middle))) / USUAL
        level = min(1.45, max(.25, level))
        # dark skin has less color in the file: how far it is from grey counts against its brightness
        strength = min(1.0, max(.45, level))
        if self.gain is not None:
            lit, cr, cb = cv.split(cv.cvtColor(np.clip(roi * self.gain, 0, 255).astype(np.uint8), cv.COLOR_BGR2YCrCb).astype(np.float32))
            strength = min(1.0, max(.45, level * float(np.median(lit[feather > .9])) / max(1., float(np.median(middle)))))
        skin = np.clip((cr - 128 + 2 * strength) / (10 * strength), 0, 1) * np.clip((128 + 10 * strength - cb) / (13 * strength), 0, 1)
        skin = cv.GaussianBlur(skin, (0, 0), 2)
        change = np.zeros_like(lum)
        if self.beauty:
            detail = lum - cv.GaussianBlur(lum, (0, 0), max(1., w / 125))
            # only faint texture is smoothed: glasses, lips and strong edges stay
            faint = 16 * max(.5, min(1, level))
            smooth = -detail * np.clip(1 - np.abs(detail) / faint, 0, 1) * (1 - eyes)
            shine = np.maximum(0, lum - min(210, 155 * level)) * .32
            change += ((smooth * .85 - shine) * skin + eyes * np.clip(detail, -10, 10) * .35) * (self.beauty / 100)
        if self.fill:
            # fades at deep blacks (glasses, pupils) and at bright skin, so the main light keeps its shape
            ramp = np.clip((lum / level - 10) / 55, 0, 1) * np.clip((165 - lum / level) / 65, 0, 1)
            change += 19 * min(1, level) * ramp * self.region[part[0]] * (.7 + .3 * skin)
        if self.glamour:
            glow = cv.GaussianBlur(np.maximum(lum - 125 * level, 0), (0, 0), max(2., w / 26))
            change += .12 * glow * (1 - lum / 255)
        change = np.rint(change * feather).astype(np.int16)
        cv.add(roi, cv.merge([change] * 3), roi, dtype=cv.CV_8U)
