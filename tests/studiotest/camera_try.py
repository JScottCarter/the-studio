"""Tries the camera lock on a real camera. SPDX-License-Identifier: GPL-3.0-or-later

    files\\python\\python.exe -I -B camera_try.py --app <folder with studio\\> --out results

The camera runs for 20 to 60 seconds and nobody has to sit there. No picture is shown or kept: only how bright each one is
as a whole, which stands in for the face. Every setting is read first, and at the end it is put back and read again. The
new --out folder holds report.json and, until all is back, the file that says how the camera was; --restore <that folder>
puts it back after a crash. The exit code is 0 when all is as it was; "locked" in the last line says what was held.

--sweep tries every exposure by hand instead, about a second and a half each, and prints how bright the picture is and how
many pictures come. A camera may name another exposure than the one it uses while it is on automatic.
"""
import argparse
import json
from pathlib import Path
import sys
import time

LIMIT = 65                                           # seconds, then everything is put back


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--app", required=True); p.add_argument("--out"); p.add_argument("--restore")
    p.add_argument("--sweep", action="store_true")
    p.add_argument("--camera", default="", help="part of its name, when there are several")
    o = p.parse_args()
    sys.path.insert(0, str(Path(o.app).resolve()))
    from studio.light.camera_controls import open_controls
    from studio.light.camera_lock import CameraLock, restore_leftover
    if o.restore:
        print(restore_leftover(Path(o.restore) / "camera.json", open_controls) or "Nothing was left to put back.")
        return 0
    out = Path(o.out).resolve()
    out.mkdir(parents=True)
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
    from studio.light import measure
    from studio.light.kit import picture_of

    app = QGuiApplication([])
    devices = QMediaDevices.videoInputs()
    report = {"cameras": [d.description() for d in devices]}
    device = next((d for d in devices if o.camera.lower() in d.description().lower()), None)
    print("cameras:", report["cameras"], flush=True)
    if device is None:
        print("FAILED: no such camera")
        return 1
    report["camera"], began = device.description(), time.monotonic()
    levels, errors, came = [], [], []

    def plain(found): return {name: c._asdict() for name, c in found.items()}

    def wait(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def until(what, seconds):
        end = time.monotonic() + seconds
        while not what() and time.monotonic() < min(end, began + LIMIT): wait(50)
        return bool(what())

    by_path = open_controls(bytes(device.id()), "")                  # only by its place, not by its name
    report["found_by_path"] = by_path is not None
    if by_path: by_path.close()
    controls = open_controls(bytes(device.id()), device.description())
    if controls is None:
        print("FAILED: Windows gives no settings for", device.description())
        return 1
    lock, sink, session, camera = CameraLock(controls, out / "camera.json"), QVideoSink(), QMediaCaptureSession(), QCamera(device)
    before = controls.read()
    changes, really_set = [], controls.set                           # what was tried, and the light just before each change

    def set_and_note(name, value, auto):
        ok = really_set(name, value, auto)
        changes.append((round(time.monotonic() - began, 1), name, value, "automatic" if auto else "by hand", ok,
                        round(levels[-1][1], 4) if levels else None))
        return ok
    controls.set = set_and_note
    report["before"] = plain(before)
    print("before:", json.dumps(report["before"]), flush=True)

    def frame(got):
        now = time.monotonic()
        came.append(now)
        bgr = picture_of(got)
        if bgr is None: return
        linear = measure.to_linear(bgr[::8, ::8])
        level = float(measure.luminance(linear).mean())
        blue, green, red = (float(v) for v in linear.reshape(-1, 3).mean(axis=0))
        levels.append((now, level))
        lock.feed(level, now, (red / green, blue / green) if min(blue, green, red) > .002 else None)

    sink.videoFrameChanged.connect(frame)
    camera.errorOccurred.connect(lambda _, text: errors.append(text))
    session.setCamera(camera); session.setVideoSink(sink)
    try:
        camera.start()
        report["pictures_come"] = until(lambda: len(levels) > 10, 10)
        if report["pictures_come"] and o.sweep:
            wait(2500)

            def look():
                wait(700)                                            # older pictures are still on their way
                since = time.monotonic()
                wait(800)
                seen = [v for t, v in levels if t >= since]
                return dict(brightness=round(sum(seen) / len(seen), 4) if seen else None,
                            pictures_a_second=round(sum(t >= since for t in came) / .8, 1))

            c = before["exposure"]
            report["sweep"] = {"automatic": look()}
            lock._remember({"exposure": c})
            lock.changed.add("exposure")
            for value in range(c.low, c.high + 1, max(1, c.step)):
                if time.monotonic() - began > LIMIT - 8: break
                report["sweep"][str(value)] = look() if controls.set("exposure", value, False) else "refused"
            controls.set("exposure", *lock.was["exposure"])
            wait(1500)
            report["sweep"]["automatic again"] = look()
            for value, seen in report["sweep"].items(): print("exposure", value, seen, flush=True)
        elif report["pictures_come"]:
            wait(1500)
            lock.start(time.monotonic())
            until(lambda: lock.state not in ("settling", "checking"), 48)
            report["lock"] = dict(state=lock.state, said=lock.said, locked=sorted(lock.locked), not_locked=lock.not_locked)
            report["held"] = plain(controls.read())
            wait(3000)
            report["still_held"] = lock.confirm() if lock.state == "locked" else None
            report["brightness_change"] = lock.drift
            print("lock:", json.dumps(report["lock"]), flush=True)
            print("held:", json.dumps(report["held"]), "still held after 3 seconds:", report["still_held"], flush=True)
    finally:
        report["put_back"] = lock.undo() or lock.undo()
        after = controls.read()
        camera.stop()
        controls.close()
    report["after"], report["errors"] = plain(after), errors
    # An automatic setting moves by itself, so there only "automatic" has to be the same.
    report["as_before"] = before.keys() == after.keys() and all(
        after[n].auto == c.auto and (c.auto or after[n].value == c.value) for n, c in before.items())
    report["changes"] = changes
    for change in changes: print("set:", *change, flush=True)
    report["levels"] = [round(v, 4) for _, v in levels]
    report["seconds"] = round(time.monotonic() - began, 1)
    good = bool(report["put_back"] and report["as_before"] and (o.sweep or report.get("still_held")))
    report["ok"] = good
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf8")
    print("after:", json.dumps(report["after"]))
    print("found by its path:", report["found_by_path"], "| put back:", report["put_back"], "| as before:", report["as_before"],
          "| seconds:", report["seconds"], "| errors:", errors)
    print(("all went well" if good else "FAILED: see report.json") + ("" if o.sweep else "; locked: "
          + (", ".join(report.get("lock", {}).get("locked", [])) or "nothing")))
    del app
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
