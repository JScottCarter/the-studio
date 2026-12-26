"""Cut a teleprompter take into a finished talking-head video in Blender's video editor.

blender.exe -b --factory-startup -P edit_take.py -- --take <take.mp4> --start 3.5 --end 80.4
    [--out <folder>] [--name <base>] [--lufs -14] [--gamma 1.15] [--crop x,y,w] [--srt <file.srt>] [--still 40] [--no-render]
--crop keeps a 16:9 window of the take (x, y, width in take pixels) and enlarges it to full frame. Talking head:
  find the face box (recorder.ps1 "face <jpg>"), top a little above the hair, bottom just below the shoulders.

--plan <take>_edit.json (plan_edit.py): punch-in cuts. Each shot gets its own framing from its face box, sized for
  --shape 16x9 (1920x1080) or 9x16 (1080x1920); start, end, cuts and subtitles come from the plan.
  --picture <take>_graded.mp4 uses the graded picture (grade_take.py) with the take's own sound.

- Trims the take to [start, end] (seconds in the take).
- Audio: decoded, short fades at the cuts, loudness to --lufs (BS.1770) and a -1.5 dB
  peak limiter, so it matches the series' videos.
- Picture: --gamma brightens the mid-tones (the face) without blowing out the lamp; 1.0 = untouched.
- Writes <name>.mp4 (1080p H.264 + AAC), <name>.blend (editable), and copies --srt next to it as <name>.srt
  so players pick the subtitles up automatically. --still N writes a frame at N seconds (edit time) for checking.
"""
import bpy, hashlib, os, subprocess, sys, shutil, tempfile, time, wave, argparse
try: bpy.context.preferences.system.memory_cache_limit = 1024      # MB of old frames. Left alone it is 4096, and a render needed 5 GB
except AttributeError: pass

import math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from true_timing import exact_rate, plain, SILENT
try: from qa_predict import SAME_SCALE, HEADROOM
except ImportError: SAME_SCALE, HEADROOM = 1.05, 0.055       # the check is missing: the video is still made
import cam2_match
import sound_join
import voice_return
from render_common import find_ffmpeg, old_clock, own_clock, frame_after, frames_at_rate, in_step, wav_form


def sound_python():
    """a Python that has scipy: the voice steps need it, and Blender's own has none"""
    tts = find_tts()
    py = os.path.join(tts, ".venv", "Scripts", "python.exe") if tts else "python"
    return py if tts else os.environ.get("STUDIO_SOUND_PYTHON") or py          # the Studio names one


def write_wav(path, v):
    w = wave.open(path, "wb"); w.setnchannels(v.shape[1] if v.ndim > 1 else 1); w.setsampwidth(2); w.setframerate(FS)
    w.writeframes((np.clip(v, -1, 1) * 32767).astype("<i2").tobytes()); w.close()


def find_tts():
    """The Whisper/scipy Python environment: TELEPROMPTER_TTS, or a "tts" folder here, beside this folder,
    or in the Blender project beside it."""
    for c in (os.environ.get("TELEPROMPTER_TTS", ""), os.path.join(HERE, "tts"), os.path.join(HERE, "..", "tts"),
              os.path.join(HERE, "..", "Blender", "tts")):
        if c and os.path.exists(os.path.join(c, ".venv", "Scripts", "python.exe")):
            return os.path.abspath(c)
    return None


# ---- audio helpers (BS.1770 loudness and a look-ahead limiter, numpy only; Blender ships no scipy)
def mixdown(path, out_wav, rate, mono, work=None):
    """Decode any audio Blender can read into a PCM WAV. `work`: the folder a recording was looked at in, to read it on the same clock"""
    sc = bpy.data.scenes.new("_mixdown")
    sc.render.fps, sc.render.fps_base = 100, 1
    lead = path if work is None or old_clock(work) else own_clock(path, out_wav + ".clock.wav")      # the recording's own clock, as prep_take.py and lip_sync.py read it
    st = sc.sequence_editor_create().strips.new_sound("a", lead, channel=1, frame_start=1)
    sc.frame_start, sc.frame_end = 1, st.frame_final_end
    # A stereo file mixed down to MONO is the SUM of left and right in Blender: +6 dB, and a voice over half scale is cut off flat (found Dec 7).
    # Half volume makes it the average, which is what a mono mix means.
    if mono and st.sound.channels != "MONO": st.volume = 0.5
    with bpy.context.temp_override(scene=sc):
        bpy.ops.sound.mixdown(filepath=out_wav, container="WAV", codec="PCM", format="S16",
                              mixrate=rate, channels="MONO" if mono else "STEREO")
    bpy.data.scenes.remove(sc)
    if lead != path:
        for s_ in [s_ for s_ in bpy.data.sounds if s_.filepath == lead]: bpy.data.sounds.remove(s_)      # Windows deletes no file that is open
        try: os.remove(lead)
        except OSError: pass
    w = wave.open(out_wav)
    x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64) / 32768.0
    ch = w.getnchannels()
    w.close()
    return x.reshape(-1, ch) if ch > 1 else x


def lfilter(b, a, x):
    b0, b1, b2 = b; a1, a2 = a[1], a[2]
    x1 = x2 = y1 = y2 = 0.0
    out = np.empty(len(x)); step = 1 << 20
    for i in range(0, len(x), step):                           # a stretch at a time: Python's own numbers take four times the room, and a long take has 100 million
        part = []
        for xn in x[i:i + step].tolist():
            yn = b0 * xn + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2 = x1; x1 = xn; y2 = y1; y1 = yn
            part.append(yn)
        out[i:i + len(part)] = part
    return out


