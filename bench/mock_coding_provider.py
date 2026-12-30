#!/usr/bin/env python3
"""Scripted OpenAI-compatible loopback provider for the coding benchmark.

Standard library only.  The server speaks the subset of the OpenAI chat
completions streaming protocol used by HarneSSS in mock mode:

  * GET  /v1/models            -> JSON model list (also HEAD)
  * POST /v1/chat/completions  -> SSE stream

The scripted tool-call sequence for each deterministic task comes from
``bench/coding_tasks/tasks.py``.  The provider identifies the task from the
``[task:<id>]`` marker in the latest user message and emits the next action
based on how many tool results have already been returned in the conversation.
Once every action has run it returns a final text answer.  No network access
beyond loopback is used and no host state is read.
"""
import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from coding_tasks import TASKS, TASK_BY_ID
except ImportError:  # pragma: no cover - direct execution from repo root
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from coding_tasks import TASKS, TASK_BY_ID

MODEL_IDS = ("mock-coding-model",)
TASK_MARKER = re.compile(r"\[task:([a-z0-9-]+)\]")
USAGE = {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}
FINAL_TEXT = "Task complete."
UNKNOWN_TEXT = "mock coding provider: unknown task"


class MockCodingProviderState:
    """Thread-safe request accounting for one mock coding provider server."""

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
            self.unknown_tasks = 0
            self.errors = []

    def begin_chat(self):
        with self._lock:
            self.requests += 1
            self.chat_requests += 1

    def count_models(self):
        with self._lock:
            self.requests += 1
            self.model_requests += 1

    def count_tool_call(self):
        with self._lock:
            self.tool_call_turns += 1

    def count_final(self, unknown=False):
        with self._lock:
            self.final_turns += 1
            if unknown:
                self.unknown_tasks += 1

    def record_error(self, text):
        with self._lock:
            if len(self.errors) < 8:
                self.errors.append(text[:240])

    def snapshot(self):
        with self._lock:
            return {
                "requests": self.requests,
                "chat_requests": self.chat_requests,
                "model_requests": self.model_requests,
                "tool_call_turns": self.tool_call_turns,
                "final_turns": self.final_turns,
                "unknown_tasks": self.unknown_tasks,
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
    """Return (last_user_text, completed_tool_results)."""
    last_user = ""
    completed = 0
    messages = body.get("messages")
    if isinstance(messages, list):
        last_user_index = -1
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            if message.get("role") == "user":
                text = _message_text(message.get("content"))
                if text:
                    last_user = text
                    last_user_index = index
        if last_user_index >= 0:
            for message in messages[last_user_index + 1:]:
                if not isinstance(message, dict):
                    continue
                if (message.get("role") in ("tool", "function")
                        or "tool_call_id" in message):
                    completed += 1
    input_items = body.get("input")
    if isinstance(input_items, list):
        last_user_index = -1
        for index, item in enumerate(input_items):
            if not isinstance(item, dict):
                continue
            if item.get("type") == "message" and item.get("role") == "user":
                text = _message_text(item.get("content"))
                if text:
                    last_user = text
                    last_user_index = index
        if last_user_index >= 0:
            for item in input_items[last_user_index + 1:]:
                if isinstance(item, dict) and item.get("type") == "function_call_output":
                    completed += 1
    return last_user, completed


def detect_task(prompt):
    """Return the task mapping named by a ``[task:<id>]`` marker, else None."""
    match = TASK_MARKER.search(prompt or "")
    if match and match.group(1) in TASK_BY_ID:
        return TASK_BY_ID[match.group(1)]
    for task in TASKS:
        if f"[task:{task['id']}]" in (prompt or ""):
            return task
    return None


def _sse_chunk(delta, finish_reason=None, usage=None):
    payload = {
        "id": "chatcmpl-mock-coding",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": MODEL_IDS[0],
        "choices": [{
            "index": 0,
            "delta": delta,
            "finish_reason": finish_reason,
        }],
    }
    if usage is not None:
        payload["usage"] = usage
    return "data: " + json.dumps(payload, separators=(",", ":")) + "\n\n"


def build_sse_events(prompt, completed):
    """Return (list_of_sse_frames, kind, unknown_task)."""
    task = detect_task(prompt)
    if task is None:
        events = [
            _sse_chunk({"content": UNKNOWN_TEXT}),
            _sse_chunk({}, finish_reason="stop", usage=USAGE),
            "data: [DONE]\n\n",
        ]
        return events, "final", True
    actions = task.get("mock_actions", [])
    if completed < len(actions):
        action = actions[completed]
        arguments = json.dumps(action.get("arguments", {}), separators=(",", ":"))
        call = {
            "tool_calls": [{
                "index": 0,
                "id": f"call_mock_{completed + 1}",
                "type": "function",
                "function": {"name": action["tool"], "arguments": arguments},
            }],
        }
        events = [
            _sse_chunk(call),
            _sse_chunk({}, finish_reason="tool_calls", usage=USAGE),
            "data: [DONE]\n\n",
        ]
        return events, "tool_call", False
    events = [
        _sse_chunk({"content": FINAL_TEXT}),
        _sse_chunk({}, finish_reason="stop", usage=USAGE),
        "data: [DONE]\n\n",
    ]
    return events, "final", False


class MockCodingProviderHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "mock-coding-provider/1.0"

    def log_message(self, fmt, *args):  # noqa: A003 - silence default stderr log
        return

    @property
    def state(self):
        return self.server.state

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        return self.rfile.read(max(0, min(length, 4 * 1024 * 1024)))

    def _base_headers(self, content_type, length):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _send_error_json(self, status, message):
        body = json.dumps({"error": {"message": message, "type": "invalid_request_error"}},
                          separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _send_models(self):
        body = json.dumps({
            "object": "list",
            "data": [
                {"id": model, "object": "model", "created": int(time.time()),
                 "owned_by": "mock"}
                for model in MODEL_IDS
            ],
        }, separators=(",", ":")).encode("utf-8")
        if self.command == "HEAD":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            return
        self._base_headers("application/json", len(body))
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        path = self.path.split("?", 1)[0]
        if path.endswith("/models"):
            self.state.count_models()
            self._send_models()
            return
        self._read_body()
        self.state.record_error(f"GET {path}")
        self._send_error_json(404, "not found")

    def do_HEAD(self):  # noqa: N802 - BaseHTTPRequestHandler API
        path = self.path.split("?", 1)[0]
        if path.endswith("/models"):
            self.state.count_models()
            self._send_models()
            return
        self.send_response(404)
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
        path = self.path.split("?", 1)[0]
        if not path.endswith("/chat/completions"):
            self._read_body()
            self.state.record_error(f"POST {path}")
            self._send_error_json(404, "not found")
            return
        self.state.begin_chat()
        try:
            raw = self._read_body()
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
                if not isinstance(body, dict):
                    body = {}
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                self.state.record_error(f"bad json: {type(error).__name__}")
                self._send_error_json(400, "invalid JSON body")
                return
            prompt, completed = _extract_conversation(body)
            events, kind, unknown = build_sse_events(prompt, completed)
            if kind == "tool_call":
                self.state.count_tool_call()
            else:
                self.state.count_final(unknown)
            payload = "".join(events).encode("utf-8")
            self._base_headers("text/event-stream", len(payload))
            self.wfile.write(payload)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError) as error:
            self.state.record_error(f"connection: {type(error).__name__}")
        finally:
            pass


class MockCodingProviderServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, host="127.0.0.1", port=0):
        self.state = MockCodingProviderState()
        super().__init__((host, port), MockCodingProviderHandler)

    @property
    def base_url(self):
        host, port = self.server_address[:2]
        return f"http://{host}:{port}/v1"

    def start_background(self):
        thread = threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": 0.02},
            name="mock-coding-provider", daemon=True)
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
    server = MockCodingProviderServer("127.0.0.1", args.port)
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
