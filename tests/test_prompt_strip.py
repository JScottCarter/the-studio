"""The script strip: its window, choices, keys and own microphone. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from studio.rooms.prompt_keys import GlobalKeys, windows_key
from studio.rooms.prompt_settings import DEFAULTS, StripSettings
from studio.rooms.prompter import VoiceCursor, phrases

SCRIPT = ("Four score and seven years ago our fathers brought forth on this continent a new nation. "
          "Now we are engaged in a great civil war, testing whether that nation can long endure. "
          "We are met on a great battlefield of that war. "
          "The world will little note nor long remember what we say here.")


class Store:
    def __init__(self, prompt=None):
        self.data = {"prompt": prompt}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        group, name = key.split(".")
        self.data[group] = dict(self.data[group] or {}, **{name: value})


def read(rows, *heard, index=0):
    """Where the strip stands after each thing heard."""
    cursor, out = VoiceCursor(), []
    for words in heard:
        index = cursor.update(rows, index, words)
        out.append(rows[index])
    return out


def test_the_words_follow_a_skipped_part_and_stay_through_an_ad_lib():
    rows = phrases(SCRIPT)
    # One common word, or one hearing alone, never moves the strip ahead.
    assert read(rows, "a great", "a great") == [rows[0]] * 2
    skipped = read(rows, "four score", "testing whether that nation", "testing whether that nation can")
    assert "Four score" not in skipped[-1] and rows.index(skipped[-1]) >= rows.index(
        next(row for row in rows if "testing" in row))
    ad_lib = read(rows, "four score", "four score well let me tell you", "well let me tell you something funny",
                  "something funny happened on monday")
    assert len(set(ad_lib)) == 1


def test_numbers_and_apostrophes_match_as_they_are_said():
    assert VoiceCursor().update(["It took 25 years.", "Next line here."], 0, "it took twenty five years") == 1
    assert VoiceCursor().update(["We don’t know.", "Next line here."], 0, "we dont know") == 1


def test_a_misheard_last_word_does_not_hold_the_strip():
    rows = ["these honored dead", "we take increased", "devotion to that cause"]
    cursor = VoiceCursor()
    heard = ["these honored", "these honored dad", "these honored dad"]
    assert [cursor.update(rows, 0, words) for words in heard] == [0, 0, 1]
    # A hesitation is no last word, and a word that was not said yet stays in front.
    rows = ["I want to thank my", "wonderful family."]
    assert read(rows, "I want to thank", "I want to thank uh", "I want to thank uh") == [rows[0]] * 3
    rows = ["My favourite is chocolate.", "My second is tea."]
    cursor = VoiceCursor()
    assert cursor.update(rows, 0, "my favourite is") == 0 and cursor.silence(rows, 0) == 0
    assert cursor.update(rows, 0, "chocolate") == 1


def test_private_cues_and_pauses_never_hide_the_next_words():
    rows = phrases("Hello there. // {smile} // Welcome back.")
    assert rows == ["Hello there. //", "{smile} //", "Welcome back."]
    assert phrases("Hello friends{look up}. Now go.") == ["Hello friends", "{look up}.", "Now go."]
    assert phrases("We came here, – and left.", 44) == ["We came here, – and left."] and phrases("Go. – Now.") == ["Go. –", "Now."]
    rows = ["Hello there.", "{smile}", "{look up}", "Welcome back."]
    cursor = VoiceCursor()
    assert cursor.update(rows, 0, "hello there") == 1 and cursor.silence(rows, 1) == 2
    assert cursor.update(rows, 2, "welcome back") == 3 and cursor.done


def test_other_line_lengths_keep_the_place_and_initials_are_one_word():
    text = "Once the recording is ready for my careful review we can move on to the next part."
    cursor = VoiceCursor()
    wide = phrases(text, 80)
    index = cursor.update(wide, 0, "once the recording is ready for my careful")
    cursor.silence(wide, index)
    narrow = phrases(text, 18)
    index = cursor.update(narrow, 0, "review we can")
    assert "move" in narrow[index] or "we can" in narrow[index]
    assert VoiceCursor().update(["We build with A.I.", "Every day."], 0, "we build with ai") == 1


def test_choices_are_kept_and_damaged_ones_are_left_out():
    store = Store({"width_cm": 14.5, "phrase_chars": "long", "lines": 99, "font_px": True, "places": {"A": [1]}, "mirror": True})
    chosen = StripSettings(store)
    assert (chosen["width_cm"], chosen["mirror"]) == (14.5, True)
    assert all(chosen[name] == DEFAULTS[name] for name in ("phrase_chars", "lines", "font_px", "places"))
    chosen["lines"] = 99                                    # held at the limit
    assert store.data["prompt"]["lines"] == chosen["lines"] == 8
    with pytest.raises(ValueError):
        chosen["mirror"] = "yes"


def test_a_setting_that_cannot_be_saved_still_holds():
    class Full(Store):
        def set(self, key, value):
            raise OSError("disk full")
    chosen = StripSettings(Full())
    chosen["lines"] = 5
    assert chosen["lines"] == 5


class System:
    """Stands in for Windows. Another program holds Ctrl+Alt+P."""
    def __init__(self, pressed):
        self.pressed, self.taken, self.closed = pressed, {}, False
        System.last = self

    def take(self, number, modifiers, key):
        if (modifiers, key) == windows_key("Ctrl+Alt+P"):
            return False
        self.taken[(modifiers, key)] = number
        return True

    def give_back(self, number):
        self.taken = {k: n for k, n in self.taken.items() if n != number}

    def close(self):
        self.closed = True


def test_keys_from_any_window():
    assert windows_key("Ctrl+Alt+M") == (3, ord("M")) and windows_key("F11") == (0, 0x7A)
    with pytest.raises(ValueError):
        windows_key("Ctrl+Banana")
    done = []
    keys = GlobalKeys((), System)
    keys.add("mouse", "Mouse through", "F11, Ctrl+Alt+T", lambda: done.append("mouse"))
    keys.add("pause", "Pause words", "Ctrl+Alt+P", lambda: done.append("pause"))
    keys.start()
    system = System.last
    keys.add("late", "Marker", "Ctrl+Alt+M", lambda: done.append("late"))      # registered while they are on
    assert system.pressed(system.taken[windows_key("F11")]) and system.pressed(system.taken[windows_key("Ctrl+Alt+M")])
    assert done == ["mouse", "late"] and not system.pressed(7)
    notes = {label: note for label, _, note in keys.rows()}
    assert "another program" in notes["Pause words"] and not notes["Mouse through"] and not notes["Marker"]
    keys.stop()
    assert system.closed and not system.taken and not keys.on


def test_the_strip_window(tmp_path):
    run(tmp_path, "strip")


def test_large_words_and_the_move_to_the_second_camera(tmp_path):
    screens = [dict(name=name, x=x, y=y, width=1707, height=960, logicalDpi=96, logicalBaseDpi=96, dpr=1)
               for name, x, y in (("Laptop", 0, 0), ("Monitor", -1707, -300))]
    (tmp_path / "screens.json").write_text(json.dumps({"screens": screens}), encoding="utf-8")
    run(tmp_path, "second camera", ":configfile=screens.json")


def run(tmp_path, checks, screens=""):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen" + screens, PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1")
    for key in ("TEMP", "TMP", "HOME", "APPDATA", "LOCALAPPDATA", "STUDIO_HOME", "USERPROFILE"):
        env[key] = str(tmp_path)
    child = subprocess.run([sys.executable, "-B", __file__, str(tmp_path), checks], env=env, cwd=tmp_path,
                           capture_output=True, text=True, timeout=60)
    assert child.returncode == 0 and checks + " checks passed" in child.stdout, child.stdout + child.stderr


def stage(work):
    """Record with devices that stand in for real ones."""
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    from studio.project.store import Project
    from studio.rooms import capture, take_files
    from studio.settings.store import Settings
    from studio.shell import theme

    app = QApplication([])
    app.setStyleSheet(theme.qss("dark"))
    app.setQuitOnLastWindowClosed(False)
    errors = []
    sys.excepthook = lambda kind, value, tb: (errors.append(value), sys.__excepthook__(kind, value, tb))
    settings = Settings(os.path.join(work, "settings.json"))
    parent = QWidget()
    parent.services = SimpleNamespace(settings=settings)
    project = Project.create("Strip", work)
    take_files.save_script(project, SCRIPT)

    class Devices:
        def __init__(self, dialog):
            self.audio = self.stream = None
            device = lambda name: SimpleNamespace(id=lambda: name, description=lambda: name)
            self.mics, self.cameras = [[device(n) for n in names] for names in (("Desk mic", "Headset"), ("Webcam", "Phone"))]
            for box, devices in ((dialog.mics, self.mics), (dialog.cameras, self.cameras)):
                for one in devices:
                    box.addItem(one.description(), one)
        def close(self): pass
        def stop_audio(self): pass
        def end_take(self): pass
        def preview(self): pass

    def record():
        dialog = capture.Capture(parent, project, {}, Devices)
        dialog.show()
        QTest.qWait(30)
        return dialog, dialog.prompt, dialog.prompt.window_box
    return app, record, settings, take_files, project, errors


def exercise(work):
    from unittest.mock import patch
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog
    from studio.rooms import prompt_keys, prompt_window, voice

    app, record, settings, _, _, errors = stage(work)

    # A narrow strip at the top edge, as tall as three lines, without a title bar.
    settings.set("prompt", {"lines": 8})
    d, strip, box = record()
    assert strip.screen_area.lines == 3 and strip.settings["lines"] == 8 and d.same_script()
    strip.set_lines(3)
    assert not strip.floating and max(map(len, d.rows)) <= 18
    d.seek(6)
    strip.detach.click()
    QTest.qWait(50)
    cm = prompt_window.pixels_per_cm(box.screen())
    assert strip.floating and box.windowFlags() & Qt.FramelessWindowHint and box.y() == 0
    assert abs(box.width() - 18 * cm) <= 1
    area = strip.screen_area
    assert area.on_top and area.height() == area.minimumHeight()
    three, before = area.height(), box.y()
    strip.set_lines(5)
    assert area.height() > three and box.y() == before
    strip.set_lines(3)
    assert area.height() == three

    # Every line fits without being broken again.
    assert all(area.cue(i).lineCount() == 1 for i in range(len(d.rows)))

    # Other line lengths keep the place in the script, and the counts that takes are saved with.
    def said():
        return " ".join(d.rows[:d.index]).split()
    words, held = said(), d.rows[d.index].split()[0]
    d.first = d.index                                       # as when this line is read again
    assert strip.set_phrase(44) and max(map(len, d.rows)) > 18 and d.first == d.index
    d.first = 0
    assert len(said()) <= len(words) < len(said()) + len(d.rows[d.index].split()) and held in d.rows[d.index]
    assert d.cue_word_counts == [len(row.split()) for row in d.rows] and settings.get("prompt")["phrase_chars"] == 44
    d.phase, rows = "recording", d.rows
    strip.show_options()
    strip.options.phrase.setValue(20)
    assert d.rows is rows and strip.options.phrase.value() == 44 and "during a take" in strip.options.note.text()
    d.phase = "setup"
    assert strip.set_phrase(18)

    # Inside Record the strip stays small enough for Record's own buttons.
    strip.set_lines(8); strip.set_font(96)
    assert area.lines == 8 and box.height() <= box.screen().geometry().height()         # as large as eight lines allow
    assert all(area.cue(i).lineCount() == 1 for i in range(len(d.rows)))
    strip.toggle_window()
    assert strip.font_px <= strip.docked_most() and (area.lines + 1) * (area.line_height + area.gap) <= strip.docked_room()
    strip.toggle_window()
    strip.set_font(0); strip.set_lines(3)
    # Nothing visible may lead only to a dead end: the options open from Record too, and with a key.
    assert strip.aside.isVisible()

    # The mouse goes through, and there is always a way back that needs no key.
    strip.set_click_through(True)
    assert box.windowHandle().flags() & Qt.WindowTransparentForInput and strip.way_out.isVisible()
    assert strip.options.click.isChecked()
    strip.set_background(100)                                # Windows makes the window anew here
    assert strip.floating and box.windowHandle().flags() & Qt.WindowTransparentForInput
    strip.way_out.click()
    assert strip.floating and not box.windowHandle().flags() & Qt.WindowTransparentForInput and not strip.way_out.isVisible()
    strip.set_background(60)
    strip.set_click_through(True)
    box.close()
    assert not strip.click_through and not strip.way_out.isVisible() and strip.window() is d
    strip.toggle_window()

    # The words are mirrored, not the buttons.
    plain = area.grab().toImage()
    strip.set_look("mirror", True)
    turned = area.grab().toImage()
    assert turned != plain
    flipped = turned.flipped(Qt.Horizontal)
    lit = lambda image: {(x // 6, y // 6) for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
                         if image.pixelColor(x, y).lightness() > 150}
    assert len(lit(flipped) ^ lit(plain)) < .4 * len(lit(plain))
    strip.set_look("mirror", False)

    # The place is kept for each camera, and Record closing keeps the strip floating for next time.
    box.move(40, 90)
    strip.remember_place()
    d.cameras.setCurrentIndex(1)
    assert (box.x(), box.y()) != (40, 90) and settings.get("prompt")["places"]
    d.cameras.setCurrentIndex(0)
    assert (box.x(), box.y()) == (40, 90)
    strip.set_width(16)
    QTest.qWait(700)
    strip.snap()
    assert box.y() == 0 and abs(settings.get("prompt")["width_cm"] - 16) < .2
    strip.set_buttons(False)
    assert not strip.controls.isVisible() and strip.floating

    # Another microphone may move the words. The choice is made in the options.
    listen = strip.options.listen_on
    assert [listen.itemText(i) for i in range(listen.count())] == ["Recording mic", "Desk mic", "Headset"]
    listen.setCurrentIndex(2); listen.activated.emit(2)
    assert settings.get("prompt")["follow_mic"] == "Headset"
    d.tools = {"python": sys.executable, "hf_home": work}
    opened = []

    class Second:
        def __init__(self, dialog, name, hear, lost):
            opened.append(name); self.hear = hear; self.closed = False
        def close(self): self.closed = True

    with patch.object(voice, "FollowMicrophone", Second), patch.object(voice.QProcess, "start", lambda *a: None):
        voices = voice.Voice(d)
        voices.begin()
        voices.ready = True
        voices.feed(b"\0" * 4, 1)
        assert opened == ["Headset"] and voices.tail == b""          # the recording's sound does not reach the words
        voices.mic.hear(b"\0" * 4, 1)
        assert voices.tail == b"\0" * 4
        second = voices.mic
        voices.close()
        assert second.closed and voices.mic is None
        d.mics.removeItem(1)                                         # unplugged since
        strip.options.refresh()
        assert listen.currentText() == "Headset (not connected)"

    d.cleanup() if hasattr(d, "cleanup") else d.close()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    d.hide()

    # Next time: the same strip, by itself. A key of another program is named.
    with patch.object(prompt_keys.sys, "platform", "win32"), patch.object(prompt_keys, "WindowsKeys", System), \
            patch.object(prompt_keys, "hide_from_capture", lambda window, hidden: False):
        d, strip, box = record()
        assert strip.floating and strip.keys.on and not strip.controls.isVisible()
        strip.show_options()
        assert "another program" in strip.options.keys.text()
        system = System.last
        steady, f11 = windows_key("Ctrl+Up"), windows_key("F11")
        d.mode.setCurrentIndex(1)
        assert steady not in system.taken and f11 in system.taken
        d.mode.setCurrentIndex(0)
        assert steady in system.taken
        strip.toggle_window()
        assert f11 not in system.taken                              # of no use now, so other programs have it
        strip.toggle_window()
        question = QDialog(d)
        question.setModal(True)
        question.show()
        assert system.pressed(system.taken[f11]) and not strip.click_through        # a question in front is answered first
        question.close()
        system.pressed(system.taken[f11])
        assert strip.click_through
        strip.set_click_through(False)
        strip.can_hide = True
        strip.set_hidden_from_capture(True)                          # Windows refuses: say it, and do not claim it
        assert "will be seen" in strip.options.note.text() and not strip.options.hide_capture.isChecked()
        strip.set_global_keys(False)
        assert system.closed
        strip.set_global_keys(True)
        d.cleanup()
        assert System.last.closed and not System.last.taken
        last = System.last
        strip.set_global_keys(True)                                 # Record has ended: nothing is taken again
        assert System.last is last and not strip.keys.on
    d.hide()
    assert not errors
    print("strip checks passed")


def exercise_second(work):
    """Large words beside long private cues, and the move to camera 2 and back, on two screens."""
    app, record, settings, take_files, project, errors = stage(work)
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    here, there = QGuiApplication.screens()
    direction = "{back to the room, slower now, and let every single one of these words land before you even think of the next one, then breathe}"
    take_files.save_script(project, "Hello there my friends.\n" + direction + "\n{camera 2} Now look this way.\nAnd back to you.")

    for floating in (True, False):
        settings.set("prompt", {})
        d, strip, box = record()
        area = strip.screen_area
        row = next(i for i, text in enumerate(d.rows) if text.startswith("{camera 2"))
        after = next(i for i, text in enumerate(d.rows) if text.startswith("And back"))
        if floating:
            strip.toggle_window()
            QTest.qWait(50)
        # A direction of 130 letters does not make the words small, and does not fill the strip.
        assert strip.font_px >= 40 and all(area.cue(i).lineCount() == 1 for i, text in enumerate(d.rows) if not area.small(text))
        assert area.cue(d.rows.index(direction)).boundingRect().height() < 2.6 * area.line_height
        assert area.cue(row).font().pixelSize() == strip.font_px and area.cue(row).text() == "Look at camera 2"
        # The size can be changed on the floating strip too, and it gets wider rather than breaking a line.
        assert strip.larger.isVisible() and strip.smaller.isVisible()
        if floating:
            wide, size = box.width(), strip.font_px
            for _ in range(8):
                strip.larger.click()
            assert strip.font_px == min(size + 32, strip.floating_most(here)) > size + 20 and box.width() > wide
            assert all(area.cue(i).lineCount() == 1 for i, text in enumerate(d.rows) if not area.small(text))
            box.move(30, 70)
            QTest.qWait(600)
        kept = dict(settings.get("prompt"))
        place = box.pos()

        # Only while camera 2 records.
        d.logged_row = None
        d.start_clock()
        d.checkpoint, d.paused, d.clock = lambda *a, **k: None, True, SimpleNamespace(event=lambda *a: None, close=lambda: None)
        d.phase = "recording"
        d.seek(row)
        assert not strip.away and strip.floating == floating
        d.second.recording = True
        d.seek(row - 1); d.seek(row)
        QTest.qWait(700)
        assert strip.away and strip.floating and box.screen() is there and box.y() == there.geometry().top()
        d.seek(after)
        QTest.qWait(700)
        assert not strip.away and strip.floating == floating
        if floating:
            assert box.pos() == place and box.screen() is here
        now = settings.get("prompt")
        assert all(now.get(key) == kept.get(key) for key in ("places", "screen", "width_cm", "font_px")) and not now.get("second_screen")

        # Docked by hand there: it stays docked for this take. The end of a take always brings it back.
        d.seek(row)
        assert strip.away
        if not floating:
            box.close()
            d.seek(row + 1)
            assert not strip.away and not strip.floating
            d.phase = "ready"; strip.update_state()
            d.phase = "recording"; strip.update_state()
            assert strip.away
        d.phase = "checking file"
        strip.update_state()
        assert not strip.away and strip.floating == floating

        # Its place for camera 2 is chosen by dragging, also on the same screen, and not in a take.
        strip.show_options()
        strip.options.second_place.click()
        assert strip.away and strip.floating and "Drag" in strip.options.note.text()
        QTest.qWait(50)
        spot = here.geometry().topLeft()
        box.move(spot.x() + 120, spot.y() + 200)
        QTest.qWait(600)
        strip.options.second_place.click()
        assert not strip.away and strip.floating == floating and not strip.options.note.text()
        assert settings.get("prompt")["second_screen"] == strip._screen_name(here)
        d.phase = "recording"
        d.seek(row) if d.index != row else strip.update_state()
        QTest.qWait(50)
        assert strip.away and (box.x(), box.y()) == (spot.x() + 120, spot.y() + 200)
        assert not strip.place_for_second(True)
        strip.options.follow.click()                            # the person wants it to stay
        assert not strip.away and settings.get("prompt")["follow_camera"] is False
        strip.options.follow.click()
        assert strip.away
        d.phase = "ready"; strip.update_state()
        d.second.recording = False

        # Closing the options ends the choosing too.
        strip.show_options()
        strip.options.second_place.click()
        assert strip.away
        strip.options.close()
        assert not strip.away and not strip.placing and not strip.message
        # Larger words at camera 2 are no other place for it, and a fault in the move never reaches the take.
        strip.settings["second_screen"] = ""
        d.second.recording = True
        d.index, d.phase = row, "recording"; strip.update_state()
        QTest.qWait(50)
        assert strip.away and box.screen() is there
        strip.larger.click()
        QTest.qWait(600)
        assert not settings.get("prompt")["second_screen"]
        d.phase = "ready"; strip.update_state()
        QTest.qWait(50)
        assert not strip.away and all(area.cue(i).lineCount() == 1 for i, text in enumerate(d.rows) if not area.small(text))
        real, strip.go_to_camera = strip.go_to_camera, lambda number: 1 / 0
        d.phase = "recording"; strip.update_state()
        d.phase = "ready"; strip.go_to_camera = real; strip.update_state()

        # A take that begins while the place is being chosen begins at camera 1.
        strip.place_for_second(True)
        assert strip.away
        d.index, d.phase = 0, "recording"; strip.update_state()
        assert not strip.away and not strip.placing
        d.phase = "ready"

        # Record closing while it is there: next time it is as the person left it.
        strip.place_for_second(True)
        d.cleanup(); d.hide()
        assert bool(settings.get("prompt").get("floating")) == floating
    assert not errors
    print("second camera checks passed")


if __name__ == "__main__":
    (exercise if sys.argv[2] == "strip" else exercise_second)(sys.argv[1])
