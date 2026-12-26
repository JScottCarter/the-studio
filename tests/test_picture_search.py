"""broll_find.py against stand-in libraries: nothing here goes on the internet.
SPDX-License-Identifier: GPL-3.0-or-later

The answers have the form the libraries' own pages describe. They are written by hand, not recorded."""
import email.message
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

ENGINES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engines", "takeeditor")
sys.path.insert(0, ENGINES)
import broll_find as F  # noqa: E402

JPG = b"\xff\xd8\xff" + b"0" * 900


def commons_page(i, code="pd", name="Public domain", title="Lincoln %d", w=3000, **meta):
    more = {k: {"value": v} for k, v in dict({"License": code, "LicenseShortName": name, "Artist": "<a href='x'>A. Gardner</a>"}, **meta).items()}
    return {"pageid": i, "index": i, "all_categories": ["CC-BY-4.0" if code.startswith("cc-by") else "PD-old-100"], "categories": [{"ns": 14, "title": "Category:" + ("CC-BY-4.0" if code.startswith("cc-by") else "PD-old-100")}], "title": "File:" + (title % i if "%" in title else title) + ".jpg",
            "imageinfo": [{"mime": "image/jpeg", "width": w, "height": 2000, "url": "https://upload.wikimedia.org/a/%d.jpg" % i, "thumburl": "https://upload.wikimedia.org/a/330px-%d.jpg" % i,
                           "descriptionurl": "https://commons.wikimedia.org/wiki/File:%d" % i, "extmetadata": more}]}


def loc_item(advisory="No known restrictions on publication.", **item):
    f = lambda w: {"url": "https://tile.loc.gov/x_%d.jpg" % w, "mimetype": "image/jpeg", "width": w, "height": w // 2}
    return {"item": dict({"title": "Gettysburg", "rights_advisory": [advisory], "contributor_names": ["O'Sullivan, T."]}, **item), "resources": [{"files": [[f(150), f(1024), {"url": "https://tile.loc.gov/x.tif", "mimetype": "image/tiff"}, f(6000), f(3600)]]}]}


def nasa_item(i="PIA1", **data):
    return {"data": [dict({"nasa_id": i, "title": "Earth", "center": "JPL", "media_type": "image", "description": "The Earth."}, **data)], "links": [{"href": "https://images-assets.nasa.gov/image/%s/%s~thumb.jpg" % (i, i), "rel": "preview"}]}


class Net:
    """the libraries: `pages` is a list of (words in the address, answer); an answer is a dict, bytes, an error or a function"""
    def __init__(self): self.asked, self.agents, self.pages, self.slept = [], [], [], []

    def __call__(self, request):
        url = request.full_url; self.asked.append(url); self.agents.append(request.get_header("User-agent"))
        for word, answer in self.pages:
            if word in url:
                if callable(answer): answer = answer(url)
                if isinstance(answer, Exception): raise answer
                return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())
        if re.search(r"\.(jpe?g|png)$", url): return io.BytesIO(JPG)
        raise urllib.error.URLError("no such place: " + url)


def error(code, **headers):
    h = email.message.Message()
    for k, v in headers.items(): h[k.replace("_", "-")] = v
    return urllib.error.HTTPError("https://x", code, "no", h, None)


@pytest.fixture
def net(monkeypatch, tmp_path):
    n = Net(); now = n.now = [1e9]
    def sleep(s): n.slept.append(s); now[0] += s
    monkeypatch.setattr(F, "opener", n); monkeypatch.setattr(F, "sleep", sleep); monkeypatch.setattr(F, "now", lambda: now[0]); monkeypatch.setattr(F, "OFF", {}); monkeypatch.setattr(F, "LAST", {}); monkeypatch.setattr(F, "BAD", {}); monkeypatch.setattr(F, "MEMORY", str(tmp_path / "libraries.json"))
    return n


@pytest.fixture
def edit(tmp_path):
    e = tmp_path / "edit_v001"; (e / "_build").mkdir(parents=True); (e / "broll").mkdir()
    (e / "_build" / "t_16x9_segs.json").write_text(json.dumps({"version": 2, "rate": [30, 1], "total_frames": 1800, "captions": {"burned": False, "cues": [
        {"t0": t, "t1": t + 4, "lines": ["caption at %d" % t]} for t in range(0, 60, 4)]}}))
    return e


def search_file(edit, *moments, **more):
    rows = [dict({"t0": 8.0, "t1": 12.0, "line": "a line", "show": "Lincoln", "queries": ["Lincoln portrait"], "libraries": ["commons"]}, **m) for m in moments or [{}]]
    (edit / "broll" / "search.json").write_text(json.dumps(dict({"version": 2, "video": "t_16x9", "with_credit": False, "share_alike": False, "moments": rows}, **more)))


def run(edit, *args): F.main([str(edit), "--video", "t_16x9", *args])
def result(edit): return json.loads((edit / "broll" / "broll.json").read_text(encoding="utf-8"))
def commons(*pages): return {"batchcomplete": True, "query": {"pages": list(pages)}}
def fresh(net): F.OFF.clear(); F.LAST.clear(); F.BAD.clear(); net.now[0] += 1e5; net.asked.clear(); net.slept.clear()


def test_the_question_sends_nothing(edit, net, capsys):
    run(edit, "--ai", "manual")
    assert "nothing was sent. Paste" in capsys.readouterr().out and not net.asked
    text = (edit / "broll" / "PASTE_broll.md").read_text(encoding="utf-8")
    assert "Length: 60.0 s" in text and "caption at 56" in text


def test_a_sentence_heard_again_and_again_is_asked_once(edit, net, capsys, monkeypatch):
    cues = [(k * 2.0, k * 2.0 + 1.9, x) for k, x in enumerate(["Hello", "See you", "next time"] + ["See you", "next time"] * 9 + ["Lincoln"])]
    monkeypatch.setattr(F, "talk", lambda *a, **k: (cues, 60.0)); run(edit, "--ai", "manual")
    text = (edit / "broll" / "PASTE_broll.md").read_text(encoding="utf-8"); assert text.count("See you") == 1 and text.count("next time") == 1 and "Lincoln\n" in text


def test_the_plan_keeps_the_rules(edit, net, capsys):
    m = lambda t0, t1, **k: dict({"t0": t0, "t1": t1, "show": "a thing", "queries": ["a  thing"], "libraries": ["archive", "loc"]}, **k)
    (edit / "broll" / "moments.json").write_text(json.dumps({"note": "n", "moments": [
        m(8.3, 15.7), m(17, 21), m(1, 6), m(24, 25), m(28, 32, queries=[]), m(36, 52), m(52, 60), {"t0": "x"}, m(40, None), 7]}))
    run(edit, "--plan", "--with-credit"); out = capsys.readouterr().out
    d = json.loads((edit / "broll" / "search.json").read_text())
    assert [(x["t0"], x["t1"]) for x in d["moments"]] == [(8, 16), (36, 46)] and d["with_credit"] and not d["share_alike"]
    assert d["moments"][0]["libraries"] == ["loc"] and d["moments"][0]["queries"] == ["a thing"]
    for why in ("starts under 4 s", "first 5 s", "under 2 s", "no search words", "last 5 s", "from when to when"): assert why in out
    assert "BROLL planned 2 moment(s)" in out and not net.asked


