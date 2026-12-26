"""Picture styles fitted to a take: the cast goes, dark skin stays dark, bad frames do not matter.
SPDX-License-Identifier: GPL-3.0-or-later
"""
from threading import Event

import cv2 as cv
import numpy as np
import pytest

from studio.look import fit, looks, spec

BOX = 240, 60, 160, 210
SKINS = {"very light": (232, 190, 172), "light": (205, 158, 136), "olive": (176, 141, 98), "brown": (141, 90, 60), "dark": (96, 65, 52),
         "very dark": (66, 43, 34)}


def picture(skin, light=0.0, cast=None, wall=(178, 176, 172), face=True):
    """A face before a wall, as a camera would record it. light: stops. cast: (Temperature, Tint) of the lamp."""
    im = np.zeros((360, 640, 3))
    im[:] = np.array(wall) / 255
    im[:, :90] = min(.25, max(wall) / 255)
    im[250:, 150:490] = .10
    if face:
        x, y, w, h = BOX
        shade = np.linspace(1.12, .85, w)[None, :, None]
        im[y:y + h, x:x + w] = np.array(skin) / 255 * shade
    x = spec.to_linear(np.clip(im, 0, 1)) * 2.0 ** light
    if cast: x = x @ np.linalg.inv(spec.balance_matrix(*cast)).T
    noise = np.random.default_rng(3).normal(0, 1.5, im.shape)
    return np.clip(spec.to_display(np.clip(x, 0, 1)) * 255 + noise, 0, 255).astype(np.uint8)[:, :, ::-1].copy()


