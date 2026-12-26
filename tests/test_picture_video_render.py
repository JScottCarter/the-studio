"""broll_apply.py with a real Blender and FFmpeg (skipped without them: STUDIO_TEST_BLENDER names Blender). The finished
videos are made here, by Blender with edit_take.py's own settings and its own lines for the captions.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engines" / "takeeditor"
BLENDER = Path(os.environ.get("STUDIO_TEST_BLENDER") or ROOT.parent.parent / "Blender/blender-5.2.3/blender.exe")
sys.path.insert(0, str(ENGINE))
np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
import broll_apply as B
import extras_common as X

FF = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not FF or not shutil.which("ffprobe") or not BLENDER.is_file(), reason="ffmpeg and Blender required")
QUIET = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
CUES = [[.5, 1.9, ["Fourscore and seven years ago", "our fathers brought forth"]], [2.1, 3.9, ["a new nation"]]]

BASE = r'''
import ast, bpy, json, os, sys
job = json.load(open(sys.argv[-1], encoding="utf-8")); HERE = job["here"]
sc = bpy.context.scene; r = sc.render; fps = job["fps"]; r.fps = round(fps); r.fps_base = r.fps / fps
sc.view_settings.view_transform = "Standard"; r.use_sequencer, r.use_compositing = True, False
sed = sc.sequence_editor_create(); b = sed.strips.new_movie("v", job["src"], channel=1, frame_start=1); e = b.elements[0]
W, H = e.orig_width, e.orig_height; r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, 100
sed.strips.new_sound("s", job["wav"], channel=8, frame_start=1); sc.frame_start, sc.frame_end = 1, int(b.duration)
tree = ast.parse(open(os.path.join(HERE, "edit_take.py"), encoding="utf-8").read())
if job["cues"]:
    burn = next(n for n in tree.body if isinstance(n, ast.If) and ast.unparse(n.test) == "a.burn and a.srt")
    lines = [n for n in burn.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) in ("fpath", "capfont")] + [n for n in burn.body if isinstance(n, ast.For)]
    exec(compile(ast.Module(lines, []), "edit_take.py", "exec"), dict(os=os, bpy=bpy, sed=sed, HERE=HERE, fps=fps, W=W, H=H, vertical=H > W, blocks=job["cues"]))
r.image_settings.media_type = "VIDEO"; r.image_settings.file_format = "FFMPEG"; ff = r.ffmpeg; FPS_N = r.fps
said = [n for n in tree.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]).startswith(("(ff.format", "(ff.audio_codec"))]
assert len(said) >= 2
for n in said: exec(compile(ast.Module([n], []), "edit_take.py", "exec"), dict(ff=ff, FPS_N=FPS_N))
r.filepath = job["out"]; bpy.ops.render.render(animation=True)
'''


def tone(f):
    """the grey of frame f of every video here: no two near one another are the same"""
    return 90 + (f * 7) % 130


class Edit:
    """a finished video of flat greys, one a frame, with sound, laid out as the Studio leaves one"""
    def __init__(self, folder, shape="16x9", rate="30", size=(640, 360), seconds=4, cues=None, flat=None, by="blender"):
        self.dir = folder / "Vidéo de été"; self.name = "talk_" + shape; self.size, self.rate = size, X.exact_rate(rate)
        self.total = round(seconds * self.rate); self.mp4 = self.dir / (self.name + ".mp4"); self.new = self.dir / (self.name + "_broll.mp4")
        for d in ("_build", "broll/own"): (self.dir / d).mkdir(parents=True)
        src, wav = folder / "src.mkv", folder / "s.wav"; w, h = size
        raw = b"".join(np.full((h, w), flat if flat is not None else tone(f), np.uint8).tobytes() for f in range(self.total))
        subprocess.run([FF, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "%dx%d" % size, "-r", rate, "-i", "-", "-c:v", "libx264", "-qp", "4", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-color_range", "tv", str(src)],
                       input=raw, check=True, **QUIET)
        subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:r=48000:d=%d" % seconds, str(wav)], check=True, **QUIET)
        if by == "blender":
            (folder / "base.py").write_text(BASE, encoding="utf-8")
            (folder / "base.json").write_text(json.dumps({"here": str(ENGINE), "src": str(src), "wav": str(wav), "fps": float(self.rate), "cues": [c + [None] for c in cues or []], "out": str(self.mp4)}), encoding="utf-8")
            r = subprocess.run([str(BLENDER), "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(folder / "base.py"), "--", str(folder / "base.json")], capture_output=True, text=True, encoding="utf-8", errors="replace", **QUIET)
            assert r.returncode == 0 and self.mp4.is_file(), (r.stdout + r.stderr)[-2000:]
        else: subprocess.run([FF, "-v", "error", "-y", "-i", str(src), "-i", str(wav), "-c:v", "libx264", "-c:a", "aac", str(self.mp4)], check=True, **QUIET)
        self.account = {"version": 2, "shape": shape, "rate": [self.rate.numerator, self.rate.denominator], "fps": float(self.rate), "frame": list(size), "total_frames": self.total, "fade_out": 0,
                        "parts": [{"kind": "take", "rec": 0, "n": self.total, "scale": 1, "cx": 1, "cy": 1}], "captions": {"cues": [{"t0": a, "t1": b, "lines": l} for a, b, l in cues or []], "burned": bool(cues)}}
        self.describe()

    def describe(self, **k):
        self.account.update(k); (self.dir / "_build" / (self.name + "_segs.json")).write_text(json.dumps(self.account), encoding="utf-8")

    def approve(self, *rows, color=(10, 20, 60), draw=None):
        im = Image.new("RGB", self.size if draw is None else (self.size[0] * 2, self.size[1] * 2), color)
        if draw: draw(im)
        im.save(self.dir / "broll/own/a.png")
        cand = {"id": "own_a", "source": "own", "title": "A", "local": "own/a.png"}
        (self.dir / "broll/approved.json").write_text(json.dumps({"version": 2, "video": "other", "corner": "right", "approved": [
            dict({"t0": a, "t1": b, "layout": l, "motion": m, "focus": [.25, .3], "candidate": cand}) for a, b, l, m in rows]}))

    def make(self, *more): B.main([str(self.dir), "--video", self.name, *more])

    def frames(self, path):
        r = subprocess.run([FF, "-v", "error", "-i", str(path), "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True, **QUIET)
        return np.frombuffer(r.stdout, np.uint8).reshape(-1, self.size[1], self.size[0]).astype(np.float32)


@pytest.fixture(autouse=True)
def _tools(monkeypatch):
    monkeypatch.setenv("TELEPROMPTER_BLENDER", str(BLENDER))


def _face(monkeypatch, at):
    monkeypatch.setattr(B.Looker, "faces", lambda self, frames: self.got.update({f: at(f) for f in frames}) or self.got)


@pytest.mark.parametrize("rate", ["30", "30000/1001", "25"])
def test_every_frame_stays_in_its_place_and_the_sound_is_the_same(tmp_path, monkeypatch, capsys, rate):
    e = Edit(tmp_path, rate=rate); before = e.mp4.read_bytes()
    _face(monkeypatch, lambda f: {"x": 270, "y": 90, "w": 80, "h": 110})
    e.approve((1.2, 2.3, "circle", "in"), (2.5, 3.6, "corner", "still")); e.make()
    out = capsys.readouterr().out; a, b = e.frames(e.mp4), e.frames(e.new); r = float(e.rate)
    assert len(a) == len(b) == e.total and e.mp4.read_bytes() == before
    c0, c1, k0, k1 = [round(t * r) for t in (1.2, 2.3, 2.5, 3.6)]
    cx, cy, D = B.circle_place(e.size, None, "right")
    for f in range(e.total):
        whole = np.abs(a[f] - b[f]).mean()
        if c0 <= f < c1:
            assert whole > 5 and abs(a[f, cy - 20:cy + 20, cx - 20:cx + 20].mean() - b[f, cy - 20:cy + 20, cx - 20:cx + 20].mean()) < 1.6, f      # he is in step, in the circle
        elif k0 <= f < k1: assert np.abs(a[f, :, :300] - b[f, :, :300]).mean() < 1.6 and whole > 1, f                          # the talk goes on beside the small picture
        else: assert whole < 1.6, f
    assert X.stream_md5(str(e.mp4), "a") == X.stream_md5(str(e.new), "a") and X.probe(str(e.new))["rate"] == e.rate
    assert X.probe(str(e.mp4))["sound"] == X.probe(str(e.new))["sound"]
    copied = [n for n, (p, q) in enumerate(zip(B.packets(str(e.mp4)), B.packets(str(e.new)))) if p == q]
    assert set(range(15)) <= set(copied)                                # the start was never encoded again
    assert "laying 2 picture(s)" in out and "BROLL frame " in out and out.rstrip().splitlines()[-1].startswith("BROLL credits: ")
    check = json.loads((e.dir / (e.name + "_broll_check.json")).read_text(encoding="utf-8"))
    assert check == {"version": 1, "problems": [], "not_measured": []} and X.up_to_date(str(e.dir), e.name, "broll")
    assert not (e.dir / "broll/work" / e.name).exists() and not list(e.dir.glob("_build/*.making*"))


def test_captions_over_a_picture_look_as_edit_take_draws_them(tmp_path):
    e = Edit(tmp_path, "9x16", size=(1080, 1920), cues=CUES, flat=130)
    e.approve((1.0, 3.0, "full", "still"), color=(130, 130, 130)); e.make()      # the picture is the video's own grey: only a missing or moved caption can differ
    a, b = e.frames(e.mp4), e.frames(e.new)
    assert a[40].max() > 230 and a[40].min() < 80
    off = lambda x, y: float(np.sqrt(((x - y)[1450:1680] ** 2).mean()))        # over the captions' part of the frame
    print([round(off(a[f], b[f]), 2) for f in range(0, 120, 7)], off(a[40], np.roll(a[40], 1, 0)), off(a[40], a[60]))
    for f in range(e.total): assert off(a[f], b[f]) < 1.5, f
    assert off(a[40], np.roll(a[40], 1, 0)) > 5                          # one pixel out of place would show
    assert json.loads((e.dir / (e.name + "_broll_check.json")).read_text(encoding="utf-8"))["problems"] == []


def test_the_slow_move_is_even_and_finer_than_a_pixel(tmp_path):
    e = Edit(tmp_path)
    dots = [(300, 200), (1000, 200), (300, 560), (1000, 560)]
    def draw(im):
        from PIL import ImageDraw
        for x, y in dots: ImageDraw.Draw(im).ellipse([x - 30, y - 30, x + 30, y + 30], fill="white")
    e.approve((0.5, 3.5, "full", "in"), color=(10, 10, 10), draw=draw); e.make()
    clip = np.clip(e.frames(e.new)[15:105] - 30, 0, None); yy, xx = np.mgrid[0:360, 0:640]; where = []
    for x, y in dots:
        s = np.s_[:, y // 2 - 35:y // 2 + 35, x // 2 - 35:x // 2 + 35]; w = clip[s]; n = w.sum((1, 2))
        where.append(np.stack([(w * xx[s[1:]]).sum((1, 2)) / n, (w * yy[s[1:]]).sum((1, 2)) / n], 1))
    where = np.stack(where, 1); zoom = (where[:, 1, 0] - where[:, 0, 0]) / 350; t = np.arange(90)
    assert zoom[0] == pytest.approx(1, abs=.001) and zoom[-1] == pytest.approx(1 + .009 * 3 * 89 / 90, abs=.001)
    for k in range(4):
        for ax in (0, 1):
            p = where[:, k, ax]; line = np.polyval(np.polyfit(t, p, 1), t)
            assert np.abs(p - line).max() < .12                         # a straight line: with Blender's own easing it is far off it
    still = np.array([.25 * 640, .3 * 360]); d = where[-1] - where[0]
    assert np.allclose(d, (where[0] - still) * (zoom[-1] / zoom[0] - 1), atol=.15)


def test_a_change_of_shot_moves_the_circle_on_its_frame_and_the_end_goes_dark(tmp_path, monkeypatch):
    e = Edit(tmp_path); e.describe(parts=[{"kind": "take", "rec": 0, "n": 100, "scale": 1, "cx": 1, "cy": 1}, {"kind": "take", "rec": 100, "n": 20, "scale": 1.4, "cx": 1, "cy": 1}], fade_out=15)
    seen = {}; real = B.run_blender
    monkeypatch.setattr(B, "run_blender", lambda job, *a: (seen.update(job), real(job, *a)))
    _face(monkeypatch, lambda f: {"x": 270, "y": 90, "w": 80, "h": 110} if f < 100 else {"x": 250, "y": 70, "w": 112, "h": 154})
    e.approve((3.0, 4.0, "circle", "still"), color=(200, 200, 200)); e.make()
    (a, b) = seen["speakers"]; assert (a["f0"], a["f1"], b["f0"], b["f1"]) == (90, 100, 100, 120) and b["scale"] < a["scale"]
    edge = e.frames(e.new)[:, 20:60, 20:60].mean((1, 2))
    assert edge[104] > 190 and edge[119] < 20 and (np.diff(edge[105:]) < 0).all()


def test_a_video_of_another_make_is_written_whole_with_its_own_sound(tmp_path, capsys):
    e = Edit(tmp_path, by="ffmpeg"); e.approve((1, 2, "full", "in")); e.make()
    out = capsys.readouterr().out; a, b = e.frames(e.mp4), e.frames(e.new)
    assert "all of it is written again" in out or "frame 120/120" in out
    assert len(a) == len(b) and max(np.abs(a[f] - b[f]).mean() for f in list(range(30)) + list(range(60, 120))) < 1.6
    assert X.stream_md5(str(e.mp4), "a") == X.stream_md5(str(e.new), "a")


def test_without_ffmpeg_blender_does_it_all_and_the_check_says_so(tmp_path, monkeypatch, capsys):
    e = Edit(tmp_path)
    monkeypatch.setattr(B, "find_ffmpeg", lambda *a: None); monkeypatch.setattr(X, "find_ffmpeg", lambda *a: None)
    e.approve((1, 2, "circle", "in")); e.make(); out = capsys.readouterr().out
    monkeypatch.undo()
    p = X.probe(str(e.new)); assert p["frames"] == e.total and p["sound"] and "BROLL not measured: " in out and "No face was found at 0:01" in out
    assert json.loads((e.dir / (e.name + "_broll_check.json")).read_text(encoding="utf-8"))["not_measured"]


def test_a_picture_that_begins_after_the_sound_keeps_its_place(tmp_path):
    e = Edit(tmp_path); late = tmp_path / "late.mp4"
    subprocess.run([FF, "-v", "error", "-y", "-itsoffset", "0.021", "-i", str(e.mp4), "-i", str(e.mp4), "-map", "0:v", "-map", "1:a", "-c", "copy", str(late)], check=True, **QUIET)
    shutil.copyfile(late, e.mp4); e.approve((1.5, 2.5, "full", "in")); e.make()
    old, new = B.packets(str(e.mp4)), B.packets(str(e.new))
    assert old[0][0] > 0 and [p[0] for p in old] == [p[0] for p in new] and sum(p[2] == q[2] for p, q in zip(old, new)) > 40


def test_a_failure_keeps_the_old_video_and_leaves_nothing_half_made(tmp_path, monkeypatch):
    e = Edit(tmp_path); e.new.write_bytes(b"the last good one"); e.approve((1, 2, "full", "in"))
    monkeypatch.setattr(B, "check", lambda *a: ([X.problem("16x9", "The sound is gone.", level="FAIL")], []))
    with pytest.raises(SystemExit, match="did not pass its check, so it was not kept. The sound is gone."): e.make()
    assert e.new.read_bytes() == b"the last good one" and not list(e.dir.rglob("*.making*")) and not (e.dir / "_build" / (e.name + "_broll_extras.json")).exists()
    e.mp4.write_bytes(e.mp4.read_bytes()[:3000])
    with pytest.raises(SystemExit, match="cannot be read"): e.make()
    assert e.new.read_bytes() == b"the last good one"


def test_a_failure_keeps_what_the_last_good_one_used_and_a_try_too(tmp_path, monkeypatch, capsys):
    e = Edit(tmp_path); e.approve((1, 2, "full", "in")); e.make(); b = e.name + "_broll"
    look = lambda: {p.relative_to(e.dir).as_posix(): p.read_bytes() for p in [*e.dir.glob(b + "[._]*"), *(e.dir / "broll/frames").rglob("*.png"), *(e.dir / "_build").glob("*.json")] if "_try" not in p.name}
    good = look(); frames = {n for n in good if "/frames/" in n}; assert len(frames) == 1 and b + ".blend" in good and b + "_check.jpg" in good
    e.approve((1, 2, "full", "out"), color=(90, 20, 10)); real = B.check
    monkeypatch.setattr(B, "check", lambda *a: ([X.problem("16x9", "The sound is gone.", level="FAIL")], []))
    with pytest.raises(SystemExit): e.make()
    assert look() == good
    e.make("--no-render"); now = look(); assert (e.dir / (b + "_try.blend")).is_file() and (e.dir / (b + "_try_check.jpg")).is_file()
    assert all(now[n] == good[n] for n in good)
    monkeypatch.setattr(B, "check", real); e.make()
    now = {n for n in look() if "/frames/" in n}; assert len(now) == 1 and not now & frames and X.up_to_date(str(e.dir), e.name, "broll")


def test_a_lot_of_small_pictures_fit(tmp_path, monkeypatch):
    e = Edit(tmp_path, seconds=5); at = [{"f0": n, "f1": n + 1} for n in range(130)]; m, o = B.corner_images(e.size, (20, 20, 100, 60), str(tmp_path), 0); pics = []
    for n, k in enumerate(at):
        mask = tmp_path / ("m%d.png" % n); shutil.copyfile(m, mask); pics.append(dict(k, covers=False, png=o, move=[(1, 0, 0), (1, 0, 0)], mask=str(mask), over=o))
    job = {"do": "make", "video": str(e.mp4), "size": list(e.size), "total": e.total, "fps": 30.0, "moments": pics, "speakers": [], "captions": [], "fade": None, "sound": False, "header": None, "pieces": [],
           "made": str(tmp_path / "made.json"), "blend": str(tmp_path / "x.blend"), "stills": []}
    B.run_blender(job, str(tmp_path), str(tmp_path / "log.txt")); assert (tmp_path / "x.blend").is_file()


def test_stills_of_an_edit_with_a_percent_sign_in_its_name(tmp_path):
    e = Edit(tmp_path, by="ffmpeg"); d = tmp_path / "100%d sure"; d.mkdir()
    assert B.stills(str(e.mp4), e.rate, [3, 50, 119], str(d)) == pytest.approx(2 / 3) and sorted(p.name for p in d.iterdir()) == ["000003.jpg", "000050.jpg", "000119.jpg"]


def test_an_account_of_another_video_gives_no_captions(tmp_path, monkeypatch):
    e = Edit(tmp_path, by="ffmpeg", cues=CUES); e.describe(total_frames=e.total + 9, fade_out=30); e.approve((1, 2, "full", "in")); seen = []
    def look(d, *a): seen.append(d); raise SystemExit("seen")
    monkeypatch.setattr(B, "caption_room", look)
    with pytest.raises(SystemExit, match="seen"): e.make()
    assert seen[0]["cues"] is None and seen[0]["parts"] == [] and seen[0]["version"] == 1 and not list((e.dir / "broll/frames").rglob("*.png"))


def test_the_check_says_what_it_could_not_measure(tmp_path, monkeypatch):
    e = Edit(tmp_path, by="ffmpeg"); d = X.description(str(e.dir), e.name); before = X.probe(str(e.mp4)); monkeypatch.setattr(X, "stream_md5", lambda *a: None)
    job = {"total": 120, "fade": None, "moments": [], "captions": []}
    bad, blind = B.check(str(e.mp4), str(e.mp4), d, job, before); assert not bad and "finished video's own" in blind[0]["why"]


def test_the_check_sees_a_hidden_caption_a_black_picture_and_a_lost_frame(tmp_path):
    e = Edit(tmp_path, "9x16", size=(540, 960), cues=CUES, flat=130); e.approve((1, 3, "full", "still")); e.make()
    bad = tmp_path / "bad.mp4"
    subprocess.run([FF, "-v", "error", "-y", "-i", str(e.new), "-vf", "drawbox=t=fill:c=0x2050a0:enable='between(t,1,1.9)',drawbox=t=fill:c=black:enable='between(t,2.5,2.7)'", "-frames:v", "119", "-c:a", "aac", str(bad)], check=True, **QUIET)
    d = X.description(str(e.dir), e.name); before = X.probe(str(e.mp4)); C = [{"f0": 30, "f1": 57, "lines": CUES[0][2]}]
    job = {"total": 120, "fade": None, "moments": [{"f0": 30, "f1": 90, "covers": True, "dark": False}], "captions": C}
    text = " ".join(p["text"] for p in B.check(str(bad), str(e.mp4), d, job, before)[0])
    for want in ("119 frames", "sound is not the finished video's own", "black from 2.5", "caption at 1.0 s cannot be seen"): assert want in text
    assert B.check(str(e.new), str(e.mp4), d, job, before) == ([], [])
