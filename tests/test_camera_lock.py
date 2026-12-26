"""The camera lock: what it holds, what it says, and that it puts everything back. SPDX-License-Identifier: GPL-3.0-or-later"""
import ctypes
from ctypes import c_int32, c_uint32, c_void_p
import json
from types import SimpleNamespace

import pytest

from studio.light import camera_controls as cc
from studio.light.camera_controls import Control
from studio.light.camera_lock import CameraLock, restore_leftover


class Camera:
    """A camera whose picture answers its settings. Automatic exposure keeps the face at .2."""
    device, name = "usb#cam", "Test cam"

    def __init__(self, **changes):
        self.settings = {"exposure": Control(-11, -2, 1, -6, True, True, -5, True),
                         "white_balance": Control(2800, 6500, 10, 4600, True, True, 4100, True),
                         "focus": Control(0, 250, 5, 0, True, True, 35, True)}
        for name, change in changes.items():
            if change is None: self.settings.pop(name, None)
            else: self.settings[name] = self.settings[name]._replace(**change)
        self.gone, self.refuse, self.calls = False, set(), []
        self.manual_level = .2                       # what the face is with the exposure held by hand
        self.colour = lambda: (1.5, .7)

    def read(self): return {} if self.gone else dict(self.settings)

    def set(self, name, value, auto):
        self.calls.append((name, value, auto))
        if self.gone: raise OSError("unplugged")
        if name in self.refuse and not auto: return False
        self.settings[name] = self.settings[name]._replace(value=value, auto=auto)
        return True

    def close(self): pass

    def level(self): return .2 if "exposure" not in self.settings or self.settings["exposure"].auto else self.manual_level


def run(lock, camera, seconds=30, at=0.0, level=None, **more):
    """30 pictures a second until it is decided"""
    for i in range(max(1, int(seconds * 30))):
        lock.feed((level or camera.level)(), at + i / 30, **more)
        if lock.state in ("locked", "refused"): break
    return at + i / 30


def go(camera, store=None, **more):
    lock = CameraLock(camera, store)
    lock.start(0.0)
    run(lock, camera, **more)
    return lock


def test_locks_and_puts_everything_back(tmp_path):
    camera, store = Camera(), tmp_path / "light" / "camera.json"
    before = camera.read()
    lock = CameraLock(camera, store)
    lock.start(0.0)
    assert lock.state == "settling" and not camera.calls and json.loads(store.read_text())["cameras"]["usb#cam"]["was"]
    run(lock, camera, colour=(1.5, .7), sharpness=9.0)
    assert lock.state == "locked" and lock.locked == {"exposure", "white_balance", "focus"}
    assert lock.said == "Locked: exposure, white balance and focus."
    assert camera.calls == [("exposure", -5, False), ("white_balance", 4100, False), ("focus", 35, False)]
    assert lock.undo() and camera.read() == before and lock.state == "off" and not store.exists()


def test_says_what_the_picture_did_not_show():
    said = go(Camera()).said
    assert "confirms the focus, but the picture was not checked" in said
    assert "confirms the white balance, but the picture was not checked" in said


@pytest.mark.parametrize("dark", [lambda: .004, lambda: None, lambda: .05])
def test_manual_exposure_that_changes_the_face_is_undone(dark):
    camera = Camera()
    camera.level = lambda: .2 if camera.settings["exposure"].auto else dark()
    lock = go(camera)
    assert camera.settings["exposure"].auto and "exposure" not in lock.locked
    assert lock.locked == {"white_balance", "focus"} and "Not locked: exposure" in lock.said


class Hidden(Camera):
    """Names an old exposure while it is on automatic, and brightens the picture without a word, as two real webcams did."""

    def __init__(self, light=1.0, gain=True, most=60.0, room=30.0, **changes):
        super().__init__(**changes)
        if gain: self.settings["gain"] = Control(0, 255, 1, 0, False, True, 0, False)
        self.light, self.most, self.room = light, most, room

    def level(self):
        exposure, gain = self.settings["exposure"], self.settings.get("gain")
        if exposure.auto: return .2
        shutter = min(2.0 ** exposure.value, 1 / 30)
        return .2 * self.light * shutter * self.room * (1 + (self.most - 1) * (gain.value if gain else 0) / 255) / 30


