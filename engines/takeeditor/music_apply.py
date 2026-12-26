"""Music, the last step: lay the music you approved under the video's own sound.

    python music_apply.py <edit folder> --video <take>_16x9 [--on <take>_16x9_broll]
    python music_apply.py <edit folder> --video <take>_16x9 --preview <t0> <t1> --out <file.wav>

Reads <edit>\\music\\approved.json and makes a new video beside yours: <video>_music.mp4, or <video>_broll_music.mp4 when
the music goes on the version with pictures (--on). The picture is copied as it is, frame for frame. The voice is only
added to: the music lies under it at the level approved, goes down before he speaks and comes up in the pauses. Then the
whole is brought to one loudness, once, and the finished file is measured. FFmpeg does the reading and writing.
--preview writes the same mix, at the same levels, for one stretch only: something to listen to before the video is made.

Beside the video: its credits, its captions, and <video>_check.json with what was found (docs/PICTURES_AND_MUSIC.md).
A track whose note has gone missing or changed to a license that does not allow it is refused here too.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse, glob, hashlib, json, math, os, shutil, subprocess, sys, time, wave
import numpy as np
import extras_common as ec, music_mix as mm, voice_master as vm
from music_find import decode, ffmpeg, judge

RATE = mm.RATE
LUFS, PEAK = -14.0, -1.5                          # what the finished file is to measure
NEAR, OVER = 0.3, 0.1                             # LU and dB it may miss them by before it is made once more
VOICE = -14.0                                     # taken for the voice's level where nobody speaks


# ---- where somebody speaks
def speech(edit, name, d):
    """(spans in seconds of the video, "words" or "captions" or None) from what is written down. The sound is asked as well."""
    data = d["data"]; base = name.rsplit("_", 1)[0]; pieces = []
    sound = data.get("sound") if isinstance(data.get("sound"), dict) else {}
    for p in sound.get("pieces") or []:
        try: pieces.append((p["kind"], p.get("src"), float(p["s0"]), float(p["s1"]), p["at"] / float(sound.get("rate") or RATE)))
        except (KeyError, TypeError, ValueError): pieces = []; break
    if not pieces:                                # a description of version 1
        at = 0.0
        for s in data.get("segs") or []:
            try: k, s0, s1 = s[0], float(s[1]), float(s[2]); at = ec.number(s[5], at) if len(s) > 5 else at
            except (IndexError, TypeError, ValueError): pieces = []; break
            pieces.append((k, None, s0, s1, at)); at += s1 - s0
    out, known = [], {}
    for kind, src, s0, s1, at in pieces:
        stem = os.path.splitext(os.path.basename(str(src).replace("\\", "/")))[0] if src else base if kind == "take" else None
        if stem not in known:
            known[stem] = said(os.path.join(edit, "_build", stem)) if stem else []
            if not known[stem] and kind == "take" and stem != base: known[stem] = said(os.path.join(edit, "_build", base))
        spans = known[stem]
        if not spans and kind == "pick": spans = [(s0, s1)]                         # a pickup is there to be heard
        out += [(at + max(a, s0) - s0, at + min(b, s1) - s0) for a, b in spans if b > s0 and a < s1]
    if any(known.values()): return mm.join(out), "words"
    if d["cues"]: return mm.join([(a, b) for a, b, _ in d["cues"]]), "captions"
    return mm.join(out), None


def said(folder):
    """words.json and voice.json of one recording, in its own seconds"""
    out = []; w = ec.read_json(os.path.join(folder, "words.json")); v = ec.read_json(os.path.join(folder, "voice.json"))
    for x in (w.get("words") if isinstance(w, dict) else None) or []:
        a, b = (ec.number(x.get("t0")), ec.number(x.get("t1"))) if isinstance(x, dict) else (None, None)
        if a is not None and b is not None: out.append((a, max(a + 0.1, min(b, a + 1.5))))      # where a word ends is often guessed far too late
    for s in (v.get("spans") if isinstance(v, dict) else None) or []:
        if isinstance(s, list) and len(s) == 2 and None not in (ec.number(s[0]), ec.number(s[1])): out.append((float(s[0]), float(s[1])))
    return [s for s in out if s[1] > s[0]]


# ---- the choices
def clean(c):
    """a cue with every value inside what is allowed, or a sentence why it cannot be used"""
    t0, t1 = ec.number(c.get("t0")), ec.number(c.get("t1"))
    if t0 is None or t1 is None or t1 - t0 < 0.1: return None, "its place in the video is not clear"
    old = "under" not in c and "db_under_voice" in c                                # a list from before version 2: one level, no dips
    num = lambda k, dflt, a, b: min(b, max(a, ec.number(c.get(k), dflt)))
    if old: c = dict(c, under=c["db_under_voice"], gap=c["db_under_voice"], dips=False)
    under = num("under", 20.0, 10.0, 34.0)
    return dict(c, t0=max(0.0, t0), t1=t1, under=under, gap=min(under, num("gap", 14.0, 6.0, 34.0)), dips=c.get("dips") is not False,
                fade_in=num("fade_in", 1.0, 0.02, 30.0), fade_out=num("fade_out", 2.5, 0.02, 30.0), loop=c.get("loop") is True, role=str(c.get("role") or "bed")), None


def refuse(left, track, why):
    left.append("%s was left out: %s." % (track, why.rstrip("."))); print("MUSIC refused %s: %s" % (track, why), flush=True)


def choices(ap_, folder=None, left=None):
    """the approved cues that can be used, in order; the others are said, and kept in `left`"""
    left = [] if left is None else left
    out, seen = [], {}
    for c in (c for c in ap_.get("approved") or [] if isinstance(c, dict)):
        track = str(c.get("track") or os.path.basename(str(c.get("file") or "")) or "a track"); f = str(c.get("file") or "")
        root = folder or ap_.get("folder")
        if not os.path.isfile(f) and root and c.get("track"): f = os.path.join(root, *track.replace("\\", "/").split("/"))
        cue, why = clean(c)
        if not why:
            if f not in seen: seen[f] = judge(f) if os.path.isfile(f) else ({}, None, "the file is gone")
            note, lic, why = seen[f]
        if why: refuse(left, track, why); continue
        out.append(dict(cue, track=track, file=f, note=note, licence=lic["id"], licence_name=lic["name"], licence_url=lic.get("url") or "", checked=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
    out.sort(key=lambda c: c["t0"]); last = None; keep = []
    for c in out:
        if c["role"] != "effect":
            if last and c["t0"] < last["t1"] - 0.01:
                refuse(left, c["track"], "it starts at %.1f s, before %s ends" % (c["t0"], last["track"])); continue
            last = c
        keep.append(c)
    return keep


# ---- what the preview and the video share
def key(*what): return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()[:20]


def sign(path):
    s = os.stat(path); return [os.path.abspath(path), s.st_size, s.st_mtime_ns]


class Work:
    """The sounds, unpacked beside the music list while they are needed, and what was measured, which is kept: the second
    preview does not measure the same sound again."""
    def __init__(self, edit):
        self.dir = os.path.join(edit, "music", "work"); os.makedirs(self.dir, exist_ok=True); self.raw = []; self.used = set()
        ec.drop(*[p for p in glob.glob(os.path.join(glob.escape(self.dir), "*.f32")) if time.time() - os.path.getmtime(p) > 600])      # left by a job that was stopped

    def path(self, name): p = os.path.join(self.dir, "%s_%d.f32" % (name, os.getpid())); self.raw.append(p); return p

    def sound(self, name, src, **how): return decode(src, self.path(name), **how)

    def room(self, seconds):
        """The whole video's sound lies here a few times over while it is mixed."""
        need = seconds * RATE * 32
        if shutil.disk_usage(self.dir).free < need: sys.exit("MUSIC the disk is too full: mixing needs about %.1f GB for a moment. Make some room and try again." % (need / 1e9))

    def kept(self, k):
        self.used.add(k + ".npz")
        try:
            with np.load(os.path.join(self.dir, k + ".npz"), allow_pickle=False) as z: return {n: z[n] for n in z.files}
        except (OSError, ValueError, KeyError, EOFError): return None

    def keep(self, k, **values):
        p = os.path.join(self.dir, k + ".npz"); self.used.add(k + ".npz")
        with open(p + ".part", "wb") as f: np.savez(f, **values)
        os.replace(p + ".part", p); return {n: np.asarray(v) for n, v in values.items()}

    def close(self):
        ec.drop(*self.raw)
        old = sorted((p for p in glob.glob(os.path.join(glob.escape(self.dir), "*.npz")) if os.path.basename(p) not in self.used), key=os.path.getmtime)
        ec.drop(*old[:-20])


