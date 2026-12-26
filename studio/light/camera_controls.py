"""A webcam's own settings on Windows: exposure, focus, white balance. SPDX-License-Identifier: GPL-3.0-or-later

    controls = open_controls(camera.id(), camera.description())     # a Controls, or None
    controls.read()                          # {"exposure": Control(...), ...}: only what this camera has
    controls.set("exposure", -6, auto=False) # True only when the camera then says it has exactly that
    controls.close()

Qt has the camera open and offers none of this. DirectShow does, and does not ask that the picture be stopped
(learn.microsoft.com/windows/win32/directshow/configure-the-video-quality). It is called by hand through ctypes, so
there is nothing to download. Open, use and close a Controls in one thread: that is COM's rule, not ours.

Interface numbers and the order of the calls were checked against Wine's public headers (github.com/wine-mirror/wine,
include/: axextend.idl, axcore.idl, devenum.idl, objidl.idl, oaidl.idl, uuids.h), the property numbers against
Microsoft's CameraControlProperty, VideoProcAmpProperty and KSPROPERTY_VIDEOPROCAMP_POWERLINE_FREQUENCY pages.
"""
import ctypes
from ctypes import POINTER, byref, c_int32, c_uint16, c_uint32, c_void_p, c_wchar_p
import os
import threading
import time
from typing import NamedTuple
import uuid

# Windows' LONG and HRESULT are 32 bits everywhere; ctypes.c_long is not, off Windows.
_FUNCTION = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

S_OK = 0
RPC_E_CHANGED_MODE = -2147417850                     # 0x80010106: this thread already uses COM in the other way
APARTMENT, INPROC, VT_BSTR = 2, 1, 8
AUTO, MANUAL = 1, 2                                  # CameraControl_Flags_* and VideoProcAmp_Flags_* are the same

# Places in each interface's table of calls. 0 to 2 are always IUnknown: QueryInterface, AddRef, Release.
QUERY, RELEASE = 0, 2
CREATE_ENUMERATOR = 3                                # ICreateDevEnum
NEXT = 3                                             # IEnumMoniker
BIND_TO_OBJECT, BIND_TO_STORAGE = 8, 9               # IMoniker, after IPersist (1) and IPersistStream (4)
READ_PROPERTY = 3                                    # IPropertyBag
GET_RANGE, SET, GET = 3, 4, 5                        # IAMCameraControl and IAMVideoProcAmp

PROPERTIES = {"exposure": ("camera", 4), "focus": ("camera", 6),
              "white_balance": ("picture", 7), "gain": ("picture", 9), "power_line": ("picture", 13)}
POWER_LINE = {0: "off", 1: "50 Hz", 2: "60 Hz", 3: "automatic"}


class GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    def __init__(self, text):
        super().__init__((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class VARIANT(ctypes.Structure):
    """Only as much as reading a text needs. The two pointers give it its full size, 24 bytes on 64-bit Windows."""
    _fields_ = [("vt", c_uint16), ("reserved", c_uint16 * 3), ("value", c_void_p), ("more", c_void_p)]


CLSID_SystemDeviceEnum = GUID("62be5d10-60eb-11d0-bd3b-00a0c911ce86")
CLSID_VideoInputDeviceCategory = GUID("860bb310-5d01-11d0-bd3b-00a0c911ce86")
IID_ICreateDevEnum = GUID("29840822-5b84-11d0-bd3b-00a0c911ce86")
IID_IPropertyBag = GUID("55272a00-42cb-11ce-8135-00aa004bb851")
IID_IBaseFilter = GUID("56a86895-0ad4-11ce-b03a-0020af0ba770")
IID_IAMCameraControl = GUID("c6e13370-30ac-11d0-a18c-00a0c9118956")
IID_IAMVideoProcAmp = GUID("c6e13360-30ac-11d0-a18c-00a0c9118956")


class Control(NamedTuple):
    low: int
    high: int
    step: int
    default: int
    can_auto: bool
    can_manual: bool
    value: int
    auto: bool


class _Windows:
    """The five calls that are not on an object. The tests put their own in its place."""

    def __init__(self):
        ole, text = ctypes.WinDLL("ole32"), ctypes.WinDLL("oleaut32")
        self.initialize = self._declare(ole.CoInitializeEx, c_int32, c_void_p, c_uint32)
        self.uninitialize = self._declare(ole.CoUninitialize, None)
        self.create = self._declare(ole.CoCreateInstance, c_int32, c_void_p, c_void_p, c_uint32, c_void_p, c_void_p)
        self.clear = self._declare(text.VariantClear, c_int32, c_void_p)

    @staticmethod
    def _declare(function, result, *takes):
        function.restype, function.argtypes = result, takes
        return function


class _Object:
    """One COM pointer that we own, released exactly once."""

    def __init__(self, pointer):
        self.pointer = pointer

    def call(self, place, takes, *values):
        table = ctypes.cast(self.pointer, POINTER(POINTER(c_void_p)))[0]
        return _FUNCTION(c_int32, c_void_p, *takes)(table[place])(self.pointer, *values)

    def ask(self, place, takes, *values):
        """A call whose last argument receives an object: that object, or None."""
        out = c_void_p()
        failed = self.call(place, (*takes, c_void_p), *values, byref(out)) < 0
        return _Object(out.value) if out.value and not failed else None

    def close(self):
        if self.pointer:
            pointer, table = self.pointer, ctypes.cast(self.pointer, POINTER(POINTER(c_void_p)))[0]
            self.pointer = None
            _FUNCTION(c_uint32, c_void_p)(table[RELEASE])(pointer)

    def __enter__(self): return self
    def __exit__(self, *_): self.close()


def device_key(device_id):
    """What Qt's camera id and DirectShow's path share. Both end in "#{the kind of interface}", which differs."""
    if device_id is None: return ""
    text = device_id if isinstance(device_id, str) else bytes(device_id).decode("utf-8", "replace")
    return text.rsplit("#{", 1)[0].strip().lower()


def _text(bag, name, api):
    value = VARIANT()
    try:
        if bag.call(READ_PROPERTY, (c_wchar_p, c_void_p, c_void_p), name, byref(value), None) < 0: return ""
        return ctypes.wstring_at(value.value) if value.vt == VT_BSTR and value.value else ""
    finally:
        api.clear(byref(value))


def _cameras(api):
    """[(key, name, moniker)]. The caller closes the monikers."""
    found, made = [], c_void_p()
    if api.create(byref(CLSID_SystemDeviceEnum), None, INPROC, byref(IID_ICreateDevEnum), byref(made)) < 0 or not made.value:
        return found
    with _Object(made.value) as devices:
        out = c_void_p()
        # S_FALSE with no object: the computer has no camera
        if devices.call(CREATE_ENUMERATOR, (c_void_p, c_void_p, c_uint32),
                        byref(CLSID_VideoInputDeviceCategory), byref(out), 0) != S_OK or not out.value:
            return found
        with _Object(out.value) as each:
            try:
                while True:
                    out, count = c_void_p(), c_uint32()
                    if each.call(NEXT, (c_uint32, c_void_p, c_void_p), 1, byref(out), byref(count)) != S_OK or not out.value:
                        return found
                    moniker = _Object(out.value)
                    found.append(["", "", moniker])
                    bag = moniker.ask(BIND_TO_STORAGE, (c_void_p, c_void_p, c_void_p), None, None, byref(IID_IPropertyBag))
                    if bag:
                        with bag: found[-1][:2] = device_key(_text(bag, "DevicePath", api)), _text(bag, "FriendlyName", api)
            except Exception:
                for *_, moniker in found: moniker.close()
                raise


def _pick(cameras, key, name):
    """The camera with this path; else the only one with this name; else none, rather than somebody else's."""
    same = [c for c in cameras if key and c[0] == key] or [c for c in cameras if name and c[1] == name]
    return same[0] if len(same) == 1 else None


def open_controls(device_id, name, api=None):
    """The settings of the camera Qt calls by this id, or None: not Windows, not found, or it has none."""
    if api is None:
        if os.name != "nt": return None
        try: api = _Windows()
        except (OSError, AttributeError): return None
    started = api.initialize(None, APARTMENT)
    if started < 0 and started != RPC_E_CHANGED_MODE: return None
    ours, cameras, parts = started >= 0, [], {}              # only a successful start is ours to end
    try:
        cameras = _cameras(api)
        camera = _pick(cameras, device_key(device_id), name)
        source = camera and camera[2].ask(BIND_TO_OBJECT, (c_void_p, c_void_p, c_void_p), None, None, byref(IID_IBaseFilter))
        if source:
            with source:
                for part, iid in (("camera", IID_IAMCameraControl), ("picture", IID_IAMVideoProcAmp)):
                    got = source.ask(QUERY, (c_void_p,), byref(iid))
                    if got: parts[part] = got
        if parts:
            controls = Controls(camera[0] or device_key(device_id), name or camera[1], parts, api.uninitialize if ours else None)
            parts, ours = {}, False                         # they are the Controls' to end now
            return controls
        return None
    except OSError:
        return None
    finally:
        for part in parts.values(): part.close()
        for *_, moniker in cameras: moniker.close()
        if ours: api.uninitialize()


class Controls:
    def __init__(self, device, name, parts, finish=None):
        self.device, self.name = device, name
        self._parts, self._finish = parts, finish
        self._thread = threading.get_ident()

    def _part(self, name):
        part, number = PROPERTIES[name]
        if threading.get_ident() != self._thread: raise RuntimeError("Use a camera's settings in the thread that opened them.")
        return self._parts.get(part), number

    def _now(self, part, number):
        """(value, automatic), or None"""
        value, flags = c_int32(), c_int32()
        try:
            if part.call(GET, (c_int32, c_void_p, c_void_p), number, byref(value), byref(flags)) < 0: return None
        except OSError:                                     # a driver that fell over, as ctypes reports it
            return None
        return value.value, bool(flags.value & AUTO)

    def _one(self, name):
        part, number = self._part(name)
        now = part and self._now(part, number)
        if not now: return None
        low, high, step, default, can = (c_int32() for _ in range(5))
        try:
            failed = part.call(GET_RANGE, (c_int32,) + (c_void_p,) * 5, number, byref(low), byref(high), byref(step),
                               byref(default), byref(can)) < 0
        except OSError:
            return None
        if failed:
            # DirectShow's own list ends before the power line, so a camera may have it and no range for it.
            if name != "power_line" or now[0] not in POWER_LINE: return None
            return Control(0, 2, 1, now[0], False, True, *now)
        return Control(low.value, high.value, step.value, default.value, bool(can.value & AUTO), bool(can.value & MANUAL), *now)

    def read(self):
        """What the camera says now. Empty when it has gone."""
        return {name: got for name in PROPERTIES if (got := self._one(name))}

    def set(self, name, value, auto):
        """True only when the camera, asked again, has what was asked for. In automatic the value is the camera's own."""
        part, number = self._part(name)
        if not part: return False
        try:
            if part.call(SET, (c_int32,) * 3, number, int(value), AUTO if auto else MANUAL) < 0: return False
        except OSError:
            return False
        for wait in (0, .02, .05):                          # some cameras answer a moment late
            time.sleep(wait)
            now = self._now(part, number)
            if now and now[1] == bool(auto) and (auto or now[0] == int(value)): return True
        return False

    def close(self):
        parts, self._parts = self._parts, {}
        for part in parts.values():
            try: part.close()
            except OSError: pass
        finish, self._finish = self._finish, None
        if finish: finish()