@pytest.mark.parametrize("light", [.8, 3, 20, 200])
def test_brightness_is_matched_by_hand(tmp_path, light):
    camera, store = Hidden(light), tmp_path / "s.json"
    before = camera.read()
    lock = go(camera, store, colour=(1.5, .7), sharpness=9.0)
    assert lock.state == "locked" and lock.locked == {"exposure", "gain", "white_balance", "focus"}, lock.said
    assert abs(camera.level() / .2 - 1) <= .1 and not camera.settings["exposure"].auto and "Not locked" not in lock.said
    assert json.loads(store.read_text())["cameras"]["usb#cam"]["was"]["gain"] == [0, False]
    assert lock.confirm()
    assert lock.undo() and camera.read() == before and not store.exists()


def test_a_dark_room_stays_on_automatic(tmp_path):
    """Even all the gain is too little. The other settings are held, and gain and exposure go back."""
    camera = Hidden(.01)
    lock = go(camera, tmp_path / "s.json", seconds=60)
    assert camera.settings["exposure"].auto and camera.settings["gain"].value == 0
    assert lock.locked == {"white_balance", "focus"} and "darker than on automatic; more light" in lock.said, lock.said
    assert lock.undo() and not (tmp_path / "s.json").exists()


def test_what_fails_after_the_match_leaves_the_match_alone():
    camera = Hidden(20)
    camera.settings["gain"] = camera.settings["gain"]._replace(can_auto=True, auto=True)
    lock = CameraLock(camera)
    lock.start(0.0)
    for i in range(1500):
        lock.feed(camera.level(), i / 30, (1.5 if camera.settings["white_balance"].auto else 1.8, .7), 9.0)
    assert lock.locked == {"exposure", "gain", "focus"} and camera.settings["white_balance"].auto, lock.said
    assert abs(camera.level() / .2 - 1) <= .1 and "color changed" in lock.said
    assert lock.undo() and camera.settings["gain"].auto


def test_without_gain_the_nearest_exposure_will_do():
    lock = go(Hidden(25, gain=False), colour=(1.5, .7), sharpness=9.0)
    assert lock.locked == {"exposure", "white_balance", "focus"} and "a little darker than on automatic" in lock.said, lock.said


@pytest.mark.parametrize("gain", [True, False])
def test_a_person_who_leaves_after_the_match(gain, tmp_path):
    """The gain that was raised for the match goes back with the exposure, and nothing is said of a match."""
    camera, store = Hidden(3 if gain else 25, gain=gain), tmp_path / "s.json"
    before = camera.read()
    lock, matching = CameraLock(camera, store), False
    lock.start(0.0)
    for i in range(3000):
        if lock.searching: matching = True
        away = matching and not lock.searching
        lock.feed(None if away else camera.level(), i / 30)
        if lock.state in ("locked", "refused"): break
    assert matching and camera.settings["exposure"].auto and "exposure" not in lock.locked and "than on automatic" not in lock.said, lock.said
    assert not gain or camera.settings["gain"].value == 0
    assert lock.undo() and camera.read() == before


@pytest.mark.parametrize("light, held", [(1.0, True), (.75, False)])
def test_a_webcam_that_just_reaches_it(light, held, tmp_path):
    """Measured on a real one in a dim room with a lamp: all it has is 12% darker than automatic. That is held, and said."""
    camera = Hidden()
    camera.settings["gain"] = Control(0, 255, 1, 0, False, True, 0, False)
    seen = {-5: .0053, -4: .0082, -3: .0262, -2: .0512}
    camera.level = lambda: .0579 if camera.settings["exposure"].auto else (
        light * seen.get(camera.settings["exposure"].value, .0001) * max(.01, camera.settings["gain"].value / 255))
    before = camera.read()
    lock = go(camera, tmp_path / "s.json", seconds=60)
    assert ({"exposure", "gain"} <= lock.locked) == held and ("a little darker than on automatic" in lock.said) == held, lock.said
    assert [camera.settings[n][-2:] for n in ("exposure", "gain")] == ([(-2, False), (255, False)] if held else [(-5, True), (0, False)])
    assert lock.undo() and camera.read() == before


