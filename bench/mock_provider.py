#!/usr/bin/env python3
"""Loopback OpenAI-compatible mock provider for comparative benchmarks.

Standard library only. The server speaks just enough of the OpenAI chat
completions streaming protocol for both HarneSSS and reference:

  * GET  /v1/models            -> JSON model list (also HEAD)
  * POST /v1/chat/completions  -> SSE stream
  * POST /v1/responses         -> rejected (benchmarks configure chat wire)

Behavior is driven by the conversation in the request body:

  * a request that already carries a tool result (``role == "tool"`` or a
    ``function_call_output`` item) receives a final text answer;
  * a request whose user prompt contains ``shell-probe`` receives one tool
    call using the shell tool that the client advertises (``bshell`` for
    HarneSSS, ``bash`` for reference, else ``shell``) with a deterministic
    workspace-write command; the follow-up with the tool result gets the
    final text answer;
  * every other request receives a final text answer that echoes the last
    user prompt, so fleet rows can be matched to their input lines.

The server is threaded so concurrent fleet requests are served in parallel.
Per-run counters (total requests, chat requests, peak concurrent requests,
tool-call turns) are exposed for verification in the benchmark report.
"""

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

SHELL_COMMAND = "echo probe > probe.txt"
PROBE_FINAL = "probe complete"
ECHO_PREFIX = "mock final: "
MODEL_IDS = ("mock-model", "mock/mock-model")
PROMPT_TRIGGER = "shell-probe"


class MockProviderState:
    """Thread-safe request accounting for one mock provider server."""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self.requests = 0
            self.chat_requests = 0
            self.model_requests = 0
            self.tool_call_turns = 0
            self.final_turns = 0
            self.active = 0
            self.max_active = 0
            self.errors = []

    def begin_chat(self):
        with self._lock:
            self.requests += 1
            self.chat_requests += 1
            self.active += 1
            if self.active > self.max_active:
                self.max_active = self.active

    def end_chat(self):
        with self._lock:
            self.active = max(0, self.active - 1)

    def count_models(self):
        with self._lock:
            self.requests += 1
            self.model_requests += 1

    def count_tool_call(self):
        with self._lock:
            self.tool_call_turns += 1

    def count_final(self):
        with self._lock:
            self.final_turns += 1

    def record_error(self, text):
        with self._lock:
            if len(self.errors) < 8:
                self.errors.append(text[:300])

    def snapshot(self):
        with self._lock:
            return {
                "requests": self.requests,
                "chat_requests": self.chat_requests,
                "model_requests": self.model_requests,
                "tool_call_turns": self.tool_call_turns,
                "final_turns": self.final_turns,
                "peak_concurrent_requests": self.max_active,
                "errors": list(self.errors),
            }


def _message_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(part, str):
                parts.append(part)
        return "\n".join(parts)
    return ""


def _extract_conversation(body):
    """Return (last_user_text, has_tool_result, tool_names)."""
    last_user = ""
    has_tool_result = False
    tool_names = []
    input_items = body.get("input")
    if isinstance(input_items, list):
        for item in input_items:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind == "function_call_output":
                has_tool_result = True
            if kind == "function_call" and isinstance(item.get("name"), str):
                tool_names.append(item["name"])
            if kind == "message":
                role = item.get("role")
                if role == "user":
                    text = _message_text(item.get("content"))
                    if text:
                        last_user = text
    messages = body.get("messages")
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            if role == "tool" or "tool_call_id" in message:
                has_tool_result = True
            if role == "function":
                has_tool_result = True
            if role == "user":
                text = _message_text(message.get("content"))
                if text:
                    last_user = text
    tools = body.get("tools")
    if isinstance(tools, list):
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            if isinstance(tool.get("name"), str):
                tool_names.append(tool["name"])
            function = tool.get("function")
            if isinstance(function, dict) and isinstance(function.get("name"), str):
                tool_names.append(function["name"])
    return last_user, has_tool_result, tool_names


def _pick_shell_tool(tool_names):
    for candidate in ("bshell", "bash", "shell"):
        if candidate in tool_names:
            return candidate
    return "bshell"


def _sse_chunk(delta, finish_reason=None, usage=None):
    payload = {
        "id": "chatcmpl-mock",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "mock-model",
        "choices": [{
            "index": 0,
            "delta": delta,
            "finish_reason": finish_reason,
        }],
    }
    if usage is not None:
        payload["usage"] = usage
    return "data: " + json.dumps(payload, separators=(",", ":")) + "\n\n"


USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


