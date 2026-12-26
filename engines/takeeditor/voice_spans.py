"""Where someone speaks in a recording: Silero's voice detector, worked out with numpy alone.

SPDX-License-Identifier: GPL-3.0-or-later (the model file in models/ is Silero's own, MIT: silero_vad_LICENSE.txt)

    python voice_spans.py <16 kHz mono wav> <out.json>

Writes {"spans": [[t0, t1], ...], "by": "silero" or "level"}, seconds of the recording. "level" means the detector could
not run, and the spans are the loud stretches only.

The network is small (a spectrum, four convolutions, one LSTM), so it needs no PyTorch: the same figures come out as from the
maker's own file. Its steps, and the rule for start and end, follow Silero VAD 6.3's own code. It sees 32 ms at a time.
"""
import json, os, struct, sys, wave
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "models", "silero_vad_16k.safetensors")
SR, STEP, BEFORE = 16000, 512, 64
# The maker's own rule: speech starts at 0.5 and has ended when it stays under 0.35 for 100 ms
SPEECH, NOT_SPEECH = 0.5, 0.35
SHORTEST_PAUSE, SHORTEST_VOICE = 0.10, 0.10       # (his 0.25 s for a voice drops a short "yes")


def _weights(path=MODEL):
    with open(path, "rb") as f: raw = f.read()
    n = struct.unpack("<Q", raw[:8])[0]; head = json.loads(raw[8:8 + n]); out = {}
    for name, d in head.items():
        if name == "__metadata__": continue
        a, b = d["data_offsets"]
        out[name] = np.frombuffer(raw[8 + n + a:8 + n + b], "<f4").reshape(d["shape"])
    return out


def _conv(x, w, bias=None, stride=1, pad=0):
    """x: (batch, channels, time)"""
    if pad: x = np.pad(x, ((0, 0), (0, 0), (pad, pad)))
    k = w.shape[2]; win = np.lib.stride_tricks.sliding_window_view(x, k, axis=2)[:, :, ::stride]     # (batch, channels, time, k)
    b, c, t, _ = win.shape
    y = (win.transpose(0, 2, 1, 3).reshape(b * t, c * k) @ w.reshape(w.shape[0], c * k).T).reshape(b, t, -1).transpose(0, 2, 1)
    return y if bias is None else y + bias[None, :, None]


