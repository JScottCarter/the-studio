"""The microphones: Windows' sound interface is played by real COM tables made here, so the order of methods, the memory layouts and
the bookkeeping are tested without Windows. SPDX-License-Identifier: GPL-3.0-or-later"""
import ctypes as c
import struct
import threading
import time
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from studio.rooms import mics

RATE = 48000
# Every method in the order of the .idl files, written down apart from mics.METHODS so that one can catch the other.
TABLES = {
    "Enumerator": "EnumAudioEndpoints GetDefaultAudioEndpoint GetDevice RegisterEndpointNotificationCallback UnregisterEndpointNotificationCallback",
    "Collection": "GetCount Item", "Device": "Activate OpenPropertyStore GetId GetState", "Store": "GetCount GetAt GetValue SetValue Commit",
    "Client": "Initialize GetBufferSize GetStreamLatency GetCurrentPadding IsFormatSupported GetMixFormat GetDevicePeriod Start Stop Reset "
              "SetEventHandle GetService IsOffloadCapable SetClientProperties GetBufferSizeLimits",
    "Capture": "GetBuffer ReleaseBuffer GetNextPacketSize",
    "Volume": "RegisterControlChangeNotify UnregisterControlChangeNotify GetChannelCount SetMasterVolumeLevel SetMasterVolumeLevelScalar "
              "GetMasterVolumeLevel GetMasterVolumeLevelScalar SetChannelVolumeLevel SetChannelVolumeLevelScalar "
              "GetChannelVolumeLevel GetChannelVolumeLevelScalar SetMute GetMute"}
DENIED, INVALIDATED, IN_USE, BAD_FORMAT = 0x80070005, 0x88890004, 0x8889000a, 0x88890008


def signed(code):
    return code - (1 << 32) if code & 0x80000000 else code