def read_voice(work, edit, name, mp4, d, seconds, whole, sound=None):
    """What is known of the video's own sound, and (when whole) the sound itself. (facts, video's sound, voice to mix)"""
    vf = d["voice"] if d["voice"] and os.path.isfile(d["voice"]) else None
    if d["voice"] and not vf:                     # the project was moved: the voice still lies in this edit's _build
        near = os.path.join(edit, "_build", os.path.basename(str(d["voice"]).replace("\\", "/"))); vf = near if os.path.isfile(near) else None
    k = "voice_" + key(3, sign(mp4), sign(vf) if vf else None, round(seconds, 4)); f = work.kept(k)
    if f is not None and not whole: return f, None, None, vf
    own = work.sound("video", mp4, start=True); length = int(round(seconds * RATE))
    need = sound["seconds"] if sound else 0       # what the file says of itself: a sound read half way would cost the end of the voice
    if need and len(own) / RATE < need - 0.5: sys.exit("MUSIC the sound of %s could be read only up to %.1f of %.1f seconds, so no music was added. Make that video again." % (os.path.basename(mp4), len(own) / RATE, need))
    if len(own) > length + RATE // 20: length = len(own)                            # the sound goes on after the picture
    lag, why, voice = None, "the edit does not name it", None
    if vf:
        x = work.sound("voice", vf, channels=1)
        lag, why = mm.same_sound(own, x) if len(x) else (None, "it cannot be read")
        if lag is not None: voice = mm.Voice(x, lag, length)
    if voice is None: voice = mm.Voice(own, 0, length)
    if f is None:
        t = mm.tenths_of(voice) if lag is None else 2 * mm.tenths_of(mm.Voice(x, lag, length, 1))      # both sides are the same: measured once
        spans = mm.heard(voice); level = mm.voice_level(t, spans)
        f = work.keep(k, tenths=t, spans=np.array(spans, float).reshape(-1, 2), level=np.nan if level is None else level, length=length,
                      lag=0 if lag is None else lag, clean=lag is not None, why=why or "")
    return f, own, voice, vf