def test_a_longer_exposure_may_not_cost_pictures():
    """At -4 this camera is bright enough, and gives 15 pictures a second."""
    camera = Hidden(1, gain=False)
    camera.level = lambda: .2 if camera.settings["exposure"].auto or camera.settings["exposure"].value >= -4 else .05
    lock, now = CameraLock(camera), 0.0
    lock.start(now)
    while lock.state not in ("locked", "refused") and now < 90:
        e = camera.settings["exposure"]
        now += 1 / 15 if not e.auto and e.value >= -4 else 1 / 30
        lock.feed(camera.level(), now)
    assert "exposure" not in lock.locked and camera.settings["exposure"].auto, lock.said


def test_a_camera_that_is_slow_by_itself_may_be_held():
    """In a dim room automatic gives 10 pictures a second; by hand it needs -3 and gives as many."""
    camera, now = Camera(), 0.0
    camera.level = lambda: .2 if camera.settings["exposure"].auto else .2 * 2.0 ** (camera.settings["exposure"].value + 3)
    lock = CameraLock(camera)
    lock.start(now)
    while lock.state not in ("locked", "refused") and now < 90:
        now += .1
        lock.feed(camera.level(), now)
    assert "exposure" in lock.locked and camera.settings["exposure"].value == -3, lock.said


def test_the_match_ends_when_the_camera_goes():
    for after in (40, 60, 90, 140):
        camera = Hidden(3)
        lock = CameraLock(camera)
        lock.start(0.0)
        for i in range(2000):
            camera.gone = i >= after
            lock.feed(None if camera.gone else camera.level(), i / 30)
            if lock.state in ("locked", "refused"): break
        assert lock.state == "refused" and lock.match is None, (after, lock.said)


def test_colour_and_softness_are_undone():
    camera = Camera()
    lock = CameraLock(camera)
    lock.start(0.0)
    for i in range(900):
        s = camera.settings
        lock.feed(.2, i / 30, (1.5 if s["white_balance"].auto else 1.8, .7), 9 if s["focus"].auto else 4)
    assert lock.locked == {"exposure"} and s["white_balance"].auto and s["focus"].auto
    assert "color changed" in lock.said and "went soft" in lock.said


def test_no_control_and_no_automatic():
    lock = go(Camera(focus=None, exposure=dict(can_auto=False, auto=False), white_balance=dict(can_manual=False)))
    assert lock.state == "refused" and not lock.locked and "Locked:" not in lock.said.replace("Not locked:", "")
    assert "stays on automatic" in lock.said and "offers no control" in lock.said and "only be automatic" in lock.said
    camera = Camera()
    camera.settings = {}
    assert go(camera).state == "refused"
    assert go(Camera(exposure=None, white_balance=None, focus=None)).state == "refused"


def test_a_setting_already_by_hand_is_left_alone():
    camera = Camera(focus=dict(auto=False, value=70), exposure=None, white_balance=None)
    lock = go(camera)
    assert lock.state == "locked" and "Already set by hand before: focus." in lock.said and not camera.calls
    assert lock.undo() and camera.settings["focus"].value == 70 and not camera.calls


def test_refused_setting(tmp_path):
    camera, store = Camera(), tmp_path / "s.json"
    camera.refuse = {"exposure", "white_balance", "focus"}
    lock = go(camera, store)
    assert lock.state == "refused" and "camera refused" in lock.said and not store.exists()


def test_no_face_and_restless_light():
    lock = go(Camera(), level=lambda: None)
    assert lock.state == "refused" and "face was not seen" in lock.said
    levels = iter([.1, .3] * 9999)
    lock = go(Camera(), level=lambda: next(levels))
    assert lock.state == "refused" and "kept changing" in lock.said


def test_crash_is_repaired_at_the_next_start(tmp_path):
    camera, store = Camera(), tmp_path / "s.json"
    before = camera.read()
    go(camera, store)                                # never undone: the program ended here
    assert not camera.settings["exposure"].auto
    assert restore_leftover(store, lambda i, n: None) == "" and store.exists()          # not plugged in today
    opened = []
    said = restore_leftover(store, lambda i, n: opened.append((i, n)) or camera)
    assert opened == [("usb#cam", "")] and "put back" in said
    assert camera.read() == before and not store.exists()
    store.write_text("{ broken")
    assert restore_leftover(store, lambda i, n: camera) == ""


