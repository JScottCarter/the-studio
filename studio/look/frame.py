"""The look put on one picture. SPDX-License-Identifier: GPL-3.0-or-later

`Look.apply` is called for every frame of the live view and of the finished video. Sizes that are in pixels are for a
picture 1920 wide and follow the width, so a small live view shows what the large video will be.
"""
from concurrent.futures import ThreadPoolExecutor
import os

import cv2 as cv
import numpy as np

from . import spec

FULL = 1920                                 # the width the sliders' pixel sizes are meant for
_pool = ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 4)), thread_name_prefix="look")
_LINEAR = spec.to_linear(np.arange(256) / 255).astype(np.float32)
_ROWS = 16                                  # worked on at a time, so it stays in the processor's own memory

ROUGH, FINE = 480, 640                      # widths at which the background is softened: much, a little
LEAST, COARSE = 3, 9                        # radii at 1920 wide: the softest step made, and where the rough width is enough


def _strips(height, work):
    n = _pool._max_workers
    list(_pool.map(lambda i: work(slice(height * i // n, height * (i + 1) // n)), range(n)))


def _spread(table, steps):
    """The table with `steps` steps along each colour, straight lines in between, as BGRA bytes in one row."""
    at = np.linspace(0, table.shape[0] - 1, steps)
    i = np.minimum(at.astype(int), table.shape[0] - 2)
    f = (at - i).astype(np.float32)
    t = table.astype(np.float32) * 255
    for axis in (1, 2):
        w = f.reshape([steps if k == axis else 1 for k in range(4)])
        t = np.take(t, i, axis) * (1 - w) + np.take(t, i + 1, axis) * w
    flat = np.zeros((steps, steps, steps, 4), np.uint8)

    def part(blues):
        for k in range(blues.start, blues.stop):
            cv.cvtColor(cv.addWeighted(t[i[k]], 1 - f[k], t[i[k] + 1], f[k], 0, dtype=cv.CV_8U), cv.COLOR_RGB2BGRA, flat[k])
    _strips(steps, part)
    return flat.view(np.uint32).ravel()


class Colours:
    """A colour table put on 8-bit pictures. `fine` looks every one of the 16.7 million colours up directly: it takes a
    moment to prepare, then it is the fastest way there is. Without it a change of a slider is ready at once."""

    def __init__(self, table, fine):
        if fine:
            self.flat = _spread(table, 256)
        else:
            from PIL import ImageFilter
            self.flat = None
            self.filter = ImageFilter.Color3DLUT(table.shape[0], table.reshape(-1, 3).ravel().tolist())

    def __call__(self, image):
        out = np.empty_like(image)
        if self.flat is None:
            from PIL import Image

            def part(rows):
                rgb = Image.fromarray(cv.cvtColor(image[rows], cv.COLOR_BGR2RGB)).filter(self.filter)
                cv.cvtColor(np.asarray(rgb), cv.COLOR_RGB2BGR, out[rows])
        else:
            def part(rows):
                for y in range(rows.start, rows.stop, _ROWS):
                    r = slice(y, min(y + _ROWS, rows.stop))
                    at = cv.cvtColor(image[r], cv.COLOR_BGR2RGBA).view(np.uint32)[:, :, 0]
                    at &= 0xffffff
                    got = np.take(self.flat, at, mode="clip")
                    cv.cvtColor(got.view(np.uint8).reshape(*got.shape, 4), cv.COLOR_BGRA2BGR, out[r])
        _strips(image.shape[0], part)
        return out


def _stored(light):
    """Linear light to the values pictures are stored in, 0 to 255, fast."""
    light = cv.max(light, 0.0)
    return cv.max(cv.pow(light, 1 / 2.4) * (1.055 * 255) - .055 * 255, cv.min(light * (12.92 * 255), .04045 * 255))


def _pairs(image, other, table):
    """table[other, image] for every value of two 8-bit pictures."""
    out, flat = np.empty_like(image), table.ravel()
    wide = other.ndim < image.ndim

    def part(rows):
        for y in range(rows.start, rows.stop, _ROWS):
            r = slice(y, min(y + _ROWS, rows.stop))
            at = (cv.merge([other[r]] * 3) if wide else other[r]).astype(np.uint16)
            at <<= 8
            at |= image[r]
            np.take(flat, at, out=out[r], mode="clip")
    _strips(image.shape[0], part)
    return out


def _apart(amount):
    """For `_pairs`: `amount` times the difference in light between a picture and its surroundings, added to it."""
    light = _LINEAR[None].astype(np.float64)
    return np.rint(np.clip(spec.to_display(light + amount * (light - light.T)), 0, 1) * 255).astype(np.uint8)


def disc(radius):
    """A round lens opening with a soft rim."""
    n = int(np.ceil(radius))
    y, x = np.mgrid[-n:n + 1, -n:n + 1]
    k = np.clip(radius + .5 - np.hypot(x, y), 0, 1).astype(np.float32)
    return k / k.sum()


def vignette(width, height, amount, feather):
    """What the corners' stored values are multiplied by. The same shape as edit_take.py's --vignette, which puts it on the
    finished video after the zooms. It cannot lighten: the picture it multiplies with ends at 1."""
    y, x = np.ogrid[:height, :width]
    r = np.sqrt(((x + .5) / width - .5) ** 2 + ((y + .5) / height - .5) ** 2, dtype=np.float32) / .55
    soft = (feather * 4 + 20) / 960
    edge = np.clip((r - (1 - soft)) / (2 * soft), 0, 1)
    return np.clip(1 + edge * edge * (3 - 2 * edge) * amount * .006, 0, 1)


class Look:
    def __init__(self, settings, width, height, gain=None, blues=None, fine=True, corners=True, contrast=None):
        s = self.settings = spec.clean(settings)
        self.size = width, height
        self.scale = width / FULL
        self.grain = None
        self.colours = Colours(spec.table(s, gain, blues, 65 if fine else spec.SIZE, contrast), fine)
        self.corners = None
        if corners and s["Vignette"]:
            dim = vignette(width, height, s["Vignette"], s["Vignette Feather"])
            least, most = float(dim.min()), max(float(dim.max()), float(dim.min()) + 1e-3)
            self.corners = np.rint((dim - least) * (255 / (most - least))).astype(np.uint8)
            self.dim = np.rint(np.clip(np.linspace(least, most, 256)[:, None] * np.arange(256)[None], 0, 255)).astype(np.uint8)
        self.clarity = _apart(s["Clarity"] * .006) if s["Clarity"] else None

    def _behind(self, image, person, depth):
        """What is behind the person, out of focus. person: 0 to 1, full size. depth: 0 far to 1 near, or None.

        Several pictures, each twice as soft as the next, are blended by how far out of focus a place is. They are made
        at fixed sizes whatever the picture's own, so a small live view and a large video agree."""
        s = self.settings
        w, h = self.size
        most = s["Background Blur"] * .25           # the lens opening's radius at full strength, in a 1920 wide picture
        sizes = [max(most, LEAST)]
        if depth is not None:
            while sizes[-1] / 2 >= LEAST: sizes.append(sizes[-1] / 2)
            amount = np.clip((s["Focus Depth"] * .01 - np.asarray(depth, np.float32)) / (s["Focus Falloff"] * .01), 0, 1) * most
        # the smaller sizes are made from one picture, half as wide as the video
        half = self._work(FULL // 2)
        if w > half[0]:
            small, who = (cv.resize(x, half, interpolation=cv.INTER_AREA) for x in (image, person))
        else: small, who = image, person
        out = size = None
        for i, radius in enumerate(sizes):
            wanted = self._work(ROUGH if radius >= COARSE else FINE)
            if wanted != size:
                size = wanted
                light, around = self._room_light(small, who, size)
                if out is not None: out = cv.resize(out, size, interpolation=cv.INTER_CUBIC)
                if depth is not None:
                    far = cv.resize(amount, size, interpolation=cv.INTER_LINEAR)
                    sure = cv.erode(far, np.ones((5, 5), np.uint8))     # the map's edges are not where the things' are
            layer = light
            if depth is not None:                   # what is sharp does not spread into what is not
                layer = cv.multiply(light, cv.merge([np.clip(sure * (1.5 / radius) - .1, .002, 1)] * 4))
            layer = cv.filter2D(layer, -1, disc(radius * size[0] / FULL), borderType=cv.BORDER_REPLICATE)
            *layer, weight = cv.split(cv.add(layer, around))
            weight = 1 / weight
            layer = cv.merge([cv.multiply(c, weight) for c in layer])
            if out is None: out = layer
            else:
                share = np.clip((far - radius) / (sizes[i - 1] - radius), 0, 1)
                out = cv.blendLinear(out, layer, share, 1 - share)
        # 64 steps to a level: the walls behind are smooth now, and whole levels would show as bands
        out = cv.pow(np.clip(out, 0, 1), 1 / 2.4)
        out = cv.resize((out * (1.055 * 255 * 64) - .055 * 255 * 64).astype(np.int16), (w, h), interpolation=cv.INTER_CUBIC)
        out = cv.convertScaleAbs(cv.max(cv.add(out, self._grain()), 0.0), alpha=1 / 64)
        if depth is None: blend = (1 - person) * min(1, most / LEAST)
        else:
            blend = cv.resize(np.clip(far / sizes[-1], 0, 1), (w, h), interpolation=cv.INTER_LINEAR)
            blend = cv.multiply(blend, 1 - person)
        return cv.blendLinear(out, image, blend, 1 - blend)

    def _room_light(self, image, person, size):
        """The background's own light, with how much of it is background as a fourth channel; and a little of the light
        from further away, for places with no background near them."""
        room = 1 - cv.resize(person, size, interpolation=cv.INTER_AREA)
        # A pixel that is even slightly the person's would make them glow into the room
        room = cv.erode(np.clip((room - .5) * 2.2, 0, 1), np.ones((3, 3) if size[0] < FINE else (5, 5), np.uint8))
        base = cv.LUT(cv.resize(image, size, interpolation=cv.INTER_AREA), _LINEAR)
        # A lamp is far brighter than white in the file: more weight for the whitest makes it a disc, as a lens does
        top = cv.transform(base, np.full((1, 3), 1 / 3, np.float32))
        room = room * (1 + 3 * cv.pow(top, 6)) + 1e-6
        light = cv.merge([cv.multiply(base, cv.merge([room] * 3)), room])
        around = cv.GaussianBlur(cv.resize(light, self._work(60), interpolation=cv.INTER_AREA), (0, 0), 2.5)
        return light, cv.resize(around / around[:, :, 3:] * .004, size, interpolation=cv.INTER_LINEAR)

    def _grain(self):
        """Less than a level of fixed noise, which hides the steps between two levels in smooth walls."""
        if self.grain is None:
            w, h = self.size
            one = np.random.default_rng(1).integers(-28, 29, (64, 64), np.int16)
            self.grain = cv.merge([np.tile(one, (h // 64 + 1, w // 64 + 1))[:h, :w]] * 3)
        return self.grain

    def _work(self, width):
        w, h = self.size
        return width, max(8, round(width * h / w))

    def apply(self, image, person=None, depth=None):
        """BGR, 8 bits. Without `person` nothing is blurred."""
        s = self.settings
        out = self.colours(image)
        if self.clarity is not None:
            light = cv.LUT(cv.resize(out, None, fx=.25, fy=.25, interpolation=cv.INTER_AREA), _LINEAR)
            around = _stored(cv.GaussianBlur(light, (0, 0), 10 * self.scale / 4 + .001))
            around = cv.resize(np.rint(around).astype(np.uint8), self.size, interpolation=cv.INTER_LINEAR)
            out = _pairs(out, around, self.clarity)
        if person is not None and s["Background Blur"] > 0:
            out = self._behind(out, person, depth)
        if s["Sharpening"]:
            amount = s["Sharpening"] * .01
            soft = cv.GaussianBlur(out, (0, 0), max(.3, s["Sharpen Radius"] * 2 / 3 * self.scale))
            out = cv.addWeighted(out, 1 + amount, soft, -amount, 0)
        if self.corners is not None:
            out = _pairs(out, self.corners, self.dim)
        return out
