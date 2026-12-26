"""The edit rendered by ffmpeg instead of Blender: the same pieces, framing, vignette, ending, captions and voice.

  python ffmpeg_render.py <edit folder> [--shape 16x9] [--cpu] [--raw] [--out <file.mp4>] [--compare]

It reads what the edit already decided (<edit>\\_build\\<name>_segs.json, written by edit_take.py: every piece of
picture with its file, frames, enlargement and centre; the finished voice) and only renders. Nothing is planned or
measured here, so the two engines cannot disagree about the cut.

  --raw      cut the camera files as recorded instead of the graded ones (no look; ffmpeg has no depth blur)
  --compare  after rendering, measure this video against the Blender one beside it (length, frames, picture
             likeness per frame) and say where they differ

A piece's own colour (docs/EDIT_DESCRIPTION.md: a gain and a gamma), dissolves, a clip at another frame rate, the
vignette, the closing fade and captions drawn into the picture are all made here, on the same frames as Blender's.
Not done by this engine yet: the look itself (it uses the graded files Blender made, or none with --raw). An edit
built before Dec 8 does not say where its dissolves are (a shot carried through a cut): those are plain cuts here,
and the run says how many; build the edit again to get them.
ffmpeg is found in TAKEEDITOR_FFMPEG, in ..\\TakeEditor_tools\\ffmpeg\\*\\bin, or on the path.
"""
import argparse, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument("edit"); ap.add_argument("--shape", default="16x9"); ap.add_argument("--take"); ap.add_argument("--raw", action="store_true")
ap.add_argument("--out"); ap.add_argument("--compare", action="store_true"); ap.add_argument("--crf", type=int, default=18)
ap.add_argument("--gpu", action="store_true", help="(the default now) encode on an NVIDIA card (NVENC) when there is one")
ap.add_argument("--cpu", action="store_true", help="encode on the processor (libx264) even when an NVIDIA card is there")
a = ap.parse_args()
edit = os.path.abspath(a.edit)


from render_common import find_ffmpeg, pick_edit, drawn_cues, no_captions_text, write_ass, compare, from_frame, vignette_file
from true_timing import exact_rate, plain, text

FF, FP = find_ffmpeg("ffmpeg"), find_ffmpeg("ffprobe")
if not FF: sys.exit("FFMPEG ffmpeg was not found. It should be in the TakeEditor_tools\\ffmpeg folder beside the TakeEditor folder (%s).\n"
                    "FFMPEG Or set TAKEEDITOR_FFMPEG to the full path of ffmpeg.exe." % os.path.abspath(os.path.join(HERE, "..", "TakeEditor_tools", "ffmpeg")))
name, S = pick_edit(edit, a.shape, a.take, "FFMPEG"); RATE = exact_rate("%d/%d" % tuple(S["rate"])); fps, FR, GOP = plain(RATE), text(RATE), int(round(RATE)); OW, OH = S["frame"]; parts = S["parts"]
total = sum(p["n"] for p in parts)
out = os.path.abspath(a.out or os.path.join(edit, name + "_ffmpeg.mp4"))
work = os.path.join(edit, "_build", "ffmpeg_" + name); os.makedirs(work, exist_ok=True)
t_start = time.time()
# The card is the default (Dec 6: about four times faster here, same picture). No NVIDIA card, or a driver that refuses: the processor.
a.gpu = not a.cpu and subprocess.run([FF, "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:r=30", "-frames:v", "3", "-c:v", "h264_nvenc", "-f", "null", "-"],
                                     capture_output=True).returncode == 0
