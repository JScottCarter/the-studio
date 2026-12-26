"""Which script lines belong to the second camera, and when they were read. SPDX-License-Identifier: GPL-3.0-or-later

{camera 2} gives the words after it to the second camera, to the end of that line of the script or to {camera 1}, as the
old Teleprompter read it ({cam 2} and {camera two} too). The Studio itself only writes {camera 2}, at the start of a line.
Private [notes] are not on the strip, so they are left out before anything is counted, as in rooms/prompter.py.
"""
import math
import re
from typing import NamedTuple

from studio.rooms.prompt_settings import LIMITS
from studio.rooms.prompter import LINE_CHARS, phrases, sentence_end

MARK = "{camera 2}"
CHOSEN = "your choices"                      # `spans_from` once the person picked cameras after the take
LOST = "the time, the script's marks could not be placed"
SHORT = .2                                   # seconds: the strip only passed over this line
MIN_SPAN = 1.                                # seconds: the editor makes no shorter shot of it (plan_edit.py)
_CAMERA = re.compile(r"\{\s*cam(?:era)?\s*(1|2|one|two)\s*\}", re.I)
_NOTE = re.compile(r"\[.*?\]")
_TOKEN = re.compile(r"\{[^}]*\}|//|[^\s{]+|\S+")          # as phrases() cuts a line


class Line(NamedTuple):
    number: int                              # the line of the script file it stands on, from 0
    text: str                                # as the strip shows it, without the mark
    camera: int
    words: int


class _Sentence(NamedTuple):
    start: int                               # where it stands in its script line
    end: int
    shown: str                               # without private notes
    spoken: bool
    camera: int


def _is_word(token):
    return not token.startswith("{") and token != "//" and bool(re.search(r"\w", token))


def _without_notes(line):
    """The text the strip gets, and where each of its characters stands in the line."""
    keep, at = [], 0
    for note in _NOTE.finditer(line):
        keep.extend(range(at, note.start()))
        at = note.end()
    keep.extend(range(at, len(line)))
    return "".join(line[i] for i in keep), keep


def _camera(token):
    """1 or 2 for a camera mark, None for anything else."""
    found = _CAMERA.fullmatch(token)
    return found and (2 if found[1].lower() in ("2", "two") else 1)


def _sentences(line):
    """The line in pieces of one spoken sentence each. Together they are the whole line, character for character.

    A sentence that changes cameras halfway is two pieces, so each piece has one camera."""
    shown, keep = _without_notes(line)
    tokens = list(_TOKEN.finditer(shown))
    last_word = max((i for i, t in enumerate(tokens) if _is_word(t.group())), default=-1)
    starts, cameras, spoken, ended, now = [0], [1], False, False, 1
    for i, token in enumerate(tokens):
        word = token.group()
        mark_ = _camera(word)
        # A pause stays with the words before it, a cue goes with the words after it.
        if i <= last_word and (ended and word != "//" or spoken and mark_ and mark_ != now):
            starts.append(token.start())
            cameras.append(now)
            spoken = ended = False
        now = mark_ or now
        if not spoken:
            spoken, cameras[-1] = _is_word(word), now
        ended = ended or spoken and not word.startswith("{") and word[-1:] != ":" and sentence_end(word)
    out = []
    for a, b, camera in zip(starts, starts[1:] + [len(shown)], cameras):
        text = shown[a:b]
        out.append(_Sentence(keep[a] if a else 0, keep[b] if b < len(shown) else len(line), text,
                             any(_is_word(t) for t in _TOKEN.findall(text)), camera))
    return out


def _script_lines(script):
    """[(the line, its line end)], split where the strip splits."""
    out = []
    for whole in script.splitlines(keepends=True):
        line = whole.splitlines()[0]
        out.append((line, whole[len(line):]))
    return out


def lines(script):
    """One entry for each spoken sentence, in order. The index in this list is what mark() takes."""
    out = []
    for number, (line, _) in enumerate(_script_lines(script)):
        for sentence in _sentences(line):
            if sentence.spoken:
                words = [t for t in _TOKEN.findall(sentence.shown) if not _camera(t)]
                out.append(Line(number, " ".join(words), sentence.camera, sum(map(_is_word, words))))
    return out


def _unmark(text):
    """Without camera marks. Private notes stay, also one written inside a mark."""
    shown, keep = _without_notes(text)
    drop, space = set(), set()
    for token in _TOKEN.finditer(shown):
        if _camera(token.group()):
            stop = token.end()
            while stop < len(shown) and shown[stop].isspace():
                stop += 1
            drop.update(keep[token.start():stop])
            if token.start() and not shown[token.start() - 1].isspace() and stop < len(shown):
                space.add(keep[token.start()])                      # "one{camera 2}two" stays two words
    return "".join(" " if i in space else "" if i in drop else c for i, c in enumerate(text))


def _with_mark(text):
    indent = len(text) - len(text.lstrip())
    return text[:indent] + MARK + " " + text[indent:]


def mark(script, chosen):
    """The script with exactly these sentences (indexes in lines(script)) given to the second camera.

    A line is split only where it is shared by both cameras. A line that needs no change comes back untouched, however
    its marks were written."""
    chosen, index, out = set(chosen), 0, []
    pairs = _script_lines(script)
    usual = next((end for _, end in pairs if end), "\n")
    for line, end in pairs:
        sentences = _sentences(line)
        wanted = []
        for sentence in sentences:
            wanted.append(index in chosen if sentence.spoken else sentence.camera == 2)
            index += sentence.spoken
        if all(want == (sentence.camera == 2) for sentence, want in zip(sentences, wanted)):
            out.append(line + end)
            continue
        groups = []
        for sentence, camera2 in zip(sentences, wanted):
            text = _unmark(line[sentence.start:sentence.end])
            if groups and groups[-1][0] == camera2:
                before = groups[-1][1]
                groups[-1][1] += " " * bool(before and text and not before[-1].isspace() and not text[0].isspace()) + text
            else:
                groups.append([camera2, text])
        out.append((end or usual).join(_with_mark(t) if c else t for c, t in groups) + end)
    return "".join(out)


