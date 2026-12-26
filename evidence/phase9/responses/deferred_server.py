#!/usr/bin/env python3
"""Offline fixture for deferred Responses retrieval."""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COMPLETED = {
    "id": "resp_done",
    "status": "completed",
    "output": [
        {
            "type": "reasoning",
            "id": "rs_1",
            "summary": [{"type": "summary_text", "text": "plan"}],
            "encrypted_content": "enc-1",
        },
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "Done"}],
        },
        {
            "type": "function_call",
            "call_id": "call_1",
            "name": "bread",
            "namespace": "fs",
            "arguments": "{\"path\":\"LICENSE\"}",
        },
    ],
    "usage": {
        "input_tokens": 10,
        "output_tokens": 5,
        "input_tokens_details": {"cached_tokens": 3},
        "output_tokens_details": {"reasoning_tokens": 2},
    },
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/v1/responses/resp_done":
            payload = COMPLETED
            status = 200
        elif self.path == "/v1/responses/resp_wait":
            payload = {"id": "resp_wait", "status": "in_progress"}
            status = 200
        else:
            payload = {"error": {"message": "not found"}}
            status = 404
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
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