def test_a_damaged_reply_is_said(edit, net):
    (edit / "broll" / "moments.json").write_text("sorry, no")
    with pytest.raises(SystemExit, match="could not be read"): run(edit, "--plan")


def test_commons_keeps_only_what_may_be_used(edit, net, capsys):
    net.pages = [("api.php", commons(commons_page(1), commons_page(2, "cc-by-4.0", "CC BY 4.0"), commons_page(3, "cc-by-nc-4.0", "CC BY-NC 4.0"), commons_page(4, w=300) | {}, commons_page(5, NonFree="true"),
                                     commons_page(6, Copyrighted="True"), commons_page(7, Restrictions="personality|trademarked")))]
    net.pages[0][1]["query"]["pages"][3]["imageinfo"][0]["height"] = 300
    search_file(edit); run(edit, "--search"); m = result(edit)["moments"][0]
    assert m["id"] == "m8000_12000" and [c["title"] for c in m["candidates"]] == ["Lincoln 1", "Lincoln 7"] and not m["problems"]
    c = m["candidates"][0]
    assert c["by"] == "A. Gardner" and c["licence"] == "pd" and c["evidence"]["License"] == "pd" and "thumb" not in c and re.fullmatch(r"\w{1,120}", c["id"], re.A)
    assert (edit / "broll" / c["thumb_file"]).read_bytes() == JPG and len(m["candidates"][1]["warnings"]) == 2
    out = capsys.readouterr().out
    assert 'BROLL searching commons for "Lincoln portrait"' in out and 'BROLL found 2 picture(s) for "Lincoln" (1/1)' in out and "BROLL total 1 moment(s), 2 picture(s)" in out
    sent = urllib.parse.parse_qs(urllib.parse.urlsplit(net.asked[0]).query)
    assert sent["gsrsearch"] == ["Lincoln portrait filetype:bitmap"] and "haslicense" in net.asked[1]          # too few: once more for the free ones
    assert set(net.agents) == {F.AGENT}


def test_a_credit_licence_is_used_only_when_allowed_and_its_maker_is_named(edit, net):
    net.pages = [("api.php", commons(commons_page(1, "cc-by-4.0", "CC BY 4.0", LicenseUrl="https://creativecommons.org/licenses/by/4.0"), commons_page(2, "cc-by-sa-4.0", "CC BY-SA 4.0"),
                                     commons_page(3, "cc-by-4.0", "CC BY 4.0", Artist=""), commons_page(4, "cc-by-4.0", "CC BY 4.0", Attribution="Photo: B. Miller")))]
    search_file(edit); run(edit, "--search"); m = result(edit)["moments"][0]
    assert not m["candidates"] and "none with a license you allowed" in m["problems"][0]
    search_file(edit, with_credit=True); run(edit, "--search"); m = result(edit)["moments"][0]
    assert [c["title"] for c in m["candidates"]] == ["Lincoln 1", "Lincoln 4"] and m["candidates"][1]["credit"] == "Photo: B. Miller" and m["candidates"][0]["credit_needed"]
    search_file(edit, with_credit=True, share_alike=True); run(edit, "--search")
    assert any("Share-alike" in w for c in result(edit)["moments"][0]["candidates"] for w in c["warnings"])


def test_a_library_that_fails_is_never_no_pictures(edit, net, capsys):
    net.pages = [("commons", urllib.error.URLError("no internet"))]
    search_file(edit, {"queries": ["one", "two"]}); run(edit, "--search")
    assert "could not be reached" in result(edit)["moments"][0]["problems"][0] and len(net.asked) == 2          # tried twice, then left alone
    assert "BROLL problem: Wikimedia Commons could not be reached" in capsys.readouterr().out


@pytest.mark.parametrize("answer", [b"<html>", {"error": {"code": "x", "info": "busy"}}, error(500), []])
def test_an_answer_that_cannot_be_used_is_said(edit, net, answer):
    net.pages = [("commons", answer)]; search_file(edit); run(edit, "--search")
    assert len(result(edit)["moments"][0]["problems"]) == 1


def test_a_failed_search_takes_nothing_away_and_a_new_one_adds(edit, net):
    net.pages = [("api.php", commons(commons_page(1)))]
    search_file(edit); run(edit, "--search")
    search_file(edit, {"t0": 20.0, "t1": 24.0}); run(edit, "--search")
    assert [m["t0"] for m in result(edit)["moments"]] == [8, 20]
    net.pages = [("commons", error(429))]
    search_file(edit, {"t0": 8.02}); run(edit, "--search"); m = result(edit)["moments"]
    assert len(m) == 2 and len(m[0]["candidates"]) == 1 and "limits how often" in m[0]["problems"][0]


def test_a_library_that_asks_to_wait_is_obeyed(edit, net):
    answers = [error(429, Retry_After="7"), commons(commons_page(1))]
    net.pages = [("api.php", lambda url: answers.pop(0) if len(answers) > 1 else answers[0])]
    search_file(edit); run(edit, "--search")
    assert 7 in net.slept and result(edit)["moments"][0]["candidates"]
    net.pages = [("api.php", error(429, Retry_After="600"))]; fresh(net)
    search_file(edit, {"queries": ["a", "b"]}); run(edit, "--search")
    assert not net.slept and len(net.asked) == 1 and "10 minutes" in result(edit)["moments"][0]["problems"][0]
    F.OFF.clear(); net.asked.clear(); run(edit, "--search")                             # the next job, too, leaves it alone
    assert not net.asked and "in 10 minutes" in result(edit)["moments"][0]["problems"][0]
    fresh(net); net.pages = [("api.php", commons(commons_page(1)))]; run(edit, "--search")
    assert not result(edit)["moments"][0]["problems"]


def test_a_search_that_is_too_busy_is_asked_again(edit, net):
    found = commons(*[commons_page(i, title="Lincoln portrait %d") for i in range(1, 8)]); plain = "gsrqdprofile=perfield_builder"
    # its plain search answers at once when its search among files is full, and is asked first for a while
    net.pages = [(plain, found), ("api.php", busy)]; search_file(edit, {"queries": ["Lincoln", "Lincoln portrait"]}); run(edit, "--search"); m = result(edit)["moments"][0]
    asks = [plain in u for u in net.asked if "api.php" in u]
    assert m["candidates"] and not m["problems"] and asks == [False, True, True] and max(net.slept) <= F.COMMONS_GAP
    # both are full: a pause, then both again
    fresh(net); answers = [busy, busy, busy, busy, found]
    net.pages = [("api.php", lambda url: answers.pop(0) if len(answers) > 1 else answers[0])]
    search_file(edit); run(edit, "--search"); m = result(edit)["moments"][0]
    assert m["candidates"] and not m["problems"] and [s for s in net.slept if s >= 5] == list(F.BUSY)
    fresh(net); net.pages = [("api.php", busy)]; run(edit, "--search")
    assert len(net.asked) == 6 and result(edit)["moments"][0]["problems"][0] == "Wikimedia Commons is too busy to search just now. Search again in a few minutes."


busy = {"error": {"code": "cirrussearch-too-busy-error", "info": "Search is currently too busy. Please try again later."}}


def test_a_full_commons_is_not_waited_for_again_and_again(edit, net):
    net.pages = [("api.php", busy)]; search_file(edit, {"queries": ["a", "b", "c", "d"]}); run(edit, "--search")
    assert len(net.asked) == 6 + 6 + 2 + 2 and [s for s in net.slept if s >= 5] == list(F.BUSY) * 2


