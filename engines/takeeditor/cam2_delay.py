"""How the second camera's file lies against the take, and how late its picture is. SPDX-License-Identifier: GPL-3.0-or-later

The Studio's own recorder writes takes/cam2/<take>.mp4 without sound, already on the take's clock (frame k is the take's
second k/rate), and says so in the .json beside it: "schema": 2, "sound": false. What no clock can see is the time a
picture spends inside the camera before the computer gets it. The lips measure that, or the head's movement beside the
main camera's, or a flash that both cameras saw. With none of them it is not known, and that is said.
"""
import json, os

FAR = 0.08                            # seconds: lips and head this far apart are not the same answer
MOST = 0.9                            # more than this is a wrong measurement, not a slow camera
STEADY = 0.15                         # the head's stretches must agree this well
UNKNOWN = {"lag": None, "peak": 0.0, "by": "", "map": [], "drift": 0.0, "drift_measured": False}
WAS_LATE = lambda s: "%+.0f ms %s the sound" % (s * 1000, "behind" if s > 0 else "ahead of")


def about(cam2_file):
    """what the .json beside the second camera's file says, {} when it cannot be read"""
    try:
        with open(os.path.splitext(cam2_file)[0] + ".json", encoding="utf-8-sig") as f: d = json.load(f)
    except (OSError, ValueError): return {}
    return d if isinstance(d, dict) else {}


def number(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e6 else None


def on_the_clock(cam2_file, wav):
    """the answer sound_lag() gives, without its sound: for a file the Studio lined up when it was recorded. None: the
    sound must be compared, as always. A silent file without the Studio's word for it has no known start."""
    d = about(cam2_file)
    if d.get("schema") == 2 and d.get("sound") is False: return {"lag": 0.0, "peak": 1.0, "by": "clock", "map": [], "drift": 0.0, "drift_measured": True}
    return None if os.path.isfile(wav) else dict(UNKNOWN)


def filmed(d, t0, t1, late=0.0):
    """(first, last) second of the take this camera has a picture for, around the stretch t0-t1. `late`: its picture's delay."""
    c = d.get("covers"); lo, hi = c if isinstance(c, list) and len(c) == 2 and None not in (number(c[0]), number(c[1])) else (t0, t1)
    mid = (max(t0, lo) + min(t1, hi)) / 2.0
    for g0, g1 in d.get("gaps") or []:
        if g1 <= mid: lo = max(lo, g1)
        elif g0 >= mid: hi = min(hi, g0)
    return lo - min(0.0, late), hi - max(0.0, late)


def head(c):
    """(the second picture's delay against the first, how well supported 0-1, stretches) from cam_sync.py's answer, or None"""
    b, spread = number((c or {}).get("b_after_a")), number((c or {}).get("spread"))
    if b is None or spread is None or spread > STEADY or abs(b) > MOST: return None
    return b, min(1.0, c["windows"] / 6.0) * (1 - 0.7 * spread / STEADY), c["windows"]


def lips_support(r):
    return min(1.0, r["words"] / 24.0) * min(1.0, r["depth"] / 5.0)


def choose(main_late, lips, r, head_, delay):
    """The second camera's own delay.

    main_late  the main camera's, None when it could not be measured
    lips, r    lip_sync.py's figure for this camera (None = not trusted) and its account
    head_      head()'s answer
    delay      the .json's: {"after_main": s, "how": "flash" or "remembered"}, or None
    -> {"late": what to correct by, "measured", "how", "note", "why": None or what could not be measured}"""
    beside = number((delay or {}).get("after_main")) if isinstance(delay, dict) else None
    if beside is not None and abs(beside) > MOST: beside = None
    how2 = "flash" if beside is not None and delay.get("how") == "flash" else "remembered"
    base, note = main_late or 0.0, ""
    by_head = base + head_[0] if head_ else None
    if lips is not None and by_head is not None and main_late is not None and abs(by_head - lips) > FAR:
        flash = base + beside if beside is not None and how2 == "flash" else None
        heads = abs(flash - by_head) < abs(flash - lips) if flash is not None else head_[1] > lips_support(r)
        note = " The lips say %+.0f ms and the head's movement says %+.0f ms: the %s taken, as better supported." % (lips * 1000, by_head * 1000, "head's movement is" if heads else "lips are")
        if heads: lips = None
    elif lips is not None and by_head is None and main_late is not None and how2 == "flash" and beside is not None and abs(base + beside - lips) > FAR:
        flashed = lips_support(r) < 0.5                # a flash in this very take is plain to see; only clear lips outweigh it
        note = " The lips say %+.0f ms and the flash says %+.0f ms: the %s taken, as better supported." % (lips * 1000, (base + beside) * 1000, "flash is" if flashed else "lips are")
        if flashed: lips = None
    if lips is not None: late, how, by = lips, "lips", "%d words" % r["words"]
    elif by_head is not None: late, how, by = by_head, "head", "its head movement against the main camera's, %d stretches" % head_[2]
    elif beside is not None: late, how, by = base + beside, how2, "a flash both cameras saw" if how2 == "flash" else "measured with these cameras before, not in this take"
    else: late = None
    if late is None or abs(late) > MOST:
        why = "second camera: how late its picture is could not be measured (%d words, clarity %.1f, no clear head movement, no flash): left as recorded. Look at its lips" % (r["words"], r["depth"])
        return {"late": 0.0, "measured": False, "how": None, "note": why, "why": why}
    late = round(late, 3)
    if how != "lips" and main_late is None:            # both cameras then share the main one's unknown delay
        why = "second camera: its picture was brought to the main camera's (%+.0f ms, %s), but neither could be measured against the sound" % (late * 1000, by)
        return {"late": late, "measured": False, "how": how, "note": why + "." + note, "why": why}
    return {"late": late, "measured": True, "how": how, "note": "second camera: the picture was %s (%s): corrected.%s" % (WAS_LATE(late), by, note), "why": None}
