"""Compare two edit folders and say plainly whether they are the same edit. SPDX-License-Identifier: GPL-3.0-or-later

    python compare.py <edit folder A> <edit folder B> [--ffprobe <ffprobe>] [--captions] [--json <report.json>]

A is the golden (what today's tools made), B is the one being judged (the new face detector, the Mac build, the
app's job host). Not a pixel compare. What counts, for every video the two folders share:

    shots     from <take>_edit.json: the same number of shots, each starting and ending within one frame of the
              other, with the same size (wide, medium, close) and the same camera; the same start and end of the edit
    check     from <video>_QA.json: the same number of FAIL and of WARN lines, and the same FAIL and WARN sentences
    length    the two videos within one frame of each other
    loudness  within 0.5 (LUFS, as the check measured it)

Also shown, and counted only with --captions: the caption words (<video>.srt, else <take>.srt).

Length comes from ffprobe on the two .mp4 files when both are there and an ffprobe is found (--ffprobe, the
variable STUDIO_FFPROBE, or the path). Otherwise it comes from the plan (end minus start minus the cuts), which is
exact, and the check's own "length" (0.1 s steps) is shown beside it.

Ends with exit code 0 (SAME), 1 (DIFFERENT) or 2 (could not compare: a folder or a file is missing).
Standard library only. Reads; never writes into either folder.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

LOUDNESS_LIMIT = 0.5
SAME, DIFFERENT, MISSING = "SAME", "DIFFERENT", "MISSING"


def _load(path):
    with open(path, encoding="utf-8") as f: return json.load(f)


def _names(folder, ending):
    return sorted(os.path.basename(p)[:-len(ending)] for p in glob.glob(os.path.join(glob.escape(folder), "*" + ending)))


def find_ffprobe(given=None):
    for c in (given, os.environ.get("STUDIO_FFPROBE"), shutil.which("ffprobe")):
        if c and os.path.isfile(c): return c
    return None


def probe_seconds(ffprobe, mp4):
    """-> the video stream's length in seconds, or None."""
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration:format=duration",
                              "-of", "json", mp4], capture_output=True, text=True, timeout=60).stdout
        d = json.loads(out)
        v = (d.get("streams") or [{}])[0].get("duration") or (d.get("format") or {}).get("duration")
        return float(v) if v else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def plan_seconds(plan):
    """the length the plan asks for: end minus start minus every cut inside it"""
    cut = sum(max(0.0, min(c[1], plan["end"]) - max(c[0], plan["start"])) for c in plan.get("cuts", []))
    return plan["end"] - plan["start"] - cut


def compare_shots(pa, pb):
    """-> (verdict, [sentences])"""
    fps = float(pa.get("fps") or 30.0)
    frame = 1.0 / fps
    tol = frame + 0.0051                 # the plan is written to 0.01 s: one frame, and the rounding of two numbers
    said = []
    if float(pb.get("fps") or 30.0) != fps: said.append("frame rate %s against %s" % (pa.get("fps"), pb.get("fps")))
    sa, sb = pa.get("shots", []), pb.get("shots", [])
    if len(sa) != len(sb):
        said.append("%d shots against %d" % (len(sa), len(sb)))
    for key in ("start", "end"):
        if abs(float(pa.get(key, 0)) - float(pb.get(key, 0))) > tol:
            said.append("the edit's %s is %.2f against %.2f" % (key, pa.get(key, 0), pb.get(key, 0)))
    worst = 0.0
    for i, (x, y) in enumerate(zip(sa, sb), 1):
        for key in ("t0", "t1"):
            d = abs(float(x[key]) - float(y[key])); worst = max(worst, d)
            if d > tol: said.append("shot %d %s %.2f against %.2f (%.1f frames apart)" % (i, "starts" if key == "t0" else "ends", x[key], y[key], d / frame))
        if x.get("size") != y.get("size"): said.append("shot %d is %s against %s" % (i, x.get("size"), y.get("size")))
        if x.get("cam", 1) != y.get("cam", 1): said.append("shot %d is camera %s against %s" % (i, x.get("cam", 1), y.get("cam", 1)))
        if ("pick" in x) != ("pick" in y): said.append("shot %d is a pickup in one and not in the other" % i)
    if said: return DIFFERENT, said
    return SAME, ["%d shots, the same sizes and cameras, none more than %.2f frames apart (one frame is %.4f s)" % (len(sa), worst / frame, frame)]


def _lines(qa, level):
    return [t for lv, t in qa.get("results", []) if lv == level]


def _no_numbers(text):
    return re.sub(r"[-+]?\d+(?:[.:]\d+)*", "#", text)


