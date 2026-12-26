"""B-roll, the last step: put the pictures you approved into the video.

    python broll_apply.py <edit folder> --video <video name> [--corner right|left] [--no-render]

Reads <edit>\\broll\\approved.json (docs/PICTURES_AND_MUSIC.md), downloads only those pictures, then makes
<video>_broll.mp4 beside the finished video, which is never changed. Three layouts: `circle` (the picture fills the
frame, the speaker carries on in a circle), `full` (the picture alone), `corner` (the talk stays, the picture sits in a
small frame away from the face). A slow move in or out, or none, around the point you chose.

Only the stretches with a picture are made again, by Blender, with the settings the video itself was made with; the
rest of the picture and all of the sound are copied as they lie in the file (needs FFmpeg, and a video this editor
made; otherwise the whole video is written again and the check says what that means). In the tall video the captions
are part of the picture, so they are drawn again over it.
Also written: <video>_broll_CREDITS.txt, DESCRIPTION_CREDITS.txt, <video>_broll_check.json, <video>_broll.srt, and
<video>_broll_check.jpg (one frame from the middle of every picture, to look at before publishing).
--no-render stops after that sheet and the Blender project, then named <video>_broll_try_check.jpg and
<video>_broll_try.blend: the video that is there stays as it is. Pictures only: a film is not laid in.
"""
import argparse, glob, json, os, re, shutil, subprocess, sys, time
import extras_common as X
from broll_find import Passing, fetch_picture
from render_common import HERE, find_ffmpeg, font_widths, tall_cues
from true_timing import exact_rate, text as rate_text

ZOOM, ZOOM_A_SECOND = 0.07, 0.009         # the slow move: never more than this in all, and in a second
OVER = 1.25                               # pictures are prepared this much larger than they are shown, so the move stays sharp
LEAST = 1.0                               # seconds
LAYOUTS, MOTIONS = ("circle", "full", "corner"), ("in", "out", "still")
BIG_FILE, BIG_JPEG, BIG_OTHER = 60e6, 300e6, 100e6           # bytes, pixels, pixels


class Refused(Exception): """why one picture is left out, as the end of a sentence"""


def say(text): print("BROLL " + text, flush=True)
def stop(text): sys.exit("BROLL " + text)


def blender_exe():
    b = os.environ.get("TELEPROMPTER_BLENDER")
    if b and os.path.exists(b): return b
    for p in glob.glob(os.path.join(os.path.dirname(HERE), "Blender", "blender-*", "blender.exe")) + [shutil.which("blender") or ""]:
        if p and os.path.exists(p): return p
    sys.exit("BROLL Blender was not found. Set TELEPROMPTER_BLENDER to blender.exe (see INSTALL.md).")


# ---- the choices
def choices(approved, seconds):
    """(the approved moments that can be used, in order; [(title, why)] for the others)"""
    good, bad, end = [], [], 0.0
    rows = [p for p in approved.get("approved") or [] if isinstance(p, dict) and isinstance(p.get("candidate"), dict)]
    for p in sorted(rows, key=lambda p: X.number(p.get("t0"), 0.0)):
        t0, t1 = X.number(p.get("t0")), X.number(p.get("t1")); title = title_of(p)
        if t0 is None or t1 is None: bad.append((title, "its times are missing")); continue
        t0, t1 = max(0.0, t0), min(t1, seconds)
        if t1 <= t0: bad.append((title, "its moment is after the end of this video")); continue
        if t1 - t0 < LEAST - 0.051: bad.append((title, "a picture needs at least 1 second")); continue
        if t0 < end - 0.051: bad.append((title, "it overlaps the picture before it")); continue
        if p["candidate"].get("video"): bad.append((title, "it is a film, and only pictures can be laid in")); continue
        f = p.get("focus"); f = [min(1.0, max(0.0, X.number(v, 0.5))) for v in f] if isinstance(f, list) and len(f) == 2 else [0.5, 0.5]
        good.append(dict(p, t0=max(t0, end), t1=t1, focus=f, layout=p.get("layout") if p.get("layout") in LAYOUTS else "circle",
                         motion=p.get("motion") if p.get("motion") in MOTIONS else "in"))
        end = t1
    return good, bad


def title_of(p): return " ".join(str(p["candidate"].get("title") or "Untitled").split())[:70]


# ---- one picture: from the library, or your own
def picture_file(p, bdir):
    c = p["candidate"]
    if c.get("source") == "own":
        root = os.path.realpath(bdir); path = os.path.realpath(os.path.join(root, str(c.get("local") or "")))
        if not path.startswith(root + os.sep) or not os.path.isfile(path): raise Refused("your own file is gone from the edit's folder")
        return path
    cid = re.sub(r"[^A-Za-z0-9_]", "", str(c.get("id") or ""))[:80]
    if not cid: raise Refused("it was not chosen from a search")
    path = os.path.join(bdir, "media", cid + ".bin")
    page = path[:-4] + ".json"                            # what its page said when it was downloaded: true for that file, whatever the page says later
    if os.path.isfile(path) and os.path.getsize(path):
        now = X.read_json(page)
        # the page read last is the one that counts: a label corrected since then changes the credit
        if isinstance(now, dict) and now.get("id") == c.get("id") and now.get("licence") == c.get("licence") and str(now.get("checked")) >= str(c.get("checked") or ""):
            p["candidate"] = now; return path
    say('downloading "%s" from %s' % (title_of(p), X.LIBRARY.get(c.get("source"), c.get("source"))))
    tmp = path + ".part"
    try: got, why, now = fetch_picture(c, tmp)
    except OSError as e: X.drop(tmp); raise Refused("it could not be saved (%s)" % (e.strerror or type(e).__name__))
    if not got: X.drop(tmp); raise Refused(why)
    p["candidate"] = now                                 # the licence, the maker and the date as its page gives them today: they go into the credits
    os.replace(tmp, path); X.write_json(page, now)
    return path


