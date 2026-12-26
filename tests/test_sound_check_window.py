"""The sound check window, offscreen, with stand-ins for the microphones, the measuring and the kept settings.
SPDX-License-Identifier: GPL-3.0-or-later

    python tests/test_sound_check_window.py <empty folder> [<folder for pictures>]
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import types
import wave


def test_the_sound_check_window():
    # A process of its own: it needs a Qt application with windows, and its stand-ins must not reach other tests.
    with tempfile.TemporaryDirectory(prefix="st_", ignore_cleanup_errors=True) as home:
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), STUDIO_HOME=home,
                   PYTHONDONTWRITEBYTECODE="1", QT_QPA_PLATFORM="offscreen")
        if os.name == "nt": env.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
        done = subprocess.run([sys.executable, "-B", __file__, home], env=env, capture_output=True, text=True,
                              errors="replace", timeout=120)
        assert done.returncode == 0 and "sound check passed" in done.stdout and "Traceback" not in done.stderr, done.stdout + done.stderr


# ---------------------------------------------------------------- stand-ins, with the interfaces of the real parts
class Mics(types.ModuleType):
    def __init__(self):
        super().__init__("studio.rooms.mics")
        M = lambda i, name, default=False, headset=False: types.SimpleNamespace(id=i, name=name, default=default, headset=headset)
        self.all = [M("a", "Microphone Array (Realtek(R) Audio)", True), M("b", "Shure MV7 | USB~Audio"),
                    M("c", "Headset (AirPods Pro Hands-Free AG Audio)", headset=True)]
        self.levels, self.can_set, self.recorders, self.start_problem = {"a": 90, "b": 80, "c": 100}, True, [], None
        self.asked_levels = []

    def list_mics(self): return list(self.all)
    def can_raw(self, i): return i != "c"
    def level(self, i): return self.levels.get(i)

    def set_level(self, i, value):
        self.asked_levels.append((i, value))
        if self.can_set: self.levels[i] = value
        return self.can_set

    def Recorder(self, wanted):
        self.recorders.append(Recorder(self, wanted))
        return self.recorders[-1]


class Recorder:
    def __init__(self, mics, wanted):
        self.mics, self.wanted, self.errors, self.running, self.loud = mics, wanted, {}, False, -18.0
        self.started = [None] * len(wanted)

    def start(self):
        if self.mics.start_problem: raise self.mics.start_problem
        self.running = True
        for _, _, path in self.wanted: Path(path).write_bytes(b"half a recording")

    def begin(self, at): self.started = [None if k in self.errors else at for k in range(len(self.wanted))]
    def peaks(self): return [self.loud - 4 * k for k in range(len(self.wanted))]
    def stop(self): self.running = False


def tone(path, seconds=3):
    import numpy as np
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(8000)
        f.writeframes((np.sin(np.arange(8000 * seconds) * .3) * 3000).astype("<i2").tobytes())


def make_result(items, pick=None, again=None, blend=True):
    """What the engine's sound_check.py writes: see its last lines."""
    from studio.rooms.sound_check_window import STYLE_NAME
    names = list(dict.fromkeys(i[1] for i in items))
    cands = [dict(n=n, mic=mic, mode=mode, level=level, score=44 - 5 * names.index(mic) - (3 if mode == "default" else 0), top=-9.0,
                  snr=38.2 - 6 * names.index(mic), noise=-62.0, reach=16000 - 6000 * names.index(mic), echo="low", clipped=0, seconds=14.2)
             for n, mic, mode, level in items]
    cands.sort(key=lambda c: -c["score"])
    best = next((c for c in cands if c["n"] == pick), cands[0])
    profiles = {k: dict(eq=[0.0] * 24, style=k) for k in STYLE_NAME}
    level = best["level"]
    advice = ["The room seems to echo. Get closer to the mic, a hand's width away, or record near curtains, a sofa or a bed.",
              "This mic stops at about 8 kHz (hardware). The settings add some air back; a USB podcast mic is the real fix.",
              "Room noise is only 24 dB under your voice (40 or more is good). Move closer and switch off fans or heating.",
              "There is mains hum in the room tone (a charger or lamp near the mic or its cable)."]
    if again and level is None: advice.insert(0, "Too quiet. Turn the microphone up in your computer's sound settings, then read once more.")
    elif again:                                 # the real engine changes only a level that it knows
        level = again
        advice.insert(0, "Mic level goes from %d to %d (loud words reached -2 dBFS)." % (best["level"], again))
    other = next((m for m in names if m != best["mic"]), None)
    return dict(candidates=cands, pick=best["n"], mic=best["mic"], mode=best["mode"], level=level, again=bool(again), advice=advice,
                settings=["Low cut at 85 Hz (your voice sits at about 112 Hz)", "Room noise turned down 9 dB",
                          "Tone: body +1.5 dB, boxiness -2.0 dB, clarity +1.2 dB, brightness +0.8 dB",
                          "Compressor 2.4 to 1 (your loud and soft words are 14 dB apart)"],
                profiles=profiles, measured=dict(before=dict(snr=38.2), after={}),
                blend=dict(mic=other, reach=16000, snr=36.0, info=dict(ok=True, lag=12), profiles={k: dict(p, blend=1) for k, p in profiles.items()},
                           line="%s adds the top end: 16 kHz, up from 10, noise still 36 dB under your voice" % other) if blend and other else None)


