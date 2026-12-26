"""Every microphone at once, with and without Windows' own voice processing. SPDX-License-Identifier: GPL-3.0-or-later

Windows: WASAPI in shared mode through ctypes, one thread and one client for each file, so the same microphone can be recorded
"raw" (no processing) and "default" (the way every app hears it) at the same time. No Qt and no event loop is needed.
Mac and Linux: Qt's QAudioSource, "default" only. There start() and stop() belong in the thread that runs Qt's event loop
(a QCoreApplication must exist), and sound only arrives while that loop runs.

    r = Recorder([(mic.id, "raw", "a.wav"), (mic.id, "default", "b.wav")])
    r.start()       returns at once. The microphones open in the background, wait for each other, then start together
    r.ready         True when every file has its first sound or an entry in r.errors. Count time from here, not from start()
    r.peaks()       the loudest sample of each file since the last call, in dBFS
    r.stop()        returns when the files are complete
    r.errors        a copy: what went wrong with each file, in a sentence
    r.facts         what Windows said while it recorded, for our reports

While it records, Windows is asked not to sleep. A microphone that is reconfigured or comes back within a few seconds goes on in the same
file, with silence for the time between.

Numbers, GUIDs and the order of methods were checked on Dec 25, 2026 against the mingw-w64 headers
(github.com/mingw-w64/mingw-w64, mingw-w64-headers/include) and learn.microsoft.com/windows/win32 (coreaudio, api/audioclient,
api/endpointvolume, api/winbase, sysinfo).
"""
from contextlib import contextmanager
import ctypes as c
import errno
import re
import struct
import sys
import threading
import time
from typing import NamedTuple

import numpy as np

RATE = 48000
FLOOR = -120.0                              # dBFS of digital silence
OPENING = 4.0                               # seconds the others wait for a slow microphone before they start without it
NO_SOUND = 5.0                              # seconds without any sound data before a microphone counts as dead
HOLE = 3.0                                  # seconds in which this program itself did not run: the computer slept
BACK = 5.0                                  # seconds in which a lost microphone may come back
LONGEST_GAP = 60.0                          # seconds of silence put in for missing sound; more means the computer slept
TOLD_GAP = .002                             # seconds missing where Windows says so; less is the clock's own trembling
DENIED_GAP = .02                            # the same where Windows says so, but its count of samples goes on without a hole
UNSAID_GAP = .25                            # seconds missing by the clock although Windows did not mention it
DRIFT = .001                                # seconds a file may be away from the clock before it is brought back
SILENCE = 2                                 # the loudest sample (of 32768) of a microphone that is muted
MOST = (2 ** 32 - 1 - 36) // 2              # samples in a WAV file: its sizes are 32 bits (12 hours)
HEADSET = re.compile(r"^(Headset|Hands-Free)|AirPods", re.I)

PRIVACY = ("Windows does not let the Studio use the microphone. Open Windows Settings, then Privacy & security, then Microphone, "
           "and switch on \"Microphone access\" and \"Let desktop apps access your microphone\".")
GONE = "This microphone was unplugged, switched off or changed. Connect it again, then try again."
BUSY = "Another app is using this microphone on its own. Close that app, then try again."
NO_RAW = "This microphone cannot be recorded without Windows' own voice processing."
SERVICE = "Windows' sound service is not running. Restart the computer, then try again."
SILENT = "This microphone sends no sound. Unplug it and connect it again, or choose another one."
SLOW = "This microphone did not answer. Unplug it and connect it again, then try again."
SLEPT = "The microphone stopped for a while, perhaps because the computer slept. The recording ends there."
MUTED = ("This microphone is muted, so only silence is recorded. Open Windows Settings, then System, then Sound, choose the microphone "
         "and unmute it. If it has a mute button of its own, press that.")
OTHER = "This microphone could not be recorded. Unplug it and connect it again, or choose another one."
QT_OTHER = "This microphone could not be opened. Check that this computer allows the Studio to use the microphone, or choose another one."
FULL = "The disk is full, so the recording stopped. Free some space, then try again."
UNWRITTEN = "The recording could not be written to disk. Check that the folder still exists and may be written to."
STUCK = "The disk did not answer in time, so the last part of this recording may be missing."
LONG = "The recording reached the longest length one sound file can hold. What was recorded is kept."


class Mic(NamedTuple):
    id: str
    name: str
    default: bool
    headset: bool


class _Failed(Exception):
    """said: the sentence for the person. code: what Windows answered, for our own reports."""
    def __init__(self, said, code=""):
        super().__init__(said)
        self.said, self.code = said, code


# ---- the parts of Windows' COM that are used ----------------------------------------------------------------------
class GUID(c.Structure):
    _fields_ = [("a", c.c_uint32), ("b", c.c_uint16), ("c", c.c_uint16), ("d", c.c_uint8 * 8)]

    @classmethod
    def of(cls, text):
        import uuid
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class PROPERTYKEY(c.Structure):             # wtypes.h
    _fields_ = [("fmtid", GUID), ("pid", c.c_uint32)]


class _Blob(c.Structure):                   # the largest member: it gives the union its 16 bytes in a 64-bit program
    _fields_ = [("size", c.c_uint32), ("data", c.c_void_p)]


