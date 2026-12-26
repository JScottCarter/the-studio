"""Noise over time, detail and the face, for look version 2. SPDX-License-Identifier: GPL-3.0-or-later"""
import numpy as np
import pytest

from studio.look.face import Face
from studio.look.frame import Look
from studio.look.noise import Noise

W, H = 320, 180


def scene():
    y, x = np.mgrid[0:H, 0:W]
    return np.stack([60 + x * .3, 90 + y * .4, 120 + (x // 40 % 2) * 40], -1).astype(np.float32)


def noisy(clean, seed, much=6):
    return np.clip(clean + np.random.default_rng(seed).normal(0, much, clean.shape), 0, 255).astype(np.uint8)


def test_noise_goes_and_brightness_stays():
    clean = scene()
    n = Noise(45, W, H)
    for i in range(40): out = n(noisy(clean, i))
    before, after = (noisy(clean, 39) - clean).std(), (out - clean).std()
    assert after < before * .55
    assert abs((out - clean).mean()) < .5                       # 8 bits alone would drift


def test_a_moving_thing_leaves_no_trail():
    n = Noise(45, W, H)
    for i in range(30):
        clean = scene()
        clean[60:120, i * 8:i * 8 + 40] = 230
        out = n(noisy(clean, i, 3))
    behind = np.s_[64:116, 29 * 8 - 40:29 * 8 - 8]
    assert np.abs(out[behind] - clean[behind]).mean() < 4


def test_no_strength_and_a_jump():
    a, b = noisy(scene(), 1), noisy(255 - scene(), 2)
    assert Noise(0, W, H)(a) is a
    n = Noise(45, W, H)
    n(a); n.reset()
    assert np.array_equal(n(b), b)


def test_a_smooth_wall_stays_smooth():
    ramp = np.repeat(np.linspace(20, 60, W).astype(np.uint8)[None, :, None], H, 0).repeat(3, 2)
    out = Look({"Clarity": 20, "Sharpening": 40}, W, H, corners=False).apply(ramp).astype(int)
    assert np.abs(np.diff(out[:, 8:-8, 1], axis=1)).max() <= 3


def test_two_looks_at_once_do_not_mix():
    from concurrent.futures import ThreadPoolExecutor
    looks = [Look({"Exposure": e, "Clarity": 20, "Vignette": -40}, W, H) for e in (-1, 1)]
    image = scene().astype(np.uint8)
    alone = [look.apply(image) for look in looks]
    with ThreadPoolExecutor(4) as pool:
        for i, got in enumerate(pool.map(lambda i: looks[i % 2].apply(image), range(16))):
            assert np.array_equal(got, alone[i % 2])


TRACK = [{"f": f, "x": 300, "y": 60, "w": 240, "h": 320} for f in (1, 31, 61)]


def face(skin):
    """An even face (BGR) with fine texture and a shiny forehead."""
    image = np.full((540, 960, 3), 40, np.float32)
    image[60:380, 300:540] = skin
    image[60:380, 300:540] += np.random.default_rng(3).normal(0, 3, (320, 240, 1))
    y, x = np.mgrid[0:540, 0:960]
    image += (np.exp(-((x - 420) / 25) ** 2 - ((y - 130) / 18) ** 2) * (.2 if max(skin) > 200 else .75))[..., None] * np.array(skin, np.float32)
    return np.clip(image, 0, 255).astype(np.uint8)


@pytest.mark.parametrize("skin", [(150, 175, 215), (95, 125, 170), (38, 52, 82)], ids=["light", "middle", "dark"])
def test_shine_and_texture_go_on_every_skin_and_its_brightness_stays(skin):
    before = face(skin)
    after = before.copy()
    Face(TRACK, 30, 960, beauty=100)(5, after)
    cheek, forehead = np.s_[240:290, 360:480], np.s_[125:135, 412:428]
    assert after[cheek].std(axis=(0, 1)).mean() < before[cheek].std(axis=(0, 1)).mean() * .75
    assert abs(after[cheek].mean() - before[cheek].mean()) < before[cheek].mean() * .02      # skin itself is not dimmed
    assert before[forehead].mean() - after[forehead].mean() > 1
    assert np.array_equal(after[:, :300], before[:, :300])


def test_face_is_left_alone_when_nothing_is_asked_or_nobody_is_there():
    image = face((95, 125, 170))
    for change, k in ((Face(TRACK, 30, 960), 5), (Face([], 30, 960, 100), 5), (Face(TRACK, 30, 960, 100), 400)):
        same = image.copy()
        change(k, same)
        assert np.array_equal(same, image)


def test_a_face_at_the_edge_is_still_adjusted():
    track = [dict(t, x=-60) for t in TRACK]
    image = np.roll(face((95, 125, 170)), -360, axis=1)
    after = image.copy()
    Face(track, 30, 960, 100, True, True)(5, after)
    assert not np.array_equal(after, image)


def test_the_corners_are_the_ones_edit_take_puts_on_the_video():
    amount, feather, w, h = -40, 50, 320, 180
    y, x = np.mgrid[:h, :w]                                     # the lines of edit_take.py's --vignette
    r = np.sqrt(((x + 0.5) / w - 0.5) ** 2 + ((y + 0.5) / h - 0.5) ** 2) / (0.5 * 1.1)
    f = (feather * 4 + 20) / 960.0
    e = np.clip((r - (1 - f)) / (2 * f), 0, 1); e = e * e * (3 - 2 * e)
    grey = np.full((h, w, 3), 180, np.uint8)
    plain, dark = (Look({"Vignette": v, "Vignette Feather": feather}, w, h).apply(grey).astype(float) for v in (0, amount))
    assert abs(dark - plain * (1 + e * amount * 0.006)[..., None]).max() <= 1.5 and dark[0, 0, 0] < 160
    assert np.array_equal(Look({"Vignette": 40}, w, h).apply(grey), plain)       # it cannot lighten, so the preview does not either


def test_the_second_camera_s_contrast_leaves_the_skin_where_it_is():
    """grade_take.py --contrast c,r,g,b: on linear light, after the gain."""
    from studio.look import spec
    skin, gain = np.array([.35, .25, .2]), [1.1, 1, .9]
    seen = spec.to_display(np.array([skin / gain, skin / gain * .3, skin / gain * 1.6]))
    plain, more = (spec.tone(seen, spec.clean({}), gain, None, c) for c in (None, [1.2, *skin]))
    assert np.allclose(more[0], plain[0], atol=2e-3) and (more[1] < plain[1]).all() and (more[2] > plain[2]).all()
    assert np.allclose(more[1], spec.tone(spec.to_display((skin * .3) ** 1.2 * skin ** -.2), spec.clean({})), atol=2e-3)


def test_a_neutral_second_camera_is_retouched_like_the_main_one():
    """Its skin looks nearly grey until the colors are matched, so it is judged with the match."""
    gain = [1.5, .8, .2]                                                   # r, g, b on linear light
    warm = face((62, 122, 168)); grey = np.clip(warm / np.float32(gain[::-1]) ** (1 / 2.2), 0, 255).astype(np.uint8)
    light = lambda im: (im[240:290, 360:480] @ np.float32([.114, .587, .299])).std(); left = []
    for image, more in ((warm, {}), (grey, dict(gain=gain)), (grey, {})):
        after = image.copy(); Face(TRACK, 30, 960, beauty=100, **more)(5, after)
        left.append(light(after) / light(image))
    assert abs(left[1] - left[0]) < .1 < left[2] - left[1], left
