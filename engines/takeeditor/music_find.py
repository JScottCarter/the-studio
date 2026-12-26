"""Music and sound under the talk: your own tracks, listened to and measured, and an AI's suggestions if you want them.

    python music_find.py --make-folder [--folder <music folder>]      makes the folder, its mood folders and a READ ME
    python music_find.py <edit folder> --list [--folder <music folder>]
    python music_find.py <edit folder> --video <name> [--folder <music folder>] --ai manual [--reply <file>]

  --list      reads every track in the music folder: how long, how loud (BS.1770) and how high its peak is, what its note
              says, and whether its license allows this use. Writes <edit>\\music\\tracks.json. A track is measured once.
  --ai manual writes the question for an AI, <edit>\\music\\PASTE_music.md, and sends nothing. The Studio asks you before
              it sends that text, or you paste it into any AI yourself. --reply reads the answer, keeps what the rules
              allow and writes <edit>\\music\\music.json. Nothing is in the video until you approve it (music_apply.py).

The music folder (default: Music\\Video Music in your user folder; "music_folder" in editor_settings.json):
  calm\\  upbeat\\  intro\\  ending\\  effects\\     one folder per mood; the AI knows a track's mood only by its folder
  Beside every track a note with the same name and .txt:   My Track.mp3  ->  My Track.txt
      source: where it came from (the page's address, or "my own recording")
      license: the exact name of a license from the list (media_licences.json): READ ME.txt in the folder has them all
      credit: the line to print in the description, when the license asks for one
  A track with no note, or with a license that is not on the list, is REFUSED: never offered, never mixed in. The note is
  your statement; the editor cannot check it. It only refuses to use music nobody has vouched for.
This program downloads nothing and sends nothing. The captions, and the tracks' names, moods, lengths and loudness are in
the question. No sound is.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse, glob, hashlib, json, os, re, subprocess, sys, time
import numpy as np
import extras_common as ec, media_licence, voice_master
from render_common import find_ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = (".mp3", ".wav", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".aif", ".aiff")
MOODS = ("calm", "upbeat", "intro", "ending", "effects")
RATE = 48000
OLD_READ_ME = "5f65baae11248e60a9a074ed573d5cc8672f3467b45263b118f8cc3b4ec11dff"      # the text before version 2, replaced when nobody changed it
README = """Video Music: the folder the Studio looks in for music and sounds.

