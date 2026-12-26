"""What a cut looks like, a pickup matched to the take, and two recordings lined up. All media here is made by the tests.
SPDX-License-Identifier: GPL-3.0-or-later"""
import ast
import json
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engines" / "takeeditor"
sys.path.insert(0, str(ENGINE))
import jump_look as jl  # noqa: E402
import pickup_match as pm  # noqa: E402
from true_timing import cameras_say, lips_say, on_frame, sound_lag  # noqa: E402


# ---- the choice
def measured(landmarks=.01, area=.01, soft=None, **more):
    sizes = lambda v: dict.fromkeys(("wide", "medium", "close"), v)
    s = dict(n=5, landmarks=landmarks, area=sizes(area), eyes=False); s.update(soft or {})
    return dict(dict(landmarks=landmarks, area=sizes(area), opposite=False, eyes=False, hands=False, speed_step=0.0, soft=s), **more)


@pytest.mark.parametrize("m, want", [
    (measured(.019, .029), "cut"), (measured(.021, .01), "dissolve"), (measured(.01, .031), "dissolve"),
    (measured(.041, .01), None), (measured(.01, .061), None),
    (measured(.03, .01, hands=True), None), (measured(.01, .01, eyes=True), None), (measured(.01, .01, opposite=True), None),
    (measured(.03, .01, soft={"landmarks": .05}), None), (measured(.03, .01, soft={"eyes": True}), None),      # a later frame of the dissolve
    (measured(.01, .01, speed_step=.05), "dissolve")])
def test_the_choice(m, want):
    look, why = jl.choose(m, "wide")
    assert look == want and why and "\u2014" not in why


def test_a_dissolve_lasts_as_long_at_every_rate():
    assert [jl.soft_frames(r) for r in (24000 / 1001, 25, 30000 / 1001, 30, 60)] == [4, 4, 5, 5, 10]


def test_the_framing_is_the_editors_own():
    tree = ast.parse((ENGINE / "edit_take.py").read_text(encoding="utf-8"))
    sizes = next(n for n in tree.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "SIZES")
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "framing")
    for shape, (w, h) in jl.FRAME.items():
        class a: pass
        a.shape = shape; space = {"a": a, "OW": w, "OH": h, "plan": {}, "TW": 1920, "TH": 1080}
        exec(compile(ast.Module([sizes, fn], []), "edit_take.py", "exec"), space)
        assert space["SIZES"] == jl.SIZES
        for face in ([960, 400, 300], [300, 600, 500], [1000, 300, 120]):
            for size in ("wide", "medium", "close"):
                assert space["framing"](face, size, [240, 0, 1680, 1080]) == pytest.approx(jl.framing(face, size, [240, 0, 1680, 1080], shape))


# ---- the measuring, on a drawn head and a stand-in for the face detector
class Drawn:
    """finds the drawn head by its one bright spot (the nose)"""
    def setInputSize(self, size): pass

    def detect(self, im):
        ys, xs = np.where((im[:, :, 2] > 200) & (im[:, :, 0] < 90))
        if len(xs) < 5: return 0, None
        x, y = xs.mean(), ys.mean(); w = 7.0 * np.sqrt(len(xs) / np.pi)
        return 1, np.array([[x - w / 2, y - .7 * w, w, 1.3 * w, x - .2 * w, y - .2 * w, x + .2 * w, y - .2 * w, x, y, x, y, x, y, .95]], np.float32)


def film(path, place, fps=30, hand=None, light=lambda i: 1.0, n=120):
    """a head whose middle is at place(i) in frame i"""
    import cv2
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (640, 360))
    assert w.isOpened()
    back = np.full((360, 640, 3), 70, np.uint8); back[::40] = 110
    for i in range(n):
        im = back.copy(); x, y = place(i)
        cv2.ellipse(im, (int(x), 330), (110, 90), 0, 0, 360, (150, 60, 60), -1)
        cv2.ellipse(im, (int(x), int(y)), (40, 55), 0, 0, 360, (140, 170, 200), -1)
        for d in (-15, 15): cv2.circle(im, (int(x) + d, int(y) - 12), 5, (30, 30, 30), -1)
        cv2.circle(im, (int(round(x)), int(round(y))), 10, (40, 40, 255), -1)
        if hand and hand(i): cv2.circle(im, (int(x) + 95, hand(i)), 24, (140, 170, 200), -1)
        w.write(np.clip(im * light(i), 0, 255).astype(np.uint8))
    w.release()
    return str(path)