def fake_run():
    from PySide6.QtCore import QObject, Signal

    class Measure(QObject):
        progress, done, failed = Signal(str), Signal(dict), Signal(str)
        made = []

        def __init__(self, tools, parent=None):
            super().__init__(parent)
            self.tools, self.running = tools, False
            Measure.made.append(self)

        def start(self, folder, items, pick=None, fixed_level=False):
            self.folder, self.items, self.pick, self.fixed, self.running = Path(folder), items, pick, fixed_level, True

        def finish(self, **how):
            from studio.rooms.sound_check_window import STYLE_NAME
            result = make_result(self.items, self.pick, **how)
            for name in ["before"] + ["after_" + k for k in STYLE_NAME] + (["blend_" + k for k in STYLE_NAME] if result["blend"] else []):
                tone(self.folder / (name + ".wav"))
            (self.folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
            self.running = False
            self.done.emit(result)

        def stop(self): self.running = False

    module = types.ModuleType("studio.rooms.sound_check_run")
    module.Measure = Measure
    return module


class Kept(types.ModuleType):
    def __init__(self, home):
        super().__init__("studio.rooms.mic_settings")
        self.kept, self.home, self.problem = {}, Path(home), None

    def load(self, i): return self.kept.get(i)
    def last_folder(self): return self.home / "sound_check" / "last"

    def save(self, i, settings):
        if self.problem: raise self.problem
        json.dumps(settings)
        self.kept[i] = settings


def main(home, pictures=None):
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QProgressBar, QSlider

    import studio.rooms
    from studio.rooms import sound_check_window as sc
    from studio.shell import services, theme

    app = QApplication([])
    mics, run, kept = Mics(), fake_run(), Kept(home)
    for name, part in (("mics", mics), ("sound_check_run", run), ("mic_settings", kept)):
        sys.modules["studio.rooms." + name] = part
        setattr(studio.rooms, name, part)
    svc = services.default(speed=0)
    svc.fake = False
    state = types.SimpleNamespace(name="engine_site", state="ready")
    all_parts, svc.setup.status = svc.setup.status, lambda: [state]
    svc.setup.tools = lambda: {"python": sys.executable}
    time = types.SimpleNamespace(now=100.0)
    last = kept.last_folder()

    def opened():
        d = sc.SoundCheck(None, svc, now=lambda: time.now)
        d.tick.setInterval(10 ** 6)             # the test moves the time itself
        d.show(); app.processEvents()
        return d

    def press(b):
        """A deliberate press: some time after the last change."""
        time.now += 1; b.click(); app.processEvents()

    def pass_time(d, seconds):
        time.now += seconds
        d.listen(); app.processEvents()

    def read(d, seconds=15):
        """From a pressed Start to the measuring."""
        rec = mics.recorders[-1]
        assert d.stage == "quiet" and rec.running
        rec.begin(time.now); pass_time(d, 1)
        assert "3 more seconds" in d.line_text.text() and not d.done_reading.isEnabled()
        pass_time(d, 2.6); assert d.stage == "reading" and not d.done_reading.isEnabled()
        d.finish_reading(); assert d.stage == "reading"                                     # not before 8 seconds
        pass_time(d, seconds)
        if d.stage == "reading": press(d.done_reading)
        assert d.stage == "measuring" and not rec.running
        return run.Measure.made[-1]

    def shown(d): return " ".join(x.text() for x in d.findChildren(QLabel) if x.isVisible())
    def clean(): return not last.with_name("last_new").exists() and not last.with_name("last_old").exists()

    # ---- choosing: headsets start unticked, and nothing ticked cannot start
    d = opened()
    assert [b.isChecked() for b in d.boxes.values()] == [True, True, False]
    assert "telephone" in shown(d) and "video call" in shown(d) and "Nothing is sent anywhere" in shown(d) and sc.PASSAGE in shown(d)
    assert not d.open_last.isVisible() and d.start.isEnabled() and not d.none_ticked.isVisible()
    for b in d.boxes.values(): b.setChecked(False)
    assert d.none_ticked.isVisible() and not d.start.isEnabled()
    for i in "ab": d.boxes[i].setChecked(True)
    d.devices_changed(); assert [b.isChecked() for b in d.boxes.values()] == [True, True, False]        # a new list keeps the ticks

    # ---- a second window cannot start a second check
    twin = opened()
    assert "already open" in twin.note.text() and not twin.start.isEnabled() and not twin.open_last.isVisible()
    twin.close()

    # ---- recording: raw and default for each, a second press does nothing, Escape stops without closing
    press(d.start); d.start_ticked()
    assert len(mics.recorders) == 1 and [x[:2] for x in mics.recorders[0].wanted] == [("a", "raw"), ("a", "default"), ("b", "raw"), ("b", "default")]
    assert d.lead.text().endswith("Do not read yet.") and len(d.bars.rows) == 2
    QTest.keyClick(d, Qt.Key_Escape)
    assert d.isVisible() and d.stage == "choose" and not mics.recorders[0].running and "Nothing from it was kept" in d.note.text() and clean()

    # ---- one microphone is unplugged and the other goes on; then both are gone
    press(d.start)
    rec = mics.recorders[-1]; rec.begin(time.now); pass_time(d, 1)
    rec.errors.update({0: "It was unplugged.", 1: "It was unplugged."}); pass_time(d, 3)
    assert d.stage == "reading" and "Realtek" in d.note.text() and "others go on" in d.note.text() and "Stopped" in shown(d)
    assert d.bars.rows["b"][0].value() > 20
    rec.errors.update({2: "It was unplugged.", 3: "It was unplugged."}); pass_time(d, .1)
    assert d.stage == "choose" and "No microphone is recording" in d.note.text() and not rec.running and clean()

    # ---- nothing arrives, and a start that fails: a sentence and no raw error text
    press(d.start); pass_time(d, 2); assert d.stage == "quiet"
    pass_time(d, 7); assert d.stage == "choose" and "No sound arrived" in d.note.text() and not mics.recorders[-1].running
    mics.start_problem = OSError("[Errno -9996] 0x88890004"); press(d.start)
    assert d.stage == "choose" and "could not start" in d.note.text() and "Errno" not in shown(d) and clean()
    mics.start_problem = None

    # ---- a measurement that fails, and one that is cancelled
    press(d.start); m = read(d); m.failed.emit("I heard almost no speech. Read the passage out loud.")
    assert d.stage == "choose" and d.note.text() == "I heard almost no speech. Read the passage out loud." and clean()
    press(d.start); m = read(d); m.failed.emit("Traceback (most recent call last):\n  File")
    assert d.note.text() == d.no_measure and not d.open_last.isVisible()
    press(d.start); m = read(d); press(d.cancel)
    assert not m.running and d.stage == "choose" and clean()

    # ---- the time runs out by itself, and the level was wrong
    press(d.start); m = read(d, 36)
    assert m.items[0] == (1, "Microphone Array (Realtek(R) Audio)", "raw", 90) and "~" not in m.items[2][1] and "|" not in m.items[2][1] and not m.fixed
    m.progress.emit("Making the six styles"); assert d.doing.text() == "Making the six styles"
    m.finish(again=63); app.processEvents()
    assert d.stage == "result" and "sounds best" in d.winner.text() and (last / "result.json").is_file() and (last / "chk_1.wav").is_file() and clean()
    assert "too loud" in d.level_text.text() and "from 90 to 63" in d.level_text.text() and d.again.property("kind") == "primary"
    assert mics.levels["a"] == 90 and not mics.asked_levels                     # nothing changes without a press
    assert d.advice.text().count("•") == 2 and "Mic level goes" not in d.advice.text() and "hardware" not in d.advice.text()
    mics.can_set = False; d.set_level.click()
    assert "could not change" in d.level_text.text() and d.level_now is None        # a level that was wrong is not kept
    mics.can_set = True; d.show_level_advice(); d.set_level.click()
    assert mics.levels["a"] == d.level_now == 63 and "now 63" in d.level_text.text() and "was 90" in d.level_text.text() and not d.set_level.isVisible()

    # ---- check again goes straight to the quiet with the same microphones; cancelled, the old result is still there
    before = (last / "result.json").read_bytes()
    press(d.again); assert d.stage == "quiet" and len(mics.recorders[-1].wanted) == 4
    press(d.cancel); assert d.stage == "result" and "stopped" in d.note.text() and (last / "result.json").read_bytes() == before
    press(d.again); m = read(d); assert m.items[0][3] == 63
    m.finish(); app.processEvents()
    assert not d.level_box.isVisible() and d.use.property("kind") == "primary"

    # ---- hearing: the same place in every version
    def wait(test):
        for _ in range(300):
            if test(): return
            QTest.qWait(10)
        raise AssertionError((d.player.file, d.player.pending, d.player.status.text(), d.player.player.mediaStatus()))
    p = d.player
    wait(lambda: not p.pending); assert p.player.duration() > 2900 and p.file.name == "after_natural.wav" and not p.player.isPlaying()
    p.move_to(1500); d.hear.buttons["warm"].click(); wait(lambda: not p.pending)
    assert p.file.name == "after_warm.wav" and p.player.position() >= 1400
    d.hear.buttons["before"].click(); wait(lambda: not p.pending)
    assert p.file.name == "before.wav" and "Warm" in d.keeping.text()
    d.hear.buttons["warm"].click(); d.with_second.click(); wait(lambda: not p.pending)
    assert p.file.name == "blend_warm.wav" and "second microphone" in d.keeping.text() and "adds the top end" in d.second_text.text()
    p.player.pause(); p.seek.setFocus(); at = p.player.position(); QTest.keyClick(p.seek, Qt.Key_Left); assert p.player.position() < at, (at, p.player.position(), p.seek.value(), p.seek.maximum())

    # ---- keeping
    kept.problem = OSError("[Errno 28]"); press(d.use); assert "could not be saved" in d.note.text() and not d.saved_for
    kept.problem = None; press(d.use); s = kept.kept["a"]
    assert (s["mic_id"], s["mode"], s["level"], s["taste"], s["profile"]["style"]) == ("a", "raw", 63, "warm", "warm")
    assert s["blend"]["mic_id"] == "b" and s["blend"]["profile"]["blend"] == 1 and s["blend"]["info"]["ok"] and s["measured"] == {"snr": 38.2}
    assert set(s) == {"mic", "mic_id", "mode", "level", "taste", "saved", "profile", "measured", "advice", "blend"}
    assert "Saved" == d.use.text() and not d.use.isEnabled() and "Warm" in d.saved_for
    d.hear.buttons["jazz"].click(); assert d.use.isEnabled()

    # ---- the details are folded away; another recording can win
    assert not d.details.isVisible(); d.more.click(); assert d.details.isVisible() and "Score 44" in shown(d) and "The folder" in shown(d)
    d.findChild(QAbstractButton, "use_3").click(); m = run.Measure.made[-1]
    assert m.pick == 3 and d.stage == "measuring" and (m.folder / "chk_3.wav").is_file()
    m.failed.emit(""); assert d.stage == "result" and d.result["pick"] == 1 and "could not be measured" in d.note.text()
    d.findChild(QAbstractButton, "use_3").click(); run.Measure.made[-1].finish()
    wait(lambda: d.stage == "result")                # Windows may hold the old folder for a moment: it is tried again
    assert d.winner.text().startswith("You chose Shure MV7") and d.item["mic_id"] == "b"

    # ---- closing in the middle: no recording and no process is left, and a sentence says so
    press(d.again); rec = mics.recorders[-1]; d.close()
    assert not rec.running and "closed before it finished" in d.last_word and clean() and d.stage == "closed"
    d.deleteLater()
    d = opened(); assert d.open_last.isVisible()
    press(d.start); m = read(d); d.close(); assert not m.running and clean() and "closed before" in d.last_word

    # ---- opening the last check measures nothing, also without microphones or editing parts
    made = len(run.Measure.made)
    state.state, everything, mics.all = "missing", mics.all, []
    d = opened()
    assert "Get the parts" in d.note.text() and "No microphone was found" in shown(d) and not d.start.isEnabled() and d.open_last.isEnabled()
    press(d.open_last); app.processEvents()
    assert d.stage == "result" and d.winner.text().startswith("You chose Shure") and len(run.Measure.made) == made and not d.again.isEnabled()
    assert all(not b.isEnabled() for b in d.details.findChildren(QAbstractButton))
    press(d.use); assert kept.kept["b"]["mic_id"] == "b"
    d.close()
    state.state = "ready"
    d = opened(); d.show_last(); press(d.again); assert d.stage == "choose" and "not connected" in d.note.text()
    mics.all = everything; d.devices_changed(); assert d.start.isEnabled() and len(d.boxes) == 3
    d.close()

    # ---- after a power cut in the middle of the change of folders the last check is still there; a damaged one is not offered
    last.rename(last.with_name("last_old")); d = opened(); assert d.open_last.isVisible() and clean(); d.close()
    good = (last / "result.json").read_text(encoding="utf-8")
    (last / "result.json").write_text('{"pick": 1}'); d = opened(); assert not d.open_last.isVisible(); d.close()
    (last / "result.json").write_text(good, encoding="utf-8")

    # ---- where the level cannot be read, words and no numbers
    mics.levels = {}
    d = opened(); press(d.start); m = read(d); assert m.fixed and m.items[0][3] is None
    m.finish(again=80, blend=False); app.processEvents()
    assert d.level_text.text().startswith("Too quiet. Turn the microphone up") and not d.set_level.isVisible() and not d.with_second.isVisible()
    press(d.use); assert kept.kept["a"]["level"] is None and kept.kept["a"]["blend"] is None
    d.close()
    mics.levels = {"a": 90, "b": 80, "c": 100}

    # ---- a second press does nothing, by keyboard or mouse, and Enter works like Space
    d = opened(); time.now += 1
    space = lambda: QTest.keyClick(d.focusWidget(), Qt.Key_Space)
    d.start.setFocus(); space(); space()
    assert d.stage == "quiet" and d.focusWidget() is d.lead
    d.cancel.click(); assert d.stage == "quiet"
    m = read(d); space(); d.cancel.click()
    assert d.stage == "measuring" and d.focusWidget() is d.doing
    m.finish(again=63); app.processEvents()
    kept.kept.clear(); d.use.click(); assert not kept.kept
    press(d.use); assert kept.kept["a"]["level"] is None and "selects this microphone" in d.saved_for
    d.shut.click(); assert d.isVisible()
    d.again.setFocus(); time.now += 1; QTest.keyClick(d.again, Qt.Key_Return); assert d.stage == "quiet"
    spot = d.cancel.mapTo(d, d.cancel.rect().center()); n = len(mics.recorders); time.now += 1
    QTest.mouseDClick(d.windowHandle(), Qt.LeftButton, Qt.NoModifier, spot); app.processEvents()
    assert d.stage == "result" and len(mics.recorders) == n
    assert not any(b.isVisible() and b.rect().contains(b.mapFrom(d, spot)) for b in (d.use, d.again, d.shut))
    d.close()

    # ---- closing without "Use these settings" says that nothing changed; the second microphone comes back as it was kept
    d = opened(); press(d.open_last); assert not d.with_second.isChecked(); d.close()
    assert d.last_word == "No settings were changed."
    d = opened(); press(d.open_last); press(d.set_level); d.close(); assert "Only the microphone's level" in d.last_word
    mics.levels["a"] = 90
    d = opened(); press(d.open_last); d.with_second.click(); press(d.use); d.close()
    d = opened(); press(d.open_last); assert d.with_second.isChecked() and "second microphone" in d.keeping.text(); d.close()

    # ---- a last check that an older Studio wrote or that was damaged: a sentence, and the window goes on
    result, session = (json.loads((last / n).read_text(encoding="utf-8")) for n in ("result.json", "session.json"))
    for bad_result, bad_session in ((result, dict(session, when="yesterday")), (result, [1]), (result, dict(session, items=[{"n": 1}])),
                                    ({k: v for k, v in result.items() if k != "mode"}, session), (dict(result, blend=dict(mic="x")), dict(session, items=3))):
        (last / "result.json").write_text(json.dumps(bad_result)); (last / "session.json").write_text(json.dumps(bad_session))
        d = opened(); press(d.open_last)
        assert d.stage == "choose" and "could not be opened. Please make a new one" in d.note.text() and d.start.isEnabled(), d.stage
        d.close(); assert not d.last_word
    (last / "result.json").write_text(json.dumps(result)); (last / "session.json").write_text(json.dumps(session))

    # ---- another program holds the last check's folder: tried again, then shown from where it is, and nothing is lost
    real, held = sc.CheckFolder.move, [True]

    def move(a, b):
        if held[0] and Path(a) == last: raise PermissionError(13, "in use")
        real(a, b)
    sc.CheckFolder.move = staticmethod(move)
    d = opened(); d.retry.setInterval(1)
    press(d.start); read(d).finish(); assert d.stage == "measuring" and d.retry.isActive()
    held[0] = False; wait_for = lambda test: next((True for _ in range(300) if test() or QTest.qWait(10)), False)
    assert wait_for(lambda: d.stage == "result") and clean() and not d.note.text()
    held[0] = True; before = (last / "session.json").read_bytes()
    press(d.again); read(d).finish(); assert wait_for(lambda: d.stage == "result")
    assert "ready and you can use it" in d.note.text() and d.player.file.parent.name == "last_new" and (last / "session.json").read_bytes() == before
    press(d.again); assert d.stage == "result" and "still using the files" in d.note.text() and d.player.file
    d.close(); assert (last.with_name("last_new") / "result.json").is_file()
    d = opened(); assert d.folder.at.name == "last_new" and d.open_last.isVisible()
    held[0] = False; press(d.open_last); assert d.stage == "result"; d.close()
    if not clean(): QTest.qWait(500); opened().close()                       # Windows may hold a file for a moment: the next start tidies up
    assert clean() and (last / "result.json").is_file()
    sc.CheckFolder.move = staticmethod(real)

    # ---- on Windows a driver that hangs does not hold the window, also when that is closed or the check is stopped
    system, sc.paths.current_system = sc.paths.current_system, lambda: "windows"
    d = opened(); press(d.start)
    rec = mics.recorders[-1]; go_on = threading.Event(); rec.stop = lambda: (go_on.wait(20), setattr(rec, "running", False))
    rec.begin(time.now); pass_time(d, 3.6); pass_time(d, 12); n = len(run.Measure.made); press(d.done_reading)
    assert d.stage == "measuring" and "Finishing" in d.doing.text() and len(run.Measure.made) == n
    press(d.cancel); assert d.stage == "choose" and rec.running
    press(d.start); assert d.stage == "choose" and "still closing" in d.note.text()
    (last.with_name("last_new")).mkdir(exist_ok=True); go_on.set()
    assert wait_for(lambda: not sc.Stopping.latest.busy()) and clean()
    press(d.start); rec = mics.recorders[-1]; go_on.clear(); rec.stop = lambda: go_on.wait(20)
    d.close(); assert not d.isVisible() and sc.Stopping.latest.busy(); go_on.set()
    assert wait_for(lambda: not sc.Stopping.latest.busy()) and clean()
    d = opened(); press(d.start); rec = mics.recorders[-1]
    rec.begin(time.now); pass_time(d, 3.6); pass_time(d, 12); press(d.done_reading)
    assert wait_for(lambda: len(run.Measure.made) > n); d.close()
    sc.paths.current_system = system

    # ---- every page fits a small screen, every control has a name, and it can be read in both looks
    for look in ("dark", "light"):
        app.setStyleSheet(theme.qss(look))
        for size, outer in (((992, 704), "1024x768"), ((1000, 756), "1280x820")):
            d = opened(); d.resize(*size); app.processEvents()

            def check(page, wide=True):
                app.processEvents(); app.processEvents()
                area = d.pages.currentWidget()
                need, room = area.widget().minimumSizeHint().width(), area.viewport().width()
                assert need <= room * (1 if os.name == "nt" else .75), (page, need, room)
                for x in d.findChildren(QAbstractButton) + d.findChildren(QSlider) + d.findChildren(QProgressBar):
                    if x.isVisible(): assert x.accessibleName() or getattr(x, "text", lambda: "")(), (page, x)
                for b in d.foot[d.stage]:
                    if b.isVisible(): assert d.rect().contains(b.rect().translated(b.mapTo(d, QPoint()))), (page, b.text())
                if pictures: d.grab().save(str(Path(pictures) / ("%s_%s_%s.png" % (page, outer, look))))
            check("1_choose")
            press(d.start); rec = mics.recorders[-1]; rec.begin(time.now); pass_time(d, 1.2); check("2_quiet")
            pass_time(d, 2.4); pass_time(d, 11); check("3_reading")
            press(d.done_reading); d.doing.setText("Making the six styles..."); check("4_measuring")
            run.Measure.made[-1].finish(again=63); app.processEvents(); wait(lambda: not d.player.pending); check("5_result_level")
            mics.levels["a"] = 63
            for _ in range(50):                 # Windows may hold new files a moment, and the window asks to try again then
                press(d.again)
                if d.stage == "quiet" or "still using the files" not in d.note.text(): break
                QTest.qWait(100)
            m = read(d); m.finish(); wait(lambda: not d.player.pending); check("6_result")
            d.more.click(); assert wait_for(lambda: d.pages.currentWidget().verticalScrollBar().value() > 100); check("7_details")
            mics.levels["a"] = 90
            d.close(); d.deleteLater()

    # ---- the button in the Record room, and closing the Studio while the check is open
    from studio.shell.window import MainWindow
    svc.setup.status, sc.parts_problem = all_parts, lambda services: ""
    svc._projects_dir = str(Path(home) / "v")
    win = MainWindow(svc, show_first_run=False); win.show(); win.new_project("One"); win.go("record"); app.processEvents()
    room = win.rooms["record"]
    seen = []

    def during():
        d = room.dialog
        seen.append(type(d).__name__); win.close(); seen.append(win.isVisible() and d.close_notice.isVisible())
        room.sound_check()                      # a second press
        d.rest_until = 0; d.start.click(); d.close()
    QTimer.singleShot(50, during)
    win.pages["record"].findChild(QAbstractButton, "sound_check").click()
    assert seen == ["SoundCheck", True] and room.dialog is None and "closed before it finished" in win.notice_text.text()
    # ---- an extra recording that could not follow its take: said beside the take, and tried again when the project is opened
    takes = Path(win.project.folder) / "takes"; staged = takes / "One_take_01-x"; staged.mkdir(parents=True)
    (takes / "One_take_01.mp4").write_bytes(b"take"); (staged / "voice.json").write_text("{}")
    win.project.refresh(); win.project.data["takes"][0].update(voice_note="It stayed behind.", recording="takes/One_take_01-x/recording.json")
    win.project.save(); room.refresh(); app.processEvents(); assert "It stayed behind." in shown(room)
    same = win.project.folder; win.new_project("Two"); assert win.open_project(same, "record"); app.processEvents()
    assert (takes / "One_take_01.voice.json").is_file() and "It stayed behind." not in shown(room)
    svc.fake = True; room.refresh(); assert not room.open_sound.isEnabled()
    print("sound check passed", flush=True)
    os._exit(0)                                 # Qt's own multimedia threads can stall a normal end here


if __name__ == "__main__":
    main(*sys.argv[1:])
