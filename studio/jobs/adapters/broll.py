"""broll_find, broll_search and broll_apply: broll_find.py, broll_apply.py (docs/PICTURES_AND_MUSIC.md, "Jobs").
SPDX-License-Identifier: GPL-3.0-or-later

broll_find params:   edit, video (its name without .mp4), with_credit, share_alike
broll_search params: edit, video, t0, t1, line, words, libraries, with_credit, share_alike
broll_apply params:  edit, shapes, music

broll_find asks twice. First before the captions go to the person's AI: the engine only writes the question
(PASTE_broll.md), and the host sends it through the relay. The reply is planned by the engine's rules. Then the exact
search words are shown, and only a second yes starts the search. broll_search is that second half, with the person's
own words and no AI. The words that were shown are the words written to search.json: nothing in between can change them.
"""
import hashlib
import json
import math
import os
import re
import shutil
import time
import unicodedata

from . import base
from .. import protocol

_SEARCHING = re.compile(r'^searching (\w+) for (".*")$')
_FOUND = re.compile(r'^found (\d+) picture\(s\) for "(.*)" \((\d+)/(\d+)\)$')
_PLANNED = re.compile(r"^planned (\d+) moment\(s\)")
_TOTAL = re.compile(r"^total (\d+) moment\(s\), (\d+) picture\(s\)")
_FRAME = re.compile(r"^frame (\d+)/(\d+)\b")
ONLY_JSON = "\n\nReply with the JSON object only, with no words before or after it."
LIBRARIES = {"commons": "Wikimedia Commons", "loc": "the Library of Congress", "nasa": "NASA"}
MOST_WORDS, LONGEST = 4, 80                  # searches for one moment, letters in one search
QUESTION_ROOM = 6500                         # protocol.ask cuts the lists of a longer question, and words cut there would be searched unseen
SHAPE_NAMES = {base.WIDE: "the wide video", base.TALL: "the tall video"}
NEEDS_FFMPEG = ("Music needs FFmpeg, and it is not on this computer. Get the Studio's parts, or choose the FFmpeg folder in "
                "Settings, under Advanced.")


