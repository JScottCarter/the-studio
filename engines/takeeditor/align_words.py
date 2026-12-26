# SPDX-License-Identifier: GPL-3.0-or-later
"""Where each word really starts and ends, from the sound itself, and what was said twice.

Whisper and the script say WHICH words there are; the wav2vec2 model the Studio already has (literal_words.py) says WHEN
each letter was heard. The letters are lined up with the sound (CTC forced alignment, plain numpy). That model marks the
middle of a sound, not its edges, so an edge beside silence is then read from the sound's own level. Where two words run
together there is no edge to read: the point between them is an estimate, both words share it, and `cut_ok` is false.

    from align_words import align
    r = align(x16, words, extras, skip, script, heard)      # x16: floats at 16 kHz, never cleaned-up sound
"""
import difflib, functools, re, unicodedata
import numpy as np
from true_timing import sound_range, SILENT

SR, HOP = 16000, 320
STEP, MIDDLE = HOP / SR, 0.0125         # one model frame is 20 ms; it listens to 25 ms, so its middle is 12.5 ms in
PIECE, CONTEXT = 1000, 100              # frames: 20 s at a time, with 2 s of sound on each side that is not used
REACH = 5.0                             # seconds of voice a word may sit away from where Whisper put it
FILLER = 2.5                            # cost of a frame of speech that is in no word
SKIP, SKIP_DOUBTED = 8.0, 3.0           # cost of leaving a word out; less for one Whisper gave no time or did not hear
SURE, CUT_SURE = 0.5, 0.6
GAP = 0.10                              # a silence shorter than this can be the closed mouth inside a T or a P
DIP, BURST, BLIP = 0.06, 0.08, 0.05
UNHEARD, ASTRAY = 0.1, 0.2              # an end letter fainter than this, this many seconds from the next one, was not said
PLAIN = 18                              # dB the voice must stand above the room before a silence is believed
# said twice on purpose more often than by mistake, where no script tells; the doubted ones are listed, to be listened to first
DOUBTED = {"that", "had"}
MEANT = {"that", "had", "very", "really", "no", "yes", "yeah", "so", "bye", "ha", "more", "many", "well", "okay", "hear"}
norm = lambda w: re.sub(r"[^a-z0-9]", "", plain(w).lower())
same = functools.lru_cache(1 << 16)(lambda p, q: p == q or (min(len(p), len(q)) >= 4 and difflib.SequenceMatcher(None, p, q).ratio() >= 0.75))


def plain(s):
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


# ---- how a written word is said
ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen").split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
ORDINAL = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}
SHORT = {"mr": "mister", "mrs": "missus", "dr": "doctor", "vs": "versus", "etc": "et cetera", "st": "street", "jr": "junior", "sr": "senior"}
COINS = {"$": ("dollar", "cent"), "\u00a3": ("pound", "p"), "\u20ac": ("euro", "cent")}
SIGNS = {"&": "and", "+": "plus", "=": "equals", "@": "at", "%": "percent"}