class Fake:
    """Windows with the given microphones: id -> dict(name, raw, level, muted, channels, sound(i, raw) -> packet, fail={step: code}).
    A packet is (sound, samples, flags, seconds after the start) and may end with its place in Windows' count of samples."""
    def __init__(self, devices, default=None):
        self.devices, self.default = devices, default
        self.keep, self.memory, self.alive, self.threads = [], {}, 0, {}
        self.calls, self.formats, self.starts, self.lock = [], [], [], threading.Lock()
        self.awake = {}

    # the plain functions
    def CoInitializeEx(self, _, mode):
        assert mode == 0
        me = threading.get_ident()
        self.threads[me] = self.threads.get(me, 0) + 1
        return int(self.threads[me] > 1)

    def CoUninitialize(self):
        self.threads[threading.get_ident()] -= 1

    def CoCreateInstance(self, clsid, outer, context, iid, out):
        assert bytes(clsid._obj) == bytes(mics.CLSID_MMDeviceEnumerator) and context == 0x17
        out._obj.value = self.make("Enumerator", EnumAudioEndpoints=self.enumerate, GetDefaultAudioEndpoint=self.get_default,
                                   GetDevice=lambda name, out: self.device(name, out))
        return 0

    def CoTaskMemFree(self, p):
        del self.memory[p.value]

    def PropVariantClear(self, _):
        return 0

    def SetThreadExecutionState(self, wish):
        me = threading.get_ident()
        before, self.awake[me] = self.awake.get(me, 0x80000000), wish
        return before

    def clock(self):
        return mics.time.monotonic() + 1000                 # another zero than Python's

    # objects
    def give(self, out, value):
        c.cast(out, c.POINTER(c.c_void_p))[0] = value
        return 0

    def allocate(self, thing):
        address = c.addressof(thing)
        self.memory[address] = thing
        return address

    def make(self, kind, **methods):
        state = dict(count=1)
        with self.lock:
            self.alive += 1

        def release(_):
            assert state["count"] == 1, "released twice"
            state["count"] = 0
            with self.lock:
                self.alive -= 1
            return 0

        names = ["QueryInterface", "AddRef", "Release", *TABLES[kind].split()]
        functions = []
        for slot, name in enumerate(names):
            if name == "Release":
                functions.append(mics.METHODS["Release"][1](release))
                continue
            entry = mics.METHODS.get(f"{kind}.{name}")
            if entry is None or name not in methods:
                functions.append(c.CFUNCTYPE(c.c_int32, c.c_void_p)(lambda _, n=name: pytest.fail(n) or -1))
                continue

            def run(_, *args, f=methods[name], step=f"{kind}.{name}"):
                assert state["count"] == 1, "used after release"
                try:
                    return signed(f(*args) or 0)
                except BaseException as e:
                    self.calls.append(repr(e))
                    return -1
            functions.append(entry[1](run))
        table = (c.c_void_p * len(names))(*[c.cast(f, c.c_void_p).value for f in functions])
        thing = (c.c_void_p * 1)(c.addressof(table))
        self.keep.append((functions, table, thing))
        return c.addressof(thing)

    def enumerate(self, flow, mask, out):
        assert (flow, mask) == (1, 1)
        ids = list(self.devices)

        def count(p):
            p[0] = len(ids)
        return self.give(out, self.make("Collection", GetCount=count, Item=lambda i, out: self.device(ids[i], out)))

    def get_default(self, flow, role, out):
        assert (flow, role) == (1, 1)
        return self.device(self.default, out)

    def device(self, name, out):
        d = self.devices.get(name)
        if d is None:
            return 0x80070490

        def get_id(out):
            self.give(out, self.allocate(c.create_unicode_buffer(name)))

        def value(key, out):
            key = key.contents
            if bytes(key.fmtid) == bytes(mics.FRIENDLY_NAME.fmtid) and key.pid == 14:
                text = c.create_unicode_buffer(d["name"])
                self.keep.append(text)
                out[0].vt, out[0].pwszVal = 31, c.addressof(text)
            elif bytes(key.fmtid) == bytes(mics.RAW_SUPPORTED.fmtid) and key.pid == 2 and d.get("raw") is not None:
                out[0].vt, out[0].boolVal = 11, -1 if d["raw"] else 0

        def activate(iid, context, params, out):
            assert context == 0x17 and not params
            if bytes(iid.contents) == bytes(mics.IID_IAudioEndpointVolume):
                def read(p):
                    p[0] = d["level"]

                def write(v, event):
                    if not d.get("stuck"):
                        d["level"] = v
                def mute(p):
                    p[0] = d.get("muted", 0)
                return self.give(out, self.make("Volume", GetMasterVolumeLevelScalar=read, SetMasterVolumeLevelScalar=write, GetMute=mute))
            assert bytes(iid.contents) == bytes(mics.IID_IAudioClient2)
            code = d.get("fail", {}).get("Activate")
            return code or self.give(out, self.client(d))
        return self.give(out, self.make("Device", GetId=get_id, Activate=activate, OpenPropertyStore=lambda mode, out: self.give(
            out, self.make("Store", GetValue=value))))

    def client(self, d):
        fail, s = d.get("fail", {}), SimpleNamespace(raw=False, form=None, on=False, n=0, open=None)

        def mix(out):
            form = mics.WAVEFORMATEXTENSIBLE(0xfffe, d.get("channels", 2), 44100, 0, 0, 32, 22, 32, d.get("mask", 3))
            return self.give(out, self.allocate(form))

        def properties(p):
            assert (p[0].cbSize, p[0].bIsOffload, p[0].eCategory, p[0].Options) == (16, 0, 0, 1) and s.form is None
            s.raw = True
            return fail.get("raw")

        def initialize(mode, flags, length, period, form, session):
            tag, channels, rate, per_second, frame, bits, extra = struct.unpack("<HHIIHHH", c.string_at(form, 18))
            assert (mode, flags, period, session) == (0, 0x88000000, 0, None) and length >= 10_000_000
            assert (rate, bits, frame, per_second) == (48000, 16, 2 * channels, 96000 * channels)
            assert s.form is None, "a client is initialized once"
            s.form = (tag, channels, extra)
            self.formats.append(s.form)
            time.sleep(d.get("slow", 0))
            if channels in d.get("refuses", ()):
                return BAD_FORMAT
            return fail.get("Initialize")

        def start():
            if fail.get("Start"):
                return fail["Start"]
            s.on, s.at = True, mics.time.monotonic()
            self.starts.append(s.at)

        def get(data, frames, flags, place, stamp):
            assert s.open is None, "GetBuffer twice"
            packet = d["sound"](s.n, s.raw) if s.on else None
            if packet is None:
                frames[0] = 0
                return 0x08890001
            if isinstance(packet, int):
                return packet
            sound, n, flag, at, *where = packet
            s.n += 1
            s.open = n
            if sound is not None:
                raw = np.asarray(sound, "<i2").reshape(n, -1)
                assert raw.shape[1] == s.form[1]
                s.buffer = buffer = c.create_string_buffer(raw.tobytes(), raw.nbytes)     # as in Windows, only valid until the next one
                data[0] = c.addressof(buffer)
            else:
                data[0] = 16                                # reading it would crash, as reading a silent packet may
            frames[0], flags[0], place[0], stamp[0] = n, flag, where[0] if where else 0, int((s.at + 1000 + at) * 1e7)

        def release(n):
            assert n == s.open
            s.open = None

        def stop():
            s.on = d.get("late", False)
        return self.make("Client", GetMixFormat=mix, SetClientProperties=properties, Initialize=initialize, Start=start, Stop=stop,
                         GetService=lambda iid, out: self.give(out, self.make("Capture", GetBuffer=get, ReleaseBuffer=release)))


@pytest.fixture
def windows(monkeypatch):
    def install(devices, default=None):
        fake = Fake(devices, default)
        monkeypatch.setattr(mics, "_windows", fake)
        monkeypatch.setattr(mics, "_on_windows", lambda: True)
        made.append(fake)
        return fake
    made = []
    yield install
    for fake in made:
        assert fake.calls == [], fake.calls
        assert fake.alive == 0, "an object was not released"
        assert not any(fake.threads.values()), "CoInitializeEx without CoUninitialize"
        assert set(fake.awake.values()) <= {0x80000000}, "Windows was not allowed to sleep again"
        assert not fake.memory, "memory was not given back"


