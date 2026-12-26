"""Synthetic recorder comparison, no physical input or output. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import sys


def main():
    root = Path(__file__).resolve().parents[2]
    work = Path(tempfile.mkdtemp(prefix="clocks-", dir=root / "out"))
    print(work, flush=True)
    os.chdir(work)
    for key in ("USERPROFILE", "HOME", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "STUDIO_HOME"):
        os.environ[key] = str(work)
    os.environ.update(QT_QPA_PLATFORM="offscreen", QT_OPENGL="software",
                      QT_FFMPEG_DECODING_HW_DEVICE_TYPES=",", QT_FFMPEG_ENCODING_HW_DEVICE_TYPES=",")
    from PySide6.QtCore import QUrl, QTimer, QEventLoop, Qt
    from PySide6.QtGui import QImage, QGuiApplication
    from PySide6.QtMultimedia import (QAudioBuffer, QAudioBufferInput, QAudioFormat, QVideoFrame,
                                      QVideoFrameInput, QMediaCaptureSession, QMediaRecorder, QMediaFormat)
    app = QGuiApplication([])
    sys.path.insert(0, str(root))
    from studio.rooms.take_files import validate

    def trial(container, codec, size):
        path = work / f"{codec.name}-{size}.{container}"
        session = QMediaCaptureSession()
        video, audio = QVideoFrameInput(), QAudioBufferInput()
        session.setVideoFrameInput(video)
        session.setAudioBufferInput(audio)
        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        rec = QMediaRecorder()
        session.setRecorder(rec)
        media = QMediaFormat(QMediaFormat.Matroska if container == "mkv" else QMediaFormat.MPEG4)
        media.setAudioCodec(codec)
        media.setVideoCodec(QMediaFormat.VideoCodec.H264)
        rec.setMediaFormat(media)
        rec.setQuality(QMediaRecorder.HighQuality)
        rec.setOutputLocation(QUrl.fromLocalFile(str(path)))
        loop = QEventLoop()
        rec.errorOccurred.connect(lambda _, msg: (print("Recorder error", msg), loop.quit()))
        rec.recorderStateChanged.connect(lambda s: loop.quit() if s == QMediaRecorder.StoppedState else None)
        frames, samples = [], []
        timer = QTimer(interval=40)
        timer.setTimerType(Qt.PreciseTimer)

        def feed():
            i = len(frames)
            if i == 100:
                timer.stop()
                rec.stop()
                return
            image = QImage(640, 360, QImage.Format_RGBA8888)
            image.fill(Qt.red if i % 25 == 0 else Qt.blue)
            frame = QVideoFrame(image)
            frame.setStartTime(i*40000)
            frame.setEndTime((i+1)*40000)
            if video.sendVideoFrame(frame):
                frames.append([i*40000, (i+1)*40000])
            while len(samples)*size < len(frames)*1920:
                n = len(samples)*size
                raw = b"".join(struct.pack("<h", int(5000*math.sin(j*math.pi/24)) if j%48000 < 1920 else 0)
                               for j in range(n, n+size))
                buf = QAudioBuffer(raw, fmt, n*1000000//48000)
                stamp = [buf.startTime(), buf.duration(), buf.frameCount()]
                if not audio.sendAudioBuffer(buf):
                    break
                samples.append(stamp)
            if i == 80 and path.exists():
                # Snapshot an open file without killing a process or changing the source.
                path.with_name("partial-" + path.name).write_bytes(path.read_bytes())

        timer.timeout.connect(feed)
        timeout = QTimer(singleShot=True, interval=9000)
        timeout.timeout.connect(loop.quit)
        timeout.start()
        rec.record()
        timer.start()
        loop.exec()
        timer.stop()
        timeout.stop()
        path.with_suffix("." + container + ".json").write_text(json.dumps(dict(video=frames, audio=samples)))
        print(path.name, "video", len(frames), frames[:2], "audio", len(samples), samples[:2], samples[-1:], flush=True)
        for file in (path.with_name("partial-" + path.name), path):
            if not file.exists():
                print(file.name, "absent")
                continue
            result = subprocess.run(["ffprobe", "-v", "error", "-show_packets", "-show_streams",
                                     "-show_entries", "packet=stream_index,pts_time:stream=index,codec_name",
                                     "-of", "json", str(file)], capture_output=True)
            data = json.loads(result.stdout or b"{}")
            print(file.name, file.stat().st_size, "bytes", end=" ")
            for stream in data.get("streams", []):
                stamps = [float(p["pts_time"]) for p in data.get("packets", []) if p["stream_index"] == stream["index"]]
                print(stream["codec_name"], len(stamps), stamps[:3], stamps[-1:], end=" ")
            print(result.stderr.decode(errors="replace")[:120], flush=True)
        try:
            movie = path
            if container == "mkv":
                movie = work / ("copy-" + path.stem + ".mp4")
                subprocess.run(["ffmpeg", "-v", "error", "-n", "-i", str(path), "-c", "copy", str(movie)], check=True)
            print("Gate", validate(movie), flush=True)
        except Exception as exc:
            print("Gate failed", exc, flush=True)

    for container, audio, size in [("mkv", "AAC", 1920), ("mkv", "AAC", 1024),
                                    ("mkv", "Opus", 1920), ("mp4", "AAC", 1920)]:
        trial(container, getattr(QMediaFormat.AudioCodec, audio), size)


if __name__ == "__main__":
    main()