class _Value(c.Union):
    _fields_ = [("boolVal", c.c_int16), ("pwszVal", c.c_void_p), ("hVal", c.c_int64), ("blob", _Blob)]


class PROPVARIANT(c.Structure):             # propidl.h: 24 bytes in a 64-bit program
    _anonymous_ = ("value",)
    _fields_ = [("vt", c.c_uint16), ("r1", c.c_uint16), ("r2", c.c_uint16), ("r3", c.c_uint16), ("value", _Value)]


class WAVEFORMATEXTENSIBLE(c.Structure):    # mmreg.h, inside pshpack1.h: 18 bytes of WAVEFORMATEX, 40 in all
    _pack_ = 1
    _fields_ = [("tag", c.c_uint16), ("channels", c.c_uint16), ("rate", c.c_uint32), ("bytes_per_second", c.c_uint32),
                ("frame", c.c_uint16), ("bits", c.c_uint16), ("extra", c.c_uint16),
                ("valid_bits", c.c_uint16), ("mask", c.c_uint32), ("subformat", GUID)]


class AudioClientProperties(c.Structure):   # audioclient.h: the form with Options (Windows 8.1 and later), 16 bytes
    _fields_ = [("cbSize", c.c_uint32), ("bIsOffload", c.c_int32), ("eCategory", c.c_int32), ("Options", c.c_int32)]


CLSID_MMDeviceEnumerator = GUID.of("bcde0395-e52f-467c-8e3d-c4579291692e")      # mmdeviceapi.idl
IID_IMMDeviceEnumerator = GUID.of("a95664d2-9614-4f35-a746-de8db63617e6")
IID_IAudioClient2 = GUID.of("726778cd-f60a-4eda-82de-e47610cd78aa")             # audioclient.idl
IID_IAudioCaptureClient = GUID.of("c8adbd64-e71e-48a0-a4de-185c395cd317")
IID_IAudioEndpointVolume = GUID.of("5cdf2c82-841e-4546-9722-0cf74078229a")      # endpointvolume.idl
SUBTYPE_PCM = GUID.of("00000001-0000-0010-8000-00aa00389b71")                   # ksmedia.h
FRIENDLY_NAME = PROPERTYKEY(GUID.of("a45c254e-df1c-4efd-8020-67d146a850e0"), 14)    # functiondiscoverykeys_devpkey.h
RAW_SUPPORTED = PROPERTYKEY(GUID.of("8943b373-388c-4395-b557-bc6dbaffafdb"), 2)     # propkey.h: System.Devices.AudioDevice.RawProcessingSupported
VT_BOOL, VT_LPWSTR = 11, 31                 # wtypes.idl
CLSCTX_ALL = 0x17                           # objbase.h: in-process server and handler, local and remote server
ECAPTURE, EMULTIMEDIA = 1, 1                # EDataFlow, ERole. Qt asks for the same role (qwindowsaudiodevices.cpp)
DEVICE_STATE_ACTIVE = 1
STGM_READ = 0
AUTOCONVERTPCM, SRC_DEFAULT_QUALITY = 0x80000000, 0x08000000                    # audiosessiontypes.h
OPTIONS_RAW = 1                             # AUDCLNT_STREAMOPTIONS_RAW
DISCONTINUITY, SILENT_FLAG, TIMESTAMP_ERROR = 1, 2, 4                           # _AUDCLNT_BUFFERFLAGS
BUFFER_EMPTY = 0x08890001                   # AUDCLNT_S_BUFFER_EMPTY, a success code
E_INVALIDARG, UNSUPPORTED_FORMAT = 0x80070057, 0x88890008
RPC_E_CHANGED_MODE = 0x80010106
LOST = ("0x88890004", "0x88890026")         # DEVICE_INVALIDATED, RESOURCES_INVALIDATED: often only reconfigured, so it is opened again
KEEP_AWAKE, LET_SLEEP = 0x80000003, 0x80000000      # winbase.h: ES_CONTINUOUS, with ES_SYSTEM_REQUIRED and ES_DISPLAY_REQUIRED
SAID = {0x80070005: PRIVACY,                # E_ACCESSDENIED
        0x88890004: GONE, 0x88890026: GONE, 0x8889000f: GONE, 0x80070490: GONE,     # DEVICE_INVALIDATED, RESOURCES_INVALIDATED, ENDPOINT_CREATE_FAILED, E_NOTFOUND
        0x8889000a: BUSY, 0x88890012: BUSY,                                         # DEVICE_IN_USE, EXCLUSIVE_MODE_ONLY
        0x88890027: NO_RAW, 0x88890010: SERVICE}                                    # RAW_MODE_UNSUPPORTED, SERVICE_NOT_RUNNING

_call = getattr(c, "WINFUNCTYPE", c.CFUNCTYPE)       # the second one only exists for the tests on other systems
_out = c.POINTER(c.c_void_p)
_u32, _float = c.c_uint32, c.c_float
_guid, _pu32, _pu64 = c.POINTER(GUID), c.POINTER(c.c_uint32), c.POINTER(c.c_uint64)


