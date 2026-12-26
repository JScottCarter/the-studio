"""What the last steps share (broll_apply.py lays pictures, music_apply.py lays music). Not run on its own.
SPDX-License-Identifier: GPL-3.0-or-later

The order both steps follow (docs/PICTURES_AND_MUSIC.md has the files):

    d = description(edit, name)                        # the edit's own account, or what can be known without one
    was = stamp(source_mp4, approved_json)             # BEFORE the work: a choice changed meanwhile then counts as newer
    tmp = making(edit, new_name)                       # write the new video here, never under its final name
    ...
    finish("BROLL", edit, name, new_name, tmp, final, was, problems, not_measured, pictures, music, layers)
                                                       # the video put in place, its captions, its credits, its check, and
                                                       # last of all the stamp: it says the video is whole and up to date

`name` is <take>_16x9 or <take>_9x16, `new_name` is <name>_broll, <name>_music or <name>_broll_music, without ".mp4".

Pictures on the way into music: `used(edit, name + "_broll", "pictures")` gives the pictures that really are in that
video (one that could not be downloaded is not), as write_extras kept them.

A picture is the approved entry itself: {"t0", "t1", "layout", "motion", "candidate": {..}}.
A music entry is the cue itself with the track's note: {"track", "t0", "t1", "note": {"source", "license", "credit"},
"licence_name", "licence_url", "checked"} (the last three may be missing). A track used twice is credited once.
A refusal is a SystemExit with one sentence that starts with the step's tag.
"""
import hashlib, json, os, re, shutil, subprocess, sys, time
from render_common import find_ffmpeg
from true_timing import exact_rate

LIBRARY = {"commons": "Wikimedia Commons", "loc": "the Library of Congress", "nasa": "NASA", "own": "your own file"}
QUIET = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


# ---- small files
def read_json(path, default=None):
    """the file's content, or `default` when it is missing or damaged"""
    try:
        with open(path, encoding="utf-8-sig") as f: return json.load(f)
    except (OSError, ValueError): return default


def write_text(path, text):
    """whole or not at all"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f: f.write(text)
    swap(tmp, path)
    return path


def swap(tmp, path):
    """os.replace, tried again for a moment: on Windows a virus scanner or a sync program can hold a file for an instant"""
    wait = 0.02
    for n in range(8):
        try: return os.replace(tmp, path)
        except PermissionError:
            if n == 7: drop(tmp); raise
            time.sleep(wait); wait *= 2


def write_json(path, data):
    return write_text(path, json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def number(v, default=None):
    return float(v) if type(v) in (int, float) and v == v and abs(v) != float("inf") else default


# ---- the edit's own account
def description(edit, name):
    """What is known about the finished video `name`. Always a dict, whatever is missing or damaged:
    {"found": a description was read, "version", "shape", "rate": Fraction or None, "size": (w, h), "total_frames" or
     None, "parts": [{"rec", "n", ..}] checked and in order, or [], "cues": [(t0, t1, [lines])] or None (not known),
     "burned": bool (the captions are in the picture), "fade_out": frames, "voice": path or None, "data": all of it}.
    `cues` come from the description, else from _build/<name>_cues.json, else from the video's .srt."""
    shape = "9x16" if name.endswith("_9x16") else "16x9"
    d = read_json(os.path.join(edit, "_build", name + "_segs.json")); found = isinstance(d, dict); d = d if found else {}
    out = {"found": found, "version": d.get("version", 1 if found else 0), "shape": shape, "size": (1080, 1920) if shape == "9x16" else (1920, 1080),
           "rate": None, "total_frames": None, "parts": [], "cues": None, "burned": shape == "9x16", "fade_out": 0, "voice": None, "data": d}
    try: out["rate"] = exact_rate("%d/%d" % tuple(d["rate"])) if d.get("rate") else exact_rate(d["fps"])
    except (KeyError, TypeError, ValueError, ZeroDivisionError): pass
    size = d.get("frame")
    if isinstance(size, list) and len(size) == 2 and all(type(v) is int and v > 0 for v in size): out["size"] = tuple(size)
    parts, at = [], 0
    for p in d.get("parts") if isinstance(d.get("parts"), list) else []:
        n = p.get("n") if isinstance(p, dict) else None
        if type(n) is not int or n <= 0 or p.get("rec") != at: parts = []; break        # damaged: better none than wrong
        parts.append(p); at += n
    out["parts"] = parts
    out["total_frames"] = d["total_frames"] if type(d.get("total_frames")) is int else at or None
    if type(d.get("fade_out")) is int: out["fade_out"] = max(0, d["fade_out"])
    sound = d.get("sound") if isinstance(d.get("sound"), dict) else {}
    out["voice"] = sound.get("voice_final") or d.get("voice")
    caps = d.get("captions") if isinstance(d.get("captions"), dict) else None
    if caps and isinstance(caps.get("burned"), bool): out["burned"] = caps["burned"]
    if caps: out["cues"] = _cues([(c.get("t0"), c.get("t1"), c.get("lines")) for c in caps.get("cues") or [] if isinstance(c, dict)])
    if out["cues"] is None:
        drawn = read_json(os.path.join(edit, "_build", name + "_cues.json"))
        if isinstance(drawn, list): out["cues"] = _cues(drawn)
    if out["cues"] is None: out["cues"] = _srt(os.path.join(edit, name + ".srt"))
    return out


