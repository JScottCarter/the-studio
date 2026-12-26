"""SPDX-License-Identifier: GPL-3.0-or-later

These tests read packaging/packs/packs.json. They fetch nothing."""
import copy

from studio.core import paths
from studio.core.fakes import fake_setup
from studio.setup import packs

GOOD = {"schema": 1, "packs": [{
    "name": "thing", "label": "A thing", "version": "1", "source": "somewhere", "needed_for": "tests",
    "builds": [{"machines": ["windows_cpu"], "target": "runtime/thing", "probe": ["a.txt"],
                "files": [{"name": "a.zip", "address": "https://example.org/a.zip", "size": 10, "sha256": "a" * 64, "unpack": "zip"}]}]}]}


def _refused(change):
    data = copy.deepcopy(GOOD)
    change(data["packs"][0])
    try: packs.parse(data)
    except packs.ManifestError as e: return str(e)
    return ""


def test_the_shipped_manifest_loads_and_has_the_packs_the_stand_in_names():
    m = packs.load()
    assert m.names() == ("engine_site", "model_whisper", "model_wav2vec2", "model_depth", "blender", "ffmpeg", "voice_tools", "voice_models",
                         "model_moonshine", "matte_model")
    assert set(m.names()) == set(fake_setup.PACK_NAMES)
    assert m.read_on == "2026-12-19"


def test_every_listed_file_has_a_secure_address_and_a_check_value_on_every_machine():
    m = packs.load()
    for p in m.packs:
        assert p.page and p.read_on, p.name
        for machine in packs.MACHINES:
            b = p.build_for(machine)
            if (p.name, machine) == ("ffmpeg", "mac_arm"): assert b is None; continue       # amendment 16: none for a Mac yet
            assert b is not None, "%s has no build for %s" % (p.name, machine)
            assert b.why_not() == [], (p.name, machine, b.why_not())
            for f in b.files:
                assert f.address.startswith("https://"), f.address
                assert f.size is not None and f.size > 0, f.name
                if f.size > 10_000_000: assert f.sha256, "a large file must have a SHA-256: %s" % f.name


def test_the_targets_are_the_folders_core_paths_gives():
    m, home = packs.load(), "C:\\Users\\someone"
    data = paths.data_dir("windows", {}, home)

    def full(pack):
        return data + "\\" + m.pack(pack).build_for("windows_cpu").target.replace("/", "\\")
    assert full("engine_site") == paths.engine_site_dir("windows", {}, home)
    assert full("blender") == paths.blender_dir(system="windows", env={}, home=home)
    assert full("blender") + "\\" + m.pack("blender").build_for("windows_cpu").probe[0] == paths.blender_binary(system="windows", env={}, home=home)
    assert full("model_whisper").startswith(paths.hf_home("windows", {}, home) + "\\hub\\models--openai--whisper-small.en")
    mac = paths.blender_dir(system="mac", env={}, home="/Users/someone")
    assert mac + "/" + m.pack("blender").build_for("mac_arm").probe[0] == paths.blender_binary(system="mac", env={}, home="/Users/someone")


def test_the_first_run_download_for_each_kind_of_machine():
    """The figures in README.md. If the manifest changes, change both."""
    m = packs.load()
    builds = {machine: [b for b in (p.build_for(machine) for p in m.packs) if b] for machine in packs.MACHINES}
    totals = {machine: sum(b.download_bytes()[0] for b in found) for machine, found in builds.items()}
    assert totals == {"windows_nvidia": 6_687_818_952, "windows_cpu": 3_845_785_018, "mac_arm": 3_101_188_221}
    assert all(b.download_bytes()[1] == 0 for found in builds.values() for b in found)


def test_ffmpeg_and_the_optional_parts_come_last_and_land_where_the_studio_looks_for_them():
    """Last: the first part that cannot be fetched ends the download, and a plain video needs neither."""
    m, home = packs.load(), "C:\\Users\\someone"
    build = m.pack("ffmpeg").build_for("windows_cpu")
    assert m.names()[-5:] == ("ffmpeg", *packs.OPTIONAL) and build is m.pack("ffmpeg").build_for("windows_nvidia")
    assert paths.data_dir("windows", {}, home) + "\\" + build.target.replace("/", "\\") == paths.ffmpeg_dir("windows", {}, home)
    assert build.probe == ("bin/ffmpeg.exe", "bin/ffprobe.exe")
    for name, folder in (("voice_tools", "onnx"), ("voice_models", "models")):
        voice = m.pack(name).build_for("windows_cpu")
        assert paths.data_dir("windows", {}, home) + "\\" + voice.target.replace("/", "\\") == paths.voice_tools_dir("windows", {}, home) + "\\" + folder
    assert m.pack("ffmpeg").version in build.files[0].name
    matte = m.pack("matte_model").build_for("windows_cpu")
    assert "\\".join([paths.data_dir("windows", {}, home), *matte.target.split("/"), *matte.probe]) == paths.matte_model("windows", {}, home)


