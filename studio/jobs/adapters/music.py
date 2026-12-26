"""music_list, music_find, music_preview and music_apply: music_find.py, music_apply.py (docs/PICTURES_AND_MUSIC.md, "Jobs").
SPDX-License-Identifier: GPL-3.0-or-later

music_list params:    edit, folder (the music folder, optional)
music_find params:    edit, video, folder (optional); or make_folder: true (and folder), the job behind "Make its folders"
music_preview params: edit, video, t0, t1
music_apply params:   edit, shapes, pictures

music_find is two passes: pass 1 with `--ai manual` writes PASTE_music.md and sends nothing; after a yes the host sends
that text through the relay, saves the reply as music/reply_from_app.txt, and pass 2 reads it with `--reply`.
All but the folders need FFmpeg, and say so before anything starts.
"""
import os
import re

from . import base
from .broll import NEEDS_FFMPEG, ExtrasApply, FindBase, has_ffmpeg, option, sweep, tokens_for, up_to_date, video_name

_CUE = re.compile(r"^MUSIC \d+:[\d.]+ to \d+:[\d.]+  (.+?), -?[\d.]+ (?:dB|LU) (?:under|below) the voice: ")
_LISTENING = re.compile(r"^listening to (.+) \((\d+)/(\d+)\)$")
_LISTED = re.compile(r"^listed (\d+) track\(s\), (\d+) usable")
_TOTAL = re.compile(r"^MUSIC (\d+) suggestion\(s\)\.")


class MusicFind(FindBase):
    kind = "music_find"
    label, script, paste_name, folder_name = "MUSIC", "music_find.py", "PASTE_music.md", "music"

    def run(self):
        p = self.params
        self.passno, self.total, self.folder_ready = 1, None, None
        folder = ["--folder", self.abs(p["folder"])] if p.get("folder") else []
        if p.get("make_folder"):
            self.plan = ["folder"]
            self.step("folder", "Making the music folders")
            code = self.io.engine(self.py("music_find.py", "--make-folder", *folder), self.line)
            if code != 0 or not self.folder_ready:
                self.artifact("log", self.engine_log())
                said = self.last_sentence("MUSIC")
                return self.failed(base.sentence(said) if said and code != 0 and not self.crashed() else self.fault("making the music folders"))
            return self.done({"folder": base.slashes(self.folder_ready)})
        if self.no_ai(): return
        if not has_ffmpeg(self.tools): return self.failed(NEEDS_FFMPEG)
        self.edit = self.abs(p.get("edit") or "")
        self.plan = ["ask", "choose"]
        args = [self.edit] + option("--video", video_name(p["video"])) + folder + (["--free"] if p.get("free") else []) + ["--ai", "manual"]
        text = self.first_pass(args)
        if text is None: return
        tracks = [] if "\n(none yet)\n" in text else ["the names, moods and lengths of your music tracks"]
        question = base.send_question(self.ai, ["the captions"] + tracks, tokens_for(text),
                                      not_sent=["the video", "the sound", "the music itself"])
        if self.io.ask(question) != "yes":
            self.note("info", "Nothing was sent.")
            return self.done({"sent": False})

        self.step("ask", "Asking your AI what music fits")
        reply = self.chat(text)
        if reply is None: return
        saved = os.path.join(self.edit, "music", "reply_from_app.txt")
        os.makedirs(os.path.dirname(saved), exist_ok=True)
        with open(saved, "w", encoding="utf-8") as f: f.write(reply)

        self.passno, self.lines = 2, []
        self.step("choose", "Choosing music")
        code = self.io.engine(self.py("music_find.py", *args, "--reply", saved), self.line)
        if code != 0 or self.total is None:
            self.artifact("log", self.engine_log())
            said = self.last_sentence("MUSIC")
            return self.failed(base.sentence(said) if said and code != 0 and not self.crashed() else self.fault("choosing music"))
        self.done({"list": self.rel(os.path.join(self.edit, "music", "music.json")), "suggestions": self.total})

    def line(self, text, stream):
        self.keep(text)
        if stream == "err" or not text.startswith("MUSIC "): return
        rest = text[6:]
        if rest.startswith("refused "):
            self.note("warn", rest, once=True); return              # said again in pass 2: shown once
        if rest.startswith("the folder is ready: "):
            self.folder_ready = rest[len("the folder is ready: "):].strip(); return
        m = _LISTENING.match(rest)
        if m: self.sub("Listening to " + m.group(1), int(m.group(2)), int(m.group(3))); return
        if self.passno != 2: return
        if rest.startswith("left out the suggestion"):
            self.note("info", rest); return
        m = _CUE.match(text)
        if m:
            self.sub(m.group(1)); return
        m = _TOTAL.match(text)
        if m: self.total = int(m.group(1))