def steady(left, right=None, packets=20, flags=None, late=None, n=480, sound=True):
    """Packets of 10 ms with a constant square wave on each channel."""
    wavy = np.where(np.arange(n) % 48 < 24, 1, -1)

    def get(i, raw):
        if i >= packets:
            return None
        a = np.stack([wavy * v for v in ((left,) if right is None else (left, right))], axis=1)
        return a if sound else None, n, (flags or {}).get(i, 0), i * .01 + (late(i) if late else 0)
    return get


def mic(sound=None, **more):
    return dict(name="Desk microphone", raw=True, level=.8, sound=sound or steady(1000, 1000)) | more


def unplugged(devices, name):
    """What GetBuffer answers when the plug is pulled. From then on the microphone does not open either."""
    devices[name]["fail"] = {"Activate": INVALIDATED}
    return INVALIDATED


def record(items, seconds=.3):
    r = mics.Recorder(items)
    r.start()
    until = time.monotonic() + 5
    while not r.ready and time.monotonic() < until:
        time.sleep(.01)
    time.sleep(seconds)
    r.stop()
    return r


def read(path):
    with wave.open(str(path)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, RATE)
        sound = np.frombuffer(w.readframes(w.getnframes()), "<i2")
        assert path.stat().st_size == 44 + 2 * len(sound)
    return sound


# ---- memory layouts and the order of methods
def test_the_layouts_are_the_ones_of_the_windows_headers():
    sizes = {mics.GUID: 16, mics.PROPERTYKEY: 20, mics.PROPVARIANT: 24, mics.WAVEFORMATEXTENSIBLE: 40, mics.AudioClientProperties: 16}
    assert {kind: c.sizeof(kind) for kind in sizes} == sizes
    assert mics.PROPVARIANT.value.offset == 8 and mics.WAVEFORMATEXTENSIBLE.valid_bits.offset == 18
    assert mics.WAVEFORMATEXTENSIBLE.subformat.offset == 24 and mics.PROPERTYKEY.pid.offset == 16
    assert bytes(mics.IID_IAudioClient2)[:8] == bytes.fromhex("cd7867720af6da4e")


def test_every_method_stands_where_the_headers_have_it():
    for name, (slot, _) in mics.METHODS.items():
        kind, _, method = name.partition(".")
        assert slot == (2 if name == "Release" else 3 + TABLES[kind].split().index(method)), name


def test_the_plain_functions_get_their_types(monkeypatch):
    made = []

    def library(name):
        made.append(SimpleNamespace(**{n: SimpleNamespace() for n in (
            "CoInitializeEx CoUninitialize CoCreateInstance CoTaskMemFree PropVariantClear QueryPerformanceCounter QueryPerformanceFrequency "
            "SetThreadExecutionState".split())}))
        return made[-1]
    monkeypatch.setattr(c, "WinDLL", library, raising=False)
    win = mics._Windows()
    assert win.CoCreateInstance.restype is c.c_int32 and len(win.CoCreateInstance.argtypes) == 5
    assert win.CoTaskMemFree.restype is None and win.CoTaskMemFree.argtypes == (c.c_void_p,)


# ---- the list and the level
def test_the_list_names_default_and_headsets(windows):
    windows({"{0.0.1}.{a}": mic(), "b": mic(name="Headset (WH-1000)"), "c": mic(name="My AirPods"), "d": mic(name="Hands-Free AG"),
             "e": mic(name="Microphone (USB Headset)")}, default="{0.0.1}.{a}")
    found = mics.list_mics()
    assert found[0] == mics.Mic("{0.0.1}.{a}", "Desk microphone", True, False)
    assert [m.headset for m in found] == [False, True, True, True, False] and [m.default for m in found] == [True] + [False] * 4


def test_no_microphone_at_all_is_an_empty_list(windows):
    windows({})
    assert mics.list_mics() == []
    assert mics.can_raw("x") is False and mics.level("x") is None and mics.set_level("x", 5) is False


def test_a_thread_that_belongs_to_qt_is_left_as_it_is(windows, monkeypatch):
    fake = windows({"a": mic()}, "a")
    monkeypatch.setattr(fake, "CoInitializeEx", lambda *_: signed(0x80010106))
    monkeypatch.setattr(fake, "CoUninitialize", lambda: pytest.fail("not ours to end"))
    assert len(mics.list_mics()) == 1


def test_raw_and_level(windows):
    windows({"yes": mic(), "no": mic(raw=False), "unsaid": mic(raw=None), "stuck": mic(stuck=True)})
    assert [mics.can_raw(i) for i in ("yes", "no", "unsaid")] == [True, False, False]
    assert mics.level("yes") == 80 and mics.set_level("yes", 55) and mics.level("yes") == 55
    assert mics.set_level("yes", 300) and mics.level("yes") == 100
    assert not mics.set_level("stuck", 20) and mics.level("stuck") == 80


