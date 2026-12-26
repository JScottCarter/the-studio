"""What the second review of the joined version found, and what has no better place. SPDX-License-Identifier: GPL-3.0-or-later"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import threading
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_clearing_up_leaves_every_finished_video(tmp_path):
    from studio.jobs.adapters.broll import sweep
    keep = ["The.making.of.our.film_16x9.mp4", "The.making.of.our.film_16x9.srt", "music/the.making.of.wav", "_build/x.making.png"]
    gone = ["_build/a_broll.making.mp4", "music/preview.making.wav", "broll/media/1.bin.part", "music/work/x.f32"]
    for name in keep + gone: (tmp_path / name).parent.mkdir(parents=True, exist_ok=True); (tmp_path / name).write_bytes(b"x")
    sweep(str(tmp_path))
    assert [n for n in keep + gone if (tmp_path / n).exists()] == keep


@pytest.fixture
def servers():
    """The relay on this computer, and a proxy that must never be asked."""
    seen, up = {"relay": 0, "proxy": 0}, []
    def serve(name, code):
        class Answer(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"])); seen[name] += 1
                body = json.dumps({"choices": [{"message": {"content": "hello"}}]}).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *a): pass
        s = HTTPServer(("127.0.0.1", 0), Answer); up.append(s)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return "http://127.0.0.1:%d" % s.server_port
    yield serve("relay", 200), serve("proxy", 502), seen
    for s in up: s.shutdown(); s.server_close()


def test_what_goes_to_the_relay_passes_no_proxy(servers, monkeypatch):
    from studio.jobs.host import Host
    relay, proxy, seen = servers
    for name in ("HTTP_PROXY", "http_proxy"): monkeypatch.setenv(name, proxy)
    for name in ("NO_PROXY", "no_proxy"): monkeypatch.delenv(name, raising=False)
    host = SimpleNamespace(job={"ai": {"relay_url": relay}}, token="t", check=lambda: None)
    Host.chat(host, "the captions")
    # review_run.py is a script, not a module: its one function that sends is run by itself
    source = (ROOT / "engines/takeeditor/review_run.py").read_text(encoding="utf-8")
    space = {}
    exec("import json, urllib.error, urllib.parse, urllib.request\n" + re.search(r"^def post\(.*?(?=^\S)", source, re.S | re.M).group(0), space)
    assert space["post"](relay, {}, {"a": 1})[1] is None
    assert seen == {"relay": 2, "proxy": 0}


def test_words_that_look_like_html_stay_words():
    from studio.shell.widgets import plain_tip
    assert plain_tip("C:\\one & two") == "C:\\one & two"
    assert "<img" not in plain_tip('a <img src="//server/x.png"> b')


def test_every_import_of_the_plan_comes_before_its_use():
    """A script with a word that begins with a sign stopped every video: align_words was imported six lines too late."""
    lines = (ROOT / "engines/takeeditor/plan_edit.py").read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if re.match(r"import .*\balign_words\b", line))
    assert first < next(i for i, line in enumerate(lines) if "align_words." in line.split("#")[0])


def test_videos_in_the_old_folder_stay_in_my_videos(tmp_path):
    from studio.project.store import Project
    from studio.shell.services import Services
    kept = {}
    services = SimpleNamespace(projects_dir=lambda: str(tmp_path / "new"), recent=lambda: kept.get("projects.recent", []),
                               settings=SimpleNamespace(set=kept.__setitem__))
    services.remember = lambda folder: Services.remember(services, folder)
    made = [Project.create(name, str(tmp_path / "old")).folder for name in ("One", "Two")]
    Services.moved_from(services, str(tmp_path / "old"))
    assert sorted(kept["projects.recent"]) == sorted(made)
