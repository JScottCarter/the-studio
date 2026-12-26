"""Keys that work while another program is in front, and hiding a window from screen capture. Windows only.
SPDX-License-Identifier: GPL-3.0-or-later

Windows gives a key to the first program that asks (RegisterHotKey). While Record is open these keys are ours, and a key
that another program holds is named. In the Studio's own windows every key works either way.
"""
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication

WM_HOTKEY = 0x0312
_NAMED = {"up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdown": 0x22,
          "space": 0x20}
_MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4}


def windows_key(text):
    """"Ctrl+Alt+M" -> (modifiers, virtual key), as RegisterHotKey takes them."""
    *modifiers, key = text.lower().split("+")
    if key in _NAMED:
        code = _NAMED[key]
    elif key[0] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        code = 0x6F + int(key[1:])
    elif len(key) == 1 and key.isascii() and key.isalnum():
        code = ord(key.upper())
    else:
        raise ValueError(text)
    return sum(_MODIFIERS[m] for m in modifiers), code


class WindowsKeys(QAbstractNativeEventFilter):
    """The one place that talks to Windows about keys. A test hands in a stand-in."""
    def __init__(self, pressed):
        super().__init__()
        import ctypes
        from ctypes import wintypes
        self._user = ctypes.WinDLL("user32", use_last_error=True)
        self._user.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        self._user.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        self._message = wintypes.MSG
        self._pressed = pressed
        QCoreApplication.instance().installNativeEventFilter(self)

    def take(self, number, modifiers, key):
        # No window: the strip's own window is made anew when it changes between solid and see-through.
        return bool(self._user.RegisterHotKey(None, number, modifiers | 0x4000, key))      # 0x4000: no repeats

    def give_back(self, number):
        self._user.UnregisterHotKey(None, number)

    def close(self):
        QCoreApplication.instance().removeNativeEventFilter(self)

    def nativeEventFilter(self, kind, message):
        if bytes(kind) == b"windows_generic_MSG":
            msg = self._message.from_address(int(message))
            if msg.message == WM_HOTKEY and not msg.hWnd:
                return bool(self._pressed(msg.wParam)), 0
        return False, 0


class GlobalKeys:
    """Actions with their keys, in our windows and, while `on`, in every other program."""
    def __init__(self, windows, system=None):
        self.windows = windows
        self.system = system or (WindowsKeys if sys.platform == "win32" else None)
        self.actions = {}                    # name -> (label, [keys], function, when)
        self.numbers = {}                    # number -> (name, function)
        self.busy = set()                    # keys that another program holds
        self.native = None
        self.next_number = 0x5300
        self.changed = lambda: None

    @property
    def available(self):
        return self.system is not None

    @property
    def on(self):
        return self.native is not None

    def add(self, name, label, keys, function, when=None):
        """`when()` tells whether the keys do something now. Other programs have them the rest of the time."""
        keys = [key.strip() for key in keys.split(",")]
        for key in keys:
            windows_key(key)                 # a wrong name is a mistake in the Studio: say it at once
        if name in self.actions:
            raise ValueError(name)
        self.actions[name] = (label, keys, function, when)
        for window in self.windows:
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), window)
                shortcut.setAutoRepeat(False)
                shortcut.activated.connect(function)
        self.sync()

    def sync(self):
        """Take and give back keys as they are of use now."""
        if self.on:
            held = {name for name, _ in self.numbers.values()}
            for name, (_, keys, function, when) in self.actions.items():
                wanted = when is None or when()
                if wanted and name not in held:
                    for key in keys:
                        number, self.next_number = self.next_number, self.next_number + 1
                        if self.native.take(number, *windows_key(key)):
                            self.numbers[number] = (name, function)
                            self.busy.discard(key)
                        else:
                            self.busy.add(key)
                elif not wanted:
                    for number in [n for n, (owner, _) in self.numbers.items() if owner == name]:
                        self.native.give_back(number)
                        del self.numbers[number]
                    self.busy.difference_update(keys)
        self.changed()

    def start(self):
        if self.on or not self.available:
            return
        self.native = self.system(self.pressed)
        self.sync()

    def stop(self):
        if not self.on:
            return
        native, self.native = self.native, None
        for number in self.numbers:
            native.give_back(number)
        native.close()
        self.numbers, self.busy = {}, set()
        self.changed()

    def pressed(self, number):
        if number not in self.numbers:
            return False
        blocked = QApplication.activeModalWidget()
        if blocked is None or blocked in self.windows:          # a question in front is answered first
            self.numbers[number][1]()
        return True

    def rows(self):
        """[(label, keys, note)] for the list in the strip's options."""
        out = []
        for label, keys, *_ in self.actions.values():
            taken = [key for key in keys if key in self.busy]
            note = "" if not taken else (f"{' and '.join(taken)}: used by another program. "
                                         "In the Studio's windows it still works.")
            out.append((label, " or ".join(keys), note))
        return out


def hide_from_capture(window, hidden):
    """True when Windows agreed. It keeps the strip out of recordings and shared screens, not out of a photo of the screen."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.SetWindowDisplayAffinity.argtypes = (wintypes.HWND, wintypes.DWORD)
    return bool(user.SetWindowDisplayAffinity(int(window.winId()), 0x11 if hidden else 0))
