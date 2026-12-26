# SPDX-License-Identifier: GPL-3.0-or-later
"""Which stretches of a spoken recording stay: its ends, its pauses, and what may be a slip of the tongue. edit_podcast.py
uses the functions; on its own it tightens one recording:

    <tts>\\.venv\\Scripts\\python.exe pause_trim.py in.wav out.wav [--script script.txt] [--report out_pauses.txt]
        [--sentence 0.65] [--comma 0.40] [--hesitation 0.20] [--lead 0.30] [--tail 0.60] [--keep-ends] [--dry]

The words and their times come from take_srt.py. A pause is what is silent between two words, so no word is ever cut.
  after . ? !     kept at --sentence seconds        after , ; :    kept at --comma seconds
  inside a phrase kept at --hesitation seconds      before the first word --lead, after the last --tail
A pause is only ever shortened, and one within 0.1 s of its target is left alone. The cut comes out of the middle of
the silence, so the room on both sides stays. Slips are listed, never cut here: a line begun again, a word said twice,
and, with a script, words that differ from it. --dry writes nothing and prints the cuts as "start end" seconds.
"""
import difflib, re

SLACK = 0.10                    # a pause this close to its target is left alone
EDGE = 0.06                     # seconds of every silence that stay on each side, whatever is asked for
ISLAND = 0.25                   # this much sound inside a pause may be a word nobody recognised: the pause ends there
STRANGE = 0.5                   # a script that shares less with the take than this (of the shorter of the two) is not its script
LONG = 12                       # more words than this that differ in a row are another passage, not a slip


def kind_after(word):
    end = word.rstrip("\"')]\u201d\u2019")[-1:]
    return "sentence" if end in ".?!\u2026" and end else "comma" if end in ",;:\u2013\u2014" and end else "hesitation"


def find_pauses(words, quiet, start, end):
    """[(t0, t1, kind, [silences])] between the words that lie in start to end. quiet: align_words.Quiet"""
    ws = [w for w in words if start <= (w["t0"] + w["t1"]) / 2 <= end]; out = []
    for a, b in zip(ws, ws[1:]):
        if b["t0"] - a["t1"] < 0.15: continue
        runs = [r for r in ([max(r[0], a["t1"]), min(r[1], b["t0"])] for r in quiet.runs(a["t1"], b["t0"])) if r[1] - r[0] > 2 * EDGE]
        group = []
        for r in runs:
            if group and r[0] - group[-1][1] >= ISLAND: out.append((group[0][0], group[-1][1], kind_after(a["w"]), group)); group = []
            group.append(r)
        if group: out.append((group[0][0], group[-1][1], kind_after(a["w"]), group))
    return out


def shorten(pauses, keep):
    """[(start, end, kind, was, now)]: what to take out. keep: {"sentence", "comma", "hesitation"} seconds"""
    cuts = []
    for t0, t1, kind, runs in pauses:
        spare = t1 - t0 - keep[kind]
        if spare <= SLACK: continue
        got = []
        for r0, r1 in sorted(runs, key=lambda r: r[0] - r[1]):           # a breath stays: the longest silence gives first
            take = min(spare, r1 - r0 - 2 * EDGE)
            if take <= 0.02: continue
            middle = (r0 + r1) / 2; got.append((middle - take / 2, middle + take / 2)); spare -= take
        left = t1 - t0 - sum(c1 - c0 for c0, c1 in got)
        cuts += [(c0, c1, kind, t1 - t0, left) for c0, c1 in sorted(got)]
    return cuts


def kept(start, end, cuts):
    """[[t0, t1]] of start to end without the cuts, which may overlap"""
    out, at = [], start
    for c in sorted([max(start, c[0]), min(end, c[1])] for c in cuts):
        if c[1] <= c[0]: continue
        if c[0] - at > 0.01: out.append([at, c[0]])
        at = max(at, c[1])
    if end - at > 0.01: out.append([at, end])
    return out


# ---- the script
def read_script(path):
    """(the spoken words, [(title, number of the word it stands before)]). A line that starts with # is a heading.
    Delivery notes {..}, [..] and // are not spoken."""
    words, heads = [], []
    text = open(path, encoding="utf-8-sig", errors="replace").read()
    for line in re.sub(r"\{[^}]*\}|\[[^\]]*\]|//", " ", text).splitlines():          # a note may run over several lines
        m = re.match(r"\s*#+\s*(.+?)\s*#*\s*$", line)
        if m: heads.append((m.group(1), len(words))); continue
        words += [w for w in line.split() if re.search(r"\w", w)]
    return words, heads


def _said(words):
    """every word as it is spoken, in small letters: [(sound, number of the word)]"""
    from align_words import spoken
    return [(s, k) for k, w in enumerate(words) for s in (spoken(w) or [""])[0].lower().split()]


def compare(words, script):
    """(how much of the take the script agrees with, matching pairs {word number: script number}, differences)
    differences: [(op, first word, last word + 1, first script word, last + 1)] in whole words"""
    W, S = _said([w["w"] for w in words]), _said(script)
    sm = difflib.SequenceMatcher(None, [s for s, _ in S], [s for s, _ in W], autojunk=False)
    pairs, other = {}, []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)): pairs.setdefault(W[j][1], S[i][1])
        else:
            w0 = W[j1][1] if j1 < len(W) else len(words); w1 = W[j2 - 1][1] + 1 if j2 > j1 else w0
            s0 = S[i1][1] if i1 < len(S) else len(script); s1 = S[i2 - 1][1] + 1 if i2 > i1 else s0
            other.append((op, w0, w1, s0, s1))
    return sum(b.size for b in sm.get_matching_blocks()) / max(1, min(len(W), len(S))), pairs, other


