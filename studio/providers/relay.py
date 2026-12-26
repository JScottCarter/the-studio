"""The relay: the one door between an engine and an AI. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 4. A tiny web server on 127.0.0.1 and a free port, inside the app. It
opens when a job that may use an AI starts, refuses every request until that job holds a yes, and closes when
the job ends. With "No AI" it never opens: open() refuses and no port is taken.

    relay = Relay(providers)
    url, token = relay.open(job_id, project=folder, purpose="review")   # url: http://127.0.0.1:<port>/v1
    ... the runner asks the person; on yes: providers.consent.allow(job_id) ...
    relay.close()                                                        # also ends the job's yes

It takes `POST /v1/chat/completions` in the form review_run.py sends for `openai_api`, and answers in the form
it reads. Every request needs `Authorization: Bearer <the job's token>`; the token is a fresh random word for
each job and is never logged. Three requests are served at once, 15 minutes each.
"""
import base64
import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from studio.core import log

from . import cost
from .base import LONGEST_WAIT, NoConsent, Request

HOST = "127.0.0.1"
MOST_BODY = 200 * 1024 * 1024
AT_ONCE = 3
NO_YES = "Nothing is sent without your yes for this job."
_FINISH = {"end": "stop", "length": "length", "refused": "refusal"}


class RelayNotNeeded(Exception):
    """"No AI" is chosen: there is no relay and no port."""


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    relay = None


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = LONGEST_WAIT

    def log_message(self, *args):                    # nothing on the console, and never a header
        pass

    def _answer(self, code, obj):
        data = json.dumps(obj).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass
        self.close_connection = True

    def _error(self, code, sentence):
        self._answer(code, {"error": {"message": sentence}})

    def _reject_post(self, code, sentence):
        # On Windows an unread POST body can reset the socket before the caller
        # receives the refusal. Discard only a bounded body, without parsing it.
        self._error(code, sentence)
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if 0 < size <= 65536:
                self.connection.settimeout(0.25)
                self.rfile.read(size)
        except (ValueError, OSError):
            pass

    def do_GET(self):
        self._error(404, "The Studio's relay only takes requests from its own jobs.")

    def do_POST(self):
        relay = self.server.relay
        word = self.headers.get("Authorization", "")
        given = word[7:].strip() if word[:7].lower() == "bearer " else ""
        if not given or not hmac.compare_digest(given.encode("utf-8"), relay._token.encode("utf-8")):
            return self._reject_post(401, "This request does not belong to the job that is running.")
        if self.path.split("?", 1)[0].rstrip("/") != "/v1/chat/completions":
            return self._reject_post(404, "The Studio's relay does not know that address.")
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size <= 0 or size > MOST_BODY: raise ValueError
            payload = self.rfile.read(size)
            if not relay._providers.consent.holds(relay.job_id):
                return self._error(401, NO_YES)
            body = json.loads(payload.decode("utf-8"))
            req, provider = relay._to_request(body, self.headers.get("X-Studio-Purpose"))
        except (ValueError, TypeError, KeyError, AttributeError):
            return self._error(400, "The Studio's relay could not read that request.")
        code, obj = relay._serve(req, provider)
        self._answer(code, obj)