def _cues(rows):
    out = []
    for r in rows:
        if not isinstance(r, (list, tuple)) or len(r) < 3 or not isinstance(r[2], list): continue
        t0, t1, lines = number(r[0]), number(r[1]), [str(x).strip() for x in r[2] if str(x).strip()]
        if t0 is not None and t1 is not None and t1 > t0 and lines: out.append((t0, t1, lines))
    return sorted(out, key=lambda c: c[0])


def _srt(path):
    try:
        with open(path, encoding="utf-8-sig") as f: text = f.read()
    except (OSError, ValueError): return None
    out = []
    for b in re.split(r"\n\s*\n", text.strip()):
        ln = b.strip().splitlines(); m = re.findall(r"(\d+):(\d+):(\d+)[,.](\d+)", ln[1]) if len(ln) > 2 else []
        if len(m) == 2:
            t0, t1 = [int(h) * 3600 + int(mi) * 60 + int(s) + float("0." + ms) for h, mi, s, ms in m]
            out.append([t0, t1, ln[2:]])
    return _cues(out)


# ---- what is in a video file (all need FFmpeg; None = could not be measured, which is said, never a pass)
def probe(path):
    """{"frames", "rate": Fraction, "size": (w, h), "seconds": of the picture, "start": of the picture, "sound": None or
    {"start", "seconds", "codec"}}, or None"""
    fp = find_ffmpeg("ffprobe")
    if not fp: return None
    r = subprocess.run([fp, "-v", "error", "-count_packets", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,nb_read_packets,start_time,duration",
                        "-of", "json", path], capture_output=True, text=True, encoding="utf-8", errors="replace", **QUIET)
    try:
        st = json.loads(r.stdout)["streams"]; v = next(s for s in st if s["codec_type"] == "video"); a = next((s for s in st if s["codec_type"] == "audio"), None)
        rate = exact_rate(v["r_frame_rate"])
        try: mean = exact_rate(v["avg_frame_rate"])           # frames over length: a hair off when the picture begins late, truly another only in an uneven video
        except (KeyError, ValueError, ZeroDivisionError): mean = rate
        if abs(mean - rate) > rate / 2000: rate = _rate_of_packets(fp, path, rate, mean)
        return {"frames": int(v["nb_read_packets"]), "rate": rate, "size": (int(v["width"]), int(v["height"])), "seconds": float(v.get("duration") or 0),
                "start": float(v.get("start_time") or 0), "sound": a and {"start": float(a.get("start_time") or 0), "seconds": float(a.get("duration") or 0), "codec": a.get("codec_name")}}
    except (KeyError, StopIteration, ValueError, ZeroDivisionError): return None