def open_usable(path, want, c):
    """open_picture, and a download that cannot be opened is not kept: the next try fetches it again"""
    try: return open_picture(path, want)
    except Refused:
        if c.get("source") != "own": X.drop(path, path[:-4] + ".json")
        raise


def open_picture(path, want):
    """the picture upright, in sRGB, without transparency, about `want` pixels on its longer side or more"""
    import io, warnings
    from PIL import Image, ImageCms, ImageOps
    if os.path.getsize(path) > BIG_FILE: raise Refused("the file is larger than 60 MB")
    Image.MAX_IMAGE_PIXELS = None                        # the limits here are our own, said in words
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            im = Image.open(path)
            if min(im.size) < 16: raise Refused("it is only %d x %d pixels" % im.size)
            if im.width * im.height > (BIG_JPEG if im.format == "JPEG" else BIG_OTHER): raise Refused("it is too large to open on this PC (%d x %d pixels)" % im.size)
            icc = im.info.get("icc_profile")
            k = want / max(im.size)
            if im.format == "JPEG" and k < 1: im.draft(None, (int(im.width * k) + 1, int(im.height * k) + 1))      # read a very large photograph at a smaller size
            im.load(); im = ImageOps.exif_transpose(im)
            if im.mode.startswith(("I", "F")):            # 16 bits a pixel (scans, maps): PIL's own way cuts everything above 255 off
                import numpy as np
                a = np.asarray(im, dtype=np.float32); lo, hi = float(a.min()), float(a.max())
                im = Image.fromarray((a / 256 if hi > 255 and lo >= 0 and hi <= 65535 else (a - lo) * 255 / max(1e-9, hi - lo) if hi > 255 or lo < 0 or hi <= 1 else a).clip(0, 255).astype("uint8"))
            alpha = im.convert("RGBA").getchannel("A") if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info else None
            if im.mode not in ("RGB", "CMYK", "L"): im = im.convert("RGBA").convert("RGB") if alpha else im.convert("RGB")
            if icc:
                try:
                    im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"), renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                                                   outputMode="RGB", flags=ImageCms.Flags.BLACKPOINTCOMPENSATION)
                except (ImageCms.PyCMSError, OSError, ValueError, TypeError): pass         # a damaged profile: the plain numbers
            im = im.convert("RGB")
            if alpha and alpha.getextrema()[0] < 250:
                import numpy as np
                a = np.asarray(alpha, dtype=np.float32); y = np.asarray(im.convert("L"), dtype=np.float32)
                light = float((a * y).sum() / max(1.0, a.sum())) > 170         # white lines on nothing want a dark ground, all else a white one
                ground = Image.new("RGB", im.size, (24, 26, 30) if light else (255, 255, 255)); ground.paste(im, mask=alpha); im = ground
    except Refused: raise
    except MemoryError: raise Refused("it is too large to open on this PC")
    except Exception: raise Refused("the file is damaged, or is not a picture this PC can open")
    return im


# ---- where everything goes. All in pixels of the frame, y down
def caption_room(d, name, edit):
    """(cues drawn in the picture or [], the frame's captions as (left, top, right) with bottom at the frame's edge).
    Tall: the captions in the picture. Wide: the caption file as an export burns it in or a player shows it."""
    W, H = d["size"]; cues = d["cues"]
    if cues is None and H > W:                            # an edit from before the captions were kept: the words of the wide video's file
        cues = [(t0, t1, wrap(text, W)) for t0, t1, text in tall_cues(edit, name, d["shape"])[0]] or None
    if not cues: return ([] if cues is not None else None), None
    adv = font_widths(os.path.join(HERE, "fonts", "Geist-Bold.ttf")); most = max(len(c[2]) for c in cues)
    wide = max(sum(adv(ch) for ch in line) for c in cues for line in c[2])
    if H > W:
        fs, pad = int(round(W * 0.045)), int(round(W * 0.012)); top = H - (round(H * 0.162) - pad) - (most * fs * 1.3 + 2 * pad)
        w = min(wide * fs + 2 * pad, W)
    else:
        fs = H * 16 / 288.0; top = H - H * 10 / 288.0 - most * fs * 1.25; w = min(wide * fs, W * 0.95)     # FFmpeg's own caption style
    return cues, ((W - w) / 2, top, (W + w) / 2)


def wrap(text, W, limit=40):
    out = [""]
    for w in text.split():
        if out[-1] and len(out[-1]) + 1 + len(w) > limit: out.append("")
        out[-1] = (out[-1] + " " + w).strip()
    return out


def circle_place(size, room, corner):
    """(centre x, centre y, diameter) of the speaker's circle: over the captions, and in the tall video clear of the
    column of buttons an app draws on the right"""
    W, H = size; D = round(0.30 * min(W, H)); mg = round(0.045 * min(W, H)); tall = H > W
    right = W - (round(0.13 * W) if tall else mg)
    cx = right - D // 2 if corner == "right" else mg + D // 2
    bottom = H - (round(0.25 * H) if tall else mg)
    if room and room[0] - mg / 2 < cx + D / 2 and room[2] + mg / 2 > cx - D / 2: bottom = min(bottom, round(room[1] - mg / 2))
    return cx, bottom - D // 2, D


def speaker_window(size, face, circle, room):
    """(scale, x, y): how the finished video is moved so the face fills a little over half the circle. The window is
    kept inside the frame, and above captions that are part of the picture."""
    W, H = size; cx, cy, D = circle; low = room[1] - 4 if room and H > W else H
    if face: fh, fx, fy = face["h"], face["x"] + face["w"] / 2, face["y"] + face["h"] * 0.42
    else: fh, fx, fy = (0.30 if W > H else 0.20) * H, W / 2, (0.40 if W > H else 0.36) * H
    s = max(0.30, min(1.6, 0.56 * D / fh)); s = max(s, D / min(W, low)); half = D / s / 2
    fx, fy = min(max(fx, half), W - half), min(max(fy, half), low - half)
    return s, (cx - W / 2) - (fx - W / 2) * s, (cy - H / 2) - (fy - H / 2) * s


