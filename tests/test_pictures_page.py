"""The Pictures page in the real window, without a screen: made-up pictures, a stand-in for the jobs, no network and no AI.
SPDX-License-Identifier: GPL-3.0-or-later"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

WORDS = ["When Abraham Lincoln came to Gettysburg", "in November of 1863, the town was full.", "He had written a very short speech.",
         "A photographer from Boston was there,", "but he was too slow.", "So there is no picture of the speech itself.",
         "Only one shows Lincoln in the crowd.", "People looked for it for ninety years."]
LICENCES = {"version": 1, "licences": [
    dict(id="pd", name="Public domain", url="", credit=False, share_alike=False, pictures=True, music=True, codes=[], names=[]),
    dict(id="by-4.0", name="CC BY 4.0", url="https://creativecommons.org/licenses/by/4.0/", credit=True, share_alike=False, pictures=True, music=True, codes=[], names=[]),
    dict(id="by-sa-4.0", name="CC BY-SA 4.0", url="https://creativecommons.org/licenses/by-sa/4.0/", credit=True, share_alike=True, pictures=True, music=False, codes=[], names=[]),
    dict(id="own", name="My own work", url="", credit=False, share_alike=False, pictures=True, music=True, codes=[], names=[])]}


def put(path, data):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def describe(starts, first=0):
    """An edit's account with one caption line of 2.6 s every 3 s. `starts`: the lines that are in it."""
    cues = [{"t0": i * 3.0, "t1": i * 3.0 + 2.6, "lines": [WORDS[k]]} for i, k in enumerate(starts)]
    segs, i = [], 0
    while i < len(starts):                              # lines that follow one another are one piece of the recording
        j = i
        while j + 1 < len(starts) and starts[j + 1] == starts[j] + 1: j += 1
        segs.append(["take", 10.0 + starts[i] * 3, 10.0 + starts[j] * 3 + 3, None, None, i * 3.0]); i = j + 1
    return {"version": 2, "shape": "16x9", "rate": [25, 1], "fps": 25, "frame": [1920, 1080], "segs": segs, "captions": {"cues": cues, "burned": False}}


def project(root, versions=(range(8),), shapes=("16x9", "9x16")):
    from studio.project.store import Project
    p = Project.create("Lincoln café", str(root))
    put(p.path("takes/Talk_take_01.mp4"), "made up"); p.refresh()
    for n, starts in enumerate(versions, 1):
        name = "edit_v%03d" % n
        for shape in shapes:
            put(p.path("%s/Talk_take_01_%s.mp4" % (name, shape)), "made up")
            put(p.path("%s/Talk_take_01_%s_QA.json" % (name, shape)), {"fails": 0, "warns": 0, "results": []})
            put(p.path("%s/_build/Talk_take_01_%s_segs.json" % (name, shape)), describe(list(starts)))
        p.record_edit(name, "job-%d" % n, "done", "takes/Talk_take_01.mp4", {"shapes": list(shapes)})
    return p


def picture(n, **more):
    c = {"id": "commons_%d" % n, "source": "commons", "title": "A made-up picture %d" % n, "page": "https://example.org/%d" % n, "thumb_file": "thumbs/p%d.png" % n,
         "file": "https://example.org/%d.jpg" % n, "asset": None, "w": 3000, "h": 2000, "licence": "pd", "licence_name": "Public domain", "licence_url": "",
         "by": "Nobody", "credit_needed": False, "warnings": [], "query": "x", "checked": "2026-12-25T06:00:00Z", "evidence": {"said": "pd"}}
    return dict(c, **more)


def test_pictures_page(tmp_path):
    home = tmp_path / "Studio"; home.mkdir()
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(home), USERPROFILE=str(home), HOME=str(home),
               LOCALAPPDATA=str(home), APPDATA=str(home), QT_QPA_PLATFORM="offscreen", QT_OPENGL="software", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=120, env=env, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0 and "pictures passed" in proc.stdout and "Traceback" not in proc.stderr, proc.stdout + proc.stderr


