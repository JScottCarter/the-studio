"""Edit plan for a take: where the "camera" punches in and out, from the face track and the spoken words.

    <tts>\\.venv\\Scripts\\python.exe plan_edit.py --take take.mp4 [--script script.txt] [--cut 45.6-51.1]
        [--start 9.5 --end 120.4] [--redo]

Steps (each reused if already made for this take, --redo makes them again):
1. prep_take.py (Blender): 2 frames a second + 16 kHz audio, in <edit>\\_build\\<take>\\
2. track_face.ps1: the face in every frame (Windows' own face detector)
3. take_srt.py: script words timed to the take (Whisper), the trim (1 s before the first word, 1 s after the
   last) and the subtitles <edit>\\<take>.srt
4. the shot list -> <edit>\\<take>_edit.json (readable, hand-editable; edit_take.py --plan renders it)

Shot rules (punch-in cuts): open wide; change size only where a sentence starts (a comma, then a pause between
words, if a sentence runs long); every jump cut (--cut) changes size so it reads as a camera change; shots 5-12 s;
sizes go wide, close, medium, close, ...; the last sentence is wide. The framing itself (zoom and position for 16:9
or 9:16) is worked out by edit_take.py from each shot's face box, so one plan makes both shapes.

Second camera: a take recorded with two cameras has takes\\cam2\\<same name>.mp4 and .json beside it. The two files
are lined up by their sound (same mic in both), and the stretches read into the second camera (the json's spans: the
teleprompter writes them when the strip jumps for {camera 2} lines) become shots with "cam": 2. With no spans, the
stretches where you lean toward the second camera (your face grows in its picture) are used instead.
"""
import argparse, glob, json, os, re, subprocess, sys, unicodedata

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); from true_timing import sound_range
from true_timing import cameras_say, exact_rate, on_frame, sound_lag
ap = argparse.ArgumentParser()
ap.add_argument("--take", required=True)
ap.add_argument("--script", help="default: the script beside the takes folder (take name without _take_NN)")
ap.add_argument("--cut", help="stretches to remove, take seconds: 45.6-51.1[,70.2-71.0]")
ap.add_argument("--start", type=float); ap.add_argument("--end", type=float)
ap.add_argument("--out", help="edit folder (default: <takes>\\..\\edit)")
ap.add_argument("--min", type=float, default=8.0, help="shortest shot before a change of size, seconds")
ap.add_argument("--max", type=float, default=20.0, help="longest shot, seconds")
ap.add_argument("--target", type=float, default=14.0, help="the shot length aimed for")
ap.add_argument("--lead", type=float, default=0.35, help="seconds kept before the first word")
ap.add_argument("--hold", type=float, default=0.9, help="seconds kept after the last word (the picture fades over it)")
ap.add_argument("--slack", type=float, default=0.6, help="a pause this much longer than natural is dead air and is tightened")
ap.add_argument("--min-piece", type=float, default=4.0, help="no cut leaves a stretch shorter than this between two cuts")
ap.add_argument("--no-sync", action="store_true", help="do not measure or correct lip sync")
ap.add_argument("--no-tighten", action="store_true", help="leave every pause as recorded")
ap.add_argument("--pauses", choices=["keep", "tidy", "tighter"], default="tidy", help="keep: every pause as recorded; tidy: the long ones are shortened; "
                "tighter: more of them, to a shorter natural pause")
ap.add_argument("--pickup", action="append", default=[], help="t0-t1=<file.mp4>[@p0-p1]: replace take seconds t0-t1 with the same words "
                "from another recording (found there by its words, or given as p0-p1 seconds in that file). Repeatable")
ap.add_argument("--no-pause-cut", default="", help="take seconds, comma separated: a pause there is left as recorded (the fix loop: its cut made a shot too short)")
ap.add_argument("--late-add", default="", help="1=0.03,2=-0.05: seconds added to a camera's measured picture lateness (the fix loop: what the check still measured in the finished video)")
ap.add_argument("--max-size", choices=["wide", "medium", "close"], default="close", help="the closest shot size allowed (make_edit.py sets wide when the face already fills the recording)"); ap.add_argument("--one-size", action="store_true", help="the picture keeps one size from start to end: no closer shots at the cuts, whatever else asks for them")
ap.add_argument("--shot-fix", default="", help="123.4=wide,200.1=cam1: the shot holding that take second gets that size (wide, medium, close) or goes to the main camera (the review loop)")
ap.add_argument("--join", default="", help="take seconds, comma separated: the cut there does not start a new shot. The same framing carries through it and "
                "the picture dissolves over a few frames (a pause trimmed where a change of shot would make a shot too short)")
ap.add_argument("--redo", action="store_true")
a = ap.parse_args()
if a.no_tighten: a.pauses = "keep"
NOPC = [float(v) for v in a.no_pause_cut.split(",") if v.strip()]
SHOT_FIX = [(float(p.split("=")[0]), p.split("=")[1].strip().lower()) for p in a.shot_fix.split(",") if "=" in p]
LATE_ADD = {int(p.split("=")[0]): float(p.split("=")[1]) for p in a.late_add.split(",") if "=" in p}

take = os.path.abspath(a.take)
if not os.path.isfile(take): sys.exit("PLAN I cannot find that take: %s. Drag the take's .mp4 onto Edit Take.bat." % take)
if not take.lower().endswith((".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm")):
    sys.exit("PLAN This file is not a video I can read: %s. A take is an .mp4 from the takes folder." % os.path.basename(take))
for part in (a.cut.split(",") if a.cut else []):
    m_ = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*", part)
    if not m_ or float(m_.group(1)) >= float(m_.group(2)):
        sys.exit('PLAN --cut: "%s" is not a stretch of the take. Give seconds from-to, for example --cut 45.6-51.1 (several: 45.6-51.1,70.2-71.0).' % part.strip())
base = os.path.splitext(os.path.basename(take))[0]
out = os.path.abspath(a.out or os.path.join(os.path.dirname(os.path.dirname(take)), "edit"))
work = os.path.join(out, "_build", base)
os.makedirs(work, exist_ok=True)
fresh = lambda p: os.path.exists(p) and os.path.getmtime(p) >= os.path.getmtime(take) and not a.redo

# ---- 0. a plan changed by hand is kept. The READ ME says: edit <take>_edit.json and run again. (Until Dec 7 the next
# run wrote a new plan over it.) plan_written.json remembers the plan as this program last wrote it and what was asked
# for; a plan file that differs from that was edited. It is used as it is while the same things are asked for. Ask for
# something else (another --cut, a pickup, --redo) and a new plan is made, with the edited one put aside, never lost.
import hashlib, shutil, time, align_words, cam2_delay, cam2_match
plan_path = os.path.join(out, base + "_edit.json")
stamp_path = os.path.join(work, "plan_written.json")
ASKED = json.dumps([a.script, a.cut, a.start, a.end, a.min, a.max, a.target, a.lead, a.hold, a.slack, a.min_piece, a.no_sync,
                    a.pauses == "keep", a.pickup, a.no_pause_cut, a.late_add, a.shot_fix, a.join] + ([a.pauses] if a.pauses == "tighter" else []) + (["one size"] if a.one_size else []))      # (a plan changed by hand before there was a choice still counts)
_sha = lambda p: hashlib.sha1(open(p, "rb").read().replace(b"\r\n", b"\n")).hexdigest()      # an editor that only changes the line ends has changed nothing
if os.path.isfile(plan_path):
    try: _st = json.load(open(stamp_path, encoding="utf-8"))
    except (OSError, ValueError): _st = None
    _notes = os.path.join(out, base + "_notes.txt")
    if _st: _edited = _sha(plan_path) != _st.get("sha")
    else: _edited = os.path.exists(_notes) and os.path.getmtime(plan_path) > os.path.getmtime(_notes) + 5     # plans made before Dec 7: the notes are written right after the plan
    if _edited:
        _why = "--redo was given" if a.redo else "the take is newer than the plan" if os.path.getmtime(take) > os.path.getmtime(plan_path) \
            else "other options were given this time" if _st and _st.get("asked") != ASKED else ""
        if not _why:
            try:
                _pl = json.load(open(plan_path, encoding="utf-8"))
                for _s in _pl["shots"]:
                    if not (float(_s["t0"]) < float(_s["t1"])) or _s["size"] not in ("wide", "medium", "close") or len(_s["face"]) != 3: raise ValueError("the shot starting at %s is not right (t0 before t1, size wide / medium / close, face of three numbers)" % _s.get("t0"))
                float(_pl["start"]); float(_pl["end"])
            except (ValueError, KeyError, TypeError) as e:
                sys.exit("PLAN your changes to %s cannot be used: %s. Mend that, or move the file away and run again for a new plan." % (plan_path, str(e) if isinstance(e, ValueError) else "something is missing: %s" % e))
            print("PLAN keeping the plan you changed by hand: %s (%d shots). For a new plan from scratch, run with --redo." % (plan_path, len(_pl["shots"])), flush=True)
            if _pl.get("cam2") and not (_st or {}).get("review"):         # a review changes only what was chosen in it
                if not os.path.isfile(os.path.join(work, "cam2", "face.json")):
                    print("PLAN warning: the earlier version left no face track of the second camera, so its colors are not measured anew and its face gets no retouching or light. A video with other cuts follows the face again", flush=True)
                try: _lift = float(json.load(open(os.path.join(work, "repairs.json"), encoding="utf-8"))["args"].get("cam2_lift") or 1)
                except (OSError, ValueError, KeyError, TypeError, AttributeError): _lift = 1.0
                try: _new = cam2_match.again(_pl, work, _lift != 1)          # a plan from before the match could go far enough
                except (OSError, ValueError, KeyError, TypeError): _new = None
                if _new:
                    _was = _sha(plan_path); _pl["cam2"].update(_new)
                    with open(plan_path + ".new", "w", encoding="utf-8") as _f: json.dump(_pl, _f, indent=1, ensure_ascii=False)
                    os.replace(plan_path + ".new", plan_path)
                    if _st and _st.get("carried") == _was:           # still not a plan that a person changed
                        with open(stamp_path + ".new", "w", encoding="utf-8") as _f: json.dump(dict(_st, carried=_sha(plan_path)), _f)
                        os.replace(stamp_path + ".new", stamp_path)
                    for _l in cam2_match.said(_new): print(_l, flush=True)
            for _s in _pl["shots"]:
                print("  %6.2f-%6.2f  %5.1f s  %-6s  (%s)%s" % (_s["t0"], _s["t1"], _s["t1"] - _s["t0"], _s["size"], _s.get("why", ""), "  CAMERA 2" if _s.get("cam") == 2 else "  PICKUP" if "pick" in _s else ""))
            sys.exit(0)
        _aside = os.path.join(out, "%s_edit_by_hand_%s.json" % (base, time.strftime("%Y%m%d_%H%M%S", time.localtime(os.path.getmtime(plan_path)))))
        shutil.copy2(plan_path, _aside)
        print("PLAN warning: the plan you changed by hand is not used, because %s. A new plan is made; yours is kept as %s" % (_why, _aside), flush=True)


def find_blender():
    for c in (os.environ.get("TELEPROMPTER_BLENDER", ""),
              os.path.join(HERE, "..", "Blender", "blender-5.2.3", "blender.exe")):
        if c and os.path.exists(c):
            return os.path.abspath(c)
    sys.exit("PLAN Blender was not found. It should be in the Blender folder beside the TakeEditor folder (or set TELEPROMPTER_BLENDER to blender.exe).")


