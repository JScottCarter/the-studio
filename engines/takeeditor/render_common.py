"""What the programs that read an edit's account share (edit_take.py, ffmpeg_render.py, mlt_render.py, export_timeline.py): finding
the edit, old accounts filled up to version 2 (docs/EDIT_DESCRIPTION.md), a clip at another frame rate brought to the edit's, the
captions drawn to match Blender's, and the measuring of a render against Blender's. Not run on its own; no numpy (Blender loads it)."""
import glob, hashlib, json, os, re, struct, subprocess, sys
from true_timing import exact_rate, text

HERE = os.path.dirname(os.path.abspath(__file__))


def font_widths(path):
    """Letter widths of a TrueType font, as a share of its size: just enough of the file is read (the character map and
    the widths table) to break caption lines and size their box without another program."""
    import struct
    d = open(path, "rb").read()
    tabs = {d[12 + 16 * i:16 + 16 * i].decode("latin1"): struct.unpack(">II", d[20 + 16 * i:28 + 16 * i]) for i in range(struct.unpack(">H", d[4:6])[0])}
    upm = struct.unpack(">H", d[tabs["head"][0] + 18:tabs["head"][0] + 20])[0]
    nh = struct.unpack(">H", d[tabs["hhea"][0] + 34:tabs["hhea"][0] + 36])[0]
    hm = tabs["hmtx"][0]; aw = [struct.unpack(">H", d[hm + 4 * i:hm + 4 * i + 2])[0] for i in range(nh)]
    cm = tabs["cmap"][0]; gid = {}
    subs = [struct.unpack(">HHI", d[cm + 4 + 8 * i:cm + 12 + 8 * i]) for i in range(struct.unpack(">H", d[cm + 2:cm + 4])[0])]
    for want in (12, 4):
        for pl, en, off in subs:
            o = cm + off; fmt = struct.unpack(">H", d[o:o + 2])[0]
            if fmt != want or gid: continue
            if fmt == 12:
                for g in range(struct.unpack(">I", d[o + 12:o + 16])[0]):
                    c0, c1, g0 = struct.unpack(">III", d[o + 16 + 12 * g:o + 28 + 12 * g])
                    if c1 - c0 < 70000:
                        for c in range(c0, c1 + 1): gid[c] = g0 + c - c0
            else:
                n = struct.unpack(">H", d[o + 6:o + 8])[0] // 2
                ends = struct.unpack(">%dH" % n, d[o + 14:o + 14 + 2 * n]); st = o + 16 + 2 * n
                starts = struct.unpack(">%dH" % n, d[st:st + 2 * n]); deltas = struct.unpack(">%dh" % n, d[st + 2 * n:st + 4 * n])
                ro = st + 4 * n; ranges = struct.unpack(">%dH" % n, d[ro:ro + 2 * n])
                for i in range(n):
                    for c in range(starts[i], min(ends[i], 0xFFFE) + 1):
                        if ranges[i] == 0: g = (c + deltas[i]) & 0xFFFF
                        else:
                            q = ro + 2 * i + ranges[i] + 2 * (c - starts[i]); g = struct.unpack(">H", d[q:q + 2])[0]
                            g = (g + deltas[i]) & 0xFFFF if g else 0
                        gid[c] = g
    return lambda ch: aw[min(gid.get(ord(ch), 0), nh - 1)] / upm


