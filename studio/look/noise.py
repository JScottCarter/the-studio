"""Camera noise taken out over time. SPDX-License-Identifier: GPL-3.0-or-later

Every pixel is the average of its own last frames, for as long as nothing moves there. Only earlier frames are used, so the
live view and the finished video get the same picture. Where something moves the average starts again: no trails.
"""
import cv2 as cv
import numpy as np

from .frame import _strips

BLOCK = 4                                   # movement is looked for in a picture this many times smaller
MOST = 24                                   # frames in the longest average, at strength 100
ONE = 64                                    # the average is kept in 64ths of a level: 8 bits alone would drift
ROWS = 16                                   # worked on at a time, so it stays in the processor's own memory


def _largest(image):
    a, b, c = cv.split(image)
    return cv.max(cv.max(a, b), c)


class Noise:
    """Call it with every frame in order; `reset` before a jump. strength: 0 to 100, the slider; it may be changed at any
    time without starting over."""

    def __init__(self, strength, width, height):
        self.strength = strength
        self.size = width, height
        self.small = max(1, width // BLOCK), max(1, height // BLOCK)
        self.reset()

    def reset(self):
        self.mean = None

    def _moved(self, image, now):
        """0 (still) to 1 (something moved) for each block, against the average so far."""
        change = cv.resize(cv.absdiff(image, self.shown), self.small, interpolation=cv.INTER_AREA)
        change = cv.blur(_largest(change).astype(np.float32), (3, 3))
        # a slow or faint change is smaller than the noise, but all of it goes one way
        drift = _largest(cv.absdiff(cv.blur(cv.subtract(now, self.before, dtype=cv.CV_32F), (9, 9)), 0.0))
        way = max(.35, float(np.median(drift[::4, ::4])))
        self.floor = max(.6, float(np.median(change[::4, ::4])))
        # what is usual at this brightness: cameras are noisier in some tones than in others
        grey = cv.cvtColor(now, cv.COLOR_BGR2GRAY)
        kind, some = grey[::3, ::3] >> 5, change[::3, ::3]
        usual = np.full(8, self.floor)
        for i in range(8):
            these = some[kind == i]
            if these.size > 300: usual[i] = np.clip(np.median(these), max(.5, self.floor * .6), self.floor * 1.7)
        usual = np.interp(np.arange(256), np.arange(8) * 32 + 16, usual).astype(np.float32)
        moved = cv.max((cv.divide(change, cv.LUT(grey, usual)) - 1.9) / 1.2, (drift / way - 2.6) / 2.2)
        return cv.min(cv.dilate(cv.max(moved, 0.0), np.ones((5, 5), np.uint8)), 1.0)

    def __call__(self, image):
        if self.strength <= 0:
            self.reset()
            return image
        now = cv.resize(image, self.small, interpolation=cv.INTER_AREA)
        if self.mean is None:
            self.mean = image.astype(np.int16) * ONE
            self.age = np.ones(self.small[::-1], np.float32)
            self.shown, self.before = image, now
            return image
        longest = 1 + (MOST - 1) * min(1, self.strength / 100) ** .75
        self.age = np.minimum(self.age * (1 - self._moved(image, now)) + 1, longest)
        old = cv.resize(np.rint(ONE - ONE / self.age).astype(np.uint8), self.size, interpolation=cv.INTER_LINEAR)
        # never further from this frame than the noise is strong
        most = int(min(7.5, 1.2 + 1.8 * self.floor) * ONE)
        mean, out = self.mean, np.empty_like(image)

        def part(rows):
            for y in range(rows.start, rows.stop, ROWS):
                r = slice(y, min(y + ROWS, rows.stop))
                new = image[r].astype(np.int16)
                new <<= 6
                m = mean[r]
                back = np.subtract(m, new)
                np.minimum(back, most, out=back)
                np.maximum(back, -most, out=back)
                back *= cv.merge([old[r]] * 3)
                back += ONE // 2
                back >>= 6
                np.add(new, back, out=m)
                cv.convertScaleAbs(m, out[r], 1 / ONE)
        _strips(image.shape[0], part)
        self.shown, self.before = out, cv.resize(out, self.small, interpolation=cv.INTER_AREA)
        return out