def run(cmd, env=None):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.exit("PLAN step failed: %s\n%s" % (os.path.basename(next((c for c in cmd if str(c).endswith(".py")), cmd[0])), (r.stderr or r.stdout)[-1500:]))
    return r.stdout


def prep_line(o, video):
    """prep_take.py's "PREP fps width height" line; a file Blender could not read as a video has none"""
    m = re.search(r"PREP [\d.]+ \d+ \d+", o)
    if not m: sys.exit("PLAN This file is not a video I can read: %s. A take is an .mp4 from the takes folder." % os.path.basename(video))
    return m.group(0)


# ---- 1. frames and audio
prep = os.path.join(work, "prep.txt")
if not fresh(prep):
    print("PLAN reading frames and audio...", flush=True)
    o = run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(HERE, "prep_take.py"), "--", take, work])
    open(prep, "w").write(prep_line(o, take))
fps, take_w, take_h = [float(v) for v in open(prep).read().split()[1:4]]
frames = sorted(glob.glob(os.path.join(work, "frames", "*.jpg")))
# (Blender "opens" anything: a text file named .mp4 comes back as one 256x256 frame and a fraction of a second of sound)
if len(frames) < 2 or not (fps > 0 and take_w > 0 and take_h > 0) or os.path.getsize(os.path.join(work, "audio16k.wav")) < 16000:
    os.replace(prep, prep + ".bad")
    sys.exit("PLAN This file is not a video I can read: %s. A take is an .mp4 from the takes folder." % os.path.basename(take))

# ---- 2. face track
face_json = os.path.join(work, "face.json")
if not fresh(face_json):
    print("PLAN finding your face in %d frames..." % len(frames), flush=True)
    run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"),
         os.path.join(work, "frames"), face_json])
faces = json.load(open(face_json, encoding="utf-8-sig"))

# the real picture inside the frame: this camera records 4:3 with black bars at the sides
from PIL import Image
import numpy as np


def picture_area(frames, full_w):
    """(picture box in take pixels, scale from the small frames to the take)"""
    sample = [np.asarray(Image.open(f).convert("L"), dtype=np.float32) for f in frames[::max(1, len(frames) // 8)]]
    k = full_w / sample[0].shape[1]
    col = np.max([s.mean(axis=0) for s in sample], axis=0)
    row = np.max([s.mean(axis=1) for s in sample], axis=0)
    lit_c = np.where(col > 6)[0]; lit_r = np.where(row > 6)[0]
    if len(lit_c) == 0 or len(lit_r) == 0:
        return [0, 0, int(full_w), int(sample[0].shape[0] * k)], k
    return [int(lit_c[0] * k) + 4, int(lit_r[0] * k), int((lit_c[-1] + 1) * k) - 4, int((lit_r[-1] + 1) * k)], k


picture, k = picture_area(frames, take_w)
k_small = k
print("PLAN the camera's picture fills %.0f%% of the frame%s" % (100.0 * (picture[2] - picture[0]) * (picture[3] - picture[1]) / max(1.0, take_w * take_h),
      " (black bars left out)" if (picture[2] - picture[0]) * (picture[3] - picture[1]) < 0.97 * take_w * take_h else ""))


# ---- 2a. a hand at the face. A shot must not begin on one.
# Skin-coloured picture just under the chin, where there is normally neck and shirt: when it jumps over what is
# usual around that time, a hand is there.
def hands_at_face():
    rows = []
    for f in faces:
        fp = os.path.join(work, "frames", "%04d.jpg" % f["f"])
        if not os.path.exists(fp): continue
        im = np.asarray(Image.open(fp).convert("RGB"), np.float32)
        x, y, w, h = [int(f[c]) for c in "xywh"]
        ck = im[y + int(.45 * h):y + int(.7 * h), x + int(.15 * w):x + int(.85 * w)].reshape(-1, 3)
        reg = im[y + int(.8 * h):y + int(1.5 * h), max(0, x - int(.15 * w)):x + int(1.15 * w)].reshape(-1, 3)
        if len(ck) < 20 or len(reg) < 50: continue
        m = np.median(ck, 0); sm_ = reg.sum(1) + 1
        d = np.abs(reg / sm_[:, None] - m / m.sum()).sum(1)
        rows.append(((f["f"] - 1) / fps, float(((d < 0.05) & (sm_ > 0.6 * m.sum()) & (sm_ < 1.5 * m.sum())).mean())))
    if len(rows) < 40: return []
    t = np.array([r[0] for r in rows]); v = np.array([r[1] for r in rows])
    usual = np.array([np.median(v[(t > ti - 20) & (t < ti + 20)]) for ti in t])
    return [float(ti) for ti, vi, ui in zip(t, v, usual) if vi > ui + 0.10]


hand_cache = os.path.join(work, "hands.json")
if fresh(hand_cache): HANDS = json.load(open(hand_cache))
else:
    HANDS = hands_at_face(); json.dump(HANDS, open(hand_cache, "w"))
hand_at = lambda t: any(t - 0.3 <= h <= t + 1.2 for h in HANDS)
print("PLAN a hand at your face in %d of the frames looked at" % len(HANDS))

NOT_MEASURED = []                       # [code, why]: what could not be measured. It is said, never passed off as a zero
# ---- 2b. the second camera, if this take has one
cam2 = None
cam2_file = os.path.join(os.path.dirname(take), "cam2", re.sub(r"_BAD$", "", base) + ".mp4")
if os.path.exists(cam2_file):
    import wave
    work2 = os.path.join(work, "cam2"); os.makedirs(work2, exist_ok=True)
    fresh2 = lambda p: os.path.exists(p) and os.path.getmtime(p) >= os.path.getmtime(cam2_file) and not a.redo
    prep2 = os.path.join(work2, "prep.txt")
    if not fresh2(prep2):
        print("PLAN reading the second camera...", flush=True)
        o = run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(HERE, "prep_take.py"), "--", cam2_file, work2])
        open(prep2, "w").write(prep_line(o, cam2_file))
    fps2, w2, h2 = [float(v) for v in open(prep2).read().split()[1:4]]
    frames2 = sorted(glob.glob(os.path.join(work2, "frames", "*.jpg")))
    face2_json = os.path.join(work2, "face.json")
    if not fresh2(face2_json):
        run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"),
             os.path.join(work2, "frames"), face2_json])
    faces2 = json.load(open(face2_json, encoding="utf-8-sig"))
    picture2, k2 = picture_area(frames2, w2)

    # line the two files up by their sound: the same mic is in both, so the match is exact
    def wav16(p):
        w = wave.open(p); x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32); w.close(); return x
    LAG = cam2_delay.on_the_clock(cam2_file, os.path.join(work2, "audio16k.wav")) or sound_lag(*(wav16(os.path.join(w_, "audio16k.wav")) for w_ in (work, work2)))
    lag = LAG["lag"] or 0.0          # a moment at take time t is at t - lag in the second file
    if LAG["lag"] is None:
        NOT_MEASURED.append(["lip_sync", "when the second camera started could not be measured: its sound does not match the take's. Its shots are left out"])
        print("PLAN warning: the two cameras' sound does not match (%.2f): when the second camera started could not be measured, so none of its picture is used" % LAG["peak"], flush=True)
    else:
        print("PLAN the second camera was lined up with the take by the computer's clock while it recorded. Your face is found in %d of its %d frames looked at" % (len(faces2), len(frames2)) if LAG["by"] == "clock" else "PLAN the second camera started %.2f seconds %s the main one; their %s lines up %s. Your face is found in %d of its %d frames looked at" % (
            abs(lag), "after" if lag >= 0 else "before", LAG["by"], "well" if LAG["peak"] >= 0.5 else "fairly well", len(faces2), len(frames2)))
        if abs(LAG["drift"]) > 0.04: print("PLAN the second camera's clock runs %s: %.0f ms over the take. Each shot starts from the lag measured near it" % ("slow" if LAG["drift"] > 0 else "fast", abs(LAG["drift"]) * 1000))
    spans, guessed = [], False
    info = os.path.splitext(cam2_file)[0] + ".json"
    if os.path.exists(info):
        try: spans = [[float(v[0]), float(v[1])] for v in json.load(open(info, encoding="utf-8-sig")).get("spans", [])]
        except (ValueError, KeyError, TypeError): spans = []
    if not spans and faces2 and LAG["by"] != "clock":       # (the Studio's own takes: only what was marked)
        # no lines were marked: use the stretches where the face is clearly bigger than usual in the second camera
        # (leaning toward it), at least 2 s long
        t2 = np.array([(f["f"] - 1) / fps2 + lag for f in faces2]); hh = np.array([f["h"] for f in faces2], dtype=float)
        big = hh > np.percentile(hh, 25) * 1.3
        i = 0
        while i < len(big):
            if big[i]:
                j = i
                while j + 1 < len(big) and (big[j + 1] or (j + 2 < len(big) and big[j + 2])) and t2[j + 1] - t2[j] < 1.6: j += 1
                if t2[j] - t2[i] >= 2.0: spans.append([float(t2[i]), float(t2[j])])
                i = j + 1
            else:
                i += 1
        guessed = bool(spans)
    if LAG["lag"] is None: spans = []
    # the two cameras see colour differently: one gain per channel brings the second camera's skin to the main one's
    # Measured where he faces each camera: the main one outside the second camera's stretches, the second inside them.
    color2 = cam2_match.measure((frames, faces, fps, 0.0), (frames2, faces2, fps2, lag), spans)
    for line_ in cam2_match.said(color2): print(line_, flush=True)
    cam2 = {"file": cam2_file, **color2, "lag": round(lag, 3), "fps": fps2, "size": [int(w2), int(h2)], "picture": picture2,
            "rate": [exact_rate(fps2).numerator, exact_rate(fps2).denominator], "lag_measured": LAG["lag"] is not None, "lag_by": LAG["by"], "lag_map": LAG["map"], "drift": LAG["drift"],
            "spans": spans, "spans_from": "leaning in (guessed)" if guessed else "script marks"}

# ---- 3. words, trim and subtitles
script = a.script
if not script:
    stem = re.sub(r"_take_?\d+$", "", base)
    script = os.path.join(os.path.dirname(os.path.dirname(take)), stem + ".txt")
words_json = os.path.join(work, "words.json")
srt = os.path.join(out, base + ".srt")
if not fresh(words_json) or not os.path.exists(srt):
    from_speech = False
    if not os.path.exists(script):
        if a.script: sys.exit("PLAN no script at %s (give --script)" % script)
        # a free take (no script was read): the captions come from what was said
        script = os.path.join(out, base + "_transcript.txt"); from_speech = not os.path.exists(script)
    print("PLAN writing down what you said (Whisper)..." if from_speech else "PLAN timing the script's words (Whisper)...", flush=True)
    tts = next((c for c in (os.environ.get("TELEPROMPTER_TTS", ""), os.path.join(HERE, "tts"), os.path.join(HERE, "..", "tts"),
                            os.path.join(HERE, "..", "Blender", "tts")) if c and os.path.exists(os.path.join(c, "hf-cache"))), None)
    env = dict(os.environ, HF_HUB_OFFLINE="1")
    if tts: env["HF_HOME"] = os.path.abspath(os.path.join(tts, "hf-cache"))
    cmd = [sys.executable, os.path.join(HERE, "take_srt.py"), "--wav", os.path.join(work, "audio16k.wav"),
           "--script", script, "--out", srt, "--words-out", words_json]
    cmd += ["--auto-trim", "--lead", str(a.lead), "--hold", str(a.hold)]      # the subtitles' times are take times minus the trim start, set again below
    if from_speech: cmd += ["--from-speech"]
    run(cmd, env)
