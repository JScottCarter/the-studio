# SPDX-License-Identifier: GPL-3.0-or-later
r"""Make one podcast from recorded takes: the voice, music, chapters, a transcript, and a check of the finished file.

    python edit_podcast.py --request request.json --project <folder> --out <folder> [--work <folder>]

The Studio writes the request; docs/PODCAST.md says what is in it and in the account, podcast.json, that this leaves.
By hand, the options of earlier versions make the same request:

    edit_podcast.py --seg <take1.mp4> --seg "<take2.mp4>@3.5-140.2" [...] [--out <folder>] [--name <base>] [--lufs -16]
        [--gap 0.6] [--clean] [--profile voice.json] [--no-trim] [--script script.txt] [--no-blend] [--target 7-9]
        [--music song.mp3 --music-after 1 --music-start 0 --music-len 120 --music-db -2 --music-under-last 60 --music-under-db -22]
        [--bed bed.mp3 --bed-db -24 --bed-dip 6 --bed-parts 1,3] [--sort]

--seg      a take, in playing order. Plain path = from just before the first word to just after the last. path@start-end =
           exact seconds; either side may be empty ("@-140").
--music-under-at     where in the podcast the music begins quietly, seconds, in place of --music-under-last
--clean    clean the voice with the Sound check profile (--profile, else voice_profile.json beside the take, else settings
           measured from the take itself).
--deep-clean   as --clean, with DeepFilterNet for a noisy room (READ ME.txt says where that program goes).
--sort     (drag and drop) order by file name; a dropped file named music*.* is the --music piece and bed*.* the --bed.
Only use music you have the right to use.

Needs numpy, scipy, the speech models and FFmpeg. What a take says and how it sounds cleaned are kept in --work, so making
a podcast again is quick. Every line it prints starts with PODCAST.
"""
import argparse, hashlib, json, math, os, re, shutil, subprocess, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import pause_trim as pt
import podcast_sound as ps
import render_common
import voice_master as vm

FS = ps.FS
LEAD, TAIL = 0.30, 0.60                         # seconds kept before the first word and after the last
WORK_LEVEL = -20.0                              # every take is brought here first, so that no part is louder than another
TRACKER = next((f for f in (os.environ.get("STUDIO_TRACKER", ""), os.path.join(HERE, "..", "..", "studio", "jobs", "voice_track.py")) if f and os.path.isfile(f)), None)      # the Studio's own; lines up the extra recordings of a take
PEAK, MP3_PEAK = -1.5, -1.0                     # dB true peak: aimed at, and the most the finished file may have
VERSION = 6                                     # of what is kept in the work folder
DEFAULTS = {"gap": 0.6, "clean": True, "strength": "auto", "echo": False, "blend": True, "lufs": -16.0, "music": [], "bed": None,
            "title": "", "show": "", "author": "", "description": "", "cover": None, "chapters": None, "m4a": False, "target": [7, 9]}
PAUSES = {"on": True, "sentence": 0.65, "comma": 0.40, "hesitation": 0.20}
PIECE = {"place": 0, "start": 0.0, "length": 20.0, "level": -2.0, "under_before": 0.0, "under_after": 0.0, "under_level": -22.0}
BED = {"level": -24.0, "dip": 6.0, "parts": []}
warnings = []