def _method(slot, *kinds):
    """slot: the method's place in the table, where IUnknown takes 0 to 2. The HRESULT is a plain 32-bit number here,
    because ctypes.HRESULT would raise its own error."""
    return slot, _call(c.c_int32, c.c_void_p, *kinds)


METHODS = {                                 # the order in the .idl files; IAudioClient2 begins after IAudioClient's 12
    "Release": _method(2),
    "Enumerator.EnumAudioEndpoints": _method(3, c.c_int32, _u32, _out),
    "Enumerator.GetDefaultAudioEndpoint": _method(4, c.c_int32, c.c_int32, _out),
    "Enumerator.GetDevice": _method(5, c.c_wchar_p, _out),
    "Collection.GetCount": _method(3, _pu32),
    "Collection.Item": _method(4, _u32, _out),
    "Device.Activate": _method(3, _guid, _u32, c.c_void_p, _out),
    "Device.OpenPropertyStore": _method(4, _u32, _out),
    "Device.GetId": _method(5, _out),
    "Store.GetValue": _method(5, c.POINTER(PROPERTYKEY), c.POINTER(PROPVARIANT)),
    "Client.Initialize": _method(3, c.c_int32, _u32, c.c_int64, c.c_int64, c.c_void_p, c.c_void_p),
    "Client.GetMixFormat": _method(8, _out),
    "Client.Start": _method(10),
    "Client.Stop": _method(11),
    "Client.GetService": _method(14, _guid, _out),
    "Client.SetClientProperties": _method(16, c.POINTER(AudioClientProperties)),
    "Capture.GetBuffer": _method(3, _out, _pu32, _pu32, _pu64, _pu64),
    "Capture.ReleaseBuffer": _method(4, _u32),
    "Volume.SetMasterVolumeLevelScalar": _method(7, _float, c.c_void_p),
    "Volume.GetMasterVolumeLevelScalar": _method(9, c.POINTER(_float)),
    "Volume.GetMute": _method(15, c.POINTER(c.c_int32)),
}


def _check(answer, step):
    """answer: an HRESULT. Success is any number without the top bit."""
    code = answer & 0xffffffff
    if code & 0x80000000:
        raise _Failed(SAID.get(code, OTHER), f"{step} 0x{code:08x}")
    return code


class _Com:
    """One COM object. `with` releases it."""
    def __init__(self, pointer, kind):
        if not pointer:
            raise _Failed(OTHER, f"{kind} is empty")
        self.pointer, self.kind = pointer, kind

    def raw(self, name, *args):
        slot, kind = METHODS[name]
        table = c.cast(self.pointer, c.POINTER(_out))[0]
        return kind(table[slot])(self.pointer, *args)

    def do(self, name, *args):
        name = f"{self.kind}.{name}"
        return _check(self.raw(name, *args), name)

    def get(self, kind, name, *args):
        """A method whose last argument hands back another object."""
        out = c.c_void_p()
        self.do(name, *args, c.byref(out))
        return _Com(out.value, kind)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.pointer:
            self.raw("Release")
            self.pointer = None


class _Windows:
    """The few plain functions of ole32 and kernel32."""
    def __init__(self):
        ole, kernel = c.WinDLL("ole32"), c.WinDLL("kernel32")
        for library, name, result, kinds in (
                (ole, "CoInitializeEx", c.c_int32, (c.c_void_p, _u32)), (ole, "CoUninitialize", None, ()),
                (ole, "CoCreateInstance", c.c_int32, (_guid, c.c_void_p, _u32, _guid, _out)),
                (ole, "CoTaskMemFree", None, (c.c_void_p,)), (ole, "PropVariantClear", c.c_int32, (c.POINTER(PROPVARIANT),)),
                (kernel, "QueryPerformanceCounter", c.c_int32, (c.POINTER(c.c_int64),)),
                (kernel, "QueryPerformanceFrequency", c.c_int32, (c.POINTER(c.c_int64),)),
                (kernel, "SetThreadExecutionState", _u32, (_u32,))):
            function = getattr(library, name)
            function.restype, function.argtypes = result, kinds
            setattr(self, name, function)

    def clock(self):
        """Seconds of the counter that also stamps the sound (IAudioCaptureClient::GetBuffer: 10,000,000 * t / f)."""
        t, f = c.c_int64(), c.c_int64()
        self.QueryPerformanceCounter(c.byref(t))
        self.QueryPerformanceFrequency(c.byref(f))
        return t.value / f.value


_windows = None


def _on_windows():
    return sys.platform == "win32"


@contextmanager
def _enumerator():
    """COM for this thread, and the list of sound devices. Every start is paid back with one end, except where the thread
    already belongs to Qt in another mode: then COM works as it is, and there is nothing to end."""
    global _windows
    if _windows is None:
        _windows = _Windows()
    win = _windows
    began = win.CoInitializeEx(None, 0) & 0xffffffff            # COINIT_MULTITHREADED
    if began != RPC_E_CHANGED_MODE:
        _check(began, "CoInitializeEx")
    try:
        out = c.c_void_p()
        _check(win.CoCreateInstance(c.byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL, c.byref(IID_IMMDeviceEnumerator),
                                    c.byref(out)), "CoCreateInstance")
        with _Com(out.value, "Enumerator") as found:
            yield win, found
    finally:
        if began != RPC_E_CHANGED_MODE:
            win.CoUninitialize()


