"""Word times from the sound: the real aligner on a made-up voice. The real model has not run here.
SPDX-License-Identifier: GPL-3.0-or-later"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "engines" / "takeeditor"), str(Path(__file__).parent)]
import align_words
import word_sound

# "went" and "home" run together; everything else has a silence beside it
SAID = [("we", 1.0, 1.3), ("went", 1.6, 2.0), ("home", 2.0, 2.5), ("at", 3.2, 3.4), ("eleven", 3.7, 4.2), ("a", 4.5, 4.62), ("m", 4.8, 5.0)]


def _run(monkeypatch, said, words, seconds=7.0, off=0.0, **k):
    """words: text, or (text, what Whisper heard). Whisper's times are the real ones moved by `off` seconds."""
    monkeypatch.setattr(align_words, "emissions", word_sound.model(said, seconds))
    ws = [dict(w=w, t0=max(0, t0 + off), t1=t1 + off, seen=seen) for w, t0, t1, seen in words]
    return align_words.align(word_sound.sound(said, seconds), ws, **k)


def _seen(said): return [(w, a, b, True) for w, a, b in said]


def test_edges_beside_silence_are_measured_and_touching_words_are_not_claimed(monkeypatch):
    r = _run(monkeypatch, SAID, _seen(SAID), off=0.25)
    assert r["why"] == ""
    for w, (_, a, b) in zip(r["words"], SAID):
        assert w["from"] == "aligned" and w["sure"] > .9
        if a != 2.0: assert abs(w["t0"] - a) <= .02
        if b != 2.0: assert abs(w["t1"] - b) <= .02
    went, home = r["words"][1:3]
    assert went["t1"] == home["t0"] and abs(home["t0"] - 2.0) < .06
    assert [w["cut_ok"] for w in r["words"]] == [True, False, False, True, True, True, True]


def test_numbers_quotes_capitals_and_hyphens_line_up(monkeypatch):
    said = [("the", 1, 1.2), ("eighteen sixty three", 1.5, 2.6), ("two", 3, 3.2), ("minute", 3.2, 3.6), ("don't", 4, 4.3), ("u n t", 4.7, 5.3), ("fifty percent", 5.6, 6.4)]
    text = [("The", 1, 1.2), ("1863", 1.5, 2.6), ("two-minute", 3, 3.6), ("Don\u2019t", 4, 4.3), ("UNT.", 4.7, 5.3), ("50%", 5.6, 6.4)]
    r = _run(monkeypatch, said, _seen(text))
    for w, (_, a, b) in zip(r["words"], text):
        assert w["from"] == "aligned" and w["sure"] > .9 and abs(w["t0"] - a) < .03 and abs(w["t1"] - b) < .03


def test_a_script_word_nobody_said_is_never_given_a_sure_time(monkeypatch):
    words = _seen(SAID); words.insert(3, ("yesterday", 2.5, 3.1, None))
    r = _run(monkeypatch, SAID, words); w = r["words"][3]
    assert w["from"] == "script" and w["sure"] < .3 and not w["cut_ok"]
    assert [x["from"] for n, x in enumerate(r["words"]) if n != 3] == ["aligned"] * 7
    assert not r["words"][2]["cut_ok"] and not r["words"][4]["cut_ok"]            # what lies beside it is not known


def test_another_word_than_the_script_says_so(monkeypatch):
    words = _seen(SAID); words[4] = ("seventeen", 3.7, 4.2, "eleven")
    w = _run(monkeypatch, SAID, words)["words"][4]
    assert w["from"] == "heard" and w["sure"] <= .4 and not w["cut_ok"] and abs(w["t0"] - 3.7) < .03


def test_speech_in_no_caption_does_not_pull_words_along(monkeypatch):
    said = SAID[:3] + [("something else entirely", 5, 9)] + [(w, a + 8, b + 8) for w, a, b in SAID[3:]]
    r = _run(monkeypatch, said, _seen(said[:3] + said[4:]), seconds=15.0)
    assert abs(r["words"][3]["t0"] - 11.2) < .03 and abs(r["words"][2]["t1"] - 2.5) < .03


def test_a_word_hung_before_a_long_pause_goes_to_its_voice(monkeypatch):
    said = [("home", 1, 1.4), ("for", 21, 21.3), ("we", 21.6, 21.9)]
    words = [("home", 1, 1.4, True), ("For", 1.4, 21.5, True), ("we", 21.6, 21.9, True)]
    assert abs(_run(monkeypatch, said, words, seconds=24)["words"][1]["t0"] - 21) < .03


