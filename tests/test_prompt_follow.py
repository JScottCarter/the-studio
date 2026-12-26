"""Synthetic boundaries, overlapping speech and saved cue history. SPDX-License-Identifier: GPL-3.0-or-later"""
from io import BytesIO
import json
import struct

import pytest

from studio.rooms import take_files
from studio.rooms.prompter import VoiceCursor, delay, follow, phrases, sentence_end, sentence_step
from studio.rooms.speech_worker import BLOCK_BYTES, recognition_windows


BOUNDARIES = ["Once the recording is", "ready for review.", "Review gives us a",
              "second look.", "The point is to keep", "a natural rhythm.", "We can move on."]


def trace(rows, index, transcripts, rewind=False):
    cursor = VoiceCursor(allow_restart=rewind)
    result = []
    for words in transcripts:
        index = cursor.update(rows, index, words)
        result.append(index)
    return result


@pytest.mark.parametrize("rewind", [False, True])
def test_overlapping_windows_stay_at_review(rewind):
    heard = ["ready for review", "ready for review", "ready for review", "for review",
             "recording is ready for review", "ready for review. Review gives", "Review gives us a"]
    assert trace(BOUNDARIES, 1, heard, rewind) == [2, 2, 2, 2, 2, 2, 3]


def test_no_future_suffix_search_or_boundary_bounce():
    heard = ["move on", "a natural rhythm", "a natural rhythm", "a natural rhythm",
             "the point is", "the point is to keep", "point is to keep", "keep a natural rhythm",
             "a natural rhythm", "a natural rhythm"]
    # The strip was at "The point is to keep". Two telling words said twice show that it was left out.
    assert trace(BOUNDARIES, 4, heard) == [4, 4, 6, 6, 6, 6, 6, 6, 6, 6]
    assert trace(BOUNDARIES, 4, heard[4:]) == [4, 5, 5, 6, 6, 6]
    assert follow(BOUNDARIES, 1, "move on") == 1
    # A slow decode can cover two cues, but it has to contain both sides of the boundary.
    assert follow(BOUNDARIES, 4, "the point is to keep a natural rhythm") == 6
    assert follow(BOUNDARIES, 4, "the point is to keep a natural") == 5


def test_automatic_restart_is_optional_and_only_from_a_distinct_opening():
    rows = ["A different story", "starts with words.", "Our new sentence", "is here.", "Last line."]
    assert trace(rows, 3, ["A different story"] * 2) == [3, 3]
    assert trace(rows, 3, ["starts with words"] * 2, True) == [3, 3]
    # The opening was just said again, so the words after it come next.
    assert trace(rows, 3, ["A different story"] * 2, True) == [3, 1]
    assert trace(rows, 2, ["A different story"] * 2, True) == [2, 2]


def test_repeated_phrases_and_single_words_require_fresh_context():
    rows = phrases("Hello. Wait. Wait. We are here. We are here. Done.")
    heard = ["Hello", "Hello.", "Hello. Wait.", "Wait", "Wait", "Wait. Wait.",
             "we are here", "we are here", "are here", "We are here. We are here."]
    assert trace(rows, 0, heard) == [1, 1, 2, 2, 2, 3, 4, 4, 4, 5]
    assert follow(["We're almost ready.", "Go."], 0, "We’re almost ready") == 1


def test_wider_cues_and_directions_keep_sentence_navigation():
    text = ("[note] Dr. Green talks to U.S. teams today: Pause. "
            "We want this longer thought to fit on a single comfortable line.")
    rows = phrases(text, 44)
    assert rows == ["Dr. Green talks to U.S. teams today:", "Pause.",
                    "We want this longer thought to fit on", "a single comfortable line."]
    assert not sentence_end("Ask Dr.") and not sentence_end("Meet at 12:30")
    assert sentence_end('She says “Go!”')
    assert sentence_step(rows, 0, 1) == 1
    assert sentence_step(rows, 3, -1) == 2
    assert sentence_step(rows, 2, -1) == 1
    assert sentence_step(rows, 0, -1) == 0
    assert sentence_step(rows, 3, 1) == 3
    marks = phrases("Take a breath // {look up} and keep speaking. Finish.", 44)
    assert marks == ["Take a breath //", "{look up}", "and keep speaking.", "Finish."]
    assert delay(marks[0], 150) == 2300
    assert trace(marks, 0, ["Take a breath", "look up", "and keep speaking"]) == [1, 1, 3]


