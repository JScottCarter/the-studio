"""The exact list of licences the editor accepts (media_licences.json), and the only place that decides on one.
SPDX-License-Identifier: GPL-3.0-or-later

Nothing is guessed and nothing is searched for inside a text: "not public domain in the US" holds the words "public
domain". A library's code, its short name and its address must each be on the list and mean the same licence.
What is not on the list is refused, with one sentence that says why.

    picture(code, short_name, url, with_credit, share_alike)  what Wikimedia Commons says about a file
    loc(statements)                                           the rights statements of the Library of Congress
    music(text)                                               the `license:` line of a note beside a track
Each gives (licence, None) or (None, why). A licence is an entry of the list, as a copy.
"""
import functools, json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))


@functools.lru_cache(maxsize=1)
def _read():
    with open(os.path.join(HERE, "media_licences.json"), encoding="utf-8") as f: return json.load(f)["licences"]


def licences(): return [dict(l) for l in _read()]


def entry(id_): return next((dict(l) for l in _read() if l["id"] == id_), None)


def _words(s): return " ".join(str(s or "").split()).lower()


def _by_code(code):
    """a library's code, with the country of a ported licence: cc-by-sa-3.0-de"""
    for l in _read():
        if code in l["codes"]: return dict(l)
        for land in l.get("ported", ()):
            if code == "%s-%s" % (l["id"], land): return _ported(l, land)
    return None


def _ported(l, land): return dict(l, name="%s %s" % (l["name"], land.upper()), url="%s%s/" % (l["url"], land))


def _by_name(name):
    for l in _read():
        if name in l["names"] or name == l["name"].lower(): return dict(l)
        for land in l.get("ported", ()):
            if name == "%s %s" % (l["name"].lower(), land): return _ported(l, land)
    return None


def _address(url):
    """a Creative Commons address without what does not matter: http or https, www, the language of the page"""
    u = re.sub(r"^(https?:)?//(www\.)?", "", _words(url)); u = re.sub(r"(deed|legalcode)(\.[a-z]{2,3}([-_][a-z]{2,4})?)?$", "", u)
    return u.rstrip("/")


def picture(code, short_name, url="", with_credit=False, share_alike=False):
    code, name = _words(code), _words(short_name)
    if not code or not name: return None, "its page does not say clearly which license it has"
    a, b = _by_code(code), _by_name(name)
    if not a or not b or not a["pictures"]: return None, "its license (%s) is not on the list" % " ".join(str(short_name).split())[:60]
    if a["name"] != b["name"]: return None, "its page names two different licenses"
    if _words(url) and _address(url) != _address(a["url"]): return None, "its page links to another license than the one it names"
    if a["share_alike"] and not share_alike: return None, "its license asks you to share your video under the same license, and you did not allow that"
    if a["credit"] and not with_credit: return None, "its license asks for a credit line, and you did not allow that"
    return a, None


# Only a pointer to where to read more may follow, and it must end there. Anything else may be a condition.
_NONE_KNOWN = re.compile(r"no known restrictions on publication(?:\.?|\.? for (?:more |further )?information,? see:? (?P<see>.{0,200}?)[ ,(]*(?:https?://)?(?:[a-z]+\.)?loc\.gov/[\w./%-]*\)?\.?)", re.I)
_CONDITION = re.compile(r"\b(?:but|except|however|may|might|only|outside|unless|although|though|not|permission|copyright\w*|restricted|elsewhere|reserved|prohibited|forbidden|commercial\w*|fees?|rights (?:are )?held|due|must)\b|;"
                        r"|[a-z]{3,}\. ", re.I)             # a second sentence
_LIMIT = re.compile(r"[^.]*(?:may be restricted|(?:is|are) restricted|restricted:|restrictions? appl|rights? (?:are |is )?(?:held|owned|reserved)|not (?:for|be) (?:publication|publish\w*|reproduc\w*)|"
                    r"without (?:the )?(?:written )?permission|permission (?:is|of|from)|under copyright|copyright (?:is )?(?:held|owned|by)|not evaluated|undetermined|unknown)[^.]*", re.I)


def limits(statements):
    """The sentence of a longer rights text that names a limit, or None."""
    for s in statements:
        m = _LIMIT.search(" ".join(re.sub(r"<[^>]+>", " ", str(s)).split()))
        if m: return m[0].strip()[:160]
    return None


def loc(statements):
    """`statements`: every rights text the item has. All must say it: one that says something else is a refusal."""
    said = [" ".join(re.sub(r"<[^>]+>", " ", str(s)).split()) for s in statements]; said = [s for s in said if s]
    if not said: return None, "its page does not say whether it may be published"
    for s in said:
        m = _NONE_KNOWN.fullmatch(s)
        if not m or _CONDITION.search(m["see"] or ""): return None, "the Library of Congress says about it: %s" % s[:160].rstrip(". ")
    return entry("loc-none-known"), None


def music(text):
    l = _by_name(_words(text))
    if not l:
        limited = re.search(r"\b(nc|nd|sa|non.?commercial|no.?deriv\w*|personal use)\b", _words(text))
        return None, "its license (%s) %s" % (" ".join(str(text or "").split())[:60], "does not allow a video that anybody may use, change or earn with" if limited else
                                              "is not on the list in READ ME.txt. Use a track with a license from that list, or ask its maker and write: license: I have written permission")
    if l["share_alike"]: return None, "its license (%s) would oblige you to share your whole video under the same license" % l["name"]
    if not l["music"]: return None, "its license (%s) is not one for music" % l["name"]
    return l, None
