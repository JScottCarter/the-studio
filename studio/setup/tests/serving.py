"""A small web server on 127.0.0.1 for the setup tests. SPDX-License-Identifier: GPL-3.0-or-later

    with serving.Server({"/a.bin": b"..."}) as s:
        s.url("/a.bin")                  # http://127.0.0.1:<a free port>/a.bin
        s.drop["/a.bin"] = [400]         # the next request for it gets 400 bytes, then the line is cut
        s.answers["/a.bin"] = [503]      # the next request for it is answered 503
        s.ranges = False                 # act like a server that ignores "Range"
        s.log                            # [(path, the Range header or "")]

It serves only what the test hands it, listens only on this computer, and is always stopped by the `with`.
"""
import http.server
import socket
import threading


class Server:
    def __init__(self, files, tls=None):
        """tls: an ssl.SSLContext to serve https with."""
        self.files, self.drop, self.answers, self.ranges, self.log = dict(files), {}, {}, True, []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a): pass

            def do_GET(self):
                rng = self.headers.get("Range", "")
                owner.log.append((self.path, rng))
                forced = owner.answers.get(self.path) or []
                if forced:
                    self.send_response(forced.pop(0)); self.send_header("Content-Length", "0"); self.end_headers(); return
                body = owner.files.get(self.path)
                if body is None:
                    self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
                start = 0
                if rng and owner.ranges:
                    start = int(rng.split("=")[1].split("-")[0])
                    if start >= len(body):
                        self.send_response(416); self.send_header("Content-Range", "bytes */%d" % len(body))
                        self.send_header("Content-Length", "0"); self.end_headers(); return
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(body) - 1, len(body)))
                else:
                    self.send_response(200)
                send = body[start:]
                self.send_header("Content-Length", str(len(send)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                cuts = owner.drop.get(self.path) or []
                if cuts:
                    self.wfile.write(send[:cuts.pop(0)]); self.wfile.flush()
                    self.close_connection = True
                    try: self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError: pass
                    return
                self.wfile.write(send)

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self._scheme = "https" if tls else "http"
        if tls:                                # the handshake is made in the request's own thread, and a refused one is quiet
            self._httpd.socket = tls.wrap_socket(self._httpd.socket, server_side=True, do_handshake_on_connect=False)
            self._httpd.handle_error = lambda request, address: None
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)

    def url(self, path):
        return "%s://127.0.0.1:%d%s" % (self._scheme, self._httpd.server_address[1], path)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(5)
        assert not self._thread.is_alive(), "the test server did not stop"
        return False