def corner_place(size, aspect, faces, room, corner):
    """(x, y, w, h) of the small picture: as large as fits clear of every face, the captions and the app's buttons;
    None when there is no such place"""
    W, H = size; tall = H > W; mg = round(0.045 * min(W, H))
    x0, x1, y0 = mg, W - (round(0.13 * W) if tall else mg), round(0.10 * H) if tall else mg
    y1 = min(H - mg, round(room[1] - mg / 2)) if room else H - (round(0.25 * H) if tall else mg)
    keep = [(f["x"] - 0.18 * f["w"], f["y"] - 0.14 * f["h"], f["x"] + 1.18 * f["w"], f["y"] + 1.12 * f["h"]) for f in faces]
    bw, bh = (0.62 * W, 0.25 * H) if tall else (0.36 * W, 0.46 * H)
    for k in (1, .92, .84, .76, .68, .6, .52):
        w = min(bw * k, bh * k * aspect); h = w / aspect; w, h = round(w), round(h)
        sides = (x1 - w, x0) if corner == "right" else (x0, x1 - w)
        for x, y in [(sides[0], y0), (sides[0], y1 - h), (sides[1], y0), (sides[1], y1 - h)]:
            if y >= y0 and x >= x0 and all(x + w <= a or x >= c or y + h <= b or y >= d for a, b, c, d in keep): return x, y, w, h
    return None


def move(motion, seconds, focus, centre, size, box, prepared):
    """[(scale, x, y) at the first frame, the same one frame past the last]: a zoom around the focus, which stays where
    it is on the screen, so the edges are never seen. x and y as Blender takes them, but down."""
    z = min(ZOOM, ZOOM_A_SECOND * seconds); ends = {"in": (1, 1 + z), "out": (1 + z, 1)}.get(motion, (1, 1))
    dx, dy = (focus[0] - 0.5) * box[0], (focus[1] - 0.5) * box[1]
    return [(box[0] / prepared * k, centre[0] - size[0] / 2 + dx * (1 - k), centre[1] - size[1] / 2 + dy * (1 - k)) for k in ends]


# ---- drawing
def trim(im, w, h, focus):
    """(the picture at w x h, what does not fit cut off away from the focus; the focus in it)"""
    from PIL import Image
    k = max(w / im.width, h / im.height); bw, bh = min(im.width, w / k), min(im.height, h / k)
    x, y = max(0.0, min(focus[0] * im.width - bw / 2, im.width - bw)), max(0.0, min(focus[1] * im.height - bh / 2, im.height - bh))
    out = im.resize((w, h), Image.LANCZOS, box=(x, y, min(im.width, x + bw), min(im.height, y + bh)))
    return out, [min(1.0, max(0.0, (focus[0] * im.width - x) / bw)), min(1.0, max(0.0, (focus[1] * im.height - y) / bh))]