def good_words(text):
    """Search words that can be shown exactly as they are sent: not empty, not long, nothing that hides or turns the text."""
    return (isinstance(text, str) and 0 < len(text.strip()) <= LONGEST
            and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") and c not in "\u200c\u200d" for c in text))


def has_ffmpeg(tools):
    return bool(tools.get("ffmpeg") or shutil.which("ffmpeg"))


def video_name(text):
    """The video's name as the engines take it, without .mp4."""
    return text[:-4] if text.lower().endswith(".mp4") else text


def option(flag, value):
    """A name that starts with "-" would be read as an option of its own."""
    return ["%s=%s" % (flag, value)] if str(value).startswith("-") else [flag, value]


def sweep(edit):
    """Remove what a stopped engine left half written: *.part, and in their own folders *.making.mp4 (extras_common.making)
    and preview.making.wav. A finished video may have any of these words in its name. *.f32 is sound unpacked for the mix, some GB for a long video."""
    left = []
    for folder in ("", "_build", "broll", "broll/thumbs", "broll/media", "music", "music/work"):
        path = os.path.join(edit, *folder.split("/"))
        try: left += [os.path.join(path, n) for n in os.listdir(path) if n.endswith((".part", ".f32")) or
                       folder == "_build" and n.endswith(".making.mp4") or folder == "music" and n == "preview.making.wav"]
        except OSError: continue
    for attempt in range(4):                                 # Windows lets go of a killed program's files a moment later
        for path in left:
            try: os.remove(path)
            except OSError: pass
        left = [p for p in left if os.path.isfile(p)]
        if not left: return
        time.sleep(0.2)


def _is(path):
    try: s = os.stat(path)
    except OSError: return None
    return [s.st_size, s.st_mtime_ns]


def up_to_date(edit, name, variant="broll"):
    """Is <name>_<variant>.mp4 still what its source and the choices would give now? From the stamp the engine left."""
    was = base.read_json(os.path.join(edit, "_build", "%s_%s_extras.json" % (name, variant)))
    if not isinstance(was, dict) or not isinstance(was.get("from"), dict) or was.get("whole", True) is not True: return False
    try:
        source = os.stat(os.path.join(edit, name + ".mp4"))
        with open(os.path.join(edit, variant, "approved.json"), "rb") as f: choices = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return False
    for t in was.get("tracks") if isinstance(was.get("tracks"), list) else []:       # a track or its note was changed; one that is not there now was not
        if not isinstance(t, dict) or not isinstance(t.get("file"), str) or not os.path.isfile(t["file"]): continue
        if t.get("track") != _is(t["file"]) or t.get("note") != _is(os.path.splitext(t["file"])[0] + ".txt"): return False
    return (os.path.isfile(os.path.join(edit, "%s_%s.mp4" % (name, variant))) and was.get("approved_sha256") == choices
            and was["from"].get("size") == source.st_size and was["from"].get("mtime_ns") == source.st_mtime_ns)


def json_object(reply, key):
    """The JSON object inside an AI's reply that has a list named `key`, or None. A chat reply often has words
    or a code fence around the object; the engine needs the object alone."""
    text = (reply or "").strip()
    tries = [text]
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m: tries.append(m.group(1))
    if "{" in text and "}" in text: tries.append(text[text.index("{"):text.rindex("}") + 1])
    for t in tries:
        try: data = json.loads(t)
        except ValueError: continue
        if isinstance(data, dict) and isinstance(data.get(key), list): return data
    return None


def tokens_for(text, reply=2000):
    """About how many tokens a text is (the engines' own ratio: four tokens to three words), and room for the reply."""
    return int(math.ceil(len(text.split()) * 4 / 3 / 100.0) * 100) + reply


class FindBase(base.Adapter):
    """The two passes that broll_find and music_find share."""
    label, script, paste_name, folder_name = "", "", "", ""

    def no_ai(self):
        if (self.ai.get("provider") or "none") == "none" or not self.ai.get("relay_url"):
            self.failed("No AI is chosen, so nothing was sent and nothing was looked for. Pick an AI in Settings to use this.")
            return True
        return False

    def first_pass(self, args):
        """Run pass 1. -> the question's text, or None when the job has already ended."""
        code = self.io.engine(self.py(self.script, *args), self.line)
        paste = os.path.join(self.edit, self.folder_name, self.paste_name)
        said = any(t.strip().startswith(self.label + " nothing was sent. Paste ") for t in self.lines)
        if code != 0 or not said:
            self.artifact("log", self.engine_log())
            said = self.last_sentence(self.label)
            self.failed(base.sentence(said) if said and code != 0 and not self.crashed() else self.fault("getting the question ready"))
            return None
        try:
            with open(paste, "r", encoding="utf-8") as f: return f.read()
        except OSError:
            self.artifact("log", self.engine_log())
            self.failed("The question for your AI was not written, so nothing was sent.")
            return None

    def chat(self, text):
        """-> the reply, or None when the job has already ended."""
        try:
            return self.io.chat(text)
        except base.RelayError as e:
            self.failed(base.capital(str(e)) or "Your AI could not be reached.")
            return None


class Search(FindBase):
    """The search both picture kinds end with. It is never started without a yes to the words that are shown."""
    label, script, paste_name, folder_name = "BROLL", "broll_find.py", "PASTE_broll.md", "broll"

    def begin(self):
        self.edit, self.video = self.abs(self.params["edit"]), video_name(self.params["video"])
        self.count, self.totals, self.list_file, self.planned = [0, 0], None, None, None
        self.args = [self.edit] + option("--video", self.video)

    def refused(self, doing, code):
        self.artifact("log", self.engine_log())
        said = self.last_sentence("BROLL")
        self.failed(self.plain(base.sentence(said)) if said and code != 0 and not self.crashed() else self.fault(doing))

    def usable(self, moments):
        """The moments as they will be asked about and searched, and nothing else."""
        out = []
        for m in moments:
            if not isinstance(m, dict): continue
            given = [q for q in m.get("queries") or [] if isinstance(q, str)]
            words = list(dict.fromkeys(q.strip() for q in given if good_words(q)))[:MOST_WORDS]
            libraries = [x for x in LIBRARIES if x in (m.get("libraries") or [])]
            if words and libraries: out.append(dict(m, queries=words, libraries=libraries))
            else: self.note("warn", "One moment was left out: its search words cannot be used.")
        return out

    @staticmethod
    def question(moments):
        """The `send` question for a search: no AI is in it, so it has no size and no price."""
        sets = {tuple(m["libraries"]) for m in moments}
        used = [name for key, name in LIBRARIES.items() if any(key in s for s in sets)]
        words = ['"%s"%s' % (q, "" if len(sets) == 1 else " (%s)" % listed([LIBRARIES[x] for x in m["libraries"]]))
                 for m in moments for q in m["queries"]]
        return {"kind": "send", "search": True, "title": "Search for pictures?", "to": base.capital(listed(used)),
                "what": list(dict.fromkeys(words)), "not_sent": ["the video", "the sound", "the captions"],
                "most_tokens": None, "most_cost_usd": None, "cost_basis": "searching is free", "default": "no"}

    def search(self, moments, note=""):
        """Ask with the words shown, and search only after a yes. Ends the job. `note`: what the AI said to the person."""
        moments = self.usable(moments)
        whole = len(moments)
        while moments and len(json.dumps(self.question(moments), ensure_ascii=False)) > QUESTION_ROOM: moments = moments[:-1]
        if not moments: return self.failed("There are no search words that can be used, so nothing was searched.")
        if len(moments) < whole:
            self.note("warn", "Only the first %d moments fit in one search. The others were left out." % len(moments))
        if self.io.ask(self.question(moments)) != "yes":
            self.note("info", "Nothing was searched.")
            return self.done(dict({"sent": False}, **({"captions_sent": True} if self.kind in base.AI_KINDS else {})))

        from ...core.atomic import write_json
        path = os.path.join(self.edit, "broll", "search.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_json(path, {"version": 2, "video": self.video, "with_credit": bool(self.params.get("with_credit")),
                          "share_alike": bool(self.params.get("share_alike")), "note": note if isinstance(note, str) else "", "moments": moments}, keep_bak=False)
        self.count, self.lines = [0, len(moments)], []
        self.step("search", "Looking for pictures")
        code = self.io.engine(self.py(self.script, *self.args, "--search"), self.line)
        if code != 0 or not self.totals: return self.refused("looking for pictures", code)
        self.done({"list": self.rel(self.list_file or os.path.join(self.edit, "broll", "broll.json")), "moments": self.totals[0],
                   "pictures": self.totals[1], "warnings": list(self.warnings)})

    def line(self, text, stream):
        self.keep(text)
        if stream == "err" or not text.startswith("BROLL "): return
        rest = text[6:].strip()
        if rest.startswith("left out the moment"):
            self.note("info", rest); return
        if rest.startswith("problem: "):
            self.note("warn", base.capital(self.plain(rest[9:])), once=True); return
        if rest.startswith("note: "):
            self.note("info", self.plain(rest[6:]), once=True); return
        if rest.startswith("wrote "):
            self.list_file = rest[6:].strip(); return
        m = _PLANNED.match(rest)
        if m: self.planned = int(m.group(1)); return
        m = _SEARCHING.match(rest)
        if m: self.sub("Searching %s for %s" % (LIBRARIES.get(m.group(1), m.group(1)), m.group(2)), *self.count); return
        m = _FOUND.match(rest)
        if m:
            self.count = [int(m.group(3)), int(m.group(4))]
            self.sub("%s: %s" % (m.group(2), "1 picture" if m.group(1) == "1" else m.group(1) + " pictures"), *self.count); return
        m = _TOTAL.match(rest)
        if m: self.totals = (int(m.group(1)), int(m.group(2)))