wd = json.load(open(words_json, encoding="utf-8"))
words = wd["words"] or sys.exit("PLAN no speech was found in this take, so there is nothing to edit by. Check that its sound was recorded: %s" % os.path.basename(take))
words = [w for w in words if any(c.isalnum() or c in align_words.SIGNS for c in w["w"])] or words      # a dash on its own is not spoken
if wd.get("timing_note"): print("PLAN " + wd["timing_note"], flush=True)

# ---- 3b. the sound itself: where the voice is and where it is silent. Word times from Whisper are good for where a
# word starts and poor for where it ends (and wrong where Whisper lost the thread), so pauses are never taken from them.
import wave as _wave
import align_words, voice_spans, jump_look, pickup_match


def voice_pauses(wav):
    """(the silences in a 16 kHz wav as (t0, t1), its length in seconds)"""
    _w = _wave.open(wav); _x = np.frombuffer(_w.readframes(_w.getnframes()), "<i2").astype(np.float32) / 32768
    _sr = _w.getframerate(); _w.close()
    _n = _sr // 100
    _l = 20 * np.log10(np.sqrt((_x[:len(_x) // _n * _n].reshape(-1, _n) ** 2).mean(axis=1)) + 1e-7)
    _floor, _top = sound_range(_l)          # a muted stretch is a pause, but it is not the room's noise
    _on = _l > _floor + 0.35 * (_top - _floor)
    _runs, i = [], 0
    while i < len(_on):
        j = i
        while j < len(_on) and _on[j] == _on[i]: j += 1
        _runs.append([bool(_on[i]), i * 0.01, j * 0.01]); i = j
    _m = []
    for s_, t0_, t1_ in _runs:              # a 120 ms dip is a consonant, a 40 ms blip is not a word
        if _m and (s_ == _m[-1][0] or (not s_ and t1_ - t0_ < 0.12) or (s_ and t1_ - t0_ < 0.04)): _m[-1][2] = t1_
        else: _m.append([s_, t0_, t1_])
    return [(t0_, t1_) for s_, t0_, t1_ in _m if not s_], len(_x) / _sr


def voice_of(folder, quiet, is_fresh):
    """where someone speaks in the sound in this folder: its voice.json, made when it is missing"""
    p = os.path.join(folder, "voice.json")
    try:
        if is_fresh(p):
            v_ = json.load(open(p, encoding="utf-8"))
            if v_["by"] == "silero": return v_
    except (OSError, ValueError, KeyError, TypeError): pass
    v_ = voice_spans.find(os.path.join(folder, "audio16k.wav"), quiet)
    with open(p + ".new", "w", encoding="utf-8") as f_: json.dump(v_, f_)
    os.replace(p + ".new", p)
    return v_


pauses, take_len = voice_pauses(os.path.join(work, "audio16k.wav"))
# speech too quiet for the level to show is still speech: a pause is one only when the voice detector and the words agree
VOICE = voice_of(work, pauses, fresh)
if VOICE["by"] != "silero": NOT_MEASURED.append(["other", "very quiet speech could not be looked for (the voice detector did not run): pauses were judged by loudness alone"])
LEVEL_PAUSES = pauses; pauses = voice_spans.sure_pauses(pauses, VOICE["spans"] if VOICE["by"] == "silero" else [], words, voice_spans.over_room(voice_spans.read_wav(os.path.join(work, "audio16k.wav"))))
_kept = sum(b_ - a_ for a_, b_ in LEVEL_PAUSES) - sum(b_ - a_ for a_, b_ in pauses)
if _kept > 0.1: print("PLAN %.1f s of very quiet speech was found inside pauses: it is not touched" % _kept, flush=True)
# the first and last word, by the voice: the silence that ends at the first word and the one that starts after the last
lead_p = [p for p in pauses if p[1] <= words[0]["t0"] + 0.3]
tail_p = [p for p in pauses if p[0] >= words[-1]["t0"] + 0.1]
voice0 = lead_p[-1][1] if lead_p else words[0]["t0"]
voice1 = tail_p[0][0] if tail_p else min(take_len, words[-1]["t1"])
CALM = 8.0                              # seconds: changes of size closer together than this feel restless
FRAME = lambda t: on_frame(t, fps)      # a cut can only fall on a frame of the take
start = a.start if a.start is not None else round(max(0.0, voice0 - a.lead), 2)
end = a.end if a.end is not None else round(min(take_len, voice1 + a.hold), 2)
start, end = FRAME(start), FRAME(end)


def unsure(t, side):
    """The word that forbids a cut at t: one whose edge there nobody may cut on without listening first, or one that was
    never heard (its place is a guess, so it may be spoken right here). side 1: the edge at its end counts, 0: at its start"""
    for w in words:
        if w["t1"] < t - 1 or w["t0"] > t + 1: continue
        if w.get("from") == "script" and w["t0"] - NEAR <= t <= w["t1"] + NEAR: return w
        ok = w["edge_ok"][side] if isinstance(w.get("edge_ok"), list) and len(w["edge_ok"]) == 2 else w.get("cut_ok", True)
        if ok is False and abs(w["t1" if side else "t0"] - t) < NEAR: return w
    return None


def hidden_in(c0, c1):
    """a script word nobody heard, whose guessed place is in here"""
    return next((w for w in words if w.get("from") == "script" and w["t0"] < c1 and w["t1"] > c0), None)


NEAR, WORD_EDGE = 0.15, 0.04            # seconds: how near a word counts; how far an asked cut moves to a measured word edge
LEFT_ALONE = []                         # [t0, t1, why]: not cut, for the person to listen to


def to_word_edge(t):
    """an asked cut that lands a hair inside a word whose edges were measured moves to that edge"""
    for w in words:
        if w.get("from") == "aligned" and w["t0"] < t < w["t1"] and w.get("cut_ok") is not False:
            if min(t - w["t0"], w["t1"] - t) <= WORD_EDGE: return w["t0"] if t - w["t0"] <= w["t1"] - t else w["t1"]
    return t

cuts = []                               # [c0, c1, why]
for part in (a.cut.split(",") if a.cut else []):
    c0, c1 = sorted(float(v) for v in part.strip().split("-"))
    c0, c1 = to_word_edge(c0), to_word_edge(c1)
    if start < c1 and c0 < end: cuts.append([max(c0, start), min(c1, end), "asked"])

# ---- 3c. pickups: a stretch of the take replaced by the same words from another recording (a line read again later).
# The stretch is cut out of the take and the pickup's stretch goes in its place, as its own shot (a change of size
# either side, like every jump cut). The pickup is found by its words unless its seconds are given.
pickups = []
_norm = lambda w: re.sub(r"[^\w']", "", unicodedata.normalize("NFKD", w.lower().replace("\u2019", "'")))      # any alphabet: with a to z alone every Russian word was the same empty one
for spec in a.pickup:
    m_ = re.match(r"\s*([\d.]+)-([\d.]+)=(.+?)(?:@([\d.]+)-([\d.]+))?\s*$", spec)
    if not m_: sys.exit('PLAN --pickup wants t0-t1=<file.mp4>[@p0-p1], got "%s"' % spec)
    t0p, t1p = round(float(m_.group(1)), 2), round(float(m_.group(2)), 2)
    pfile = os.path.abspath(m_.group(3).strip('"'))
    if not os.path.exists(pfile): sys.exit("PLAN pickup file not found: " + pfile)
    if not (start < t0p < t1p < end): sys.exit("PLAN pickup %.2f-%.2f is not inside the take's %.2f-%.2f" % (t0p, t1p, start, end))
    if any(t0p < c[1] and c[0] < t1p for c in cuts):
        sys.exit("PLAN pickup %.2f-%.2f overlaps a cut or another pickup" % (t0p, t1p))
    pbase = os.path.splitext(os.path.basename(pfile))[0]
    wkp = os.path.join(work, "pick_" + pbase); os.makedirs(wkp, exist_ok=True)
    freshp = lambda p, pfile=pfile: os.path.exists(p) and os.path.getmtime(p) >= os.path.getmtime(pfile) and not a.redo
    if not freshp(os.path.join(wkp, "prep.txt")):
        print("PLAN reading the pickup %s..." % os.path.basename(pfile), flush=True)
        o = run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(HERE, "prep_take.py"), "--", pfile, wkp])
        open(os.path.join(wkp, "prep.txt"), "w").write(prep_line(o, pfile))
    fpsp, wp, hp = [float(v) for v in open(os.path.join(wkp, "prep.txt")).read().split()[1:4]]
    framesp = sorted(glob.glob(os.path.join(wkp, "frames", "*.jpg")))
    if not freshp(os.path.join(wkp, "face.json")):
        run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"),
             os.path.join(wkp, "frames"), os.path.join(wkp, "face.json")])
    facesp = json.load(open(os.path.join(wkp, "face.json"), encoding="utf-8-sig"))
    picturep, kp = picture_area(framesp, wp)
    wjp = os.path.join(wkp, "words.json")
    if not freshp(wjp):
        print("PLAN writing down what the pickup says (Whisper)...", flush=True)
        tr = os.path.join(wkp, "transcript.txt")
        tts = next((c for c in (os.environ.get("TELEPROMPTER_TTS", ""), os.path.join(HERE, "tts"), os.path.join(HERE, "..", "tts"),
                                os.path.join(HERE, "..", "Blender", "tts")) if c and os.path.exists(os.path.join(c, "hf-cache"))), None)
        env = dict(os.environ, HF_HUB_OFFLINE="1")
        if tts: env["HF_HOME"] = os.path.abspath(os.path.join(tts, "hf-cache"))
        run([sys.executable, os.path.join(HERE, "take_srt.py"), "--wav", os.path.join(wkp, "audio16k.wav"), "--script", tr,
             "--out", os.path.join(wkp, "pickup.srt"), "--words-out", wjp] + ([] if os.path.exists(tr) else ["--from-speech"]), env)
    pw_all = json.load(open(wjp, encoding="utf-8"))["words"]
    pausesp, lenp = voice_pauses(os.path.join(wkp, "audio16k.wav"))
    voicep = voice_of(wkp, pausesp, freshp); pausesp = voice_spans.sure_pauses(pausesp, voicep["spans"] if voicep["by"] == "silero" else [], pw_all, voice_spans.over_room(voice_spans.read_wav(os.path.join(wkp, "audio16k.wav"))))
    tw = [w for w in words if t0p - 0.05 <= w["t0"] < t1p]
    if not tw: sys.exit("PLAN pickup %.2f-%.2f: no script words are spoken in that stretch of the take" % (t0p, t1p))
    given = (float(m_.group(4)), float(m_.group(5))) if m_.group(4) else None
    pw = [w for w in pw_all if not given or given[0] - 0.05 <= w["t0"] < given[1]]
    pairs = [(tw[i_], pw[j_], j_) for i_, j_ in pickup_match.best_reading([_norm(w["w"]) for w in tw], [_norm(w["w"]) for w in pw])]
    if given and len(pairs) < max(1, int(0.6 * len(tw) + 0.5)):
        # the seconds were given: trusted. The captions keep the script's words, spread evenly over the pickup.
        print('PLAN warning: pickup %.2f-%.2f: %s says "%s" there, where the take has "%s". Used as asked; check the captions' % (
            t0p, t1p, os.path.basename(pfile), " ".join(w["w"] for w in pw[:30]), " ".join(w["w"] for w in tw)))
        pairs = []
    elif len(pairs) < max(1, int(0.6 * len(tw) + 0.5)):
        sys.exit('PLAN pickup %.2f-%.2f: the words "%s" were not found in %s (it says: "%s"). Give the seconds: ...=%s@p0-p1' % (
            t0p, t1p, " ".join(w["w"] for w in tw), os.path.basename(pfile), " ".join(w["w"] for w in pw[:40]), os.path.basename(pfile)))
    if given: p0p, p1p = given
    else:
        (ta, pa, ja), (tb, pb_, jb) = pairs[0], pairs[-1]
        # the same breath before and after the words as the take had, but never into the pickup's neighbouring words,
        # and never inside the voice (Whisper's word ends are poor: the sound itself says where the voice stops)
        p0p = pa["t0"] - (ta["t0"] - t0p); p1p = pb_["t1"] + max(0.0, t1p - tb["t1"])
        v0 = max([q[1] for q in pausesp if q[1] <= pa["t0"] + 0.3] or [pa["t0"]])
        v1 = min([q[0] for q in pausesp if q[0] >= pb_["t0"] + 0.1] or [pb_["t1"]])
        p0p, p1p = min(p0p, v0 - 0.10), max(p1p, v1 + 0.12)
        if ja > 0: p0p = max(p0p, min(pw[ja - 1]["t1"] + 0.05, v0 - 0.05))
        if jb + 1 < len(pw): p1p = min(p1p, max(pw[jb + 1]["t0"] - 0.08, v1 + 0.05))
    p0p, p1p = FRAME(max(0.0, p0p)), FRAME(min(lenp, p1p))      # (edit_take.py places both on the edit's frames)
    if p1p - p0p < 0.3: sys.exit("PLAN pickup %.2f-%.2f: the stretch found in the pickup is too short (%.2f-%.2f)" % (t0p, t1p, p0p, p1p))
    clipped_ = []                         # the check says it too (qa_edit.py): a join inside a word leaves a piece of the old word
    for t_, nm in ((t0p, "starts"), (t1p, "ends")):
        if not any(q0 - 0.05 <= t_ <= q1 + 0.05 for q0, q1 in pauses):
            clipped_.append([nm, t_])
            print("PLAN warning: the pickup %s at %.2f s of the take, in the middle of a word (the voice is not silent there): a piece of the old word may be heard. Move that end into a pause" % (nm, t_))
    amap = [[round(x["t0"], 3), round(y["t0"], 3)] for x, y, _ in pairs if t0p < x["t0"] < t1p and p0p < y["t0"] < p1p]
    amap = [q for n, q in enumerate(amap) if n == 0 or (q[0] > amap[n - 1][0] and q[1] > amap[n - 1][1])]
    inside = [f for f in facesp if p0p <= (f["f"] - 1) / fpsp <= p1p] or \
        sorted(facesp, key=lambda f: abs((f["f"] - 1) / fpsp - (p0p + p1p) / 2))[:5]
    if inside:
        face_p = [round(float(np.median([(f["x"] + f["w"] / 2) * kp for f in inside]))), round(float(np.median([(f["y"] + f["h"] / 2) * kp for f in inside]))),
                  round(float(np.median([f["h"] * kp for f in inside])))]
    else: face_p = [round((picturep[0] + picturep[2]) / 2), round(picturep[1] + (picturep[3] - picturep[1]) * 0.42), round((picturep[3] - picturep[1]) * 0.3)]
    if abs(fpsp - fps) > 0.01: print("PLAN the pickup is %g frames a second, the take %g: its pictures are taken by their time" % (fpsp, fps))
    pickups.append({"file": pfile, "t0": t0p, "t1": t1p, "p0": p0p, "p1": p1p, "fps": fpsp, "size": [int(wp), int(hp)], "picture": picturep,
                    "picture_late": 0.0, "map": amap, "face": face_p, "words": "%d of %d" % (len(pairs), len(tw)), "in_word": clipped_,
                    "_work": wkp, "_faces": facesp, "_k": kp, "_pw": pw_all, "_fresh": freshp, "_voice": voicep["spans"], "_seen": bool(inside)})
    cuts.append([t0p, t1p, "pickup"])
    print('PLAN pickup: take %.2f-%.2f (%.2f s, "%s") <- %s %.2f-%.2f (%.2f s, %d of %d words matched)' % (
        t0p, t1p, t1p - t0p, " ".join(w["w"] for w in tw)[:60], os.path.basename(pfile), p0p, p1p, p1p - p0p, len(pairs), len(tw)))