def _rate_of_packets(fp, path, rate, mean):
    """The length FFmpeg writes may leave out how much later the picture begins: a short video then seems to run at
    another speed. The times of the frames themselves decide."""
    r = subprocess.run([fp, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", path], capture_output=True, text=True, encoding="utf-8", errors="replace", **QUIET)
    t = [float(x) for x in re.findall(r"^-?[\d.]+", r.stdout, re.M)]
    if len(t) < 2 or max(t) <= min(t): return mean
    real = (len(t) - 1) / (max(t) - min(t))
    return rate if abs(real - float(rate)) <= float(rate) / 2000 else exact_rate(real)


def stream_md5(path, kind):
    """a fingerprint of the packets of the first "v" (picture) or "a" (sound) stream as they lie in the file, or None.
    The same in two files = that stream was copied without a change."""
    ff = find_ffmpeg("ffmpeg")
    if not ff: return None
    r = subprocess.run([ff, "-nostdin", "-v", "error", "-i", path, "-map", "0:%s:0" % kind, "-c", "copy", "-f", "md5", "-"], capture_output=True, text=True, **QUIET)
    return r.stdout.strip().partition("=")[2] or None if r.returncode == 0 else None


# ---- the new video, put in place only when it is whole
def making(edit, new_name):
    """where the new video is written while it is not whole: on the same disk, in _build, where nobody looks for videos.
    A rest of an earlier try is removed."""
    path = os.path.join(edit, "_build", new_name + ".making.mp4")
    os.makedirs(os.path.dirname(path), exist_ok=True); drop(path)
    return path


def drop(*paths):
    for p in paths:
        try: os.remove(p)
        except OSError: pass


def put_in_place(tmp, final, tag):
    """tmp becomes final in one step. Windows refuses while a player holds the old one: a few tries, then a sentence."""
    if not os.path.isfile(tmp) or not os.path.getsize(tmp): sys.exit("%s the new video was not written, so nothing was changed." % tag)
    for n in range(6):
        try: os.replace(tmp, final); return final
        except PermissionError: time.sleep(0.5)
        except OSError as e: drop(tmp); sys.exit("%s the new video could not be saved as %s: %s." % (tag, final, e.strerror or "the disk refused"))
    drop(tmp)
    sys.exit("%s %s is open in another program. Close it there, then try again." % (tag, os.path.basename(final)))


def copy_captions(edit, name, new_name):
    """the wide video's caption file, under the new name; an old one is removed when the video has none. Path or None"""
    src, dst = os.path.join(edit, name + ".srt"), os.path.join(edit, new_name + ".srt")
    if not os.path.isfile(src): drop(dst); return None
    shutil.copyfile(src, dst + ".part"); swap(dst + ".part", dst)
    return dst


# ---- is it still up to date?
def _extras(edit, new_name): return os.path.join(edit, "_build", new_name + "_extras.json")


def _file_is(path):
    s = os.stat(path); return {"file": os.path.basename(path), "size": s.st_size, "mtime_ns": s.st_mtime_ns}


def _sha256(path):
    with open(path, "rb") as f: return hashlib.sha256(f.read()).hexdigest()


def stamp(source, approved):
    """what the new video is made from: the video under it and the file of choices, as they are now"""
    return {"version": 1, "from": _file_is(source), "approved_sha256": _sha256(approved)}


def tracks_are(files):
    """the same for the tracks and the notes beside them: a track changed under the same name makes the video old"""
    out = []
    for f in dict.fromkeys(files):
        row = {"file": f}
        for k, p in (("track", f), ("note", os.path.splitext(f)[0] + ".txt")):
            try: s = os.stat(p); row[k] = [s.st_size, s.st_mtime_ns]
            except OSError: row[k] = None
        out.append(row)
    return out


def _tracks_changed(rows):
    """A track that is not there now (a drive that is not plugged in) has not changed."""
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("file"), str) and os.path.isfile(r["file"])] if isinstance(rows, list) else []
    return tracks_are([r["file"] for r in rows]) != rows


