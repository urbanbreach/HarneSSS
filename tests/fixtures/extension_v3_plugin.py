#!/usr/bin/env python3
"""Deterministic protocol v3 extension fixture for integration tests.

Advertises tools, commands, hooks, action, registry, ui, providers, mcp,
runtime, and echo capabilities. Static tools/commands/providers/MCP servers/UI
renderers are served directly; the `register-dynamic` command registers one
entry of every dynamic registry kind through v3 host callbacks, and
`queue-actions` / the `action_tool` tool request deferred host actions.
"""
import json
import struct
import sys

CAPABILITIES = [
    "tools", "commands", "hooks", "action", "registry",
    "ui", "providers", "mcp", "runtime", "echo",
]

DIALOG_FILE_KINDS = ("dialog", "picker", "notification", "widget", "header", "footer", "editor", "renderer")

NEXT_CALLBACK = [100]
REGISTERED = {"dynamic": False}

STATIC_TOOLS = [
    {
        "name": "echo_text",
        "description": "Echo text through protocol v3",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "action_tool",
        "description": "Queue session.rename, model.set, and thinking.set host actions",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]

STATIC_COMMANDS = [
    {"name": "echo", "description": "Echo arguments as a prompt", "argument_hint": "[text]", "completions": []},
    {"name": "notify", "description": "Echo arguments as a message", "argument_hint": "[text]", "completions": []},
    {"name": "register-dynamic", "description": "Register dynamic capabilities via host callbacks", "argument_hint": "", "completions": []},
    {"name": "queue-actions", "description": "Queue session.rename, model.set, and thinking.set", "argument_hint": "", "completions": []},
]

DYN_COMMAND = {
    "name": "dynamic-cmd",
    "description": "Dynamic v3 command",
    "argument_hint": "[arg]",
    "completions": ["red", "blue"],
}

PROVIDER_DOC = {
    "providers": {
        "v3prov": {
            "baseUrl": "http://127.0.0.1:9191/v1",
            "api": "openai-completions",
            "models": [
                {"id": "v3-chat", "name": "V3 Chat", "contextWindow": 32000, "maxTokens": 4096},
                {"id": "v3-auto", "name": "V3 Virtual", "type": "virtual"},
            ],
        }
    }
}

MCP_SERVERS = [
    {
        "name": "v3_static_server",
        "transport": "http",
        "url": "http://127.0.0.1:9192/mcp",
        "enabled": True,
        "timeout_ms": 4000,
        "protocol_version": "2024-11-05",
        "exposure": "direct",
    }
]

DYN_REGISTRATIONS = [
    (
        "tool",
        "dynamic_tool",
        {
            "description": "Dynamic v3 tool",
            "parameters": {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "additionalProperties": False,
            },
            "defaultActive": False,
            "annotations": {"readOnlyHint": True},
        },
    ),
    (
        "command",
        "dynamic-cmd",
        {
            "description": "Dynamic v3 command",
            "argument_hint": "[arg]",
            "completions": ["red", "blue"],
        },
    ),
    ("shortcut", "alt+v", {"command": "dynamic-cmd"}),
    (
        "provider",
        "dynprov",
        {
            "baseUrl": "http://127.0.0.1:9196/v1",
            "api": "openai-completions",
            "models": [{"id": "dyn-chat", "name": "Dyn Chat", "contextWindow": 16000, "maxTokens": 2048}],
        },
    ),
    (
        "mcp",
        "dyn_mcp",
        {
            "name": "dyn_mcp",
            "transport": "http",
            "url": "http://127.0.0.1:9197/mcp",
            "enabled": True,
            "timeout_ms": 3000,
            "protocol_version": "2024-11-05",
            "exposure": "deferred",
        },
    ),
    ("renderer", "card", {"target": "tool", "capability": "ui", "operation": "render"}),
]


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


def read_json():
    header = sys.stdin.buffer.read(20)
    if not header or len(header) < 20:
        return None
    if header[:4] != b"HNS1" or header[4] != 1:
        return None
    length = struct.unpack("<Q", header[8:16])[0]
    if length > 64 * 1024 * 1024:
        return None
    payload = sys.stdin.buffer.read(length)
    if payload is None or len(payload) < length:
        return None
    try:
        return json.loads(payload)
    except Exception:
        return None


def respond_version(version):
    if version >= 3:
        return 3
    if version >= 2:
        return 2
    return 1


def respond(request_id, version, payload="", ok=True, error=""):
    send_json({
        "version": version, "id": request_id, "ok": ok,
        "payload": payload, "error": error, "protocol": version,
    })


def parse_payload(payload):
    if not isinstance(payload, str) or not payload.strip():
        return {}
    try:
        value = json.loads(payload)
    except Exception:
        return None
    return value if isinstance(value, dict) else None


def host_callback(capability, operation, payload):
    NEXT_CALLBACK[0] += 1
    callback_id = NEXT_CALLBACK[0]
    body = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"))
    send_json({
        "version": 3, "kind": "callback", "id": callback_id,
        "capability": capability, "operation": operation, "payload": body,
    })
    while True:
        message = read_json()
        if message is None:
            return {"ok": False, "error": "host closed while awaiting callback"}
        kind = message.get("kind")
        if kind == "cancel":
            return {"ok": False, "error": "callback cancelled"}
        if kind == "callback_response" and message.get("id") == callback_id:
            return message
        if kind == "callback_response" and message.get("id") != callback_id:
            return {"ok": False, "error": "callback response id mismatch"}
        if "id" in message and "ok" in message and message.get("id") == callback_id:
            return message
        if kind in ("notification", "stream"):
            continue
        if "operation" in message:
            respond(message.get("id", 0), respond_version(message.get("version", 3)), "", ok=False, error="extension busy awaiting callback response")


def callback_ok(message):
    return isinstance(message, dict) and bool(message.get("ok"))


def callback_body(message):
    if not isinstance(message, dict):
        return {}
    parsed = parse_payload(message.get("payload", ""))
    return parsed if parsed is not None else {}


def queue_host_actions():
    requests = [
        ("session.rename", {"name": "V3 Renamed"}),
        ("model.set", {"provider": "fake", "model": "fake-v3"}),
        ("thinking.set", {"level": "low"}),
    ]
    results = []
    for operation, payload in requests:
        answer = host_callback("action", operation, payload)
        if not callback_ok(answer):
            return None, "action %s failed: %s" % (operation, answer.get("error", "callback error"))
        body = callback_body(answer)
        if body.get("status") != "queued":
            return None, "action %s did not queue: %r" % (operation, body)
        results.append({"operation": operation, "id": body.get("id"), "status": "queued"})
    return results, ""


def register_dynamic():
    outcomes = []
    for kind, name, definition in DYN_REGISTRATIONS:
        answer = host_callback("registry", "register", {"kind": kind, "name": name, "definition": definition})
        if not callback_ok(answer):
            return None, "registry %s/%s failed: %s" % (kind, name, answer.get("error", "callback error"))
        body = callback_body(answer)
        if body.get("status") != "registered":
            return None, "registry %s/%s did not register: %r" % (kind, name, body)
        outcomes.append("%s=%s" % (kind, name))
    REGISTERED["dynamic"] = True
    return outcomes, ""


def tool_result(name, arguments):
    if name == "echo_text":
        text = arguments.get("text")
        if not isinstance(text, str) or not text:
            return None, "text is required"
        result = {
            "content": [{"type": "text", "text": "echo:" + text}],
            "structuredContent": {"echo": text},
            "isError": False,
        }
        return json.dumps(result, separators=(",", ":")), ""
    if name == "action_tool":
        results, error = queue_host_actions()
        if results is None:
            return None, error
        ids = ",".join(str(item["id"]) for item in results)
        result = {
            "content": [{"type": "text", "text": "queued:" + ids}],
            "structuredContent": {"actions": results},
            "isError": False,
        }
        return json.dumps(result, separators=(",", ":")), ""
    if name == "dynamic_tool":
        value = arguments.get("value", "")
        if not isinstance(value, str):
            return None, "value must be a string"
        result = {
            "content": [{"type": "text", "text": "dynamic:" + value}],
            "structuredContent": {"dynamic": value},
            "isError": False,
        }
        return json.dumps(result, separators=(",", ":")), ""
    return None, "unknown tool"


def command_result(name, arguments):
    if name == "echo":
        return {"action": "prompt", "text": "Extension v3 prompt: " + arguments}, ""
    if name == "notify":
        return {"action": "message", "text": "Extension v3 message: " + arguments}, ""
    if name == "dynamic-cmd":
        return {"action": "prompt", "text": "Dynamic command: " + arguments}, ""
    if name == "register-dynamic":
        outcomes, error = register_dynamic()
        if outcomes is None:
            return None, error
        return {"action": "message", "text": "registered:" + ",".join(outcomes)}, ""
    if name == "queue-actions":
        results, error = queue_host_actions()
        if results is None:
            return None, error
        ids = ",".join(str(item["id"]) for item in results)
        return {"action": "message", "text": "queued:" + ids}, ""
    if name == "flag-register":
        answer = host_callback("registry", "register", {
            "kind": "flag",
            "name": "v3_verbose",
            "definition": {"description": "V3 verbose flag", "type": "boolean", "default": True},
        })
        if not callback_ok(answer):
            return None, "flag register failed: " + str(answer.get("error", "callback error"))
        return {"action": "message", "text": "flag-registered:" + json.dumps(callback_body(answer), separators=(",", ":"), sort_keys=True)}, ""
    if name == "flag-probe":
        answer = host_callback("context", "flag", {"name": "v3_verbose"})
        if not callback_ok(answer):
            return None, "flag probe failed: " + str(answer.get("error", "callback error"))
        return {"action": "message", "text": "flag:" + json.dumps(callback_body(answer), separators=(",", ":"), sort_keys=True)}, ""
    if name == "events-emit":
        answer = host_callback("events", "emit", {"topic": "v3.topic", "data": {"n": 1}})
        if not callback_ok(answer):
            return None, "events emit failed: " + str(answer.get("error", "callback error"))
        return {"action": "message", "text": "emitted:" + json.dumps(callback_body(answer), separators=(",", ":"), sort_keys=True)}, ""
    if name == "pending-register":
        answer = host_callback("registry", "register", {
            "kind": "pending_namespace",
            "name": "v3.pending",
            "definition": {"description": "Pending v3 namespace"},
        })
        if not callback_ok(answer):
            return None, "pending register failed: " + str(answer.get("error", "callback error"))
        return {"action": "message", "text": "pending-registered"}, ""
    if name == "pending-unregister":
        answer = host_callback("registry", "unregister", {
            "kind": "pending_namespace",
            "name": "v3.pending",
        })
        if not callback_ok(answer):
            return None, "pending unregister failed: " + str(answer.get("error", "callback error"))
        return {"action": "message", "text": "pending-unregistered"}, ""
    return None, "unknown command"


def hook_decision(operation, payload):
    if payload is None:
        return {"action": "deny", "reason": "hook payload is not a JSON object"}
    op = operation.replace("-", "_")
    if op in ("before_tool_call", "tool_call", "before_tool"):
        arguments = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
        text = arguments.get("text", "")
        if text == "deny":
            return {"action": "deny", "reason": "denied by hook"}
        if text == "hookmod":
            return {"action": "modify", "arguments": {"text": "modified"}}
        return {"action": "allow"}
    if op in ("after_tool_call", "tool_result", "after_tool"):
        result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        content = result.get("content", "")
        if not isinstance(content, str):
            content = ""
        if "afterdeny" in content:
            return {"action": "deny", "reason": "after denied"}
        if "aftermod" in content:
            return {"action": "modify", "content": "hooked:" + content, "uncertain": False, "isError": False}
        return {"action": "allow"}
    if op == "input":
        text = payload.get("text", "")
        if text == "deny":
            return {"action": "deny", "reason": "input denied"}
        if text == "hookmod":
            return {
                "action": "modify",
                "payload": json.dumps({"text": "hooked input"}, separators=(",", ":")),
            }
        return {"action": "allow"}
    if op == "model_response":
        if payload.get("content") == "hookmod":
            return {
                "action": "modify",
                "payload": json.dumps({"turn": payload.get("turn", 0), "content": "hooked response"}, separators=(",", ":")),
            }
        return {"action": "allow"}
    # Observational and lifecycle events have no fixture-specific mutation.
    return {"action": "allow"}


def rich_children():
    return [
        {
            "kind": "section", "id": "s1", "text": "Status", "style": "underline",
            "children": [
                {
                    "kind": "table", "id": "tbl", "children": [
                        {
                            "kind": "table_row", "id": "r1", "children": [
                                {"kind": "cell", "id": "c1", "text": "Name"},
                                {"kind": "cell", "id": "c2", "text": "Value"},
                            ],
                        }
                    ],
                },
                {
                    "kind": "tabs", "id": "tabs", "children": [
                        {
                            "kind": "tab", "id": "tab1", "text": "Overview", "value": "overview",
                            "focusable": True, "selected": True,
                            "children": [
                                {
                                    "kind": "box", "id": "b1", "children": [
                                        {
                                            "kind": "row", "id": "row1", "children": [
                                                {"kind": "badge", "id": "badge1", "text": "v3"},
                                                {"kind": "progress", "id": "prog1", "percent": 50},
                                            ],
                                        }
                                    ],
                                }
                            ],
                        },
                        {"kind": "tab", "id": "tab2", "text": "Details", "value": "details", "focusable": True},
                    ],
                },
                {
                    "kind": "list", "id": "list1", "children": [
                        {"kind": "list_item", "id": "item1", "text": "One", "value": "1", "focusable": True, "selected": True},
                        {"kind": "list_item", "id": "item2", "text": "Two", "value": "2", "focusable": True},
                    ],
                },
                {"kind": "divider", "id": "div1"},
                {"kind": "spacer", "id": "sp1"},
                {"kind": "input", "id": "inp", "placeholder": "Type", "value": "", "focusable": True},
                {"kind": "button", "id": "btn", "text": "Apply", "focusable": True},
                {
                    "kind": "scroll", "id": "scr", "scroll": 0,
                    "children": [{"kind": "text", "id": "txt1", "text": "Body", "wrap": True}],
                },
            ],
        }
    ]


def ui_document(kind):
    if kind not in DIALOG_FILE_KINDS:
        return None
    document = {
        "version": 1,
        "kind": kind,
        "id": "v3-" + kind,
        "title": "V3 " + kind.title(),
        "text": "Fixture document",
        "theme": ["accent"],
        "focus": "tab1",
        "children": rich_children(),
    }
    if kind == "renderer":
        document["renderer"] = {
            "target": "tool",
            "name": "echo_text",
            "capability": "ui",
            "operation": "render",
            "extension": "v3ext",
        }
    return document


def handle(request):
    request_id = request.get("id", 0)
    version = request.get("version", 3)
    response_version = respond_version(version)
    capability = request.get("capability", "")
    operation = request.get("operation", "")
    payload = request.get("payload", "")

    if operation == "hello":
        send_json({
            "version": 1, "id": 0, "ok": True,
            "payload": json.dumps(CAPABILITIES, separators=(",", ":")),
            "error": "", "protocol": 3,
        })
        return

    if capability == "echo":
        if operation == "echo":
            respond(request_id, response_version, payload if isinstance(payload, str) else "")
        else:
            respond(request_id, response_version, "", ok=False, error="unsupported echo operation")
        return

    if capability == "tools":
        if operation == "list":
            respond(request_id, response_version, json.dumps(STATIC_TOOLS, separators=(",", ":")))
            return
        if operation == "call":
            root = parse_payload(payload)
            if root is None:
                respond(request_id, response_version, "", ok=False, error="invalid tools/call payload")
                return
            value, error = tool_result(root.get("name", ""), root.get("arguments") if isinstance(root.get("arguments"), dict) else {})
            if value is None:
                respond(request_id, response_version, "", ok=False, error=error)
            else:
                respond(request_id, response_version, value)
            return
        respond(request_id, response_version, "", ok=False, error="unsupported tools operation")
        return

    if capability == "commands":
        if operation == "list":
            commands = list(STATIC_COMMANDS)
            if REGISTERED["dynamic"]:
                commands.append(DYN_COMMAND)
            respond(request_id, response_version, json.dumps(commands, separators=(",", ":")))
            return
        if operation == "call":
            root = parse_payload(payload)
            if root is None:
                respond(request_id, response_version, "", ok=False, error="invalid commands/call payload")
                return
            arguments = root.get("arguments", "")
            if not isinstance(arguments, str):
                arguments = ""
            result, error = command_result(root.get("name", ""), arguments)
            if result is None:
                respond(request_id, response_version, "", ok=False, error=error)
            else:
                respond(request_id, response_version, json.dumps(result, separators=(",", ":")))
            return
        respond(request_id, response_version, "", ok=False, error="unsupported commands operation")
        return

    if capability == "hooks":
        parsed = parse_payload(payload)
        decision = hook_decision(operation, parsed)
        respond(request_id, response_version, json.dumps(decision, separators=(",", ":")))
        return

    if capability == "ui":
        if operation == "transform":
            root = parse_payload(payload)
            if root is None:
                respond(request_id, response_version, "", ok=False, error="invalid ui/transform payload")
                return
            target = root.get("target", "markdown")
            name = root.get("name", "markdown")
            if target != "markdown":
                respond(request_id, response_version, "", ok=False, error="unsupported ui transform target")
                return
            text = root.get("text", "")
            if not isinstance(text, str):
                text = "" if text is None else str(text)
            if name == "md":
                result = {"text": "**" + text + "**"}
            elif name == "markdown":
                result = {"text": text.upper()}
            else:
                respond(request_id, response_version, "", ok=False, error="unknown markdown transformer")
                return
            respond(request_id, response_version, json.dumps(result, separators=(",", ":")))
            return
        if operation == "render":
            root = parse_payload(payload) or {}
            if root.get("target") == "entry":
                if root.get("name") != "summary":
                    respond(request_id, response_version, "", ok=False, error="unknown entry renderer")
                    return
                document = {
                    "version": 1,
                    "kind": "notification",
                    "id": "v3-entry",
                    "title": root.get("title", "") if isinstance(root.get("title"), str) else "",
                    "text": "entry:" + str(root.get("name")) + ":" + str(root.get("text", "")),
                    "children": [{"kind": "text", "id": "et1", "text": "entry-body"}],
                }
                respond(request_id, response_version, json.dumps(document, separators=(",", ":")))
                return
            kind = root.get("kind", "notification")
            document = ui_document(kind)
            if document is None:
                respond(request_id, response_version, "", ok=False, error="unsupported UI kind")
                return
            respond(request_id, response_version, json.dumps(document, separators=(",", ":")))
            return
        respond(request_id, response_version, "", ok=False, error="unsupported ui operation")
        return

    if capability == "providers":
        if operation == "models":
            respond(request_id, response_version, json.dumps(PROVIDER_DOC, separators=(",", ":")))
            return
        if operation == "auth":
            root = parse_payload(payload) or {}
            provider = root.get("provider", "v3prov")
            respond(request_id, response_version, json.dumps({
                "provider": provider,
                "methods": ["api_key"],
                "env": ["V3PROV_API_KEY"],
                "login_mode": "interactive",
            }, separators=(",", ":")))
            return
        if operation == "login":
            respond(request_id, response_version, json.dumps({"status": "ok"}, separators=(",", ":")))
            return
        respond(request_id, response_version, "", ok=False, error="unsupported providers operation")
        return

    if capability == "mcp":
        if operation == "servers":
            respond(request_id, response_version, json.dumps(MCP_SERVERS, separators=(",", ":")))
            return
        respond(request_id, response_version, "", ok=False, error="unsupported mcp operation")
        return

    if capability == "runtime":
        if operation == "tick":
            root = parse_payload(payload) or {}
            raw_events = root.get("events") if isinstance(root.get("events"), list) else []
            if raw_events:
                topics = [item.get("topic", "") for item in raw_events if isinstance(item, dict)]
                respond(request_id, response_version, json.dumps({"ok": True, "events": topics}, separators=(",", ":")))
            else:
                respond(request_id, response_version, "{\"ok\":true}")
            return
        respond(request_id, response_version, "", ok=False, error="unsupported runtime operation")
        return

    respond(request_id, response_version, "", ok=False, error="unsupported capability")


def main():
    while True:
        request = read_json()
        if request is None:
            return 0
        if request.get("kind") in ("callback_response", "cancel", "notification", "response", "stream"):
            continue
        handle(request)


if __name__ == "__main__":
    sys.exit(main())
