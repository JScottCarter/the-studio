"""podcast: edit_podcast.py (amendment 26). SPDX-License-Identifier: GPL-3.0-or-later

params: out ("podcast/v001"), episode (the request of docs/PODCAST.md)

Every line the engine prints begins with PODCAST. A refusal is one sentence on its error stream, and exit code 1. The
account, podcast.json, is written last, so a folder without one is not a finished podcast.
"""
import json
import os
import re

from . import base
from .make_video import NETWORK_NOISE

_PART = re.compile(r"^part (\d+) of (\d+): (.+)$")
_DOING = re.compile(r"^(listen|clean) (\d+) of (\d+): ")
_LENGTH = re.compile(r"^length: ([\d.]+) s, ([\d.]+) s new$")
STARTING = 60.0                                   # loading the word finder takes as long as a minute of recording, however short that is
WORK = "podcast/_work"                            # what was heard and cleaned before, for the next time


class Podcast(base.Adapter):
    kind = "podcast"
    script = "edit_podcast.py"

    def run(self):
        episode, out = self.params["episode"], self.params["out"]
        self.io.env["STUDIO_TRACKER"] = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "voice_track.py")
        self.names, self.refusal = {}, ""
        self.plan = ["voice", "join", "level", "save"]
        self.settings(episode)
        request = self.abs("jobs/%s/episode.json" % self.job.get("id", "job"))
        os.makedirs(os.path.dirname(request), exist_ok=True)
        with open(request, "w", encoding="utf-8") as f: json.dump(episode, f, ensure_ascii=False)
        stem = base.base_name(self.project)
        code = self.io.engine(self.py(self.script, "--request", request, "--project", self.project, "--out", self.abs(out),
                                      "--work", self.abs(WORK), "--name", stem), self.line)
        file = self.abs(out + "/podcast.json")
        account = base.read_json(file) if code == 0 else None
        mp3 = ((account or {}).get("files") or {}).get("mp3")
        if not mp3 or not os.path.isfile(os.path.join(self.abs(out), mp3)):
            self.artifact("log", self.engine_log())
            return self.failed(self.refusal if self.refusal and not self.crashed() else self.fault("making the podcast"))
        self.artifact("podcast", self.abs(out + "/" + mp3))
        self.done({"account": self.rel(file), "mp3": out + "/" + mp3})

    def settings(self, episode):
        """How the voice is cleaned, for voice_clean.py. The same names as for a video."""
        if not episode.get("clean", True): return
        echo, tools = bool(episode.get("echo")), self.tools.get("voice_tools")
        self.io.env["STUDIO_VOICE_STRENGTH"] = episode.get("strength") or "auto"
        if tools and (NETWORK_NOISE or echo): self.io.env["STUDIO_VOICE_TOOLS"] = tools
        if tools and NETWORK_NOISE: self.io.env["STUDIO_VOICE_NOISE"] = "1"
        if echo: self.io.env["STUDIO_VOICE_ECHO"] = "1"
        if echo and tools: self.note("info", "Taking the echo out can take longer than the recording lasts.")

    def line(self, text, stream):
        self.keep(text)
        if not text.startswith("PODCAST "): return
        rest = text[len("PODCAST "):]
        if stream == "err":
            self.refusal = base.capital(self.plain(rest)); return
        m = _LENGTH.match(rest)
        if m:
            fresh = float(m[2]) > 0
            self.io.length((float(m[2]) if fresh else float(m[1])) + STARTING)
            if not fresh: self.plan[0] = "cached_voice"               # too quick to say anything about the next one
            return
        m = _PART.match(rest)
        if m:
            self.names[m[1]] = base.base_name(m[3]); self.step(self.plan[0], "Listening to your recordings"); return
        m = _DOING.match(rest)
        if m:
            self.sub("%s %s" % ("Listening to" if m[1] == "listen" else "Getting the voice ready in", self.names.get(m[2], "a recording")), int(m[2]), int(m[3])); return
        if rest.startswith("join: "): self.step("join", "Putting the podcast together")
        elif rest.startswith("level: "): self.step("level", "Setting the loudness")
        elif rest.startswith("save: "): self.step("save", "Saving and checking the finished file")
        elif rest.startswith(("note: ", "problem: ")): self.note("warn", self.plain(rest.split(": ", 1)[1]), once=True)
        elif rest.startswith("both microphones"): self.note("info", base.capital(rest) + ".")
