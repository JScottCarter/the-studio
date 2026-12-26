"""Pictures and music for the fake runner: its scripts and its stand-in files. SPDX-License-Identifier: GPL-3.0-or-later

docs/PICTURES_AND_MUSIC.md has the kinds and the files. Nothing is searched, sent or mixed. The pictures are drawn here,
the sounds are plain tones, and every title and note says that it is made up. A variant is a copy of the video it stands for.
"""
import json
import math
import os
import shutil
import struct
import time
import wave
import zlib

from .. import atomic

MADE_UP = "made up by the fake runner"
LIBRARIES = {"commons": "Wikimedia Commons", "loc": "the Library of Congress", "nasa": "NASA"}
MOMENTS = (
    {"t0": 6.1, "t1": 9.5, "line": "our fathers brought forth on this continent", "show": "An old map of the coast",
     "queries": ["map of north america 1770", "old coast map"], "libraries": ["commons", "loc"]},
    {"t0": 13.7, "t1": 17.1, "line": "and dedicated to the proposition", "show": "A handwritten page",
     "queries": ["handwritten letter 1776"], "libraries": ["commons", "loc"]},
)
TRACKS = (("calm/Quiet Morning.wav", 220, "CC0 1.0", "cc0", ""), ("upbeat/Open Road.wav", 330, "CC BY 4.0", "cc-by-4.0", '"Open Road" by Nobody (%s)' % MADE_UP),
          ("calm/Untitled.wav", 262, None, None, ""))


# ---------------------------------------------------------------- the scripts
def _result(data): return [(0.0, "RESULT " + json.dumps(dict(data, fake=True), separators=(",", ":"))), (0.0, "DONE")]


def _moments(params):
    if "words" not in params: return [dict(m) for m in MOMENTS]
    return [{"t0": params["t0"], "t1": params["t1"], "line": params["line"], "show": ", ".join(params["words"]),
             "queries": list(params["words"]), "libraries": list(params["libraries"])}]


def _ask_search(ask_id, moments):
    used = [name for key, name in LIBRARIES.items() if any(key in m["libraries"] for m in moments)]
    q = {"kind": "send", "search": True, "title": "Search for pictures?", "to": " and ".join(used), "what": ['"%s"' % x for m in moments for x in m["queries"]],
         "not_sent": ["the video", "the sound", "the captions"], "most_tokens": None, "most_cost_usd": None, "cost_basis": "searching is free", "default": "no"}
    return [(0.3, "ASK %s %s" % (ask_id, json.dumps(q, ensure_ascii=False))), ("ASK", None)]


def _search(params, step):
    moments = _moments(params)
    out = [(0.2, "STEP %s Looking for pictures" % step), (0.0, "ETA 4")]
    for i, m in enumerate(moments):
        out += [(0.7, "SUB %d/%d Searching %s for \"%s\"" % (i, len(moments), LIBRARIES[m["libraries"][0]], m["queries"][0])),
                (0.7, "SUB %d/%d %s: 4 pictures" % (i + 1, len(moments), m["show"]))]
    return out + _result({"list": params["edit"] + "/broll/broll.json", "moments": len(moments), "pictures": 4 * len(moments), "warnings": []})


def find(ask_ai):
    """broll_find: the captions' question, then the search's own."""
    return lambda params, where: ([(0.5, ask_ai), ("ASK", None), (0.2, "STEP 1/2 Asking your AI where pictures would help"), (1.5, "SUB 0/0 It is reading the captions")]
                                  + _ask_search("q2", _moments(params)) + _search(params, "2/2"))


def search(params, where): return _ask_search("q1", _moments(params)) + _search(params, "1/1")


