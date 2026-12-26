"""SPDX-License-Identifier: GPL-3.0-or-later"""
import hashlib
import os
import shutil
import stat
import tempfile
import zipfile

from studio.setup import download, unpack, verify


def _folder():
    return tempfile.mkdtemp(prefix="vu_", dir=os.environ.get("STUDIO_TEST_TMP"))


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh: fh.write(data)
    return path


def _zip(path, entries):
    """entries: [(name, bytes)] or ZipInfo objects with bytes."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries: zf.writestr(name, data)
    return path


def _all_files(folder):
    out = []
    for base, _, names in os.walk(folder):
        out += [os.path.relpath(os.path.join(base, n), folder).replace(os.sep, "/") for n in names]
    return sorted(out)


# ---- verify

def test_a_right_hash_passes_and_the_file_stays():
    d = _folder()
    try:
        p = _write(os.path.join(d, "a.bin"), b"hello pack")
        good = hashlib.sha256(b"hello pack").hexdigest()
        assert verify.sha256_of(p) == good
        assert verify.check_file(p, size=10, sha256=good) == (True, "")
        assert verify.require(p, os.path.join(d, "aside"), 10, good) == p
        assert os.listdir(d) == ["a.bin"]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_wrong_hash_is_refused_and_the_file_is_moved_aside_not_deleted():
    d = _folder()
    try:
        aside = os.path.join(d, "aside")
        for round_ in (1, 2):
            p = _write(os.path.join(d, "a.bin"), b"not what was promised %d" % round_)
            try:
                verify.require(p, aside, sha256=hashlib.sha256(b"what was promised").hexdigest())
                assert False, "a wrong hash must be refused"
            except verify.WrongHash as e:
                assert "does not match its check value" in e.sentence and "set aside" in e.sentence
                assert os.path.dirname(e.set_aside) == aside and os.path.isfile(e.set_aside)
            assert not os.path.exists(p)
        kept = sorted(os.listdir(aside))
        assert len(kept) == 2                                    # the second bad file did not replace the first
        assert {open(os.path.join(aside, k), "rb").read() for k in kept} == {b"not what was promised 1", b"not what was promised 2"}
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_wrong_size_is_caught_before_any_hashing():
    d = _folder()
    try:
        p = _write(os.path.join(d, "a.bin"), b"12345")
        ok, why = verify.check_file(p, size=6, sha256="0" * 64)
        assert not ok and "wrong size" in why
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_file_with_no_check_value_is_never_accepted():
    d = _folder()
    try:
        p = _write(os.path.join(d, "a.bin"), b"12345")
        ok, why = verify.check_file(p, size=5)
        assert not ok and "no check value" in why
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_small_text_file_can_be_checked_by_its_git_id():
    d = _folder()
    try:
        p = _write(os.path.join(d, "config.json"), b"hello")
        assert verify.git_sha1_of(p) == "b6fc4c620b67d95f953a5c1c1230aaab5db5a1b0"      # what `git hash-object` gives "hello"
        assert verify.check_file(p, git_sha1="b6fc4c620b67d95f953a5c1c1230aaab5db5a1b0")[0]
        assert not verify.check_file(p, git_sha1="0" * 40)[0]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_checking_can_be_stopped():
    d = _folder()
    try:
        p = _write(os.path.join(d, "a.bin"), b"x" * (3 * verify.CHUNK))
        try:
            verify.check_file(p, sha256="0" * 64, progress=lambda done, total: False)
            assert False
        except verify.Stopped: pass
        assert os.path.isfile(p)
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_folder_can_be_set_aside_too():
    d = _folder()
    try:
        _write(os.path.join(d, "site", "pkg", "x.py"), b"x = 1")
        moved = verify.set_aside(os.path.join(d, "site"), os.path.join(d, "aside"))
        assert not os.path.exists(os.path.join(d, "site")) and os.path.isfile(os.path.join(moved, "pkg", "x.py"))
        assert verify.set_aside(os.path.join(d, "site"), os.path.join(d, "aside")) == ""       # nothing there: nothing done
    finally: shutil.rmtree(d, ignore_errors=True)


# ---- unpack

def test_a_zip_unpacks_without_its_top_folder_and_gives_a_receipt():
    d = _folder()
    try:
        z = _zip(os.path.join(d, "b.zip"), [("blender-x/blender.exe", b"program"), ("blender-x/5.2/scripts/a.py", b"a = 1"),
                                            ("blender-x/5.2/", b"")])
        out = os.path.join(d, "out")
        receipt = unpack.unzip(z, out, strip=1, free_bytes=10 ** 12)
        assert _all_files(out) == ["5.2/scripts/a.py", "blender.exe"]
        assert sorted(receipt) == [("5.2/scripts/a.py", 5, hashlib.sha256(b"a = 1").hexdigest()),
                                   ("blender.exe", 7, hashlib.sha256(b"program").hexdigest())]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_any_path_that_would_land_outside_is_refused_and_nothing_at_all_is_written():
    d = _folder()
    try:
        bad_names = ["../evil.txt", "ok/../../evil.txt", "/evil.txt", "C:/evil.txt", "..\\evil.txt", "ok\\..\\..\\evil.txt",
                     "ok/./../evil.txt", "evil.txt:stream", "ok/evil.txt.", "ok/trailing /evil.txt"]
        for i, bad in enumerate(bad_names):
            work = os.path.join(d, "case%d" % i)
            os.makedirs(os.path.join(work, "in"))
            z = _zip(os.path.join(work, "in", "a.zip"), [("good/first.txt", b"fine"), (bad, b"evil")])
            out = os.path.join(work, "out", "target")
            try:
                unpack.unzip(z, out, free_bytes=10 ** 12)
                assert False, "%r should have been refused" % bad
            except unpack.UnsafeArchive as e:
                assert "none of it was unpacked" in e.sentence, bad
            assert _all_files(work) == ["in/a.zip"], "%r wrote something: %s" % (bad, _all_files(work))
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_link_inside_an_archive_is_refused():
    d = _folder()
    try:
        z = os.path.join(d, "a.zip")
        with zipfile.ZipFile(z, "w") as zf:
            info = zipfile.ZipInfo("lib/link")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "../../outside")
        try:
            unpack.unzip(z, os.path.join(d, "out"), free_bytes=10 ** 12)
            assert False
        except unpack.UnsafeArchive as e:
            assert "is a link" in e.detail
        assert not os.path.exists(os.path.join(d, "out"))
    finally: shutil.rmtree(d, ignore_errors=True)


def test_an_archive_with_two_top_folders_is_refused_when_one_was_to_be_dropped():
    d = _folder()
    try:
        z = _zip(os.path.join(d, "a.zip"), [("one/a.txt", b"a"), ("two/b.txt", b"b")])
        try:
            unpack.unzip(z, os.path.join(d, "out"), strip=1, free_bytes=10 ** 12)
            assert False
        except unpack.UnsafeArchive as e:
            assert "not laid out the way it was expected" in e.sentence
        assert not os.path.exists(os.path.join(d, "out"))
    finally: shutil.rmtree(d, ignore_errors=True)


def test_two_names_that_differ_only_in_capitals_are_refused():
    d = _folder()
    try:
        z = _zip(os.path.join(d, "a.zip"), [("pkg/Run.py", b"a"), ("pkg/run.py", b"b")])
        try:
            unpack.unzip(z, os.path.join(d, "out"), free_bytes=10 ** 12)
            assert False
        except unpack.UnsafeArchive as e:
            assert "the same file twice" in e.sentence
    finally: shutil.rmtree(d, ignore_errors=True)


def test_no_room_to_unpack_is_said_before_a_byte_is_written():
    d = _folder()
    try:
        z = _zip(os.path.join(d, "a.zip"), [("big.bin", b"\0" * 2_000_000)])
        try:
            unpack.unzip(z, os.path.join(d, "out"), free_bytes=1_000_000, reserve=0)
            assert False
        except download.NoSpace as e:
            assert "not enough room" in e.sentence
        assert not os.path.exists(os.path.join(d, "out"))
    finally: shutil.rmtree(d, ignore_errors=True)


def test_unzip_never_writes_over_a_file_that_is_there():
    d = _folder()
    try:
        z = _zip(os.path.join(d, "a.zip"), [("a.txt", b"new")])
        _write(os.path.join(d, "out", "a.txt"), b"old")
        try:
            unpack.unzip(z, os.path.join(d, "out"), free_bytes=10 ** 12)
            assert False
        except FileExistsError: pass
        assert open(os.path.join(d, "out", "a.txt"), "rb").read() == b"old"
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_wheel_puts_its_purelib_and_platlib_at_the_top():
    d = _folder()
    try:
        z = _zip(os.path.join(d, "thing-1.0-py3-none-any.whl"), [
            ("thing/__init__.py", b"v = 1"), ("thing-1.0.dist-info/METADATA", b"Name: thing"),
            ("thing-1.0.data/purelib/extra/__init__.py", b"e = 1"), ("thing-1.0.data/platlib/fast.pyd", b"\0\1"),
            ("thing-1.0.data/scripts/thing-run", b"#!python")])
        out = os.path.join(d, "site")
        unpack.unzip(z, out, wheel=True, free_bytes=10 ** 12)
        assert _all_files(out) == ["extra/__init__.py", "fast.pyd", "thing-1.0.data/scripts/thing-run",
                                   "thing-1.0.dist-info/METADATA", "thing/__init__.py"]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_files_for_building_against_pytorch_are_left_out_and_everything_that_runs_stays():
    d = _folder()
    try:
        names = ["torch/__init__.py", "torch/lib/torch_cpu.dll", "torch/lib/torch_cpu.lib", "torch/lib/dnnl.LIB",
                 "torch/include/ATen/ATen.h", "torch/_C.cp313-win_amd64.pyd", "torch/utils/include.py", "numpy/_core/lib/npymath.lib"]
        z = _zip(os.path.join(d, "torch-2.8.0-cp313-cp313-win_amd64.whl"), [(n, b"1234") for n in names])
        kept = sorted(["torch/__init__.py", "torch/lib/torch_cpu.dll", "torch/_C.cp313-win_amd64.pyd", "torch/utils/include.py",
                       "numpy/_core/lib/npymath.lib"])
        out = os.path.join(d, "site")
        receipt = unpack.unzip(z, out, wheel=True, free_bytes=download.RESERVE + 4 * len(kept))     # room for these alone
        assert _all_files(out) == kept == sorted(name for name, _, _ in receipt)
        bad = _zip(os.path.join(d, "bad.whl"), [("torch/include/../../../evil.h", b"x")])
        try: unpack.unzip(bad, os.path.join(d, "bad"), wheel=True, free_bytes=10 ** 12); assert False
        except unpack.UnsafeArchive: pass                                  # one that is left out is still looked at
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_very_long_path_unpacks_on_windows():
    d = _folder()
    try:
        deep = "/".join(["a_folder_name_of_thirty_chars_xx"] * 9) + "/file.h"          # about 300 characters by itself
        z = _zip(os.path.join(d, "a.zip"), [(deep, b"deep")])
        receipt = unpack.unzip(z, os.path.join(d, "out"), free_bytes=10 ** 12)
        assert receipt == [(deep, 4, hashlib.sha256(b"deep").hexdigest())]
        placed = verify.long_path(os.path.join(d, "out", *deep.split("/")))
        assert verify.check_file(placed, 4, hashlib.sha256(b"deep").hexdigest()) == (True, "")
        verify.set_aside(verify.long_path(os.path.join(d, "out")), verify.long_path(os.path.join(d, "aside")))
    finally: shutil.rmtree(verify.long_path(d), ignore_errors=True)


def test_a_mac_disk_image_is_only_opened_on_a_mac():
    import sys
    if sys.platform == "darwin":
        import unittest
        raise unittest.SkipTest("on a Mac this would open a real disk image; it has never been run")
    try:
        unpack.copy_from_dmg("x.dmg", "Blender.app", "nowhere", run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran a program")))
        assert False
    except unpack.UnsafeArchive as e:
        assert "only be opened on a Mac" in e.sentence
