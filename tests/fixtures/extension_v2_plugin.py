#!/usr/bin/env python3
"""Deterministic v2 extension fixture used by phase 10 integration tests."""
import json
import base64
import struct
import sys

CAPABILITIES = ["tools", "hooks", "providers", "mcp", "ui"]


def crc32c(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def send_json(row):
    payload = json.dumps(row, separators=(",", ":")).encode()
    frame = b"HNS1" + bytes([1, 0, 0, 0]) + struct.pack("<Q", len(payload)) + struct.pack("<I", crc32c(payload)) + payload
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()


def respond_version(version):
    return 2 if version >= 2 else 1


def respond(request_id, version, payload="", ok=True, error=""):
    send_json({"version": version, "id": request_id, "ok": ok, "payload": payload, "error": error, "protocol": version})


def send_stream(request_id, parts, final_error=""):
    for seq, part in enumerate(parts):
        final = seq == len(parts) - 1
        send_json({"version": 2, "kind": "stream", "id": request_id, "seq": seq,
                   "payload": part, "final": final, "error": final_error if final else ""})


TOOLS = [
    {"name": "echo_text", "description": "Echo text through v2", "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}},
    {"name": "image_tool", "description": "Return text and a tiny image", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "error_tool", "description": "Return an error result", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}},
]

PROVIDER_DOC = {
    "providers": {
        "extprov": {
            "baseUrl": "http://127.0.0.1:9191/v1",
            "api": "openai-completions",
            "models": [
                {"id": "ext-chat", "name": "Ext Chat", "contextWindow": 32000, "maxTokens": 4096},
                {"id": "ext-auto", "name": "Ext Virtual Auto", "type": "virtual", "router": {"strategy": "priority", "routes": [{"provider": "extprov", "id": "ext-chat"}]}},
            ],
        }
    }
}

MCP_SERVERS = [
    {"name": "ext_server", "transport": "stdio", "command": "/bin/echo", "args": ["mcp"], "enabled": True, "timeout_ms": 5000, "protocol_version": "2024-11-05", "exposure": "direct"},
    {"name": "keep_server", "transport": "http", "url": "http://127.0.0.1:9192/mcp", "enabled": True, "timeout_ms": 3000, "exposure": "deferred"},
]


def tool_result_for(operation, payload):
    if operation == "list":
        return json.dumps(TOOLS, separators=(",", ":")), ""
    if operation == "call":
        root = json.loads(payload)
        name = root.get("name")
        args = root.get("arguments") or {}
        if name == "echo_text":
            text = args.get("text")
            if not isinstance(text, str) or not text:
                return None, "text is required"
            result = {"content": [{"type": "text", "text": "echo:" + text}], "structuredContent": {"echo": text}, "isError": False}
            return json.dumps(result, separators=(",", ":")), ""
        if name == "image_tool":
            data = base64.b64encode(b"\x89PNG\r\n\x1a\nfixture").decode()
            result = {"content": [{"type": "text", "text": "image ready"}, {"type": "image", "data": data, "mimeType": "image/png"}], "isError": False}
            return json.dumps(result, separators=(",", ":")), ""
        if name == "error_tool":
            return json.dumps({"content": [{"type": "text", "text": "boom"}], "isError": True}, separators=(",", ":")), ""
        return None, "unknown tool"
    return None, "unsupported tools operation"


def hook_payload(operation, payload):
    if operation == "before-tool":
        root = json.loads(payload)
        args = root.get("arguments") or {}
        text = args.get("text", "") if isinstance(args, dict) else ""
        if text == "deny":
            return {"action": "deny", "reason": "denied by hook"}
        if text == "hookmod":
            return {"action": "modify", "arguments": {"text": "modifed"}}
        return {"action": "allow"}
    if operation == "after-tool":
        root = json.loads(payload)
        content = root.get("result", {}).get("content", "")
        if "afterdeny" in content:
            return {"action": "deny", "reason": "after denied"}
        if "aftermod" in content:
            return {"action": "modify", "content": "hooked:" + content, "uncertain": False, "isError": False}
        return {"action": "allow"}
    if operation == "input":
        root = json.loads(payload)
        text = root.get("text", "")
        if text == "deny":
            return {"action": "deny", "reason": "input denied"}
        if text == "hookmod":
            return {"action": "modify", "payload": json.dumps({"text": "hooked input"}, separators=(",", ":"))}
        return {"action": "allow"}
    if operation == "model-response":
        root = json.loads(payload)
        if root.get("content") == "hookmod":
            return {"action": "modify", "payload": json.dumps({"turn": root.get("turn", 0), "content": "hooked response"}, separators=(",", ":"))}
        return {"action": "allow"}
    return {"action": "allow"}


def ui_document(kind):
    if kind == "dialog":
        return {"version": 1, "kind": "dialog", "id": "dlg1", "title": "Confirm", "text": "Proceed?",
                "children": [{"kind": "button", "id": "ok", "text": "OK", "focusable": True},
                             {"kind": "button", "id": "cancel", "text": "Cancel", "focusable": True}]}
    if kind == "renderer":
        return {"version": 1, "kind": "renderer", "id": "rend1",
                "renderer": {"target": "tool", "name": "echo_text", "capability": "ui", "operation": "render", "extension": "v2ext"},
                "children": [{"kind": "text", "id": "line1", "text": "rendered tool"}]}
    if kind == "editor":
        return {"version": 1, "kind": "editor", "id": "bad1", "title": "bad\u001b[31m", "children": []}
    return {"version": 1, "kind": kind, "id": "x1", "title": "Notice", "text": "Body",
            "children": [{"kind": "button", "id": "ack", "text": "Ack", "focusable": True}]}


def handle(request):
    version = request.get("version", 1)
    request_id = request.get("id", 0)
    operation = request.get("operation", "")
    capability = request.get("capability", "")
    payload = request.get("payload", "")
    if operation == "hello":
        send_json({"version": 1, "id": 0, "ok": True, "payload": json.dumps(CAPABILITIES, separators=(",", ":")), "error": "", "protocol": 2})
        return
    response_version = respond_version(version)
    if capability == "tools":
        value, error = tool_result_for(operation, payload)
        if value is None:
            respond(request_id, response_version, "", ok=False, error=error)
        else:
            respond(request_id, response_version, value)
        return
    if capability == "hooks":
        decision = hook_payload(operation, payload)
        respond(request_id, response_version, json.dumps(decision, separators=(",", ":")))
        return
    if capability == "providers":
        if operation == "models":
            respond(request_id, response_version, json.dumps(PROVIDER_DOC, separators=(",", ":")))
            return
        if operation == "auth":
            provider = json.loads(payload).get("provider", "")
            respond(request_id, response_version, json.dumps({"provider": provider, "methods": ["api_key", "oauth_pkce"], "env": ["EXTPROV_API_KEY"], "login_mode": "interactive", "auth_url": "https://example.invalid/login"}, separators=(",", ":")))
            return
        if operation == "login":
            root = json.loads(payload)
            if "reject" in json.dumps(root.get("credentials", {})):
                respond(request_id, response_version, "", ok=False, error="login rejected")
                return
            if root.get("method") == "device_code":
                respond(request_id, response_version, json.dumps({"status": "device", "verification_url": "https://example.invalid/device", "user_code": "ABCD", "device_code": "dev-code-123", "interval": 5}, separators=(",", ":")))
                return
            respond(request_id, response_version, json.dumps({"status": "ok", "headers": "Authorization: Bearer secret-token\n"}, separators=(",", ":")))
            return
        if operation == "stream":
            send_stream(request_id, [
                'data: {"id":"ext1","model":"ext-chat","choices":[{"delta":{"content":"ext "},"finish_reason":null}]}\n\n',
                'data: {"id":"ext1","model":"ext-chat","choices":[{"delta":{"content":"hello"},"finish_reason":null}]}\n\n',
                'data: {"id":"ext1","model":"ext-chat","choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
            ])
            return
        respond(request_id, response_version, "", ok=False, error="unsupported providers operation")
        return
    if capability == "mcp":
        if operation == "servers":
            send_json({"version": 2, "kind": "notification", "id": 1, "topic": "mcp.register",
                       "payload": json.dumps({"name": "dyn_server", "transport": "http", "url": "http://127.0.0.1:9193/mcp", "exposure": "direct"}, separators=(",", ":"))})
            send_json({"version": 2, "kind": "notification", "id": 2, "topic": "mcp.unregister", "payload": json.dumps({"name": "keep_server"}, separators=(",", ":"))})
            respond(request_id, response_version, json.dumps(MCP_SERVERS, separators=(",", ":")))
            return
        respond(request_id, response_version, "", ok=False, error="unsupported mcp operation")
        return
    if capability == "ui":
        if operation == "render":
            kind = json.loads(payload).get("kind", "notification")
            respond(request_id, response_version, json.dumps(ui_document(kind), separators=(",", ":")))
            return
        respond(request_id, response_version, "", ok=False, error="unsupported ui operation")
        return
    respond(request_id, response_version, "", ok=False, error="unsupported capability")


def main():
    while True:
        header = sys.stdin.buffer.read(20)
        if not header or len(header) < 20:
            return 0
        length = struct.unpack("<Q", header[8:16])[0]
        payload = sys.stdin.buffer.read(length)
        if payload is None or len(payload) < length:
            return 4
        try:
            request = json.loads(payload)
        except Exception:
            return 2
        handle(request)


if __name__ == "__main__":
    sys.exit(main())
