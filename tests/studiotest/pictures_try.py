"""Puts pictures and music on a video on StudioTest, through the pages, without a mouse. SPDX-License-Identifier: GPL-3.0-or-later

    files\\python\\python.exe -I pictures_try.py --app <folder with studio\\> --clip short.mp4 --out results

It uses drive.py, which lies beside this file, and the parts the installed Studio has fetched. The search is a real one:
the words "steam train", "moon" and "bridge" go to Wikimedia Commons, NASA and the Library of Congress.
1. A project with one finished version, wide and tall, 12 seconds, cut from the clip. No words are looked for, so it is quick.
2. Pictures: one search in each library, a picture from each, one behind the speaker, one full, one small. Then the video.
3. Music: a folder with a made-up tune, whole talk, a piece to listen to, then the video with both.
4. The export with its credits, and a credits file and a video that another program holds.

With --searches it stops after the searches, and fetches the first picture of each library in full (about three minutes).

report.json and the pictures hold the answers; it is written after every step. The exit code is 0 when all went well.
"""
import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drive  # noqa: E402

Failed = drive.Failed
STEM, LONG, FPS = "Talk_take_01", 12, 30
LINES = ["The first line of this talk", "speaks of an old train", "and then of the moon", "and at the end of a bridge"]
SEARCHES = (("nasa", "moon", "circle"), ("commons", "steam train", "corner"), ("loc", "bridge", "full"))