# ---- recording
def test_raw_and_default_of_one_microphone_together(windows, tmp_path):
    fake = windows({"a": mic(lambda i, raw: steady(8000 if raw else 2000, 8000 if raw else 2000)(i, raw))})
    r = mics.Recorder([("a", "raw", tmp_path / "raw.wav"), ("a", "default", str(tmp_path / "default.wav"))])
    assert not r.ready
    began = time.monotonic()
    r.start()
    time.sleep(.3)
    assert r.ready
    assert r.peaks() == pytest.approx([20 * np.log10(8000 / 32768), 20 * np.log10(2000 / 32768)], abs=.01)
    r.stop()
    r.stop()
    assert r.errors == {} and all(began <= t <= time.monotonic() for t in r.started)
    assert abs(fake.starts[0] - fake.starts[1]) < .05
    raw, default = read(tmp_path / "raw.wav"), read(tmp_path / "default.wav")
    assert len(raw) == len(default) == 9600 and abs(raw).max() == 8000 and abs(default).max() == 2000
    assert r.peaks() == [mics.FLOOR] * 2


def test_a_silent_packet_is_silence_and_its_memory_is_not_read(windows, tmp_path):
    windows({"a": mic(steady(5000, 5000, packets=3, flags={0: 2, 1: 2, 2: 2}, sound=False))})
    r = record([("a", "default", tmp_path / "a.wav")], .1)
    assert r.errors == {} and len(read(tmp_path / "a.wav")) == 1440 and not read(tmp_path / "a.wav").any()


def test_missing_sound_becomes_silence_of_the_same_length(windows, tmp_path):
    windows({"a": mic(steady(5000, 5000, flags={0: 1, 10: 1}, late=lambda i: .12 if i >= 10 else 0))})
    r = record([("a", "default", tmp_path / "a.wav")])
    sound = read(tmp_path / "a.wav")
    assert r.errors == {} and abs(len(sound) - 20 * 480 - 5760) <= 2
    assert abs(sound[:4800]).min() == 5000 and not sound[4802:4800 + 5758].any() and abs(sound[4800 + 5762:]).min() == 5000


def test_a_trembling_clock_adds_nothing_and_an_unsaid_break_is_found(windows, tmp_path):
    shake = lambda i: (.0015 if i % 2 else 0) + (.4 if i >= 12 else 0)
    windows({"a": mic(steady(5000, 5000, flags={i: 1 for i in range(10)}, late=shake))})
    record([("a", "default", tmp_path / "a.wav")])
    assert abs(len(read(tmp_path / "a.wav")) - 9600 - 19200) <= 75


def test_a_wrong_time_stamp_is_not_believed(windows, tmp_path):
    windows({"a": mic(steady(5000, 5000, flags={3: 5}, late=lambda i: -5000 if i != 3 else 0))})
    r = record([("a", "default", tmp_path / "a.wav")])
    assert r.errors == {} and len(read(tmp_path / "a.wav")) < 9600 + 4800
    assert abs(r.started[0] - time.monotonic()) < 3


def test_sleep_ends_the_recording_with_a_sentence(windows, tmp_path, monkeypatch):
    monkeypatch.setattr(mics, "LONGEST_GAP", .1)
    windows({"a": mic(steady(5000, 5000, flags={5: 1}, late=lambda i: .3 if i >= 5 else 0))})
    r = record([("a", "default", tmp_path / "a.wav")])
    assert r.errors == {0: mics.SLEPT} and len(read(tmp_path / "a.wav")) == 2400


@pytest.mark.parametrize("more, mode, said", [
    (dict(fail={"Activate": DENIED}), "default", mics.PRIVACY), (dict(fail={"Initialize": DENIED}), "default", mics.PRIVACY),
    (dict(fail={"Initialize": IN_USE}), "default", mics.BUSY), (dict(fail={"raw": 0x88890027}), "raw", mics.NO_RAW),
    (dict(fail={"Start": INVALIDATED}), "default", mics.GONE), (dict(fail={"Initialize": 0x80004005}), "default", mics.OTHER)])
def test_one_failing_microphone_does_not_stop_the_others(windows, tmp_path, more, mode, said):
    windows({"bad": mic(**more), "good": mic()})
    r = record([("bad", mode, tmp_path / "bad.wav"), ("good", "default", tmp_path / "good.wav"), ("gone", "raw", tmp_path / "gone.wav")])
    assert r.errors == {0: said, 2: mics.GONE} and "0x8" in r.codes[0] and "0x" not in "".join(r.errors.values())
    assert r.started[0] is None and r.started[1] and len(read(tmp_path / "good.wav")) == 9600
    assert not (tmp_path / "gone.wav").exists()


def test_a_microphone_unplugged_in_the_middle_keeps_its_file(windows, tmp_path):
    good = steady(3000, 3000)
    devices = {"a": mic(lambda i, raw: good(i, raw) if i < 7 else unplugged(devices, "a")), "b": mic()}
    windows(devices)
    r = record([("a", "raw", tmp_path / "a.wav"), ("b", "raw", tmp_path / "b.wav")])
    assert r.errors == {0: mics.GONE} and len(read(tmp_path / "a.wav")) == 7 * 480 and len(read(tmp_path / "b.wav")) == 9600


