#!/usr/bin/env python3
"""Offline fixture for the llama.cpp router and GGUF registry client."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MODE = sys.argv[1] if len(sys.argv) > 1 else "levels"
REQUEST_LOG = sys.argv[2] if len(sys.argv) > 2 else ""

STATE_LOCK = threading.Lock()
REQUESTS: list[dict] = []


def base_models() -> list[dict]:
    return [
        {
            "id": "qwen3-8b",
            "aliases": ["local-qwen"],
            "status": {"value": "loaded", "args": ["--hf-repo", "acme/qwen3-8b-GGUF", "--hf-repo-draft", "acme/draft-GGUF"]},
            "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
            "source": "preset",
            "context_length": 32768,
            "meta": {"n_ctx": 8192, "n_ctx_train": 32768},
        },
        {
            "id": "llama-3",
            "status": {"value": "sleeping"},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            "source": "models_dir",
            "context_length": 65536,
        },
        {
            "id": "gemma-4",
            "status": {"value": "unloaded", "args": ["-c", "16384"]},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            "source": "models_dir",
            "context_length": 131072,
        },
        {
            "id": "acme/qwen3-8b-GGUF:Q4_K_M",
            "status": {"value": "unloaded"},
            "source": "cache",
            "context_length": 40960,
        },
        {
            "id": "acme/draft-GGUF:Q4_K_M",
            "status": {"value": "unloaded"},
            "source": "cache",
            "context_length": 4096,
        },
        {
            "id": "other/model:Q8_0",
            "status": {"value": "unloaded"},
            "source": "cache",
            "context_length": 32768,
        },
        {
            "id": "broken",
            "status": {"value": "unloaded", "failed": True, "exit_code": 2},
            "source": "models_dir",
        },
        {
            "id": "decide",
            "status": {"value": "loaded"},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["decisions"]},
            "source": "models_dir",
            "context_length": 4096,
        },
    ]


MODELS = base_models()


def props_payload(model: str) -> dict:
    if MODE == "levels":
        return {
            "models_autoload": True,
            "chat_template": "{% if enable_thinking %}{{ reasoning_effort }}{% endif %}",
            "chat_template_caps": {"reasoning_effort_levels": ["minimal", "low", "none", "high"]},
        }
    if MODE == "enable_only":
        return {
            "models_autoload": False,
            "chat_template": "{% if enable_thinking %}thinking{% endif %}",
        }
    return {"models_autoload": False, "chat_template": "plain template"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        return

    def record(self, body: str = "") -> None:
        if not REQUEST_LOG:
            return
        with STATE_LOCK:
            REQUESTS.append({"method": self.command, "path": self.path, "body": body,
                             "authorization": self.headers.get("Authorization", "")})
            with open(REQUEST_LOG, "w", encoding="utf-8") as handle:
                json.dump(REQUESTS, handle)

    def send_json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        self.record()
        if parsed.path == "/models":
            with STATE_LOCK:
                data = [dict(m) for m in MODELS]
            self.send_json(200, {"object": "list", "data": data})
            return
        if parsed.path == "/props":
            self.send_json(200, props_payload(query.get("model", [""])[0]))
            return
        if parsed.path == "/api/models":
            search = query.get("search", [""])[0].lower()
            rows = [
                {"id": "acme/qwen3-8b-GGUF", "downloads": 1200},
                {"id": "other/qwen3-small-GGUF", "downloads": 30},
            ]
            if search:
                rows = [row for row in rows if search in row["id"].lower()]
            self.send_json(200, rows)
            return
        if parsed.path.startswith("/api/models/"):
            model_id = parsed.path[len("/api/models/"):]
            if model_id != "acme/qwen3-8b-GGUF":
                self.send_json(404, {"error": "missing model"})
                return
            self.send_json(200, {
                "id": model_id,
                "gated": False,
                "siblings": [
                    {"rfilename": "mmproj-model-f16.gguf", "size": 100},
                    {"rfilename": "qwen3-8b-Q4_K_M-00001-of-00002.gguf", "size": 500},
                    {"rfilename": "qwen3-8b-Q4_K_M-00002-of-00002.gguf", "size": 700},
                    {"rfilename": "qwen3-8b-IQ4_XS.gguf", "size": 300},
                    {"rfilename": "README.md", "size": 10},
                ],
            })
            return
        self.send_json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode() if length else ""
        self.record(raw)
        try:
            body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            self.send_json(400, {"error": {"message": "invalid JSON"}})
            return
        model = body.get("model", "")
        with STATE_LOCK:
            found = False
            for entry in MODELS:
                if entry["id"] == model:
                    found = True
                    if parsed.path == "/models/load":
                        entry["status"] = {"value": "loaded"}
                        entry["meta"] = {"n_ctx": 4096}
                    elif parsed.path == "/models/unload":
                        entry["status"] = {"value": "unloaded"}
                    elif parsed.path == "/models":
                        entry["status"] = {"value": "loaded"}
                    break
            if parsed.path == "/models" and not found:
                MODELS.append({
                    "id": model,
                    "status": {"value": "loaded"},
                    "source": "cache",
                    "context_length": 32768,
                    "meta": {"n_ctx": 32768},
                })
                found = True
        if not found:
            self.send_json(404, {"error": {"message": "unknown model"}})
            return
        self.send_json(200, {})


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_address[1], flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
