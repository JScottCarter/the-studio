"""Named looks and the recipes of look version 2. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
from pathlib import Path

import numpy as np
import pytest

from studio.jobs import styles
from studio.look import looks, spec

OLD = Path(__file__).resolve().parents[1] / "engines" / "takeeditor" / "looks"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "home with space"))


def test_every_old_style_and_look_is_still_there():
    assert set(looks.STYLES) == set(styles.STYLES) == set(looks.FACE)
    assert set(looks.LOOKS) == {f.stem for f in OLD.glob("*.json")}
    for name in looks.STYLES:
        look = looks.recipe({"Temperature": 5200, "Tint": 4, "Exposure": .3}, "style:" + name.lower())
        assert look == spec.clean(look) and look["Tint"] == 4
        assert not set(looks.STYLES[name]) - set(spec.CONTROLS) - {"Warm"}


def test_the_old_blur_and_corners_of_each_style_are_kept():
    for name, row in styles.RECIPES.items():
        old = dict(zip(styles.FIELDS, row))
        assert looks.STYLES[name]["Background Blur"] == old["Background Blur"]
        assert abs(looks.STYLES[name]["Vignette"] - old["Vignette"]) <= 4 + abs(old["Vignette"]) * .3


def test_no_two_styles_look_the_same():
    grid = np.stack(np.meshgrid(*[np.linspace(.05, .95, 6)] * 3), -1).reshape(-1, 3)
    grid = np.r_[grid, np.repeat(np.linspace(0, 1, 40)[:, None], 3, 1)]
    seen = {n: spec.grade(grid, looks.recipe({}, n)) * 255 for n in looks.STYLES if n != "Custom"}      # Custom starts at Natural
    for a in seen:
        for b in seen:
            if a < b:
                apart = np.abs(seen[a] - seen[b]).mean() + abs(looks.STYLES[a]["Background Blur"] - looks.STYLES[b]["Background Blur"]) * .1
                assert apart > 5, (a, b, apart)


def test_custom_controls_are_kept_in_range():
    base = looks.recipe({}, "Custom")
    look = looks.recipe({}, "Custom", {"Exposure": 9999, "Contrast": -100, "Background Blur": "x", "Clarity": 33})
    assert look["Exposure"] == 2 and look["Contrast"] < -90 and look["Background Blur"] == 50 and look["Clarity"] == 33
    assert looks.recipe({}, "Custom", {"Contrast": 15}) == base


def test_convert_shows_the_same_picture_with_clean_whites():
    greys, skin = np.repeat(np.linspace(.05, .6, 12)[:, None], 3, 1), np.array([[.7, .5, .4], [.45, .29, .2], [.3, .18, .13]])
    for file in OLD.glob("*.json"):
        old = spec.clean(json.loads(file.read_text(encoding="utf-8")))
        new = looks.convert(old)
        kept = {k for k in spec.CONTROLS if k not in looks._MOVES}
        assert all(abs(new[k] - old[k]) < 1 for k in kept)
        for colours in (greys, skin):
            seen = looks._old_curve(spec.colour(spec.tone(colours, old), old)) * 255
            assert np.abs(spec.grade(colours, new) * 255 - seen).mean() < 7, file.stem
        flat = dict(new, Temperature=6500, Tint=0)
        assert spec.grade(np.ones((1, 3)), flat)[0].mean() > .95
        assert spec.grade(np.ones((1, 3)), looks.load(file.stem))[0].max() > .95
    grey = looks.convert({"Saturation": -100, "Contrast": 30})
    assert grey["Saturation"] == -100


def test_the_old_curve_is_the_measured_one():
    # Blender 5.2.3, AgX, neutral sliders, measured Dec 25, 2026
    for given, seen in ((0, 1), (64, 59), (128, 128), (191, 171), (223, 185), (255, 196)):
        assert abs(looks._old_curve(spec.to_linear(np.full((1, 3), given / 255)))[0, 1] * 255 - seen) < 4


def test_own_looks_are_saved_found_and_removed():
    assert looks.names() == list(looks.LOOKS)
    name = looks.save("  Tuesday: my / look?  ", {"Contrast": 500, "Clarity": 9, "Nonsense": 1})
    assert name == "Tuesday: my / look?" and looks.names()[-1] == name
    assert looks.load(name) == spec.clean({"Contrast": 100, "Clarity": 9})
    looks.save("TUESDAY: my / look?", {"Clarity": 1})      # one file on Windows, so one look everywhere
    assert looks.own() == ["TUESDAY: my / look?"] and looks.load(name)["Clarity"] == 1
    assert looks.delete(name) and not looks.delete(name) and looks.own() == []
    with pytest.raises(LookupError): looks.load(name)


@pytest.mark.parametrize("name", ["CON", "nul", "..\\..\\evil", "../evil", "a" * 300, "Büro früh", "дом", "trailing. ", "🎬", "50% <b>", "a\nb"])
def test_any_name_makes_a_file_windows_accepts(name):
    kept = looks.save(name, {"Clarity": 7})
    assert looks.own() == [kept] and looks.load(name)["Clarity"] == 7
    file, = looks.folder().iterdir()
    assert file.name.isascii() and not set(file.name) & set('<>:"/\\|?*') and len(file.name) < 80 and file.stem[-1] not in ". "


def test_names_that_are_taken_or_empty_are_refused():
    for name in ("", "  ", "none", "style:mine", "Office", "natural", "Dramatic"):
        with pytest.raises(ValueError): looks.save(name, {})
    with pytest.raises(ValueError): looks.delete("office")


def test_a_damaged_file_is_left_out_with_a_note():
    looks.save("Good", {"Clarity": 3})
    for n, text in enumerate(('{"look_version": 2, "na', "[]", '{"look_version": 2, "name": 5, "settings": {}}', '{"a": 1}', "\x00\x01", '{"look_version": 2, "name": "x", "settings": 3}')):
        (looks.folder() / f"bad{n}.json").write_text(text, encoding="utf-8")
    (looks.folder() / "bad9.json").write_bytes(b"\xff\xfe\xfa")
    notes = []
    assert looks.own(notes.append) == ["Good"] and len(notes) == 7 and "bad0.json" in notes[0]
    file = looks._file("Good")
    file.write_text("{", encoding="utf-8")
    with pytest.raises(LookupError, match="could not be read"): looks.load("Good")


def test_a_look_from_the_old_program_is_converted_when_it_is_read():
    folder = looks.folder(); folder.mkdir(parents=True)
    old = json.loads((OLD / "evening.json").read_text(encoding="utf-8"))
    (folder / "my evening.json").write_text(json.dumps(old), encoding="utf-8-sig")
    assert looks.own() == ["my evening"] and looks.load("My Evening") == spec.clean(looks.convert(old))


def test_an_old_look_is_converted_once_until_its_file_changes(monkeypatch):
    folder = looks.folder(); folder.mkdir(parents=True); file = folder / "mine.json"; file.write_text('{"Clarity": 9}')
    done, real = [], looks.convert
    monkeypatch.setattr(looks, "convert", lambda old: done.append(1) or real(old))
    looks.own(); looks.load("mine")["Clarity"] = 50; looks.names()
    assert len(done) == 1 and looks.load("mine")["Clarity"] == 9
    file.write_text('{"Clarity": 12}'); assert looks.load("mine")["Clarity"] == 12 and len(done) == 2


def test_one_of_your_own_with_the_name_of_a_shipped_one_is_yours():
    folder = looks.folder(); folder.mkdir(parents=True)
    (folder / "office.json").write_text(json.dumps({"Clarity": 9}), encoding="utf-8")
    assert looks.load("saved:office")["Clarity"] == 9 and looks.load("office") == spec.clean(looks.LOOKS["office"])
    assert looks.delete("saved:office") and not looks.delete("saved:office")
    with pytest.raises(LookupError): looks.load("saved:office")


def test_a_saved_look_keeps_the_light_of_its_style():
    looks.save("Mine", {}, "glamour"); looks.save("Yours", {}); looks._file("Bad").write_text("[]")
    assert [looks.light(x) for x in ("saved:mine", "saved:Yours", "saved:gone", "saved:Bad", "style:dramatic", "style:natural", "none", "glamour")] == \
        ["glamour", "", "", "", "dramatic", "", "", ""]


def test_resolve_takes_every_form_of_look():
    for nothing in (None, "", "none", "None"): assert looks.resolve(nothing, None) == (None, [])
    assert looks.resolve({"Contrast": 7}, None)[0]["Contrast"] == 7
    assert looks.resolve("evening", None)[0] == looks.load("evening")
    looks.save("Mine", {"Clarity": 4})
    assert looks.resolve("mine", None)[0]["Clarity"] == 4
    assert looks.resolve("saved:Mine", None) == ({**spec.clean({}), "Clarity": 4}, ["Using the look Mine as it is."])
    with pytest.raises(LookupError): looks.resolve("gone", None)
    with pytest.raises(ValueError): looks.resolve("style:gone", None)
