"""Free music from the internet: the list of one maker, the search in it, and one piece fetched. No Qt here.
SPDX-License-Identifier: GPL-3.0-or-later

    free_music.saved()                      # the list kept on this computer, or None. Asks nobody
    free_music.fetch_list()                 # asks the site for the list and keeps it. Blocks: call it from a worker thread
    free_music.search(library, mood, style, length, words)
    free_music.fetch(piece, progress)       # the piece's file in the cache. Blocks
    free_music.use(piece, file, folder)     # a copy in the person's music folder with its note. Returns its place (rel)

The music is by Kevin MacLeod, https://incompetech.com, all under CC BY 4.0. The site offers the list to programs
(https://incompetech.com/agent-section/). Each piece names its own license and credit line there; one that names another
license, or none, is left out here. Nothing about the person or the video is sent, only the address of the file asked for.
"""
from dataclasses import dataclass, field
import hashlib
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request

from studio.core import atomic, paths
from studio.setup import certificates, download

from . import music_choices as mc

HOST = "incompetech.com"
BASE = "https://incompetech.com/music/royalty-free/"
MAKER = "Kevin MacLeod"
AGENT = "the-studio/1.0 (desktop video editing tool; https://github.com/JScottCarter/the-studio)"      # the project's address, never the person's
LICENCE, LICENCE_NAME = "creativecommons.org/licenses/by/4.0", "CC BY 4.0"
LENGTHS = (("Any length", None), ("Under 1 minute", (0, 60)), ("1 to 3 minutes", (60, 180)), ("3 to 6 minutes", (180, 360)), ("Over 6 minutes", (360, 1e9)))
MOST_LIST, MOST_FILE = 20 << 20, 300 << 20         # bytes
KEPT = 30                                          # pieces that stay in the cache
WAITS, SILENCE = (1, 3), 10                        # seconds between two tries, and before a silent site counts as gone
_one = threading.Lock()                            # one question at a time: two may not write the same file
CALM = {"calming", "relaxed", "somber", "mystical"}
LIVELY = {"bright", "bouncy", "grooving", "uplifting", "driving", "humorous", "action", "epic"}
TENSE = {"dark", "eerie", "mysterious", "unnerving", "suspenseful", "intense", "aggressive"}


@dataclass
class Piece:
    id: str
    title: str
    url: str
    credit: str
    page: str
    seconds: float
    moods: list
    style: str = ""
    instruments: str = ""
    about: str = ""
    uploaded: str = ""


@dataclass
class Library:
    pieces: list = field(default_factory=list)
    fetched: float = 0.0

    def get(self, id): return next((p for p in self.pieces if p.id == id), None)

    @property
    def moods(self):
        """The moods of two pieces or more, the most used first."""
        return _common(m for p in self.pieces for m in p.moods)

    @property
    def styles(self): return _common(p.style for p in self.pieces if p.style)


def _common(words):
    count = {}
    for x in words: count[x] = count.get(x, 0) + 1
    return [x for x in sorted(count, key=lambda x: (-count[x], x)) if count[x] > 1]


# ---------------------------------------------------------------- asking the site
def allowed(address):
    """Only the music part of this one site, over a secure connection."""
    try: u = urllib.parse.urlsplit(address); port = u.port
    except (ValueError, TypeError): return False
    path = urllib.parse.unquote(u.path)
    return u.scheme == "https" and u.hostname in (HOST, "www." + HOST) and port in (None, 443) and u.username is None \
        and path.startswith("/music/royalty-free/") and ".." not in path.split("/")


