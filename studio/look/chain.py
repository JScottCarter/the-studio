"""Everything a picture style does to a frame, in order. SPDX-License-Identifier: GPL-3.0-or-later

noise out, face (portrait.py), colors, clarity, blur behind the person, sharpening, corners.
The live view and the finished video both go through here. Frames come in order; `jump` before a leap in time.
"""
import cv2 as cv
import numpy as np

from . import spec
from .frame import Look
from .noise import Noise


class Chain:
    """person: matte.Person or None (no blur then). room: room.Room or None. face: a function (k, image) that changes
    the picture's face in place, or None. live: ready at once after a change of a slider."""

    def __init__(self, settings, width, height, *, gain=None, blues=None, person=None, room=None, face=None, live=False,
                 corners=False, contrast=None):
        self.size = width, height
        self.fixed = dict(gain=gain, blues=blues, fine=not live, corners=corners, contrast=contrast)
        self.person, self.room, self.face = person, room, face
        self.settings = None
        self.change(settings)

    def change(self, settings):
        """New slider values, from the next frame on."""
        settings = spec.clean(settings)
        if self.settings is None or settings["Noise Reduction"] != self.settings["Noise Reduction"]:
            self.noise = Noise(settings["Noise Reduction"], *self.size)
        self.look = Look(settings, *self.size, **self.fixed)
        self.settings = settings

    def jump(self):
        self.noise.reset()
        if self.person: self.person.reset()

    def see(self, k, image):
        """The steps that remember earlier frames. Returns what `draw` needs."""
        who = self.person(image) if self.person and self.settings["Background Blur"] > 0 else None
        if who is not None and hasattr(self.room, "look"): self.room.look(k, image, who)
        return self.noise(image), who

    def draw(self, k, seen):
        """The rest. May run while `see` is at a later frame."""
        image, who = seen
        if self.face:
            image = image.copy()
            self.face(k, image)
        depth = None
        if who is not None:
            who = np.clip(cv.resize(who, self.size, interpolation=cv.INTER_LINEAR), 0, 1)
            depth = self.room.at(k) if self.room else None
        return self.look.apply(image, who, depth)

    def __call__(self, k, image):
        return self.draw(k, self.see(k, image))