def build_sse_events(last_user, has_tool_result, tool_names):
    """Return (list_of_sse_frames, kind) for the request."""
    if has_tool_result:
        text = PROBE_FINAL
        events = [
            _sse_chunk({"content": text}),
            _sse_chunk({}, finish_reason="stop", usage=USAGE),
            "data: [DONE]\n\n",
        ]
        return events, "final"
    if PROMPT_TRIGGER in last_user:
        tool = _pick_shell_tool(tool_names)
        arguments = json.dumps({"command": SHELL_COMMAND}, separators=(",", ":"))
        call = {
            "tool_calls": [{
                "index": 0,
                "id": "call_mock_1",
                "type": "function",
                "function": {"name": tool, "arguments": arguments},
            }],
        }
        events = [
            _sse_chunk(call),
            _sse_chunk({}, finish_reason="tool_calls", usage=USAGE),
            "data: [DONE]\n\n",
        ]
        return events, "tool_call"
    # Keep the echoed text bounded and one-line so JSONL verification stays compact.
    echo = " ".join(last_user.split())[:120]
    text = ECHO_PREFIX + echo
    events = [
        _sse_chunk({"content": text[: max(1, len(text) // 2)]}),
        _sse_chunk({"content": text[max(1, len(text) // 2):]}),
        _sse_chunk({}, finish_reason="stop", usage=USAGE),
        "data: [DONE]\n\n",
    ]
    return events, "final"


class MockProviderHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "mock-provider/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - silence default stderr log
        return

    @property
    def state(self):
        return self.server.state

    def _base_headers(self, content_type, length):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _models_body(self):
        now = int(time.time())
        return json.dumps({
            "object": "list",
            "data": [
                {"id": model, "object": "model", "created": now, "owned_by": "mock"}
                for model in MODEL_IDS
            ],
        }, separators=(",", ":")).encode("utf-8")

    def _send_models(self, head=False):
        body = self._models_body()
        self._base_headers("application/json", len(body))
        if not head:
            self.wfile.write(body)

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        if length > 16 * 1024 * 1024:
            length = 16 * 1024 * 1024
        return self.rfile.read(length)

    def _send_error_json(self, status, message):
        body = json.dumps({
            "error": {"message": message, "type": "invalid_request_error"}
        }, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_HEAD(self):  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        if path.endswith("/chat/completions") or path.endswith("/responses"):
            self._base_headers("text/event-stream", 0)
            return
        self._send_models(head=True)

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        if path.endswith("/models") or path in ("/v1/models", "/models"):
            self.state.count_models()
            self._send_models()
            return
        if path in ("/health", "/"):
            body = b"ok\n"
            self._base_headers("text/plain", len(body))
            self.wfile.write(body)
            return
        self.state.record_error(f"GET {path}")
        self._send_error_json(404, f"unknown path {path}")

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        if not (path.endswith("/chat/completions") or path.endswith("/responses")):
            self._read_body()
            self.state.record_error(f"POST {path}")
            self._send_error_json(404, f"unknown path {path}")
            return
        self.state.begin_chat()
        try:
            raw = self._read_body()
            if path.endswith("/responses"):
                self.state.record_error("unsupported /responses endpoint")
                self._send_error_json(400, "mock provider implements chat completions only")
                return
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
                if not isinstance(body, dict):
                    body = {}
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                self.state.record_error(f"bad json: {error}")
                self._send_error_json(400, "invalid JSON body")
                return
            last_user, has_tool_result, tool_names = _extract_conversation(body)
            events, kind = build_sse_events(last_user, has_tool_result, tool_names)
            if kind == "tool_call":
                self.state.count_tool_call()
            else:
                self.state.count_final()
            payload = "".join(events).encode("utf-8")
            self._base_headers("text/event-stream", len(payload))
            self.wfile.write(payload)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError) as error:
            self.state.record_error(f"connection: {type(error).__name__}")
        finally:
            self.state.end_chat()


class MockProviderServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, host="127.0.0.1", port=0):
        self.state = MockProviderState()
        super().__init__((host, port), MockProviderHandler)

    @property
    def base_url(self):
        host, port = self.server_address[:2]
        return f"http://{host}:{port}/v1"

    def start_background(self):
        thread = threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": 0.02},
            name="mock-provider", daemon=True)
        thread.start()
        return thread

    def stop_background(self):
        try:
            self.shutdown()
        finally:
            self.server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    server = MockProviderServer("127.0.0.1", args.port)
    print(f"listening on {server.base_url}", flush=True)
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
