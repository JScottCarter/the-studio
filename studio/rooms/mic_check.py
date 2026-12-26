"""A short microphone check before recording: is it too weak, distorted, noisy or echoey? SPDX-License-Identifier: GPL-3.0-or-later

The person stays quiet for a moment, then talks. The sound is kept in memory for the measurement and nowhere else.
numpy only: the app's own Python has no scipy. The limits for level, distortion and noise are the ones of the editor's
sound_check.py, and so is the echo measure (voice_chain.swing), here without scipy.
"""
import numpy as np

RATE = 48000
QUIET, TALK = 3.5, 9.0                      # seconds
SETTLE = 0.5                                # a microphone often clicks or fades in when it opens
GOOD_SNR, LOUD_ROOM = 30, 20                # dB the voice sits above the room
DRY, ECHOES = 6.5, 4.5                      # dB of swing: a dry room lies above the first, a bad echo under the second
CLEAR = 15                                  # dB: with a louder room than this, noise and echo look alike
GOOD = "Your microphone sounds good."


def _band(x, low, high):
    spectrum = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    spectrum[(f < low) | (f > high)] = 0
    return np.fft.irfft(spectrum, len(x))


def _power(x, ms):
    n = RATE * ms // 1000
    k = len(x) // n
    return (x[:k * n].reshape(k, n) ** 2).mean(axis=1) + 1e-12


def _db(v):
    return 10 * np.log10(np.maximum(v, 1e-12))


def swing(x):
    """How strongly the voice rises and falls at the pace of syllables against much faster, in dB. An echo fills the gaps."""
    n, spectrum = len(x), np.fft.rfft(x)
    f, out = np.fft.rfftfreq(n, 1 / RATE), []
    for low in (400, 700, 1200, 2000, 3300):
        c = np.sqrt(low * low * 1.5)
        whole = np.zeros(n, complex)
        whole[:len(spectrum)] = 2 * spectrum / np.sqrt(1 + ((f / c - c / np.maximum(f, 1e-3)) / (1.5 ** .5 - 1.5 ** -.5)) ** 4)
        size = np.abs(np.fft.ifft(whole))
        k = RATE // 400
        m = len(size) // k
        size = size[:m * k].reshape(m, k).mean(axis=1)
        power = np.abs(np.fft.rfft((size - size.mean()) * np.hanning(m))) ** 2
        g = np.fft.rfftfreq(m, k / RATE)
        out.append(_db(power[(g >= 3) & (g <= 12)].sum()) - _db(power[(g >= 16) & (g <= 60)].sum()))
    return float(np.median(out))


def measure(quiet, talk, loudest=None):
    """quiet, talk: mono samples from -1 to 1 at 48 kHz. loudest: for each sample of talk, the louder of its channels"""
    room = np.sort(_power(_band(quiet, 100, 8000), 100))
    noise = float(_db(room[:max(1, len(room) // 2)].mean()))    # the quieter half: a cough is not the room
    frames = _power(_band(talk, 100, 8000), 20)
    level = _db(frames)
    loud = level > max(noise + 6, np.percentile(level, 95) - 20)
    speech = float(_db(frames[loud].mean())) if loud.any() else -120.0
    size = np.abs(talk if loudest is None else loudest)
    top, same = min(.985, max(.05, .985 * float(size.max()))), np.abs(np.diff(size)) < 1.5 / 32768     # as in voice_chain.measure:
    high = (size[2:] > top) & (size[1:-1] > top) & (size[:-2] > top)                                  # flat tops below full scale
    flat = high & ((size[1:-1] > .985) | same[1:] & same[:-1])
    return dict(noise=noise, speech=speech, snr=speech - noise, seconds=float(loud.sum() * .02),
                top=float(20 * np.log10(np.percentile(size, 99.95) + 1e-9)), clipped=int(flat.sum()),
                swing=swing(talk))


def advice(m):
    """What to tell the person, the most useful first. An empty list when the microphone is fine."""
    if m["speech"] < -60 or m["seconds"] < 1 or m["snr"] < 6:
        return ["I could hardly hear a voice. Check that the right microphone is chosen and not muted, move closer to it, and try again."]
    out = []
    if m["clipped"] > 20 or m["top"] > -1:
        out.append("Too loud: the sound distorts. Turn the microphone down in your computer's sound settings, or move back a little.")
    elif m["top"] < -22:
        out.append("Too quiet. Move closer to the microphone, or turn it up in your computer's sound settings.")
    if m["snr"] < LOUD_ROOM:
        out.append("The room is loud behind your voice. Switch off fans or heating and move closer to the microphone.")
    elif m["snr"] < GOOD_SNR:
        out.append("There is some room noise. Moving closer to the microphone helps.")
    if m["snr"] < CLEAR or m["seconds"] < 4:
        out.append("I could not tell whether the room echoes.")
    elif m["swing"] < DRY:
        out.append("The room %s. Sit closer to the microphone, or record near curtains, a sofa or a bed." % ("echoes a lot" if m["swing"] < ECHOES else "seems to echo"))
    return out


class MicCheck:
    """Takes the microphone's sound from the recording window. It stands where the voice follower stands in a rehearsal."""
    ready = True

    def __init__(self, dialog, finished):
        self.d, self.finished = dialog, finished
        self.parts, self.peaks, self.samples, self.closed = [], [], 0, False
        self.said = ""

    def begin(self):
        self.say()

    def say(self):
        now = self.samples / RATE
        if now < QUIET:
            text = "Stay quiet for %d seconds, so the room can be heard." % max(1, np.ceil(QUIET - now))
        else:
            text = "Now talk the way you will in the video. %d seconds left." % max(1, np.ceil(QUIET + TALK - now))
        if text != self.said:
            self.said = text
            self.d.tell_mic(text)

    def feed(self, data, channels):
        if self.closed:
            return
        block = np.frombuffer(data[:len(data) // (2 * channels) * 2 * channels], dtype="<i2").reshape(-1, channels)
        block = block.astype(np.float32) / 32768
        self.parts.append(block.mean(axis=1))
        self.peaks.append(np.abs(block).max(axis=1))       # one channel can distort alone
        self.samples += len(block)
        if self.samples < (QUIET + TALK) * RATE:
            self.say()
            return
        sound = np.concatenate(self.parts)
        self.closed = True
        cut = int(QUIET * RATE)
        found = advice(measure(sound[int(SETTLE * RATE):cut], sound[cut:], np.concatenate(self.peaks)[cut:]))
        self.finished(" ".join(found) if found else GOOD)

    def realign(self):
        pass

    def close(self):
        self.closed = True
        self.parts, self.peaks = [], []