class Refused(download.DownloadError):
    """With words that are written for the Music page."""


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl): raise Refused("The music site sent the Studio to another address, so nothing was fetched.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Opener:
    """Made anew for each question, so that a root certificate Windows has just added is seen."""
    @staticmethod
    def open(request, timeout): return urllib.request.build_opener(_Stay).open(request, timeout=timeout)


def home(): return os.path.join(paths.cache_dir(), "free_music")


def _fetch(address, dest, most, progress=None):
    if not allowed(address): raise Refused("That address is not on the music site, so nothing was fetched.")

    def told(done, total):
        if max(done, total or 0) > most: raise Refused("The music site sent a file that is far too large, so it was not kept.")
        return progress(done, total) if progress else None
    try: return download.fetch(address, dest, progress=told, waits=WAITS, timeout=SILENCE, opener=_Opener, agent=AGENT)
    except Refused: raise
    except download.NoSpace as e: raise Refused("The disk is full. Free up some room and try again.") from e
    except download.DownloadError as e:
        why = certificates.refusal(e.__cause__) if e.__cause__ else None
        if why is not None: raise Refused(certificates.sentence("The music", why)) from e
        raise Refused("The music site did not give the file. Check the internet connection and try again.") from e


def fetch_list(progress=None):
    """The newest list from the site. The one kept before is only replaced by a list that can be read."""
    with _one: return _fetch_list(progress)


def _fetch_list(progress):
    here = paths.ensure(home()); fresh = {}
    for name in ("pieces.json", "genre.json"):
        new = os.path.join(here, "new_" + name)
        for old in (new, new + ".part"):
            if os.path.isfile(old): os.remove(old)
        try: fresh[name] = atomic.read_json(_fetch(BASE + name, new, MOST_LIST, progress), None)
        except (ValueError, RecursionError): fresh[name] = None
        except download.DownloadError:
            if name == "pieces.json": raise
            fresh[name] = None                                # without the names of the styles the list still works
        finally:
            if os.path.isfile(new): os.remove(new)
    data = {"fetched": time.time(), "pieces": fresh["pieces.json"], "genres": fresh["genre.json"]}
    library = read(data)
    if not library.pieces: raise download.DownloadError("The music site's list could not be read. Try again later.")
    atomic.write_json(os.path.join(here, "list.json"), data, keep_bak=False)
    return library


def saved():
    try: library = read(atomic.read_json(os.path.join(home(), "list.json"), None))
    except (OSError, ValueError, RecursionError): return None
    return library if library.pieces else None


# ---------------------------------------------------------------- reading the list
def _words(v, most=400): return " ".join(str(v).split())[:most] if isinstance(v, (str, int, float)) else ""


def _seconds(v):
    m = re.fullmatch(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})", _words(v))
    return float(int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])) if m else 0.0


def _styles(data):
    """{number as text: name}, whichever way the site writes it."""
    if isinstance(data, dict):
        inner = next((v for v in data.values() if isinstance(v, (list, dict))), None)
        if inner is not None and len(data) == 1: return _styles(inner)
        return {str(k): _words(v, 60) for k, v in data.items() if isinstance(v, str)}
    out = {}
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict): continue
        number = next((row[k] for k in ("id", "genre_id", "genreID", "number", "key") if k in row), None)
        name = next((row[k] for k in ("name", "genre", "title", "value") if isinstance(row.get(k), str)), "")
        if number is not None and name: out[str(number)] = _words(name, 60)
    return out


def read(data):
    data = data if isinstance(data, dict) else {}
    styles, out, seen = _styles(data.get("genres")), [], set()
    for row in data["pieces"] if isinstance(data.get("pieces"), list) else []:
        if not isinstance(row, dict): continue
        title, credit, url, seconds = _words(row.get("title"), 120), _words(row.get("credit")), _words(row.get("url"), 1000), _seconds(row.get("length"))
        licence = re.sub(r"^https?://(?:www\.)?", "", _words(row.get("license")).lower()).rstrip("/")
        url = urllib.parse.quote(url, safe=":/%?&=~,()'!*@+;$")
        if not (title and credit and seconds > 0 and licence == LICENCE and allowed(url) and url.lower().endswith(".mp3")) or url in seen: continue
        seen.add(url); isrc = _words(row.get("isrc"), 20)
        out.append(Piece(hashlib.sha1(url.encode()).hexdigest()[:12], title, url, credit,
                         BASE + "index.html" + ("?isrc=" + isrc if re.fullmatch(r"[A-Za-z0-9]{12}", isrc) else ""), seconds,
                         [m for m in (x.strip() for x in _words(row.get("feel")).split(",")) if m], styles.get(_words(row.get("genre")), ""),
                         _words(row.get("instruments")), _words(row.get("description"), 2000), _words(row.get("uploaded"), 10)))
    when = data.get("fetched")
    return Library(out, float(when) if type(when) in (int, float) else 0.0)


# ---------------------------------------------------------------- searching it, on this computer
def suits(piece, video):
    """Is its length right for a video of so many seconds? A track may be repeated or end early, so only the far too short and the far too long are not."""
    return min(video, 90) <= piece.seconds <= max(360, 1.5 * video)