def _id(win, device):
    out = c.c_void_p()
    device.do("GetId", c.byref(out))
    try:
        return c.wstring_at(out.value)
    finally:
        win.CoTaskMemFree(out)


def _property(win, device, key):
    """A text, True or False, or None when the device does not say."""
    with device.get("Store", "OpenPropertyStore", STGM_READ) as store:
        value = PROPVARIANT()
        store.do("GetValue", c.byref(key), c.byref(value))
        try:
            if value.vt == VT_LPWSTR and value.pwszVal:
                return c.wstring_at(value.pwszVal)
            return value.boolVal != 0 if value.vt == VT_BOOL else None
        finally:
            win.PropVariantClear(c.byref(value))


@contextmanager
def _volume(mic_id):
    with _enumerator() as (_, found), found.get("Device", "GetDevice", mic_id) as device, \
            device.get("Volume", "Activate", c.byref(IID_IAudioEndpointVolume), CLSCTX_ALL, None) as volume:
        yield volume


def _read_level(volume):
    level = _float()
    volume.do("GetMasterVolumeLevelScalar", c.byref(level))
    return min(100, max(0, round(level.value * 100)))


# ---- what the rest of the Studio asks -----------------------------------------------------------------------------
def list_mics():
    """Every microphone that is connected and switched on. Empty when the computer cannot say."""
    if not _on_windows():
        from PySide6.QtMultimedia import QMediaDevices
        default = QMediaDevices.defaultAudioInput().id()
        return [Mic(bytes(d.id()).decode(), d.description(), d.id() == default, bool(HEADSET.search(d.description())))
                for d in QMediaDevices.audioInputs()]
    mics = []
    try:
        with _enumerator() as (win, found):
            try:
                with found.get("Device", "GetDefaultAudioEndpoint", ECAPTURE, EMULTIMEDIA) as device:
                    default = _id(win, device)
            except _Failed:
                default = None                               # no microphone at all is an error to Windows
            with found.get("Collection", "EnumAudioEndpoints", ECAPTURE, DEVICE_STATE_ACTIVE) as devices:
                count = _u32()
                devices.do("GetCount", c.byref(count))
                for i in range(count.value):
                    try:
                        with devices.get("Device", "Item", i) as device:
                            mic_id, name = _id(win, device), _property(win, device, FRIENDLY_NAME) or "Microphone"
                    except _Failed:
                        continue                             # unplugged just now
                    mics.append(Mic(mic_id, name, mic_id == default, bool(HEADSET.search(name))))
    except (_Failed, OSError):
        pass
    return mics


def can_raw(mic_id):
    """Whether Windows can hand over this microphone's sound without processing it."""
    if not _on_windows():
        return False
    try:
        with _enumerator() as (win, found), found.get("Device", "GetDevice", mic_id) as device:
            return _property(win, device, RAW_SUPPORTED) is True
    except (_Failed, OSError):
        return False


def level(mic_id):
    """The microphone's volume in Windows, 0 to 100. None when it is not known."""
    if not _on_windows():
        return None
    try:
        with _volume(mic_id) as volume:
            return _read_level(volume)
    except (_Failed, OSError):
        return None


def muted(mic_id):
    """Whether Windows has this microphone muted. None when it is not known."""
    if not _on_windows():
        return None
    try:
        with _volume(mic_id) as volume:
            answer = c.c_int32()
            volume.do("GetMute", c.byref(answer))
            return bool(answer.value)
    except (_Failed, OSError):
        return None


def set_level(mic_id, value):
    """True when the microphone really took the new volume (some have only a few steps, or none)."""
    if not _on_windows():
        return False
    value = min(100, max(0, int(value)))
    try:
        with _volume(mic_id) as volume:
            volume.do("SetMasterVolumeLevelScalar", value / 100, None)
            return abs(_read_level(volume) - value) <= 3
    except (_Failed, OSError):
        return False


# ---- recording ----------------------------------------------------------------------------------------------------
class _Wav:
    """Mono 48 kHz 16-bit. The sizes in the header are brought up to date every second, so if the app dies, the file opens
    anywhere and at most its last second is missing."""
    def __init__(self, path):
        self.lock, self.samples, self.told, self.closed = threading.Lock(), 0, 0, False
        self.file = open(path, "wb")
        try:
            self._header()
        except OSError:
            self.file.close()
            raise

    def _header(self):
        self.file.flush()                                   # the sound first: a header never promises more than there is
        size = self.samples * 2
        self.file.seek(0)
        self.file.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + size, b"WAVE", b"fmt ", 16, 1, 1, RATE, RATE * 2, 2, 16, b"data", size))
        self.file.flush()
        self.file.seek(0, 2)
        self.told = self.samples

    def write(self, sound):
        with self.lock:
            if self.closed:
                return
            room = MOST - self.samples
            self.file.write(sound[:room].astype("<i2").tobytes())
            self.samples += min(len(sound), room)
            if not self.told or self.samples - self.told >= RATE:
                self._header()
            if len(sound) > room:
                raise _Failed(LONG)

    def silence(self, samples):
        while samples > 0:
            self.write(np.zeros(min(samples, RATE), np.int16))
            samples -= RATE

    def close(self, wait=2.0):
        if not self.lock.acquire(timeout=wait):             # a disk that hangs in write(); the header is at most a second old
            raise _Failed(STUCK, "write hangs")
        try:
            if self.closed:
                return
            self.closed = True
            try:
                self._header()
            finally:
                self.file.close()
        finally:
            self.lock.release()


