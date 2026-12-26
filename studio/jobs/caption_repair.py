"""Remove collapsed ASR echoes from a new edit's generated captions.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import json
from pathlib import Path
import re


def _found(word):
    """The sound itself holds this word (words.json version 2)."""
    return word.get("from") == "aligned"


def echoes(words):
    """Only adjacent matching phrases whose second copy has no speaking time and was not found in the sound."""
    keys = [re.sub(r"\W", "", w["w"].casefold()) for w in words]
    i = 4
    while i + 3 < len(words):
        t = words[i]["t0"]
        # An aligned word ends where its sound ends, so an echo can start a little after it.
        late = t > words[i-1]["t1"] and not (_found(words[i-1]) and words[i].get("from") == "heard")
        if late or _found(words[i]) or words[i]["t1"] - t > .075:
            i += 1
            continue
        j = i
        while j < len(words) and words[j]["t0"] == t and words[j]["t1"] <= t + .075:
            j += 1
        # The last word can have a real end time in both copies.
        end = j + int(j < len(words) and words[j]["t0"] == t)
        for stop in (end, j):
            n = stop - i
            if (4 <= n <= i and not any(map(_found, words[i:stop])) and t - words[i-n]["t0"] >= 1
                    and keys[i-n:i] == keys[i:stop] and all(keys[i:stop])):
                yield i, stop
                i = stop
                break
        else:
            i = max(i + 1, j)


def stamp(seconds):
    minutes, ms = divmod(round(seconds * 1000), 60000)
    return f"{minutes // 60:02}:{minutes % 60:02}:{ms // 1000:02},{ms % 1000:03}"


def regroup(group, offset, limit):
    """Split the damaged cues at a speech pause, leaving other cues verbatim."""
    if not group:
        return []
    tokens = [w["w"] for w in group]
    text = " ".join(tokens)
    gaps = [(b["t0"] - a["t1"], k) for k, (a, b) in enumerate(zip(group, group[1:]), 1)
            if 2 <= k <= len(group)-2]
    gap, cut = max(gaps, default=(0, len(group)//2))
    if len(group) > 1 and (len(text) > 76 or gap >= .65):
        return (regroup(group[:cut], offset, group[cut]["t0"] - .04)
                + regroup(group[cut:], offset, limit))
    if len(text) > 40 and len(tokens) > 1:
        lines = [(" ".join(tokens[:k]), " ".join(tokens[k:])) for k in range(1, len(tokens))]
        text = "\n".join(min(lines, key=lambda pair: max(map(len, pair))))
    start = group[0]["t0"]
    end = min(limit, max(group[-1]["t1"] + .25, start + max(.8, len(group)/5)))
    if end <= start:
        raise ValueError("No display time for the repaired caption")
    return [f"{stamp(start-offset)} --> {stamp(end-offset)}\n{text}"]


def repair(edit, base, plan):
    root = Path(edit)
    transcript = root / (base + "_transcript.txt")
    srt = root / (base + ".srt")
    times = root / "_build" / base / "words.json"
    if not transcript.is_file() or not srt.is_file() or not times.is_file():
        return 0
    if any(p.resolve() != p.absolute() for p in (transcript, srt, times)):
        return 0
    data = json.loads(times.read_text(encoding="utf-8-sig"))
    words = data["words"]
    spans = list(echoes(words))
    if not spans:
        return 0
    blocks = re.split(r"\n\s*\n", srt.read_text(encoding="utf-8-sig").strip())
    cues, tokens = [], []
    for block in blocks:
        lines = block.splitlines()
        start = len(tokens)
        tokens.extend(" ".join(lines[2:]).split())
        cues.append((start, len(tokens), "\n".join(lines[1:])))
    # Never replace a script or a manually corrected transcript.
    if tokens != [w["w"] for w in words] or tokens != transcript.read_text(encoding="utf-8-sig").split():
        return 0
    removed = set()
    affected = set()
    for i, j in spans:
        removed.update(range(i, j))
        for k, (a, b, _) in enumerate(cues):
            if a < j and b > i-1:
                affected.add(k)
        for first, copy in zip(words[i-(j-i):i], words[i:j]):
            if copy["w"].istitle() and first["w"].islower():
                first["w"] = copy["w"]
            if copy["w"].endswith((".", "?", "!")) and first["w"][-1].isalnum():
                first["w"] += copy["w"][-1]
        if not _found(words[i-1]):
            words[i-1]["t1"] = max(words[i-1]["t1"], words[j-1]["t1"])
    offset = plan.get("srt_start", data["start"])
    result = []
    k = 0
    while k < len(cues):
        a, b, content = cues[k]
        if k not in affected:
            result.append(content)
        else:
            while k+1 in affected:
                k += 1
                b = cues[k][1]
            limit = words[b]["t0"] - .04 if b < len(words) else data["end"]
            result.extend(regroup([words[n] for n in range(a, b) if n not in removed], offset, limit))
        k += 1
    data["words"] = [w for n, w in enumerate(words) if n not in removed]
    srt.write_text("\n\n".join(f"{n}\n{c}" for n, c in enumerate(result, 1)) + "\n", encoding="utf8")
    transcript.write_text(" ".join(w["w"] for w in data["words"]) + "\n", encoding="utf8")
    times.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    return len(removed)