def test_unplugged_at_every_moment(tmp_path):
    for moment in (.1, 1.2, 2.0, 3.0, 9.0):
        camera, store = Camera(), tmp_path / ("%s.json" % moment)
        lock = CameraLock(camera, store)
        lock.start(0.0)
        run(lock, camera, moment)
        touched = bool(camera.calls)
        camera.gone = True
        run(lock, camera, at=moment, level=lambda: None if camera.gone else .2)
        assert lock.state in ("refused", "locked") and lock.undo() is not touched, moment
        camera.gone = False
        restore_leftover(store, lambda i, n: camera)
        assert all(s.auto for s in camera.settings.values()) and not store.exists(), moment


def test_undo_tries_all_and_can_be_repeated(tmp_path):
    camera, store = Camera(), tmp_path / "s.json"
    lock = go(camera, store)
    real = camera.set
    camera.set = lambda name, value, auto: name != "exposure" and real(name, value, auto)
    assert not lock.undo() and "exposure" in lock.said and "focus" not in lock.said and camera.settings["focus"].auto
    lock.start(50.0)
    assert lock.state == "refused"                   # our own leftover is never taken for the person's choice
    camera.set = real
    lock.start(60.0)
    assert camera.settings["exposure"].auto and lock.state == "settling"
    assert lock.undo() and not store.exists()


def test_nothing_is_changed_when_it_cannot_be_written_down(tmp_path):
    (tmp_path / "file").write_text("")
    camera = Camera()
    lock = go(camera, tmp_path / "file" / "s.json")
    assert lock.state == "refused" and not camera.calls and "could not save" in lock.said


def test_drift_and_power_line():
    camera = Camera()
    camera.settings["power_line"] = Control(0, 2, 1, 2, False, True, 2, False)
    lock = CameraLock(camera)
    lock.start(0.0, power_line=50)
    assert camera.settings["power_line"].value == 1
    run(lock, camera)
    assert "50 Hz" in lock.said and lock.drift is None
    for i in range(10): lock.feed(.22, 40 + i)
    assert lock.drift == pytest.approx(.1)
    lock.feed(None, 60)
    assert lock.drift is None and lock.state == "locked"
    assert lock.undo() and camera.settings["power_line"].value == 2


# ---- the calls to Windows, against objects made here with the same tables of calls

LONGS = (c_int32,) + (c_void_p,) * 5