def search(library, mood="", style="", length=None, words="", video=0):
    """The pieces that fit, the best first, and among them first those whose length suits a video of `video` seconds. A word counts most in the name, then in the instruments, mood and style."""
    asked = re.findall(r"\w+", str(words).lower())[:8]
    rows = [p for p in library.pieces if (not mood or mood in p.moods) and (not style or p.style == style) and (not length or length[0] <= p.seconds < length[1])]
    scored = []
    for p in rows:
        places = ((p.title, 4), (p.instruments, 3), (" ".join(p.moods) + " " + p.style, 3), (p.about, 1))
        found = [max((worth for text, worth in places if re.search(r"\b" + re.escape(x), text.lower())), default=0) for x in asked]
        if not asked or any(found): scored.append((sum(1 for f in found if f), sum(found), p))
    if any(n == len(asked) for n, _, _ in scored): scored = [s for s in scored if s[0] == len(asked)]       # all the words, when some piece has them all
    # with one mood among few a piece is more of that mood; then the newest first
    scored.sort(key=lambda s: s[2].uploaded, reverse=True)
    scored.sort(key=lambda s: (-s[0], bool(video) and not suits(s[2], video), -s[1], len(s[2].moods) if mood else 0))
    return [p for _, _, p in scored]


def folder_for(piece):
    """Which mood folder it goes in. The engine and the AI know a track's mood by its folder."""
    moods = {m.lower() for m in piece.moods}
    if piece.seconds < 30: return "intro"
    return max((("calm", CALM), ("upbeat", LIVELY), ("dramatic", TENSE)), key=lambda x: len(moods & x[1]))[0]          # the first of equals


# ---------------------------------------------------------------- one piece
def _file_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title); name = " ".join(name.split()).strip(". ")[:80].rstrip(". ")
    if not name or re.fullmatch(r"(?i)con|prn|aux|nul|com[\d¹²³]|lpt[\d¹²³]", name.split(".")[0].strip()): name = ("Track " + name).strip()
    return name + ".mp3"


def fetch(piece, progress=None):
    """Its file in the cache, fetched when it is not there. progress(done, total) may return False to stop."""
    with _one: return _fetch_piece(piece, progress)


def _fetch_piece(piece, progress):
    place = os.path.join(home(), "pieces", piece.id); file = os.path.join(place, _file_name(piece.title))
    if not os.path.isfile(file):
        _tidy()
        if os.path.isfile(file + ".part"): os.remove(file + ".part")               # the site may have another recording there now
        _fetch(piece.url, file, MOST_FILE, progress)
        with open(file, "rb") as f: head = f.read(3)
        if not (head == b"ID3" or len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
            os.remove(file); raise download.DownloadError("What the music site sent is not music. Try again later.")
    try: os.utime(place)
    except OSError: pass
    return file


def _tidy():
    root = os.path.join(home(), "pieces")
    try: old = sorted((e for e in os.scandir(root) if e.is_dir()), key=lambda e: e.stat().st_mtime, reverse=True)[KEPT - 1:]
    except OSError: return
    for e in old: shutil.rmtree(e.path, ignore_errors=True)


def sign(note):
    """What tells one piece from another in the notes."""
    return note["source"], note["credit"]


def in_folder(piece, folder):
    """Its place in the music folder when it was put there before, or ""."""
    for mood in mc.moods(folder):
        for name in sorted(os.listdir(os.path.join(folder, mood))):
            file = os.path.join(folder, mood, name)
            if name.lower().endswith(".mp3") and name.lower().startswith(_file_name(piece.title)[:-4].lower()) \
                    and sign(mc.read_note(file)) == (piece.page, piece.credit): return mood + "/" + name
    return ""


def use(piece, file, folder):
    """A copy in the person's music folder, with the note that says where it is from, its license and its credit."""
    rel = in_folder(piece, folder)
    if rel: return rel
    mood = folder_for(piece)
    paths.ensure(os.path.join(folder, mood))                  # "dramatic" is not one of the folders the Studio makes at first
    rel = mc.add_track(file, folder, mood)
    copy = mc.track_path(folder, rel)
    try: mc.write_note(copy, piece.page, LICENCE_NAME, piece.credit)
    except (OSError, ValueError):                             # without its note nobody could use it, and the next try would add another
        os.remove(copy); raise
    return rel