def video_size(path):
    """(width, height) as shown (a phone's rotation counted), or None when ffprobe is not here or cannot read it"""
    import subprocess
    try:
        fp = find_ffmpeg("ffprobe")
        if not fp: return None
        r = subprocess.run([fp, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:stream_side_data=rotation", "-of", "json", path],
                           capture_output=True, text=True, timeout=60)
        st = json.loads(r.stdout)["streams"][0]; w, h = int(st["width"]), int(st["height"])
        rot = next((abs(int(float(d["rotation"]))) for d in st.get("side_data_list", []) if "rotation" in d), 0)
        return (h, w) if rot in (90, 270) else (w, h)
    except Exception: return None


def find_ffmpeg(exe, tag="FFMPEG"):
    env = os.environ.get("TAKEEDITOR_" + exe.upper(), "").strip().strip('"')
    if env and not os.path.isfile(env):     # a path somebody set and got wrong is said, not skipped for another ffmpeg
        sys.exit("%s TAKEEDITOR_%s is set to %s, and there is no such file. Correct it, or remove it to use the ffmpeg in ..\\TakeEditor_tools\\ffmpeg or on the path."
                 % (tag, exe.upper(), env))
    import shutil
    c = [env] + glob.glob(os.path.join(HERE, "..", "TakeEditor_tools", "ffmpeg", "*", "bin", exe + ".exe")) + [shutil.which(exe) or ""]
    return next((os.path.abspath(p) for p in c if p and os.path.exists(p)), None)


def own_clock(path, wav):
    """The sound of a recording as a WAV that starts with its first picture, by ffmpeg. Blender plays the coder's lead-in too, which
    the file asks to skip, so its sound comes some 20 ms late. -> wav, or path itself when there is no ffmpeg or no sound"""
    ff = find_ffmpeg("ffmpeg")
    if not ff: return path
    # async=1000: a file whose sound clock runs a hair off its samples is stretched by that hair. With 1, 0.1 s is dropped at once, inside a word.
    even, late = "aresample=async=1000:first_pts=0", picture_offset(path)
    if late > 0: even += ",atrim=start=%.6f,asetpts=PTS-STARTPTS" % late
    try: r = subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-i", path, "-map", "0:a:0", "-af", even, "-c:a", "pcm_s16le", "-rf64", "auto", wav],
                            capture_output=True)
    except OSError: return path
    return wav if r.returncode == 0 and os.path.isfile(wav) and os.path.getsize(wav) > 100 else path


def old_clock(work):
    """was the analysis in this folder made before own_clock? Its words and cuts are on Blender's clock, so the sound must be too"""
    return any(os.path.isfile(os.path.join(work, n)) for n in ("audio16k.wav", "words.json")) and not os.path.isfile(os.path.join(work, "clock.txt"))


def wav_form(path):
    """(1 whole numbers or 3 float, channels, samples a second, bits, where the samples start, their bytes) of a WAV file, or
    None when it is not one, whatever its name says. Python's own reader knows no float."""
    try:
        with open(path, "rb") as f:
            riff = f.read(12); form = None
            if riff[:4] != b"RIFF" or riff[8:] != b"WAVE": return None
            while len(head := f.read(8)) == 8:
                size = struct.unpack("<I", head[4:])[0]
                if head[:4] == b"data" and form: return form + (f.tell(), max(0, min(size, os.path.getsize(path) - f.tell())))
                body = f.read(min(size, 64)); f.seek(size - len(body) + size % 2, 1)
                if head[:4] == b"fmt ":
                    kind, channels, rate, _, _, bits = struct.unpack("<HHIIHH", body[:16])
                    if kind == 0xFFFE: kind = struct.unpack("<H", body[24:26])[0]      # the longer form names it further on
                    form = (kind, channels, rate, bits) if kind in (1, 3) else None
    except (OSError, struct.error): pass
    return None


def pick_edit(edit, shape, take, tag):
    """the one built edit of that shape in the folder: its name and what edit_take.py wrote down about it"""
    cands = glob.glob(os.path.join(glob.escape(edit), "_build", (glob.escape(take) if take else "*") + "_" + shape + "_segs.json"))
    if not cands: sys.exit("%s No %s edit found in this folder%s: %s\n%s Make the video first (Edit Take.bat), then run this on its edit folder."
                           % (tag, shape, " for the take " + take if take else "", edit, tag))
    if len(cands) > 1: sys.exit("%s This folder holds the edits of %d takes. Say which one with --take <take name>:\n%s"
                                % (tag, len(cands), "\n".join(tag + "   " + os.path.basename(c)[:-len("_" + shape + "_segs.json")] for c in sorted(cands))))
    S = json.load(open(cands[0], encoding="utf-8"))
    if "parts" not in S: sys.exit("%s This edit was built before the editor wrote down its pieces. Make the video again, then run this." % tag)
    if S.get("version", 1) > 2: sys.exit("%s This edit was made by a newer Studio. Update the Studio, then try again." % tag)
    name = os.path.basename(cands[0])[:-len("_segs.json")]
    return name, S if S.get("version") == 2 else as_version_2(S, edit, name, shape)


