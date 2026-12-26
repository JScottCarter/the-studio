"""The pictures and the music of the version before, taken over by a new version. No Qt here. SPDX-License-Identifier: GPL-3.0-or-later

A finished video starts plain. What the person chose for the version before is laid on the new one by the same rules as
"Bring over" on the two pages. Only the choices are made here; EditRoom then has the pages make the video with them.
What was in the video in use goes in the new video too. What was only chosen stays chosen.
"""
import os

from studio.core import atomic
from studio.project import states, versions

from . import music_choices as mc, picture_choices as pc

PAGE = {"broll": "Pictures", "music": "Music"}


def _file(project, folder, what): return os.path.join(project.path(folder), what, "approved.json")


def source(project, before, new, what):
    """The version whose choices count: the one the person was on, else the nearest older one where they ever chose
    something. A version where all was taken out again counts, with nothing in it."""
    entry, rank = project.edit(new) or {}, lambda f: versions.number(f) or 0
    start = project.edit(before or "")
    if not start or before == new: return None
    older = [e for e in project.edits() if rank(e.get("folder")) < rank(before)]
    for e in [start] + sorted(older, key=lambda e: rank(e["folder"]), reverse=True):
        if e.get("status") in states.KEEPABLE and e.get("videos") and pc._recording(e) == pc._recording(entry) and os.path.isfile(_file(project, e["folder"], what)): return e
    return None


def was_in(entry, shape, what): return what in str((entry.get("accepted") or {}).get(shape) or "").split("_")


def _pictures(project, old, new):
    """(how many, sentences, may they be laid without asking a library again)"""
    choices, told = pc.Choices(project.path(new), pc.video_of(project.edit(new))[0]), []
    placed, left = pc.bring_over(choices, project, old, told)
    here = all(pc.is_here(choices.edit, a["candidate"]) for a in choices.approved)
    if not placed and not left: told += pc.Choices(project.path(old["folder"]), pc.video_of(old)[0]).notes          # its choices could not be read
    return placed, told + ["Not placed: " + x for x in left], here


def _music(project, old, new, folder):
    info, was = mc.edit_info(project, new), mc.edit_info(project, old["folder"])
    cues, note, _ = mc.read_choices(was.path, was.length, folder); told = [note] if note else []
    out, missed = mc.bring_over(was, cues, info, [], told)
    out = [dict(c, file=mc.found_file(c, folder)) for c in out]; gone = [c for c in out if not c["file"]]
    if out: mc.save_choices(info, folder, out, lambda c: bool(c["file"]))
    listed, copy = (os.path.join(p, "music", "tracks.json") for p in (was.path, info.path))
    if os.path.isfile(listed) and not os.path.isfile(copy): os.makedirs(os.path.dirname(copy), exist_ok=True); atomic.copy_file(listed, copy)          # the folder need not be listened to again
    return len(out) - len(gone), told + ["Not placed: %s (%s). %s" % (mc.title(c["track"]), mc.ROLES[c["role"]].lower(), why) for c, why in missed] + \
        ["Not placed: %s. This track is no longer in your music folder." % mc.title(c["track"]) for c in gone], True


def take_over(project, before, new, music_folder):
    """Writes the choices of the new version. -> {"said": [sentences], "what": ["broll", "music"], "lay": [those to put in now],
    "shapes": [the shapes to put them in], "from": folder} or None when there was nothing. Never raises for a file that cannot be read or written: it says so."""
    came, said, lay, taken, first = [], [], [], [], None
    ours, shapes = list((project.edit(new) or {}).get("videos") or {}), set()
    for what in ("broll", "music"):
        old = source(project, before, new, what)
        if not old or os.path.isfile(_file(project, new, what)): continue
        try: n, lines, here = _pictures(project, old, new) if what == "broll" else _music(project, old, new, music_folder)
        except (OSError, ValueError, pc.NotSaved, mc.Refused) as e:
            said.append("The %s of %s could not be taken over (%s). Open %s and press Bring over." % ("pictures" if what == "broll" else "music", versions.label(old["folder"]), str(e).rstrip(".") or type(e).__name__, PAGE[what])); continue
        if not n and not lines: continue
        first = first or old["folder"]; said += lines
        if n:
            came.append(("%d picture%s" % (n, "" if n == 1 else "s") if what == "broll" else "the music", versions.label(old["folder"])))
            taken.append(what); theirs = old.get("videos") or {}
            wanted = {s for s in ours if was_in(old, s, what)}
            if wanted and here: lay.append(what); shapes |= wanted | {s for s in ours if s not in theirs}          # a shape that is new gets them too
    if not came and not said: return None
    if came:
        one = len({v for _, v in came}) == 1
        words = " and ".join(x for x, _ in came) + " from " + came[0][1] if one else " and ".join("%s from %s" % x for x in came)
        said.insert(0, "Taken over: %s." % words)
    return {"from": first, "said": said, "what": taken, "lay": lay, "shapes": [s for s in ours if s in shapes]}
