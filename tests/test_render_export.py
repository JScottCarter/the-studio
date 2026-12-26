"""export_timeline.py --program: the one file each program opens, what it holds and what it says is lost. All media here is
made by the tests. The programs themselves are not run; the Shotcut project is rendered when melt is here.
SPDX-License-Identifier: GPL-3.0-or-later"""
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree

import pytest

import test_true_timing as base

MAIN = Fraction(30000, 1001)
TOOL = base.ENGINE / "export_timeline.py"
HARD = "Mésa #1, 50% off"                   # what breaks a link that is not written the way its program reads it
FILE = {"resolve": "clip_16x9.xml", "premiere": "clip_16x9.xml", "finalcut": "clip_16x9.fcpxml", "kdenlive": "clip_16x9.otio", "shotcut": "clip_16x9.mlt", "other": "clip_16x9.edl"}


def video(path, rate, seconds, code=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    base._run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=320x180:rate={rate}:duration={seconds}", *(["-timecode", code] if code else []),
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path])
    return str(path)


def sound(path, seconds):
    base._run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=300:r=48000:duration={seconds}", "-ac", "1", path]); return str(path)


def account(folder, code=None, **more):
    """main 0-60, main again 60-90 out of a 6-frame dissolve, camera 2 at 25 a second 90-120, a pickup 120-150; fade out at the end"""
    build = folder / "edit/_build"; build.mkdir(parents=True)
    take, cam2, again = [video(folder / HARD / d / "clip.mp4", r, 6, code) for d, r in (("a", str(MAIN)), ("b", "25"), ("c", str(MAIN)))]
    part = lambda k, kind, src, start, n, rec, rate=MAIN, **m: dict({"id": "p%03d" % k, "kind": kind, "src": src, "graded": None, "in": start, "n": n, "rec": rec, "src_fps": float(rate),
                                                                     "frames": int(6 * rate), "size": "wide", "scale": 1.0, "cx": 160.0, "cy": 90.0, "W": 320, "H": 180, "soft": None, "color": None}, **m)
    parts = [part(0, "take", take, 0, 60, 0), part(1, "take", take, 80, 30, 60), part(2, "cam2", cam2, 100, 30, 90, 25, scale=1.5, cy=80.0, color={"gain": [1.1, 1.0, .9], "gamma": 1.0}), part(3, "pick", again, 30, 30, 120)]
    parts[1]["soft"] = {k: parts[0][k] for k in ("src", "graded", "src_fps", "scale", "cx", "cy", "W", "H")} | {"n": 6, "in": 60}
    S = {"version": 2, "shape": "16x9", "rate": [30000, 1001], "fps": float(MAIN), "frame": [320, 180], "total_frames": 150, "parts": parts, "segs": [], "soft": [],
         "voice": sound(build / "v.wav", 5.005), "voice_raw": sound(build / "r.wav", 5.005), "captions": {"cues": [{"t0": .5, "t1": 2.0, "lines": ["One line,", "and another."], "take": 1.0}], "burned": False},
         "vignette": None, "fade_out": 15}
    (build / "clip_16x9_segs.json").write_text(json.dumps(dict(S, **more)), encoding="utf-8")
    return folder / "edit"