def test_a_noisy_room_gives_no_silence_to_cut_in(monkeypatch):
    monkeypatch.setattr(align_words, "emissions", word_sound.model(SAID, 7.0))
    words = [dict(w=w, t0=a, t1=b, seen=True) for w, a, b in SAID]
    r = align_words.align(word_sound.sound(SAID, 7.0, room=.05), words)
    assert [w["from"] for w in r["words"]] == ["aligned"] * 7 and not any(w["cut_ok"] for w in r["words"])


def test_no_model_is_said_and_gives_no_times(monkeypatch):
    def gone(x, load=None): raise OSError("the model is not there\nmore")
    monkeypatch.setattr(align_words, "emissions", gone)
    r = align_words.align(word_sound.sound(SAID, 7.0), [dict(w="we", t0=1, t1=1.3, seen=True)])
    assert r["words"] is None and r["why"] == "the model is not there"


def test_words_of_another_recording_are_refused(monkeypatch):
    r = _run(monkeypatch, SAID, [(w, 1 + n * .5, 1.4 + n * .5, True) for n, w in enumerate("quick brown fox jumps over lazy dogs".split())])
    assert r["words"] is None and "too few" in r["why"]


def test_a_repeat_is_listed_and_the_word_goes_to_the_last_one(monkeypatch):
    said = [("we", 1, 1.2), ("can", 1.4, 1.7), ("not", 1.9, 2.2), ("we", 3, 3.2), ("can", 3.4, 3.7), ("not", 3.9, 4.2), ("go", 4.4, 4.8)]
    words = [("We", 1, 1.2, True), ("can", 1.4, 1.7, True), ("not", 1.9, 2.2, True), ("go.", 4.4, 4.8, True)]
    r = _run(monkeypatch, said, words, script=["we", "can", "not", "go"], heard=[(a, b, w) for w, a, b, _ in words])
    (rep,) = r["repeats"]
    assert rep["text"] == "we can not" and rep["kind"] == "restart" and rep["cut_ok"] and .6 <= rep["sure"] < .9
    assert .9 < rep["t0"] < 1 and 2.9 < rep["t1"] < 3
    assert abs(r["words"][0]["t0"] - 3) < .03


def test_repeats_the_script_has_or_only_whisper_heard_are_not_listed(monkeypatch):
    said = [("the", 1, 1.2), ("people", 1.4, 1.8), ("by", 2.4, 2.6), ("the", 2.8, 3), ("people", 3.2, 3.6), ("very", 4, 4.2), ("very", 4.4, 4.6)]
    script = [w for w, _, _ in said]
    assert _run(monkeypatch, said, _seen(said), script=script)["repeats"] == []
    once = said[:2] + said[5:6]
    looped = [(1, 1.2, "the"), (1.4, 1.8, "people"), (1.8, 1.8, "the"), (1.8, 1.8, "people")]
    assert _run(monkeypatch, once, _seen(once), heard=looped)["repeats"] == []


def test_a_restart_that_is_cut_already_is_listed_once_and_keeps_its_words_out(monkeypatch):
    said = [("we", 1, 1.2), ("can", 1.4, 1.7), ("not", 1.9, 2.2), ("we", 3, 3.2), ("can", 3.4, 3.7), ("not", 3.9, 4.2), ("go", 4.4, 4.8)]
    r = _run(monkeypatch, said, _seen(said[3:]), skip=[[.98, 2.98, "we can not"]], script=["we", "can", "not", "go"])
    assert [(x["t0"], x["t1"], x["sure"]) for x in r["repeats"]] == [(.98, 2.98, .95)] and abs(r["words"][0]["t0"] - 3) < .03


@pytest.mark.parametrize("device", ["cpu", "cuda"])
def test_long_sound_goes_through_the_model_in_pieces_with_overlap(device):
    import types
    calls, on = [], [device]

    class T:                                                       # just enough of torch
        def __init__(self, v): self.v = v
        def to(self, d): return self
        def float(self): return self
        def cpu(self): return self
        def numpy(self): return self.v
        def __getitem__(self, k): return T(self.v[k])

    class no_grad:
        def __enter__(self): pass
        def __exit__(self, *a): pass

    def model(iv):
        if on[0] == "cuda": raise RuntimeError("CUDA out of memory")                # then the processor does it
        n = (len(iv.v) - 80) // 320; calls.append(len(iv.v) / 16000)
        v = np.full((1, n, len(word_sound.VOCAB)), -9.0); v[0, np.arange(n), 5] = iv.v[np.arange(n) * 320]   # letter E carries the sample it came from
        return types.SimpleNamespace(logits=T(v))
    model.to = lambda d: (on.__setitem__(0, d), model)[1]
    fake = types.SimpleNamespace(cuda=types.SimpleNamespace(empty_cache=lambda: None), no_grad=no_grad, log_softmax=lambda t, d: t)
    proc = lambda seg, **k: types.SimpleNamespace(input_values=T(seg))
    proc.tokenizer = types.SimpleNamespace(get_vocab=lambda: word_sound.VOCAB, pad_token_id=0)
    x = np.linspace(.1, .9, 16000 * 65, dtype=np.float32)
    had = sys.modules.get("torch"); sys.modules["torch"] = fake
    try: E, vocab, blank = align_words.emissions(x, lambda: (proc, model, device))
    finally:
        if had is None: del sys.modules["torch"]
        else: sys.modules["torch"] = had
    assert len(calls) == 4 and max(calls) < 24.1 and len(E) == 3250
    assert np.allclose(E[:, 5], x[np.arange(3250) * 320], atol=1e-6)            # every frame sits at its own moment, across the joins