class MusicList(base.Adapter):
    kind = "music_list"

    def run(self):
        if not has_ffmpeg(self.tools): return self.failed(NEEDS_FFMPEG)
        self.edit, self.plan, self.totals = self.abs(self.params["edit"]), ["listen"], None
        folder = ["--folder", self.abs(self.params["folder"])] if self.params.get("folder") else []
        self.step("listen", "Listening to your music")
        try: code = self.io.engine(self.py("music_find.py", self.edit, "--list", *folder), self.line)
        finally: sweep(self.edit)
        if code != 0 or not self.totals:
            self.artifact("log", self.engine_log())
            said = self.last_sentence("MUSIC")
            return self.failed(base.sentence(said) if said and code != 0 and not self.crashed() else self.fault("listening to your music"))
        self.done({"list": self.rel(os.path.join(self.edit, "music", "tracks.json")), "tracks": self.totals[0], "usable": self.totals[1]})

    def line(self, text, stream):
        self.keep(text)
        if stream == "err" or not text.startswith("MUSIC "): return
        rest = text[6:].strip()
        m = _LISTENING.match(rest)
        if m: self.sub(m.group(1), int(m.group(2)), int(m.group(3))); return
        m = _LISTED.match(rest)
        if m: self.totals = (int(m.group(1)), int(m.group(2))); return
        if rest.startswith("refused "): self.note("info", base.capital(rest), once=True)       # the page shows each reason beside its track


class MusicPreview(base.Adapter):
    kind = "music_preview"

    def run(self):
        if not has_ffmpeg(self.tools): return self.failed(NEEDS_FFMPEG)
        p = self.params
        self.edit, self.plan, self.wrote = self.abs(p["edit"]), ["preview"], False
        sound = os.path.join(self.edit, "music", "preview.wav")
        made = os.path.join(self.edit, "music", "preview.making.wav")       # the one before may be playing: it stays until this one is whole
        os.makedirs(os.path.dirname(sound), exist_ok=True)
        self.step("preview", "Mixing a few seconds to listen to")
        try:
            code = self.io.engine(self.py("music_apply.py", self.edit, *option("--video", video_name(p["video"])), "--preview",
                                          "%.3f" % p["t0"], "%.3f" % p["t1"], "--out", made), self.line)
            if code != 0 or not self.wrote or not os.path.isfile(made):
                self.artifact("log", self.engine_log())
                said = self.last_sentence("MUSIC")
                return self.failed(self.plain(base.sentence(said)) if said and code != 0 and not self.crashed() else self.fault("mixing the sound"))
            try: os.replace(made, sound)
            except OSError: return self.failed("The sound before this one is still playing. Stop it, then try again.")
        finally: sweep(self.edit)
        self.done({"sound": self.rel(sound)})

    def line(self, text, stream):
        self.keep(text)
        if stream == "err" or not text.startswith("MUSIC "): return
        rest = text[6:].strip()
        if rest.startswith("wrote "): self.wrote = True
        elif rest.startswith(("refused ", "check WARN ", "not measured: ")):
            self.note("warn", base.capital(self.plain(rest.replace("check WARN ", "", 1))), once=True)


class MusicApply(ExtrasApply):
    kind = "music_apply"

    def run(self):
        if not has_ffmpeg(self.tools): return self.failed(NEEDS_FFMPEG)
        names, pictures = self.begin(), bool(self.params.get("pictures"))
        variant = "broll_music" if pictures else "music"
        first = {s for s in names if pictures and not up_to_date(self.edit, names[s])}
        self.plan = [part + "_" + s for s in self.shapes if s in names for part in (["pictures", "music"] if s in first else ["music"])]
        try:
            for shape in self.shapes:
                if shape not in names:
                    self.missing(shape); continue
                name = names[shape]
                under = name + "_broll" if pictures else name
                self.length(name)
                if shape in first and not self.part("pictures", shape, name, under): continue
                if self.part("music", shape, name, under + "_music", *(["--on", under] if pictures else [])): self.keep_video(shape, variant)
        finally: sweep(self.edit)
        self.finish(variant)