def _breaks(script, counts):
    """The longest line the strip had in a take, from the words it kept for each row. None when no length fits."""
    if not counts:
        return LINE_CHARS
    low, high = LIMITS["phrase_chars"]
    fits = lambda n: [len(row.split()) for row in phrases(script, n)] == list(counts)
    return next((n for n in (LINE_CHARS, *range(low, high + 1)) if fits(n)), None)


def _rows(script, line_chars=LINE_CHARS):
    """For each row of phrases(script): (sentence index or None, camera, words)."""
    letters, index = [], 0                                      # whose each letter is. A row can end in the next one's "..."
    for line, _ in _script_lines(_NOTE.sub("", script)):
        for sentence in _sentences(line):
            letters += [(index if sentence.spoken else None, sentence.camera)] * len("".join(sentence.shown.split()))
            index += sentence.spoken
    out, at = [], 0
    for row in phrases(script, line_chars):
        own = letters[at:at + len("".join(row.split()))]
        at += len(own)
        sentence, camera = next((x for x in own if x[0] is not None), own[0] if own else (None, 1))
        out.append((sentence, camera, sum(map(_is_word, _TOKEN.findall(row)))))
    return out


def row_cameras(script, line_chars=LINE_CHARS):
    """1 or 2 for each row of phrases(script)."""
    return [camera for _, camera, _ in _rows(script, line_chars)]


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _stretches(rows, cues, end):
    """[(from, to, row)] in time order. The strip opens on row 0."""
    clean = sorted(((min(max(0., float(t)), end), int(r)) for t, r in cues
                    if _number(t) and _number(r) and r == int(r) and 0 <= r < len(rows)), key=lambda c: c[0])
    if not clean:
        return []
    if clean[0][0] > 0:
        clean.insert(0, (0., 0))
    out = []
    for (start, row), (stop, after) in zip(clean, clean[1:] + [(end, None)]):
        # Following the voice, the strip can step over one short row that was read. It shares the time by its words.
        between = [r for r in range(row + 1, after) if rows[r][2]] if after is not None else []
        if len(between) == 1 and rows[row][2]:
            share = start + (stop - start) * rows[row][2] / (rows[row][2] + rows[between[0]][2])
            out += [(start, share, row), (share, stop, between[0])]
        else:
            out.append((start, stop, row))
    return out


def spans(script, cues, end, counts=None):
    """(the stretches for the second camera, every line as it was read), in seconds of the take.

    `cues` is [[seconds, row], ...], one for each time the strip moved. A line that was started again is listed once
    for each reading. `counts` are the words of each row as the strip had them, since a person can choose how long its
    lines are. A script with marks but no cues gives nothing: when the lines were read is not known."""
    if not _number(end) or end <= 0:
        return [], []
    line_chars = _breaks(script, counts)
    if line_chars is None:                                      # which row is which is not known
        return [], []
    rows, sentences, read = _rows(script, line_chars), lines(script), []
    for start, stop, row in _stretches(rows, cues or [], float(end)):
        sentence, camera, _ = rows[row]
        if sentence is None or stop <= start:
            continue
        if read and read[-1][0] == sentence and start - read[-1][2] < SHORT:
            read[-1][2] = stop
        else:
            read.append([sentence, start, stop, camera])
    said = [{"text": sentences[i].text, "from": round(a, 3), "to": round(b, 3), "camera": camera}
            for i, a, b, camera in read if b - a >= SHORT]
    return join(said), said


def pieces(end, each=10):
    """Lines for a take without a script: its time in pieces, all for the first camera until the person chooses."""
    clock = lambda s: "%d:%02d" % divmod(round(s), 60)
    starts = list(range(0, max(1, int(end - each / 2)), each)) or [0]
    return [{"text": f"{clock(a)} to {clock(b)}", "from": round(float(a), 3), "to": round(float(b), 3), "camera": 1}
            for a, b in zip(starts, starts[1:] + [end]) if b > a]


def shown(row):
    """A row of the prompt as the person sees it. Whoever reads must know when to turn."""
    return _CAMERA.sub(lambda m: "Look at camera " + ("2" if m[1].lower() in ("2", "two") else "1"), row)


def join(said):
    """The second camera's stretches. Its lines run together until the first camera has a line."""
    out, open_ = [], False
    for line in sorted(said, key=lambda x: x["from"]):
        if line["camera"] != 2:
            open_ = False
        elif open_:
            out[-1][1] = max(out[-1][1], line["to"])
        else:
            out.append([line["from"], line["to"]])
            open_ = True
    return out


def clip(stretches, covers=None, gaps=(), shortest=MIN_SPAN):
    """Only what the second camera filmed: inside `covers`, without the `gaps`, and long enough for a shot."""
    out = []
    for a, b in stretches:
        if covers:
            a, b = max(a, covers[0]), min(b, covers[1])
        for g0, g1 in sorted(gaps or ()):
            if g1 <= a or g0 >= b:
                continue
            if g0 - a >= shortest:
                out.append([round(a, 3), round(g0, 3)])
            a = max(a, g1)
        if b - a >= shortest:
            out.append([round(a, 3), round(b, 3)])
    return out