def apply(params, where):
    """broll_apply takes "music", music_apply takes "pictures"; both together give the same video."""
    pictures = params.get("_kind") == "broll_apply" or params.get("pictures")
    parts = [("Adding your pictures", "broll")] if pictures else []
    if params.get("_kind") == "music_apply" or params.get("music"): parts.append(("Adding your music", "music"))
    variant, shapes = "_".join(v for _, v in parts), list(params["shapes"])
    out, videos, n, take = [], {}, 0, params.get("_take") or "Sample_take_01"
    for s in shapes:
        for text, _ in parts:
            n += 1
            out += [(0.2, "STEP %d/%d %s to %s" % (n, len(parts) * len(shapes), text, "the wide video" if s == "16x9" else "the tall video")), (0.0, "ETA %d" % (4 * (len(parts) * len(shapes) - n + 1)))]
            out += [(1.0, "SUB %d/720 %d of 720 frames" % (k, k)) for k in (240, 480, 720)]
        videos[s] = "%s/%s_%s_%s.mp4" % (params["edit"], take, s, variant)
        out += [(0.0, "ARTIFACT video_%s %s" % (s, where(videos[s]))), (0.0, "ARTIFACT credits %s" % where(videos[s][:-4] + "_CREDITS.txt"))]
    warning = "one thing was not measured: the picture at 0:08 (%s)" % MADE_UP
    return out + [(0.0, "NOTE warn " + warning)] + _result({"videos": videos, "variant": variant, "variants": {s: variant for s in videos}, "warnings": [warning]})


def music_list(params, where):
    return [(0.2, "STEP 1/1 Listening to your music")] + [(0.6, "SUB %d/%d %s" % (i + 1, len(TRACKS), t[0])) for i, t in enumerate(TRACKS)] + _result(
        {"list": params["edit"] + "/music/tracks.json", "tracks": len(TRACKS), "usable": 2})


def music_preview(params, where):
    return [(0.2, "STEP 1/1 Mixing a few seconds to listen to"), (1.0, "SUB 0/0 Mixing")] + _result({"sound": params["edit"] + "/music/preview.wav"})


