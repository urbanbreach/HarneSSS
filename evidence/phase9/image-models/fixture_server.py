#!/usr/bin/env python3
"""Offline fixture for OpenAI-compatible /images/generations."""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REQUEST_LOG = sys.argv[1] if len(sys.argv) > 1 else ""
REQUESTS: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode() if length else ""
        if REQUEST_LOG:
            with open(REQUEST_LOG, "w", encoding="utf-8") as handle:
                json.dump({"path": self.path, "body": json.loads(raw) if raw else {},
                           "authorization": self.headers.get("Authorization", "")}, handle)
        if self.path != "/v1/images/generations":
            body = json.dumps({"error": {"message": "not found"}}).encode()
            self.send_response(404)
        else:
            requested = json.loads(raw) if raw else {}
            data = [{"b64_json": "aGVsbG8=", "revised_prompt": "refined prompt"}]
            if requested.get("n", 1) == 2:
                data.append({"b64_json": "aGVsbG8="})
            body = json.dumps({
                "created": 1,
                "data": data,
                "usage": {"input_tokens": 20, "output_tokens": 30, "cache_read_input_tokens": 5},
            }).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_address[1], flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
