"""The podcast maker (edit_podcast.py, podcast_sound.py, pause_trim.py), on a made-up voice whose words are known.
SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

import test_true_timing as base      # puts the engine's folder on the path
from test_render_joins import level, talk
import edit_podcast as ep
import pause_trim as pt
import podcast_sound as ps

FS = ps.FS
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg required")
KEEP = {"on": True, "sentence": .65, "comma": .40, "hesitation": .20}


def word(text, t0, t1): return {"w": text, "t0": t0, "t1": t1}


class Still:
    """stands in for align_words.Quiet: silent wherever no word is, except in `noises`"""
    def __init__(self, *noises): self.noises = noises

    def runs(self, a, b):
        out = [[a, b]]
        for n0, n1 in self.noises: out = [q for r0, r1 in out for q in ([r0, min(r1, n0)], [max(r0, n1), r1]) if q[1] > q[0]]
        return out


# ---- pauses
@pytest.mark.parametrize("text, left", [("end.", .65), ("end?\u201d", .65), ("then,", .40), ("then", .20)])
def test_a_pause_is_shortened_by_what_it_follows(text, left):
    cuts = pt.shorten(pt.find_pauses([word(text, 0, 1), word("next", 3, 4)], Still(), 0, 5), KEEP)
    assert len(cuts) == 1 and 2 - (cuts[0][1] - cuts[0][0]) == pytest.approx(left)
    assert cuts[0][0] >= 1 + pt.EDGE and cuts[0][1] <= 3 - pt.EDGE


def test_a_pause_is_never_made_longer_and_a_near_one_is_left_alone():
    for gap in (.1, .3, .7, .74):
        assert not pt.shorten(pt.find_pauses([word("end.", 0, 1), word("next", 1 + gap, 4)], Still(), 0, 5), KEEP)


def test_a_sound_inside_a_pause_stays():
    """a cough, or a word nobody recognised"""
    cuts = pt.shorten(pt.find_pauses([word("end.", 0, 1), word("next", 9, 10)], Still((4, 5)), 0, 10), KEEP)
    assert len(cuts) == 2 and all(c[1] <= 4 or c[0] >= 5 for c in cuts)


def test_what_is_kept_has_no_overlaps_whatever_is_cut():
    keep = pt.kept(1, 10, [(2, 4), (3, 5), (0, 1.5), (9, 12), (7, 7)])
    assert keep == [[1.5, 2], [5, 9]]


# ---- the script
def test_slips_against_a_script(tmp_path):
    (tmp_path / "s.txt").write_text("# One\nThe quick brown fox jumps {smile} over the lazy dog.\n## Two\nIt ran to the battlefield.", encoding="utf-8")
    script, heads = pt.read_script(str(tmp_path / "s.txt"))
    assert heads == [("One", 0), ("Two", 9)] and "{smile}" not in script
    said = [word(w, n, n + .8) for n, w in enumerate("the quick brown fox um jumps over a lazy dog it ran to the battle field".split())]
    share, pairs, other = pt.compare(said, script)
    slips = pt.find_slips([], said, script, other)
    assert share > .8 and [s["text"] for s in slips] == ["heard \u201cum\u201d, which is not in the script", "heard \u201ca\u201d where the script says \u201cthe\u201d"]
    assert slips[0]["start"] == 4 and 4.8 <= slips[0]["end"] <= 5 and slips[1]["end"] is None
    assert pt.spell(said, script, pairs)[9]["w"] == "dog."


def test_a_word_with_no_length_is_not_offered_for_cutting():
    said = [word("ago", 0, 1), word("when", 1, 1.05), word("our", 1, 1.4)]
    _, _, other = pt.compare(said, ["ago", "our"])
    assert [s["end"] for s in pt.find_slips([], said, ["ago", "our"], other)] == [None]


# ---- sound
def test_joins_keep_the_length_and_make_no_click():
    x = talk([(.5, 1.5), (2.5, 3.5)], 4)[0].astype(np.float32); keep = [[.2, 1.7], [2.3, 3.8]]
    y = ps.join(x, FS, keep)
    assert len(y) == 3 * FS and np.abs(np.diff(y)).max() <= np.abs(np.diff(x)).max() * 1.05
    assert np.array_equal(y[:FS], x[int(.2 * FS):int(.2 * FS) + FS])
    whole = ps.join(x, FS, [[0, 4]]); assert np.array_equal(whole, x)
    assert len(ps.join(x, FS, [[0, 1], [1.001, 1.003], [3.9, 4]])) == round(1.102 * FS)


def test_the_gap_sounds_like_the_room():
    x = talk([(1, 2)], 4)[0].astype(np.float32); r = ps.room(x, [[0, 1], [2, 4]], 3 * FS)
    assert len(r) == 3 * FS and abs(level(r) - level(x[:FS])) < 1.5
    assert ps.room(x, [[1, 1.2]], FS) is None and not ps.between(None, None, 10).any()


@pytest.mark.parametrize("has, asked, got", [(100, (20, 5, 8), (20, 5, 8)), (25, (20, 5, 8), (12, 5, 8)), (15, (20, 5, 8), (6, 5, 4)), (4, (20, 5, 8), (4, 0, 0)), (1, (20, 5, 8), None)])
def test_a_short_piece_of_music(has, asked, got): assert ps.plan_piece(has, *asked) == got


def test_quiet_music_comes_up_only_in_a_real_pause():
    points = ps.duck([(1, 2), (2.5, 4), (8, 9)], 0, 10, 6)
    c = 20 * np.log10(ps.curve(points, 10 * FS)); at = lambda t: c[int(t * FS)]
    assert at(2.2) == pytest.approx(0, abs=.01) and at(6) == pytest.approx(6, abs=.05)
    assert all(abs(at(t)) < .01 for t in (1.0, 1.5, 3.9, 8.0, 8.9))


def test_a_long_gain_curve_has_no_steps_where_its_blocks_meet():
    n = 45 * FS; c = ps.curve([(0, 0), (n, -20)], n)
    assert np.allclose(c, np.interp(np.arange(n), np.arange(n // ps.STEP + 2) * ps.STEP, ps.gain(np.interp(np.arange(n // ps.STEP + 2) * ps.STEP, [0, n], [0, -20]))), atol=1e-6)


def test_file_names():
    assert ep.file_name('A: "b"/c?') == "A b c" and ep.file_name("con") == "con_" and ep.file_name(" .. ") == "podcast"


# ---- the whole way
WORDS = ["One", "two", "three.", "Four", "five", "six.", "Seven", "eight", "nine.", "Ten"]


def recording(folder, name, starts, seconds=30, room=ps.gain(-60)):
    spans = [(t, t + .7) for t in starts]
    ps.write_wav(str(folder / name), talk(spans, seconds, room)[0].astype(np.float32))
    return [word(w, *s) for w, s in zip(WORDS * 5, spans)]


@pytest.fixture
def project(tmp_path, monkeypatch):
    ep.warnings.clear(); (tmp_path / "takes").mkdir()
    heard = {"a.wav": recording(tmp_path / "takes", "a.wav", [2, 3, 4, 8, 9, 10, 14, 15, 16, 20]),
             "b.wav": recording(tmp_path / "takes", "b.wav", [3, 4, 5, 6, 7, 8, 9, 10, 11, 12])}
    t = np.arange(40 * FS) / FS; tune = .1 * np.sin(2 * np.pi * 440 * t)
    ps.write_wav(str(tmp_path / "tune.wav"), np.stack([tune, tune], 1).astype(np.float32))

    def listen(self): self.words, self.repeats = [dict(w) for w in heard[self.name]], [{"t0": 14.0, "t1": 16.0, "text": "seven eight", "kind": "restart", "sure": .95}] if self.name == "a.wav" else []
    monkeypatch.setattr(ep.Take, "listen", listen)
    return tmp_path


def make(project, **more):
    r = dict({"parts": [{"take": "takes/a.wav"}, {"take": "takes/b.wav"}], "clean": False, "title": "My talk", "target": None}, **more)
    out = project / "podcast" / "v001"
    return ep.make(r, str(project), str(out), str(project / "podcast" / "_work"), None, "stem"), out


@needs_ffmpeg
def test_voice_only(project):
    d, out = make(project)
    assert d["check"]["ok"], d["check"]
    assert d["channels"] == 1 and abs(d["check"]["lufs"] + 16) < .2 and d["check"]["true_peak"] <= -1 and not d["warnings"]
    a, b = d["parts"]
    assert a["from"] == pytest.approx(1.7) and a["to"] == pytest.approx(21.3) and b["at"] == pytest.approx(a["until"] + .6, abs=.001)
    assert d["pauses"]["count"] >= 3 and d["pauses"]["seconds"] == pytest.approx(19.6 - (a["until"] - a["at"]) + 10.6 - (b["until"] - b["at"]), abs=.1)
    assert all(any(k0 <= t and t + .7 <= k1 for k0, k1 in a["keep"]) for t in [2, 3, 4, 8, 9, 10, 14, 15, 16, 20])          # no word is cut
    assert d["slips"] == [dict(d["slips"][0], part=1, start=14.0, end=16.0, kind="restart", sure=True, cut=False)]
    assert [c["title"] for c in d["chapters"]] == ["Part 1", "Part 2"] and d["chapters"][1]["seconds"] == pytest.approx(b["at"], abs=.001)
    assert json.loads((out / "podcast.json").read_text("utf-8"))["files"]["mp3"] == "My talk.mp3" and all((out / f).is_file() for f in d["files"].values() if f)
    assert (out / d["files"]["text"]).read_text("utf-8").split("\n\n")[1].startswith("One two three.")


@needs_ffmpeg
def test_the_words_in_the_captions_are_where_they_are_heard(project):
    d, out = make(project); y = ps.read(shutil.which("ffmpeg"), str(out / "My talk.wav"))
    for line in [x for x in (out / d["files"]["srt"]).read_text("utf-8").splitlines() if " --> " in x]:
        h, m, s = line.split(" --> ")[0].replace(",", ".").split(":"); t = int((int(h) * 3600 + int(m) * 60 + float(s)) * FS)
        assert level(y[t + 2400:t + 7200]) > level(y[t - 4800:t - 1200]) + 20, line


@needs_ffmpeg
def test_music_a_cut_and_the_persons_own_chapters(project):
    d, _ = make(project, parts=[{"take": "takes/a.wav", "cuts": [[14.0, 16.0]]}, {"take": "takes/b.wav"}], m4a=True, bed={"file": "tune.wav"},
                music=[{"file": "tune.wav", "place": 0, "length": 8, "under_after": 4}, {"file": "tune.wav", "place": 2, "length": 8, "under_before": 3}, {"file": "gone.wav", "place": 1}],
                chapters=[{"title": "Hello", "part": 1, "at": None}, {"title": "Later", "part": 1, "at": 20.0}, {"title": "Same", "part": 1, "at": 20.1}, {"title": "B", "part": 2, "at": None}])
    assert d["check"]["ok"], d["check"]
    a, b = d["parts"]
    assert d["channels"] == 2 and a["at"] == pytest.approx(8 - ps.BACK_IN, abs=2.1) and d["seconds"] > b["until"] + 7
    assert d["slips"][0]["cut"] and d["slips"][0]["at"] is None and not any(k0 < 15 < k1 for k0, k1 in a["keep"])
    assert [c["title"] for c in d["chapters"]] == ["Hello", "Later", "B"] and d["chapters"][0]["seconds"] == 0
    assert any("gone.wav" in w for w in d["warnings"]) and any("Same" in w for w in d["warnings"])


@needs_ffmpeg
def test_a_noisy_room_loses_no_words(project, monkeypatch):
    starts = [2, 3, 4, 8, 9, 10, 14, 15, 16, 20]; recording(project / "takes", "a.wav", starts, room=ps.gain(-30))
    d, _ = make(project, parts=[{"take": "takes/a.wav"}])
    assert all(any(k0 <= t and t + .7 <= k1 for k0, k1 in d["parts"][0]["keep"]) for t in starts)


@needs_ffmpeg
@pytest.mark.parametrize("part, says", [({"take": "takes/none.wav"}, "not there any more"), ({"take": "takes/silent.wav"}, "no sound"),
                                        ({"take": "takes/a.wav", "cuts": [[0, 30]]}, "nothing is left")])
def test_a_refusal_is_one_sentence(project, part, says):
    ps.write_wav(str(project / "takes" / "silent.wav"), np.zeros(5 * FS, np.float32))
    with pytest.raises(SystemExit, match="PODCAST .*" + says): make(project, parts=[part])
    assert not (project / "podcast" / "v001" / "podcast.json").exists()


@needs_ffmpeg
def test_only_this_podcasts_voices_are_kept(project):
    work = project / "podcast" / "_work"; work.mkdir(parents=True)
    old, other = work / ("voice_" + "0" * 20 + ".npy"), work / "voice_of_mine.npy"
    for f in (old, other): f.write_bytes(b"x")
    make(project)
    assert not old.exists() and other.exists() and len(list(work.glob("voice_*.npy"))) == 3


def test_the_options_of_earlier_versions(tmp_path):
    run = subprocess.run([sys.executable, ep.__file__, "--seg", str(tmp_path / "no.mp4") + "@3.5-", "--sort", "--deep-clean", "--no-trim", "--no-blend", "--music", "m.mp3",
                          "--music-under-at", "9", "--bed", "b.mp3", "--bed-parts", "1", "--target", "7-9", "--script", "s.txt", "--profile", "v.json", "--lufs", "-16"],
                         capture_output=True, text=True, cwd=tmp_path)
    assert run.returncode == 1 and run.stderr.strip() == "PODCAST this recording is not there any more: no.mp4."


# ---- found by the review
@needs_ffmpeg
def test_a_failed_clean_up_is_said_and_tried_again(project, monkeypatch):
    calls = []
    def fails(self, x, *_): calls.append(1); ep.warn("The voice in %s could not be cleaned up, so it is used as recorded, at an even loudness." % self.name)
    monkeypatch.setattr(ep.Take, "clean", fails)
    for _ in range(2):
        ep.warnings.clear(); d, _ = make(project, parts=[{"take": "takes/b.wav"}], clean=True)
        assert len(d["warnings"]) == 1
    assert len(calls) == 2


@needs_ffmpeg
def test_words_nobody_recognised_at_an_end_are_pointed_out(project, monkeypatch):
    starts = [3, 4, 5, 6, 7, 8, 9]; heard = recording(project / "takes", "b.wav", starts)[2:4]
    def listen(self): self.words, self.repeats = heard, []
    monkeypatch.setattr(ep.Take, "listen", listen); d, _ = make(project, parts=[{"take": "takes/b.wav"}])
    assert len(d["warnings"]) == 2 and "just before the first word" in d["warnings"][0] and "after the last word" in d["warnings"][1]


@needs_ffmpeg
def test_quiet_music_is_never_longer_than_the_voice_it_is_under(project):
    short = [{"take": "takes/a.wav", "start": 1.5, "end": 5.0}, {"take": "takes/b.wav"}]
    d, _ = make(project, parts=short, music=[{"file": "tune.wav", "place": 0, "length": 8, "under_after": 30}, {"file": "tune.wav", "place": 1, "length": 8, "under_before": 30},
                                             {"file": "tune.wav", "place": 2, "length": 3}])
    a, b = d["parts"]
    assert b["at"] - a["until"] < 8 and 2 < d["seconds"] - b["until"] < 4 and not d["warnings"]
    d, _ = make(project, parts=short[:1], music=[{"file": "tune.wav", "place": 0, "length": 8, "under_after": 30}])
    assert d["seconds"] == pytest.approx(d["parts"][0]["until"], abs=.05)


@needs_ffmpeg
def test_an_m4a_whose_first_chapter_comes_later(project):
    d, _ = make(project, m4a=True, chapters=[{"title": "Later", "part": 1, "at": 9.0}])
    assert d["check"]["ok"], d["check"]
    assert [c["title"] for c in d["chapters"]] == ["Later"] and "peak" not in d["check"]


@needs_ffmpeg
def test_chapters_from_headings(project):
    (project / "s.txt").write_text("# My episode\n## Beginning\nOne two three. {a note\nover two lines} Four five six.\n# Not read\nWords that nobody said at all.\n# End\nSeven eight nine. Ten", encoding="utf-8")
    d, _ = make(project, parts=[{"take": "takes/a.wav", "script": "s.txt"}])
    assert [c["title"] for c in d["chapters"]] == ["Beginning", "End"] and not [s for s in d["slips"] if "note" in s["text"]]


@needs_ffmpeg
def test_a_countdown_stays_out(project):
    d, _ = make(project, parts=[{"take": "takes/a.wav", "text_starts": 1.95}])
    assert d["parts"][0]["from"] == 1.95


def test_one_side_without_a_silence_does_not_swell():
    r = np.ones(1000, np.float32); assert np.array_equal(ps.between(None, r, 1000), r) and np.array_equal(ps.between(r, None, 1000), r)


@needs_ffmpeg
def test_the_second_microphone_beside_the_take(project, monkeypatch):
    import voice_blend
    seen = []
    monkeypatch.setattr(ep, "TRACKER", None)                                    # by hand, without the Studio beside it
    monkeypatch.setattr(voice_blend, "blend", lambda x, y, sr: (seen.append(len(y)), (x, {"ok": True}))[1])
    shutil.copy(project / "takes" / "a.wav", project / "takes" / "a.voice_second.wav")
    make(project, parts=[{"take": "takes/a.wav"}]); assert seen == [30 * FS]
    make(project, parts=[{"take": "takes/a.wav"}], blend=False); assert len(seen) == 1


@needs_ffmpeg
@pytest.mark.parametrize("refuse", [False, True])
def test_a_second_microphone_that_cannot_be_used_is_said_and_the_podcast_is_made(project, monkeypatch, refuse):
    import voice_blend
    seen = []

    def blend(x, y, sr):
        seen.append(1)
        if not refuse: raise MemoryError
        return x, {"ok": False, "why": "it hears the room"}
    monkeypatch.setattr(ep, "TRACKER", None)                                    # by hand, without the Studio beside it
    monkeypatch.setattr(voice_blend, "blend", blend)
    shutil.copy(project / "takes" / "a.wav", project / "takes" / "a.voice_second.wav")
    d, _ = make(project, parts=[{"take": "takes/a.wav"}])
    assert any(("it hears the room" if refuse else "too little memory") in x for x in d["warnings"])
    again, _ = make(project, parts=[{"take": "takes/a.wav"}])
    assert len(seen) == (1 if refuse else 2)                                    # kept, but for a lack of memory it is tried again
    assert any("second microphone is left out" in x for x in again["warnings"])


@needs_ffmpeg
@pytest.mark.parametrize("mode, used", [("default", True), ("raw", False)])
def test_a_sound_checks_settings_are_used_only_for_the_sound_they_were_made_for(project, monkeypatch, mode, used):
    seen = []
    monkeypatch.setattr(ep.Take, "clean", lambda self, x, chosen, *_: (seen.append(chosen), x)[1])
    file = project / "takes" / "a.voice.json"; file.write_text(json.dumps({"mode": mode, "profile": {"noise": 6}}))
    make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    assert seen == [str(file) if used else None]


def with_a_raw_track(project, monkeypatch, fits=True, second=False):
    """a.wav as Windows made it, dull; beside it what the microphone heard, begun 0.4 s earlier. -> what clean() was given"""
    from scipy.signal import butter, sosfiltfilt
    n = 30 * FS; rng = np.random.default_rng(4); t = np.arange(n) / FS
    loud = np.interp(t, np.arange(0, 31, .13), rng.uniform(0, 1, len(np.arange(0, 31, .13))) ** 2) * (np.sin(t * 1.7) > -.6)
    heard = (rng.normal(0, .08, n) * loud + rng.normal(0, 1e-4, n)).astype(np.float32)
    dull = sosfiltfilt(butter(4, 3000, fs=FS, output="sos"), heard).astype(np.float32)
    ps.write_wav(str(project / "takes" / "a.wav"), dull)
    early = np.concatenate([np.zeros(int(.4 * FS), np.float32), heard if fits else rng.normal(0, .05, n).astype(np.float32)]) * .5
    ps.write_wav(str(project / "takes" / "a.voice_raw.wav"), early)
    kept = {"mode": "raw", "mic": "M", "profile": {"noise": 6}}
    if second:
        ps.write_wav(str(project / "takes" / "a.voice_second.wav"), early); kept["blend"] = {"profile": {"noise": 7}, "info": {"cross": 6000}}
    (project / "takes" / "a.voice.json").write_text(json.dumps(kept))
    seen = []
    monkeypatch.setattr(ep.Take, "clean", lambda self, x, chosen, blended, *_: (seen.append((x, chosen and ep.read_json(chosen)["profile"], blended)), x)[1])
    return heard, dull, seen


def alike(x, y, kind="lowpass"):
    """below 2 kHz, where a part of a sample does not matter; or above 5 kHz, how the loudness goes"""
    from scipy.signal import butter, sosfiltfilt
    x, y = (sosfiltfilt(butter(4, 2000 if kind == "lowpass" else 5000, kind, fs=FS, output="sos"), v)[FS:-FS] for v in (x, y))
    if kind == "highpass": x, y = (np.abs(v[:len(v) // 4800 * 4800]).reshape(-1, 4800).mean(1) for v in (x, y))
    return float(np.corrcoef(x, y)[0, 1]) if x.max() > 1e-3 else 0.0


@needs_ffmpeg
def test_the_microphones_raw_track_is_the_voice(project, monkeypatch):
    heard, dull, seen = with_a_raw_track(project, monkeypatch)
    d, _ = make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    x, profile, blended = seen[0]
    assert len(x) == len(dull) and alike(x, heard) > .98 and alike(x, heard, "highpass") > .98 and alike(dull, heard, "highpass") == 0 and profile == {"noise": 6} and not blended and not any("lined up" in w or "cleaned" in w for w in d["warnings"])
    make(project, parts=[{"take": "takes/a.wav"}], clean=True); assert len(seen) == 1                         # kept for next time
    make(project, parts=[{"take": "takes/a.wav"}], clean=False); assert len(seen) == 1                        # as recorded: the take's own sound
    assert not [f for f in os.listdir(project / "podcast" / "_work") if f.startswith(("clean", "track"))]


@needs_ffmpeg
def test_a_raw_track_of_something_else_is_said_and_not_used(project, monkeypatch):
    _, dull, seen = with_a_raw_track(project, monkeypatch, fits=False)
    d, _ = make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    assert alike(seen[0][0], dull) > .999 and seen[0][1] is None and any("could not be lined up" in w for w in d["warnings"])


@needs_ffmpeg
def test_raw_track_and_second_microphone_use_the_settings_for_both(project, monkeypatch):
    _, dull, seen = with_a_raw_track(project, monkeypatch, second=True)
    d, _ = make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    x, profile, blended = seen[0]
    assert len(x) == len(dull) and (profile, blended) in (({"noise": 7}, True), ({"noise": 6}, False))
    assert blended or any("second microphone is left out" in w for w in d["warnings"])
    make(project, parts=[{"take": "takes/a.wav"}], clean=True, blend=False); assert seen[1][1:] == ({"noise": 6}, False)


@needs_ffmpeg
@pytest.mark.parametrize("text", ["[1]", '{"mode": "raw", "profile": {"noise": 6}, "blend": {"info": ["x"]}}', '{"mode": "raw", "profile": {"noise": 6}, "blend": {"info": {"cross": "abc"}}}'])
def test_a_damaged_settings_file_does_not_stop_a_podcast(project, monkeypatch, text):
    _, _, seen = with_a_raw_track(project, monkeypatch, second=True)
    (project / "takes" / "a.voice.json").write_text(text)
    d, _ = make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    assert len(seen) == 1 and not any("could not be lined up with" in w for w in d["warnings"])


@needs_ffmpeg
def test_a_raw_track_that_is_not_there_is_said_each_time(project, monkeypatch):
    _, _, seen = with_a_raw_track(project, monkeypatch); os.remove(project / "takes" / "a.voice_raw.wav")
    for _ in range(2):
        d, _ = make(project, parts=[{"take": "takes/a.wav"}], clean=True)
        assert sum("is missing for a.wav" in w for w in d["warnings"]) == 1
    assert len(seen) == 1 and seen[0][1] is None


@needs_ffmpeg
def test_a_tool_that_stops_is_tried_again_and_the_raw_track_is_not_lost_with_the_second(project, monkeypatch):
    _, _, seen = with_a_raw_track(project, monkeypatch, second=True)
    real, asked = ep.Take.lined_up, []

    def once(self, plain, air, cross):
        asked.append((bool(plain), bool(air)))
        return (self.raw, {}) if plain and air and len(asked) == 1 else real(self, plain, air, cross)
    monkeypatch.setattr(ep.Take, "lined_up", once)
    d, _ = make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    assert asked == [(True, True), (True, False)] and seen[0][1:] == ({"noise": 6}, False) and any("second microphone is left out" in w for w in d["warnings"])
    make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    assert asked[2:] == [(True, True)] and len(seen) == 2


@needs_ffmpeg
def test_a_dull_microphone_gets_the_second_one_from_where_it_stops(project, monkeypatch):
    _, _, seen = with_a_raw_track(project, monkeypatch, second=True); os.remove(project / "takes" / "a.voice.json")
    asked, real = [], ep.Take.lined_up
    monkeypatch.setattr(ep.Take, "lined_up", lambda self, plain, air, cross: (asked.append(cross), real(self, plain, air, cross))[1])
    make(project, parts=[{"take": "takes/a.wav"}], clean=True)
    assert len(asked) == 1 and asked[0] < 5000 and len(seen) == 1
