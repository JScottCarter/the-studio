"""Pictures from free libraries to lay over the video, chosen from what is said.
SPDX-License-Identifier: GPL-3.0-or-later

    python broll_find.py <edit folder> --video V --ai manual                          the question for an AI, in broll\\PASTE_broll.md
    python broll_find.py <edit folder> --video V --plan [--with-credit] [--share-alike]   broll\\moments.json to broll\\search.json
    python broll_find.py <edit folder> --video V --search                             broll\\search.json to broll\\broll.json

An AI is not needed: search.json can hold a person's own words. The AI only reads the captions and proposes moments
and search words. --plan keeps what the rules allow. --search is the only part that goes on the internet: it sends the
words in search.json to the libraries named there, and fetches small previews. Nothing of the video goes with them; for
Commons two search filters are added (pictures only, free ones only). The Studio shows
those words and asks before it starts it. Nothing is in the video until the person has chosen (broll_apply.py).

Libraries (no account, no key): Wikimedia Commons, the Library of Congress, NASA. A picture is kept only when its page
states a licence from the exact list (media_licence.py). broll_apply.py reads the licence again at the download.
"Free" is what the library says. It is not legal advice: a free photo can still show a trademark or a living person.
A library that could not be asked is a problem with a sentence, never "0 pictures".
"""
import argparse, glob, hashlib, html, http.client, json, os, re, sys, tempfile, time, unicodedata, urllib.error, urllib.parse, urllib.request
import extras_common as ec, media_licence

AGENT = "TakeEditor-broll/0.1 (desktop video editing tool; https://github.com/JScottCarter/the-studio)"      # the project's address, never the person's
LIBRARIES = ("commons", "loc", "nasa")
NAMES = {"commons": "Wikimedia Commons", "loc": "The Library of Congress", "nasa": "NASA"}
# a file is fetched only from the library's own servers, whatever a page or a saved choice names
HOSTS = {"commons": ("commons.wikimedia.org", "upload.wikimedia.org", "thumb.wikimedia.org"), "loc": ("loc.gov",), "nasa": ("images-api.nasa.gov", "images-assets.nasa.gov")}
PER, ENOUGH = 12, 6                          # pictures offered for one moment, and how many good ones make the doubtful ones needless
MOST_WORDS, LONGEST = 4, 80                  # searches for one moment, letters in one search
SMALLEST = 800                               # pixels on the longer side
LOC_GAP, LOC_ITEMS = 6.5, 5                  # seconds between two questions (it allows 20 a minute, fewer when it is busy), items opened for one search
LOC_PATIENCE, LOC_DOWN = 25, 600             # in a search: seconds it may take to answer, and seconds it is left alone after it did not
LOC_SHARE = 90                               # seconds of one search it may take in all when other libraries are asked too, for it is the slow one
LOC_FILES = 1.0                              # the same for its files (150 a minute)
LOC_REST = 3600                              # it shuts out for an hour, and each request in that hour starts the hour again
BUSY = (5, 15)                               # seconds before Commons is asked again when both of its searches say that they are too busy
COMMONS_GAP = 4.0                            # seconds between two questions to Commons: at 3 s it refused the eleventh (Dec 26, 2026)
COMMONS_SLOW = 5.0                           # and after an answer that took over a second, from its end: Wikimedia's robot policy
BUSY_REST = 15                               # seconds its first search is left alone after it was too busy
LOC_KEEP = 24 * 3600                         # seconds an answer of the Library of Congress is used again
MOST_WAIT = 30                               # seconds a library may ask us to wait before we leave it alone
BIG_ANSWER, BIG_FILE = 20 << 20, 60 << 20

BRIEF = """You are an archive producer on a talking-head video. Your job: decide where a picture or a piece of film should
cover the speaker (b-roll), what it should show, and the words a picture library would file it under.
A program will run your searches exactly as you write them in free libraries, and the owner will then pick from what
they return. The program does not think: a vague search returns junk. You are the expert.

## The video
Length: %(length).1f s. The captions, with the second each one is on screen:

%(captions)s

## Rules
- B-roll is for moments where a picture tells the viewer something the face cannot: a place, a person, an object, an
  event, a time. Not for abstract lines. When in doubt, leave the face: it is the owner's video.
- Never in the first 5 seconds or the last 5 seconds. It opens and closes on the speaker's face.
- Each moment starts and ends where a caption starts or ends. 3 to 8 seconds long. At least 6 seconds of face between two moments.
- In all, no more than about a third of the video. Within these limits, use the chances the talk gives: four or more
  moments for each full minute and a half that speaks of people, places, objects or events.
- First ask yourself what the whole talk is about, and who is in it. The main person and the main place each get a moment
  of their own, at the line that fits best, even when that line names them only as "he", "we" or "here".
- "show": one sentence, what the viewer should see.
- "queries": 2 to 4 searches, the most exact first, then broader. Write them as a library catalogue would title the
  item: proper names, places, years, objects ("Gettysburg battlefield 1863", "Abraham Lincoln portrait"). 2 to 5
  words each. No abstract words (freedom, sacrifice), no adjectives, no "photo of".
- Every search of one moment has the name of its subject in it ("Gettysburg", "Lincoln"): pictures without that name are put
  last. The last search is that subject alone or with one plain word, such as "Abraham Lincoln". A rare detail (parchment,
  prisoners) belongs in the first search only.
- "libraries": which to search, best first: commons (general: photographs, paintings, maps of anything), loc (US
  history, prints and photographs before about 1930), nasa (space, Earth, science).
- Still pictures only: photographs, paintings, engravings, maps. No film.
- Only public-domain and CC0 material can be used, so prefer subjects that are old, or made by a government, or
  nature and places. A living celebrity, a film still, a brand or a recent news photo will find nothing usable.

## Reply
Reply with this JSON object and nothing else:
{"moments": [{"t0": 12.3, "t1": 17.0, "line": "the words spoken there", "show": "...", "queries": ["...", "..."],
              "libraries": ["commons", "loc"]}],
 "note": "one or two sentences to the owner: what you chose and what you left alone, or why there is none"}
An empty list is a good answer for a video that is all argument and no pictures.
"""


def say(text): print("BROLL " + text, flush=True)


def plain(s):
    """a library's text without its markup. What the page itself hides (a second copy of a name) is left out."""
    s = re.sub(r"<(\w+)[^>]*display:\s*none[^>]*>.*?</\1>", " ", str(s or ""), flags=re.S | re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


# ---------------------------------------------------------------- the internet
class Trouble(Exception):
    """a library that could not be asked. The text is one sentence for the person. `found`: what it gave before that."""
    found = ()


API = ("commons.wikimedia.org", "www.loc.gov", "images-api.nasa.gov")


def files_of(lib): return lib + "/files"


def server(url, lib):
    """A library answers questions on one server and keeps its pictures on another. Each sets its own limits, so a refusal
    of the one does not lose the pictures that were found before it."""
    return lib if (urllib.parse.urlsplit(url).hostname or "").lower() in API else files_of(lib)


def allowed(url, lib):
    try: u = urllib.parse.urlsplit(url); host, port = (u.hostname or "").lower(), u.port
    except ValueError: return False
    return u.scheme == "https" and port in (None, 443) and any(host == h or host.endswith("." + h) for h in HOSTS[lib])


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl, req.lib):
            to = urllib.parse.urlsplit(newurl)
            say("not followed, for it is not a server of %s: %s://%s" % (NAMES[req.lib], to.scheme, plain(to.hostname)[:120]))
            raise Trouble("%s sent a request on to another server, which is not used" % NAMES[req.lib])      # this one file, not the library
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new: new.lib = req.lib
        return new