def as_version_2(S, edit, name, shape):
    """an older account with the fields version 2 adds, as far as the edit folder still tells them. Its colour is not known."""
    rate = exact_rate(S["fps"]); total = sum(p["n"] for p in S["parts"]); OW, OH = S["frame"]
    softs, parts = {s["rec"]: s for s in S.get("soft") or []}, []
    for k, p in enumerate(S["parts"]):
        p = dict(p, id="p%03d" % k, soft=None, color=None); p.setdefault("src_fps", S["fps"]); s = softs.get(p["rec"]) if k else None
        if s: p["soft"] = dict({q: parts[-1][q] for q in ("src", "graded", "src_fps", "scale", "cx", "cy", "W", "H")}, n=int(s["n"]), **{"in": s["in"]})
        parts.append(p)
    cues, found = tall_cues(edit, name, shape)
    captions = {"cues": [{"t0": t0, "t1": t1, "lines": l if isinstance(l, list) else [l], "take": None} for t0, t1, l in cues], "burned": OH > OW} if cues else None
    return dict(S, version=1, shape=shape, rate=[rate.numerator, rate.denominator], total_frames=total, parts=parts, captions=captions,
                vignette=[None, None] if os.path.exists(vignette_file(edit, S)) else None, fade_out=int(round(rate) * 0.5) if total > rate * 3 else 0)


def vignette_file(edit, S): return os.path.join(edit, "_build", "vignette_%dx%d.png" % tuple(S["frame"]))


# ---- a clip at another frame rate
def in_step(n, own, rate):
    """True when n frames of a file at `own` can be shown one for one at the edit's `rate`: the picture then leaves the
    sound by less than half a frame of the edit. Every program asks here, so they all show the same frames."""
    own, rate = exact_rate(own), exact_rate(rate)
    return abs(n / own - n / rate) < 1 / rate / 2


def frame_after(first, n, own, rate):
    """the source frame that follows n frames of the edit begun on source frame `first`"""
    return first + (n if in_step(n, own, rate) else int(round(n * exact_rate(own) / exact_rate(rate))))


_LATE = {}