class Relay:
    def __init__(self, providers, port=0):
        self._providers, self._port = providers, port
        self._server = self._thread = None
        self._token, self.job_id, self.url = "", "", ""
        self._project, self._purpose, self._sent = None, "", None
        self._models = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(AT_ONCE)
        self._closing = threading.Event()
        self.tokens_sent = 0                          # counted against ai.most_tokens_per_review
        self.requests = 0

    def is_open(self):
        return self._server is not None

    def open(self, job_id, project=None, purpose="review", sent=None, models=None):
        """Start listening for one job. Returns (url, token). Every request is refused until
        providers.consent.allow(job_id). `sent` names what goes, for ai_use.json (["captions", ...]).
        `models` is {reviewer: (AI, model)} for the reviewers with a pick of their own, fixed for the whole job."""
        if not self._providers.ai_on():
            raise RelayNotNeeded('"No AI" is chosen: nothing is sent, so nothing is opened.')
        if self._server is not None: raise RuntimeError("this relay is already open for %s" % self.job_id)
        if not job_id: raise ValueError("a relay belongs to one job")
        self.job_id, self._project, self._purpose, self._sent = job_id, project, purpose, sent
        self._provider = self._providers.provider()
        self._models = {r: (self._providers.provider(pid), model) for r, (pid, model) in (models or {}).items()}
        self._token = secrets.token_urlsafe(32)
        self.tokens_sent = self.requests = 0
        self._closing.clear()
        server = _Server((HOST, self._port), _Handler)
        server.relay = self
        self._server = server
        self.url = "http://%s:%d/v1" % (HOST, server.server_address[1])
        self._thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True,
                                        name="studio-relay")
        self._thread.start()
        log.get("providers").info("relay open for %s", job_id)
        return self.url, self._token

    def close(self, *, wait=True):
        """Revoke access immediately. UI callers release the listener on a worker."""
        server, self._server = self._server, None
        self._closing.set()
        if self.job_id: self._providers.consent.end(self.job_id)
        self._token, self.url = "", ""
        if server is None: return
        def release():
            server.shutdown()
            server.server_close()
        if wait: release()
        else: threading.Thread(target=release, daemon=True).start()

    def __enter__(self): return self
    def __exit__(self, *exc): self.close()

    # -- one request ---------------------------------------------------------------------------------------
    def _to_request(self, body, purpose=None):
        text, pictures = [], []
        for msg in body["messages"]:
            content = msg.get("content")
            if isinstance(content, str): text.append(content); continue
            for part in content or []:
                if part.get("type") == "text": text.append(part.get("text") or "")
                elif part.get("type") == "image_url":
                    url = (part.get("image_url") or {}).get("url") or ""
                    if not url.startswith("data:") or ";base64," not in url:
                        raise ValueError("a picture must come inside the request")       # never fetch an address
                    pictures.append(base64.b64decode(url.split(";base64,", 1)[1]))
        purpose = str(purpose or self._purpose)[:60]
        kind, _, reviewer = purpose.partition(":")
        provider, model = self._models.get(reviewer, (self._provider, None)) if kind == "review" else (self._provider, None)
        return Request(job_id=self.job_id, purpose=purpose, model=model or str(body.get("model") or ""),
                       text="\n\n".join(text), pictures=pictures,
                       most_output_tokens=int(body.get("max_tokens") or body.get("max_completion_tokens") or 16000)), provider

    def _serve(self, req, provider):
        """(http code, answer). Counts the tokens, keeps the ceiling, writes ai_use.json."""
        providers = self._providers
        ceiling = int(providers.settings.get("ai.most_tokens_per_review", 200000) or 0)
        if self._provider is not providers.provider(): return 401, {"error": {"message": NO_YES}}
        with self._lock:
            if ceiling and self.tokens_sent >= ceiling:
                return 429, {"error": {"message": "This job has reached its limit of %d tokens, so nothing more was sent. "
                                                  "Raise the limit in Settings, or choose fewer reviewers." % ceiling}}
            self.requests += 1
        with self._slots:
            try:
                reply = provider.complete(req, cancel=self._closing)
            except NoConsent:
                return 401, {"error": {"message": NO_YES}}
        counted = reply.tokens_in or (provider.estimate(req).tokens_in if reply.ok else 0)
        with self._lock:
            self.tokens_sent += counted
        if self._project and (reply.ok or reply.tokens_in):
            sent = self._sent or _what(req)
            try:
                cost.record_use(self._project, self.job_id, req.purpose, provider, reply.model_used or req.model, sent, reply)
            except OSError as e:
                log.get("providers").error("ai_use.json could not be written (%s)", type(e).__name__)
        log.get("providers").info("relay %s %s: %s, %d tokens in, %d out", self.job_id, req.purpose,
                                  "ok" if reply.ok else "failed", reply.tokens_in, reply.tokens_out)
        if not reply.ok and reply.stop != "refused":
            return 502, {"error": {"message": reply.error or "The AI did not answer.", "code": reply.stop}}
        return 200, {"object": "chat.completion", "model": reply.model_used,
                     "choices": [{"index": 0, "message": {"role": "assistant", "content": reply.text},
                                  "finish_reason": _FINISH.get(reply.stop, "stop")}],
                     "usage": {"prompt_tokens": reply.tokens_in, "completion_tokens": reply.tokens_out,
                               "total_tokens": reply.tokens_in + reply.tokens_out}}


def _what(req):
    words = len(req.text.split())
    out = ["text, about %d words" % words]
    if req.pictures: out.append("%d picture%s" % (len(req.pictures), "" if len(req.pictures) == 1 else "s"))
    return out
