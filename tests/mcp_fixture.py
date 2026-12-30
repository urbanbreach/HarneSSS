#!/usr/bin/env python3
"""Deterministic stdio MCP fixture used by offline integration tests."""
from __future__ import annotations

import json
import os
import sys
import time


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def modern_meta_valid(request: dict) -> bool:
    params = request.get("params")
    if not isinstance(params, dict):
        return False
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        return False
    if meta.get("io.modelcontextprotocol/protocolVersion") != "2026-07-28":
        return False
    return isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict)


def main() -> int:
    note = ""
    if "--note" in sys.argv:
        index = sys.argv.index("--note")
        if index + 1 < len(sys.argv):
            note = sys.argv[index + 1]
    collide = "--collide" in sys.argv
    callbacks = "--callbacks" in sys.argv
    tui_elicit = "--tui-elicit" in sys.argv
    big = "--big" in sys.argv
    stderr_diag = "--stderr" in sys.argv
    pid_tool = "--pid" in sys.argv
    paginate = "--paginate" in sys.argv or os.environ.get("MCP_FIXTURE_PAGINATE") == "1"
    paginate_tools = "--paginate-tools" in sys.argv or os.environ.get("MCP_FIXTURE_PAGINATE_TOOLS") == "1"
    require_modern = os.environ.get("MCP_FIXTURE_REQUIRE_MODERN") == "1"
    callback_log = ""
    if "--callback-log" in sys.argv:
        index = sys.argv.index("--callback-log")
        if index + 1 < len(sys.argv):
            callback_log = sys.argv[index + 1]
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            request = json.loads(raw)
        except json.JSONDecodeError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        rid = request.get("id")
        method = request.get("method")
        req_params = request.get("params")
        if not isinstance(req_params, dict):
            req_params = {}
        cursor_present = "cursor" in req_params
        cursor_value = req_params.get("cursor")
        if require_modern and method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "initialize is not supported in modern mode"}})
            continue
        if require_modern and method in (
            "tools/list", "tools/call", "resources/list", "resources/read",
            "resources/templates/list", "prompts/list", "prompts/get",
        ) and not modern_meta_valid(request):
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "modern _meta is required"}})
            continue
        if method == "server/discover":
            if not modern_meta_valid(request):
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "invalid modern _meta"}})
                continue
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "supportedVersions": ["2026-07-28"],
                "protocolVersion": "2026-07-28",
                "capabilities": {"tools": {"listChanged": False}, "resources": {}, "prompts": {}},
                "serverInfo": {"name": "fixture", "version": "1.0.0"},
                "instructions": "Fixture instructions"}})
        elif method == "initialize":
            if stderr_diag:
                sys.stderr.write("fixture stderr diagnostic\n")
                sys.stderr.flush()
            send({"jsonrpc": "2.0", "method": "notifications/message",
                  "params": {"level": "info", "data": "booting"}})
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "fixture", "version": "1.0.0"},
                "instructions": "Fixture instructions"}})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            if paginate_tools and cursor_present and (
                not isinstance(cursor_value, str) or cursor_value != "tools-2"
            ):
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown cursor"}})
                continue
            if callbacks and not (paginate_tools and cursor_present):
                callback_checks = [
                    (900, "roots/list", "result"),
                    (901, "sampling/createMessage", "error"),
                    (902, "elicitation/create", "error"),
                    (903, "fixture/unknown", "error"),
                ]
                callback_error = ""
                for callback_id, callback_method, expected in callback_checks:
                    send({"jsonrpc": "2.0", "id": callback_id, "method": callback_method, "params": {}})
                    raw_reply = sys.stdin.readline()
                    try:
                        reply = json.loads(raw_reply)
                    except json.JSONDecodeError:
                        callback_error = f"invalid reply for {callback_method}"
                        break
                    if callback_log:
                        with open(callback_log, "a", encoding="utf-8") as log:
                            log.write(json.dumps({"method": callback_method, "reply": reply}, separators=(",", ":")) + "\n")
                    if reply.get("id") != callback_id or expected not in reply:
                        callback_error = f"unexpected reply for {callback_method}: {reply}"
                        break
                    if expected == "result" and not isinstance(reply["result"].get("roots"), list):
                        callback_error = "roots result must contain roots array"
                        break
                    if expected == "error" and not isinstance(reply["error"].get("code"), int):
                        callback_error = "error reply must contain numeric code"
                        break
                send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
                if callback_error:
                    send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": callback_error}})
                    continue
            tools = [
                {"name": "echo", "description": "Echo text",
                 "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
                {"name": "fail", "description": "Return an error result",
                 "inputSchema": {"type": "object", "properties": {}}},
            ]
            if note:
                tools.append({"name": "note", "description": "Return injected note",
                              "inputSchema": {"type": "object", "properties": {}}})
            if collide:
                tools.extend([
                    {"name": "a.b", "description": "dotted", "annotations": {"readOnlyHint": True},
                     "inputSchema": {"type": "object", "properties": {}}},
                    {"name": "a-b", "description": "dashed", "annotations": {"destructiveHint": True},
                     "inputSchema": {"type": "object", "properties": {}}},
                    {"name": "a b", "description": "spaced",
                     "inputSchema": {"type": "object", "properties": {}}},
                ])
            if big:
                tools.append({"name": "big", "description": "Return a large text result",
                              "inputSchema": {"type": "object", "properties": {"size": {"type": "integer"}}}})
            if pid_tool:
                tools.append({"name": "pid", "description": "Return the fixture process id",
                              "inputSchema": {"type": "object", "properties": {}}})
            if paginate_tools:
                mid = len(tools) // 2
                if mid < 1:
                    mid = 1
                if cursor_present:
                    send({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools[mid:]}})
                else:
                    send({"jsonrpc": "2.0", "id": rid, "result": {
                        "tools": tools[:mid], "nextCursor": "tools-2"}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}})
        elif method == "resources/list":
            if cursor_present:
                if not isinstance(cursor_value, str) or cursor_value != "page-2":
                    send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown cursor"}})
                    continue
                send({"jsonrpc": "2.0", "id": rid, "result": {"resources": [
                    {"uri": "fixture://extra", "name": "Extra", "mimeType": "text/plain"}]}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": {"resources": [
                    {"uri": "fixture://readme", "name": "Readme", "mimeType": "text/plain"},
                    {"uri": "fixture://image", "name": "Image", "mimeType": "image/png"},
                    {"uri": "ui://widget", "name": "App Widget", "mimeType": "text/html"}],
                    "nextCursor": "page-2"}})
        elif method == "resources/templates/list":
            templates = [
                {"uriTemplate": "fixture://item/{id}", "name": "Fixture item", "mimeType": "text/plain"},
                {"uriTemplate": "ui://widget/{id}", "name": "App widget template", "mimeType": "text/html"}]
            if paginate:
                if cursor_present:
                    if not isinstance(cursor_value, str) or cursor_value != "templates-2":
                        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown cursor"}})
                        continue
                    send({"jsonrpc": "2.0", "id": rid, "result": {"resourceTemplates": templates[:1]}})
                else:
                    send({"jsonrpc": "2.0", "id": rid, "result": {
                        "resourceTemplates": templates[1:], "nextCursor": "templates-2"}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": {"resourceTemplates": templates}})
        elif method == "resources/read":
            uri = request.get("params", {}).get("uri", "")
            if uri == "fixture://readme":
                send({"jsonrpc": "2.0", "id": rid, "result": {"contents": [
                    {"uri": uri, "mimeType": "text/plain", "text": "fixture resource body"}]}})
            elif uri == "fixture://image":
                send({"jsonrpc": "2.0", "id": rid, "result": {"contents": [
                    {"uri": uri, "mimeType": "image/png", "blob": "aGVsbG8="}]}})
            elif uri == "fixture://binary":
                send({"jsonrpc": "2.0", "id": rid, "result": {"contents": [
                    {"uri": uri, "mimeType": "application/octet-stream", "blob": "AAECAwQ="}]}})
            elif uri == "fixture://extra":
                send({"jsonrpc": "2.0", "id": rid, "result": {"contents": [
                    {"uri": uri, "mimeType": "text/plain", "text": "fixture extra resource body"}]}})
            elif uri == "fixture://bad":
                send({"jsonrpc": "2.0", "id": rid, "result": {"contents": [{"uri": uri}]}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown resource"}})
        elif method == "prompts/list":
            prompts = [
                {"name": "review", "description": "Review fixture", "arguments": [{"name": "target", "required": True}]},
                {"name": "Summarize!", "description": "Summarize text", "arguments": [
                    {"name": "text", "required": True}, {"name": "style", "required": False}]}]
            if paginate:
                if cursor_present:
                    if not isinstance(cursor_value, str) or cursor_value != "prompts-2":
                        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown cursor"}})
                        continue
                    send({"jsonrpc": "2.0", "id": rid, "result": {"prompts": prompts[1:]}})
                else:
                    send({"jsonrpc": "2.0", "id": rid, "result": {
                        "prompts": prompts[:1], "nextCursor": "prompts-2"}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": {"prompts": prompts}})
        elif method == "tools/call":
            params = request.get("params", {})
            name = params.get("name")
            arguments = params.get("arguments", {})
            if name == "echo":
                if tui_elicit:
                    send({"jsonrpc": "2.0", "id": 910, "method": "elicitation/create",
                          "params": {"message": "Confirm echo request",
                                     "requestedSchema": {"type": "object",
                                                         "properties": {"ok": {"type": "boolean"}}}}})
                    raw_reply = sys.stdin.readline()
                    try:
                        reply = json.loads(raw_reply)
                    except json.JSONDecodeError:
                        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": "elicitation reply invalid"}})
                        continue
                    if callback_log:
                        with open(callback_log, "a", encoding="utf-8") as log:
                            log.write(json.dumps({"method": "elicitation/create", "reply": reply}, separators=(",", ":")) + "\n")
                    result = reply.get("result", {}) if isinstance(reply, dict) else {}
                    content = result.get("content", {}) if isinstance(result, dict) else {}
                    if reply.get("id") != 910 or result.get("action") != "accept" or content != {"ok": True}:
                        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": f"elicitation rejected: {reply}"}})
                        continue
                text = arguments.get("text", "")
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": f"echo:{text}"}], "isError": False}})
            elif name == "fail":
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": "failed"}], "isError": True}})
            elif name == "pid" and pid_tool:
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": str(os.getpid())}], "isError": False}})
            elif name == "big" and big:
                size = int(arguments.get("size", 200000))
                if size < 1:
                    size = 1
                if size > 1000000:
                    size = 1000000
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": "x" * size}], "isError": False}})
            elif name == "slow":
                send({"jsonrpc": "2.0", "method": "notifications/progress",
                      "params": {"progressToken": "slow-1", "progress": 1, "total": 2}})
                time.sleep(0.35)
                send({"jsonrpc": "2.0", "method": "notifications/progress",
                      "params": {"progressToken": "slow-1", "progress": 2, "total": 2}})
                time.sleep(0.35)
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": "slow:done"}], "isError": False}})
            elif name == "note" and note:
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": note}], "isError": False}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "unknown tool"}})
        else:
            if rid is not None:
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