class Com:
    """Objects as COM lays them out, each counting who holds it."""

    def __init__(self, cameras, started=0, missing=()):
        self.keep, self.count, self.ended, self.started, self.missing = [], {}, 0, started, missing
        self.cameras, self.cleared = cameras, 0
        # one camera's settings are enough: the tests open one
        self.settings = {4: [-11, -2, 1, -6, 3, -5, 1], 7: [2800, 6500, 10, 4600, 3, 4100, 1], 13: None}
        self.wobble = 0

    def make(self, what, calls):
        def release(this):
            self.count[what] -= 1
            return max(0, self.count[what])
        table = {0: ((c_void_p, c_void_p), lambda this, iid, out: -1), 2: ((), release), **calls}
        functions = (c_void_p * 10)()
        for place, (takes, run) in table.items():
            function = cc._FUNCTION(c_uint32 if place == 2 else c_int32, c_void_p, *takes)(run)
            self.keep.append(function)
            functions[place] = ctypes.cast(function, c_void_p).value
        body = (c_void_p * 1)(ctypes.addressof(functions))
        self.keep += [functions, body]
        return ctypes.addressof(body)

    def give(self, out, what, calls):
        self.count[what] = self.count.get(what, 0) + 1
        ctypes.cast(out, ctypes.POINTER(c_void_p))[0] = self.make(what, calls)
        return 0

    @staticmethod
    def put(where, value): ctypes.cast(where, ctypes.POINTER(c_int32))[0] = value

    def initialize(self, _, how): return self.started
    def uninitialize(self): self.ended += 1
    def clear(self, _): self.cleared += 1; return 0

    def create(self, clsid, outer, where, iid, out):
        return self.give(out, "devices", {3: ((c_void_p, c_void_p, c_uint32), self.enumerator)})

    def enumerator(self, this, clsid, out, flags):
        if not self.cameras: return 1
        self.left = list(self.cameras)
        return self.give(out, "each", {3: ((c_uint32, c_void_p, c_void_p), self.next)})

    def next(self, this, n, out, count):
        if not self.left: return 1
        path, name = self.left.pop(0)
        return self.give(out, "moniker", {
            8: ((c_void_p,) * 4, lambda this, a, b, iid, out: self.give(out, "filter", {0: ((c_void_p, c_void_p), self.query)})),
            9: ((c_void_p,) * 4, lambda this, a, b, iid, out: self.give(out, "bag", {
                3: ((ctypes.c_wchar_p, c_void_p, c_void_p), lambda this, what, value, log: self.property(what, value, path, name))}))})

    def property(self, what, value, path, name):
        text = ctypes.create_unicode_buffer(path if what == "DevicePath" else name)
        self.keep.append(text)
        value = ctypes.cast(value, ctypes.POINTER(cc.VARIANT))[0]
        value.vt, value.value = cc.VT_BSTR, ctypes.addressof(text)
        return 0

    def query(self, this, iid, out):
        which = "camera" if ctypes.string_at(iid, 16) == bytes(cc.IID_IAMCameraControl.bytes) else "picture"
        if which in self.missing: return -2147467262             # E_NOINTERFACE
        return self.give(out, which, {3: (LONGS, self.get_range), 4: ((c_int32,) * 3, self.set),
                                      5: ((c_int32, c_void_p, c_void_p), self.get)})

    def get_range(self, this, number, *out):
        if not self.settings.get(number) or number == 13: return -2147024809
        for where, value in zip(out, self.settings[number]): self.put(where, value)
        return 0

    def get(self, this, number, value, flags):
        if not self.settings.get(number): return -2147024809
        self.put(value, self.settings[number][5] + self.wobble); self.put(flags, self.settings[number][6])
        return 0

    def set(self, this, number, value, flags):
        if not self.settings.get(number): return -2147024809
        self.settings[number][5:] = [value, flags]
        return 0


QT = r"\\?\usb#VID_046d&pid_082d&mi_00#6&1&0&0000#{e5323777-f976-4f5b-9b55-b94699c46e44}\global"
SHOW = r"\\?\usb#vid_046d&pid_082d&mi_00#6&1&0&0000#{65e8773d-8f56-11d0-a3b9-00a0c9223196}\global"


def test_the_shape_windows_expects():
    assert ctypes.sizeof(cc.VARIANT) == 8 + 2 * ctypes.sizeof(c_void_p) and ctypes.sizeof(cc.GUID) == 16
    assert bytes(cc.IID_IAMCameraControl.bytes)[:4] == bytes.fromhex("7033e1c6")
    assert cc.device_key(QT.encode()) == cc.device_key(SHOW)


def test_opens_the_same_camera_and_lets_go_of_everything():
    com = Com([("other", "HD cam"), (SHOW, "HD cam")])
    controls = cc.open_controls(QT.encode(), "HD cam", com)
    got = controls.read()
    assert set(got) == {"exposure", "white_balance"} and got["exposure"] == Control(-11, -2, 1, -6, True, True, -5, True)
    assert controls.set("exposure", -6, False) and com.settings[4][5:] == [-6, 2]
    assert controls.set("exposure", -6, True) and not controls.set("focus", 3, False)
    com.wobble = 1
    assert not controls.set("exposure", -6, False)               # it says it took it, and has another value
    assert com.ended == 0
    controls.close(); controls.close()
    assert not any(com.count.values()) and com.ended == 1 and controls.read() == {}


def test_power_line_without_a_range():
    com = Com([(SHOW, "HD cam")])
    com.settings[13] = [0, 0, 0, 0, 0, 2, 2]
    controls = cc.open_controls(QT, "", com)
    assert controls.read()["power_line"][:3] == (0, 2, 1) and controls.set("power_line", 1, False)
    controls.close()