# ---------------------------------------------------------------- the stand-in files
def png(path, seed, w=320, h=200):
    """A little drawn picture: a sky, a sun and two hills, in colors that differ with `seed`."""
    sky, hill = [(90 + 37 * seed * k) % 120 + 110 for k in (1, 2, 3)], [(50 + 53 * seed * k) % 110 + 30 for k in (2, 3, 1)]
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            top = h * 0.62 + 26 * math.sin(x / 41.0 + seed) + 9 * math.sin(x / 13.0)
            sun = (x - 60 - 50 * (seed % 4)) ** 2 + (y - 50) ** 2 < 600
            rows += bytes(hill if y > top else (250, 226, 150) if sun else [min(255, c + y // 4) for c in sky])
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    _file(path, b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b""))


def tone(path, pitch, seconds=3.0, rate=16000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    n = int(seconds * rate)
    with wave.open(path, "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(rate)
        f.writeframes(b"".join(struct.pack("<h", int(2500 * math.sin(2 * math.pi * pitch * i / rate) * min(1, i / 800, (n - i) / 800))) for i in range(n)))


def _file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f: f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def _json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    atomic.write_json(path, data, keep_bak=False)


def _candidates(broll, moment, mid):
    out = []
    for k in range(4):
        source = moment["libraries"][k % len(moment["libraries"])]
        cid, credit = "%s_%s_%d" % (source, mid, k + 1), k == 2
        png(os.path.join(broll, "thumbs", cid + ".png"), k + 1 + int(moment["t0"]))
        out.append({"id": cid, "source": source, "title": "%s, no. %d (%s)" % (moment["show"], k + 1, MADE_UP), "page": "https://example.org/" + cid,
                    "thumb_file": "thumbs/%s.png" % cid, "file": None, "asset": None, "local": None, "w": 3200, "h": 2000,
                    "licence": "cc-by-4.0" if credit else "cc0", "licence_name": "CC BY 4.0" if credit else "CC0 1.0",
                    "licence_url": "https://creativecommons.org/" + ("licenses/by/4.0/" if credit else "publicdomain/zero/1.0/"), "by": "Nobody (%s)" % MADE_UP,
                    "credit_needed": credit, "warnings": ["This picture shows a person (%s)" % MADE_UP] if k == 3 else [], "query": moment["queries"][0],
                    "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "evidence": {"note": MADE_UP}})
    return out


def write(project, kind, params, result):
    """What a real job of this kind leaves, so the pages have something to show."""
    if not params.get("edit") or result.get("sent") is False: return
    edit = os.path.join(project, *params["edit"].split("/"))
    video = os.path.splitext(params.get("video") or "Sample_take_01_16x9")[0]
    broll, music = os.path.join(edit, "broll"), os.path.join(edit, "music")
    if kind in ("broll_find", "broll_search"):
        path = os.path.join(broll, "broll.json")
        old = atomic.read_json(path, None) if os.path.isfile(path) else None
        kept = list((old or {}).get("moments") or [])
        for m in _moments(params):
            mid = "m%d_%d" % (round(m["t0"] * 1000), round(m["t1"] * 1000))
            kept = [x for x in kept if abs(x["t0"] - m["t0"]) > 0.05 or abs(x["t1"] - m["t1"]) > 0.05]
            kept.append(dict(m, id=mid, candidates=_candidates(broll, m, mid), problems=[]))
        _json(path, {"version": 2, "video": video, "length": 24.0, "note": MADE_UP, "moments": sorted(kept, key=lambda m: m["t0"])})
    elif kind == "music_list":
        rows = []
        for rel, pitch, name, licence, credit in TRACKS:
            tone(os.path.join(music, "made_up", *rel.split("/")), pitch)
            rows.append({"rel": rel, "file": os.path.join(music, "made_up", *rel.split("/")), "mood": rel.split("/")[0], "seconds": 3.0, "lufs": -24.0, "peak": -22.3,
                         "note": {"source": MADE_UP, "license": name, "credit": credit} if name else {}, "licence": licence, "refused": None if name else "no note beside it (Untitled.txt)"})
        _json(os.path.join(music, "tracks.json"), {"version": 2, "folder": os.path.join(music, "made_up"), "tracks": rows})
    elif kind == "music_find" and not params.get("make_folder"):
        folder = os.path.join(music, "made_up")
        cue = lambda t0, t1, rel, role: {"t0": t0, "t1": t1, "track": rel, "file": os.path.join(folder, *rel.split("/")), "role": role, "under": 20, "gap": 14, "dips": True,
                                         "fade_in": 1.0, "fade_out": 3.0, "loop": True, "why": "A soft start (%s)" % MADE_UP, "mood": rel.split("/")[0], "seconds": 3.0}
        for rel, pitch, *_ in TRACKS: tone(os.path.join(folder, *rel.split("/")), pitch)
        _json(os.path.join(music, "music.json"), {"version": 2, "video": video, "length": 24.0, "folder": folder, "note": MADE_UP,
                                                  "cues": [cue(0.0, 7.7, TRACKS[0][0], "opening"), cue(17.1, 24.0, TRACKS[1][0], "ending")]})
    elif kind == "music_preview": tone(os.path.join(music, "preview.wav"), 220)
    elif kind in ("broll_apply", "music_apply"):
        for file in result.get("videos", {}).values(): _variant(os.path.join(project, *file.split("/")), result["variant"])


def _variant(path, variant):
    plain, new = path[:-len("_%s.mp4" % variant)], path[:-4]
    parts = [variant] if variant != "broll_music" else ["broll", variant]        # the pictures version is made on the way
    for v in parts:
        for ext in (".mp4", ".srt"):
            if os.path.isfile(plain + ext): shutil.copyfile(plain + ext, "%s_%s%s" % (plain, v, ext))
    if not os.path.isfile(path): _file(path, "This is not a video. It was %s.\n" % MADE_UP)
    text = "Credits for %s. No picture or music is in it: this was %s.\n" % (os.path.basename(path), MADE_UP)
    _file(new + "_CREDITS.txt", text)
    _file(os.path.join(os.path.dirname(path), "DESCRIPTION_CREDITS.txt"), text)
    _json(new + "_check.json", {"version": 1, "problems": [], "not_measured": [{"code": "other", "why": MADE_UP}]})