def chances(x, w=None):
    """how likely each 32 ms holds a voice (0 to 1). x: 16 kHz floats, 1.0 = full scale"""
    w = w or _weights()
    x = np.asarray(x, np.float32); n = -(-len(x) // STEP)
    if not n: return np.zeros(0, np.float32)
    x = np.concatenate([np.zeros(BEFORE, np.float32), x, np.zeros(n * STEP - len(x), np.float32)])
    at = np.lib.stride_tricks.sliding_window_view(x, BEFORE + STEP)[::STEP]       # a view: written out it took 0.5 GB for an hour
    out = np.zeros(n, np.float32); h = np.zeros(128, np.float32); c = np.zeros(128, np.float32)
    both = np.concatenate([w["lstm_cell.weight_ih"], w["lstm_cell.weight_hh"]], 1); bias = w["lstm_cell.bias_ih"] + w["lstm_cell.bias_hh"]
    last, off = w["final_conv.weight"][0, :, 0], w["final_conv.bias"][0]
    sig = lambda v: 1.0 / (1.0 + np.exp(-v))
    for i in range(0, n, 512):                         # half a minute at a time keeps an hour in little memory
        b = at[i:i + 512]
        b = np.concatenate([b, b[:, -2:-66:-1]], 1)[:, None]          # the end mirrored, as in the model
        s = _conv(b, w["stft_conv.weight"], stride=128)
        e = np.sqrt(s[:, :129] ** 2 + s[:, 129:] ** 2)
        for name, stride in (("conv1", 1), ("conv2", 2), ("conv3", 2), ("conv4", 1)):
            e = np.maximum(_conv(e, w[name + ".weight"], w[name + ".bias"], stride, 1), 0)
        for j, v in enumerate(e[:, :, 0]):
            g = both @ np.concatenate([v, h]) + bias
            c = sig(g[128:256]) * c + sig(g[:128]) * np.tanh(g[256:384])
            h = sig(g[384:]) * np.tanh(c)
            out[i + j] = sig(last @ np.maximum(h, 0) + off)
    return out


def spans_from(p, seconds):
    """[[t0, t1], ...] from chances()"""
    out, on, quiet = [], None, None; d = STEP / SR
    for i, v in enumerate(p):
        if v >= SPEECH:
            quiet = None
            if on is None: on = i
        elif on is not None and v < NOT_SPEECH:
            if quiet is None: quiet = i
            if (i + 1 - quiet) * d >= SHORTEST_PAUSE: out.append([on, quiet]); on = quiet = None
    if on is not None: out.append([on, len(p) if quiet is None else quiet])
    return [[round(a * d, 3), round(min(b * d, seconds), 3)] for a, b in out if (b - a) * d >= SHORTEST_VOICE]


def read_wav(path):
    with wave.open(path) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (SR, 1, 2): raise ValueError("the sound must be 16 kHz, mono, 16 bit")
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768


def find(wav, pauses=None):
    """the account of a recording. pauses: the quiet stretches by level, used when the detector cannot run"""
    x = read_wav(wav); secs = len(x) / SR
    try:
        p = chances(_loud_enough(x))
        if not np.isfinite(p).all(): raise ValueError("the detector gave no figures")
        return {"spans": spans_from(p, secs), "by": "silero"}
    except (OSError, ValueError, KeyError, MemoryError, struct.error) as e:
        print("VOICE warning: the voice detector could not run (%s); the level of the sound is used instead" % e, flush=True)
    out, t = [], 0.0
    for a, b in list(pauses or []) + [(secs, secs)]:
        if a - t > 0.02: out.append([round(t, 3), round(a, 3)])
        t = b
    return {"spans": out, "by": "level"}


def _loud_enough(x):
    """A voice recorded 30 dB too low is taken for noise (the sound work measured it): it is raised for the detector only."""
    if not len(x): return x
    n = SR // 20; b = np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(1)) if len(x) >= n else np.array([np.abs(x).max()])
    top = float(np.percentile(b, 95))
    return x if top <= 0 or top >= 0.03 else np.clip(x * min(0.05 / top, 60.0), -1, 1)


# ---- pauses
MISSED = 0.12                         # speech the level method missed counts from this length on (the detector ends 40 ms late)


TAIL = 0.06                           # the end of an ordinary sound, dying away just under the line: not counted
OVER_ROOM = 3.0                       # dB: a voice the detector hears at the level of the room alone is no sound anyone would miss


def over_room(x):
    """a function (t0, t1) -> whether an eighth of a second in there is louder than the room"""
    n = SR // 50; db = 20 * np.log10(np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(1)) + 1e-7) if len(x) >= n else np.zeros(0)
    heard = np.flatnonzero(db > -90)                   # silence between the words (a microphone that mutes) is the room's level, a muted start or end is not
    room = float(np.percentile(np.maximum(db[heard[0]:heard[-1] + 1], -90), 10)) if len(heard) else 0.0
    def louder(t0, t1):
        b = 10 ** (db[int(t0 * 50):max(int(t0 * 50) + 1, int(t1 * 50))] / 10)
        return bool(len(b)) and 10 * np.log10(max(b[i:i + 6].mean() for i in range(max(1, len(b) - 5)))) >= room + OVER_ROOM
    return louder


def sure_pauses(pauses, voice, words=(), louder=None):
    """The quiet stretches (by level) in which nobody speaks by any measure: a voice the detector hears there, or a word
    whose place was measured in the sound, is taken out of them. A pause nobody speaks in comes back untouched."""
    said = [(a, b, True) for a, b in voice] + [(w["t0"], w["t1"], False) for w in words if w.get("from") in ("aligned", "heard") and w.get("sure", 0) >= 0.5]
    out = []
    for p0, p1 in pauses:
        t = p0
        inside = [(max(a, p0), min(b, p1), by_ear) for a, b, by_ear in said if min(b, p1) - max(a, p0) >= MISSED]
        for a, b in sorted((a, b) for a, b, by_ear in inside if not (by_ear and louder) or louder(max(a, p0 + TAIL), min(b, p1 - TAIL))):
            if a - t >= MISSED: out.append((t, a))
            t = max(t, b)
        if t == p0 or p1 - t >= MISSED: out.append((t, p1))
    return out


# How a pause is tightened. sentence, comma: what stays of it (seconds); need_*: how long it must be to be touched.
# "tidy" is the rule the editor always had. In a phrase a pause is the speaker's delivery: only dead air goes.
RULES = {"tidy": {"sentence": 0.65, "comma": 0.40, "slack": 0.60, "phrase": 0.40, "phrase_from": 2.0, "piece": None},
         "tighter": {"sentence": 0.45, "comma": 0.32, "slack": 0.30, "phrase": 0.40, "phrase_from": 1.2, "piece": 3.0}}
FLOOR = 0.30                          # no pause is ever left shorter than this


def tighten(p0, p1, ending, rule, slack=None):
    """(c0, c1, seconds gone): what to take out of a pause after a word with this ending, or None to leave it. The quiet
    left stands on both sides of the join, a little more of it ahead of the next word."""
    r = RULES[rule]; stop, comma = ending in ".?!", ending in ",;:"
    keep = max(FLOOR, r["sentence"] if stop else r["comma"] if comma else r["phrase"])
    if p1 - p0 < (keep + (r["slack"] if slack is None else slack) if stop or comma else r["phrase_from"]): return None
    return round(p0 + keep * 0.45, 2), round(p1 - keep * 0.55, 2), p1 - p0 - keep


if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit("VOICE use: python voice_spans.py <16 kHz mono wav> <out.json>")
    res = find(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8") as f: json.dump(res, f)
    print("VOICE %d stretches of speech, by %s" % (len(res["spans"]), res["by"]))