def lay(work, cues, facts, spans, level, left=None):
    """the music in its places, each turned to its level; what cannot be used is kept in `left`"""
    left = [] if left is None else left
    end, layers, sounds = int(facts["length"]), [], {}
    busy = mm.join(list(spans) + [tuple(s) for s in facts["spans"]])
    for c in cues:
        if c["t0"] * RATE >= end - RATE // 10: refuse(left, c["track"], "its place at %.1f s is after the end of the video" % c["t0"]); continue
        if c["file"] not in sounds:
            x = sounds[c["file"]] = work.sound("track%d" % len(sounds), c["file"])
        x = sounds[c["file"]]
        if not len(x): refuse(left, c["track"], "it cannot be read as sound"); continue
        a = 0
        if c["loop"]: a, b = mm.bounds(x); x = x[a:b]
        l = mm.Layer(c, x, end, busy); l.into = a
        k = "cue_" + key(2, sign(c["file"]), c["t0"], len(l), l.cross); t = work.kept(k)
        if t is None: t = work.keep(k, tenths=mm.tenths_of(l))
        if not l.set_level(level, t["tenths"]): refuse(left, c["track"], "there is no sound in the part that would be used"); continue
        print("MUSIC %s  %.1f to %.1f s%s, %g LU under the voice%s (turned by %+.1f dB%s)" % (
            c["track"], c["t0"], c["t0"] + len(l) / RATE, ", played again and again" if l.cross else "", c["under"],
            ", %g where nobody speaks" % c["gap"] if c["dips"] and l.open.max() > 0.5 else "", l.levels[0], ", %+.1f" % l.levels[1] if c["dips"] and l.open.max() > 0.5 else ""), flush=True)
        layers.append(l)
    if not layers: sys.exit("MUSIC no approved track can be used, so the video stays as it is.")
    return layers


