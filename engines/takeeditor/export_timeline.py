"""Hand an edit to another video editor: one file that the program opens, with every shot, cut, dissolve and pickup in place.

    python export_timeline.py <edit folder> --program resolve|premiere|finalcut|kdenlive|shotcut|other
                              [--take <take name>] [--shape 16x9] [--raw] [--copy-clips]

Reads what edit_take.py wrote for the shape (docs/EDIT_DESCRIPTION.md) and writes <edit>\\handoff\\<program>\\
(or "<program> 2" and so on: what was handed off before may hold somebody's work, and is never written over):
  resolve, premiere  <name>.xml     Final Cut Pro 7 XML: cuts, dissolves, framing (Basic Motion), closing fade
  finalcut           <name>.fcpxml  FCPXML 1.10: the same, for Final Cut Pro
  kdenlive           <name>.otio    OpenTimelineIO: cuts and dissolves
  shotcut            <name>.mlt     a Shotcut project: everything, with markers
  other              <name>.edl     CMX 3600: cuts and dissolves; and <name>.blend, the edit as Blender has it
  and with each: the finished voice and the voice as recorded (.wav), the captions (.srt) and READ ME.txt
--raw points at the camera files instead of the ones with the look. --copy-clips puts the recordings in clips\\ beside
the file; without it they stay where they are. Without --program the .xml, .otio and .edl go to <edit>\\handoff\\.
The sound is one finished track under the whole cut, so sync does not depend on the program that opens it.
What a program does not take over is printed as `EXPORT note <text>`; the last line is `EXPORT file <path>`.
Pure Python, nothing to install (ffprobe, when it is there, reads the cameras' time code).
"""
import argparse, json, os, shutil, subprocess, sys
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr
from render_common import find_ffmpeg, pick_edit, vignette_file, wav_form
from true_timing import at_rate, exact_rate

PROGRAMS = {"resolve": "DaVinci Resolve", "premiere": "Premiere", "finalcut": "Final Cut Pro", "kdenlive": "Kdenlive", "shotcut": "Shotcut", "other": "The other program"}
ap = argparse.ArgumentParser()
ap.add_argument("edit"); ap.add_argument("--take"); ap.add_argument("--shape", default="16x9"); ap.add_argument("--program", choices=list(PROGRAMS))
ap.add_argument("--raw", action="store_true", help="point at the camera files, not the graded ones")
ap.add_argument("--copy-clips", action="store_true", help="put copies of the recordings beside the file")
a = ap.parse_args()
edit = os.path.abspath(a.edit)
if not os.path.isdir(edit): sys.exit("EXPORT there is no folder %s. Give the edit folder (the one that holds the finished videos)." % edit)
name, S = pick_edit(edit, a.shape, a.take, "EXPORT")
RATE = exact_rate("%d/%d" % tuple(S["rate"])); fps = int(round(RATE))          # timecode counts whole frames; the true rate goes beside it
(OW, OH), parts, total, fade = S["frame"], S["parts"], S["total_frames"], S.get("fade_out") or 0
notes = []


def new_folder():
    """a folder of its own for each hand-off: in Shotcut and Blender the file handed off is the project the person goes on saving
    into, and the voice is worked on there too. Only a folder without any file in it is used again (its clips can be there)."""
    top = os.path.join(edit, "handoff"); there = lambda d: os.path.isdir(d) and any(not e.is_dir() for e in os.scandir(d))
    names = ([a.program] + ["%s %d" % (a.program, k) for k in range(2, 10000)]) if a.program else ["."] + ["%d" % k for k in range(2, 10000)]
    k = next(k for k, n in enumerate(names) if not there(os.path.join(top, n)))
    earlier = [os.path.normpath(os.path.join(top, n)) for n in names[:k]]; folder = os.path.normpath(os.path.join(top, names[k])); os.makedirs(folder, exist_ok=True)
    if k: notes.append("The files from before are untouched. These are in a new folder: %s." % os.path.relpath(folder, edit).replace("\\", "/"))
    return folder, earlier


out, EARLIER = new_folder()
first = lambda p: at_rate(p["in"], p, RATE)             # where the piece starts in its file, on the timeline's clock
label = lambda p: "%s %s" % ({"take": "main", "cam2": "camera 2", "pick": "pickup"}[p["kind"]], p["size"] or "")


def note(text):
    if text not in notes: notes.append(text)


def save(ext, text):
    path = os.path.join(out, name + ext)
    with open(path, "w", encoding="utf-8", newline="\n") as f: f.write(text)
    return path


# ---- the recordings
def shown(p):
    if a.raw or not p.get("graded"): return p["src"]
    if os.path.exists(p["graded"]): return p["graded"]
    note("The file with the look for %s is gone, so the recording from the camera is used there." % os.path.basename(p["src"]))
    return p["src"]


