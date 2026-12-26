"""A sound-only take, written as it comes. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
import struct


class SoundWriter:
    """A 16-bit WAV file whose header is brought up to date at every flush, so a crash leaves a file that plays."""

    def __init__(self, path, rate, channels):
        self.file, self.size = open(path, "xb", buffering=0), 0
        self.rate, self.channels = rate, channels
        self._write(self._header())

    def _header(self):
        block = 2 * self.channels
        size = min(self.size, 0xFFFFFFFF - 44)
        return (b"RIFF" + struct.pack("<I", 36 + size) + b"WAVEfmt " +
                struct.pack("<IHHIIHH", 16, 1, self.channels, self.rate, self.rate * block, block, 16) +
                b"data" + struct.pack("<I", size))

    def _write(self, data):
        view = memoryview(data)
        while view:
            view = view[self.file.write(view):]

    def push(self, data, starting=False):
        self._write(data)
        self.size += len(data)

    def flush(self):
        self.file.seek(0)
        self._write(self._header())
        self.file.seek(0, os.SEEK_END)
        os.fsync(self.file.fileno())

    def close(self):
        if self.file.closed:
            return
        try:
            self.flush()
        finally:
            self.file.close()
