"""Tries the Studio's microphone code on a Windows test PC. SPDX-License-Identifier: GPL-3.0-or-later

It lists the microphones, then records each one raw and default together, then all of them at once, then each one while Qt records
the same microphone too (as a take does). Speak during all of it. Run it with the Python that came with the Studio:

    files\\python\\python.exe -I mics_try.py --app files\\app --out results

    --app <folder>      the folder that holds studio\\
    --out <folder>      the WAV files and report.json go here. It must be new or empty
    --seconds 3         how long each recording is. One run with 3600 shows whether the lengths stay right

A line that begins with "!!" is a finding: digital silence, a length that does not fit the clock, or an error. The report also has the
Windows build, the format Windows mixes in, and how often Windows said "break", "silent" or "no time".
It records what the room sounds like, into that folder only. It plays nothing, sends nothing and changes no setting (no volume).
The exit code is 0 when every recording went well.
"""
import argparse
import json
import os
import sys
import time
import wave


LENGTH = .15                    # seconds a file may be away from the clock: what was on its way at the end is still written


def heard(path):
    """(seconds, loudest sample in dBFS, seconds of the longest run of zeros) of a finished file."""
    import numpy as np
    top = longest = run = 0
    with wave.open(path) as w:
        rate, frames = w.getframerate(), w.getnframes()
        while data := w.readframes(rate * 60):              # an hour at once would need a lot of memory
            sound = np.frombuffer(data, "<i2").astype(np.int32)
            top = max(top, int(np.abs(sound).max()))
            at = np.concatenate([[-1 - run], np.flatnonzero(sound), [len(sound)]])
            longest, run = max(longest, int(np.diff(at).max()) - 1), int(at[-1] - at[-2]) - 1
    return frames / rate, float(20 * np.log10(max(1e-6, top / 32768))), longest / rate


def build():
    """The Windows build with its update number, as in 26100.4351."""
    if sys.platform != "win32":
        return sys.platform
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
        def value(name):
            try:
                return winreg.QueryValueEx(key, name)[0]
            except OSError:
                return "?"
        return f"{value('DisplayVersion')}, build {value('CurrentBuildNumber')}.{value('UBR')}"


