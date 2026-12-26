"""What is asked on Cuts and captions becomes one make_video. No window. SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import shutil
import wave
from threading import Event

import pytest

from studio.rooms import changes as ch, fixes_card, join_sound, voice_track

VERSION = {"options": {"shapes": ["16x9"], "look": "style:natural", "beauty": 20, "voice_cleanup": True, "voice_strength": "strong", "remove_echo": True, "pauses": "tighter", "fix": True,
                       "cuts": ["10.000-12.000"], "pickups": ["30-33=takes/b.mp4"], "caption_words": [{"t": 5.0, "lines": ["Old"]}],
                       "voice": "voice/a.wav"}}


def draft(options=None):
    return ch.Changes(options if options is not None else VERSION["options"])


def made(d, version=VERSION):
    return d.params(version, "takes/a.mp4", "teleprompter", "edit_v002")


def cut(a, b): return {"kind": "cut", "t0": a, "t1": b, "text": "words"}


def test_everything_is_collected_into_one_new_version():
    d = draft()
    assert d.problem() == "Nothing is changed yet."
    d.add(cut(20, 21)); d.add(cut(11.5, 13))
    d.add({"kind": "caption", "t": 5.02, "lines": ["New", "words"], "text": "New / words"})
    d.add({"kind": "pickup", "t0": 40, "t1": 42, "text": "a line", "file": "takes/c.mp4"})
    p = made(d)
    assert not d.problem()
    assert p["cuts"] == ["10.000-13.000", "20.000-21.000"]                     # one that touches an old cut grows it
    assert p["pickups"] == ["30-33=takes/b.mp4", "40.000-42.000=takes/c.mp4"]
    assert p["caption_words"] == [{"t": 5.02, "lines": ["New", "words"]}]      # the newest wording of the same caption
    assert (p["look"], p["beauty"], p["pauses"], p["fix"], p["voice_cleanup"], p["out"]) == ("style:natural", 20, "tighter", True, True, "edit_v002")
    assert (p["voice_strength"], p["remove_echo"]) == ("strong", True)
    assert "voice" not in p and d.drops_voice()                                # the old track no longer fits these cuts


def test_only_a_caption_keeps_the_finished_voice():
    d = draft(); d.add({"kind": "caption", "t": 9.0, "lines": ["x"], "text": "x"})
    assert made(d)["voice"] == "voice/a.wav" and not d.drops_voice()


def test_an_older_version_gets_no_settings_it_never_had():
    old = {"options": {"shapes": ["16x9"], "look": "none"}}
    d = ch.Changes(old["options"]); d.add(cut(1, 2))
    assert made(d, old) == {"take": "takes/a.mp4", "out": "edit_v002", "shapes": ["16x9"], "look": "none", "source": "teleprompter",
                            "cuts": ["1.000-2.000"]}
    d.pauses = "keep"
    assert made(d, old)["pauses"] == "keep"


def test_put_back_and_undo():
    d = draft(); back = {"kind": "back", "t0": 10.5, "t1": 11, "text": "w"}
    d.add(back)
    assert made(d)["cuts"] == ["10.000-10.500", "11.000-12.000"]
    d.remove(back)
    assert made(d)["cuts"] == ["10.000-12.000"] and d.problem()


def test_a_line_read_again_and_a_cut_do_not_fight():
    d = draft()
    with pytest.raises(ValueError, match="read again"): d.add(cut(32, 35))
    with pytest.raises(ValueError, match="cut already"): d.add({"kind": "pickup", "t0": 9, "t1": 11, "text": "x", "file": "takes/c.mp4"})
    assert not d.items


def test_a_line_read_again_before_can_be_taken_out_and_read_once_more():
    d = draft(); out = {"kind": "unpick", "t0": 30, "t1": 33, "text": "a line"}
    d.add(out)
    assert not d.problem() and "pickups" not in made(d) and d.drops_voice()
    new = {"kind": "pickup", "t0": 30.1, "t1": 33.1, "text": "a line", "file": "takes/c.mp4"}
    d.add(new)
    assert made(d)["pickups"] == ["30.100-33.100=takes/c.mp4"]
    with pytest.raises(ValueError, match="Undo that first"): d.remove(out)     # two readings of one line
    again = draft(); again.restore(json.loads(json.dumps(d.saved())), lambda f: True)
    assert made(again) == made(d)
    d.remove(new); d.remove(out)
    assert made(d)["pickups"] == ["30-33=takes/b.mp4"]


def test_a_voice_track_goes_alone():
    d = draft(); d.add({"kind": "voice", "file": "voice/b.wav", "text": "b.wav"})
    assert not d.problem() and made(d)["voice"] == "voice/b.wav"
    d.add(cut(1, 2))
    assert "fits only the cuts" in d.problem()


def test_the_draft_survives_a_restart_and_damage():
    d = draft(); d.add(cut(20, 21)); d.add({"kind": "pickup", "t0": 40, "t1": 42, "text": "a", "file": "takes/gone.mp4"}); d.pauses = "keep"
    kept = json.loads(json.dumps(d.saved()))
    kept["items"] += [None, {"kind": "cut", "t0": "x", "t1": 3, "text": ""}, {"kind": "caption", "t": 1, "lines": [3], "text": ""}, {"kind": "?"}]
    again = draft(); again.restore(kept, lambda f: "gone" not in f)
    assert [i["kind"] for i in again.items] == ["cut"] and again.pauses == "keep"
    for bad in (None, [], {"items": 3}, {"pauses": 7}): draft().restore(bad)
    assert ch.carried({"cuts": ["x", "3-2", 5, "1-2"], "pickups": ["1-2"], "caption_words": [{"t": 1}], "voice": 3}) == {"cuts": ["1-2"]}


def test_what_is_heard_around_a_cut():
    hear = join_sound.pieces
    assert hear(10, 12) == [(7, 10), (12, 15)]
    assert hear(10, 12, [(8, 9), (13, 14)]) == [(6, 8), (9, 10), (12, 13), (14, 16)]        # other cuts are left out too
    assert hear(10, 12, [(9, 11), (12, 15)]) == [(6, 9), (15, 18)]
    assert hear(1, 2, end=3) == [(0, 1), (2, 3)] and hear(0, 2) == [(2, 5)] and hear(0, 3, end=3) == []


def test_the_cut_is_joined_without_a_gap(tmp_path):
    if not shutil.which("ffmpeg"): pytest.skip("Need FFmpeg")
    import subprocess
    take, out = tmp_path / "a take.mp4", tmp_path / "join.wav"
    subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "sine=d=12", "-c:a", "aac", str(take)], check=True)
    assert join_sound.make(shutil.which("ffmpeg"), str(take), join_sound.pieces(5, 7, end=12), str(out), Event())
    with wave.open(str(out)) as f:
        assert abs(f.getnframes() / f.getframerate() - (6 - join_sound.BLEND)) < .03
        import array
        x = array.array("h", f.readframes(f.getnframes()))
    quiet = [max(map(abs, x[i:i + 480])) for i in range(4800, len(x) - 4800, 480)]
    assert min(quiet) > .5 * max(quiet)                                        # no hole where the two sides meet
    with pytest.raises(ValueError, match="could not be read"):
        (tmp_path / "bad.mp4").write_text("no video")
        join_sound.make(shutil.which("ffmpeg"), str(tmp_path / "bad.mp4"), [(0, 1)], str(tmp_path / "x.wav"), Event())
    with pytest.raises(ValueError, match="nothing left"): join_sound.make("ffmpeg", str(take), [], str(out), Event())


def test_the_list_of_fixes(tmp_path):
    assert fixes_card.read(tmp_path) is None                                    # an older version has none
    file = tmp_path / "fixes.json"
    file.write_text(json.dumps({"fixed": [{"text": "a jump", "t": 3.2}, {"code": "x"}, 5], "left": [{"text": "Dark.", "t": None, "why": "clouds"}]}))
    assert fixes_card.read(tmp_path) == {"fixed": [("A jump.", "", 3.2)], "left": [("Dark.", "Clouds.", None)], "yours": []}
    for bad in ("", "[]", '{"fixed": 3}', "{"):
        file.write_text(bad)
        with pytest.raises(ValueError, match="could not be read"): fixes_card.read(tmp_path)


def test_a_voice_file_is_copied_in(tmp_path):
    from studio.project.store import Project
    p = Project.create("Talk", str(tmp_path))
    source = tmp_path / "my é voice (final).WAV"; source.write_bytes(b"x" * 100)
    first, second = voice_track.bring_in(p, str(source)), voice_track.bring_in(p, str(source))
    assert first != second and first.startswith("voice/my _ voice") and first.endswith(".wav") and source.is_file()
    for name, data in (("a.txt", b"x" * 100), ("b.wav", b"")):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(ValueError): voice_track.bring_in(p, str(tmp_path / name))
    p.refresh()
    assert not p.edits() and not p.takes()


def test_a_changed_cut_keeps_the_picture_sliders():
    old = {"options": {"shapes": ["16x9"], "look": "saved:Mine", "look_version": 2, "look_settings": {"Contrast": 7}}}
    d = ch.Changes(old["options"]); d.add(cut(1, 2))
    p = made(d, old)
    assert (p["look_version"], p["look_settings"]) == (2, {"Contrast": 7})
