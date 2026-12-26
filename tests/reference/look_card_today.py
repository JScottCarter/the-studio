"""SPDX-License-Identifier: GPL-3.0-or-later. The Studio's own renderer: as it is, and with the person found by something else that needs `ms` a picture.
python look_card_today.py <Studio folder> clip.mp4 rvm.onnx [frames] [ms]      Run with the Studio's own Python."""
import sys, time
from pathlib import Path
root, clip, net = sys.argv[1:4]; N = int(sys.argv[4]) if len(sys.argv) > 4 else 600; ms = float(sys.argv[5]) if len(sys.argv) > 5 else 8
sys.path.insert(0, root)
from studio.look import grade, looks, matte, parts, spec
s = looks.recipe(spec.clean({}), "Dramatic"); out = Path("today_out.mp4"); quiet = lambda t: None
person = parts.person(net); assert person, "the person network does not start"
kept = []; call = person.inner.__call__
class Keep:
    def __call__(self, im): r = call(im); kept.append(r.copy()); return r
    def reset(self): person.inner.reset()
class Card:
    i = 0
    def __call__(self, im): time.sleep(ms / 1000); self.i += 1; return kept[self.i - 1]
    def reset(self): pass
def go(words, who, enc=None):
    t = time.perf_counter(); n = grade.grade(clip, s, out, matte=who, limit=N, say=quiet, encoder=enc)
    print("TODAY %s: %.1f pictures a second (%d)" % (words, n / (time.perf_counter() - t), n), flush=True)
go("all on the processor", Keep())
go("person on the card (%g ms)" % ms, Card())
go("person on the card, card's video encoder", Card(), ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "constqp", "-qp", "16"]) if "nv" in sys.argv else None
go("no blur at all", None)
import numpy as np, cv2 as cv
from studio.look.chain import Chain
c = cv.VideoCapture(clip); fr = [c.read()[1] for _ in range(34)]; h, w = fr[0].shape[:2]; ch = Chain(s, w, h, person=person); T = [0, 0, 0]
for i, f in enumerate(fr):
    a = time.perf_counter(); who = person(f); b = time.perf_counter(); n = ch.noise(f); d = time.perf_counter(); ch.draw(i + 1, (n, who)); e = time.perf_counter()
    if i >= 4: T = [T[0] + b - a, T[1] + d - b, T[2] + e - d]
import onnxruntime as ort
if {"DmlExecutionProvider", "CUDAExecutionProvider"} & set(ort.get_available_providers()):
    try:
        q = matte.Person(net, gpu=True); far = 0; r = []
        for i, f in enumerate(fr):
            a = time.perf_counter(); r.append(q(f)); far += (time.perf_counter() - a) * (i >= 4)
        person.reset(); print("TODAY person really on the card (%s): %.1f ms, largest mean difference %.4f" % (ort.get_available_providers()[0], far / 30 * 1000, max(float(np.abs(a - person(f)).mean()) for a, f in zip(r, fr))))
        go("person really on the card, card's video encoder", matte.Person(net, gpu=True), ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "constqp", "-qp", "16"])
    except Exception as problem: print("TODAY person on the card failed: %r" % problem)
print("TODAY one after the other: person %.1f ms, noise %.1f ms, colors and blur %.1f ms" % tuple(x / 30 * 1000 for x in T))