def number(n):
    if n < 20: return ONES[n]
    if n < 100: return TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else "")
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size: return number(n // size) + " " + name + (" " + number(n % size) if n % size else "")


def _numbers(d):
    """the ways to say a run of digits, the usual one first"""
    n = int(d.replace(",", "")); out = [number(n)] if n < 10 ** 12 else []
    if "," not in d:
        if len(d) == 4 and d[0] != "0" and d[1:] != "000":
            a, b = n // 100, n % 100
            year = number(a) + " " + ("hundred" if b == 0 else "oh " + ONES[b] if b < 10 else number(b))
            out = [year] + out if 1100 <= n < 2000 or n >= 2010 else out + [year]
        if len(d) > 2 or d[0] == "0" and len(d) > 1:
            out += [" ".join("oh" if c == "0" else ONES[int(c)] for c in d), " ".join(ONES[int(c)] for c in d)]
        if len(d) == 3 and d[0] != "0" and d[1:] != "00": out.append(number(n // 100) + " " + ("oh " if n % 100 < 10 else "") + number(n % 100))
    if n > 100 and n % 100: out.append(re.sub(r"hundred (?=\w)", "hundred and ", number(n)))
    return out


def _last(text, change):
    head, _, tail = text.rpartition(" ")
    return (head + " " if head else "") + change(tail)


_ord = lambda w: ORDINAL.get(w) or (w[:-1] + "ieth" if w.endswith("y") else w + "th")
_many = lambda w: w[:-1] + "ies" if w.endswith("y") else w + ("es" if w.endswith("x") else "s")


def spoken(word):
    """the ways this written word can be said, as lower case letters, ' and spaces. [] when there is nothing to say."""
    w = plain(word).strip(); low = w.lower()
    bare = low.strip(".,;:!?\"'()[]")
    if bare in SHORT and (bare != "st" or "." in low):
        return [SHORT[bare]] + (["saint"] if bare == "st" else [])
    if re.fullmatch(r"(?:[a-z]\.)+[a-z]?", low.strip(",;:!?\"'()[]")) and len(bare) > 1:
        return [" ".join(re.findall("[a-z]", low))]
    m = re.fullmatch(r"([$\u00a3\u20ac])?(\d[\d,]*)(?:([.:])(\d+))?(st|nd|rd|th|'?s)?(%)?", bare)
    if m:
        cur, d, dot, frac, end, pct = m.groups(); outs = _numbers(d.rstrip(","))
        coin = COINS.get(cur)
        if coin and dot == "." and not frac.strip("0"): dot = None                  # nobody says the cents of $5.00
        if dot == ":":
            minute = "o'clock" if int(frac) == 0 else "oh " + ONES[int(frac)] if int(frac) < 10 else number(int(frac[:2]))
            outs = [outs[0] + " " + minute] + ([outs[0]] if int(frac) == 0 else [])
        elif dot and coin and len(frac) == 2:
            outs = [o + " " + t for o in outs[:1] for t in (number(int(frac)), "%ss and %s %ss" % (coin[0], number(int(frac)), coin[1]))]
        elif dot: outs = [outs[0] + " point " + " ".join(ONES[int(c)] for c in frac)]
        if coin and not (dot and len(frac) == 2): outs = [o + " " + coin[0] + ("" if d == "1" and not dot else "s") for o in outs[:3]]
        if end in ("st", "nd", "rd", "th"): outs = [_last(o, _ord) for o in outs[:2]]
        elif end: outs = [_last(o, _many) for o in outs[:3]]
        return [o + " percent" for o in outs[:2]] if pct else outs
    outs = [""]
    parts = re.findall(r"[A-Za-z']+|\d[\d,]*|[&+=@%]|[.\-/]", w)
    for k, p in enumerate(parts):
        inside = 0 < k < len(parts) - 1
        if p in SIGNS: ways = [SIGNS[p]]
        elif p == ".": ways = ["dot", ""] if inside else [""]
        elif p == "-": ways = ["", "to"] if inside and parts[k - 1][0].isdigit() and parts[k + 1][0].isdigit() else [""]
        elif p == "/": ways = ["", "slash"] if inside else [""]
        elif p[0].isdigit(): ways = _numbers(p.rstrip(","))[:3]
        else:
            t = p.strip("'").lower(); ways = [t]
            if t and (p.isupper() and 2 <= len(t) <= 5 or not re.search("[aeiouy]", t) and 2 <= len(t) <= 4): ways.append(" ".join(t.replace("'", "")))
        outs = [(o + " " + v).strip() for o in outs for v in ways][:8]
    return [o for o in dict.fromkeys(outs) if o]


# ---- what the model hears
def emissions(x, load=None):
    """(log-probability of each letter in each 20 ms, {letter: column}, column of "nothing"). In pieces, so a long take
    needs no more memory than a short one; on the processor when the graphics card runs out."""
    import torch
    import literal_words
    proc, model, dev = (load or literal_words._load)()
    tk = proc.tokenizer; vocab = {k.lower(): v for k, v in tk.get_vocab().items()}; blank = tk.pad_token_id

    def listen(seg):
        nonlocal model, dev
        iv = proc(seg, sampling_rate=SR, return_tensors="pt").input_values
        for _ in range(2):
            try:
                with torch.no_grad(): return torch.log_softmax(model(iv.to(dev)).logits.float(), -1)[0].cpu().numpy()
            except RuntimeError:
                if dev == "cpu": raise
                print("the graphics card could not do the word timing: the processor does it")
                dev = "cpu"; model = model.to(dev); torch.cuda.empty_cache()
                literal_words._cache.update(m=model, d=dev)
    n = max(1, len(x) // HOP); out = np.full((n, max(vocab.values()) + 1), -20.0, np.float32); out[:, blank] = 0.0
    for a in range(0, n, PIECE):
        b, s0 = min(a + PIECE, n), max(0, a - CONTEXT)
        seg = x[s0 * HOP:(b + CONTEXT) * HOP + 80]
        if b == n: seg = np.concatenate([seg, np.zeros(400, seg.dtype)])          # so the last frame is heard too
        if len(seg) < 800 or np.abs(seg).max() < 2.0 / 32768: continue       # mute: nothing to hear, and it would make letters up
        lp = listen(seg)[a - s0:b - s0]
        out[a:a + len(lp), :lp.shape[1]] = lp
    return out, vocab, blank


def literal(E, vocab, blank):
    """[(t0, t1, word)] as the model writes them down by itself, roughly spelled"""
    name = {v: k for k, v in vocab.items()}; best = E.argmax(1); words, cur, t0, t1, old = [], "", 0, 0, blank
    for i, c in enumerate(list(best) + [vocab["|"]]):
        if c != old and c != blank:
            ch = name[int(c)]
            if ch == "|":
                if cur: words.append((t0 * STEP + MIDDLE, t1 * STEP + MIDDLE, cur))
                cur = ""
            elif len(ch) == 1:
                if not cur: t0 = i
                cur += ch
        if c != blank and cur and c != vocab["|"]: t1 = i
        old = c
    return words


# ---- where it is quiet
class Quiet:
    """The stretches with no voice. An end that fades into the room is found late rather than early: a word keeps its
    last sound. A recording whose room is nearly as loud as its voice has no stretch we could trust."""
    HOP = 80

    def __init__(self, x):
        n = max(0, (len(x) - 320) // self.HOP + 1); quiet = np.ones(n, bool); self.length = len(x) / SR
        # as it is, and with hiss raised, so an S at the end counts as voice; higher there, because a breath is hiss too
        for y, part, least in ((x, 0.25, 6.0), (np.diff(x, prepend=x[:1]) if len(x) else x, 0.5, 8.0)):
            s = y[:(n + 3) * self.HOP if n else 0].reshape(-1, self.HOP)              # 5 ms at a time: a long take stays small
            s = np.einsum("ij,ij->i", s, s, dtype=np.float64); s = np.concatenate([s, np.zeros(max(0, 3 - len(s)))])
            db = 10 * np.log10((s[:-3] + s[1:-2] + s[2:-1] + s[3:]) / 320 + 1e-14)
            floor, top = sound_range(db); loud = db[db > floor + 12]
            if len(loud) >= 60: top = float(np.percentile(loud, 90))            # the voice's level, also when he hardly speaks
            if top - floor >= PLAIN: quiet &= db < floor + max(least, part * (top - floor))
            elif y is x: quiet &= db <= SILENT
        self.on = ~quiet
        self.clock = np.arange(n + 1) * self.HOP / SR
        self.voice = np.concatenate([[0.0], np.cumsum(self.on)]) * self.HOP / SR
        self.rising = self.voice + self.clock * 1e-9

    def runs(self, t0, t1):
        """the silences inside t0 to t1"""
        i0, i1 = max(0, int(round((t0 - 0.01) * SR / self.HOP))), max(0, int(round((t1 - 0.01) * SR / self.HOP)))
        v = self.on[i0:i1]
        if not len(v): return []
        e = np.flatnonzero(np.diff(np.concatenate([[1], v.astype(np.int8), [1]]))).reshape(-1, 2)
        out = []
        for a, b in (e + i0) * self.HOP / SR + 0.01:
            # a click in a long pause is not a word; after a short dip it can be the end of a T
            if out and a - out[-1][1] <= (BLIP if out[-1][1] - out[-1][0] > 0.12 else 0.02) + 1e-6: out[-1][1] = float(b)
            else: out.append([float(a), float(b)])
        return [q for q in out if q[1] - q[0] >= DIP]

    def between(self, a, b):
        """(end of the sound that a is in, start of the sound that b is in), None for each side that no real silence
        lies close enough to"""
        far = b
        while far < min(b + 0.1, self.length) and not self._on(far): far += 0.005     # the model can mark a letter just before it sounds
        q = self.runs(a, far)
        if not q or max(e - s for s, e in q) < GAP: return None, None
        k = 0                                   # the little burst that ends a T or a K belongs to its word
        while k + 1 < len(q) and q[k][1] - q[k][0] <= 0.12 and q[k + 1][0] - q[k][1] <= BURST: k += 1
        return q[k][0] if q[k][0] - a < 0.5 else None, q[-1][1] if b - q[-1][1] < 0.35 else None

    def _on(self, t):
        i = int(round((t - 0.01) * SR / self.HOP))
        return bool(self.on[i]) if 0 <= i < len(self.on) else False

    def reach(self, t, seconds):
        """the time that lies `seconds` of voice from t, and at least as many seconds of clock"""
        there = float(np.interp(np.interp(t, self.clock, self.voice) + seconds, self.rising, self.clock))
        return min(t + seconds, there) if seconds < 0 else max(t + seconds, there)


# ---- lining the letters up with the sound
def viterbi(E, vocab, blank, items, quiet, avoid=(), again=()):
    """For each item {"say", "t0", "t1", "skip"}: [(first frame, last frame, column), ...] of its letters, or None when
    the sound has no room for that word. again: [(first try, second try)] in seconds: a word Whisper put on the first
    may be as far on as the second. avoid: [(frame, frame)] where a letter is taken only if it fits nowhere else."""
    T, V = E.shape
    pause = np.maximum(E[:, blank], E[:, vocab["|"]])
    letters = [v for k, v in vocab.items() if k == "'" or len(k) == 1 and k.isalpha()]
    other = np.maximum(pause, E[:, letters].max(1) - FILLER)
    ext = np.concatenate([E, pause[:, None], other[:, None]], 1).astype(np.float64)
    for i0, i1 in avoid: ext[i0:i1, :V] -= 1.0
    IN, OUT = V, V + 1
    tok, gaps, lo, hi = [OUT], [0], [0], [0]
    for it in items:
        a, b = quiet.reach(it["t0"], -REACH), quiet.reach(max(it["t0"], it["t1"]), REACH)
        on = max(it["t0"], it["t1"])
        for t0, t1 in again:                                                   # in order: a third try is reached from the second
            if t0 - REACH < on < t1: on += t1 - t0; b = max(b, quiet.reach(on, REACH))
        a, b = max(0, int(a / STEP)), min(T - 1, int(b / STEP) + 1)
        for c in it["say"].replace(" ", ""): tok += [vocab[c], IN]
        tok[-1] = OUT; new = len(tok) - gaps[-1] - 1; lo += [a] * new; hi += [b] * new; gaps.append(len(tok) - 1)
    tok, gaps = np.array(tok), np.array(gaps); S = len(tok)
    for g0, g1 in zip(gaps, gaps[1:]): hi[g0] = max(hi[g0], hi[g1])         # speech in no word is waited out between two words
    lo = np.minimum.accumulate(np.array(lo)[::-1])[::-1]; hi = np.maximum.accumulate(np.array(hi)); lo[0] = 0; hi[-1] = T - 1
    lo[1:] = np.minimum(lo[1:], hi[:-1])
    lo = np.minimum(lo, np.maximum(0, T - 1 - (S - np.arange(S))))
    first, last = np.searchsorted(hi, np.arange(T)), np.searchsorted(lo, np.arange(T), side="right")
    letter = tok < V; hop = np.zeros(S, bool)                                # may a letter follow the one before it with no pause?
    hop[2:] = letter[2:] & letter[:-2] & (tok[2:] != tok[:-2])
    span = np.diff(gaps); cost = np.array([it["skip"] for it in items] or [0.0])
    D = np.full(S + 2, -np.inf); D[2] = 0.0; back = []; old = 0              # (two cells in front, so state s sits at s + 2)
    for t in range(T):
        a, b = min(first[t], S - 1), last[t]
        if t:
            come = np.stack([D[a + 2:b + 2], D[a + 1:b + 1], np.where(hop[a:b], D[a:b], -np.inf)])
            how = come.argmax(0); best = come[how, np.arange(b - a)]
            g0, g1 = np.searchsorted(gaps, max(a, 1)), np.searchsorted(gaps, b)
            if g1 > g0:
                k = np.arange(g0, g1); v = D[gaps[k - 1] + 2] - cost[k - 1]; at = gaps[k] - a; win = v > best[at]
                best[at[win]] = v[win]; how[at[win]] = 3
        else:
            best = np.where(np.arange(a, b) <= 1, 0.0, -np.inf); how = np.zeros(b - a, int)
        D[old + 2:a + 2] = -np.inf; D[a + 2:b + 2] = best + ext[t][tok[a:b]]
        back.append((a, how.astype(np.uint8))); old = a
    s = S - 1 if S < 2 or D[S + 1] >= D[S] else S - 2
    if not np.isfinite(D[s + 2]): raise ValueError("the words do not fit this sound")
    seen = {}
    for t in range(T - 1, -1, -1):
        if letter[s]: f = seen.setdefault(int(s), [t, t]); f[0] = t
        a, how = back[t]; h = int(how[s - a])
        if t == 0: break
        s -= h if h < 3 else span[np.searchsorted(gaps, s) - 1]
    return [None if g0 + 1 not in seen else [(seen[s_][0], seen[s_][1], int(tok[s_])) for s_ in range(g0 + 1, g1, 2)]
            for g0, g1 in zip(gaps, gaps[1:])]


def _best_way(ways, near):
    """the way of saying a word that is closest to what the model wrote down around it"""
    if len(ways) < 2 or not near: return 0
    def fit(w):
        m = sum(b.size for b in difflib.SequenceMatcher(None, w, near, autojunk=False).get_matching_blocks() if b.size > 1 or len(w) < 3)
        return m - 0.6 * (len(w) - m)
    return max(range(len(ways)), key=lambda k: (fit(ways[k]), -k))


# ---- what was said twice
def _in_a_row(k, i, script):
    """(first, end, how often the script has it): the word k[i] said again and again. "lives that that nation" is no slip, and
    one "that" more is. The model may write the last of them as it was mumbled ("that the nation"): still one of those."""
    a = b = i
    while a and k[a - 1] == k[i]: a -= 1
    while b < len(k) and k[b] == k[i]: b += 1
    agree = lambda p, q: any(same(u, v) for u in p for v in q)
    before, best, s = k[max(0, a - 2):a], (a, b, 1), 0
    while s < len(script):
        e = s
        while e < len(script) and script[e] == k[i]: e += 1
        if e - s > best[2]:
            near = agree(before, script[max(0, s - 2):s])
            end = b
            if near and b < len(k) - 1 and script[e:e + 1] and not same(k[b], script[e]) and same(k[b + 1], script[e]) and \
                    k[b][0] == k[i][0] and difflib.SequenceMatcher(None, k[b], k[i]).ratio() > 0.5: end = b + 1
            if near or agree(k[b:b + 2], script[e:e + 2]) or not before and b == len(k): best = a, end, e - s
        s = max(e, s + 1)
    return best


def _twice(ws, script=None):
    """[(number of the first try's first word, of the second try's, how many words agree)] in [(t0, t1, word)]"""
    k = [norm(w[2]) for w in ws]; out = []; i = 0

    joined = {way.replace(" ", "") for w in set(script or ()) for way in [w] + spoken(w)}      # "bye-bye", "2020"

    def alike(p, q, n):
        if n == 1:
            if k[p] != k[q] or len(k[p]) < 2 and k[p] != "i": return False
            if not script: return k[p] not in MEANT or k[p] in DOUBTED
            first, end, often = _in_a_row(k, p, script)
            return end - p > often and k[p] * (end - first) not in joined
        return all(same(k[p + j], k[q + j]) for j in range(n)) and any(k[p + j] == k[q + j] for j in range(n))

    while i < len(ws):
        hit = None
        for n in range(min(40, (len(ws) - i) // 2), 0, -1):
            for extra in range(0, 13 if n >= 4 else 4 if n >= 2 else 1):
                j = i + n + extra
                if j + n > len(ws) or not alike(i, j, n): continue
                wait = ws[j][0] - ws[j - 1][1]
                if wait > (20 if n >= 3 else 4): continue
                # the same opening again after other words is a figure of speech, unless he stopped first in mid-sentence
                if extra and (wait < 0.35 or ws[j - 1][2].endswith((".", "?", "!"))): continue
                if script and n > 1 and any(all(same(p, q) for p, q in zip(script[s:s + n * 2 + extra], k[i:j + n])) for s in range(len(script) - n * 2 - extra + 1)): continue
                if script and n >= 2 and "".join(k[i:j + n]) in "".join(script): continue       # "can not" and "cannot"
                hit = (i, j, n); break
            if hit: break
        if hit: out.append(hit); i = hit[1]
        else: i += 1
    return out


def find_repeats(heard, lit, restarts, script, quiet):
    """The list for the person. Whisper often tidies a repeat away, so the literal model's hearing counts most; one that
    only Whisper heard is Whisper stuttering. With no literal hearing the list is a guess and says so by its `sure`."""
    out = []
    W = [(t0, t1, w) for t0, t1, w in heard if norm(w)]; L = [w for w in lit or [] if norm(w[2])]
    by_w, by_l = _twice(W, script), _twice(L, script)
    for i, j, n in (by_l if lit is not None else by_w):
        ws = L if lit is not None else W; t0, t1 = ws[i][0], ws[j][0]
        if any(r[0] - 0.5 < t1 and t0 < r[1] + 0.3 for r in restarts): continue
        both = lit is not None and any(W[p][0] < t1 + 1 and t0 - 1 < W[q][0] for p, q, _ in by_w)
        text = " ".join(w[2] for w in ws[i:j])
        if both:                                                              # Whisper spells better
            p, q, n_ = min(by_w, key=lambda h: abs(W[h[0]][0] - t0)); text = " ".join(w[2] for w in W[p:q])
            # "we can not dedicate, we can not consecrate": a comma ahead of the same opening is a way of speaking too
            both = q - p == n_ or not W[q - 1][2].endswith((",", ";", ":"))
        out.append({"t0": t0, "t1": t1, "text": text, "kind": "restart" if j - i > n or n >= 3 else "repeat",
                    "sure": 0.3 if lit is None else 0.95 if both else 0.7 if j - i == n else 0.5})
        if script and len({norm(w[2]) for w in ws[i:j + n]}) == 1:            # any of them can go, and then the others are right
            a, b, often = _in_a_row([norm(w[2]) for w in ws], i, script)
            out[-1].update(run=[round((w[0] + w[1]) / 2, 3) for w in ws[a:b]], over=b - a - often)
        if n == 1 and not script and norm(ws[i][2]) in DOUBTED: out[-1].update(sure=min(out[-1]["sure"], 0.5), meant=True)
    for r in out:
        # A cut goes from just ahead of the first try to just ahead of the second, so the pause before it stays as it was.
        ok = True
        for key in ("t0", "t1"):
            q = [q for q in (quiet.runs(r[key] - 0.7, r[key] + 0.1) if quiet else []) if q[1] - q[0] >= GAP and r[key] - q[1] < 0.35]
            if q: r[key] = q[-1][1] - min(0.04, (q[-1][1] - q[-1][0]) / 2)
            else: ok = False; r[key] = max(0.0, r[key] - 0.03)
        r["cut_ok"] = bool(ok and r["sure"] >= CUT_SURE)
    for r0, r1, text in restarts:
        said = [w for w in L if r0 - 0.1 <= w[0] < r1 - 0.1]; again = [w for w in L if r1 - 0.1 <= w[0] < r1 + 20]
        n = min(3, len(said)); twice = n and difflib.SequenceMatcher(None, " ".join(w[2] for w in said[:n]), " ".join(w[2] for w in again[:n])).ratio() > 0.6
        out.append({"t0": r0, "t1": r1, "text": text, "kind": "restart", "sure": 0.95 if twice else 0.6, "cut_ok": True})
    out = [dict(r, t0=round(r["t0"], 3), t1=round(r["t1"], 3)) for r in out if r["t1"] - r["t0"] > 0.05]
    return sorted(out, key=lambda r: r["t0"])


# ---- all of it
def align(x, words, extras=(), skip=(), script=None, heard=(), load=None):
    """words: [{"w", "t0", "t1", "seen"}], in order, with rough times. seen: True, or what Whisper wrote there
    instead ("" when that is not one word for one word), or None when it heard nothing there.
    extras: [(t0, t1, word)] that were heard and are in no caption. skip: [(t0, t1, text)] of the take that is cut out.
    Returns {"words": [{"t0", "t1", "sure", "from", "edge_ok", "cut_ok"}] or None, "why", "repeats"}. edge_ok: [start, end]
    was measured beside a silence; cut_ok: both were. A failure keeps today's times."""
    quiet = Quiet(x)
    try: E, vocab, blank = emissions(x, load)
    except Exception as e:
        return {"words": None, "why": (str(e).splitlines() or [type(e).__name__])[0][:160], "repeats": find_repeats(heard, None, skip, script, quiet)}
    lit = literal(E, vocab, blank); repeats = find_repeats(heard, lit, skip, script, quiet)
    slips = [r for r in repeats if not r.get("meant")]                        # what may be meant keeps its words where they are
    try: return {"words": _align(E, vocab, blank, lit, words, extras, skip, slips, quiet), "why": "", "repeats": repeats}
    except Exception as e: return {"words": None, "why": (str(e).splitlines() or [type(e).__name__])[0][:160], "repeats": repeats}


def _align(E, vocab, blank, lit, words, extras, skip, repeats, quiet):
    G = E.copy()
    for s in skip:                              # a try that is cut out is not the script's voice
        i0, i1 = int(max(0, s[0]) / STEP), int(s[1] / STEP)
        G[i0:i1] = -20.0; G[i0:i1, blank] = 0.0
    items = []
    for k, w in enumerate(words):
        ways = _money(words, k) or spoken(w["w"]); mine = len(ways)
        if isinstance(w.get("seen"), str): ways += [v for v in spoken(w["seen"]) if v not in ways]
        near = " ".join(l[2] for l in lit if w["t0"] - 2 <= l[0] <= max(w["t1"], w["t0"]) + 2)
        pick = _best_way(ways, near)
        doubted = not w.get("seen") or w["t1"] - w["t0"] <= 0.075
        if ways: items.append({"say": ways[pick], "t0": w["t0"], "t1": w["t1"], "k": k, "as_heard": pick >= mine, "skip": SKIP_DOUBTED if doubted else SKIP})
    for t0, t1, w in extras:
        for say in spoken(w)[:1]: items.append({"say": say, "t0": t0, "t1": t1, "k": None, "as_heard": False, "skip": SKIP_DOUBTED})
    order = np.maximum.accumulate([w["t0"] for w in words] or [0.0])          # the words keep their order, whatever their times say
    items.sort(key=lambda it: (it["t0"], 0) if it["k"] is None else (order[it["k"]], 1))
    if not items: raise ValueError("there are no words to time")
    for it in items: it["say"] = "".join(c for c in it["say"] if c == " " or c in vocab)
    items = [it for it in items if it["say"].strip()]
    # one word written, two said: the caption belongs to the last one
    found = viterbi(G, vocab, blank, items, quiet, [(int(r["t0"] / STEP), int(r["t1"] / STEP)) for r in repeats], _begun_again(words, lit, repeats))
    hits = []
    for it, f in zip(items, found):
        if f is None: continue
        # how clearly each letter is there, on average: one letter the model spells its own way does not sink the word
        it["sure"] = float(np.mean([np.exp(E[a:b + 1, c].max()) for a, b, c in f]))
        f, it["lost"] = _heard_ends(E, f, quiet)
        it["p0"], it["p1"] = f[0][0] * STEP + MIDDLE, f[-1][1] * STEP + MIDDLE
        if it["sure"] >= SURE: hits.append(it)
    mine = [it for it in hits if it["k"] is not None]
    if len(mine) < 0.5 * sum(it["k"] is not None for it in items): raise ValueError("too few of the words could be found in the sound")
    _edges(hits, quiet)
    res = [None] * len(words)
    for it in mine:
        heard_other = it["as_heard"]; ok = not heard_other and it["sure"] >= CUT_SURE
        res[it["k"]] = {"t0": it["t0"], "t1": it["t1"], "sure": min(it["sure"], 0.4) if heard_other else it["sure"],
                        "from": "heard" if heard_other else "aligned", "edge_ok": [ok and it["m0"] and not it["lost"][0], ok and it["m1"] and not it["lost"][1]]}
    # Speech in no caption between two words (an aside): neither may be cut on that side unheard. What is listed or cut already is known.
    known = [q for q in [(s[0], s[1]) for s in skip] + [(r["t0"], r["t1"]) for r in repeats] if not any(q[0] < (it["t0"] + it["t1"]) / 2 < q[1] for it in mine)]
    aside = [l for l in lit if not any(a <= (l[0] + l[1]) / 2 <= b for a, b in known)]
    for a, b in zip(mine, mine[1:]):
        if any(a["p1"] + 0.03 < l[0] and l[1] < b["p0"] - 0.03 for l in aside):
            res[a["k"]]["edge_ok"][1] = res[b["k"]]["edge_ok"][0] = False
    a, b = mine[0], mine[-1]                                                    # and just outside the first and the last word
    if any(a["p0"] - 2 < l[1] < a["p0"] - 0.03 for l in aside): res[a["k"]]["edge_ok"][0] = False
    if any(b["p1"] + 0.03 < l[0] < b["p1"] + 2 for l in aside): res[b["k"]]["edge_ok"][1] = False
    weak = {it["k"]: it["sure"] for it in items if "sure" in it and it["k"] is not None}
    _place_rest(words, res, weak)
    return [dict(r, t0=round(r["t0"], 3), t1=round(r["t1"], 3), sure=round(r["sure"], 2), cut_ok=all(r["edge_ok"])) for r in res]


def _begun_again(words, lit, repeats):
    """The repeats whose caption may belong to the second try: what is written there is heard again after it. A sentence said twice
        on purpose with other words between keeps those words, and its caption, where they are."""
    out = []
    for r in repeats:
        after = [norm(l[2]) for l in lit if r["t1"] - 0.1 <= l[0] < 2.5 * r["t1"] - 1.5 * r["t0"] + 2]; said = "".join(after)
        there = [{norm(v) for v in [w["w"]] + spoken(w["w"])} - {""} for w in words if r["t0"] - 0.1 <= w["t0"] < r["t1"] - 0.1 and norm(w["w"])]
        heard = [any(v in said if len(v) > 3 else v in after for v in ways) for ways in there]        # "10%" is heard as "ten percent"
        heard = [h or any(same(v, q) for v in ways for q in after) for h, ways in zip(heard, there)]
        if not heard or heard[-1] and all(a or b for a, b in zip(heard, heard[1:])): out.append((r["t0"], r["t1"]))
    return out


def _heard_ends(E, f, quiet):
    """(the letters of a word without the end letters that were not said, [start, end]: was one left out). Waiting inside
        a word costs nothing, so the D of an "an'" is put anywhere in the pause that follows, or taken from a word beyond it."""
    clear = [np.exp(E[a:b + 1, c].max()) >= UNHEARD for a, b, c in f]
    if not any(clear): return f, [False, False]
    far = [(b[0] - a[1]) * STEP > ASTRAY for a, b in zip(f, f[1:])]
    first, last = clear.index(True), len(f) - 1 - clear[::-1].index(True)
    i = max([k + 1 for k in range(first) if far[k]], default=0); j = min([k + 1 for k in range(last, len(f) - 1) if far[k]], default=len(f))
    for k in range(i + 1, j):                   # nobody is silent inside a word: what lies across a pause is another word's
        if far[k - 1] and any(b - a > ASTRAY for a, b in quiet.runs(f[k - 1][1] * STEP + MIDDLE, f[k][0] * STEP + MIDDLE)):
            if k - i < j - k: i = k
            elif k - i > j - k: j = k; break
    return f[i:j], [i > 0, j < len(f)]


def _money(words, k):
    """"$5 million" is five million dollars: the coin is said after the size, by that word. None for any other word."""
    size = lambda q: 0 <= q < len(words) and norm(words[q]["w"]) in ("thousand", "million", "billion", "trillion")
    coin = lambda q: 0 <= q < len(words) and re.match(r"\W*?([$\u00a3\u20ac])\d", words[q]["w"])
    if coin(k) and size(k + 1): return spoken(re.sub(r"[$\u00a3\u20ac]", "", words[k]["w"]))
    if size(k) and coin(k - 1): return [norm(words[k]["w"]) + " " + COINS[coin(k - 1)[1]][0] + "s", norm(words[k]["w"])]


def _edges(hits, quiet):
    """t0, t1 of each word, and whether each was measured (m0, m1)"""
    n = len(hits)
    for it in hits: it["m0"] = it["m1"] = False
    seams = [quiet.between(a["p1"], b["p0"]) for a, b in zip(hits, hits[1:])]
    for a, b, s in zip(hits, hits[1:], seams):
        if s[0] is not None: a["t1"] = s[0]; a["m1"] = True
        if s[1] is not None: b["t0"] = s[1]; b["m0"] = True
    q = quiet.runs(max(0.0, hits[0]["p0"] - 2), hits[0]["p0"] + 0.1)
    q = [r for r in q if r[1] - r[0] >= GAP and hits[0]["p0"] - r[1] < 0.35]
    if q: hits[0]["t0"] = q[-1][1]; hits[0]["m0"] = True
    q = quiet.runs(hits[-1]["p1"], hits[-1]["p1"] + 2)
    if q and q[-1][1] - q[0][0] >= GAP:
        k = 0
        while k + 1 < len(q) and q[k][1] - q[k][0] <= 0.12 and q[k + 1][0] - q[k][1] <= BURST: k += 1
        hits[-1]["t1"] = q[k][0]; hits[-1]["m1"] = True
    # how far this voice's letters sit from the edges that could be measured: used where they could not
    early = [it["p0"] - it["t0"] for it in hits if it["m0"]]; late = [it["t1"] - it["p1"] for it in hits if it["m1"]]
    d0 = min(0.08, max(0.0, float(np.median(early)))) if len(early) >= 5 else 0.03
    d1 = min(0.10, max(0.0, float(np.median(late)))) if len(late) >= 5 else 0.04
    for a, b, s in zip(hits, hits[1:], seams):
        if s == (None, None) and b["p0"] - a["p1"] > 1.0: a["t1"] = a["p1"] + d1; b["t0"] = b["p0"] - d0      # they do not touch
        elif s == (None, None): a["t1"] = b["t0"] = min(max((a["p1"] + d1 + b["p0"] - d0) / 2, a["p1"]), b["p0"])
        elif s[0] is None: a["t1"] = min(a["p1"] + d1, b["t0"])
        elif s[1] is None: b["t0"] = max(b["p0"] - d0, a["t1"])
    if not hits[0]["m0"]: hits[0]["t0"] = max(0.0, hits[0]["p0"] - d0)
    if not hits[-1]["m1"]: hits[-1]["t1"] = min(quiet.length, hits[-1]["p1"] + d1)
    for it in hits: it["t1"] = max(it["t1"], it["t0"] + 0.02)


def _place_rest(words, res, weak):
    """A word the sound does not support stays roughly where it was, between its neighbours, and is marked as such."""
    k = 0
    while k < len(words):
        if res[k]: k += 1; continue
        e = k
        while e < len(words) and not res[e]: e += 1
        a = res[k - 1]["t1"] if k else 0.0; b = res[e]["t0"] if e < len(words) else max(a, words[e - 1]["t1"])
        for q in range(k, e):
            t0 = min(max(words[q]["t0"], a), max(a, b)); t1 = min(max(words[q]["t1"], t0), max(b, t0))
            silent = not spoken(words[q]["w"])
            res[q] = {"t0": t0, "t1": max(t1, t0 + 0.05), "sure": 0.0 if silent else weak.get(q, 0.0),
                      "from": "script" if words[q].get("seen") is None else "heard", "edge_ok": [False, False]}
        # what lies beside a word that was not found is not known, so its neighbours' edges are not either
        if any(spoken(words[q]["w"]) for q in range(k, e)):
            if k: res[k - 1]["edge_ok"][1] = False
            if e < len(words): res[e]["edge_ok"][0] = False
        k = e
    for p, q in zip(res, res[1:]): q["t0"] = max(q["t0"], p["t0"]); q["t1"] = max(q["t1"], q["t0"] + 0.02)