_opener = urllib.request.build_opener(_Stay)
def opener(request): return _opener.open(request, timeout=(LOC_PATIENCE if "searching" in LAST else 60) if request.lib == "loc" else 30)          # the tests put a library of their own here


sleep = time.sleep
LAST = {}                                                              # {server: when it may be asked again, or when its first search was too busy}
OFF, BAD = {}, {}                                                      # {library: why it is left alone for the rest of this run}, {library: refusals in a row}
now = time.time
MEMORY = os.path.join(tempfile.gettempdir(), "TakeEditor", "libraries.json")      # between two runs: when loc was asked last, who is left alone until when


def remembered(lib):
    d = ec.read_json(MEMORY); d = d.get(lib) if isinstance(d, dict) else None
    return {k: ec.number(v, 0.0) for k, v in d.items()} if isinstance(d, dict) else {}


def remember(lib, **what):
    d = ec.read_json(MEMORY); d = d if isinstance(d, dict) else {}
    d[lib] = dict(remembered(lib), **what)
    try: ec.write_json(MEMORY, d)
    except OSError: pass                                               # only a courtesy: this run still keeps its own pauses


def leave(where, why, seconds=0):
    OFF[where] = why
    if seconds: remember(where, until=now() + seconds)
    raise Trouble(why)


def _wait_of(e):
    """the seconds a library asks us to wait, or None when it does not say"""
    v = str((e.headers or {}).get("Retry-After") or "").strip()
    if v.isdigit(): return int(v)
    try:
        from email.utils import parsedate_to_datetime
        return max(0, int(parsedate_to_datetime(v).timestamp() - time.time()))
    except (TypeError, ValueError): return None


