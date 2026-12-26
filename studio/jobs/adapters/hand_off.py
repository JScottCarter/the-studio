"""hand_off: export_timeline.py (amendment 19). The cut, opened in another program. SPDX-License-Identifier: GPL-3.0-or-later

params: edit, shape ("16x9" | "9x16"), program ("resolve", "premiere", "finalcut", "kdenlive", "shotcut" or "other"),
        and optionally raw (the camera files instead of the ones with the look) and copy_clips.

The engine says `EXPORT note <text>` for what that program does not take over, and last `EXPORT file <path>`.
"""
import glob
import os

from . import base

PROGRAMS = {"resolve": "DaVinci Resolve", "premiere": "Premiere", "finalcut": "Final Cut Pro", "kdenlive": "Kdenlive",
            "shotcut": "Shotcut", "other": "another program"}


class HandOff(base.Adapter):
    kind = "hand_off"

    def run(self):
        p = self.params
        edit, end = self.abs(p.get("edit") or ""), "_%s_segs.json" % p.get("shape")
        self.plan, self.file, self.told = ["export"], None, []
        self.step("export", "Getting your edit ready for " + PROGRAMS.get(p.get("program"), PROGRAMS["other"]))
        accounts = [os.path.basename(f)[:-len(end)] for f in sorted(glob.glob(os.path.join(glob.escape(edit), "_build", "*" + end)))]
        made = [name for name in accounts if os.path.isfile(os.path.join(edit, "%s_%s.mp4" % (name, p.get("shape"))))]
        if len(made) != 1:
            self.failed("This version has no finished video of that shape. Make the video first." if not made else
                        "This version holds the videos of more than one recording, so the Studio cannot tell which one to hand over.")
            return
        argv = self.py("export_timeline.py", edit, "--take", made[0], "--shape", p["shape"], "--program", p["program"],
                       *(["--raw"] if p.get("raw") else []), *(["--copy-clips"] if p.get("copy_clips") else []))
        code = self.io.engine(argv, self.line)
        if code == 0 and self.file and os.path.isfile(self.abs(self.file)):
            file = self.abs(self.file)
            self.artifact("hand_off", file)
            self.done({"folder": self.rel(os.path.dirname(file)), "file": self.rel(file), "notes": self.told})
            return
        self.artifact("log", self.engine_log())
        said = self.last_sentence("EXPORT")
        if code == 0 or self.crashed() or not said or said.startswith(("EXPORT note ", "EXPORT file ")):
            self.failed(self.fault("getting your edit ready"))
        else:
            self.failed(base.sentence(said))

    def line(self, text, stream):
        self.keep(text)
        if text.startswith("EXPORT file "):
            self.file = text[len("EXPORT file "):].strip()
        elif text.startswith("EXPORT note "):
            said = self.plain(text[len("EXPORT note "):])
            if said and said not in self.told:
                self.told.append(said)
                self.note("info", said)
        elif text.startswith("EXPORT ") and stream == "out":
            self.sub(self.plain(text[len("EXPORT "):]))