def test_a_microphone_that_sends_nothing(windows, tmp_path, monkeypatch):
    monkeypatch.setattr(mics, "NO_SOUND", .1)
    windows({"a": mic(lambda i, raw: None)})
    r = record([("a", "default", tmp_path / "a.wav")], 0)
    assert r.errors == {0: mics.SILENT} and r.started == [None] and len(read(tmp_path / "a.wav")) == 0


def test_stop_while_a_microphone_opens(windows, tmp_path):
    fake = windows({"slow": mic(slow=.4), "a": mic()})
    r = mics.Recorder([("slow", "raw", tmp_path / "slow.wav"), ("a", "raw", tmp_path / "a.wav")])
    r.start()
    time.sleep(.1)
    r.stop()
    assert not any(t.is_alive() for t in r._threads) and r.errors == {} and r.started == [None, None] and fake.starts == []
    assert not (tmp_path / "slow.wav").exists() and len(read(tmp_path / "a.wav")) == 0


def test_the_others_do_not_wait_long_for_a_slow_one(windows, tmp_path, monkeypatch):
    monkeypatch.setattr(mics, "OPENING", .1)
    fake = windows({"slow": mic(slow=.4), "a": mic()})
    r = record([("slow", "raw", tmp_path / "slow.wav"), ("a", "raw", tmp_path / "a.wav")])
    assert r.errors == {} and fake.starts[1] - fake.starts[0] > .2 and len(read(tmp_path / "slow.wav")) == 9600


def test_the_last_sound_is_not_lost(windows, tmp_path):
    windows({"a": mic(lambda i, raw: steady(900, 900)(i, raw) if i < 2 or r._stop.is_set() else None, late=True)})
    r = mics.Recorder([("a", "raw", tmp_path / "a.wav")])
    r.start()
    time.sleep(.1)
    r.stop()
    assert len(read(tmp_path / "a.wav")) == 9600


# ---- time: jitter, holes, sleep, a microphone that is lost
class Clock:
    """The time that mics.py sees: the real one and what a test adds to it, or only what the test says."""
    def __init__(self, stands=None):
        self.more, self.stands = 0, stands

    def monotonic(self):
        return time.monotonic() + self.more if self.stands is None else self.stands


def placed(sound, lost=None):
    """The same packets with their place in Windows' count, where lost {packet: samples} are missing before a packet."""
    def get(i, raw):
        packet = sound(i, raw)
        return packet if packet is None or isinstance(packet, int) else (*packet, i * 480 + sum(v for k, v in (lost or {}).items() if k <= i))
    return get


def test_trembling_stamps_do_not_make_the_file_longer(windows, tmp_path):
    shake = np.random.default_rng(1).normal(0, .004, 200)
    every = dict(packets=200, flags={i: 1 for i in range(200)}, late=lambda i: float(shake[i]))
    windows({"count": mic(placed(steady(5000, 5000, **every))), "none": mic(steady(5000, 5000, **every))})
    r = record([("count", "default", tmp_path / "a.wav"), ("none", "default", tmp_path / "b.wav")])
    counted, clock = read(tmp_path / "a.wav"), read(tmp_path / "b.wav")
    assert r.errors == {} and r.facts[0]["breaks"] == 200 and r.facts[0]["filled"] == 0 and abs(counted).min() == 5000
    assert abs(len(counted) - 96000) <= 200                 # nothing but the first stamp's own error
    assert abs(len(clock) - 96000) <= 1200                  # without a count some of it is taken for holes, but it does not add up


@pytest.mark.parametrize("flag", [0, 1])
@pytest.mark.parametrize("lost", [1, 37, 5000, 40000])
def test_a_hole_that_windows_counts_is_filled_to_the_sample(windows, tmp_path, lost, flag):
    shake = lambda i: (.001 if i % 2 else 0) + (lost / RATE if i >= 9 else 0)
    windows({"a": mic(placed(steady(5000, 5000, flags={9: flag}, late=shake), {9: lost}))})
    r = record([("a", "raw", tmp_path / "a.wav")])
    sound = read(tmp_path / "a.wav")
    assert r.errors == {} and len(sound) == 9600 + lost and r.facts[0]["filled"] == lost
    assert not sound[9 * 480:9 * 480 + lost].any() and abs(np.delete(sound, slice(9 * 480, 9 * 480 + lost))).min() == 5000


def test_a_count_in_another_rate_is_not_believed(windows, tmp_path):
    plain = steady(5000, 5000)
    windows({"a": mic(lambda i, raw: (*plain(i, raw), i * 960) if i < 20 else None)})      # as if it counted in 96 kHz
    r = record([("a", "raw", tmp_path / "a.wav")])
    assert len(read(tmp_path / "a.wav")) == 9600 and r.facts[0]["filled"] == 0


