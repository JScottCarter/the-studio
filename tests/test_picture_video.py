"""Pictures in the finished video: the choices, the places, the preparing of a picture, the credits and the "is it up to
date" file. No Blender, no FFmpeg, no internet; every picture is made here.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import sys

import pytest

ENGINE = Path(__file__).resolve().parents[1] / "engines" / "takeeditor"
sys.path.insert(0, str(ENGINE))
Image = pytest.importorskip("PIL.Image")
import broll_apply as B
import extras_common as X

WIDE, TALL = (1920, 1080), (1080, 1920)
FACE = {"x": 860, "y": 270, "w": 240, "h": 324}
LINES = ["our fathers brought forth on this", "continent a new nation"]


def _pick(t0=1.0, t1=4.0, **k):
    return dict({"t0": t0, "t1": t1, "layout": "full", "motion": "in", "focus": [.5, .5], "candidate": {"id": "own_1", "source": "own", "title": "A map", "local": "own/a.png"}}, **k)


def _apart(a, b):
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


# ---- the choices
def test_choices_are_read_with_care():
    rows = [_pick(5, 8), _pick(1, 4, layout="sideways", motion=7, focus="x"), _pick(7, 9), _pick(10, 10.4), _pick(19, 99, focus=[2, -1]), _pick(30, 40),
            _pick(None, 3), "rubbish", {"t0": 1, "t1": 2}, _pick(12, 14, candidate={"video": True, "title": "A film"})]
    good, bad = B.choices({"approved": rows}, 20.0)
    assert [(p["t0"], p["t1"]) for p in good] == [(1, 4), (5, 8), (19, 20)]
    assert (good[0]["layout"], good[0]["motion"], good[0]["focus"]) == ("circle", "in", [.5, .5]) and good[2]["focus"] == [1, 0]
    assert len(bad) == 5 and all(why and "\n" not in why for _, why in bad)


# ---- the slow move
@pytest.mark.parametrize("seconds", [1, 5, 30])
@pytest.mark.parametrize("motion", ["in", "out", "still"])
def test_the_move_is_slow_and_never_shows_an_edge(seconds, motion):
    a, b = B.move(motion, seconds, [.1, .9], (960, 540), WIDE, WIDE, 2400)
    zoom = [s * 2400 / 1920 for s, _, _ in (a, b)]
    assert max(zoom) <= 1.07 + 1e-9 and min(zoom) == pytest.approx(1) and abs(zoom[1] - zoom[0]) / seconds < .01
    assert (zoom[1] > zoom[0], zoom[1] < zoom[0]) == (motion == "in", motion == "out")
    for z, (_, x, y) in zip(zoom, (a, b)):
        assert abs(x) <= 960 * (z - 1) + 1e-6 and abs(y) <= 540 * (z - 1) + 1e-6          # the frame stays full
        assert (960 + x + (.1 - .5) * 1920 * z, 540 + y + (.9 - .5) * 1080 * z) == pytest.approx((192, 972))      # the chosen point stays put


# ---- the places
@pytest.mark.parametrize("corner", ["right", "left"])
@pytest.mark.parametrize("size", [WIDE, TALL])
@pytest.mark.parametrize("lines", [LINES, ["Yes."], LINES + ["and a third line of it"]])
def test_the_circle_is_clear_of_captions_and_of_an_apps_buttons(size, corner, lines, tmp_path):
    W, H = size
    d = {"size": size, "shape": "9x16" if H > W else "16x9", "cues": [(0, 2, lines), (2, 4, ["Yes."])]}
    cues, room = B.caption_room(d, "a", str(tmp_path))
    cx, cy, D = B.circle_place(size, room, corner)
    circle = (cx - D / 2, cy - D / 2, cx + D / 2, cy + D / 2)
    assert _apart(circle, (room[0], room[1], room[2], H)) and circle[0] >= 40 and circle[2] <= W - 40 and circle[3] <= H - 40
    if H > W: assert circle[2] <= .88 * W and circle[3] <= .8 * H
    assert (cx > W / 2) == (corner == "right")


@pytest.mark.parametrize("size, faces", [(WIDE, [FACE]), (WIDE, [FACE, dict(FACE, x=1250)]), (WIDE, [dict(FACE, x=1300)]), (TALL, [{"x": 360, "y": 480, "w": 330, "h": 420}])])
@pytest.mark.parametrize("aspect", [.6, 1.33, 2.2])
def test_the_small_picture_never_covers_a_face_or_captions(size, faces, aspect):
    room = (100, .74 * size[1], size[0] - 100)
    x, y, w, h = B.corner_place(size, aspect, faces, room, "right")
    box = (x, y, x + w, y + h)
    assert all(_apart(box, (f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"])) for f in faces)
    assert _apart(box, (0, room[1], size[0], size[1])) and x > 0 and y > 0 and x + w < size[0]
    assert w / h == pytest.approx(aspect, rel=.02)


def test_a_face_that_fills_the_frame_leaves_no_corner():
    assert B.corner_place(WIDE, 1.5, [{"x": 300, "y": 20, "w": 1300, "h": 1040}], None, "right") is None


@pytest.mark.parametrize("face", [FACE, None, {"x": 0, "y": 0, "w": 200, "h": 260}, {"x": 700, "y": 700, "w": 400, "h": 1100}])
def test_the_circle_shows_only_the_picture_and_no_captions(face):
    room = (60, 1400, 1020); circle = B.circle_place(TALL, room, "right")
    s, x, y = B.speaker_window(TALL, face, circle, room)
    half = circle[2] / s / 2; fx = 540 + (circle[0] - 540 - x) / s; fy = 960 + (circle[1] - 960 - y) / s
    assert fx - half >= -1e-6 and fx + half <= 1080 + 1e-6 and fy - half >= -1e-6 and fy + half <= 1400 + 1e-6


# ---- shots
class _Look:
    def __init__(self, at): self.at, self.got = at, {}
    def faces(self, frames): self.got.update({f: self.at(f) for f in frames}); return self.got


def test_the_description_says_where_a_shot_changes():
    parts = [{"rec": 0, "n": 50, "scale": 1, "cx": 5, "cy": 5}, {"rec": 50, "n": 13, "scale": 1, "cx": 5, "cy": 5}, {"rec": 63, "n": 90, "scale": 1.4, "cx": 5, "cy": 5}]
    look = _Look(lambda f: FACE)
    assert [(a, b) for a, b, _ in B.shots(30, 120, parts, look, 30, WIDE)] == [(30, 63), (63, 120)]      # the cut at 50 keeps its framing
    assert all(f for _, _, f in B.shots(30, 120, parts, look, 30, WIDE)) and len(look.got) < 12


def test_without_a_description_the_face_says_it():
    big = dict(FACE, w=400, h=520)
    assert [(a, b) for a, b, _ in B.shots(30, 120, [], _Look(lambda f: FACE if f < 77 else big), 30, WIDE)] == [(30, 77), (77, 120)]


def test_the_stretches_made_again_start_and_end_on_whole_groups():
    pk = [(n * 512, n % 30 == 0, "h%d" % n, n * 512) for n in range(200)]
    M = lambda *s: [{"f0": a, "f1": b} for a, b in s]
    assert B.stretches(M((35, 50), (61, 70), (95, 100), (185, 200)), pk, 200) == M((30, 120), (180, 200))
    assert B.stretches(M((35, 50)), pk, 199) is None                                              # not the frames counted
    assert B.stretches(M((35, 50)), [(p[0] + 512, *p[1:]) for p in pk], 200) is None                 # shown in another order than stored


# ---- one picture
def _colors(path, want=400):
    im = B.open_picture(str(path), want); w, h = im.size
    return im, [im.getpixel(p) for p in ((w // 8, h // 8), (w * 7 // 8, h * 7 // 8))]


def test_a_photograph_on_its_side_is_put_upright(tmp_path):
    im = Image.new("RGB", (300, 200), "blue"); im.paste("red", (0, 0, 150, 200)); ex = im.getexif(); ex[274] = 6
    im.save(tmp_path / "a.jpg", exif=ex, quality=95)
    got, (a, b) = _colors(tmp_path / "a.jpg")
    assert got.size == (200, 300) and a[0] > 200 > 60 > a[2] and b[2] > 200


def test_colors_are_brought_to_srgb(tmp_path):
    from PIL import ImageCms
    lab = ImageCms.createProfile("LAB")                                  # sRGB numbers in, Lab numbers out: a picture that needs its profile
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    im = Image.new("RGB", (64, 64), (200, 30, 60))
    im.save(tmp_path / "plain.png", icc_profile=srgb)
    assert max(abs(a - b) for a, b in zip(_colors(tmp_path / "plain.png")[1][0], (200, 30, 60))) <= 1
    swapped = bytearray(srgb); r, b = srgb.index(b"rXYZ"), srgb.index(b"bXYZ")
    swapped[r:r + 4], swapped[b:b + 4] = b"bXYZ", b"rXYZ"                    # a profile whose red is blue
    im.save(tmp_path / "swapped.png", icc_profile=bytes(swapped))
    red, green, blue = _colors(tmp_path / "swapped.png")[1][0]
    assert blue > 180 and red < 90
    im.save(tmp_path / "broken.png", icc_profile=b"not a profile")
    assert _colors(tmp_path / "broken.png")[1][0] == (200, 30, 60)
    assert lab


@pytest.mark.parametrize("ink, ground", [((0, 0, 0, 255), (255, 255, 255)), ((255, 255, 255, 255), (24, 26, 30))])
def test_a_transparent_picture_gets_a_plain_ground(tmp_path, ink, ground):
    im = Image.new("RGBA", (300, 200), (0, 0, 0, 0)); im.paste(ink, (100, 50, 200, 150)); im.save(tmp_path / "a.png")
    got = B.open_picture(str(tmp_path / "a.png"), 400)
    assert got.mode == "RGB" and got.getpixel((5, 5)) == ground and got.getpixel((150, 100)) == ink[:3]


def test_a_16_bit_scan_keeps_its_greys(tmp_path):
    import numpy as np
    Image.fromarray(np.linspace(0, 65535, 200 * 100).reshape(100, 200).astype("uint16")).save(tmp_path / "scan.png")
    got = B.open_picture(str(tmp_path / "scan.png"), 400)
    assert got.getpixel((100, 50))[0] == pytest.approx(128, abs=4) and got.getpixel((100, 5))[0] < 20


def test_damaged_and_huge_pictures_are_refused_in_words(tmp_path, monkeypatch):
    Image.new("RGB", (400, 300), "red").save(tmp_path / "a.jpg"); data = (tmp_path / "a.jpg").read_bytes()
    (tmp_path / "half.jpg").write_bytes(data[:len(data) // 2]); (tmp_path / "text.jpg").write_text("<html>no</html>")
    Image.new("1", (12000, 9000)).save(tmp_path / "huge.png"); Image.new("RGB", (9, 9)).save(tmp_path / "dot.png")
    for name, word in (("half.jpg", "damaged"), ("text.jpg", "damaged"), ("huge.png", "too large"), ("dot.png", "9 x 9")):
        with pytest.raises(B.Refused, match=word): B.open_picture(str(tmp_path / name), 400)
    monkeypatch.setattr(B, "BIG_FILE", 100)
    with pytest.raises(B.Refused, match="60 MB"): B.open_picture(str(tmp_path / "a.jpg"), 400)


def test_an_own_file_must_be_in_the_edit(tmp_path):
    bdir = tmp_path / "broll"; (bdir / "own").mkdir(parents=True); (tmp_path / "secret.png").write_bytes(b"x"); (bdir / "own" / "a.png").write_bytes(b"x")
    assert B.picture_file(_pick(), str(bdir)) == os.path.realpath(bdir / "own" / "a.png")
    for local in ("../secret.png", str(tmp_path / "secret.png"), "own/none.png", None, ""):
        with pytest.raises(B.Refused): B.picture_file(_pick(candidate={"source": "own", "local": local}), str(bdir))


def test_a_download_is_kept_with_what_its_page_said_and_a_failed_one_leaves_nothing(tmp_path, monkeypatch, capsys):
    calls = []
    def fetch_picture(c, dest):
        calls.append(c["id"])
        if c["id"] == "bad": return None, "its license changed", c
        Path(dest).write_bytes(b"all of it"); return dest, None, dict(c, by="its new maker")
    monkeypatch.setattr(B, "fetch_picture", fetch_picture)
    (tmp_path / "media").mkdir(); c = {"id": "../File_1", "source": "commons", "title": "Gettysburg"}
    for _ in range(2):
        p = _pick(candidate=dict(c)); assert Path(B.picture_file(p, str(tmp_path))) == tmp_path / "media" / "File_1.bin"
        assert p["candidate"]["by"] == "its new maker"
    for newer in ({"licence": "cc-by-4.0"}, {"checked": "2099-01-01T00:00:00Z"}):          # a label corrected since: the page is read again
        (tmp_path / "media" / "File_1.json").write_text(json.dumps(dict(c, licence="pd", checked="2026-12-25T06:00:00Z")))
        B.picture_file(_pick(candidate=dict(c, licence="pd", **newer) if "checked" in newer else dict(c, **newer)), str(tmp_path)); assert calls.pop() == "../File_1" and len(calls) == 1
    with pytest.raises(B.Refused): B.open_usable(str(tmp_path / "media" / "File_1.bin"), 400, {"source": "commons"})
    assert not os.listdir(tmp_path / "media"); B.picture_file(_pick(candidate=dict(c)), str(tmp_path)); calls.pop()
    assert calls == ["../File_1"] and 'BROLL downloading "Gettysburg" from Wikimedia Commons' in capsys.readouterr().out
    with pytest.raises(B.Refused, match="its license changed"): B.picture_file(_pick(candidate=dict(c, id="bad")), str(tmp_path))
    assert sorted(os.listdir(tmp_path / "media")) == ["File_1.bin", "File_1.json"]


@pytest.mark.parametrize("size", [WIDE, TALL])
@pytest.mark.parametrize("shape", [(3000, 1700), (900, 1600), (1200, 900)])
def test_the_whole_picture_is_shown_sharp_and_beside_the_circle(size, shape):
    im = Image.new("RGB", shape, (250, 0, 0)); W, H = size
    circle = B.circle_place(size, (150, .75 * H, W - 150), "right")
    out, focus = B.fill_frame(im, size, [.5, .5], circle, "right", .75 * H)
    assert out.width >= W * 1.07 and out.height >= H * 1.07
    import numpy as np
    red = np.asarray(out)[..., 0] > 200; ys, xs = np.where(red); k = out.width / W
    seen = (np.ptp(xs) + 1) / k, (np.ptp(ys) + 1) / k
    cover = max(W / shape[0], H / shape[1]) / min(W / shape[0], H / shape[1])
    if cover > 1.12: assert seen[0] / seen[1] == pytest.approx(shape[0] / shape[1], rel=.01) and (seen[0] == pytest.approx(W, abs=2) or seen[1] == pytest.approx(H, abs=2))
    else: assert seen == pytest.approx((W, H), abs=1)
    if size == TALL and shape == (3000, 1700): assert ys.max() / k < circle[1] - circle[2] / 2        # nothing of it under the circle
    if size == WIDE and shape == (1200, 900): assert xs.max() / k < circle[0] - circle[2] / 2
    assert focus == pytest.approx([(xs.min() + xs.max() + 1) / 2 / out.width, (ys.min() + ys.max() + 1) / 2 / out.height], abs=.003)


# ---- the description, read defensively
def test_a_missing_or_damaged_description_is_no_fault(tmp_path):
    b = tmp_path / "_build"; b.mkdir(); f = b / "t_9x16_segs.json"
    for text in (None, "{", "[]", "{}", '{"version": 2, "rate": [30, 0], "frame": [1], "parts": 5, "captions": 3, "sound": 1, "fade_out": "x"}',
                 '{"fps": "x", "parts": [{"rec": 0, "n": 5}, {"rec": 9, "n": 5}], "captions": {"cues": [5, {"t0": 1}]}}'):
        if text is not None: f.write_text(text)
        d = X.description(str(tmp_path), "t_9x16")
        assert d["rate"] is None and d["parts"] == [] and d["size"] == TALL and d["burned"] and not d["cues"]


def test_captions_come_from_the_description_then_the_drawn_ones_then_the_file(tmp_path):
    b = tmp_path / "_build"; b.mkdir()
    (tmp_path / "t_9x16.srt").write_text("1\n00:00:01,000 --> 00:00:02,500\nfrom the file\n", encoding="utf-8")
    assert X.description(str(tmp_path), "t_9x16")["cues"] == [(1.0, 2.5, ["from the file"])]
    (b / "t_9x16_cues.json").write_text('[[1, 2, ["drawn"]]]'); assert X.description(str(tmp_path), "t_9x16")["cues"][0][2] == ["drawn"]
    (b / "t_9x16_segs.json").write_text(json.dumps({"version": 2, "rate": [30000, 1001], "captions": {"burned": True, "cues": [{"t0": 0, "t1": 1, "lines": ["described"]}]}}))
    d = X.description(str(tmp_path), "t_9x16")
    assert d["cues"][0][2] == ["described"] and str(d["rate"]) == "30000/1001"


# ---- what stays beside the video
def test_up_to_date_follows_the_video_and_the_choices(tmp_path):
    e = tmp_path; (e / "broll").mkdir(); (e / "music").mkdir()
    put = lambda n, t: (e / n).write_text(t)
    put("t_16x9.mp4", "video"); put("t_16x9_broll.mp4", "pictures"); put("t_16x9_broll_music.mp4", "both"); put("broll/approved.json", "{1}"); put("music/approved.json", "{2}")
    now = lambda: (X.up_to_date(str(e), "t_16x9", "broll"), X.up_to_date(str(e), "t_16x9", "broll_music"))
    assert now() == (False, False)
    X.write_extras(str(e), "t_16x9_broll", X.stamp(str(e / "t_16x9.mp4"), str(e / "broll/approved.json")), pictures=[_pick()])
    X.write_extras(str(e), "t_16x9_broll_music", X.stamp(str(e / "t_16x9_broll.mp4"), str(e / "music/approved.json")))
    assert now() == (True, True) and X.used(str(e), "t_16x9_broll", "pictures")[0]["candidate"]["title"] == "A map"
    put("music/approved.json", "{3}"); assert now() == (True, False)
    put("music/approved.json", "{2}"); put("t_16x9.mp4", "a new video"); assert now() == (False, False)


def test_credits_say_all_that_a_license_asks_for(tmp_path):
    c = {"id": "x", "source": "commons", "title": "Lincoln\nat Gettysburg", "by": "A. Gardner", "page": "https://commons.example/x", "licence": "by-4.0", "licence_name": "CC BY 4.0",
         "licence_url": "https://creativecommons.org/licenses/by/4.0/", "checked": "2026-12-25T06:00:00Z", "credit_needed": True}
    music = {"track": "calm/River.mp3", "t0": 65, "t1": 90, "note": {"source": "my own", "license": "My own work", "credit": ""}}
    p = X.write_credits(str(tmp_path), "t_16x9_broll_music", [_pick(candidate=c)], [music, dict(music, t0=80)])
    text = Path(p).read_text(encoding="utf-8")
    for want in ("0:01  Lincoln at Gettysburg by A. Gardner", "Wikimedia Commons, https://commons.example/x", "CC BY 4.0, https://creativecommons.org/licenses/by/4.0/", "Changed: ",
                 "License read on 2026-12-25", "1:05  River", "My own work", "keep these lines"): assert want in text
    assert text.count("River") == 1 and (tmp_path / "DESCRIPTION_CREDITS.txt").read_text(encoding="utf-8") == text


def test_nasa_is_named_even_where_no_license_asks_for_a_credit(tmp_path):
    c = {"id": "n", "source": "nasa", "title": "Moon", "by": "NASA/JPL", "licence": "nasa", "credit_needed": False}
    says = lambda **more: "NASA asks to be named" in Path(X.write_credits(str(tmp_path), "t", [_pick(candidate=dict(c, **more))])).read_text(encoding="utf-8")
    assert says() and not says(source="loc")


def test_a_video_open_elsewhere_is_a_sentence_and_nothing_is_left(tmp_path, monkeypatch):
    tmp = X.making(str(tmp_path), "é_broll"); Path(tmp).write_bytes(b"new"); final = tmp_path / "é_broll.mp4"; final.write_bytes(b"old")
    monkeypatch.setattr(X.time, "sleep", lambda s: None)
    def held(*a): raise PermissionError(13, "in use")
    monkeypatch.setattr(X.os, "replace", held)
    with pytest.raises(SystemExit, match="open in another program"): X.put_in_place(tmp, str(final), "BROLL")
    assert final.read_bytes() == b"old" and not os.path.exists(tmp)


def test_a_file_held_for_a_moment_is_tried_again(tmp_path, monkeypatch):
    real, tries = os.replace, []; monkeypatch.setattr(X.time, "sleep", lambda s: None)
    def held(*a):
        tries.append(1)
        if len(tries) < 4: raise PermissionError(13, "in use")
        return real(*a)
    monkeypatch.setattr(X.os, "replace", held); X.write_text(str(tmp_path / "a.txt"), "x")
    assert (tmp_path / "a.txt").read_text() == "x" and len(tries) == 4


def test_the_stamp_comes_last_and_says_what_is_missing(tmp_path, monkeypatch, capsys):
    e = tmp_path; (e / "broll").mkdir(); (e / "broll/approved.json").write_text("{}"); (e / "t_16x9.mp4").write_bytes(b"v"); was = X.stamp(str(e / "t_16x9.mp4"), str(e / "broll/approved.json"))
    more = []
    def go(): tmp = X.making(str(e), "t_16x9_broll"); Path(tmp).write_bytes(b"n"); return X.finish("BROLL", str(e), "t_16x9", "t_16x9_broll", tmp, str(e / "t_16x9_broll.mp4"), was, [], [], [_pick()], (), ("pictures", []), *more)
    assert go().endswith("t_16x9_broll_CREDITS.txt") and X.up_to_date(str(e), "t_16x9", "broll")
    real = X.write_text
    def closed(name):
        def write(path, text):
            if os.path.basename(path) == name: raise PermissionError(13, "in use")
            return real(path, text)
        return write
    monkeypatch.setattr(X, "write_text", closed("DESCRIPTION_CREDITS.txt")); assert go() and X.up_to_date(str(e), "t_16x9", "broll") and "still has older credits" in capsys.readouterr().out
    monkeypatch.setattr(X, "write_text", closed("t_16x9_broll_CREDITS.txt")); assert go() is None and not X.up_to_date(str(e), "t_16x9", "broll")
    assert "credits could not be written" in (e / "t_16x9_broll_check.json").read_text(encoding="utf-8") and (e / "t_16x9_broll.mp4").read_bytes() == b"n"
    assert len(X.used(str(e), "t_16x9_broll", "pictures")) == 1                    # the music laid on it still names the makers
    monkeypatch.setattr(X, "write_text", real); assert go() and X.up_to_date(str(e), "t_16x9", "broll")
    more.append(False); assert go() and not X.up_to_date(str(e), "t_16x9", "broll")  # a picture is missing that the next try may get


def test_the_decoder_settings_are_found_by_the_boxes(tmp_path):
    box = lambda kind, body: (len(body) + 8).to_bytes(4, "big") + kind + body; f = tmp_path / "a.mp4"
    tree = box(b"avc1", bytes(78) + box(b"avcC", b"right"))
    for kind, before in ((b"stsd", bytes(8)), (b"stbl", b""), (b"minf", b""), (b"mdia", b""), (b"trak", b""), (b"moov", b"")): tree = box(kind, before + tree)
    f.write_bytes(tree + box(b"mdat", b"xxxx" + box(b"avcC", b"wrong"))); assert bytes.fromhex(X.avcc(str(f))) == b"right"
    f.write_bytes(box(b"mdat", b"avcC of nothing")); assert X.avcc(str(f)) == ""


def test_letters_need_their_box():
    from PIL import Image, ImageDraw, ImageFont
    np = pytest.importorskip("numpy"); size, line = (1080, 1920), "a new nation"; fs = round(1080 * .045); y1 = 1920 - round(1920 * .162)
    def shot(ground, box):
        im = Image.new("L", size, ground); d = ImageDraw.Draw(im); font = ImageFont.truetype(os.path.join(B.HERE, "fonts", "Geist-Bold.ttf"), fs); w = d.textlength(line, font)
        if box: d.rectangle([540 - w / 2 - 12, y1 - fs * 1.3 - 12, 540 + w / 2 + 12, y1 + 12], fill=box)
        d.text((540, y1 - fs * .2), line, 255, font, anchor="ms"); return np.asarray(im)
    assert B.letters(shot(250, 100), size, [line]) and B.letters(shot(130, 60), size, [line]) and not B.letters(shot(170, None), size, [line])


# ---- refusals before any work
@pytest.mark.parametrize("approved, args, want", [
    (None, [], "nothing has been approved"), ({"approved": []}, [], "no picture is approved"), ({"approved": [_pick()]}, [], "say which finished video"),
    ({"approved": [_pick()], "video": "../t_16x9"}, [], "say which finished video"), ({"approved": [_pick()], "video": "gone_16x9"}, [], "is not there")])
def test_a_refusal_is_one_sentence(tmp_path, approved, args, want):
    (tmp_path / "broll").mkdir()
    if approved is not None: (tmp_path / "broll" / "approved.json").write_text(json.dumps(approved))
    with pytest.raises(SystemExit) as e: B.main([str(tmp_path), *args])
    assert want in str(e.value) and "\n" not in str(e.value) and str(e.value).startswith("BROLL ")