def export(edit, program, *more):
    r = subprocess.run([sys.executable, "-B", str(TOOL), str(edit), "--program", program, *more], capture_output=True, text=True, encoding="utf-8",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.strip().splitlines(); assert lines[-1].startswith("EXPORT file ")
    return Path(lines[-1][12:]), [x[12:] for x in lines if x.startswith("EXPORT note ")]


@pytest.fixture(scope="module")
def edit(tmp_path_factory): return account(tmp_path_factory.mktemp("export") / HARD)


@pytest.mark.parametrize("program", list(FILE))
def test_one_right_file_with_its_sound_and_captions(edit, program):
    file, notes = export(edit, program)
    assert file == edit / "handoff" / program / FILE[program] and file.is_file()
    beside = {p.name for p in file.parent.iterdir()}
    assert {"clip_16x9_voice_mastered.wav", "clip_16x9_voice_raw.wav", "clip_16x9.srt", "READ ME.txt"} <= beside and "clips" not in beside
    assert "00:00:00,500 --> 00:00:02,000\nOne line,\nand another." in (file.parent / "clip_16x9.srt").read_text(encoding="utf-8")
    readme = (file.parent / "READ ME.txt").read_text(encoding="utf-8")
    assert notes and all(n in readme and chr(0x2014) not in n for n in notes) and "audacity" not in (readme + TOOL.read_text(encoding="utf-8")).lower()
    assert any("color change made on camera 2" in n for n in notes) == (program != "shotcut")
    assert any("framing" in n for n in notes) == (program in ("kdenlive", "other"))


def links(file):
    """every file named in it, as the program that reads it finds it"""
    text = file.read_text(encoding="utf-8")
    if file.suffix == ".xml": return [unquote(urlparse(e.text).path) for e in ElementTree.fromstring(text).iter("pathurl")]
    if file.suffix == ".fcpxml": return [str(file.parent / unquote(urlparse(e.get("src")).path)) for e in ElementTree.fromstring(text).iter("media-rep")]
    if file.suffix == ".mlt": return [str(file.parent / e.text) for e in ElementTree.fromstring(text).iter("property") if e.get("name") == "resource" and e.text != "0"]
    return [str(file.parent / x) for x in re.findall(r'"target_url": "(.*)"', text)]


@pytest.mark.skipif(sys.platform == "win32", reason="the links hold a drive letter there")
@pytest.mark.parametrize("program", ["resolve", "finalcut", "kdenlive", "shotcut"])
def test_links_hold_through_spaces_and_signs_and_copies_go_along(edit, program, tmp_path):
    file, _ = export(edit, program)
    found = links(file); assert len(set(found)) >= 4 and all(os.path.isfile(f) for f in found), found
    file, _ = export(edit, program, "--copy-clips"); clips = sorted((file.parent / "clips").iterdir())
    assert [c.name for c in clips] == ["clip 2.mp4", "clip 3.mp4", "clip.mp4"]          # three recordings of one name
    again, _ = export(edit, program, "--copy-clips"); twins = sorted((again.parent / "clips").iterdir())
    assert again.parent != file.parent and [os.path.samefile(a, b) for a, b in zip(clips, twins)] == [True] * 3       # a second hand-off, and no room taken
    if program != "resolve":                                                             # its format holds full paths only
        moved = shutil.copytree(file.parent, tmp_path / "else where") / file.name
        assert all(os.path.isfile(f) and str(tmp_path) in os.path.abspath(f) for f in links(moved))
    shutil.rmtree(file.parent / "clips")


def test_final_cut_7_xml_overlaps_the_dissolve_and_fades_out(edit):
    file, _ = export(edit, "premiere"); track = ElementTree.parse(file).getroot().find("sequence/media/video/track")
    val = lambda e, k: int(e.find(k).text)
    assert [e.tag for e in track] == ["clipitem", "transitionitem"] + ["clipitem"] * 3 + ["transitionitem"]
    clips, (mix, end) = track.findall("clipitem"), track.findall("transitionitem")
    assert (val(mix, "start"), val(mix, "end"), mix.find("alignment").text) == (60, 66, "start") and (val(end, "start"), val(end, "end")) == (135, 150)
    assert [(val(c, "start"), val(c, "end"), val(c, "in"), val(c, "out")) for c in clips] == [(0, -1, 0, 66), (-1, 90, 80, 110), (90, 120, 120, 150), (120, -1, 30, 60)]
    sounds = [c for c in ElementTree.parse(file).iter("clipitem") if c.get("id").startswith("voice")]
    assert [c.find("enabled").text for c in sounds] == ["TRUE", "FALSE"]


def test_final_cut_pro_gets_the_same_frames_half_each_side(edit):
    file, notes = export(edit, "finalcut"); root = ElementTree.parse(file).getroot(); spine = root.find(".//spine")
    at = lambda v: 0 if v == "0s" else Fraction(v.rstrip("s")) * MAIN
    row = [(e.tag, at(e.get("offset")), at(e.get("start", "0s")), at(e.get("duration"))) for e in spine]
    assert row == [("asset-clip", 0, 0, 63), ("transition", 60, 0, 6), ("asset-clip", 63, 83, 27), ("asset-clip", 90, 120, 30), ("asset-clip", 120, 30, 30), ("transition", 135, 0, 15)]
    ids = {e.get("id") for e in root.iter() if e.get("id")}; assert all(e.get("ref") in ids for e in root.iter("asset-clip"))
    close = spine[3].find("adjust-transform"); assert close.get("scale") == "1.50000 1.50000" and float(close.get("position").split()[1]) == pytest.approx(-10 * 1.5 / 180 * 100, abs=1e-3)
    assert [(e.get("enabled"), e.get("lane")) for e in spine[0].iter("asset-clip") if e.get("lane")] == [(None, "-1"), ("0", "-2")]
    assert any("has not been tried in Final Cut Pro" in n for n in notes)


def test_kdenlive_and_the_edit_list_carry_the_dissolve(edit):
    file, _ = export(edit, "kdenlive"); row = json.loads(file.read_text(encoding="utf-8"))["tracks"]["children"][0]["children"]
    assert [x["OTIO_SCHEMA"] for x in row] == ["Clip.1", "Transition.1"] + ["Clip.1"] * 3 and row[1]["out_offset"]["value"] == 6 and row[1]["in_offset"]["value"] == 0
    assert not any(x["media_reference"]["target_url"].startswith("file:") for x in row if "media_reference" in x)
    text = export(edit, "other")[0].read_text(encoding="utf-8")
    assert re.search(r"^002  AX +V +C +00:00:02:00 00:00:02:00 00:00:02:00 00:00:02:00\n002  AX +V +D    006 00:00:02:20 00:00:03:20 00:00:02:00 00:00:03:00$", text, re.M)


def test_a_camera_that_does_not_count_from_zero(tmp_path):
    """Kdenlive and Final Cut Pro take a clip's start in the camera's own time code; without it every shot is out of the file."""
    e = account(tmp_path, code="01:00:00:00")
    clip = json.loads(export(e, "kdenlive")[0].read_text(encoding="utf-8"))["tracks"]["children"][0]["children"][0]
    hour = 3600 * 30
    assert clip["source_range"]["start_time"]["value"] == clip["media_reference"]["available_range"]["start_time"]["value"] == hour
    root = ElementTree.parse(export(e, "finalcut")[0]).getroot()
    assert Fraction(root.find(".//asset").get("start").rstrip("s")) * MAIN == hour == Fraction(root.find(".//spine")[0].get("start").rstrip("s")) * MAIN
    assert "01:00:00:00 01:00:02:00 00:00:00:00 00:00:02:00" in export(e, "other")[0].read_text(encoding="utf-8")
    assert ElementTree.parse(export(e, "resolve")[0]).getroot().find(".//clipitem/file/timecode/frame").text == str(hour)


def test_what_is_gone_is_said_and_never_copied(tmp_path):
    e = account(tmp_path); (tmp_path / HARD / "c/clip.mp4").unlink()
    assert any("is not where it was" in n for n in export(e, "shotcut")[1])
    r = subprocess.run([sys.executable, "-B", str(TOOL), str(e), "--program", "shotcut", "--copy-clips"], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    assert r.returncode and "cannot be copied" in r.stderr


def test_the_shotcut_project_plays_the_edit(edit, tmp_path):
    file, _ = export(edit, "shotcut", "--copy-clips"); root = ElementTree.parse(file).getroot()
    prop = lambda e, k: next((p.text for p in e.findall("property") if p.get("name") == k), None)
    last = root.findall("tractor")[-1]; marks = last.find("properties[@name='shotcut:markers']")
    assert root.get("producer") == last.get("id") and prop(last, "shotcut") == "1"
    assert [(prop(m, "text"), prop(m, "start")) for m in marks] == [("Dissolve", "00:00:02.002"), ("Camera 2", "00:00:03.003"), ("Pickup", "00:00:04.004")]
    row = next(p for p in root.findall("playlist") if prop(p, "shotcut:video")); assert sum(int(e.get("out")) - int(e.get("in")) + 1 for e in row.findall("entry")) == 150
    melt = os.environ.get("TAKEEDITOR_MELT") or shutil.which("melt")
    if not melt: pytest.skip("melt is not here: the project was read, not played")
    out = tmp_path / "o.mp4"
    subprocess.run([melt, file.name, "-consumer", f"avformat:{out}", "vcodec=libx264", "preset=ultrafast", "acodec=aac", "real_time=-1"], cwd=file.parent, capture_output=True, timeout=300)
    assert base._run(["ffprobe", "-v", "error", "-select_streams", "v", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", out]).strip().strip(",") == "150"


def test_without_a_program_the_three_files_as_before(edit):
    r = subprocess.run([sys.executable, "-B", str(TOOL), str(edit)], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    assert r.returncode == 0 and re.search(r"^EXPORT 4 shots, 5\.0 s -> ", r.stdout, re.M)
    assert {"clip_16x9.xml", "clip_16x9.otio", "clip_16x9.edl", "clip_16x9.srt", "READ ME.txt"} <= {p.name for p in (edit / "handoff").iterdir()}


@pytest.mark.parametrize("program", ["shotcut", "other", None])
def test_a_second_hand_off_leaves_the_first_as_it_is(tmp_path, program):
    """The file handed off is the project the person saves into, and the voice is worked on beside it."""
    e = account(tmp_path); (e / "clip_16x9.blend").write_bytes(b"as made"); run = lambda: subprocess.run([sys.executable, "-B", str(TOOL), str(e), *(["--program", program] if program else [])],
                                                                                                       capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    assert run().returncode == 0; first = e / "handoff" / (program or ""); mine = [p for p in first.iterdir() if p.is_file()]; assert len(mine) >= 4
    for p in mine: p.write_bytes(b"my own work")
    S = json.loads((e / "_build/clip_16x9_segs.json").read_text(encoding="utf-8")); S["voice"] = str(first / "clip_16x9_voice_raw.wav")      # the voice in use lies in that very folder
    (e / "_build/clip_16x9_segs.json").write_text(json.dumps(S), encoding="utf-8"); r = run(); assert r.returncode == 0, r.stderr
    assert all(p.read_bytes() == b"my own work" for p in mine) and "EXPORT note The files from before are untouched" in r.stdout
    second = e / "handoff" / (program + " 2" if program else "2"); assert {p.name for p in mine} == {p.name for p in second.iterdir()}
    if program: assert r.stdout.strip().splitlines()[-1] == "EXPORT file " + str(second / FILE[program])
    assert run().returncode == 0 and (e / "handoff" / (program + " 3" if program else "3")).is_dir()


def test_the_studio_finds_the_second_hand_off(tmp_path):
    from studio.jobs.adapters.hand_off import HandOff
    e = account(tmp_path); export(e, "shotcut"); file, _ = export(e, "shotcut"); h = HandOff.__new__(HandOff); h.keep = lambda text: None
    h.line("EXPORT file " + str(file), "out"); assert Path(h.file) == file and file.parent.name == "shotcut 2" and file.is_file()


def test_a_rate_these_files_cannot_say_is_told(tmp_path):
    e = account(tmp_path, rate=[2983, 100])
    for program in FILE: assert any("29.830 frames a second" in n for n in export(e, program)[1]) == (program in ("resolve", "premiere", "other"))


def test_the_voice_is_described_as_it_is(tmp_path):
    """24 bit, stereo, 44100 and float too: Python's own reader stops at float."""
    e = account(tmp_path); base._run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=300:r=44100:duration=5.005", "-ac", "2", "-c:a", "pcm_f32le", e / "_build/v.wav"])
    said = ElementTree.parse(export(e, "premiere")[0]).getroot().find(".//file[@id='file-mastered']/media/audio")
    assert [said.find(k).text for k in ("samplecharacteristics/depth", "samplecharacteristics/samplerate", "channelcount")] == ["32", "44100", "2"]


def test_square_brackets_in_a_name(tmp_path):
    e = account(tmp_path / "talk [final]"); b = e / "_build"; (b / "clip_16x9_segs.json").rename(b / "talk [2]_16x9_segs.json")
    assert export(e, "other")[0].name == "talk [2]_16x9.edl" and export(e, "other", "--take", "talk [2]")[0].is_file()
