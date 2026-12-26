"""What was chosen after a version was made and is not in it: one plain line with the button that makes the video.
SPDX-License-Identifier: GPL-3.0-or-later

Cuts and captions, Pictures and Music all show it, so nobody listens to an older version and thinks that a cut is in it."""
import json
import os

from studio.project import versions
from studio.shell import widgets as w

from . import changes as ch


def _planned(p, version, take):
    """The stretches that are out of this version already, whoever asked for them."""
    try:
        with open(os.path.join(p.path(version["folder"]), os.path.splitext(os.path.basename(take))[0] + "_edit.json"), encoding="utf-8-sig") as f:
            return [(float(c[0]), float(c[1])) for c in json.load(f)["cuts"]]
    except (OSError, ValueError, KeyError, TypeError, IndexError): return []


def _cuts(p, version, take, draft=None):
    """(cuts chosen for this recording that this version does not have, pieces put back that it still leaves out). `draft`: what
    waits for it on Cuts and captions."""
    cuts, left = ch.remembered(p, take)
    has = ch.cuts_of(p, version)
    read_again = [ch.pickup(x)[0] for x in ch.carried(ch.in_force(p, version)).get("pickups", [])]
    if draft:
        read_again += draft.spans("pickup")
        left = left + ch.outside([(i["t0"], i["t1"]) for i in draft.of("back")], left)
    out = has + _planned(p, version, take)
    return ([c for c in cuts if ch.outside([c], out, .05) and not any(ch.overlaps(c, s) for s in read_again)],
            [b for b in left if any(ch.overlaps(b, h) for h in has)])


def _draft(p, folder):
    kept = (p.data.get("options") or {}).get("changes")
    draft = ch.Changes(ch.in_force(p, p.edit(folder)))
    if isinstance(kept, dict): draft.restore(kept.get(folder), lambda rel: os.path.isfile(p.path(rel)))
    return draft


def _spoken(p, version, take):
    """The words of this version, or None when they cannot be read. Without them Cuts and captions cannot take up a new cut."""
    try:
        from studio.jobs import word_cuts
        return word_cuts, word_cuts.load(p.path(version["folder"]), os.path.splitext(os.path.basename(take))[0])
    except (ImportError, OSError, ValueError): return None


def _words(draft, spoken, cut):
    """The words of one cut, or ""."""
    near = lambda i: i["kind"] == "cut" and abs(i["t0"] - cut[0]) < .02 and abs(i["t1"] - cut[1]) < .02
    text = next((i["text"] for i in draft.items if near(i)), "") or (spoken[0].removed_text(spoken[1], *cut) if spoken else "")
    words = text.strip(" ,.;:").split()
    return " ".join(words if len(words) <= 10 else words[:6] + ["…"] + words[-3:])


