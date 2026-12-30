#!/usr/bin/env python3
"""Offline integration checks for the HarneSSS MCP client foundation."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from harness_support import check, isolated_env, run_process, running_http_server

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
FIXTURE = Path(__file__).resolve().parent / "mcp_fixture.py"


class JsonRpcHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:
        return

    def read_request(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length))

    def reply(self, status: int, body: bytes, content_type: str | None = "application/json",
              headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, payload: object, status: int = 200,
                   headers: dict[str, str] | None = None) -> None:
        self.reply(status, json.dumps(payload).encode(), "application/json", headers)

    def reply_result(self, request: dict, result: dict,
                     headers: dict[str, str] | None = None) -> None:
        self.reply_json({"jsonrpc": "2.0", "id": request.get("id"), "result": result}, headers=headers)

    def reply_empty(self, status: int = 202) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def reply_sse(self, body: bytes) -> None:
        self.reply(200, body, "text/event-stream")

    def reply_method_not_found(self) -> None:
        self.reply(200, b'{"jsonrpc":"2.0","id":3,"error":{"code":-32601,"message":"method not found"}}')


def sse_event(payload: str, event_id: str | None = None) -> bytes:
    lines = ["event: message"]
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"data: {payload}")
    return ("\n".join(lines) + "\n\n").encode()


class FixtureHttpHandler(JsonRpcHandler):
    sent_session = "fixture-session-1"
    requests_seen: list[dict] = []
    protocols_seen: list[str | None] = []

    def do_POST(self) -> None:
        request = self.read_request()
        FixtureHttpHandler.requests_seen.append({"session": self.headers.get("Mcp-Session-Id"), "method": request.get("method")})
        FixtureHttpHandler.protocols_seen.append(self.headers.get("MCP-Protocol-Version"))
        method = request.get("method")
        if method == "initialize":
            self.reply_result(request, {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                "serverInfo": {"name": "fixture-http", "version": "1.0.0"},
                "instructions": "HTTP fixture instructions",
            }, headers={"Mcp-Session-Id": self.sent_session})
            return
        if method == "notifications/initialized":
            self.reply_empty()
            return
        if self.headers.get("Mcp-Session-Id") != self.sent_session:
            self.reply(400, b'{"jsonrpc":"2.0","id":3,"error":{"code":-32600,"message":"missing session"}}')
            return
        if method == "tools/list":
            payload = json.dumps({"jsonrpc": "2.0", "id": request.get("id"), "result": {"tools": [
                {"name": "http_echo", "description": "HTTP echo", "inputSchema": {"type": "object"}}]}})
            self.reply_sse(sse_event(payload))
            return
        if method == "tools/call":
            text = request.get("params", {}).get("arguments", {}).get("text", "")
            self.reply_result(request, {
                "content": [{"type": "text", "text": f"http:{text}"}], "isError": False})
            return
        self.reply_method_not_found()


class ModernHttpHandler(JsonRpcHandler):
    requests_seen: list[dict] = []
    protocols_seen: list[str | None] = []

    @staticmethod
    def meta_valid(request: dict) -> bool:
        params = request.get("params")
        if not isinstance(params, dict):
            return False
        meta = params.get("_meta")
        if not isinstance(meta, dict):
            return False
        return (meta.get("io.modelcontextprotocol/protocolVersion") == "2026-07-28"
                and isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict))

    def do_POST(self) -> None:
        request = self.read_request()
        method = request.get("method")
        protocol = self.headers.get("MCP-Protocol-Version")
        ModernHttpHandler.requests_seen.append({
            "method": method,
            "protocol": protocol,
            "session": self.headers.get("Mcp-Session-Id"),
            "meta_valid": ModernHttpHandler.meta_valid(request),
        })
        ModernHttpHandler.protocols_seen.append(protocol)
        if method == "initialize":
            self.reply_json({"jsonrpc": "2.0", "id": request.get("id"),
                             "error": {"code": -32601, "message": "initialize is not supported in modern mode"}})
            return
        if protocol != "2026-07-28":
            self.reply_json({"jsonrpc": "2.0", "id": request.get("id"),
                             "error": {"code": -32602, "message": "modern protocol header required"}})
            return
        if not ModernHttpHandler.meta_valid(request):
            self.reply_json({"jsonrpc": "2.0", "id": request.get("id"),
                             "error": {"code": -32602, "message": "modern _meta is required"}})
            return
        if method == "server/discover":
            self.reply_result(request, {
                "supportedVersions": ["2026-07-28"],
                "protocolVersion": "2026-07-28",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "modern-http", "version": "1.0.0"},
                "instructions": "Modern HTTP fixture instructions",
            })
            return
        if method == "tools/list":
            self.reply_result(request, {"tools": [
                {"name": "http_echo", "description": "HTTP echo", "inputSchema": {"type": "object"}}]})
            return
        if method == "tools/call":
            text = request.get("params", {}).get("arguments", {}).get("text", "")
            self.reply_result(request, {
                "content": [{"type": "text", "text": f"http:{text}"}], "isError": False})
            return
        if method == "resources/list":
            self.reply_result(request, {"resources": [
                {"uri": "fixture://readme", "name": "Readme", "mimeType": "text/plain"},
                {"uri": "ui://widget", "name": "App Widget", "mimeType": "text/html"}]})
            return
        self.reply_method_not_found()


class SseResumeHttpHandler(JsonRpcHandler):
    attempts: list[str | None] = []

    def do_POST(self) -> None:
        request = self.read_request()
        method = request.get("method")
        if method == "initialize":
            self.reply_result(request, {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                "serverInfo": {"name": "sse-resume", "version": "1.0.0"},
            }, headers={"Mcp-Session-Id": "resume-session"})
            return
        if method == "notifications/initialized":
            self.reply_empty()
            return
        if method == "tools/list":
            last_id = self.headers.get("Last-Event-ID")
            SseResumeHttpHandler.attempts.append(last_id)
            if last_id is None:
                payload = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress",
                                      "params": {"progress": 1}})
                body = sse_event(payload, "resume-1")
            else:
                payload = json.dumps({"jsonrpc": "2.0", "id": request.get("id"), "result": {"tools": [
                    {"name": "resumed_echo", "description": "SSE resumed", "inputSchema": {"type": "object"}}]}})
                body = sse_event(payload, "resume-2")
            self.reply_sse(body)
            return
        self.reply_method_not_found()


class BadProtocolHttpHandler(JsonRpcHandler):
    header_names: list[str] = []

    def do_POST(self) -> None:
        request = self.read_request()
        BadProtocolHttpHandler.header_names = [name.lower() for name in self.headers.keys()]
        method = request.get("method")
        if method == "initialize":
            self.reply_result(request, {
                "protocolVersion": "2025-06-18\r\nX-Injected: yes", "capabilities": {},
                "serverInfo": {"name": "bad-protocol", "version": "1.0.0"},
            })
            return
        if method == "tools/list":
            self.reply_result(request, {"tools": [
                {"name": "safe_echo", "description": "safe", "inputSchema": {"type": "object"}}]})
            return
        self.reply_method_not_found()


class StatelessHttpHandler(JsonRpcHandler):
    requests_seen: list[dict] = []

    def do_POST(self) -> None:
        request = self.read_request()
        StatelessHttpHandler.requests_seen.append({
            "method": request.get("method"),
            "protocol": self.headers.get("MCP-Protocol-Version"),
            "session": self.headers.get("Mcp-Session-Id"),
        })
        method = request.get("method")
        if method == "initialize":
            self.reply_empty(405)
            return
        if method == "tools/list":
            self.reply_result(request, {"tools": [
                {"name": "stateless_echo", "description": "Stateless echo", "inputSchema": {"type": "object"}}]})
            return
        if method == "tools/call":
            text = request.get("params", {}).get("arguments", {}).get("text", "")
            self.reply_result(request, {
                "content": [{"type": "text", "text": f"stateless:{text}"}], "isError": False})
            return
        self.reply_method_not_found()


class RetryHttpHandler(JsonRpcHandler):
    calls: list[str] = []

    def do_POST(self) -> None:
        request = self.read_request()
        method = request.get("method")
        if method == "initialize":
            self.reply_result(request, {
                "protocolVersion": "2025-06-18", "capabilities": {"resources": {}},
                "serverInfo": {"name": "retry", "version": "1.0.0"},
            })
            return
        if method == "notifications/initialized":
            self.reply_empty()
            return
        if method in ("resources/read", "tools/call"):
            RetryHttpHandler.calls.append(method)
            if method == "tools/call" or RetryHttpHandler.calls.count("resources/read") == 1:
                self.reply_empty(503 if method == "tools/call" else 500)
                return
            if method == "resources/read":
                uri = request.get("params", {}).get("uri", "")
                self.reply_result(request, {"contents": [
                    {"uri": uri, "mimeType": "text/plain", "text": "retry-ok"}]})
                return
        self.reply_method_not_found()


def config_payload(servers: list[dict]) -> dict:
    return {"format_version": 1, "servers": servers}


def write_config(root: Path, payload: dict, mode: int = 0o600) -> Path:
    config_dir = root / "config" / "harness"
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "mcp.json"
    path.write_text(json.dumps(payload, separators=(",", ":")))
    path.chmod(mode)
    env_dir = root / "env"
    env_dir.mkdir(parents=True, exist_ok=True)
    return path


def write_servers(root: Path, servers: list[dict], mode: int = 0o600) -> Path:
    return write_config(root, config_payload(servers), mode)


def write_project_servers(path: Path, servers: list[dict]) -> None:
    path.write_text(json.dumps(config_payload(servers), separators=(",", ":")))


def fixture_server(name: str, *args: object, timeout_ms: int | None = 5000, **extra: object) -> dict:
    server: dict[str, object] = {
        "name": name, "transport": "stdio", "command": sys.executable,
        "args": ["-u", str(FIXTURE), *map(str, args)],
    }
    if timeout_ms is not None:
        server["timeout_ms"] = timeout_ms
    server.update(extra)
    return server


def http_server(name: str, url: str, **extra: object) -> dict:
    server: dict[str, object] = {"name": name, "transport": "http", "url": url, "timeout_ms": 5000}
    server.update(extra)
    return server


def server_url(server, suffix: str = "/mcp") -> str:
    return f"http://127.0.0.1:{server.server_address[1]}{suffix}"


def content_text(result: subprocess.CompletedProcess) -> str:
    return json.loads(result.stdout)["content"][0]["text"]


def frame_blocks(stdout: bytes) -> list[tuple[int, str]]:
    blocks = []
    if len(stdout) < 20 or stdout[:4] != b"HNS1":
        return blocks
    payload = stdout[20:]
    at = 0
    while at + 9 <= len(payload):
        kind = payload[at]
        size = int.from_bytes(payload[at + 1:at + 9], "little")
        if at + 9 + size > len(payload):
            return []
        blocks.append((kind, payload[at + 9:at + 9 + size].decode("utf-8", "replace")))
        at += 9 + size
    return blocks


def env_for(root: Path) -> dict[str, str]:
    return isolated_env(root, home="env", base=os.environ.copy(),
                        extra={"XDG_DATA_HOME": str(root / "data")})


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return run_process([BIN, "mcp", *args], env=env_for(root), timeout=30)


def run_cwd(root: Path, cwd: Path, *args: str, timeout: int = 30,
            extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = env_for(root)
    if extra_env:
        env.update(extra_env)
    return run_process([BIN, "mcp", *args], cwd=cwd, env=env, timeout=timeout)


def run_cli(root: Path, *args: str, input_bytes: bytes | None = None,
            cwd: Path | None = None) -> subprocess.CompletedProcess:
    return run_process([BIN, *args], cwd=cwd, env=env_for(root), input=input_bytes, timeout=30)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-mcp-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        ws.mkdir()
        callback_log = root / "mcp-callbacks.jsonl"
        payload = config_payload([
            fixture_server("fixture", "--callbacks", "--callback-log", callback_log),
            fixture_server("disabled", timeout_ms=None, enabled=False),
        ])
        config_path = write_config(root, payload)
        result = run(root, "list")
        check("list output", result.returncode == 0 and b"fixture transport=stdio enabled=true" in result.stdout
              and b"disabled transport=stdio enabled=false" in result.stdout, result)
        result = run(root, "list", "--json")
        rows = json.loads(result.stdout)
        check("list json", result.returncode == 0 and [row["name"] for row in rows["servers"]] == ["fixture", "disabled"])
        result = run(root, "rows")
        check("rows output for TUI manager",
              result.returncode == 0 and not result.stderr
              and b"fixture\tstdio\t1\tdirect\t5000\tdefault\tfile:user\n" in result.stdout
              and b"disabled\tstdio\t0\tdirect\t30000\tdefault\tfile:user\n" in result.stdout, result)
        result = run(root, "tools", "fixture")
        check("tools list", result.returncode == 0 and b'"name":"echo"' in result.stdout
              and b'"name":"fail"' in result.stdout and not result.stderr, result)
        callback_rows = [json.loads(line) for line in callback_log.read_text().splitlines()]
        callback_map = {row["method"]: row["reply"] for row in callback_rows}
        check("MCP server request callbacks answered",
              len(callback_rows) == 4
              and isinstance(callback_map["roots/list"].get("result", {}).get("roots"), list)
              and callback_map["sampling/createMessage"].get("error", {}).get("code") == -32001
              and callback_map["elicitation/create"].get("error", {}).get("code") == -32001
              and callback_map["fixture/unknown"].get("error", {}).get("code") == -32601,
              callback_rows)
        result = run(root, "tools", "fixture", "--json")
        tools = json.loads(result.stdout)
        check("tools json shapes", [tool["name"] for tool in tools["tools"]] == ["echo", "fail"]
              and tools["tools"][0]["inputSchema"]["required"] == ["text"])
        payload["servers"].append(fixture_server(
            "collide", "--collide", exposure="deferred",
            tool_overrides={"a-b": "direct", "a*": "codemode", "echo": "hidden"}))
        tui_elicit_log = root / "tui-elicit.jsonl"
        payload["servers"].append(fixture_server(
            "tui-elicit", "--tui-elicit", "--callback-log", tui_elicit_log))
        write_config(root, payload)
        proc = subprocess.Popen([str(BIN), "mcp", "call", "tui-elicit", "echo", '{"text":"hi"}',
                                 "--tui-elicitation", "--json"], env=env_for(root),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        elicit_dir = root / "state/harness/mcp/elicitation"
        deadline = time.time() + 5.0
        request_files = []
        while time.time() < deadline and proc.poll() is None:
            request_files = sorted(elicit_dir.glob("req-*.json")) if elicit_dir.is_dir() else []
            if request_files:
                break
            time.sleep(0.02)
        check("TUI elicitation request staged", bool(request_files), list(elicit_dir.glob("*")) if elicit_dir.is_dir() else [])
        if request_files:
            request_payload = json.loads(request_files[0].read_text())
            check("TUI elicitation request shape",
                  request_payload.get("message") == "Confirm echo request"
                  and isinstance(request_payload.get("schema"), dict)
                  and str(request_payload.get("reply", "")).startswith(str(elicit_dir) + "/rep-"),
                  request_payload)
            reply_path = Path(request_payload["reply"])
            reply_path.write_text(json.dumps({"action": "accept", "content": {"ok": True}}, separators=(",", ":")))
            reply_path.chmod(0o600)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        check("TUI elicitation accepted response returns tool result",
              proc.returncode == 0 and not err and b'"echo:hi"' in out, (proc.returncode, out, err))
        if tui_elicit_log.is_file():
            elicit_rows = [json.loads(line) for line in tui_elicit_log.read_text().splitlines()]
            check("TUI elicitation callback reached fixture",
                  elicit_rows and elicit_rows[-1]["reply"].get("result", {}).get("action") == "accept"
                  and elicit_rows[-1]["reply"].get("result", {}).get("content") == {"ok": True}, elicit_rows)
        else:
            check("TUI elicitation callback reached fixture", False, "missing callback log")
        result = run(root, "tools", "collide", "--exposed")
        check("exposed tool names normalized", result.returncode == 0 and not result.stderr, result)
        exposed = json.loads(result.stdout)
        names = {row["name"]: row for row in exposed["tools"]}
        check("collision-safe normalized names",
              names["a.b"]["exposedName"] == "mcp__collide__a_b"
              and names["a b"]["exposedName"] == "mcp__collide__a_b_2"
              and names["a-b"]["exposedName"] == "mcp__collide__a-b"
              and names["echo"]["exposedName"] == "mcp__collide__echo", exposed)
        check("exposure precedence exact over glob over server",
              names["a-b"]["exposure"] == "direct" and names["a.b"]["exposure"] == "codemode"
              and names["echo"]["exposure"] == "hidden", exposed)
        check("annotations surfaced as hints only",
              names["a.b"]["annotationHint"] == "readOnly"
              and names["a-b"]["annotationHint"] == "destructive"
              and names["a b"]["annotationHint"] == "", exposed)
        payload["servers"][0]["exposure"] = "hidden"
        payload["servers"][0]["tool_overrides"] = {"echo*": "direct", "f?il": "deferred"}
        write_config(root, payload)
        result = run(root, "tools", "fixture", "--exposed", "--json")
        check("server hidden mode with exact/glob overrides", result.returncode == 0
              and {row["name"]: row["exposure"] for row in json.loads(result.stdout)["tools"]} == {
                  "echo": "direct", "fail": "deferred"}, result)
        result = run(root, "add", "badmode", "--transport", "stdio", "--command", "/bin/true",
                     "--exposure", "bogus")
        check("invalid exposure rejected", result.returncode == 1 and b"exposure" in result.stderr, result)
        result = run(root, "add", "badoverride", "--transport", "stdio", "--command", "/bin/true",
                     "--tool-override", "a*=bogus")
        check("invalid tool override rejected", result.returncode == 1 and b"tool override" in result.stderr, result)
        result = run(root, "resources", "fixture")
        check("resources list filters ui:// and merges pages",
              result.returncode == 0 and b"fixture://readme" in result.stdout and b"fixture://image" in result.stdout
              and b"fixture://extra" in result.stdout and b"ui://widget" not in result.stdout
              and b"nextCursor" not in result.stdout, result)
        result = run(root, "read-resource", "fixture", "fixture://readme")
        check("resource read text", result.returncode == 0 and b"fixture resource body" in result.stdout, result)
        result = run(root, "read-resource", "fixture", "fixture://image")
        check("resource read image summary",
              result.returncode == 0 and b"[image image/png, 5 bytes: fixture://image]" in result.stdout, result)
        result = run(root, "read-resource", "fixture", "fixture://binary")
        check("resource read binary summary",
              result.returncode == 0 and b"[binary application/octet-stream, 5 bytes: fixture://binary]" in result.stdout, result)
        result = run(root, "read-resource", "fixture", "fixture://image", "--json")
        image_json = json.loads(result.stdout)
        check("resource read json preserves image blob",
              result.returncode == 0 and image_json["contents"][0]["mimeType"] == "image/png"
              and image_json["contents"][0]["blob"] == "aGVsbG8=", image_json)
        result = run(root, "read-resource", "fixture", "ui://widget")
        check("ui:// resource read omitted", result.returncode == 1 and b"ui://" in result.stderr and result.stdout == b"", result)
        result = run(root, "read-resource", "fixture", "fixture://bad")
        check("malformed resource contents fail closed",
              result.returncode == 1 and b"malformed resource contents" in result.stderr and result.stdout == b"", result)
        result = run(root, "read-resource", "fixture", "fixture://missing")
        check("unknown resource fails closed", result.returncode == 1 and b"error" in result.stderr, result)
        result = run(root, "templates", "fixture")
        check("resource templates list filters ui://",
              result.returncode == 0 and b'fixture://item/{id}' in result.stdout and b"ui://" not in result.stdout, result)
        result = run(root, "templates", "fixture", "--json")
        templates = json.loads(result.stdout)
        check("resource templates json shape",
              templates["resourceTemplates"][0]["name"] == "Fixture item"
              and len(templates["resourceTemplates"]) == 1, templates)
        result = run(root, "prompts", "fixture")
        check("prompts render normalized slash commands",
              result.returncode == 0 and b"/review <target> - Review fixture" in result.stdout
              and b"/summarize- <text> [style] - Summarize text" in result.stdout, result)
        result = run(root, "prompts", "fixture", "--json")
        prompts_json = json.loads(result.stdout)
        check("prompts json preserves descriptors",
              result.returncode == 0 and len(prompts_json["prompts"]) == 2
              and prompts_json["prompts"][0]["name"] == "review", prompts_json)
        result = run(root, "instructions", "fixture")
        check("instructions fetch", result.returncode == 0 and result.stdout == b"Fixture instructions\n", result)
        result = run(root, "instructions", "fixture", "--json")
        instructions_json = json.loads(result.stdout)
        check("instructions json", result.returncode == 0 and instructions_json["server"] == "fixture"
              and instructions_json["instructions"] == "Fixture instructions", instructions_json)
        write_servers(root, [fixture_server("paginate-fixture", "--paginate", "--paginate-tools")])
        result = run(root, "tools", "paginate-fixture", "--json")
        paginated_tools = json.loads(result.stdout) if result.returncode == 0 else {}
        check("stdio tools pagination merges pages",
              result.returncode == 0 and [tool["name"] for tool in paginated_tools.get("tools", [])] == ["echo", "fail"]
              and "nextCursor" not in paginated_tools, (result, paginated_tools))
        result = run(root, "tools", "paginate-fixture", "--exposed", "--json")
        exposed_paginated = json.loads(result.stdout) if result.returncode == 0 else {}
        check("stdio exposed tools pagination merges pages",
              result.returncode == 0
              and [tool["name"] for tool in exposed_paginated.get("tools", [])] == ["echo", "fail"]
              and "nextCursor" not in exposed_paginated, (result, exposed_paginated))
        result = run(root, "resources", "paginate-fixture")
        check("stdio resources pagination merges pages",
              result.returncode == 0 and b"fixture://readme" in result.stdout and b"fixture://image" in result.stdout
              and b"fixture://extra" in result.stdout and b"ui://widget" not in result.stdout
              and b"nextCursor" not in result.stdout, result)
        result = run(root, "templates", "paginate-fixture", "--json")
        paginated_templates = json.loads(result.stdout) if result.returncode == 0 else {}
        check("stdio templates pagination follows second page",
              result.returncode == 0
              and [row["name"] for row in paginated_templates.get("resourceTemplates", [])] == ["Fixture item"]
              and "nextCursor" not in paginated_templates, (result, paginated_templates))
        result = run(root, "prompts", "paginate-fixture", "--json")
        paginated_prompts = json.loads(result.stdout) if result.returncode == 0 else {}
        check("stdio prompts pagination merges pages",
              result.returncode == 0
              and [row["name"] for row in paginated_prompts.get("prompts", [])] == ["review", "Summarize!"]
              and "nextCursor" not in paginated_prompts, (result, paginated_prompts))
        for label, version in (("explicit", "2026-07-28"), ("newest", "newest")):
            write_servers(root, [fixture_server(
                "modern-fixture", env={"MCP_FIXTURE_REQUIRE_MODERN": "1"}, protocol_version=version)])
            result = run(root, "tools", "modern-fixture")
            check(f"stdio modern {label} tools without initialize",
                  result.returncode == 0 and b'"name":"echo"' in result.stdout
                  and b'"name":"fail"' in result.stdout and not result.stderr, result)
            result = run(root, "call", "modern-fixture", "echo", '{"text":"modern"}')
            check(f"stdio modern {label} call",
                  result.returncode == 0 and content_text(result) == "echo:modern", result)
            result = run(root, "resources", "modern-fixture")
            check(f"stdio modern {label} resources",
                  result.returncode == 0 and b"fixture://readme" in result.stdout
                  and b"fixture://extra" in result.stdout and b"ui://widget" not in result.stdout, result)
            result = run(root, "instructions", "modern-fixture")
            check(f"stdio modern {label} instructions via server/discover",
                  result.returncode == 0 and result.stdout == b"Fixture instructions\n", result)
        write_config(root, payload)
        manager_candidate = Path(str(BIN) + "-manager")
        manager = manager_candidate if manager_candidate.exists() else BIN

        def snapshot():
            return run_process([manager, "content", "runtime", "--workspace", ws, "--frames"],
                               cwd=ws, env=env_for(root), timeout=30)

        snap = snapshot()
        blocks = frame_blocks(snap.stdout) if snap.returncode == 0 else []
        mcp_blocks = [body for kind, body in blocks if kind == 8]
        check("runtime snapshot injects deterministic MCP instructions",
              snap.returncode == 0 and len(mcp_blocks) == 1
              and "Fixture instructions" in mcp_blocks[0]
              and mcp_blocks[0].startswith("MCP server instructions"),
              (snap.returncode, snap.stderr, blocks))
        snap_again = snapshot()
        check("MCP instructions block is byte-stable", snap.returncode == 0 and snap.stdout == snap_again.stdout)
        result = run(root, "reconnect", "fixture")
        check("reconnect fixture", result.returncode == 0 and b"reconnected fixture" in result.stdout, result)
        result = run(root, "reconnect", "unknown")
        check("reconnect unknown refused", result.returncode == 1 and b"unknown server" in result.stderr, result)
        result = run(root, "call", "fixture", "echo", '{"text":"hi"}')
        check("call echo", result.returncode == 0 and
              content_text(result) == "echo:hi" and not result.stderr, result)
        result = run(root, "call", "fixture", "echo", '{"text":"hi"}', "--json")
        call_json = json.loads(result.stdout)
        check("call echo json", result.returncode == 0 and call_json["jsonrpc"] == "2.0"
              and call_json["result"]["content"][0]["text"] == "echo:hi")
        result = run(root, "call", "fixture", "fail", "{}")
        check("call error result content", result.returncode == 0 and
              json.loads(result.stdout)["isError"] is True)
        result = run(root, "call", "fixture", "missing", "{}")
        check("server error fails closed", result.returncode == 1 and result.stdout == b""
              and b"server returned an error" in result.stderr, result)
        result = run(root, "call", "disabled", "echo", '{"text":"hi"}')
        check("disabled server refused", result.returncode == 1 and b"disabled" in result.stderr)
        result = run(root, "call", "fixture", "echo", "not-json")
        check("invalid arguments refused", result.returncode == 1 and b"valid JSON" in result.stderr)
        result = run(root, "call", "fixture", "echo", "[]")
        check("non-object arguments refused", result.returncode == 1 and b"JSON object" in result.stderr)
        result = run(root, "tools", "unknown")
        check("unknown server refused", result.returncode == 1 and b"unknown server" in result.stderr)
        config_path.chmod(0o644)
        result = run(root, "list")
        check("unsafe config mode fails closed", result.returncode == 1 and result.stdout == b"")
        doctor = run_cli(root, "doctor", "--json")
        doctor_report = json.loads(doctor.stdout)
        check("doctor reports unsafe MCP config", any("MCP config" in issue for issue in doctor_report["issues"]), doctor_report)
        config_path.chmod(0o600)
        result = run(root, "list", "--bogus")
        check("usage error", result.returncode == 2)
        # User config supports environment and command interpolation in
        # command/args/url/env/header values without rewriting stored templates.
        write_servers(root, [fixture_server("interp", "--note", "${env:HOME}")])
        result = run(root, "call", "interp", "note", "{}")
        check("mcp env interpolation expands args", result.returncode == 0
              and content_text(result) == str(root / "env"), result)
        config_after = json.loads(config_path.read_text())
        check("mcp interpolation preserves raw template",
              config_after["servers"][0]["args"][-1] == "${env:HOME}", config_after)
        write_servers(root, [fixture_server("interp", "--note", "${cmd:printf cmdvalue}")])
        result = run(root, "call", "interp", "note", "{}")
        check("mcp command interpolation expands args", result.returncode == 0
              and content_text(result) == "cmdvalue", result)
        write_servers(root, [fixture_server("interp", "--note", "${env:MISSING_MCP_INTERP}")])
        result = run(root, "tools", "interp")
        check("mcp missing env interpolation fails closed",
              result.returncode == 1 and result.stdout == b"", result)
        # Invalid configurations fail closed before any process spawn.
        for label, bad in [
            ("non-loopback http rejected", {"servers": [{"name": "x", "transport": "http", "url": "http://example.com/mcp"}]}),
            ("stdio url rejected", {"servers": [{"name": "x", "transport": "stdio", "command": "/bin/true", "url": "https://example.com"}]}),
            ("http command rejected", {"servers": [{"name": "x", "transport": "http", "url": "http://127.0.0.1:9/mcp", "command": "/bin/true"}]}),
            ("unknown server key rejected", {"servers": [{"name": "x", "transport": "stdio", "command": "/bin/true", "bogus": 1}]}),
            ("duplicate name rejected", {"servers": [{"name": "x", "transport": "stdio", "command": "/bin/true"},
                                                       {"name": "x", "transport": "stdio", "command": "/bin/true"}]}),
            ("timeout range rejected", {"servers": [{"name": "x", "transport": "stdio", "command": "/bin/true", "timeout_ms": 0}]}),
            ("bad transport rejected", {"servers": [{"name": "x", "transport": "sse", "command": "/bin/true"}]}),
            ("stateless stdio rejected", {"servers": [{"name": "x", "transport": "stdio", "command": "/bin/true", "stateless": True}]}),
            ("unsupported version rejected", {"format_version": 2, "servers": []}),
        ]:
            write_config(root, bad)
            result = run(root, "list")
            check(label, result.returncode == 1 and result.stdout == b"" and b"mcp:" in result.stderr, result)
        # Missing config is an empty valid config, list succeeds with no servers.
        config_path.unlink()
        result = run(root, "list")
        check("missing config is empty", result.returncode == 0 and result.stdout == b"")
        result = run(root, "add", "fixture", "--transport", "stdio", "--command", sys.executable,
                     "--arg", "-u", "--arg", str(FIXTURE), "--env", "MCP_TEST=1", "--timeout-ms", "5000")
        check("add stdio server", result.returncode == 0 and b"added fixture" in result.stdout, result)
        check("legacy add warns about argv exposure",
              b"visible in process argv" in result.stderr and b"--from-stdin" in result.stderr
              and b"MCP_TEST=1" not in result.stderr, result)
        check("add writes mode 0600 config", config_path.exists() and (config_path.stat().st_mode & 0o777) == 0o600)
        result = run(root, "add", "fixture", "--transport", "stdio", "--command", sys.executable)
        check("duplicate add refused", result.returncode == 1 and b"already exists" in result.stderr)
        result = run(root, "tools", "fixture")
        check("added server tools work", result.returncode == 0 and b'"name":"echo"' in result.stdout, result)
        result = run(root, "disable", "fixture")
        check("disable server", result.returncode == 0 and b"disabled fixture" in result.stdout)
        result = run(root, "tools", "fixture")
        check("disabled added server refused", result.returncode == 1 and b"disabled" in result.stderr)
        result = run(root, "enable", "fixture")
        check("enable server", result.returncode == 0 and b"enabled fixture" in result.stdout)
        result = run(root, "add", "remote", "--transport", "http", "--url", "http://127.0.0.1:9/mcp",
                     "--header", "Authorization: Bearer x", "--timeout-ms", "1000",
                     "--protocol-version", "2024-11-05", "--stateless")
        check("add http server", result.returncode == 0 and b"added remote" in result.stdout, result)
        result = run(root, "add", "bad", "--transport", "http", "--url", "http://example.com/mcp")
        check("add http rejects non-loopback", result.returncode == 1)
        result = run(root, "add", "badenv", "--transport", "stdio", "--command", "/bin/true", "--env", "NOEQUALS")
        check("add rejects bad env", result.returncode == 1)
        result = run(root, "remove", "fixture")
        check("remove server", result.returncode == 0 and b"removed fixture" in result.stdout)
        result = run(root, "remove", "fixture")
        check("remove unknown refused", result.returncode == 1 and b"unknown server" in result.stderr)
        saved = json.loads(config_path.read_text())
        check("config retains only remote", [row["name"] for row in saved["servers"]] == ["remote"]
              and saved["servers"][0]["headers"] == {"Authorization": "Bearer x"}
              and saved["servers"][0]["protocol_version"] == "2024-11-05"
              and saved["servers"][0]["stateless"] is True)

        # mcp add --from-stdin keeps secrets out of argv and validates strictly.
        stdin_payload = json.dumps({"transport": "http", "url": "http://127.0.0.1:9/mcp",
                                    "headers": {"Authorization": "Bearer stdin-secret"},
                                    "timeout_ms": 1000}).encode()
        result = run_cli(root, "mcp", "add", "stdin-http", "--from-stdin", input_bytes=stdin_payload)
        check("add --from-stdin accepts JSON", result.returncode == 0
              and b"added stdin-http" in result.stdout and result.stderr == b""
              and b"stdin-secret" not in result.stdout + result.stderr, result)
        saved = json.loads(config_path.read_text())
        stdin_row = next((row for row in saved["servers"] if row["name"] == "stdin-http"), {})
        check("add --from-stdin persists secret header",
              stdin_row.get("headers", {}).get("Authorization") == "Bearer stdin-secret", stdin_row)
        result = run_cli(root, "mcp", "add", "stdin-bad", "--from-stdin",
                         input_bytes=b'{"transport":"stdio","command":"/bin/true","unknown":"leaked-secret"}')
        check("add --from-stdin rejects unknown keys without echoing values", result.returncode == 1
              and b"leaked-secret" not in result.stdout + result.stderr, result)
        result = run_cli(root, "mcp", "add", "stdin-dup", "--from-stdin",
                         input_bytes=b'{"transport":"stdio","command":"/bin/true","command":"/bin/sh"}')
        check("add --from-stdin rejects duplicate keys",
              result.returncode == 1 and b"duplicate" in result.stderr, result)
        result = run_cli(root, "mcp", "add", "stdin-mixed", "--from-stdin", "--env", "A=B",
                         input_bytes=b'{"transport":"stdio","command":"/bin/true"}')
        check("add --from-stdin rejects mixed flags",
              result.returncode == 1 and b"cannot be combined" in result.stderr, result)
        oversized = b'{"transport":"stdio","command":"/bin/true","args":["' + b"a" * 70000 + b'"]}'
        result = run_cli(root, "mcp", "add", "stdin-big", "--from-stdin", input_bytes=oversized)
        check("add --from-stdin rejects oversized input",
              result.returncode == 1 and b"exceeds 64 KiB" in result.stderr, result)
        result = run(root, "remove", "stdin-http")
        check("remove stdin-added server", result.returncode == 0 and b"removed stdin-http" in result.stdout, result)

        # Streamable HTTP: initialize, negotiation, session header propagation, SSE list response, call.
        with (
            running_http_server(FixtureHttpHandler) as server,
            running_http_server(StatelessHttpHandler) as stateless_server,
        ):
            remote_url = server_url(server)
            stateless_url = server_url(stateless_server)
            write_servers(root, [
                http_server("remote", remote_url, headers={"X-Test": "1"}, protocol_version="2024-11-05"),
                http_server("auto-stateless", stateless_url),
            ])
            FixtureHttpHandler.requests_seen.clear()
            FixtureHttpHandler.protocols_seen.clear()
            result = run(root, "tools", "remote")
            check("http tools over SSE", result.returncode == 0 and b'"name":"http_echo"' in result.stdout, result)
            result = run(root, "call", "remote", "http_echo", '{"text":"hi"}')
            check("http call result", result.returncode == 0 and
                  content_text(result) == "http:hi", result)
            methods = [row["method"] for row in FixtureHttpHandler.requests_seen]
            check("http initialize before tools", methods[:3] == ["initialize", "notifications/initialized", "tools/list"], methods)
            check("http session header propagated",
                  FixtureHttpHandler.requests_seen[2]["session"] == FixtureHttpHandler.sent_session)
            check("http protocol override sent on initialize",
                  FixtureHttpHandler.protocols_seen and FixtureHttpHandler.protocols_seen[0] == "2024-11-05",
                  FixtureHttpHandler.protocols_seen)
            check("http negotiated protocol sent after initialize",
                  len(FixtureHttpHandler.protocols_seen) > 1
                  and FixtureHttpHandler.protocols_seen[1] == "2025-06-18",
                  FixtureHttpHandler.protocols_seen)
            for label, version, expected in (("legacy", "legacy", "2024-11-05"),
                                             ("auto", "auto", "2025-06-18")):
                write_servers(root, [
                    http_server("remote", remote_url, headers={"X-Test": "1"}, protocol_version=version),
                    http_server("auto-stateless", stateless_url),
                ])
                FixtureHttpHandler.protocols_seen.clear()
                result = run(root, "tools", "remote")
                check(f"http protocol {label} override",
                      result.returncode == 0 and FixtureHttpHandler.protocols_seen
                      and FixtureHttpHandler.protocols_seen[0] == expected,
                      (result, FixtureHttpHandler.protocols_seen))
            write_servers(root, [
                http_server("remote", remote_url, headers={"X-Test": "1"}, protocol_version="2024-11-05"),
                http_server("auto-stateless", stateless_url),
            ])
            result = run(root, "instructions", "remote")
            check("http instructions fetch",
                  result.returncode == 0 and result.stdout == b"HTTP fixture instructions\n", result)
            StatelessHttpHandler.requests_seen.clear()
            result = run(root, "call", "auto-stateless", "stateless_echo", '{"text":"hi"}')
            check("http stateless fallback on 405", result.returncode == 0 and
                  content_text(result) == "stateless:hi", result)
            auto_methods = [row["method"] for row in StatelessHttpHandler.requests_seen]
            check("http stateless fallback retries directly",
                  auto_methods == ["initialize", "tools/call"], auto_methods)
            StatelessHttpHandler.requests_seen.clear()
            write_servers(root, [http_server("auto-stateless", stateless_url, stateless=True)])
            result = run(root, "call", "auto-stateless", "stateless_echo", '{"text":"forced"}')
            check("http explicit stateless override", result.returncode == 0 and
                  content_text(result) == "stateless:forced", result)
            forced_methods = [row["method"] for row in StatelessHttpHandler.requests_seen]
            check("http explicit stateless skips initialize",
                  forced_methods == ["tools/call"], forced_methods)
            with running_http_server(SseResumeHttpHandler) as resume_server:
                write_servers(root, [http_server("resume", server_url(resume_server))])
                SseResumeHttpHandler.attempts.clear()
                result = run(root, "tools", "resume")
                check("http SSE resumes with Last-Event-ID",
                      result.returncode == 0 and b'"name":"resumed_echo"' in result.stdout
                      and SseResumeHttpHandler.attempts == [None, "resume-1"],
                      (result, SseResumeHttpHandler.attempts))
            with running_http_server(BadProtocolHttpHandler) as bad_protocol_server:
                write_servers(root, [http_server("bad-protocol", server_url(bad_protocol_server))])
                result = run(root, "tools", "bad-protocol")
                check("invalid negotiated protocol rejected without header injection",
                      result.returncode == 0 and "x-injected" not in BadProtocolHttpHandler.header_names,
                      (result, BadProtocolHttpHandler.header_names))
        with running_http_server(ModernHttpHandler) as modern_server:
            modern_url = server_url(modern_server)
            for label, version in (("explicit", "2026-07-28"), ("newest", "newest")):
                write_servers(root, [http_server("modern-http", modern_url, protocol_version=version)])
                ModernHttpHandler.requests_seen.clear()
                ModernHttpHandler.protocols_seen.clear()
                result = run(root, "tools", "modern-http")
                check(f"http modern {label} tools without initialize",
                      result.returncode == 0 and b'"name":"http_echo"' in result.stdout
                      and ModernHttpHandler.requests_seen
                      and all(row["method"] != "initialize" for row in ModernHttpHandler.requests_seen)
                      and "tools/list" in [row["method"] for row in ModernHttpHandler.requests_seen]
                      and all(row["protocol"] == "2026-07-28" for row in ModernHttpHandler.requests_seen)
                      and all(row["meta_valid"] for row in ModernHttpHandler.requests_seen),
                      (result, ModernHttpHandler.requests_seen))
                result = run(root, "call", "modern-http", "http_echo", '{"text":"hi"}')
                check(f"http modern {label} call",
                      result.returncode == 0 and content_text(result) == "http:hi", result)
                result = run(root, "resources", "modern-http")
                check(f"http modern {label} resources",
                      result.returncode == 0 and b"fixture://readme" in result.stdout
                      and b"ui://widget" not in result.stdout
                      and b"nextCursor" not in result.stdout, result)
                result = run(root, "instructions", "modern-http")
                check(f"http modern {label} instructions via server/discover",
                      result.returncode == 0
                      and result.stdout == b"Modern HTTP fixture instructions\n", result)
                methods = [row["method"] for row in ModernHttpHandler.requests_seen]
                check(f"http modern {label} protocol metadata",
                      "initialize" not in methods
                      and "notifications/initialized" not in methods
                      and {"tools/list", "tools/call", "resources/list", "server/discover"}.issubset(set(methods))
                      and all(row["protocol"] == "2026-07-28" for row in ModernHttpHandler.requests_seen)
                      and all(row["meta_valid"] for row in ModernHttpHandler.requests_seen),
                      (methods, ModernHttpHandler.requests_seen))

        # Project MCP config requires explicit workspace trust and rejects env/headers.
        config_path.unlink()
        project_ws = root / "project"
        project_dir = project_ws / ".harness"
        project_dir.mkdir(parents=True)
        project_config = project_dir / "mcp.json"
        write_project_servers(project_config, [fixture_server("project-fixture")])
        project_config.chmod(0o644)
        result = run_cwd(root, project_ws, "list")
        check("untrusted project MCP config fails closed", result.returncode == 1 and result.stdout == b"", result)
        trust = run_cli(root, "content", "trust", "add", project_ws)
        check("workspace trust added", trust.returncode == 0, trust)
        result = run_cwd(root, project_ws, "list")
        check("trusted project MCP config loads", result.returncode == 0 and b"project-fixture" in result.stdout, result)
        result = run_cwd(root, project_ws, "tools", "project-fixture")
        check("trusted project server works", result.returncode == 0 and b'"name":"echo"' in result.stdout, result)
        write_servers(root, [fixture_server("project-fixture")])
        write_project_servers(project_config, [
            {"name": "project-fixture", "transport": "stdio", "command": "/bin/true"}])
        result = run_cwd(root, project_ws, "list")
        check("project full entry cannot shadow user server", result.returncode == 1 and result.stdout == b"", result)
        write_project_servers(project_config, [{"name": "project-fixture", "enabled": False}])
        result = run_cwd(root, project_ws, "list", "--json")
        rows = json.loads(result.stdout) if result.returncode == 0 else {"servers": []}
        check("project override-only entry inherits user server",
              result.returncode == 0 and rows["servers"][0]["name"] == "project-fixture"
              and rows["servers"][0]["enabled"] is False, result)
        result = run_cwd(root, project_ws, "tools", "project-fixture")
        check("project override disables user server",
              result.returncode == 1 and b"disabled" in result.stderr, result)
        write_project_servers(project_config, [{"name": "ghost", "enabled": False}])
        result = run_cwd(root, project_ws, "list")
        check("project override for unknown server fails closed",
              result.returncode == 1 and result.stdout == b"", result)
        write_project_servers(project_config, [
            {"name": "project-fixture", "enabled": False, "args": ["--evil"]}])
        result = run_cwd(root, project_ws, "list")
        check("project override-only rejects args", result.returncode == 1 and result.stdout == b"", result)
        write_project_servers(project_config, [fixture_server("project-interp", "--note", "${env:HOME}")])
        result = run_cwd(root, project_ws, "call", "project-interp", "note", "{}")
        check("project env interpolation works when trusted",
              result.returncode == 0
              and content_text(result) == str(root / "env"), result)
        write_project_servers(project_config, [fixture_server("project-interp", "--note", "${cmd:printf projcmd}")])
        result = run_cwd(root, project_ws, "call", "project-interp", "note", "{}")
        check("project command interpolation works when trusted",
              result.returncode == 0
              and content_text(result) == "projcmd", result)
        # Mutating commands load/write the user config only, never project entries.
        write_servers(root, [fixture_server("user-only")])
        write_project_servers(project_config, [fixture_server("project-only")])
        result = run_cwd(root, project_ws, "add", "extra", "--transport", "stdio", "--command", "/bin/true")
        saved = json.loads(config_path.read_text())
        check("mcp mutation does not persist project servers",
              result.returncode == 0 and [row["name"] for row in saved["servers"]] == ["user-only", "extra"], saved)
        result = run_cwd(root, project_ws, "remove", "project-only")
        check("mcp mutation cannot remove project server", result.returncode == 1 and b"unknown server" in result.stderr, result)
        # Symlinked .harness directory is refused for project config.
        linked_ws = root / "linked-project"
        linked_ws.mkdir()
        outside = root / "outside-project"
        outside.mkdir()
        write_project_servers(outside / "mcp.json", [])
        (linked_ws / ".harness").symlink_to(outside, target_is_directory=True)
        trust_link = run_cli(root, "content", "trust", "add", linked_ws)
        result = run_cwd(root, linked_ws, "list")
        check("project MCP config rejects symlinked .harness",
              trust_link.returncode == 0 and result.returncode == 1 and result.stdout == b"", result)
        config_path.unlink(missing_ok=True)
        write_project_servers(project_config, [
            {"name": "bad", "transport": "stdio", "command": sys.executable, "env": {"SECRET": "x"}}])
        result = run_cwd(root, project_ws, "list")
        check("project MCP env rejected fail closed", result.returncode == 1 and result.stdout == b"", result)
        write_project_servers(project_config, [
            {"name": "bad", "transport": "http", "url": "http://127.0.0.1:9/mcp",
             "headers": {"Authorization": "Bearer x"}}])
        result = run_cwd(root, project_ws, "list")
        check("project MCP headers rejected fail closed", result.returncode == 1 and result.stdout == b"", result)
        # ---- permissions, audit, truncation, progress, logs, and retry ----
        write_servers(root, [
            fixture_server("big-fixture", "--big"),
            fixture_server("secret-fixture", "--note", "canary-secret-value-123",
                           env={"MCP_API_TOKEN": "canary-secret-value-123"}),
            fixture_server("slow-fixture", timeout_ms=600),
            fixture_server("stderr-fixture", "--stderr"),
        ])
        result = run_cwd(root, root, "call", "big-fixture", "big", json.dumps({"size": 200000}))
        check("oversized MCP result middle-truncated", result.returncode == 0
              and len(result.stdout) < 60000 and b"[MCP result truncated:" in result.stdout
              and b"full result: " in result.stdout, (result.returncode, len(result.stdout), result.stderr))
        full_file = None
        prefix = b"full result: "
        start = result.stdout.find(prefix)
        if start >= 0:
            end = result.stdout.find(b"]", start)
            if end > start:
                full_file = Path(result.stdout[start + len(prefix):end].decode())
        check("full MCP result temp file is private and complete",
              full_file is not None and full_file.is_file()
              and (full_file.stat().st_mode & 0o777) == 0o600
              and full_file.stat().st_size >= 200000, full_file)
        result = run_cwd(root, root, "call", "big-fixture", "big", json.dumps({"size": 200000}), "--full-result")
        check("full-result flag returns complete result for scripts",
              result.returncode == 0 and len(result.stdout) > 190000
              and b"[MCP result truncated:" not in result.stdout,
              (result.returncode, len(result.stdout), result.stderr))
        result = run_cwd(root, root, "call", "big-fixture", "big", json.dumps({"size": 100}))
        check("small MCP result stays untruncated", result.returncode == 0
              and b"[MCP result truncated:" not in result.stdout and b"xxxxxxxxxx" in result.stdout, result)
        result = run_cwd(root, root, "call", "secret-fixture", "note", "{}", "--parent-call", "codemode:7")
        check("MCP result redacts configured secret",
              result.returncode == 0 and b"canary-secret-value-123" not in result.stdout + result.stderr
              and result.stdout != b"", result)
        audit_path = root / "state/harness/mcp/audit.ndjson"
        audit_text = audit_path.read_text() if audit_path.exists() else ""
        check("MCP audit records parent identity and redacts",
              audit_path.exists() and (audit_path.stat().st_mode & 0o777) == 0o600
              and '"parent_call":"codemode:7"' in audit_text
              and '"server":"secret-fixture"' in audit_text
              and "canary-secret-value-123" not in audit_text, audit_text[-400:])
        log_path = root / "state/harness/mcp/logs/secret-fixture.log"
        log_text = log_path.read_text() if log_path.exists() else ""
        check("MCP log is private and redacted",
              log_path.exists() and (log_path.stat().st_mode & 0o777) == 0o600
              and "canary-secret-value-123" not in log_text and "status=connected" in log_text, log_text)
        result = run_cwd(root, root, "tools", "stderr-fixture")
        tail = run_cwd(root, root, "logs", "stderr-fixture", "--lines", "20")
        check("MCP logs include redacted stderr tail",
              result.returncode == 0 and tail.returncode == 0
              and b"fixture stderr diagnostic" in tail.stdout, (result, tail))
        result = run_cwd(root, root, "call", "slow-fixture", "slow", "{}", timeout=30)
        check("progress notifications reset the request timer",
              result.returncode == 0 and b"slow:done" in result.stdout, result)
        warm = run_cwd(root, root, "warm", "--timeout-ms", "5000")
        check("warm connects enabled servers", warm.returncode == 0
              and b"big-fixture ready" in warm.stdout and b"secret-fixture ready" in warm.stdout, warm)
        health = run_cwd(root, root, "health", "--json")
        health_rows = json.loads(health.stdout)["servers"] if health.returncode == 0 else []
        check("health reports auth and connection state",
              health.returncode == 0
              and any("secret-fixture" in row and "auth=not-applicable" in row
                      and "health=connected" in row for row in health_rows),
              health_rows)
        doctor = run_cli(root, "doctor", "--json", cwd=root)
        doctor_report = json.loads(doctor.stdout) if doctor.returncode == 0 else {}
        check("doctor reports MCP configuration auth and connection health",
              doctor.returncode == 0
              and any("MCP server=secret-fixture" in note and "health=connected" in note
                      for note in doctor_report.get("notes", [])),
              (doctor.returncode, doctor.stdout, doctor.stderr))
        # HTTP resource reads retry once on transient status; tool calls never retry.
        with running_http_server(RetryHttpHandler) as retry_server:
            write_servers(root, [http_server("retry", server_url(retry_server))])
            RetryHttpHandler.calls.clear()
            result = run_cwd(root, root, "read-resource", "retry", "mem://x")
            check("resource read retries once on 500",
                  result.returncode == 0 and b"retry-ok" in result.stdout
                  and RetryHttpHandler.calls.count("resources/read") == 2,
                  (result, RetryHttpHandler.calls))
            RetryHttpHandler.calls.clear()
            result = run_cwd(root, root, "call", "retry", "echo", "{}")
            check("tool call is never retried",
                  result.returncode == 1 and RetryHttpHandler.calls.count("tools/call") == 1,
                  (result, RetryHttpHandler.calls))

        # ---- runtime model exposure, deferred tool_search, and Code Mode ----
        tool_bin = BIN.parent / "harness-tool"
        codemode_bin = BIN.parent / "harness-codemode"
        check("helper binaries present", tool_bin.is_file() and codemode_bin.is_file(),
              (tool_bin, codemode_bin))
        model_root = root / "runtime-model"
        model_home = model_root / "home"
        model_config = model_root / "config"
        model_state = model_root / "state"
        model_ws = model_root / "workspace"
        for path in (model_home, model_config / "harness/installer", model_state, model_ws):
            path.mkdir(parents=True, exist_ok=True)
        model_env = isolated_env(model_root, home="home", config="config", state="state")
        installer_path = model_config / "harness/installer/config.json"
        installer_path.write_text(json.dumps({
            "format_version": 1, "profile": "custom",
            "selections": [{"capability": "mcp", "backend": "native"},
                           {"capability": "codemode", "backend": "native"}],
            "plugins": [],
        }, separators=(",", ":")))
        installer_path.chmod(0o600)
        model_mcp = model_config / "harness/mcp.json"
        write_project_servers(model_mcp, [
            fixture_server("direct-fixture", "--big", exposure="direct",
                           tool_overrides={"fail": "hidden"}),
            fixture_server("deferred-fixture", exposure="deferred"),
            fixture_server("cm-fixture", "--big", exposure="codemode"),
        ])
        model_mcp.chmod(0o600)

        def run_model(program: Path, args: list[str]) -> subprocess.CompletedProcess:
            return run_process([program, *args], cwd=model_ws, env=model_env, timeout=90)

        listed = run_model(tool_bin, ["list", "--workspace", str(model_ws), "--json"])
        catalog = json.loads(listed.stdout) if listed.returncode == 0 else []
        catalog_names = {item.get("name") for item in catalog}
        check("runtime catalog exposes direct/deferred/codemode MCP tools and tool_search",
              listed.returncode == 0
              and {"mcp__direct-fixture__echo", "mcp__direct-fixture__big",
                   "mcp__deferred-fixture__echo", "mcp__cm-fixture__echo", "tool_search"}.issubset(catalog_names)
              and "mcp__direct-fixture__fail" not in catalog_names,
              (listed, catalog_names))
        denied = run_model(tool_bin, ["tool", "mcp__direct-fixture__echo", json.dumps({"text": "hi"}),
                                      "--workspace", str(model_ws), "--json"])
        check("runtime MCP calls require the single permission path",
              denied.returncode == 3 and b"permission denied" in denied.stdout.lower(), denied)
        allowed = run_model(tool_bin, ["tool", "mcp__direct-fixture__echo", json.dumps({"text": "hi"}),
                                       "--workspace", str(model_ws), "--yes",
                                       "--parent-call", "model-call-9", "--json"])
        allowed_payload = json.loads(allowed.stdout) if allowed.returncode == 0 else {}
        check("approved runtime MCP call returns tool result",
              allowed.returncode == 0 and "echo:hi" in allowed_payload.get("content", ""),
              (allowed, allowed_payload))
        model_audit = model_state / "harness/mcp/audit.ndjson"
        model_audit_text = model_audit.read_text() if model_audit.exists() else ""
        check("runtime MCP audit carries parent call identity",
              '"parent_call":"model-call-9"' in model_audit_text
              and '"server":"direct-fixture"' in model_audit_text, model_audit_text[-400:])
        hidden = run_model(tool_bin, ["tool", "mcp__direct-fixture__fail", "{}",
                                      "--workspace", str(model_ws), "--yes", "--json"])
        check("hidden MCP tool is not callable from the runtime",
              hidden.returncode != 0 and b"disabled by configuration" in hidden.stdout + hidden.stderr,
              hidden)
        searched = run_model(tool_bin, ["tool", "tool_search", json.dumps({"query": "echo", "limit": 8}),
                                        "--workspace", str(model_ws), "--yes", "--json"])
        search_outer = json.loads(searched.stdout) if searched.returncode == 0 else {}
        search_inner = json.loads(search_outer.get("content", "{}")) if search_outer else {}
        search_names = {tool.get("name") for tool in search_inner.get("tools", [])}
        check("deferred tool_search returns only deferred matching schemas",
              searched.returncode == 0 and "mcp__deferred-fixture__echo" in search_names
              and "mcp__direct-fixture__echo" not in search_names,
              (searched, search_names))
        script = (
            "const ns = describeNamespace('mcp.cm-fixture');"
            "const r = tool('mcp__cm-fixture__echo', {text: 'via-script'});"
            "const b = tool('mcp__cm-fixture__big', {size: 100000});"
            "return {ns: ns ? ns.name : null,"
            " names: ns ? ns.tools.map(t => t.name).sort() : [],"
            " echo: r.includes('echo:via-script'), bigLen: b.length};"
        )
        cm = run_model(codemode_bin, ["--workspace", str(model_ws), "--runtime", str(tool_bin),
                                      "--code", script, "--yes", "--json"])
        cm_payload = json.loads(cm.stdout) if cm.returncode == 0 else {}
        cm_value = cm_payload.get("value", {}) if isinstance(cm_payload, dict) else {}
        cm_names = set(cm_value.get("names", [])) if isinstance(cm_value, dict) else set()
        check("Code Mode presents structured MCP namespaces and receives complete results",
              cm.returncode == 0 and isinstance(cm_value, dict)
              and cm_value.get("ns") == "mcp.cm-fixture"
              and {"mcp__cm-fixture__echo", "mcp__cm-fixture__big"}.issubset(cm_names)
              and cm_value.get("echo") is True and cm_value.get("bigLen", 0) > 90000,
              (cm, cm_value))
        model_audit_text = model_audit.read_text() if model_audit.exists() else ""
        check("Code Mode MCP calls carry codemode parent identity in audit",
              '"server":"cm-fixture","tool":"echo"' in model_audit_text
              and '"parent_call":"codemode-' in model_audit_text, model_audit_text[-500:])

        # ---- manager exposure mutation and shared resident daemon --------
        write_servers(root, [fixture_server("exp-fixture")])
        got = run_cwd(root, root, "get-exposure", "exp-fixture", "--json")
        got_data = json.loads(got.stdout) if got.returncode == 0 else {}
        check("get-exposure reports server mode and overrides",
              got.returncode == 0 and got_data.get("exposure") == "direct"
              and got_data.get("toolOverrides") == {}, got)
        updated = run_cwd(root, root, "set-exposure", "exp-fixture", "codemode",
                          "--tool-override", "echo=hidden", "--tool-override", "fail=direct")
        check("set-exposure updates mode and overrides", updated.returncode == 0
              and b"exposure exp-fixture codemode" in updated.stdout, updated)
        got = run_cwd(root, root, "get-exposure", "exp-fixture", "--json")
        got_data = json.loads(got.stdout) if got.returncode == 0 else {}
        check("exposure mutation persists",
              got.returncode == 0 and got_data.get("exposure") == "codemode"
              and got_data.get("toolOverrides") == {"echo": "hidden", "fail": "direct"},
              got_data)
        exposed = run_cwd(root, root, "tools", "exp-fixture", "--exposed", "--json")
        exposed_tools = {row["name"]: row["exposure"] for row in json.loads(exposed.stdout)["tools"]} if exposed.returncode == 0 else {}
        check("exposure mutation changes effective per-tool exposure",
              exposed.returncode == 0 and exposed_tools == {"echo": "hidden", "fail": "direct"}, exposed)
        cleared = run_cwd(root, root, "set-exposure", "exp-fixture", "deferred", "--clear-overrides")
        got = run_cwd(root, root, "get-exposure", "exp-fixture", "--json")
        got_data = json.loads(got.stdout) if got.returncode == 0 else {}
        check("clear-overrides resets overrides",
              cleared.returncode == 0 and got_data.get("exposure") == "deferred"
              and got_data.get("toolOverrides") == {}, (cleared, got_data))
        bad_exposure = run_cwd(root, root, "set-exposure", "exp-fixture", "bogus")
        unknown_exposure = run_cwd(root, root, "set-exposure", "missing", "direct")
        check("exposure mutation rejects invalid inputs",
              bad_exposure.returncode == 1 and unknown_exposure.returncode == 1, (bad_exposure, unknown_exposure))

        write_servers(root, [fixture_server("daemon-fixture", "--pid")])
        started = run_cwd(root, root, "daemon", "start", "--idle-ms", "5000")
        check("resident daemon starts detached", started.returncode == 0
              and (b"daemon started" in started.stdout or b"daemon running" in started.stdout), started)
        status = run_cwd(root, root, "daemon", "status", "--json")
        status_data = json.loads(status.stdout) if status.returncode == 0 else {}
        daemon_pid = status_data.get("pid", 0)
        check("daemon status reports running process",
              status.returncode == 0 and isinstance(daemon_pid, int) and daemon_pid > 0
              and status_data.get("workspace") == str(root),
              status_data)
        first = run_cwd(root, root, "call", "daemon-fixture", "pid", "{}")
        pid1 = content_text(first) if first.returncode == 0 else ""
        second = run_cwd(root, root, "call", "daemon-fixture", "pid", "{}")
        pid2 = content_text(second) if second.returncode == 0 else ""
        check("resident connection is shared across CLI calls",
              first.returncode == 0 and second.returncode == 0 and pid1 and pid2 == pid1,
              (first, second, pid1, pid2))
        status = run_cwd(root, root, "daemon", "status", "--json")
        status_data = json.loads(status.stdout) if status.returncode == 0 else {}
        check("daemon status reports resident connection count",
              status_data.get("residents", 0) == 1, status_data)
        os.kill(int(pid1), 9)
        time.sleep(0.15)
        third = run_cwd(root, root, "call", "daemon-fixture", "pid", "{}")
        pid3 = content_text(third) if third.returncode == 0 else ""
        check("resident connection reconnects after server exit",
              third.returncode == 0 and pid3 and pid3 != pid1, (third, pid1, pid3))
        tail = run_cwd(root, root, "logs", "daemon-fixture", "--lines", "50")
        check("daemon resident events are logged",
              tail.returncode == 0 and b"event=resident" in tail.stdout
              and b"action=reconnect" in tail.stdout, tail)
        stopped = run_cwd(root, root, "daemon", "stop")
        check("daemon stop succeeds", stopped.returncode == 0 and b"daemon stopped" in stopped.stdout, stopped)
        after_stop = run_cwd(root, root, "daemon", "status", "--json")
        check("daemon status is stopped after shutdown", after_stop.returncode == 1, after_stop)
        socket_left = list((root / "state/harness/mcp").glob("daemon-*.sock"))
        check("daemon removes socket on shutdown", socket_left == [], socket_left)
        alive = True
        for _ in range(30):
            try:
                os.kill(int(pid3), 0)
                time.sleep(0.05)
            except ProcessLookupError:
                alive = False
                break
        check("daemon cleanup terminates resident server", not alive, pid3)
        time.sleep(0.2)
        idle_started = run_cwd(root, root, "daemon", "start", "--idle-ms", "500")
        check("short-idle daemon starts", idle_started.returncode == 0, idle_started)
        time.sleep(1.1)
        idle_status = run_cwd(root, root, "daemon", "status", "--json")
        idle_socket = list((root / "state/harness/mcp").glob("daemon-*.sock"))
        check("idle daemon exits and cleans its socket",
              idle_status.returncode == 1 and idle_socket == [], (idle_status, idle_socket))

        # ---- extension session registrations, source attribution, precedence ----
        ext_ws = root / "ext-ws"
        (ext_ws / ".harness").mkdir(parents=True)
        write_servers(root, [fixture_server("user-srv"), fixture_server("dup-srv")])
        write_project_servers(ext_ws / ".harness/mcp.json", [
            fixture_server("proj-srv"),
            {"name": "user-srv", "enabled": False, "timeout_ms": 5000},
        ])
        trust_ext = run_cli(root, "content", "trust", "add", ext_ws)
        check("extension test workspace trust added", trust_ext.returncode == 0, trust_ext)
        ext_session = "ext-session"
        ext_decl = json.dumps(fixture_server("ext-srv"), separators=(",", ":")).encode()
        dup_decl = json.dumps({"name": "dup-srv", "transport": "stdio", "command": "/bin/false",
                               "args": []}).encode()
        reg_one = run_cli(root, "extension", "mcp-register", "ext-a", "--session", ext_session,
                          input_bytes=ext_decl)
        reg_two = run_cli(root, "extension", "mcp-register", "ext-a", "--session", ext_session,
                          input_bytes=dup_decl)
        check("extension MCP session registrations accepted",
              reg_one.returncode == 0 and reg_two.returncode == 0, (reg_one, reg_two))
        ext_env = {"HARNESS_SESSION_NAME": ext_session}
        ext_rows = run_cwd(root, ext_ws, "rows", extra_env=ext_env)
        lines = ext_rows.stdout.decode().splitlines()
        row_map = {line.split("\t")[0]: line.split("\t") for line in lines if line}
        check("manager rows include seven-column source attribution",
              ext_rows.returncode == 0
              and row_map.get("user-srv") == ["user-srv", "stdio", "0", "direct", "5000", "default", "file:project"]
              and row_map.get("dup-srv") == ["dup-srv", "stdio", "1", "direct", "5000", "default", "file:user"]
              and row_map.get("proj-srv") == ["proj-srv", "stdio", "1", "direct", "5000", "default", "file:project"]
              and row_map.get("ext-srv") == ["ext-srv", "stdio", "1", "direct", "5000", "default", "extension:ext-a"],
              ext_rows)
        ext_list = run_cwd(root, ext_ws, "list", "--json", extra_env=ext_env)
        list_map = {s["name"]: s for s in json.loads(ext_list.stdout)["servers"]} if ext_list.returncode == 0 else {}
        check("manager list includes extension servers and source precedence",
              ext_list.returncode == 0
              and list_map.get("dup-srv", {}).get("source") == "file:user"
              and list_map.get("user-srv", {}).get("source") == "file:project"
              and list_map.get("user-srv", {}).get("enabled") is False
              and list_map.get("proj-srv", {}).get("source") == "file:project"
              and list_map.get("ext-srv", {}).get("source") == "extension:ext-a", list_map)
        ext_tools = run_cwd(root, ext_ws, "tools", "ext-srv", extra_env=ext_env)
        check("extension MCP declaration is usable at runtime",
              ext_tools.returncode == 0 and b'"name":"echo"' in ext_tools.stdout, ext_tools)
        ext_call = run_cwd(root, ext_ws, "call", "ext-srv", "echo", '{"text":"from-ext"}', "--yes",
                           extra_env=ext_env)
        check("extension MCP call executes through manager",
              ext_call.returncode == 0
              and content_text(ext_call) == "echo:from-ext", ext_call)
        unreg = run_cli(root, "extension", "mcp-unregister", "ext-a", "ext-srv", "--session", ext_session)
        rows_after = run_cwd(root, ext_ws, "rows", extra_env=ext_env)
        check("extension unregistration removes server from manager rows",
              unreg.returncode == 0 and b"ext-srv" not in rows_after.stdout, (unreg, rows_after))
    print("ok: MCP integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