def listed(names):
    """["a", "b", "c"] -> "a, b and c" """
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


class BrollFind(Search):
    kind = "broll_find"

    def run(self):
        if self.no_ai(): return
        self.begin()
        try: self.find()
        finally: sweep(self.edit)

    def find(self):
        self.plan = ["ask", "search"]
        text = self.first_pass([*self.args, "--ai", "manual"])
        if text is None: return
        question = base.send_question(self.ai, ["the captions, about %d words" % len(text.split())], tokens_for(text))
        if self.io.ask(question) != "yes":
            self.note("info", "Nothing was sent.")
            return self.done({"sent": False})

        self.step("ask", "Asking your AI where pictures would help")
        data = None
        for attempt in (text, text + ONLY_JSON):                  # a reply that is not the object is asked for once more
            reply = self.chat(attempt)
            if reply is None: return
            data = json_object(reply, "moments")
            if data: break
        if not data:
            return self.failed("Your AI did not give a list of moments, so no pictures were looked for. Nothing was changed.")
        folder = os.path.join(self.edit, "broll")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "moments.json"), "w", encoding="utf-8") as f: json.dump(data, f, indent=1)

        self.lines = []
        credit = [flag for key, flag in (("with_credit", "--with-credit"), ("share_alike", "--share-alike")) if self.params.get(key)]
        code = self.io.engine(self.py(self.script, *self.args, "--plan", *credit), self.line)
        if code != 0 or self.planned is None: return self.refused("planning the search", code)
        if not self.planned:
            self.note("info", "Your AI found no moment where a picture would help. Nothing was searched.")
            return self.done({"list": self.rel(os.path.join(folder, "broll.json")), "moments": 0, "pictures": 0, "warnings": list(self.warnings)})
        plan = base.read_json(os.path.join(folder, "search.json"))
        if not isinstance(plan, dict) or not isinstance(plan.get("moments"), list): return self.refused("planning the search", 0)
        self.search(plan["moments"], plan.get("note"))


