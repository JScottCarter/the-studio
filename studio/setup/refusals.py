"""Why a downloaded part did not start: Windows refused it, a Windows file is missing, or something else.
SPDX-License-Identifier: GPL-3.0-or-later

    refusals.kind(text, code)            # BLOCKED, MISSING_FILE or ""
    refusals.sentence("PyTorch", kind)   # for the person

text is what the program or library said; code is a Windows error number or an exit code. A block names Smart App
Control's error, 4551 (0xC0E90002 as a status). On Dec 23, 2026 Windows blocked a genuine Blender file once and
loaded it on the next tries, so a block is worth another try. The sentences never tell anyone to turn protection off.
"""
import sys

BLOCKED, MISSING_FILE = "blocked", "missing file"
_POLICY_ERROR, _POLICY_STATUS = 4551, 0xC0E90002      # refused by an application control policy
_NO_MODULE, _NO_DLL_STATUS = 126, 0xC0000135          # a library, or one it needs, is not there


class Refused(OSError):
    """A program was started and Windows stopped it by policy."""


def _windows_words(number):
    """What this Windows says for an error number, in its own language, or ""."""
    if sys.platform != "win32": return ""
    import ctypes
    words = ctypes.FormatError(number).strip().rstrip(".").lower()
    return "" if words.startswith("<") else words          # "<no description>"


def _is(text, code, number, status, phrase):
    if code is not None and (code == number or code & 0xFFFFFFFF == status): return True
    text, local = text.lower(), _windows_words(number)
    return phrase in text or "winerror %d]" % number in text or bool(local and local in text)


def kind(text="", code=None):
    if _is(text, code, _POLICY_ERROR, _POLICY_STATUS, "application control policy"): return BLOCKED
    if _is(text, code, _NO_MODULE, _NO_DLL_STATUS, "the specified module could not be found"): return MISSING_FILE
    return ""


def sentence(part, why):
    if why == BLOCKED:
        return ("Windows blocked %s, one of the Studio's parts. Its protection (Smart App Control) checks every file, and "
                "sometimes accepts one on a later try, so press Check again. Leave the protection on. If this keeps "
                "happening, the Studio cannot make a video here yet. Your recordings are safe." % part)
    if why == MISSING_FILE:
        return ("%s did not start because a Windows file it needs is missing, most likely from Microsoft's Visual C++ "
                "Redistributable. Install that from microsoft.com, then press Check again. Your recordings are safe." % part)
    return ("%s was fetched but did not start on this computer. Press Check again to try once more. The details are in the "
            "app log. Your recordings are safe." % part)


def media_sentence(why):
    """For ffmpeg, which only recording, picture styles and captions inside the video need."""
    rest = ("Recording, picture styles and captions inside the video need it. The rest of the Studio works, and you can bring in a "
            "video you recorded elsewhere.")
    if why == BLOCKED:
        return ("Windows blocked FFmpeg. Its protection (Smart App Control) sometimes accepts a file on a later try, so close the "
                "Studio and open it again. Leave the protection on. " + rest)
    return ("FFmpeg did not start on this computer. Close the Studio and open it again. If you chose your own FFmpeg in Settings, "
            "check it there. " + rest)