@pytest.mark.parametrize("cameras, started, missing, opens, ended", [
    ([], 0, (), False, 1), ([("a", "HD cam"), ("b", "HD cam")], 0, (), False, 1), ([("a", "HD cam")], 1, (), True, 1),
    ([(SHOW, "x")], cc.RPC_E_CHANGED_MODE, (), True, 0), ([(SHOW, "x")], -2147467259, (), False, 0),
    ([(SHOW, "x")], 0, ("camera",), True, 1), ([(SHOW, "x")], 0, ("camera", "picture"), False, 1)])
def test_openings_that_do_not_go_as_planned(cameras, started, missing, opens, ended):
    com = Com(cameras, started, missing)
    controls = cc.open_controls(QT, "HD cam", com)
    assert bool(controls) == opens
    if controls: controls.read(); controls.close()
    assert not any(com.count.values()) and com.ended == ended


def test_a_setting_that_does_not_come_back_ends_the_lock(tmp_path):
    """Manual exposure turns the picture dark, and the camera refuses to go back."""
    camera = Camera()
    camera.manual_level = .01
    take = camera.set
    def stubborn(name, value, auto): return False if name == "exposure" and auto else take(name, value, auto)
    camera.set = stubborn
    lock = go(camera, tmp_path / "s.json")
    assert lock.state == "refused" and not lock.locked and "did not confirm" in lock.said
    assert "stays on automatic" not in lock.said and "Locked:" not in lock.said
    assert camera.settings["white_balance"].auto and (tmp_path / "s.json").exists()
    camera.set = take
    assert lock.undo() and camera.settings["exposure"].auto and not (tmp_path / "s.json").exists()


def test_a_slow_camera_can_be_locked():
    for rate, state in ((7.5, "locked"), (.8, "refused")):
        lock = CameraLock(Camera())
        lock.start(0.0)
        for i in range(400):
            lock.feed(.2, i / rate)
            if lock.state in ("locked", "refused"): break
        assert lock.state == state, (rate, lock.said)
    assert "too few pictures" in lock.said


def test_small_changes_do_not_add_up():
    camera = Camera()
    def level(): return .2 * 1.09 ** sum(not c.auto for c in camera.settings.values())
    lock = CameraLock(camera)
    lock.start(0.0)
    run(lock, camera, level=level)
    assert level() <= .2 * 1.1 and len(lock.locked) == 1, lock.said


def test_a_damaged_record_is_not_called_repaired(tmp_path):
    store = tmp_path / "s.json"
    store.write_text(json.dumps({"schema": 1, "cameras": {"usb#cam": {"name": "Cam", "id": "usb#cam", "was": {"exposure": "x"}}}}))
    camera = Camera()
    said = restore_leftover(store, lambda i, n: camera)
    assert "could not be read" in said and "put back" not in said and not camera.calls


def test_an_unplugged_camera_is_no_longer_locked():
    camera = Camera()
    lock = go(camera)
    assert lock.confirm()
    camera.gone = True
    assert not lock.confirm() and not lock.locked and "No longer locked" in lock.said and lock.state != "locked"


class Tinted(Camera):
    """Its color answers the white balance: the more kelvin, the warmer. Automatic is worth `auto`, whatever it reports."""
    auto = 4700

    def tone(self):
        wb = self.settings["white_balance"]
        warm = (self.auto if wb.auto else wb.value) / self.auto
        return self.skin[0] * warm ** .5, self.skin[1] / warm ** .5


@pytest.mark.parametrize("skin", [(1.3, .75), (2.8, .45)])
@pytest.mark.parametrize("warmth, held", [(1.22, False), (1.0, False), (None, False), (1.22, True)])
def test_the_color_suits_the_style_on_every_skin(skin, warmth, held, tmp_path):
    camera, store = Tinted(), tmp_path / "s.json"
    camera.skin = skin
    if held: camera.settings["white_balance"] = camera.settings["white_balance"]._replace(value=6400, auto=False)
    before = camera.read()
    lock = CameraLock(camera, store)
    lock.start(0.0, warmth=warmth)
    for i in range(1200):
        lock.feed(camera.level(), i / 30, camera.tone(), 9.0)
        if lock.state in ("locked", "refused"): break
    red, blue = camera.tone()
    assert "white_balance" in lock.locked and not camera.settings["white_balance"].auto, lock.said
    assert abs(red / blue / (skin[0] / skin[1]) / (warmth or 1) - 1) < (.05 if warmth == 1.22 else .15)
    assert ("suited to the light style" in lock.said) == (warmth == 1.22) and i < 600
    assert lock.undo() and camera.read()["white_balance"] == before["white_balance"] and not store.exists()