def blocks(n, size=mm.BLOCK):
    for at in range(0, n, size): yield at, min(n, at + size)


def write_wav(path, y):
    """16 bits, with a touch of noise so that a fade does not crumble"""
    noise = np.random.default_rng(1).random(y.shape) - np.random.default_rng(2).random(y.shape); tmp = path + ".part"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(np.clip(np.round(y * 32767 + noise), -32768, 32767).astype("<i2").tobytes())
    os.replace(tmp, path)


def preview(work, mp4, vf, facts, layers, t0, t1, out):
    a = max(0, int(t0 * RATE)); b = min(int(facts["length"]), int(t1 * RATE))
    if b - a < RATE // 2: sys.exit("MUSIC the stretch to listen to must be at least half a second long and inside the video.")
    clean, lag = bool(facts["clean"]), int(facts["lag"]); early = max(0, a - lag - RATE // 2)      # a little before: the first moment after a jump is not whole
    x = work.sound("part", vf if clean else mp4, channels=1 if clean else 2, seek=early / RATE, seconds=(b - a) / RATE + 1)
    y = mm.mix(mm.Voice(x, lag + early, b), layers, a, b)
    here = vm.measure(y, RATE)["lufs"]; turn = LUFS - (mm.expected(facts["tenths"], layers) or LUFS)
    y = vm.master(y, RATE, here + turn, PEAK)[0] if here > mm.SILENT else y * 10 ** (turn / 20)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True); write_wav(os.path.abspath(out), y)
    print("MUSIC wrote %s" % os.path.abspath(out), flush=True)