class _Mono:
    """One channel out of several. The sum would halve a voice that is on one channel only and lose one that is upside down on the
    other, so the louder channel is taken. It changes only for one that is clearly louder (6 dB), and remembers for a while who had
    the voice, so that hiss in a pause does not count."""
    def __init__(self):
        self.now, self.soon, self.held = 0, 0.0, 0.0

    def __call__(self, block):
        if block.shape[1] == 1:
            return block[:, 0]
        n = len(block)
        self.soon = self.soon + (1 - np.exp(-n / (.1 * RATE))) * (block.astype(np.float32).var(axis=0) - self.soon)
        self.held = np.maximum(self.held * np.exp(-n / (10 * RATE)), self.soon)
        best = int(self.held.argmax())
        old = block[:, self.now]
        if best == self.now or self.held[best] <= 4 * self.held[self.now] + 1:
            return old
        self.now = best
        fade = np.minimum(np.arange(1, n + 1) / min(n, 480), 1)     # 10 ms, or it clicks
        return np.round(old * (1 - fade) + block[:, best] * fade).astype(np.int16)


class _Line:
    """Where one file stands against the clock. Everything is measured from the file's own end, so the trembling of the time stamps
    cannot add up. A real hole is filled at once. The rest, a microphone whose 48 kHz are not quite the computer's, goes into `mean`
    and is taken back one sample at a time. That keeps the files of several microphones together, for hours."""
    def __init__(self):
        self.next, self.fits = None, False                  # the count of samples Windows should give next; whether it did so last time
        self.packets, self.mean, self.spread = 0, 0.0, TOLD_GAP
        self.back, self.lost = False, None                  # opened again and nothing heard yet; since when the microphone is lost
        self.heard, self.woke = None, None                  # the last packet, and the end of a hole in our own reading
        self.loudest, self.asked = 0, None

    def packet(self, n, broken, late, place, most):
        """late: seconds from the file's end to this packet, None without a usable time. place: the packet's place in Windows' count.
        most: seconds that can be missing at most. Returns the samples missing before it, and 1, 0 or -1 to add to it."""
        hole = None if place is None or self.next is None else place - self.next
        self.next = None if place is None else place + n
        slack = max(TOLD_GAP, 6 * self.spread)
        away = None if late is None else late - self.mean
        gap = 0
        # Windows' count is exact, but nothing says it counts in our 48 kHz when it converts the rate: it is believed after it has
        # fitted once, and only together with the clock.
        if hole and hole > 0 and self.fits and (hole / RATE <= most if away is None else abs(away - hole / RATE) <= slack + DENIED_GAP):
            gap = hole
        elif away is not None and away > (max(UNSAID_GAP, slack) if not broken else slack + DENIED_GAP if hole == 0 else slack):
            gap = round(away * RATE)
        if hole is not None:
            self.fits = hole in (0, gap)
        if late is None:
            return gap, 0
        self.packets = min(self.packets + 1, 500)           # the mean of about the last 5 seconds. One wild stamp counts little
        rest = min(.05, max(-.05, away - gap / RATE))
        self.mean += rest / self.packets
        self.spread += (abs(rest) - self.spread) / max(10, self.packets)
        nudge = 0 if self.packets < 100 or abs(self.mean) < DRIFT else 1 if self.mean > 0 else -1
        self.mean -= nudge / RATE
        return gap, nudge


def _nudged(sound, by):
    """One sample more or less, where the sound stands stillest: there nobody hears it."""
    if not by or len(sound) < 2:
        return sound
    at = int(np.abs(np.diff(sound.astype(np.int32))).argmin())
    return np.insert(sound, at, sound[at]) if by > 0 else np.delete(sound, at)


