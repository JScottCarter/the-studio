"""How far the Studio's word times are from marks made by hand. SPDX-License-Identifier: GPL-3.0-or-later

    python score_words.py <marks.csv or labels.txt> <words.json> [<another words.json> ...]

The marks are either a CSV with the columns word,start,end (seconds of the take, a heading is fine), or a label file with
start <tab> end <tab> word, as sound editors save it. Not every word of the take has to be marked. Put a ? after a word
whose edges people disagree on: it is counted apart, not left out.

An edge lies beside a silence when the marked words are 50 ms or more apart, else the two words touch. At the end of a
marked stretch nobody knows, so there a fourth and fifth column can say it: s (silence) or t (touching).

Give today's and the new words.json to compare them. Prints; writes nothing. Exit code 2 when it could not compare.
Standard library only.
"""
import csv
import json
import re
import sys

APART, NEAR, FINE = 0.05, 1.5, 0.030


def key(word):
    return re.sub(r"[^\w]", "", word.lower())


def marks(path):
    """[{"w", "t0", "t1", "sides": [kind, kind], "disputed"}] in order of time. A kind is "silence", "touching" or None."""
    with open(path, encoding="utf-8-sig", newline="") as f: text = f.read()
    tab = "\t" in text; out = []
    for n, row in enumerate(csv.reader(text.splitlines(), delimiter="\t" if tab else ",", quoting=csv.QUOTE_NONE if tab else csv.QUOTE_MINIMAL), 1):
        row = [c.strip() for c in row]
        if not any(row) or row[0].startswith(("#", "\\")): continue
        if tab and len(row) >= 3 and re.fullmatch(r"[\d.,]+", row[0]): row = [row[2], row[0], row[1]] + row[3:]
        try: w, t0, t1 = row[0], float(row[1].replace(",", ".")), float(row[2].replace(",", "."))
        except (ValueError, IndexError):
            if not out: continue                                    # the heading
            raise ValueError("line %d of the marks is not a word with a start and an end" % n) from None
        if not t1 > t0: raise ValueError("line %d of the marks ends before it starts" % n)
        kinds = [{"s": "silence", "t": "touching"}.get(c[:1].lower()) for c in (row[3:5] + ["", ""])[:2]]
        out.append({"w": w.rstrip("?") if w.endswith("?") else w, "t0": t0, "t1": t1, "sides": kinds, "disputed": w.endswith("?")})
    out.sort(key=lambda m: m["t0"])
    for a, b in zip(out, out[1:]):
        gap = b["t0"] - a["t1"]
        if gap < 1.0:                                               # further apart there may be words that were not marked
            kind = "silence" if gap >= APART else "touching"
            a["sides"][1] = a["sides"][1] or kind; b["sides"][0] = b["sides"][0] or kind
    return out


def pair(hand, words):
    """[(mark, word or None)]: the same word nearest in time, each word once"""
    used, out = set(), []
    for m in hand:
        near = [(abs(w["t0"] - m["t0"]), i) for i, w in enumerate(words) if i not in used and key(w["w"]) == key(m["w"]) and abs(w["t0"] - m["t0"]) <= NEAR]
        if near: used.add(min(near)[1])
        out.append((m, words[min(near)[1]] if near else None))
    return out


def share(values, q):
    """the value that a share q of them stays within"""
    v = sorted(values); p = (len(v) - 1) * q; i = int(p)
    return v[i] + (v[min(i + 1, len(v) - 1)] - v[i]) * (p - i)


def summary(errors):
    if not errors: return None
    e = [abs(x) for x in errors]
    return {"edges": len(e), "median": share(e, .5), "p95": share(e, .95), "mean": sum(e) / len(e),
            "within": sum(x <= FINE + 1e-9 for x in e) / len(e), "late": share(errors, .5)}


def score(hand, data):
    words = data["words"]; pairs = pair(hand, words); hits = [(m, w) for m, w in pairs if w]
    groups = {k: [] for k in ("all edges", "beside a silence", "touching words", "starts", "ends", "called safe to cut", "disputed marks")}
    for m, w in hits:
        for n, t in enumerate(("t0", "t1")):
            e = w[t] - m[t]
            if m["disputed"]: groups["disputed marks"].append(e); continue
            groups["all edges"].append(e); groups[("starts", "ends")[n]].append(e)
            if m["sides"][n]: groups["beside a silence" if m["sides"][n] == "silence" else "touching words"].append(e)
            if (w.get("edge_ok") or [w.get("cut_ok")] * 2)[n]: groups["called safe to cut"].append(e)
    measured = any("sure" in w for w in words)
    unsure = [w for _, w in hits if w.get("from") != "aligned" or w.get("sure", 0) < .6]
    return {"marked": len(hand), "found": len(hits), "missing": [m["w"] for m, w in pairs if not w], "measured": measured,
            "uncertain": len(unsure) / len(hits) if hits and measured else None,
            "groups": {k: summary(v) for k, v in groups.items()}}


def report(name, s):
    ms = lambda v: "%5.0f ms" % (v * 1000)
    out = [name, "  %d words marked, %d found in the Studio's words" % (s["marked"], s["found"])]
    if s["missing"]: out.append("  not found: " + " ".join(s["missing"][:20]) + (" ..." if len(s["missing"]) > 20 else ""))
    out.append("  uncertain words: " + ("%.1f%%" % (100 * s["uncertain"]) if s["uncertain"] is not None else "these words were not measured"))
    out.append("  %-20s %6s %9s %9s %9s %14s %9s" % ("", "edges", "median", "95% under", "average", "within 30 ms", "leaning"))
    for k, g in s["groups"].items():
        if g: out.append("  %-20s %6d %9s %9s %9s %13.1f%% %+6.0f ms" % (k, g["edges"], ms(g["median"]), ms(g["p95"]), ms(g["mean"]), 100 * g["within"], g["late"] * 1000))
        else: out.append("  %-20s %6d" % (k, 0))
    return "\n".join(out)


def main(argv):
    if len(argv) < 2: print(__doc__); return 2
    try:
        hand = marks(argv[0])
        if not hand: raise ValueError("there are no marks in " + argv[0])
        for path in argv[1:]:
            with open(path, encoding="utf-8-sig") as f: s = score(hand, json.load(f))
            print(report(path, s).encode(sys.stdout.encoding or "utf-8", "replace").decode(sys.stdout.encoding or "utf-8") + "\n")
            if not s["found"]: raise ValueError("none of the marked words is in " + path)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print("COULD NOT COMPARE: %s" % e); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