def look(path, c0, c1, **more):
    c = dict(id=0, video=path, fps=30.0, rate=30.0, late=0, face=[320, 150, 110], picture=[0, 0, 640, 360], c0=c0, c1=c1, room0=[c0, c0], room1=[c1, c1], gone=[0, 9])
    return jl.look_at(dict(c, **more), Drawn())


def test_a_still_head_is_a_straight_cut_even_when_the_light_drifts(tmp_path):
    m = look(film(tmp_path / "a b.avi", lambda i: (320, 150), light=lambda i: 1 if i < 60 else .88), 1.5, 2.5)
    assert m["landmarks"] < .02 and m["area"]["wide"] < .01 and jl.choose(m, "wide")[0] == "cut", m


def test_a_moved_head_is_refused_with_its_measures(tmp_path):
    m = look(film(tmp_path / "a.avi", lambda i: (320, 150) if i < 60 else (344, 150)), 1.5, 2.5)
    assert .2 < m["landmarks"] < .5 and m["area"]["wide"] > .06 and jl.choose(m, "wide")[0] is None, m


def test_the_cut_slides_to_the_frames_that_match(tmp_path):
    # he sways: at 1.5 s and 2.5 s he is in two places, a few frames away in one
    path = film(tmp_path / "a.avi", lambda i: (320 + 14 * np.sin(i * 2 * np.pi / 33), 150))
    here = look(path, 1.5, 2.5)
    m = look(path, 1.5, 2.5, room0=[1.3, 1.7], room1=[2.3, 2.7], gone=[.8, 1.2])
    assert m["landmarks"] < here["landmarks"] / 2 and 39 <= m["c0"] <= 51 and 69 <= m["c1"] <= 81
    assert m["before"]["landmarks"] == pytest.approx(here["landmarks"], abs=1e-3)
    held = look(path, 1.5, 2.5, room0=[1.5, 1.5], room1=[2.4, 2.6], gone=[.95, 1.05])
    assert held["c0"] == 45 and 28.5 <= held["c1"] - held["c0"] <= 31.5


def test_a_moving_hand_is_seen_and_never_dissolved(tmp_path):
    path = film(tmp_path / "a.avi", lambda i: (320, 150), hand=lambda i: 340 - 8 * (i - 75) if 75 <= i < 100 else 0)
    m = look(path, 1.5, 2.6)
    assert m["hands"] and jl.choose(m, "wide")[0] is None, m


def test_the_picture_lateness_picks_the_frames(tmp_path):
    path = film(tmp_path / "a.avi", lambda i: (320, 150) if i < 80 else (350, 150))
    assert look(path, 1.5, 2.5)["landmarks"] < .01 < .2 < look(path, 1.5, 2.5, late=8)["landmarks"]


def test_no_face_is_said_not_guessed(tmp_path):
    path = film(tmp_path / "a.avi", lambda i: (320, 150)); blind = Drawn(); blind.detect = lambda im: (0, None)
    r = jl.look_at(dict(id=3, video=path, fps=30.0, rate=30.0, late=0, face=[320, 150, 110], picture=[0, 0, 640, 360], c0=1.5, c1=2.5, room0=[1.5, 1.5], room1=[2.5, 2.5], gone=[0, 9]), blind)
    assert r == {"id": 3, "none": "no face was found at the cut"}


# ---- pickups
def test_the_last_whole_reading_is_taken():
    line = "we hold these truths to be".split()
    said = "um we hold these no we hold these truths to be yes we hold these truths to be right".split()
    pairs = pm.best_reading(line, said)
    assert [i for i, _ in pairs] == list(range(6)) and pairs[0][1] == 12
    assert pm.best_reading(line, "nothing of the kind".split()) == []


SR = 16000


def buzz(seconds, seed=0, tilt=0.0):
    rng = np.random.default_rng(seed); n = int(seconds * SR); f = np.fft.rfftfreq(n, 1 / SR); s = np.fft.rfft(rng.normal(0, 1, n))
    s *= 1 / (1 + (f / 800) ** 1.2) * (np.maximum(f, 50) / 1000) ** (tilt / 6.02); x = np.fft.irfft(s, n)
    return (x / x.std() * .05 * (.6 + .4 * np.sin(np.arange(n) / SR * 20))).astype(np.float32)