def say(text): print("PODCAST " + text, flush=True)
def stop(text): sys.exit("PODCAST " + text)
def clock(t): return "%d:%02d:%02d" % (t // 3600, t // 60 % 60, t % 60) if t >= 3600 else "%d:%02d" % (t // 60, t % 60)


def warn(text):
    if text not in warnings: warnings.append(text); say("note: " + text)


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f: return json.load(f)
    except (OSError, ValueError): return None


def write_json(path, data):
    with open(path + ".part", "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + ".part", path)


class Take:
    """One recording: its sound, its words, and its cleaned voice. All times are seconds of its own sound."""

    def __init__(self, path, shown, tool, starts):
        self.path, self.shown, self.tool, self.starts = path, shown, tool, starts           # starts: a countdown ends here
        s = os.stat(path); self.key = [os.path.normcase(os.path.abspath(path)), s.st_size, s.st_mtime_ns, VERSION]
        self.used = set()

    def new(self): return not os.path.isfile(self.kept("words", round(self.starts, 3), ".json"))

    def open(self):
        try: self.raw = ps.read(self.tool.ffmpeg, self.path)
        except ps.SoundError: self.raw = np.zeros(0, np.float32)
        self.seconds = len(self.raw) / FS
        if self.seconds < 0.5 or np.abs(self.raw).max() < 1e-4: stop("there is no sound in %s." % self.name)

    @property
    def name(self): return os.path.basename(self.path)

    def kept(self, what, extra, ending):
        return os.path.join(self.tool.work, "%s_%s%s" % (what, hashlib.sha256(json.dumps([self.key, extra]).encode()).hexdigest()[:20], ending))

    def low(self):
        """16,000 samples a second, for the recogniser and for finding silences"""
        from scipy.signal import resample_poly
        return resample_poly(self.raw, 1, 3).astype(np.float32)

    def listen(self):
        """The words and what was said twice. The recording is heard as it is: a clean-up can move or eat a word's edge.
        Before `starts` nothing is heard."""
        after = self.starts; kept = self.kept("words", round(after, 3), ".json"); got = read_json(kept)
        if not isinstance(got, dict) or "words" not in got:
            x = self.low(); x[:int(after * 16000)] = 0; loud = np.abs(x).max()
            base = kept[:-5]; wav, txt, srt, js = base + ".wav", base + ".txt", base + ".srt", base + ".new.json"
            from voice_chain import write_wav
            write_wav(wav, x * (0.7 / loud if loud > 0 else 1), 16000)                    # a very quiet take would lose its detail in 16 bits
            try:
                r = subprocess.run([sys.executable, os.path.join(HERE, "take_srt.py"), "--wav", wav, "--script", txt, "--out", srt, "--words-out", js, "--from-speech"],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
                for line in (r.stdout or "").splitlines() + ((r.stderr or "").splitlines()[-15:] if r.returncode else []): print("  " + line, flush=True)
                got = read_json(js)
                if r.returncode or not got or not got.get("words"):
                    if r.returncode and "none of the script was heard" not in r.stderr + r.stdout and "IndexError" not in r.stderr:
                        stop("the words in %s could not be listened to. The details are in the log." % self.name)
                    stop("no words were heard in %s. Listen to it, and leave it out if it is empty." % self.name)
                os.replace(js, kept)
            finally:
                for f in (wav, txt, srt, js):
                    if os.path.exists(f): os.remove(f)
        if got.get("timing_note"): warn(got["timing_note"])
        self.words, self.repeats = got["words"], got.get("repeats") or []

    def voice(self, r, profile):
        """The voice as it will be heard: two microphones made one, cleaned, and at the common level"""
        from voice_chain import write_wav
        env = {k: v for k, v in os.environ.items() if k.startswith("STUDIO_VOICE_")}
        folder = os.path.dirname(self.path); beside = lambda ending: os.path.join(folder, re.sub(r"(?i)_BAD$", "", os.path.splitext(self.name)[0]) + ending)
        air = next((f for f in (beside(".voice_second.wav"), os.path.join(folder, "air", self.name)) if r["blend"] and os.path.isfile(f)), None)      # the Studio's, and the older Teleprompter's
        table = lambda v: v if isinstance(v, dict) else {}                                     # a damaged file means no settings
        own = next((f for f in (beside(".voice.json"), os.path.join(folder, "voice_profile.json")) if isinstance(table(read_json(f)).get("profile"), dict)), None)
        kept_with = read_json(own) if own and own == beside(".voice.json") else {}             # the sound check's settings, kept with this take
        second = table(kept_with.get("blend")); cross = table(second.get("info")).get("cross")
        if type(cross) not in (int, float) or not 500 <= cross <= 20000: cross = None
        plain = beside(".voice_raw.wav") if r["clean"] and TRACKER and kept_with.get("mode") == "raw" and os.path.isfile(beside(".voice_raw.wav")) else None
        lost = kept_with.get("mode") == "raw" and not plain                                    # settings for the microphone's own track do not fit this sound
        if lost: own = None
        chosen = profile or env.get("STUDIO_VOICE_PROFILE") or own
        mark = lambda f: f and [os.path.getsize(f), os.stat(f).st_mtime_ns]
        about = [r["clean"], bool(r.get("deep")), env, read_json(chosen) if chosen else None, mark(air), mark(plain)]
        said, short = len(warnings), False; kept = self.kept("voice", about, ".npy"); self.used.add(os.path.basename(kept))
        if os.path.isfile(kept):
            try:
                y = np.load(kept, allow_pickle=False)
                if y.shape == self.raw.shape and y.dtype == np.float32:
                    left = (read_json(kept + ".json") or {}).get("left_out")
                    if left: warn(left)
                    return y
            except (OSError, ValueError): pass
        x, blended, why, left = self.raw, False, "", ""
        if lost and r["clean"] and TRACKER: left = "The extra recording of your microphone is missing for %s, so the podcast has the take's normal sound." % self.name
        if TRACKER and (plain or air):
            x, got = self.lined_up(plain, air, cross if cross and not lost else None if plain else self.cross())
            sure = bool(got)                                                # no answer: it stopped, which may go better next time
            if plain and air and not sure: x, got = self.lined_up(plain, None, None)
            blended = bool(got.get("second"))
            if plain and got.get("main") != "raw":
                if chosen == own: chosen = None
                left = "The extra recording of your microphone could not be lined up with %s, so the podcast has the take's normal sound." % self.name
                if air:                                                     # it stops at the first one that does not fit
                    x, got = self.lined_up(None, air, self.cross()); sure = sure and bool(got); blended = bool(got.get("second"))
            elif plain:
                say("the microphone's raw track is used in %s" % self.name)
                if got.get("filled", 0) >= .5: left = "The extra recording of your microphone misses %.1f seconds of %s. The take's normal sound is used there." % (got["filled"], self.name)
            if blended:
                say("both microphones are used in %s" % self.name)
                if chosen == own and own and isinstance(second.get("profile"), dict):
                    chosen = self.kept("clean", 1, "") + ".profile.json"
                    write_json(chosen, {"mic": kept_with.get("mic"), "taste": kept_with.get("taste"), "profile": second["profile"]})
            elif air:
                left = (left + " " if left else "") + "The second microphone is left out of %s: it could not be lined up, or it hears too much of the room." % self.name
            if left: warn(left)
            said = len(warnings) if sure else -1                             # the same next time, but a tool that stopped is tried again
        elif left: warn(left); said = len(warnings)
        if air and not TRACKER:
            import voice_blend
            try:
                mixed, info = voice_blend.blend(x.astype(np.float64), ps.read(self.tool.ffmpeg, air).astype(np.float64), FS); blended, why = info["ok"], info.get("why") or ""
            except MemoryError: short, why = True, "this computer has too little memory for two recordings this long"
            except (ps.SoundError, ValueError, IndexError): pass
            if blended: x = mixed.astype(np.float32); say("both microphones are used in %s" % self.name)
            else:
                left = "The second microphone is left out of %s: %s." % (self.name, why or "its recording does not fit"); warn(left)
                if not short: said = len(warnings)                   # the same next time, so the voice is kept, with the reason to say again
        y = self.clean(x, chosen, blended, bool(r.get("deep"))) if r["clean"] else None
        self.tool.drop(self.kept("clean", 1, "") + ".profile.json")
        if y is None:
            now = vm.measure(x, FS)["lufs"]; y = x * np.float32(ps.gain(min(40.0, WORK_LEVEL - now)) if now > -69 else 1)
            y = ps_high(y)
        if len(warnings) == said: write_json(kept + ".json", {"left_out": left}); np.save(kept + ".part.npy", y); os.replace(kept + ".part.npy", kept)     # what went wrong is tried again next time
        return y

    def lined_up(self, plain, air, cross):
        """(the voice, what voice_track.py says) from the extra recordings, in time with this one and as long. It reads this
        recording as self.raw has it, so every time in the podcast stays true. (self.raw, {}) when it did not work."""
        base = self.kept("clean", 2, ""); wav, out = base + ".wav", base + ".out.wav"
        try:
            ps.write_wav(wav, self.raw)
            args = [sys.executable, TRACKER, HERE, self.tool.ffmpeg, wav, out]
            for name, value in (("--raw", plain), ("--second", air), ("--cross", cross)):
                if value: args += [name, str(value)]
            p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
            lines = (p.stdout or "").splitlines(); print("\n".join("  " + t for t in lines), flush=True)
            said = json.loads(next((t[6:] for t in reversed(lines) if t.startswith("TRACK {")), "{}")) if p.returncode == 0 else {}
            if p.returncode: print("  " + " ".join((p.stderr or "").split())[-400:], flush=True)
            if said.get("main") != "raw" and not said.get("second"): return self.raw, said
            x = ps.read(self.tool.ffmpeg, out)
            if len(x) == len(self.raw): return x, said
        except (OSError, ValueError, ps.SoundError) as e: print("  the extra recordings: %s" % e, flush=True)
        finally:
            for f in (wav, out, out + ".part"): self.tool.drop(f)            # one that Windows still holds goes next time
        return self.raw, {}

    def cross(self):
        """where the second microphone takes over: under the height that this recording itself reaches"""
        import voice_chain as vc
        try: return round(min(6500.0, 0.8 * vc.measure(self.raw[:90 * FS].astype(np.float64), FS)["reach"]), 1)
        except (IndexError, ValueError, KeyError): return None

    def clean(self, x, chosen, blended, deep=False):
        """voice_clean.py, or None with a warning: a podcast is still made with the voice as recorded"""
        import voice_chain as vc
        base = self.kept("clean", 0, ""); wav, out, own = base + ".wav", base + ".out.wav", base + ".profile.json"
        try:
            if not chosen:
                head = x[:300 * FS].astype(np.float64)
                try: m = vc.measure(head, FS)
                except (IndexError, ValueError): m = {"seconds": 0}
                if m["seconds"] < 4: warn("The voice in %s was not cleaned up: there is too little speech to measure." % self.name); return None
                write_json(own, {"taste": "natural", "auto": True, "profile": vc.design(m)}); chosen = own
            top = float(np.abs(x).max()); ps.write_wav(wav, x * np.float32(0.9 / top))        # full use of the file's range: a quiet voice loses nothing
            r = subprocess.run([sys.executable, os.path.join(HERE, "voice_clean.py"), wav, out, "--lufs", "%g" % WORK_LEVEL, "--profile", chosen] + (["--blend"] if blended else []) + (["--deep"] if deep else []),
                               capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
            for line in (r.stdout or "").splitlines():
                print("  " + line, flush=True)
                if line.startswith("voice_clean: note: "): warn("Your voice: " + line[19:])
            if r.returncode == 0 and os.path.isfile(out):
                y, rate = vc.read_wav(out); y = y.astype(np.float32)
                if rate == FS and len(y) == len(x) and np.isfinite(y).all(): return y
            print("  " + " ".join((r.stderr or "").split())[-400:], flush=True)
            warn("The voice in %s could not be cleaned up, so it is used as recorded, at an even loudness." % self.name)
            return None
        finally:
            for f in (wav, out, own): self.tool.drop(f)


def ps_high(y):
    """rumble under 60 Hz is only in the way of the loudness, also when nothing else is cleaned"""
    from scipy.signal import butter, sosfilt
    return sosfilt(butter(2, 60, "highpass", fs=FS, output="sos"), y).astype(np.float32)


class Tool:
    def __init__(self, work):
        self.work = work; os.makedirs(work, exist_ok=True)
        for f in os.listdir(work):                                            # left by one that was stopped halfway
            if re.fullmatch(r"track-\w+", f): shutil.rmtree(os.path.join(work, f), ignore_errors=True); continue
            if re.fullmatch(r"(clean|words)_[0-9a-f]{20}\.(wav|out\.wav|profile\.json|txt|srt|new\.json)|voice_[0-9a-f]{20}\.npy\.part\.npy", f): self.drop(f)
        self.ffmpeg, self.ffprobe = render_common.find_ffmpeg("ffmpeg", "PODCAST"), None
        if not self.ffmpeg: stop("FFmpeg is missing, and a podcast needs it.")
        beside = os.path.join(os.path.dirname(self.ffmpeg), "ffprobe" + os.path.splitext(self.ffmpeg)[1])
        self.ffprobe = beside if os.path.isfile(beside) else render_common.find_ffmpeg("ffprobe", "PODCAST")

    def seconds(self, path):
        """how long a recording is, by its own label, or 0"""
        if not self.ffprobe: return 0.0
        p = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, stdin=subprocess.DEVNULL)
        try: return float(p.stdout.decode("ascii", "replace").strip() or 0)
        except ValueError: return 0.0

    def drop(self, f):
        try: os.remove(os.path.join(self.work, f))
        except OSError: pass

    def tidy(self, used):
        """Cleaned voices are large (11 MB a minute): only this podcast's stay, and voice_clean.py's own for a week. What
        was heard is small, and all of it stays."""
        for f in os.listdir(self.work):
            if re.fullmatch(r"voice_[0-9a-f]{20}\.npy", f) and f not in used: self.drop(f)
        networks = os.path.join(self.work, ".studio-voice")
        for f in os.listdir(networks) if os.path.isdir(networks) else []:
            if f.endswith(".npy") and time.time() - os.stat(os.path.join(networks, f)).st_mtime > 7 * 86400: self.drop(os.path.join(".studio-voice", f))


# ---- what stays of one take
def choose(take, voice, part, r):
    """keep, slips, silences and headings of one part"""
    from align_words import Quiet
    words = take.words; script, heads, other = None, [], ()
    path = part.get("script")
    if path and os.path.isfile(path):
        script, found = pt.read_script(path)
        if script:
            share, pairs, other = pt.compare(words, script)
            if share < pt.STRANGE: other = ()                                 # another script's words: they say nothing about this take
            else:
                words = pt.spell(words, script, pairs); back = {}
                for w, s in pairs.items(): back.setdefault(s, w)
                for (title, at), (_, until) in zip(found, found[1:] + [("", len(script))]):
                    near = [s for s in back if at <= s < min(at + 12, until)]     # nothing read under it: no chapter
                    if near: heads.append({"title": title, "at": words[back[min(near)]]["t0"]})
    start = part["start"] if part.get("start") is not None else max(min(take.starts, words[0]["t0"]), words[0]["t0"] - LEAD)
    end = part["end"] if part.get("end") is not None else words[-1]["t1"] + TAIL
    start, end = max(0.0, float(start)), min(take.seconds, float(end))
    if end - start < 0.5: stop("nothing is left of %s between its start and its end." % take.name)
    quiet = Quiet(take.low()); p = dict(PAUSES, **(r.get("pauses") or {})); trims = []
    talk = sum(w["t1"] - w["t0"] for w in words)
    if quiet.voice[-1] > 0.98 * quiet.length and quiet.length - talk > 5:     # the room is as loud as the voice: look in the cleaned voice
        from scipy.signal import resample_poly
        quiet = Quiet(resample_poly(voice, 1, 3).astype(np.float32))
        if quiet.voice[-1] > 0.98 * quiet.length and p["on"]: warn("The room in %s is so loud that its pauses could not be found. They are left as they are." % take.name)
    pauses = pt.find_pauses(words, quiet, start, end)
    if p["on"]: trims = pt.shorten(pauses, p)
    wished = [(float(c[0]), float(c[1])) for c in part.get("cuts") or [] if c[1] > c[0]]
    keep = pt.kept(start, end, [c[:2] for c in trims] + wished)
    if not keep or sum(b - a for a, b in keep) < 0.5: stop("nothing is left of %s after what was left out." % take.name)
    early = quiet.voice; missed = float(np.interp(start, quiet.clock, early) - np.interp(max(part.get("text_starts") or 0.0, start - 4), quiet.clock, early)) if part.get("start") is None else 0
    if missed > 0.8: warn("There is sound just before the first word heard in %s. Listen to its beginning, and set the start yourself if a word is missing." % take.name)
    missed = float(np.interp(end + 6, quiet.clock, early) - np.interp(end, quiet.clock, early)) if part.get("end") is None else 0
    if missed > 0.8: warn("There is sound after the last word heard in %s. Listen to its end, and set the end yourself if a word is missing." % take.name)
    heads = [h for h in heads if keep[0][0] <= h["at"] < keep[-1][1]]
    slips = [dict(s) for s in pt.find_slips(take.repeats, words, script, other) if start <= s["start"] < end]
    count = sum(any(q[0] <= c[0] < q[1] and not any(w[0] <= c[0] and c[1] <= w[1] for w in wished) for c in trims) for q in pauses)
    inside = lambda t: any(a <= t < b for a, b in keep)
    gone = sum(b - a for a, b in pt.kept(start, end, wished)) - sum(b - a for a, b in keep)          # what only the pauses took
    return {"take": take, "voice": voice, "keep": keep, "words": [w for w in words if inside((w["t0"] + w["t1"]) / 2)], "slips": slips, "heads": heads, "cuts": wished,
            "silences": [x for q in pauses for x in q[3]], "trimmed": (count, gone), "from": keep[0][0], "to": keep[-1][1]}


def place(part, t):
    """a time in the take -> seconds from the part's beginning, or None when it was left out"""
    done = 0.0
    for a, b in part["keep"]:
        if t < a: return None
        if t < b: return done + t - a
        done += b - a
    return None


def after(part, t):
    """the same, but a moment that was left out is where the voice goes on"""
    done = 0.0
    for a, b in part["keep"]:
        if t < b: return done + max(0.0, t - a)
        done += b - a
    return done


# ---- the running order
def lay_out(parts, r, tool):
    """Where every part and every piece of music goes, in samples. Returns (parts with "at", pieces, joins, length)"""
    n, gap, at, pieces, joins, free = len(parts), int(max(0.0, r["gap"]) * FS), 0, [], [], 0       # free: no piece is heard alone after it
    for m in r["music"]: m["place"] = min(max(int(m["place"]), 0), n)
    for k in range(n + 1):
        here = []
        for m in [m for m in r["music"] if m["place"] == k]:
            if m.get("under_at") is not None: m["under_before"] = max(0.0, at / FS - m["under_at"])
            m["under_before"] = min(float(m["under_before"]), max(0, at - free) / FS)              # no longer than the voice it goes under
            got = music(m, tool, before=k > 0 and not here, after=k < n)
            if got: here.append(got)
        for i, (m, x, solo, before, later) in enumerate(here):
            last = i == len(here) - 1
            if not last and later: later = 0.0; x = x[:int((before + solo) * FS)]
            begin = at - int(before * FS) if before else at + (int(0.4 * FS) if k or i else 0)
            begin = max(0, begin)
            stop_solo = free = begin + int((before + solo) * FS)
            pieces.append({"m": m, "x": x, "at": begin, "before": before, "solo": solo, "after": later})
            at = stop_solo if later or not last or k == n else stop_solo - int(ps.back_in(solo) * FS)
            say("music: %s at %s, %d s" % (os.path.basename(m["file"]), clock(begin / FS), len(x) / FS))
        if k == n: break
        if k and not here: joins.append((k, at, gap)); at += gap
        parts[k]["at"] = at; at += len(parts[k]["sound"]); parts[k]["until"] = at
    for q, then in zip(pieces, [p["at"] for p in pieces[1:]] + [parts[-1]["until"]]):          # its quiet end stops where the next music, or the podcast, does
        if q["after"]: q["after"] = max(0.3, min(q["after"], (then - q["at"]) / FS - q["before"] - q["solo"])); q["x"] = q["x"][:int((q["before"] + q["solo"] + q["after"]) * FS)]
        q["x"] = ps.shape_piece(q["x"], q["solo"], q["before"], q["after"], q["m"]["under_level"] - q["m"]["level"])
    return pieces, joins, max([at] + [p["at"] + len(p["x"]) for p in pieces])


def music(m, tool, before, after):
    """(the piece, its sound at its level, seconds alone, quietly before, quietly after), or None with a warning"""
    b = float(m["under_before"]) if before else 0.0; a = float(m["under_after"]) if after else 0.0; solo = max(ps.LEAST, float(m["length"]))
    name = os.path.basename(m["file"])
    try: x = ps.read(tool.ffmpeg, m["path"], 2, max(0.0, float(m["start"])), b + solo + a)
    except ps.SoundError: warn("%s could not be read, so it is not in the podcast." % name); return None
    got = ps.plan_piece(len(x) / FS, solo, b, a); level = vm.measure(x, FS)["lufs"] if len(x) else -70
    if not got or level < -60: warn("There is too little sound in %s from %s, so it is not in the podcast." % (name, clock(max(0.0, float(m["start"]))))); return None
    solo, b, a = got
    return m, x[:int((b + solo + a) * FS)] * np.float32(ps.gain(m["voice"] + m["level"] - level)), solo, b, a


def lay_bed(out, parts, pieces, bed, voice, tool):
    """Quiet music under the parts that want it, through the gaps between them, and out of the way of the other music"""
    name = os.path.basename(bed["file"])
    try: b = ps.read(tool.ffmpeg, bed["path"], 2, 0.0, 600)                   # ten minutes go round and round
    except ps.SoundError: b = np.zeros((0, 2), np.float32)
    level = vm.measure(b, FS)["lufs"] if len(b) > 4 * FS else -70
    if level < -60: warn("There is too little sound in %s, so there is no music under the voice." % name); return
    b = ps.seamless(b * np.float32(ps.gain(voice + bed["level"] - level))); want = set(bed["parts"]) or set(range(1, len(parts) + 1)); pos = 0
    runs = []
    for k, p in enumerate(parts, 1):
        if k not in want: continue
        if runs and runs[-1][2] == k - 1 and p["at"] - runs[-1][1] < 3 * FS and not any(runs[-1][1] - 1 <= q["at"] <= p["at"] for q in pieces): runs[-1][1:] = [p["until"], k]
        else: runs.append([p["at"], p["until"], k])
    spoken = [(p["at"] / FS + place(p, w["t0"] if place(p, w["t0"]) is not None else p["keep"][0][0]), p["at"] / FS + after(p, w["t1"])) for p in parts for w in p["words"]]
    for t0, t1, _ in runs:
        for q in pieces:                                                      # two musics at once is one too many
            a, z = q["at"], q["at"] + len(q["x"])
            if a <= t0 < z: t0 = z - min(FS, len(q["x"]) // 4)
            elif t0 < a < t1: t1 = a + FS
        t1 = min(t1, len(out))
        if t1 - t0 < 4 * FS: continue
        n = t1 - t0; c = ps.edges(ps.curve(ps.duck(spoken, t0 / FS, t1 / FS, bed["dip"]), n), 2.0)
        for at in ps.blocks(n): out[t0 + at.start:t0 + at.stop] += ps.loop(b, pos + at.start, at.stop - at.start) * c[at, None]
        pos += n
    say("music: %s quietly under the voice" % name)


# ---- words on paper
def transcript(parts):
    """[(start, end, text, part number)]: lines for the subtitle files, at most two of 42 letters"""
    cues = []
    for k, p in enumerate(parts, 1):
        ws = [(p["at"] / FS + after(p, w["t0"]), p["at"] / FS + after(p, w["t1"]), w["w"]) for w in p["words"]]; cur = []
        for i, w in enumerate(ws):
            cur.append(w); text = " ".join(c[2] for c in cur); nxt = ws[i + 1] if i + 1 < len(ws) else None
            if nxt is None or len(text) + 1 + len(nxt[2]) > 84 or nxt[1] - cur[0][0] > 6.5 or nxt[0] - w[1] > 1.2 or (re.search(r"[.?!][\"')\u201d\u2019]*$", w[2]) and len(text) > 12):
                cues.append((cur[0][0], max(w[1], cur[0][0] + 0.3), text, k)); cur = []
    return [(a, min(b + 0.25, cues[i + 1][0]) if i + 1 < len(cues) else b + 0.25, t, k) for i, (a, b, t, k) in enumerate(cues)]


def two_lines(t):
    if len(t) <= 42: return t
    ws = t.split(" ")
    if len(ws) < 2: return t
    i = min(range(1, len(ws)), key=lambda i: abs(len(" ".join(ws[:i])) - len(" ".join(ws[i:]))))
    return " ".join(ws[:i]) + "\n" + " ".join(ws[i:])


def write_words(base, cues, parts):
    def stamp(t, dot):
        ms = int(round(t * 1000)); return "%02d:%02d:%02d%s%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, dot, ms % 1000)
    with open(base + ".srt", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join("%d\n%s --> %s\n%s\n" % (n, stamp(a, ","), stamp(b, ","), two_lines(t)) for n, (a, b, t, _) in enumerate(cues, 1)))
    with open(base + ".vtt", "w", encoding="utf-8", newline="\n") as f:
        safe = lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        f.write("WEBVTT\n\n" + "\n".join("%s --> %s\n%s\n" % (stamp(a, "."), stamp(b, "."), two_lines(safe(t))) for a, b, t, _ in cues))
    paragraphs, last, long = [], None, 0
    for a, b, t, k in cues:
        if last != k or (long > 400 and paragraphs[-1][-1:] in ".?!"): paragraphs.append(t); long = len(t)
        else: paragraphs[-1] += " " + t; long += len(t)
        last = k
    with open(base + " - transcript.txt", "w", encoding="utf-8", newline="\n") as f: f.write("\n\n".join(paragraphs) + "\n")


def chapters_of(r, parts, seconds):
    """The person's own, or what the script's headings and the parts suggest"""
    asked = r["chapters"]
    if asked is None:
        asked = []
        for k, p in enumerate(parts, 1):
            heads = [{"title": h["title"], "part": k, "at": h["at"]} for h in p["heads"]]
            if heads and after(p, heads[0]["at"]) < 5: heads[0]["at"] = None                 # it opens with its heading
            asked += heads
        if asked:
            for k, p in enumerate(parts, 1):
                if not any(c["part"] == k and c["at"] is None for c in asked) and (k == 1 or not p["heads"]): asked.append({"title": "Introduction" if k == 1 else "Part %d" % k, "part": k, "at": None})
        elif len(parts) > 1: asked = [{"title": "Part %d" % k, "part": k, "at": None} for k in range(1, len(parts) + 1)]
    out = []
    for c in asked:
        k = c["part"]
        if not 1 <= k <= len(parts): continue
        p = parts[k - 1]; t = (0.0 if k == 1 else p["at"] / FS) if c["at"] is None else p["at"] / FS + after(p, c["at"])
        out.append({"title": " ".join(str(c["title"]).split()) or "Chapter", "part": k, "at": c["at"], "seconds": round(min(t, max(0.0, seconds - 1)), 3)})
    out.sort(key=lambda c: c["seconds"]); done = []
    for c in out:
        if done and c["seconds"] - done[-1]["seconds"] < 1:
            if r["chapters"] is None: done[-1]["title"] = c["title"]          # the heading nearest to the words
            else: warn('The chapter "%s" begins where another one does, so it was left out.' % c["title"])
            continue
        done.append(c)
    return done


def write_notes(path, r, chapters):
    rows = [r["title"]] if r["title"] else []
    if r["description"]: rows += ["", r["description"].strip()]
    if chapters: rows += ["", "Chapters"] + ["%s %s" % (clock(c["seconds"]), c["title"]) for c in chapters]
    with open(path, "w", encoding="utf-8", newline="\n") as f: f.write("\n".join(rows).strip() + "\n")


# ---- the finished file
def check(tool, file, wav_seconds, r, chapters):
    """Decode it and look. Returns the account's "check"."""
    problems = []; stereo = 2 if r["stereo"] else 1
    try: y = ps.read(tool.ffmpeg, file, stereo)
    except ps.SoundError as e: return {"lufs": None, "true_peak": None, "peak": -99.0, "ok": False, "problems": ["The finished file could not be read back: %s" % e]}
    m = vm.measure(y, FS)
    if abs(m["lufs"] - r["lufs"]) > 0.5: problems.append("It is %s than a podcast should be (%.1f instead of %.1f LUFS)." % ("louder" if m["lufs"] > r["lufs"] else "quieter", m["lufs"], r["lufs"]))
    if m["true_peak"] > MP3_PEAK: problems.append("Its loudest moment is %.1f dB, and the most should be %.1f." % (m["true_peak"], MP3_PEAK))
    if abs(len(y) / FS - wav_seconds) > 0.15: problems.append("It is %.1f s long instead of %.1f s." % (len(y) / FS, wav_seconds))
    if tool.ffprobe:
        p = subprocess.run([tool.ffprobe, "-v", "error", "-show_chapters", "-show_streams", "-of", "json", file], capture_output=True, stdin=subprocess.DEVNULL)
        try: got = json.loads(p.stdout.decode("utf-8", "replace"))
        except ValueError: got = {}
        found = [float(c["start_time"]) for c in got.get("chapters") or []]
        if len(found) != len(chapters) or any(abs(a - c["seconds"]) > 0.05 for a, c in zip(found, chapters)): problems.append("Its chapters could not be read back as they were written.")
        if r["cover"] and not any(s.get("codec_type") == "video" for s in got.get("streams") or []): problems.append("The cover picture is not in it.")
    return {"lufs": round(m["lufs"], 1), "true_peak": round(m["true_peak"], 1), "peak": m["true_peak"], "ok": not problems, "problems": problems}


def make(request, project, out, work, profile=None, stem=""):
    began = time.time(); r = dict(DEFAULTS, **{k: v for k, v in request.items() if v is not None or k in ("chapters", "bed", "cover", "target")})
    whole = lambda p: p if os.path.isabs(p) else os.path.join(project, *p.split("/"))
    r["music"] = [dict(PIECE, **m, path=whole(m["file"])) for m in r["music"]]; r["bed"] = dict(BED, **r["bed"], path=whole(r["bed"]["file"])) if r["bed"] else None
    asked = [dict(p) for p in r["parts"]]
    for p in asked: p["path"] = whole(p["take"]); p["script"] = whole(p["script"]) if p.get("script") else None
    if not asked: stop("no recording was chosen.")
    for p in asked:
        if not os.path.isfile(p["path"]): stop("this recording is not there any more: %s." % os.path.basename(p["path"]))
    for m in [m for m in r["music"] + [r["bed"]] if m and not os.path.isfile(m["path"])]: warn("%s is not there any more, so it is not in the podcast." % os.path.basename(m["file"]))
    r["music"] = [m for m in r["music"] if os.path.isfile(m["path"])]
    if r["bed"] and not os.path.isfile(r["bed"]["path"]): r["bed"] = None
    os.makedirs(out, exist_ok=True); tool = Tool(work); account = os.path.join(out, "podcast.json")
    if os.path.exists(account): os.remove(account)                        # by hand, the same folder is used again
    takes, parts = {}, []
    for p in asked:
        p["key"] = p["path"], float(p.get("text_starts") or 0)
        if p["key"] not in takes: takes[p["key"]] = Take(p["path"], p["take"], tool, p["key"][1])
    long = [(tool.seconds(t.path), t.new()) for t in takes.values()]
    if all(s for s, _ in long): say("length: %.1f s, %.1f s new" % (sum(s for s, _ in long), sum(s for s, new in long if new)))
    for n, p in enumerate(asked, 1):
        say("part %d of %d: %s" % (n, len(asked), os.path.basename(p["path"]))); t = takes[p["key"]]
        if not t.used:
            t.open(); say("listen %d of %d: %.1f s" % (n, len(asked), t.seconds)); t.listen()
            say("clean %d of %d: %.1f s" % (n, len(asked), t.seconds)); t.sound = t.voice(r, profile)
        parts.append(choose(t, t.sound, p, r))
    for t in takes.values(): t.raw = None                                 # an hour of anything is large: it goes as soon as it can
    say("join: %d part%s" % (len(parts), "" if len(parts) == 1 else "s"))
    for p in parts:
        p["sound"] = ps.edges(ps.join(p["voice"], FS, p["keep"])); p["room"] = p["silences"]
    r["stereo"] = bool(r["music"] or r["bed"])
    talk = vm.measure(np.concatenate([p["sound"] for p in parts]), FS)["lufs"] + (10 * math.log10(2) if r["stereo"] else 0)       # the same voice on two sides counts double
    for m in r["music"]: m["voice"] = talk
    pieces, joins, n = lay_out(parts, r, tool)
    r["stereo"] = bool(pieces or r["bed"]); mix = np.zeros((n, 2), np.float32) if r["stereo"] else np.zeros(n, np.float32)
    put = lambda at, y: np.add(mix[at:at + len(y)], y[:, None] if r["stereo"] else y, out=mix[at:at + len(y)])
    for p in parts: put(p["at"], p["sound"])
    lap = int(0.06 * FS)
    for k, at, g in joins:                                                # the room goes on under the fades on both sides
        a, b = parts[k - 1], parts[k]; m = g + 2 * lap
        fill = ps.between(ps.room(a["voice"], a["room"], m), ps.room(b["voice"], b["room"], m), m)
        put(max(0, at - lap), ps.edges(fill))
    for p in parts: del p["sound"]; p["voice"] = None
    for t in takes.values(): t.sound = None
    for q in pieces: mix[q["at"]:q["at"] + len(q["x"])] += q["x"]
    if r["bed"]: lay_bed(mix, parts, pieces, r["bed"], talk, tool)
    pieces.clear()
    say("level: the whole podcast"); seconds = n / FS; name = file_name(r["title"] or stem)
    base = os.path.join(out, name); chapters = chapters_of(r, parts, seconds)
    info, cover = os.path.join(out, "_tags.txt"), None
    tags = {"title": r["title"] or stem or name, "album": r["show"], "artist": r["author"], "album_artist": r["author"], "comment": r["description"], "genre": "Podcast",
            "date": time.strftime("%Y")}
    kinds = [(base + ".mp3", chapters)]
    if r["m4a"]:                                                          # an M4A's first chapter always begins with the file
        kinds.append((base + ".m4a", ([{"title": tags["title"], "seconds": 0.0}] if chapters and chapters[0]["seconds"] > 0 else []) + chapters))
    if r["cover"]:
        try: cover = ps.small_cover(tool.ffmpeg, whole(r["cover"]), os.path.join(out, "_cover.jpg"))
        except ps.SoundError: warn("The cover picture could not be read, so it is not in the file."); r["cover"] = None
    peak, found = PEAK, None
    for again in range(3):                                                # squeezing a sound into an MP3 can raise its peaks
        y, _ = vm.master(mix, FS, r["lufs"], peak); ps.write_wav(base + ".wav", y); del y
        say("save: %s.mp3" % name); both = []
        for file, marks in kinds:
            ps.meta(info, tags, marks, seconds); ps.encode(tool.ffmpeg, base + ".wav", info, cover, file, r["stereo"])
            both.append(check(tool, file, seconds, r, marks))
        found = dict(both[0], ok=all(c["ok"] for c in both), problems=both[0]["problems"] + ["M4A: " + t for c in both[1:] for t in c["problems"]])
        high = max(c["peak"] for c in both)
        if high <= MP3_PEAK: break
        peak -= high - MP3_PEAK + 0.2
    del mix, found["peak"]
    for f in (info, cover):
        if f and os.path.exists(f): os.remove(f)
    cues = transcript(parts); write_words(base, cues, parts); write_notes(base + " - show notes.txt", r, chapters)
    slips = []
    for k, p in enumerate(parts, 1):
        for s in p["slips"]:
            hit = s["end"] is not None and any(min(c[1], s["end"]) - max(c[0], s["start"]) > 0.5 * (s["end"] - s["start"]) for c in p["cuts"])
            slips.append({"part": k, "start": round(s["start"], 3), "end": s["end"] and round(s["end"], 3), "at": None if hit else round(p["at"] / FS + after(p, s["start"]), 2),
                          "text": s["text"], "kind": s["kind"], "sure": s["sure"], "cut": hit})
    lo, hi = (float(r["target"][0]) * 60, float(r["target"][1]) * 60) if r["target"] else (0, 0)
    target = None if not r["target"] else "short" if seconds < lo else "long" if seconds > hi else "inside"
    account = {"version": 1, "request": request, "seconds": round(seconds, 3), "channels": 2 if r["stereo"] else 1, "check": found, "target": target,
               "files": {"mp3": name + ".mp3", "wav": name + ".wav", "m4a": name + ".m4a" if r["m4a"] else None, "srt": name + ".srt", "vtt": name + ".vtt",
                         "text": name + " - transcript.txt", "notes": name + " - show notes.txt"},
               "parts": [{"take": p["take"].shown, "from": round(p["from"], 3), "to": round(p["to"], 3), "at": round(p["at"] / FS, 3), "until": round(p["until"] / FS, 3),
                          "keep": [[round(a, 4), round(b, 4)] for a, b in p["keep"]]} for p in parts],
               "pauses": {"count": sum(p["trimmed"][0] for p in parts), "seconds": round(sum(p["trimmed"][1] for p in parts), 1)}, "slips": slips, "chapters": chapters, "warnings": warnings}
    tool.tidy(set().union(*(t.used for t in takes.values())))
    write_json(os.path.join(out, "podcast.json"), account)                # last: a folder without it is not finished
    say("pauses: %d shortened, %.1f s saved" % (account["pauses"]["count"], account["pauses"]["seconds"]))
    if slips: say("slips: %d places to listen to" % len(slips))
    for t in found["problems"]: say("problem: " + t)
    say("done: %s  %s  %s LUFS  %s dB  in %d s" % (base + ".mp3", clock(seconds), found["lufs"], found["true_peak"], time.time() - began))
    return account


def file_name(title):
    """a title as a file's name on Windows and Mac"""
    t = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title)).strip(" .")[:60].strip(" .") or "podcast"
    return t + "_" if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", t) else t


def by_hand(a):
    """the options of earlier versions, as a request"""
    if a.sort:
        for s in list(a.seg):                                             # dropped music files are not takes
            b = os.path.basename(s).lower()
            if b.startswith("music") and not a.music: a.music = s; a.seg.remove(s)
            elif b.startswith("bed") and not a.bed: a.bed = s; a.seg.remove(s)
        a.seg.sort(key=lambda s: os.path.basename(s.partition("@")[0]).lower())
    parts = []
    for s in a.seg:
        path, t0, t1 = s, None, None
        m = re.match(r"^(.*)@(\d*\.?\d*)-(\d*\.?\d*)$", s)
        if m and not os.path.isfile(s): path, t0, t1 = m.group(1), float(m.group(2)) if m.group(2) else None, float(m.group(3)) if m.group(3) else None
        path = os.path.abspath(path); starts = 0.0; log = os.path.join(os.path.dirname(path), "takes_log.csv")
        if os.path.isfile(log):                                           # skip the 3-2-1 countdown
            import csv
            for row in csv.DictReader(open(log, encoding="utf-8-sig")):
                if row.get("file") == os.path.basename(path) and row.get("text_starts_at_seconds"): starts = max(0.0, float(row["text_starts_at_seconds"]) - 0.3)
        parts.append({"take": path, "start": t0, "end": t1, "text_starts": starts, "cuts": [], "script": a.script and os.path.abspath(a.script)})
    music = []
    if a.music: music = [{"file": os.path.abspath(a.music), "place": a.music_after, "start": a.music_start, "length": a.music_len, "level": a.music_db, "under_before": a.music_under_last, "under_at": a.music_under_at, "under_level": a.music_under_db}]
    bed = {"file": os.path.abspath(a.bed), "level": a.bed_db, "dip": a.bed_dip, "parts": [int(v) for v in a.bed_parts.split(",") if v.strip()]} if a.bed else None
    lo, _, hi = a.target.partition("-")
    return {"parts": parts, "gap": a.gap, "pauses": {"on": not a.no_trim}, "clean": a.clean or a.deep_clean, "deep": a.deep_clean, "blend": not a.no_blend, "lufs": a.lufs, "music": music, "bed": bed, "target": [float(lo), float(hi or lo)]}


def main():
    try: sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True); sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", help="takes, and with --sort music too: what was dropped onto Make Podcast.bat")
    ap.add_argument("--request"); ap.add_argument("--project"); ap.add_argument("--out"); ap.add_argument("--work"); ap.add_argument("--name", default="")
    ap.add_argument("--seg", action="append", default=[]); ap.add_argument("--sort", action="store_true")
    ap.add_argument("--lufs", type=float, default=-16.0); ap.add_argument("--gap", type=float, default=0.6)
    ap.add_argument("--clean", action="store_true"); ap.add_argument("--deep-clean", action="store_true"); ap.add_argument("--profile"); ap.add_argument("--no-trim", action="store_true")
    ap.add_argument("--script"); ap.add_argument("--no-blend", action="store_true"); ap.add_argument("--target", default="7-9")
    ap.add_argument("--music"); ap.add_argument("--music-after", type=int, default=1); ap.add_argument("--music-start", type=float, default=0.0)
    ap.add_argument("--music-len", type=float, default=120.0); ap.add_argument("--music-db", type=float, default=-2.0)
    ap.add_argument("--music-under-last", type=float, default=0.0); ap.add_argument("--music-under-at", type=float); ap.add_argument("--music-under-db", type=float, default=-22.0)
    ap.add_argument("--bed"); ap.add_argument("--bed-db", type=float, default=-24.0); ap.add_argument("--bed-dip", type=float, default=6.0); ap.add_argument("--bed-parts", default="")
    a = ap.parse_args(); a.seg += a.files
    if a.request:
        r = read_json(a.request); project = os.path.abspath(a.project or os.path.dirname(a.request))
        if not isinstance(r, dict): stop("the request could not be read.")
    else:
        r = by_hand(a); project = os.getcwd()
        if not r["parts"]: stop("give at least one take with --seg.")
    out = os.path.abspath(a.out or os.path.join(os.path.dirname(os.path.dirname(r["parts"][0]["take"])), "podcast"))
    try: make(r, project, out, os.path.abspath(a.work or os.path.join(out, "_work")), a.profile, a.name)
    except ps.SoundError as e: stop("FFmpeg stopped: %s" % e)
    except MemoryError: stop("this computer ran out of memory. Close other programs, or make the podcast in shorter parts.")
    except OSError as e:
        if e.errno == 28 or getattr(e, "winerror", 0) == 112: stop("the disk is full. Make some room and try again.")
        if e.errno == 13: stop("%s is open in another program. Close it there and try again." % os.path.basename(e.filename or "A file"))
        raise


if __name__ == "__main__":
    main()
