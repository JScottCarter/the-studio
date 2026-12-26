"""Room noise and room echo out of a voice, with two small trained networks that run on the processor.
SPDX-License-Identifier: GPL-3.0-or-later

    <python with numpy, scipy> voice_denoise.py in.npy out.npy --models <folder> --rate 48000 [--limit 18] [--echo]

in.npy and out.npy hold float samples of one channel, the same number of them and at the same places in time.
<folder> holds ONNX Runtime (onnx/onnxruntime/, Microsoft, MIT) and the two networks under models/:
    dpdfnet2_48khz_hr.onnx      noise. DPDFNet by Ceva (Apache-2.0), https://huggingface.co/Ceva-IP/DPDFNet
    dereverb-room.fp16.onnx     echo. dereverb_room by anvuew (GPL-3.0), converted by audiojs,
                                https://huggingface.co/audiojs/dereverb-room
How the noise network is run follows the demo in DPDFNet's repository (Apache-2.0), and the overlapping pieces of the echo step
follow demix() in ZFTurbo's Music-Source-Separation-Training (MIT). Both were rewritten and changed here.
Both only turn down parts of the recording, so they cannot make up a word. voice_clean.py runs this as a program of its
own: if it is missing or stops, the older noise step (voice_chain.reduce_noise) does the work. Nothing is sent anywhere.

--limit   the most the noise is turned down, dB. All of it would leave dead pauses and eat soft word endings.
--echo    take the echo out first. Slow (longer than the recording lasts), and it dulls a voice that has no echo.
"""
import argparse
import os
import sys

import numpy as np

NOISE, ECHO = "dpdfnet2_48khz_hr.onnx", "dereverb-room.fp16.onnx"
RATE = 48000
SPEECH = -23.0                          # dB: how loud the voice is made for the networks; a quiet voice is not noise


def missing(folder, echo=False):
    """what is not there, in words, or None"""
    if not folder or not os.path.isfile(os.path.join(folder, "onnx", "onnxruntime", "__init__.py")): return "the voice cleaner is not installed"
    for name in (NOISE, ECHO)[:2 if echo else 1]:
        if not os.path.isfile(os.path.join(folder, "models", name)): return "a part of the voice cleaner is missing"
    return None


def _session(folder, name, threads):
    if os.path.join(folder, "onnx") not in sys.path: sys.path.append(os.path.join(folder, "onnx"))                      # after the others: only onnxruntime is wanted from it
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"             # before the import, or it may report its start to Microsoft (its docs/Privacy.md, v1.32.0)
    import onnxruntime as ort
    if hasattr(ort, "disable_telemetry_events"): ort.disable_telemetry_events()
    options = ort.SessionOptions(); options.intra_op_num_threads = threads; options.inter_op_num_threads = 1
    return ort.InferenceSession(os.path.join(folder, "models", name), options, providers=["CPUExecutionProvider"])


def take_noise(x, folder, limit=18.0, say=lambda part: None):
    """x at 48 kHz. The network hears 20 ms at a time and remembers what came before, so a long voice needs no joins."""
    s = _session(folder, NOISE, 1); spec, state = (i.name for i in s.get_inputs()); meta = s.get_modelmeta().custom_metadata_map
    numbers = lambda key: np.array([float(v) for v in meta[key].split(",")], np.float32)
    memory = np.zeros(int(meta["state_size"]), np.float32); a, b = int(meta["erb_norm_state_size"]), int(meta["spec_norm_state_size"])
    memory[:a] = numbers("erb_norm_init"); memory[a:a + b] = numbers("spec_norm_init")
    n = (s.get_inputs()[0].shape[-2] - 1) * 2; hop = n // 2
    w = np.sin(0.5 * np.pi * np.sin(np.pi * (np.arange(n) + 0.5) / n) ** 2).astype(np.float32)
    late = hop + 2 * n                                                      # what comes out is this much later than what went in
    v = np.concatenate([x[hop:0:-1], x, np.zeros(late + n, np.float32)]).astype(np.float32); y = np.zeros(len(v), np.float32)
    steps = (len(v) - n) // hop + 1
    for i in range(steps):
        F = np.fft.rfft(v[i * hop:i * hop + n] * w)
        out, memory = s.run(None, {spec: np.stack([F.real, F.imag], -1)[None, None].astype(np.float32), state: memory})
        y[i * hop:i * hop + n] += np.fft.irfft(out[0, 0, :, 0] + 1j * out[0, 0, :, 1], n).astype(np.float32) * w
        if i % 500 == 0: say(i / steps)
    keep = 10 ** (-limit / 20)
    y = y[late:late + len(x)]; y *= np.float32(1 - keep)
    for at in range(0, len(x), 1 << 20): y[at:at + (1 << 20)] += np.float32(keep) * x[at:at + (1 << 20)]
    return y


