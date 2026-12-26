"""One adapter for each engine entry point (CONTRACT_jobs.md section 9). SPDX-License-Identifier: GPL-3.0-or-later

    adapter = adapters.make(job, io)      # job: the content of job.json; io: see base.py
    adapter.run()                         # emits every line up to and including DONE or FAILED
"""
from .base import AI_KINDS, Adapter, Cancelled, RelayError
from .broll import BrollApply, BrollFind, BrollSearch
from .check import Check
from .hand_off import HandOff
from .make_video import MakeVideo
from .music import MusicApply, MusicFind, MusicList, MusicPreview
from .review import Review
from .podcast import Podcast

ADAPTERS = {a.kind: a for a in (MakeVideo, Check, HandOff, Review, BrollFind, BrollApply,
                                MusicFind, MusicApply, BrollSearch, MusicList, MusicPreview, Podcast)}
KINDS = tuple(ADAPTERS)
RETIRED = ("fix", "make_fix_review", "apply_review")         # amendment 19: a make_video with `fix`, then a review. Saved jobs still open


def make(job, io):
    kind = job.get("kind")
    if kind not in ADAPTERS: raise ValueError("there is no job of the kind %r (there are: %s)" % (kind, ", ".join(KINDS)))
    return ADAPTERS[kind](job, io)