class Stage:
    """The real window with the page in the Edit room, as the integrator puts it there, and jobs that a test ends by hand."""

    def __init__(self, root, p, size=(1280, 820), theme="dark"):
        from PySide6.QtCore import QEvent, QObject, Qt, Signal
        from PySide6.QtWidgets import QApplication, QWidget
        from studio.rooms import picture_choices
        from studio.rooms.pictures import PicturesPage
        from studio.shell import services
        from studio.shell.window import MainWindow

        class Job(QObject):
            step = Signal(int, int, str); sub = Signal(int, int, str); eta = Signal(int); note = Signal(str, str); ask = Signal(str, object)
            artifact = Signal(str, str); not_answering = Signal(bool); finished = Signal(str, str, object)
            id, answers = "stub", []
            def answer(self, _id, value): self.answers.append(value)
            def cancel(self): stage.end("cancelled")

        stage, self.p, self.jobs, self.accepted, self.went = self, p, [], [], []
        self.app = QApplication.instance() or QApplication([])
        put(Path(root) / "media_licences.json", LICENCES)
        real = picture_choices.licences
        picture_choices.licences = lambda path=None: real(path or str(Path(root) / "media_licences.json"))
        svc = self.svc = services.default(speed=0)
        svc._projects_dir, svc.parts_ready, svc.job_busy = str(root), lambda: True, lambda: self.job is not None
        svc.providers.ai_on = lambda: True
        svc.jobs.interrupted = lambda folder: []
        svc.settings.set("app.chime", False); svc.settings.set("app.theme", theme)
        self.job = None

        def start(kind, params, folder):
            if self.job is not None: raise RuntimeError("busy")
            json.dumps(params)
            self.job = Job(); self.jobs.append((kind, params, folder)); return self.job
        svc.start_job = start
        self.links = []; svc.open_link = self.links.append              # never the person's browser
        def accept(edit, shape, variant):                    # another builder adds it to the store
            self.accepted.append((edit, shape, variant)); p.edit(edit).setdefault("accepted", {})[shape] = variant; p.save()
        p.accept = accept
        self.win = MainWindow(svc, show_first_run=False); self.win.setMinimumSize(1, 1); self.win.show(); self.win.setWindowState(Qt.WindowNoState); self.win.resize(*size); self.win.set_project(p, "edit")
        self.flashed = []                                    # a widget shown before it is in the page opens as a window of its own

        class Watch(QObject):
            def eventFilter(self, o, e):
                if e.type() == QEvent.Show and isinstance(o, QWidget) and o.isWindow(): stage.flashed.append(type(o).__name__)
                return False
        self.watch = Watch(); self.app.installEventFilter(self.watch)
        room = self.room = self.win.rooms["edit"]
        self.page = room.pictures = PicturesPage(room); room.stack.addWidget(self.page)
        self.page.made.connect(self.went.append)
        self.page.open("edit_v%03d" % len(p.edits())); room.stack.setCurrentWidget(self.page)
        self.wait()

    def wait(self, until=None, ms=60):
        from time import monotonic
        from PySide6.QtTest import QTest
        QTest.qWait(ms); end = monotonic() + 8
        while until and not until() and monotonic() < end: QTest.qWait(20)
        assert until is None or until()

    def end(self, status="done", result=None, reason=""):
        job, self.job = self.job, None
        job.finished.emit(status, reason, result); self.wait()

    def found(self, moments):
        put(Path(self.page.edit) / "broll/broll.json", {"version": 2, "video": "Talk_take_01_16x9", "length": 24, "note": "", "moments": moments})

    def saved(self): return json.loads((Path(self.page.edit) / "broll/approved.json").read_text(encoding="utf-8"))
    def line(self, i):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        talk = self.page.talk; talk.scrollToItem(talk.item(i)); QTest.mouseClick(talk.viewport(), Qt.LeftButton, pos=talk.visualItemRect(talk.item(i)).center()); self.wait()
    def click(self, name):
        from PySide6.QtWidgets import QPushButton
        b = self.page.findChild(QPushButton, name); assert b.isVisible() and b.isEnabled(), name
        b.click(); self.wait()


