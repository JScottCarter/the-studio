"""The free music with the real site, on Windows. Light: two questions for the list and three tracks (about 15 MB). No sound is heard.

    python tests\\studiotest\\free_music_try.py <an empty folder>

Everything is written in that folder, nothing in the person's music or settings. SPDX-License-Identifier: GPL-3.0-or-later"""
import collections
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from PySide6.QtCore import QCoreApplication, QTimer, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from studio.rooms import free_music as fm, music_choices as mc


def heard(file):
    """Does Windows play it? Silent: the volume is 0. Returns the milliseconds it got to, and its length."""
    player, out = QMediaPlayer(), QAudioOutput(); out.setVolume(0); player.setAudioOutput(out); player.setSource(QUrl.fromLocalFile(file)); player.play()
    QTimer.singleShot(2500, app.quit); app.exec(); got = player.position(), player.duration(), player.errorString()
    player.stop(); player.setSource(QUrl()); return got


here = os.path.abspath(sys.argv[1]); os.makedirs(here, exist_ok=True); assert not os.listdir(here), "the folder must be empty"
app = QCoreApplication([]); fm.home = lambda: os.path.join(here, "cache"); music, bad = os.path.join(here, "music"), []
t = time.time(); library = fm.fetch_list(); print("LIST %d pieces in %.1f s" % (len(library.pieces), time.time() - t))
with open(os.path.join(fm.home(), "list.json"), encoding="utf-8") as f: raw = json.load(f)
kept = {p.title for p in library.pieces}
print("LEFT OUT", [(r.get("title"), r.get("license"), r.get("length"), r.get("url")) for r in raw["pieces"] if " ".join(str(r.get("title")).split())[:120] not in kept][:10])
print("MOODS", library.moods); print("STYLES", library.styles)
print("FOLDERS", dict(collections.Counter(fm.folder_for(p) for p in library.pieces)))
t = time.time(); found = fm.search(library, "Calming", "", (60, 180), "piano"); print("SEARCH %d found in %.0f ms: %s" % (len(found), 1000 * (time.time() - t), [p.title for p in found[:5]]))
if len(library.pieces) < 1000: bad.append("the list is short")
if not library.styles: bad.append("no styles")
for piece in (found[0], fm.search(library, "Uplifting")[0], fm.search(library, "Suspenseful")[0]):
    t = time.time(); file = fm.fetch(piece); took = time.time() - t; at, length, error = heard(file)
    rel = fm.use(piece, file, music); again = fm.use(piece, file, music); note = mc.read_note(mc.track_path(music, rel))
    print("TRACK %s: %.1f MB in %.1f s; played to %d ms of %d (list says %d s) %s\n  %s\n  %s" % (piece.title, os.path.getsize(file) / 1e6, took, at, length, piece.seconds, error, rel, note))
    if again != rel: bad.append("copied twice: " + rel)
    if at < 500 or abs(length / 1000 - piece.seconds) > 3: bad.append("does not play as it should: " + rel)
    if mc.licence_of(note["license"], mc.licences())["id"] != "cc-by-4.0": bad.append("license: " + rel)
print("RESULT", "failed: " + "; ".join(bad) if bad else "passed")
