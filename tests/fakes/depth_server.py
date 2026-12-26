"""Answers like depth_take.py --serve, from the brightness of the picture's green: a stand-in without a model.
SPDX-License-Identifier: GPL-3.0-or-later

    python depth_server.py <mode> <count file> ...      mode: good, bad (every answer an error), gone (ends at once)
Every answer has another scale, as the real model's have.
"""
import json
import sys

import cv2 as cv
import numpy as np

mode, count = sys.argv[1:3]
if mode == "gone": sys.exit(3)
print("some library's greeting", flush=True)
print("READY", flush=True)
n = 0
for line in sys.stdin:
    ask = json.loads(line)
    n += 1
    with open(count, "w", encoding="ascii") as f: f.write(str(n))
    if mode == "bad":
        print("ERR no", flush=True)
        continue
    green = cv.cvtColor(cv.imread(ask["image"]), cv.COLOR_BGR2RGB)[:, :, 1] / 255
    near, far = ((1, 0), (.7, .1), (.85, .05))[n % 3]
    cv.imwrite(ask["out"], np.rint((far + green * (near - far)) * 255).astype(np.uint8))
    print("OK " + ask["out"], flush=True)