def test_a_long_take_stays_small_and_quick():
    import time, tracemalloc
    rng = np.random.default_rng(3); said = []; t = 1.0
    while t < 600:
        w = "".join(rng.choice(list("abcdefghilmnorstu"), rng.integers(2, 9))); d = .07 * len(w) + .1
        said.append((w, t, t + d)); t += d + (.4 if rng.random() < .2 else 0)
    x = word_sound.sound(said, 602); em = word_sound.model(said, 602)
    old = align_words.emissions; align_words.emissions = em
    ws = [dict(w=w, t0=a + rng.normal() * .2, t1=b, seen=True) for w, a, b in said]
    tracemalloc.start(); t0 = time.time()
    try: r = align_words.align(x, ws)
    finally: align_words.emissions = old
    took, top = time.time() - t0, tracemalloc.get_traced_memory()[1] / 1e6; tracemalloc.stop()
    good = np.mean([abs(w["t0"] - s[1]) < .05 for w, s in zip(r["words"], said)])
    print("10 minutes: %.1f s, %.0f MB, %d words, %.3f within 50 ms" % (took, top, len(said), good))
    assert r["why"] == "" and good > .97 and top < 150


def test_speech_in_no_caption_makes_the_edges_beside_it_unsure(monkeypatch):
    said = [("rose", 2.1, 2.5), ("no", 3, 3.2), ("wait", 3.4, 3.7), ("sharply", 5.3, 5.9), ("last", 6.2, 6.5), ("okay", 7.2, 7.6)]
    r = _run(monkeypatch, said, _seen([said[0], *said[3:5]]), seconds=9)
    assert [w["edge_ok"] for w in r["words"]] == [[True, False], [False, True], [True, False]]
    # a first try that is cut out already is no surprise
    r = _run(monkeypatch, said[:5], _seen([said[0], *said[3:5]]), seconds=9, skip=[[2.9, 5.2, "no wait"]])
    assert all(w["cut_ok"] for w in r["words"])


@pytest.mark.parametrize("word, sound, stray, side", [("him", "im", (1.95, "H", .05), 0), ("and", "an", (6.0, "D", .05), 1),
                                                      ("those", "ose", (2.0, "TH", .05), 0), ("hand", "han", (6.0, "D", .9), 1)])
def test_an_end_letter_nobody_said_does_not_move_the_word(monkeypatch, word, sound, stray, side):
    said = [("we", 1, 1.2), ("saw", 1.5, 1.9), (sound, 4, 4.3), ("then", 6.6, 6.9), ("go", 7.1, 7.4)]
    heard = word_sound.letters(said, 450)
    for n, c in enumerate(stray[1]): heard[int(stray[0] / .02) + n, word_sound.VOCAB[c]] = np.log(stray[2])      # faint, or another word's
    monkeypatch.setattr(align_words, "emissions", lambda x, load=None: (heard, {k.lower(): v for k, v in word_sound.VOCAB.items()}, 0))
    r = align_words.align(word_sound.sound(said, 9), [dict(w=word if n == 2 else w, t0=a, t1=b, seen=True) for n, (w, a, b) in enumerate(said)])
    w = r["words"][2]
    assert w["from"] == "aligned" and abs(w["t0"] - 4) < .05 and abs(w["t1"] - 4.3) < .05
    assert w["edge_ok"][side] is False and w["edge_ok"][1 - side] is True


