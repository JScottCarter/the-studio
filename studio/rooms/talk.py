"""A finished version seen as words: the window's only door to studio/jobs/word_cuts.py.
SPDX-License-Identifier: GPL-3.0-or-later

Opening a long talk reads several files, so `open_talk` runs away from the window's thread.
"""
from dataclasses import dataclass, replace
import os

from studio.jobs import timeline

GONE = "The words of this version could not be read. The video itself is fine. Make the video again to cut by its words."


class NoWords(ValueError):
    """This version has no words to show. str() is the sentence for the person."""


@dataclass(frozen=True)
class Repeat:
    title: str
    first: int                              # rows
    last: int
    cut: tuple                              # (t0, t1, text, safe, why)
    run: tuple = None                       # (the middle of each, how many are too many), when any one of a few equal words can go


@dataclass(frozen=True)
class Caption:
    t: float                                # take seconds of its first word: how the engine finds it
    start: float                            # seconds in the video, for showing
    seconds: float
    lines: list


class Talk:
    def __init__(self, module, words, start=0.0, end=None, gone=(), account=None, shape="16x9"):
        self.module, self.words, self.account, self.shape = module, words, account, shape
        self.now = words                    # the same words with what is asked for on this page
        self.rows = list(words.rows)
        self.start, self.end, self.gone = start, end, list(gone)       # gone: take seconds this version leaves out

    def text(self, first, last):
        return " ".join(r.text for r in self.rows[first:last + 1])

    def out(self, i):
        """This version leaves the word out."""
        return self.rows[i].state != "kept"

    def will_be_out(self, i):
        return self.now.rows[i].state != "kept"

    def ask(self, spans, before, again=()):
        """Take up the cuts asked for now. `before`: the cuts a person had chosen for this version already.
        `again`: the lines read again. Their words are out of the recording too, so a cut beside one ends at its edge."""
        chosen = lambda c: any(a < c[1] and c[0] < b for a, b in before)
        inside = lambda r, many: next((c for c in many if c[0] <= (r.t0 + r.t1) / 2 < c[1]), None)
        rows = []
        for r in self.words.rows:
            state = r.state
            if state == "kept" and inside(r, spans): state = "cut"
            elif state == "cut" and inside(r, before) and not inside(r, spans): state = "kept"
            if state == "kept" and inside(r, again): state = "cut"
            rows.append(replace(r, state=state))
        cuts = [c for c in self.words.cuts if c[2] != "pickup" and (c[2] != "asked" or not chosen(c))]
        cuts += [[a, b, "asked"] for a, b in spans] + [[a, b, "pickup"] for a, b in again]
        self.now = replace(self.words, rows=rows, cuts=sorted(cuts, key=lambda c: c[0]))
        if hasattr(self.now, "pickups"): self.now.pickups = [list(s) for s in again]

    def cut(self, first, last):
        """(t0, t1, text, safe, why) for these words, or ValueError with a sentence."""
        return self.module.cut_for(self.now, first, last)

    def removed(self, t0, t1):
        return self.module.removed_text(self.words, t0, t1)

    def rows_in(self, t0, t1):
        """First and last row spoken between two take seconds, or None."""
        found = [i for i, r in enumerate(self.rows) if t0 <= (r.t0 + r.t1) / 2 <= t1]
        return (found[0], found[-1]) if found else None

    def repeats(self):
        out = []
        for r in self.module.repeats(self.words):
            span = self.rows_in(r["t0"], r["t1"])
            if span and r["cut"] and not r["done"]:
                title, run = "Started again" if r["kind"] == "restart" else "Said twice", r.get("run")
                if run and 0 < run[1] < len(run[0]):
                    times = lambda n: "once" if n == 1 else "%d times" % n
                    title = "Said %s, and your script has it %s," % (times(len(run[0])), times(len(run[0]) - run[1]))
                out.append(Repeat(title, *span, r["cut"], run))
        return out

    def captions(self):
        return [Caption(c["t"], c["t0"], c["t1"] - c["t0"], list(c["lines"])) for c in self.module.caption_rows(self.words, self.shape)]

    def check(self, caption, lines):
        """(may it be used, what to say about it)."""
        return self.module.check_wording(self.words, caption.t, lines)

    def when(self, seconds):
        """The moment in the video, for showing. What was cut has the moment where it would be."""
        if self.account is None: return seconds
        take = [p for p in self.account.pieces if p.kind == "take"]
        for p in take:
            if seconds < p.end: return p.at + max(0.0, seconds - p.start)
        return self.account.seconds


def open_talk(edit_folder, stem, shape):
    try:
        from studio.jobs import word_cuts
        words = word_cuts.load(edit_folder, stem)
        start, end, gone, account = 0.0, None, [], None
        try:
            account = timeline.load(os.path.join(edit_folder, "_build", "%s_%s_segs.json" % (stem, shape)))
            take = [p for p in account.pieces if p.kind == "take"]
            start, end, gone = take[0].start, take[-1].end, account.cuts()
        except (timeline.Unreadable, OSError, IndexError):
            account = None                                  # the words are enough to cut by; only the listening is rougher
        talk = Talk(word_cuts, words, start, end, gone, account, shape)
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise NoWords(GONE) from None
    if not talk.rows: raise NoWords("No words were found in this version, so there is nothing to cut by its words.")
    return talk
