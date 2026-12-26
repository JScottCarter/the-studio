"""Measure a recording's sound and choose its clean-up. SPDX-License-Identifier: GPL-3.0-or-later

    <engine python> voice_profile.py <engines folder> <ffmpeg> <take> <out.json>

The editor cleans a voice only when a profile says how. The Teleprompter's sound check used to write one beside the
takes; this makes one from the take itself, with the editor's own voice_chain.py. It runs in the engines' Python,
which has scipy. The take is only read. Exit code 3, with one VOICE line, means there is nothing to go by.
"""
import json
import os
import subprocess
import sys
import tempfile

SECONDS = 300                               # enough to know a voice and a room
LEAST_SPEECH = 4


def main(engines, ffmpeg, take, out):
    sys.path.insert(0, engines)
    import voice_chain
    with tempfile.TemporaryDirectory(prefix="studio-voice-") as folder:
        wav = os.path.join(folder, "voice.wav")
        got = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", take, "-t", str(SECONDS), "-vn", "-ac", "1", "-ar", "48000",
                              "-c:a", "pcm_s16le", wav], stdin=subprocess.DEVNULL)
        if got.returncode or not os.path.isfile(wav):
            print("VOICE the sound could not be read")
            return 3
        sound, rate = voice_chain.read_wav(wav)
    if len(sound) < rate * LEAST_SPEECH:
        print("VOICE the recording is too short to measure")
        return 3
    try:
        measured = voice_chain.measure(sound, rate)
    except (IndexError, ValueError):                       # it finds no speech at all in a steady noise
        measured = {"seconds": 0}
    if measured["seconds"] < LEAST_SPEECH:
        print("VOICE there is too little speech to measure")
        return 3
    profile = voice_chain.design(measured)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"taste": "natural", "auto": True, "measured_from": os.path.basename(take), "profile": profile}, f)
    print("VOICE measured: the voice is %.0f dB above the room, noise turned down %.0f dB" % (measured["snr"], profile["noise"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:5]))
