"""A stand-in AI service on 127.0.0.1, for tests. SPDX-License-Identifier: GPL-3.0-or-later

It speaks both forms the providers use: Anthropic's `/v1/messages` and the OpenAI `/chat/completions`, plus
`GET .../models`. It keeps every request it saw (path, headers, body) so a test can look at what was sent, and
counts how many requests were inside it at the same moment. Nothing here leaves this computer.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args): pass

    def _answer(self, code, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def do_GET(self):
        s = self.server.standin
        s.seen.append({"method": "GET", "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": None})
        self._answer(200, {"object": "list", "data": [{"id": "stand-in-model"}]})

    def do_POST(self):
        s = self.server.standin
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8"))
        headers = {k.lower(): v for k, v in self.headers.items()}
        with s.lock:
            s.inside += 1; s.most_at_once = max(s.most_at_once, s.inside)
            s.seen.append({"method": "POST", "path": self.path, "headers": headers, "body": body})
        try:
            if s.delay: time.sleep(s.delay)
            given = headers.get("x-api-key") or headers.get("authorization", "")[7:]
            if s.key is not None and given != s.key:
                return self._answer(401, {"error": {"message": "that key is not known here"}})
            if s.fail:
                return self._answer(s.fail, {"error": {"message": "the stand-in was told to fail"}})
            if self.path.endswith("/v1/messages"):
                return self._answer(200, {"type": "message", "role": "assistant", "model": body.get("model"),
                                          "content": [{"type": "text", "text": s.reply}], "stop_reason": s.stop_anthropic,
                                          "usage": {"input_tokens": s.tokens_in, "output_tokens": s.tokens_out}})
            if self.path.endswith("/chat/completions"):
                return self._answer(200, {"model": body.get("model"),
                                          "choices": [{"index": 0, "message": {"role": "assistant", "content": s.reply},
                                                       "finish_reason": s.stop_openai}],
                                          "usage": {"prompt_tokens": s.tokens_in, "completion_tokens": s.tokens_out}})
            self._answer(404, {"error": {"message": "no such address on the stand-in"}})
        finally:
            with s.lock: s.inside -= 1


class Standin:
    def __init__(self, reply="ready", key=None, delay=0.0, tokens_in=1000, tokens_out=5, fail=0):
        self.reply, self.key, self.delay, self.tokens_in, self.tokens_out, self.fail = reply, key, delay, tokens_in, tokens_out, fail
        self.stop_anthropic, self.stop_openai = "end_turn", "stop"
        self.seen, self.lock, self.inside, self.most_at_once = [], threading.Lock(), 0, 0
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self._server.standin = self
        self.port = self._server.server_address[1]
        self.url = "http://127.0.0.1:%d" % self.port
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def posts(self): return [r for r in self.seen if r["method"] == "POST"]

    def close(self):
        self._server.shutdown(); self._server.server_close(); self._thread.join(5)

    def __enter__(self): return self
    def __exit__(self, *exc): self.close()
