"""The light on made-up pictures. No photo of a face is needed. SPDX-License-Identifier: GPL-3.0-or-later"""
from pathlib import Path

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from studio.light import measure as m
from studio.light.advice import advise, not_measured, summary

W, H = 640, 360
BOX = (260, 90, 120, 150)
LIGHT_SKIN, DARK_SKIN = (.262, .413, .745), (.0212, .040, .102)          # linear blue, green, red


def coded(linear):
    linear = np.clip(linear, 0, 1)
    out = np.where(linear <= .0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - .055)
    return np.uint8(np.round(out * 255))


def scene(skin=LIGHT_SKIN, wall=.35, light=1.0, right=1.0):
    """A linear picture: a wall with some pattern, a body and a face. `right` dims the person's own right side."""
    pattern = 1 + .15 * np.sin(np.arange(W) / 17.0)
    picture = np.repeat((wall * np.tile(pattern, (H, 1)))[:, :, None], 3, axis=2)
    x, y, w, h = BOX
    picture[y+h:, x-60:x+w+60] = .15
    picture[y:y+h, x:x+w] = skin
    picture[y:y+h, x:x+w//2] *= right                      # the picture's left is the person's right
    return picture * light


def read(linear, seconds=1.0, rate=30.0, noise=0.0, change=None, boxes=(BOX,)):
    chance = np.random.default_rng(1)
    meter = m.Meter(seconds, faces=lambda bgr: list(boxes))
    n = 0
    while not meter.done:
        t = n / rate
        picture = coded(change(linear, t, n) if change else linear)
        if noise: picture = np.uint8(np.clip(picture + chance.normal(0, noise, picture.shape), 0, 255))
        else: picture[0, 0, 1] = n % 200                    # two frames of a camera are never quite the same
        meter.add(picture, t)
        n += 1
    return meter.result()


def keys(reading, *levels): return [a.key for a in advise(reading) if not levels or a.level in levels]


def lamp(pulses, swing, readout=.025):
    rows = np.arange(H)[:, None, None] * readout / H
    return lambda linear, t, n: linear * (1 + swing * np.sin(2 * np.pi * pulses * (t + rows)))


def test_ratio_is_of_real_light():
    picture = np.zeros((H, W, 3), np.uint8)
    x, y, w, h = BOX
    picture[y:y+h, x:x+w//2], picture[y:y+h, x+w//2:x+w] = 80, 200          # 2.5 : 1 as the file has it
    meter = m.Meter(faces=lambda bgr: [BOX])
    meter.add(picture, 0)
    r = meter.result()
    assert 7 < r.ratio < 8
    assert r.left > r.right                                                 # the picture's right is the person's left
    assert "right side" in next(a.title for a in advise(r) if a.key == "uneven")


def test_good_light_has_nothing_to_fix():
    r = read(scene(), noise=1.5, rate=28.0)
    assert not advise(r) and summary(r) == "The light looks good."
    blind = read(scene(), noise=1.5)                          # 30 a second: 120-pulse lamps cannot be seen
    assert not advise(blind) and "not everything" in summary(blind)
    assert r.faces == 1 and abs(r.off_centre) < .01 and abs(r.size - 150 / 360) < .01
    assert r.cast == (1, 1) and r.cast_source == "skin" and r.motion < .05


def test_light_behind():
    linear = scene(light=.2)
    linear[20:200, 30:200] = 3
    r = read(linear)
    assert r.hot_spots > .1 and keys(r)[0] == "behind" and advise(r)[0].level == "bad"


def test_dark_skin_in_good_light_is_not_too_dark():
    for wall in (.35, .6, .04):                         # a plain wall, a white one, a black backdrop
        r = read(scene(DARK_SKIN, wall), noise=1.5)
        assert r.level < .1
        assert not keys(r, "bad", "warn")
    assert "dark" not in keys(read(scene(DARK_SKIN), noise=1.5))


def test_light_skin_in_a_dark_room():
    r = read(scene(LIGHT_SKIN, light=.1), noise=7)
    assert r.level < .1 and "dark" in keys(r, "bad")
    assert "dark" in keys(read(scene(DARK_SKIN, light=.1), noise=7), "bad")


def test_too_bright():
    assert "bright" in keys(read(scene((1, 1, 1))), "bad")


@pytest.mark.parametrize("pulses, rate", [(100, 30.0), (120, 25.0), (120, 24.0 * 1.04), (100, 60.0)])
def test_moving_bands_are_flicker(pulses, rate):
    r = read(scene(), seconds=2.0, rate=rate, change=lamp(pulses, .10), noise=2)
    assert 7 < r.flicker < 13
    assert "flicker" in keys(r)


@pytest.mark.parametrize("pulses, rate", [(120, 30.0), (100, 25.0), (120, 29.97)])
def test_flicker_in_step_with_the_camera_is_said(pulses, rate):
    r = read(scene(), seconds=2.0, rate=rate, change=lamp(pulses, .10))
    assert pulses in r.flicker_blind
    assert any(str(pulses) in line for line in not_measured(r))


def test_exposure_and_a_dim_grainy_room_are_not_flicker():
    r = read(scene(), change=lambda p, t, n: p * (1 + .2 * np.sin(3 * t)), noise=2)
    assert r.flicker < 2
    assert read(scene(light=.1), noise=8).flicker < 3


def test_too_slow_or_too_restless_for_flicker():
    r = read(scene(), rate=8)
    assert r.flicker is None and "few" in r.why["flicker"] and any("Flicker" in line for line in not_measured(r))
    r = read(scene(), change=lambda p, t, n: np.roll(p * np.linspace(.3, 1.5, W)[None, :, None], 25 * n, axis=1))
    assert r.motion > .25 and r.flicker is None


def test_noise():
    assert read(scene()).noise < 1
    for sigma in (3, 9):
        assert abs(read(scene(), noise=sigma).noise - sigma) < .5
    def nod(p, t, n):
        p = p.copy()
        p[90:240, 260:380] *= 1 + .5 * np.sin(5 * t)
        return p
    assert abs(read(scene(), noise=3, change=nod).noise - 3) < .5


def test_strong_cast_on_skin():
    r = read(scene(light=.6) * np.array([.35, .8, 1.3]))
    assert r.cast_source == "skin" and "orange" in next(a.title for a in advise(r) if a.key == "cast")


def test_nothing_is_guessed():
    r = read(scene(), boxes=())
    assert r.level is None and r.faces == 0 and keys(r)[0] == "face"
    r = m.Meter().result()
    assert keys(r) == ["face"] and "no picture" in advise(r)[0].text
    assert not_measured(r)


def sheet(linear, at=(420, 100, 100, 130), color=(.8, .8, .8)):
    linear = linear.copy()
    x, y, w, h = at
    linear[y:y+h, x:x+w] = color
    return linear


def test_paper_gives_the_cast():
    before = scene(wall=.12)
    warm = np.array([.5, .8, 1.0])
    paper = m.find_paper(coded(sheet(before) * warm), BOX, coded(before * warm))
    assert paper.cast == pytest.approx((1.25, .625), rel=.03)
    assert paper.box[0] == pytest.approx(420, abs=6)
    r = m.with_paper(read(before * warm), paper)
    advice = next(a for a in advise(r) if a.key == "cast")
    assert "orange" in advice.title and advice.level == "bad"
    white = m.find_paper(coded(sheet(before)), BOX, coded(before))
    assert "cast" not in keys(m.with_paper(read(before), white))


def test_what_is_not_paper():
    before = scene(wall=.12)
    window = sheet(before)
    assert m.find_paper(coded(window), BOX, coded(window)) is None                         # was there already
    assert m.find_paper(coded(window), BOX, None) is None                                  # nothing to compare with
    assert m.find_paper(coded(sheet(before, color=(2, 2, 2))), BOX, coded(before)) is None        # a lamp: no detail left
    assert m.find_paper(coded(sheet(before, color=(.1, .5, .9))), BOX, coded(before)) is None     # an orange book
    assert m.find_paper(coded(sheet(before, at=(420, 0, 220, 360))), BOX, coded(before)) is None  # a wall lit up
    assert m.find_paper(coded(sheet(before, at=(420, 100, 40, 200))), BOX, coded(before)) is None # a tube, or a door
    assert m.find_paper(coded(scene(wall=.12, light=1.8)), BOX, coded(before)) is None     # the camera brightened


def test_face_level_and_edges():
    picture = coded(scene())
    assert m.face_level(picture, BOX) == pytest.approx(float(np.dot(LIGHT_SKIN, m._WEIGHTS)), rel=.02)
    assert m.face_level(picture, (900, 10, 50, 50)) is None
    assert m.to_linear(np.uint8([[[0, 128, 255]]]))[0, 0] == pytest.approx([0, .2159, 1], abs=.001)


def test_the_real_detector_finds_no_face_in_a_plain_picture():
    from studio.faces.track_face import make_detector
    detector = make_detector()
    assert m.find_face(detector, coded(scene())) is None and m.find_faces(detector, coded(scene())) == []


def test_grain_is_the_same_verdict_for_every_skin():
    dark, pale = (read(scene(skin), noise=5) for skin in (DARK_SKIN, LIGHT_SKIN))
    assert "noise" in keys(dark) and "noise" in keys(pale) and "dark" not in keys(dark)


def test_a_white_shirt_is_no_window():
    picture = scene(DARK_SKIN)
    x, y, w, h = (int(v) for v in BOX)
    picture[y + int(1.1 * h):, max(0, x - w):x + 2 * w] = 1.0
    r = read(picture)
    assert r.hot_spots < .01 and "behind" not in keys(r, "bad")


def test_tint_names_and_two_blind_rates():
    r = read(scene())
    for cast, name in (((1.4, .7), "orange"), ((.83, 1.14), "blue"), ((.8, .6), "yellow-green"), ((.7, .7), "looks green"),
                       ((1.4, 1.3), "pink"), ((1.3, 1.5), "purple"), ((.7, .95), "blue-green")):
        r.cast, r.cast_source = cast, "paper"
        assert name in next(a.title for a in advise(r) if a.key == "cast"), cast
    r = read(scene(), rate=20.0, seconds=2.0)
    assert r.flicker_blind == (100, 120) and "100 or 120" in " ".join(not_measured(r))


def test_two_faces_stay_apart():
    other = (20, BOX[1], BOX[2], BOX[3])
    turn = iter(range(1000))
    def faces(bgr): return [BOX, other] if next(turn) % 2 else [other, BOX]
    meter = m.Meter(1.0, faces=faces)
    for i in range(32): meter.add(coded(scene()), i / 30)
    assert min(abs(meter.result().face[0] * W - b[0]) for b in (BOX, other)) < 2


def test_the_face_model_opens_from_a_folder_with_an_accent(tmp_path, monkeypatch):
    """On Windows OpenCV cannot open such a path itself: a person called Zoë could make no video."""
    from studio.faces import track_face
    there = tmp_path / "Zoë" / "model.onnx"; there.parent.mkdir(); there.write_bytes(Path(track_face.MODEL).read_bytes())
    monkeypatch.setattr(track_face, "MODEL", str(there))
    assert track_face.detect_raw(track_face.make_detector(), np.zeros((240, 320, 3), np.uint8)) is None


def test_bright_spots_are_marked_but_not_the_face():
    picture = np.full((360, 640, 3), 90, np.uint8)
    picture[40:100, 500:580] = 255; picture[150:200, 300:340] = 255
    spot, = m.bright_spots(picture, (260, 100, 120, 160))
    assert abs(spot[0] - 500 / 640) < .04 and abs(spot[1] - 40 / 360) < .06 and spot[2] < .2
    assert len(m.bright_spots(np.full((360, 640, 3), 255, np.uint8), (260, 100, 120, 160))) == 1       # a window all around the head
    assert len(m.bright_spots(picture)) == 2 and m.bright_spots(np.full((360, 640, 3), 90, np.uint8)) == []
