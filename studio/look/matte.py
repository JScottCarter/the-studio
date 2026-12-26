"""Where the person is, frame by frame. SPDX-License-Identifier: GPL-3.0-or-later

RobustVideoMatting (its small network, GPL-3.0) on ONNX Runtime. It carries what it saw from one frame to the next, so
frames must come in order; `reset` before a jump.
"""
import os

import cv2 as cv
import numpy as np

NAME = "rvm_mobilenetv3_fp32.onnx"
FINAL = 640, .6                             # width the network is given, and the share of it its first look gets
LIVE = 512, .55                             # for the live view, which has less time
WARM = 4                                    # times the first frame is shown, so its memory has settled
SPECK = .0012, .003                         # share of the picture: a loose patch below the first goes, above the second stays


def tidy(person, before=None):
    """Loose specks out, small half-seen holes closed, and tiny changes since `before` slowed, so a still edge stays still.

    A hand held away from the body and a second person are far larger than a speck. A hole the network is sure of, such as
    the room seen between arm and body, stays open."""
    person = np.clip((person - .02) / .96, 0, 1)
    area = person.size
    _patches(person, person > .06, lambda n, top: np.clip((n / area - SPECK[0]) / (SPECK[1] - SPECK[0]), 0, 1), False)
    _patches(person, person < .94, lambda n, top: np.clip((n / area - SPECK[0] / 4) / (SPECK[0] / 4), 0, 1)
             * np.clip((top - .5) / .4, 0, 1), True)
    if before is None or before.shape != person.shape: return person
    change = person - before
    return before + change * np.clip(np.abs(change) * 6 + .25, 0, 1)


def _patches(person, where, share, holes):
    """Each patch keeps `share` (of its size and strength) of itself. Patches change softly, so none pops in or out."""
    count, label, facts, _ = cv.connectedComponentsWithStats(where.astype(np.uint8), connectivity=8)
    if count < 2 + (not holes): return
    h, w = person.shape
    most = SPECK[1] * person.size
    for i in range(1, count):
        x, y, pw, ph, n = facts[i]
        if n >= most or holes and (x == 0 or y == 0 or x + pw == w or y + ph == h): continue
        part = person[y:y + ph, x:x + pw]
        mine = label[y:y + ph, x:x + pw] == i
        if holes:
            part[mine] = 1 - (1 - part[mine]) * share(n, 1 - part[mine].min())
        else:
            part[mine] *= share(n, part[mine].max())


class Person:
    def __init__(self, model, size=FINAL, threads=0, gpu=False):
        self.width, self.share = size
        os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = threads or max(2, min(8, (os.cpu_count() or 4) // 2))
        o.log_severity_level = 3
        wanted = ["CUDAExecutionProvider", "DmlExecutionProvider"] if gpu else []
        have = [p for p in wanted if p in ort.get_available_providers()]
        self.run = ort.InferenceSession(str(model), o, providers=have + ["CPUExecutionProvider"]).run
        self.reset()

    def reset(self):
        self.memory = self.last = None

    def __call__(self, image):
        """BGR, 8 bits, to 0 (room) .. 1 (person), at the network's size."""
        h, w = image.shape[:2]
        # The network halves the picture four times: sizes it can halve evenly keep the edges in place
        small = cv.resize(image, (self.width, max(16, round(self.width * h / w / 8) * 8)), interpolation=cv.INTER_AREA)
        x = cv.dnn.blobFromImage(small, 1 / 255, swapRB=True)
        first = self.memory is None
        if first: self.memory = [np.zeros((1, 1, 1, 1), np.float32)] * 4
        for _ in range(WARM if first else 1):
            feed = dict(zip(("r1i", "r2i", "r3i", "r4i"), self.memory), src=x, downsample_ratio=np.array([self.share], np.float32))
            person, *self.memory = self.run(["pha", "r1o", "r2o", "r3o", "r4o"], feed)
        self.last = tidy(person[0, 0], self.last)
        return self.last