def test_level_and_tone_are_measured_and_bounded():
    take = buzz(20, 1); spans = [[0, 20]]
    same = pm.sound(take, buzz(5, 2) * .5, SR, spans, [[0, 5]], (8, 12), (0, 5))
    assert abs(same["gain_db"] - 6) < .7 and not same["poor"] and all(abs(g) < 1.5 for _, g in same["eq"]), same
    dull = pm.sound(take, buzz(5, 2, tilt=-3), SR, spans, [[0, 5]], (8, 12), (0, 5))
    eq = dict(dull["eq"]); assert min(eq) and eq[max(eq)] > 2 and eq[min(eq)] < -2 and not dull["poor"], dull
    odd = pm.sound(take, buzz(5, 2, tilt=-12) * .02, SR, spans, [[0, 5]], (8, 12), (0, 5))
    assert len(odd["poor"]) == 2 and odd["gain_db"] == 12.0 and max(abs(g) for _, g in odd["eq"]) <= 6.0, odd
    none = pm.sound(take, buzz(5, 2), SR, spans, [], (8, 12), (0, 5))
    assert none["gain_db"] is None and none["not_measured"]


def room(skin=(200, 160, 140), back=(90, 100, 110), k=(1, 1, 1)):
    im = np.zeros((270, 480, 3), np.float32); im[:] = back; im[60:200, 190:290] = skin
    return np.clip(im * np.array(k), 0, 255).astype(np.uint8), dict(x=190, y=60, w=100, h=140)


def test_color_from_the_face_and_the_background():
    r = pm.color([room()], [room(k=(.9, 1, 1.1))])
    assert r["color"] == pytest.approx([1.111, 1.0, .909], abs=.02) and not r["poor"]
    assert r["color_linear"][0] == pytest.approx(r["color"][0] ** 2.2, abs=.01)
    far = pm.color([room()], [room(k=(.5, .5, .5))]); assert far["color"] == [1.25] * 3 and far["poor"]
    other = pm.color([room()], [room(back=(30, 60, 160))]); assert other["color"] == pytest.approx([1, 1, 1], abs=.01) and other["poor"]
    assert pm.color([room()], [])["not_measured"]


def test_the_head_is_as_large_and_in_the_same_place():
    pic = [0, 0, 1920, 1080]; t, p = [900, 480, 400], [1000, 560, 330]
    r = pm.frame(t, pic, p, pic); assert not r["poor"]
    for shape, sizes in r["frame"].items():
        s, x, y = sizes["wide"]; st, xt, yt = jl.framing(t, "wide", pic, shape)
        assert s * p[2] == pytest.approx(st * t[2], rel=.03)
        assert (p[0] - x) * s == pytest.approx((t[0] - xt) * st, abs=60) and (p[1] - y) * s == pytest.approx((t[1] - yt) * st, abs=35)
    assert pm.frame(t, pic, [300, 200, 620], pic)["poor"]                 # sits too close: it cannot be made smaller