# ---- the video
def encode(mp4, y, tmp):
    p = subprocess.Popen([ffmpeg(), "-nostdin", "-v", "error", "-y", "-i", mp4, "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", "pipe:0", "-map", "0:v:0", "-map", "1:a:0",
                          "-map_metadata", "0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp],
                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **ec.QUIET)
    try:
        for a, b in blocks(len(y)): p.stdin.write(np.ascontiguousarray(y[a:b], "<f4").tobytes())
        p.stdin.close()
    except OSError: pass                          # it stopped reading: its own words say why
    said_ = p.stderr.read().decode("utf-8", "replace"); p.stderr.close()
    if p.wait() or not os.path.isfile(tmp):
        ec.drop(tmp); sys.exit("MUSIC the video was not made: %s" % (said_.strip().splitlines() or ["FFmpeg gave no reason"])[-1][:200])


def make(work, mp4, voice, layers, tmp):
    """mixes, masters once, writes the video and measures what is really in it. Once more when that misses the target."""
    n = len(voice); p = work.path("mix"); x = np.memmap(p, np.float32, "w+", shape=(n, 2))
    for a, b in blocks(n): x[a:b] = mm.mix(voice, layers, a, b)
    lufs, peak = LUFS, PEAK
    for turn in (1, 2):
        y, report = vm.master(x, RATE, lufs, peak)
        encode(mp4, y, tmp); del y
        got = work.sound("check", tmp, start=True); is_ = vm.measure(got, RATE) if len(got) else dict(lufs=-70.0, true_peak=-140.0)
        off, over = LUFS - is_["lufs"], is_["true_peak"] - PEAK
        if turn == 2 or not len(got) or report["before"] <= mm.SILENT or (abs(off) <= NEAR and over <= OVER): break
        print("MUSIC the finished file measures %.1f LUFS, true peak %.1f dB: made once more, corrected" % (is_["lufs"], is_["true_peak"]), flush=True)
        if abs(off) > NEAR: lufs += max(-3.0, min(3.0, off))
        if over > OVER: peak -= min(over, 3.0) + 0.1
        del got
    del x
    return got, is_


def check(mp4, tmp, own, got, is_, layers, shape, seconds, was):
    """what the finished file is, against what it should be: (problems, not measured)"""
    bad, open_ = [], []
    say = lambda text, code="other", **k: bad.append(ec.problem(shape, text, code, **k))
    if is_["lufs"] < -60: say("The new video has no sound.", "loudness", level="FAIL")
    elif abs(is_["lufs"] - LUFS) > 0.5: say("The finished sound is %.1f LUFS, %s than the %.0f it should be." % (is_["lufs"], "louder" if is_["lufs"] > LUFS else "quieter", LUFS), "loudness", measured=round(is_["lufs"], 2))
    if is_["true_peak"] > -1.0: say("The loudest moment reaches %.1f dB, over the limit of -1. It may crackle on some players." % is_["true_peak"], "clipping", measured=round(is_["true_peak"], 2))
    a, b = ec.stream_md5(mp4, "v"), ec.stream_md5(tmp, "v"); now = ec.probe(tmp)
    if not a or not b or not now: open_.append({"code": "missing_frames", "why": "The picture of the new file could not be read back."})
    elif a != b or now["frames"] != was["frames"] or abs(now["seconds"] - was["seconds"]) > 0.02:
        say("The picture is not the same as in the video it was made from.", "missing_frames", level="FAIL")
    if abs(len(got) / RATE - max(seconds, len(own) / RATE)) > 0.1: say("The sound is %.1f s long and the picture %.1f s." % (len(got) / RATE, seconds), "missing_frames", measured=round(len(got) / RATE, 3))
    lag, like = mm.lag_of(got, own) if len(own) else (None, 0.0)
    if lag is None or like < 0.8: open_.append({"code": "lip_sync", "why": "Whether the sound starts where it did could not be measured: the video has too little sound of its own."})
    elif abs(lag) > RATE // 1000: say("The sound starts %.0f ms %s than in the video it was made from." % (abs(lag) * 1000 / RATE, "later" if lag > 0 else "earlier"), "lip_sync", level="FAIL", measured=round(lag * 1000 / RATE, 2))
    for l in layers:
        for which, short, at in l.off:
            say("%s is nearly silent around %.0f s, so there it is %.0f dB quieter than asked." % (l.cue["track"], at, short), t0=round(at, 2), measured=round(short, 1), data={"track": l.cue["track"], "which": which})
        if len(l) < min(l.cue["t1"], len(got) / RATE) * RATE - l.at - RATE // 2:
            say("%s is shorter than its place: it ends at %.1f s." % (l.cue["track"], (l.at + len(l)) / RATE), t0=round((l.at + len(l)) / RATE, 2), data={"track": l.cue["track"]})
    return bad, open_


def base_name(v): v = os.path.basename(str(v).replace("\\", "/")); return v[:-4] if v.lower().endswith(".mp4") else v


def main():
    for s in (sys.stdout, sys.stderr): s.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(); ap.add_argument("edit"); ap.add_argument("--video"); ap.add_argument("--on"); ap.add_argument("--folder")
    ap.add_argument("--preview", nargs=2, type=float, metavar=("T0", "T1")); ap.add_argument("--out")
    a = ap.parse_args(); edit = os.path.abspath(a.edit); approved = os.path.join(edit, "music", "approved.json"); ffmpeg()
    ap_ = ec.read_json(approved)
    if not isinstance(ap_, dict) or not (a.video or ap_.get("video")): sys.exit("MUSIC nothing has been approved in %s yet. Open the music list and choose what you want first." % edit)
    if a.preview and not a.out: sys.exit("MUSIC say where to write the sound, with --out <file.wav>.")
    name = base_name(a.video or ap_["video"]); base = base_name(a.on) if a.on else name; shape = "9x16" if name.endswith("_9x16") else "16x9"
    mp4, new = os.path.join(edit, base + ".mp4"), base + "_music"
    if not os.path.isfile(mp4): sys.exit("MUSIC the video %s is not there." % mp4)
    global LUFS                                   # a voice that was held below the usual loudness to keep its tone stays there
    held = (ec.read_json(os.path.join(edit, "_build", name + "_level.json")) or {}).get("lufs")
    if type(held) in (int, float) and -40 < held < LUFS - 0.5: LUFS = float(held)
    else: held = None
    left = []; was = ec.stamp(mp4, approved); cues = choices(ap_, a.folder, left); was["tracks"] = ec.tracks_are([c["file"] for c in cues])
    if not cues: sys.exit("MUSIC no approved track can be used, so the video stays as it is.")
    pic = ec.probe(mp4)
    if not pic: sys.exit("MUSIC the video %s cannot be read. Make it again, then add the music." % mp4)
    d = ec.description(edit, name); seconds = pic["seconds"] or pic["frames"] / float(pic["rate"]); work = Work(edit); tmp = own = voice = got = layers = facts = None
    try:
        if not a.preview: work.room(seconds); print("MUSIC laying %d piece(s) of music under %s (the picture is copied as it is)..." % (len(cues), base + ".mp4"), flush=True)
        facts, own, voice, vf = read_voice(work, edit, name, mp4, d, seconds, not a.preview, pic["sound"]); level = float(facts["level"]); notes = []
        if not bool(facts["clean"]) and not a.preview: print("MUSIC the voice is taken from the video itself: %s" % str(facts["why"]), flush=True)
        if math.isnan(level):
            level = VOICE; notes.append({"code": "loudness", "why": "How loud the voice is could not be measured, because nobody seems to speak in this video. The music was set as if a voice of the usual loudness were there."})
        layers = lay(work, cues, facts, speech(edit, name, d)[0], level, left)
        if a.preview: preview(work, mp4, vf, facts, layers, a.preview[0], a.preview[1], a.out); return
        tmp = ec.making(edit, new); got, is_ = make(work, mp4, voice, layers, tmp)
        print("MUSIC the finished sound is %.1f LUFS, true peak %.1f dB%s" % (is_["lufs"], is_["true_peak"], ", as quiet as the video without music, to keep the tone of the voice" if held is not None else ""), flush=True)
        bad, open_ = check(mp4, tmp, own, got, is_, layers, shape, seconds, pic); open_ = notes + open_; bad += [ec.problem(shape, text) for text in left]
        for p in bad: print("MUSIC check WARN %s" % p["text"], flush=True)
        for n in open_: print("MUSIC not measured: %s" % n["why"], flush=True)
        if any(p["level"] == "FAIL" for p in bad): ec.drop(tmp); sys.exit("MUSIC the new video did not pass its own check, so it was not kept. Your video is unchanged. %s" % next(p["text"] for p in bad if p["level"] == "FAIL"))
        del got, own, voice
        music = [{k: v for k, v in l.cue.items() if k in ("track", "t0", "t1", "note", "licence", "licence_name", "licence_url", "checked")} for l in layers]
        rows = [{"at": l.at, "n": len(l), "rate": RATE, "in": l.into, "length": len(l.track), "track": l.cue["track"], "file": l.cue["file"], "role": l.cue["role"], "loop": bool(l.cross), "cross": l.cross,
                 "fade_in": int(l.fi), "fade_out": int(l.fo), "levels": l.places()} for l in layers]
        final = os.path.join(edit, new + ".mp4")
        credits = ec.finish("MUSIC", edit, name, new, tmp, final, was, bad, open_, ec.used(edit, base, "pictures"), music, ("music", rows))
        print("MUSIC wrote %s" % final, flush=True)
        if credits: print("MUSIC credits: %s" % credits, flush=True)
    except MemoryError: sys.exit("MUSIC there is not enough free memory to mix a video this long. Close other programs and try again.")
    except OSError as e: sys.exit("MUSIC the video was not made: %s." % ("the disk is full" if e.errno == 28 else e.strerror or e))
    finally:
        own = voice = got = layers = facts = None; work.close()        # Windows cannot remove a file that is still being read
        if tmp: ec.drop(tmp)


if __name__ == "__main__": main()
