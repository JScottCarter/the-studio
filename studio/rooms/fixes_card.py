"""What happened to the faults, for the person: fixed, not fixed, and what is theirs to decide.
SPDX-License-Identifier: GPL-3.0-or-later

Read from the edit's own fixes.json (docs/EDIT_DESCRIPTION.md, "Repairs"). An older edit has none, and then nothing is shown.
"""
import json
import math
from pathlib import Path

from studio.shell import widgets as w

GROUPS = (("yours", "Your choice", "warn"), ("left", "Could not fix", "bad"), ("fixed", "Fixed", "ok"))
FIRST = 3                                    # of each group, before "Show all"
DAMAGED = "The list of what was fixed could not be read. Your video is not affected. Watch it before you post it."


def read(folder):
    """{"fixed": [(text, why, seconds or None)], "left": [...], "yours": [...]}, or None when the edit has no such list.
    ValueError when the file is there but damaged."""
    path = Path(folder) / "fixes.json"
    try:
        if path.stat().st_size > 4_000_000: raise ValueError(DAMAGED)
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise ValueError(DAMAGED) from None
    if not isinstance(data, dict): raise ValueError(DAMAGED)
    out = {}
    for key, _, _ in GROUPS:
        rows = data.get(key, [])
        if not isinstance(rows, list): raise ValueError(DAMAGED)
        out[key] = []
        for row in rows:
            text = row.get("text") if isinstance(row, dict) else None
            if not isinstance(text, str) or not text.strip(): continue
            why, t = row.get("how" if key == "fixed" else "why"), row.get("t")
            good = type(t) in (int, float) and math.isfinite(t) and t >= 0
            only = {"16x9": " Only in the wide video.", "9x16": " Only in the tall video."}.get(row.get("shape")) or ""
            out[key].append((_sentence(text) + only, _sentence(why) if isinstance(why, str) and why.strip() else "", t if good else None))
    return out


def _sentence(text):
    text = " ".join(text.split())
    return text[0].upper() + text[1:] + ("" if text[-1] in ".!?" else ".")


class FixesCard(w.Box):
    """`play` is called with the edit second of the moment that was pressed."""

    def __init__(self, play):
        super().__init__("card")
        self.play = play
        self.times = []
        self.hide()

    def show_edit(self, folder, can_play=True):
        self.clear(); self.times = []
        try:
            found = read(folder)
        except ValueError as e:
            self.add(w.label(str(e), tone="warn", size="small"))
            self.show()
            return
        self.setVisible(found is not None)
        if found is None: return
        self.add(w.label("What the Studio looked for and fixed", h=3))
        if not any(found.values()):
            self.add(w.label("It found no faults it knows how to look for.", tone="dim", size="small"))
            return
        for key, title, kind in GROUPS:
            rows = found[key]
            if not rows: continue
            box = w.col(w.row(w.Pill("%s: %d" % (title, len(rows)), kind), "stretch"), spacing=4)
            self.add(box)
            for row in rows[:FIRST]: box.layout().addWidget(self._line(row, can_play))
            if len(rows) > FIRST:
                rest = w.col(*[self._line(row, can_play) for row in rows[FIRST:]], spacing=4)
                rest.hide()
                more = w.button("Show %d more" % (len(rows) - FIRST), "quiet", small=True, name="more_" + key)
                more.setAccessibleName("Show %d more under %s" % (len(rows) - FIRST, title))

                def turn(_=False, rest=rest, more=more, n=len(rows) - FIRST):
                    rest.setVisible(rest.isHidden())
                    more.setText("Show %d more" % n if rest.isHidden() else "Show fewer")
                more.clicked.connect(turn)
                box.layout().addWidget(rest); box.layout().addWidget(w.row(more, "stretch"))

    def _line(self, row, can_play):
        text, why, t = row
        words = w.label(text + (" " + why if why else ""), size="small")
        if t is None: return words
        go = w.button(w.clock(int(t)), small=True, on=lambda: self.play(t), name="moment")
        go.setAccessibleName("Play the video at %s. %s" % (w.clock(int(t)), text))
        go.setToolTip("Play this moment")
        go.setEnabled(can_play)
        self.times.append(go)
        return w.row(go, (words, 1), spacing=12)