USED = list(dict.fromkeys([shown(p) for p in parts] + [shown(p["soft"]) for p in parts if p.get("soft")]))
AT = {f: os.path.abspath(f) for f in USED}


def copy_clips():
    """the recordings beside the file, each under its own name; one that is already there and the same is kept"""
    gone = [f for f in USED if not os.path.exists(f)]
    if gone: sys.exit("EXPORT %s is not where it was, so it cannot be copied. Put it back, or make the files without copies of the clips." % gone[0])
    folder = os.path.join(out, "clips"); os.makedirs(folder, exist_ok=True); names = set(); todo = []
    for f in USED:
        stem, ext = os.path.splitext(os.path.basename(f)); new, k = stem + ext, 2
        while new.lower() in names: new = "%s %d%s" % (stem, k, ext); k += 1
        names.add(new.lower()); AT[f] = os.path.join(folder, new); st = os.stat(f)
        same = os.path.exists(AT[f]) and os.path.getsize(AT[f]) == st.st_size and abs(os.path.getmtime(AT[f]) - st.st_mtime) < 2.1       # some drives keep times to 2 s
        if not same: todo.append((f, st.st_size))
    for f, n in list(todo):                                    # an earlier hand-off holds the same copy: the same bytes under a second name take no room
        for old in EARLIER:
            twin = os.path.join(old, "clips", os.path.basename(AT[f]))
            try:
                if os.path.getsize(twin) != n or abs(os.path.getmtime(twin) - os.path.getmtime(f)) >= 2.1: continue
                if os.path.exists(AT[f]): os.remove(AT[f])
                os.link(twin, AT[f]); todo.remove((f, n)); break
            except OSError: continue                           # not every drive can do that: then it is copied
    need = sum(n for _, n in todo); free = shutil.disk_usage(folder).free
    if need > free: sys.exit("EXPORT the copies of the clips need %.1f GB and this drive has %.1f GB free. Make room, or make the files without copies of the clips." % (need / 1e9, free / 1e9))
    for k, (f, n) in enumerate(todo):
        print("EXPORT copying clip %d of %d (%.0f MB)" % (k + 1, len(todo), n / 1e6), flush=True)
        part = AT[f] + ".part"
        try: shutil.copy2(f, part); os.replace(part, AT[f])
        except OSError as e:
            if os.path.exists(part): os.remove(part)
            sys.exit("EXPORT %s could not be copied: %s" % (f, e.strerror or e))


if a.copy_clips: copy_clips()
else:
    for f in USED:
        if not os.path.exists(f): note("%s is not where it was. The program will ask for it." % f)


def beside(path):
    """the path from the file's own folder when it lies in it, else the full one; always with forward slashes"""
    path = os.path.abspath(path); inside = os.path.normcase(path).startswith(os.path.normcase(out) + os.sep)
    return (os.path.relpath(path, out) if inside else path).replace("\\", "/")


def full_url(path): return "file://localhost/" + quote(os.path.abspath(path).replace("\\", "/").lstrip("/"), safe="/:")


_CODE = {}