def paint(path, hue, size=(900, 600)):
    from PySide6.QtCore import Qt, QPointF
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter
    im = QImage(*size, QImage.Format_RGB32); p = QPainter(im); p.setRenderHint(QPainter.Antialiasing)
    sky = QLinearGradient(0, 0, 0, size[1]); sky.setColorAt(0, QColor.fromHsv(hue, 90, 230)); sky.setColorAt(1, QColor.fromHsv(hue, 30, 250)); p.fillRect(im.rect(), sky)
    p.setPen(Qt.NoPen); p.setBrush(QColor(255, 244, 200)); p.drawEllipse(QPointF(size[0] * .7, size[1] * .3), 60, 60)
    for k in range(3): p.setBrush(QColor.fromHsv((hue + 60) % 360, 120, 170 - 45 * k)); p.drawEllipse(QPointF(size[0] * (.2 + .35 * k), size[1] * (1.15 + .04 * k)), size[0] * .5, size[1] * .5)
    p.end(); Path(path).parent.mkdir(parents=True, exist_ok=True); assert im.save(str(path))


def walk(root):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    p = project(root, [range(8), [0, 1, 2, 5, 6, 7]])
    s = Stage(root, p); page = s.page; edit = Path(p.path("edit_v002")); v2 = ["Talk_take_01_16x9"]

    # 1. a moment by its lines, with the keys
    assert page.talk.count() == 6 and not page.search_btn.isEnabled() and page.no_moment.isVisible()
    page.talk.setFocus(); s.line(0)
    assert page.moment == (0.0, 2.6) and "2.6 seconds" in page.moment_text.text()
    QTest.keyClick(page.talk, Qt.Key_Down); QTest.keyClick(page.talk, Qt.Key_Down, Qt.ShiftModifier)
    assert page.moment == (3.0, 8.6)
    names = [page.starters.layout().itemAt(0).widget().layout().itemAt(i).widget().text() for i in range(3)]
    assert names[0] == "1863" and "Abraham Lincoln" in names and "Gettysburg" in names, names

    # 2. a search: the question, the cards, a problem that is not "nothing found"
    page.add_word("Gettysburg"); page.add_word("1863"); page.add_word("gettysburg")
    assert page.words.text() == "Gettysburg, 1863"
    from PySide6.QtWidgets import QLabel
    assert any("search words go out, with the web address of the Studio project" in x.text() for x in page.search_box.findChildren(QLabel)), "as the question says it"
    page.boxes["nasa"].setChecked(False); s.click("search")
    kind, params, folder = s.jobs[-1]
    assert kind == "broll_search" and folder == p.folder and params == {
        "edit": "edit_v002", "video": v2[0], "t0": 3.0, "t1": 8.6, "line": WORDS[1] + " " + WORDS[2], "words": ["Gettysburg", "1863"],
        "libraries": ["commons", "loc"], "with_credit": False, "share_alike": False}
    s.job.ask.emit("a1", {"kind": "send", "title": "Search these libraries?", "to": "Wikimedia Commons", "what": ["the words"]}); s.wait()
    assert page.view.ask.isVisible(); page.view.ask.buttons["yes"].click(); assert s.job.answers == ["yes"]
    for n in (1, 2): paint(edit / ("broll/thumbs/p%d.png" % n), 200 + 70 * n)
    put(edit / "broll/thumbs/p3.png", "not a picture")
    moment = {"id": "m3000_8600", "t0": 3.0, "t1": 8.6, "line": "x", "show": "", "queries": ["Gettysburg", "1863"], "libraries": ["commons"], "problems": ["The Library of Congress did not answer."],
              "candidates": [picture(1), picture(2, licence="by-4.0", licence_name="CC BY 4.0", credit_needed=True, warnings=["This picture is small."]), picture(3), picture(4),
                             picture(5, licence="nc"), {"id": "../x"}, 7]}
    s.found([moment]); s.end(result={"list": "x", "moments": 1, "pictures": 5})
    assert not page.view.isVisible() and page.results.isVisible() and len(page.grid.cards) == 5 and page.problem_box.isVisible()
    assert not page.grid.cards[4].use.isEnabled()                      # not on the list of licenses
    page.grid.cards[0].page.click(); assert s.links == ["https://example.org/1"]
    for wide in (500, 700, 760, 1100):                                  # cards beside each other, never over each other
        page.grid.resize(wide, 900); page.grid.layout().activate(); edges = [c.geometry() for c in page.grid.cards]
        assert not any(a.intersects(b) for i, a in enumerate(edges) for b in edges[:i]) and max(e.right() for e in edges) < wide, wide
    s.wait(lambda: not page.loader.waiting)                             # a broken and a missing thumbnail do no harm
    s.found([dict(moment, candidates=[], problems=["Wikimedia Commons refused the search."])]); page._load_found(); page._fill_results()
    assert "Nothing was found" not in page.results_note.text() and page.problem_box.isVisible() and not page.grid.cards
    s.found([dict(moment, problems=[], notes=["It did not answer this time."])]); page._load_found(); page._fill_results()
    assert "It did not answer this time." in page.results_note.text() and not page.problem_box.isVisible()
    s.found([dict(moment, candidates=[], problems=[])]); page._load_found(); page._fill_results()
    assert "Nothing was found" in page.results_note.text() and not page.problem_box.isVisible()
    s.found([moment]); page._load_found(); page._fill_results()

    # 3. picked, kept at once, and shown
    page.grid.cards[0].use.click(); s.wait()
    row, = s.saved()["approved"]
    assert (row["t0"], row["t1"], row["take0"], row["take1"]) == (3.0, 8.6, 13.0, 18.6) and row["candidate"]["evidence"] == {"said": "pd"}
    assert page.look_box.isVisible() and not page.search_box.isVisible() and ["has a picture" in page.talk.item(i).data(Qt.AccessibleTextRole) for i in range(4)] == [False, True, True, False]
    s.wait(lambda: page.preview.picture is not None)
    page.layout_seg.buttons["corner"].click(); page.motion_seg.buttons["out"].click()
    page.focus.setFocus(); QTest.keyClick(page.focus, Qt.Key_Right)
    box = page.focus.place(); QTest.mouseClick(page.focus, Qt.LeftButton, pos=(box.topLeft() + (box.bottomRight() - box.topLeft()) * .25).toPoint())
    page.corner.buttons["left"].click()
    got = s.saved(); assert got["corner"] == "left" and got["approved"][0]["layout"] == "corner" and got["approved"][0]["motion"] == "out"
    assert all(abs(f - .25) < .02 for f in got["approved"][0]["focus"]), got["approved"][0]["focus"]
    s.wait(lambda: page.preview.at > 0.1)                               # the slow move plays
    s.click("end_earlier"); assert s.saved()["approved"][0]["t1"] == 5.6 and not page.edges["start", "later"].isEnabled()
    s.click("end_later"); s.click("end_later"); assert s.saved()["approved"][0]["t1"] == 11.6 and s.saved()["approved"][0]["take1"] == 27.6
    # its seconds, also past the end of a line; the wheel changes nothing
    page.stay.setValue(4.4); got = s.saved()["approved"][0]; assert (got["t0"], got["t1"], got["take1"], got["seconds_set"]) == (3.0, 7.4, 17.4, True) and "0:03 to 0:07" in page.look_times.text()
    s.line(2); assert page.row is not None and page.row["t1"] == 7.4 and page.look_box.isVisible()
    s.click("stay_more"); s.click("stay_less"); assert s.saved()["approved"][0]["t1"] == 7.4
    page.stay.setValue(999); assert s.saved()["approved"][0]["t1"] == 18.0 and not page.longer.isEnabled() and "end of the video" in page.stay_most.text()
    page.stay.setValue(3.4); s.line(2); assert page.row is None and page.moment == (6.4, 8.6) and "during these words" in page.moment_note.text()
    s.line(1); page.stay.setValue(5.6); s.click("end_later"); assert s.saved()["approved"][0]["t1"] == 11.6 and s.saved()["approved"][0]["seconds_set"] is False
    s.click("end_earlier"); s.click("remove"); assert s.saved()["approved"] == [] and not page.make.isEnabled()
    s.click("put_back"); assert s.saved()["approved"][0]["layout"] == "corner" and page.look_box.isVisible()
    s.found([dict(moment, t0=3.0, t1=8.6)]); page._load_found(); s.click("another"); page.grid.cards[1].use.click(); s.wait()
    assert s.saved()["approved"][0]["candidate"]["id"] == "commons_2" and s.saved()["approved"][0]["layout"] == "corner"

    # overlapping a picture is refused with a reason
    page.talk.choose(1, 3); page._lines_chosen(); assert "already a picture" in page.moment_note.text() and not page.search_btn.isEnabled()

    # 4. an own picture, never without an answer
    s.line(4); page.tab.buttons["own"].click()
    mine = root / "Mein Bild é.png"; paint(mine, 20)
    page.pick_picture = lambda: str(mine); s.click("pick_own"); s.wait(lambda: page.own_picture.image is not None)
    assert not page.own_use.isEnabled() and "Without an answer" in page.own_msg.text(), page.own_msg.text()
    page.answer.setCurrentIndex(page.answer.findData("free")); assert page.licence.isVisible() and not page.own_use.isEnabled()
    assert page.licence.findData("own") < 0
    page.licence.setCurrentIndex(page.licence.findData("by-4.0")); assert "who made it" in page.own_msg.text()
    page.own_by.setText("Ann"); page.own_credit.setText("Photo: Ann"); s.click("use_own")
    s.wait(lambda: len(s.saved()["approved"]) == 2 and page.work is None)
    c = s.saved()["approved"][1]["candidate"]
    assert c["source"] == "own" and (edit / "broll" / c["local"]).read_bytes() == mine.read_bytes() and (c["w"], c["h"], c["by"], c["credit"], c["licence"]) == (900, 600, "Ann", "Photo: Ann", "by-4.0")
    assert "1 picture will be downloaded from Wikimedia Commons. 1 of your own is already here." == page.make_note.text()

    # 5. leaving and coming back
    s.line(0); page.tab.buttons["search"].click(); page._typed(); page.words.setText("hat"); page.leaving(); page.open("edit_v001")
    assert not page.words.text() and page.moment is None and [b.text() for b in page.bring_buttons] == ["Bring over from Version 2"]
    page.open("edit_v002"); assert page.words.text() == "hat" and page.moment == (0.0, 2.6) and len(page.choices.approved) == 2

    # 6. the ideas of an AI: shown, never picked
    page.suggest(); assert s.jobs[-1][0] == "broll_find"
    s.end(result={"sent": False}); assert "Nothing was sent" in page.note.text()
    page.suggest(); s.end(result={"sent": False, "captions_sent": True}); assert page.note.text().startswith("Your captions were sent to your AI.")
    page.suggest(); s.found([moment, dict(moment, t0=0.0, t1=2.6, show="a hat", problems=[])]); s.end(result={"list": "x", "moments": 2, "pictures": 9})
    assert len(s.saved()["approved"]) == 2 and page.moment == (0.0, 2.6) and page.results.isVisible() and "a hat" in page.results_note.text()
    s.svc.providers.ai_on = lambda: False; page.leaving(); page.open("edit_v002"); assert not page.ai.isVisible()

    # what is typed or chosen while a search runs stays
    s.line(3); page.words.setText("lamp"); page._typed(); s.click("search"); page.words.setText("lamp, desk"); page._typed()
    here = dict(moment, t0=9.0, t1=11.6, queries=["lamp"]); s.found([moment, here]); s.end(result={"list": "x"})
    assert page.words.text() == "lamp, desk" and page.typed and page.results.isVisible()
    s.click("search"); s.line(5); page.words.setText("hat"); page._typed(); s.end(result={"list": "x"})
    assert page.moment == (15.0, 17.6) and page.words.text() == "hat" and "0:09" in page.note.text(), page.note.text()
    page.lines[5] = page.lines[5]._replace(text="x" * 3000) if hasattr(page.lines[5], "_replace") else type(page.lines[5])(**dict(vars(page.lines[5]), text="x" * 3000))
    s.click("search"); assert len(s.jobs[-1][1]["line"]) == 2000; s.end("cancelled"); page.leaving(); page.open("edit_v002")

    # 7. the video: a failure keeps the choices, a success is accepted for each shape
    before = s.saved(); s.click("make_pictures"); assert s.jobs[-1][:2] == ("broll_apply", {"edit": "edit_v002", "shapes": ["16x9", "9x16"]}) and not page.content.isVisible()
    s.end("failed", reason="the disk is full"); assert page.view.end.isVisible() and page.content.isVisible() and s.saved() == before
    put(edit / "music/approved.json", {"version": 2, "approved": [{"t0": 0, "t1": 3}]})
    page.open("edit_v002"); assert page.with_music.isVisible() and page.with_music.isChecked()
    page.with_music.setChecked(False); s.click("make_pictures"); assert "music" not in s.jobs[-1][1]; s.end("failed")
    page.with_music.setChecked(True); page.view.retry.click(); s.wait(); assert s.jobs[-1][1]["music"] is True and not page.back_btn.isEnabled()
    s.end(result={"videos": {"16x9": "a", "9x16": "b"}, "variant": "broll_music", "warnings": ["One picture is small."]})
    assert s.accepted == [("edit_v002", "16x9", "broll_music"), ("edit_v002", "9x16", "broll_music")] and s.went == ["edit_v002"] and page.made_warnings == ["One picture is small."]
    s.accepted.clear(); put(edit / "Talk_take_01_16x9_music.mp4", "made up"); put(edit / "Talk_take_01_9x16_music.mp4", "of older choices")
    video = (edit / "Talk_take_01_16x9.mp4").stat()
    put(edit / "_build/Talk_take_01_16x9_music_extras.json", {"from": {"size": video.st_size, "mtime_ns": video.st_mtime_ns},
        "approved_sha256": hashlib.sha256((edit / "music/approved.json").read_bytes()).hexdigest()})
    s.click("without")
    assert s.accepted == [("edit_v002", "16x9", "music"), ("edit_v002", "9x16", "plain")] and len(s.went) == 2
    page.open("edit_v002"); assert page.with_music.isChecked(); s.accepted.clear()
    s.click("make_pictures"); s.end(result={"videos": {"16x9": "a", "9x16": "b"}, "variant": "broll_music", "variants": {"16x9": "broll_music", "9x16": "broll"}, "warnings": []})
    assert s.accepted == [("edit_v002", "16x9", "broll_music"), ("edit_v002", "9x16", "broll")]

    # a picture that could not be read is tried again, and a file that took its name is read anew
    from studio.rooms.pictures import Loader
    loader, came, file = Loader(), [], Path(root) / "swap.png"; loader.loaded.connect(lambda path, image: came.append(image))
    def ask():
        came.clear(); assert loader.ask(str(file)) == "wait"; s.wait(lambda: came); return came[0]
    file.write_bytes(b"half"); assert ask() is None
    paint(file, 200, (90, 60)); assert ask().width() == 90 and loader.ask(str(file)).width() == 90
    paint(file, 20, (60, 40)); assert ask().width() == 60

    # a disk that refuses is said, and what was done is not lost
    page.open("edit_v002"); old = page.choices.save
    from studio.core import atomic
    write = atomic.write_json
    def refuse(*_a, **_k): raise PermissionError(13, "Access is denied")
    atomic.write_json = refuse
    try: page.corner.buttons["right"].click(); assert "could not be saved" in page.note.text() and page.choices.corner == "right"
    finally: atomic.write_json = write
    page.leaving(); assert s.saved()["corner"] == "right"

    # every control can be reached with the keys and has a name; the page fits a small window in both themes
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit
    from studio.shell.widgets import Seg
    for x in [w for kind in (QAbstractButton, QComboBox, QLineEdit) for w in page.findChildren(kind)]:
        assert x.accessibleName() or x.text(), x.objectName()
        strip = isinstance(x.parent(), Seg)                 # Tab goes to the one that is on, the arrows to the others
        assert x.focusPolicy() & Qt.TabFocus or strip and any(b.isChecked() and b.focusPolicy() & Qt.TabFocus for b in x.parent().buttons.values()), x.text()
    page.open("edit_v002")
    for theme in ("dark", "light"):
        s.win.set_theme(theme); s.win.resize(900, 600)
        for row in (0, 1):
            s.line(row)
            assert page.minimumSizeHint().width() <= s.room.findChild(type(s.room.layout().itemAt(0).widget())).viewport().width() - 48, page.minimumSizeHint()
    assert not s.flashed, s.flashed
    page.leaving_app()


if __name__ == "__main__":
    walk(Path(sys.argv[1]))
    print("pictures passed", flush=True)
