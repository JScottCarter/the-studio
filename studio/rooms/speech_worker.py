"""Decode only local microphone samples with an installed model.
SPDX-License-Identifier: GPL-3.0-or-later

Moonshine (streaming, tiny) answers in about a quarter of a second on a processor. Whisper takes over when that part is
not on this computer.
"""
from collections import deque
import sys
import threading
from itertools import groupby


BLOCK_BYTES = 3200      # 100 ms of 16 kHz mono int16
CONTEXT_BYTES = 160000  # 5 s: enough words to tell one place in the script from another
TAIL_BLOCKS = 3         # keep listening this long after a sound, so a word can end
PAUSE_BLOCKS = 6        # the person stopped
MOONSHINE = "moonshine-ai/moonshine-streaming-tiny"
WHISPER = "openai/whisper-small.en"


def recognition_windows(stream):
    """(tag, window) for speech and (tag, None) when it stops. A seek or pause starts a fresh audio history."""
    size = 4 + BLOCK_BYTES
    packets = iter(lambda: stream.read(size), b"")
    recent = deque(maxlen=80)
    for tag, group in groupby(packets, key=lambda packet: packet[:4]):
        blocks = (packet[4:] for packet in group if len(packet) == size)
        for window in speech_windows(blocks, recent):
            yield int.from_bytes(tag, "little"), window


def speech_windows(blocks, recent=None):
    """The last seconds of sound with each new block while someone speaks, then None once when they pause.

    `recent` is how loud the room was lately. It outlives a seek, or a weak microphone would be deaf after each one."""
    import numpy as np
    audio = bytearray()
    recent = deque(maxlen=80) if recent is None else recent
    quiet = None                                        # blocks since the last sound; None before any
    for block in blocks:
        samples = np.frombuffer(block, dtype="<i2").astype(np.float32) / 32768
        power = float(np.mean(samples ** 2))
        recent.append(power)
        # A weak microphone in a quiet room is heard too: the limit follows the room, up to the usual -42 dB.
        limit = max(4e-7, min(.000064, 8 * sorted(recent)[len(recent) // 10]))
        audio.extend(block)
        if power >= limit:
            onset, quiet = quiet is None, 0
            if onset:
                del audio[:-3 * len(block)]             # nothing older than just before the first sound
                continue                                # one block of a word says nothing yet
        elif quiet is None:
            del audio[:-3 * len(block)]
            continue
        else:
            quiet += 1
        del audio[:-CONTEXT_BYTES]
        if quiet <= TAIL_BLOCKS:
            yield bytes(audio)
        elif quiet == PAUSE_BLOCKS:
            quiet = None
            yield None


class Latest:
    """The newest window to recognize. `take()` waits for one and gives None once the input has ended, so the
    worker closes when the app closes its pipe or dies (coordination note 23, fault 6). On a slow computer the last
    words before a pause, and the pause, stay until they are recognized: at most one such pair waits."""
    def __init__(self):
        self._pending, self._ended = [], False
        self._updated = threading.Condition()

    def put(self, packet):
        with self._updated:
            waiting = [p for p in self._pending if p[0] == packet[0]]
            speech = [p for p in waiting if p[1] is not None]
            if packet[1] is None:
                waiting = speech[-1:]
            elif waiting and waiting[-1][1] is not None:
                waiting = waiting[:-1]
            self._pending = waiting + [packet]
            self._updated.notify()

    def end(self):
        with self._updated:
            self._ended = True
            self._updated.notify()

    def take(self):
        with self._updated:
            self._updated.wait_for(lambda: self._pending or self._ended)
            return self._pending.pop(0) if self._pending else None


def listen(stream, latest):
    """Read the app's sound until the pipe closes, then say so."""
    try:
        for packet in recognition_windows(stream):
            latest.put(packet)
    finally:
        latest.end()


def moonshine():
    import torch
    from transformers import AutoProcessor, MoonshineStreamingForConditionalGeneration
    processor = AutoProcessor.from_pretrained(MOONSHINE, local_files_only=True)
    model = MoonshineStreamingForConditionalGeneration.from_pretrained(
        MOONSHINE, local_files_only=True, dtype=torch.float32).eval()
    torch.set_num_threads(min(2, torch.get_num_threads()))          # the recorder needs the others
    model = torch.ao.quantization.quantize_dynamic(model, {torch.nn.Linear}, dtype=torch.qint8)

    def words(samples):
        sound = torch.from_numpy(samples[len(samples) % 80:].copy())[None]
        # Without the mask this model ignores its own window and makes words up.
        tokens = model.generate(sound, attention_mask=torch.ones_like(sound, dtype=torch.long), do_sample=False,
                                max_new_tokens=4 + int(sound.shape[1] / 16000 * 6.5))
        return processor.batch_decode(tokens, skip_special_tokens=True)[0]
    return words


def whisper():
    import torch
    from transformers import WhisperProcessor, WhisperForConditionalGeneration
    processor = WhisperProcessor.from_pretrained(WHISPER, local_files_only=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = WhisperForConditionalGeneration.from_pretrained(WHISPER, local_files_only=True).to(device).eval()

    def words(samples):
        features = processor(samples, sampling_rate=16000, return_tensors="pt").input_features
        tokens = model.generate(features.to(device), max_new_tokens=40)
        return processor.batch_decode(tokens, skip_special_tokens=True)[0]
    return words


def recognizer(silence):
    """The first run is slow, so it is done here, before the person speaks."""
    try:
        words = moonshine()
        words(silence)
    except Exception as exc:            # not downloaded, damaged, or this processor cannot run it
        print("moonshine", type(exc).__name__, file=sys.stderr, flush=True)
        words = whisper()
        words(silence)
    return words


def main():
    import numpy as np
    import torch

    with torch.inference_mode():
        recognize = recognizer(np.zeros(32000, np.float32))
        latest = Latest()
        threading.Thread(target=listen, args=(sys.stdin.buffer, latest), daemon=True).start()
        print("ready", flush=True)
        while (packet := latest.take()) is not None:    # None: the app closed the pipe or is gone. Do not stay behind
            generation, window = packet
            if window is None:
                print("quiet", generation, flush=True)
                continue
            words = " ".join(recognize(np.frombuffer(window, dtype="<i2").astype(np.float32) / 32768).split())
            if words:
                print("heard", generation, words, flush=True)


if __name__ == "__main__":
    main()