def code_of(path, own):
    """(the time code of a recording's first frame counted in frames at its own rate, drop-frame or not): cameras seldom start at 0"""
    if path not in _CODE:
        _CODE[path] = (0, False); fp = find_ffmpeg("ffprobe", "EXPORT")
        if fp and os.path.exists(path):
            try:
                r = subprocess.run([fp, "-v", "error", "-show_entries", "stream_tags=timecode:format_tags=timecode", "-of", "json", path], capture_output=True, text=True, encoding="utf-8", errors="replace")
                d = json.loads(r.stdout); t = next(x["tags"]["timecode"] for x in d.get("streams", []) + [d.get("format", {})] if x.get("tags", {}).get("timecode"))
                h, m, s, f = [int(v) for v in t.replace(";", ":").replace(".", ":").split(":")]; n = int(round(exact_rate(own))); drop = ";" in t
                minutes = h * 60 + m; _CODE[path] = ((minutes * 60 + s) * n + f - (n // 15 * (minutes - minutes // 10) if drop else 0), drop)
            except (OSError, ValueError, StopIteration): pass
    return _CODE[path]


def code_at_rate(p): return at_rate(code_of(shown(p), p.get("src_fps") or RATE)[0], p, RATE)


# ---- the sound and the captions
def copy_voice(key, path):
    new = os.path.join(out, "%s_voice_%s.wav" % (name, key)); shutil.copy2(path, new)
    _, channels, hz, bits = (wav_form(new) or (1, 1, 48000, 16))[:4]
    return new, channels, hz, bits


voice = {key: copy_voice(key, path) for key, path in (("mastered", (S.get("sound") or {}).get("voice_final") or S.get("voice")), ("raw", S.get("voice_raw"))) if path and os.path.exists(path)}
SOUNDS = [(key, said) + voice[key] for key, said in (("mastered", "voice (finished)"), ("raw", "voice (as recorded)")) if key in voice]
if "mastered" not in voice: note("The finished voice is missing, so there is no sound in this file. Make the video again to get it back.")
cues = (S.get("captions") or {}).get("cues") or []
stamp = lambda t: "%02d:%02d:%02d,%03d" % (t // 3600, t // 60 % 60, t % 60, int(round(t * 1000)) % 1000)
if cues: save(".srt", "\n".join("%d\n%s --> %s\n%s\n" % (k + 1, stamp(round(c["t0"], 3)), stamp(round(c["t1"], 3)), "\n".join(c["lines"])) for k, c in enumerate(cues)))


# ---- the dissolves
def run_on(k):
    """how many frames the piece before runs on under piece k. 0 = a plain cut: also when the old picture is not simply that piece going on."""
    p = parts[k]; s = p.get("soft") if k else None
    if not s: return 0
    q = parts[k - 1]; goes_on = shown(s) == shown(q) and abs(at_rate(s["in"], s, RATE) - first(q) - q["n"]) <= 1 and (s["scale"], s["cx"], s["cy"]) == (q["scale"], q["cx"], q["cy"])
    return max(0, min(int(s["n"]), p["n"], at_rate(q["frames"], q, RATE) - first(q) - q["n"])) if goes_on else 0


RUN = [run_on(k) for k in range(len(parts))] + [0]
RUN = [n if n > 1 else 0 for n in RUN]


# ---- Final Cut Pro 7 XML
def fcp7():
    def rate(of=RATE): return "<rate><timebase>%d</timebase><ntsc>%s</ntsc></rate>" % (int(round(of)), "TRUE" if of.denominator == 1001 else "FALSE")
    def param(pid, pname, body): return "<parameter><parameterid>%s</parameterid><name>%s</name>%s</parameter>" % (pid, pname, body)
    def dissolve(at, n, where): return ('<transitionitem><start>%d</start><end>%d</end><alignment>%s</alignment>%s<effect><name>Cross Dissolve</name><effectid>Cross Dissolve</effectid>'
                                        '<effectcategory>Dissolve</effectcategory><effecttype>transition</effecttype><mediatype>video</mediatype></effect></transitionitem>') % (at, at + n, where, rate())
    seen, items = {}, []
    for n, p in enumerate(parts):
        path = shown(p); fid = seen.get(path)
        if fid is None:
            fid = seen[path] = "file-%d" % (len(seen) + 1); own = exact_rate(p.get("src_fps") or RATE); code, drop = code_of(path, own)
            fdef = ('<file id="%s"><name>%s</name><pathurl>%s</pathurl>%s<duration>%d</duration>%s<media><video><samplecharacteristics>'
                    '<width>%d</width><height>%d</height></samplecharacteristics></video></media></file>') % (
                        fid, escape(os.path.basename(AT[path])), escape(full_url(AT[path])), rate(own), p["frames"],
                        "<timecode>%s<frame>%d</frame><displayformat>%s</displayformat></timecode>" % (rate(own), code, "DF" if drop else "NDF") if code else "", p["W"], p["H"])
        else: fdef = '<file id="%s"/>' % fid
        # the punch-in: scale in percent of the source's own pixels, centre as a share of the frame from its middle (right and down positive)
        right, down = -(p["cx"] - p["W"] / 2.0) * p["scale"], -(p["cy"] - p["H"] / 2.0) * p["scale"]
        motion = ("<filter><effect><name>Basic Motion</name><effectid>basic</effectid><effectcategory>motion</effectcategory><effecttype>motion</effecttype>"
                  "<mediatype>video</mediatype>%s%s</effect></filter>") % (
                      param("scale", "Scale", "<value>%.2f</value>" % (p["scale"] * 100)),
                      param("center", "Center", "<value><horiz>%.5f</horiz><vert>%.5f</vert></value>" % (right / OW, down / OH)))
        closing = fade if n == len(parts) - 1 and 1 < fade <= p["n"] else 0
        if RUN[n]: items.append(dissolve(p["rec"], RUN[n], "start"))
        # an end that lies under a transition is written -1: the transition holds the place
        items.append(('<clipitem id="clip-%d"><name>%s</name><duration>%d</duration>%s<start>%d</start><end>%d</end><in>%d</in><out>%d</out>%s%s</clipitem>') % (
            n + 1, escape("%03d %s" % (n + 1, label(p))), at_rate(p["frames"], p, RATE), rate(), -1 if RUN[n] else p["rec"], -1 if RUN[n + 1] or closing else p["rec"] + p["n"],
            first(p), first(p) + p["n"] + RUN[n + 1], fdef, motion))
        if closing: items.append(dissolve(total - fade, fade, "end-black"))
    tracks = []
    for key, said, path, channels, hz, bits in SOUNDS:
        for c in range(channels):
            fdef = ('<file id="file-%s"><name>%s</name><pathurl>%s</pathurl>%s<duration>%d</duration><media><audio><samplecharacteristics><depth>%d</depth><samplerate>%d</samplerate>'
                    '</samplecharacteristics><channelcount>%d</channelcount></audio></media></file>') % (key, escape(os.path.basename(path)), escape(full_url(path)), rate(), total, bits, hz, channels)
            tracks.append(('<track><clipitem id="voice-%s-%d"><name>%s</name><enabled>%s</enabled><duration>%d</duration>%s<start>0</start><end>%d</end><in>0</in><out>%d</out>%s'
                           '<sourcetrack><mediatype>audio</mediatype><trackindex>%d</trackindex></sourcetrack></clipitem></track>') % (
                               key, c + 1, said, "TRUE" if key == "mastered" else "FALSE", total, rate(), total, total, '<file id="file-%s"/>' % key if c else fdef, c + 1))
    return save(".xml", ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="5"><sequence id="seq-1"><name>%s</name><duration>%d</duration>%s'
                         '<media><video><format><samplecharacteristics>%s<width>%d</width><height>%d</height><pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>'
                         '<track>%s</track></video>%s</media></sequence></xmeml>\n') % (escape(name), total, rate(), rate(), OW, OH, "".join(items), "<audio>%s</audio>" % "".join(tracks) if tracks else ""))


# ---- Final Cut Pro X
def fcpx():
    secs = lambda f, r=RATE: "%d/%ds" % (f * r.denominator, r.numerator) if f else "0s"
    src = lambda path: "./" + quote(beside(path)) if not os.path.isabs(beside(path)) else "file:///" + quote(beside(path).lstrip("/"), safe="/:")
    sizes, assets, spine = {(RATE, OW, OH): "r1"}, {}, []
    for p in parts:
        path, own = shown(p), exact_rate(p.get("src_fps") or RATE)
        if path in assets: continue
        fmt = sizes.setdefault((own, p["W"], p["H"]), "r%d" % (len(sizes) + 1))
        assets[path] = ("a%d" % (len(assets) + 1), '<asset id="a%d" name=%s start="%s" duration="%s" hasVideo="1" videoSources="1" format="%s"><media-rep kind="original-media" src=%s/></asset>' % (
            len(assets) + 1, quoteattr(os.path.basename(AT[path])), secs(code_of(path, own)[0], own), secs(p["frames"], own), fmt, quoteattr(src(AT[path]))))
    for key, said, path, channels, hz, bits in SOUNDS:
        assets[key] = ("v-" + key, '<asset id="v-%s" name="%s" start="0s" duration="%s" hasAudio="1" audioSources="1" audioChannels="%d" audioRate="%d"><media-rep kind="original-media" src=%s/></asset>' % (
            key, said, secs(total), channels, hz, quoteattr(src(path))))
    half = [n // 2 for n in RUN]                 # Final Cut lays a dissolve half on each side of the cut, so the cut moves to its middle
    fades = lambda at, n: '<transition name="Cross Dissolve" offset="%s" duration="%s"/>' % (secs(at), secs(n))
    for k, p in enumerate(parts):
        path = shown(p); base = min(OW / p["W"], OH / p["H"]); code = code_at_rate(p); start = secs(code + first(p) + half[k])
        if half[k]: spine.append(fades(p["rec"], 2 * half[k]))
        under = "" if k else "".join('<asset-clip ref="v-%s" lane="-%d" offset="%s" name="%s" duration="%s" audioRole="dialogue"%s/>' % (
            s[0], n + 1, start, s[1], secs(total), "" if s[0] == "mastered" else ' enabled="0"') for n, s in enumerate(SOUNDS))
        spine.append('<asset-clip ref="%s" offset="%s" name=%s start="%s" duration="%s" srcEnable="video"><adjust-conform type="fit"/><adjust-transform position="%.4f %.4f" scale="%.5f %.5f"/>%s</asset-clip>' % (
            assets[path][0], secs(p["rec"] + half[k]), quoteattr("%03d %s" % (k + 1, label(p))), start, secs(p["n"] - half[k] + half[k + 1]),
            (p["W"] / 2 - p["cx"]) * p["scale"] / OH * 100, (p["cy"] - p["H"] / 2) * p["scale"] / OH * 100, p["scale"] / base, p["scale"] / base, under))      # percent of the frame's height, up positive
    if 1 < fade <= parts[-1]["n"]: spine.append(fades(total - fade, fade))
    formats = "".join('<format id="%s" frameDuration="%s" width="%d" height="%d" colorSpace="1-1-1 (Rec. 709)"/>' % (i, secs(1, r), w, h) for (r, w, h), i in sizes.items())
    return save(".fcpxml", '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.10"><resources>%s%s</resources><library><event name=%s><project name=%s>'
                '<sequence format="r1" duration="%s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k"><spine>%s</spine></sequence></project></event></library></fcpxml>\n' % (
                    formats, "".join(x[1] for x in assets.values()), quoteattr(name), quoteattr(name), secs(total), "".join(spine)))


# ---- OpenTimelineIO (its JSON written directly)
def otio(plain_paths):
    """Kdenlive takes the name of a file as it stands, never as a web address"""
    rt = lambda v: {"OTIO_SCHEMA": "RationalTime.1", "rate": float(RATE), "value": float(v)}
    tr = lambda s, d: {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(s), "duration": rt(d)}
    where = beside if plain_paths else full_url
    clip = lambda nm, path, s, d, avail, code=0: {"OTIO_SCHEMA": "Clip.1", "name": nm, "source_range": tr(code + s, d), "effects": [], "markers": [], "metadata": {},
                                                  "media_reference": {"OTIO_SCHEMA": "ExternalReference.1", "target_url": where(path), "available_range": tr(code, avail), "metadata": {}}}
    track = lambda nm, kind, children, on=True: {"OTIO_SCHEMA": "Track.1", "name": nm, "kind": kind, "children": children, "effects": [], "markers": [], "metadata": {}, "source_range": None, "enabled": on}
    row = []
    for n, p in enumerate(parts):
        if RUN[n]: row.append({"OTIO_SCHEMA": "Transition.1", "name": "Dissolve", "transition_type": "SMPTE_Dissolve", "in_offset": rt(0), "out_offset": rt(RUN[n]), "metadata": {}})
        row.append(clip("%03d %s" % (n + 1, label(p)), AT[shown(p)], first(p), p["n"], at_rate(p["frames"], p, RATE), code_at_rate(p)))
    tracks = [track("V1", "Video", row)] + [track("A1", "Audio", [clip(s[1], s[2], 0, total, total)]) for s in SOUNDS if s[0] == "mastered"]
    return save(".otio", json.dumps({"OTIO_SCHEMA": "Timeline.1", "name": name, "global_start_time": rt(0), "metadata": {},
                                     "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": tracks, "effects": [], "markers": [], "metadata": {}, "source_range": None}}, indent=1, ensure_ascii=False))


# ---- CMX 3600 EDL
def edl():
    tc = lambda f: "%02d:%02d:%02d:%02d" % (f // (fps * 3600), f // (fps * 60) % 60, f // fps % 60, f % fps)
    line = lambda n, kind, src, s, e, r0, r1: "%03d  AX       V     %-8s %s %s %s %s" % (n + 1, kind, tc(src + s), tc(src + e), tc(r0), tc(r1))
    lines = ["TITLE: " + name, "FCM: NON-DROP FRAME", ""]
    for n, p in enumerate(parts):
        s, code, r0, r1 = p.get("soft") if n else None, code_at_rate(p), p["rec"], p["rec"] + p["n"]
        if s and 1 < s["n"] <= p["n"]:           # the old picture as an event of no length, then the new one coming in over it
            t = at_rate(s["in"], s, RATE)
            lines += [line(n, "C", code_at_rate(s), t, t, r0, r0), line(n, "D    %03d" % s["n"], code, first(p), first(p) + p["n"], r0, r1),
                      "* FROM CLIP NAME: " + os.path.basename(AT[shown(s)]), "* TO CLIP NAME: " + os.path.basename(AT[shown(p)])]
        else: lines += [line(n, "C", code, first(p), first(p) + p["n"], r0, r1), "* FROM CLIP NAME: " + os.path.basename(AT[shown(p)])]
        lines += ["* SHOT: " + label(p), ""]
    return save(".edl", "\n".join(lines))


# ---- a Shotcut project
def shotcut():
    prop = lambda k, v: '<property name="%s">%s</property>' % (k, escape(str(v)))
    X, clock = [], lambda f: "%02d:%02d:%06.3f" % (lambda s: (s // 3600, s // 60 % 60, s % 60))(round(float(f / RATE), 3))
    whole = 'in="0" out="%d"' % (total - 1)

    def producer(pid, p, f0, n, said, closing=0):
        x, y = p["cx"] - OW / p["scale"] / 2, p["cy"] - OH / p["scale"] / 2          # the window's corner, source pixels
        size = at_rate(p.get("frames") or p["in"] + n, p, RATE); on = 'in="%d" out="%d"' % (f0, f0 + n - 1)
        X.append('<producer id="%s" in="0" out="%d">' % (pid, max(size, f0 + n) - 1) + prop("length", max(size, f0 + n)) + prop("eof", "pause") + prop("resource", beside(AT[shown(p)])) + prop("mlt_service", "avformat")
                 + prop("audio_index", -1) + prop("seekable", 1) + prop("shotcut:caption", said))
        X.append("<filter %s>" % on + prop("mlt_service", "affine") + prop("shotcut:filter", "affineSizePosition") + prop("background", "color:#00000000") + prop("transition.fill", 1) + prop("transition.distort", 1)
                 + prop("transition.rect", "%.3f %.3f %.3f %.3f 1" % (-x * p["scale"], -y * p["scale"], p["W"] * p["scale"], p["H"] * p["scale"])) + "</filter>")
        c = p.get("color")
        if c: X.append("<filter %s>" % on + prop("mlt_service", "lift_gamma_gain") + "".join(prop("lift_" + ch, 0) + prop("gamma_" + ch, "%.5f" % c["gamma"]) + prop("gain_" + ch, "%.5f" % g) for ch, g in zip("rgb", c["gain"])) + "</filter>")
        if closing: X.append("<filter %s>" % on + prop("mlt_service", "brightness") + prop("shotcut:filter", "fadeOutBrightness") + prop("shotcut:animOut", clock(closing)) + prop("alpha", 1)
                             + prop("level", "%d=1;%d=0" % (n - closing, n - 1)) + "</filter>")
        X.append("</producer>")

    row, marks, last = [], [], len(parts) - 1
    for k, p in enumerate(parts):
        s = p.get("soft") if k else None; n = int(s["n"]) if s else 0; f = first(p); said = "%03d %s" % (k + 1, label(p))
        if not 1 < n <= p["n"]: n = 0
        if n:
            t = at_rate(s["in"], s, RATE)
            producer("old%03d" % k, dict(s, color=parts[k - 1].get("color")), t, n, "%03d %s" % (k, label(parts[k - 1]))); producer("new%03d" % k, p, f, n, said)
            X.append('<tractor id="dissolve%03d" in="0" out="%d">' % (k, n - 1) + prop("shotcut:transition", "lumaMix")
                     + '<track producer="old%03d" in="%d" out="%d"/><track producer="new%03d" in="%d" out="%d"/>' % (k, t, t + n - 1, k, f, f + n - 1)
                     + '<transition in="0" out="%d">' % (n - 1) + prop("a_track", 0) + prop("b_track", 1) + prop("factory", "loader") + prop("mlt_service", "luma") + prop("alpha_over", 1) + "</transition>"
                     + '<transition in="0" out="%d">' % (n - 1) + prop("a_track", 0) + prop("b_track", 1) + prop("start", -1) + prop("accepts_blanks", 1) + prop("mlt_service", "mix") + "</transition></tractor>")
            row.append('<entry producer="dissolve%03d" in="0" out="%d"/>' % (k, n - 1)); marks.append((p["rec"], n, "Dissolve", "#4a90d9"))
        if p["n"] > n:
            producer("clip%03d" % k, p, f + n, p["n"] - n, said, closing=min(fade, p["n"] - n) if k == last and fade > 1 else 0)
            row.append('<entry producer="clip%03d" in="%d" out="%d"/>' % (k, f + n, f + p["n"] - 1))
        if p["kind"] != "take" and (not k or parts[k - 1]["kind"] != p["kind"]): marks.append((p["rec"], 1, {"cam2": "Camera 2", "pick": "Pickup"}[p["kind"]], {"cam2": "#3cb371", "pick": "#e69138"}[p["kind"]]))
    tracks = [("video", "V1", "video", "normal")]
    vig = vignette_file(edit, S)
    if S.get("vignette") and not a.raw and os.path.exists(vig):
        mine = os.path.join(out, name + "_dark_edges.png"); shutil.copy2(vig, mine); tracks.append(("edges", "Dark edges", "video", "multiply"))
        X.append('<producer id="edges_picture" %s>' % whole + prop("length", total) + prop("eof", "pause") + prop("resource", beside(mine)) + prop("mlt_service", "qimage") + prop("ttl", 1) + prop("shotcut:caption", "Dark edges") + "</producer>")
    X.append('<producer id="black" %s>' % whole + prop("length", total) + prop("eof", "pause") + prop("resource", 0) + prop("mlt_service", "color") + prop("mlt_image_format", "rgba") + prop("set.test_audio", 0) + "</producer>")
    X.append('<playlist id="main_bin">' + prop("xml_retain", 1) + "</playlist>")
    X.append('<playlist id="background"><entry producer="black" %s/></playlist>' % whole)
    X.append('<playlist id="video">' + prop("shotcut:video", 1) + prop("shotcut:name", "V1") + "".join(row) + "</playlist>")
    if len(tracks) > 1: X.append('<playlist id="edges">' + prop("shotcut:video", 1) + prop("shotcut:name", "Dark edges") + '<entry producer="edges_picture" %s/></playlist>' % whole)
    for key, said, path, *_ in SOUNDS:
        X.append('<producer id="sound_%s" %s>' % (key, whole) + prop("length", total) + prop("eof", "pause") + prop("resource", beside(path)) + prop("mlt_service", "avformat") + prop("video_index", -1) + prop("seekable", 1) + prop("shotcut:caption", said) + "</producer>")
        X.append('<playlist id="%s">' % key + prop("shotcut:audio", 1) + prop("shotcut:name", said[0].upper() + said[1:]) + '<entry producer="sound_%s" %s/></playlist>' % (key, whole))
        tracks.append((key, said, "audio", None))
    X.append('<tractor id="timeline" title="Shotcut" %s>' % whole + prop("shotcut", 1) + prop("shotcut:projectAudioChannels", 2) + prop("shotcut:projectFolder", 0))
    if marks: X.append('<properties name="shotcut:markers">' + "".join('<properties name="%d">' % i + prop("text", t) + prop("start", clock(r)) + prop("end", clock(r + n - 1)) + prop("color", c) + "</properties>" for i, (r, n, t, c) in enumerate(marks)) + "</properties>")
    X.append('<track producer="background"/>' + "".join('<track producer="%s"%s/>' % (t[0], "" if t[2] == "video" else ' hide="video"' if t[0] == "mastered" else ' hide="both"') for t in tracks))
    for i, (_, _, kind, blend) in enumerate(tracks):
        X.append("<transition>" + prop("a_track", 0) + prop("b_track", i + 1) + prop("mlt_service", "mix") + prop("always_active", 1) + prop("sum", 1) + "</transition>")
        if kind == "video": X.append("<transition>" + prop("a_track", 0) + prop("b_track", i + 1) + prop("mlt_service", "frei0r.cairoblend") + prop("version", "0.1") + prop("threads", 0) + prop("always_active", 1) + prop("1", blend) + "</transition>")
    X.append("</tractor>")
    return save(".mlt", '<?xml version="1.0" encoding="utf-8"?>\n<mlt LC_NUMERIC="C" version="7.0.0" title="Shotcut" producer="timeline">\n<profile description="automatic" width="%d" height="%d" progressive="1" sample_aspect_num="1" sample_aspect_den="1" '
                'display_aspect_num="%d" display_aspect_den="%d" frame_rate_num="%d" frame_rate_den="%d" colorspace="709"/>\n%s\n</mlt>\n' % (OW, OH, OW, OH, RATE.numerator, RATE.denominator, "\n".join(X)))


# ---- what each program drops, said
def say_what_is_lost():
    if a.program in ("resolve", "premiere", "other") and RATE.denominator not in (1, 1001):
        note("This video runs at %.3f frames a second, and this kind of file can only say %d. Picture and sound will drift apart there. Use Shotcut or Final Cut Pro." % (float(RATE), fps))
    who, soft = PROGRAMS[a.program], sum(1 for p in parts if p.get("soft"))
    framed = any(abs(p["scale"] * p["W"] - OW) > 1 or abs(p["scale"] * p["H"] - OH) > 1 for p in parts)
    if soft and a.program not in ("shotcut", "other") and soft > sum(1 for n in RUN if n):
        note("%d dissolve(s) could not be handed over and are plain cuts." % (soft - sum(1 for n in RUN if n)))
    if a.program in ("kdenlive", "other") and framed: note("%s does not get the framing: closer shots come in at their full size. Set size and position there." % who)
    if a.program != "shotcut":
        kinds = [w for k, w in (("take", "the main camera"), ("cam2", "camera 2"), ("pick", "the pickups")) if any(p["kind"] == k and p.get("color") for p in parts)]
        if kinds: note("The color change made on %s is not handed over. Match the colors again there." % ((", ".join(kinds[:-1]) + " and " if kinds[1:] else "") + kinds[-1]))
        if S.get("vignette") and not a.raw: note("The darker edges of the picture are not handed over.")
    if a.raw and any(p.get("graded") for p in parts): note("The clips are as the camera recorded them, without the look.")
    if fade and a.program in ("kdenlive", "other"): note("The fade to black at the end is not handed over.")
    if cues: note("The captions are in %s.srt beside this file. Import them as subtitles." % name)
    own = [p for p in parts if exact_rate(p.get("src_fps") or RATE) != RATE]
    if own: note("Some clips run at another frame rate than this video. Their shots can start one frame early or late there.")
    if a.program == "resolve":
        if framed: note('In Resolve, set Project Settings, Image Scaling, "Mismatched resolution files" to "Center crop with no resizing" before you import. Else closer shots have the wrong size.')
        note("In Resolve, open this file in a new project, so that the project takes the frame rate of the video.")
    if a.program == "premiere" and framed: note("If shots have the wrong size in Premiere, set Preferences, Media, Default Media Scaling to None and import again.")
    if a.program == "finalcut":
        note("This file has not been tried in Final Cut Pro itself. Check it before you count on it.")
        if not a.copy_clips: note("Final Cut Pro runs on a Mac. To take this edit to one, make the files again with copies of the clips.")
    if a.program == "kdenlive" and (OW, OH) != (parts[0]["W"], parts[0]["H"]): note("Kdenlive takes the picture size from the first clip. Set the project to %d x %d there." % (OW, OH))
    if a.program == "shotcut" and "%" in out: note("The name of this folder's path has a % sign in it, and Shotcut may not open a file there. If so, copy the folder to a place without one.")
    if a.program == "shotcut": note("The darker edges of the picture are a track of their own. Hide it to do without them.") if S.get("vignette") and not a.raw else None
    if a.program == "other":
        note("This file holds no sound. Put %s_voice_mastered.wav under the picture, from the very start." % name) if "mastered" in voice else None
        if any(code_of(shown(p), p.get("src_fps") or RATE)[1] for p in parts): note("Some clips count time in drop-frame. This list counts every frame, so check where those shots start.")
    note("Check the first few shots after you open it. Programs read these files in slightly different ways.") if a.program in ("resolve", "premiere", "other") else None


HOW = {"resolve": "File > Import > Timeline, then pick the .xml.", "premiere": "File > Import, then pick the .xml.", "finalcut": "File > Import > XML, then pick the .fcpxml.",
       "kdenlive": "File > OpenTimelineIO Import, then pick the .otio.", "shotcut": "File > Open File, then pick the .mlt.",
       "other": "Import the .edl as a timeline or an edit decision list. The .blend opens in Blender."}
if a.program in ("resolve", "premiere"): made = fcp7()
elif a.program == "finalcut": made = fcpx()
elif a.program == "kdenlive": made = otio(True)
elif a.program == "shotcut": made = shotcut()
elif a.program == "other":
    made = edl(); blend = os.path.join(edit, name + ".blend")
    if os.path.exists(blend):
        shutil.copy2(blend, os.path.join(out, name + ".blend"))
        note("The Blender project beside it has the whole edit. It reads the recordings and this video's folder where they are now, so use it on this computer.")
    else: note("The Blender project of this video is missing, so only the list of cuts was made.")
else: made = [fcp7(), otio(False), edl()][0]
if a.program: say_what_is_lost()
steps = ["  %s: %s" % (PROGRAMS[k], HOW[k]) for k in ([a.program] if a.program else ("resolve", "premiere", "other"))]
readme = ["HAND-OFF of %s (%d shots, %d:%04.1f, %g frames a second, %dx%d)" % (name, len(parts), total / float(RATE) // 60, total / float(RATE) % 60, float(RATE), OW, OH), "", "How to open it"] + steps + [""]
if notes: readme += ["Good to know"] + ["  - " + n for n in notes] + [""]
readme += ["The clips are %s." % ("in the clips folder. Move the whole folder together, never one file alone" if a.copy_clips else "not copied. Leave them where they are"),
           "The sound:"] + ["  %s: %s" % (os.path.basename(s[2]), {"mastered": "the finished voice, already under the whole video", "raw": "the same cut before any processing"}[s[0]]) for s in SOUNDS]
if "mastered" in voice: readme += ["  To use a voice you worked on elsewhere, keep it exactly as long as the finished one and give it back in the Studio."]
if cues: readme += ["The captions: %s.srt, in the time of the video." % name]
with open(os.path.join(out, "READ ME.txt"), "w", encoding="utf-8") as f: f.write("\n".join(readme) + "\n")
print("EXPORT %d shots, %.1f s -> %s" % (len(parts), total / float(RATE), out))
for n in notes: print("EXPORT note " + n)
if a.program: print("EXPORT file " + made)