def middle(image, look=None):
    x, y, w, h = BOX
    rgb = image[y + h // 3:y + h * 2 // 3, x + w // 4:x + w * 3 // 4, ::-1].reshape(-1, 3) / 255
    if look: rgb = spec.grade(rgb, look)
    return np.median(rgb, 0)


def bright(rgb):
    return float(rgb @ spec.LUMA)


def warmth(rgb):
    r, _, b = spec.to_linear(rgb)
    return float(np.log(r / b))


@pytest.mark.parametrize("name", SKINS)
def test_skin_of_any_tone_in_good_light_keeps_its_colour(name):
    look, _ = fit.fit_picture([picture(SKINS[name])], "natural", [BOX])
    assert (look["Temperature"], look["Tint"]) == (6500, 0)


@pytest.mark.parametrize("name", SKINS)
@pytest.mark.parametrize("cast", [(3300, 0), (6500, -100), (6500, 100)])
def test_a_strong_cast_is_reduced_for_every_skin_and_never_overdone(name, cast):
    true = picture(SKINS[name])
    look, log = fit.fit_picture([picture(SKINS[name], cast=cast)], "natural", [BOX])
    base = dict(spec.clean({}), Temperature=look["Temperature"], Tint=look["Tint"])
    plain, fixed = (np.log(spec.to_linear(middle(p, s))) for p, s in ((picture(SKINS[name], cast=cast), None), (picture(SKINS[name], cast=cast), base)))
    real = np.log(spec.to_linear(middle(true)))
    off = lambda v: np.ptp(v - real)                        # how far the three colours have drifted apart
    # the very light face is burnt in red by that lamp, so little of its color is left to judge. Tint: skins differ in it by themselves, so a face inside the band is left; what is moved must gain by it
    changed = look["Temperature"] != 6500 or look["Tint"] != 0
    assert off(fixed) < off(plain) * ((.95 if name == "very light" else .75) if cast[1] == 0 else .97 if changed else 1.01), log
    if cast[1] == 0: assert warmth(middle(picture(SKINS[name], cast=cast), base)) > warmth(middle(true)) - .05


def test_a_blue_wall_is_not_a_blue_light():
    look, _ = fit.fit_picture([picture(SKINS["light"], wall=(120, 150, 200))], "natural", [BOX])
    assert (look["Temperature"], look["Tint"]) == (6500, 0)
    empty, _ = fit.fit_picture([picture(None, face=False, cast=(9500, 0))], "natural", [None])
    assert empty["Temperature"] > 6900                      # without a face the grey wall is what there is


def test_white_paper_is_trusted_first():
    cast = 4200, 8
    paper = spec.to_display(np.linalg.inv(spec.balance_matrix(*cast)) @ np.full(3, .5)) * 255
    look, log = fit.fit_picture([picture(SKINS["dark"], cast=cast)], "natural", [BOX], paper=tuple(paper))
    assert abs(look["Temperature"] - 4200) < 40 and abs(look["Tint"] - 8) < 1.5 and "paper" in log[0]
    for bad in ((255, 255, 255), (3, 2, 1), (250, 40, 20), ("a", 1, 2), (1, 2)):
        assert "paper" not in fit.fit_picture([picture(SKINS["light"])], "natural", [BOX], paper=bad)[1][0]


def test_dark_skin_is_not_lifted_to_the_light_target_and_the_order_stays():
    for light in (0, -1.5):
        after = []
        for name in SKINS:
            im = picture(SKINS[name], light)
            look, _ = fit.fit_picture([im], "natural", [BOX])
            after.append(bright(middle(im, look)))
        assert all(a > b - .01 for a, b in zip(after, after[1:])), after
        assert after[1] > .43 and after[-1] < .30 and after[-2] < .38, after


def test_a_dim_picture_is_lifted_and_a_burnt_one_lowered_within_limits():
    lifts = {n: fit.fit_picture([picture(SKINS[n], -1.5)], "natural", [BOX])[0]["Exposure"] for n in SKINS}
    assert all(.6 < v < 2 for n, v in lifts.items() if "light" not in n) and .3 < lifts["light"] < .7, lifts
    look, _ = fit.fit_picture([picture(SKINS["very light"], .4)], "natural", [BOX])
    assert -.8 < look["Exposure"] < -.1
    backdrop = picture(SKINS["very dark"], wall=(12, 12, 12))        # black cloth is no proof of too little light
    assert fit.fit_picture([backdrop], "natural", [BOX])[0]["Exposure"] < fit.LIFT + .2


def test_a_hard_style_neither_drowns_a_dark_face_nor_floods_the_room():
    im = picture(SKINS["very dark"])
    for style in ("dramatic", "cinematic", "documentary"):
        look, _ = fit.fit_picture([im], style, [BOX])
        natural, _ = fit.fit_picture([im], "natural", [BOX])
        assert bright(middle(im, look)) > bright(middle(im)) * .8
        assert look["Exposure"] < natural["Exposure"] + .3


def test_white_stays_white_in_every_style():
    white = np.ones((1, 3))
    for style in looks.STYLES:
        for light in (0, .3):
            look, _ = fit.fit_picture([picture(SKINS["very light"], light)], style, [BOX])
            got = spec.grade(white, dict(look, Temperature=6500, Tint=0))[0]
            assert got.max() >= .85, (style, light, got)


def test_fitting_twice_changes_nothing():
    for name in ("light", "dark"):
        for cast in (None, (4300, 0), (6500, -60)):
            im = picture(SKINS[name], -1, cast)
            first, _ = fit.fit_picture([im], "natural", [BOX])
            assert first == fit.fit_picture([im], "natural", [BOX])[0]
            balanced = dict(spec.clean({}), Temperature=first["Temperature"], Tint=first["Tint"])
            again = (spec.grade(im[:, :, ::-1] / 255, balanced)[:, :, ::-1] * 255 + .5).astype(np.uint8)
            second, _ = fit.fit_picture([again], "natural", [BOX])
            assert abs(1e6 / second["Temperature"] - 1e6 / 6500) < 4 and abs(second["Tint"]) <= 3


def test_one_bad_frame_or_a_frame_without_a_face_does_not_matter():
    good = picture(SKINS["light"], -.6)
    want, _ = fit.fit_picture([good] * 3, "dramatic", [BOX] * 3)
    for other, box in ((np.zeros_like(good), None), (np.full_like(good, 255), None), (picture(None, face=False), None),
                       (picture(SKINS["light"], 2), BOX), (picture(SKINS["very dark"], -.6), BOX)):
        got, _ = fit.fit_picture([good, other, good], "dramatic", [BOX, box, BOX])
        assert abs(got["Exposure"] - want["Exposure"]) < .06 and abs(got["Temperature"] - want["Temperature"]) < 60


def test_nothing_to_measure_still_gives_the_style():
    for images in ([], [np.zeros((90, 160, 3), np.uint8)]):
        look, log = fit.fit_picture(images, "podcast", [None] * len(images))
        assert look["Contrast"] == looks.STYLES["Podcast"]["Contrast"] and "as it is" in log[0]
    assert fit.fit("no such file.mp4", "style:podcast")[0]["Contrast"] == looks.STYLES["Podcast"]["Contrast"]
    with pytest.raises(ValueError): fit.fit("no such file.mp4", "style:nonsense")


def test_a_take_is_measured_at_several_moments_and_can_be_stopped(tmp_path):
    take = tmp_path / "my take é.mp4"
    out = cv.VideoWriter(str(take), cv.VideoWriter_fourcc(*"mp4v"), 30, (640, 360))
    if not out.isOpened(): pytest.skip("this OpenCV writes no video")
    good, black = picture(SKINS["brown"], -.6), np.zeros((360, 640, 3), np.uint8)
    for k in range(60): out.write(black if 25 < k < 35 else good)
    out.release()
    rows = [dict(zip("fxywh", (k, *(round(v * 1.5) for v in BOX)))) for k in range(1, 61, 5)]
    look, log = fit.fit(take, "natural", faces=rows)
    want, _ = fit.fit_picture([good], "natural", [BOX])
    assert abs(look["Exposure"] - want["Exposure"]) < .1 and "2 moments" in log[1]
    stop = Event(); stop.set()
    with pytest.raises(InterruptedError): fit.fit(take, "natural", stop=stop)
    settings, log = looks.resolve("style:custom", take, custom={"Exposure": 50, "Background Blur": 10}, faces=rows)
    assert settings["Background Blur"] == 10 and abs(settings["Exposure"] - look["Exposure"] - .5) < .15