def finish(tag, edit, name, new_name, tmp, final, was, problems, not_measured, pictures=(), music=(), layers=None, whole=True):
    """The whole new video becomes `final`, with everything that belongs beside it. While that is under way there is no
    stamp, so a stop in the middle never looks finished. A caption or credits file that is open in another program is a
    warning, not a failure: the video is there. The stamp then says so: what is in the video is known to the next step, and
    the video counts as one to make again. layers: ("pictures" or "music", its rows). whole: nothing is missing that the
    next try may get. Returns the credits file, or
    None when it could not be written."""
    problems, late = list(problems), []; stamp_ = _extras(edit, new_name)
    try:
        with open(stamp_, encoding="utf-8") as f: old = f.read()
    except (OSError, ValueError): old = None
    drop(stamp_)
    try: put_in_place(tmp, final, tag)
    except SystemExit:
        if old: write_text(stamp_, old)                       # the video before is still there, and still what it was
        raise
    try: copy_captions(edit, name, new_name)
    except OSError: late.append("The caption file %s.srt could not be written. Close it in the other program, then make this video again." % new_name)
    path, laid = None, True
    try:
        if layers: write_layers(edit, name, layers[0], new_name, was, layers[1])
    except OSError: laid = False; late.append("What was laid on the video could not be written down for other editors. Make this video again before you hand it off.")
    try: path = write_credits(edit, new_name, pictures, music, late)
    except OSError: late.append("The credits could not be written to %s_CREDITS.txt. Close it in the other program, then make this video again." % new_name)
    shape = "9x16" if name.endswith("_9x16") else "16x9"
    for text in late: print("%s check WARN %s" % (tag, text), flush=True); problems.append(problem(shape, text))
    write_check(edit, new_name, problems, not_measured)
    write_extras(edit, new_name, dict(was, credits=bool(path), whole=bool(path and laid and whole)), pictures, music)
    return path


def write_extras(edit, new_name, was, pictures=(), music=()):
    """keeps the stamp and what really went in (the credits of a later step read it back with `used`)"""
    return write_json(_extras(edit, new_name), dict(was, pictures=list(pictures), music=list(music)))


def used(edit, new_name, what):
    """the "pictures" or "music" that are in that video; [] when it was not made by these steps"""
    got = (read_json(_extras(edit, new_name)) or {}).get(what)
    return [e for e in got if isinstance(e, dict)] if isinstance(got, list) else []


def write_layers(edit, name, what, new_name, was, rows):
    """What was laid on the finished video `name`, by the frame and by the sample, for a program that lays it again (the
    hand-off to another editor): _build/<name>_layers.json. `what` is "pictures" or "music"; the other list stays."""
    path = os.path.join(edit, "_build", name + "_layers.json"); d = read_json(path); d = d if isinstance(d, dict) and d.get("version") == 1 else {"version": 1}
    d[what] = {"video": new_name + ".mp4", "from": was["from"], "approved_sha256": was["approved_sha256"], "layers": list(rows)}
    return write_json(path, d)


def up_to_date(edit, name, variant):
    """True when <name>_<variant>.mp4 is there and still is what its source and the choices would give now.
    variant: "broll", "music" or "broll_music" (which also needs the pictures version under it to be up to date)."""
    new_name = name + "_" + variant; e = read_json(_extras(edit, new_name)) or {}
    under = name + "_broll" if variant == "broll_music" else name
    approved = os.path.join(edit, "broll" if variant == "broll" else "music", "approved.json")
    try: now = stamp(os.path.join(edit, under + ".mp4"), approved); os.stat(os.path.join(edit, new_name + ".mp4"))
    except OSError: return False
    return e.get("whole", True) is True and all(e.get(k) == v for k, v in now.items()) and not _tracks_changed(e.get("tracks")) and (variant != "broll_music" or up_to_date(edit, name, "broll"))


# ---- the check
def problem(shape, text, code="other", level="WARN", t0=None, t1=None, measured=None, data=None):
    """one finding, in the form of the edit description"""
    return {"code": code, "level": level, "shape": shape, "t0": t0, "t1": t1, "text": text, "measured": measured, "data": data, "by": "final"}


def write_check(edit, new_name, problems, not_measured):
    """not_measured: [{"code", "why"}]"""
    return write_json(os.path.join(edit, new_name + "_check.json"), {"version": 1, "problems": list(problems), "not_measured": list(not_measured)})


