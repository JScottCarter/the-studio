"""The parts of a look that a computer may not have. SPDX-License-Identifier: GPL-3.0-or-later

The network that finds the person (packs.json: matte_model) runs on ONNX Runtime, which comes with the voice cleaner
(voice_tools). `setup.api.tools()["matte"]` is the network's file when both are here, else None.
"""
from pathlib import Path
import sys

import cv2 as cv

from . import PersonLost


class _Person:
    """matte.Person, but a fault of the network has its own name, so a video can be made without it."""

    def __init__(self, inner):
        self.inner, self.reset = inner, inner.reset

    def __call__(self, image):
        try: return self.inner(image)
        except cv.error: raise
        except Exception as problem: raise PersonLost(str(problem)) from problem


def runtime(model):
    """The folder of the ONNX Runtime that was fetched: <data>/runtime/voice/onnx, for <data>/runtime/matte/<model>."""
    return Path(model).resolve().parents[1] / "voice" / "onnx"


def person(model, **how):
    """What matte.Person(model, **how) gives, or None when it cannot be used here: the look then has no blur."""
    if not model or not Path(model).is_file(): return None
    folder = str(runtime(model))
    # after the others: only onnxruntime is wanted from it
    if Path(folder).is_dir() and folder not in sys.path: sys.path.append(folder)
    try:
        from .matte import Person
        return _Person(Person(model, **how))
    except Exception as problem:                 # not installed, blocked by Windows, a damaged file
        print("the person model could not be started: %r" % problem, file=sys.stderr, flush=True)
        return None
