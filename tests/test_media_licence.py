"""The exact list of licences: real labels of the libraries and of music sites, and none accepted by mistake.
SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import sys

import pytest

ENGINES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engines", "takeeditor")
sys.path.insert(0, ENGINES)
import media_licence as M  # noqa: E402

CC = "https://creativecommons.org/licenses/"
GOOD = [
    ("cc0", "CC0", "http://creativecommons.org/publicdomain/zero/1.0/deed.en", "cc0"),
    ("pd", "Public domain", "", "pd"), ("pd", "Public domain", None, "pd"), ("PD", "Public Domain", "", "pd"),
    ("pd", "Public domain", "https://creativecommons.org/publicdomain/mark/1.0/deed.en", "pd"),
    ("cc-by-4.0", "CC BY 4.0", CC + "by/4.0", "cc-by-4.0"), ("cc-by-3.0", "CC BY 3.0", CC + "by/3.0", "cc-by-3.0"),
    ("cc-by-2.0", "CC BY 2.0", CC + "by/2.0", "cc-by-2.0"), ("cc-by-2.5", "CC BY 2.5", CC + "by/2.5", "cc-by-2.5"),
    ("cc-by-1.0", "CC BY 1.0", CC + "by/1.0", "cc-by-1.0"), ("cc-by-3.0-br", "CC BY 3.0 br", CC + "by/3.0/br/deed.en", "cc-by-3.0"),
    ("cc-by-3.0-igo", "CC BY 3.0 igo", CC + "by/3.0/igo/", "cc-by-3.0"), ("cc-by-2.1-jp", "CC BY 2.1 jp", CC + "by/2.1/jp/deed.en", "cc-by-2.1"),
    ("cc-by-sa-4.0", "CC BY-SA 4.0", CC + "by-sa/4.0", "cc-by-sa-4.0"), ("cc-by-sa-3.0", "CC BY-SA 3.0", "http://creativecommons.org/licenses/by-sa/3.0/", "cc-by-sa-3.0"),
    ("cc-by-sa-3.0-de", "CC BY-SA 3.0 de", CC + "by-sa/3.0/de/deed.en", "cc-by-sa-3.0"), ("cc-by-sa-2.0", "CC BY-SA 2.0", CC + "by-sa/2.0", "cc-by-sa-2.0"),
    ("cc-by-sa-2.5", "CC BY-SA 2.5", CC + "by-sa/2.5", "cc-by-sa-2.5"), ("cc-by-sa-1.0", "CC BY-SA 1.0", "//creativecommons.org/licenses/by-sa/1.0/legalcode", "cc-by-sa-1.0"),
]
BAD = [
    ("cc-by-nc-4.0", "CC BY-NC 4.0", ""), ("cc-by-nd-4.0", "CC BY-ND 4.0", ""), ("cc-by-nc-sa-3.0", "CC BY-NC-SA 3.0", ""), ("by-nc_4.0", "CC BY 4.0", ""),
    ("cc-by-4.0", "CC BY-NC 4.0", ""), ("cc-by-4.0", "CC BY 4.0", CC + "by-nc/4.0/"), ("cc-by-4.0", "CC BY 3.0", ""), ("cc-by-4.0", "CC BY-SA 4.0", ""),
    ("cc-by-3.0-de", "CC BY 3.0", ""), ("cc-by-3.0-xx", "CC BY 3.0 xx", ""), ("cc-by-5.0", "CC BY 5.0", ""), ("cc-by-2.1", "CC BY 2.1", ""), ("cc-by", "CC BY", ""),
    ("cc-by-sa-4.0,3.0,2.5,2.0,1.0", "CC BY-SA 4.0,3.0,2.5,2.0,1.0", ""),
    ("pd", "Not public domain outside the US", ""), ("pd", "Public domain in the United States only", ""), ("", "Public domain", ""), ("pd", "", ""), (None, None, None),
    ("pd-old", "Public domain", ""), ("pd", "Public domain", CC + "by/4.0/"), ("cc0", "Public domain", ""), ("cc0", "CC0", "https://example.org/publicdomain/zero/1.0/"),
    ("gfdl", "GFDL", ""), ("fal", "FAL", ""), ("attribution", "Attribution", ""), ("copyrighted free use", "Copyrighted free use", ""), ("no restrictions", "No restrictions", ""),
    ("ogl-3", "OGL 3", ""), ("own", "My own work", ""), ("nasa", "NASA media, not copyrighted", ""), ("permission", "I have written permission", ""),
    ("loc-none-known", "No known restrictions on publication", ""), ("fairuse", "Fair use", ""), ("mit", "MIT", ""),
]


@pytest.mark.parametrize("code,name,url,want", GOOD)
def test_a_real_label_is_known(code, name, url, want):
    got, why = M.picture(code, name, url, with_credit=True, share_alike=True)
    assert why is None and got["id"] == want


@pytest.mark.parametrize("code,name,url", BAD)
def test_any_other_label_is_refused_with_a_reason(code, name, url):
    got, why = M.picture(code, name, url, with_credit=True, share_alike=True)
    assert got is None and why


def test_a_licence_with_a_duty_needs_the_persons_yes():
    assert M.picture("cc-by-4.0", "CC BY 4.0")[0] is None and M.picture("cc-by-4.0", "CC BY 4.0", share_alike=True)[0] is None
    assert "credit" in M.picture("cc-by-4.0", "CC BY 4.0")[1]
    assert M.picture("cc-by-sa-4.0", "CC BY-SA 4.0", with_credit=True)[0] is None
    assert M.picture("cc0", "CC0")[0]["credit"] is False


@pytest.mark.parametrize("said", [
    ["No known restrictions on publication."], ["No known restrictions on publication"],
    ["No known restrictions on publication. For information see \"George Grantham Bain Collection - Rights and Restrictions Information\" https://www.loc.gov/rr/print/res/274_bain.html"],
    ["No known restrictions on publication. For information, see U.S. Farm Security Administration/Office of War Information Black & White Photographs, https://www.loc.gov/rr/print/res/071_fsab.html",
     "No known restrictions on publication."],
    ["<p>No known restrictions on publication.</p>"]])
def test_the_library_of_congress_says_it(said):
    assert M.loc(said)[0]["id"] == "loc-none-known"


@pytest.mark.parametrize("said", [
    [], [""], ["Publication may be restricted. For information see https://www.loc.gov/rr/print/res/123.html"], ["No known restrictions on publication in the U.S. Use elsewhere may be restricted by other countries' laws."],
    ["No known restrictions on publication.", "Rights status not evaluated."], ["No known restrictions on publication. Permission of the family is needed."],
    ["No known restrictions on images made by the U.S. Government; images copied from other sources may be restricted."], ["No known restrictions on publication before 1950."],
    ["No known restrictions on publication. For information see below; not for sale https://www.loc.gov/x"], ["No known restrictions on publication. For information see https://example.org/x"],
    ["No known restrictions on publication. For information see Rights reserved by the family. Commercial use prohibited https://www.loc.gov/x"],
    ["No known restrictions on publication. For information see a fee is due for commercial use, https://www.loc.gov/x"],
    ["There are no known restrictions on publication except for the cover."]])
def test_the_library_of_congress_says_something_else(said):
    got, why = M.loc(said)
    assert got is None and why


@pytest.mark.parametrize("text,want", [("CC0 1.0", "cc0"), ("CC0", "cc0"), ("Public domain", "pd"), ("CC BY 4.0", "cc-by-4.0"), ("cc by 3.0", "cc-by-3.0"),
                                       ("Creative Commons Attribution 4.0 International", "cc-by-4.0"), ("My own work", "own"), ("I have written permission", "permission"),
                                       ("YouTube Audio Library License, for YouTube only", "youtube-audio-library")])
def test_a_note_beside_a_track(text, want):
    assert M.music(text)[0]["id"] == want


@pytest.mark.parametrize("text", ["", None, "I don't know", "Free for personal use only, no commercial use", "royalty free", "CC BY-NC 4.0", "CC BY-ND 4.0", "CC BY-SA 4.0", "CC BY", "not CC0", "CC0 1.0 maybe",
                                  "Not public domain outside the US", "copyright", "Pixabay", "YouTube", "by-nc_4.0", "No known restrictions on publication", "NASA media, not copyrighted"])
def test_a_note_that_is_refused(text):
    got, why = M.music(text)
    assert got is None and why


def test_the_list_itself():
    rows = M.licences()
    assert len({r["id"] for r in rows}) == len(rows) and len({r["name"] for r in rows}) == len(rows)
    for r in rows:
        assert not (r["music"] and r["share_alike"]) and not any(w in r["id"] for w in ("nc", "nd"))
        assert r["url"].startswith("https://") or r["id"] in ("own", "permission")
