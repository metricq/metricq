"""Fake HTTP endpoint for the metricq-source-http smoke test (stdlib only).

Listens on port 80: metricq-source-http cannot address other ports (the host string must not
contain a port).

Endpoints:
  GET  /data.json    no auth; {"counter": n, ...}, n increases with every request
  GET  /basic.json   HTTP Basic auth (smoke / smokepw); same payload, own counter
  POST /login        cookie login: JSON body {"data": [user, password]} -> Set-Cookie
  GET  /cookie.json  requires the cookie from /login, else 401
"""

import base64
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count

USER = "smoke"
PASSWORD = "smokepw"
COOKIE = "session=smoke-session-token"

_counters = {"/data.json": count(1), "/basic.json": count(1), "/cookie.json": count(1)}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body=b"", headers=None):
        self.send_response(code)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _payload(self, path):
        n = next(_counters[path])
        body = {
            "counter": n,  # strictly increasing per request
            "time": time.time(),  # wall clock in seconds
            "nested": {"values": [n * 0.5, n * 2]},
        }
        return json.dumps(body).encode()

    def do_GET(self):
        path = self.path.split("?")[0]
        json_hdr = {"Content-Type": "application/json"}
        if path == "/data.json":
            self._send(200, self._payload(path), json_hdr)
        elif path == "/basic.json":
            expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
            if self.headers.get("Authorization") == expected:
                self._send(200, self._payload(path), json_hdr)
            else:
                self._send(401, b"unauthorized", {"WWW-Authenticate": 'Basic realm="smoke"'})
        elif path == "/cookie.json":
            if COOKIE in (self.headers.get("Cookie") or ""):
                self._send(200, self._payload(path), json_hdr)
            else:
                self._send(401, b"unauthorized")
        else:
            self._send(404, b"not found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        if self.path == "/login":
            try:
                user, password = json.loads(raw)["data"]
            except Exception:
                return self._send(400, b"bad request")
            if (user, password) == (USER, PASSWORD):
                return self._send(200, b"{}", {"Set-Cookie": COOKIE + "; Path=/"})
            return self._send(401, b"unauthorized")
        self._send(404, b"not found")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 80), Handler).serve_forever()
