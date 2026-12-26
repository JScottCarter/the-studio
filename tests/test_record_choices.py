"""The remembered choices of Record. SPDX-License-Identifier: GPL-3.0-or-later"""
from types import SimpleNamespace
import wave

from studio.rooms import camera_choice, record_options
from studio.rooms.sound_writer import SoundWriter


def fmt(width, height, low, high):
    return SimpleNamespace(resolution=lambda: SimpleNamespace(width=lambda: width, height=lambda: height),
                           minFrameRate=lambda: low, maxFrameRate=lambda: high)


def device(key, name):
    return SimpleNamespace(id=lambda: key, description=lambda: name)


def test_picture_size():
    small, hd, full, slow, large = fmt(640, 480, 5, 30), fmt(1280, 720, 5, 60), fmt(1920, 1080, 5, 30), fmt(1920, 1080, 5, 5), fmt(3840, 2160, 5, 30)
    assert camera_choice.best_format([small, slow, full, hd, large], 1080) is full
    assert camera_choice.best_format([small, slow, hd], 1080) is hd                 # smooth before large
    assert camera_choice.best_format([small, hd, full], 720) is hd
    assert camera_choice.best_format([small, full, large], 4320) is large
    assert camera_choice.best_format([large, full], 720) is full                    # nothing that small: the lowest there is
    assert camera_choice.best_format([]) is None
    assert camera_choice.describe(hd) == "1280 × 720, 30 pictures a second"


def test_kept_device():
    a, b = device(b"a", "Webcam"), device(b"b", "Laptop")
    kept = camera_choice.name_of(a)
    assert camera_choice.find([b, a], kept) == 1
    assert camera_choice.find([b, device(b"other socket", "Webcam")], kept) == 1
    assert camera_choice.find([device(b"x", "Webcam"), device(b"y", "Webcam")], kept) is None       # two alike: never a guess
    twin = device(b"twin", "Webcam")
    assert camera_choice.find([twin], kept, {camera_choice.name_of(twin)["id"]}) is None                # it was there beside the chosen one
    assert camera_choice.find([twin], camera_choice.name_of(twin), {camera_choice.name_of(twin)["id"]}) == 0
    assert camera_choice.find([device(b"new", "Webcam")], kept, {camera_choice.name_of(twin)["id"]}) == 0
    assert camera_choice.find([b], kept) is None and camera_choice.find([b], None) is None


def test_options():
    class Settings(dict):
        def set(self, name, value): self[name] = value

    settings = Settings({"record.tail": "long", "record.countdown": -4, "record.camera": "x"})
    options = record_options.Options(settings)
    assert options["tail"] == 3 and options["countdown"] == 3 and options["camera"] is None     # a spoiled file does no harm
    options["tail"] = 0
    options["stop_at_end"] = False
    assert settings["record.tail"] == 0 and record_options.Options(settings)["stop_at_end"] is False

    class Full(Settings):
        def set(self, name, value): raise OSError("disk full")
    options = record_options.Options(Full())
    options["tail"] = 5
    assert options["tail"] == 5


def test_sound_file_is_whole_after_every_flush(tmp_path):
    writer = SoundWriter(tmp_path / "a.wav", 48000, 1)
    writer.push(b"\1\2" * 4800)
    writer.flush()
    writer.push(b"\1\2" * 10)                   # the crash comes here
    with wave.open(str(tmp_path / "a.wav")) as got:
        assert got.getnframes() == 4800 and got.getframerate() == 48000
    writer.close()
    with wave.open(str(tmp_path / "a.wav")) as got:
        assert got.getnframes() == 4810