# ---- two recordings
def words_like(seconds, seed):
    rng = np.random.default_rng(seed); n = int(seconds * SR); e = np.repeat(rng.random(int(seconds * 8) + 1) > .4, SR // 8)[:n]
    return rng.normal(0, .1, n) * e, e


def test_the_lag_of_a_second_camera():
    x, e = words_like(100, 1); lag = 1.234
    r = sound_lag(x, x[int(lag * SR):] * .3)
    assert abs(r["lag"] - lag) < .001 and r["by"] == "sound" and abs(r["drift"]) < .002
    b = np.random.default_rng(9).normal(0, .1, len(x)) * e                 # another microphone: other sound, the same moments
    r = sound_lag(x, b[int(lag * SR):]); assert abs(r["lag"] - lag) < .03 and r["by"] == "loudness", r


def test_a_lag_nobody_can_measure_is_not_zero():
    r = sound_lag(words_like(60, 1)[0], words_like(60, 2)[0])
    assert r["lag"] is None and r["map"] == []


def test_a_clock_that_runs_slow_is_seen():
    x = np.convolve(words_like(170, 1)[0], np.ones(40) / 40, "same"); n = len(x); at = np.arange(int(n / 1.0002)) * 1.0002       # 0.2 ms a second
    r = sound_lag(x, np.interp(at, np.arange(n), x)); assert len(r["map"]) == 3 and abs(abs(r["drift"]) - .024) < .004, r


@pytest.mark.parametrize("fps", [23.976, 25, 29.97, 30, 59.94, 60])
def test_an_edge_on_a_frame_is_the_frame_the_editor_takes(fps):
    from true_timing import exact_rate
    f = float(exact_rate(fps))
    for t in np.arange(0, 700, 7.77): assert abs(on_frame(t, fps) * f - round(t * f)) < .035


# ---- figures that chance can make
def test_two_other_microphones_whose_clocks_part_are_followed():
    x, e = words_like(400, 3); n = len(x); at = np.arange(int(n / 1.0002)) * 1.0002                    # 80 ms over the take
    b = np.random.default_rng(9).normal(0, .1, len(at)) * np.interp(at, np.arange(n), e)
    r = sound_lag(x, b); assert r["by"] == "loudness" and r["drift_measured"], r
    assert len(r["map"]) >= 5 and abs(abs(r["drift"]) - .2e-3 * (r["map"][-1][0] - r["map"][0][0])) < .012, r


def test_one_echo_along_the_file_is_no_drift():
    x, _ = words_like(200, 4); b = x.copy(); b[110 * SR:] = np.roll(x, int(.05 * SR))[110 * SR:]       # the last stretch matches 50 ms off
    r = sound_lag(x, b); assert r["drift"] == 0 and len(r["map"]) == 2, r


def test_a_hum_both_microphones_hear_is_no_lag():
    t = np.arange(60 * SR) / SR; hum = .1 * np.sin(2 * np.pi * 60 * t) + .04 * np.sin(2 * np.pi * 120 * t); (x, _), (y, _) = words_like(60, 1), words_like(60, 2)
    r = sound_lag(x + hum, y + np.roll(hum, 37)); assert r["lag"] is None and r["map"] == [], r
    r = sound_lag(x + hum, (x + hum)[SR:]); assert abs(r["lag"] - 1) < .03, r                             # the same words under it are still found


def test_a_drift_that_could_not_be_measured_is_not_called_none():
    x, _ = words_like(30, 5); r = sound_lag(x, x); assert r["lag"] == 0 and r["drift_measured"] is False


GRID = np.arange(-27, 28) / 30


def lips(n, seed, dip=0.0, at=.3):
    """n words of a mouth that opens and shuts as it likes, and shuts `at` seconds from the burst as deep as `dip`"""
    r = np.random.default_rng(seed); c = np.array([np.convolve(r.normal(0, 1, 61), np.ones(7) / 7, "valid") for _ in range(n)]); c = (c - c.mean(1)[:, None]) / c.std(1)[:, None]
    return c - dip * np.exp(-.5 * ((GRID - at) / .05) ** 2)


def test_lips_read_from_noise_are_not_measured():
    said = [lips_say(lips(24, s), GRID) for s in range(60)]
    assert sum(r["depth"] >= 2.5 for r in said) >= 5                       # what was trusted before
    assert sum(r["late"] is not None for r in said) <= 1 and all("reading" in r for r in said)


def test_lips_that_shut_are_read_with_their_sign():
    for at in (.3, -.2): assert abs(lips_say(lips(24, 1, 2.0, at), GRID)["late"] - at - .08) < .04      # behind: +, ahead: -
    assert lips_say(lips(11, 1, 2.0), GRID)["late"] is None and lips_say(lips(5, 1, 2.0), GRID) == {"late": None, "words": 5, "depth": 0.0}
    assert lips_say(lips(24, 1, 3.0, -.8), GRID)["late"] is not None and lips_say(lips(24, 1, 3.0, .86), GRID)["late"] is None      # at the edge: where it is deepest cannot be seen


def test_two_cameras_must_agree():
    assert cameras_say([[.06, .9], [.066, .8], [.062, .7], [.4, .1]]) == {"b_after_a": .062, "windows": 3, "spread": .003}
    assert cameras_say([[.06, .4]] * 3 + [[0, .1]] * 7)["b_after_a"] is None                             # three of ten: chance does that
    assert cameras_say([[.06, .9], [.2, .9], [.4, .9]])["b_after_a"] is None and cameras_say([])["b_after_a"] is None


def test_the_measuring_scripts_keep_no_frames():
    """each frame kept by Blender's editor is a full picture: 7 GB after 19 words of a 1080p take"""
    for name in ("lip_sync.py", "cam_sync.py"): assert "use_cache_raw = sed.use_cache_final = False" in (ENGINE / name).read_text(encoding="utf-8")


def test_a_line_in_another_alphabet_is_found_by_its_words():
    """plan_edit.py's own way to compare words"""
    import re, unicodedata
    line = next(l for l in (ENGINE / "plan_edit.py").read_text(encoding="utf-8").splitlines() if l.startswith("_norm = ")); box = {"re": re, "unicodedata": unicodedata}; exec(line, box); n = box["_norm"]
    said = "Извините, ещё раз. Мы продаём яблоки".split()
    assert pm.best_reading([n(w) for w in "Мы продаём яблоки.".split()], [n(w) for w in said]) == [(0, 3), (1, 4), (2, 5)]
    assert n("Don\u2019t,") == "don't" and n("Café!") == "cafe" and n("...") == ""