class Qt:
    """Qt records the microphone too, the way the Studio's camera window does. It only counts what arrives."""
    def __init__(self, mic):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        device = next(d for d in QMediaDevices.audioInputs() if bytes(d.id()).decode() == mic.id)
        form = QAudioFormat()
        form.setSampleFormat(QAudioFormat.Int16)
        form.setSampleRate(48000)
        form.setChannelCount(1)
        if not device.isFormatSupported(form):
            form = device.preferredFormat()
        self.pump, self.bytes, self.top, self.first, self.second = QCoreApplication.processEvents, 0, 0, None, form.bytesForDuration(1_000_000)
        self.source, self.whole = QAudioSource(device, form), form.sampleFormat() == QAudioFormat.Int16
        self.stream = self.source.start()

    def look(self):
        import numpy as np
        self.pump()
        data = bytes(self.stream.readAll()) if self.stream else b""
        if data:
            self.first = self.first or time.monotonic()
            self.bytes += len(data)
            if self.whole:
                self.top = max(self.top, int(np.abs(np.frombuffer(data[:len(data) // 2 * 2], "<i2").astype(np.int32)).max(initial=0)))

    def end(self):
        self.look()
        passed = time.monotonic() - (self.first or time.monotonic())
        self.source.stop()
        error = str(self.source.error())
        return dict(seconds=self.bytes / self.second, passed=passed, loudest=self.top if self.whole else None, error=error,
                    bad=not self.bytes or abs(self.bytes / self.second - passed) > .5 or self.whole and self.top <= 2)


def record(mics, title, items, seconds, beside=None, expected=False):
    """beside: a microphone that Qt records at the same time. expected: an error is right here."""
    print(f"\n{title}")
    qt = beside and Qt(beside)
    r = mics.Recorder([(m.id, mode, path) for m, mode, path in items])
    began = time.monotonic()
    r.start()
    returned = time.monotonic() - began
    while not r.ready and time.monotonic() - began < 15:
        time.sleep(.02)
        if qt:
            qt.look()
    opened, peaks = time.monotonic() - began, []
    while time.monotonic() - began < opened + seconds:
        until = time.monotonic() + max(.5, seconds / 100)
        while time.monotonic() < until:
            time.sleep(.02)
            if qt:
                qt.look()
        peaks.append([round(p, 1) for p in r.peaks()])
    other = qt and qt.end()
    closing = time.monotonic()
    asked = closing
    r.stop()
    closing = time.monotonic() - closing
    first = min((t for t in r.started if t is not None), default=None)
    print(f"  start() took {returned:.3f} s, everything open after {opened:.3f} s, stop() took {closing:.3f} s")
    rows = []
    for i, (m, mode, path) in enumerate(items):
        row = dict(problems=[], facts=r.facts[i], mic=m.name, id=m.id, mode=mode, file=os.path.basename(path), error=r.errors.get(i), code=r.codes.get(i), peaks=[p[i] for p in peaks],
                   after_first_ms=None if r.started[i] is None else round((r.started[i] - first) * 1000, 1))
        if os.path.exists(path):
            row["seconds"], row["peak"], row["zeros"] = heard(path)
            if r.started[i] is not None:
                row["too_long"] = round(row["seconds"] - (asked - r.started[i]), 3)
                if abs(row["too_long"]) > LENGTH and not r.errors.get(i):
                    row["problems"].append(f"the file is {row['too_long']:+.3f} s away from the clock")
            if row["peak"] < -80:                            # 2 of 32768 is -84 dBFS
                row["problems"].append("digital silence: nothing but zeros came")
        if row["error"]:
            row["problems"].append(f"{row['error']}  ({row['code']})")
        rows.append(row)
        print(f"  {m.name}  [{mode}]  {row.get('seconds', 0):.3f} s  peak {row.get('peak', -120):.1f} dBFS  "
              f"began {row['after_first_ms']} ms after the first  live {row['peaks']}")
        print(f"      off the clock {row.get('too_long')} s  longest run of zeros {row.get('zeros', 0):.3f} s  {row['facts']}")
        for problem in row["problems"]:
            print("      " + ("as it should be: " if expected else "!! ") + problem)
    if other:
        print(f"  {'!! ' if other['bad'] else ''}Qt beside it: {other}")
    return dict(title=title, start=returned, open=opened, stop=closing, files=rows, qt=other, expected=expected)


def main(argv):
    p = argparse.ArgumentParser(description="Tries the Studio's microphone code. Records only into --out.")
    p.add_argument("--app", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--seconds", type=float, default=3)
    a = p.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")                # a microphone's name may hold letters this window cannot show
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    if os.listdir(out):
        p.error("--out must be a new or empty folder")
    sys.path.insert(0, os.path.abspath(a.app))
    from studio.rooms import mics
    began = time.monotonic()
    found = mics.list_mics()
    report = dict(python=sys.version, windows=build(), listing=time.monotonic() - began, mics=[], runs=[])
    print(f"Windows {report['windows']}, Python {sys.version.split()[0]}, time.monotonic: {time.get_clock_info('monotonic').implementation}")
    print(f"{len(found)} microphones, listed in {report['listing']:.3f} s")
    for m in found:
        row = m._asdict() | dict(can_raw=mics.can_raw(m.id), level=mics.level(m.id), muted=mics.muted(m.id))
        report["mics"].append(row)
        print(f"  {m.name}  default={m.default} headset={m.headset} raw={row['can_raw']} level={row['level']} muted={row['muted']}\n      {m.id}")

    def path(name):
        return os.path.join(out, name)
    if sys.platform == "win32":                             # elsewhere recording needs Qt's event loop
        both = []
        for n, m in enumerate(found, 1):
            # Raw is tried even where Windows says no, to see that this gives a sentence and does not stop the other one.
            report["runs"].append(record(mics, f"{n}. {m.name}: raw and default together",
                                         [(m, mode, path(f"mic{n}_{mode}.wav")) for mode in ("raw", "default")], a.seconds))
            both += [(m, mode, path(f"all_mic{n}_{mode}.wav")) for mode in (("raw", "default") if mics.can_raw(m.id) else ("default",))]
        if len(found) > 1:
            report["runs"].append(record(mics, "All of them at once", both, a.seconds))
        ghost = mics.Mic("{0.0.1.00000000}.{00000000-0000-0000-0000-000000000000}", "A microphone that is not there", False, False)
        report["runs"].append(record(mics, "One that is not there (an error is right here)", [(ghost, "default", path("none.wav"))], 0, expected=True))
    try:                                                    # the same ids as Qt, and COM in a thread that belongs to Qt
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtMultimedia import QMediaDevices
        app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
        qt = {bytes(d.id()).decode(): d.description() for d in QMediaDevices.audioInputs()}
        report["same_as_qt"] = qt == {m.id: m.name for m in mics.list_mics()}
        report["same_default_as_qt"] = [m.id for m in found if m.default] == [bytes(QMediaDevices.defaultAudioInput().id()).decode()] or not found
        print(f"\nThe same ids and names as Qt: {report['same_as_qt']}. The same default: {report['same_default_as_qt']}")
        if not report["same_as_qt"]:
            report["qt"] = qt
            print("  Qt has:", qt)
        if sys.platform == "win32":
            for n, m in enumerate(found, 1):
                modes = ("raw", "default") if mics.can_raw(m.id) else ("default",)
                report["runs"].append(record(mics, f"{n}. {m.name}: while Qt records it too",
                                             [(m, mode, path(f"qt_mic{n}_{mode}.wav")) for mode in modes], a.seconds, beside=m))
        del app
    except Exception as e:
        report["qt_failed"] = repr(e)
        print("\n!! Qt could not be asked:", repr(e))
    with open(path("report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
    raw = {m["id"]: m["can_raw"] for m in report["mics"]}
    bad = [row for run in report["runs"] if not run["expected"] for row in run["files"] if row["problems"]
           and not (row["mode"] == "raw" and not raw[row["id"]])]
    bad += [run["qt"] for run in report["runs"] if run["qt"] and run["qt"]["bad"]] + [1] * ("qt_failed" in report)
    print(f"\n{'Everything went well' if found and not bad else 'Something went wrong'}. The files are in {out}")
    return 0 if found and not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