def test_its_first_search_comes_first_again_after_a_minute(edit, net):
    plain = "gsrqdprofile=perfield_builder"; answers = [busy]
    net.pages = [(plain, commons()), ("api.php", lambda url: answers.pop() if answers else commons())]
    search_file(edit, {"queries": [str(i) for i in range(12)]}); run(edit, "--search"); asks = [plain in u for u in net.asked]
    assert asks[:2] == [False, True] and all(asks[1:4]) and not any(asks[8:])


def test_an_other_search_that_is_gone_costs_nothing(edit, net):
    plain = "gsrqdprofile=perfield_builder"; answers = [busy]; found = commons(*[commons_page(i, title="Lincoln portrait %d") for i in range(1, 8)])
    net.pages = [(plain, {"error": {"code": "badvalue", "info": "Unrecognized value for parameter"}}), ("api.php", lambda url: answers.pop() if answers else found)]
    search_file(edit, {"queries": ["Lincoln", "Lincoln portrait"]}); run(edit, "--search"); m = result(edit)["moments"][0]
    assert m["candidates"] and not m["problems"] and sum(plain in u for u in net.asked) == 1


def test_commons_is_not_asked_faster_than_it_allows(edit, net):
    net.pages = [("api.php", commons())]; search_file(edit, {"queries": ["a", "b", "c"]}); run(edit, "--search")
    assert len(net.asked) == 6 and sum(net.slept) >= 5 * F.COMMONS_GAP


def test_commons_gets_a_longer_rest_after_a_slow_answer(edit, net):
    ends = []
    def slow(url):
        if ends: assert net.now[0] - ends[-1] >= 5
        net.now[0] += 3; ends.append(net.now[0])
        return commons()
    net.pages = [("api.php", slow)]; search_file(edit, {"queries": ["a", "b", "c"]}); run(edit, "--search")
    assert len(ends) == 6 and not result(edit)["moments"][0]["problems"]


def found_as(title, words="", groups="", date="", w=4000, h=3000, i=[0]):
    i[0] += 1
    return {"id": "commons_%d" % i[0], "source": "commons", "title": title, "w": w, "h": h, "about": {"words": words, "groups": groups, "date": date}}


def test_the_order_of_what_was_found():
    """What Commons gave on Dec 26, 2026 for the cemetery of Gettysburg, shortened. Sorted by the words in the title, the graves of
    baseball players at Arlington came first."""
    queries = ["Gettysburg National Cemetery graves", "Gettysburg Soldiers National Cemetery", "Gettysburg cemetery 1865"]
    base = "Gravesites of Figures Associated with Major League Baseball at Arlington National Cemetery %d"
    cannon = "Cannon and carriage reinstalled at the gravesite of Maj. Gen. Wallace Fitz Randolph in Arlington National Cemetery %d"
    a = [found_as("Bachelder Gettysburg Battlefield", groups="Bird's eye view maps of the Battle of Gettysburg"), found_as(base % 1, "Abner Doubleday fought at Gettysburg", "Graves at Arlington National Cemetery", "2025-03-01"),
         found_as(base % 2, "Abner Doubleday fought at Gettysburg", "Graves at Arlington National Cemetery", "2025-03-01"), found_as(cannon % 1, "employees of Gettysburg National Military Park"),
         found_as("Graves of Unknown Soldiers - Gettysburg National Cemetery", date="2008-05-01"), found_as("Section of unknown graves, Nat. Cemetery, by Tipton, William H.", groups="Gettysburg National Cemetery", date="1865")]
    b = [found_as("Dedication of monument at Gettysburg cemetery LCCN2012647713", date="1865"), found_as("Dedication of monument at Gettysburg cemetery LCCN2012647713", date="1865")]
    main = F.subject(queries); assert main == {"gettysburg"}
    good, rest = F.order([F.rank(a, queries[0], queries), F.rank(b, queries[2], queries)], main); names = [c["title"].split()[0] for c in good]
    assert names == ["Section", "Dedication", "Graves", "Bachelder"] and len(rest) == 4 and "Dedication" in rest[0]["title"]