def test_a_free_takes_long_repeats_are_found_and_a_way_of_speaking_is_doubted():
    def twice(text, pause=()):
        t, out = 1.0, []
        for n, w in enumerate(text.split()): t += .8 if n in pause else .1; out.append((t, t + .2, w)); t += .2
        return align_words._twice(out)
    line = "the first thing you need to know about this small boat is that it was built by hand last winter"
    assert twice(line + " " + line) == [(0, 20, 20)]
    begun = "we have come to dedicate a portion of that old field"
    assert twice(begun + " we have come to say", pause=(11,)) == [(0, 11, 4)] and twice(begun + " we have come to say") == []
    text = "we can not dedicate, we can not consecrate, we can not hallow this ground".split(); t = 1.0; heard = []
    for w in text: heard.append((t, t + .25, w)); t += .35 + (.4 if w.endswith(",") else 0)
    lit = [(a, b, w.strip(",")) for a, b, w in heard]
    r = align_words.find_repeats(heard, lit, [], None, None)
    assert [x["text"] for x in r] == ["we can not dedicate,", "we can not consecrate,"] and all(x["sure"] == .5 and not x["cut_ok"] for x in r)
    r = align_words.find_repeats([(a, b, w.replace("dedicate,", "dedicate")) for a, b, w in heard], lit, [], None, None)
    assert r[0]["sure"] == .95                                                  # no comma: he stopped and began again
    joined = [q for q in lit if q[2] != "not"]; joined = [(a, b, "cannot" if w == "can" else w) for a, b, w in joined]
    assert align_words.find_repeats(heard, joined, [], [align_words.norm(w) for w in text], None) == []       # the script has it so


def test_a_word_said_once_more_than_it_is_written_is_found():
    def slips(said, script, gap=.4):
        lit = [(1 + n * gap, 1.25 + n * gap, w) for n, w in enumerate(said.split())]
        return [(r["text"], round((r["t0"] - 1) / gap), "run" in r) for r in align_words.find_repeats(lit, lit, [], script and script.split(), None)]
    script = "gave their lives that that nation might live it is fitting that we do this"
    assert slips(script, script) == [], "written twice and said twice"
    assert slips("gave their lives that that that nation might live", script) == [("that", 3, True)]
    assert slips("gave their lives that that that that nation might live", script) == [("that that", 3, True)]
    assert slips("it is fitting that that we do this", script) == [("that", 3, True)], "written twice elsewhere only"
    assert slips("gave their lives that the nation might live", script) == [], "the second one mumbled"
    assert slips("gave their lives that that the nation might live", script) == [("that", 3, True)]
    assert slips("it is very very fitting", "it is very very fitting") == [] and slips("so so it is", "so it is") == [("so", 0, True)]
    assert slips("he said bye bye and left in twenty twenty", "he said bye bye and left in 2020".replace("bye bye", "byebye")) == []
    r = align_words.find_repeats(*[[(1 + n, 1.3 + n, w) for n, w in enumerate("the the the the boat".split())]] * 2, [], ["the", "boat"], None)
    assert [(x["text"], len(x["run"]), x["over"]) for x in r] == [("the the", 4, 3), ("the", 4, 3)], "counted by words"
    # invented times: a first "that", a long stop, and the two of the script
    lit = [(1, 1.3, "lives"), (2.2, 2.35, "that"), (5, 5.15, "that"), (5.4, 5.6, "that"), (5.8, 6.2, "nation")]
    r = align_words.find_repeats([(1, 1.3, "lives"), (1.6, 2.3, "That"), (2.3, 5.2, "that"), (5.2, 6.1, "nation")], lit, [], script.split(), None)
    assert [(x["t0"], x["t1"], x["sure"], x["over"]) for x in r] == [(2.17, 4.97, .7, 1)]
    free = align_words.find_repeats(*[[(1, 1.2, "said"), (1.4, 1.6, "that"), (1.8, 2, "that"), (2.2, 2.4, "very"), (2.6, 2.8, "very")]] * 2, [], None, None)
    assert [(r["text"], r["sure"], r["cut_ok"]) for r in free] == [("that", .5, False)], "no script tells: listed, to be listened to first"


def test_money_is_lined_up_as_it_is_said(monkeypatch):
    assert align_words.spoken("$5.00") == ["five dollars"] and align_words.spoken("$1.00") == ["one dollar"] and "five fifty" in align_words.spoken("$5.50")
    said = [("it", 1, 1.2), ("cost", 1.5, 1.9), ("five", 2.2, 2.6), ("million dollars", 2.9, 4), ("then", 4.4, 4.7)]
    text = [("It", 1, 1.2), ("cost", 1.5, 1.9), ("$5", 2.2, 2.6), ("million", 2.9, 4), ("then", 4.4, 4.7)]
    r = _run(monkeypatch, said, _seen(text))
    assert all(w["sure"] > .9 and w["cut_ok"] for w in r["words"]) and abs(r["words"][3]["t1"] - 4) < .03