# ---- the credits
def _clock(t): return "%d:%02d" % (int(t) // 60, int(t) % 60)


def _day(v): return str(v)[:10] if v else None


def _plain(v): return " ".join(str(v or "").split())          # a library's text is one line here, whatever it holds


def picture_changes(p):
    own = "a slow zoom" if p.get("motion") in ("in", "out") else "no zoom"
    return {"corner": "resized, set in a small frame, %s", "full": "resized or trimmed to the frame, %s"}.get(p.get("layout"), "resized or trimmed to the frame, partly covered by the speaker, %s") % own


def _entry(head, rows): return "\n".join([head] + ["       " + r for r in rows if r])


def picture_credit(p):
    c = p.get("candidate") or {}; own = c.get("source") == "own"
    by = _plain(c.get("by"))
    return _entry("%s  %s%s" % (_clock(p.get("t0") or 0), _plain(c.get("title")) or "Untitled", " by " + by if by else ""), [
        "Credit: " + _plain(c.get("credit")) if c.get("credit") else "",
        "From: " + (LIBRARY["own"] if own else LIBRARY.get(c.get("source"), _plain(c.get("source")))) + (", " + _plain(c.get("page")) if c.get("page") else ""),
        "" if own and not c.get("licence_name") else "License: " + (_plain(c.get("licence_name") or c.get("licence")) or "not stated") + (", " + _plain(c.get("licence_url")) if c.get("licence_url") else ""),
        "Changed: " + picture_changes(p),
        "License read on " + _day(c.get("checked")) if c.get("checked") and not own else ""])


def music_credit(m):
    n = m.get("note") or {}; title = os.path.splitext(os.path.basename(str(m.get("track") or "").replace("\\", "/")))[0]
    return _entry("%s  %s" % (_clock(m.get("t0") or 0), title or "Untitled"), [
        "Credit: " + _plain(n.get("credit")) if n.get("credit") else "",
        "From: " + (_plain(n.get("source")) or "not stated"),
        "License: " + (_plain(m.get("licence_name") or n.get("license")) or "not stated") + (", " + _plain(m.get("licence_url")) if m.get("licence_url") else ""),
        "Changed: " + (m.get("changed") or "shortened, faded and mixed under the voice"),
        "License read on " + _day(m.get("checked")) if m.get("checked") else ""])


def write_credits(edit, new_name, pictures=(), music=(), late=None):
    """<new_name>_CREDITS.txt, and DESCRIPTION_CREDITS.txt as its copy. Give both lists as they are IN that video.
    Returns the path of the first. A copy that could not be written is a sentence in `late`."""
    out, seen = ["Credits for %s.mp4. Paste this into the description of your video." % new_name], set()
    if pictures: out += ["PICTURES"] + [picture_credit(p) for p in pictures]
    if music:
        out.append("MUSIC AND SOUNDS")
        for m in music:
            if m.get("track") in seen: continue
            seen.add(m.get("track")); out.append(music_credit(m))
    must = any((p.get("candidate") or {}).get("credit_needed") for p in pictures) or any((m.get("note") or {}).get("credit") for m in music)
    if must: out.append("Some of these licenses ask for the credit: keep these lines wherever you publish the video.")
    if any((p.get("candidate") or {}).get("source") == "nasa" for p in pictures): out.append("NASA asks to be named as the source: keep the lines of its pictures.")
    out.append("Each license is what the library, or the note beside the track, states. Look at the page before you publish.")
    text = "\n\n".join(out) + "\n"
    path = write_text(os.path.join(edit, new_name + "_CREDITS.txt"), text)
    try: write_text(os.path.join(edit, "DESCRIPTION_CREDITS.txt"), text)
    except OSError:
        if late is None: raise
        late.append("DESCRIPTION_CREDITS.txt is open in another program, so it still has older credits. The right ones are in %s." % os.path.basename(path))
    return path


def avcc(path):
    """how the H.264 in this file is to be decoded (the avcC box of its picture), as hex, or "". Two files with the same
    one can be joined. The boxes are followed from the top: the same four letters may stand anywhere in the picture."""
    skip = {b"moov": 0, b"trak": 0, b"mdia": 0, b"minf": 0, b"stbl": 0, b"stsd": 8, b"avc1": 78}
    def look(f, at, end):
        while at + 8 <= end:
            f.seek(at); h = f.read(16); size, kind, head = int.from_bytes(h[:4], "big"), h[4:8], 8
            if size == 1: size, head = int.from_bytes(h[8:16], "big"), 16
            elif size == 0: size = end - at
            if size < head or at + size > end: return ""
            if kind == b"avcC": f.seek(at + head); return f.read(size - head).hex()
            got = look(f, at + head + skip[kind], at + size) if kind in skip else ""
            if got: return got
            at += size
        return ""
    with open(path, "rb") as f: return look(f, 0, os.path.getsize(path))