def tune(path, seconds=8):
    with wave.open(path, "wb") as f:
        f.setnchannels(2); f.setsampwidth(2); f.setframerate(44100)
        f.writeframes(b"".join(struct.pack("<hh", v, v) for v in (int(6000 * math.sin(i * (.031 if i // 22050 % 2 else .047))) for i in range(44100 * seconds))))


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        if isinstance(data, str): f.write(data)
        else: json.dump(data, f, indent=1)


def version(folder, clip, tools):
    """edit_v001, laid out the way the video maker leaves one"""
    edit = os.path.join(folder, "edit_v001"); build = os.path.join(edit, "_build"); os.makedirs(build)
    quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    ff = lambda *a: subprocess.run([tools["ffmpeg"], "-v", "error", "-y", *a], check=True, stdin=subprocess.DEVNULL, **quiet)
    cues = [{"t0": .3 + 3 * i, "t1": 2.9 + 3 * i, "lines": [text], "take": .3 + 3 * i} for i, text in enumerate(LINES)]
    source = ["-stream_loop", "-1", "-i", clip, "-t", str(LONG)]
    for shape, look, size in (("16x9", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080", [1920, 1080]),
                              ("9x16", "scale=-2:1920,crop=1080:1920", [1080, 1920])):
        name = "%s_%s" % (STEM, shape); voice = os.path.join(build, name + "_voice_final.wav")
        ff(*source, "-vf", look + ",fps=%d,format=yuv420p" % FPS, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-c:a", "aac", "-b:a", "160k",
           "-ac", "2", "-frames:v", str(LONG * FPS), os.path.join(edit, name + ".mp4"))
        ff(*source, "-vn", "-ac", "1", "-ar", "48000", voice)
        take = os.path.join(folder, "takes", STEM + ".mp4")
        write(os.path.join(build, name + "_segs.json"), {
            "version": 2, "shape": shape, "rate": [FPS, 1], "fps": float(FPS), "frame": size, "total_frames": LONG * FPS, "start": 0.0, "total": LONG, "plan": None, "inputs": [],
            "parts": [{"id": "p000", "kind": "take", "src": take, "graded": None, "in": 0, "n": LONG * FPS, "src_fps": float(FPS), "rec": 0, "frames": LONG * FPS, "size": "wide",
                       "scale": 1.0, "cx": size[0] / 2, "cy": size[1] / 2, "W": size[0], "H": size[1], "soft": None, "color": None}],
            "segs": [["take", 0.0, float(LONG), None, None, 0.0]], "soft": [], "voice": voice, "voice_raw": voice,
            "sound": {"rate": 48000, "pieces": [{"kind": "take", "src": take, "s0": 0.0, "s1": float(LONG), "at": 0, "n": LONG * 48000, "gain_db": 0.0, "eq": [], "lead": 0, "tail": 0}],
                      "voice_final": voice, "voice_kind": "made"},
            "captions": {"cues": cues, "burned": shape == "9x16"}, "vignette": None, "fade_out": 0, "rendered": True, "notes": []})
        write(os.path.join(edit, name + "_QA.json"), {"fails": 0, "warns": 0, "length": LONG, "results": []})
    write(os.path.join(build, STEM + "_9x16_cues.json"), [[c["t0"], c["t1"], c["lines"]] for c in cues])
    at = lambda t: "00:00:%02d,%03d" % (int(t), round(t % 1 * 1000))
    write(os.path.join(edit, STEM + "_16x9.srt"), "\n".join("%d\n%s --> %s\n%s\n" % (i + 1, at(c["t0"]), at(c["t1"]), c["lines"][0]) for i, c in enumerate(cues)))
    shutil.copyfile(os.path.join(edit, STEM + "_16x9.mp4"), os.path.join(folder, "takes", STEM + ".mp4"))


class Extras(drive.Drive):
    only_searches = False

    def walk(self):
        yield from self.first_run()
        self.tools = {k: v for k, v in self.win.services.setup.tools().items() if v}
        self.report["tools"] = sorted(self.tools)
        self.tools.setdefault("ffprobe", os.path.join(os.path.dirname(self.tools["ffmpeg"]), "ffprobe" + os.path.splitext(self.tools["ffmpeg"])[1]))      # they always lie together
        yield from self.project()
        yield from self.add_pictures()
        if self.only_searches: return
        yield from self.add_music()
        self.export()
        self.held()

    def fits(self, page, name):
        """Is anything wider than the window, or a button's text wider than the button?"""
        from PySide6.QtWidgets import QPushButton, QScrollArea
        area = page.parent()
        while area is not None and not isinstance(area, QScrollArea): area = area.parent()
        cut = [b.text() for b in page.findChildren(QPushButton) if b.isVisible() and b.text() and b.width() < b.sizeHint().width() - 2]
        self.report["pages"][name] = {"too_wide_by": area.horizontalScrollBar().maximum() if area else None, "cut": cut}
        cards = [(c, c.geometry()) for c in self.cards(page)]
        over = [a.candidate["title"] for i, (a, one) in enumerate(cards) for b, two in cards[:i] if one.intersects(two)]
        out = [c.candidate["title"] for c, at in cards if at.right() >= c.parentWidget().width()]
        self.report["pages"][name].update(cards=len(cards), over_each_other=over, over_the_edge=out)
        if over or out: self.report.setdefault("wrong", []).append(name + ": the cards do not fit")

    def views(self, page, name):
        """The page in a small window, from top to bottom"""
        from PySide6.QtCore import Qt
        win = self.win; whole, state = win.size(), win.windowState()
        win.setWindowState(Qt.WindowState.WindowNoState); win.resize(1024, 690)
        yield "the small window", iter([False] * 5 + [True]).__next__, 10
        self.fits(page, name)
        from PySide6.QtWidgets import QScrollArea
        area = page.parent()
        while area is not None and not isinstance(area, QScrollArea): area = area.parent()
        bar = area.verticalScrollBar(); was, spot = bar.value(), 0
        for n in range(6):
            bar.setValue(spot)
            yield "the page to settle", iter([False, False, True]).__next__, 10
            self.picture("%s small %d" % (name, n + 1))
            if spot >= bar.maximum(): break
            spot += area.viewport().height() - 40
        bar.setValue(was); win.resize(whole); win.setWindowState(state)
        yield "the window", iter([False, False, True]).__next__, 10

    def project(self):
        from studio.project.store import Project
        p = Project.create(time.strftime("Föhn & try %H%M%S"), self.win.services.projects_dir())
        version(p.folder, os.path.abspath(self.o.clip), self.tools)
        p.refresh(); p.record_edit("edit_v001", "try", "done", "takes/" + STEM + ".mp4", {"shapes": ["16x9", "9x16"]})
        self.p, self.edit = p, p.path("edit_v001")
        self.win.set_project(p, "edit"); self.room = self.win.rooms["edit"]; self.room.show_done("edit_v001")
        yield "the version", lambda: self.room.to_pictures.isVisible() and self.room.to_pictures.isEnabled(), 30
        self.done("a version to work on")

    def job(self, page, words, act, seconds=drive.HOUR, wanted="done"):
        """Presses, says yes to what is asked, and waits for the end. -> the result"""
        services, view = self.win.services, page.view
        jobs, start = [], services.start_job
        services.start_job = lambda *a, **k: jobs.append(start(*a, **k)) or jobs[-1]
        try:
            act()
            yield words + " to start", lambda: bool(jobs), 60
        finally: services.start_job = start
        job, began, told, steps, ended, asked, beats = jobs[0], time.monotonic(), [], [], [], [], []
        job.note.connect(lambda *what: told.append([str(x) for x in what]))
        job.step.connect(lambda n, total, text: steps.append([round(time.monotonic() - began, 1), n, total, text]))
        job.finished.connect(lambda status, reason, result: ended.append((status, reason, result)))

        def over():
            panel = view.ask
            if panel.is_open() and panel.ask_id not in asked:
                asked.append(panel.ask_id); beats.append(0)
            if beats:                                                              # a moment for the window to lay itself out
                beats[0] += 1
                if beats[0] == 3: beats.clear(); self.picture(words + " asks"); self.press(panel.buttons["yes"])
            return bool(ended)
        yield words, over, seconds
        status, reason, result = ended[0]
        self.logs()
        yield "the page to show it", iter([False, False, True]).__next__, 10
        self.done(words, ended=[status, reason], result=result, steps=steps, notes=told, questions=len(asked))
        if status != wanted: raise Failed("%s: %s, %s" % (words, status, reason))
        return result

    def add_pictures(self):
        self.press(self.room.to_pictures); page = self.room.pictures
        yield "the Pictures page", page.isVisible, 30
        yield from self.views(page, "pictures")
        found, spare, empty = {}, [], []
        for i, (library, words, layout) in enumerate(SEARCHES):
            page._go_to(page.lines[i + 1].t0, page.lines[i + 1].t1)
            for key, box in page.boxes.items():
                if box.isChecked() != (key == library): box.click()
            if not page.credit.isChecked(): page.credit.click()
            page.words.setText(words); page._typed()
            yield "Search to wake", page.search_btn.isEnabled, 30
            result = yield from self.job(page, "search in " + library, lambda: self.press(page.search_btn), 600)
            cards = self.cards(page)
            found[library] = [{k: c.candidate.get(k) for k in ("title", "by", "licence", "w", "h", "page")} for c in cards]
            self.report["found"] = found; self.report.setdefault("answers", {})[library] = result; self.save()
            free = next((c for c in cards if c.use.isEnabled()), None)
            spare += [c.candidate for c in cards if c.use.isEnabled()][1:]
            if free is None: empty.append((i, library, layout)); self.report["empty"] = [e[1] for e in empty]; continue
            if i == 0 or self.only_searches: yield from self.views(page, "results of " + library)
            if self.only_searches: self.fetch(library, free.candidate); continue
            page.use(free.candidate)
            yield "the look", page.layout_seg.isVisible, 30
            self.press(page.layout_seg.buttons[layout])
            yield "the layout", lambda: page.row and page.row["layout"] == layout, 10
            yield "the preview", iter([False] * 15 + [True]).__next__, 10
            self.done("chosen from " + library, title=free.candidate["title"])
        if self.only_searches: return
        if not page.choices.approved: raise Failed("no library had a picture to use")
        for (i, library, layout), candidate in zip(empty, spare):              # every layout is tried, whichever library answered
            page._go_to(page.lines[i + 1].t0, page.lines[i + 1].t1)
            page.use(candidate)
            yield "the look", page.layout_seg.isVisible, 30
            self.press(page.layout_seg.buttons[layout])
            yield "the layout", lambda: page.row and page.row["layout"] == layout, 10
            self.done("instead of one from " + library, title=candidate["title"])
        yield from self.views(page, "a picture chosen")
        yield "Make to wake", page.make.isEnabled, 30
        yield from self.job(page, "the video with pictures", lambda: self.press(page.make), drive.HOUR)
        yield "the finished page", lambda: self.room.stack.currentWidget() is self.room.done, 60
        self.look("broll")

    def fetch(self, library, candidate):
        """The large picture, asked for the way the video maker does: its license is read again first."""
        quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        given, to = os.path.join(self.o.out, "chosen-%s.json" % library), os.path.join(self.o.out, "full-%s" % library)
        write(given, candidate)
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import broll_find as F; "
                "got, why, now = F.fetch_picture(json.load(open(sys.argv[2], encoding='utf-8')), sys.argv[3]); print(json.dumps([bool(got), why, now], default=str))")
        r = subprocess.run([self.tools["python"], "-B", "-c", code, self.tools["engines"], given, to], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=300, **quiet)
        self.done("the large picture of " + library, out=r.stdout[-3000:], error=r.stderr[-1500:], size=os.path.getsize(to) if os.path.isfile(to) else 0)

    def logs(self):
        """What the engines wrote: which server gave which answer, among other things"""
        for at, _, names in os.walk(self.p.folder):
            for name in names:
                if name in ("engine.log", "events.log"): shutil.copyfile(os.path.join(at, name), os.path.join(self.o.out, "%s-%s" % (os.path.basename(at), name)))

    def cards(self, page):
        from PySide6.QtWidgets import QWidget
        return [c for c in page.findChildren(QWidget) if hasattr(c, "candidate") and hasattr(c, "use") and c.isVisible()]

    def look(self, variant):
        """Stills of the made videos, their account and their credits, into the results"""
        quiet = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        made = {}
        for shape in ("16x9", "9x16"):
            base = "%s_%s_%s" % (STEM, shape, variant); video = os.path.join(self.edit, base + ".mp4")
            if not os.path.isfile(video): raise Failed("this video is not there: " + base)
            for t in (4.5, 7.5, 10.5):
                subprocess.run([self.tools["ffmpeg"], "-v", "error", "-y", "-ss", str(t), "-i", video, "-frames:v", "1", "-vf", "scale=-2:540",
                                os.path.join(self.o.out, "%s_%04.1f.jpg" % (base, t))], check=True, stdin=subprocess.DEVNULL, **quiet)
            loud = subprocess.run([self.tools["ffmpeg"], "-hide_banner", "-nostats", "-i", video, "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, stdin=subprocess.DEVNULL, **quiet)
            said = loud.stderr.decode("utf-8", "replace").rpartition("Summary:")[2].split()
            frames = subprocess.run([self.tools["ffprobe"], "-v", "error", "-count_packets", "-select_streams", "v", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", video],
                                    capture_output=True, stdin=subprocess.DEVNULL, **quiet).stdout.decode().strip()
            made[shape] = {"frames": frames, "wanted": LONG * FPS, "loud": " ".join(said), "accepted": (self.p.edit("edit_v001").get("accepted") or {}).get(shape)}
            for end in ("_CREDITS.txt", "_check.json"): shutil.copyfile(os.path.join(self.edit, base + end), os.path.join(self.o.out, base + end))
            if frames.strip(",") != str(LONG * FPS): raise Failed("%s has %s pictures, not %d" % (base, frames, LONG * FPS))
        self.done("looked at " + variant, made=made)

    def add_music(self):
        folder = os.path.join(self.o.out, "Video Music"); os.makedirs(os.path.join(folder, "calm"))
        tune(os.path.join(folder, "calm", "Made & up.wav")); write(os.path.join(folder, "calm", "Made & up.txt"), "source: made for this test\nlicense: My own work\ncredit:\n")
        settings = self.win.services.settings; self.before["music.folder"] = settings.get("music.folder"); settings.set("music.folder", folder)
        page = self.room.music
        self.press(self.room.to_music)
        yield "the Music page", lambda: page.isVisible() and page.look.isVisible(), 30
        yield from self.job(page, "looking in the music folder", lambda: self.press(page.look), 600)
        yield "the tracks", page.adders["whole"].isEnabled, 30
        self.press(page.adders["whole"])
        yield "a card", lambda: len(page.cards) == 1, 10
        yield from self.views(page, "music")
        yield from self.job(page, "a piece to listen to", lambda: page.hear(page.cards[0]), 600)
        page.sound.stop() if hasattr(page, "sound") else None
        if not page.with_pictures.isChecked(): page.with_pictures.click()
        yield "Make to wake", page.make.isEnabled, 30
        yield from self.job(page, "the video with music", lambda: self.press(page.make), drive.HOUR)
        self.look("broll_music")

    def export(self):
        from studio.project import finished, states
        made = {}
        for shape in ("16x9", "9x16"):
            entry = finished.this_is_the_one(self.p, shape, tools=self.tools)
            made[shape] = dict(entry, status=states.finished_status(self.p.folder, self.p.data, shape))
            if made[shape]["status"] != "ready" or not entry["credits"]: raise Failed("the export of %s: %s" % (shape, made[shape]))
        self.done("exported", made=made)

    def held(self):
        """What Windows really says about a file that another program has open"""
        sys.path.insert(0, self.tools["engines"])
        try:
            import extras_common as X
            edit = os.path.join(self.o.out, "held"); os.makedirs(os.path.join(edit, "broll")); os.makedirs(os.path.join(edit, "_build"))
            write(os.path.join(edit, "broll", "approved.json"), "{}"); write(os.path.join(edit, "t_16x9.mp4"), "source")
            final = os.path.join(edit, "t_16x9_broll.mp4"); was = X.stamp(os.path.join(edit, "t_16x9.mp4"), os.path.join(edit, "broll", "approved.json"))

            def make(text):
                tmp = X.making(edit, "t_16x9_broll"); write(tmp, text)
                return X.finish("BROLL", edit, "t_16x9", "t_16x9_broll", tmp, final, was, [], [], [], (), ("pictures", []))
            fresh = lambda: X.up_to_date(edit, "t_16x9", "broll")
            answers = {"first": bool(make("one")) and fresh()}
            with open(os.path.join(edit, "t_16x9_broll_CREDITS.txt"), "rb"): answers["credits held"] = make("two") is None and not fresh()
            answers["credits free again"] = bool(make("three")) and fresh()
            with open(final, "rb"):
                try: make("four"); answers["video held"] = "it was replaced"
                except SystemExit as e: answers["video held"] = str(e)
            with open(final, encoding="utf-8") as f: answers["the video that stayed"] = f.read()
            answers["left over"] = [n for n in os.listdir(edit) if "making" in n]
        finally: sys.path.remove(self.tools["engines"])
        self.done("held files", answers=answers)
        if os.name == "nt" and not (answers["first"] and answers["credits held"] and answers["credits free again"] and "open in another program" in answers["video held"]
                                    and answers["the video that stayed"] == "three" and not answers["left over"]): raise Failed("held files: %s" % answers)


def main():
    p = argparse.ArgumentParser()
    for name in ("--app", "--clip", "--out"): p.add_argument(name, required=True)
    p.add_argument("--searches", action="store_true")
    o = p.parse_args(); Extras.only_searches = o.searches
    drive.Drive = Extras
    return drive.main(["--app", o.app, "--clip", o.clip, "--out", o.out])


if __name__ == "__main__":
    sys.exit(main())