def spell(words, script, pairs):
    """The script knows how a name is written and where a sentence ends; the recogniser only guesses."""
    from align_words import norm
    return [dict(w, w=script[pairs[k]]) if k in pairs and norm(script[pairs[k]]) == norm(w["w"]) else dict(w) for k, w in enumerate(words)]


letters = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())


def find_slips(repeats, words, script=None, differences=()):
    """[{"start", "end", "text", "kind", "sure"}] in take seconds, for the person to look at. end is None where nothing can
    be left out."""
    out = [{"start": r["t0"], "end": r["t1"], "text": r["text"], "kind": r["kind"], "sure": r.get("sure", 0) >= 0.9} for r in repeats]
    for op, w0, w1, s0, s1 in differences:
        meant, said = " ".join(script[s0:s1]), " ".join(w["w"] for w in words[w0:w1])
        at = words[min(w0, len(words) - 1)]["t0"]; until = words[w1 - 1]["t1"] if w1 > w0 else at
        if (w0 == 0 or w1 >= len(words)) and not said: continue          # a title or a sign-off that was not read
        if w1 - w0 > LONG or s1 - s0 > LONG and w0 in (0, len(words)): continue
        if any(r["t0"] - 0.3 < max(until, at + 0.01) and at < r["t1"] + 0.3 for r in repeats): continue
        if letters(meant) == letters(said): continue                     # "battle field", "battlefield"
        end = words[w1]["t0"] - min(0.04, max(0.0, words[w1]["t0"] - until) / 2) if op == "insert" and w0 < w1 < len(words) else at
        out.append({"start": at, "end": end if end - at > 0.08 else None,
                    "text": ("heard \u201c%s\u201d, which is not in the script" % said if not meant else "the script says \u201c%s\u201d here, and it was not heard" % meant if not said else
                             "heard \u201c%s\u201d where the script says \u201c%s\u201d" % (said, meant)), "kind": "script", "sure": False})
    return sorted(out, key=lambda s: s["start"])


def main():
    import argparse, json, os, subprocess, sys, tempfile
    here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
    import numpy as np
    from scipy.signal import resample_poly
    import voice_chain as vc
    from align_words import Quiet
    from podcast_sound import join
    ap = argparse.ArgumentParser()
    ap.add_argument("inp"); ap.add_argument("out", nargs="?")
    ap.add_argument("--script"); ap.add_argument("--report")
    ap.add_argument("--sentence", type=float, default=0.65); ap.add_argument("--comma", type=float, default=0.40)
    ap.add_argument("--hesitation", type=float, default=0.20)
    ap.add_argument("--lead", type=float, default=0.30); ap.add_argument("--tail", type=float, default=0.60)
    ap.add_argument("--keep-ends", action="store_true", help="leave the silence before the first and after the last word")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--cuts-out", help="write the cuts as JSON [[start, end], ...]")
    a = ap.parse_args()
    x, sr = vc.read_wav(a.inp); long = len(x) / sr
    g = int(np.gcd(sr, 16000)); x16 = resample_poly(x, 16000 // g, sr // g).astype(np.float32)
    with tempfile.TemporaryDirectory() as d:
        w16, js = os.path.join(d, "voice.wav"), os.path.join(d, "words.json"); vc.write_wav(w16, x16, 16000)
        r = subprocess.run([sys.executable, os.path.join(here, "take_srt.py"), "--wav", w16, "--script", os.path.join(d, "said.txt"), "--out", os.path.join(d, "said.srt"),
                            "--words-out", js, "--from-speech"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode or not os.path.isfile(js): sys.exit("pause_trim: no words were found. " + " ".join((r.stderr or r.stdout).split()[-30:]))
        heard = json.load(open(js, encoding="utf-8"))
    words, script, other = heard["words"], None, ()
    if a.script and os.path.isfile(a.script):
        script, _ = read_script(a.script); share, pairs, other = compare(words, script)
        if share < STRANGE: other = ()
        else: words = spell(words, script, pairs)
    t0, t1 = (0.0, long) if a.keep_ends else (max(0.0, words[0]["t0"] - a.lead), min(long, words[-1]["t1"] + a.tail))
    cuts = shorten(find_pauses(words, Quiet(x16), t0, t1), dict(sentence=a.sentence, comma=a.comma, hesitation=a.hesitation))
    slips = find_slips(heard["repeats"], words, script, other); keep = kept(t0, t1, cuts)
    gone = [c for c in [(0.0, t0)] + [c[:2] for c in cuts] + [(t1, long)] if c[1] - c[0] > 0.001]
    new = lambda t: sum(max(0.0, min(k1, t) - k0) for k0, k1 in keep)
    lines = ["PAUSES  %s: %d shortened, %.1f s removed" % (os.path.basename(a.inp), len(cuts), sum(c1 - c0 for c0, c1 in gone))]
    lines += ["  %d:%04.1f  %-10s %.2f -> %.2f s" % (new(c[0]) // 60, new(c[0]) % 60, c[2], c[3], c[4]) for c in cuts]
    lines += ["CHECK BY EAR  %d possible slips (not cut):" % len(slips)] if slips else ["No repeated words found."]
    lines += ["  %d:%04.1f  %s: %s" % (new(s["start"]) // 60, new(s["start"]) % 60, s["kind"], s["text"]) for s in slips]
    if a.dry: print("\n".join("%.3f %.3f" % c for c in gone)); return
    if a.cuts_out: json.dump(gone, open(a.cuts_out, "w"))
    if a.report: open(a.report, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    if a.out: vc.write_wav(a.out, join(x.astype(np.float32), sr, keep), sr)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