def test_packets_without_a_time_after_a_stall_count_once(windows, tmp_path, monkeypatch):
    began, plain, take = [], steady(5000, 5000, packets=10 ** 6), mics.Recorder._take

    def arriving(i, raw):                                   # in real time, and every stamp marked as wrong
        began or began.append(time.monotonic())
        sound, n, _, at = plain(i, raw)
        return (sound, n, 4, at) if i < (time.monotonic() - began[0]) / .01 else None

    def slow(self, i, *packet):
        if self.facts[0]["packets"] == 20:
            time.sleep(.6)
        take(self, i, *packet)
    monkeypatch.setattr(mics.Recorder, "_take", slow)
    windows({"a": mic(arriving)})
    r = record([("a", "raw", tmp_path / "a.wav")], 1)
    sound = read(tmp_path / "a.wav")
    assert r.errors == {} and len(sound) == r.facts[0]["packets"] * 480 and r.facts[0]["no_time"] == r.facts[0]["packets"] > 80
    assert abs(sound).min() == 5000


@pytest.mark.parametrize("after", ["nothing", "gone", "sound", "last packets, then nothing"])
def test_a_sleep_is_told_as_a_sleep(windows, tmp_path, monkeypatch, after):
    monkeypatch.setattr(mics, "time", clock := Clock())
    monkeypatch.setattr(mics, "NO_SOUND", .3)
    monkeypatch.setattr(mics, "BACK", .3)
    plain = steady(5000, 5000, packets=40)

    def sound(i, raw):
        if i < 10 or i < 12 and clock.more and after.startswith("last"):
            return plain(i, raw)
        if clock.more:
            return unplugged(devices, "a") if after == "gone" else (*plain(i, raw)[:3], 30.3 + i * .01) if after == "sound" and i < 40 else None
    devices = {"a": mic(sound)}
    windows(devices)
    r = mics.Recorder([("a", "raw", tmp_path / "a.wav")])
    r.start()
    time.sleep(.2)
    clock.more = 30
    time.sleep(.2 if after == "sound" else 1)
    r.stop()
    length = len(read(tmp_path / "a.wav"))
    if after == "sound":
        assert r.errors == {} and length == round(30.7 * RATE)
    else:
        assert r.errors == {0: mics.SLEPT} and length == (5760 if after.startswith("last") else 4800)


def test_a_microphone_that_comes_back_goes_on_in_the_same_file(windows, tmp_path):
    plain, opened = steady(5000, 5000, packets=60), []

    def sound(i, raw):
        if len(opened) == 1 and i == 10:
            devices["a"]["channels"] = 1
            opened.append(1)
            return unplugged(devices, "a")
        if len(opened) == 1:
            return plain(i, raw)
        return steady(5000, packets=20)(i, raw)
    devices = {"a": mic(sound), "b": mic(steady(3000, 3000, packets=20))}
    fake = windows(devices)
    r = mics.Recorder([("a", "raw", tmp_path / "a.wav"), ("b", "raw", tmp_path / "b.wav")])
    opened.append(0)
    r.start()
    time.sleep(.6)
    assert r.errors == {} and r.peaks()[0] == mics.FLOOR
    devices["a"]["fail"] = {}
    time.sleep(.6)
    r.stop()
    whole = read(tmp_path / "a.wav")
    assert r.errors == {} and r.facts[0]["reopened"] == 1 and len(fake.starts) == 3 and len(read(tmp_path / "b.wav")) == 9600
    assert abs(len(whole) / RATE - (fake.starts[2] - r.started[0] + .2)) < .001
    assert abs(whole[:4800]).min() == 5000 and not whole[4800:-9600].any() and abs(whole[-9600:]).min() == 5000


def test_a_microphone_that_does_not_come_back(windows, tmp_path, monkeypatch):
    monkeypatch.setattr(mics, "BACK", .6)
    plain, given = steady(5000, 5000), []                   # it opens again and again, but only the first time sound comes
    fake = windows({"dead": mic(lambda i, raw: given.append(i) or plain(i, raw) if len(given) < 5 else INVALIDATED)})
    began = time.monotonic()
    r = mics.Recorder([("dead", "raw", tmp_path / "a.wav")])
    r.start()
    while not r.errors and time.monotonic() < began + 5:
        time.sleep(.02)
    r.stop()
    assert r.errors == {0: mics.GONE} and "0x88890004" in r.codes[0] and .5 < time.monotonic() - began < 3
    assert len(fake.starts) > 1 and len(read(tmp_path / "a.wav")) == 2400


def test_windows_stays_awake_only_while_it_records(windows, tmp_path):
    fake = windows({"a": mic(), "bad": mic(fail={"Activate": DENIED})})
    r = mics.Recorder([("a", "raw", tmp_path / "a.wav"), ("bad", "raw", tmp_path / "b.wav")])
    r.start()
    time.sleep(.2)
    assert sorted(fake.awake.values()) == [0x80000000, 0x80000003] and r.facts[0]["awake"]
    r.stop()
    assert set(fake.awake.values()) == {0x80000000} and threading.get_ident() not in fake.awake


