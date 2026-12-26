# SPDX-License-Identifier: GPL-3.0-or-later
"""The sound work of a podcast: joining stretches of voice, filling gaps with the room, music and quiet music, and saving.
numpy, with the shipped FFmpeg to read and write files. edit_podcast.py decides; nothing here chooses what is said.

All sound is float32 at 48,000 samples a second, voice (n,) and music (n, 2). Lengths never change by accident: every
overlap borrows sound from beyond the cut.
"""
import subprocess, tempfile, wave
import numpy as np

FS = 48000
JOIN = 0.012                    # seconds of overlap at a cut in the voice
SWELL, FADE_IN, FADE_OUT = 1.5, 1.0, 4.0
BACK_IN = 2.0                   # the voice comes back this long before a piece has faded out
LEAST = 1.5                     # seconds of music that are worth playing: a short jingle
ENOUGH = 6.0                    # a file that is too short gives up its solo down to this, and then its quiet stretches
SPEAKS_AGAIN = 1.0              # the quiet music comes up only in a pause at least this long
STEP = 480                      # samples: gain curves are drawn every 10 ms
gain = lambda db: 10 ** (db / 20)


class SoundError(Exception):
    """One sentence for the person."""


def ffmpeg(exe, *args):
    """Its output, in one piece of memory: an hour is large, and must not be held twice"""
    got = bytearray()
    with tempfile.TemporaryFile() as said, subprocess.Popen([exe, "-hide_banner", "-nostdin", "-v", "error", *map(str, args)], stdout=subprocess.PIPE, stderr=said, stdin=subprocess.DEVNULL) as p:
        while block := p.stdout.read(1 << 22): got += block
        if p.wait(): said.seek(0); raise SoundError(" ".join(said.read().decode("utf-8", "replace").split())[-300:] or "FFmpeg stopped")
    return got