def word_before(t):
    prev = [w for w in words if w["t0"] < t + 0.02]
    return prev[-1]["w"] if prev else ""


def overlaps(c0, c1):
    return any(c0 < k1 and k0 < c1 for k0, k1, _ in cuts)


# dead air: a pause clearly longer than natural is tightened to natural (sentence 0.65 s, comma 0.40 s, inside a
# phrase 0.25 s). The cut comes out of the middle of the silence and is hidden under a change of shot.
# A pause he holds on purpose stays: only one a full second over natural goes. The longest go first, and none is
# taken if it would leave a stretch under --min-piece between two cuts (a flurry of short shots is worse than a pause).
# a line he started again (take_srt found it: the same words twice where the script has them once). The first try
# goes, from the silence before it to the silence before the second, and the pause left is a natural one.
restarts = wd.get("restarts") or []
for r0, r1, _txt in restarts:
    if r1 <= start or r0 >= end: continue
    keep = 0.65 if word_before(r0 - 0.05)[-1:] in ".?!" else 0.45
    pa = [p for p in pauses if abs(p[1] - r0) <= 0.5]; pb = [p for p in pauses if abs(p[1] - r1) <= 0.6]
    c0, c1 = r0 - 0.03, r1 - 0.03
    if pa:
        p = min(pa, key=lambda p: abs(p[1] - r0)); c0 = p[0] + min(keep, p[1] - p[0]) * 0.45
    if pb:
        p = min(pb, key=lambda p: abs(p[1] - r1)); c1 = p[1] - min(keep, p[1] - p[0]) * 0.55
    c0, c1 = round(max(c0, start), 2), round(min(c1, end), 2)
    _w = unsure(c0, 1) or unsure(c1, 0)
    if c1 - c0 > 0.3 and _w:
        LEFT_ALONE.append([c0, c1, "a line was started again, but where \"%s\" is spoken is not certain" % _w["w"]])
        print("PLAN a line was started again at %.2f s, but it is left in: where \"%s\" is spoken is not certain. Listen, and cut it yourself: --cut %.2f-%.2f" % (r0, _w["w"], c0, c1))
    elif c1 - c0 > 0.3:
        cuts.append([c0, c1, "restart"])
        print("PLAN a line was started again: the first try is cut out (%.2f-%.2f s of the take): \"%s\"" % (c0, c1, _txt[:80]))

dead = []
if a.pauses != "keep":
    # inside a phrase a pause is his delivery: a cut there is a jump cut in the middle of a thought (review, Dec 5).
    # Only dead air is taken out of a phrase (voice_spans.RULES holds the lengths).
    for p0, p1 in pauses:
        if p0 <= voice0 or p1 >= voice1: continue
        cut_ = voice_spans.tighten(p0, p1, word_before(p0)[-1:], a.pauses, a.slack if a.pauses == "tidy" else None)
        if not cut_: continue
        _w = unsure(cut_[0], 1) or unsure(cut_[1], 0) or hidden_in(*cut_[:2])
        if _w: LEFT_ALONE.append([cut_[0], cut_[1], "a long pause, but where \"%s\" is spoken is not certain" % _w["w"]]); continue
        dead.append((cut_[2], cut_[0], cut_[1], p1 - p0))
if a.pauses == "tighter": a.min_piece = min(a.min_piece, voice_spans.RULES["tighter"]["piece"])

# ---- 3c2. what the second camera's own notes add, and its contrast beside the main one (cam2_match.py)
BESIDE2 = cam2_delay.about(cam2_file) if cam2 and cam2["lag_by"] == "clock" else {}
_off = cam2_delay.number((BESIDE2.get("clock") or {}).get("error_ms")) or 0
if _off > 60 and cam2["spans"]: NOT_MEASURED.append(["lip_sync", "second camera: its pictures came unevenly, so its sync can be off by about %.0f ms in places" % _off])
if BESIDE2 and not cam2["spans"]: print("PLAN no line is marked for the second camera, so the whole video uses the main one")
if BESIDE2:
    def shades(fl, folder, rate, inside):
        """the anchors of up to 40 frames where he faces this camera"""
        use = [f for f in fl if any(s0 + 1.5 <= (f["f"] - 1) / rate + (cam2["lag"] if inside else 0.0) <= s1 - 1.0 for s0, s1 in cam2["spans"]) == inside
               and os.path.isfile(os.path.join(folder, "frames", "%04d.jpg" % f["f"]))]
        return [cam2_match.anchors(Image.open(os.path.join(folder, "frames", "%04d.jpg" % f["f"])).convert("RGB"), f) for f in use[::max(1, len(use) // 40)]]
    if cam2["spans"] and cam2["match"] != [1.0, 1.0, 1.0]:
        c_ = cam2_match.contrast(shades(faces, work, fps, False), shades(faces2, work2, fps2, True), cam2["match"])
        if c_["c"] != 1.0:
            cam2["contrast"] = dict(c_, pivot_linear=[round(p_ ** 2.2, 5) for p_ in c_["pivot"]])
            print("PLAN the second camera's contrast was matched too (x%.2f, from the skin and the %s)" % (c_["c"], " and the ".join(n_ for n_ in c_["by"] if "_" not in n_)))

def lag_at(t):
    """how far behind the take's clock the second camera's file is at take second t: its clock may run apart"""
    if abs(cam2["drift"]) <= 0.02: return cam2["lag"]
    return float(np.interp(t, [q_[0] for q_ in cam2["lag_map"]], [q_[1] for q_ in cam2["lag_map"]]))


if cam2 and cam2["lag_measured"]:
    cam2["drift_measured"] = LAG["drift_measured"]
    if not LAG["drift_measured"] and take_len > 180:        # (in three minutes two clocks part by less than a frame)
        NOT_MEASURED.append(["lip_sync", "when the second camera's picture belongs could be measured at its start only: its clock may run apart from the main one's. Watch its last shots"])
        print("PLAN warning: whether the second camera's clock keeps step with the main one's could not be measured. Watch its last shots", flush=True)

# ---- 3d. lip sync, before the shots: which frames meet at a cut depends on it. A webcam's picture can sit half a second
# behind the sound and nothing in the file says so (one webcam's picture did; a laptop camera's did not). Measured
# from the lips on words that start with P, B or M.
def lip_sync(video, wk, fcs, f_fps, kk, shift, is_fresh, ws=None, hear=None):
    """seconds this file's picture is late against its sound (None when it cannot be told), and how it was found"""
    res = os.path.join(wk, "sync.json"); r = None
    if is_fresh(res):
        try: r = json.load(open(res, encoding="utf-8"))
        except (OSError, ValueError): pass
        if r and r.get("words", 0) >= 8 and "chance" not in r: r = None      # measured before a reading was tested against chance
    if not r:
        ft = np.array([(f["f"] - 1) / f_fps for f in fcs]) if fcs else np.array([])
        ev = []
        for x in (words if ws is None else ws):
            if x["w"][:1].lower() not in "pbm" or x.get("from") == "script" or not len(ft): continue      # (a word placed by guess says nothing)
            t = x["t0"] - shift; i = int(np.argmin(np.abs(ft - t)))
            if abs(ft[i] - t) > 1.0: continue
            f = fcs[i]; ev.append([round(t, 3), (f["x"] + f["w"] / 2) * kk, (f["y"] + f["h"] * 0.78) * kk, f["h"] * 0.75 * kk])
        json.dump(ev, open(os.path.join(wk, "sync_events.json"), "w"))
        run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(HERE, "lip_sync.py"), "--", "--video", video,
             "--events", os.path.join(wk, "sync_events.json"), "--out", res, "--sheet", os.path.join(wk, "sync_lips.jpg"), *(["--sound", hear] if hear else [])])
        r = json.load(open(res, encoding="utf-8"))
    return r["late"], r

def compare_heads(most=10):
    """cameras_say()'s answer: how much later the second camera shows the same head movement"""
    cs = os.path.join(work2, "camsync.json"); csw = os.path.join(work2, "camsync_windows.json")
    f1t = np.array([(f["f"] - 1) / fps for f in faces]); f2t = np.array([(f["f"] - 1) / fps2 for f in faces2]); wins = []
    for t in np.linspace(start + 5, end - 25, most) if end - start > 30 else []:
        t2_ = t - lag_at(t); i, j = int(np.argmin(np.abs(f1t - (t + 8)))), int(np.argmin(np.abs(f2t - (t2_ + 8))))
        if abs(f1t[i] - (t + 8)) > 2 or abs(f2t[j] - (t2_ + 8)) > 2: continue
        fa, fb = faces[i], faces2[j]
        wins.append([round(float(t), 3), round(float(t2_), 3),
                     float(fa["x"] + fa["w"] / 2) * k_small, float(fa["y"] + fa["h"] / 2) * k_small, fa["h"] * 1.5 * k_small,
                     float(fb["x"] + fb["w"] / 2) * k2, float(fb["y"] + fb["h"] / 2) * k2, fb["h"] * 1.5 * k2])
    try: same_ = fresh2(cs) and json.load(open(csw)) == wins
    except (OSError, ValueError): same_ = False
    if not same_:
        json.dump(wins, open(csw, "w"))
        run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(HERE, "cam_sync.py"), "--", "--a", take, "--b", cam2["file"],
             "--windows", csw, "--out", cs])
    return cameras_say(json.load(open(cs, encoding="utf-8"))["each"])