def test_a_muted_microphone_gets_a_sentence_until_sound_comes(windows, tmp_path):
    devices = {"a": mic(lambda i, raw: steady(0 if devices["a"]["muted"] else 900, 0, packets=10 ** 6)(i, raw) if i * .01 < time.monotonic() - began else None,
                        muted=1), "still": mic(steady(0, 0))}
    windows(devices)
    assert mics.muted("a") is True and mics.muted("still") is False and mics.muted("x") is None
    r, began = mics.Recorder([("a", "default", tmp_path / "a.wav"), ("still", "default", tmp_path / "b.wav")]), time.monotonic()
    r.start()
    time.sleep(1.4)
    assert r.errors == {0: mics.MUTED}
    r.errors.clear()                                        # a copy
    assert r.errors == {0: mics.MUTED}
    devices["a"]["muted"] = 0
    time.sleep(.2)
    assert r.errors == {} == r.codes
    r._fail(0, mics.MUTED)
    r._fail(0, mics.GONE)
    r._fail(0, mics.SILENT)
    assert r.errors == {0: mics.GONE}
    r.stop()


def test_stop_does_not_wait_for_a_disk_that_hangs(windows, tmp_path):
    windows({"a": mic(), "b": mic()})
    r = record([("a", "raw", tmp_path / "a.wav")], 0)
    wav = r._wavs[0] = mics._Wav(tmp_path / "c.wav")
    with wav.lock:
        began = time.monotonic()
        r.stop()
        assert 1 < time.monotonic() - began < 3 and r.errors == {0: mics.STUCK}
    wav.close()


def test_an_hour_stays_as_long_as_an_hour_and_two_microphones_stay_together(windows, tmp_path, monkeypatch):
    """Packets of 50 ms. The crystals are 120 millionths slow and 80 fast, the stamps tremble by 4 ms, every seventh packet is said to
    follow a break, and two real holes are in it. A mark every ten minutes shows whether both files still agree."""
    n, hour, holes = 2400, 3600, {900: .5, 2500: 1.25}      # second: seconds missing
    wavy = (np.where(np.arange(n) % 48 < 24, 1, -1) * 1000).astype(np.int16)[:, None]
    marked = wavy.copy()
    marked[0] = 30000
    for name, wrong, count in (("slow", -120e-6, True), ("fast", 80e-6, True), ("uncounted", -120e-6, False)):
        clock = Clock(5000.0)
        monkeypatch.setattr(mics, "time", clock)
        shake, state = np.random.default_rng(3).normal(0, .004, 80000), dict(at=0.0, place=0, left=dict(holes), mark=0)

        def sound(i, raw):
            at = state["at"]
            if at >= hour:
                return None
            flag = int(i % 7 == 0)
            for second in [k for k in state["left"] if at >= k]:
                lost = round(state["left"].pop(second) * RATE)
                state["at"] = at = at + lost / RATE / (1 + wrong)
                state["place"] += lost
                flag = 1
            here, place = wavy, state["place"]
            if at >= state["mark"] * 600:
                here, state["mark"] = marked, state["mark"] + 1
                state.setdefault("marks", []).append(at)
            state["at"], state["place"] = at + n / RATE / (1 + wrong), place + n
            clock.stands = 5000 + state["at"] + .01
            return here, n, flag, max(0, at + (shake[i] if i else 0)), *([place] if count else [])
        windows({"a": mic(sound, channels=1)})
        r = mics.Recorder([("a", "raw", tmp_path / f"{name}.wav")])
        r.start()
        while state["at"] < hour and any(t.is_alive() for t in r._threads):
            time.sleep(.05)
        r.stop()
        whole = read(tmp_path / f"{name}.wav")
        assert r.errors == {}
        assert abs(len(whole) / RATE - state["at"]) < .005, name
        found = np.flatnonzero(whole == 30000) / RATE
        assert len(found) == 6 and abs(found - state["marks"]).max() < (.005 if count else .02), name
        if count:
            assert r.facts[0]["filled"] == round(1.75 * RATE)
        assert abs(r.facts[0]["nudged"] + wrong * hour * RATE) < 300 or not count


# ---- several channels
def test_the_formats_asked_for(windows, tmp_path):
    fake = windows({"four": mic(steady(700, None), channels=4, mask=0x33, refuses=(4, 2))})
    r = record([("four", "raw", tmp_path / "a.wav")], .1)
    assert r.errors == {} and fake.formats == [(0xfffe, 4, 22), (1, 2, 0), (1, 1, 0)] and len(read(tmp_path / "a.wav")) == 9600


def test_a_format_that_cannot_be_had_without_processing(windows, tmp_path):
    windows({"many": mic(channels=16, refuses=(16, 2, 1))})
    assert record([("many", "raw", tmp_path / "a.wav"), ("many", "default", tmp_path / "b.wav")], 0).errors == {0: mics.NO_RAW, 1: mics.OTHER}


@pytest.mark.parametrize("left, right", [(6000, 0), (0, 6000), (6000, -6000), (6000, 6000), (30, 6000)])
def test_a_voice_is_neither_halved_nor_cancelled(windows, tmp_path, left, right):
    windows({"a": mic(steady(left, right))})
    record([("a", "raw", tmp_path / "a.wav")], .1)
    assert abs(read(tmp_path / "a.wav")[960:]).min() == 6000