def compare_check(qa, qb):
    said = []
    for key, word in (("fails", "FAIL"), ("warns", "WARN")):
        if qa.get(key) != qb.get(key): said.append("%s %s line(s) against %s" % (qa.get(key), word, qb.get(key)))
    for word in ("FAIL", "WARN"):
        la, lb = _lines(qa, word), _lines(qb, word)
        only_a = [t for t in la if t not in lb]; only_b = [t for t in lb if t not in la]
        # a sentence that differs only in its numbers is still a difference, but it is said as one
        for t in list(only_a):
            twin = next((u for u in only_b if _no_numbers(u) == _no_numbers(t)), None)
            if twin:
                only_a.remove(t); only_b.remove(twin)
                said.append('%s differs in its numbers only: A "%s"  B "%s"' % (word, t, twin))
        said += ['%s only in A: "%s"' % (word, t) for t in only_a] + ['%s only in B: "%s"' % (word, t) for t in only_b]
    if said: return DIFFERENT, said
    return SAME, ["%s FAIL and %s WARN line(s), the same sentences" % (qa.get("fails"), qa.get("warns"))]


def compare_loudness(qa, qb):
    la, lb = (qa.get("snd") or {}).get("lufs"), (qb.get("snd") or {}).get("lufs")
    if la is None or lb is None: return MISSING, ["the check gave no loudness (%s against %s)" % (la, lb)]
    text = "%.2f against %.2f LUFS, %.2f apart (limit %.1f)" % (la, lb, abs(la - lb), LOUDNESS_LIMIT)
    return (SAME if abs(la - lb) <= LOUDNESS_LIMIT else DIFFERENT), [text]


def compare_length(a, b, video, pa, pb, qa, qb, ffprobe):
    fps = float((pa or {}).get("fps") or 30.0); frame = 1.0 / fps
    ma, mb = os.path.join(a, video + ".mp4"), os.path.join(b, video + ".mp4")
    la = lb = None; how = ""
    if ffprobe and os.path.isfile(ma) and os.path.isfile(mb):
        la, lb = probe_seconds(ffprobe, ma), probe_seconds(ffprobe, mb); how = "measured with ffprobe"
    tol = frame + 0.0005
    if la is None or lb is None:
        if not (pa and pb): return MISSING, ["no video files to measure and no plan to read the length from"]
        la, lb = plan_seconds(pa), plan_seconds(pb); tol = frame + 0.0051
        how = "from the plans (%s)" % ("no ffprobe was found" if not ffprobe else "the two .mp4 files are not both there")
    text = "%.3f s against %.3f s, %.2f frames apart, %s" % (la, lb, abs(la - lb) / frame, how)
    if qa and qb and qa.get("length") is not None and qb.get("length") is not None:
        text += "; the check says %s s against %s s" % (qa["length"], qb["length"])
    return (SAME if abs(la - lb) <= tol else DIFFERENT), [text]


def srt_words(path):
    """-> the caption texts of an .srt, one string per caption"""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        blocks = re.split(r"\n\s*\n", f.read().replace("\r\n", "\n").strip())
    out = []
    for b in blocks:
        rows = [r for r in b.split("\n") if r.strip()]
        if len(rows) >= 2 and "-->" in rows[1]: out.append(" ".join(r.strip() for r in rows[2:]))
        elif rows and "-->" in rows[0]: out.append(" ".join(r.strip() for r in rows[1:]))
    return out


def compare_captions(a, b, video, take):
    fa = next((p for p in (os.path.join(a, video + ".srt"), os.path.join(a, take + ".srt")) if os.path.isfile(p)), None)
    fb = next((p for p in (os.path.join(b, video + ".srt"), os.path.join(b, take + ".srt")) if os.path.isfile(p)), None)
    if not fa or not fb: return MISSING, ["no caption file in %s" % ("A" if not fa else "B")]
    wa, wb = srt_words(fa), srt_words(fb)
    if wa == wb: return SAME, ["%d captions, the same words" % len(wa)]
    if " ".join(wa).split() == " ".join(wb).split(): return SAME, ["the same words, broken into %d captions against %d" % (len(wa), len(wb))]
    first = next((i for i, (x, y) in enumerate(zip(wa, wb), 1) if x != y), min(len(wa), len(wb)) + 1)
    return DIFFERENT, ["%d captions against %d; the first difference is caption %d" % (len(wa), len(wb), first)]


