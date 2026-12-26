"""End-to-end setup tests with temporary folders and a loopback server.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import copy
import dataclasses
import errno
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
import zipfile
from threading import Event, get_ident

import pytest
from PySide6.QtWidgets import QApplication

from studio.core.fakes import fake_setup
from studio.setup import api, download, packs, unpack, verify, work
from studio.setup.tests import serving

MACHINE = "mac_arm" if sys.platform == "darwin" else "windows_cpu"
BLENDER_PROGRAM = {"win32": "blender.exe", "darwin": "Blender.app/Contents/MacOS/Blender"}.get(sys.platform, "blender")


def _zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries: zf.writestr(name, data)
    return buf.getvalue()


def _noise(n, seed):
    out, h = b"", hashlib.sha256(seed).digest()
    while len(out) < n:
        out += h; h = hashlib.sha256(h).digest()
    return out[:n]


TORCH = _zip_bytes([("torch/__init__.py", b"version = '2.8.0'"), ("torch/lib/big.dll", _noise(60_000, b"dll")),
                    ("torch-2.8.0.data/purelib/functorch/__init__.py", b"")])
NUMPY = _zip_bytes([("numpy/__init__.py", b"version = '2'")])
BLENDER = _zip_bytes([("blender-5.2.3/" + BLENDER_PROGRAM, b"not really blender"),
                      ("blender-5.2.3/5.2/scripts/startup.py", b"pass")])
WEIGHTS = _noise(150_000, b"weights")
CONFIG = b'{"model": "tiny"}'
COMMIT = "c0ffee"
FILES = {"/torch.whl": TORCH, "/numpy.whl": NUMPY, "/blender.zip": BLENDER, "/model.safetensors": WEIGHTS, "/config.json": CONFIG}


def _sha(b): return hashlib.sha256(b).hexdigest()
def _git(b): return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()


def _manifest(server, extra=None):
    def f(name, path, kind, **more):
        body = FILES[path]
        d = {"name": name, "address": server.url(path), "size": len(body), "sha256": _sha(body), "unpack": kind}
        d.update(more)
        return d
    config = f("config.json", "/config.json", "file", to="snapshots/%s/config.json" % COMMIT)
    config.update(sha256=None, git_sha1=_git(CONFIG))
    common = {"source": "this test", "needed_for": "tests"}
    data = {"schema": 1, "packs": [
        dict(common, name="engine_site", label="The editing engine", version="1", builds=[{
            "machines": [MACHINE], "target": "runtime/engine-site", "probe": ["torch/__init__.py", "numpy/__init__.py"],
            "files": [f("torch.whl", "/torch.whl", "wheel"), f("numpy.whl", "/numpy.whl", "wheel")]}]),
        dict(common, name="model_whisper", label="Speech to text", version="1", builds=[{
            "machines": ["windows_cpu", "mac_arm"], "target": "models/hf-cache/hub/models--x--y",
            "probe": ["snapshots/%s/model.safetensors" % COMMIT, "refs/main"], "write": [{"to": "refs/main", "text": COMMIT}],
            "files": [config, f("model.safetensors", "/model.safetensors", "file", to="snapshots/%s/model.safetensors" % COMMIT)]}]),
        dict(common, name="blender", label="Blender 5.2 LTS", version="5.2.3", builds=[{
            "machines": [MACHINE], "target": "runtime/blender/5.2", "probe": [BLENDER_PROGRAM],
            "files": [f("blender.zip", "/blender.zip", "zip", strip=1)]}]),
    ]}
    if extra: extra(data)
    return packs.parse(data)


class World:
    """A temporary Studio home, a server, and a Setup pointed at both."""
    def __init__(self, free_bytes=10 ** 12, files=None, **manifest_args):
        self.home = tempfile.mkdtemp(prefix="setup_", dir=os.environ.get("STUDIO_TEST_TMP"))
        self.server = serving.Server(files or FILES)
        self.free_bytes, self.manifest_args, self.waited = free_bytes, manifest_args, []

    def __enter__(self):
        self.server.__enter__()
        self.setup = self.make()
        return self

    def make(self, **more):
        args = dict(env={"STUDIO_HOME": self.home}, home=self.home, manifest=_manifest(self.server, **self.manifest_args),
                    machine=MACHINE, settings={}, free_bytes=self.free_bytes, sleep=self.waited.append, chunk=4096,
                    blender_runner=lambda p: "Blender 5.2.3 LTS")
        args.update(more)
        return api.Setup(**args)

    def __exit__(self, *exc):
        self.server.__exit__(*exc)
        shutil.rmtree(self.home, ignore_errors=True)
        return False

    def data(self, *parts): return os.path.join(self.home, "data", *parts)
    def aside(self): return sorted(os.listdir(self.data("set_aside"))) if os.path.isdir(self.data("set_aside")) else []



@pytest.fixture(scope="module", autouse=True)
def app():
    return QApplication.instance() or QApplication([])


def _pump(until, timeout=5):
    deadline = time.monotonic() + timeout
    while not until():
        QApplication.processEvents()
        assert time.monotonic() < deadline, "setup did not reach the expected state"
        time.sleep(0.001)


def _states(setup):
    return {s.name: s.state for s in setup.status()}


def _install(setup, names=None):
    finished = []
    callback = lambda ok, sentence: finished.append((ok, sentence))
    signal = setup.signals().finished
    signal.connect(callback)
    try:
        assert setup.install(names) is None
        _pump(lambda: finished)
        assert not setup.busy()
        return finished[0]
    finally:
        signal.disconnect(callback)


def _hold_download(monkeypatch, filename, stop_at):
    """Hold the real downloader at a known byte count until the test releases it."""
    original = download.fetch
    reached, release = Event(), Event()

    def fetch(address, dest, *, progress, **kwargs):
        def tell(done, total):
            if dest.endswith(filename) and done >= stop_at and not reached.is_set():
                reached.set()
                assert release.wait(5)
            return progress(done, total)
        return original(address, dest, progress=tell, **kwargs)

    monkeypatch.setattr(download, "fetch", fetch)
    return reached, release


def test_the_real_api_has_the_names_and_fields_of_the_stand_in():
    for name in ("PackStatus", "Need", "Progress"):
        real = getattr(api, name)
        fake = getattr(fake_setup, name)
        assert [(f.name, f.type) for f in dataclasses.fields(real)] == [
            (f.name, f.type) for f in dataclasses.fields(fake)
        ]
        assert real.__dataclass_params__.frozen
    assert api.PACK_STATES == fake_setup.PACK_STATES
    for name in ("status", "need", "install", "pause", "resume", "cancel", "busy", "tools", "missing_for", "signals"):
        assert callable(getattr(api, name)) and callable(getattr(api.Setup, name)), name
    assert api._default is None                                # importing the module touched no folder


def test_module_facade_reports_an_empty_install_asynchronously(monkeypatch):
    with World() as w:
        monkeypatch.setattr(api, "_default", w.setup)
        signals = api.signals()
        events = []
        signals.finished.connect(lambda *result: events.append(result))
        signals.pack_changed.connect(events.append)
        signals.progress.connect(events.append)
        assert api.status() == w.setup.status() and api.need() == w.setup.need()
        assert api.signals() is signals
        assert api.install([]) is None and events == []
        _pump(lambda: events)
        assert events == [(True, "")] and not api.busy() and w.server.log == []


def test_a_machine_with_nothing_says_what_is_missing():
    with World() as w:
        rows = w.setup.status()
        assert _states(w.setup) == {"engine_site": "missing", "model_whisper": "missing", "blender": "missing"}
        assert all(p.sentence == "Not fetched yet." and p.done_bytes == 0 for p in rows)
        assert [p.version for p in rows] == ["1", "1", "5.2.3"]
        fetch = sum(len(b) for b in FILES.values())
        unpack = 2 * (len(TORCH) + len(NUMPY) + len(BLENDER))
        assert w.setup.need() == api.Need(fetch, 0, fetch + unpack + download.RESERVE, w.free_bytes, True)
        t = w.setup.tools()
        assert sorted(t) == sorted(fake_setup.FakeSetup().tools())
        assert (t["blender"], t["ffmpeg"], t["engine_site"], t["hf_home"]) == (None, None, None, None)
        assert all(os.path.isabs(t[key]) for key in ("python", "engines", "depth", "cache"))
        assert w.setup.missing_for("make_video") == ["The editing engine", "Speech to text", "Blender 5.2 LTS"]
        assert w.setup.missing_for("broll_find") == ["The editing engine"]
        assert w.server.log == [] and not os.path.exists(w.data())


def test_installing_every_pack_makes_everything_ready():
    with World() as w:
        states = []
        w.setup.signals().pack_changed.connect(lambda p: states.append(p))
        assert _install(w.setup) == (True, "")
        assert [(p.name, p.sentence) for p in states if p.state == "ready"] == [
            ("engine_site", "It is here."), ("model_whisper", "It is here."), ("blender", "It is here.")
        ]
        assert any(p.name == "engine_site" and p.state == "checking" for p in states)
        assert w.setup.need() == api.Need(0, 0, 0, w.free_bytes, True)
        assert w.setup.missing_for("make_video") == []
        site = w.data("runtime", "engine-site")
        assert open(os.path.join(site, "torch", "__init__.py"), "rb").read() == b"version = '2.8.0'"
        assert os.path.isfile(os.path.join(site, "functorch", "__init__.py"))
        assert os.path.isfile(w.data("runtime", "blender", "5.2", *BLENDER_PROGRAM.split("/")))
        hub = w.data("models", "hf-cache", "hub", "models--x--y")
        assert open(os.path.join(hub, "refs", "main")).read() == COMMIT
        assert open(os.path.join(hub, "snapshots", COMMIT, "model.safetensors"), "rb").read() == WEIGHTS
        t = w.setup.tools()
        assert t["engine_site"] == site and t["hf_home"] == w.data("models", "hf-cache")
        assert t["blender"] == w.data("runtime", "blender", "5.2", *BLENDER_PROGRAM.split("/"))
        requests = len(w.server.log)
        assert _install(w.setup, ["blender"]) == (True, "")
        assert len(w.server.log) == requests and w.aside() == []


def test_a_missing_optional_part_takes_nothing_from_the_others():
    """A computer that had the Studio before model_moonshine keeps its models and its voice cleaner."""
    def optional(data):
        for name in packs.OPTIONAL:
            data["packs"].append(dict(copy.deepcopy(data["packs"][1]), name=name))
            data["packs"][-1]["builds"][0]["target"] = "runtime/" + name

    with World(extra=optional) as w:
        assert _install(w.setup, ["engine_site", "model_whisper", "blender", *packs.VOICE_CLEANER]) == (True, "")
        t = w.setup.tools()
        assert _states(w.setup)["model_moonshine"] == "missing" and w.setup.missing_for("make_video") == []
        assert t["hf_home"] == w.data("models", "hf-cache") and t["voice_tools"] == w.data("runtime", "voice")
        assert [p.name for p in packs.extras(w.setup.status())] == ["model_moonshine", "matte_model"] and t["matte"] is None
        assert _install(w.setup, ["model_moonshine", "matte_model"]) == (True, "") and packs.extras(w.setup.status()) == []


def test_install_returns_at_once_and_signals_run_on_the_ui_thread_in_status_order(monkeypatch):
    with World() as w:
        reached, release = _hold_download(monkeypatch, "torch.whl", 4096)
        setup = w.setup
        signals = setup.signals()
        assert setup.signals() is signals
        events = []
        signals.pack_changed.connect(lambda p: events.append(("pack", p, get_ident())))
        signals.progress.connect(lambda p: events.append(("progress", (p, time.monotonic()), get_ident())))
        signals.finished.connect(lambda ok, sentence: events.append(("finished", (ok, sentence), get_ident())))
        try:
            assert setup.install(["blender", "engine_site", "engine_site"]) is None
            assert setup.busy() and events == []
            with pytest.raises(api.Busy, match="^busy$"):
                setup.install()
            _pump(reached.is_set)
            assert [path for path, _ in w.server.log] == ["/torch.whl"]
        finally:
            release.set()
        _pump(lambda: events and events[-1][0] == "finished")
        assert events[-1][1] == (True, "") and not setup.busy()
        assert all(thread == get_ident() for _, _, thread in events)
        assert [p.name for kind, p, _ in events if kind == "pack" and p.state == "ready"] == ["engine_site", "blender"]
        progress = [p for kind, p, _ in events if kind == "progress"]
        total = len(TORCH) + len(NUMPY) + len(BLENDER)
        assert len(progress) >= 2 and all(p.all_total_bytes == total for p, _ in progress)
        assert progress[-1][0].all_done_bytes == total
        assert progress[-1][0].done_bytes == len(BLENDER)
        assert all(b[1] - a[1] >= 0.249 for a, b in zip(progress, progress[1:]))
        assert [p.all_done_bytes for p, _ in progress] == sorted(p.all_done_bytes for p, _ in progress)
        assert _states(setup)["model_whisper"] == "missing"


def test_unknown_sizes_do_not_erase_the_known_bytes_left_or_progress():
    def unknown(data):
        data["packs"][1]["builds"][0]["files"][1]["size"] = None

    with World(extra=unknown) as w:
        progress = []
        w.setup.signals().progress.connect(progress.append)
        assert w.setup.need().unknown_sizes == 1
        assert w.setup.need().bytes_to_fetch == sum(len(b) for b in FILES.values()) - len(WEIGHTS)
        assert _install(w.setup, ["model_whisper"]) == (True, "")
        assert all(p.total_bytes == p.all_total_bytes == p.seconds_left == -1 for p in progress)
        assert progress[-1].done_bytes == progress[-1].all_done_bytes == len(CONFIG) + len(WEIGHTS)
        assert w.setup.status()[1].done_bytes == len(CONFIG) + len(WEIGHTS)
        assert w.setup.need().unknown_sizes == 0


@pytest.mark.parametrize("cancel", [False, True], ids=["resume", "cancel-and-restart"])
def test_stopping_a_partial_download_keeps_its_bytes(monkeypatch, cancel):
    with World() as w:
        reached, release = _hold_download(monkeypatch, "model.safetensors", len(WEIGHTS) * 40 // 100)
        finished, progress = [], []
        w.setup.signals().progress.connect(progress.append)
        w.setup.signals().finished.connect(lambda *result: finished.append(result))
        w.setup.install(["model_whisper", "blender"] if cancel else ["model_whisper"])
        try:
            _pump(reached.is_set)
            w.setup.pause()
        finally:
            release.set()
        _pump(lambda: any(p.state == "paused" for p in progress))
        assert w.setup.busy() and finished == []
        part = w.data("downloads", "model_whisper", "model.safetensors.part")
        kept = os.path.getsize(part)
        assert 0 < kept < len(WEIGHTS)
        assert w.setup.status()[1].done_bytes == len(CONFIG) + kept
        assert w.setup.need().bytes_to_fetch == sum(len(b) for b in FILES.values()) - len(CONFIG) - kept
        with pytest.raises(api.Busy):
            w.setup.install(["blender"])
        requests = list(w.server.log)
        if cancel:
            w.setup.cancel()
            w.setup.cancel()
            _pump(lambda: finished)
            assert len(finished) == 1 and not finished[0][0] and "kept" in finished[0][1]
            assert not w.setup.busy() and w.server.log == requests
            restarted = w.make()
            assert "Part of it is here" in restarted.status()[1].sentence
            assert restarted.status()[1].done_bytes == len(CONFIG) + kept
            assert _install(restarted, ["model_whisper"]) == (True, "")
            assert _states(restarted)["blender"] == "missing"
        else:
            w.setup.resume()
            _pump(lambda: finished)
            assert finished == [(True, "")]
        assert w.server.log[len(requests):] == [("/model.safetensors", "bytes=%d-" % kept)]
        assert not os.path.exists(part)


def _hold_unpacking(monkeypatch):
    """Hold the first unpacking until the test releases it."""
    original, reached, release = unpack.unzip, Event(), Event()

    def unzip(*args, **kwargs):
        reached.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(unpack, "unzip", unzip)
    return reached, release


def test_the_next_parts_are_downloaded_while_one_is_unpacked(monkeypatch):
    with World() as w:
        reached, release = _hold_unpacking(monkeypatch)
        finished, progress, states = [], [], []
        w.setup.signals().progress.connect(progress.append)
        w.setup.signals().pack_changed.connect(lambda row: states.append((row.name, row.state)))
        w.setup.signals().finished.connect(lambda *result: finished.append(result))
        w.setup.install()
        try:
            _pump(lambda: reached.is_set() and os.path.isfile(w.data("downloads", "blender", "blender.zip")))
            assert os.path.isfile(w.data("downloads", "model_whisper", "model.safetensors"))
            _pump(lambda: progress and progress[-1].all_done_bytes > len(TORCH) + len(NUMPY))
            assert (progress[-1].pack, progress[-1].state) == ("engine_site", "checking")       # still one part at a time to see
            assert _states(w.setup)["model_whisper"] == "missing"
        finally:
            release.set()
        _pump(lambda: finished)
        assert finished == [(True, "")] and set(_states(w.setup).values()) == {"ready"}
        assert sorted(path for path, _ in w.server.log) == sorted(FILES)                         # nothing is fetched twice
        assert [name for name, state in states if state == "ready"] == ["engine_site", "model_whisper", "blender"]
        assert all(a.all_done_bytes <= b.all_done_bytes for a, b in zip(progress, progress[1:]))


@pytest.mark.parametrize("cancel", [False, True])
def test_pause_and_stop_hold_for_what_is_downloaded_early(monkeypatch, cancel):
    with World() as w:
        unpacking, unpacked = _hold_unpacking(monkeypatch)
        reached, release = _hold_download(monkeypatch, "model.safetensors", 15 * 4096)
        finished, kept = [], 15 * 4096                          # what had come when it was told to stop
        w.setup.signals().finished.connect(lambda *result: finished.append(result))
        w.setup.install()
        part = w.data("downloads", "model_whisper", "model.safetensors.part")
        try:
            _pump(lambda: unpacking.is_set() and reached.is_set())
            (w.setup.cancel if cancel else w.setup.pause)()
            release.set()
            for _ in range(50): QApplication.processEvents(); time.sleep(.001)
            assert os.path.getsize(part) <= kept                # Windows may show the last block only once the file is closed
        finally:
            release.set(); unpacked.set()
        if cancel:
            _pump(lambda: finished)
            assert not finished[0][0] and _states(w.setup)["engine_site"] == "ready"
            assert os.path.getsize(part) == kept
            return
        _pump(lambda: "paused" in _states(w.setup).values())
        assert os.path.getsize(part) == kept
        w.setup.resume()
        _pump(lambda: finished)
        assert finished == [(True, "")] and ("/model.safetensors", "bytes=%d-" % kept) in w.server.log


def test_an_early_download_that_fails_says_nothing_and_is_made_in_its_turn(monkeypatch):
    with World() as w:
        reached, release = _hold_unpacking(monkeypatch)
        w.server.answers["/config.json"] = [404]
        finished = []
        w.setup.signals().finished.connect(lambda *result: finished.append(result))
        w.setup.install()
        try: _pump(lambda: reached.is_set() and w.server.log[-1][0] == "/config.json" and not w.server.answers["/config.json"])
        finally: release.set()
        _pump(lambda: finished)
        assert finished == [(True, "")] and w.waited == []


def _unpacking_world(w, act):
    """Install all with the unpacking held, let act() look, then let go. Returns what finished said."""
    finished = []
    w.setup.signals().finished.connect(lambda *result: finished.append(result))
    w.setup.install()
    try: act()
    finally: w.release.set()
    _pump(lambda: finished)
    return finished[0]


def test_early_downloads_ride_out_a_dropped_line_and_a_part_that_fails(monkeypatch):
    with World() as w:
        reached, w.release = _hold_unpacking(monkeypatch)
        w.server.drop["/model.safetensors"] = [20_000]
        w.server.answers["/config.json"] = [404]                                   # this one ends the model's early try only
        blender = w.data("downloads", "blender", "blender.zip")
        assert _unpacking_world(w, lambda: _pump(lambda: reached.is_set() and os.path.isfile(blender))) == (True, "")
    with World() as w:
        reached, w.release = _hold_unpacking(monkeypatch)
        w.server.drop["/model.safetensors"] = [20_000]
        model = w.data("downloads", "model_whisper", "model.safetensors")
        assert _unpacking_world(w, lambda: _pump(lambda: reached.is_set() and os.path.isfile(model))) == (True, "")
        assert ("/model.safetensors", "bytes=20000-") in w.server.log


def test_an_early_download_goes_on_after_a_pause_that_was_taken_back(monkeypatch):
    with World() as w:
        unpacking, w.release = _hold_unpacking(monkeypatch)
        reached, release = _hold_download(monkeypatch, "model.safetensors", len(WEIGHTS) * 40 // 100)
        blender = w.data("downloads", "blender", "blender.zip")

        def act():
            _pump(lambda: unpacking.is_set() and reached.is_set())
            w.setup.pause(); release.set(); time.sleep(.1)
            assert not os.path.isfile(blender)
            w.setup.resume()
            _pump(lambda: os.path.isfile(blender))
        assert _unpacking_world(w, act) == (True, "")


def test_a_part_is_not_fetched_in_its_turn_until_the_early_download_has_let_go(monkeypatch):
    with World() as w:
        unpacking, w.release = _hold_unpacking(monkeypatch)
        reached, release = _hold_download(monkeypatch, "model.safetensors", len(WEIGHTS) * 40 // 100)
        finished, held = [], []
        w.setup.signals().finished.connect(lambda *result: finished.append(result))
        w.setup.install()
        try:
            _pump(lambda: unpacking.is_set() and reached.is_set())
            w.release.set()
            _pump(lambda: os.path.isdir(w.data("runtime", "engine-site")))
            time.sleep(.2)
            held = [path for path, _ in w.server.log]
        finally:
            w.release.set(); release.set()
        _pump(lambda: finished)
        assert held.count("/model.safetensors") == 1 and finished == [(True, "")]


def test_an_early_download_leaves_the_room_that_the_unpacking_needs():
    with World(free_bytes=download.RESERVE + len(CONFIG) + 10_000) as w:
        with pytest.raises(download.NoSpace):
            w.setup._work.fetch_ahead("model_whisper", lambda: None, keep_free=10_000)
        assert [path for path, _ in w.server.log] == ["/config.json"]                 # that one fitted, the next did not
    with World() as w:
        rooms = []
        w.setup._work.install("engine_site", unpacking=rooms.append)
        assert rooms == [work.UNPACK_GUESS * (len(TORCH) + len(NUMPY))]


def test_a_silent_server_holds_an_early_download_for_a_few_seconds_only(monkeypatch):
    with World() as w:
        seen, original = [], download.fetch
        monkeypatch.setattr(download, "fetch", lambda *a, **k: seen.append(k.get("timeout")) or original(*a, **k))
        reached, w.release = _hold_unpacking(monkeypatch)
        blender = w.data("downloads", "blender", "blender.zip")
        _unpacking_world(w, lambda: _pump(lambda: os.path.isfile(blender)))
        assert work.AHEAD_TIMEOUT in seen and work.AHEAD_TIMEOUT <= 5


def test_a_dropped_connection_in_the_middle_of_a_pack_is_ridden_out():
    with World() as w:
        w.server.drop["/torch.whl"] = [20_000, 0, 10_000]
        assert _install(w.setup, ["engine_site"]) == (True, "")
        assert w.waited == [1, 2, 1]
        assert [r for p, r in w.server.log if p == "/torch.whl"] == ["", "bytes=20000-", "bytes=20000-", "bytes=30000-"]


def test_a_pack_with_a_wrong_hash_is_refused_and_set_aside():
    wrong = bytes([TORCH[0] ^ 1]) + TORCH[1:]
    with World(files=dict(FILES, **{"/torch.whl": wrong})) as w:
        changed = []
        w.setup.signals().pack_changed.connect(lambda p: changed.append(p.state))
        assert _install(w.setup, ["engine_site"]) == (
            False, "torch.whl does not match its check value. It was not used and has been set aside. "
            "Try again and it will be downloaded fresh."
        )
        assert changed[-2:] == ["checking", "broken"]
        assert _states(w.make())["engine_site"] == "broken"
        assert not os.path.exists(w.data("runtime", "engine-site"))
        assert not os.path.exists(w.data("runtime", "engine-site.staging"))
        assert len(w.aside()) == 1 and w.aside()[0].startswith("torch.whl.")
        assert open(w.data("set_aside", w.aside()[0]), "rb").read() == wrong
        assert os.listdir(w.data("downloads", "engine_site")) == []
        w.server.files["/torch.whl"] = TORCH
        assert _install(w.setup, ["engine_site"]) == (True, "")
        assert [r for p, r in w.server.log if p == "/torch.whl"] == ["", ""]


def test_no_space_is_said_before_anything_is_fetched():
    with World(free_bytes=100_000) as w:
        assert not w.setup.need().enough_room
        for name in ("engine_site", "model_whisper", "blender"):
            with pytest.raises(api.NoRoom) as error:
                w.setup.install([name])
            assert str(error.value).startswith("There is not enough room on this computer:")
            assert str(error.value).endswith("Nothing was fetched.")
        assert not w.setup.busy() and w.server.log == []
        assert not os.path.exists(w.data("downloads"))


def test_check_again_finds_a_damaged_file_and_repairs_the_pack_without_downloading_twice():
    with World() as w:
        assert _install(w.setup, ["engine_site"]) == (True, "")
        requests = len(w.server.log)
        dll = w.data("runtime", "engine-site", "torch", "lib", "big.dll")
        with open(dll, "r+b") as fh:
            fh.write(b"damaged")
        assert _states(w.setup)["engine_site"] == "ready"   # the public status does not hash the installation
        found = w.setup._work.check("engine_site")
        assert (found.state, found.sentence) == ("broken", "It is damaged. Fetch it again.")
        assert w.setup.tools()["engine_site"] is None
        assert _install(w.setup, ["engine_site"]) == (True, "")
        assert [s.state for s in w.setup.status()] == ["ready", "missing", "missing"]
        assert open(dll, "rb").read() == _noise(60_000, b"dll")
        assert len(w.server.log) == requests
        assert len(w.aside()) == 1 and w.aside()[0].startswith("engine-site.")
        assert open(w.data("set_aside", w.aside()[0], "torch", "lib", "big.dll"), "rb").read(7) == b"damaged"


def test_check_again_refetches_only_the_one_model_file_that_is_damaged():
    with World() as w:
        assert _install(w.setup, ["model_whisper"]) == (True, "")
        requests = len(w.server.log)
        weights = w.data("models", "hf-cache", "hub", "models--x--y", "snapshots", COMMIT, "model.safetensors")
        with open(weights, "r+b") as fh:
            fh.write(b"damaged")
        assert w.setup._work.check("model_whisper").state == "broken"
        assert _install(w.setup, ["model_whisper"]) == (True, "")
        assert open(weights, "rb").read() == WEIGHTS
        assert w.server.log[requests:] == [("/model.safetensors", "")]
        assert len(w.aside()) == 1 and w.aside()[0].startswith("model.safetensors.")


def test_a_missing_file_makes_a_pack_broken_at_a_glance():
    with World() as w:
        assert _install(w.setup, ["blender"]) == (True, "")
        shutil.move(w.data("runtime", "blender", "5.2", *BLENDER_PROGRAM.split("/")), w.data("moved_away.exe"))
        assert _states(w.setup)["blender"] == "broken"
        assert w.setup.tools()["blender"] is None
        assert _install(w.setup, ["blender"]) == (True, "")


def test_a_receipt_is_read_again_only_when_it_has_changed(monkeypatch):
    with World() as world:
        _install(world.setup)
        receipt, reads, load = world.data("packs", "engine_site.json"), [], json.load

        def counted(fh, **more):
            if fh.name == receipt: reads.append(fh.name)
            return load(fh, **more)
        monkeypatch.setattr(json, "load", counted)
        for _ in range(3): assert _states(world.setup)["engine_site"] == "ready"
        assert len(reads) <= 1
        with open(receipt, encoding="utf-8") as fh: data = load(fh)
        with open(receipt, "w", encoding="utf-8") as fh: json.dump(dict(data, broken=["numpy/__init__.py"]), fh)
        del reads[:]
        assert _states(world.setup)["engine_site"] == "broken" and len(reads) == 1
        os.remove(receipt)
        assert _states(world.setup)["engine_site"] == "missing"


def test_an_archive_that_tries_to_write_outside_is_refused_whole():
    evil = _zip_bytes([("blender-x/blender.exe", b"x"), ("blender-x/../../../../evil.txt", b"evil")])
    with World(files=dict(FILES, **{"/blender.zip": evil})) as w:
        m = w.setup._work.manifest.pack("blender").builds[0].files[0]
        m.size, m.sha256 = len(evil), _sha(evil)
        assert _install(w.setup, ["blender"]) == (
            False, "blender.zip holds a file that would be put outside its own folder, so none of it was unpacked."
        )
        found = [n for _, _, names in os.walk(w.home) for n in names]
        assert "evil.txt" not in found and "blender.exe" not in found
        assert _states(w.setup)["blender"] == "broken"


def test_a_pack_that_unpacks_without_its_main_file_is_not_called_ready():
    hollow = _zip_bytes([("blender-x/readme.txt", b"no program in here")])
    with World(files=dict(FILES, **{"/blender.zip": hollow})) as w:
        m = w.setup._work.manifest.pack("blender").builds[0].files[0]
        m.size, m.sha256 = len(hollow), _sha(hollow)
        ok, reason = _install(w.setup, ["blender"])
        assert not ok and f"{BLENDER_PROGRAM} is not in it" in reason
        assert _states(w.setup)["blender"] == "broken"
        assert sorted(name.rsplit(".", 1)[0] for name in w.aside()) == ["5.2.staging", "blender.zip"]


def test_a_value_that_was_not_verified_cannot_be_installed():
    def unverified(data):
        data["packs"][2]["builds"][0]["files"][0].update(sha256=None)

    with World(extra=unverified) as w:
        assert w.setup.status()[2].sentence == "It cannot be fetched yet: blender.zip has no check value yet."
        assert _install(w.setup, ["blender"]) == (False, "Blender 5.2 LTS cannot be fetched yet: blender.zip has no check value yet.")
        assert w.server.log == []


def test_a_good_blender_chosen_in_settings_stands_in_for_the_download():
    with World() as w:
        mine = os.path.join(w.home, "my_blender", "blender.exe" if os.name == "nt" else "blender")
        os.makedirs(os.path.dirname(mine))
        with open(mine, "wb") as fh:
            fh.write(b"stand-in")
        called = []
        probed, release = Event(), Event()

        def runner(path):
            called.append((path, get_ident()))
            probed.set()
            assert release.wait(5)
            return "Blender 5.2.3 LTS"

        s = w.make(settings={"blender": mine}, blender_runner=runner)
        changes = []
        s.signals().pack_changed.connect(lambda p: changes.append((p.state, get_ident())))
        try:
            assert s.status()[2].state == "missing"
            _pump(probed.is_set)
            assert s.tools()["blender"] is None
        finally:
            release.set()
        _pump(lambda: changes)
        assert changes == [("ready", get_ident())]
        assert len(called) == 1 and called[0][0] == mine and called[0][1] != get_ident()
        assert s.status()[2].sentence == "The Blender chosen in Settings is being used."
        assert s.tools()["blender"] == mine
        assert _install(s, ["blender"]) == (True, "") and w.server.log == []
        with open(mine, "wb") as fh:
            fh.write(b"another program put in its place")
        old = w.make(settings={"blender": mine}, blender_runner=lambda p: "Blender 4.5.0")
        assert old.status()[2].state == "missing"
        _pump(lambda: old._blender_probe is None)
        layout, problems, _, _ = old._work.tools_report()
        assert layout["blender"] is None
        assert problems[0] == "The Blender chosen in Settings is version 4.5.0. The Studio needs Blender 5.2."


def test_a_computer_that_is_not_supported_is_told_so_before_any_download():
    with World() as w:
        s = w.make(machine=None, system="other")
        assert all(p.state == "missing" for p in s.status())
        assert _install(s, ["engine_site"]) == (
            False, "The Studio runs on Windows and on Macs with Apple Silicon. This computer is neither."
        )
        assert w.server.log == []


def test_unknown_names_are_refused_before_anything_is_fetched():
    with World() as w:
        with pytest.raises(ValueError, match="no pack named"):
            w.setup.install(["engine_site", "no_such_pack"])
        with pytest.raises(ValueError, match="no job kind"):
            w.setup.missing_for("upload")
        assert not w.setup.busy() and w.server.log == []


def test_the_runtime_files_are_put_beside_blenders_python():
    """A new Windows has none, and Blender keeps them where its python.exe does not look."""
    crt = {"vcruntime140.dll": b"one", "VCRUNTIME140_1.dll": b"two", "msvcp140.dll": b"three", "ucrtbase.dll": b"not this one"}
    archive = _zip_bytes([("blender-5.2.3/" + BLENDER_PROGRAM, b"not really blender"), ("blender-5.2.3/5.2/python/bin/python.exe", b"py"),
                          ("blender-5.2.3/5.2/python/bin/msvcp140.dll", b"already here")]
                         + [("blender-5.2.3/blender.crt/" + name, body) for name, body in crt.items()])

    def extra(data):
        build = data["packs"][2]["builds"][0]
        build["files"][0].update(size=len(archive), sha256=_sha(archive))
        build["probe"].append("5.2/python/bin/vcruntime140.dll")
        build["copy"] = copy_rule
    copy_rule = []
    with World(files=dict(FILES, **{"/blender.zip": archive}), extra=extra) as w:
        ok, sentence = _install(w.setup, ["blender"])
        assert not ok and "vcruntime140.dll is not in it" in sentence          # without the rule the pack is refused
    copy_rule = packs.load().pack("blender").build_for("windows_cpu").copy
    with World(files=dict(FILES, **{"/blender.zip": archive}), extra=extra) as w:
        assert _install(w.setup, ["blender"]) == (True, "")
        bin_dir = w.data("runtime", "blender", "5.2", "5.2", "python", "bin")
        read = lambda name: open(os.path.join(bin_dir, name), "rb").read()
        assert sorted(os.listdir(bin_dir)) == ["VCRUNTIME140_1.dll", "msvcp140.dll", "python.exe", "vcruntime140.dll"]
        assert read("vcruntime140.dll") == b"one" and read("msvcp140.dll") == b"already here"
        os.remove(os.path.join(bin_dir, "vcruntime140.dll"))                    # as in a pack from before this rule
        assert _states(w.make())["blender"] == "broken"
        asked = len(w.server.log)
        assert _install(w.make(), ["blender"]) == (True, "")
        assert os.path.exists(os.path.join(bin_dir, "vcruntime140.dll")) and len(w.server.log) == asked


class _PowerCut(BaseException):
    pass


def _cut_while_unpacking(w, monkeypatch, before="numpy.whl"):
    """The engine is fetched whole and unpacked up to `before`; then the computer goes off."""
    real = unpack.unzip

    def cut(archive, *args, **more):
        if os.path.basename(archive) == before: raise _PowerCut()
        return real(archive, *args, **more)
    with monkeypatch.context() as m:
        m.setattr(unpack, "unzip", cut)
        with pytest.raises(_PowerCut): w.setup._work.install("engine_site")


def test_an_unpacking_that_was_cut_off_carries_on(monkeypatch):
    with World() as w:
        _cut_while_unpacking(w, monkeypatch)
        staging = w.data("runtime", "engine-site.staging")
        whole, half = os.path.join(staging, "torch", "lib", "big.dll"), os.path.join(staging, "torch", "__init__.py")
        before = os.stat(whole).st_ino, os.stat(whole).st_mtime_ns
        with open(half, "wb") as fh: fh.write(b"\0" * 17)              # the right size and empty: what a power cut leaves
        requests = len(w.server.log)
        again = w.make()
        assert again.need().room_needed_bytes < _all_the_room(w) and _states(again)["engine_site"] == "missing"
        assert _install(again, ["engine_site"]) == (True, "")
        site = w.data("runtime", "engine-site")
        placed = os.stat(os.path.join(site, "torch", "lib", "big.dll"))
        assert (placed.st_ino, placed.st_mtime_ns) == before             # kept, not written again
        assert open(os.path.join(site, "torch", "__init__.py"), "rb").read() == b"version = '2.8.0'"
        assert again._work.check("engine_site").state == "ready"
        assert len(w.server.log) == requests and w.aside() == [] and not os.path.exists(staging)


def _all_the_room(w):
    """The room a computer with nothing on it needs."""
    return sum(len(b) for b in FILES.values()) + 2 * (len(TORCH) + len(NUMPY) + len(BLENDER)) + download.RESERVE


def test_what_another_version_left_half_unpacked_is_not_mixed_in(monkeypatch):
    with World() as w:
        _cut_while_unpacking(w, monkeypatch)
        with open(w.data("packs", "engine_site.unpacking.json"), "w") as fh: json.dump(["0" * 64], fh)
        with open(w.data("runtime", "engine-site.staging", "old.py"), "w") as fh: fh.write("old")
        assert _install(w.make(), ["engine_site"]) == (True, "")
        assert not os.path.exists(w.data("runtime", "engine-site", "old.py"))
        assert [name.rsplit(".", 1)[0] for name in w.aside()] == ["engine-site.staging"]


def test_a_full_disk_while_unpacking_is_said_plainly_and_loses_nothing(monkeypatch):
    with World() as w:
        real = unpack.unzip

        def full(archive, *args, **more):
            if os.path.basename(archive) == "numpy.whl": raise OSError(errno.ENOSPC, "No space left on device")
            return real(archive, *args, **more)
        before = w.setup.need().room_needed_bytes
        with monkeypatch.context() as m:
            m.setattr(unpack, "unzip", full)
            assert _install(w.setup, ["engine_site"]) == (
                False, "This disk is full. Free up some room and try again. What was downloaded is kept.")
        # what is unpacked already does not have to fit a second time
        assert w.setup.need() == w.make().need() and w.setup.need().room_needed_bytes < before - len(TORCH) - 60_000
        requests = len(w.server.log)
        w.setup._work._free = 100_000
        with pytest.raises(api.NoRoom, match="What was fetched is kept"): w.setup.install(["engine_site"])
        w.setup._work._free = w.free_bytes
        assert _install(w.setup, ["engine_site"]) == (True, "") and len(w.server.log) == requests


def test_a_virus_scanner_in_the_new_folder_does_not_stop_the_install(monkeypatch):
    """Windows refused the rename of the unpacked engine, and the first new PC that tried the installer stuck there."""
    real, refused = os.replace, []

    def busy(src, dst):
        if str(src).endswith((".staging", "engine_site.json.tmp")) and refused.count(src) < 2:
            refused.append(src)
            raise PermissionError(13, "in use")
        return real(src, dst)
    with World() as w:
        monkeypatch.setattr(verify, "MOVE_WAITS", (0, 0, 0)); monkeypatch.setattr(verify.os, "replace", busy)
        assert _install(w.setup, ["engine_site"]) == (True, "")
        assert len(refused) == 4 and w.aside() == []


def test_a_copy_that_was_cut_off_is_made_again(tmp_path):
    build = types.SimpleNamespace(copy=[{"from": "crt", "to": "bin", "match": ["*.dll"]}])
    for name, text in (("crt/a.dll", "whole"), ("crt/b.dll", "other"), ("bin/a.dll", "wh"), ("bin/b.dll", "the archive's own")):
        path = tmp_path / name; path.parent.mkdir(exist_ok=True); path.write_text(text)
    rows = work._copy_within(build, str(tmp_path), {"bin/b.dll"})
    assert (tmp_path / "bin/a.dll").read_text() == "whole" and (tmp_path / "bin/b.dll").read_text() == "the archive's own"
    assert [row[0] for row in rows] == ["bin/a.dll"]


END = ".exe" if sys.platform == "win32" else ""
FFMPEG = _zip_bytes([("ffmpeg-9.1/bin/ffmpeg" + END, b"not ffmpeg"), ("ffmpeg-9.1/bin/ffprobe" + END, b"not ffprobe"), ("ffmpeg-9.1/LICENSE", b"GPL")])


def _with_ffmpeg(machine):
    def add(data):
        data["packs"].insert(0, {
            "name": "ffmpeg", "label": "FFmpeg", "version": "9.1", "source": "this test", "needed_for": "recording", "builds": [{
                "machines": [machine], "target": "runtime/ffmpeg", "probe": ["bin/ffmpeg" + END, "bin/ffprobe" + END],
                "files": [{"name": "ffmpeg.zip", "address": data["packs"][0]["builds"][0]["files"][0]["address"].replace("torch.whl", "ffmpeg.zip"),
                           "size": len(FFMPEG), "sha256": _sha(FFMPEG), "unpack": "zip", "strip": 1}]}]})
    return add


def test_ffmpeg_is_fetched_like_any_part_and_recording_finds_it(monkeypatch):
    from studio.rooms import take_files
    monkeypatch.setattr(take_files.shutil, "which", lambda name: None)
    with World(files=dict(FILES, **{"/ffmpeg.zip": FFMPEG}), extra=_with_ffmpeg("windows_cpu")) as w:
        monkeypatch.setenv("STUDIO_HOME", w.home)
        w.setup = w.make(machine="windows_cpu")
        with pytest.raises(ValueError, match="This needs FFmpeg"): take_files.media_tools(w.setup.tools())
        assert _states(w.setup)["ffmpeg"] == "missing" and w.setup.tools()["ffmpeg"] is None
        assert _install(w.setup, ["ffmpeg"]) == (True, "")
        assert _states(w.setup)["ffmpeg"] == "ready"
        found = w.setup.tools()["ffmpeg"]
        assert found == w.data("runtime", "ffmpeg", "bin", "ffmpeg" + END)
        ff, probe = take_files.media_tools(w.setup.tools())
        assert os.path.samefile(ff, found) and os.path.basename(probe) == "ffprobe" + END
        os.rename(probe, probe + ".gone")
        assert _states(w.setup)["ffmpeg"] == "broken" and w.setup.tools()["ffmpeg"] is None


def test_the_persons_own_ffmpeg_needs_no_download():
    with World(files=dict(FILES, **{"/ffmpeg.zip": FFMPEG}), extra=_with_ffmpeg("windows_cpu")) as w:
        mine = os.path.join(w.home, "mine"); os.makedirs(mine)
        folders = {"ffmpeg": mine}
        setup = w.make(machine="windows_cpu", settings=folders)
        before = setup.need().bytes_to_fetch
        open(os.path.join(mine, "ffmpeg" + END), "wb").close()
        assert _states(setup)["ffmpeg"] == "missing"                  # ffprobe is not beside it
        open(os.path.join(mine, "ffprobe" + END), "wb").close()
        assert _states(setup)["ffmpeg"] == "ready" and before - setup.need().bytes_to_fetch == len(FFMPEG)
        assert setup.tools()["ffmpeg"] == os.path.join(mine, "ffmpeg" + END) and w.server.log == []


def test_a_part_that_is_not_made_for_this_computer_does_not_hold_it_up():
    """No ffmpeg is supplied for a Mac yet. The Studio there must still become ready."""
    with World(extra=_with_ffmpeg("windows_nvidia")) as w:
        assert "ffmpeg" not in _states(w.setup) and w.setup.need().unknown_sizes == 0
        assert _install(w.setup) == (True, "") and set(_states(w.setup).values()) == {"ready"}
