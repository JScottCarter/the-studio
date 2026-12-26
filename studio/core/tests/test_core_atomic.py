"""SPDX-License-Identifier: GPL-3.0-or-later"""
import json
import os
import shutil
import tempfile

from studio.core import atomic


def _folder():
    return tempfile.mkdtemp(prefix="atomic_", dir=os.environ.get("STUDIO_TEST_TMP"))


def test_first_write_makes_the_file_and_no_bak():
    d = _folder()
    try:
        p = os.path.join(d, "project.json")
        atomic.write_json(p, {"schema": 1, "name": "Gettysburg Address"})
        assert atomic.read_json(p) == {"schema": 1, "name": "Gettysburg Address"}
        assert sorted(os.listdir(d)) == ["project.json"]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_second_write_keeps_the_copy_before_as_bak():
    d = _folder()
    try:
        p = os.path.join(d, "project.json")
        atomic.write_json(p, {"n": 1}); atomic.write_json(p, {"n": 2}); atomic.write_json(p, {"n": 3})
        assert atomic.read_json(p) == {"n": 3}
        assert atomic.read_json(p + ".bak") == {"n": 2}
        assert sorted(os.listdir(d)) == ["project.json", "project.json.bak"]          # no .tmp left behind
    finally: shutil.rmtree(d, ignore_errors=True)


def test_json_form_is_utf8_no_bom_two_spaces_newline_at_end():
    d = _folder()
    try:
        p = os.path.join(d, "s.json")
        atomic.write_json(p, {"name": "Señora Åse", "a": [1]})
        raw = open(p, "rb").read()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert raw.decode("utf-8") == '{\n  "name": "Señora Åse",\n  "a": [\n    1\n  ]\n}\n'
        assert b"\r" not in raw
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_failed_write_leaves_the_old_file_whole():
    d = _folder()
    try:
        p = os.path.join(d, "project.json")
        atomic.write_json(p, {"n": 1})
        try:
            atomic.write_json(p, {"bad": object()})               # cannot be turned into JSON
            assert False, "should have raised"
        except TypeError:
            pass
        assert atomic.read_json(p) == {"n": 1}
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_cut_off_write_is_not_seen_and_is_cleaned():
    d = _folder()
    try:
        p = os.path.join(d, "project.json")
        atomic.write_json(p, {"n": 1})
        with open(p + ".tmp", "w") as f: f.write('{"n": 2, "half')       # the power went here
        assert atomic.read_json(p) == {"n": 1}
        atomic.clean_leftovers(p)
        assert sorted(os.listdir(d)) == ["project.json"]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_read_falls_back_to_bak_when_the_file_is_broken_or_gone():
    d = _folder()
    try:
        p = os.path.join(d, "project.json")
        assert atomic.read_json_or_bak(p, {"new": True}) == ({"new": True}, "default")
        atomic.write_json(p, {"n": 1}); atomic.write_json(p, {"n": 2})
        assert atomic.read_json_or_bak(p) == ({"n": 2}, "file")
        with open(p, "w") as f: f.write("{broken")
        assert atomic.read_json_or_bak(p) == ({"n": 1}, "bak")
        try:
            atomic.read_json(p); assert False, "a broken file must raise"
        except ValueError:
            pass
        os.remove(p)
        assert atomic.read_json_or_bak(p) == ({"n": 1}, "bak")
        assert atomic.read_json(p, "none") == "none"
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_bom_from_another_program_is_read():
    d = _folder()
    try:
        p = os.path.join(d, "old.json")
        with open(p, "wb") as f: f.write(b"\xef\xbb\xbf" + json.dumps({"ai": "off"}).encode())
        assert atomic.read_json(p) == {"ai": "off"}
    finally: shutil.rmtree(d, ignore_errors=True)


def test_text_and_bytes_and_no_bak_when_asked():
    d = _folder()
    try:
        p = os.path.join(d, "a.txt")
        atomic.write_text(p, "one\r\ntwo\n"); atomic.write_text(p, "three", keep_bak=False)
        assert open(p, "rb").read() == b"three"
        assert not os.path.exists(p + ".bak")
        atomic.write_bytes(p, b"\x00\x01")
        assert open(p + ".bak", "rb").read() == b"three"
    finally: shutil.rmtree(d, ignore_errors=True)


def test_copy_file_swaps_in_a_whole_copy():
    d = _folder()
    try:
        src, dst = os.path.join(d, "video.mp4"), os.path.join(d, "YouTube - My video.mp4")
        with open(src, "wb") as f: f.write(b"x" * 100000)
        with open(dst, "wb") as f: f.write(b"old")
        atomic.copy_file(src, dst)
        assert open(dst, "rb").read() == b"x" * 100000
        assert open(src, "rb").read() == b"x" * 100000
        assert sorted(os.listdir(d)) == ["YouTube - My video.mp4", "video.mp4"]
    finally: shutil.rmtree(d, ignore_errors=True)
