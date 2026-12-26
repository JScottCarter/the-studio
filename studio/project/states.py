"""The state of a project, worked out from facts. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_project.md section 4. The state is worked out each time a project is opened and after every job; the
value stored in project.json is only for the project list. A state can go back.
"""
import calendar
import json
import os
import time

from . import scan

DRAFT, RECORDED, EDITED, REVIEWED, READY = "draft", "recorded", "edited", "reviewed", "ready"
ORDER = (DRAFT, RECORDED, EDITED, REVIEWED, READY)
KEEPABLE = ("done", "imported")     # an edit the person may keep: one the app made, or one the old tools made


def _there(folder, rel):
    return bool(rel) and os.path.isfile(os.path.join(folder, *rel.split("/")))


def usable_takes(folder, data):
    return [t for t in data.get("takes") or [] if t.get("flag") != "BAD" and _there(folder, t.get("file"))]


def edit_named(data, name):
    for e in data.get("edits") or []:
        if e.get("folder") == name: return e
    return None


def kept_edit(folder, data):
    """The kept edit when it holds up: its status is good and its videos and their check files exist."""
    e = edit_named(data, data.get("kept_edit")) if data.get("kept_edit") else None
    if not e or e.get("status") not in KEEPABLE or not e.get("videos"): return None
    for v in e["videos"].values():
        if not _there(folder, v.get("file")) or not scan.has_check(folder, v["file"]): return None
    return e


def variant_file(video_rel, variant):
    if variant in (None, "", "plain"): return video_rel
    base, ext = os.path.splitext(video_rel)
    return base + "_" + variant + ext


ADDED = {"broll": "with pictures", "music": "with music", "broll_music": "with pictures and music"}


def shown_file(folder, edit, shape):
    """The file to watch: the accepted version, or the plain one when that file is gone."""
    chosen = accepted_source(edit, shape)
    return chosen if chosen and _there(folder, chosen) else edit["videos"][shape]["file"]


def accepted_source(edit, shape):
    """The file "This is the one" copies for a shape: the version the person accepted, the plain one if they
    were never asked (section 6, rule 3)."""
    v = (edit.get("videos") or {}).get(shape)
    if not v: return None
    return variant_file(v["file"], (edit.get("accepted") or {}).get(shape) or "plain")


def _review_answered(folder, round_rel):
    """An AI review round counts when findings.json is there and every item that changes words (group "yes")
    has an answer in decisions.json."""
    base = os.path.join(folder, *round_rel.split("/"))
    try:
        with open(os.path.join(base, "findings.json"), "r", encoding="utf-8-sig") as f: findings = json.load(f).get("findings") or []
    except (OSError, ValueError, AttributeError):
        return False
    need = [decision_key(f) for f in findings if f.get("group") == "yes"]
    if not need: return True
    try:
        with open(os.path.join(base, "decisions.json"), "r", encoding="utf-8-sig") as f: decided = json.load(f).get("decisions") or []
    except (OSError, ValueError, AttributeError):
        return False
    have = {d.get("key") for d in decided if d.get("answer") in ("yes", "no")}
    return all(k in have for k in need)


def decision_key(finding):
    """`<action type>@<t0 with one decimal>`, as review_decide.ps1 writes it."""
    return "%s@%.1f" % ((finding.get("action") or {}).get("type", ""), float(finding.get("t0") or 0))


def is_reviewed(folder, data):
    r = data.get("reviewed")
    if not r or not kept_edit(folder, data): return False
    if r.get("edit") not in (None, data.get("kept_edit")): return False
    if r.get("how") == "check_read": return True
    if r.get("how") == "ai_review" and r.get("round"): return _review_answered(folder, r["round"])
    return False


def file_is(path):
    """What tells one making of a file from the next: its size and its time."""
    s = os.stat(path)
    return {"size": s.st_size, "mtime_ns": s.st_mtime_ns}


def _made_again(folder, export):
    """Was the exported video made again since? An export of an older Studio kept no size, so its time decides."""
    path = os.path.join(folder, *export["from"].split("/"))
    try: now = file_is(path)
    except OSError: return False                             # the source is gone: the copy is still what was chosen
    was = export.get("source")
    if isinstance(was, dict):                                # a copied project keeps its times to the second or two only
        return was.get("size") != now["size"] or not isinstance(was.get("mtime_ns"), int) or abs(was["mtime_ns"] - now["mtime_ns"]) > 2 * 10**9
    try: made = calendar.timegm(time.strptime(export.get("made") or "", "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError): return False
    return now["mtime_ns"] >= (made + 1) * 10**9             # `made` has whole seconds


def finished_status(folder, data, shape):
    """One of: "not_made", "missing" (named but the file is gone), "out_of_date" (from an earlier edit, or
    from a video that was made again since), "ready"."""
    f = (data.get("finished") or {}).get(shape)
    if not f or not f.get("file"): return "not_made"
    if not _there(folder, f["file"]): return "missing"
    e = kept_edit(folder, data)
    if not e or f.get("from") != accepted_source(e, shape) or _made_again(folder, f): return "out_of_date"
    return "ready"


def wanted_shapes(folder, data):
    e = kept_edit(folder, data)
    wanted = list((data.get("options") or {}).get("shapes") or scan.SHAPES)
    if e: wanted = [s for s in wanted if s in e["videos"]] or list(e["videos"])
    return wanted


def work_out(folder, data):
    if not usable_takes(folder, data): return DRAFT
    if not kept_edit(folder, data): return RECORDED
    if not is_reviewed(folder, data): return EDITED
    if all(finished_status(folder, data, s) == "ready" for s in wanted_shapes(folder, data)): return READY
    return REVIEWED
