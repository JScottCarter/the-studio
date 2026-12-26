"""check: qa_edit.py on its own (CONTRACT_jobs.md 9.2). SPDX-License-Identifier: GPL-3.0-or-later

params: video (the finished .mp4, relative to the project), and optionally plan (the edit's `<take>_edit.json`)
        and out_dir.

The engine prints nothing until the end. Exit 0 is no fault; exit 2 is "the video has a fault" and the job is
still DONE, with "check": "FAIL" in the result; anything else is FAILED with the engine's sentence.
"""
from . import base
from .make_video import QaLines, check_of


class Check(base.Adapter):
    kind = "check"

    def run(self):
        p = self.params
        self.video = self.abs(p.get("video") or "")
        self.qa = QaLines()
        args = [self.video]
        if p.get("plan"): args += ["--plan", self.abs(p["plan"])]
        if p.get("out_dir"): args += ["--out-dir", self.abs(p["out_dir"])]
        self.plan = ["check"]
        self.step("check", "Checking the video")
        self.sub("the picture, the sound, the captions")
        code = self.io.engine(self.py("qa_edit.py", *args), self.line)
        if code not in (0, 2):
            said = self.last_sentence("QA")
            self.artifact("log", self.engine_log())
            self.failed(base.sentence(said) if said else self.fault("checking the video"))
            return
        video = self.video
        if p.get("out_dir"):                                      # the report sits in out_dir, under the video's name
            video = base.slashes(self.abs(p["out_dir"])) + "/" + base.base_name(self.video)
        entry = check_of(video, self.qa, self.rel)
        if entry["check"] is None:
            self.artifact("log", self.engine_log())
            self.failed("The check ended without a report.")
            return
        self.artifact("check_report", video[:-4] + "_QA.txt")
        self.artifact("check_sheet", video[:-4] + "_QA.jpg")
        entry["video"] = self.rel(self.video); del entry["file"]
        self.done(entry)

    def line(self, text, stream):
        self.keep(text)
        if stream == "err" or self.qa.head(text): return
        found = self.qa.finding(text)
        if found and found[0] in ("FAIL", "WARN"): self.note("warn", found[1])