class _Stream:
    """One client of one microphone in Windows: opened, started, read and closed by the same thread."""
    def __init__(self, win, found, mic_id, raw, facts):
        self.win, self.client, self.capture, self.facts = win, None, None, facts
        try:
            with found.get("Device", "GetDevice", mic_id) as device:
                self._open(device, raw)
        except BaseException:
            self.close()
            raise
        # Once is enough: from Python 3.13 on time.monotonic() is this very counter, which also runs on while the computer sleeps.
        # The shortest of five, or a moment without the processor in between would move the whole file.
        self.shift = min(self._look() for _ in range(5))[1]

    def _look(self):
        before, stamp, after = time.monotonic(), self.win.clock(), time.monotonic()
        return after - before, (before + after) / 2 - stamp

    def _new_client(self, device, raw):
        self.close()                                         # a client whose Initialize failed cannot be used again
        self.client = device.get("Client", "Activate", c.byref(IID_IAudioClient2), CLSCTX_ALL, None)
        if raw:                                              # must come before Initialize. Category 0: AudioCategory_Other
            wanted = AudioClientProperties(c.sizeof(AudioClientProperties), 0, 0, OPTIONS_RAW)
            self.client.do("SetClientProperties", c.byref(wanted))

    def _open(self, device, raw):
        self._new_client(device, raw)
        mix = c.c_void_p()
        self.client.do("GetMixFormat", c.byref(mix))
        try:
            form = c.cast(mix, c.POINTER(WAVEFORMATEXTENSIBLE)).contents
            own = (form.channels, form.mask if form.tag == 0xfffe and form.extra >= 22 else 0)
            self.facts["mix"] = f"{form.rate} Hz, {form.channels} channels, {form.bits} bits, tag 0x{form.tag:04x}, mask 0x{own[1]:x}"
        finally:
            self.win.CoTaskMemFree(mix)
        # The microphone's own channels first: Windows' way of making one out of two is not documented, ours is _Mono.
        tries = [own] + [t for t in ((2, 0), (1, 0)) if t[0] != own[0]]
        for i, (channels, mask) in enumerate(tries):
            if i:
                self._new_client(device, raw)
            more = channels > 2                              # WAVEFORMATEX alone is for one or two channels
            form = WAVEFORMATEXTENSIBLE(0xfffe if more else 1, channels, RATE, RATE * channels * 2, channels * 2, 16,
                                        22 if more else 0, 16, mask, SUBTYPE_PCM)
            # Read by the clock from a buffer of 2 seconds, not by events: those need a buffer of the shortest length
            # (IAudioClient::Initialize, remarks), and a busy moment in this program would cost sound.
            code = self.client.raw("Client.Initialize", 0, AUTOCONVERTPCM | SRC_DEFAULT_QUALITY, 2 * 10_000_000, 0, c.byref(form), None)
            if code & 0xffffffff not in (E_INVALIDARG, UNSUPPORTED_FORMAT) or i == len(tries) - 1:
                break
        if raw and code & 0xffffffff in (E_INVALIDARG, UNSUPPORTED_FORMAT):     # too many channels to be converted without processing
            raise _Failed(NO_RAW, f"Client.Initialize 0x{code & 0xffffffff:08x}")
        _check(code, "Client.Initialize")
        self.channels = channels
        self.capture = self.client.get("Capture", "GetService", c.byref(IID_IAudioCaptureClient))

    def packets(self):
        """What has arrived: (sound or None for silence, samples, a break before it, time of its first sample or None, its place in
        Windows' count of samples)."""
        data, frames, flags, place, stamp = c.c_void_p(), _u32(), _u32(), c.c_uint64(), c.c_uint64()
        while True:
            code = self.capture.do("GetBuffer", c.byref(data), c.byref(frames), c.byref(flags), c.byref(place), c.byref(stamp))
            n = frames.value
            if code == BUFFER_EMPTY or not n:
                return
            silent = bool(flags.value & SILENT_FLAG) or not data.value     # then the data means nothing and must not be used
            sound = None if silent else np.frombuffer(c.string_at(data, n * self.channels * 2), "<i2").reshape(n, self.channels)
            self.capture.do("ReleaseBuffer", n)              # quickly, and always the whole packet
            at = None if flags.value & TIMESTAMP_ERROR else stamp.value / 1e7 + self.shift
            for name, here in (("packets", True), ("breaks", flags.value & DISCONTINUITY), ("silent", silent), ("no_time", at is None)):
                self.facts[name] += bool(here)
            yield sound, n, bool(flags.value & DISCONTINUITY), at, place.value

    def close(self):
        for thing in (self.capture, self.client):
            if thing:
                thing.__exit__()
        self.capture = self.client = None