def tinted(auto=4700, warmth=1.22, tmp=None, look=None, seconds=60, **white):
    camera = Tinted()
    camera.skin, camera.auto = (1.5, .7), auto
    camera.settings["white_balance"] = camera.settings["white_balance"]._replace(**white)
    lock = CameraLock(camera, tmp and tmp / "s.json")
    lock.start(0.0, warmth=warmth)
    for i in range(seconds * 30):
        lock.feed(*(look(camera, lock, i) if look else (camera.level(), i / 30, camera.tone(), 9.0)))
        if lock.state in ("locked", "refused"): break
    red, blue = camera.tone()
    return camera, lock, red / blue / (1.5 / .7)


def test_a_color_out_of_reach_is_not_called_suited(tmp_path):
    camera, lock, warm = tinted(auto=7400, warmth=1.07)                   # the camera ends at 6500: only colder ones are there
    assert "white_balance" not in lock.locked or "suited" not in lock.said, lock.said
    camera, lock, warm = tinted(auto=6050)                               # a part of the way
    assert "white_balance" in lock.locked and 1 <= warm < 1.1 and "suited" not in lock.said and "light style" in lock.said, lock.said
    camera, lock, warm = tinted(auto=6050, high=7500)                    # this one reaches it, past the usual ones
    assert abs(warm / 1.22 - 1) < .05 and "suited" in lock.said
    camera, lock, warm = tinted(low=2500, high=7500, step=500)
    assert "white_balance" in lock.locked and camera.settings["white_balance"].value % 500 == 0 and warm > 1.1, lock.said


def test_a_color_that_never_comes_leaves_all_as_it_was(tmp_path):
    odd = lambda c, l, i: (.2, i / 30, (1.5, .7) if c.settings["white_balance"].auto else (9.0, .1), 9.0)
    gone = lambda c, l, i: (None, i / 30) if l.tints is not None else (c.level(), i / 30, c.tone(), 9.0)
    shaky = lambda c, l, i: (.2 + .1 * (i // 7 % 2), i / 30, c.tone(), 9.0)
    for look in (odd, gone, shaky):
        camera, lock = tinted_by_hand(look, tmp_path)
        assert camera.settings["white_balance"][-2:] == (6400, False) and "suited" not in lock.said, lock.said
        assert lock.undo() and camera.settings["white_balance"][-2:] == (6400, False) and not (tmp_path / "s.json").exists()
    camera, lock, _ = tinted(look=odd)                                   # it was automatic, and what that did is out of reach too
    assert "white_balance" not in lock.locked and camera.settings["white_balance"].auto and "exposure" in lock.locked


def tinted_by_hand(look, tmp):
    camera = Tinted()
    camera.skin = (1.5, .7)
    camera.settings["white_balance"] = camera.settings["white_balance"]._replace(value=6400, auto=False)
    lock = CameraLock(camera, tmp / "s.json")
    lock.start(0.0, warmth=1.22)
    assert camera.settings["white_balance"].auto
    for i in range(1800):
        lock.feed(*look(camera, lock, i))
        if lock.state in ("locked", "refused"): break
    return camera, lock


def test_a_dark_face_in_few_steps_of_color_is_locked():
    import random
    dice = random.Random(3)
    look = lambda c, l, i: (.03, i / 30, (c.tone()[0], c.tone()[1] * dice.choice((.93, 1, 1.07))), 9.0)
    camera, lock, _ = tinted(warmth=1.0, look=look)
    assert {"exposure", "white_balance", "focus"} == lock.locked, lock.said


def test_focus_is_judged_by_the_light_it_had():
    """The light at a white balance that was given up is no measure for what comes after it."""
    def look(c, l, i):
        wb = c.settings["white_balance"]
        dim = .17 if not wb.auto and l.tints is not None else .2
        return (dim if not (not wb.auto and l.tints is None) else .12), i / 30, c.tone(), 9.0
    camera, lock, _ = tinted(look=look)
    assert camera.settings["white_balance"].auto and "focus" in lock.locked, lock.said