def test_a_full_graphics_card_leaves_the_letter_model_to_the_processor(monkeypatch):
    import types
    import literal_words
    on = []

    class Model:
        def to(self, d):
            on.append(d)
            if d == "cuda": raise RuntimeError("CUDA out of memory")
            return self
        def eval(self): return self
    get = lambda v: types.SimpleNamespace(from_pretrained=lambda name: v)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None)))
    monkeypatch.setitem(sys.modules, "transformers", types.SimpleNamespace(Wav2Vec2ForCTC=get(Model()), Wav2Vec2Processor=get("p")))
    monkeypatch.setattr(literal_words, "_cache", {})
    assert literal_words._load()[2] == "cpu" and on == ["cuda", "cpu"]


def test_a_line_begun_again_far_on_goes_to_the_second_try(monkeypatch):
    """Whisper put the words on the first try, and the voice between the tries is more than a word may move."""
    line = ["but", "in", "a", "larger", "sense", "we", "go"]
    first = [(w, 1 + .5 * i, 1.3 + .5 * i) for i, w in enumerate(line)]
    said = [("so", .3, .5)] + first + [(w, a + 14, b + 14) for w, a, b in first] + [("home", 19, 19.5)]
    monkeypatch.setattr(align_words, "REACH", 1.0)
    r = _run(monkeypatch, said, _seen(said[:8] + said[-1:]), seconds=21.0, heard=[(a, b, w) for w, a, b in said[:8] + said[-1:]])
    assert [round(p["t0"]) for p in r["repeats"]] == [1]
    assert [abs(w["t0"] - s[1]) < .1 for w, s in zip(r["words"][1:], said[8:])] == [True] * 8, r["words"]


def test_a_word_does_not_hang_over_speech_in_no_caption(monkeypatch):
    # speech all the way, so no silence tells where "can" ends
    said = [("we", 1, 1.3), ("can", 1.3, 1.7), ("people", 1.7, 2.6), ("eleven", 2.6, 3.8), ("people", 3.8, 5), ("home", 5, 5.4)]
    r = _run(monkeypatch, said, _seen(said[:2] + said[-1:]))
    assert all(w["t1"] - w["t0"] < .7 for w in r["words"]), r["words"]


def test_a_third_try_far_on_gets_the_words(monkeypatch):
    line = ["but", "in", "a", "larger", "sense", "we", "go"]
    tries = [[(w, 1 + 14 * n + .5 * i, 1.3 + 14 * n + .5 * i) for i, w in enumerate(line)] for n in range(3)]
    monkeypatch.setattr(align_words, "REACH", 1.0)
    r = _run(monkeypatch, sum(tries, []), _seen(tries[0]), seconds=34.0, heard=[(a, b, w) for w, a, b in tries[0]])
    assert all(abs(w["t0"] - s[1]) < .1 for w, s in zip(r["words"], tries[2])), r["words"]


def test_a_sentence_said_twice_on_purpose_keeps_its_words(monkeypatch):
    line = "we saw nobody there because everybody had already gone away before winter came".split()
    first = [(w, 1 + .5 * i, 1.4 + .5 * i) for i, w in enumerate(line)] + [("my", 7.8, 8), ("friends", 8.1, 8.6)]
    again = [(w, a + 8.3, b + 8.3) for w, a, b in first[:13]]
    r = _run(monkeypatch, first + again, _seen(first), seconds=17.0, heard=[(a, b, w) for w, a, b in first])
    assert all(abs(w["t0"] - s[1]) < .15 for w, s in zip(r["words"], first)), r["words"]


@pytest.mark.parametrize("written, sound, slower", [("87", ["eighty", "seven"], 1), ("10%", ["ten", "percent"], 1), ("home", ["home"], 1.4)])
def test_a_line_begun_again_that_ends_in_a_number_or_is_read_slower_gets_the_second_try(monkeypatch, written, sound, slower):
    line = "but in a larger sense we go on to the".split()
    said = [(w, 1 + .5 * i, 1.3 + .5 * i) for i, w in enumerate(line + sound)]
    off = said[-1][2] + 1 - said[0][1] * slower
    again = [(w, a * slower + off, b * slower + off) for w, a, b in said]
    caption = said[:10] + [(written, said[10][1], said[-1][2])]
    r = _run(monkeypatch, said + again, _seen(caption), seconds=again[-1][2] + 1, heard=[(a, b, w) for w, a, b in caption])
    assert r["words"] and all(abs(w["t0"] - s[1]) < .15 for w, s in zip(r["words"], again[:11])), r["words"]
