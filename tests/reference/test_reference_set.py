"""The reference set is listed, and what is on this computer matches the list. SPDX-License-Identifier: GPL-3.0-or-later

MANIFEST.json lists every reference take and golden result. The media is outside the repository (refmedia.py says
where it is looked for). The tests that need a media file are SKIPPED when it is not there, with the reason, so
this file passes on a build machine that has no media.
"""
import importlib.util
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


refmedia = _load("reference_refmedia", "refmedia.py")
compare = _load("reference_compare_for_set", "compare.py")
HEX = re.compile(r"[0-9a-f]{64}")


def test_the_manifest_lists_each_take_with_what_a_test_needs():
    m = refmedia.manifest()
    assert m["manifest"] == 1 and isinstance(m["takes"], list) and m["media_root"]["variable"] == "STUDIO_REFERENCE_MEDIA"
    names = [t["name"] for t in m["takes"]]
    assert len(names) == len(set(names))
    for t in m["takes"]:
        for key in ("name", "what_for", "folder", "take", "sha256", "bytes", "seconds", "frame_rate", "picture", "cleared_for_shipping"):
            assert key in t, "%s has no %s" % (t.get("name"), key)
        assert HEX.fullmatch(t["sha256"]) and t["bytes"] > 0 and t["seconds"] > 0 and len(t["what_for"]) > 40
        for path in [t["take"], t["folder"]] + ([t["script"]["file"]] if t.get("script") else []):
            assert not os.path.isabs(path) and ":" not in path and "\\" not in path, path


def test_the_manifest_lists_each_golden_with_its_command_and_verdict():
    m = refmedia.manifest()
    takes = {t["name"] for t in m["takes"]}
    for g in m["goldens"]:
        assert g["take"] in takes
        for key in ("name", "what_for", "edit_folder", "record_folder", "in_git", "transcript", "engine_commit", "flags", "date", "seconds", "exit_code", "check", "video"):
            assert key in g, "%s has no %s" % (g.get("name"), key)
        assert g["check"]["verdict"] in ("PASS", "FAIL") and HEX.fullmatch(g["video"]["sha256"])
        assert os.path.isfile(os.path.join(os.path.dirname(HERE), *g["transcript"].split("/")[1:])), g["transcript"]


def test_nothing_in_the_manifest_names_a_persons_folder_and_no_media_is_in_the_repository():
    text = open(refmedia.MANIFEST, encoding="utf-8").read()
    assert not re.search(r"(?i)[A-Z]:[\\/]+Users[\\/]", text) and not re.search(r"(?i)/(Users|home)/[a-z]", text)
    big = []
    for folder, _, files in os.walk(os.path.dirname(HERE)):
        if os.sep + "_tmp" in folder: continue
        for f in files:
            p = os.path.join(folder, f)
            if f.lower().endswith((".mp4", ".mov", ".mkv", ".wav", ".blend", ".m4v", ".avi", ".webm")) or os.path.getsize(p) > 2_000_000: big.append(p)
    assert not big, "media belongs in the reference media folder, not under tests/: %s" % big


def test_the_golden_kept_in_git_is_whole_and_matches_the_manifest():
    for g in refmedia.manifest()["goldens"]:
        folder = os.path.join(HERE, "golden", g["name"])
        assert os.path.isdir(folder), folder
        rep = compare.compare(folder, folder)
        assert rep["verdict"] == compare.SAME, compare.text(rep)
        for name in os.listdir(folder):
            text = open(os.path.join(folder, name), encoding="utf-8").read()
            assert not re.search(r"(?i)[A-Z]:[\\/]+Users[\\/]", text), name
            if name.endswith("_QA.json"):
                qa = json.loads(text)
                assert qa["fails"] == g["check"]["fails"] and qa["warns"] == g["check"]["warns"]
                assert (g["check"]["verdict"] == "PASS") == (qa["fails"] == 0)
                assert abs(qa["snd"]["lufs"] - g["video"]["loudness_lufs"]) < 0.01
            if name.endswith("_edit.json"):
                assert len(json.loads(text)["shots"]) == g["video"]["shots"]


def test_each_reference_take_on_this_computer_is_the_file_the_manifest_names():
    for t in refmedia.manifest()["takes"]:
        take = refmedia.need(t["take"])                               # skipped when the media is not here
        assert os.path.getsize(take) == t["bytes"], take
        assert refmedia.sha256(take) == t["sha256"], "%s is not the file the manifest lists" % take
        if t.get("script"):
            assert refmedia.sha256(refmedia.need(t["script"]["file"])) == t["script"]["sha256"]


def test_each_golden_on_this_computer_is_whole_and_agrees_with_the_copy_in_git():
    for g in refmedia.manifest()["goldens"]:
        edit = refmedia.need(g["edit_folder"])                        # skipped when the media is not here
        video = refmedia.need(g["video"]["file"])
        assert os.path.getsize(video) == g["video"]["bytes"] and refmedia.sha256(video) == g["video"]["sha256"]
        rep = compare.compare(os.path.join(HERE, "golden", g["name"]), edit)
        assert rep["verdict"] == compare.SAME, compare.text(rep)
        record = refmedia.need(g["record_folder"])
        for name in ("command.txt", "environment.json", "stdout.txt", "stderr.txt", "both.txt", "files.json", "run.json"):
            assert os.path.isfile(os.path.join(record, name)), name
        run = json.load(open(os.path.join(record, "run.json"), encoding="utf-8"))
        assert run["exit_code"] == g["exit_code"] and abs(run["seconds"] - g["seconds"]) < 0.11
        assert run["command"][-len(g["flags"]):] == g["flags"]


def test_a_missing_media_file_is_a_skip_with_the_reason_not_a_failure():
    import unittest
    try:
        refmedia.need("takes/there_is_no_such_take/nothing.mp4")
    except unittest.SkipTest as e:
        assert "reference media not here" in str(e) and "STUDIO_REFERENCE_MEDIA" in str(e)
    else:
        raise AssertionError("need() must skip when the file is not there")
