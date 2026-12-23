#!/usr/bin/env python3
"""Loopback-only controllable HTTP backend for web-search conformance tests."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class WebServer:
    def __init__(self):
        self.records = []
        self.record_dir = None
        self.body = b'{"results":[],"truncated":false}'
        self.status = 200
        self.delay = 0.0
        self.mode = "raw"
        self.event = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                body = self.rfile.read(min(length, 65536))
                outer.records.append({"path": self.path, "body": body,
                                      "authorization": self.headers.get("Authorization", ""),
                                      "headers": dict(self.headers)})
                if outer.record_dir is not None:
                    (outer.record_dir / "authorization.txt").write_text(self.headers.get("Authorization", ""))
                    (outer.record_dir / "request-body.json").write_bytes(body)
                outer.event.set()
                if outer.delay:
                    time.sleep(outer.delay)
                status = outer.status
                payload = outer.body
                headers = {}
                if outer.mode == "redirect":
                    status = 302
                    headers["Location"] = "/landed"
                    payload = b"redirect body must not be returned"
                elif outer.mode == "echo":
                    auth = self.headers.get("Authorization", "")
                    payload = json.dumps({"results": [{"title": auth, "url": "https://example.invalid/echo",
                                                       "snippet": auth}], "truncated": False}, separators=(",", ":")).encode()
                elif outer.mode == "error-secret":
                    payload = self.headers.get("Authorization", "secret").encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                outer.records.append({"path": self.path, "body": b"", "authorization": "", "headers": dict(self.headers)})
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def reset(self, body=None, status=200, delay=0.0, mode="raw"):
        self.body = body if body is not None else b'{"results":[],"truncated":false}'
        self.status = status
        self.delay = delay
        self.mode = mode
        self.records.clear()
        self.event.clear()

    def wait_request(self, timeout=5):
        assert self.event.wait(timeout), "loopback backend did not receive a request"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


if __name__ == "__main__":
    import pathlib
    import sys

    record_dir = pathlib.Path(sys.argv[1])
    record_dir.mkdir(parents=True, exist_ok=True)
    fixture = WebServer()
    fixture.record_dir = record_dir
    fixture.mode = "echo"
    print(fixture.server.server_port, flush=True)
    fixture.event.wait(10)
    time.sleep(0.05)
    fixture.close()
