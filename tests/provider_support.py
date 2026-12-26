"""Shared loopback provider stream/server helpers for Python integration tests."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def sse(delta: dict, finish: str | None = None) -> bytes:
    row = {"choices": [{"delta": delta, "finish_reason": finish}]}
    return b"data: " + json.dumps(row, separators=(",", ":")).encode() + b"\n\n"


def anth_event(row: dict) -> bytes:
    return b"data: " + json.dumps(row, separators=(",", ":")).encode() + b"\n\n"


def openai_tool_opening(name: str, arguments: dict | str, *, call_id: str = "call_1") -> bytes:
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments, separators=(",", ":"))
    return sse({"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                "function": {"name": name, "arguments": raw}}]}, "tool_calls") + b"data: [DONE]\n\n"


def anthropic_tool_opening(name: str, arguments: dict | str, *, call_id: str = "call_1",
                           msg_id: str = "msg_1") -> bytes:
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments, separators=(",", ":"))
    out = anth_event({"type": "message_start", "message": {"id": msg_id}})
    out += anth_event({"type": "content_block_start", "index": 0, "content_block": {
        "type": "tool_use", "id": call_id, "name": name, "input": {}}})
    out += anth_event({"type": "content_block_delta", "index": 0, "delta": {
        "type": "input_json_delta", "partial_json": raw}})
    out += anth_event({"type": "content_block_stop", "index": 0})
    out += anth_event({"type": "message_delta", "delta": {"stop_reason": "tool_use"}})
    return out + anth_event({"type": "message_stop"})


def tool_opening(name: str, arguments: dict | str, anthropic: bool) -> bytes:
    return anthropic_tool_opening(name, arguments) if anthropic else openai_tool_opening(name, arguments)


def openai_final(text: str = "Done") -> bytes:
    return sse({"content": text}, "stop") + b"data: [DONE]\n\n"


def anthropic_final(text: str = "Done", msg_id: str = "msg_final") -> bytes:
    out = anth_event({"type": "message_start", "message": {"id": msg_id}})
    out += anth_event({"type": "content_block_start", "index": 0,
                       "content_block": {"type": "text", "text": text}})
    out += anth_event({"type": "content_block_stop", "index": 0})
    out += anth_event({"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
    return out + anth_event({"type": "message_stop"})


def read_json_body(handler) -> dict:
    return json.loads(handler.rfile.read(int(handler.headers.get("Content-Length", "0"))))


def provider_env(provider: str, base_url: str, api_key: str, model: str = "test-model") -> dict:
    if provider == "anthropic":
        return {"HARNESS_PROVIDER": "anthropic", "HARNESS_ANTHROPIC_BASE_URL": base_url,
                "HARNESS_ANTHROPIC_API_KEY": api_key, "HARNESS_ANTHROPIC_MODEL": model}
    return {"HARNESS_OPENAI_BASE_URL": base_url, "HARNESS_OPENAI_API_KEY": api_key,
            "HARNESS_OPENAI_MODEL": model}


def anthropic_route(handler) -> bool:
    return handler.path == "/v1/messages"


def provider_authorized(handler, secrets, *, require_anthropic_version: bool = False) -> bool:
    if isinstance(secrets, str):
        secrets = (secrets,)
    if anthropic_route(handler):
        return (handler.headers.get("x-api-key") in secrets and
                (not require_anthropic_version or
                 handler.headers.get("anthropic-version") == "2023-06-01"))
    return (handler.path == "/v1/chat/completions" and
            handler.headers.get("Authorization") in {"Bearer " + secret for secret in secrets})


class ProviderHandlerBase(BaseHTTPRequestHandler):
    """Loopback SSE provider handler with shared request/auth/streaming helpers."""
    secrets: object = ()
    require_anthropic_version = False

    def log_message(self, *args):
        pass

    def anthropic(self) -> bool:
        return anthropic_route(self)

    def read_body(self) -> dict:
        return read_json_body(self)

    def authorized(self) -> bool:
        return provider_authorized(self, self.secrets,
                                   require_anthropic_version=self.require_anthropic_version)

    def reject(self, status: int = 401) -> None:
        self.send_response(status)
        self.end_headers()

    def begin_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

    def write_sse(self, *chunks: bytes, ignore=(BrokenPipeError, ConnectionResetError)) -> bool:
        try:
            for chunk in chunks:
                self.wfile.write(chunk)
            self.wfile.flush()
            return True
        except ignore:
            return False

    def send_sse_reply(self, *chunks: bytes) -> None:
        self.begin_sse()
        self.write_sse(*chunks)
        self.end_sse()

    def end_sse(self) -> None:
        self.close_connection = True


def prompt_of(body: dict, anthropic: bool) -> tuple[str, bool]:
    """Return (latest prompt text, whether tool output follows)."""
    messages = body["messages"]
    if anthropic:
        latest = max((i for i, row in enumerate(messages)
                      if row["role"] == "user" and isinstance(row.get("content"), str)), default=-1)
        prompt = messages[latest].get("content", "") if latest >= 0 else ""
        has_tool = latest >= 0 and any(
            row["role"] == "user" and isinstance(row.get("content"), list)
            and any(block.get("type") == "tool_result" for block in row["content"])
            for row in messages[latest + 1:])
    else:
        latest = max((i for i, row in enumerate(messages) if row["role"] == "user"), default=-1)
        prompt = messages[latest].get("content", "") if latest >= 0 else ""
        has_tool = latest >= 0 and any(row["role"] == "tool" for row in messages[latest + 1:])
    return prompt, has_tool


def start_loopback(handler_cls) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/v1"