def k_weight(x, fs):
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = math.tan(math.pi * f0 / fs); Vh = 10 ** (G / 20); Vb = Vh ** 0.4996667741545416
    a0 = 1 + K / Q + K * K
    b = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a = [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    y = lfilter(b, a, x)
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = math.tan(math.pi * f0 / fs)
    a = [1, 2 * (K * K - 1) / (1 + K / Q + K * K), (1 - K / Q + K * K) / (1 + K / Q + K * K)]
    return lfilter([1, -2, 1], a, y)


def loudness(x, fs):
    """Integrated loudness (BS.1770 gating), measured at 16 kHz for speed."""
    if fs == 48000:
        n = len(x) // 3 * 3
        x, fs = x[:n].reshape(-1, 3).mean(axis=1), 16000
    y = k_weight(x, fs)
    blk, hop = int(0.4 * fs), int(0.1 * fs)
    if len(y) < blk:
        return -70.0
    p2 = np.concatenate([[0.0], np.cumsum(y * y)])
    starts = np.arange(0, len(y) - blk + 1, hop)
    z = (p2[starts + blk] - p2[starts]) / blk
    l = -0.691 + 10 * np.log10(z + 1e-12)
    z = z[l > -70]
    if not len(z):
        return -70.0
    rel = -0.691 + 10 * np.log10(z.mean()) - 10
    l = -0.691 + 10 * np.log10(z + 1e-12)
    return float(-0.691 + 10 * np.log10(z[l > rel].mean()))


def limit(x, fs, ceiling_db=-1.5, attack_ms=5, release_ms=120):
    """Look-ahead peak limiter on a 1 ms grid: no sample ends up above the ceiling."""
    from numpy.lib.stride_tricks import sliding_window_view
    c = 10 ** (ceiling_db / 20)
    hop = max(1, fs // 1000)
    nb = -(-len(x) // hop); n = len(x) // hop
    whole = x[:n * hop].reshape(n, hop); top = np.maximum(whole.max(axis=1), -whole.min(axis=1))      # the loudest of each ms: no copies of a long take
    if nb > n: top = np.append(top, np.abs(x[n * hop:]).max())
    gb = np.minimum(1.0, c / np.maximum(top, 1e-9))
    g = sliding_window_view(np.concatenate([gb, np.ones(attack_ms)]), attack_ms + 1).min(axis=1)[:nb]
    r = 1 - math.exp(-1.0 / release_ms)
    env = [0.0] * nb; cur = 1.0
    for i, v in enumerate(g.tolist()):
        cur = v if v < cur else min(v, cur + (1 - cur) * r)
        env[i] = cur
    return x * np.repeat(np.asarray(env), hop)[: len(x)]


def rebuilt(x, runs):
    """the sound with its clipped peaks as FFmpeg's adeclip draws them, or None when that cannot be had. Only the stretches
    around the clipped places are sent: it is slow. The filter keeps the length and the place of every sample; both are checked. What it does
    between the clipped places is not used."""
    near, sent = int(0.1 * FS), []
    for i, j in runs:
        i, j = max(0, i - near), min(len(x), j + near)
        if sent and i <= sent[-1][1]: sent[-1][1] = max(j, sent[-1][1])
        else: sent.append([i, j])
    part = np.concatenate([x[i:j] for i, j in sent])
    try:
        r = subprocess.run([find_ffmpeg("ffmpeg", "EDIT"), "-nostdin", "-v", "error", "-f", "f64le", "-ar", str(FS), "-ac", "1", "-i", "-", "-af", "adeclip", "-f", "f64le", "-"],
                           input=part.astype("<f8").tobytes(), capture_output=True, timeout=300)
    except (OSError, TypeError, SystemExit, subprocess.SubprocessError): return None
    if r.returncode or len(r.stdout) != 8 * len(part): return None
    got = np.frombuffer(r.stdout, "<f8"); calm = np.abs(part) < np.abs(x).max() * 0.9
    if not np.isfinite(got).all() or np.median(np.abs(got - part)[calm]) > 1e-4: return None
    out, at = x.copy(), 0
    for i, j in sent: out[i:j] = got[at:at + j - i]; at += j - i
    return out


def declip(x):
    """Repair flat-topped peaks (the recording hit full scale): each run of clipped samples is redrawn by FFmpeg's adeclip,
    or without it as the curve through the samples either side. Nothing outside those runs is touched. Returns (sound with
    3 dB of room for the rebuilt peaks, runs repaired)."""
    peak = float(np.abs(x).max())
    if peak < 0.985:
        return x, 0
    hot = np.abs(x) >= peak * 0.985
    edges = np.flatnonzero(np.diff(np.concatenate([[0], hot.astype(np.int8), [0]])))
    y = x * 0.7
    runs = [(i, j) for i, j in zip(edges[::2], edges[1::2]) if 2 <= j - i <= 96 and i >= 4 and j + 4 <= len(x)]      # one sample is a peak, not a clip
    better = rebuilt(x, runs) if runs else None
    for i, j in runs:
        sign = 1.0 if x[i] > 0 else -1.0
        if better is not None and np.abs(better[i:j] - x[i:j]).max() > 1e-4:
            y[i:j] = sign * np.clip(np.maximum(sign * better[i:j] * 0.7, np.abs(y[i:j])), 0, 1.0); continue
        tk = np.r_[i - 4:i, j:j + 4]
        c = np.polyfit(tk - i, y[tk], 3)
        fit = np.polyval(c, np.arange(j - i))
        y[i:j] = sign * np.clip(np.maximum(np.abs(fit), np.abs(y[i:j])), 0, 1.0)
    return y, len(runs)


def made_voice(path, n):
    """the voice track made for this take: (sound as long as the take's own, None), or (None, why it cannot be used)"""
    form = wav_form(path)
    if not form: return None, "it is not a WAV file that can be read"
    kind, ch, rate, bits, at, size = form
    if ch != 1: return None, "it has %d channels, not one" % ch
    if rate != FS: return None, "it has %d samples a second, not %d" % (rate, FS)
    if (kind, bits) not in ((1, 16), (3, 32), (3, 64)): return None, "its samples are not 16 bit or float"
    v = np.fromfile(path, {16: "<i2", 32: "<f4", 64: "<f8"}[bits], size // (bits // 8), offset=at).astype(np.float64) / (32768.0 if kind == 1 else 1.0)
    if abs(len(v) - n) > 0.1 * FS: return None, "it is %.2f s long and the take's sound is %.2f s" % (len(v) / FS, n / FS)
    if not np.isfinite(v).all(): return None, "it holds samples that are not numbers"
    return np.concatenate([v[:n], np.zeros(max(0, n - len(v)))]), None


argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--take", required=True)
ap.add_argument("--start", type=float, help="seconds into the take; default: --lead before your first word")
ap.add_argument("--end", type=float, help="seconds into the take; default: --hold after your last word")
ap.add_argument("--lead", type=float, default=1.0, help="quiet second before the first word (Bluetooth headphones need ~0.5 s to wake)")
ap.add_argument("--hold", type=float, default=1.0, help="still second after the last word, audio fades out over it")
ap.add_argument("--out")
ap.add_argument("--name")
ap.add_argument("--lufs", type=float, default=-14.0)
ap.add_argument("--max-squash", type=float, default=None, help="dB: raise the level only as far as the limiter then has to pull the loudest moments down by this much (a finished recording from somewhere else: 3)")
ap.add_argument("--gamma", type=float, help="mid-tone lift; default 1.15, or 1.0 with --picture (already graded)")
ap.add_argument("--plan", help="<take>_edit.json from plan_edit.py: shots, trim, cuts, subtitles")
ap.add_argument("--shape", default="16x9", choices=["16x9", "9x16"])
ap.add_argument("--vignette", help="amount,feather like the Look sliders (-50,50): darkens the corners of the final frame")
ap.add_argument("--picture", help="the picture to cut (e.g. the graded take); the sound still comes from --take")
ap.add_argument("--picture2", help="the second camera's picture (e.g. graded); default: the plan's cam2 file as recorded")
ap.add_argument("--pick-picture", action="append", default=[], help="the plan's pickups' pictures, in order (e.g. graded); default: each pickup's file as recorded")
ap.add_argument("--voice", help="a finished voice track to use instead of the one made here (fixed in another program from "
                "handoff\\<name>_voice_raw.wav or _mastered.wav): compared with the edit's own voice first, moved into place when it is "
                "early or late, refused when it is another cut or another recording")
ap.add_argument("--fixes", help="a JSON file from the review loop, all in take seconds: {\"gain\": [[t0, t1, dB]], \"captions\": [{\"t\": .., \"lines\": [..]} or {\"t\": .., \"t0\": .., \"t1\": ..}]}")
ap.add_argument("--pick-gain", default="", help="1=+1.5,2=-2: dB added to a pickup's matched level (the fix loop: the level step the check measured)")
ap.add_argument("--fade", type=float, default=0.08, help="audio fade at each cut, seconds")
ap.add_argument("--cut", help="stretches to remove, in take seconds: 45.6-51.1[,70.2-71.0] (jump cuts, short audio fades)")
ap.add_argument("--crop", help="x,y,w in take pixels: the 16:9 window to keep (height = w*9/16), enlarged to full frame")
ap.add_argument("--clean", action="store_true", help="run voice_clean.py on the voice (EQ, air, room tone) before mixing")
ap.add_argument("--deep-clean", action="store_true", help="as --clean, with the room noise taken out by DeepFilterNet first (a noisy room)")
ap.add_argument("--srt")
ap.add_argument("--burn", action="store_true", help="also draw the --srt captions into the picture (like Clipchamp's captions)")
ap.add_argument("--still", type=float, action="append", default=[])
ap.add_argument("--no-render", action="store_true")
a = ap.parse_args(argv)
if a.deep_clean: a.clean = True

import json
PLAN_BYTES = open(a.plan, "rb").read() if a.plan else b""
plan = json.loads(PLAN_BYTES.decode("utf-8-sig")) if a.plan else None
if plan:
    if a.start is None: a.start = plan["start"]
    if a.end is None: a.end = plan["end"]
    if a.cut is None and plan.get("cuts"): a.cut = ",".join("%.3f-%.3f" % tuple(c) for c in plan["cuts"])
    if a.srt is None and plan.get("srt") and os.path.exists(plan["srt"]): a.srt = plan["srt"]
if a.gamma is None: a.gamma = 1.0 if a.picture else 1.15

take = os.path.abspath(a.take)
name = a.name or os.path.splitext(os.path.basename(take))[0] + ("_" + a.shape if plan else "_edit")
out_dir = os.path.abspath(a.out or os.path.join(os.path.dirname(os.path.dirname(take)), "edit"))
build = os.path.join(out_dir, "_build")
os.makedirs(build, exist_ok=True)

# ------------------------------------------------------------------ audio
FS = 48000
TAKE_DIR = os.path.dirname(plan["words"]) if plan and plan.get("words") else os.path.join(build, os.path.splitext(os.path.basename(take))[0])
x = mixdown(take, os.path.join(build, "_take_audio.wav"), FS, mono=True, work=TAKE_DIR)
clipped_peak = float(np.abs(x).max())
x, n_declip = declip(x)
if n_declip:
    print("EDIT sound: the recording clipped in %d places (it hit full scale); the peaks were rebuilt. Record a little quieter." % n_declip)
# find the first and last word: 20 ms loudness 25 dB above the take's noise floor (clicks and breaths are shorter)
win = FS // 50
lev = 20 * np.log10(np.sqrt(np.array([np.mean(x[i:i + win] ** 2) for i in range(0, len(x) - win, win)])) + 1e-9)
floor = np.percentile(lev[lev > SILENT], 10) if (lev > SILENT).any() else 0.0      # total silence is not the room's noise
loud = lev > floor + 25
runs, i = [], 0
while i < len(loud):
    if loud[i]:
        j = i
        while j < len(loud) and loud[j]: j += 1
        if j - i >= 6: runs.append((i, j))          # at least 120 ms: a word, not a click
        i = j
    else:
        i += 1
first_word = runs[0][0] * 0.02 if runs else 0.0
last_word = runs[-1][1] * 0.02 if runs else len(x) / FS
if a.start is None: a.start = max(0.0, first_word - a.lead)
if a.end is None: a.end = min(len(x) / FS, last_word + a.hold)
print("EDIT first word %.2f s, last word %.2f s -> cut %.2f to %.2f s" % (first_word, last_word, a.start, a.end))
# the pieces to keep, snapped to video frames so picture and sound stay in step
_clip = bpy.data.movieclips.load(os.path.abspath(a.take)); RATE = exact_rate(_clip.fps or 30.0); FPS = plain(RATE); bpy.data.movieclips.remove(_clip)
snap = lambda t: round(t * FPS) / FPS
a.start, a.end = snap(a.start), snap(a.end)
keep, t = [], a.start
for part in (a.cut.split(",") if a.cut else []):
    c0, c1 = sorted(snap(float(v)) for v in part.strip().split("-"))
    if c1 <= t or c0 >= a.end: continue
    if c0 > t: keep.append((t, c0))
    t = max(t, c1)
if t < a.end: keep.append((t, a.end))
if len(keep) > 1: print("EDIT keeping " + ", ".join("%.2f-%.2f" % k for k in keep))
# Pickups: a stretch of another recording in the place of a stretch cut from the take (plan "pickups").
# segs is the video in order: ("take", k0, k1, None, None) pieces and ("pick", p0, p1, index, (gap start, gap end)).
PK = plan.get("pickups", []) if plan else []
segs, placed = [], set()
for n_, (k0, k1) in enumerate(keep):
    segs.append(("take", k0, k1, None, None))
    for i_, pk in enumerate(PK):
        if i_ not in placed and n_ + 1 < len(keep) and k1 <= snap(pk["t0"]) + 1e-3 and keep[n_ + 1][0] >= snap(pk["t1"]) - 1e-3:
            segs.append(("pick", snap(pk["p0"]), snap(pk["p1"]), i_, (k1, keep[n_ + 1][0]))); placed.add(i_)
for i_ in range(len(PK)):
    if i_ not in placed: print("EDIT warning: pickup %d (take %.2f-%.2f) has no cut to sit in and was left out" % (i_ + 1, PK[i_]["t0"], PK[i_]["t1"]))


def speech_db(v):
    """how loud the speech in a stretch is: the level its louder 50 ms blocks reach"""
    n = FS // 20
    if len(v) < 4 * n: return None
    return float(np.percentile(20 * np.log10(np.sqrt((v[:len(v) // n * n].reshape(-1, n) ** 2).mean(axis=1)) + 1e-7), 80))


# Where each piece of the sound lies in the edit, in samples: from the edit's frames, so the sound is as long as the picture to a sample.
EDGE = [0]
for _k, s0, s1, _i, _g in segs: EDGE.append(EDGE[-1] + round(s1 * FPS) - round(s0 * FPS))
EDGE = [round(f_ * FS / RATE) for f_ in EDGE]
# The Studio can name a voice made from this take beforehand. It is what is heard; the cuts and the timing above stay on the take's own sound.
MADE = os.environ.get("STUDIO_VOICE_TRACK")
if MADE:
    MADE, why_ = made_voice(MADE, len(x))
    if why_: print("EDIT warning: the voice track made for this take was not used: %s. The take's own sound is used." % why_, flush=True)
    else:
        x, _ = declip(MADE); MADE = True
        print("EDIT sound: the voice comes from the track made for this take", flush=True)
pieces, PICK_NOTE, SOUND = [], [], []


def heard_in(folder):
    """what the planning wrote down beside a recording: (its words, where someone speaks or None when that was not looked for)"""
    def read(name, key):
        try: return json.load(open(os.path.join(folder, name), encoding="utf-8")).get(key)
        except (OSError, ValueError, AttributeError): return None
    return read("words.json", "words") or [], read("voice.json", "spans")


TAKE_HEARD = dict(zip(("words", "spans"), heard_in(TAKE_DIR)), quiet=sound_join.quiet_line(x, FS))
for at_, end_, (kind, s0, s1, i_, gap) in zip(EDGE, EDGE[1:], segs):
    SOUND.append({"kind": kind, "src": take if kind == "take" else os.path.abspath(PK[i_]["file"]), "s0": s0, "s1": s1, "at": at_, "n": end_ - at_,
                  "gain_db": 0.0, "eq": [], "lead": 0, "tail": 0})
    if kind == "take":
        pieces.append(dict(TAKE_HEARD, x=x, i0=int(round(s0 * FS)), n=end_ - at_, src=take)); continue
    xp = mixdown(PK[i_]["file"], os.path.join(build, "_pick_audio.wav"), FS, mono=True, work=os.path.join(TAKE_DIR, "pick_" + os.path.splitext(os.path.basename(PK[i_]["file"]))[0]))
    os.remove(os.path.join(build, "_pick_audio.wav"))
    pick_peak = float(np.abs(xp).max()); xp, _ = declip(xp); i0, n_ = int(round(s0 * FS)), end_ - at_
    xp = np.concatenate([xp, np.zeros(max(0, i0 + n_ - len(xp)))])
    match = PK[i_].get("match") or {}                          # what the plan measured between the two recordings: level and tone
    bells = [[float(f_), float(d_)] for f_, d_ in match.get("eq") or []]
    quiet_ = sound_join.quiet_line(xp, FS)
    if bells:
        c0, c1 = max(0, i0 - FS), min(len(xp), i0 + n_ + FS); xp[c0:c1] = sound_join.tone(xp[c0:c1], FS, bells)
    # the pickup as loud as the take's speech either side of it (another day, another distance from the mic)
    near = np.concatenate([x[max(0, int((gap[0] - 8) * FS)):int(gap[0] * FS)], x[int(gap[1] * FS):int((gap[1] + 8) * FS)]])
    la, lb = speech_db(near), speech_db(xp[i0:i0 + n_])
    # The plan measured the two recordings as they are. One that hit full scale was turned down since, to make room for its
    # peaks. With a voice track made for the take, the plan's figure is about another sound: measured here.
    if match.get("gain_db") is not None and (not MADE or la is None or lb is None):
        g = float(match["gain_db"]) + 20 * math.log10((0.7 if clipped_peak >= 0.985 else 1) / (0.7 if pick_peak >= 0.985 else 1))
    else: g = la - lb if la is not None and lb is not None else 0.0
    g = min(12.0, max(-12.0, g))
    g += {int(p.split("=")[0]) - 1: float(p.split("=")[1]) for p in a.pick_gain.split(",") if "=" in p}.get(i_, 0.0)
    pw_, ps_ = heard_in(os.path.join(TAKE_DIR, "pick_" + os.path.splitext(os.path.basename(PK[i_]["file"]))[0]))
    pieces.append({"x": xp * 10 ** (g / 20), "i0": i0, "n": n_, "src": SOUND[-1]["src"], "quiet": quiet_ + g, "words": pw_, "spans": ps_})
    SOUND[-1].update(gain_db=round(g, 2), eq=bells)
    PICK_NOTE.append("pickup %d: %.2f s from %s, level %+.1f dB to match the take%s" % (i_ + 1, s1 - s0, os.path.basename(PK[i_]["file"]), g, ", tone matched" if bells else ""))
    print("EDIT sound " + PICK_NOTE[-1])
x, ends_ = sound_join.join(pieces, FS)                 # overlaps that borrow only the room from beyond a cut: no hole, no click, no removed word
for p_, (lead_, tail_) in zip(SOUND, ends_): p_["lead"], p_["tail"] = lead_, tail_
if len(pieces) > 1: print("EDIT sound joins: %d, %d of them overlapped" % (len(pieces) - 1, sum(1 for e_, f_ in zip(ends_, ends_[1:]) if e_[1] or f_[0])))
del pieces
nf = int(a.fade * FS)
ramp = np.linspace(0, 1, nf)
x[:nf] *= ramp
tail = max(nf, int(min(a.hold, 0.6) * FS)) if a.end >= last_word else nf      # gentle fade over the closing hold
tail = min(tail, len(x))
x[-tail:] *= np.linspace(1, 0, tail) ** 2
FIX = json.load(open(a.fixes, encoding="utf-8")) if a.fixes else {}
GAINS = []
for g0, g1, gdb in FIX.get("gain", []):                        # a soft or loud line a reviewer measured: that span only, eased in and out
    _e, span = 0.0, None
    for kind, s0, s1, i_, gap in segs:
        if kind == "take" and s0 <= g0 < s1: span = (_e + g0 - s0, _e + min(g1, s1) - s0)
        _e += s1 - s0
    if not span or span[1] - span[0] < 0.2: print("EDIT gain %.2f-%.2f not applied: not inside one kept piece" % (g0, g1)); continue
    gdb = max(-6.0, min(6.0, float(gdb))); i0, i1 = max(0, int(span[0] * FS)), min(len(x), int(span[1] * FS)); r_ = min(int(0.08 * FS), (i1 - i0) // 2)
    env = np.ones(i1 - i0, np.float32); env[:r_] = np.linspace(0, 1, r_); env[-r_:] = np.linspace(1, 0, r_)
    GAINS.append((i0, i1, 10 ** (gdb * env / 20))); print("EDIT gain %+.1f dB on %.2f-%.2f (asked by the review)" % (gdb, span[0], span[1]))


def lift(v):
    """the review's level fixes, on the FINISHED voice: put on before the mastering, the leveller took them back out (Dec 6)"""
    for i0, i1, g in GAINS: v[i0:i1] = v[i0:i1] * g[:max(0, min(i1, len(v)) - i0)]
    return limit(v, FS) if GAINS else v



voice_raw = os.path.join(build, name + "_voice_raw.wav")       # the cut as recorded, before any processing (the hand-off)
write_wav(voice_raw, x)
before = loudness(x, FS)
# Raising a quiet recording all the way pulls its loud moments down by whatever they overshoot, which flattens the
# voice and makes the S sounds stand out (Dec 8: a studio video at -26.9 LUFS gained 3.9 dB at 4 to 8 kHz on the way to
# -14). With --max-squash the level stops where that pulling-down reaches the given dB.
gain_db = a.lufs - before
over_db = 20 * math.log10(float(np.abs(x).max()) + 1e-9) + gain_db + 1.5
capped = a.max_squash is not None and over_db > a.max_squash
if capped:
    # the loudest level, up to the one asked for, at which no band of the voice moves more than 1.5 dB against the
    # recording (the same six bands qa_edit.py compares). Starts from "the limiter pulls down --max-squash dB".
    def _bands(v):
        v = v[:FS * 300]; sp = np.abs(np.fft.rfft(v * np.hanning(len(v)))) ** 2; fq = np.fft.rfftfreq(len(v), 1.0 / FS)
        tot = sp[(fq >= 100) & (fq < 8000)].sum() + 1e-20
        return np.array([10 * np.log10(sp[(fq >= lo) & (fq < hi)].sum() / tot + 1e-12) for lo, hi in ((100, 250), (250, 500), (500, 1000), (1000, 2000), (2000, 4000), (4000, 8000))])
    _b0 = _bands(x); lo_g, hi_g = gain_db - (over_db - a.max_squash), gain_db
    for _ in range(6):
        mid_g = (lo_g + hi_g) / 2
        if np.abs(_bands(limit(x * 10 ** (mid_g / 20), FS)) - _b0).max() <= 1.5: lo_g = mid_g
        else: hi_g = mid_g
    gain_db = lo_g
y = limit(x * 10 ** (gain_db / 20), FS)
for _ in range(0 if capped else 2):
    now = loudness(y, FS)
    if abs(now - a.lufs) < 0.3:
        break
    y = limit(y * 10 ** ((a.lufs - now) / 20), FS)
if capped:
    print("LEVEL raised %.1f dB to %.1f LUFS, not to %.0f: going further would press the loud moments down and change the tone of the voice by more than 1.5 dB"
          % (gain_db, loudness(y, FS), a.lufs), flush=True)
    json.dump({"lufs": loudness(y, FS), "asked": a.lufs, "max_squash": a.max_squash}, open(os.path.join(build, name + "_level.json"), "w"))
y_plain = y; y = lift(y.copy())
after = loudness(y, FS)
voice, VOICE_KIND = os.path.join(build, name + "_voice.wav"), "made"
write_wav(voice, y)
os.remove(os.path.join(build, "_take_audio.wav"))


def voice_step(script, inp, out, *more):
    """one of the voice programs on a file: True when it wrote its own"""
    said = False
    with tempfile.TemporaryFile() as err:                      # its errors go to a file: a full pipe nobody reads would stop it
        r = subprocess.Popen([sound_python(), os.path.join(HERE, script), inp, out, *more], stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8", errors="replace",
                             env=dict(os.environ, PYTHONUNBUFFERED="1"))
        for ln_ in r.stdout:                                   # passed on as they come: this can take minutes
            if ln_.strip(): said = True; print("EDIT " + ln_.rstrip(), flush=True)
        failed = r.wait() != 0; err.seek(0); wrong = err.read().decode("utf-8", "replace").strip()[-300:]
    if failed or not said:
        for ln_ in wrong.splitlines(): print("EDIT " + ln_, flush=True)
    return not failed and os.path.exists(out)


# ---- the voice's finishing, all of it here and in this order: clean-up, a voice given instead, the review's level fixes, its mastering orders
if a.clean:
    # The clean-up gets the voice WITHOUT the review's level fixes: they go on after it, once.
    # (Until Dec 7 they were on both before and after: -6 dB asked gave -9.9.)
    if GAINS: write_wav(voice, y_plain)
    cleaned = os.path.join(build, name + "_voice_clean.wav")
    if os.path.exists(cleaned): os.remove(cleaned)
    prof = os.environ.get("STUDIO_VOICE_PROFILE") or os.path.join(os.path.dirname(take), "voice_profile.json")      # the Sound check's settings for the mic of these takes
    if voice_step("voice_clean.py", voice, cleaned, "--lufs", str(a.lufs), *(["--profile", prof] if os.path.exists(prof) else []), *(["--deep"] if a.deep_clean else [])):
        voice, VOICE_KIND = cleaned, "cleaned"
        if GAINS:
            w = wave.open(cleaned); nch_, fs_ = w.getnchannels(), w.getframerate(); c_ = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768; w.close()
            if nch_ == 1 and fs_ == FS: write_wav(cleaned, lift(c_.copy()))
            else: print("EDIT gain not applied: the cleaned voice is not in the form expected")
    elif GAINS: write_wav(voice, y)                            # no clean-up after all: the voice with the fixes on it
if a.voice:
    tmp_ = os.path.join(build, "_given_voice.wav")
    given = mixdown(os.path.abspath(a.voice), tmp_, FS, mono=True)
    was_ = [x] + ([mixdown(voice, tmp_, FS, mono=True)] if VOICE_KIND == "cleaned" else [])
    back = voice_return.compare(given, was_, FS)
    if back["verdict"] == "refuse":
        os.remove(tmp_)
        sys.exit("EDIT --voice %s was not used: %s. The video needs the same cut (start from %s_voice_raw.wav)" % (os.path.basename(a.voice), back["text"], name))
    voice, VOICE_KIND = os.path.abspath(a.voice), "given"
    print("EDIT sound: using the voice track given (%s): %s" % (os.path.basename(voice), back["text"]))
    # The voice handed out is the one as recorded, so what comes back can be far from the loudness of the video.
    aim, lv = after if capped else a.lufs, loudness(given, FS); level = lv > -69 and abs(lv - aim) > 1
    moved = back["verdict"] == "shift" or abs(len(given) - len(y)) > 0.15 * FS
    if moved or level or (wav_form(voice) or (0, 2))[1] == 2:  # on a copy, in its own channels, always a WAV
        both = mixdown(voice, tmp_, FS, mono=False); both = voice_return.in_place(both.reshape(len(both), -1), back["late"], len(y), FS)
        if lv > -69: both *= 10 ** ((lv - loudness(both.mean(axis=1), FS)) / 20)      # FFmpeg makes two channels of one 3 dB quieter
        for _ in range(3 if level else 0):                     # the limiter takes a little off again
            now = loudness(both.mean(axis=1), FS)
            if abs(now - aim) < 0.3: break
            both = both * 10 ** ((aim - now) / 20); top = np.abs(both).max(axis=1); both *= (limit(top, FS) / np.maximum(top, 1e-9))[:, None]
        voice = os.path.join(build, name + "_voice_given.wav"); write_wav(voice, both if both.shape[1] == 1 else both * 0.5 ** 0.5)      # Blender plays one channel 3 dB lower than two
        given = both.mean(axis=1)
        if level: print("EDIT sound: the voice given was at %.1f LUFS and is brought to %.1f" % (lv, loudness(given, FS)))
        print("EDIT sound: the file given is unchanged; the video has a copy" + (" as long as the edit" if moved else ""))
    os.remove(tmp_)
    if GAINS:                                                  # the review's level fixes apply to a given voice too (found Dec 13: they were skipped)
        voice = os.path.join(build, name + "_voice_given_fixed.wav"); given = lift(np.asarray(given, np.float32).copy()); write_wav(voice, given)
        print("EDIT sound: the review's %d level fix(es) are on a copy of it; the file given is unchanged" % len(GAINS))
    y, after = given, loudness(given, FS)                      # what the last line says is about the voice in the video
if FIX.get("polish"):
    pol_ = os.path.join(build, name + "_voice_polished.wav")
    if os.path.exists(pol_): os.remove(pol_)
    if voice_step("voice_polish.py", voice, pol_, "--orders", ",".join("%s=%g" % kv for kv in sorted(FIX["polish"].items()))): voice, VOICE_KIND = pol_, "polished"
    else: print("EDIT the mastering orders were NOT put on the voice")
print("EDIT audio %.1f s, loudness %.1f -> %.1f LUFS, peak %.1f dBFS" % (len(y) / FS, before, after, 20 * np.log10(np.abs(y).max())))

# ------------------------------------------------------------------ picture
sc = bpy.context.scene
clip = bpy.data.movieclips.load(take)
fps = FPS                                              # the take's own rate, exactly: 29.97 is not 30 (1 ms of drift a second)
FPS_N = int(round(fps))                                # frames in a second of counting: key frames, the closing fade
sc.render.fps, sc.render.fps_base = FPS_N, FPS_N / fps
TW, TH = clip.size
if plan:
    OW, OH = (1920, 1080) if a.shape == "16x9" else (1080, 1920)
else:
    OW, OH = TW, TH
sc.render.resolution_x, sc.render.resolution_y = OW, OH
sc.render.resolution_percentage = 100
bpy.data.movieclips.remove(clip)
src = os.path.abspath(a.picture) if a.picture else take


# Framing for punch-in cuts. The face box is the whole head (Windows' detector: hair to chin).
#   wide:   the head at this share of the frame height, or the whole picture if he already fills more than that
#   medium, close: this much tighter than wide (a change under about 20% reads as a glitch, not a choice)
#   max:    the most the source is ever enlarged. A webcam is soft: every enlargement shows.
#   eye:    where the middle of the head sits, as a share of the frame height from the top
#   head:   the space kept above the top of the head, as a share of the frame height
SIZES = {"16x9": {"wide": 0.30, "medium": 1.38, "close": 1.50, "max": 1.75, "eye": 0.40, "head": 0.17, "floor": 1.0},
         "9x16": {"wide": 0.20, "medium": 1.12, "close": 1.40, "max": 2.50, "eye": 0.36, "head": 0.10, "floor": 1.06}}


def framing(face, size, pic=None):
    """(scale, centre x, centre y in take pixels) for a shot: sized from wide, the head a little above the middle
    with room over the hair, the window kept inside the real picture (no black bars)"""
    S = SIZES[a.shape]; px0, py0, px1, py1 = pic or plan.get("picture", [0, 0, TW, TH])
    fx, fy, fh = face
    s_min = max(OW / (px1 - px0), OH / (py1 - py0))
    top = max(S["max"], s_min)
    # vertical: a window as tall as the whole picture cannot be moved, and his eyes sit where the camera put them
    # (half way down, the caption on his chin). A little tighter than the minimum leaves room to lift him.
    s_w = min(top, max(s_min * S["floor"], OH * S["wide"] / fh))
    s = min(top, s_w * {"wide": 1.0, "medium": S["medium"], "close": S["close"]}[size])
    s = min(s, max(s_min, OH * 0.62 / fh))              # the head never taller than 62% of the frame
    cw, ch = OW / s, OH / s
    cx = min(max(fx, px0 + cw / 2), px1 - cw / 2)
    cy = fy - S["eye"] * ch + ch / 2
    cy = min(cy, fy - fh / 2 - S["head"] * ch + ch / 2)     # room above the hair, even when he sits tall or leans in
    cy = min(max(cy, py0 + ch / 2), py1 - ch / 2)
    return s, cx, cy


OWN = {}                                               # the framing the plan gave the last shot, when it was held to another


def held(new, kind, first, sh_):
    """The framing of a shot. Where the camera runs on from the shot before with nothing cut out, and the two framings are
    nearly the same, the change would be a small jump and no choice: the shot before keeps its framing. Not where the plan
    follows the speaker to another place, and not where the head would leave its place by a quarter of its height or come
    near the top edge. A shot that the plan carries through a cut goes with the one it carries on."""
    p, given = PARTS[-1] if PARTS else None, OWN.pop("last", None)
    if not p or p["kind"] != kind or not last: return new
    old = p["scale"], p["cx"], p["cy"]
    if given and (sh_.get("join") or sh_.get("join_look") == "cut") and max(abs(a_ - b_) for a_, b_ in zip(new, given)) < 1e-6:
        OWN["last"] = given; return old
    if abs(first - last[2]) > 2 or sh_.get("join_look") == "left": return new
    fx, fy, fh = sh_["face"]
    if max(new[0], old[0]) / min(new[0], old[0]) >= SAME_SCALE or max(abs(new[1] - old[1]), abs(new[2] - old[2])) > fh / 4: return new
    room = lambda f_: (fy - fh / 2 - f_[2]) * f_[0] / OH + 0.5      # above the head, as a share of the frame
    if room(old) < min(room(new), HEADROOM + 0.03): return new
    if old != new: OWN["last"] = new
    return old


# the pieces of picture: each kept piece, split again wherever a shot changes
parts = []
for kind, k0, k1, i_, gap in segs:
    if kind == "pick":
        sh = next((s_ for s_ in plan["shots"] if s_.get("pick") == i_), None) or {"face": PK[i_]["face"], "size": "wide"}
        parts.append((k0, k1, sh, i_)); continue
    if not plan:
        parts.append((k0, k1, None, None)); continue
    n0 = len(parts)
    for sh in plan["shots"]:
        if "pick" in sh: continue
        p0, p1 = max(k0, snap(sh["t0"])), min(k1, snap(sh["t1"]))
        if p1 - p0 > 0.5 / fps: parts.append((p0, p1, sh, None))
    if sum(p1 - p0 for p0, p1, sh, _ in parts[n0:]) < (k1 - k0) - 1.5 / fps:
        print("EDIT warning: shots do not cover %.2f-%.2f (check the plan)" % (k0, k1))
sed = sc.sequence_editor_create()
strips, cursor = [], 1
C2 = plan.get("cam2") if plan else None
src2 = (os.path.abspath(a.picture2) if a.picture2 else C2["file"]) if C2 else None
if C2 and abs(C2["fps"] - fps) > 0.5:
    print("EDIT the second camera recorded %g frames a second, the main one %g: its shots are brought to the main one's" % (C2["fps"], fps))
PART_OF = {}                                           # a strip's name -> its piece
LENGTHS = {}


def placed(nm, path, channel, first, n, own):
    """a strip that shows n frames of the edit from this frame of the file on. A file at another frame rate is brought to
    the edit's first (frames_at_rate): the account keeps the numbers of the file itself."""
    st_ = None
    if not in_step(n, own, RATE):
        if path not in LENGTHS: mc = bpy.data.movieclips.load(path); LENGTHS[path] = mc.frame_duration; bpy.data.movieclips.remove(mc)
        ff_ = find_ffmpeg("ffmpeg", "EDIT")
        try:
            if not ff_: raise RuntimeError("ffmpeg was not found")
            st_ = sed.strips.new_movie(nm, frames_at_rate(ff_, path, first, n, own, RATE, build), channel=channel, frame_start=cursor); first = 0
        except RuntimeError as e_: print("EDIT warning: %s could not be brought to %g frames a second (%s): its picture will leave its sound" % (os.path.basename(path), fps, e_))
    if st_ is None: st_ = sed.strips.new_movie(nm, path, channel=channel, frame_start=cursor - first)
    st_.frame_offset_start = first
    st_.frame_offset_end = max(0, st_.frame_duration - first - n)
    return st_


PARTS = []                                             # every piece of picture as placed, for export_timeline.py
def note_part(kind, st_, raw_file, shown, in_f, n_f, sh_, s_=1.0, cx=None, cy=None, W_=None, H_=None, own=None):
    W_, H_ = W_ or TW, H_ or TH
    PARTS.append({"id": "p%03d" % len(PARTS), "kind": kind, "src": os.path.abspath(raw_file), "graded": os.path.abspath(shown) if os.path.abspath(shown) != os.path.abspath(raw_file) else None,
                  "in": int(in_f), "n": int(n_f), "src_fps": own or fps, "rec": int(cursor - 1), "frames": int(LENGTHS.get(os.path.abspath(shown)) or st_.frame_duration), "size": sh_["size"] if sh_ else "",
                  "scale": float(s_), "cx": float(W_ / 2 if cx is None else cx), "cy": float(H_ / 2 if cy is None else cy), "W": int(W_), "H": int(H_), "soft": None, "color": None})
    PART_OF[st_.name] = PARTS[-1]


SOFT = 5                                               # frames of dissolve where a shot is carried through a cut, when the plan does not say
SOFTS = []                                             # each one as placed, for ffmpeg_render.py: the frame it starts on and where the old picture goes on from
last = None                                            # the strip before: (strip, its file, the source frame after its last one, the shot, the file's own rate)
def carry(st, sh_):
    """This piece carries on the shot before through a cut (plan "join"): the old picture runs a few frames into the
    pause that was cut, underneath, and the new one fades in over it. Same framing, so it reads as one shot."""
    if not (sh_ and sh_.get("join") and last and last[3] is not sh_ and abs(snap(sh_["t0"]) - k0) < 1.0 / fps): return
    pst, pfile, pend, _, pown = last
    n_ = max(1, min(int(sh_.get("soft") or SOFT), int(round((min(k1, snap(sh_["t1"])) - k0) * fps)) - 1, 30))
    tail = placed(("cam2tail_%02d" if pst.name.startswith("cam2") else "tail_%02d") % len(strips), pfile, 1, pend, n_, pown)
    tail.transform.scale_x = tail.transform.scale_y = pst.transform.scale_x
    tail.transform.offset_x, tail.transform.offset_y = pst.transform.offset_x, pst.transform.offset_y
    if pst in raw2: raw2.append(tail)
    if pst in all2: all2.append(tail)
    strips.append(tail)
    st.blend_type = "ALPHA_OVER"
    st.blend_alpha = 0.0; st.keyframe_insert("blend_alpha", frame=cursor)
    st.blend_alpha = 1.0; st.keyframe_insert("blend_alpha", frame=cursor + n_)
    SOFTS.append({"rec": int(cursor - 1), "in": int(pend), "n": n_})
    print("EDIT soft cut at %.2f: the shot carries through (%d frame dissolve)" % (k0, n_))


GAIN_OF = {}                                           # a pickup's colour, brought to the take's (a graded one had it put on before its look)
raw2, all2 = [], []                                    # second-camera strips: cut as recorded (no look applied), and all of them
for k0, k1, sh, pi in parts:                           # one strip per piece, butted together (jump cuts, punch-ins)
    f0, f1 = int(round(k0 * fps)), int(round(k1 * fps))
    if pi is not None:
        # a pickup: the same moment of its own file, its picture as late against its sound as the plan measured
        pk = PK[pi]
        srcp = os.path.abspath(a.pick_picture[pi]) if pi < len(a.pick_picture) and os.path.exists(a.pick_picture[pi]) else pk["file"]
        own = plain(exact_rate(pk["fps"])); g0 = max(0, int(round((k0 + pk.get("picture_late", 0.0)) * own)))   # counted in its own frames
        st = placed("pick_%02d" % len(strips), srcp, 2, g0, f1 - f0, own)
        Wp, Hp = pk["size"]
        s_, cx, cy = framing(sh["face"], sh["size"], pk["picture"])
        try: s_, cx, cy = [float(v) for v in pk["match"]["frame"][a.shape][sh["size"]]]        # the head where the take has it, as the plan measured
        except (KeyError, TypeError, ValueError): pass
        st.transform.scale_x = st.transform.scale_y = s_
        st.transform.offset_x = -(cx - Wp / 2) * s_
        st.transform.offset_y = (cy - Hp / 2) * s_
        if srcp == pk["file"]:
            raw2.append(st)                                # as recorded beside a graded take: the plain lift, like an ungraded second camera
            try: GAIN_OF[st.name] = tuple(max(0.5, min(2.0, float(v))) for v in ((pk.get("match") or {}).get("color") or (1, 1, 1))[:3])
            except (TypeError, ValueError): pass
        print("EDIT shot %6.2f-%6.2f %-6s x%.2f  pickup %d" % (k0, k1, sh["size"], s_, pi + 1))
        note_part("pick", st, pk["file"], srcp, g0, f1 - f0, sh, s_, cx, cy, Wp, Hp, own)
        strips.append(st); cursor += f1 - f0; last = None
        continue
    two = bool(sh and sh.get("cam") == 2 and C2 and os.path.exists(src2))
    if two:
        # the same moment in the second file: it started C2["lag"] seconds after the main one
        lag_ = sh.get("lag", C2["lag"])                        # a shot has its own when the two clocks run apart
        own = plain(exact_rate(C2["fps"])); g0 = max(0, int(round((k0 - lag_ + C2.get("picture_late", 0.0)) * own))); g1 = frame_after(g0, f1 - f0, own, RATE)   # a late picture: show later frames
        st = placed("cam2_%02d" % len(strips), src2, 2, g0, f1 - f0, own)
        W2, H2 = C2["size"]
        s_, cx, cy = held(framing(sh["face"], sh["size"], C2["picture"]), "cam2", g0, sh)
        st.transform.scale_x = st.transform.scale_y = s_
        st.transform.offset_x = -(cx - W2 / 2) * s_
        st.transform.offset_y = (cy - H2 / 2) * s_
        if not a.picture2: raw2.append(st)
        all2.append(st)
        carry(st, sh); last = (st, src2, g1, sh, own)
        print("EDIT shot %6.2f-%6.2f %-6s x%.2f  camera 2" % (k0, k1, sh["size"], s_))
        note_part("cam2", st, C2["file"], src2, g0, f1 - f0, sh, s_, cx, cy, W2, H2, own)
        strips.append(st); cursor += f1 - f0
        continue
    # the picture may sit behind the sound in the recording (plan "picture_late", from the lips): show later frames
    late_f = int(round((plan.get("picture_late", 0.0) if plan else 0.0) * fps)); p0, p1 = f0 + late_f, f1 + late_f
    st = sed.strips.new_movie("take%02d" % len(strips), src, channel=2, frame_start=cursor - p0)
    st.frame_offset_start = max(0, p0)
    st.frame_offset_end = max(0, st.frame_duration - p1)
    if sh:
        s_, cx, cy = held(framing(sh["face"], sh["size"]), "take", max(0, p0), sh)
        st.transform.scale_x = st.transform.scale_y = s_
        st.transform.offset_x = -(cx - TW / 2) * s_
        st.transform.offset_y = (cy - TH / 2) * s_                 # Blender's y points up
        carry(st, sh)
        print("EDIT shot %6.2f-%6.2f %-6s x%.2f" % (k0, k1, sh["size"], s_))
        note_part("take", st, take, src, max(0, p0), f1 - f0, sh, s_, cx, cy)
    else: note_part("take", st, take, src, max(0, p0), f1 - f0, None)
    last = (st, src, p1, sh, fps)
    strips.append(st); cursor += f1 - f0
total_frames = cursor - 1
if a.vignette:
    # the look's vignette on the framed picture (the graded take has none: its corners are not the shot's corners).
    # Same shape as grade_take's: an ellipse touching the frame's edges, softened by the feather, multiplied in.
    amt, feather = [float(v) for v in a.vignette.split(",")]
    yy, xx = np.mgrid[0:OH, 0:OW]
    r = np.sqrt(((xx + 0.5) / OW - 0.5) ** 2 + ((yy + 0.5) / OH - 0.5) ** 2) / (0.5 * 1.1)
    f = (feather * 4 + 20) / 960.0
    e = np.clip((r - (1 - f)) / (2 * f), 0, 1); e = e * e * (3 - 2 * e)
    gain = np.clip(1 + e * amt * 0.006, 0, 2).astype(np.float32)
    img = bpy.data.images.new("vignette", OW, OH, alpha=False)
    px = np.ones((OH, OW, 4), np.float32); px[..., 0] = px[..., 1] = px[..., 2] = gain[::-1]
    img.pixels.foreach_set(px.ravel())
    vpath = os.path.join(build, "vignette_%dx%d.png" % (OW, OH))
    img.filepath_raw = vpath; img.file_format = "PNG"; img.save()
    vs = sed.strips.new_image("vignette", vpath, channel=3, frame_start=1)
    vs.frame_final_duration = total_frames
    vs.blend_type = "MULTIPLY"
    print("EDIT vignette %g, feather %g" % (amt, feather))
FADE_OUT = int(FPS_N * 0.5) if total_frames > fps * 3 else 0
if FADE_OUT:
    # the ending: the picture fades to black over the last half second, with the sound
    fo = sed.strips.new_effect("fade_out", "COLOR", channel=6, frame_start=total_frames - FADE_OUT + 1, length=FADE_OUT)
    fo.color = (0, 0, 0); fo.blend_type = "ALPHA_OVER"
    fo.blend_alpha = 0.0; fo.keyframe_insert("blend_alpha", frame=fo.frame_final_start)
    fo.blend_alpha = 1.0; fo.keyframe_insert("blend_alpha", frame=total_frames)
for mv in strips:
  gm = 1.15 if (mv in raw2 and a.picture) else a.gamma     # an ungraded second camera beside a graded main one: the plain lift
  # the second camera's colour brought to the main one's: here only when it is cut as recorded (a graded one was matched before its look)
  gain = GAIN_OF.get(mv.name, (1, 1, 1))
  if mv in raw2 and C2 and mv.name.startswith("cam2"): gain, gm = cam2_match.color(C2, gm)
  if abs(gm - 1.0) > 1e-3 or max(abs(v - 1) for v in gain) > 1e-3:
    if mv.name in PART_OF: PART_OF[mv.name]["color"] = {"gain": [float(v) for v in gain], "gamma": float(gm)}
    mod = mv.modifiers.new("brighten", "COLOR_BALANCE")
    cb = mod.color_balance
    cb.correction_method = "LIFT_GAMMA_GAIN"
    cb.gamma = (gm, gm, gm)
    cb.gain = gain
  if a.crop and not plan:
    # keep a 16:9 window of the take and enlarge it to the full frame (talking-head framing)
    cx0, cy0, cw = [float(v) for v in a.crop.split(",")]
    W, H = sc.render.resolution_x, sc.render.resolution_y
    ch = cw * H / W
    s = W / cw
    mv.transform.scale_x = mv.transform.scale_y = s
    mv.transform.offset_x = -((cx0 + cw / 2) - W / 2) * s
    mv.transform.offset_y = ((cy0 + ch / 2) - H / 2) * s          # Blender's y points up
    PART_OF[mv.name].update(scale=s, cx=cx0 + cw / 2, cy=cy0 + ch / 2)
if a.crop and not plan: print("EDIT crop %d,%d %dx%d -> x%.2f" % (cx0, cy0, cw, ch, s))
import re


SRT_START = plan.get("srt_start", a.start) if plan else a.start     # the take time the subtitle file counts from


SEG_E, _e = [], 0.0                                   # each piece with the edit time it starts at
for kind, s0, s1, i_, gap in segs:
    SEG_E.append((kind, s0, s1, i_, gap, _e)); _e += s1 - s0
TOTAL = _e


def edit_time(t):
    """SRT time -> time in the cut, None inside a removed stretch. Words inside a replaced stretch land on the same
    words in the pickup (the plan's map: take second -> pickup second, word by word)."""
    tt = t + SRT_START
    if tt < SEG_E[0][1]: return tt - SEG_E[0][1]
    for kind, s0, s1, i_, gap, e0 in SEG_E:
        if kind == "take":
            # a hair of tolerance: "the second this piece starts, minus the captions' start, plus it again" can come out
            # a rounding error below the start. Then the caption that ran into the cut got no end time and was shown for
            # 1 s (too many words in a second, and bare speech after it).
            if s0 - 1e-6 <= tt <= s1 + 1e-6: return e0 + min(max(tt, s0), s1) - s0
        elif gap[0] < tt < gap[1]:
            m = PK[i_].get("map") or []
            xs = [gap[0]] + [q[0] for q in m] + [gap[1]]; ys = [s0] + [q[1] for q in m] + [s1]
            return e0 + min(max(float(np.interp(tt, xs, ys)) - s0, 0.0), s1 - s0)
    if tt > SEG_E[-1][2]: return TOTAL + tt - SEG_E[-1][2]
    return None


def srt_cues(path):
    """the subtitles moved through the jump cuts: [(t0, t1, [lines], take second it starts at)], the first two in edit seconds"""
    def secs(t):
        h, m, s_ = t.replace(",", ".").split(":"); return int(h) * 3600 + int(m) * 60 + float(s_)
    cues, moved = [], []
    blocks_ = [b.strip().splitlines() for b in re.split(r"\n\s*\n", open(path, encoding="utf-8").read().strip())]
    blocks_ = [[secs(v.strip()) for v in l[1].split("-->")] + [[x.strip() for x in l[2:]]] for l in blocks_ if len(l) >= 3]
    # Every caption by the take second it started at: [that second, the second it starts at now (None: it is gone), its cut words, the words left]
    moved = [[b[0] + SRT_START, b[0] + SRT_START, [], []] for b in blocks_]
    # Words inside a stretch that was cut on request are gone from the sound, so they go from the captions too.
    # (Until Dec 7 they stayed on screen: the caption showed a sentence nobody says.) Only cuts that were asked for:
    # a trimmed pause holds no word, and a word's end time often runs on into the pause after it.
    asked = [c for c, w in zip(plan.get("cuts", []), plan.get("cut_why", [])) if w == "asked"] if plan else []
    wfile = plan.get("words") if plan else None
    if asked and wfile and os.path.exists(wfile):
        ws = json.load(open(wfile, encoding="utf-8"))["words"]

        def gone(w):
            v0, v1 = w["t0"], max(min(w["t1"], w["t0"] + 0.7), w["t0"] + 0.05)        # the voiced part of the word
            return any(min(v1, c1) - max(v0, c0) > 0.5 * (v1 - v0) for c0, c1 in asked)
        n_gone, kept_blocks = 0, []
        for i, (s0, s1, lines) in enumerate(blocks_):
            lo = s0 + SRT_START - 0.03; hi = blocks_[i + 1][0] + SRT_START - 0.03 if i + 1 < len(blocks_) else 1e9
            mine = [w for w in ws if lo <= w["t0"] < hi]
            if not any(gone(w) for w in mine): kept_blocks.append([s0, s1, lines]); continue
            if sum(len(l.split()) for l in lines) != len(mine):
                print("EDIT warning: the caption at take %.1f s runs into a cut and its words could not be matched: check that caption" % (s0 + SRT_START), flush=True)
                kept_blocks.append([s0, s1, lines]); continue
            k, new, stay, out_ = 0, [], [w for w in mine if not gone(w)], []
            for l in lines:
                toks = l.split(); left = [t_ for j, t_ in enumerate(toks) if not gone(mine[k + j])]; out_ += [t_ for j, t_ in enumerate(toks) if gone(mine[k + j])]; k += len(toks)
                if left: new.append(" ".join(left))
            n_gone += len(mine) - len(stay)
            moved[i][2:] = [out_, " ".join(new).split()]
            if not stay: moved[i][1] = None; continue               # every word of this caption was cut
            if gone(mine[0]): s0 = stay[0]["t0"] - SRT_START           # it now starts on its first word that is left
            if gone(mine[-1]): s1 = max(s0 + 0.3, min(s1, stay[-1]["t1"] - SRT_START))
            moved[i][1] = s0 + SRT_START; kept_blocks.append([s0, s1, new])
        blocks_ = kept_blocks
        if n_gone: print("EDIT %d cut word(s) taken out of the captions" % n_gone, flush=True)
    for s0, s1, lines_ in blocks_:
        lines = ["", ""] + lines_
        t0 = edit_time(s0)
        if t0 is None:                  # the cue starts inside a removed pause: it starts where the cut resumes
            t0 = next((edit_time(n0 - SRT_START) for (p0, p1), (n0, n1) in zip(keep, keep[1:]) if p1 < s0 + SRT_START <= n0), None)
        if t0 is None or t0 < -0.5: continue
        t0 = max(0.0, t0)
        # the cue's words run on after a jump cut (only silence was cut): its end goes through the cut with them.
        # Ending it at the cut flashed 11 words for a second and left the next 4 s of speech bare (review, Dec 5).
        t1 = edit_time(s1)
        if t1 is None:
            t1 = next((edit_time(n0 - SRT_START) for (p0, p1), (n0, n1) in zip(keep, keep[1:]) if p1 < s1 + SRT_START <= n0), None)
        if t1 is None: t1 = t0 + 1.0
        cues.append([t0, t1, [l.strip() for l in lines[2:]], s0 + SRT_START])
    wl = lambda ls: " ".join(ls).split()
    bare = lambda ws_: [re.sub(r"\W", "", w_).lower() for w_ in ws_]

    def put(fx):                                # the review loop: the same words broken or timed better, never other words
        kept_ = bool(fx.get("kept"))             # chosen for an earlier version of this recording; the captions may be others by now
        if fx.get("words") and "lines" in fx:
            # The person's own words for a caption that was cut since: they went onto the caption before it. They hold while the
            # caption is still there and none of the words in them are cut.
            far = lambda q: min(abs(v - fx["t"]) for v in q[:2] if v is not None)
            m_ = min(moved, key=far, default=None)
            if m_ and far(m_) <= 0.25:
                have = bare(wl(fx["lines"])); left_ = bare(m_[3])
                if not any(c[3] == m_[1] for c in cues) or any(have.count(w_) > left_.count(w_) for w_ in bare(m_[2]) if w_):
                    print("EDIT warning: your wording of the caption at take %.1f s was left out, because words in it are cut now" % fx["t"], flush=True); return False
                fx = dict(fx, t=m_[1])
        before = [i for i, c in enumerate(cues) if c[3] <= fx["t"] + 0.25]
        if kept_ and not fx.get("words"):
            same_ = [i for i, c in enumerate(cues) if abs(c[3] - fx["t"]) <= 3 and bare(wl(c[2])) == bare(wl(fx["lines"]))]
            if same_: before = [min(same_, key=lambda i: abs(cues[i][3] - fx["t"]))]
        if not before: return False
        i = before[-1]; c = cues[i]
        if "lines" in fx:
            have, want = wl(c[2]), wl(fx["lines"])
            n = len(have) - len(want)
            if want == have or fx.get("words"): c[2] = list(fx["lines"])      # "words": the owner said yes to other words
            elif 0 < n <= 3 and want == have[n:] and i > 0:                  # its first words belong to the caption before
                cues[i - 1][2][-1] += " " + " ".join(have[:n]); c[2] = list(fx["lines"])
            elif 0 < n <= 3 and want == have[:-n] and i + 1 < len(cues):     # its last words belong to the caption after
                cues[i + 1][2][0] = " ".join(have[-n:]) + " " + cues[i + 1][2][0]; c[2] = list(fx["lines"])
            # The other way round (real review, Dec 9: "which" stranded at the end of one caption, wanted at the start of
            # the next): the fix has up to three words more, and they are the neighbour's last or first words. They move over.
            elif -3 <= n < 0 and i > 0 and want[-n:] == have and wl(cues[i - 1][2])[n:] == want[:-n] and len(wl(cues[i - 1][2])) > -n:
                left_ = -n; pl_ = cues[i - 1][2]
                while left_ and pl_:
                    w_ = pl_[-1].split(); k_ = min(left_, len(w_)); pl_[-1] = " ".join(w_[:-k_]); left_ -= k_
                    if not pl_[-1]: pl_.pop()
                c[2] = list(fx["lines"])
            elif -3 <= n < 0 and i + 1 < len(cues) and want[:len(have)] == have and wl(cues[i + 1][2])[:-n] == want[len(have):] and len(wl(cues[i + 1][2])) > -n:
                left_ = -n; nl_ = cues[i + 1][2]
                while left_ and nl_:
                    w_ = nl_[0].split(); k_ = min(left_, len(w_)); nl_[0] = " ".join(w_[k_:]); left_ -= k_
                    if not nl_[0]: nl_.pop(0)
                c[2] = list(fx["lines"])
            # A short caption that only finishes the sentence (up to five words) is taken into this one: one caption, shown
            # until the short one would have ended (from a real review: four words alone on the screen).
            elif -5 <= n < 0 and i + 1 < len(cues) and want[:len(have)] == have and wl(cues[i + 1][2]) == want[len(have):]:
                c[2] = list(fx["lines"]); c[1] = cues[i + 1][1]; del cues[i + 1]
            else:
                print("EDIT caption fix at %.1f not applied: it would change the words" % fx["t"], flush=True)
                if kept_: return False
        if "t0" in fx and "t1" in fx:
            e0, e1 = edit_time(fx["t0"] - SRT_START), edit_time(fx["t1"] - SRT_START)
            lo = cues[i - 1][0] + 0.5 if i > 0 else 0.0
            hi = cues[i + 1][0] - 0.2 if i + 1 < len(cues) else TOTAL
            if e0 is not None and e1 is not None and e1 - e0 >= 0.6 and e0 >= lo and e0 < hi: c[0], c[1] = e0, e1
            else:
                print("EDIT caption fix at %.1f not applied: %s" % (fx["t"], "that time is inside a cut" if e0 is None or e1 is None else
                      "it would be on screen under 0.6 s" if e1 - e0 < 0.6 else "it would start on top of the caption before" if e0 < lo else "it would start after the caption that follows"), flush=True)
                return False
        return True

    todo, lost = list(FIX.get("captions", [])), []
    while todo:
        fx = todo.pop(0); two = [fx]
        if fx.get("kept") and fx.get("words") and any(abs(fx["t"] - v) <= 0.25 for v in lost):
            print("EDIT warning: your wording of the caption at take %.1f s was left out, because its phrase is not moved now" % fx["t"], flush=True); continue
        # a phrase moved to the next caption is two fixes: from an earlier version, both hold or neither
        if fx.get("kept") and "t1" in fx and todo and todo[0].get("kept") and 0 <= todo[0].get("t0", -1) - fx["t1"] < 0.2: two.append(todo.pop(0))
        was = [[c[0], c[1], list(c[2]), c[3]] for c in cues]
        if not all([put(f) for f in two]) and fx.get("kept"):
            cues[:] = was
            if len(two) == 2: lost += [f["t"] for f in two]      # a wording typed for one half would lose or double the moved words
    total = TOTAL
    cues = [c for c in cues if c[0] < total - 0.3]
    for i, c in enumerate(cues):        # each cue on screen long enough to read, never over the next one or past the end
        nxt = cues[i + 1][0] - 0.02 if i + 1 < len(cues) else total
        c[1] = min(max(c[1], c[0] + 0.8), max(nxt, c[0] + 0.2), total)
    return [tuple(c) for c in cues]


CUES = srt_cues(a.srt) if a.srt else None              # once, for the picture, the caption file and the account
if a.burn and a.srt:
    # captions drawn into the picture: white text on a soft dark box, bottom centre, one SRT cue at a time
    fpath = os.path.join(HERE, "fonts", "Geist-Bold.ttf")
    capfont = bpy.data.fonts.load(fpath, check_existing=True) if os.path.exists(fpath) else None
    if capfont: capfont.pack()
    blocks = CUES
    H, W = sc.render.resolution_y, sc.render.resolution_x
    if H > W:
        # The tall frame holds about 40 letters a line, fewer than the caption file's 42. Until Dec 8 the lines were joined
        # and Blender wrapped them wherever they ran out (in the middle of a phrase), so the picture did not show
        # the breaks the caption file, the check and the reviewers saw. Now the lines are broken here, at phrase ends.
        _weak = {"a", "an", "the", "our", "my", "his", "her", "their", "to", "of", "in", "on", "with", "and", "or", "but", "that", "he", "she", "we", "i",
                 "was", "is", "for", "at", "by", "from", "if", "when", "so", "you", "they", "this", "your", "next", "not", "as", "than", "into", "because",
                 "have", "has", "had", "will", "can", "been", "are", "were"}
        def _tall(lines, maxc=40):
            if all(len(l_) <= maxc for l_ in lines): return list(lines)
            ws = " ".join(lines).split(); n = len(ws); L = sum(len(w_) for w_ in ws) + n - 1
            want = max(2, -(-L // maxc)); best = None
            import itertools
            for brk in itertools.combinations(range(1, n), min(want, n) - 1):
                parts = [" ".join(ws[i_:j_]) for i_, j_ in zip((0,) + brk, brk + (n,))]
                sc_ = (max(len(p_) for p_ in parts) - min(len(p_) for p_ in parts)) + sum(40 * max(0, len(p_) - maxc) for p_ in parts) \
                    + sum(14 for p_ in parts[:-1] if p_.split()[-1].strip(",.;:").lower() in _weak) - sum(12 for p_ in parts[:-1] if p_.endswith((",", ".", ";", ":")))
                if best is None or sc_ < best[0]: best = (sc_, parts)
            return best[1] if best else list(lines)
        blocks = CUES = [(t0, t1, _tall(lines), t_) for t0, t1, lines, t_ in blocks]
    # the captions as drawn, for ffmpeg_render.py: a tall-only build has no caption file of its own to read them from
    json.dump([[t0, t1, list(lines)] for t0, t1, lines, _ in blocks], open(os.path.join(build, name + "_cues.json"), "w", encoding="utf-8"))
    H, W = sc.render.resolution_y, sc.render.resolution_x
    vertical = H > W
    for k, (t0, t1, lines, _) in enumerate(blocks):
        f0, f1 = 1 + int(round(t0 * fps)), 1 + int(round(t1 * fps))
        c = sed.strips.new_effect("cap%03d" % k, "TEXT", channel=4, frame_start=f0, length=max(4, f1 - f0))
        c.text = "\n".join(lines)
        if capfont: c.font = capfont
        c.font_size = int(round(W * 0.045 if vertical else H * 0.044)); c.color = (1, 1, 1, 1)
        c.use_box, c.box_color, c.box_margin = True, (0.03, 0.04, 0.05, 0.62), 0.012
        if hasattr(c, "box_roundness"): c.box_roundness = 0.5
        c.use_shadow, c.shadow_color, c.shadow_blur, c.shadow_offset = True, (0, 0, 0, 0.5), 0.5, 0.01
        c.wrap_width = 0.97 if vertical else 0.9      # vertical: the lines are already broken to fit; this only catches a very wide word
        c.location = (0.5, 0.162 if vertical else 0.07)            # vertical: below the chin, above the app's buttons
        c.anchor_x, c.anchor_y = "CENTER", "BOTTOM"; c.alignment_x = "CENTER"
    print("EDIT burned in %d caption cues" % len(blocks))
snd = sed.strips.new_sound("voice", voice, channel=7, frame_start=1)
sc.frame_start, sc.frame_end = 1, total_frames
print("EDIT frames %d (%.2f s) at %g fps, %d piece(s)" % (sc.frame_end, sc.frame_end / fps, fps, len(strips)))

for ws in bpy.data.workspaces:
    if hasattr(ws, "sequencer_scene"):
        ws.sequencer_scene = sc
r = sc.render
r.image_settings.media_type = "VIDEO"
r.image_settings.file_format = "FFMPEG"
ff = r.ffmpeg
ff.format, ff.codec, ff.constant_rate_factor, ff.ffmpeg_preset, ff.gopsize = "MPEG4", "H264", "HIGH", "GOOD", FPS_N
ff.audio_codec, ff.audio_bitrate, ff.audio_channels, ff.audio_mixrate = "AAC", 192, "STEREO", 48000
sc.view_settings.view_transform = "Standard"
r.use_sequencer, r.use_compositing = True, False
mp4 = os.path.join(out_dir, name + ".mp4")
r.filepath = mp4

blend = os.path.join(out_dir, name + ".blend")
bpy.ops.wm.save_as_mainfile(filepath=blend, relative_remap=False)

for t in a.still:
    sc.frame_set(1 + int(round(t * fps)))
    r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "JPEG"
    r.filepath = os.path.join(build, name + "_still_%05.1f.jpg" % t)
    bpy.ops.render.render(write_still=True)
r.image_settings.media_type = "VIDEO"
r.image_settings.file_format = "FFMPEG"
ff.format, ff.codec, ff.constant_rate_factor, ff.ffmpeg_preset, ff.gopsize = "MPEG4", "H264", "HIGH", "GOOD", FPS_N
ff.audio_codec, ff.audio_bitrate, ff.audio_channels, ff.audio_mixrate = "AAC", 192, "STEREO", 48000
r.filepath = mp4

if a.srt and not a.burn:          # burned-in captions: no sidecar .srt, or players show them twice
    def ts(v):
        v = max(0.0, v); return "%02d:%02d:%06.3f" % (v // 3600, v % 3600 // 60, v % 60)
    with open(os.path.join(out_dir, name + ".srt"), "w", encoding="utf-8") as f:
        for n, (t0, t1, lines, _) in enumerate(CUES):
            f.write("%d\n%s --> %s\n%s\n\n" % (n + 1, ts(t0).replace(".", ","), ts(t1).replace(".", ","), "\n".join(lines)))


def describe(rendered):
    """The edit's account of itself (docs/EDIT_DESCRIPTION.md, version 2), written last: everything it names is final. A
    reader never meets half a file, and `rendered` is true only for a video made from exactly this."""
    for p in PARTS:
        sf = next((s_ for s_ in SOFTS if s_["rec"] == p["rec"]), None)
        if sf:
            q = PARTS[PARTS.index(p) - 1]                      # the old picture under a dissolve is always the piece before
            p["soft"] = dict({"n": sf["n"], "in": sf["in"]}, **{k_: q[k_] for k_ in ("src", "graded", "src_fps", "scale", "cx", "cy", "W", "H")})
    used = list(dict.fromkeys([take] + [p["src"] for p in PARTS] + [p["src"] for p in SOUND]))
    S = {"version": 2, "shape": a.shape if plan else "9x16" if OH > OW else "16x9", "rate": [RATE.numerator, RATE.denominator], "fps": fps, "frame": [OW, OH],
         "total_frames": total_frames, "start": a.start, "total": TOTAL,
         "plan": {"file": os.path.basename(a.plan), "sha256": hashlib.sha256(PLAN_BYTES).hexdigest()} if plan else None,
         "inputs": [{"path": f_, "size": os.stat(f_).st_size, "mtime_ns": os.stat(f_).st_mtime_ns} for f_ in used],
         "parts": PARTS, "segs": [[k_, s0, s1, i_, list(g_) if g_ else None, e0] for k_, s0, s1, i_, g_, e0 in SEG_E], "soft": SOFTS,
         "voice": voice, "voice_raw": voice_raw, "sound": {"rate": FS, "pieces": SOUND, "voice_final": voice, "voice_kind": VOICE_KIND},
         "captions": {"cues": [{"t0": t0, "t1": t1, "lines": list(lines), "take": t_} for t0, t1, lines, t_ in CUES], "burned": bool(a.burn)} if CUES is not None else None,
         "vignette": [float(v) for v in a.vignette.split(",")] if a.vignette else None, "fade_out": FADE_OUT, "rendered": rendered, "notes": PICK_NOTE}
    path = os.path.join(build, name + "_segs.json")
    with open(path + ".part", "w", encoding="utf-8") as f: json.dump(S, f)
    for left in range(9, -1, -1):                              # Windows refuses while another program reads the old one
        try: os.replace(path + ".part", path); break
        except PermissionError:
            if not left: raise
            time.sleep(0.2)


describe(False)
if not a.no_render:
    bpy.ops.render.render(animation=True)
    describe(True)
    print("EDIT wrote", mp4, "%.0f MB" % (os.path.getsize(mp4) / 1e6))
print("EDIT blend", blend)
