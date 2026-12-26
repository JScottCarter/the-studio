"""The extra recordings of a take: the microphone without Windows' processing, and a second microphone.
SPDX-License-Identifier: GPL-3.0-or-later

They are made in the capture folder, next to the camera recorder's own file, and get the take's name once the take has passed
its check or its recovery:
    takes/<take>.voice.json         the sound check's settings that were in use, and what went wrong with a track
    takes/<take>.voice_raw.wav      the microphone's raw recording
    takes/<take>.voice_second.wav   the second microphone
None of them can stop a take: without them a video is made from the take's own sound.
"""
import os
from pathlib import Path
import re
import threading

from studio.core import atomic, log, paths

from . import mic_settings

SETTINGS, RAW, SECOND = "voice.json", "voice_raw.wav", "voice_second.wav"
_EXTRA = re.compile(r"\.voice(_raw|_second)?$", re.I)
PROBLEM = "An extra voice recording had a problem. The normal sound is being recorded."


def take_stem(file):
    """The stem of the take that a file in takes/ belongs to."""
    return _EXTRA.sub("", Path(file).stem)


def track_files(take):
    """{"raw": path, "second": path}: the tracks that are there for this take."""
    settings = mic_settings.beside(take)
    if not settings:
        return {}
    base = settings.name[:-len(SETTINGS)]
    files = {"raw": settings.with_name(base + RAW), "second": settings.with_name(base + SECOND)}
    return {kind: file for kind, file in files.items() if file.is_file()}


def apply_level(settings):
    """The microphone as loud as the sound check wanted it: when it is chosen, so that the person hears and checks it that way,
    and never at Record, because they may have changed it since. Returns what to say, or ""."""
    try:
        from . import mics
        mic, want = settings["mic_id"], settings.get("level")
        now = mics.level(mic) if isinstance(want, (int, float)) else None
        if now is None or abs(now - want) <= 3: return ""           # some microphones have only a few steps
        return ("Its level is now %d, as in your sound check." if mics.set_level(mic, int(want)) else
                "Its level should be %d. Set it in your computer's sound settings.") % want
    except Exception as exc:
        _note(exc)
        return ""


def _note(exc):
    try: log.get().warning("extra voice recording: %r", exc)
    except Exception: pass


class VoiceTracks:
    """start() and stop() belong in the window's thread. wait() may take some seconds, so it belongs in another."""

    def __init__(self, staged, settings):
        self.file, self.settings = Path(staged) / SETTINGS, dict(settings)
        self.recorder = self.stopping = None
        self.problem = ""
        self.items = []
        if settings["mode"] == "raw":
            self.items.append((settings["mic_id"], "raw", str(self.file.with_name(RAW))))
        self.second = settings.get("blend")

    def start(self):
        try:
            if self.second:
                from . import mics
                mic = self.second["mic_id"]         # a sound check takes the raw recording of a second microphone when there is one
                mode = self.second.get("mode") or ("raw" if mics.can_raw(mic) else "default")
                self.items.append((mic, mode, str(self.file.with_name(SECOND))))
            self._keep()
            if self.items:
                from . import mics
                self.recorder = mics.Recorder(self.items)
                self.recorder.start()
        except Exception as exc:                    # whatever it is, the take goes on
            self._went_wrong(exc)

    def look(self):
        """While the take runs: has a track failed?"""
        if self.recorder and self.recorder.errors:
            self.problem = PROBLEM
        return self.problem

    def stop(self):
        """Ends the tracks once. On Windows the files are completed in the background: a driver that hangs can take 5 seconds.
        Elsewhere the recorder lives in Qt's event loop and must be stopped from here."""
        if not self.recorder or self.stopping:
            return
        self.stopping = threading.Thread(target=self._stop, daemon=True)
        if paths.current_system() == paths.WINDOWS:
            self.stopping.start()
        else:
            self._stop()

    def _stop(self):
        try:
            self.recorder.stop()
            self.look()
            notes = [said for _, said in sorted(self.recorder.errors.items())]
            if notes:
                self._keep(notes)
        except Exception as exc:
            self._went_wrong(exc)

    def wait(self):
        if self.stopping and self.stopping.ident:
            self.stopping.join(12)

    def _keep(self, notes=()):
        atomic.write_json(self.file, dict(self.settings, tracks=[Path(file).name for *_, file in self.items], notes=list(notes)), keep_bak=False)

    def _went_wrong(self, exc):
        self.problem = PROBLEM
        _note(exc)


def follow(staged, target, patient=True):
    """Give the extra files the name of their finished take. Again after an interruption: what has moved stays. Each goes for
    itself: one that another program holds costs only itself. The settings go last, because the tracks count only beside them.
    patient: try each again for a moment. Returns "" or what is wrong."""
    staged, target, left = Path(staged), Path(target), False
    for name in (RAW, SECOND, SETTINGS):
        source, dest = staged / name, target.with_name(target.stem + "." + name)
        try:
            if source.is_symlink() or not source.is_file() or dest.exists():
                continue
            if name == SETTINGS:
                atomic.copy_file(source, dest)      # the capture folder keeps its own, as it keeps the script
            else:
                (atomic._replace if patient else os.replace)(source, dest)      # a virus scanner can hold a new file for a moment
        except OSError as exc:
            _note(exc)
            left = True
    return ("An extra voice recording is still in the folder %s. The take is used without it. The Studio tries to move it again "
            "the next time you open this video." % staged.name) if left else ""
