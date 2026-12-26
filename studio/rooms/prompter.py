"""Local teleprompter cue positions. SPDX-License-Identifier: GPL-3.0-or-later"""
from functools import lru_cache
import re
from difflib import SequenceMatcher


LINE_CHARS = 18        # two or three words, so the eyes stay under the lens
WEAK_ENDINGS = {"a", "an", "the", "and", "or", "to", "of", "for", "with", "in", "is"}
ABBREVIATIONS = {"dr.", "mr.", "mrs.", "ms.", "prof.", "sr.", "jr.", "e.g.", "i.e.", "vs."}


def sentence_end(row):
    last = re.sub(r"(\s*//)+$", "", row).rstrip("\"'”’)]").rsplit(maxsplit=1)
    if not last:
        return False
    word = last[-1].lower()
    return (word.endswith((".", "!", "?", ":")) and word not in ABBREVIATIONS
            and not re.fullmatch(r"(?:[a-z]\.){2,}", word))


def phrases(text, line_chars=LINE_CHARS):
    """The script as the short lines the strip shows. A longer line holds more words and moves the eyes more."""
    rows = []
    for line in re.sub(r"\[.*?\]", "", text).splitlines():
        words, begun = [], len(rows)
        if rows and re.fullmatch(r"\s*//\s*", line):        # a pause on a line of its own
            begun -= 1
        for word in re.findall(r"\{[^}]*\}|//|[^\s{]+|\S+", line):
            if not words and len(rows) > begun and not re.search(r"\w", word):
                rows[-1] += word if re.fullmatch(r"[.,;:!?…)”’\"']+", word) else " " + word        # never a line by itself
                continue
            if words and (len(" ".join(words + [word])) > line_chars or word.startswith("{")):
                carry = []
                if not word.startswith("{"):
                    while (len(words) > 1 and words[-1].lower() in WEAK_ENDINGS
                           and len(" ".join([words[-1], *carry, word])) <= line_chars):
                        carry.insert(0, words.pop())
                rows.append(" ".join(words))
                words = carry
            words.append(word)
            if (sentence_end(word) or word.endswith((";", "//", "}")) or
                    word.endswith(",") and len(" ".join(words)) >= .64 * line_chars):
                rows.append(" ".join(words))
                words = []
        if words:
            rows.append(" ".join(words))
    return rows


def previous(rows, index):
    starts = [i + 1 for i, row in enumerate(rows[:index]) if sentence_end(row)]
    return starts[-2] if len(starts) > 1 else 0


def sentence_step(rows, index, direction):
    """Page Up goes to the current start first. Page Down goes to the next start."""
    if direction < 0:
        for i in range(index - 2, -1, -1):
            if sentence_end(rows[i]):
                return i + 1
        return 0
    return next((i + 1 for i in range(index, len(rows) - 1) if sentence_end(rows[i])), index)


def delay(row, pace):
    return round(60000 * len(row.split()) / pace) + (700 if row.endswith("//") else
            400 if sentence_end(row) else 180 if row.endswith((",", ";")) else 0)


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
# Words that turn up in any sentence. A match on them alone says little about the place.
_COMMON = set("a an the and or but nor so to of for with in on at by from as is are was were be been am it its he she we they you "
              "i me my our us your his her their them this that these those there here have has had do does did not no can will "
              "would could should if then than what when who which how all just about up out into".split())