def test_audio_history_restarts_at_manual_navigation():
    first = struct.pack("<h", 6000) * (BLOCK_BYTES // 2)
    second = struct.pack("<h", 4500) * (BLOCK_BYTES // 2)
    silent = bytes(BLOCK_BYTES)
    def packet(tag, block):
        return tag.to_bytes(4, "little") + block

    data = packet(0, first) * 2 + packet(1, second) + packet(1, silent) * 3
    assert [(tag, sound) for tag, sound in recognition_windows(BytesIO(data))][:2] == [(0, first * 2), (1, second + silent)]


@pytest.mark.parametrize("counts", [None, [4, 3, 4, 2, 5, 3, 4]])
def test_recovery_preserves_saved_event_positions_without_reflow(tmp_path, monkeypatch, counts):
    staged = tmp_path / "takes" / "Practice_take_01-stage"
    staged.mkdir(parents=True)
    original = " ".join(BOUNDARIES)
    (tmp_path / "Practice.txt").write_text(original)
    (staged / "script.txt").write_text(original)
    (staged / "capture.mkv").write_bytes(b"synthetic")
    saved = {"events": [[400, "restart", 2], [600, "pause"]], "read_percent": 43, "prompt": "Voice (local)"}
    if counts is not None:
        saved["cue_word_counts"] = counts
    checkpoint = staged / "prompt.json"
    checkpoint.write_text(json.dumps(saved))
    monkeypatch.setattr(take_files, "finish", lambda stage, target, details, tools: details)
    _, result = take_files.recover(staged, ())
    assert result["events"] == saved["events"] and result["read_percent"] == 43
    assert result.get("cue_word_counts") == counts
    assert json.loads(checkpoint.read_text()) == saved
    assert (staged / "capture.mkv").read_bytes() == b"synthetic"


def test_the_speech_worker_ends_when_its_input_closes():
    """Note 23, fault 6: when the app closes the pipe or dies, the worker must not wait for ever."""
    import threading
    from studio.rooms.speech_worker import Latest, listen
    latest = Latest()
    reader = threading.Thread(target=listen, args=(BytesIO(b""), latest), daemon=True)      # an input already at its end
    reader.start(); reader.join(5)
    done = []
    waiter = threading.Thread(target=lambda: done.append(latest.take()), daemon=True)
    waiter.start(); waiter.join(5)
    assert not reader.is_alive() and not waiter.is_alive() and done == [None]
    latest = Latest()
    latest.put((3, b"window")); latest.end()
    assert latest.take() == (3, b"window") and latest.take() is None                         # the last window is still used


def test_a_slow_computer_keeps_the_last_words_before_a_pause():
    from studio.rooms.speech_worker import Latest
    latest = Latest()
    for packet in ((1, b"a"), (1, b"ab"), (1, None), (1, b"c"), (1, b"cd")):
        latest.put(packet)
    assert [latest.take() for _ in range(3)] == [(1, b"ab"), (1, None), (1, b"cd")]
    latest.put((1, b"a")); latest.put((1, None)); latest.put((2, b"new"))
    assert latest.take() == (2, b"new")                                     # the person moved the strip


def test_whisper_takes_over_when_moonshine_loads_but_cannot_run(monkeypatch):
    from studio.rooms import speech_worker
    def broken():
        def words(sound): raise RuntimeError("this processor cannot run it")
        return words
    monkeypatch.setattr(speech_worker, "moonshine", broken)
    monkeypatch.setattr(speech_worker, "whisper", lambda: lambda sound: "whisper")
    assert speech_worker.recognizer(None)(None) == "whisper"
