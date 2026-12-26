"""A made-up voice and a made-up letter model for the word tests: every word is a tone, and the "model" hears its letters
where they are, a little late, as the real one does. SPDX-License-Identifier: GPL-3.0-or-later"""
import numpy as np

SR = 16000
VOCAB = {k: n for n, k in enumerate(["<pad>", "<s>", "</s>", "<unk>", "|"] + list("ETAONIHSRDLUMWCFGYPBVK'XJQZ"))}


def sound(said, seconds, room=0.0005, seed=1):
    """said: [(word, t0, t1)]"""
    t = np.arange(int(seconds * SR)) / SR
    x = np.random.default_rng(seed).normal(size=len(t)) * room
    for _, a, b in said:
        i = slice(int(a * SR), int(b * SR)); x[i] += 0.2 * np.sin(2 * np.pi * 200 * t[i]) + 0.05 * np.sin(2 * np.pi * 3000 * t[i])
    return x.astype(np.float32)


def letters(said, frames, late=0.03):
    """log-probabilities as the model gives them: mostly "nothing", a short peak for each letter, | after each word"""
    p = np.full((frames, len(VOCAB)), 1e-5); p[:, 0] = 1.0

    def peak(t, k, wide=1):
        i = int(round((t - 0.0125) / 0.02))
        for f in range(i, i + wide):
            if 0 <= f < frames: p[f] = 1e-5; p[f, VOCAB[k]] = 1.0
    for w, a, b in said:
        w = w.upper(); step = max(0.04, (b - a - late - 0.03) / max(1, len(w)))
        for k, c in enumerate(w): peak(a + late + k * step, "|" if c == " " else c)
        peak(a + late + len(w) * step, "|")
    return np.log(p / p.sum(1, keepdims=True)).astype(np.float32)


def model(said, seconds, **k):
    """stands in for align_words.emissions"""
    E = letters(said, int(seconds * SR) // 320, **k)
    return lambda x, load=None: (E, {k_.lower(): v for k_, v in VOCAB.items()}, 0)