def picture_offset(path):
    """seconds between the start of a file and its first picture (a camera's sound can begin before it). 0 when it cannot be read."""
    if path not in _LATE:
        fp = find_ffmpeg("ffprobe"); _LATE[path] = 0.0
        if fp:
            try:
                r = subprocess.run([fp, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=start_time:format=start_time", "-of", "json", path],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
                d = json.loads(r.stdout); _LATE[path] = float(d["streams"][0]["start_time"]) - float(d["format"]["start_time"])
            except (OSError, ValueError, KeyError, IndexError): pass
    return _LATE[path]


def from_frame(path, first, n, own, rate):
    """(ffmpeg's input options, the filters that follow): n frames for the edit, from source frame `first` on. The file is
    entered half a frame early, so a rounded time never loses the frame wanted; a file that ends early holds its last one."""
    o = exact_rate(own); at = picture_offset(path) + float((first - 0.5) / o)
    r = exact_rate(rate); even = ""
    if o != r: even = "*%s" % (o / r) if in_step(n, own, rate) else "+%.6f/TB" % float((1 / r - 1 / o) / 2)      # one for one, or the nearest frame each time
    return (["-ss", "%.6f" % at] if first > 0 and at > 0 else []) + ["-i", path], \
        "setpts=(PTS-STARTPTS)%s,fps=%s:start_time=0,tpad=stop_mode=clone:stop_duration=%d" % (even, text(r), int(n / r) + 2)


def frames_at_rate(ff, path, first, n, own, rate, folder):
    """A copy of n frames' worth of a recording at the edit's own rate, starting on source frame `first`. Blender shows one
    frame of a file for each frame of the video, so 25 a second in a 29.97 edit ran 0.2 s ahead in every second."""
    st = os.stat(path); key = json.dumps([os.path.abspath(path), st.st_size, st.st_mtime_ns, first, n, text(exact_rate(own)), text(exact_rate(rate)), 2])
    out = os.path.join(folder, "rate_%s.mp4" % hashlib.sha256(key.encode()).hexdigest()[:16])
    if not os.path.exists(out):
        head, vf = from_frame(path, first, n, own, rate); part = out[:-4] + ".part.mp4"
        r = subprocess.run([ff, "-y", "-nostdin", "-v", "error"] + head + ["-an", "-vf", vf, "-frames:v", str(n), "-c:v", "libx264", "-preset", "veryfast", "-crf", "8", "-g", "15", part],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode: raise RuntimeError((r.stderr or "").strip()[-300:])
        os.replace(part, out)
    return out


def tall_cues(edit, name, shape):
    """The tall video's captions, already in the cut's own time: (cues, the file they came from or None). First the
    captions exactly as Blender drew them (kept in _build), else the take's caption file (the wide video's: same cut)."""
    base = name[:-len(shape) - 1]
    drawn = os.path.join(edit, "_build", name + "_cues.json")
    if os.path.exists(drawn):
        return [(c[0], c[1], [x.strip() for x in c[2]]) for c in json.load(open(drawn, encoding="utf-8"))], drawn
    srt = next((f for f in [os.path.join(edit, name + ".srt")] + sorted(glob.glob(os.path.join(glob.escape(edit), glob.escape(base) + "_*x*.srt"))) if os.path.exists(f)), None)
    cues = []
    if srt:
        secs = lambda v: sum(float(x) * m for x, m in zip(v.strip().replace(",", ".").split(":"), (3600, 60, 1)))
        for b in re.split(r"\n\s*\n", open(srt, encoding="utf-8-sig").read().strip()):
            ln = b.strip().splitlines()
            if len(ln) >= 3 and "-->" in ln[1]:
                t0, t1 = [secs(v) for v in ln[1].split("-->")]
                cues.append((t0, t1, " ".join(x.strip() for x in ln[2:])))      # one block, wrapped to the narrow frame
    return cues, srt


def no_captions_text(tag, edit, name, shape, srt):
    return ("%s WARNING: this tall video has NO captions. Blender draws them into the tall picture; this engine needs the caption file\n"
            "%s   of the same take to do that (%s) and found %s. Build the wide shape too, then run this again."
            % (tag, tag, os.path.join(edit, name[:-len(shape) - 1] + "_16x9.srt"), "none" if not srt else "it empty"))


def drawn_cues(S):
    """the captions that belong in the picture itself: [(t0, t1, lines)]"""
    c = S.get("captions") or {}
    return [(q["t0"], q["t1"], q["lines"]) for q in c.get("cues", [])] if c.get("burned") else []


def write_ass(cues, OW, OH, fps, path):
    """The captions as an .ass file that libass draws the way edit_take.py draws them in Blender: Geist Bold at 4.5
    percent of the width, wrapped at 92 percent of it, white on one soft dark rounded box 1.2 percent of the width
    larger than the words, the box's bottom 16.2 percent up the picture less that margin (below the chin, above the
    app's buttons). The lines are broken here, from the font's own letter widths, so the box can be drawn to fit
    them; a caption given as a list keeps its own lines. A wide picture has them at 4.4 percent of its height, 7 percent up.
    libass sizes a font by its full line (Geist: 1.3 em, and it comes out 4 percent small), Blender by the em.
    Returns the most lines any caption has."""
    fs, up = int(round(OW * 0.045 if OH > OW else OH * 0.044)), 0.162 if OH > OW else 0.07; most_w = OW * (0.92 if OH > OW else 0.88); pad = int(round(OW * 0.012)); step = int(round(fs * 1.3))
    adv = font_widths(os.path.join(HERE, "fonts", "Geist-Bold.ttf"))
    width = lambda t: sum(adv(ch) for ch in t) * fs
    tc = lambda v: "%d:%02d:%05.2f" % (v // 3600, v % 3600 // 60, v % 60)
    mv = int(round(OH * up + fs * 0.04))
    ass = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: %d" % OW, "PlayResY: %d" % OH, "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
           "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
           "Style: Cap,Geist,%.1f,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,0,1,2,0,0,%d,1" % (fs * 1.352, mv),
           "Style: Box,Geist,20,&H620D0A08,&H620D0A08,&H620D0A08,&H620D0A08,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1",
           "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    most = 0
    for t0, t1, text in cues:
        f0 = int(round(t0 * fps)); f1 = max(f0 + 4, int(round(t1 * fps)))           # on the same frames as Blender's
        lines, cur = [], ""
        for ln in [text] if isinstance(text, str) else text:
            for wd in ln.replace("{", "(").replace("}", ")").replace("\\", "/").split():
                if cur and width(cur + " " + wd) > most_w: lines.append(cur); cur = wd
                else: cur = (cur + " " + wd).strip()
            if cur: lines.append(cur); cur = ""
        if not lines: continue
        most = max(most, len(lines))
        bw = max(width(l) for l in lines) + 2 * pad; bh = len(lines) * step + 2 * pad - 2
        x0, x1 = (OW - bw) / 2, (OW + bw) / 2; y1 = OH - (int(round(OH * up)) - pad); y0 = y1 - bh
        r = min(fs * 0.58, bh / 2, bw / 2); k = r * 0.448                               # round corners, as Blender's box
        shape_ = ("m %.1f %.1f l %.1f %.1f b %.1f %.1f %.1f %.1f %.1f %.1f l %.1f %.1f b %.1f %.1f %.1f %.1f %.1f %.1f "
                  "l %.1f %.1f b %.1f %.1f %.1f %.1f %.1f %.1f l %.1f %.1f b %.1f %.1f %.1f %.1f %.1f %.1f"
                  % (x0 + r, y0, x1 - r, y0, x1 - k, y0, x1, y0 + k, x1, y0 + r, x1, y1 - r, x1, y1 - k, x1 - k, y1, x1 - r, y1,
                     x0 + r, y1, x0 + k, y1, x0, y1 - k, x0, y1 - r, x0, y0 + r, x0, y0 + k, x0 + k, y0, x0 + r, y0))
        when = "%s,%s" % (tc((f0 - 0.5) / fps), tc((f1 - 0.5) / fps))      # ass times are hundredths: half a frame early lands on the frame
        ass.append("Dialogue: 0,%s,Box,,0,0,0,,{\\an7\\pos(0,0)\\p1}%s{\\p0}" % (when, shape_))
        for i, ln in enumerate(lines): ass.append("Dialogue: 1,%s,Cap,,0,0,0,,{\\an2\\pos(%.1f,%d)}%s" % (when, OW / 2, OH - mv - (len(lines) - 1 - i) * step, ln))      # each line on its own: libass spaces them wider
    open(path, "w", encoding="utf-8").write("\n".join(ass) + "\n")
    return most


def compare(FF, FP, ref, out, work, fps, engine):
    """this engine's video against Blender's render of the same edit: frames, length, loudness, picture per frame"""
    def probe(f):
        r = subprocess.run([FP, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets,r_frame_rate:format=duration", "-of", "json", f],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode: sys.exit("COMPARE could not read %s: %s" % (f, (r.stderr or "").strip()[-300:]))
        d = json.loads(r.stdout); return int(d["streams"][0]["nb_read_packets"]), float(d["format"]["duration"])

    def loud(f):
        r = subprocess.run([FF, "-hide_banner", "-nostats", "-i", f, "-vn", "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr); return float(m[-1]) if m else None

    (n1, d1), (n2, d2) = probe(ref), probe(out)
    print("COMPARE frames: Blender %d, %s %d. Length: %.3f s, %.3f s" % (n1, engine, n2, d1, d2))
    print("COMPARE loudness: Blender %s LUFS, %s %s LUFS" % (loud(ref), engine, loud(out)))
    stats = os.path.join(work, "psnr.txt")
    subprocess.run([FF, "-y", "-v", "error", "-i", out, "-i", ref, "-lavfi", "[0:v][1:v]psnr=stats_file='%s'" % stats.replace("\\", "/").replace(":", "\\:"), "-f", "null", "-"],
                   capture_output=True, text=True)
    vals = [float(m.group(1)) if m.group(1) != "inf" else 99.0 for m in (re.search(r"psnr_avg:(\S+)", ln) for ln in open(stats)) if m]
    if vals:
        srt_ = sorted(vals); low = [(i, v) for i, v in enumerate(vals) if v < 26]
        same = sum(1 for v in vals if v >= 35)
        print("COMPARE The two videos look the same in %d of %d frames; %d are close; %d are a different picture."
              % (same, len(vals), len(vals) - same - len(low), len(low)))
        print("COMPARE   (the measure: PSNR, middle %.1f dB, lowest %.1f; 35 or more is the same to the eye, under 26 is a different frame)" % (srt_[len(srt_) // 2], srt_[0]))
        runs, prev = [], None
        for i, v in low:
            if prev is not None and i - prev <= 2: runs[-1][1] = i
            else: runs.append([i, i])
            prev = i
        for r0, r1 in runs[:12]: print("COMPARE   differs at %.2f s for %d frame(s)" % (r0 / fps, r1 - r0 + 1))
    return vals