def take_echo(x, folder, say=lambda part: None):
    """x at 48 kHz. Pieces of 8.7 s, each half over the one before it, as the network's makers run it."""
    from scipy.signal import resample_poly
    s = _session(folder, ECHO, 0); size, step, lap = 384000, 192000, 38400
    v = resample_poly(x, 147, 160).astype(np.float32); side = size - step
    if len(v) <= side: v = np.pad(v, (0, side + 1 - len(v)))
    p = np.pad(v, side, mode="reflect"); p = np.pad(p, (0, -(len(p) - size) % step))
    w = np.hanning(2049)[:2048].astype(np.float32); fade = np.ones(size, np.float32)
    fade[:lap] = np.linspace(0, 1, lap + 1)[1:]; fade[-lap:] = fade[:lap][::-1]
    out, weight = np.zeros(len(p), np.float32), np.zeros(len(p), np.float32); starts = range(0, len(p) - size + 1, step)
    square = np.zeros(size + 2048)
    for i in range(0, size + 1, 512): square[i:i + 2048] += w ** 2
    for k, at in enumerate(starts):
        say(k / len(starts))
        q = np.pad(p[at:at + size], 1024, mode="reflect")
        F = np.fft.rfft(np.lib.stride_tricks.sliding_window_view(q, 2048)[::512] * w, axis=1).T
        G = s.run(None, {s.get_inputs()[0].name: np.stack([F.real, F.imag])[None].astype(np.float32)})[0][0]
        rows = np.fft.irfft((G[0] + 1j * G[1]).T, 2048, axis=1) * w; y = np.zeros(size + 2048)
        for i, row in enumerate(rows): y[i * 512:i * 512 + 2048] += row
        y = (y / np.maximum(square, 1e-8))[1024:-1024]
        out[at:at + size] += y * fade; weight[at:at + size] += fade
    y = resample_poly((out / np.maximum(weight, 1e-8))[side:side + len(v)], 160, 147).astype(np.float32)
    return np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)]


def clean(x, rate, folder, limit=18.0, echo=False, say=lambda part: None):
    """float32 in, float32 out, the same length. The voice is brought to one level for the networks and back again."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import voice_chain as vc
    from scipy.signal import resample_poly
    v = x if rate == RATE else resample_poly(x, RATE, rate); v = np.asarray(v, np.float32)
    if not len(v) or not np.abs(v).max() > 0: return np.array(x, np.float32)
    pieces = [v[at:at + 300 * RATE] for at in range(0, len(v), 300 * RATE)]  # an hour in one go needs gigabytes
    levels, talk = (np.concatenate([f(part, RATE) for part in pieces]) for f in (vc.frames_db, vc.talk_levels))
    on = vc.talking(talk) if len(talk) else np.zeros(0, bool)
    if not on.any(): return np.array(x, np.float32)
    gain = 10 ** ((SPEECH - float(np.median(levels[on]))) / 20); v = v * np.float32(gain)
    if echo: v = take_echo(v, folder, lambda part: say(0.85 * part))
    if limit > 0: v = take_noise(v, folder, limit, lambda part: say((0.85 + 0.15 * part) if echo else part))
    v = v / np.float32(gain)
    if rate != RATE: v = resample_poly(v, rate, RATE)
    v = np.pad(v, (0, max(0, len(x) - len(v))))[:len(x)].astype(np.float32)
    if not np.isfinite(v).all(): raise ValueError("the result holds values that are not numbers")
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inp"); ap.add_argument("out"); ap.add_argument("--models", required=True); ap.add_argument("--rate", type=int, required=True)
    ap.add_argument("--limit", type=float, default=18.0); ap.add_argument("--echo", action="store_true")
    a = ap.parse_args(); why = missing(a.models, a.echo)
    if why: sys.exit("voice_denoise: " + why)
    last = [-1]

    def say(part):
        now = int(part * 20) * 5
        if now > last[0]: last[0] = now; print("voice_denoise: %d%%" % now, flush=True)
    np.save(a.out, clean(np.load(a.inp, mmap_mode="r", allow_pickle=False), a.rate, os.path.abspath(a.models), a.limit, a.echo, say))
    print("voice_denoise: done", flush=True)


if __name__ == "__main__": main()