print("FFMPEG Making the video on %s" % ("the graphics card" if a.gpu else "the processor" + (" (you asked for it with --cpu)" if a.cpu else " (slower): no NVIDIA graphics card answered")), flush=True)
ENC = {"mid": (["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "constqp", "-qp", "12"], ["-c:v", "libx264", "-preset", "veryfast", "-crf", "10"]),
       "out": (["-c:v", "h264_nvenc", "-preset", "p6", "-rc", "vbr", "-cq", str(a.crf + 6), "-b:v", "0"], ["-c:v", "libx264", "-preset", "medium", "-crf", str(a.crf)])}
BT709 = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]        # said in the file, as Blender does
NVENC = os.environ.get("TAKEEDITOR_TEST_NVENC", "h264_nvenc")       # tests only: a wrong name here makes the card "refuse" partway


def run(cmd, what, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
    if r.returncode: sys.exit("FFMPEG %s failed: %s" % (what, (r.stderr or "").strip()[-600:]))
    return r


def encode(head, which, tail, what, cwd=None):
    """One encode. On the card first; if the card refuses (driver, memory, too many sessions), this piece and
    everything after it is done on the processor instead of stopping the whole render."""
    if a.gpu:
        r = subprocess.run(head + [NVENC if x == "h264_nvenc" else x for x in ENC[which][0]] + tail, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
        if not r.returncode: return
        a.gpu = False
        print("FFMPEG the graphics card stopped encoding at %s (%s). Carrying on with the processor: slower, same picture."
              % (what, ((r.stderr or "").strip().splitlines() or ["no reason given"])[-1][:160]), flush=True)
    run(head + ENC[which][1] + tail, what, cwd)


# ---- each piece: its frames, its window of the source, at the output size
print("FFMPEG %d pieces, %d frames (%.1f s) at %g fps, %dx%d, %s" % (len(parts), total, total / fps, fps, OW, OH, "as recorded" if a.raw else "graded files"), flush=True)
lst, n_soft = [], 0
shown = lambda p: p["src"] if a.raw or not p.get("graded") or not os.path.exists(p["graded"]) else p["graded"]
even = lambda v: int(v) // 2 * 2


def framed(p):
    """the filters that put a piece's window of its source on the whole frame, in RGB.
    Enlarged first and cut to whole pixels after, so the window sits where Blender puts it, not up to a source pixel beside it."""
    s, W, H = p["scale"], p["W"], p["H"]; x, y = p["cx"] - OW / s / 2, p["cy"] - OH / s / 2
    vf = []
    if W * s >= OW - 1 and H * s >= OH - 1:
        x0, y0 = max(0, even(x) - 4), max(0, even(y) - 4); w = min(W - x0, even(OW / s) + 12); h = min(H - y0, even(OH / s) + 12)
        sw, sh = max(OW, round(w * s)), max(OH, round(h * s))
        if (w, h) != (W, H): vf.append("crop=%d:%d:%d:%d:exact=1" % (w, h, x0, y0))
        cut = "crop=%d:%d:%d:%d:exact=1" % (OW, OH, min(sw - OW, max(0, round((x - x0) * s))), min(sh - OH, max(0, round((y - y0) * s))))
    else:                                                                        # smaller than the frame: black around it
        sw, sh = min(OW, round(W * s)), min(OH, round(H * s)); cut = "pad=%d:%d:%d:%d" % (OW, OH, min(OW - sw, max(0, round(-x * s))), min(OH - sh, max(0, round(-y * s))))
    vf += ["scale=%d:%d:flags=bicubic" % (sw, sh), "format=gbrp", cut]
    c = p.get("color")
    if c: vf.append("lutrgb=" + ":".join("%s='clip(255*pow(val/255*%.5f,%.5f),0,255)'" % (ch, g, 1 / c["gamma"]) for ch, g in zip("rgb", c["gain"])))
    return ",".join(vf)


def seen(path): st = os.stat(path); return [path, st.st_size, st.st_mtime_ns]


YUV = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
for k, p in enumerate(parts):
    seg = os.path.join(work, "p%03d.mkv" % k); lst.append(seg)
    # A shot carried through a cut: the picture before runs on for a few frames underneath and this one fades in over it.
    sf = dict(p["soft"], color=parts[k - 1].get("color")) if p.get("soft") else None
    # everything that changes this piece, the old picture under a dissolve too: until Dec 25 a new framing of the shot before was not seen
    stamp = json.dumps([5, seen(shown(p)), {q: p.get(q) for q in ("in", "n", "src_fps", "scale", "cx", "cy", "W", "H", "color")}, sf, seen(shown(sf)) if sf else None, OW, OH, FR, bool(a.gpu), ENC["mid"]], sort_keys=True)
    sp = seg + ".txt"
    if os.path.exists(seg) and os.path.exists(sp) and open(sp, encoding="utf-8").read() == stamp: n_soft += bool(sf); continue
    if os.path.exists(sp): os.remove(sp)                                         # a run stopped halfway leaves no stamp on half a piece
    head, clock = from_frame(shown(p), p["in"], p["n"], p["src_fps"], RATE)
    cmd, graph = [FF, "-y", "-nostdin", "-v", "error"] + head, "[0:v]%s,%s" % (clock, framed(p))
    if sf:
        head, clock = from_frame(shown(sf), sf["in"], sf["n"], sf["src_fps"], RATE); n = int(sf["n"])
        # the new picture comes in on an easy curve, as Blender's key frames do: frame i of n shows t*t*(3-2t) of it, t = i/n. By the clock,
        # not by ffmpeg's own count: some versions count from 0 and some from 1.
        t = "(round(T*%.6f)/%d)" % (RATE, n); f = "(%s*%s*(3-2*%s))" % (t, t, t)
        cmd += head
        graph += "[new];[1:v]%s,%s[old];[new][old]blend=all_expr='A*%s+B*(1-%s)':enable='lt(t,%.6f)':eof_action=repeat" % (clock, framed(sf), f, f, (n - 0.5) / RATE)
        n_soft += 1
    encode(cmd + ["-an", "-filter_complex", graph + "," + YUV + "[v]", "-map", "[v]", "-frames:v", str(p["n"])], "mid", ["-g", str(GOP)] + BT709 + [seg], "piece %d" % (k + 1))
    open(sp, "w", encoding="utf-8").write(stamp)
    if (k + 1) % 10 == 0: print("FFMPEG   %d of %d pieces" % (k + 1, len(parts)), flush=True)
listfile = os.path.join(work, "list.txt")
open(listfile, "w", encoding="utf-8").write("".join("file '%s'\n" % s.replace("\\", "/").replace("'", "'\\''") for s in lst))

# ---- one pass over the joined pieces: vignette, captions on the tall picture, the ending, the voice
vig = vignette_file(edit, S)
voice = (S.get("sound") or {}).get("voice_final") or S["voice"]
ins = [FF, "-y", "-nostdin", "-v", "error", "-f", "concat", "-safe", "0", "-i", listfile, "-i", voice]
# The pieces' own file keeps times to a millisecond. Joined, that adds up: 250 short pieces lost 3 frames. So the frames are counted anew.
chain, last = ["[0:v]setpts=N/(%s)/TB[j]" % FR], "j"
if S.get("vignette") and not a.raw:
    if not os.path.exists(vig): sys.exit("FFMPEG the darkened corners' picture is missing (%s). Make the video again, then run this." % vig)
    ins += ["-loop", "1", "-framerate", FR, "-i", vig]
    chain.append("[j]format=gbrp[v0];[2:v]format=gbrp[vg];[v0][vg]blend=all_mode=multiply:shortest=1,%s[v1]" % YUV); last = "v1"
cues = drawn_cues(S)
if cues:                          # captions that belong in the picture (the tall video's)
    most = write_ass(cues, OW, OH, fps, os.path.join(work, "captions.ass"))        # the same look as edit_take.py's
    if most > 3: print("FFMPEG note: the longest caption is %d lines" % most, flush=True)
    esc = lambda p_: p_.replace("\\", "/").replace(":", "\\:").replace("'", "'\\\\\\''")
    chain.append("[%s]subtitles=captions.ass:fontsdir='%s'[v2]" % (last, esc(os.path.join(HERE, "fonts")))); last = "v2"
    print("FFMPEG %d captions drawn into the picture" % len(cues), flush=True)
elif OH > OW: print(no_captions_text("FFMPEG", edit, name, a.shape, None), flush=True)
fade = S.get("fade_out") or 0
if fade > 1:                      # the last frame is black; on Blender's easy curve again
    t = "((round(T*%.6f)-%d)/%d)" % (RATE, total - fade, fade - 1)
    chain.append("[%s]format=gbrp,geq=r='r(X,Y)*F':g='g(X,Y)*F':b='b(X,Y)*F':enable='gte(t,%.6f)',%s[v3]".replace("F", "(1-%s*%s*(3-2*%s))" % (t, t, t)) % (last, (total - fade - 0.5) / RATE, YUV)); last = "v3"
chain.append("[%s]format=yuv420p[vo]" % last)
# The voice file can be a few hundredths of a second shorter than the picture. Stopping at the shorter one lost the
# last frame (Dec 7): the sound is filled out with silence and the picture's frame count decides the length.
chain.append("[1:a]apad[ao]")
encode(ins + ["-filter_complex", ";".join(chain), "-map", "[vo]", "-map", "[ao]", "-frames:v", str(total), "-r", FR, "-t", "%.6f" % (total / fps)], "out",
       ["-g", str(GOP)] + BT709 + ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000", "-movflags", "+faststart", out], "the final pass", cwd=work)
if FP:      # said, not assumed: the video holds every frame of the cut
    r_ = subprocess.run([FP, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", out], capture_output=True, text=True)
    got = int(r_.stdout.strip().split(",")[0]) if r_.stdout.strip().split(",")[0].isdigit() else total
    if got != total: print("FFMPEG WARNING: the video has %d frames, the cut has %d" % (got, total), flush=True)
soft = sum(1 for ln in open(os.path.join(edit, "_build", name[:-len(a.shape) - 1] + "_log.txt"), encoding="utf-8", errors="replace") if "EDIT soft cut" in ln) \
    if os.path.exists(os.path.join(edit, "_build", name[:-len(a.shape) - 1] + "_log.txt")) else 0
print("FFMPEG wrote %s (%d MB) in %.0f s%s" % (out, os.path.getsize(out) // 1048576, time.time() - t_start,
      ". Note: Blender dissolves where a shot is carried through a cut; this edit was built before the editor wrote down where, so those are plain cuts here (build it again to get them)"
      if soft and "soft" not in S else ""), flush=True)

# ---- against Blender's render of the same edit
if a.compare:
    ref = os.path.join(edit, name + ".mp4")
    if not os.path.exists(ref) or not FP: sys.exit("FFMPEG nothing to compare with (%s, or ffprobe, is missing)" % ref)
    compare(FF, FP, ref, out, work, fps, "ffmpeg")