def _list(names):
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def look(p, folder, chosen_since):
    """None when this version has everything, or {"text", "way"} and "short" for a small window. `way`: "cuts" when Cuts and captions makes the video that
    has it, "edit" when Make the video in Edit does, "" when a newer version has it or Edit is on another recording."""
    version = p.edit(folder or "")
    take = ch.take_of(p, version) if version else None
    if not take or version.get("stand_in"): return None
    name, draft = versions.label(folder), _draft(p, folder)
    cuts, back = _cuts(p, version, take, draft)
    spoken = _spoken(p, version, take) if cuts else None
    others = [words for words, kinds in (("captions", ("caption",)), ("a line read again", ("pickup", "unpick")), ("a voice track", ("voice",)))
              if any(draft.of(k) for k in kinds)] + (["pauses"] if draft.pauses != draft.base_pauses else [])

    def settings_since(e):
        try: since = chosen_since(p, e)
        except (AttributeError, KeyError, TypeError, ValueError): return []          # its options are damaged: nothing certain to say
        return [] if "another recording" in since else [s for s in since if s != "other cuts"]
    settings = settings_since(version)
    if not (cuts or back or others or settings): return None

    many = len(cuts) + len(back) + len(others) > 1
    if cuts and not many:
        words = _words(draft, spoken, cuts[0])
        what = "Your cut of “%s” is" % words if words else "Your cut at %s of the recording is" % w.clock(int(cuts[0][0]))
    elif cuts and not back and not others: what = "%d cuts you chose are" % len(cuts)
    elif back and not many: what = "The words you put back are"
    elif cuts or back or others:
        count = lambda n, one, more: [] if not n else ["%d %s" % (n, one if n == 1 else more)]
        what = "What you changed (%s) is" % _list(count(len(cuts), "cut", "cuts") + count(len(back), "piece put back", "pieces put back") + others)
    else: what = "What you chose in Edit since then (%s) is" % _list(settings)
    short = "What you chose in Edit since then is not in %s yet." % name if not (cuts or back or others) else ""

    if not others:
        later = p.edits(); later = later[next((n for n, e in enumerate(later) if e["folder"] == folder), len(later)) + 1:]
        for e in reversed(later):
            if e.get("status") == "done" and not e.get("stand_in") and ch.take_of(p, e) == take and _cuts(p, e, take) == ([], []) and not settings_since(e):
                return {"text": "%s in %s, not in %s." % (what, versions.label(e["folder"]), name), "way": ""}

    # Cuts and captions takes every cut along by itself, but not into a version with a finished voice, and not a piece put back elsewhere.
    asked = lambda kind, span: any(abs(i["t0"] - span[0]) < .02 and abs(i["t1"] - span[1]) < .02 for i in draft.of(kind))
    voice = draft.of("voice") or draft.base.get("voice")
    alone = all(asked("cut", c) for c in cuts)
    there = not (cuts or back) if draft.of("voice") else (alone or bool(spoken) and not voice) and all(any(ch.overlaps(b, (i["t0"], i["t1"])) for i in draft.of("back")) for b in back)
    way = "cuts" if there and (cuts or back or others) else "edit"
    plural = what.endswith(" are")
    text = "%s not in %s yet." % (what, name)
    if way == "edit" and p.chosen_take() not in (None, take):
        return {"text": text + " Edit is set to another recording. Choose this one there to make the video.", "way": ""}
    text += " Make the video to use %s." % ("them" if plural else "it")
    if draft.pauses == (p.data.get("options") or {}).get("pauses"): settings = [s for s in settings if s != "other pauses"]
    if way == "cuts" and settings: text += " What you chose in Edit since then (%s) comes only with Make the video in Edit." % _list(settings)
    if way == "edit" and others: text += " It leaves out what you changed here on Cuts and captions: %s." % _list(others)
    elif voice if way == "edit" else draft.drops_voice(): text += " Your finished voice track is left out, because it fits only its own cuts."
    return {"text": text, "way": way, "short": short or text}


class NotYet(w.Box):
    """The line on a page. show_for() looks again, wake() only sees whether a video can be started now."""

    def __init__(self, room):
        super().__init__("banner", "warn", pad=12)
        self.room, self.folder, self.found = room, None, None
        self.words = w.label("")
        self.button = w.button("Make the video", small=True, on=lambda: self.room.make_not_yet(self.folder), name="make_not_yet")
        self.add(w.row((self.words, 1), self.button))
        self.hide()

    def show_for(self, p, folder):
        self.folder, self.found = folder, look(p, folder, self.room.chosen_since) if p and folder else None
        if self.found:
            self.words.setText(self.found["text"])
            self.button.setText("Make " + versions.label(p.next_edit_folder())); self.button.setVisible(bool(self.found["way"]))
            self.button.setAccessibleName(self.button.text() + ", with what you chose")
        self.setVisible(bool(self.found)); self.wake()

    def wake(self):
        services = self.room.services
        self.button.setEnabled(not services.job_busy() and services.parts_ready())