def compare(a, b, ffprobe=None, captions=False):
    """-> a report: {"verdict", "a", "b", "videos": {name: {"shots": [verdict, [sentences]], ...}}, "problems": [...]}"""
    rep = {"a": os.path.abspath(a), "b": os.path.abspath(b), "videos": {}, "problems": [], "counted": ["shots", "check", "length", "loudness"] + (["captions"] if captions else [])}
    for f in (a, b):
        if not os.path.isdir(f): rep["problems"].append("there is no folder %s" % f)
    if rep["problems"]:
        rep["verdict"] = MISSING; return rep
    va, vb = _names(a, "_QA.json"), _names(b, "_QA.json")
    ta, tb = _names(a, "_edit.json"), _names(b, "_edit.json")
    for n in sorted(set(va) ^ set(vb)): rep["problems"].append("%s_QA.json is only in %s" % (n, "A" if n in va else "B"))
    for n in sorted(set(ta) ^ set(tb)): rep["problems"].append("%s_edit.json is only in %s" % (n, "A" if n in ta else "B"))
    shared = sorted(set(va) & set(vb))
    takes = sorted(set(ta) & set(tb))
    if not shared and not takes: rep["problems"].append("the two folders share no <video>_QA.json and no <take>_edit.json")
    plans = {}
    for t in takes:
        try: plans[t] = (_load(os.path.join(a, t + "_edit.json")), _load(os.path.join(b, t + "_edit.json")))
        except (OSError, ValueError) as e: rep["problems"].append("%s_edit.json cannot be read: %s" % (t, e))
    done_takes = set()
    for v in shared:
        take = next((t for t in sorted(plans, key=len, reverse=True) if v.startswith(t + "_")), None)
        try: qa, qb = _load(os.path.join(a, v + "_QA.json")), _load(os.path.join(b, v + "_QA.json"))
        except (OSError, ValueError) as e:
            rep["problems"].append("%s_QA.json cannot be read: %s" % (v, e)); continue
        pa, pb = plans.get(take, (None, None))
        row = {}
        if take: row["shots"] = list(compare_shots(pa, pb)); done_takes.add(take)
        else: row["shots"] = [MISSING, ["no <take>_edit.json for this video in both folders"]]
        row["check"] = list(compare_check(qa, qb))
        row["length"] = list(compare_length(a, b, v, pa, pb, qa, qb, ffprobe))
        row["loudness"] = list(compare_loudness(qa, qb))
        row["captions"] = list(compare_captions(a, b, v, take or v))
        rep["videos"][v] = row
    for t in sorted(set(plans) - done_takes):                 # a plan with no checked video (--plan-only, --no-check)
        pa, pb = plans[t]
        rep["videos"][t + " (plan only)"] = {"shots": list(compare_shots(pa, pb)), "length": list(compare_length(a, b, t, pa, pb, None, None, None))}
        rep["problems"].append("%s has a plan but no checked video in both folders: the check, loudness and captions were not compared" % t)
    verdicts = [row[k][0] for row in rep["videos"].values() for k in rep["counted"] if k in row]
    if rep["problems"] or MISSING in verdicts or not verdicts: rep["verdict"] = MISSING if DIFFERENT not in verdicts else DIFFERENT
    else: rep["verdict"] = DIFFERENT if DIFFERENT in verdicts else SAME
    return rep


def text(rep):
    out = ["COMPARE A  %s" % rep["a"], "COMPARE B  %s" % rep["b"]]
    for v, row in rep["videos"].items():
        out.append("")
        out.append(v)
        for key in ("shots", "check", "length", "loudness", "captions"):
            if key not in row: continue
            verdict, said = row[key]
            mark = "" if key in rep["counted"] else "   (shown, not counted)"
            out.append("  %-9s %-9s %s%s" % (key, verdict, said[0] if said else "", mark))
            out += ["  %-9s %-9s %s" % ("", "", s) for s in said[1:]]
    if rep["problems"]:
        out.append("")
        out += ["COULD NOT COMPARE: " + p for p in rep["problems"]]
    out.append("")
    out.append("VERDICT: " + {SAME: "SAME. The same shots, the same check verdicts, the same length and loudness.",
                              DIFFERENT: "DIFFERENT. Read the lines marked DIFFERENT above.",
                              MISSING: "NOT COMPARED. Something needed was missing; read the lines above."}[rep["verdict"]])
    return "\n".join(out)


def main(argv):
    opts = [x for x in argv if x.startswith("--")]
    args, skip = [], False
    for i, x in enumerate(argv):
        if skip: skip = False; continue
        if x in ("--ffprobe", "--json"): skip = True; continue
        if not x.startswith("--"): args.append(x)
    if len(args) != 2: sys.exit(__doc__)

    def val(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None
    rep = compare(args[0], args[1], ffprobe=find_ffprobe(val("--ffprobe")), captions="--captions" in opts)
    print(text(rep))
    if val("--json"):
        with open(val("--json"), "w", encoding="utf-8") as f: json.dump(rep, f, indent=1)
    return {SAME: 0, DIFFERENT: 1, MISSING: 2}[rep["verdict"]]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
