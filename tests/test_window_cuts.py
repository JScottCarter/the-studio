"""Edit as a person uses it: pauses, fixes, cuts by words, captions, a line read again, a voice track, the hand-off.
Offscreen, made-up talk, no sound output, no AI. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent


def test_window_cuts(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"): pytest.skip("Need local FFmpeg and ffprobe")
    home = tmp_path / "S"; home.mkdir()
    env = dict(os.environ, PYTHONPATH=str(HERE.parent), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(home), USERPROFILE=str(home), HOME=str(home),
               LOCALAPPDATA=str(home), APPDATA=str(home), QT_QPA_PLATFORM="offscreen", QT_FFMPEG_DECODING_HW_DEVICE_TYPES=",")
    done = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True, timeout=110, env=env, text=True, errors="replace")
    assert done.returncode == 0 and "window passed" in done.stdout and "Traceback" not in done.stderr, done.stdout + done.stderr


@pytest.mark.parametrize("what", ["sound", "words", "sizes"])
def test_closing_the_studio_waits_for_short_work(what, tmp_path):
    """A thread that still runs when the window goes ends the program with a fault."""
    code = """if 1:
        import sys, time
        from types import SimpleNamespace as N
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from studio.rooms import cuts_page, handoff, join_sound, take_files
        app, services = QApplication([]), N(media_problem=lambda: "", setup=N(tools=dict), settings=N(get=lambda key: None))
        def slow(*a): print("began", flush=True); time.sleep(1.2); print("ended", flush=True)
        def make(ffmpeg, take, parts, out, stop): print("began", flush=True); stop.wait(30); time.sleep(.3); print("ended", flush=True)
        cuts_page.open_talk = handoff.clip_sizes = slow; join_sound.make = make; take_files.media_tools = lambda *a: ("", "")
        project = N(edit=lambda folder: {"videos": {"16x9": {}}}, path=str)
        room = N(services=services, project=project)
        if sys.argv[1] == "sound": page = join_sound.JoinSound(services); page.play("take", [(0, 1)], "")
        elif sys.argv[1] == "words": page = cuts_page.CutsPage(room); page.owner, page.folder, page.take, page.shape = project, "e", "take.mp4", "16x9"; page._read()
        else: page = handoff.HandOffPage(room); page.shape.set("16x9"); page.look_up_sizes()
        QTimer.singleShot(400, app.quit); app.exec()
    """
    env = dict(os.environ, PYTHONPATH=str(HERE.parent), PYTHONDONTWRITEBYTECODE="1", STUDIO_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    done = subprocess.run([sys.executable, "-c", code, what], capture_output=True, timeout=60, env=env, text=True, errors="replace")
    assert done.returncode == 0 and done.stdout.split() == ["began", "ended"] and "Traceback" not in done.stderr, done.stdout + done.stderr


def main(root):
    import json
    from time import monotonic

    from PySide6.QtCore import QPoint, QPointF, Qt, QObject
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QPushButton

    import words_stand_in
    words_stand_in.use()
    from types import SimpleNamespace
    from studio.rooms import changes, edit as edit_module, join_sound, version_player
    from studio.rooms.capture import Capture
    from studio.rooms import take_files
    from studio.shell import services
    from studio.shell.window import MainWindow

    app = QApplication([])
    svc = services.default(speed=0)
    svc.fake, svc._projects_dir = False, str(root)
    svc.parts_ready, svc.style_problem = lambda: True, lambda look: ""
    svc.setup.tools = lambda: {"ffmpeg": shutil.which("ffmpeg")}
    svc.jobs.interrupted = lambda folder: []
    svc.providers.ai_on = lambda: False
    svc.settings.set("app.chime", False)
    calls, running = [], []

    def start(kind, params, project):
        calls.append((kind, params))
        running.append(services.RoomJob(svc, "stub"))
        return running[-1]
    svc.start_job = start
    end = lambda status, reason="", result=None: (running[-1].finished.emit(status, reason, result), app.processEvents())

    def until(test):
        limit = monotonic() + 15
        while not test() and monotonic() < limit: QTest.qWait(10)
        assert test(), room.cuts.note.text() + room.view.end_text.text()

    win = MainWindow(svc, show_first_run=False)
    win.setWindowState(Qt.WindowNoState); win.resize(1366, 728); win.show()
    room = win.rooms["edit"]

    # ---- a new video: tidy pauses and fixing are on, and what is picked is remembered
    p = words_stand_in.project(root)
    first = p.data["edits"].pop(); p.data["kept_edit"] = None
    p.refresh = lambda: None
    win.set_project(p, "edit")
    assert room.pauses.value() == "tidy" and room.fix.isChecked() and room.keep_changes.isHidden()
    assert not room.make_and_review.isVisible()                       # no AI: nothing that leads to one
    win.go("review"); assert win.rooms["review"].empty.isVisible() and not win.rooms["review"].view.title.isVisible(), "nothing is being reviewed"
    win.go("edit")
    room.pauses.buttons["tighter"].click()
    room.make.click()
    kind, params = calls[-1]
    assert params["one_size"] is True and p.data["options"]["one_size"] is True, "no zooming in and out unless asked for"
    assert kind == "make_video" and params["pauses"] == "tighter" and params["fix"] is True
    assert p.data["options"]["pauses"] == "tighter" and p.data["options"]["fix"] is True
    end("cancelled")
    room.show_setup(); room.one_size.buttons["changes"].click(); room.show_setup(); room.make.click()
    assert room.one_size.value() == "changes" and calls[-1][1]["one_size"] is False; end("cancelled")
    p.data["options"]["one_size"] = True; room.show_setup()

    # ---- it fails while the person is elsewhere: the reason is still there when they come, and goes with Back
    room.show_setup(); room.make.click(); win.go("library"); end("failed", "The disk is full")
    win.go("edit"); assert room.view.isVisible() and "disk is full" in room.view.end_text.text(), "why it failed"
    win.go("library"); win.go("edit"); assert room.view.isVisible()
    room.view.back_btn.click(); assert room.setup.isVisible()
    win.go("library"); win.go("edit"); assert room.setup.isVisible()

    # ---- another video while a job runs: said, and no empty project is left behind
    room.make.click(); there = set(os.listdir(root)); win.go("library")
    assert win.new_project("Third") is None and set(os.listdir(root)) == there and "still working" in win.library.name_msg.text()
    assert win.set_project(SimpleNamespace(folder=str(root), name="other")) is False and win.view == "edit"
    assert win.notice_holder.isVisible() and "still working" in win.notice_text.text()
    end("cancelled")

    # ---- the wheel scrolls the page and changes no choice
    box = room.take_box; box.addItem("another", "x"); before = box.currentIndex(); at = QPointF(box.rect().center())
    app.sendEvent(box, QWheelEvent(at, QPointF(box.mapToGlobal(box.rect().center())), QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    assert box.currentIndex() == before; box.removeItem(box.count() - 1)
    p.data["edits"], p.data["kept_edit"] = [first], "edit_v001"
    room.show_setup()
    assert room.fix.isChecked(), "a video that began with fixing keeps it"

    # ---- make and review: the review starts by itself, and it asks before it sends
    svc.providers.ai_on = lambda: True
    room.show_setup()
    assert room.make_and_review.isVisible()
    p.next_edit_folder = lambda: "edit_v001"                          # the made-up version stands in for the new one
    room.make_and_review.click()
    video = {s: v["file"] for s, v in first["videos"].items()}
    end("done", "", {"edit": "edit_v001", "videos": {s: {"file": f, "check": "PASS"} for s, f in video.items()}})
    until(lambda: calls[-1][0] == "review")
    assert win.view == "review" and calls[-1][1]["edit"] == "edit_v001"
    running[-1].ask.emit("q1", {"kind": "send", "what": ["the captions"]})
    assert win.rooms["review"].view.ask.is_open()
    end("cancelled")
    n = len(calls); win.go("edit"); room.show_setup(); room.make_and_review.click(); running[-1].cancel = lambda: None; room.view.cancel()
    end("done", "", {"edit": "edit_v001", "videos": {}}); QTest.qWait(30); assert len(calls) == n + 1, "Stop also stops the review that would follow"
    n = len(calls)
    win.go("edit"); room.show_setup(); room.make.click()
    end("done", "", {"edit": "edit_v001", "videos": {}}); QTest.qWait(30)
    assert len(calls) == n + 1, "plain Make never starts a review"
    del p.next_edit_folder
    p.edit("edit_v001").update(options=first["options"], take=first["take"])
    p.choose_take("takes/Wooden_boat_take_01.mp4")

    # ---- what was fixed, with a time that plays
    room.show_done("edit_v001"); app.processEvents()
    assert room.fixes.isVisible() and len(room.fixes.times) == 4
    played = []
    real = version_player.watch
    version_player.watch = lambda *a, **k: played.append(k["at"])
    room.fixes.times[0].click()
    version_player.watch = real
    assert played == [9.4]
    fixes = Path(p.path("edit_v001/fixes.json")); good = fixes.read_text(encoding="utf8")
    fixes.write_text("{", encoding="utf8"); room.show_done("edit_v001")
    assert room.fixes.isVisible() and not room.fixes.times
    fixes.unlink(); room.show_done("edit_v001")
    assert room.fixes.isHidden()
    fixes.write_text(good, encoding="utf8")

    # ---- cuts by words, from the keyboard
    room.show_done("edit_v001"); room.to_cuts.click()
    c = room.cuts
    until(lambda: c.talk is not None)
    app.processEvents(); QTest.qWait(20)
    fits = lambda: room.scroll.verticalScrollBar().maximum() == 0
    assert room.scroll.verticalScrollBar().maximum() == 0 and room.scroll.horizontalScrollBar().maximum() == 0, "fits a small screen"
    win.resize(1366, 640); QTest.qWait(20); until(fits)     # and with the larger letters of Windows
    win.resize(1366, 728); QTest.qWait(20)
    note = c.note.text(); c.note.setText("A longer sentence. " * 30); QTest.qWait(20)
    assert room.scroll.verticalScrollBar().maximum() == 0, "the words give their place to a longer sentence above them"
    for n in range(130, 136):                                          # one of these is a line that a scroll bar's width breaks in two
        c.note.setText(("i " * n).strip())
        for tall in (728, 700, 660):
            win.resize(1366, tall); QTest.qWait(20); until(fits)
    win.resize(1366, 728)
    c.note.setText(note); QTest.qWait(20)
    assert c.make.mapTo(win, QPoint(0, c.make.height())).y() < win.height() and not c.make.isEnabled()
    v = c.view
    v.setFocus(Qt.TabFocusReason)
    until(lambda: v.picks() == (0, 0))
    for _ in range(3): QTest.keyClick(v, Qt.Key_Right)
    QTest.keyClick(v, Qt.Key_Right, Qt.ShiftModifier)
    assert v.picks() == (3, 4) and "to the" in c.pick_text.text()
    QTest.keyClick(v, Qt.Key_Down)
    assert v.picks()[0] > 4
    v.pick(3, 4); QTest.keyClick(v, Qt.Key_Return)
    rows = c.talk.rows
    assert [i["text"] for i in c.draft.of("cut")] == ["to the"] and v.looks[3] == {"new"} and v.picks() == (3, 4)
    assert c.put_back.isVisible() and not c.cut.isVisible()
    QTest.keyClick(v, Qt.Key_Return)
    assert not c.draft.items and v.looks[3] == set()

    # with the mouse, half a word is the whole word
    def at(row, part):
        cur = v.textCursor(); cur.setPosition(v.starts[row] + part)
        return v.cursorRect(cur).center()
    QTest.mousePress(v.viewport(), Qt.LeftButton, Qt.NoModifier, at(6, 2))
    QTest.mouseMove(v.viewport(), at(8, 1)); QTest.mouseRelease(v.viewport(), Qt.LeftButton, Qt.NoModifier, at(8, 1))
    assert v.picks() == (6, 8), v.picks()

    # ---- where the Studio is not sure, the person hears it first
    sounds, outputs = [], []
    join_sound.QMediaDevices = SimpleNamespace(audioOutputs=lambda: outputs)
    real_play = c.sound._play_file
    c.sound._play_file = lambda path, join: (sounds.append(Path(path).stat().st_size), real_play(path, join))
    unsure = next(i for i, r in enumerate(rows) if not r.cut_ok)
    v.pick(unsure)
    assert "unsure" in v.looks[unsure] and not c.cut.isEnabled() and "first" in c.pick_why.text()
    QTest.keyClick(v, Qt.Key_Return)
    assert not c.draft.items
    QTest.keyClick(v, Qt.Key_Space)
    until(lambda: "No sound output" in c.pick_sound.text())
    assert not sounds and not c.cut.isEnabled()
    outputs.append("a speaker")
    QTest.keyClick(v, Qt.Key_Space)
    until(lambda: sounds)
    c.sound.player.positionChanged.emit(2900); assert not c.cut.isEnabled(), "not at the join yet"
    c.sound.player.positionChanged.emit(3400)
    assert sounds[0] > 48000 * 2 * 5 and c.cut.isEnabled()
    c.cut.click()
    assert len(c.draft.items) == 1

    # ---- a cut of the version itself can be put back, and be cut again
    um = next(i for i, r in enumerate(rows) if r.text == "um,")
    v.pick(um); app.processEvents()
    assert v.looks[um] == {"cut"} and c.put_back.isVisible() and "Not in the video" in c.pick_text.text()
    c.put_back.click()
    assert v.looks[um] == {"back"} and c.draft.items[-1]["kind"] == "back" and c.cut.isVisible()
    assert len(c.draft.spans("cut")) == 1, "only the new cut is left"
    assert not any(a <= rows[um].t0 < b for a, b in c._removed()), "and it is heard"
    c.cut.click()
    assert v.looks[um] == {"cut"} and len(c.draft.spans("cut")) == 2
    for item in c.draft.items[1:]: c.undo(item)
    assert v.looks[um] == {"cut"} and len(c.draft.items) == 1

    # ---- repeats: one press cuts, one press undoes
    c.tabs.buttons["repeats"].click()
    assert "(1)" in c.tabs.buttons["repeats"].text() and c.repeat_rows
    stay = c.repeat_rows[0][4]; stay.click()
    assert "You left this in" in c.repeat_rows[0][1].text() and c.tabs.buttons["repeats"].text() == "Repeats", "a no is kept"
    assert len(changes.remembered(p, c.take)[1]) == 1
    c._fill_repeats(); assert "left this in" in c.repeat_rows[0][1].text(); c.repeat_rows[0][3].click()
    assert not changes.remembered(p, c.take)[1] and c.repeat_rows[0][4].isHidden(); c.repeat_rows[0][3].click()
    c.repeat_rows[0][3].click(); assert len(c.draft.of("cut")) == 2
    c.repeat_rows[0][3].click(); assert len(c.draft.of("cut")) == 1
    c._show_repeat(c.repeats[0]); r = c.repeats[0]
    v.pick(r.first, r.last + 2); assert c.cut.isEnabled(); c.cut.click()           # a wider cut, made in Words
    c.repeat_rows[0][3].click(); assert len(c.draft.of("cut")) == 1, "undone, not cut twice"
    c.repeat_rows[0][3].click()

    # ---- captions
    c.tabs.buttons["captions"].click()
    c.caption_box.setPlainText("one\ntwo\nthree"); assert not c.caption_use.isEnabled() and c.caption_note.isVisible()
    c.caption_box.setPlainText("Hello and welcome to\nmy boat shed"); assert c.caption_use.isEnabled() and "not what is said" in c.caption_note.text()
    c.caption_list.setCurrentRow(1)                                   # typed and not pressed: it is taken up
    assert "(changed)" in c.caption_list.item(0).text()
    c.caption_box.setPlainText("one\ntwo\nthree"); c.caption_list.setCurrentRow(0)
    assert "was not used" in win.notice_text.text() and len(c.draft.of("caption")) == 1
    c.undo(c.draft.of("caption")[0]); c.leave()
    assert not c.draft.of("caption"), "undone stays undone"
    c.caption_box.setPlainText("Hello and welcome to\nmy boat shed")

    # ---- a line read again: Record, with the line in sight, and back
    c.tabs.buttons["words"].click(); v.pick(35, 46); c.again.click()
    assert c.again_takes.count() == 1
    c.again_record.click()
    assert win.view == "record" and "then you mark the middle" in win.notice_text.text()

    class Strip:
        rows, at, shown = ["Hello and welcome", "Then, you mark the", "middle with a soft pencil"], None, []
        def seek(self, n): self.at = n
        def layout(self): return self
        def insertWidget(self, n, line): self.shown.append(line)
    strip = Strip(); room.before_recording(strip)
    said = lambda line: " ".join(x.text() for x in line.findChildren(QLabel))
    assert strip.at == strip.first == 1 and "mark the middle" in said(strip.shown[0])
    text, room.reading["text"] = room.reading["text"], "word " * 60
    room.before_recording(strip); assert len(said(strip.shown[1])) < 110
    room.reading["text"] = text
    class Source:
        def __init__(self, dialog): pass
        def __getattr__(self, name): return lambda *a, **k: True
    script = take_files.script_path(p); script.parent.mkdir(parents=True, exist_ok=True); script.write_text(words_stand_in.TALK, encoding="utf8")
    dialog = Capture(win.rooms["record"], p, {}, source=Source); room.before_recording(dialog)
    at_line = dialog.index; assert at_line > 0
    dialog.toggle_mic_check(); dialog.toggle_mic_check(); assert dialog.index == at_line, "a test goes back to the line"
    dialog.findChild(QPushButton, "not_this_line").click(); assert (dialog.first, dialog.index) == (0, 0), "something else starts at the top"
    dialog.close(); script.unlink(); room.read_line_again(35, 46, "then you mark the middle")
    new = Path(p.path("takes/Wooden_boat_take_03.mp4")); shutil.copyfile(p.path("takes/Wooden_boat_take_02.mp4"), new)
    del p.refresh; p.refresh()
    win.rooms["record"].use("takes/Wooden_boat_take_03.mp4")
    until(lambda: c.side.currentWidget() is c.again_card)
    assert win.view == "edit" and p.chosen_take() == "takes/Wooden_boat_take_01.mp4", "the main recording stays the main one"
    assert c.again_takes.currentData() == "takes/Wooden_boat_take_03.mp4" and c.view.picks() == (35, 46)
    c.again_use.click()

    # ---- the app is closed in between: the recording of one line does not become the main one
    items = list(c.draft.items); keep = c.draft
    room.read_line_again(35, 46, "then you mark the middle"); p.choose_take("takes/Wooden_boat_take_02.mp4")
    room.reading["had"].remove("takes/Wooden_boat_take_03.mp4"); p.set_option("reading", {k: x for k, x in room.reading.items() if k != "project"})
    q = type(p).open(p.folder); win.set_project(q, "edit"); until(lambda: c.talk is not None)
    assert q.chosen_take() == "takes/Wooden_boat_take_01.mp4" and not q.data["options"]["reading"]
    # ---- or something else is recorded
    room.read_line_again(35, 46, "then you mark the middle"); strip = Strip(); strip.shown = []; room.before_recording(strip)
    strip.shown[0].findChild(QPushButton).click(); assert room.reading is None
    win.rooms["record"].use("takes/Wooden_boat_take_02.mp4")
    assert room.stack.currentWidget() is room.setup and room.take_box.currentData() == "takes/Wooden_boat_take_02.mp4", "not the old version's words"
    q.choose_take("takes/Wooden_boat_take_01.mp4")
    p = q; room.show_cuts("edit_v001"); until(lambda: c.talk is not None)
    assert [i["kind"] for i in c.draft.items] == [i["kind"] for i in items]

    # ---- the new reading can be taken out, and the word beside one can be cut
    v.pick(35, 46); assert c.take_out.isVisible() and not c.cut.isVisible() and v.looks[40] == {"again"}
    n = len(c.draft.items); c.take_out.click(); assert len(c.draft.items) == n - 1 and c.again.isVisible()
    c.open_again("takes/Wooden_boat_take_03.mp4"); c.use_again()
    v.pick(47); assert c.choice["t0"] >= c.draft.spans("pickup")[0][1] - .001

    # ---- what cannot go along is said before, not found out after
    assert "Review" not in c.msg.text()
    c.draft.reviewed = True; c.update_make(); assert "only those to the captions" in c.msg.text()
    c.pauses.buttons["tidy"].click(); reviewed = c.draft; c.draft = type(c.draft)({}, reviewed=True)
    c.draft.add({"kind": "caption", "t": 1.0, "lines": ["x"], "text": "x"})
    c.update_make(); assert "Review stay" in c.msg.text()
    c.draft = reviewed; c.draft.reviewed = False

    # ---- one new version; it survives a failed try
    c.pauses.buttons["keep"].click()
    p.data["options"]["changes"]["edit_v009"] = {"items": [1]}; c._changed()
    kept = json.loads(json.dumps(p.data["options"]["changes"]))
    assert kept.pop("edit_v009") == {"items": [1]} and "edit_v009" in c._others(), "the changes of another version stay"
    assert len(kept["edit_v001"]["items"]) == 4
    c.make.click()
    kind, params = calls[-1]
    assert kind == "make_video" and params["out"] == "edit_v002" and params["pauses"] == "keep" and params["take"].endswith("take_01.mp4")
    assert len(params["cuts"]) == 3 and params["pickups"][0].endswith("=takes/Wooden_boat_take_03.mp4") and params["look"] == "style:natural"
    assert params["caption_words"] == [{"t": 1.0, "lines": ["Hello and welcome to", "my boat shed"]}] and "voice" not in params
    end("failed", "the line was not found in that recording")
    assert "The line was not found" in room.view.end_text.text()
    room.view.back_btn.click()
    assert room.stack.currentWidget() is c and len(c.draft.items) == 4
    room.show_done("edit_v001")
    c.draft = None; room.to_cuts.click(); until(lambda: c.talk is not None)
    assert len(c.draft.items) == 4 and c.pauses.value() == "keep", "kept with the project"
    p.set_option("changes", {"edit_v001": 5}); c.draft = None; room.show_cuts("edit_v001"); until(lambda: c.talk is not None)
    asked = c.draft.spans("cut")
    assert len(c.draft.items) == len(c.draft.of("cut")) == 2, "the cuts of this recording are there, in a version that never had them"
    assert set(changes.wanted_cuts(p, c.take)) >= {changes.words(*s) for s in asked}
    room.show_setup(); assert room.keep_changes.isChecked(); room.make.click()
    assert set(calls[-1][1]["cuts"]) == {changes.words(*s) for s in asked}, "and Make the video has them too"
    end("cancelled"); room.show_cuts("edit_v001"); until(lambda: c.talk is not None)
    # put back in another version meanwhile: gone here too, and never saved with this one
    c.pauses.buttons["keep"].click(); assert not p.data["options"]["changes"]["edit_v001"]["items"]; c.pauses.buttons["tidy"].click()
    cuts = changes.remembered(p, c.take)[0]; waits = [s for s in cuts if not changes.outside([s], asked)]
    changes.remember(p, c.take, [s for s in cuts if s != waits[0]], [waits[0]]); room.show_cuts("edit_v001"); until(lambda: c.talk is not None)
    assert len(c.draft.of("cut")) == 1
    changes.remember(p, c.take, cuts, []); room.show_cuts("edit_v001"); until(lambda: c.talk is not None); assert len(c.draft.of("cut")) == 2
    # undone here while the version kept now still has it: a no to that one too
    options = p.edit("edit_v001")["options"]; had = options.get("cuts"); options["cuts"] = [changes.words(*s) for s in asked]
    c.undo(c.draft.items[0]); assert len(changes.wanted_cuts(p, c.take, p.kept())) == len(asked) - 1, "undone is forgotten"
    options["cuts"] = had
    # one of three equal words is cut: the row says that it is right now
    changes.remember(p, c.take, changes.remembered(p, c.take)[0], [])
    c.repeat_rows[0][0]["run"] = ([(s[0] + s[1]) / 2 for s in c.draft.spans("cut")], 1); c._weigh_repeats()
    assert c.repeat_rows[0][4].isHidden() or "as often as your script" in c.repeat_rows[0][1].text() and not c.repeat_rows[0][3].isEnabled()

    # ---- a finished voice track; the engine's refusal reaches the person
    c.tabs.buttons["voice"].click()
    assert c.voice.show_own.isEnabled()
    voice = root / "voice done.wav"; voice.write_bytes(b"x" * 1000)
    svc.pick_sound = lambda: str(voice)
    assert c.draft.of("cut"); c.voice.choose.click(); until(lambda: c.draft.of("voice"))
    assert not c.draft.of("cut") and changes.remembered(p, c.take)[0], "a voice fits this version, and the cut goes on waiting"
    c.pauses.buttons["keep"].click()
    assert not c.make.isEnabled() and "fits only the cuts" in c.msg.text()
    c.pauses.buttons["tidy"].click(); c.make.click()
    assert calls[-1][1]["voice"] == "voice/voice done.wav"
    end("failed", "this voice is another recording")
    assert "This voice is another recording." == room.view.end_text.text()
    room.view.back_btn.click()

    # ---- without its words a version says so, and the rest still works
    c.undo(c.draft.items[0]); c.draft = None
    words = Path(p.path("edit_v001/_build/Wooden_boat_take_01/words.json")); had = words.read_bytes(); words.unlink()
    room.show_cuts("edit_v001"); until(lambda: "could not be read" in c.note.text())
    assert not c.tabs.buttons["words"].isEnabled() and c.voice.choose.isEnabled()

    # ---- the hand-off
    c.back(); room.to_hand_off.click()
    h = room.hand_off
    assert not h.go.isEnabled() and "Pick a program" in h.msg.text()
    h.programs.buttons["finalcut"].click(); assert h.untested.isVisible() and "in Final Cut Pro yet" in h.untested.text()
    h.programs.buttons["kdenlive"].click(); assert "in Kdenlive yet" in h.untested.text()
    h.picture.buttons[True].click(); h.copy.setChecked(False); h.go.click()
    assert calls[-1] == ("hand_off", {"edit": "edit_v001", "shape": "16x9", "program": "kdenlive", "copy_clips": False, "raw": True})
    out = Path(p.path("edit_v001/handoff")); out.mkdir(); (out / "boat.otio").write_text("{}")
    end("done", "", {"folder": "edit_v001/handoff", "file": "edit_v001/handoff/boat.otio", "notes": ["Zooms are not taken over.", 4]})
    assert room.stack.currentWidget() is h and h.done_card.isVisible() and h.done_notes.layout().count() == 2
    assert [e["folder"] for e in p.edits()] == ["edit_v001"] and p.data["kept_edit"] == "edit_v001"
    shown = []; svc.show_file = shown.append
    h.show_folder.click(); assert shown == [p.path("edit_v001/handoff/boat.otio")]
    h.back(); room.to_hand_off.click()
    assert h.programs.value() == "kdenlive" and h.picture.value() is True and not h.copy.isChecked(), "remembered"

    # ---- cuts from an earlier version go along with new settings, when the person wants them
    p.edit("edit_v001")["options"]["cuts"] = ["2-3"]; p.set_option("decided", {})
    room.show_setup()
    assert "Version 1" in room.keep_changes.text() and room.kept_list.text() == "1 cut you chose." and room.keep_changes.isChecked()
    room.make.click(); assert calls[-1][1]["cuts"] == ["2.000-3.000"]; end("cancelled")
    ticked = Path(p.path("edit_v001/review_fixes.json")); ticked.write_text(json.dumps({"polish": {}, "captions": [{"t": 9.0, "lines": ["a", "b"]}]}))
    room.show_setup(); assert room.kept_list.text() == "1 cut you chose, 1 caption fix from before."
    room.make.click(); assert calls[-1][1]["caption_fixes"] == [{"t": 9.0, "lines": ["a", "b"]}]; end("cancelled")
    room.show_setup(); room.keep_changes.click(); room.make.click(); assert "cuts" not in calls[-1][1] and calls[-1][1]["caption_fixes"] == []; end("cancelled")
    ticked.unlink()
    room.view.back_btn.click(); assert not room.keep_changes.isChecked(), "a no stays a no"

    room.reading = None; p.set_option("reading", {"left": 1}); room.new_take(); assert not p.data["options"]["reading"]
    # ---- 1280x720 at 150%: nothing sideways, and the button to make it is in sight
    win.resize(853, 480); room.show_setup(); QTest.qWait(50)
    assert room.keep_changes.isVisible() and room.scroll.horizontalScrollBar().maximum() == 0
    title = win.top_title; title.setText("Edit: " + "a long name " * 12); QTest.qWait(20)
    title.grab(); assert title.shown().endswith("…") and title.toolTip() == title.text()
    title.setText("Edit"); title.grab(); assert title.shown() == "Edit" and not title.toolTip()
    style = app.styleSheet()                                            # the letters of Windows are wider than the ones here
    app.setStyleSheet(re.sub(r"font-size: (\d+)px", lambda m: "font-size: %dpx" % round(int(m[1]) * 1.4), style))
    for page in (room.show_setup, room.custom_row.show, lambda: room.show_done("edit_v001"), room.to_hand_off.click, lambda: room.show_cuts("edit_v001")):
        page(); QTest.qWait(50); assert room.scroll.horizontalScrollBar().maximum() == 0, room.stack.currentWidget()
    assert c.make.mapTo(win, QPoint(0, c.make.height())).y() < win.height(), (c.make.mapTo(win, QPoint(0, c.make.height())).y(), win.height())
    panel = c.left.widget(3); assert panel.widget().minimumSizeHint().width() <= panel.viewport().width(), (panel.widget().minimumSizeHint().width(), panel.viewport().width())
    # with two lines above the words the button is in sight too, also with the letters of the Windows computer that showed it at 607 of 600
    app.setStyleSheet(re.sub(r"font-size: (\d+)px", lambda m: "font-size: %dpx" % round(int(m[1]) * 1.5), style)); QTest.qWait(80)
    assert c.note.isVisible() and c.not_yet.isVisible() and c.make.mapTo(win, QPoint(0, c.make.height())).y() < win.height(), c.make.mapTo(win, QPoint(0, c.make.height())).y()
    app.setStyleSheet(style); room.show_setup()
    room.show_cuts("edit_v001"); QTest.qWait(50)
    assert c.make.mapTo(win, QPoint(0, c.make.height())).y() < win.height()
    panel = c.left.widget(3); assert panel.widget().minimumSizeHint().width() <= panel.viewport().width()
    win.resize(1366, 728); win.go("settings")
    assert not any("tries to fix" in label.text() for label in win.findChildren(QLabel))
    win.go("edit")

    # ---- every button has a name, and the keyboard reaches it
    for b in room.findChildren(QAbstractButton):
        if isinstance(b, QPushButton) or b.objectName():
            assert (b.accessibleName() or b.text()).strip(), b
            group = b.group().buttons() if b.group() else [b]         # one of a group takes Tab, the arrows reach the others
            assert any(x.focusPolicy() & Qt.TabFocus for x in group), b.text()
    room.show_setup()
    room.pauses.buttons["tidy"].click(); room.pauses.buttons["tidy"].setFocus()
    QTest.keyClick(room.pauses.buttons["tidy"], Qt.Key_Right)
    if room.pauses.value() == "tidy": QTest.keyClick(app.focusWidget(), Qt.Key_Space)
    assert room.pauses.value() == "tighter" and p.data["options"]["pauses"] == "tighter"
    # pauses picked for a version on Cuts and captions are the newest choice once it is made, so Review has nothing newer to name
    was = json.loads(json.dumps(p.data)); words.write_bytes(had); c.draft = None; room.show_cuts("edit_v001"); until(lambda: c.pauses.isEnabled()); other = "tidy" if c.pauses.value() == "keep" else "keep"; c.pauses.buttons[other].click(); c.make.click()
    assert calls[-1][1]["pauses"] == other and p.data["options"]["pauses"] == "tighter"
    end("done", "", {"edit": "edit_v002", "videos": {}})
    assert p.data["options"]["pauses"] == other and "other pauses" not in room.chosen_since(p, p.edit("edit_v002"))
    room.show_setup(); assert room.pauses.value() == other
    # with only other changes there, the choice for the next new video stays
    p.set_option("pauses", "tighter"); room.show_cuts("edit_v001"); until(lambda: c.pauses.isEnabled()); c.draft.add({"kind": "caption", "t": 1.0, "lines": ["x"], "text": "x"}); c.update_make(); c.make.click()
    end("done", "", {"edit": "edit_v002", "videos": {}}); assert p.data["options"]["pauses"] == "tighter"
    p.data.clear(); p.data.update(was)
    c.draft = None; room.show_cuts("edit_v001"); until(lambda: c.talk is not None); c.tabs.buttons["captions"].click()
    for i in list(c.draft.of("caption")): c.undo(i)
    c.caption_box.setPlainText("Hello and welcome to\nmy boat shed")
    c.sound.close(); win.close()
    assert "my boat shed" in json.dumps(p.data["options"].get("changes")), "typed, and then the window was closed"

    # ---- a video that was put aside when the computer stopped is a finished version again
    from studio.jobs import api
    svc.jobs.interrupted = api.interrupted
    aside = Path(p.path("edit_v007/_build/Wooden_boat_take_01/first_video")); aside.mkdir(parents=True); shutil.copyfile(p.path("takes/Wooden_boat_take_01.mp4"), aside / "0")
    (aside / "names.json").write_text(json.dumps({"files": [["Wooden_boat_take_01_16x9.mp4", "0", False]]}))
    job = Path(p.path("jobs/20261225-101010-make_video")); job.mkdir(parents=True)
    (job / "job.json").write_text(json.dumps(dict(id=job.name, kind="make_video", status="running", params=dict(take="takes/Wooden_boat_take_01.mp4", out="edit_v007", fix=True))))
    later = Path(p.path("edit_v009")); shutil.copytree(p.path("edit_v001"), later); q = type(p).open(p.folder); q.refresh(); q.data.update(kept_edit="edit_v009", reviewed={"edit": "edit_v009"}); q.save()
    win.set_project(q, "edit"); assert q.edit("edit_v007")["status"] == "done" and q.data["kept_edit"] == "edit_v009" and q.data["reviewed"], "a newer version stays the one in use"
    shutil.rmtree(later); (job / "job.json").write_text((job / "job.json").read_text().replace('"done"', '"running"')); aside.mkdir(parents=True); shutil.copyfile(p.path("takes/Wooden_boat_take_01.mp4"), aside / "0")
    (aside / "names.json").write_text(json.dumps({"files": [["Wooden_boat_take_01_16x9.mp4", "0", False]]}))
    q = type(p).open(p.folder); q.refresh(); q.data["kept_edit"] = "edit_v001"; win.set_project(q, "edit")
    e = q.edit("edit_v007"); assert e["status"] == "done" and e["options"]["fix"] and q.data["kept_edit"] == "edit_v007" and "is kept" in win.notice_text.text()
    print("window passed", flush=True)
    os._exit(0)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
