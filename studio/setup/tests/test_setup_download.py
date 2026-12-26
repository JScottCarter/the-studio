"""SPDX-License-Identifier: GPL-3.0-or-later

Every download here is from a server this file starts on 127.0.0.1, serving bytes made up here."""
import os
import shutil
import tempfile

from studio.setup import download
from studio.setup.tests import serving

BODY = bytes((i * 7 + i // 251) % 256 for i in range(200_000))        # 200 KB that does not repeat simply


def _folder():
    return tempfile.mkdtemp(prefix="dl_", dir=os.environ.get("STUDIO_TEST_TMP"))


def _read(path):
    with open(path, "rb") as fh: return fh.read()


def test_a_whole_file_arrives_and_no_part_is_left():
    d = _folder()
    try:
        with serving.Server({"/a.bin": BODY}) as s:
            seen = []
            out = download.fetch(s.url("/a.bin"), os.path.join(d, "a.bin"), size=len(BODY), chunk=4096,
                                 progress=lambda done, total: seen.append((done, total)))
        assert _read(out) == BODY
        assert os.listdir(d) == ["a.bin"]
        assert seen[-1] == (len(BODY), len(BODY)) and all(t == len(BODY) for _, t in seen)
        assert [a for a, _ in seen] == sorted(a for a, _ in seen)                 # it only ever goes up
    finally: shutil.rmtree(d, ignore_errors=True)


def test_stopped_at_40_percent_keeps_the_part_and_the_next_fetch_asks_only_for_the_rest():
    d = _folder()
    try:
        dest = os.path.join(d, "a.bin")
        with serving.Server({"/a.bin": BODY}) as s:
            stop_at = len(BODY) * 40 // 100
            try:
                download.fetch(s.url("/a.bin"), dest, size=len(BODY), chunk=4096, progress=lambda done, total: done < stop_at)
                assert False, "it should have stopped"
            except download.Stopped: pass
            assert not os.path.exists(dest)                                       # only a whole file gets the real name
            kept = os.path.getsize(dest + ".part")
            assert stop_at <= kept < stop_at + 4096
            assert _read(dest + ".part") == BODY[:kept]
            download.fetch(s.url("/a.bin"), dest, size=len(BODY), chunk=4096)
            assert s.log == [("/a.bin", ""), ("/a.bin", "bytes=%d-" % kept)]
        assert _read(dest) == BODY
        assert os.listdir(d) == ["a.bin"]
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_server_that_drops_the_line_is_tried_again_from_where_it_got_to():
    d = _folder()
    try:
        dest, waited = os.path.join(d, "a.bin"), []
        with serving.Server({"/a.bin": BODY}) as s:
            s.drop["/a.bin"] = [80_000, 50_000]                                   # two cuts, then it behaves
            download.fetch(s.url("/a.bin"), dest, size=len(BODY), chunk=4096, sleep=waited.append)
            assert [r for _, r in s.log] == ["", "bytes=80000-", "bytes=130000-"]
        assert _read(dest) == BODY
        assert waited == [1, 1]                           # bytes came each time, so the wait did not grow
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_line_that_never_gives_a_byte_ends_with_a_sentence_after_the_waits():
    d = _folder()
    try:
        waited = []
        with serving.Server({"/a.bin": BODY}) as s:
            s.drop["/a.bin"] = [0] * 50
            try:
                download.fetch(s.url("/a.bin"), os.path.join(d, "a.bin"), size=len(BODY), sleep=waited.append)
                assert False, "it should have given up"
            except download.DownloadError as e:
                assert "kept failing" in e.sentence and "Check the internet connection" in e.sentence
        assert waited == [1, 2, 5, 10, 20, 30]
        assert "a.bin" not in os.listdir(d)
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_busy_server_is_tried_again_and_not_found_is_not():
    d = _folder()
    try:
        waited = []
        with serving.Server({"/a.bin": BODY}) as s:
            s.answers["/a.bin"] = [503, 503]
            download.fetch(s.url("/a.bin"), os.path.join(d, "a.bin"), size=len(BODY), sleep=waited.append)
            assert waited == [1, 2] and len(s.log) == 3
            try:
                download.fetch(s.url("/nothing.bin"), os.path.join(d, "n.bin"), sleep=waited.append)
                assert False
            except download.DownloadError as e:
                assert "was not found" in e.sentence
            assert waited == [1, 2] and len(s.log) == 4                           # asked once, not again
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_server_that_ignores_range_starts_clean_and_the_old_part_is_set_aside():
    d = _folder()
    try:
        dest, aside = os.path.join(d, "a.bin"), os.path.join(d, "aside")
        with open(dest + ".part", "wb") as fh: fh.write(BODY[:70_000])
        with serving.Server({"/a.bin": BODY}) as s:
            s.ranges = False
            download.fetch(s.url("/a.bin"), dest, size=len(BODY), aside_dir=aside)
        assert _read(dest) == BODY
        moved = os.listdir(aside)
        assert len(moved) == 1 and moved[0].startswith("a.bin.part.") and os.path.getsize(os.path.join(aside, moved[0])) == 70_000
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_part_that_is_already_whole_needs_no_request():
    d = _folder()
    try:
        dest = os.path.join(d, "a.bin")
        with open(dest + ".part", "wb") as fh: fh.write(BODY)
        with serving.Server({"/a.bin": BODY}) as s:
            download.fetch(s.url("/a.bin"), dest, size=len(BODY))
            assert s.log == []
        assert _read(dest) == BODY
    finally: shutil.rmtree(d, ignore_errors=True)


def test_a_file_of_another_size_than_expected_is_not_downloaded():
    d = _folder()
    try:
        with serving.Server({"/a.bin": BODY}) as s:
            try:
                download.fetch(s.url("/a.bin"), os.path.join(d, "a.bin"), size=len(BODY) + 5)
                assert False
            except download.DownloadError as e:
                assert "not the size that was expected" in e.sentence
        assert "a.bin" not in os.listdir(d)
    finally: shutil.rmtree(d, ignore_errors=True)


def test_no_space_is_said_in_a_plain_sentence_before_anything_is_fetched():
    try:
        download.need_space(3_400_000_000, "anywhere", free_bytes=1_200_000_000)
        assert False
    except download.NoSpace as e:
        assert e.sentence == ("There is not enough room on this disk. This needs about 3.9 GB and 1.2 GB is free. "
                              "Free up 2.7 GB and try again. Nothing was downloaded.")
    assert download.need_space(1000, "anywhere", free_bytes=10 ** 12) == 10 ** 12


def test_free_space_can_be_asked_of_a_folder_that_is_not_made_yet():
    d = _folder()
    try: assert download.free_space(os.path.join(d, "not", "made", "yet")) > 0
    finally: shutil.rmtree(d, ignore_errors=True)


def test_an_address_that_is_not_secure_is_refused_without_a_request():
    d = _folder()
    try:
        for bad in ("http://example.com/a.bin", "ftp://127.0.0.1/a.bin", "file:///C:/a.bin"):
            try:
                download.fetch(bad, os.path.join(d, "a.bin"))
                assert False, bad
            except download.DownloadError as e:
                assert "not a secure one" in e.sentence
        assert os.listdir(d) == []
    finally: shutil.rmtree(d, ignore_errors=True)


def test_sizes_are_said_the_way_download_pages_say_them():
    assert download.size_words(3_461_390_892) == "3.5 GB"
    assert download.size_words(405_839_452) == "406 MB"
    assert download.size_words(950) == "1 KB"