def fill_frame(im, size, focus, circle, corner, low):
    """(the picture made ready to fill the frame, the focus in it). Nearly the frame's shape: it fills it and loses a
    sliver. Any other shape: whole, on a blurred, darkened copy of itself, beside or above the circle where there is room."""
    from PIL import Image, ImageFilter
    W, H = size; cw, ch = round(W * OVER), round(H * OVER)
    cover, fit = max(W / im.width, H / im.height), min(W / im.width, H / im.height)
    if cover / fit <= 1.12:
        return trim(im, cw, ch, focus)
    small = trim(im, max(2, cw // 8), max(2, ch // 8), (0.5, 0.5))[0].filter(ImageFilter.GaussianBlur(10)).point(lambda v: int(v * 0.45))
    out = small.resize((cw, ch), Image.BICUBIC)
    w, h = im.width * fit, im.height * fit; x, y = (W - w) / 2, (H - h) / 2
    if H > W:                                             # the free part is above the circle, or above the captions
        top = 0.08 * H; y = min(max((top + (circle[1] - circle[2] / 2 if circle else low)) / 2 - h / 2, 0), H - h)
    elif circle:
        gap = 0.03 * H
        if corner == "right" and circle[0] - circle[2] / 2 - gap - w >= 0: x = min(x, circle[0] - circle[2] / 2 - gap - w)
        if corner == "left" and circle[0] + circle[2] / 2 + gap + w <= W: x = max(x, circle[0] + circle[2] / 2 + gap)
    out.paste(im.resize((round(w * OVER), round(h * OVER)), Image.LANCZOS), (round(x * OVER), round(y * OVER)))
    return out, [(x + focus[0] * w) / W, (y + focus[1] * h) / H]


def shape_image(size, box, draw, mode="RGBA", ground=(0, 0, 0, 0), blur=0):
    """a frame with one smooth-edged shape in it: draw(pen, k, x, y) at k times the size, x and y the frame's corner"""
    from PIL import Image, ImageDraw, ImageFilter
    k = 4; x0, y0, x1, y1 = [int(v) for v in box]; big = Image.new(mode, ((x1 - x0) * k, (y1 - y0) * k), ground)
    draw(ImageDraw.Draw(big), k, -x0 * k, -y0 * k)
    if blur: big = big.filter(ImageFilter.GaussianBlur(blur * k))
    out = Image.new(mode, size, ground); out.paste(big.resize((x1 - x0, y1 - y0), Image.LANCZOS), (x0, y0))
    return out


def circle_images(size, circle, folder):
    cx, cy, D = circle; at = (cx - D // 2 - 8, cy - D // 2 - 8, cx + D // 2 + 8, cy + D // 2 + 8); w = max(3, D // 60)
    disc = lambda k, x, y, g=0: [(cx - D / 2 - g) * k + x, (cy - D / 2 - g) * k + y, (cx + D / 2 + g) * k + x, (cy + D / 2 + g) * k + y]
    m, o = os.path.join(folder, "circle_mask.png"), os.path.join(folder, "circle_ring.png")
    shape_image(size, at, lambda p, k, x, y: p.ellipse(disc(k, x, y), fill=(255, 255, 255)), "RGB", (0, 0, 0)).save(m)
    shape_image(size, at, lambda p, k, x, y: p.ellipse(disc(k, x, y, 1), outline=(255, 255, 255, 235), width=(w + 1) * k), ground=(255, 255, 255, 0)).save(o)
    return m, o


def corner_images(size, box, folder, n):
    """the small picture's mask, and its soft shadow with a thin white edge"""
    from PIL import Image, ImageChops
    x, y, w, h = box; r = round(0.013 * min(size)); e = max(3, round(0.0045 * min(size))); s = 22
    at = (max(0, x - 3 * s), max(0, y - 3 * s), min(size[0], x + w + 3 * s), min(size[1], y + h + 3 * s))
    rect = lambda k, dx, dy, g=0: [(x - g) * k + dx, (y - g) * k + dy, (x + w + g) * k + dx - 1, (y + h + g) * k + dy - 1]
    m, o = os.path.join(folder, "corner_mask_%d.png" % n), os.path.join(folder, "corner_edge_%d.png" % n)
    shape_image(size, at, lambda p, k, dx, dy: p.rounded_rectangle(rect(k, dx, dy), r * k, fill=(255, 255, 255)), "RGB", (0, 0, 0)).save(m)
    edge = shape_image(size, at, lambda p, k, dx, dy: p.rounded_rectangle(rect(k, dx, dy, 1), (r + 1) * k, outline=(255, 255, 255, 255), width=(e + 1) * k), ground=(255, 255, 255, 0))
    shadow = shape_image(size, at, lambda p, k, dx, dy: p.rounded_rectangle(rect(k, dx, dy + 6 * k), r * k, fill=(0, 0, 0, 120)), blur=s / 2)
    # the shadow lies on the talk, not on the picture inside the edge
    inside = Image.open(m).convert("L"); shadow.putalpha(ImageChops.multiply(shadow.getchannel("A"), ImageChops.invert(inside)))
    Image.alpha_composite(shadow, edge).save(o)
    return m, o


# ---- looking at the finished video
class Looker:
    """stills of the finished video, and the faces in them. FFmpeg takes them; without it Blender does."""
    def __init__(self, mp4, rate, work, start=0.0):
        self.mp4, self.rate, self.work, self.start, self.got, self.n, self.why = mp4, rate, work, start, {}, 0, None

    def no_face(self): return "The face could not be looked for" if self.why else "No face was found"

    def faces(self, frames):
        """finds the faces in these frames; afterwards self.got[frame] is a box in the video's pixels, or None"""
        todo = sorted(set(frames) - set(self.got))
        if not todo: return self.got
        d = os.path.join(self.work, "look_%d" % self.n); self.n += 1; os.makedirs(d)
        k = stills(self.mp4, self.rate, todo, d, self.start) if find_ffmpeg("ffmpeg") else blender_look(self.mp4, todo, d) and 1.0
        out = os.path.join(d, "faces.json"); tracker = os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py")
        there = sum(n.endswith(".jpg") for n in os.listdir(d))
        if there < len(todo): self.why = "%d of %d frames of the video could not be read" % (len(todo) - there, len(todo))
        r = subprocess.run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, tracker, d, out], capture_output=True, text=True, encoding="utf-8", errors="replace", **X.QUIET)
        rows = X.read_json(out)
        if r.returncode or not isinstance(rows, list): self.why = ((r.stderr or "").strip().splitlines() or ["it gave no reason"])[-1].replace("FACE stopped: ", "")[:160]
        rows = {int(e["f"]): {q: e[q] * k for q in "xywh"} for e in rows or []}
        for f in todo: self.got[f] = rows.get(f)
        shutil.rmtree(d, ignore_errors=True)
        return self.got


def stills(mp4, rate, frames, folder, start=0.0):
    """these frames as <frame>.jpg, at most 960 pixels long; returns how much smaller they are than the video"""
    ff = find_ffmpeg("ffmpeg"); from PIL import Image
    groups = []
    for f in frames:
        if groups and f - groups[-1][-1] < 90: groups[-1].append(f)
        else: groups.append([f])
    for g in groups:
        pick = "+".join("eq(n\\,%d)" % (f - g[0]) for f in g)
        run_ff([ff, "-nostdin", "-v", "error", "-y"] + seek(rate, g[0], start) + ["-i", mp4, "-an", "-vf", "select='%s',scale=960:960:force_original_aspect_ratio=decrease" % pick,
                "-fps_mode", "passthrough", "-frames:v", str(len(g)), "-q:v", "3", "t%05d.jpg"], folder)          # a bare name: a % in the folder's name would be read as a number
        for n, f in enumerate(g, 1):
            t = os.path.join(folder, "t%05d.jpg" % n)
            if os.path.exists(t): os.replace(t, os.path.join(folder, "%06d.jpg" % f))
    first = next((n for n in os.listdir(folder)), None)
    if not first: return 1.0
    size = X.probe(mp4)["size"]
    with Image.open(os.path.join(folder, first)) as im: return max(size) / max(im.size)


def blender_look(mp4, frames, folder):
    """the frames by Blender; returns {"frames", "fps", "size"} of the video"""
    job = {"do": "look", "video": mp4, "frames": list(frames), "folder": folder, "info": os.path.join(folder, "info.json")}
    run_blender(job, folder, os.path.join(os.path.dirname(folder), "blender_log.txt")); info = X.read_json(job["info"])
    X.drop(job["info"], os.path.join(folder, "job.json"))
    if not info or not info["frames"]: stop("the finished video could not be opened: %s" % os.path.basename(mp4))
    return info


def same(a, b, size):          # the same shot: the face is about the same size in about the same place
    if not a or not b: return True
    return 0.88 < a["h"] / b["h"] < 1.14 and abs((a["x"] + a["w"] / 2) - (b["x"] + b["w"] / 2)) < 0.06 * size[0] and abs(a["y"] - b["y"]) < 0.08 * size[1]


def shots(f0, f1, parts, look, fps, size):
    """[(first frame, end frame, [the faces found in it])] for every stretch of one framing between f0 and f1. The
    description says where the shots change; without one the change is looked for by the face."""
    if parts:
        edges, last = [f0], None
        for p in parts:
            frame = tuple(round(X.number(p.get(k), 0.0), 3) for k in ("scale", "cx", "cy")) + (p.get("kind"), p.get("src"))
            if last is not None and frame != last and f0 < p["rec"] < f1: edges.append(p["rec"])
            last = frame
        edges.append(f1); step = max(1, round(fps))
        pts = [sorted({a + (b - a) // 2} | set(range(a, b, step)) | {b - 1}) for a, b in zip(edges, edges[1:])]
        look.faces([f for p in pts for f in p])
    else:
        pts = sorted(set(range(f0, f1, max(1, round(fps * 0.5)))) | {f1 - 1}); look.faces(pts); edges = [f0]
        gaps = [(a, b) for a, b in zip(pts, pts[1:]) if not same(look.got[a], look.got[b], size)]
        look.faces([f for a, b in gaps for f in range(a, b)])
        for a, b in gaps:                               # the frame where it looks like the later one from then on
            edges.append(next((f for f in range(a + 1, b) if look.got[f] and same(look.got[f], look.got[b], size) and not same(look.got[f], look.got[a], size)), b))
        edges.append(f1)
    return [(a, b, [look.got[f] for f in sorted(look.got) if a <= f < b and look.got[f]]) for a, b in zip(edges, edges[1:])]


# ---- running the others
def lead(p):
    """seconds the picture begins after the file does (a player starts the file with whichever comes first)"""
    return p["start"] - min(p["start"], p["sound"]["start"]) if p["sound"] else 0.0


def seek(rate, frame, start, inside=-0.5):
    """FFmpeg's -ss for a frame, counted from the file's own start (the picture may begin a little after the sound)"""
    return ["-ss", "%.6f" % max(0.0, start + float((frame + inside) / rate))]


def run_ff(cmd, folder=None):
    r = subprocess.run(cmd, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace", **X.QUIET)
    return r.returncode == 0


def run_blender(job, folder, log):
    jp = X.write_json(os.path.join(folder, "job.json"), job)
    p = subprocess.Popen([blender_exe(), "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(HERE, "broll_blender.py"), "--", jp],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **X.QUIET)
    last = None
    with open(log, "a", encoding="utf-8") as f:
        for ln in p.stdout:
            f.write(ln)
            if ln.startswith("BROLL"): last = ln.strip()[6:]; print(ln.rstrip(), flush=True)
    if p.wait():
        if last and last.endswith("."): stop(last)       # it said why
        stop("the video was not made. The reason is in %s" % log)


def packets(path):
    """[(shown at, a frame that starts afresh, fingerprint)] of the picture in the file, without decoding it"""
    r = subprocess.run([find_ffmpeg("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_data_hash", "md5", "-show_entries", "packet=pts,dts,flags,data_hash", "-of", "json", path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", **X.QUIET)
    try: return [(p.get("pts"), "K" in p.get("flags", ""), p.get("data_hash"), p.get("dts")) for p in json.loads(r.stdout)["packets"]]
    except (ValueError, KeyError): return []


def stretches(moments, pk, total):
    """the stretches to make again, from a frame that starts afresh to the next one after the picture is gone; None when
    the video cannot be cut and joined there"""
    if not pk or len(pk) != total or not pk[0][1] or any(p[0] is None or p[0] != p[3] for p in pk): return None
    keys = [n for n, p in enumerate(pk) if p[1]] + [total]; out = []
    for m in moments:
        a, b = max(k for k in keys if k <= m["f0"]), min(k for k in keys if k >= m["f1"])
        if out and a <= out[-1]["f1"]: out[-1]["f1"] = max(b, out[-1]["f1"])
        else: out.append({"f0": a, "f1": b})
    return out


def join(mp4, pieces, total, rate, work, out, start=0.0):
    """the finished video with the new stretches in place of its own, nothing encoded again, and its own sound"""
    ff = find_ffmpeg("ffmpeg"); files, at = [], 0
    for n, p in enumerate(pieces + [{"f0": total, "f1": total, "path": None}]):
        if p["f0"] > at:
            c = os.path.join(work, "own_%d.mp4" % n); files.append(c)
            if not run_ff([ff, "-nostdin", "-v", "error", "-y"] + (seek(rate, at, start, 0.25) if at else []) + ["-i", mp4, "-map", "0:v:0", "-c", "copy", "-frames:v", str(p["f0"] - at), "-avoid_negative_ts", "make_zero", c]): return False
        if p["path"]: files.append(p["path"])
        at = p["f1"]
    lst = os.path.join(work, "join.txt")
    with open(lst, "w", encoding="utf-8", newline="\n") as f: f.writelines("file '%s'\n" % os.path.basename(p) for p in files)      # beside the list: no odd letters in it
    return run_ff([ff, "-nostdin", "-v", "error", "-y"] + (["-itsoffset", "%.6f" % start] if start else []) + ["-f", "concat", "-safe", "0", "-auto_convert", "0", "-i", lst, "-i", mp4, "-map", "0:v:0", "-map", "1:a?", "-c", "copy", "-movflags", "+faststart", out])


def clean(mp4, new, pieces, total):
    """copied frames are the same bytes, shown at the same time and decoded the same way: outside the new stretches the
    picture cannot have changed"""
    if len(pieces) == 1 and (pieces[0]["f0"], pieces[0]["f1"]) == (0, total): return True
    old, got = packets(mp4), packets(new); inside = {n for p in pieces for n in range(p["f0"], p["f1"])}
    return len(old) == len(got) == total and X.avcc(new) == X.avcc(mp4) and all(got[p["f0"]][1] for p in pieces) \
        and all(a[0] == b[0] and (n in inside or a[2] == b[2]) for n, (a, b) in enumerate(zip(old, got)))


# ---- the check of what came out
def grey(mp4, rate, frame, size, start=0.0):
    import numpy as np
    r = subprocess.run([find_ffmpeg("ffmpeg"), "-nostdin", "-v", "error", *seek(rate, frame, start), "-i", mp4, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, **X.QUIET)
    return np.frombuffer(r.stdout, np.uint8).reshape(size[1], size[0]) if len(r.stdout) == size[0] * size[1] else None


def letters(img, size, lines):
    """is a caption of these lines there? White letters where they belong, on the dark box they are drawn on"""
    W, H = size; adv = font_widths(os.path.join(HERE, "fonts", "Geist-Bold.ttf")); fs = round(W * 0.045); w = max(sum(adv(c) for c in l) for l in lines) * fs
    y1 = H - round(H * 0.162); a = img[int(y1 - len(lines) * fs * 1.3):y1, int(max(0, (W - w) / 2)):int((W + w) / 2)]
    return 0.04 < float((a > 215).mean()) < 0.6 and float((a < 130).mean()) > 0.3


def check(new, mp4, d, job, before):
    """[(problems)], [(not measured)] of the new file against the finished video, before it is put in place"""
    shape, rate, size = d["shape"], d["rate"], d["size"]; bad, blind = [], []
    warn = lambda text, code="other", level="WARN", **k: bad.append(X.problem(shape, text, code, level, **k))
    ffmpeg = find_ffmpeg("ffmpeg"); now = X.probe(new)
    if not ffmpeg or not now:
        return bad, [{"code": "missing_frames", "why": "the number of frames, the length, the sound, black pictures and the captions were not measured: FFmpeg is not there"}]
    if now["frames"] != job["total"]: warn("The new video has %d frames, the finished one %d." % (now["frames"], job["total"]), "missing_frames", "FAIL", measured=now["frames"])
    if now["rate"] != rate: warn("The new video plays at %s frames a second, the finished one at %s." % (now["rate"], rate), "lip_sync", "FAIL", measured=float(now["rate"]))
    a, b = before and before["sound"], now["sound"]
    if bool(a) != bool(b): warn("The new video has %s sound." % ("no" if a else "unexpected"), "other", "FAIL")
    elif a:
        off = (b["start"] - now["start"]) - (a["start"] - before["start"])
        if abs(off) > 0.001: warn("The sound starts %.0f ms away from where it did." % (off * 1000), "lip_sync", "FAIL", measured=off)
        one, two = X.stream_md5(mp4, "a"), X.stream_md5(new, "a")
        if not one or not two: blind.append({"code": "other", "why": "whether the sound is the finished video's own could not be measured"})
        elif one != two: warn("The sound is not the finished video's own, copied.", "other", "FAIL")
    r = []
    for m in job["moments"]:                               # a night sky may be black: that is the picture, not a fault
        if not m["covers"] or m["dark"]: continue
        f0, f1 = m["f0"], m["f1"]
        got = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", *seek(rate, f0, lead(now)), "-t", "%.6f" % float((f1 - f0) / rate), "-i", new, "-an", "-vf", "scale=320:-2,blackdetect=d=0.03:pix_th=0.06", "-f", "null", "-"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", **X.QUIET)
        if got.returncode: blind.append({"code": "black", "why": "whether the picture at %s is black could not be measured" % X._clock(float(f0 / rate))}); continue
        r += [(float(f0 / rate) + float(x), float(f0 / rate) + float(y)) for x, y in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", got.stderr)]
    end = (job["fade"][0] if job["fade"] else job["total"]) / rate
    for x, y in r:
        if x < float(end) - 0.05: warn("The picture is black from %.2f to %.2f s." % (x, y), "black", "FAIL", t0=round(x, 3), t1=round(y, 3))
    for c in job["captions"]:                              # every caption over a picture is looked at, in the file itself
        if c["f1"] - c["f0"] <= 3: continue
        img = grey(new, rate, (c["f0"] + c["f1"]) // 2, size, lead(now))
        if img is None: blind.append({"code": "caption_fit", "why": "one frame at %.1f s could not be read" % float(c["f0"] / rate)})
        elif not letters(img, size, c["lines"]): warn("The caption at %.1f s cannot be seen over the picture." % float(c["f0"] / rate), "caption_fit", t0=float(c["f0"] / rate), t1=float(c["f1"] / rate))
    return bad, blind


# ---- the whole job
def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"): s.reconfigure(errors="replace")            # a title may hold letters this console has not
    ap = argparse.ArgumentParser()
    ap.add_argument("edit"); ap.add_argument("--video", help="the finished video's name without .mp4 (default: the one the choices were made on)")
    ap.add_argument("--corner", choices=["right", "left"], help="where the circle or the small picture sits (default: as chosen)")
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args(argv)
    edit = os.path.abspath(a.edit); bdir = os.path.join(edit, "broll"); chosen = os.path.join(bdir, "approved.json")
    if not os.path.isdir(edit): stop("there is no folder %s." % edit)
    approved = X.read_json(chosen)
    if not isinstance(approved, dict): stop("nothing has been approved in %s yet. Choose pictures first." % edit)
    if not any(isinstance(p, dict) and p.get("candidate") for p in approved.get("approved") or []): stop("no picture is approved, so the video stays as it is.")
    name = str(a.video or approved.get("video") or "")
    if name.lower().endswith(".mp4"): name = name[:-4]
    if not name or os.path.basename(name) != name or "\\" in name: stop("say which finished video with --video.")
    mp4 = os.path.join(edit, name + ".mp4")
    if not os.path.isfile(mp4): stop("the finished video %s is not there." % mp4)
    new_name, final = name + "_broll", os.path.join(edit, name + "_broll.mp4")
    corner = a.corner or (approved.get("corner") if approved.get("corner") in ("right", "left") else "right")
    was = X.stamp(mp4, chosen)
    blender_exe()                                          # missing: said now, not after the downloads
    work = os.path.join(bdir, "work", name); shutil.rmtree(work, ignore_errors=True); os.makedirs(work); os.makedirs(os.path.join(bdir, "media"), exist_ok=True)
    # the prepared pictures stay, because the Blender project and the layers name them: each try has its own folder, and the
    # one before goes only when the new video is in its place
    frames = os.path.join(bdir, "frames", name, "%d_%d" % (time.time(), os.getpid())); os.makedirs(frames, exist_ok=True)
    log = os.path.join(bdir, "blender_log.txt"); X.drop(log)
    kept = False
    try: make(a, edit, bdir, approved, name, mp4, new_name, final, corner, was, work, frames, log); kept = True
    finally:
        if not kept: shutil.rmtree(frames, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True); X.drop(os.path.join(edit, "_build", new_name + ".making.mp4"))


def make(a, edit, bdir, approved, name, mp4, new_name, final, corner, was, work, frames, log):
    d = X.description(edit, name); warnings, tools = [], find_ffmpeg("ffmpeg") and find_ffmpeg("ffprobe")
    before = X.probe(mp4) if tools else None
    if tools and not before: stop("the finished video cannot be read: %s" % os.path.basename(mp4))
    if not before:
        tmp = os.path.join(work, "info"); os.makedirs(tmp); i = blender_look(mp4, [], tmp)
        before = {"frames": i["frames"], "rate": d["rate"] or exact_rate(i["fps"]), "size": tuple(i["size"]), "sound": None, "start": 0}
    total, rate, size = before["frames"], before["rate"], before["size"]; W, H = size; fps = float(rate)
    if d["total_frames"] and d["total_frames"] != total: d["parts"], d["cues"], d["version"] = [], None, 1        # the video was made again since: its account, captions and closing fade are not this file's
    d["rate"], d["size"] = rate, size
    if tools and shutil.disk_usage(edit).free < 2.5 * os.path.getsize(mp4) + 3e8: stop("there is not enough free space on the disk to make the new video.")

    picks, bad = choices(approved, total / fps)
    cues, room = caption_room(d, name, edit); burned = d["burned"] and H > W
    if cues is None and burned: warnings.append("No list of this video's captions was found, so they are hidden while a picture fills the frame.")
    circle = circle_place(size, room, corner); look = Looker(mp4, rate, work, lead(before))
    F = lambda t: max(0, min(total, int(round(t * fps))))
    moments, speakers, used, rows = [], [], [], []; again = False            # again: a picture is missing that the next try may get
    for n, p in enumerate(picks):
        try: file = picture_file(p, bdir); im = open_usable(file, 2 * max(size), p["candidate"])
        except Refused as e: bad.append((title_of(p), str(e))); again = again or isinstance(e.args[0], Passing); continue
        f0, f1 = F(p["t0"]), F(p["t1"]); m = {"f0": f0, "f1": f1, "covers": True, "png": os.path.join(frames, "picture_%d.png" % n)}; at = X._clock(p["t0"])
        found = shots(f0, f1, d["parts"], look, fps, size) if p["layout"] != "full" else []
        if p["layout"] == "corner":
            faces = [f for s in found for f in s[2]]; aspect = min(2.2, max(0.6, im.width / im.height))
            if not faces:
                warnings.append(look.no_face() + " at %s, so the small picture keeps clear of the middle, where a face usually is. Look at it." % at)
                h = (0.30 if W > H else 0.20) * H; faces = [{"x": W / 2 - h * 0.4, "y": (0.40 if W > H else 0.36) * H - h / 2, "w": h * 0.8, "h": h}]
            box = corner_place(size, aspect, faces, room, corner)
            if not box: p["layout"] = "circle"; warnings.append("There is no free corner beside the face at %s, so that picture fills the frame, with the speaker in the circle." % at)
        if p["layout"] == "corner":
            x, y, w, h = box; ready, focus = trim(im, round(w * 1.5), round(h * 1.5), p["focus"])
            m.update(covers=False, move=move(p["motion"], (f1 - f0) / fps, focus, (x + w / 2, y + h / 2), size, (w, h), ready.width)); shown = (w, h)
            m["mask"], m["over"] = corner_images(size, box, frames, n)
        else:
            c = circle if p["layout"] == "circle" else None
            ready, focus = fill_frame(im, size, p["focus"], c, corner, room[1] if room and H > W else H)
            m["move"] = move(p["motion"], (f1 - f0) / fps, focus, (W / 2, H / 2), size, size, ready.width); shown = size
            if c:
                mask, m["over"] = circle_images(size, circle, frames)
                for s0, s1, fs in found:
                    if not fs: warnings.append(look.no_face() + " at %s, so the circle shows the middle of the picture. Look at it." % X._clock(s0 / fps))
                    s, x, y = speaker_window(size, sorted(fs, key=lambda e: e["h"])[len(fs) // 2] if fs else None, circle, room)
                    speakers.append({"f0": s0, "f1": s1, "scale": s, "x": x, "y": y, "mask": mask})
        if min(shown[0] / im.width, shown[1] / im.height) > 1.6: warnings.append('"%s" is only %d x %d pixels, so it looks soft.' % (title_of(p), im.width, im.height))
        m["dark"] = sum(ready.convert("L").histogram()[:32]) > 0.9 * ready.width * ready.height
        ready.save(m["png"], compress_level=1); moments.append(m); used.append(p)
        here = lambda f: os.path.relpath(f, edit).replace("\\", "/") if f else None
        rows.append({"rec": f0, "n": f1 - f0, "layout": p["layout"], "motion": p["motion"], "picture": here(m["png"]), "over": here(m.get("over")), "corner": corner if p["layout"] != "full" else None,
                     "box": [round(v) for v in box] if p["layout"] == "corner" else None, "circle": [round(v) for v in circle] if p["layout"] == "circle" else None, "title": title_of(p)})
    for title, why in bad: say('left out "%s": %s' % (title, why)); warnings.append('"%s" was left out: %s.' % (title, why))
    if not moments: stop("none of the approved pictures could be used, so no video was made.")
    if look.why: warnings.append("The face finder did not run (%s)." % look.why)

    captions = []
    for t0, t1, lines in cues or [] if burned else []:      # the same frames as edit_take.py gives them
        c0 = int(round(t0 * fps)); c1 = c0 + max(4, int(round(t1 * fps)) - c0)
        captions += [{"f0": max(c0, m["f0"]), "f1": min(c1, m["f1"]), "lines": lines} for m in moments if m["covers"] and max(c0, m["f0"]) < min(c1, m["f1"])]
    n = d["fade_out"] if d["version"] >= 2 else int(round(fps) * 0.5) if total > fps * 3 else 0
    blend = os.path.join(work, new_name + ".blend")
    pieces = (stretches(moments, packets(mp4), total) if tools else None); joined = pieces is not None and bool(X.avcc(mp4))
    pieces = pieces if joined else [{"f0": 0, "f1": total}]
    for k, p in enumerate(pieces): p["path"] = os.path.join(work, "new_%d.mp4" % k)
    job = {"do": "make", "video": mp4, "size": [W, H], "total": total, "fps": fps, "moments": moments, "speakers": speakers, "captions": captions, "fade": [total - n, total] if n else None,
           "sound": not tools, "header": X.avcc(mp4) if joined else None, "pieces": [] if a.no_render else pieces, "made": os.path.join(work, "made.json"), "blend": blend,
           "stills": [((m["f0"] + m["f1"]) // 2, os.path.join(work, "check_%02d.jpg" % k)) for k, m in enumerate(moments)]}
    say("laying %d picture(s) into the video..." % len(moments))
    run_blender(job, work, log)
    sheet = os.path.join(work, "sheet.jpg"); contact_sheet([s[1] for s in job["stills"]], sheet, W, H); beside = ((blend, ".blend"), (sheet, "_check.jpg"))
    if a.no_render:
        for f, end in beside: X.swap(f, os.path.join(edit, new_name + "_try" + end))
        say("no video was asked for: look at %s" % os.path.join(edit, new_name + "_try_check.jpg")); return

    tmp = X.making(edit, new_name)
    for whole in (False, True):
        if whole:                                          # rare: a video that cannot be cut where it says it can
            say("the new pictures did not join the video cleanly, so all of it is written again")
            job.update(header=None, pieces=[{"f0": 0, "f1": total, "path": pieces[0]["path"]}], stills=[], blend=None); run_blender(job, work, log)
        made = X.read_json(job["made"]) or []
        if not made or not all(os.path.isfile(p["path"]) for p in made): stop("the video was not made. The reason is in %s" % log)
        if not tools: os.replace(made[0]["path"], tmp); break
        if join(mp4, made, total, rate, work, tmp, lead(before)) and (whole or clean(mp4, tmp, made, total)): break
    else: stop("the new pictures could not be joined to the video. The reason is in %s" % log)
    problems, blind = check(tmp, mp4, d, job, before)
    if not tools: blind.append({"code": "other", "why": "without FFmpeg the sound could not be copied and was encoded again"})
    if any(p["level"] == "FAIL" for p in problems): X.drop(tmp); stop("the new video did not pass its check, so it was not kept. " + next(p["text"] for p in problems if p["level"] == "FAIL"))
    problems = [X.problem(d["shape"], w) for w in warnings] + problems
    for p in problems: say("check %s %s" % (p["level"], p["text"]))
    for q in blind: say("not measured: " + q["why"])
    credits = X.finish("BROLL", edit, name, new_name, tmp, final, was, problems, blind, used, (), ("pictures", rows), not again)
    for f, end in beside:
        try: X.swap(f, os.path.join(edit, new_name + end))
        except OSError: pass                              # open in Blender or a viewer: the video itself is what counts
    old = os.path.dirname(frames)
    for f in (os.path.join(old, n) for n in os.listdir(old) if n != os.path.basename(frames)):
        if os.path.isdir(f): shutil.rmtree(f, ignore_errors=True)
        else: X.drop(f)
    say("wrote %s" % final)
    if credits: say("credits: %s" % credits)


def contact_sheet(files, out, W, H):
    """one frame from the middle of each picture's moment, side by side, to look at"""
    from PIL import Image
    tw = 640 if W > H else 360; th = round(tw * H / W); files = [f for f in files if os.path.exists(f)]
    if not files: return
    cols = min(3, len(files)); sheet = Image.new("RGB", (cols * tw, -(-len(files) // cols) * th), (20, 20, 20))
    for i, f in enumerate(files):
        with Image.open(f) as t: sheet.paste(t.convert("RGB").resize((tw, th), Image.LANCZOS), ((i % cols) * tw, (i // cols) * th))
    sheet.save(out, quality=88)


if __name__ == "__main__":
    main()
