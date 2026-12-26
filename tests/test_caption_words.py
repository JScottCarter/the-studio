"""take_srt.py from the sound to words.json and the captions, with a stand-in for both models.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import word_sound

ENGINE = HERE.parent / "engines" / "takeeditor"
sys.path.insert(0, str(ENGINE))
import align_words
# Whisper gives back FAKE_WORDS as they are; the letter model hears FAKE_SAID (none: it is not there)
MODELS = '''
import json, os, sys, types
import numpy as np
sys.path.append(os.environ["FAKE_HERE"])
import word_sound
from torch import T
def pipeline(*a, **k):
    return lambda sound, **k: {"chunks": [{"text": w, "timestamp": (a, b)} for w, a, b in json.loads(os.environ["FAKE_WORDS"])]}
class Wav2Vec2Processor:
    @staticmethod
    def from_pretrained(name):
        p = lambda seg, **k: types.SimpleNamespace(input_values=T(seg))
        p.tokenizer = types.SimpleNamespace(get_vocab=lambda: word_sound.VOCAB, pad_token_id=0)
        return p
class Wav2Vec2ForCTC:
    @staticmethod
    def from_pretrained(name):
        if "FAKE_SAID" not in os.environ: raise OSError("the word timing model is not on this computer")
        return Wav2Vec2ForCTC()
    def to(self, d): return self
    def eval(self): return self
    def __call__(self, iv):
        return types.SimpleNamespace(logits=T(word_sound.letters(json.loads(os.environ["FAKE_SAID"]), (len(iv.v) - 80) // 320)[None]))
'''
TORCH = '''
class cuda:
    is_available = staticmethod(lambda: False)
class no_grad:
    def __enter__(self): pass
    def __exit__(self, *a): pass
class T:
    def __init__(self, v): self.v = v
    def to(self, d): return self
    float = cpu = lambda self: self
    def numpy(self): return self.v
    def __getitem__(self, k): return T(self.v[k])
log_softmax = lambda t, d: t
'''


def run(tmp_path, said, heard, seconds, script=None, model=True, name="t.txt"):
    fake = tmp_path / "fake"; fake.mkdir()
    (fake / "transformers.py").write_text(MODELS); (fake / "torch.py").write_text(TORCH)
    x = word_sound.sound(said, seconds)
    with wave.open(str(tmp_path / "a.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(np.round(x * 32767).astype("<i2").tobytes())
    env = dict(os.environ, PYTHONPATH=str(fake), FAKE_HERE=str(HERE), FAKE_WORDS=json.dumps(heard), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    env.pop("FAKE_SAID", None)
    if model: env["FAKE_SAID"] = json.dumps(said)
    if script: (tmp_path / name).write_text(script, encoding="utf-8")
    r = subprocess.run([sys.executable, str(ENGINE / "take_srt.py"), "--wav", "a.wav", "--script", name, "--out", "a.srt", "--words-out", "w.json",
                        "--auto-trim"] + ([] if script else ["--from-speech"]), cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    d = json.loads((tmp_path / "w.json").read_text(encoding="utf-8")); d["log"] = r.stdout
    cues = []
    for b in re.split(r"\n\s*\n", (tmp_path / "a.srt").read_text(encoding="utf-8").strip()):
        l = b.splitlines(); t = [int(v[:2]) * 3600 + int(v[3:5]) * 60 + float(v[6:].replace(",", ".")) + d["start"] for v in l[1].split(" --> ")]
        cues.append((t[0], t[1], " ".join(l[2:])))
    return d, cues


SAID = [("we", 1, 1.2), ("met", 1.4, 1.7), ("at", 1.9, 2.1), ("eleven", 2.3, 2.7), ("a", 2.9, 3), ("m", 3.1, 3.3), ("for", 3.5, 3.8),
        ("two", 4, 4.2), ("minute", 4.2, 4.6), ("talks", 4.8, 5.3)]
HEARD = [[" We", .9, 1.3], [" met", 1.3, 1.9], [" at", 1.9, 2.3], [" 11", 2.3, 2.8], [" a", 2.8, 3.0], [".m.", 3.0, 3.5], [" for", 3.5, 4],
         [" two", 4, 4.1], ["-minute", 4.1, 4.7], [" talks.", 4.7, 6]]


def test_spacing_is_mended_and_times_come_from_the_sound(tmp_path):
    d, cues = run(tmp_path, SAID, HEARD, 7)
    assert [w["w"] for w in d["words"]] == ["We", "met", "at", "11", "a.m.", "for", "two-minute", "talks."]
    assert (tmp_path / "t.txt").read_text(encoding="utf-8").strip() == "We met at 11 a.m. for two-minute talks."
    assert d["version"] == 2 and d["timing"] == "aligned" and d["timing_note"] == "" and d["repeats"] == []
    for w, (a, b) in zip(d["words"], [(1, 1.2), (1.4, 1.7), (1.9, 2.1), (2.3, 2.7), (2.9, 3.3), (3.5, 3.8), (4, 4.6), (4.8, 5.3)]):
        assert w["from"] == "aligned" and w["sure"] > .9 and w["cut_ok"] and abs(w["t0"] - a) < .03 and abs(w["t1"] - b) < .03
    assert len(cues) == 1 and abs(cues[0][0] - 1) < .03 and cues[0][2] == "We met at 11 a.m. for two-minute talks."
    assert set(d) >= {"start", "end", "words", "heard", "not_said", "restarts"}                  # what version 1 readers use


def test_without_the_model_it_says_so_and_keeps_the_rough_times(tmp_path):
    d, cues = run(tmp_path, SAID, HEARD, 7, model=False)
    assert d["version"] == 2 and d["timing"] == "heard" and d["timing_note"] == "The exact word times could not be measured. The rough times are used."
    assert d["timing_note"] in d["log"] and "not on this computer" in d["log"]                   # the reason is for the log
    assert [(w["t0"], w["t1"]) for w in d["words"]][3] == (2.3, 2.8)
    assert all("sure" not in w and "cut_ok" not in w and w["from"] == "heard" for w in d["words"])   # not measured is not said to be sure


def test_a_restart_is_cut_as_before_and_no_caption_runs_over_it(tmp_path):
    first = "now we are engaged in a".split(); again = "now we are engaged in a great civil war".split()
    said = [("so", .5, .8), ("today", 1, 1.4)] + [(w, 2 + n * .4, 2.3 + n * .4) for n, w in enumerate(first)] + [(w, 8 + n * .4, 8.3 + n * .4) for n, w in enumerate(again)]
    d, cues = run(tmp_path, said, [[" " + w, a, b] for w, a, b in said], 13, script="So today now we are engaged in a great civil war.")
    ((r0, r1, text),) = d["restarts"]
    assert text == " ".join(first) and abs(r0 - 2) < .1 and abs(r1 - 8) < .1
    assert [(r["kind"], r["t0"]) for r in d["repeats"]] == [("restart", r0)] and d["repeats"][0]["sure"] > .9
    assert [w["w"] for w in d["words"]][2:4] == ["now", "we"] and abs(d["words"][2]["t0"] - 8) < .03
    assert [c[2] for c in cues][0] == "So today" and cues[0][1] <= r0 + .001 and cues[1][0] >= r1 - .05
    assert all(a[1] <= b[0] for a, b in zip(cues, cues[1:]))


def test_a_free_take_keeps_its_repeats_and_lists_them(tmp_path):
    said = [("we", 1, 1.2), ("can", 1.4, 1.7), ("not", 1.9, 2.2), ("we", 3, 3.2), ("can", 3.4, 3.7), ("not", 3.9, 4.2), ("go", 4.4, 4.8)]
    heard = [[" " + w, a, b] for w, a, b in said]
    d, _ = run(tmp_path, said, heard, 7)
    assert d["restarts"] == [] and len(d["words"]) == 7
    ((r),) = d["repeats"]
    assert r["text"] == "we can not" and r["sure"] == .95 and r["cut_ok"] and .9 < r["t0"] < 1 and 2.9 < r["t1"] < 3
    # the saved words of a free take are no proof that he meant to say it twice
    (tmp_path / "again").mkdir()
    d, _ = run(tmp_path / "again", said, heard, 7, script="we can not we can not go", name="take_01_transcript.txt")
    assert [x["text"] for x in d["repeats"]] == ["we can not"]
    (tmp_path / "script").mkdir()
    d, _ = run(tmp_path / "script", said, heard, 7, script="We can not, we can not go.")
    assert d["repeats"] == []
    assert abs(d["words"][0]["t0"] - 1) < .03 and abs(d["words"][3]["t0"] - 3) < .03


def test_a_phrase_the_recogniser_echoed_is_still_found_after_aligning(tmp_path):
    from studio.jobs import caption_repair
    said = [("keep", 1, 1.3), ("the", 1.5, 1.7), ("speaker", 1.9, 2.3), ("sharp", 2.5, 2.9), ("and", 3.3, 3.5), ("clear", 3.7, 4.1)]
    heard = [[" " + w, a, b] for w, a, b in said]
    echo = heard[:4] + [[" " + w, 3.1, 3.12] for w in "keep the speaker sharp".split()] + heard[4:]
    d, _ = run(tmp_path, said, echo, 6)
    assert [w["from"] for w in d["words"]] == ["aligned"] * 4 + ["heard"] * 4 + ["aligned"] * 2
    assert list(caption_repair.echoes(d["words"])) == [(4, 8)]
    spoken_twice = [dict(w, **{"from": "aligned"}) for w in d["words"]]
    assert not list(caption_repair.echoes(spoken_twice))


def test_a_title_ends_no_caption_and_an_accent_is_a_letter(tmp_path):
    def go(name, script):
        t = 1.0; said = []
        for w in script.split():
            say = align_words.spoken(w)[0]; d = .06 * len(say) + .1; said.append((say, round(t, 2), round(t + d, 2), w)); t += d + (.5 if w == "open." else .1)
        (tmp_path / name).mkdir()
        return run(tmp_path / name, [s[:3] for s in said], [[" " + w, a, b] for _, a, b, w in said], t + 1, script=script)
    _, cues = go("title", "The boat was built by Dr. Smith and Mr. Jones at St. Mary. Then it sank.")
    assert [c[2] for c in cues] == ["The boat was built by Dr. Smith and Mr. Jones at St. Mary.", "Then it sank."]
    d, _ = go("accent", "The caf\u00e9 was open. The caf\u00e9 was full.")
    assert d["repeats"] == []


def test_a_cut_beside_an_aside_leaves_the_aside_in(tmp_path):
    from studio.jobs import word_cuts
    said = [("the", 1, 1.2), ("price", 1.4, 1.8), ("rose", 2.1, 2.5), ("no", 3.0, 3.2), ("wait", 3.4, 3.7), ("sharply", 5.3, 5.9), ("last", 6.2, 6.5), ("year", 6.7, 7.1)]
    for name, whisper in (("both", said), ("letters", said[:3] + said[5:])):
        root = tmp_path / name; work = root / "_build" / "take"; work.mkdir(parents=True)
        # the stand-in for Whisper says the same whatever it is given, so the words come from the aligner itself
        old = align_words.emissions; align_words.emissions = word_sound.model(said, 9)
        try: r = align_words.align(word_sound.sound(said, 9), [dict(w=w, t0=a, t1=b, seen=True) for w, a, b in said[:3] + said[5:]])
        finally: align_words.emissions = old
        (work / "words.json").write_text(json.dumps({"version": 2, "words": [dict(m, w=w) for m, (w, _, _) in zip(r["words"], said[:3] + said[5:])],
                                                     "heard": [list(h) for h in whisper], "repeats": r["repeats"], "restarts": []}), encoding="utf-8")
        w = word_cuts.load(root, "take")
        assert [x.text for x in w.rows] == [h[0] for h in whisper]
        for text in ("rose", "sharply"):
            i = next(x.index for x in w.rows if x.text == text); cut = word_cuts.cut_for(w, i, i)
            assert cut.text == text and not cut.safe and "Listen first" in cut.why and (cut.t1 < 3 or cut.t0 > 3.7)