sync_note, late_known = [], False
if not a.no_sync:
    print("PLAN checking the lips against the sound...", flush=True)
    late, r = lip_sync(take, work, faces, fps, k_small, 0.0, fresh)
    if late is None: sync_note.append("main camera: lip sync could not be measured (%d words, clarity %.1f): left as recorded" % (r["words"], r["depth"]))
    else: sync_note.append("main camera: the picture was %+.0f ms %s the sound (%d words): corrected" % (late * 1000, "behind" if late > 0 else "ahead of", r["words"]))
    late_known = late is not None
    if not late_known: NOT_MEASURED.append(["lip_sync", sync_note[-1]])
    picture_late = round((late or 0.0) + LATE_ADD.get(1, 0.0), 3)
    if LATE_ADD.get(1): sync_note.append("main camera: %+.0f ms more, from the check of the finished video" % (LATE_ADD[1] * 1000))
    if cam2 and cam2["lag_by"] == "clock":
        # the Studio's own second camera: its lips, and always its head movement beside them; then a flash (cam2_delay.py)
        if cam2["spans"]:
            late2, r2 = lip_sync(cam2["file"], work2, faces2, fps2, k2, 0.0, fresh2, hear=os.path.join(work, "audio16k.wav"))
            head_ = cam2_delay.head(compare_heads(5 if late2 is not None else 10)) if faces and faces2 and end - start >= 35 else None
            d_ = cam2_delay.choose(late, late2, r2, head_, BESIDE2.get("delay"))
            cam2.update(picture_late=round(d_["late"] + LATE_ADD.get(2, 0.0), 3), picture_late_measured=d_["measured"], picture_late_how=d_["how"])
            sync_note.append(d_["note"])
            if d_["why"]: NOT_MEASURED.append(["lip_sync", d_["why"]])
            if LATE_ADD.get(2): sync_note.append("second camera: %+.0f ms more, from the check of the finished video" % (LATE_ADD[2] * 1000))
    elif cam2 and cam2["lag_measured"]:
        late2, r2 = lip_sync(cam2["file"], work2, faces2, fps2, k2, cam2["lag"], fresh2)
        if late2 is None and late is not None and faces2:
            # his mouth is too small or too turned in the second camera to read. Both cameras see the same head move:
            # compare the two pictures, with the sound lined up (cam_sync.py), and carry the main camera's figure over.
            c = compare_heads()
            if c["b_after_a"] is not None and abs(late + c["b_after_a"]) <= 0.9:
                late2 = round(late + c["b_after_a"], 3)
                sync_note.append("second camera: the picture was %+.0f ms %s the sound (its head movement against the main camera's, %d stretches): corrected" % (
                    late2 * 1000, "behind" if late2 > 0 else "ahead of", c["windows"]))
                cam2["picture_late"] = late2
                for s_ in sync_note: print("PLAN " + s_, flush=True)
                sync_note_done = True
        if late2 is None: sync_note.append("second camera: lip sync could not be measured (%d words, clarity %.1f): left as recorded" % (r2["words"], r2["depth"]))
        elif cam2.get("picture_late") == late2 and "sync_note_done" in dir(): pass
        else: sync_note.append("second camera: the picture was %+.0f ms %s the sound (%d words): corrected" % (late2 * 1000, "behind" if late2 > 0 else "ahead of", r2["words"]))
        cam2["picture_late"] = round((late2 or 0.0) + LATE_ADD.get(2, 0.0), 3); cam2["picture_late_measured"] = late2 is not None
        if late2 is None: NOT_MEASURED.append(["lip_sync", sync_note[-1]])
        if LATE_ADD.get(2): sync_note.append("second camera: %+.0f ms more, from the check of the finished video" % (LATE_ADD[2] * 1000))
    for n_, pk in enumerate(pickups):
        # the pickup's own lips against its own sound; too few words to tell (a short file): the take's figure, same camera
        latep, rp = lip_sync(pk["file"], pk["_work"], pk["_faces"], pk["fps"], pk["_k"], 0.0, pk["_fresh"], pk["_pw"])
        pk["picture_late"] = picture_late if latep is None else latep; pk["picture_late_from"] = "lips" if latep is not None else "main camera" if late_known else None
        sync_note.append("pickup %d: " % (n_ + 1) + ("lip sync could not be measured in it (%d words): %s" % (rp["words"], "the main camera's %+.0f ms used" % (picture_late * 1000) if late_known else "left as recorded")
                         if latep is None else "the picture was %+.0f ms %s the sound (%d words): corrected" % (latep * 1000, "behind" if latep > 0 else "ahead of", rp["words"])))
    if "sync_note_done" not in dir():
        for s_ in sync_note: print("PLAN " + s_, flush=True)
    elif pickups: print("PLAN " + sync_note[-1], flush=True)
    for n_, pk in enumerate(pickups):
        if pk["picture_late_from"] is None: NOT_MEASURED.append(["lip_sync", "pickup %d: lip sync could not be measured" % (n_ + 1)])
else: picture_late = 0.0

