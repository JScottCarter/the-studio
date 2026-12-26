"""Words speech recognition puts past the end of a recording, or makes up over a muted end, reach neither the captions
nor the cuts. The real take_srt.py runs here with a stand-in for the recogniser; the sound is made by the tests.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import subprocess
import sys
import wave

import numpy as np

ENGINE = Path(__file__).resolve().parents[1] / "engines" / "takeeditor"
SR = 16000
TALK = [["We", 1.0, 1.3], ["went", 1.3, 1.6], ["home.", 1.6, 2.2], ["Thank", 3.0, 3.3], ["you.", 3.3, 3.7]]
# what the stand-in hears; given a long muted end it misbehaves as the real one did on a clip with an end card
STAND_IN = '''
import json, os
import numpy as np
def pipeline(*a, **k):
    def asr(sound, **k):
        x = sound["raw"]; words = [list(w) for w in json.loads(os.environ["FAKE_WORDS"])]
        with open(os.environ["FAKE_LOG"], "a") as f: f.write("%d\\n" % len(x))
        loud = np.flatnonzero(x); end = len(x) / 16000
        if os.environ.get("FAKE_LOOPS") and end - loud[-1] / 16000 > 3:
            words[-1][1:] = [end - .17, end - .17]
            words += [["Thank", end - .01, end - .01], ["you.", end - .01, end - .01]] * 5 + [["Thank", end + 19, end + 19], ["you.", end + 19, end + 19]]
        return {"chunks": [{"text": " " + w, "timestamp": (a, b)} for w, a, b in words]}
    return asr
'''


def _sound(seconds, voice=((1, 2.2), (3, 3.7)), level=.2):
    x = np.zeros(int(seconds * SR)); t = np.arange(len(x)) / SR
    for a, b in voice: x[int(a * SR):int(b * SR)] = level * np.sin(2 * np.pi * 200 * t[int(a * SR):int(b * SR)])
    return x


def _run(tmp_path, x, words, loops=False):
    fake = tmp_path / "fake"; fake.mkdir()
    (fake / "transformers.py").write_text(STAND_IN); (fake / "torch.py").write_text("class cuda:\n    is_available = staticmethod(lambda: False)\n")
    with wave.open(str(tmp_path / "a.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(np.round(x * 32767).astype("<i2").tobytes())
    env = dict(os.environ, PYTHONPATH=str(fake), FAKE_WORDS=json.dumps(words), FAKE_LOG=str(tmp_path / "log"), PYTHONDONTWRITEBYTECODE="1")
    env.pop("FAKE_LOOPS", None)
    if loops: env["FAKE_LOOPS"] = "1"
    r = subprocess.run([sys.executable, str(ENGINE / "take_srt.py"), "--wav", "a.wav", "--script", "t.txt", "--out", "a.srt", "--words-out", "w.json",
                        "--from-speech", "--auto-trim"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    d = json.loads((tmp_path / "w.json").read_text(encoding="utf-8"))
    return ([(w["w"], w["t0"], w["t1"]) for w in d["words"]], (tmp_path / "a.srt").read_text(encoding="utf-8"),
            (tmp_path / "t.txt").read_text(encoding="utf-8").strip(), int((tmp_path / "log").read_text().split()[0]) / SR, d)


NORMAL = [tuple(w) for w in TALK]


def test_normal_words_are_unchanged(tmp_path):
    words, srt, text, given, d = _run(tmp_path, _sound(4.0), TALK)
    assert words == NORMAL and text == "We went home. Thank you." and given == 4.0 and d["end"] == 4.0


def test_words_past_the_end_are_dropped(tmp_path):
    words, srt, text, _, _ = _run(tmp_path, _sound(4.0), TALK + [["Thank", 4.0, 4.2], ["you", 23.4, 23.4], ["much.", 23.4, 23.5]])
    assert words == NORMAL and text == "We went home. Thank you." and "much" not in srt


def test_a_word_over_the_end_stops_there(tmp_path):
    words, _, _, _, d = _run(tmp_path, _sound(4.0, ((1, 2.2), (3, 4))), TALK[:-1] + [["you.", 3.3, 9.0]])
    assert words == NORMAL[:-1] + [("you.", 3.3, 4.0)] and d["end"] == 4.0


def test_a_word_with_no_length_at_the_very_end_does_not_pass_it(tmp_path):
    words, _, _, _, _ = _run(tmp_path, _sound(4.0, ((1, 2.2), (3, 4))), TALK[:-1] + [["you.", 3.98, 3.98]])
    assert words[-1][0] == "you." and words[-1][2] <= 4.0


def test_a_muted_end_card_gets_no_words_and_the_real_last_word_stays(tmp_path):
    words, srt, text, given, _ = _run(tmp_path, _sound(14.0), TALK, loops=True)
    assert words == NORMAL and text == "We went home. Thank you." and srt.count("Thank you.") == 1
    assert abs(given - 4.2) < .01                                  # half a second of the silence, not ten


def test_quiet_speech_at_the_end_is_still_listened_to(tmp_path):
    x = _sound(14.0) + _sound(14.0, ((9, 13.5),), level=4 / 32767)     # -78 dBFS: far under any voice, but not mute
    words, _, _, given, _ = _run(tmp_path, x, TALK + [["Goodbye.", 12.0, 13.4]])
    assert given >= 13.5 and words[-1][0] == "Goodbye." and words[-1][1] == 12.0


def test_a_muted_opening_and_middle_are_left_alone(tmp_path):
    x = _sound(20.0, ((6, 7.2), (13, 20)))
    said = [["So", 0.0, 5.0], ["we", 6.0, 6.3], ["went.", 6.3, 7.2], ["And", 9.0, 9.2], ["home.", 13.0, 14.0]]   # "So" and "And": real words, timed in the mute
    words, _, _, given, _ = _run(tmp_path, x, said)
    assert given == 20.0 and [w[0] for w in words] == ["So", "we", "went.", "And", "home."]


def test_a_recording_with_no_sound_is_passed_on_whole():
    sys.path.insert(0, str(ENGINE))
    from true_timing import without_muted_end
    assert len(without_muted_end(np.zeros(SR), SR)) == SR