Put each track in the folder for its mood:  calm, upbeat, intro, ending, effects.
(You can add more folders. The folder's name is what an AI is told about the track.)

EVERY track needs a note beside it. The Music page can write it for you. By hand it is a text file with the same name:
  For "Morning Walk.mp3" make "Morning Walk.txt" with these three lines:

      source: https://the page you got it from   (or: my own recording)
      license: one of the names below, exactly as it is written there
      credit: the line the license asks you to print, or leave it empty

These licenses can be used:
%s
Any other license is refused, and so is a track without a note. Licenses marked NC (non-commercial), ND (no changes) or
SA (share alike) cannot be used for music under a video.
"_EXAMPLE note.txt" in this folder is a note you can copy.

A license does not keep a video from being claimed. YouTube's Content ID and other apps compare the sound itself. They do
not read notes or credits, so they can still mute, block or claim a video with music you are allowed to use.
  - Safest: music you recorded yourself. On YouTube, its own Audio Library (in YouTube Studio) is safe too, but YouTube
    does not say that you may use those tracks in videos for other apps.
  - Before you publish, upload the video as unlisted and look at its "Checks" or "Restrictions".
"""
BRIEF = """You are the re-recording mixer on a talking-head video. Your job: decide where music or a sound would help the
viewer, and where it would only get in the way. You suggest; the owner approves each suggestion.
A program lays in exactly what the owner approves, at exactly the level you give. It does not think. You are the expert.
You cannot hear the tracks. You know what was measured: the folder (its mood), the name, the length and the loudness.
Nothing more. Say so.

## The video
Length: %(length).1f s. Somebody speaks from %(first).1f s to %(last).1f s. The captions, with the seconds each is on screen:

%(captions)s

## The tracks the owner has (use these names exactly; there are no others)
%(tracks)s
"rises to" is the highest peak above the track's own loudness: 8 to 12 dB is even, dense music; 16 or more has loud
single hits or long soft parts and draws attention to itself under a voice.
%(free)s
## Levels
The program measures each track and turns it, so a loud and a quiet track come out the same. You only give two numbers,
in LU below the voice:
- "under": while somebody speaks. 20 is the usual start; 18 for a light, lively piece, 24 or more for a serious one.
  Allowed: 10 to 34.
- "gap": where nobody speaks. 14 is the usual start. Allowed: 6 to 34, never more than "under".
- "dips": true and the program follows the voice by itself: down half a second before a word, up again only in silences
  longer than 1.5 s. You do not have to split a piece around the pauses. false keeps it at "under" all the way.

## Rules
- This is a spoken video. The voice is the content. No music is a good answer, and for a short, serious or formal
  piece it is often the right one. Say why in "note".
- Usual places: a few seconds in under the opening, then out; under the ending, held through the last words and the
  close. Music under the whole talk only when the piece is light and long enough to want it.
- Start and stop on a caption's start or end, never mid-sentence. fade_in 0.5 to 2 s, fade_out 1.5 to 4 s.
- At most one piece of music at a time. No more than about a third of the video under music unless it is one bed.
- "loop": true plays a track again from its start, with a crossfade, when its place is longer than the track. Only for
  calm, even music. Otherwise it simply ends.
- A sound from "effects" is short and marks one moment. Use one only where the words name the thing. It may lie over music.
- Pick by mood folder: intro for openings, ending for closes, calm or upbeat for beds. If no track fits, suggest none.

## Reply
Reply with this JSON object and nothing else:
{"cues": [{"t0": 0.0, "t1": 9.5, "track": "intro/Name.mp3", "role": "opening | ending | whole | bed | effect",
           "under": 20, "gap": 14, "dips": true, "fade_in": 1.0, "fade_out": 3.0, "loop": false,
           "why": "one sentence the owner can judge it by"}],
 "note": "one or two sentences to the owner: what you chose and what you left silent, and that you could not hear the tracks"%(ask)s}
"""
FREE_MOODS = ("Action", "Aggressive", "Bouncy", "Bright", "Calming", "Dark", "Driving", "Eerie", "Epic", "Grooving", "Humorous", "Intense", "Mysterious", "Mystical", "Relaxed", "Somber", "Suspenseful", "Unnerving", "Uplifting")
FREE = """
## A library of free music
The owner can also search a library of free music. Always name one to three searches that would find the music
that suits this talk best, the best first, also when you think that the talk is better without music: the owner may want music all
the same. In that case choose what would harm the words least, and say your doubt in "why". "mood" is one of: %s. "words" is one or two plain words for an instrument or a style, such as piano or strings, or "".
"why" is one sentence. You suggest what to look for, not a track. "look_for" is never empty.
"""
ROLES = ("opening", "ending", "whole", "bed", "effect")


# ---- sound files
def ffmpeg():
    f = find_ffmpeg("ffmpeg", "MUSIC") and find_ffmpeg("ffprobe", "MUSIC") and find_ffmpeg("ffmpeg", "MUSIC")
    return f or sys.exit("MUSIC the free program FFmpeg is needed for music and was not found. Install the editing engine again in Settings, or set TAKEEDITOR_FFMPEG and TAKEEDITOR_FFPROBE to where they are.")


def decode(src, raw, channels=2, start=False, seek=None, seconds=None):
    """any sound file or video -> its samples, 48,000 a second, in the file `raw`, read from there as they are needed.
    start: silence is put in front when the sound begins after the picture, so that sample 0 is the video's second 0.
    A decode that stops half way gives nothing, never a sound that ends early."""
    cmd = [ffmpeg(), "-nostdin", "-v", "error", "-y"] + (["-ss", "%.6f" % seek] if seek else []) + ["-i", src, "-map", "0:a:0", "-vn"]
    if seconds: cmd += ["-t", "%.6f" % seconds]
    if start: cmd += ["-af", "aresample=%d:async=1:first_pts=0" % RATE]
    r = subprocess.run(cmd + ["-ac", str(channels), "-ar", str(RATE), "-f", "f32le", raw], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **ec.QUIET)
    if r.returncode: ec.drop(raw)
    n = os.path.getsize(raw) // (4 * channels) if os.path.exists(raw) else 0
    return np.memmap(raw, "<f4", "r", shape=(n, channels)) if n else np.zeros((0, channels), np.float32)


# ---- the folder and its notes
def music_folder(arg=None, SET=None):
    return os.path.abspath(arg or (SET or {}).get("music_folder") or os.path.join(os.path.expanduser("~"), "Music", "Video Music"))


def read_note(track):
    """the note beside the track: {"source", "license", "credit"}, or None when there is none"""
    try:
        with open(os.path.splitext(track)[0] + ".txt", encoding="utf-8-sig", errors="replace") as f: lines = f.read().splitlines()
    except OSError: return None
    n = {"source": "", "license": "", "credit": ""}
    for ln in lines:
        m = re.match(r"\s*(source|license|licence|credit)\s*:\s*(.*)", ln, re.I)
        if m: n[m.group(1).lower().replace("licence", "license")] = m.group(2).strip()
    return n


def judge(track):
    """(note, the licence from the list or None, why it is refused or None)"""
    n = read_note(track)
    if n is None: return {}, None, "it has no note beside it. Say where it came from and what its license is"
    if not n["source"]: return n, None, "its note does not say where it came from. Fill in the source"
    if not n["license"]: return n, None, "its note names no license. Pick the one its page names"
    lic, why = media_licence.music(n["license"])
    if why: return n, None, why
    if lic["credit"] and not n["credit"]: return n, lic, "its license (%s) asks for a credit line, and the note has none. Copy the line from the track's page" % lic["name"]
    return n, lic, None


def tracks_in(folder):
    return [p for p in sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*"), recursive=True), key=str.lower)
            if os.path.splitext(p)[1].lower() in KINDS and os.path.isfile(p)]


def scan(folder, edit, all_=True):
    """Every track under the folder, as in tracks.json. What was measured is kept in the folder, so each track is
    listened to once, whichever video asks. all_ False: a refused track is not listened to."""
    keep = [os.path.join(folder, "_measured.json"), os.path.join(edit, "music", "measured.json")]
    known = {}
    for p in keep:
        old = ec.read_json(p)
        for k, v in old.items() if isinstance(old, dict) else []:
            if isinstance(v, dict) and all(q in v for q in ("size", "mtime_ns", "seconds", "lufs", "peak")): known.setdefault(k, v)
    out, new, files = [], False, tracks_in(folder)
    for i, p in enumerate(files):
        rel = os.path.relpath(p, folder).replace("\\", "/"); note, lic, why = judge(p); s = os.stat(p); m = known.get(rel)
        if not (m and m["size"] == s.st_size and m["mtime_ns"] == s.st_mtime_ns):
            m = None
            if all_ or not why:
                print("MUSIC listening to %s (%d/%d)" % (rel, i + 1, len(files)), flush=True)
                m = known[rel] = dict(listen(p, edit), size=s.st_size, mtime_ns=s.st_mtime_ns); new = True
        if m and not why:
            if not m["seconds"]: why = "it cannot be read as sound. The file may be damaged"
            elif m["lufs"] is None: why = "there is no sound in it"
        t = {"rel": rel, "file": p, "mood": rel.split("/")[0] if "/" in rel else "", "seconds": m and m["seconds"], "lufs": m and m["lufs"], "peak": m and m["peak"],
             "note": note, "licence": lic["id"] if lic and not why else None, "refused": why}
        if why: print("MUSIC refused %s: %s" % (rel, why), flush=True)
        out.append(t)
    if new:
        here = {t["rel"] for t in out}; known = {k: v for k, v in known.items() if k in here}
        for p in keep:
            try: ec.write_json(p, known); break
            except OSError: continue                                      # a folder nobody may write in: kept with the edit
    return out


def listen(path, edit):
    raw = os.path.join(edit, "music", "listening_%d.f32" % os.getpid()); os.makedirs(os.path.dirname(raw), exist_ok=True)
    try:
        x = decode(path, raw); n = len(x)
        if not n: return dict(seconds=None, lufs=None, peak=None)
        m = voice_master.measure(x, RATE)
        if m["lufs"] <= -69 and m["true_peak"] > -60 and n < RATE:                # shorter than the measure asks for: a click, a knock
            m["lufs"] = voice_master.measure(np.tile(x, (-(-RATE // n), 1)), RATE)["lufs"]
        quiet = m["lufs"] <= -69
        return dict(seconds=round(n / RATE, 3), lufs=None if quiet else round(m["lufs"], 1), peak=None if m["true_peak"] < -139 else round(m["true_peak"], 1))
    finally:
        x = None; ec.drop(raw)


def make_folder(folder):
    names = "".join("      %s%s\n" % (l["name"], "   (needs the credit line)" if l["credit"] else "") for l in media_licence.licences() if l["music"] and not l["share_alike"])
    for m in MOODS: os.makedirs(os.path.join(folder, m), exist_ok=True)
    for fn, text in (("READ ME.txt", README % names), ("_EXAMPLE note.txt", "source: https://example.org/the-page-of-the-track\nlicense: CC BY 4.0\ncredit: \"Track Name\" by Artist Name, CC BY 4.0\n")):
        p = os.path.join(folder, fn)
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as f: ours = hashlib.sha256(f.read().encode()).hexdigest() == OLD_READ_ME
        except OSError: ours = True
        if ours: ec.write_text(p, text)
    print("MUSIC the folder is ready: %s" % folder)


# ---- the AI's question and its answer
def parse(text):
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S); text = m.group(1) if m else text
    d = json.loads(text[text.find("{"):text.rfind("}") + 1])
    if not isinstance(d, dict): raise ValueError("it is not a JSON object")
    return json.loads(json.dumps(d, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8"))      # half an emoji cannot be written to a file


def question(length, cues, good, free=False):
    about = lambda t: "- %s   (%s, %d:%02d, %.0f LUFS, rises to %.0f dB above that%s)" % (
        t["rel"], t["mood"] or "no mood folder", t["seconds"] // 60, t["seconds"] % 60, t["lufs"], max(0, t["peak"] - t["lufs"]), ", must be credited" if t["note"].get("credit") else "")
    return BRIEF % {"length": length, "first": cues[0][0], "last": max(c[1] for c in cues), "captions": "\n".join("%6.1f - %6.1f  %s" % (a, b, " ".join(l)) for a, b, l in cues),
                    "tracks": "\n".join(about(t) for t in good) or "(none yet)", "free": FREE % ", ".join(FREE_MOODS) if free else "",
                    "ask": ',\n "look_for": [{"mood": "Calming", "words": "piano", "why": "one sentence"}]' if free else ""}


def suggestions(d, length, cues, good):
    """what the rules allow of the reply, as cues of version 2"""
    by = {t["rel"].lower(): t for t in good}; edges = sorted({0.0, length} | {min(length, t) for c in cues for t in c[:2]}); snap = lambda t: min(edges, key=lambda e: abs(e - t))
    keep, last = [], -1.0; rows = d.get("cues") if isinstance(d.get("cues"), list) else []
    for c in sorted((c for c in rows if isinstance(c, dict)), key=lambda c: ec.number(c.get("t0"), 0.0)):
        t, t0, t1 = by.get(str(c.get("track", "")).replace("\\", "/").lower()), ec.number(c.get("t0")), ec.number(c.get("t1"))
        if t0 is None or t1 is None: print("MUSIC left out the suggestion for %s: it does not say from when to when" % str(c.get("track"))[:80]); continue
        role = c.get("role") if c.get("role") in ROLES else "effect" if t and t["mood"] == "effects" else "bed"; asked = t0
        if role == "effect": t0, t1 = max(0.0, t0), min(length, t1)             # it marks a moment: a word, not a caption's edge
        else: t0, t1 = snap(t0), snap(t1)
        why = ("\"%s\" is not a track that can be used" % str(c.get("track"))[:80] if not t else "it is under a second long" if t1 - t0 < (0.1 if role == "effect" else 1.0) else
               "it starts before the one before it ends" if role != "effect" and t0 < last - 0.01 else None)
        if why: print("MUSIC left out the suggestion at %.1f s: %s" % (asked, why)); continue
        num = lambda k, dflt, a, b: round(min(b, max(a, ec.number(c.get(k), dflt))), 2)
        under = num("under", 20.0, 10.0, 34.0)
        keep.append({"t0": round(t0, 2), "t1": round(t1, 2), "track": t["rel"], "file": t["file"], "role": role, "under": under, "gap": min(under, num("gap", 14.0, 6.0, 34.0)),
                     "dips": c.get("dips") is not False, "fade_in": num("fade_in", 0.05 if role == "effect" else 1.0, 0.02, 4.0), "fade_out": num("fade_out", 0.3 if role == "effect" else 2.5, 0.02, 6.0),
                     "loop": c.get("loop") is True, "why": " ".join(str(c.get("why", "")).split())[:300], "mood": t["mood"], "seconds": t["seconds"]})
        if role != "effect": last = t1
    return keep


def searches(d):
    """what the AI would look for in the library of free music"""
    out, known = [], {m.lower(): m for m in FREE_MOODS}
    for row in d.get("look_for") if isinstance(d.get("look_for"), list) else []:
        if not isinstance(row, dict): continue
        mood, words = known.get(str(row.get("mood", "")).strip().lower(), ""), " ".join(re.findall(r"[^\W\d_]+", str(row.get("words") or ""))[:3])[:40]
        if (mood or words) and len(out) < 3: out.append({"mood": mood, "words": words, "why": " ".join(str(row.get("why") or "").split())[:300]})
    return out


def video_name(edit, asked):
    if asked: v = os.path.basename(asked.replace("\\", "/")); return v[:-4] if v.lower().endswith(".mp4") else v
    found = sorted(glob.glob(os.path.join(glob.escape(edit), "*_16x9.mp4"))) + sorted(glob.glob(os.path.join(glob.escape(edit), "*_9x16.mp4")))
    return os.path.basename(found[0])[:-4] if found else sys.exit("MUSIC there is no finished video in %s. Make the video first." % edit)


def suggest(a, edit, folder):
    name = video_name(edit, a.video); mp4 = os.path.join(edit, name + ".mp4"); base = name.rsplit("_", 1)[0]
    cues = next((c for c in (ec.description(edit, n)["cues"] for n in (name, base + "_16x9", base + "_9x16")) if c), None)
    if not os.path.isfile(mp4) or not cues: sys.exit("MUSIC there is no finished video with captions in %s. Make the video first." % edit)
    tracks = scan(folder, edit, all_=False); good = [t for t in tracks if not t["refused"]]
    if not good and not a.free:
        sys.exit("MUSIC no track in %s can be used%s. Nothing was sent. Each track needs a note beside it: see READ ME.txt in that folder." % (
            folder, " (%d refused)" % len(tracks) if tracks else ": the folder is empty"))
    was = ec.probe(mp4); length = was["seconds"] if was and was["seconds"] else max(c[1] for c in cues); out = os.path.join(edit, "music")
    paste = ec.write_text(os.path.join(out, "PASTE_music.md"), question(length, cues, good, a.free))
    if not a.reply:
        print("MUSIC nothing was sent. Paste %s into any AI chat, save its reply to a file, then run this again with --reply <that file>." % paste); return
    try:
        with open(a.reply, encoding="utf-8-sig") as f: d = parse(f.read())
    except (OSError, ValueError): sys.exit("MUSIC the AI's reply could not be read as a list of suggestions. Nothing was changed. Ask it again.")
    keep = suggestions(d, length, cues, good)
    ec.write_json(os.path.join(out, "music.json"), {"version": 2, "video": name, "length": round(length, 2), "folder": folder, "note": " ".join(str(d.get("note", "")).split())[:600], "cues": keep, "look_for": searches(d) if a.free else []})
    for c in keep: print("MUSIC %d:%04.1f to %d:%04.1f  %s, %g dB under the voice: %s" % (c["t0"] // 60, c["t0"] % 60, c["t1"] // 60, c["t1"] % 60, c["track"], c["under"], c["why"][:90]), flush=True)
    print("MUSIC %d suggestion(s). Nothing is in the video yet: open the list to approve." % len(keep))


def main():
    for s in (sys.stdout, sys.stderr): s.reconfigure(errors="replace")            # a track's name may hold letters this console has not
    ap = argparse.ArgumentParser()
    ap.add_argument("edit", nargs="?"); ap.add_argument("--video"); ap.add_argument("--folder"); ap.add_argument("--list", action="store_true"); ap.add_argument("--make-folder", action="store_true"); ap.add_argument("--free", action="store_true", help="also ask which free music to look for")
    ap.add_argument("--ai", choices=["manual"], default="manual"); ap.add_argument("--reply", help="the AI's saved reply (JSON)")
    ap.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)          # the old window still gives it; nothing is sent from here
    a = ap.parse_args(); SET = {}
    for p in [os.path.join(HERE, "editor_settings.json")] + ([os.path.join(os.path.dirname(os.path.abspath(a.edit)), "editor_settings.json")] if a.edit else []):
        s = ec.read_json(p); SET.update(s if isinstance(s, dict) else {})
    folder = music_folder(a.folder, SET)
    if a.make_folder: return make_folder(folder)
    if not a.edit: sys.exit("MUSIC name the edit folder.")
    edit = os.path.abspath(a.edit); ffmpeg()
    if not os.path.isdir(folder) and (a.list or a.folder or not a.free): sys.exit("MUSIC there is no music folder yet (%s). Make it with: music_find.py --make-folder, then put tracks in it, each with its note." % folder)
    if not a.list: return suggest(a, edit, folder)
    tracks = scan(folder, edit)
    ec.write_json(os.path.join(edit, "music", "tracks.json"), {"version": 2, "folder": folder, "tracks": tracks})
    print("MUSIC listed %d track(s), %d usable" % (len(tracks), sum(not t["refused"] for t in tracks)))


if __name__ == "__main__":
    try: main()
    except OSError as e: sys.exit("MUSIC the music folder or the edit folder could not be used: %s." % (e.strerror or e))