# ---- 3e. each pickup brought to the take around its gap: level, tone, colour, framing (pickup_match.py)
def seen_near(fl, folder, rate, t0, t1, most=8):
    """[(picture, face box)] of up to `most` of the small frames between two seconds of a recording"""
    use = [f for f in fl if t0 <= (f["f"] - 1) / rate <= t1 and os.path.isfile(os.path.join(folder, "frames", "%04d.jpg" % f["f"]))]
    return [(np.asarray(Image.open(os.path.join(folder, "frames", "%04d.jpg" % f["f"])).convert("RGB")), f) for f in use[::max(1, len(use) // most)][:most]]


for n_, pk in enumerate(pickups):
    m_ = pickup_match.sound(voice_spans.read_wav(os.path.join(work, "audio16k.wav")), voice_spans.read_wav(os.path.join(pk["_work"], "audio16k.wav")), 16000,
                            VOICE["spans"], pk["_voice"], (pk["t0"], pk["t1"]), (pk["p0"], pk["p1"]))
    col_ = pickup_match.color(seen_near(faces, work, fps, pk["t0"] - 6, pk["t0"]) + seen_near(faces, work, fps, pk["t1"], pk["t1"] + 6),
                              seen_near(pk["_faces"], pk["_work"], pk["fps"], pk["p0"], pk["p1"]))
    near_ = [f for f in faces if pk["t0"] - 6 <= (f["f"] - 1) / fps <= pk["t0"] or pk["t1"] <= (f["f"] - 1) / fps <= pk["t1"] + 6]
    fr_ = {"frame": None, "poor": []}
    if near_ and pk["_seen"]:
        pk["_near"] = [float(np.median(v_)) * k_small for v_ in zip(*[(f["x"] + f["w"] / 2, f["y"] + f["h"] / 2, f["h"]) for f in near_])]; fr_ = pickup_match.frame(pk["_near"], picture, pk["face"], pk["picture"])
    else: m_["not_measured"].append("framing: no face to compare")
    r_ = exact_rate(pk["fps"])
    pk["match"] = {"gain_db": m_["gain_db"], "eq": m_["eq"], "color": col_["color"], "color_linear": col_["color_linear"], "frame": fr_["frame"], "rate": [r_.numerator, r_.denominator],
                   "poor": m_["poor"] + col_["poor"] + fr_["poor"], "not_measured": m_["not_measured"] + col_["not_measured"]}
    print("PLAN pickup %d matched to the take: level %s, tone %s, color x%.2f x%.2f x%.2f%s" % ((n_ + 1,
        "%+.1f dB" % m_["gain_db"] if m_["gain_db"] is not None else "not measured", ", ".join("%+.1f dB at %d Hz" % (g_, h_) for h_, g_ in m_["eq"]) or "as it is") + tuple(col_["color"]) +
        (". It still differs: " + "; ".join(pk["match"]["poor"]) if pk["match"]["poor"] else "",)), flush=True)
    for w_ in pk["match"]["not_measured"]: NOT_MEASURED.append(["pickup_color" if w_.startswith("color") else "pickup_level" if w_.startswith(("level", "tone")) else "other", "pickup %d, %s" % (n_ + 1, w_)])


# ---- 4. the shot list
def gap_before(i):
    """a cut point in the pause before word i: just ahead of the word, never inside the previous one"""
    t0 = words[i]["t0"]; prev = words[i - 1]["t1"] if i else start
    return round(max(prev, t0 - 0.15), 2)


# the second camera: he turns to it in the silence between two lines. That silence is cut out, so the first camera
# ends on his last word and the second starts just ahead of his first: the turn itself is never shown.
switches = []                            # (time the old camera stops, time the new one starts, camera)
cam2_spans = []
if cam2:
    def switch_at(t):
        i = next((i for i in range(len(words)) if words[i]["t0"] >= t - 0.3), None)
        if i is None: return None
        # the mark is when the prompter moved on, give or take a second: the turn is the silence nearest to it
        # (not the longest: a pause he holds for effect a line later is not the turn)
        near = [p for p in pauses if t - 1.5 <= p[0] <= t + 2.5 and p[1] - p[0] >= 0.45 and p[0] > voice0 and p[1] < voice1]
        if near:
            p0, p1 = min(near, key=lambda p: abs(p[0] - t))
            # the turn is cut out, but the pause between the two lines stays a natural length (0.27 s was a gasp)
            keep = 0.65 if word_before(p0)[-1:] in ".?!" else 0.45
            if p1 - p0 <= keep + 0.1: return (round((p0 + p1) / 2, 2), round((p0 + p1) / 2, 2))
            return (round(p0 + keep * 0.45, 2), round(p1 - keep * 0.55, 2))
        g = gap_before(i) if i else start
        return (g, g)
    # a second-camera mark inside a try that is cut out marks nothing: the line before it and the second try join up
    for r0, r1, _txt in restarts:
        _sp = []
        for s0, s1 in cam2["spans"]:
            if s1 <= r0 or s0 >= r1: _sp.append([s0, s1]); continue
            if s0 < r0: _sp.append([s0, r0])
            if s1 > r1: _sp.append([r1, s1])
        cam2["spans"] = []
        for s in sorted(_sp):
            if cam2["spans"] and abs(cam2["spans"][-1][1] - r0) < 1e-6 and abs(s[0] - r1) < 1e-6: cam2["spans"][-1][1] = s[1]
            else: cam2["spans"].append(s)
    for s0, s1 in cam2["spans"]:
        if s1 <= start or s0 >= end: continue
        into = switch_at(s0) if s0 > start + 0.5 else (start, start)
        back = switch_at(s1) if s1 < voice1 - 0.5 else (end, end)
        if BESIDE2 and into and back:                    # the turn can lie before this camera's first picture or after its last
            c0_, c1_ = cam2_delay.filmed(BESIDE2, s0, s1, cam2.get("picture_late", 0.0))
            if into[1] < c0_: into = (c0_, c0_)
            if back[0] > c1_: back = (c1_, c1_)
        if not into or not back or back[0] - into[1] < 1.0: continue
        cam2_spans.append([into[1], back[0]])
        for (o, n), cam in ((into, 2), (back, 1)):
            if o <= start or n >= end: continue
            if n - o > 0.04: cuts.append([o, n, "turn"])
            switches.append((o, n, cam))
for _, c0, c1, was in sorted(dead, reverse=True):
    edges = [start, end] + [v for c in cuts for v in c[:2]] + [v for s in switches for v in s[:2]]
    room = a.min_piece if was < 2.5 else 2.5        # no shot under 4 s to tidy a pause; but 2.5 s of silence is worse than a short shot
    if any(c0 - 0.3 <= t <= c1 + 0.3 for t in NOPC): continue
    if overlaps(c0, c1) or any(c0 - room < e <= c0 or c1 <= e < c1 + room for e in edges): continue
    # inside a line he gives to the second camera a pause is emphasis, and a cut would jump between two near-identical frames
    if was < 2.0 and any(s0 < c0 and c1 < s1 for s0, s1 in cam2_spans): continue
    if was < 2.5 and not any(s0 < c0 and c1 < s1 for s0, s1 in cam2_spans) and hand_at(c1): continue   # the new shot would open on a hand at his face
    cuts.append([c0, c1, "pause"])
# a turn to the other camera that falls in or against a restart cut is the same cut: one cut, the camera changes at its end
for R_ in [c for c in cuts if c[2] == "restart"]:
    for c in [c for c in cuts if c is not R_ and c[0] < R_[1] + 0.05 and R_[0] - 0.05 < c[1]]:
        R_[0], R_[1] = min(R_[0], c[0]), max(R_[1], c[1]); cuts.remove(c)
    _in = [s for s in switches if s[0] < R_[1] + 0.05 and R_[0] - 0.05 < s[1]]
    if _in:
        switches = [s for s in switches if s not in _in] + [(R_[0], R_[1], _in[-1][2])]; switches.sort()
    for sp in cam2_spans:
        if R_[0] - 0.05 <= sp[0] <= R_[1] + 0.05: sp[0] = R_[1]
        if R_[0] - 0.05 <= sp[1] <= R_[1] + 0.05: sp[1] = R_[0]
    cam2_spans = [sp for sp in cam2_spans if sp[1] - sp[0] > 0.5]
# Every edge on a frame of the take, the same one edit_take.py would take
for c in cuts: c[0], c[1] = FRAME(c[0]), FRAME(c[1])
switches = [(FRAME(o), FRAME(n), cam) for o, n, cam in switches]
cam2_spans = [[FRAME(v) for v in sp] for sp in cam2_spans]
for pk in pickups: pk["t0"], pk["t1"] = FRAME(pk["t0"]), FRAME(pk["t1"])
cuts.sort()
in_cam2 = lambda t: any(c0 - 1e-6 <= t < c1 for c0, c1 in cam2_spans)

# ---- 4a. what each cut would look like (jump_look.py): the frames that really meet are compared, and the cut may slide a
# little inside its pause to the pair that match best. What cannot be measured keeps the old way: a change of size.
def quiet_room(t):
    """how far a cut's edge at t may slide without coming near a voice"""
    p = next((p for p in pauses if p[0] + 0.1 <= t <= p[1] - 0.1), None)
    return [max(p[0] + 0.1, t - jump_look.SLIDE), min(p[1] - 0.1, t + jump_look.SLIDE)] if p else [t, t]


def near_face(fl, rate, kk, t):
    """[x, y, height] of the head about t, in that camera's own picture, or None"""
    n_ = [f for f in fl if abs((f["f"] - 1) / rate - t) <= 4] or sorted(fl, key=lambda f: abs((f["f"] - 1) / rate - t))[:5]
    return [float(np.median(v)) * kk for v in zip(*[(f["x"] + f["w"] / 2, f["y"] + f["h"] / 2, f["h"]) for f in n_])] if n_ else None


def look_at_cuts():
    """{index of a cut: what was measured there}. Moves the edges of those cuts to the best frames."""
    job = []
    for n_, c in enumerate(cuts):
        if c[2] not in ("pause", "restart", "asked") or c[0] <= start + 0.05 or c[1] >= end - 0.05: continue
        cam_ = 2 if in_cam2(c[0] - 0.05) else 1
        if cam_ != (2 if in_cam2(c[1] + 0.05) else 1) or any(abs(s_[1] - c[1]) < 0.05 for s_ in switches): continue
        near_ = [k_ for k_ in cuts if k_ is not c]
        r0 = [c[0], c[0]] if any(0 <= c[0] - k_[1] < 0.6 for k_ in near_) else quiet_room(c[0])
        r1 = [c[1], c[1]] if any(0 <= k_[0] - c[1] < 0.6 for k_ in near_) else quiet_room(c[1])
        # a cut never slides up to a word whose edge is not certain (the longest way that stays clear of one, frame by frame)
        for r_, t_, side in ((r0, c[0], 1), (r1, c[1], 0)):
            for e_, way in ((0, -1), (1, 1)):
                far = t_
                while (r_[e_] - far) * way > 1e-6:
                    next_ = far + way * min(1 / fps, abs(r_[e_] - far))
                    if unsure(far, side) or unsure(next_, side): r_[e_] = far; break
                    far = next_
        same = next((p for p in pauses if p[0] <= c[0] and c[1] <= p[1]), None)
        gone = [c[1] - c[0] - min(0.12, 0.3 * (c[1] - c[0])), c[1] - c[0] + 0.12]
        if same: gone[1] = max(c[1] - c[0], min(gone[1], same[1] - same[0] - voice_spans.FLOOR))
        if cam_ == 2:
            face_ = near_face(faces2, fps2, k2, c[0] - lag_at(c[0]))
            e_ = {"video": cam2["file"], "fps": float(exact_rate(fps2)), "shift": cam2.get("picture_late", 0.0) - lag_at(c[0]), "picture": picture2}
        else:
            face_ = near_face(faces, fps, k_small, c[0])
            e_ = {"video": take, "fps": float(exact_rate(fps)), "late": int(round(picture_late * float(exact_rate(fps)))), "picture": picture}
        if not face_: NOT_MEASURED.append(["jump", "the cut at %.2f s of the take: no face was found to compare" % c[0]]); continue
        job.append(dict(e_, id=n_, rate=float(exact_rate(fps)), face=face_, c0=c[0], c1=c[1], room0=r0, room1=r1, gone=gone))
    if not job: return {}
    jp, op = os.path.join(work, "jump_job.json"), os.path.join(work, "jump_look.json")
    ask = json.dumps({"cuts": job, "of": [jump_look.CHANGED, jump_look.SMALL, jump_look.SLIDE, os.path.getmtime(take)]})
    try: known = open(jp, encoding="utf-8").read() == ask and os.path.isfile(op) and not a.redo
    except OSError: known = False
    if not known:
        print("PLAN comparing the pictures at %d cut%s..." % (len(job), "" if len(job) == 1 else "s"), flush=True)
        if os.path.exists(op): os.remove(op)
        with open(jp + ".new", "w", encoding="utf-8") as f_: f_.write(ask)
        os.replace(jp + ".new", jp)
        r = subprocess.run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "jump_look.py"), jp, op], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode or not os.path.isfile(op):
            print("PLAN warning: the pictures at the cuts could not be compared (%s): each cut changes the size of the shot, as before" % ((r.stderr or r.stdout).strip().splitlines() or ["no reason given"])[-1][:200], flush=True)
            NOT_MEASURED.append(["jump", "the pictures at the cuts could not be compared"]); return {}
    out_ = {}
    for r in json.load(open(op, encoding="utf-8"))["cuts"]:
        if "none" in r: NOT_MEASURED.append(["jump", "the cut at %.2f s of the take: %s" % (cuts[r["id"]][0], r["none"])]); continue
        out_[r["id"]] = r
        cuts[r["id"]][0], cuts[r["id"]][1] = FRAME(r["c0"] / float(exact_rate(fps))), FRAME(r["c1"] / float(exact_rate(fps)))
    return out_


LOOKS = look_at_cuts()
if a.pauses == "tighter":
    # one change of size after another is restless: a third within seconds is not worth a shorter pause
    zooms, off = [], []
    for n_, c in enumerate(cuts):
        if c[2] in ("turn", "pickup") or (n_ in LOOKS and jump_look.choose(LOOKS[n_], "wide")[0]): continue
        if c[2] == "pause" and len(zooms) >= 2 and c[0] - zooms[-2] < 2 * CALM: off.append(n_); continue
        zooms.append(c[1])
    if off: print("PLAN %d pause%s left as recorded: shortening %s would make the picture %s too often" % (len(off), "" if len(off) == 1 else "s", "it" if len(off) == 1 else "them", "jump" if a.one_size else "change size"))
    LOOKS = {id(cuts[n_]): v_ for n_, v_ in LOOKS.items() if n_ not in off}
    cuts = [c for n_, c in enumerate(cuts) if n_ not in off]
else: LOOKS = {id(cuts[n_]): v_ for n_, v_ in LOOKS.items()}

# pieces: the stretches between the hard points (each cut, each camera switch). A piece is one camera, uncut.
hard = sorted(set([start, end] + [v for c in cuts for v in c[:2]] + [v for s in switches for v in s[:2]]))
pieces = []
for t0, t1 in zip(hard, hard[1:]):
    if t1 - t0 < 0.02 or any(c[0] - 1e-6 <= t0 and t1 <= c[1] + 1e-6 for c in cuts): continue
    why = "open" if not pieces else next((("camera %d" % s[2]) for s in switches if abs(s[1] - t0) < 1e-6), None) or \
        next((("after a cut (%s)" % c[2]) for c in cuts if abs(c[1] - t0) < 1e-6), "cut")
    pieces.append([t0, t1, why, 2 if in_cam2((t0 + t1) / 2) else 1])

sentence = [gap_before(i) for i in range(1, len(words)) if words[i - 1]["w"].endswith((".", "?", "!"))]
comma = [gap_before(i) for i in range(1, len(words)) if words[i - 1]["w"].endswith((",", ";", ":"))]
# a change of shot inside a piece only where the voice really pauses there (the sound says so), sentences first
paused = lambda t: any(p0 - 0.05 <= t <= p1 + 0.2 for p0, p1 in LEVEL_PAUSES)
sentence = [t for t in sentence if paused(t)]; comma = [t for t in comma if paused(t)]
sentence = [t for t in sentence if in_cam2(t) or not hand_at(t)]; comma = [t for t in comma if in_cam2(t) or not hand_at(t)]
shots = []
LENGTHS = [a.target, a.target + 6, a.target - 4, a.target + 3, a.target - 2, a.target + 8]   # not a metronome
for t0, t1, why, cam in pieces:
    cur, first = t0, True
    while True:
        tgt = LENGTHS[len(shots) % len(LENGTHS)]
        if t1 - cur <= max(a.max, tgt + 4):
            shots.append({"t0": round(cur, 3), "t1": round(t1, 3), "why": why if first else kind, "cam": cam}); break
        pick = None
        for kind_, L in (("sentence", sentence), ("comma", comma)):
            ok = [t for t in L if cur + a.min <= t <= min(cur + max(a.max, tgt + 4), t1 - a.min)]
            if ok:
                pick = (min(ok, key=lambda t: abs(t - (cur + tgt))), kind_); break
        if not pick:
            if t1 - cur <= a.max * 1.5:   # no pause to cut on: hold the shot rather than cut mid-phrase
                shots.append({"t0": round(cur, 3), "t1": round(t1, 3), "why": why if first else kind, "cam": cam}); break
            pick = (round(cur + a.target, 2), "long")
        shots.append({"t0": round(cur, 3), "t1": pick[0], "why": why if first else kind, "cam": cam})
        cur, kind, first = pick[0], pick[1], False

for n_, pk in enumerate(pickups):          # the pickup is its own shot, in the place of the stretch it replaces
    shots.append({"t0": pk["t0"], "t1": pk["t1"], "why": "pickup", "cam": 1, "pick": n_})
shots.sort(key=lambda s: s["t0"])
# A reviewer ordered a change of shot moved (123.4=move:130.2, take seconds). It is done as told when no cut sits on the
# change and both shots keep at least a second; the fix loop's check of shot lengths comes after.
for t_, v_ in SHOT_FIX:
    if not v_.startswith("move:"): continue
    to_ = float(v_[5:])
    for p_, s in zip(shots, shots[1:]):
        if abs(s["t0"] - t_) < 0.4 and abs(p_["t1"] - s["t0"]) < 0.02 and p_["t0"] + 1.0 < to_ < s["t1"] - 1.0 and "pick" not in s and "pick" not in p_:
            print("PLAN the change of shot at %.2f s moved to %.2f s (asked)" % (s["t0"], to_), flush=True)
            p_["t1"] = s["t0"] = round(to_, 2); s["why"] += ", moved as asked"; break
JOIN = [float(v) for v in a.join.split(",") if v.strip()]


def moved(c0, c1, cam):
    """How much of the picture differs between the last frame looked at before a cut and the first after it (0 to 1).
    A dissolve over a cut only passes as one shot when he is where he was: a hand that moved shows as a ghost (Dec 6)."""
    from PIL import ImageFilter
    fl, off, rate = (frames2, lag, fps2) if cam == 2 else (frames, 0.0, fps)
    at = [(int(os.path.basename(f)[:-4]) - 1) / rate + off for f in fl]
    b4 = [(t, f) for f, t in zip(fl, at) if t <= c0 + 0.02]; af = [(t, f) for f, t in zip(fl, at) if t >= c1 - 0.02]
    if not b4 or not af: return 1.0                    # (the list is in name order, which is not time order past frame 9999)
    x, y = [np.asarray(Image.open(f).convert("L").filter(ImageFilter.GaussianBlur(3)), np.float32) for f in (max(b4)[1], min(af)[1])]
    return float((np.abs(x - y) > 25).mean())


def cut_between(p_, s):
    """the cut between two shots of one camera, or None"""
    if not p_ or p_["cam"] != s["cam"] or "pick" in p_ or "pick" in s: return None
    return next((c for c in cuts if abs(c[1] - s["t0"]) < 0.03 and abs(c[0] - p_["t1"]) < 0.03), None)


def how_joined(c, s, size, run, can_zoom):
    """what the picture does at this cut: "cut" (straight on, the frames match), "dissolve", "punch" (another size) or
    "left" (a jump stays to be seen). Says why in the plan."""
    asked = any(c[0] - 0.3 <= t <= c[1] + 0.3 for t in JOIN); m = LOOKS.get(id(c))
    def say(k_, why): s["join_look"], s["join_why"] = k_, why; return k_
    if m is None:                                      # as it was done before there were measures
        if not asked: return say("punch", "the frames could not be compared: another size of shot") if can_zoom else say("dissolve", "the frames could not be compared; the shot has one size")
        mv = moved(c[0], c[1], s["cam"])
        if mv <= 0.02: return say("dissolve", "asked; %.1f%% of the picture changes" % (mv * 100))
    else:
        s["join_measure"] = {"landmarks": m["landmarks"], "area": m["area"][size], "soft_landmarks": m["soft"]["landmarks"], "soft_area": m["soft"]["area"][size],
                             "hands": m["hands"], "eyes": m["eyes"], "opposite": m["opposite"], "moved": m["moved"]}
        k_, why = jump_look.choose(m, size)
        if asked and k_: return say("dissolve" if jump_look.soft_passes(m, size) else "cut", "asked; " + why)
        if k_ and can_zoom and run + s["t1"] - s["t0"] > 1.5 * a.max: return say("punch", "another size of shot: the frames match, but the shot would run over %.0f s" % (1.5 * a.max))
        if k_: return say(k_, why)
        mv = m["area"][size]
    if asked:
        s["join_refused"] = round(mv, 3)
        print("PLAN the shot is not carried through the cut at %.2f: you move during that pause (%.0f%% of %s changes)" % (c[0], mv * 100, "the person" if m else "the picture"))
    what = m and jump_look.choose(m, size)[1] or "you move in that pause"
    if can_zoom: return say("punch", "another size of shot: " + what)
    print("PLAN the jump at %.2f stays to be seen: %s, and there is no other size of shot to hide it" % (c[0], what), flush=True)
    return say("left", "the jump is left to be seen: " + what)


# sizes. The source decides how far in it can go: a picture that already has to be enlarged to fill the frame
# (4:3 inside 16:9) gets wide and medium only; a sharp full-frame source may go close as well.
fill = max(1920 / max(1, picture[2] - picture[0]), 1080 / max(1, picture[3] - picture[1]))
sizes = ["wide", "medium"] if fill > 1.15 else ["wide", "medium", "close", "medium"]
if a.max_size == "wide" or a.one_size: sizes = ["wide"]
elif a.max_size == "medium": sizes = ["wide", "medium"]
if a.one_size: SHOT_FIX = [f_ for f_ in SHOT_FIX if f_[1] not in ("wide", "medium", "close") and not f_[1].startswith("split:")]      # nothing makes another size
for t_, v_ in SHOT_FIX:                                      # a reviewer asked for the main camera here
    if v_ == "cam1":
        for s in shots:
            if s["t0"] <= t_ < s["t1"] and s["cam"] == 2 and "pick" not in s: s["cam"] = 1; s["why"] += ", main camera asked"
last_size = {1: None, 2: None}
k = {1: 0, 2: 0}
prev_cam, before, run = None, None, 0.0       # run: how long the framing has not changed, seconds
for s in shots:
    c = s["cam"]; cut_, before, run = cut_between(before, s), s, run + (before["t1"] - before["t0"] if before else 0)
    if cut_ and last_size[c]:
        look_ = how_joined(cut_, s, last_size[c], run, len(sizes) > 1)
        if look_ == "dissolve": s["join"] = True; s["soft"] = LOOKS[id(cut_)]["soft"]["n"] if id(cut_) in LOOKS else 5; s["why"] += ", same shot through the cut"
        elif look_ == "cut": s["why"] += ", straight on: the frames match"
        elif look_ == "left": s["why"] += ", the jump stays to be seen"
        if look_ in ("cut", "left"): s["size"] = last_size[c]; continue
    elif len(sizes) == 1 and c == prev_cam and last_size[c] and "pick" not in s: s["join"] = True
    if s.get("join") and c == prev_cam and last_size[c]: s["size"] = last_size[c]; continue
    if c != prev_cam and c == 2: k[2] = 0                     # each visit to the second camera opens wide
    size = sizes[k[c] % len(sizes)]
    if c == prev_cam and size == last_size[c] and len(sizes) > 1:
        k[c] += 1; size = sizes[k[c] % len(sizes)]
    s["size"] = size; last_size[c] = size; k[c] += 1; prev_cam = c; run = 0.0
carried = lambda s: bool(s.get("join")) or s.get("join_look") in ("cut", "left")
if shots and shots[-1]["cam"] == 1 and len(shots) > 1 and not (shots[-2]["cam"] == 1 and shots[-2]["size"] == "wide"):
    s = shots[-1]; asked_ = any(abs(s["t0"] - t) < 0.6 for t in JOIN)
    if not carried(s) or not asked_ and len(sizes) > 1 and s["join_look"] != "left":
        s["size"] = "wide"                                    # the closing shot is wide
        if carried(s):
            s["join_look"], s["join_why"] = "punch", "another size of shot: the closing shot is wide"; s["why"] = s["why"].split(", ")[0]
            s.pop("join", None); s.pop("soft", None)
for t_, v_ in SHOT_FIX:
    if v_ in ("wide", "medium", "close"):
        for s in shots:
            if s["t0"] <= t_ < s["t1"]: s["size"] = v_; s["why"] += ", size asked"
# A reviewer ordered a new shot inside a shot (123.4=split:wide, take seconds): the part before keeps its size, the part
# from there on takes the size asked. Done after the sizes are dealt out, so no other shot changes. The moment is moved to
# the nearest gap between words (within a second), so the change never lands inside a word.
for t_, v_ in sorted(SHOT_FIX):
    if not v_.startswith("split:") or v_[6:] not in ("wide", "medium", "close"): continue
    gaps_ = [(w["t1"] + n_["t0"]) / 2 for w, n_ in zip(words, words[1:]) if n_["t0"] - w["t1"] >= 0.12 and abs((w["t1"] + n_["t0"]) / 2 - t_) <= 1.0]
    # Both parts must be 3 s or longer, the check's own limit for a shot (an order was once moved to the
    # nearest gap, which left a shot under 3 s, and the check failed the round). So: the nearest gap that leaves 3 s on
    # both sides, and if there is none the order is refused here, before anything is rendered.
    in_ = next((s for s in shots if s["t0"] <= t_ < s["t1"] and "pick" not in s), None)
    ok_ = [g_ for g_ in (gaps_ or [t_]) if in_ and g_ - in_["t0"] >= 3.0 and in_["t1"] - g_ >= 3.0]
    if not ok_:
        print("PLAN no shot could be started at %.2f s: one of the two parts would be under 3 s" % t_, flush=True); continue
    at_ = round(min(ok_, key=lambda g_: abs(g_ - t_)), 2)
    for i_, s in enumerate(shots):
        if s is in_:
            new_ = dict(s, t0=at_, size=v_[6:], why="new shot asked"); [new_.pop(k_, None) for k_ in [k_ for k_ in new_ if k_ == "soft" or k_.startswith("join")]]
            s["t1"] = at_; shots.insert(i_ + 1, new_)
            print("PLAN a new %s shot starts at %.2f s (asked)" % (v_[6:], at_), flush=True); break
    else: print("PLAN no shot could be started at %.2f s: it is within a second of a change of shot" % t_, flush=True)
# A change of shot that changes nothing (same camera, same size, nothing cut between) reads as a glitch. Seen Dec 11:
# a size the review asked for made two wide camera 2 shots in a row, and the reviewers then flagged the cut between them.
_one = []
for s in shots:
    p_ = _one[-1] if _one else None
    if (p_ and abs(s["t0"] - p_["t1"]) < 0.02 and s["cam"] == p_["cam"] and s.get("size") and s.get("size") == p_.get("size")
            and "pick" not in s and "pick" not in p_ and not s.get("join")):
        p_["t1"] = s["t1"]; print("PLAN two %s shots in a row on camera %d with nothing cut between them: made one shot (%.1f s)" % (s["size"], s["cam"], p_["t1"] - p_["t0"]), flush=True)
    else: _one.append(s)
shots[:] = _one

for s in shots:
    if s["cam"] == 2:
        if abs(cam2["drift"]) > 0.02:                          # the two clocks do not run alike: this shot's own lag
            s["lag"] = round(lag_at(s["t0"]), 3)
        t0c, t1c = s["t0"] - lag_at(s["t0"]), s["t1"] - lag_at(s["t0"])
        inside = [f for f in faces2 if t0c <= (f["f"] - 1) / fps2 <= t1c]
        if inside:
            cx = np.median([(f["x"] + f["w"] / 2) * k2 for f in inside]); cy = np.median([(f["y"] + f["h"] / 2) * k2 for f in inside])
            h = np.median([f["h"] * k2 for f in inside])
            s["face"] = [round(float(cx)), round(float(cy)), round(float(h))]
        else:   # turned too far for the face finder: the middle of that camera's picture
            p = cam2["picture"]; s["face"] = [round((p[0] + p[2]) / 2), round(p[1] + (p[3] - p[1]) * 0.42), round((p[3] - p[1]) * 0.3)]
    elif "pick" in s:
        del s["cam"]; s["face"] = pickups[s["pick"]]["face"]
    else:
        del s["cam"]
        # each shot's face: the median box over the shot (locked-off framing), in take pixels
        inside = [f for f in faces if s["t0"] <= (f["f"] - 1) / fps <= s["t1"]] or \
                 sorted(faces, key=lambda f: abs((f["f"] - 1) / fps - (s["t0"] + s["t1"]) / 2))[:5]
        if not inside:
            # No primary-camera face anywhere in this take. Keep the detector
            # track empty for QA and lip sync, and only supply a framing anchor.
            left, top, right, bottom = picture
            s["size"] = "wide"
            s["face"] = [round((left + right) / 2), round((top + bottom) / 2),
                         max(1, round((bottom - top) * 0.3))]
            if s.get("join_look") == "punch": s["join_look"], s["join_why"] = "left", "the jump is left to be seen: no face was found, so there is no other size of shot to hide it"
            print("PLAN no face found on the main camera; using a centered wide shot", flush=True)
            continue
        cx = np.median([(f["x"] + f["w"] / 2) * k_small for f in inside]); cy = np.median([(f["y"] + f["h"] / 2) * k_small for f in inside])
        h = np.median([f["h"] * k_small for f in inside])
        s["face"] = [round(float(cx)), round(float(cy)), round(float(h))]
if a.one_size:
    # One size for each camera from start to end. Where the picture is aimed changes only when the speaker has gone to
    # another place, by more than half a head, so that a tall video does not lose them.
    for cam_ in (1, 2):
        mine = [s for s in shots if "pick" not in s and s.get("cam", 1) == cam_]
        middle = lambda some, n_: round(float(np.median(np.repeat([s["face"][n_] for s in some], [1 + int(s["t1"] - s["t0"]) for s in some]))))
        height, groups = middle(mine, 2) if mine else 0, []
        for s in mine:
            if not groups or max(abs(s["face"][n_] - middle(groups[-1], n_)) for n_ in (0, 1)) > 0.5 * height: groups.append([])
            groups[-1].append(s)
        for n_, g_ in enumerate(groups):
            aim = [middle(g_, 0), middle(g_, 1), height]
            for s in g_: s["face"] = list(aim)
            if n_:
                for k_ in ("join", "soft", "join_look", "join_why"): g_[0].pop(k_, None)
                p_ = shots[next(i_ for i_, s in enumerate(shots) if s is g_[0]) - 1]
                if "pick" not in p_ and p_.get("cam", 1) == cam_: g_[0]["join_look"], g_[0]["join_why"] = "left", "the picture follows the speaker to another place"
    for i_, s in enumerate(shots):       # a line read again takes the size of the shot beside it, and its aim unless the speaker was elsewhere by then
        beside = next((q for q in shots[:i_][::-1] + shots[i_ + 1:] if "pick" not in q and q.get("cam", 1) == 1), None) if "pick" in s else None
        m_ = pickups[s["pick"]]["match"] if beside else {}
        if m_.get("frame"):
            pk = pickups[s["pick"]]; old_ = pickup_match.frame(pk["_near"], picture, pk["face"], pk["picture"])["poor"]
            aim = beside["face"] if max(abs(beside["face"][n_] - pk["_near"][n_]) for n_ in (0, 1)) <= 0.5 * beside["face"][2] else [*pk["_near"][:2], beside["face"][2]]
            fr_ = pickup_match.frame(pk["_near"], picture, pk["face"], pk["picture"], aim)
            m_["frame"], m_["poor"] = fr_["frame"], [w_ for w_ in m_["poor"] if w_ not in old_] + fr_["poor"]
for p_, s in [] if a.one_size else zip(shots, shots[1:]):
    if s.get("join"): s["size"], s["face"] = p_["size"], p_["face"]
    elif carried(s) and s["size"] == p_["size"]: s["face"] = p_["face"]
    elif carried(s): s["join_look"], s["join_why"] = "punch", "another size of shot was asked for"
if len(sizes) == 1:      # one framing for the whole video: shots that follow each other with nothing cut between them are one shot
    merged_ = []
    for s in shots:
        p_ = merged_[-1] if merged_ else None
        if p_ and s.get("join") and abs(s["t0"] - p_["t1"]) < 0.02 and "pick" not in s and "pick" not in p_ and s.get("cam") == p_.get("cam"): p_["t1"] = s["t1"]
        else: merged_.append(s)
    shots[:] = merged_

plan = {"take": take, "fps": fps, "size": [int(take_w), int(take_h)], "picture": picture, "picture_late": picture_late, "sync": sync_note,
        "rate": [exact_rate(fps).numerator, exact_rate(fps).denominator], "picture_late_measured": late_known, "pauses": a.pauses,
        "start": round(start, 3), "end": round(end, 3), "voice": [round(voice0, 2), round(voice1, 2)],
        **({"one_size": True} if a.one_size else {}), "cuts": [[c[0], c[1]] for c in cuts], "cut_why": [c[2] for c in cuts], "left_alone": LEFT_ALONE, "not_measured": [{"code": c_, "why": w_} for c_, w_ in NOT_MEASURED], "srt": srt, "srt_start": wd["start"], "words": words_json, "shots": shots}
if cam2: plan["cam2"] = cam2
if pickups: plan["pickups"] = [{k_: v for k_, v in pk.items() if not k_.startswith("_")} for pk in pickups]
with open(plan_path, "w", encoding="utf-8") as f:
    f.write("{\n" + ",\n".join(' "%s": %s' % (k_, json.dumps(v)) for k_, v in plan.items() if k_ != "shots"))
    f.write(',\n "shots": [\n' + ",\n".join("  " + json.dumps(s) for s in shots) + "\n ]\n}\n")
with open(stamp_path + ".new", "w", encoding="utf-8") as f: json.dump({"sha": _sha(plan_path), "asked": ASKED}, f)
os.replace(stamp_path + ".new", stamp_path)      # a new file, not written in place: _build files of an earlier round are hard links (agent_edit.py)
removed = sum(c[1] - c[0] for c in cuts)
added = sum(pk["p1"] - pk["p0"] for pk in pickups)
print("PLAN %d shots, %.1f s (%.2f to %.2f%s)" % (len(shots), end - start - removed + added, start, end,
      ", minus %.1f s cut in %d places" % (removed, len(cuts)) if cuts else ""))
for s in shots:
    print("  %6.2f-%6.2f  %5.1f s  %-6s  (%s)%s" % (s["t0"], s["t1"], s["t1"] - s["t0"], s["size"], s["why"], "  CAMERA 2" if s.get("cam") == 2 else "  PICKUP" if "pick" in s else ""))
if cam2:
    print("PLAN second camera: %d stretch(es) from %s" % (len(cam2_spans), cam2["spans_from"]) if cam2_spans
          else "PLAN second camera recorded, but no stretch uses it (%s)" % ("choose the lines for camera 2" if BESIDE2 else "mark lines with {camera 2}, or lean toward it"))

# ---- 5. notes for the copy editor: what was cut, and where the words differ from the script (nothing here is cut
# automatically: a slip is the owner's call, with --cut)
norm = _norm
notes = ["NOTES for %s" % base, ""]
if wd.get("not_said"):
    notes += ["Script lines that were not spoken (left out of the captions):"] + ['  "%s"' % t for t in wd["not_said"]] + [""]
if wd.get("restarts"):
    notes += ["Lines started again. The first try was cut out; listen to the join:"] + ['  %7.2f-%7.2f  "%s"' % (r[0], r[1], r[2]) for r in wd["restarts"]] + [""]
notes += ["Cuts (take seconds):"] + (["  %7.2f-%7.2f  %5.2f s  %s" % (c[0], c[1], c[1] - c[0], c[2]) for c in cuts] or ["  none"]) + [""]
_hc = [sh["t0"] for sh in shots[1:] if sh.get("cam", 1) != 2 and hand_at(sh["t0"])]
if _hc: notes += ["Shots that open with a hand at his face (they hide a cut or a camera change, so they could not move):"] + ["  %7.2f" % t for t in _hc] + [""]
if LEFT_ALONE: notes += ["Left as recorded, for you to listen to:"] + ["  %7.2f-%7.2f  %s" % tuple(v_) for v_ in LEFT_ALONE] + [""]
heard = [h for h in wd.get("heard", []) if norm(h[0])]
if heard:
    import difflib
    sw = [norm(w["w"]) for w in words]
    sm = difflib.SequenceMatcher(None, sw, [norm(h[0]) for h in heard], autojunk=False)
    diff = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal": continue
        t = heard[min(j1, len(heard) - 1)][1]
        if not (start <= t <= end): continue
        diff.append('  %7.2f  script "%s"  ->  heard "%s"' % (t, " ".join(w["w"] for w in words[i1:i2]) or "(nothing)",
                                                               " ".join(h[0] for h in heard[j1:j2]) or "(nothing)"))
    notes += ["Where Whisper heard something other than the script (%d). Some are Whisper's own mistakes: listen before cutting." % len(diff)] + (diff or ["  none"])
notes_path = os.path.join(out, base + "_notes.txt")
open(notes_path, "w", encoding="utf-8").write("\n".join(notes) + "\n")
print("PLAN notes for the copy editor:", notes_path)
print("PLAN wrote", plan_path)