def get(url, lib, most=BIG_ANSWER):
    """the bytes at this address of the library. Trouble when it cannot be had."""
    url = urllib.parse.quote(str(url or ""), safe=":/%?&=~,()'!*@+;")
    if not allowed(url, lib):
        say("not asked, for it is not a server of %s: %s" % (NAMES[lib], plain(url)[:120]))      # a library that moves its files is seen here
        raise Trouble("%s named a file on another server, which is not used" % NAMES[lib])
    where = server(url, lib)
    if where in OFF: raise Trouble(OFF[where])
    until = remembered(where).get("until", 0.0) - now()
    if 0 < until <= 86400: leave(where, "%s asked not to be used for now. Try it again in %d minutes" % (NAMES[lib], -(-until // 60)))
    rushed = where == "loc" and "searching" in LAST                    # a search goes on without it; the download of a chosen picture has more patience
    down = remembered(where).get("down", 0.0) - now() if rushed else 0
    if 0 < down <= LOC_DOWN: leave(where, "%s did not answer a few minutes ago. Try it again in %d minutes" % (NAMES[lib], -(-down // 60)))
    for again in (True, False):
        if lib == "loc":
            gone, gap = now() - remembered(where).get("last", 0.0), LOC_GAP if where == lib else LOC_FILES
            if 0 <= gone < gap: sleep(gap - gone)
            remember(where, last=now())
        elif where == "commons":
            early = LAST.get(where, 0.0) - now()
            if 0 < early <= COMMONS_SLOW: sleep(early)
            asked = now(); LAST[where] = asked + COMMONS_GAP
        began, told = time.monotonic(), "no answer"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENT}); req.lib = lib
            with opener(req) as r: b = r.read(most + 1); size = (getattr(r, "headers", None) or {}).get("Content-Length")
            told = "%d bytes" % len(b)
            if str(size).isdigit() and len(b) < min(int(size), most + 1): raise OSError("the connection broke off")
            BAD[where] = 0
            if len(b) > most: raise Trouble("a file of %s is larger than %d MB" % (NAMES[lib], most >> 20))
            return b
        except urllib.error.HTTPError as e:
            told = "error %d, Retry-After %s" % (e.code, (e.headers or {}).get("Retry-After"))
            if e.code == 429 or e.code == 503 and not (rushed and (_wait_of(e) or 0) <= MOST_WAIT) or lib == "loc" and e.code == 403:
                wait = _wait_of(e)
                if again and wait is not None and wait <= MOST_WAIT: sleep(wait); continue
                wait = min(max(wait or 0, LOC_REST) if where == "loc" and e.code != 503 else wait or 600, 86400)
                leave(where, "%s limits how often it can be asked and refuses for now. Try it again in %d minutes" % (NAMES[lib], -(-wait // 60)), wait)
            if rushed and e.code >= 500: remember(where, down=now() + LOC_DOWN); leave(where, "%s does not answer just now (error %d). Try it again in %d minutes" % (NAMES[lib], e.code, LOC_DOWN // 60))
            if again and e.code >= 500: sleep(2); continue
            BAD[where] = BAD.get(where, 0) + (e.code != 404); why = "%s answered with error %d" % (NAMES[lib], e.code)
            if BAD[where] >= 3: leave(where, why)
            raise Trouble(why)
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
            if rushed: remember(where, down=now() + LOC_DOWN); leave(where, "%s does not answer just now. Try it again in %d minutes" % (NAMES[lib], LOC_DOWN // 60))
            if again: sleep(2); continue
            leave(where, "%s could not be reached (%s)" % (NAMES[lib], plain(getattr(e, "reason", None) or e)[:100] or type(e).__name__))
        finally:
            if where == "commons" and now() - asked > 1: LAST[where] = now() + COMMONS_SLOW
            say("asked %s: %s, %.1f s" % (urllib.parse.urlsplit(url).hostname, told, time.monotonic() - began))      # for the log: why a library gave nothing


def too_busy(d):
    said = d.get("error") if isinstance(d, dict) else None
    return isinstance(said, dict) and ("too-busy" in str(said.get("code")) or "too busy" in str(said.get("info")))


def ask(url, lib, whole_, other=None):
    """the answer, which must have the form it should: whole_(answer) is true. An error page is not an empty answer.
    `other` is a second way to ask the same, for when the first one is too busy."""
    ways = [url] + [other] * bool(other and "no other" not in LAST)
    if now() - LAST.get("busy", -1e9) < BUSY_REST: ways.reverse()
    for wait in (*BUSY[:len(BUSY) if LAST.get("full", 0) < 2 else 0], None):       # two questions in a row found no place: the next ones do not wait for one
        for way in list(ways):
            b = get(way, lib)
            try: d = json.loads(b.decode("utf-8", "replace"))
            except ValueError: d = None
            if way != url and not too_busy(d) and not (isinstance(d, dict) and whole_(d)):       # its other search is an option that may go away one day
                LAST["no other"] = True; ways = [url]; say("the other search of %s gave nothing that can be used" % NAMES[lib])
                b = get(url, lib)
                try: d = json.loads(b.decode("utf-8", "replace"))
                except ValueError: d = None
            if not too_busy(d): LAST["full"] = 0; say("its other search answered") if way != url else None; break
            if way == url: LAST["busy"] = now()
            say("%s is too busy%s" % (NAMES[lib], ", asking its other search" if way != ways[-1] else ""))
        else:
            if wait is None:
                LAST["full"] = LAST.get("full", 0) + 1
                raise Trouble("%s is too busy to search just now. Search again in a few minutes" % NAMES[lib])
            say("asking %s again in %d s" % (NAMES[lib], wait)); sleep(wait); continue
        break
    if d is None and lib == "loc" and b.lstrip()[:1] == b"<":            # a page that asks whether a person is there: a refusal too
        leave(lib, "%s limits how often it can be asked and refuses for now. Try it again in %d minutes" % (NAMES[lib], LOC_REST // 60), LOC_REST)
    if not isinstance(d, dict) or not whole_(d):
        said = d.get("error") if isinstance(d, dict) else None; said = said.get("info") if isinstance(said, dict) else None
        raise Trouble("%s gave an answer that cannot be used%s" % (NAMES[lib], " (%s)" % plain(said)[:100] if said else ""))
    return d


def ask_loc(url, whole_, cache=None):
    """The Library of Congress shuts out who asks often, so an answer is kept for a day (not at the download)."""
    p = cache and os.path.join(cache, "loc_" + hashlib.sha1(url.encode()).hexdigest()[:16] + ".json")
    if p and os.path.isfile(p) and 0 <= time.time() - os.path.getmtime(p) < LOC_KEEP:
        d = ec.read_json(p)
        if isinstance(d, dict) and whole_(d): return d
    d = ask(url, "loc", whole_)
    if p: ec.write_json(p, d)
    return d


# ---------------------------------------------------------------- one library after the other
# Each gives (candidates, how many were refused for their licence). A `read_` gives (candidate, None) or (None, why). A `why`
# of the class Unfit is about the picture; any other is about its licence.
class Unfit(str): pass


def dicts(v): return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def texts(v): return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x.strip()]


def whole(v):
    try: return int(v)
    except (TypeError, ValueError): return 0


def key(lib, name):
    """letters, digits and _ only, the same for the same page, and never the same for two"""
    return "%s_%s_%s" % (lib, re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")[:60], hashlib.sha1(name.encode()).hexdigest()[:8])


def made(lib, name, lic, **more):
    c = {"id": key(lib, name), "source": lib, "title": "", "page": "", "thumb": None, "thumb_file": None, "file": None, "asset": None, "local": None, "w": None, "h": None,
         "licence": lic["id"], "licence_name": lic["name"], "licence_url": lic["url"], "by": "", "credit": "", "credit_needed": lic["credit"],
         "warnings": [], "query": "", "about": {}, "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "evidence": {}}
    if lic["share_alike"]: c["warnings"].append("Share-alike: a video with this picture must be shared under the same license.")
    c.update({k: v for k, v in more.items() if k != "warnings"}); c["warnings"] += more.get("warnings", [])
    return c


COMMONS = "https://commons.wikimedia.org/w/api.php?"
RIGHTS = {"trademarked": "It shows a trademark.", "personality": "It shows a person who may have a say in how it is used.", "costume": "It shows a costume that may be protected.",
          "insignia": "It shows an official emblem, and its use may be limited by law.", "communist": "It shows a symbol that some countries forbid.", "nazi": "It shows a symbol that some countries forbid.",
          "currency": "It shows money, and some countries limit pictures of it."}


# "Self-published work" is no other license: Commons puts it on every picture its own maker sent in.
# The start of a category's name on Commons (all of it for FAL, which is also a river and a rifle).
OTHER = re.compile(r"cc[- ](?:by|sa|nc|nd)\b|creative commons (?:attribution|by)|gfdl|gnu |[al]?gpl(?:v?\d|\b)|k?ogl(?:\d|\b)|godl|.*\bopen government\b.*licen[cs]e|.*licen[cs]e for open government|open parliament licen[cs]e|"
                   r"licence ouverte|etalab|odbl|mpl\b|cecill|(?:mit|bsd|apache|expat)\b.*licen[cs]e|fal(?:[- ]?1\.\d)?$|free art licen[cs]e|attribution|copyrighted|works copyrighted|not-pd|license[ -]migration", re.I)
BY = re.compile(r"(?:cc[- ]by|creative commons (?:attribution|by))\b(?!.*(?:\b(?:sa|nc|nd)\b|share|non|no[- ]?deriv))", re.I)      # CC BY of any version or country, and nothing more
GOING = re.compile(r"deletion requests|.*\bspeedy deletion|copyright violation|items with disputed copyright|media (?:missing|lacking|without|uploaded without)\b", re.I)
ROUNDS = 8                                                             # so many answers at most for one question: the categories of 50 pictures may not fit in one
NOBODY = re.compile(r"((unknown|anonymous|not known|see below|n/?a|author|artist|photographer|maker|creator|source|own work|unknown date|\W)\s*)*", re.I)


def _commons(more, width):
    """The pages Commons gives, each with "all_categories". What it says of a licence is one licence, the freest, and the
    categories in it lack those of the others: so the page's own categories are asked for, to the last one."""
    common = {"action": "query", "format": "json", "formatversion": 2, "cllimit": "max"}
    fields = dict(common, prop="imageinfo|categories", iiprop="url|extmetadata|mime|size", iiurlwidth=width, **more)
    # Commons gives programs few places in its own kind of search among files, and they are often all taken. The plain kind, an
    # option of its API, costs it less and has places of its own. It finds more strays, so it comes second.
    other = COMMONS + urllib.parse.urlencode(dict(fields, gsrqdprofile="perfield_builder")) if "generator" in more else None
    whole_ = lambda d: ("error" not in d and isinstance(d.get("query", {}), dict) and (d.get("batchcomplete") is not None or isinstance(d.get("query", {}).get("pages"), list))
                        and all(isinstance(p.get("pageid"), int) or p.get("missing") for p in dicts(d.get("query", {}).get("pages"))))
    pages, ended, unread = {}, False, set()
    for _ in range(ROUNDS):
        d = ask(COMMONS + urllib.parse.urlencode(fields), "commons", whole_, other)
        if "clcontinue" in fields: unread |= set(pages) - {p.get("pageid") for p in dicts((d.get("query") or {}).get("pages")) if not p.get("missing")}
        for p in dicts((d.get("query") or {}).get("pages")):
            if not isinstance(p.get("pageid"), int): continue
            have = pages.setdefault(p["pageid"], {"all_categories": []})
            names = [str(c.get("title") or "").partition(":")[2].strip() for c in dicts(p.get("categories"))]
            if not all(names): unread.add(p["pageid"])
            have["all_categories"] += names
            for k, v in p.items():                                    # the first answer has the file of today; the next ones may tell of its older versions
                if k not in ("categories", "all_categories") and v: have.setdefault(k, v)
        on = d.get("continue") if isinstance(d.get("continue"), dict) else {}
        # asked for one page, Commons goes on through all older versions of the file: that is not waited for
        ended = d.get("batchcomplete") is not None or bool(on) and "clcontinue" not in on
        if ended or not on: break
        # the rest of the categories is asked for by the pages' numbers, not by the same search again
        fields, other = dict(common, prop="categories", pageids="|".join(map(str, sorted(pages))), clcontinue=on["clcontinue"]), None
    bare = [i for i, p in sorted(pages.items()) if not p.get("imageinfo") and not p.get("missing")]
    if "generator" in more and bare:                                   # a long answer can leave out what it knows of some files
        d = ask(COMMONS + urllib.parse.urlencode(dict(common, prop="imageinfo", iiprop="url|extmetadata|mime|size", iiurlwidth=width, pageids="|".join(map(str, bare)))), "commons", whole_)
        for p in dicts((d.get("query") or {}).get("pages")):
            if p.get("pageid") in pages and p.get("imageinfo"): pages[p["pageid"]]["imageinfo"] = p["imageinfo"]
    for i, p in pages.items():
        if not ended or i in unread: p["all_categories"] = []         # when it did not end, which page lacks some is not said
    return list(pages.values())


def read_commons(page, with_credit, share_alike):
    ii = (dicts(page.get("imageinfo")) or [{}])[0]; meta = ii.get("extmetadata") if isinstance(ii.get("extmetadata"), dict) else {}
    said = {k: v.get("value") for k, v in meta.items() if isinstance(v, dict)}
    if ii.get("mime") not in ("image/jpeg", "image/png", "image/tiff", "image/webp") or not page.get("pageid"): return None, Unfit("it is not a picture that can be used")
    if max(whole(ii.get("width")), whole(ii.get("height"))) < SMALLEST: return None, Unfit("it is too small")
    lic, why = media_licence.picture(said.get("License"), said.get("LicenseShortName"), said.get("LicenseUrl"), with_credit, share_alike)
    if not lic: return None, why
    cats = [c for c in page.get("all_categories") or [] if isinstance(c, str)]
    if not cats: return None, "the licenses on its page could not all be read"         # a page with a license is always in a category
    if said.get("DeletionReason") or any(GOING.match(c) for c in cats): return None, "its page says that it may be deleted"
    if str(said.get("NonFree", "")).lower() in ("true", "1"): return None, "its page marks it as not free"
    if lic["id"] == "pd" and str(said.get("Copyrighted", "")).lower() == "true": return None, "its page names two different licenses"
    # A page can hold two licences, one for an old work and one for the photograph of it. Commons then names only the freer one.
    # The other one may be the maker's offer of a choice, or belong to a work that is seen in the photograph: nothing tells which.
    if not lic["share_alike"]:
        others = [c.strip() for c in cats + str(said.get("Categories") or "").split("|") if OTHER.match(c.strip())]
        if any(not (lic["credit"] and BY.match(c)) for c in others): return None, "its page names two different licenses"
    if lic["credit"] and whole(said.get("AuthorCount")) > 1: return None, "its page names more than one maker, and the credit would leave some out"
    by, credit = plain(said.get("Artist")), plain(said.get("Attribution"))
    if NOBODY.fullmatch(by): by = ""
    if lic["credit"] and not (by or credit): return None, "its license asks to name the maker, and its page names nobody"
    if len(by) > 200 or len(credit) > 400:
        if lic["credit"]: return None, "its license asks for a credit that is too long to print whole"
        by, credit = by[:200], credit[:400]
    limits = [r for r in re.split(r"[|,\s]+", str(said.get("Restrictions") or "").lower()) if r]
    title = plain(page.get("title")); title = title[5:] if title.startswith("File:") else title
    return made("commons", str(page["pageid"]), lic, title=os.path.splitext(title)[0][:140], page=ii.get("descriptionurl") or "", thumb=ii.get("thumburl") or ii.get("url"),
                file=ii.get("thumburl") or ii.get("url"), w=ii.get("width"), h=ii.get("height"), by=by, credit=credit,
                about={"words": plain(said.get("ImageDescription"))[:600], "groups": "; ".join(cats), "date": plain(said.get("DateTimeOriginal"))[:80]},
                warnings=list(dict.fromkeys(RIGHTS.get(r, "Its page names a limit: %s." % r[:40]) for r in limits)),
                evidence=dict({k: said[k] for k in ("License", "LicenseShortName", "LicenseUrl", "UsageTerms", "Copyrighted", "Restrictions", "Artist", "Attribution", "Credit") if said.get(k)},
                              Categories="|".join(cats), pageid=page["pageid"])), None


def search_commons(q, with_credit, share_alike, cache):
    out, refused, seen = [], 0, set()
    # most of what it finds may need a credit: with too few left, ask once more for the free ones only
    for more in ("", " haslicense:unrestricted"):
        try: found = _commons({"generator": "search", "gsrsearch": q + " filetype:bitmap" + more, "gsrnamespace": 6, "gsrlimit": 30}, 330)
        except Trouble as e: e.found = out; raise
        for p in sorted(found, key=lambda p: whole(p.get("index"))):
            if p.get("pageid") in seen: continue
            seen.add(p.get("pageid")); c, why = read_commons(p, with_credit, share_alike)
            if c: out.append(c)
            elif not isinstance(why, Unfit): refused += 1
        if len(out) >= ENOUGH: break
    return out, refused


def again_commons(c, with_credit, share_alike):
    pid = whole((c.get("evidence") or {}).get("pageid"))
    if not pid: return None, "it was not chosen from a search"
    page = (_commons({"pageids": pid}, 3840) or [{}])[0]
    if page.get("missing") or not page.get("imageinfo"): return None, "it is no longer in the library"
    return read_commons(page, with_credit, share_alike)


def _https(url):
    url = str(url or "").partition("#")[0]
    return "https:" + url if url.startswith("//") else "https:" + url[5:] if url.startswith("http:") else url


def _loc_page(url): return _https(url).partition("?")[0].rstrip("/") + "/"


def read_loc(d, page):
    item = d.get("item") if isinstance(d.get("item"), dict) else {}
    said = {k: texts(item.get(k)) for k in ("rights_information", "rights_advisory", "access_advisory", "rights")}
    if item.get("access_restricted") is True: return None, "the library limits the access to it"
    lic, why = media_licence.loc(said["rights_information"] + said["rights_advisory"])
    if not lic: return None, why
    against = media_licence.limits(said["rights"] + said["access_advisory"])
    if against: return None, "the Library of Congress says about it: %s" % against
    # One item can hold several pictures (both sides of a card): the preview and the file must be the same one.
    groups = [[f for f in dicts(group) if f.get("mimetype") == "image/jpeg" and isinstance(f.get("url"), str)] for r in dicts(d.get("resources")) for group in (r.get("files") if isinstance(r.get("files"), list) else [])]
    files = next((g for g in groups if g), []); files.sort(key=lambda f: whole(f.get("width")) * whole(f.get("height")))
    big = next((f for f in files if max(whole(f.get("width")), whole(f.get("height"))) >= 3000), files[-1] if files else None)
    if not big or max(whole(big.get("width")), whole(big.get("height"))) < SMALLEST: return None, Unfit("it is too small")
    by = "; ".join(texts(item.get("contributor_names")) or texts(item.get("contributors")) or texts(item.get("creator")))
    small = next((f for f in files if whole(f.get("width")) >= 150), big)
    return made("loc", page, lic, title=plain((texts(item.get("title")) or texts(d.get("title")) or [""])[0])[:140], page=page, thumb=_https(small["url"]), file=_https(big["url"]), w=whole(big.get("width")),
                h=whole(big.get("height")), by=plain(by)[:200], licence_url=page,
                about={"words": plain(" ".join(texts(item.get("summary")) + texts(item.get("notes"))))[:600], "groups": "; ".join(texts(item.get("subject_headings")) + texts(item.get("subjects"))), "date": " ".join(texts(item.get("date")))[:80]},
                evidence={k: v for k, v in said.items() if v}), None


LOC_ITEM = "?fo=json&at=item,resources"                                # only the parts that are read: whole answers are long, and often broke off
HAS_ITEM = lambda d: isinstance(d.get("item"), dict)


def search_loc(q, with_credit, share_alike, cache):
    d = ask_loc("https://www.loc.gov/photos/?" + urllib.parse.urlencode({"q": q, "fo": "json", "c": 25, "at": "results,pagination"}), lambda d: isinstance(d.get("results"), list), cache)
    out, refused, opened, trouble = [], 0, 0, None
    for r in dicts(d.get("results")):
        page = _loc_page(r.get("id") or r.get("url"))
        if not re.match(r"https://www\.loc\.gov/item/[^/]+/$", page) or not r.get("image_url") or r.get("access_restricted") is True: continue
        if opened >= LOC_ITEMS or now() >= LAST.get("loc end", float("inf")): break
        opened += 1
        try: c, why = read_loc(ask_loc(page + LOC_ITEM, HAS_ITEM, cache), page)
        except Trouble as e:
            trouble = e
            if "loc" in OFF: break
            continue
        if c: out.append(c)
        elif not isinstance(why, Unfit): refused += 1
    if trouble and (not out or "loc" in OFF): trouble.found = out; raise trouble          # one item that cannot be opened is no loss
    return out, refused


def again_loc(c, with_credit, share_alike):
    page = _loc_page(c.get("page"))
    return read_loc(ask_loc(page + LOC_ITEM, HAS_ITEM), page) if re.match(r"https://www\.loc\.gov/item/[^/]+/$", page) else (None, "it was not chosen from a search")


# NASA marks nothing as somebody else's, but its pages say it in words. Only NASA and its centers are accepted as makers, and
# "NASA/First Last" for the photographers named below: a company ("NASA/Blue Origin") cannot be told from a person by its form.
CENTERS = r"(?:hq|headquarters|jpl|jpl-caltech|caltech|gsfc|goddard|jsc|johnson|ksc|kennedy|msfc|marshall|arc|ames|afrc|dfrc|armstrong|dryden|grc|glenn|larc|langley|ssc|stennis|wff|wallops|goddard space flight center|johnson space center|kennedy space center|marshall space flight center)"
PEOPLE = r"(?:bill ingalls|joel kowsky|aubrey gemignani|carla cioffi|keegan barber|kim shiflett|cory huston|ben smegelsky|isaac watson|frank michaux|glenn benson|robert markowitz|james blair|david c\. bowman|chris gunn|desiree stover|paul e\. alers)"
OURS = re.compile(r"(?:nasa|jpl|jpl-caltech|gsfc)(?:\s*[/,-]\s*(?:nasa|%s))*(?:\s*/\s*%s)?" % (CENTERS, PEOPLE), re.I)
FOREIGN = re.compile(r"\u00a9|\(c\)|copyright|courtesy|rights (?:are )?reserved|(?:with|by) permission|permission of|licen[sc]ed|\b(?:getty|reuters|afp|associated press|space ?x|blue origin|boeing|lockheed|northrop|grumman|"
                     r"sierra (?:nevada|space)|virgin (?:galactic|orbit)|intuitive machines|rocket ?lab|axiom|astrobotic|firefly|united launch alliance|ula|orbital (?:atk|sciences)|aerojet|bigelow|nanoracks|maxar|"
                     r"digital ?globe|planet labs|esa|european space agency|jaxa|csa|roscosmos|dlr|cnes|isro|eso|stsci|space telescope science|aura|swri|southwest research|msss|malin|johns hopkins|apl|universit\w+|univ\.)\b", re.I)
# Any word that announces a maker. What follows it must be NASA; when it cannot be read, the picture is refused.
MAKER = re.compile(r"\b(?:credits?(?: line)?|photographers?|photographed|(?:photos?|images?|pictures?|photographs?|illustrations?|art|artworks?|renderings?|graphics?|animations?|visualizations?|paintings?|drawings?|sketch(?:es)?|concepts?|maps?|posters?|models?)"
                   r"(?=\s*(?:credits?\b|:|/|by\b|(?:from\b|\()\s*(?-i:[A-Z][\w.'-]*\s+[A-Z])))|processing(?=\s*(?:by\b|:))|processed(?=\s*by\b)|"
                   r"(?:taken|captured|created|made|provided|produced|rendered|illustrated|painted) by|artists?(?=\s*:))\b(?:\s*(?:credits?|line|and|&|by|from))*\s*[:/-]?\s*\(?\s*(?=([^\n;)<]{0,120}))", re.I)      # looked at, not used up: the next maker may stand in it
CREW = re.compile(r"(?:the |an? )?(?:expedition|sts|apollo|gemini|skylab)[ -]?\d+ (?:crew|astronauts?)\b", re.I)
A_NAME = re.compile(r"(?:[A-Z][\w.'-]*(?:\s*(?:,|/|&|\band\b)\s*|\s+|$)){1,6}")
EMBLEM = re.compile(r"\b(?:logos?|logotypes?|insignias?|emblems?|seals?|meatball|mission patch(?:es)?|patch(?:es)?)\b", re.I)


def ours(owner):
    """is it NASA, and nothing more? A sentence may go on after a full stop."""
    owner = " ".join(owner.split()).strip(" \"'")
    if OURS.fullmatch(owner.rstrip(" .")) or CREW.match(owner): return True
    first, *rest = re.split(r"(?:(?<![A-Z])|(?<=[A-Z]{3}))\.(?:\s|$)", owner)        # not after an initial ("David C. Bowman")
    return bool(OURS.fullmatch(first.rstrip(" ."))) and not any(A_NAME.fullmatch(r.strip()) and not OURS.fullmatch(r.strip()) for r in rest if r.strip())


def read_nasa(data):
    said = {k: data.get(k) for k in ("nasa_id", "center", "photographer", "secondary_creator", "description", "title", "copyright") if data.get(k)}
    words = "\n".join(plain(data.get(k)) for k in ("title", "description", "description_508", "photographer", "secondary_creator"))
    if not said.get("nasa_id") or data.get("media_type") != "image": return None, Unfit("it is not a picture that can be used")
    if said.get("copyright") or FOREIGN.search(words): return None, "its page speaks of another owner's rights, so its license is not clear"
    owners = [plain(data.get(k)) for k in ("photographer", "secondary_creator") if plain(data.get(k))] + MAKER.findall(words)
    if not all(ours(o) for o in owners): return None, "its page names a maker outside NASA, so its license is not clear"
    if EMBLEM.search(" ".join([str(data.get("title") or "")] + texts(data.get("keywords")))): return None, "NASA's emblems have a license of their own"
    nid = str(said["nasa_id"]); center = plain(data.get("center"))
    return made("nasa", nid, media_licence.entry("nasa"), title=plain(data.get("title"))[:140], page="https://images.nasa.gov/details/" + urllib.parse.quote(nid, safe=""),
                asset="https://images-api.nasa.gov/asset/" + urllib.parse.quote(nid, safe=""), by=(owners[0].strip(" .") if owners and OURS.fullmatch(owners[0].strip(" .")) else "NASA/" + center if center else "NASA")[:200],
                about={"words": plain(data.get("description"))[:600], "groups": "; ".join(texts(data.get("keywords"))), "date": str(data.get("date_created") or "")[:80]},
                warnings=["Do not suggest that NASA stands behind your video. A person who can be recognized may have rights of their own."], evidence=said), None


HAS_ITEMS = lambda d: isinstance(d.get("collection"), dict) and isinstance(d["collection"].get("items"), list)


def _nasa(**more):
    return dicts(((ask("https://images-api.nasa.gov/search?" + urllib.parse.urlencode(dict(media_type="image", **more)), "nasa", HAS_ITEMS)).get("collection") or {}).get("items"))


def search_nasa(q, with_credit, share_alike, cache):
    out, refused = [], 0
    for it in _nasa(q=q):
        c, why = read_nasa((dicts(it.get("data")) or [{}])[0])
        if not c: refused += not isinstance(why, Unfit); continue
        links = [l for l in dicts(it.get("links")) if str(l.get("href", "")).lower().endswith((".jpg", ".jpeg", ".png"))]
        if not links: continue
        c["thumb"] = _https(next((l for l in links if l.get("rel") == "preview"), links[0])["href"])
        size = max(links, key=lambda l: whole(l.get("width"))); c["w"], c["h"] = whole(size.get("width")) or None, whole(size.get("height")) or None
        out.append(c)
        if len(out) >= 3 * PER: break
    return out, refused


def again_nasa(c, with_credit, share_alike):
    nid = str((c.get("evidence") or {}).get("nasa_id") or "")
    data = next((x for it in (_nasa(nasa_id=nid) if nid else []) for x in dicts(it.get("data")) if x.get("nasa_id") == nid), None)
    if not data: return None, "it is no longer in the library"
    new, why = read_nasa(data)
    if not new: return None, why
    files = [_https(i.get("href")) for i in dicts((ask(new["asset"], "nasa", HAS_ITEMS).get("collection") or {}).get("items"))]
    new["file"] = next((f for end in ("~large.jpg", "~orig.jpg", "~orig.png", "~orig.tif", "~medium.jpg") for f in files if f.lower().endswith(end)), None)
    return (new, None) if new["file"] else (None, "the library has no large file of it")


SEARCH = {"commons": search_commons, "loc": search_loc, "nasa": search_nasa}
AGAIN = {"commons": again_commons, "loc": again_loc, "nasa": again_nasa}


def is_picture(b):
    return b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n" or b[:4] in (b"II*\0", b"MM\0*") or b[:4] == b"RIFF" and b[8:12] == b"WEBP"


class Passing(str): """a reason that may be gone at the next try, as a library that cannot be reached"""


def fetch_picture(candidate, dest):
    """The chosen picture in full size, written to `dest`. The licence is read again first: it may have changed since the
    search. (dest, None, the candidate as its page describes it now) or (None, why, the candidate as it was)."""
    lib = candidate.get("source")
    if lib not in LIBRARIES: return None, "it was not chosen from a search", candidate
    try:
        was = media_licence.entry(candidate.get("licence")) or {}
        new, why = AGAIN[lib](candidate, bool(was.get("credit")), bool(was.get("share_alike")))
        if not new: return None, why, candidate
        if new["id"] != candidate.get("id"): return None, "the library answered with another picture", candidate
        b = get(new["file"], lib, BIG_FILE)
    except Trouble as e: return None, Passing(str(e)[0].lower() + str(e)[1:] if str(e).startswith("The ") else str(e)), candidate
    if not is_picture(b): return None, "what the library sent is not a picture", candidate
    with open(dest, "wb") as f: f.write(b)
    new.pop("about", None)
    return dest, None, dict(new, thumb_file=candidate.get("thumb_file"), query=candidate.get("query", ""), **({} if new["w"] else {"w": candidate.get("w"), "h": candidate.get("h")}))


# ---------------------------------------------------------------- which ones to offer
LEFT_OUT = "The Library of Congress could not be searched this time, so these pictures are from the other libraries."
MORE = "The Library of Congress did not answer every question, so it may have more pictures."
SLOW = "The Library of Congress is slow, so it was not asked for this moment. A search in that library alone still asks it."
SMALL = set("a an the of in on at by for from to and or with de la le du des der die das und von van".split())
MAP = re.compile(r"\b(?:maps?|plans? of|sketch of the (?:battle|position)|blueprint|chart)\b", re.I)


PAPER = re.compile(r"\b(?:maps|charts?|diagrams?|letters?|manuscripts?|diary|diaries|road signs|historical markers?|flags?)\b", re.I)      # what is read, not seen
MACHINE = re.compile(r"\bAI[- ](?:generated|modified|enhanced|upscaled|restored|colou?ri[sz]ed)|\b(?:generated|made|created|upscaled|enhanced|modified|interpreted) (?:by|with|using|in) (?:an? )?(?:AI|artificial intelligence)\b|"
                     r"\b(?:midjourney|dall-?e ?[23]?|stable diffusion|chatgpt|nano banana)\b|\b(?:interpreted|(?:by|with|using) google) gemini\b", re.I)
PLAIN = set("portrait photo photograph picture image painting drawing print engraving map view old new great first the battle war day scene historic museum national".split())
UPKEEP = re.compile(r"(?:images|files|media|pictures|photographs|uploads) (?:from|with|uploaded)\b|(?:pd|cc)[- ]|.*\b(?:wikidata|wikimedia|uploaded)\b", re.I)      # groups that say nothing of what is seen


def stem(w):
    """the same for a word and its plural: graves, churches, heroes, movies, cemeteries. It need not be a word itself."""
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")): w = w[:-1]
    return w[:-2] + "y" if len(w) > 3 and w.endswith("ie") else w[:-1] if re.search(r"\w(?:[sxzo]|ch|sh)e$", w) else w


def stems(s): return {stem(w) for w in re.findall(r"\w+", str(s).lower()) if w not in SMALL}
def years(s): return [int(y) for y in re.findall(r"(?<!\d)(1[0-9]\d\d|20\d\d)(?!\d)", str(s))]


def subject(queries):
    """the names that all searches of one moment share ("Gettysburg"): a picture without them is of something else. A name has a
    capital letter, or is of a script that has none. Nothing for a single search."""
    name = lambda w: w[:1].isupper() or w[:1].isalpha() and w.lower() == w.upper()
    each = [{stem(w.lower()) for w in re.findall(r"\w+", q) if name(w) and w.lower() not in SMALL and stem(w.lower()) not in PLAIN} for q in queries]
    return set.intersection(*each) if len(each) > 1 else set()


def worth(c, place, q, main, past):
    """How well a picture fits its search, higher is better. The library's own order counts most; the program only moves back what
    its page does not support: words that are missing, a photograph of today for a day long ago, a map nobody asked for."""
    about = c.get("about") or {}; title, groups, words = stems(c["title"]), stems(about.get("groups")), stems(about.get("words")); want = stems(q)
    first = next((stem(w.lower()) for w in re.findall(r"\w+", q) if w[:1].isupper() and w.lower() not in SMALL and not years(w)), None)
    weight = {w: 3.0 if w in main else 0.5 if years(w) else 2.0 if w == first else 1.0 for w in want}
    has = sum(v * (1.0 if w in title else 0.8 if w in groups else 0.5 if w in words else 0.0) for w, v in weight.items()) / (sum(weight.values()) or 1.0)
    made_in = years(about.get("date")); size = max(whole(c["w"]), whole(c["h"]))
    return has - place / 30.0 - (0.25 if past and made_in and min(made_in) > past + 50 else 0) - (0.2 if (MAP.search(c["title"]) or PAPER.search(c["title"] + "; " + str(about.get("groups")))) and not (MAP.search(q) or PAPER.search(q)) else 0) - (0.15 if 0 < size < 1200 else 0)


def rank(found, q, queries=None):
    queries = queries or [q]; main = subject(queries); past = min((y for x in queries for y in years(x) if y < 1950), default=0)
    points = {id(c): worth(c, k, q, main, past) for k, c in enumerate(found)}
    return sorted(found, key=lambda c: -points[id(c)])


def is_of(c, main):
    """Is the subject in its title or among its groups? A description names many things that are not in the picture."""
    text = "; ".join([c["title"]] + [g for g in str((c.get("about") or {}).get("groups") or "").split("; ") if not UPKEEP.match(g)]); has = stems(text)
    return all(w in has or w > "\u0e00" and w in text for w in main)              # Chinese, Japanese and Thai are written without spaces


def name_of(c):
    """what tells whether two files are one picture: (the words of the title, its number in a library, the shape, is it a changed copy)"""
    number = re.search(r"\b(?:LCCN|LOC|NARA|DPLA|cph|cwpb)\b[ .:-]*(\w*\d\w*)|\b(?:LCCN|cph|cwpb)[ .]?(\d\w*)", c["title"], re.I)
    t = re.sub(r"\b(?:LCCN|LOC|NARA|DPLA|cph|cwpb)(?:\b|(?=\d)).*$", " ", c["title"], flags=re.I); changed = r"\b(?:cropped|crop|restored|retouched|reduced|edited|highlighted|annotated|version)\b"
    return stems(re.sub(changed, " ", t, flags=re.I)), number and (number[1] or number[2]), (whole(c["w"]), whole(c["h"])), bool(re.search(changed, c["title"], re.I))


def twin(a, b):
    """two files of one picture? The titles must say the same, but for the library's number and words like "cropped". Any other number
    or word is a difference: a series is often named so. A short title ("Abraham Lincoln") is no proof by itself."""
    if a[0] != b[0] or a[1] and b[1] and a[1] != b[1]: return False
    if a[1] and a[1] == b[1] or a[3] != b[3]: return True
    (w, h), (x, y) = a[2], b[2]
    return a[2] == b[2] or len(a[0]) > 3 and abs(w * y - x * h) <= 0.03 * w * y


def made_by_machine(c):
    """does its page say that an AI made or changed it? Beside words about real people and days, it could be taken for a real picture"""
    about = c.get("about") or {}; return bool(MACHINE.search("; ".join(str(x) for x in (c["title"], about.get("groups"), about.get("words")))))


def look_of(b):
    """a small print of what a picture shows: the same for one photograph under two names, or None"""
    import cv2, numpy as np
    try: grey = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_GRAYSCALE)
    except cv2.error: return None
    if grey is None: return None
    small = cv2.resize(grey, (9, 8), interpolation=cv2.INTER_AREA).astype(int); return small[:, 1:] > small[:, :-1]


def order(lists, main):
    """The pictures in the order they are tried: each search has its turn, so one broad search cannot fill the list. Then the doubtful
    ones, for when there are few: a second file of the same picture, and what does not name the subject."""
    if not any(is_of(c, main) for found in lists for c in found): main = set()      # a name in another language than the pages: it proves nothing
    good, doubles, strays, seen, had = [], [], [], set(), []; left = [enumerate(found) for found in lists]
    while left:
        for found in list(left):
            # a list whose next one is no good gives its next good one in the same turn
            for place, c in found:
                if c["id"] in seen: continue
                seen.add(c["id"]); name = name_of(c)
                if not is_of(c, main) or made_by_machine(c): strays.append((place, c))
                elif any(twin(name, x) for x in had): doubles.append((place, c))
                else: had.append(name); good.append(c); break
            else: left.remove(found)
    return good, [c for some in (doubles, strays) for _, c in sorted(some, key=lambda x: x[0])]


def one_moment(m, broll, with_credit, share_alike):
    """(candidates, problems, notes, whether a library failed). A problem may be why there are few pictures; a note is only good to know."""
    lists, said, failed = [], [], False; cache = os.path.join(broll, "cache")          # said: (library, sentence, did it fail)
    def trouble(lib, text, fault=True): said.extend([(lib, text, fault)] * (text not in [x[1] for x in said]))
    quick = [l for l in m["libraries"] if l != "loc"]; loc = "loc" in m["libraries"]
    # The Library of Congress wants 6.5 s between two questions, and each picture is a question. Beside other libraries it is asked last,
    # with one search (with the next one only while there are few pictures), and it has its share of the time.
    for k, q, lib in [(k, q, l) for k, q in enumerate(m["queries"]) for l in quick] + [(k, q, "loc") for k, q in enumerate(m["queries"]) if loc]:
        LAST.pop("loc end", None)
        if lib == "loc" and quick:
            left = LOC_SHARE - LAST.get("loc spent", 0.0)
            if k and sum(map(len, lists)) >= ENOUGH: continue
            if left <= 0 and "loc" not in OFF: trouble("loc", SLOW); failed = True; continue
            LAST["loc end"] = now() + left
        say('searching %s for "%s"' % (lib, q)); began = now()
        try: found, refused = SEARCH[lib](q, with_credit, share_alike, cache)
        except Trouble as e: trouble(lib, str(e) + "."); failed = True; found, refused = list(e.found), 0
        except (AttributeError, KeyError, TypeError, ValueError, IndexError): trouble(lib, "%s gave an answer that cannot be used." % NAMES[lib]); failed = True; continue
        finally:
            if lib == "loc": LAST["loc spent"] = LAST.get("loc spent", 0.0) + now() - began
        if not found and refused: trouble(lib, '%s has pictures for "%s", but none with a license you allowed.' % (NAMES[lib], q), False)
        for c in found: c["query"] = q
        lists.append(rank(found, q, m["queries"]))
    out, lost, tries, looks, alike = [], 0, 0, [], []
    for most, some in zip((PER, ENOUGH), order(lists, subject(m["queries"]))):
        for c in some:
            if len(out) >= most or tries >= 2 * PER or files_of(c["source"]) in OFF: continue
            tries += 1; thumb = c.pop("thumb"); c.pop("about", None); rel = "thumbs/%s.jpg" % c["id"]
            try:
                b = get(thumb, c["source"], 5 << 20)
                if not is_picture(b): raise Trouble("")
            except Trouble as e:
                lost += 1; failed = failed or bool(str(e))
                if files_of(c["source"]) in OFF: trouble(c["source"], str(e) + ".")
                continue
            os.makedirs(os.path.join(broll, "thumbs"), exist_ok=True)
            with open(os.path.join(broll, *rel.split("/")), "wb") as f: f.write(b)
            c["thumb_file"] = rel; look = look_of(b)
            if look is not None and any((look != x).sum() <= 12 for x in looks): alike.append(c); continue      # shown already, under another name
            looks += [look] * (look is not None); out.append(c)
    out += alike[:max(0, ENOUGH - len(out))]
    if lost: trouble("", "The small preview of %d picture%s could not be loaded, so %s left out." % (lost, *(("", "it was") if lost == 1 else ("s", "they were"))))
    if len(out) < ENOUGH or not quick: return out, [text for _, text, _ in said], [], failed
    # enough pictures all the same: nothing that has to worry anybody
    slow = MORE if any(c["source"] == "loc" for c in out) else LEFT_OUT
    return out, [], list(dict.fromkeys(slow if lib == "loc" and fault and text != SLOW else text for lib, text, fault in said)), failed


# ---------------------------------------------------------------- the three commands
def video_name(edit, asked):
    if asked: v = os.path.basename(asked.replace("\\", "/")); return v[:-4] if v.lower().endswith(".mp4") else v
    found = sorted(glob.glob(os.path.join(glob.escape(edit), "*_16x9.mp4"))) + sorted(glob.glob(os.path.join(glob.escape(edit), "*_9x16.mp4")))
    return os.path.basename(found[0])[:-4] if found else sys.exit("BROLL there is no finished video in %s. Make the video first." % edit)


def talk(edit, name, needed=True):
    """(captions as (t0, t1, text), the video's length)"""
    base = name.rsplit("_", 1)[0]; d = ec.description(edit, name)
    cues = next((c for c in [d["cues"]] + [ec.description(edit, base + s)["cues"] for s in ("_16x9", "_9x16")] if c), None) or []
    if needed and not cues: sys.exit("BROLL there is no finished video with captions in %s. Make the video first." % edit)
    length = float(d["total_frames"] / d["rate"]) if d["rate"] and d["total_frames"] else max((c[1] for c in cues), default=0.0)
    return [(a, b, " ".join(l)) for a, b, l in cues], length


def ask_ai(edit, name):
    cues, length = talk(edit, name); said = [c[2].strip().lower() for c in cues]
    cues = [c for k, c in enumerate(cues) if said[k] not in said[max(0, k - 3):k]]        # speech recognition can write one sentence twenty times in silence
    p = ec.write_text(os.path.join(edit, "broll", "PASTE_broll.md"), BRIEF % {"length": length, "captions": "\n".join("%6.1f - %6.1f  %s" % c for c in cues)})
    say("nothing was sent. Paste %s into any AI chat, save its reply as %s, then run this again with --plan." % (p, os.path.join(edit, "broll", "moments.json")))


def words_of(v): return [w for w in (" ".join(str(q).split()) for q in (v if isinstance(v, list) else []) if isinstance(q, str)) if w and len(w) <= LONGEST and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") and c not in "\u200c\u200d" for c in w)][:MOST_WORDS]


def libs_of(v): return [l for l in dict.fromkeys(texts(v)) if l in LIBRARIES]


def plan(edit, name, with_credit, share_alike):
    """The computer keeps what the rules allow: times on caption edges, not at the two ends, no overlaps."""
    cues, length = talk(edit, name); d = ec.read_json(os.path.join(edit, "broll", "moments.json"))
    if not isinstance(d, dict) or not isinstance(d.get("moments"), list): sys.exit("BROLL the AI's reply could not be read as a list of moments. Nothing was changed. Ask it again.")
    edges = sorted({t for c in cues for t in c[:2]}); snap = lambda t: min(edges, key=lambda e: abs(e - t)); out, last = [], -99.0
    for m in sorted(dicts(d["moments"]), key=lambda m: ec.number(m.get("t0"), 0.0)):
        t0, t1 = ec.number(m.get("t0")), ec.number(m.get("t1"))
        if t0 is None or t1 is None: say("left out the moment at %s s: it does not say from when to when" % ("?" if t0 is None else "%.1f" % t0)); continue
        t0, t1 = snap(t0), snap(t1); qs = words_of(m.get("queries"))
        why = ("it has no search words" if not qs else "it is under 2 s" if t1 - t0 < 2.0 else "it is in the first 5 s" if t0 < 5.0 else
               "it is in the last 5 s" if t1 > length - 5.0 else "it starts under 4 s after the one before" if t0 - last < 4.0 else None)
        if why: say("left out the moment at %.1f s: %s" % (t0, why)); continue
        t1 = min(t1, t0 + 10.0); last = t1
        out.append({"t0": round(t0, 3), "t1": round(t1, 3), "line": plain(m.get("line"))[:300], "show": plain(m.get("show"))[:300], "queries": qs, "libraries": libs_of(m.get("libraries")) or ["commons"]})
    ec.write_json(os.path.join(edit, "broll", "search.json"), {"version": 2, "video": name, "with_credit": with_credit, "share_alike": share_alike, "note": plain(d.get("note"))[:600], "moments": out})
    say("planned %d moment(s)" % len(out))


def search(edit, name):
    broll = os.path.join(edit, "broll"); d = ec.read_json(os.path.join(broll, "search.json"))
    if not isinstance(d, dict) or d.get("version") != 2: sys.exit("BROLL there is no search to run. Plan one first.")
    todo = []
    for m in dicts(d.get("moments")):
        t0, t1, qs, libs = ec.number(m.get("t0")), ec.number(m.get("t1")), words_of(m.get("queries")), libs_of(m.get("libraries"))
        if t0 is not None and t1 is not None and 0 <= t0 < t1 and qs and libs:
            todo.append({"id": "m%d_%d" % (round(t0 * 1000), round(t1 * 1000)), "t0": t0, "t1": t1, "line": plain(m.get("line"))[:300], "show": plain(m.get("show"))[:300] or ", ".join(qs), "queries": qs, "libraries": libs})
    if not todo: sys.exit("BROLL the search has no moment with words and a library. Nothing was sent.")
    os.makedirs(os.path.join(broll, "cache"), exist_ok=True); LAST["searching"] = True; path = os.path.join(broll, "broll.json"); total = 0
    for k, m in enumerate(todo):
        m["candidates"], m["problems"], m["notes"], failed = one_moment(m, broll, d.get("with_credit") is True, d.get("share_alike") is True)
        for p in m["problems"]: say("problem: " + p)
        for p in m["notes"]: say("note: " + p)
        say('found %d picture(s) for "%s" (%d/%d)' % (len(m["candidates"]), m["show"].replace('"', "'"), k + 1, len(todo))); total += len(m["candidates"])
        old = ec.read_json(path); old = old if isinstance(old, dict) else {}; keep = []
        for o in dicts(old.get("moments")):
            if abs(ec.number(o.get("t0"), -9.0) - m["t0"]) <= 0.05 and abs(ec.number(o.get("t1"), -9.0) - m["t1"]) <= 0.05:
                if not m["candidates"] and failed: m["candidates"] = dicts(o.get("candidates"))        # a search that failed takes nothing away
            elif old.get("version") == 2: keep.append(o)
            elif ec.number(o.get("t0")) is not None and ec.number(o.get("t1")) is not None:             # an older list: its pictures were kept by looser rules
                keep.append(dict({k: o.get(k) for k in ("t0", "t1", "line", "show", "queries", "libraries")}, id="m%d_%d" % (round(o["t0"] * 1000), round(o["t1"] * 1000)), candidates=[], problems=[]))
        # written after each moment: what was found is there when a later one is stopped
        ec.write_json(path, {"version": 2, "video": name, "length": round(talk(edit, name, needed=False)[1], 2), "note": plain(d.get("note") or old.get("note"))[:600],
                             "moments": sorted(keep + [m], key=lambda o: ec.number(o.get("t0"), 0.0))})
    say("total %d moment(s), %d picture(s)" % (len(todo), total)); say("wrote " + path)


def srt_cues(path):
    cues = []
    for blk in re.split(r"\r?\n\r?\n", open(path, encoding="utf-8-sig").read().strip()):
        ls = blk.strip().splitlines()
        m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", ls[1] if len(ls) > 1 else "")
        if not m: continue
        g = [int(x) for x in m.groups()]
        cues.append((g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0, g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0, " ".join(l.strip() for l in ls[2:])))
    return cues


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"): s.reconfigure(errors="replace")            # a title may hold letters this console has not
    ap = argparse.ArgumentParser(); ap.add_argument("edit"); ap.add_argument("--video", help="the video's name without .mp4")
    ap.add_argument("--ai", choices=["manual"], default="manual"); ap.add_argument("--plan", action="store_true"); ap.add_argument("--search", action="store_true")
    ap.add_argument("--with-credit", action="store_true", help="also CC BY, which asks for a credit line"); ap.add_argument("--share-alike", action="store_true", help="also CC BY-SA, which asks more: read its warning")
    a = ap.parse_args(argv); edit = os.path.abspath(a.edit); name = video_name(edit, a.video)
    if a.search: search(edit, name)
    elif a.plan: plan(edit, name, a.with_credit, a.share_alike)
    else: ask_ai(edit, name)


if __name__ == "__main__": main()