class BrollSearch(Search):
    kind = "broll_search"

    def run(self):
        self.begin()
        p, self.plan = self.params, ["search"]
        words = [str(q).strip() for q in p["words"]]
        try:
            self.search([{"t0": round(float(p["t0"]), 3), "t1": round(float(p["t1"]), 3), "line": protocol.one_line(p.get("line") or "")[:300],
                          "show": ", ".join(words)[:300], "queries": words, "libraries": list(p["libraries"])}])
        finally: sweep(self.edit)


class ExtrasApply(base.Adapter):
    """Pictures and music on finished videos: one shape after the other, one step for each part. A shape that failed
    does not hide one that was made: what was made is the result, and the failure is said as a warning."""
    ADDING = {"pictures": "Adding your pictures to %s", "music": "Adding your music to %s"}
    TAGS = {"pictures": ("BROLL", "broll_apply.py"), "music": ("MUSIC", "music_apply.py")}

    def begin(self):
        """-> {shape: the plain video's name}"""
        from ...project.scan import videos_in
        self.edit = self.abs(self.params["edit"])
        self.shapes = [s for s in (base.WIDE, base.TALL) if s in self.params["shapes"]]
        self.made, self.variants, self.failures = {}, {}, []
        found = videos_in(os.path.dirname(self.edit), os.path.basename(self.edit))[0]
        return {s: base.base_name(found[s]["file"])[:-4] for s in self.shapes if s in found}

    def part(self, what, shape, name, new_name, *more):
        """Lay one part on one shape. -> True, or False with the reason kept in self.failures."""
        self.label, script = self.TAGS[what]
        self.lines, self.video, self.shape = [], None, shape
        self.step("%s_%s" % (what, shape), self.ADDING[what] % SHAPE_NAMES[shape])
        code = self.io.engine(self.py(script, self.edit, *option("--video", name), *more), self.line)
        made = os.path.join(self.edit, new_name + ".mp4")
        if code == 0 and self.video and base.base_name(self.video) == new_name + ".mp4" and os.path.isfile(made):
            self.video = made
            return True
        said = self.last_sentence(self.label)
        m = re.match(r"^\w+ (.+)\. The reason is in (.+)$", said)
        if m: self.artifact("log", m.group(2).strip())
        else: self.artifact("log", self.engine_log())
        if code == 0 or not said or self.crashed(): why = self.fault("making the new video")
        elif m: why = base.capital(self.plain(m.group(1))) + ". The details are in the log."
        else: why = base.capital(self.plain(base.sentence(said)))
        self.failures.append((shape, what, why))
        return False

    def keep_video(self, shape, variant):
        self.made[shape], self.variants[shape] = self.rel(self.video), variant
        self.artifact("video_" + shape, self.video)
        credits = self.video[:-4] + "_CREDITS.txt"
        if os.path.isfile(credits): self.artifact("credits", credits)

    def length(self, name):
        """The estimate needs to know how long the video is."""
        for file, key in ((os.path.join(self.edit, name + "_QA.json"), "length"), (os.path.join(self.edit, "_build", name + "_segs.json"), "total")):
            seconds = (base.read_json(file) or {}).get(key)
            if type(seconds) in (int, float) and seconds > 0: return self.io.length(float(seconds))

    def missing(self, shape):
        self.failures.append((shape, "pictures", "%s is not in this version." % base.capital(SHAPE_NAMES[shape])))

    def finish(self, variant):
        """What was made is the result; every shape that was not made is said. `variant` is what was asked for; a shape
        can have come out with less, so "variants" says it for each."""
        reasons = list(dict.fromkeys(why for _, _, why in self.failures))
        if not self.made:
            if len(reasons) == 1: return self.failed(reasons[0])
            return self.failed(" ".join("%s: %s" % (base.capital(SHAPE_NAMES[s]), why) for s, _, why in self.failures))
        for shape, what, why in self.failures:
            half = what == "music" and self.kind == "broll_apply"            # its pictures version was made, and stays
            self.note("warn", ("The music could not be added to %s, only the pictures. %s" % (SHAPE_NAMES[shape], why)) if half
                      else "%s was not made. %s" % (base.capital(SHAPE_NAMES[shape]), re.sub(r"^The video was not made\. ", "", why)))
        if variant not in self.variants.values(): variant = next(iter(self.variants.values()))
        self.done({"videos": self.made, "variant": variant, "variants": self.variants, "warnings": list(self.warnings)})

    def warn(self, text):
        text = base.capital(self.plain(text))
        self.note("warn", "%s: %s" % (base.capital(SHAPE_NAMES[self.shape]), text) if len(self.shapes) > 1 else text, once=True)

    def line(self, text, stream):
        self.keep(text)
        if stream == "err" or not text.startswith(self.label + " "): return
        rest = text[len(self.label) + 1:].strip()
        m = _FRAME.match(rest)
        if m:
            done, total = int(m.group(1)), int(m.group(2))
            self.io.frame_progress(done, total)
            self.sub("{:,} of {:,} frames".format(done, total), done, total); return
        if rest.startswith("check WARN "): self.warn(rest[11:]); return
        if rest.startswith("not measured: "): self.warn("Not measured: " + rest[14:]); return
        if rest.startswith(("left out ", "refused ")):
            self.note("warn", base.capital(self.plain(rest)), once=True); return        # the same picture or track in both shapes: said once
        if rest.startswith("the finished sound is "): self.note("info", base.capital(rest)); return
        if rest.startswith("wrote "): self.video = rest[6:].strip(); return
        if rest.startswith("downloading "):
            m = re.match(r'^downloading (".*") from (.+)$', rest)
            self.sub("Fetching %s from %s" % (m.group(1), LIBRARIES.get(m.group(2), m.group(2))) if m else base.capital(rest)); return
        if rest.startswith("laying "): self.sub("Making the new video")


class BrollApply(ExtrasApply):
    kind = "broll_apply"

    def run(self):
        names, music = self.begin(), bool(self.params.get("music"))
        sound = music and has_ffmpeg(self.tools)
        self.plan = [part + "_" + s for s in self.shapes if s in names for part in (["pictures", "music"] if sound else ["pictures"])]
        try:
            for shape in self.shapes:
                if shape not in names:
                    self.missing(shape); continue
                name = names[shape]
                self.length(name)
                if not self.part("pictures", shape, name, name + "_broll"): continue
                pictures = self.video
                if sound and self.part("music", shape, name, name + "_broll_music", "--on", name + "_broll"): self.keep_video(shape, "broll_music"); continue
                self.video = pictures                         # good on its own, also when its music failed
                self.keep_video(shape, "broll")
        finally: sweep(self.edit)
        if music and not sound and self.made: self.note("warn", "Your pictures are in, but there is no music. " + NEEDS_FFMPEG)
        self.finish("broll_music" if music else "broll")