def test_hiss_in_a_pause_does_not_take_the_voice_away():
    r, mono = np.random.default_rng(1), mics._Mono()

    def block(voice):
        a = np.stack([r.normal(0, 60, 480), r.normal(0, 5, 480)], axis=1)
        a[:, 1] += voice * np.sin(np.arange(480) / 10)
        return a.astype(np.int16)
    for _ in range(300):
        mono(block(0))
    assert mono.now == 0
    out = np.concatenate([mono(block(5000)) for _ in range(3)])
    assert mono.now == 1 and np.abs(out[480:]).max() > 4500
    for _ in range(1500):                                   # 15 seconds of pause
        mono(block(0))
    assert mono.now == 1


# ---- the file
def test_the_file_is_valid_while_it_grows_and_full_disks_get_a_sentence(tmp_path, monkeypatch):
    w = mics._Wav(tmp_path / "a.wav")
    w.write(np.ones(480, np.int16))
    for _ in range(250):
        w.write(np.ones(480, np.int16))
    with wave.open(str(tmp_path / "a.wav")) as f:           # as if the app had died here
        assert RATE < f.getnframes() <= 251 * 480 and f.getnframes() > 251 * 480 - RATE
        assert len(f.readframes(10 ** 9)) == 2 * f.getnframes()
    w.silence(3 * RATE + 7)
    w.close()
    w.write(np.ones(5, np.int16))
    assert len(read(tmp_path / "a.wav")) == 251 * 480 + 3 * RATE + 7
    r = mics.Recorder([("a", "raw", "x"), ("b", "raw", "y")])
    r._failure(0, OSError(28, "No space left on device"))
    r._failure(1, PermissionError(13, "no"))
    assert r.errors == {0: mics.FULL, 1: mics.UNWRITTEN}
    monkeypatch.setattr(mics, "MOST", 1000)
    w = mics._Wav(tmp_path / "b.wav")
    with pytest.raises(mics._Failed, match="longest"):
        w.write(np.ones(1500, np.int16))
    w.close()
    assert len(read(tmp_path / "b.wav")) == 1000


def test_a_folder_that_is_gone(windows, tmp_path):
    windows({"a": mic()})
    assert record([("a", "raw", tmp_path / "no" / "a.wav")], 0).errors == {0: mics.UNWRITTEN}


# ---- Mac and Linux
def test_elsewhere_only_the_default_way(monkeypatch, tmp_path):
    from PySide6.QtCore import QByteArray, QIODevice
    from PySide6.QtWidgets import QApplication
    from PySide6 import QtMultimedia as qt
    app = QApplication.instance() or QApplication([])                       # one that can also show windows: later tests share it
    monkeypatch.setattr(mics, "_on_windows", lambda: False)

    class Device:
        def __init__(self, name): self.name = name
        def id(self): return QByteArray(self.name.encode())
        def description(self): return self.name
        def preferredFormat(self):
            f = qt.QAudioFormat()
            f.setChannelCount(2)
            return f
        def isFormatSupported(self, f): return f.channelCount() == 2

    class Sound(QIODevice):
        def __init__(self):
            super().__init__()
            self.data = b""
            self.open(QIODevice.ReadOnly)
        def bytesAvailable(self): return len(self.data)
        def readAll(self):
            data, self.data = self.data, b""
            return QByteArray(data)

    class Source:
        made = []
        def __init__(self, device, form): self.device, self.stopped = device, False; self.made.append(self)
        def setBufferSize(self, n): pass
        def start(self):
            self.sound = None if self.device.name == "Broken" else Sound()
            return self.sound
        def stop(self): self.stopped = True
        def error(self): return qt.QtAudio.Error.NoError

    devices = [Device("Good"), Device("Broken")]
    monkeypatch.setattr(qt, "QAudioSource", Source)
    monkeypatch.setattr(qt, "QMediaDevices", SimpleNamespace(audioInputs=lambda: devices, defaultAudioInput=lambda: devices[1]))
    assert mics.list_mics() == [mics.Mic("Good", "Good", False, False), mics.Mic("Broken", "Broken", True, False)]
    assert mics.can_raw("Good") is False and mics.level("Good") is None and mics.set_level("Good", 50) is False
    r = mics.Recorder([("Good", "default", tmp_path / "a.wav"), ("Good", "raw", tmp_path / "b.wav"), ("Broken", "default", tmp_path / "c.wav")])
    r.start()
    assert r.errors == {1: mics.NO_RAW, 2: mics.QT_OTHER} and not r.ready
    source = Source.made[0]
    whole = steady(4000, 4000)(0, False)[0].astype("<i2").tobytes()
    for part in (whole[:701], whole[701:], whole):          # a read may end in the middle of a sample
        source.sound.data += part
        source.sound.readyRead.emit()
    app.processEvents()
    assert r.ready and r.peaks()[0] == pytest.approx(20 * np.log10(4000 / 32768), abs=.01)
    source.sound.data = whole
    r.stop()
    assert source.stopped and len(read(tmp_path / "a.wav")) == 1440 and abs(read(tmp_path / "a.wav")).min() == 4000