def read(exe, path, channels=1, start=0.0, length=None):
    """A file's sound as float32, from `start`, or no samples when there is none there"""
    cut = (["-ss", "%.3f" % start] if start else []) + (["-t", "%.3f" % length] if length else [])
    raw = ffmpeg(exe, *cut, "-i", path, "-map", "0:a:0", "-vn", "-ac", channels, "-ar", FS, "-f", "f32le", "-c:a", "pcm_f32le", "-")
    x = np.frombuffer(raw, "<f4", len(raw) // (4 * channels) * channels)
    for at in blocks(len(x)): np.nan_to_num(x[at], copy=False, posinf=0.0, neginf=0.0)
    return x if channels == 1 else x.reshape(-1, channels)


def write_wav(path, y):
    """24 bits"""
    channels = 1 if y.ndim == 1 else y.shape[1]
    with wave.open(path, "wb") as w:
        w.setnchannels(channels); w.setsampwidth(3); w.setframerate(FS)
        for at in blocks(len(y)):
            v = np.rint(np.clip(y[at].astype(np.float64), -1, 1 - 2 ** -23) * 8388608).astype("<i4").reshape(-1, 1)
            w.writeframesraw(v.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())


def join(x, sr, keep):
    """The kept stretches one after the other. At each cut the two sides overlap, with sound from just beyond the cut."""
    marks = [(int(round(a * sr)), int(round(b * sr))) for a, b in keep]
    out = np.zeros(sum(b - a for a, b in marks), x.dtype); at = 0; half = int(JOIN * sr / 2)
    for n, (a, b) in enumerate(marks):
        part = x[a:b]; out[at:at + len(part)] = part
        if n:
            h = min(half, a, len(x) - marks[n - 1][1], (b - a) // 2, (marks[n - 1][1] - marks[n - 1][0]) // 2)
            if h > 0:
                e = marks[n - 1][1]; r = np.linspace(0, 1, 2 * h, dtype=x.dtype)
                out[at - h:at + h] = x[e - h:e + h] * (1 - r) + x[a - h:a + h] * r
        at += b - a
    return out


def edges(y, seconds=0.06):
    n = min(int(seconds * FS), len(y) // 2)
    if n: r = np.linspace(0, 1, n, dtype=y.dtype); y[:n] *= r; y[-n:] *= r[::-1]
    return y


def room(x, silences, n):
    """n samples of the empty room, from the take's own calmest silence, or None when it has none long enough"""
    best = None
    for a, b in silences:
        a, b = int((a + 0.08) * FS), int((b - 0.08) * FS)
        if b - a < 0.25 * FS: continue
        s = x[a:b][:3 * FS]; k = len(s) // 960
        lev = (s[:k * 960].reshape(k, 960).astype(np.float64) ** 2).mean(axis=1)
        restless = (lev.max() + 1e-12) / (np.median(lev) + 1e-12)               # a breath or a click is not the room
        score = restless / min(1.0, len(s) / FS)
        if best is None or score < best[0]: best = (score, s)
    if best is None: return None
    s = best[1]; lap = min(len(s) // 3, int(0.1 * FS)); out = np.zeros(n + 2 * len(s), np.float32); at = 0; turn = False
    up = np.sqrt(np.linspace(0, 1, lap, dtype=np.float32))
    while at < n + lap:                                                         # forwards and backwards, so no beat is heard
        p = (s[::-1] if turn else s).copy(); p[:lap] *= up; p[-lap:] *= up[::-1]
        out[at:at + len(p)] += p; at += len(p) - lap; turn = not turn
    return out[lap:lap + n]


def between(before, after, n):
    """a gap of n samples: the room of the part before, turning into the room of the part after"""
    if before is None and after is None: return np.zeros(n, np.float32)
    if before is None or after is None: return (after if before is None else before)[:n]
    r = np.linspace(0, 1, n, dtype=np.float32)
    return before[:n] * np.sqrt(1 - r) + after[:n] * np.sqrt(r)


def blocks(n):
    """slices of n samples, 20 seconds each: an hour in one go needs gigabytes"""
    return (slice(at, min(n, at + 20 * FS)) for at in range(0, n, 20 * FS))


def curve(points, n):
    """gain for n samples, straight in dB between (sample, dB) points"""
    t = np.arange(n // STEP + 2) * STEP
    db = np.interp(t, [p[0] for p in points], [p[1] for p in points])
    g = gain(db); out = np.empty(n, np.float32)
    for at in blocks(n): out[at] = np.interp(np.arange(at.start, at.stop), t, g)
    return out


def plan_piece(has, solo, before, after):
    """How much of a piece is played, in seconds: (alone, quietly before, quietly after), from what the file holds. None when
    there is too little of it."""
    before, after = max(0.0, before), max(0.0, after)
    short = before + solo + after - has
    if short > 0 and solo > ENOUGH: d = min(short, solo - ENOUGH); solo -= d; short -= d
    if short > 0: d = min(short, after); after -= d; short -= d
    if short > 0: d = min(short, before); before -= d; short -= d
    if short > 0: solo -= short
    return (solo, before, after) if solo >= LEAST - 0.01 else None


def fade_out(solo): return min(FADE_OUT, solo / 2)
def back_in(solo): return min(BACK_IN, solo / 4)


def shape_piece(m, solo, before, after, under):
    """The gain of one piece. under: dB of the quiet stretches against the stretch heard on its own"""
    n = len(m); s = lambda t: int(t * FS); P = []; swell = min(SWELL, solo / 4)
    if before: P += [(0, under), (s(before), under), (s(before + swell), 0.0)]
    else: P += [(0, 0.0)]
    if after: P += [(s(before + solo - swell), 0.0), (s(before + solo), under), (n, under)]
    else: P += [(n, 0.0)]
    m = m * curve(P, n)[:, None]
    fi, fo = min(n // 2, s(SWELL if before else min(FADE_IN, solo / 4))), min(n // 2, s(min(FADE_OUT, after) if after else fade_out(solo)))
    m[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)[:, None]; m[n - fo:] *= np.linspace(1, 0, fo, dtype=np.float32)[:, None]
    return m


def loop(b, start, n):
    """n samples of a seamless loop, from `start`"""
    return b[(start + np.arange(n)) % len(b)]


def seamless(b):
    f = min(2 * FS, len(b) // 4); r = np.linspace(0, 1, f, dtype=np.float32)[:, None]
    return np.concatenate([b[f:len(b) - f], b[len(b) - f:] * np.sqrt(1 - r) + b[:f] * np.sqrt(r)])


def duck(spoken, t0, t1, dip):
    """[(sample from t0, dB)]: 0 while someone speaks, up by `dip` where nobody does for a while. spoken: [(start, end)] seconds"""
    P, at = [], t0
    def rest(a, b):
        if b - a < SPEAKS_AGAIN: return
        up = min(0.5, (b - a) / 3); P.extend([(a + 0.1, 0.0), (a + 0.1 + up, dip), (b - 0.1 - up / 2, dip), (b - 0.1, 0.0)])
    for a, b in spoken:
        if b <= t0 or a >= t1: continue
        rest(at, a); at = max(at, b)
    rest(at, t1)
    return [((t - t0) * FS, d) for t, d in P] or [(0, 0.0)]


# ---- saving
def meta(path, tags, chapters, seconds):
    """FFmpeg's own text form for tags and chapters"""
    safe = lambda v: "".join("\\" + c if c in "=;#\\\n" else c for c in str(v).replace("\r", ""))
    rows = [";FFMETADATA1"] + ["%s=%s" % (k, safe(v)) for k, v in tags.items() if v]
    for n, c in enumerate(chapters):
        end = chapters[n + 1]["seconds"] if n + 1 < len(chapters) else seconds
        rows += ["[CHAPTER]", "TIMEBASE=1/1000", "START=%d" % round(c["seconds"] * 1000), "END=%d" % round(end * 1000), "title=" + safe(c["title"])]
    with open(path, "w", encoding="utf-8", newline="\n") as f: f.write("\n".join(rows) + "\n")


def encode(exe, wav, info, cover, out, stereo):
    """the WAV as an MP3 or M4A, with its tags, chapters and cover picture"""
    mp3 = out.lower().endswith(".mp3"); rate = "192k" if stereo else "128k"
    art = ["-i", cover] if cover else []
    pic = ["-map", "2:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic", "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"] if cover else []
    quieter = 0.97 if stereo else 0.95                                    # what LAME makes a sound at these rates: up to 0.45 dB below the loudness that was asked for
    kind = ["-af", "volume=%.5f" % (1 / quieter), "-c:a", "libmp3lame", "-id3v2_version", "3", "-write_xing", "1"] if mp3 else ["-c:a", "aac", "-movflags", "+faststart"]
    ffmpeg(exe, "-y", "-i", wav, "-f", "ffmetadata", "-i", info, *art, "-map", "0:a:0", *pic, "-map_metadata", "1", "-map_chapters", "1", *kind, "-b:a", rate, out)


def small_cover(exe, picture, out):
    """A copy that fits inside the file; the full picture goes to the podcast's host"""
    ffmpeg(exe, "-y", "-i", picture, "-frames:v", "1", "-vf", "scale='min(1400,iw)':-2,format=yuvj420p", "-q:v", "3", out)
    return out