def _number(word):
    """A recognizer writes "17" where the script says "seventeen"."""
    if not (word.isascii() and word.isdigit() and len(word) < 3):
        return [word]
    n = int(word)
    return [_ONES[n]] if n < 20 else [_TENS[n // 10 - 2], *([_ONES[n % 10]] if n % 10 else [])]


def _tokens(text):
    text = re.sub(r"\{.*?\}", " ", text.lower().replace("’", "'"))
    text = re.sub(r"\b([^\W\d_])\.(?=[^\W\d_]\b)", r"\1", text)          # "A.I." is heard as "AI"
    return [part for word in re.findall(r"[^\W_]+(?:'[^\W_]+)*", text) for part in _number(word.replace("'", ""))]


@lru_cache(maxsize=20000)
def _alike(a, b):
    """1 for the same word, less for a near miss of the recognizer, 0 for another word."""
    if a == b:
        return 1.0
    longest = max(len(a), len(b))
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > .3 * longest:
        return 0.0
    last = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(row[-1] + 1, last[j] + 1, last[j-1] + (x != y)))
        last = row
    likeness = 1 - last[-1] / longest
    return likeness if likeness >= .7 else 0.0


def _misheard(a, b):
    """"dad" for "dead", but not "uh" for "family"."""
    return SequenceMatcher(None, a, b).ratio() >= .5


class _Script:
    """The spoken words of all rows in one list, with the way back to the rows."""
    def __init__(self, rows):
        self.words, self.row_of, self.ends = [], [], []     # ends: the index after the last word of each sentence
        for r, row in enumerate(rows):
            new = _tokens(row)
            self.words += new
            self.row_of += [r] * len(new)
            if new and sentence_end(row):
                self.ends.append(len(self.words))
        self.last_row = max(0, len(rows) - 1)

    def start(self, row):
        """The first spoken word at or after this row."""
        return next((i for i, r in enumerate(self.row_of) if r >= row), len(self.words))

    def sentence(self, word):
        """The end of the sentence that holds this word."""
        return next((end for end in self.ends if end > word), len(self.words))

    def row(self, word):
        """The row to show for the next word. Private cues just before it come first, so they are seen in time."""
        if word >= len(self.words):
            return self.last_row
        if word and self.row_of[word-1] == self.row_of[word]:
            return self.row_of[word]
        return self.row_of[word-1] + 1 if word else 0


HEARD = 16            # words of the recognizer's text that are compared
BEHIND = 40           # script words already read that the heard text may still hold
AHEAD = 200           # how far a skipped part may reach


def _matches(script, words, pos):
    """Every way the heard words can end in the script: [(score, end, words, telling words, start, unheard tail)].

    A chain may miss a word or two on either side, for a mishearing or a word left out."""
    first, stop = max(0, pos - BEHIND), min(len(script), pos + AHEAD)
    chains, found = [], []
    for i, heard in enumerate(words):
        now = {}
        for j in range(first, stop):
            like = _alike(heard, script[j])
            if not like:
                continue
            telling = script[j] not in _COMMON
            before = (0, 0, 0, j)
            for back in range(1, min(3, i) + 1):
                for skip in range(1, 4):
                    if chain := chains[i-back].get(j - skip):
                        score = chain[0] - .25 * (back - 1) - .35 * (skip - 1)
                        if score > before[0]:
                            before = (score, *chain[1:])
            now[j] = (before[0] + like * (1 if telling else .5), before[1] + 1, before[2] + telling, before[3])
        chains.append(now)
        tail = len(words) - 1 - i
        if tail <= 2:
            found += [(c[0] - .3 * tail, j + 1, c[1], c[2], c[3], tail) for j, c in now.items()]
    return found


class VoiceCursor:
    """Where the person is in the script, from the recognizer's rolling text.

    The next word needs little evidence. A place further on needs a telling group of words that fits nowhere else as well,
    heard twice, so an aside or a repeated phrase does not move the strip."""
    def __init__(self, *, allow_restart=True, lead=0):
        self.allow_restart = allow_restart
        self.lead = lead                     # words that are said while the recognizer still works on the ones before
        self.rows = self.script = self.shown = None
        self.pos = self.origin = 0           # and where the listening began
        self.jump = self.back = None
        self.misheard = None
        self.before, self.heard = [], []     # the words up to the last pause, and those after it

    def _place(self, rows, index):
        if self.rows != rows:
            before, self.rows, self.script = self.script, list(rows), _Script(rows)
            if before and before.words == self.script.words and 0 <= self.pos - self.script.start(index) < 20:
                self.shown = index               # the same words in other lines: the place stays
            else:
                self.shown = None
        if self.shown != index:              # the first text, or the person moved the strip
            self.pos = self.origin = self.script.start(index)
            self.jump = self.back = None
            self.shown = index
            self.before = self.heard = []

    def _show(self, index):
        script = self.script
        ahead = min(self.pos + self.lead, script.sentence(self.pos) - 1) if self.pos < len(script.words) else self.pos
        self.shown = max(index, script.row(max(self.pos, ahead)))
        return self.shown

    def update(self, rows, index, heard):
        new = _tokens(heard)
        if not new or not rows:
            return index
        self._place(rows, index)
        self.heard = new
        # A pause starts the recognizer afresh. The words before it still tell the place.
        words = (self.before + new)[-HEARD:]
        jump, self.jump = self.jump, None
        back, self.back = self.back, None
        found = _matches(self.script.words, words, self.pos)
        if not found:
            return index
        # The same words may stand further on too: what was already read aloud wins, then the nearest place.
        rank = lambda m: m[0] - min(1.2, .04 * max(0, m[1] - self.pos)) - .5 * (m[1] <= self.origin)
        best = max(found, key=lambda m: (round(rank(m), 6), -m[1]))
        score, end, count, telling, start, tail = best
        if end <= self.pos:
            if end == self.pos and tail == 1 and self._last_in_row() and _misheard(words[-1], self.script.words[end]):
                # One more word was said here, twice heard the same: the row's last word, misheard ("dad" for "dead").
                misheard, self.misheard = self.misheard, (end, words[-1])
                if misheard == self.misheard:
                    self.pos += 1
                    return self._show(index)
            return self._again(index, words, found, back)
        gap = max(0, start - self.pos)       # script words that were not heard at all
        if count == 1:
            sure = len(new) == 1 and end == self.pos + 1 and len(new[0]) > 1
        elif gap <= 1 and end - self.pos <= len(words) + 2:
            sure = score >= 1
        else:
            rival = max((m[0] for m in found if abs(m[1] - m[4] - (end - start)) <= 3 and abs(m[1] - end) > 3), default=0)
            strong = 2.4 if gap <= 12 else 3
            if count < 3 or telling < 2 or score < strong or score - rival < .7:
                return index
            sure = score >= 4 or jump is not None and jump <= end <= jump + 6
            self.jump = end
        if not sure:
            return index
        self.pos, self.jump = end, None
        return self._show(index)

    def _last_in_row(self):
        rows = self.script.row_of
        return 0 < self.pos < len(rows) and rows[self.pos-1] == rows[self.pos] != (rows + [-1])[self.pos+1]

    def _again(self, index, words, found, back):
        """Go back when the person starts this sentence or the one before again. Only new sound can end a chain at the last word."""
        if not self.allow_restart:
            return index
        ends = [end for end in self.script.ends if end < self.pos]
        first = ends[-2] if len(ends) > 1 else 0
        if not ends or self.pos <= ends[-1]:
            return index
        again = [m for m in found if m[5] == 0 and m[2] >= 3 and m[3] and m[4] in (first, ends[-1]) and m[1] <= self.pos - 3]
        if not again:
            return index
        best = max(again)
        # Older text that is still in the window runs on to the place itself. A new start does not.
        if any(m[0] > best[0] - .7 and m[1] > self.pos - 3 for m in found):
            return index
        if back is None or not back <= best[1] <= back + 6:
            self.back = best[1]
            return index
        self.pos = best[1]
        self.shown = self.script.row(self.pos)
        return self.shown

    def silence(self, rows, index):
        """The person stopped. A sentence whose last word was misheard counts as read."""
        if not rows:
            return index
        self._place(rows, index)
        last = self.heard[-1:]
        self.before, self.heard = (self.before + self.heard)[-HEARD // 2:], []
        script = self.script
        if (last and self.pos == script.sentence(self.pos) - 1 and self.pos and self.pos not in script.ends
                and last[0] != script.words[self.pos-1] and _misheard(last[0], script.words[self.pos])):
            self.pos += 1
            index = self._show(index)
        if self.pos < len(script.words) and index < script.row_of[self.pos] - 1:
            index = self.shown = script.row_of[self.pos] - 1        # of several private cues only the last stays in the way
        return index

    @property
    def done(self):
        """The last word of the script was read."""
        return self.script is not None and bool(self.script.words) and self.pos >= len(self.script.words)


def follow(rows, index, heard):
    """The row for one text on its own."""
    return VoiceCursor(allow_restart=False).update(rows, index, heard)