def test_the_voice_follower_is_laid_out_as_the_hugging_face_cache_expects():
    """The worker looks for this folder under hf_home, and transformers finds the snapshot through refs/main."""
    m, home, commit = packs.load(), "C:\\Users\\someone", "f8e9dfd8c562c257c151a907b7b7f2fe8ff8511a"
    build = m.pack("model_moonshine").build_for("windows_cpu")
    assert all(m.pack("model_moonshine").build_for(machine) is build for machine in packs.MACHINES)
    assert paths.data_dir("windows", {}, home) + "\\" + build.target.replace("/", "\\") == \
        paths.hf_home("windows", {}, home) + "\\hub\\models--moonshine-ai--moonshine-streaming-tiny"
    assert build.write == ({"to": "refs/main", "text": commit},) and "refs/main" in build.probe
    assert len(build.files) == 8 and all(f.sha256 and f.to == "snapshots/%s/%s" % (commit, f.name) and "/resolve/%s/" % commit in f.address
                                         for f in build.files)


def test_blender_is_pinned_to_one_exact_5_2_version():
    b = packs.load().pack("blender")
    assert b.version.startswith("5.2.") and len(b.version.split(".")) == 3
    for machine in packs.MACHINES:
        assert all(b.version in f.name for f in b.build_for(machine).files)


def test_a_manifest_with_a_plain_http_address_is_refused():
    assert "must be https" in _refused(lambda p: p["builds"][0]["files"][0].update(address="http://example.org/a.zip"))
    assert _refused(lambda p: p["builds"][0]["files"][0].update(address="http://127.0.0.1:8000/a.zip")) == ""       # tests only


def test_a_manifest_with_a_bad_check_value_or_size_is_refused():
    assert "SHA-256" in _refused(lambda p: p["builds"][0]["files"][0].update(sha256="ABC"))
    assert "size" in _refused(lambda p: p["builds"][0]["files"][0].update(size=-1))
    assert _refused(lambda p: p["builds"][0]["files"][0].update(sha256=None, size=None)) == ""        # "not verified" loads...
    data = copy.deepcopy(GOOD)
    data["packs"][0]["builds"][0]["files"][0].update(sha256=None)
    assert packs.parse(data).pack("thing").build_for("windows_cpu").why_not() == ["a.zip has no check value yet"]   # ...but cannot be installed


def test_a_manifest_whose_paths_climb_out_is_refused():
    for bad in ("../outside", "/abs", "C:/abs", "a/../../b", "a\\b", ""):
        assert "inside the data folder" in _refused(lambda p, bad=bad: p["builds"][0].update(target=bad)), bad
        assert "probe" in _refused(lambda p, bad=bad: p["builds"][0].update(probe=[bad])), bad
    assert "plain file name" in _refused(lambda p: p["builds"][0]["files"][0].update(name="../a.zip"))
    assert "inside the target" in _refused(lambda p: p["builds"][0]["files"][0].update(unpack="file", to="../x"))


def test_two_builds_for_one_machine_or_two_packs_of_one_name_are_refused():
    assert "two builds" in _refused(lambda p: p["builds"].append(copy.deepcopy(p["builds"][0])))
    data = copy.deepcopy(GOOD)
    data["packs"].append(copy.deepcopy(data["packs"][0]))
    try:
        packs.parse(data); assert False
    except packs.ManifestError as e: assert "two packs" in str(e)


def test_the_kind_of_machine_is_worked_out_and_the_rest_are_told_no_in_one_sentence():
    assert packs.detect_machine("windows", "AMD64", has_nvidia=True)[0] == "windows_nvidia"
    assert packs.detect_machine("windows", "AMD64", has_nvidia=False)[0] == "windows_cpu"
    assert packs.detect_machine("mac", "arm64")[0] == "mac_arm"
    assert packs.detect_machine("mac", "x86_64") == (None, "This Mac has an Intel processor. The Studio needs a Mac with Apple Silicon.")
    assert packs.detect_machine("windows", "ARM64")[0] is None
    assert packs.detect_machine("other", "x86_64")[0] is None
    assert packs.detect_machine("windows", "AMD64", env={"SystemRoot": "Z:\\no_such_windows"})[0] == "windows_cpu"


def test_a_copy_stays_inside_the_pack():
    good = {"from": "a", "match": ["x*.dll"], "to": "b/c"}
    assert _refused(lambda p: p["builds"][0].update(copy=[good])) == ""
    for bad in ({"from": "../a"}, {"to": "/b"}, {"match": []}, {"match": "x.dll"}, {"match": ["../x.dll"]}):
        assert "copy" in _refused(lambda p, bad=bad: p["builds"][0].update(copy=[dict(good, **bad)])), bad