class Recorder:
    """items: (mic_id, "raw" or "default", wav_path). It records once; make a new one for the next recording.
    A file that is already at wav_path is replaced as soon as its microphone has opened.
    errors: a plain sentence for each file that failed, with what was recorded until then kept. A muted microphone is named here too,
    and records on: its sentence goes away when sound comes.
    A microphone that never opened leaves no file, and an older file at its path stays, so look at `started` and `errors`.
    codes: what the system answered, for a report to us, never for the person. facts: the same for what went well (Windows only).
    started: time.monotonic() of each file's first sample; None while (or if) no sound came."""

    def __init__(self, items):
        self.items = [(mic_id, mode, str(path)) for mic_id, mode, path in items]
        n = len(self.items)
        self._errors, self._codes, self.started = {}, {}, [None] * n
        self.facts = [dict(mix="", packets=0, breaks=0, silent=0, no_time=0, filled=0, nudged=0, reopened=0, awake=False) for _ in range(n)]
        self._wavs, self._mono, self._tops, self._shown = [None] * n, [_Mono() for _ in range(n)], [None] * n, [FLOOR] * n
        self._lines = [_Line() for _ in range(n)]
        self._lock, self._stop, self._go, self._opening = threading.Lock(), threading.Event(), threading.Event(), n
        self._threads, self._qt, self._began = [], None, False

    @property
    def errors(self):                                        # copies: the recording threads may add to the real ones at any moment
        with self._lock:
            return dict(self._errors)

    @property
    def codes(self):
        with self._lock:
            return dict(self._codes)

    @property
    def ready(self):
        errors = self.errors
        return self._began and all(t is not None or i in errors for i, t in enumerate(self.started))

    def start(self):
        if self._began or self._stop.is_set():
            return
        self._began = True
        if not _on_windows():
            self._qt = _QtStreams(self)
            return
        self._threads = [threading.Thread(target=self._record, args=(i,), name=f"mic {i}", daemon=True) for i in range(len(self.items))]
        for thread in self._threads:
            thread.start()

    def stop(self):
        self._stop.set()
        self._go.set()
        if self._qt:
            self._qt.stop()
        until = time.monotonic() + 5
        for i, thread in enumerate(self._threads):
            thread.join(max(0, until - time.monotonic()))
            if thread.is_alive():                            # a driver that hangs: finish the file without it
                self._fail(i, SLOW, "hangs")
        until = time.monotonic() + 2
        for i in range(len(self.items)):
            self._finish(i, max(.05, until - time.monotonic()))

    def peaks(self):
        with self._lock:
            for i, top in enumerate(self._tops):
                if top is not None:
                    self._shown[i] = max(FLOOR, 20 * float(np.log10(max(top, 1e-9) / 32768)))
                elif i in self._errors or self._stop.is_set():
                    self._shown[i] = FLOOR
                self._tops[i] = None                         # asked again before new sound came, the last answer still holds
            return list(self._shown)

    # -- used by both ways of recording
    def _fail(self, i, said, code=""):
        with self._lock:
            if self._errors.get(i, MUTED) == MUTED:          # the first one counts, but being muted is no end
                self._errors[i], self._codes[i] = said, code

    def _failure(self, i, e):
        if isinstance(e, _Failed):
            self._fail(i, e.said, e.code)
        elif isinstance(e, OSError):
            full = e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", None)) or getattr(e, "winerror", None) in (39, 112)
            self._fail(i, FULL if full else UNWRITTEN, repr(e))
        else:
            self._fail(i, OTHER, repr(e))

    def _take(self, i, sound, n, broken, at, place=None):
        """One packet: silence first for what is missing before it, so that a moment in the file is that moment in the room."""
        now, line, wav, facts = time.monotonic(), self._lines[i], self._wavs[i], self.facts[i]
        if at is not None and not now - 10 < at < now + 1:   # a time that cannot be
            at = None
        if self.started[i] is None or line.back:
            at = now - n / RATE if at is None else at        # nothing better is known: it ended just now
            broken = True
        begun = at if self.started[i] is None else self.started[i]
        end = begun + wav.samples / RATE                     # without a time a packet follows the last one: it may have waited for us
        gap, nudge = line.packet(n, broken, None if at is None else at - end, place, now - end)
        if gap > LONGEST_GAP * RATE:
            raise _Failed(SLEPT, f"gap {gap / RATE:.1f} s")
        wav.silence(gap)
        if sound is None:
            wav.silence(n + nudge)
            top = 0
        else:
            mono = self._mono[i](sound)
            wav.write(_nudged(mono, nudge))
            top = int(np.abs(mono.astype(np.int32)).max())
        facts["filled"] += gap
        facts["nudged"] += nudge
        line.back, line.lost, line.heard, line.loudest = False, None, now, max(line.loudest, top)
        with self._lock:
            self._tops[i] = max(self._tops[i] or 0, top)
            self.started[i] = begun
            if top > SILENCE and self._errors.get(i) == MUTED:
                del self._errors[i], self._codes[i]

    def _finish(self, i, wait=2.0):
        if self._wavs[i]:
            try:
                self._wavs[i].close(wait)
            except (_Failed, OSError) as e:
                self._failure(i, e)

    # -- Windows
    def _opened(self):
        """This microphone is open, or has failed. The last one gives the sign for all."""
        with self._lock:
            self._opening -= 1
            if self._opening <= 0:
                self._go.set()

    def _record(self, i):
        mic_id, mode, path = self.items[i]
        waiting, line = True, self._lines[i]
        try:
            with _enumerator() as (win, found):
                # This thread asks and this thread gives it back: Windows keeps the wish for each thread.
                self.facts[i]["awake"] = bool(win.SetThreadExecutionState(KEEP_AWAKE))
                stream = None
                try:
                    stream = _Stream(win, found, mic_id, mode == "raw", self.facts[i])
                    if self._stop.is_set():
                        return                               # stopped while it opened: no file, and no fault of the microphone
                    self._wavs[i] = _Wav(path)
                    self._opened()
                    waiting = False
                    self._go.wait(OPENING)
                    if self._stop.is_set():
                        return
                    stream.client.do("Start")
                    while stream:
                        try:
                            stream = self._read(i, stream)
                        except _Failed as e:
                            if not e.code.endswith(LOST):
                                raise
                            stream.close()
                            stream = self._again(i, win, found, e)
                finally:
                    if stream:
                        stream.close()
                    win.SetThreadExecutionState(LET_SLEEP)
        except Exception as e:                               # one microphone never stops the others
            if line.woke is not None and (line.heard or 0) < line.woke + 1 and getattr(e, "said", "") in (SILENT, GONE):
                e = _Failed(SLEPT, "after a hole: " + e.code)
            self._failure(i, e)
        finally:
            if waiting:
                self._opened()
            self._finish(i)

    def _again(self, i, win, found, e):
        """The microphone was lost. The same one, opened again, or the error e when it does not come back."""
        line = self._lines[i]
        if line.lost is None:                                # stays until sound comes, or one that only opens would be tried for ever
            line.lost = time.monotonic()
        with self._lock:
            self._tops[i] = 0
        while time.monotonic() < line.lost + BACK and not self._stop.wait(.25):
            stream = None
            try:
                stream = _Stream(win, found, self.items[i][0], self.items[i][1] == "raw", self.facts[i])
                stream.client.do("Start")
            except _Failed:
                if stream:
                    stream.close()
                continue
            line.next, line.fits, line.back = None, False, True
            self._mono[i] = _Mono()                          # it may have other channels now
            self.facts[i]["reopened"] += 1
            return stream
        raise e

    def _read(self, i, stream):
        line = self._lines[i]
        since = looked = time.monotonic()                    # since: when the microphone could last be heard
        while not self._stop.wait(.02):
            now = time.monotonic()                           # it goes on while the computer sleeps, and this loop does not
            if now - looked > HOLE:
                line.woke = since = now                      # the microphone gets its time to wake up
            looked = now
            for packet in stream.packets():
                self._take(i, *packet)
                since = line.heard
                if self._stop.is_set():
                    break
            now = time.monotonic()
            if now - since > NO_SOUND:
                raise _Failed(SILENT, "no packets")
            if self.started[i] is not None and line.loudest <= SILENCE and now - (line.asked or self.started[i]) > 1:
                line.asked = now
                if muted(self.items[i][0]):
                    self._fail(i, MUTED, "GetMute")
        stream.client.do("Stop")
        for packet in stream.packets():                      # what was still on its way
            self._take(i, *packet)
        stream.close()


