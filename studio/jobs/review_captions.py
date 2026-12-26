"""Conservative two-cue caption options on the take's word clock. SPDX-License-Identifier: GPL-3.0-or-later"""
from dataclasses import dataclass
import math
import re


@dataclass
class Pair:
    current: list
    proposed: list
    commands: list


def _wrap(tokens):
    text = " ".join(tokens)
    if len(text) <= 46:
        return [text]
    pairs = [(" ".join(tokens[:i]), " ".join(tokens[i:])) for i in range(1, len(tokens))]
    return list(min((p for p in pairs if max(map(len, p)) <= 46),
                    key=lambda p: abs(len(p[0])-len(p[1])) - 16 * p[0].endswith((",", ".", "?", "!")),
                    default=()))


def _key(word):
    return re.sub(r"[^\w]", "", word.casefold())


def regroup(cues, start, segments, words):
    """Move a trailing phrase into its continuation. Never move words across a cut or invent timestamps."""
    pair = next((cues[i:i+2] for i in range(len(cues)-1) if cues[i][0] == start), None)
    if not pair:
        return
    (s, e, first), (ns, ne, second) = pair
    left, right = " ".join(first).split(), " ".join(second).split()
    if (len(left) < 4 or not right or not 0 <= ns - e <= .35 or left[-1].endswith((".", "!", "?", ":"))
            or right[0][0].isupper() or not all(w.isprintable() for w in left + right)):
        return
    segment = next((seg for seg in segments if seg[0] == "take" and seg[5] <= s
                    and ne <= seg[5] + seg[2] - seg[1] + .001), None)
    if not segment:
        return
    offset = segment[1] - segment[5]
    # An unambiguous run of transcript words on both sides of the join is required.
    tokens = [_key(t) for t in left + right[:3]]
    if not all(tokens):
        return
    matches = [i for i, w in enumerate(words) if abs(w["t0"] - offset - s) <= .25
               and [_key(v["w"]) for v in words[i:i+len(tokens)]] == tokens]
    if len(matches) != 1:
        return
    start_idx = matches[0]
    timed = words[start_idx:start_idx + len(tokens)]
    if (abs(timed[len(left)]["t0"] - offset - ns) > .25
            or any(not math.isfinite(w["t0"]) or not w["t1"] > w["t0"] for w in timed)
            or any(w.get("from") == "script" or w.get("sure", 1) < .5 for w in timed)
            or any(a["t0"] >= b["t0"] for a, b in zip(timed, timed[1:]))):
        return
    # edit_take accepts a maximum of three unchanged words from the adjacent cue.
    for n in (3, 2, 1):
        k = len(left)-n
        if k < 2 or not (_key(left[k]) in {"how", "when", "where", "what", "why", "the", "a", "an",
                                             "to", "and", "but", "our", "your", "this", "that", "we", "it"}
                         or left[k-1].endswith((",", ".", "!", "?"))):
            continue
        a, b = _wrap(left[:k]), _wrap(left[k:] + right)
        at = timed[k]["t0"]
        boundary = round(at - offset, 3)
        if (not a or not b or boundary - s < 1.04 or ne - boundary > 6
                or ne - boundary < 1 or boundary >= e or timed[k-1]["t1"] > at + .05
                or max(len(" ".join(a))/(boundary - .04 - s), len(" ".join(b))/(ne - boundary)) > 21):
            continue
        end = round(boundary - .04, 3)
        # Targets are on the original take clock. Both commands use the original cue identities.
        return Pair(pair, [(s, end, a), (boundary, ne, b)], [
            dict(t=round(s + offset + .05, 4), lines=a, t0=s+offset, t1=end+offset),
            dict(t=round(ns + offset + .05, 4), lines=b, t0=boundary+offset, t1=ne+offset)])