def test_one_photograph_under_two_names_comes_last(edit, net):
    import cv2, numpy as np
    rng = np.random.default_rng(3); a, b = (cv2.resize(rng.integers(0, 255, (6, 8), np.uint8), (330, 250), interpolation=cv2.INTER_CUBIC) for _ in "ab")
    jpg = lambda p, q=90: cv2.imencode(".jpg", p, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()
    net.pages = [("330px-1", jpg(a)), ("330px-2", jpg(cv2.resize(a, (300, 228)) // 2 + 60, 60)), ("330px-3", jpg(b)), ("api.php", commons(*[commons_page(i, title=t) for i, t in ((1, "Lincoln at Antietam%d"), (2, "Lincoln and generals%d"), (3, "Lincoln seated%d"))]))]
    search_file(edit, {"queries": ["Lincoln"]}); run(edit, "--search")
    assert [c["title"][:-1] for c in result(edit)["moments"][0]["candidates"]] == ["Lincoln at Antietam", "Lincoln seated", "Lincoln and generals"]


def test_a_picture_an_ai_made_comes_last():
    real, fake = found_as("Lincoln 1847"), found_as("Lincoln 1846 47 interpreted Gemini"); assert F.order([[fake, real]], set()) == ([real], [fake])
    assert F.made_by_machine(found_as("Lincoln", groups="AI-generated images")) and not F.made_by_machine(found_as("Gemini 7 seen by Gemini 6", "Made by NASA in the Gemini program"))


def test_the_librarys_own_order_counts_when_the_words_are_equal():
    same = [found_as("Lincoln at the White House %s" % x) for x in ("a", "b", "c")]
    assert F.rank(same, "Lincoln White House") == same and F.subject(["Lincoln"]) == set()
    assert F.subject(["Abraham Lincoln portrait 1863", "Abraham Lincoln Portrait"]) == {"abraham", "lincoln"} and F.subject(["old ship", "old harbor"]) == set() == F.subject(["Abraham Lincoln portrait", "Frederick Douglass portrait"])


def test_doubtful_pictures_take_turns_and_a_name_nobody_writes_proves_nothing():
    lists = [[found_as("Track %d" % i) for i in range(5)], [found_as("Rail %d" % i) for i in range(5)]]
    assert [c["title"] for c in F.order(lists, {"zug"})[0]][:4] == ["Track 0", "Rail 0", "Track 1", "Rail 1"]
    good, rest = F.order([[found_as("Zug")] + lists[0], lists[1]], {"zug"})
    assert len(good) == 1 and [c["title"] for c in rest][:5] == ["Rail 0", "Rail 1", "Track 0", "Rail 2", "Track 1"]
    lincoln = found_as("亚伯拉罕·林肯肖像"); other = found_as("葛底斯堡")
    assert F.subject(["林肯 肖像", "林肯"]) == {"林肯"} and F.order([[other, lincoln]], {"林肯"})[0] == [lincoln]
    assert not F.is_of(found_as("A cat", groups="Images from the Library of Congress"), F.subject(["Library of Congress reading room", "Library of Congress"]))


def test_a_map_and_a_small_picture_move_back():
    a, b, c = found_as("Gettysburg map"), found_as("Gettysburg view", w=900, h=700), found_as("Gettysburg town")
    assert F.rank([a, b, c], "Gettysburg")[0] == c and F.rank([a, c], "Gettysburg map")[0] == a


def test_two_files_of_one_picture():
    twin = lambda a, b, s=(4000, 3000), t=(4000, 3000): F.twin(F.name_of(found_as(a, w=s[0], h=s[1])), F.name_of(found_as(b, w=t[0], h=t[1])))
    assert twin("Lincoln's address at the dedication of the Gettysburg National Cemetery LCCN2003674438 (cropped)", "Lincoln's address at the dedication of the Gettysburg National Cemetery LCCN2003674438")
    assert twin("Abraham Lincoln LCCN2009630694", "Abraham Lincoln LCCN2009630694") and not twin("Abraham Lincoln LCCN2009630694", "Abraham Lincoln LCCN2017659620", t=(900, 1200))
    assert not twin("Gettysburg National Military Park Devil's Den (3440786743)", "Gettysburg National Military Park Devil's Den (3440786751)")
    assert not twin("Harpers Weekly Gettysburg battle report (page 1)", "Harpers Weekly Gettysburg battle report (page 2)")
    assert not twin("Gettysburg Little Round Top looking north from summit", "Gettysburg Little Round Top looking south from summit")
    assert twin("Harvest of death, Gettysburg, July 1863", "A Harvest of Death Gettysburg July 1863", t=(2000, 1500)) and not twin("Harvest of death, Gettysburg, July 1863", "Harvest of death Gettysburg July 1863", t=(1500, 2000))
    assert not twin("Harvest of death, Gettysburg, July 1863", "Dead at the edge of the Rose woods, Gettysburg, July 1863")


@pytest.mark.parametrize("answer", [error(520), error(503), OSError("timed out")])
def test_a_library_of_congress_that_is_down_costs_one_question(edit, net, answer, capsys):
    many = commons(*[commons_page(i, title=t + "%d") for i, t in enumerate(("Lincoln", "Lincoln seated", "Lincoln at Antietam", "Lincoln reading", "Lincoln statue", "Lincoln family", "Lincoln cabin"), 1)])
    net.pages = [("loc.gov", answer), ("api.php", many)]
    search_file(edit, {"libraries": ["loc", "commons"], "queries": ["Lincoln", "Lincoln portrait"]}, {"t0": 20.0, "t1": 24.0, "libraries": ["loc", "commons"], "queries": ["Lincoln"]})
    run(edit, "--search"); out = capsys.readouterr().out
    assert sum("loc.gov" in u for u in net.asked) == 1 and "loc.gov" not in net.asked[0] and "problem: " not in out and "BROLL note: The Library of Congress could not be searched" in out
    assert [(len(m["candidates"]) >= 6, m["problems"], m["notes"]) for m in result(edit)["moments"]] == [(True, [], [F.LEFT_OUT])] * 2 and sum(net.slept) < 30
    # alone, it says so; ten minutes later it is asked again
    F.OFF.clear(); search_file(edit, {"libraries": ["loc"], "queries": ["Lincoln"]}); run(edit, "--search"); assert result(edit)["moments"][0]["problems"]
    net.now[0] += 700; net.pages = [("/photos/", {"results": []})]; fresh(net); run(edit, "--search"); assert len(net.asked) == 1 and not result(edit)["moments"][0]["problems"]


def test_a_slow_library_of_congress_gets_its_share_and_no_more(edit, net):
    results = lambda url: {"results": [{"id": "https://www.loc.gov/item/%d/" % (len(net.asked) * 10 + i), "image_url": ["x"]} for i in range(5)]}
    net.pages = [("/photos/", results), ("/item/", loc_item()), ("api.php", commons(commons_page(1)))]
    search_file(edit, *[{"t0": 10.0 * k + 5, "t1": 10.0 * k + 9, "libraries": ["loc", "commons"], "queries": ["a%d" % k, "b", "c"]} for k in range(5)]); run(edit, "--search"); ms = result(edit)["moments"]
    assert sum("/photos/" in u for u in net.asked) < 5 and [F.SLOW in m["notes"] + m["problems"] for m in ms][::4] == [False, True] and sum(net.slept) < 250
    assert ms[4]["candidates"] or ms[4]["problems"]


def test_a_failed_search_does_not_stop_the_download_of_a_chosen_picture(edit, net, tmp_path):
    net.pages = [("/photos/", {"results": [{"id": "https://www.loc.gov/item/1/", "image_url": ["x"]}]}), ("/item/", loc_item())]
    search_file(edit, {"libraries": ["loc"]}); run(edit, "--search"); c = result(edit)["moments"][0]["candidates"][0]
    pages, net.pages = net.pages, [("loc.gov", error(520))]; fresh(net); search_file(edit, {"libraries": ["loc"], "queries": ["other"]}); run(edit, "--search"); assert len(net.asked) == 1
    F.OFF.clear(); run(edit, "--search"); assert len(net.asked) == 1 and "did not answer a few minutes ago" in result(edit)["moments"][0]["problems"][0]
    F.OFF.clear(); F.LAST.clear(); net.now[0] += 30; answers = [error(520)]                      # another process, and one more error on the way
    net.pages = [("/item/", lambda url: answers.pop() if answers else loc_item())] + pages; assert F.fetch_picture(c, str(tmp_path / "x"))[0]


def test_a_long_pause_the_library_asks_for_is_kept(edit, net):
    e = error(503); e.headers["Retry-After"] = "3600"; net.pages = [("loc.gov", e)]; search_file(edit, {"libraries": ["loc"]}); run(edit, "--search")
    F.OFF.clear(); net.now[0] += 700; run(edit, "--search"); assert len(net.asked) == 1


def test_a_problem_is_told_when_there_are_few_pictures(edit, net):
    for answer, words in ((error(520), "does not answer"), (error(429), "in 60 minutes"), ({"x": 1}, "cannot be used"), ({"results": [{"id": "https://www.loc.gov/item/1/", "image_url": ["x"]}]}, "license")):
        fresh(net); net.pages = [("/item/", loc_item("Publication may be restricted.")), ("loc.gov", answer), ("api.php", commons(commons_page(1)))]
        search_file(edit, {"libraries": ["loc", "commons"], "queries": [words]}); run(edit, "--search"); m = result(edit)["moments"][0]
        assert len(m["candidates"]) == 1 and words in m["problems"][0] and not m["notes"], words
    # another library's failure is told too, as a note when there are enough
    many = commons(*[commons_page(i, title=t + "%d") for i, t in enumerate("Lincoln seated;Lincoln at Antietam;Lincoln reading;Lincoln statue;Lincoln family;Lincoln cabin".split(";"), 1)])
    fresh(net); net.pages = [("gsrsearch=bad", error(500)), ("api.php", many)]; search_file(edit, {"queries": ["bad", "Lincoln"]}); run(edit, "--search"); m = result(edit)["moments"][0]
    assert not m["problems"] and m["notes"] == ["Wikimedia Commons answered with error 500."]


def test_the_library_of_congress_gets_the_next_search_only_when_there_are_few(edit, net):
    net.pages = [("q=exact", {"results": []}), ("/photos/", {"results": [{"id": "https://www.loc.gov/item/1/", "image_url": ["x"]}]}), ("/item/", loc_item()), ("api.php", commons())]
    search_file(edit, {"libraries": ["commons", "loc"], "queries": ["exact", "broad"]}); run(edit, "--search"); assert len(result(edit)["moments"][0]["candidates"]) == 1


def test_a_marked_copy_is_a_second_file():
    a, b = (F.name_of(found_as(t)) for t in ("Lincoln's Gettysburg Address, Gettysburg", "Lincoln's Gettysburg Address, Gettysburg (highlighted version)")); assert F.twin(a, b)


def test_words_of_one_stem():
    assert F.stems("Graves churches cemeteries glass Vicksburg of the") == {"grave", "church", "cemetery", "glass", "vicksburg"}
    for one, many in zip("volcano hero movie prairie Apache bus axe cache church grave horse shoe city glass box".split(), "volcanoes heroes movies prairies Apaches buses axes caches churches graves horses shoes cities glasses boxes".split()):
        assert F.stems(one) == F.stems(many), one


def test_what_only_the_order_needs_is_not_saved(edit, net, tmp_path):
    c = pick(edit, net, commons_page(1, ImageDescription="A long text")); assert "about" not in c
    assert "about" not in F.fetch_picture(c, str(tmp_path / "x"))[2]


@pytest.mark.parametrize("answer", [error(429), error(403), b"<!DOCTYPE html><title>Are you a person?</title>"])
def test_the_library_of_congress_is_left_alone_for_an_hour(edit, net, answer, capsys):
    net.pages = [("loc.gov", answer)]; search_file(edit, {"libraries": ["loc"], "queries": ["a", "b"]}); run(edit, "--search")
    assert len(net.asked) == 1 and "in 60 minutes" in result(edit)["moments"][0]["problems"][0] and "asked www.loc.gov: " in capsys.readouterr().out
    F.OFF.clear(); net.now[0] += 1800; run(edit, "--search"); assert len(net.asked) == 1


def test_the_library_of_congress_slowly_and_each_item_read(edit, net):
    results = [{"id": "http://www.loc.gov/item/%d/" % i, "image_url": ["x"]} for i in range(9)] + [{"id": "https://www.loc.gov/collections/x/", "image_url": ["x"]}]
    items = {"0": loc_item(), "1": loc_item("Publication may be restricted."), "2": loc_item(rights_information="Rights status not evaluated."), "3": loc_item(access_restricted=True)}
    net.pages = [("/photos/", {"results": results}), ("/item/", lambda u: items.get(re.search(r"/item/(\d+)", u)[1], loc_item(title="Other")))]
    search_file(edit, {"libraries": ["loc"], "queries": ["Gettysburg 1863"]}); run(edit, "--search"); m = result(edit)["moments"][0]
    assert [c["title"] for c in m["candidates"]] == ["Gettysburg", "Other"] and sum("/item/" in u for u in net.asked) == F.LOC_ITEMS
    assert "at=results" in net.asked[0] and all("at=item,resources" in u for u in net.asked if "/item/" in u)
    c = m["candidates"][0]; assert c["file"].endswith("x_3600.jpg") and c["licence"] == "loc-none-known" and c["licence_url"] == c["page"] == "https://www.loc.gov/item/0/"
    waits = [s for s in net.slept if s > 0]; assert len(waits) >= F.LOC_ITEMS and len([s for s in waits if s >= 6]) >= F.LOC_ITEMS      # at most 10 questions a minute
    before = len([u for u in net.asked if "json" in u]); run(edit, "--search")
    assert len([u for u in net.asked if "json" in u]) == before                                                      # the same question again asks nothing


OURS = [{}, {"photographer": "NASA/Bill Ingalls"}, {"secondary_creator": "NASA/JPL-Caltech"}, {"description": "Launch day. Photo credit: NASA/Kim Shiflett"}, {"description": "Photo Credit: (NASA/Carla Cioffi)"},
        {"description": "Image credit: NASA"}, {"secondary_creator": "NASA/GSFC"}, {"description": "An artist's concept. Image credit: NASA/JPL-Caltech"}, {"description": "Photo credit: NASA/Bill Ingalls. The crew waves."},
        {"description": "Image credit: NASA. The rocket stands on the pad."}, {"title": "Orbiter Processing Facility"}, {"description": "This picture was taken by the Expedition 52 crew aboard the station."}]
THEIRS = [*({"description": d} for d in ("Photo credit: NASA/Blue Origin", "NASA/Sierra Nevada", "Photo: SpaceX", "Photographer: John Doe", "Photos by John Doe", "Photographed by John Doe", "Credit SpaceX", "Credit line: SpaceX",
          "The rocket (SpaceX)", "Image credit: NASA/JPL-Caltech; processing by Kevin M. Gill", "Image credit: NASA. Image: ESA/Hubble", "Photo credit: NASA/Some Body", "Image: Jane Roe", "Artist: Jane Roe", "Image taken by Jane Roe",
          "Credit: NASA/JPL-Caltech. Image processing by Kevin M. Gill, CC BY", "Credit: NASA/Goddard. Photo by Jane Roe", "Image credit: NASA. Jane Roe", "Painting by Robert McCall", "Artist concept by Pat Rawlings",
          "Drawing by Jane Doe", "Artwork (Jane Doe)", "Photos/Jane Doe", "Image from Jane Doe", "Used by permission from John Doe", "NASA image processed by Jane Doe", "Taken by the photographer Jane Doe")),
          {"photographer": "John Doe"}, {"secondary_creator": "ESA/Hubble"}, {"description": "Courtesy of the museum"}, {"description": "Image credit: NASA/SpaceX"}, {"description": "Credit: NASA, ESA, and the Hubble Team"},
          {"description": "\u00a9 2020 Somebody"}, {"description": "Copyright held by the maker"}, {"secondary_creator": "NASA/JPL-Caltech/Univ. of Arizona"}, {"description": "Photo by John Doe"},
          {"description": "Image Credit: NASA/Johns Hopkins APL"}, {"title": "NASA logo"}, {"keywords": ["insignia"]}, {"description": "Used with permission."}, {"media_type": "video"},
          {"secondary_creator": "NASA/University of Arizona"}, {"copyright": "someone"}, {"nasa_id": ""}, {"title": "Mission patch of Apollo 11"}]


@pytest.mark.parametrize("data", OURS)
def test_nasas_own_pictures(data): assert F.read_nasa(nasa_item(**data)["data"][0])[0]


@pytest.mark.parametrize("data", THEIRS)
def test_what_others_own_at_nasa_is_left_out(data):
    c, why = F.read_nasa(nasa_item(**data)["data"][0]); assert c is None and why


def test_every_search_has_its_turn_and_no_picture_comes_twice(edit, net):
    net.pages = [("q=Lincoln+old", commons()), ("gsrsearch=broad", commons(*[commons_page(i, title="broad %d") for i in range(1, 20)])), ("gsrsearch=exact", commons(commons_page(1), commons_page(50, title="exact thing"))),
                 ("nasa.gov/search", {"collection": {"items": [nasa_item()]}})]
    search_file(edit, {"queries": ["broad", "exact thing"], "libraries": ["commons", "nasa"]}); run(edit, "--search")
    titles = [c["title"] for c in result(edit)["moments"][0]["candidates"]]
    assert len(titles) == F.PER == len(set(titles)) and titles[0] == "broad 1" and titles[1] == "Earth" and "exact thing" in titles[:3]


def test_a_preview_that_is_not_a_picture_is_said(edit, net):
    net.pages = [("api.php", commons(commons_page(1), commons_page(2))), ("330px-2.jpg", b"<html>")]
    search_file(edit); run(edit, "--search"); m = result(edit)["moments"][0]
    assert len(m["candidates"]) == 1 and "preview of 1 picture could not" in m["problems"][0]


# ---- the download
def pick(edit, net, *pages, **more):
    net.pages = [("api.php", commons(*pages))]; search_file(edit, **more); run(edit, "--search"); net.asked.clear()
    return result(edit)["moments"][0]["candidates"][0]


def test_the_licence_is_read_again_at_the_download(edit, net, tmp_path):
    c = pick(edit, net, commons_page(1)); dest = str(tmp_path / "x.part")
    net.pages = [("api.php", commons(commons_page(1, Artist="A better name")))]
    got, why, now = F.fetch_picture(c, dest)
    assert got == dest and why is None and Path(dest).read_bytes() == JPG and now["by"] == "A better name" and now["thumb_file"] == c["thumb_file"] and "pageids=1" in net.asked[0]
    os.remove(dest)
    for page, word in ((commons_page(1, "cc-by-nc-4.0", "CC BY-NC 4.0"), "not on the list"), (commons_page(1, "cc-by-4.0", "CC BY 4.0"), "credit line"), ({"pageid": 1, "missing": True}, "no longer"), (commons_page(2), "another picture")):
        net.pages = [("api.php", commons(page))]; got, why, now = F.fetch_picture(c, dest)
        assert got is None and word in why and now is c and not os.path.exists(dest)


def test_a_download_comes_only_from_the_library_and_is_a_picture(edit, net, tmp_path):
    c = pick(edit, net, commons_page(1)); dest = str(tmp_path / "x")
    for url in ("https://evil.example/a.jpg", "http://upload.wikimedia.org/a.jpg", "file:///etc/passwd", "https://upload.wikimedia.org.evil.example/a.jpg", "https://upload.wikimedia.org:8443/a.jpg"):
        p = commons_page(1); p["imageinfo"][0]["thumburl"] = url; net.pages = [("api.php", commons(p))]
        got, why, _ = F.fetch_picture(c, dest); assert got is None and "another server" in why
    net.pages = [("api.php", commons(commons_page(1))), ("330px-1", b"<html>blocked</html>")]
    assert "not a picture" in F.fetch_picture(c, dest)[1]
    assert F.fetch_picture({"id": "a", "source": "own"}, dest)[0] is None and F.fetch_picture({"id": "a", "source": "commons"}, dest)[0] is None
    assert not os.path.exists(dest)


def test_a_file_that_is_too_large_is_not_read_to_the_end(net, monkeypatch):
    net.pages = [("big", JPG)]
    with pytest.raises(F.Trouble, match="larger"): F.get("https://upload.wikimedia.org/big.jpg", "commons", 100)


def test_nasas_large_file(edit, net, tmp_path):
    net.pages = [("/asset/", {"collection": {"items": [{"href": "http://images-assets.nasa.gov/image/P 1/P 1~%s.jpg" % s} for s in ("orig", "large", "thumb")]}}), ("/search", {"collection": {"items": [nasa_item("P 1")]}})]
    search_file(edit, {"libraries": ["nasa"]}); run(edit, "--search"); c = result(edit)["moments"][0]["candidates"][0]
    got, why, now = F.fetch_picture(c, str(tmp_path / "x")); assert got and now["file"].endswith("~large.jpg") and net.asked[-1] == "https://images-assets.nasa.gov/image/P%201/P%201~large.jpg"
    net.pages[1] = ("/search", {"collection": {"items": [nasa_item("P 1", photographer="Getty")]}})
    assert F.fetch_picture(c, str(tmp_path / "x"))[0] is None


def test_commons_small_pictures_from_the_server_it_moved_them_to(edit, net, capsys):
    p = commons_page(1); p["imageinfo"][0]["thumburl"] = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/1.jpg/330px-1.jpg"      # since September 2026
    q = commons_page(2); q["imageinfo"][0]["thumburl"] = "https://elsewhere.example/330px-2.jpg"
    net.pages = [("api.php", commons(p, q)), ("330px-1", JPG)]; search_file(edit, {"libraries": ["commons"]}); run(edit, "--search")
    m = result(edit)["moments"][0]
    assert len(m["candidates"]) == 1 and any("1 picture could not" in x for x in m["problems"])
    assert "not a server of Wikimedia Commons: https://elsewhere.example/330px-2.jpg" in capsys.readouterr().out      # the log says which server it was


def test_every_question_says_which_program_asks():
    assert "https://github.com/JScottCarter/the-studio" in F.AGENT and "@" not in F.AGENT       # the project's address, nobody's own


def test_a_redirect_to_another_server_is_not_followed():
    r = urllib.request.Request("https://upload.wikimedia.org/a.jpg"); r.lib = "commons"
    with pytest.raises(F.Trouble): F._Stay().redirect_request(r, None, 302, "", {}, "https://evil.example/")
    assert F._Stay().redirect_request(r, None, 302, "", {}, "https://upload.wikimedia.org/b.jpg").lib == "commons"


def test_one_file_that_is_sent_elsewhere_does_not_cost_the_others(edit, net, capsys, monkeypatch):
    real = F.opener
    def sent_on(request):
        if "330px-1." in request.full_url: F._Stay().redirect_request(request, None, 302, "", {}, "https://elsewhere.example/1.jpg?secret")
        return real(request)
    monkeypatch.setattr(F, "opener", sent_on)
    net.pages = [("api.php", commons(commons_page(1), commons_page(2)))]; search_file(edit, {"libraries": ["commons"]}); run(edit, "--search")
    assert [c["title"] for c in result(edit)["moments"][0]["candidates"]] == ["Lincoln 2"] and not F.OFF and max(net.slept) <= F.COMMONS_GAP
    out = capsys.readouterr().out; assert "https://elsewhere.example" in out and "secret" not in out


def test_nasas_pictures_say_what_to_mind():
    assert "recognized" in F.read_nasa(nasa_item()["data"][0])[0]["warnings"][0]


def test_no_search_no_request(edit, net):
    with pytest.raises(SystemExit, match="no search"): run(edit, "--search")
    search_file(edit, {"libraries": ["archive"]})
    with pytest.raises(SystemExit, match="Nothing was sent"): run(edit, "--search")
    assert not net.asked


# ---- found by the review of Dec 25, 2026
def test_a_page_with_two_licences_is_refused(edit, net):
    # Commons takes the licences it knows out of the categories it tells beside the licence, and names the freest one: only the page's own list has both
    two, one, none = (dict(commons_page(i, Categories="Statues"), categories=[{"ns": 14, "title": "Category:" + c} for c in cats]) for i, cats in
                      ((1, ["PD-old-100-expired", "CC-BY-SA-4.0", "Statues"]), (2, ["PD-old-100", "Statues in Gettysburg"]), (3, [])))
    net.pages = [("api.php", commons(two, one, none))]; search_file(edit); run(edit, "--search")
    assert [c["title"] for c in result(edit)["moments"][0]["candidates"]] == ["Lincoln 2"] and "prop=imageinfo%7Ccategories" in net.asked[0] and "cllimit=max" in net.asked[0]
    c = result(edit)["moments"][0]["candidates"][0]; net.pages = [("api.php", commons(dict(two, pageid=2)))]      # a second licence since the search
    assert "two different licenses" in F.fetch_picture(c, str(edit / "x"))[1]


def categories(*names): return [{"ns": 14, "title": "Category:" + n} for n in names]


def test_the_categories_are_read_to_the_last_one(edit, net):
    late, early = {"pageid": 1, "categories": categories("CC-BY-SA-3.0")}, {"pageid": 3, "categories": categories("Trains")}
    part = {"continue": {"clcontinue": "1|CC", "continue": "||imageinfo"}, "query": {"pages": [dict(commons_page(3), categories=categories("CC-BY-SA-3.0")), dict(commons_page(2), index=9), commons_page(1), commons_page(4)]}}
    net.pages = [("clcontinue=1%7CCC", commons(late, early, {"pageid": 2}, {"pageid": 4})), ("api.php", part)]
    assert [p["index"] for p in F._commons({}, 330)] == [3, 9, 1, 4]
    search_file(edit); run(edit, "--search")
    assert [c["title"] for c in result(edit)["moments"][0]["candidates"]] == ["Lincoln 4", "Lincoln 2"]      # in the order of Commons' own index
    more = [u for u in net.asked if "clcontinue" in u]; assert more and all("pageids=1%7C2%7C3%7C4" in u and "gsrsearch" not in u for u in more)
    # a page that the second answer leaves out, or a file that the first one says nothing of
    fresh(net); net.pages = [("clcontinue=1%7CCC", commons(late, early, {"pageid": 2})), ("api.php", part)]; run(edit, "--search")
    assert [c["title"] for c in result(edit)["moments"][0]["candidates"]] == ["Lincoln 2"]
    bare = dict(commons_page(5)); info = bare.pop("imageinfo"); fresh(net)
    net.pages = [("prop=imageinfo&", commons({"pageid": 5, "imageinfo": info})), ("api.php", commons(bare))]; run(edit, "--search")
    assert [c["title"] for c in result(edit)["moments"][0]["candidates"]] == ["Lincoln 5"]
    fresh(net); net.pages = [("api.php", part)]; search_file(edit, {"queries": ["without end"]}); run(edit, "--search")      # it never says that this was all
    assert not result(edit)["moments"][0]["candidates"] and len([u for u in net.asked if "api.php" in u]) <= 2 * F.ROUNDS


def test_older_versions_of_a_file_are_not_followed(edit, net, tmp_path):
    """seen on Commons: asked for one page, it goes on through every version the file ever had, and never says that this was all"""
    c = pick(edit, net, commons_page(1)); old = commons_page(1); old["imageinfo"][0]["thumburl"] = "https://upload.wikimedia.org/a/old.jpg"
    more = {"iistart": "2020-01-01T00:00:00Z", "continue": "||categories"}
    net.pages = [("iistart", dict(commons(old), batchcomplete=None)), ("api.php", {"continue": more, "query": {"pages": [commons_page(1)]}})]
    got, why, now = F.fetch_picture(c, str(tmp_path / "x")); assert got and now["file"].endswith("330px-1.jpg") and len([u for u in net.asked if "api.php" in u]) == 1
    # its categories need a second answer, which tells of an older version too
    net.pages = [("clcontinue", {"continue": more, "query": {"pages": [dict(old, categories=categories("Trains"))]}}), ("api.php", {"continue": dict(more, clcontinue="1|T"), "query": {"pages": [commons_page(1)]}})]
    got, why, now = F.fetch_picture(c, str(tmp_path / "x")); assert got and now["file"].endswith("330px-1.jpg") and now["evidence"]["Categories"] == "PD-old-100|Trains"


@pytest.mark.parametrize("name, fine", [(n, False) for n in ("CC-BY-SA-4.0", "Cc-by-nc-nd-3.0", "GFDL", "GPLv2+", "LGPLv3", "GPL", "OGL3", "OGL v1.0", "GODL-India", "Korea Open Government License", "MIT license", "FAL", "Free Art License",
                         "Attribution", "Copyrighted free use", "Creative Commons Attribution-ShareAlike 4.0", "Not-PD-US-URAA", "License migration redundant")]
                         + [(n, True) for n in ("CC-Zero", "CC-PD-Mark", "PD-Art (PD-old-100)", "Self-published work", "Fal River, Massachusetts", "FAL rifles", "Falmouth", "Free Art Fair", "Open Government Partnership", "Apache helicopters")])
def test_which_categories_name_another_license(name, fine):
    assert bool(F.read_commons(dict(commons_page(1), all_categories=["PD-old-100", name]), False, False)[0]) == fine


@pytest.mark.parametrize("name, fine", [("CC-BY-3.0", True), ("Cc-by-2.0-de", True), ("CC-BY-3.0,2.5,2.0,1.0", True), ("Creative Commons Attribution 3.0", True), ("Statues", True), ("CC-BY-SA-4.0", False), ("CC-BY-NC-ND-3.0", False),
                                        ("Creative Commons Attribution-ShareAlike 3.0", False), ("GFDL", False), ("FAL", False), ("Attribution", False)])
def test_a_cc_by_page_with_another_kind_of_license(name, fine):
    c, why = F.read_commons(dict(commons_page(1, "cc-by-4.0", "CC BY 4.0"), all_categories=["CC-BY-4.0", name]), True, False)
    assert bool(c) == fine and (fine or why == "its page names two different licenses")


def test_a_strange_answer_is_no_crash(edit, net, tmp_path):
    c = pick(edit, net, commons_page(1)); ask = lambda answer: (setattr(net, "pages", [("api.php", answer)]), F.fetch_picture(c, str(tmp_path / "x")))[1]
    for answer in (commons(dict(commons_page(1), pageid=[1])), {"batchcomplete": True, "query": [1]}, commons(dict(commons_page(1), categories=[{"ns": 14}])), commons(dict(commons_page(1), categories=[{"title": "NoColon"}]))):
        got, why, _ = ask(answer); assert got is None and why, answer


def test_a_page_that_may_go_or_a_credit_that_is_not_whole():
    read = lambda *a, **m: F.read_commons(commons_page(1, *a, **m), True, False)
    assert "may be deleted" in read(DeletionReason="copyvio")[1]
    for name in ("Deletion requests December 2026", "Media missing permission as of 20 December 2026", "Copyright violations"):
        assert "may be deleted" in F.read_commons(dict(commons_page(1, "cc-by-4.0", "CC BY 4.0"), all_categories=["CC-BY-4.0", name]), True, False)[1]
    assert "more than one maker" in read("cc-by-4.0", "CC BY 4.0", AuthorCount=2)[1] and read("cc-by-4.0", "CC BY 4.0")[0] and read(AuthorCount=2)[0]      # no credit is asked for a free one


def test_the_makers_name_is_read_as_the_page_shows_it():
    assert F.plain('Se&#39;an O&#39;Brien &ndash; Caf&eacute;&#160;X<span style="display: none;">again</span>') == "Se'an O'Brien \u2013 Caf\u00e9 X"
    by = lambda who, **m: F.read_commons(commons_page(1, "cc-by-4.0", "CC BY 4.0", Artist=who, **m), True, False)
    assert by("Unknown author<span style='display:none'>Unknown author</span>")[0] is None and by("Anonymous")[0] is None and by("Ann Unknown")[0]["by"] == "Ann Unknown"
    assert by("A" * 201)[0] is None and by("A", Attribution="B" * 401)[0] is None


@pytest.mark.parametrize("item", [{"rights": ["Publication may be restricted. Rights held by the family."]}, {"access_advisory": "Not for publication without permission"}, {"rights": "Copyright held by the maker."}])
def test_every_rights_text_of_an_item_counts(item): assert F.read_loc(loc_item(**item), "https://www.loc.gov/item/1/")[0] is None


def test_a_long_neutral_rights_text_is_no_limit():
    said = "The Library of Congress does not own rights to material in its collections. Therefore, it does not license or charge fees for use of such material. For information about reproducing, see the page."
    assert F.read_loc(loc_item(rights=[said]), "https://www.loc.gov/item/1/")[0]


def test_the_preview_and_the_file_are_the_same_picture():
    f = lambda side, w: {"url": "https://tile.loc.gov/%s_%d.jpg" % (side, w), "mimetype": "image/jpeg", "width": w, "height": w}
    d = loc_item(); d["resources"] = [{"files": [[f("front", 150), f("front", 1024)], [f("back", 200), f("back", 3600)]]}]
    c = F.read_loc(d, "https://www.loc.gov/item/1/")[0]; assert "front_150" in c["thumb"] and "front_1024" in c["file"]


def test_a_download_that_breaks_off_is_no_picture(edit, net, tmp_path, monkeypatch):
    c = pick(edit, net, commons_page(1)); dest = str(tmp_path / "x"); real = F.opener
    def short(request):
        r = real(request)
        if request.full_url.endswith(".jpg"): r.headers = {"Content-Length": "99999"}
        return r
    monkeypatch.setattr(F, "opener", short); got, why, _ = F.fetch_picture(c, dest)
    assert got is None and "broke off" in why and not os.path.exists(dest)


@pytest.mark.parametrize("code", [403, 500])
def test_previews_that_are_refused_are_not_asked_for_on_and_on(edit, net, code):
    net.pages = [("api.php", commons(*[commons_page(i) for i in range(1, 50)])), ("330px", error(code))]
    search_file(edit, {"queries": ["a", "b", "c", "d"]}); run(edit, "--search")
    assert sum("330px" in u for u in net.asked) <= 6 and any("error %d" % code in p for p in result(edit)["moments"][0]["problems"])


def test_what_was_found_before_a_failure_is_kept(edit, net):
    answers = [commons(commons_page(1)), error(429)]
    net.pages = [("api.php", lambda url: answers.pop(0) if len(answers) > 1 else answers[0])]
    search_file(edit); run(edit, "--search"); m = result(edit)["moments"][0]
    assert [c["title"] for c in m["candidates"]] == ["Lincoln 1"]                 # its preview comes from another server
    assert "limits how often" in m["problems"][0]
    fresh(net); net.pages = [("/photos/", {"results": [{"id": "https://www.loc.gov/item/%d/" % i, "image_url": ["x"]} for i in range(3)]}), ("/item/1/", error(404)), ("/item/", loc_item())]
    search_file(edit, {"t0": 20.0, "t1": 24.0, "libraries": ["loc"]}); run(edit, "--search"); m = result(edit)["moments"][1]
    assert len(m["candidates"]) == 2 and not m["problems"]


@pytest.mark.parametrize("lib,answer", [("loc", {"status": 500, "message": "x"}), ("nasa", {"message": "Internal server error"}), ("commons", {"servedby": "x"}), ("commons", {"query": [1]}), ("nasa", {"collection": "x"})])
def test_an_error_page_is_no_empty_answer_and_is_not_kept(edit, net, lib, answer):
    net.pages = [("https", answer)]; search_file(edit, {"libraries": [lib]}); run(edit, "--search")
    assert "cannot be used" in result(edit)["moments"][0]["problems"][0]
    fresh(net); run(edit, "--search"); assert net.asked


def test_a_refusal_in_the_middle_keeps_the_items_before_it(edit, net):
    results = {"results": [{"id": "https://www.loc.gov/item/%d/" % i, "image_url": ["x"]} for i in range(5)]}
    net.pages = [("/photos/", results), ("/item/3/", error(429)), ("/item/", loc_item())]
    search_file(edit, {"libraries": ["loc"], "queries": ["a", "b"]}); run(edit, "--search"); m = result(edit)["moments"][0]
    assert len(m["candidates"]) == 3 and "limits how often" in m["problems"][0]
    assert sum("www.loc.gov" in u for u in net.asked) == 5                         # the server that refused is left alone


def test_a_picture_its_maker_sent_in_is_not_two_licenses():
    p = commons_page(1); p["imageinfo"][0]["extmetadata"]["Categories"] = {"value": "CC-Zero|Self-published work"}
    assert F.read_commons(p, False, False)[0]


def test_odd_answers_do_not_stop_the_other_moments(edit, net):
    odd = commons_page(1); odd["pageid"] = [1]; bare = commons_page(2); del bare["imageinfo"][0]["url"], bare["imageinfo"][0]["thumburl"]
    net.pages = [("gsrsearch=odd", commons(odd)), ("gsrsearch=bare", commons(bare)), ("api.php", commons(commons_page(3)))]
    search_file(edit, {"queries": ["odd"]}, {"t0": 20.0, "t1": 24.0, "queries": ["bare"]}, {"t0": 30.0, "t1": 34.0}); run(edit, "--search")
    assert [len(m["candidates"]) for m in result(edit)["moments"]] == [0, 0, 1] and result(edit)["moments"][0]["problems"]


def test_a_stricter_search_does_not_keep_what_it_forbids(edit, net):
    net.pages = [("api.php", commons(commons_page(1, "cc-by-4.0", "CC BY 4.0")))]
    search_file(edit, with_credit=True); run(edit, "--search"); assert result(edit)["moments"][0]["candidates"]
    search_file(edit); run(edit, "--search"); assert not result(edit)["moments"][0]["candidates"]


def test_an_error_at_the_download_is_not_called_gone(edit, net, tmp_path):
    c = pick(edit, net, commons_page(1)); net.pages = [("api.php", {"error": {"code": "ratelimited", "info": "slow down"}})]
    assert "slow down" in F.fetch_picture(c, str(tmp_path / "x"))[1]


def test_the_library_of_congress_is_asked_slowly_by_the_next_job_too(edit, net):
    net.pages = [("/photos/", {"results": []})]; search_file(edit, {"libraries": ["loc"], "queries": ["a"]}); run(edit, "--search"); net.slept.clear()
    search_file(edit, {"libraries": ["loc"], "queries": ["b"]}); run(edit, "--search"); assert sum(net.slept) >= 6


def test_an_older_list_is_read_without_its_pictures(edit, net):
    (edit / "broll" / "broll.json").write_text(json.dumps({"moments": [{"t0": 20.0, "t1": 24.0, "line": "old", "candidates": [{"id": "m01_1"}]}]}))
    net.pages = [("api.php", commons(commons_page(1)))]; search_file(edit); run(edit, "--search"); m = result(edit)["moments"]
    assert [x["line"] for x in m] == ["a line", "old"] and m[1]["candidates"] == [] and m[1]["id"] == "m20000_24000"


def test_words_with_a_joiner_are_searched(edit, net):
    word = "\u0645\u06cc\u200c\u0631\u0648\u062f"; assert F.words_of([word]) == [word] and F.words_of(["a\u202eb"]) == []