class _QtStreams:
    """Mac and Linux. Qt tells nothing about missing sound, so there is no gap to fill here."""
    def __init__(self, recorder):
        from PySide6.QtCore import QTimer
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        self.r, self.open = recorder, {}
        devices = {bytes(d.id()).decode(): d for d in QMediaDevices.audioInputs()}
        for i, (mic_id, mode, path) in enumerate(recorder.items):
            try:
                if mode == "raw":
                    raise _Failed(NO_RAW, "raw needs Windows")
                if mic_id not in devices:
                    raise _Failed(GONE, "not in the list")
                form = QAudioFormat()
                form.setSampleFormat(QAudioFormat.Int16)
                form.setSampleRate(RATE)
                form.setChannelCount(min(2, max(1, devices[mic_id].preferredFormat().channelCount())))
                if not devices[mic_id].isFormatSupported(form):
                    form.setChannelCount(3 - form.channelCount())
                source = QAudioSource(devices[mic_id], form)
                source.setBufferSize(2 * RATE * form.bytesPerFrame())
                recorder._wavs[i] = _Wav(path)
                self.open[i] = [source, None, form.channelCount(), time.monotonic(), b""]
            except Exception as e:
                recorder._failure(i, e)
        for i in list(self.open):                            # all are prepared before the first one starts
            stream = self.open[i][0].start()
            if stream is None:
                self.end(i, _Failed(QT_OTHER, "start"))
                continue
            self.open[i][1] = stream
            stream.readyRead.connect(lambda i=i: self.read(i))
        self.timer = QTimer()
        self.timer.timeout.connect(self.watch)
        self.timer.start(500)

    def read(self, i):
        if i not in self.open or self.open[i][1] is None:
            return
        entry = self.open[i]
        data = entry[4] + bytes(entry[1].readAll())
        whole = len(data) // (2 * entry[2]) * 2 * entry[2]
        entry[4] = data[whole:]
        if whole:
            entry[3] = time.monotonic()
            sound = np.frombuffer(data[:whole], "<i2").reshape(-1, entry[2])
            try:
                self.r._take(i, sound, len(sound), False, None)     # Qt has no times, and a late read is no gap
            except Exception as e:
                self.end(i, e)

    def watch(self):
        for i in list(self.open):
            self.read(i)                                     # after a busy moment the sound may be here and not yet announced
            if i not in self.open:
                continue
            source, _, _, heard, _ = self.open[i]
            if source.error().value not in (0, 3):           # QAudio.Error: 3 is an underrun, which passes
                self.end(i, _Failed(GONE if self.r.started[i] is not None else QT_OTHER, str(source.error())))
            elif time.monotonic() - heard > NO_SOUND:
                self.end(i, _Failed(SILENT, "no data"))

    def end(self, i, e=None):
        source = self.open.pop(i)[0]
        source.stop()
        if e:
            self.r._failure(i, e)
        self.r._finish(i)

    def stop(self):
        self.timer.stop()
        for i in list(self.open):
            self.read(i)
            if i in self.open:
                self.end(i)
