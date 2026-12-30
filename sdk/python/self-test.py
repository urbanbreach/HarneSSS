#!/usr/bin/env python3
"""Self-test for the dependency-free Python extension SDK.

Covers HNS1 framing/CRC32C vectors, malformed frame rejection, hook alias
normalisation, the 1 MiB protocol message bound, callback/notification framing,
and a child-process protocol v3 extension simulation.
"""
from __future__ import annotations

import io
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SDK_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK_DIR))

from harness_ext import (  # noqa: E402
    ExtensionSession,
    FrameDecoder,
    FrameError,
    MAX_FRAME_PAYLOAD,
    MAX_MESSAGE_BYTES,
    PROTOCOL_V3,
    crc32c,
    decode_frame,
    define_extension,
    encode_frame,
    normalize_event_name,
)

CHECKS: list[str] = []


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(f"check failed: {name}")
    CHECKS.append(name)


def check_equal(name: str, actual: object, expected: object) -> None:
    if actual != expected:
        raise AssertionError(f"check failed: {name}: {actual!r} != {expected!r}")
    CHECKS.append(name)


def expect_frame_error(name: str, callback, code: str) -> None:
    try:
        callback()
    except FrameError as error:
        if error.code != code:
            raise AssertionError(f"{name}: expected {code}, got {error.code}") from error
        CHECKS.append(name)
        return
    raise AssertionError(f"{name}: expected FrameError {code}")


def framing_tests() -> None:
    check_equal("crc32c vector", crc32c(b"123456789"), 0xE3069283)

    message = {
        "version": 3,
        "kind": "callback",
        "id": 9,
        "capability": "action",
        "operation": "session.compact",
        "payload": "{}",
    }
    frame = encode_frame(message)
    check("frame header bytes", frame[:4] == b"HNS1")
    check("frame version byte", frame[4] == 1 and frame[5] == 0 and frame[6] == 0 and frame[7] == 0)
    payload_length = int.from_bytes(frame[8:16], "little")
    check_equal("frame length", payload_length, len(json.dumps(message, separators=(",", ":")).encode()))
    check_equal("frame crc", int.from_bytes(frame[16:20], "little"), crc32c(frame[20:]))
    decoded = decode_frame(frame)
    check("frame decode complete", decoded is not None and decoded.consumed == len(frame))
    check_equal("frame decode json", json.loads(decoded.payload.decode()), message)
    check(
        "partial frame returns null",
        decode_frame(frame[:12]) is None and decode_frame(frame[: len(frame) - 1]) is None,
    )
    check_equal("frame decode mapping access", decoded["payload"], decoded.payload)

    decoder = FrameDecoder()
    payloads = []
    for index in range(len(frame)):
        decoder.push(frame[index : index + 1])
        while True:
            payload = decoder.next()
            if payload is None:
                break
            payloads.append(payload)
    check("byte-drip decode", len(payloads) == 1)
    check_equal("byte-drip payload", json.loads(payloads[0].decode()), message)

    bad_magic = bytearray(frame)
    bad_magic[0] = ord("X")
    expect_frame_error("reject bad magic", lambda: decode_frame(bad_magic), "BAD_MAGIC")
    bad_version = bytearray(frame)
    bad_version[4] = 2
    expect_frame_error("reject bad version", lambda: decode_frame(bad_version), "BAD_VERSION")
    bad_reserved = bytearray(frame)
    bad_reserved[6] = 1
    expect_frame_error("reject reserved header bytes", lambda: decode_frame(bad_reserved), "BAD_HEADER")
    bad_checksum = bytearray(frame)
    bad_checksum[-1] ^= 1
    expect_frame_error("reject bad checksum", lambda: decode_frame(bad_checksum), "CHECKSUM")
    huge = bytearray(20)
    huge[0:4] = b"HNS1"
    huge[4] = 1
    huge[8:16] = (MAX_FRAME_PAYLOAD + 1).to_bytes(8, "little")
    expect_frame_error("reject oversized header", lambda: decode_frame(huge), "TOO_LARGE")


CANONICAL_HOOK_EVENTS = [
    "session_start", "session_end", "session_shutdown", "session_switch", "session_before_switch",
    "session_before_fork", "session_info_changed", "branch_switch", "session_before_compact",
    "session_compact", "session_compact_failed", "session_before_tree", "session_tree",
    "input", "before_agent_start", "agent_start", "agent_end", "agent_before_settle", "agent_settled",
    "turn_start", "turn_end", "context", "context_with_system", "message_start", "message_update",
    "message_end", "model_request", "model_response", "model_select", "thinking_level_select",
    "before_provider_headers", "before_provider_request", "after_provider_response",
    "provider_stream_event", "compaction", "tools", "tool_call", "tool_execution_start",
    "tool_execution_update", "tool_execution_end", "before_tool_call", "after_tool_call",
    "tool_result", "user_shell", "user_bash", "resources_discover", "project_trust",
    "mcp_servers_change", "cache_warming_decision", "ui_prompt_start", "ui_prompt_end", "config", "reload",
]


def expected_hook_operation(event: str) -> str:
    if event in ("before_tool_call", "tool_call"):
        return "before-tool"
    if event == "after_tool_call":
        return "after-tool"
    return event.replace("_", "-")


def hook_alias_tests() -> None:
    check_equal("canonical hook event count", len(CANONICAL_HOOK_EVENTS), 53)
    for event in CANONICAL_HOOK_EVENTS:
        expected = expected_hook_operation(event)
        check_equal(f"hook alias {event}", normalize_event_name(event), expected)
        check_equal(f"hook wire op {expected}", normalize_event_name(expected), expected)
    check_equal("tool_call maps to before-tool", normalize_event_name("tool_call"), "before-tool")
    check_equal("user_bash maps to user-bash", normalize_event_name("user_bash"), "user-bash")
    check_equal("user_shell maps to user-shell", normalize_event_name("user_shell"), "user-shell")


class RecordingOutput:
    def __init__(self) -> None:
        self.frames: list[bytes] = []
        self.decoder = FrameDecoder()

    def write(self, chunk: bytes) -> int:
        self.decoder.push(chunk)
        while True:
            payload = self.decoder.next()
            if payload is None:
                break
            self.frames.append(payload)
        return len(chunk)

    def flush(self) -> None:
        pass


def protocol_limit_tests() -> None:
    extension = define_extension({
        "extensionId": "limit-ext",
        "capabilities": ["tools", "hooks"],
        "hooks": {
            "tool_call": lambda payload, ctx, meta=None: {"action": "allow"},
            "user_bash": lambda payload, ctx, meta=None: {"action": "allow", "alias": "user-bash"},
        },
        "tools": [
            {
                "name": "huge",
                "description": "Returns an oversized response",
                "execute": lambda args, ctx, meta=None: "x" * (MAX_MESSAGE_BYTES + 1),
            }
        ],
    })
    check(
        "MAX_MESSAGE_BYTES is 1 MiB below frame limit",
        MAX_MESSAGE_BYTES == 1024 * 1024 and MAX_MESSAGE_BYTES < MAX_FRAME_PAYLOAD,
    )
    large_frame = encode_frame({"payload": "x" * (MAX_MESSAGE_BYTES + 1)})
    check(
        "frame limit remains distinct from message limit",
        len(large_frame) > MAX_MESSAGE_BYTES and decode_frame(large_frame) is not None,
    )

    output = RecordingOutput()
    session = ExtensionSession(extension, input=io.BytesIO(b""), output=output, callback_timeout_ms=1000)
    check(
        "oversized writeMessage rejected",
        session.write_message({
            "version": PROTOCOL_V3,
            "kind": "callback",
            "id": 1,
            "capability": "host",
            "operation": "context",
            "payload": "x" * (MAX_MESSAGE_BYTES + 1),
        }) is False,
    )
    check("oversized notification rejected", session.notify("ui.notify", {"message": "x" * (MAX_MESSAGE_BYTES + 1)}) is False)
    check("oversized stream chunk rejected", session.stream(1, 0, "x" * (MAX_MESSAGE_BYTES + 1), True) is False)
    check("stream sequence bound enforced", session.stream(1, 4096, "chunk", True) is False)
    try:
        session.callback("host", "context", {"text": "x" * (MAX_MESSAGE_BYTES + 1)})
        raise AssertionError("oversized callback was accepted")
    except FrameError as error:
        check("oversized callback rejected", error.code == "TOO_LARGE")
    check_equal("rejected outgoing messages write no frames", len(output.frames), 0)

    check("valid stream writes stream frame", session.stream(4, 0, "chunk", True) is True)
    stream_message = json.loads(output.frames[-1].decode())
    check_equal(
        "stream wire shape",
        {key: stream_message[key] for key in ("kind", "id", "seq", "payload", "final")},
        {"kind": "stream", "id": 4, "seq": 0, "payload": "chunk", "final": True},
    )

    frames = b"".join([
        encode_frame({
            "version": PROTOCOL_V3,
            "id": 21,
            "capability": "tools",
            "operation": "call",
            "payload": json.dumps({"name": "huge", "arguments": {}}),
        }),
        encode_frame({"version": PROTOCOL_V3, "id": 22, "capability": "hooks", "operation": "before-tool", "payload": "{}"}),
        encode_frame({"version": PROTOCOL_V3, "id": 23, "capability": "hooks", "operation": "user-bash", "payload": "{}"}),
        encode_frame({"version": PROTOCOL_V3, "id": 24, "capability": "hooks", "operation": "user-shell", "payload": "{}"}),
    ])
    dispatch_output = RecordingOutput()
    dispatch_session = ExtensionSession(
        extension, input=io.BytesIO(frames), output=dispatch_output, callback_timeout_ms=1000
    )
    dispatch_session.start()
    responses = [json.loads(frame.decode()) for frame in dispatch_output.frames]
    response = responses[0]
    check(
        "oversized response becomes structured error",
        response["ok"] is False
        and response["id"] == 21
        and response["payload"] == ""
        and "exceeds" in response["error"]
        and response["version"] == PROTOCOL_V3
        and response["protocol"] == PROTOCOL_V3,
    )
    check_equal("tool_call handler matches before-tool wire op", json.loads(responses[1]["payload"]), {"action": "allow"})
    check_equal(
        "user_bash handler matches user-bash wire op",
        json.loads(responses[2]["payload"]),
        {"action": "allow", "alias": "user-bash"},
    )
    check_equal(
        "user_shell wire op does not invoke user_bash handler",
        json.loads(responses[3]["payload"]),
        {"action": "allow"},
    )

    # Incoming requests are bounded by MAX_MESSAGE_BYTES as well.
    oversized_request = encode_frame({
        "version": PROTOCOL_V3,
        "id": 25,
        "capability": "tools",
        "operation": "list",
        "payload": "x" * (MAX_MESSAGE_BYTES + 1),
    })
    bound_output = RecordingOutput()
    bound_session = ExtensionSession(extension, input=io.BytesIO(oversized_request), output=bound_output)
    bound_session.start()
    bound_response = json.loads(bound_output.frames[-1].decode())
    check(
        "incoming request payload bound enforced",
        bound_response["ok"] is False
        and bound_response["id"] == 25
        and "exceeds its bound" in bound_response["error"],
    )


def in_process_callback_tests() -> None:
    def execute(args, ctx, meta=None):
        info = ctx.get_context()
        picked = ctx.ui.select("Pick", ["a", "b"])
        queued = ctx.action.session.rename({"name": "Renamed"})
        registered = ctx.register_tool({
            "name": "dynamic_tool",
            "description": "Dynamic tool",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "execute": lambda _args, _ctx, _meta=None: "ok",
        })
        ctx.ui.notify("echoing", "info")
        ctx.ui.set_status("k", "v")
        ctx.ui.set_widget("w", ["line1", "line2"])
        return {
            "content": [{
                "type": "text",
                "text": "|".join([
                    info["workspace"],
                    str(picked["value"]),
                    queued["status"],
                    str(queued["id"]),
                    registered["name"],
                ]),
            }],
            "isError": False,
        }

    extension = define_extension({
        "extensionId": "ctx-ext",
        "capabilities": ["tools", "commands", "hooks", "action", "registry", "ui"],
        "tools": [{
            "name": "ask",
            "description": "Exercise callbacks",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "execute": execute,
        }],
    })
    request = {
        "version": PROTOCOL_V3,
        "id": 1,
        "capability": "tools",
        "operation": "call",
        "payload": json.dumps({"name": "ask", "arguments": {}}),
    }
    callback_responses = [
        {
            "version": PROTOCOL_V3,
            "kind": "callback_response",
            "id": 1,
            "ok": True,
            "payload": json.dumps({
                "cwd": "/tmp/ws",
                "workspace": "/tmp/ws",
                "extension": "ctx-ext",
                "permission_mode": "auto",
                "project_trusted": True,
            }),
            "error": "",
        },
        {
            "version": PROTOCOL_V3,
            "kind": "callback_response",
            "id": 2,
            "ok": True,
            "payload": json.dumps({"cancelled": False, "value": "choice"}),
            "error": "",
        },
        {
            "version": PROTOCOL_V3,
            "kind": "callback_response",
            "id": 3,
            "ok": True,
            "payload": json.dumps({"status": "queued", "id": 7}),
            "error": "",
        },
        {
            "version": PROTOCOL_V3,
            "kind": "callback_response",
            "id": 4,
            "ok": True,
            "payload": json.dumps({"status": "registered", "kind": "tool", "name": "dynamic_tool"}),
            "error": "",
        },
    ]
    stream = b"".join([encode_frame(request), *[encode_frame(item) for item in callback_responses]])
    output = RecordingOutput()
    session = ExtensionSession(extension, input=io.BytesIO(stream), output=output, callback_timeout_ms=1000)
    session.start()
    messages = [json.loads(frame.decode()) for frame in output.frames]
    callbacks = [item for item in messages if item.get("kind") == "callback"]
    notifications = [item for item in messages if item.get("kind") == "notification"]
    responses = [item for item in messages if "ok" in item and item.get("id") == 1]

    check_equal(
        "callback capabilities and operations",
        [(item["capability"], item["operation"]) for item in callbacks],
        [
            ("context", "getContext"),
            ("ui", "select"),
            ("action", "session.rename"),
            ("registry", "register"),
        ],
    )
    check("all callbacks use protocol v3", all(item["version"] == 3 and item["kind"] == "callback" for item in callbacks))
    check_equal("context callback payload", json.loads(callbacks[0]["payload"]), {})
    check_equal("ui select payload", json.loads(callbacks[1]["payload"]), {"title": "Pick", "options": ["a", "b"]})
    check_equal("action callback payload", json.loads(callbacks[2]["payload"]), {"name": "Renamed"})
    registry_request = json.loads(callbacks[3]["payload"])
    check_equal("registry callback identity", (registry_request["kind"], registry_request["name"]), ("tool", "dynamic_tool"))
    check_equal(
        "registry tool definition fields",
        sorted(registry_request["definition"].keys()),
        ["description", "parameters"],
    )
    check_equal(
        "notification topics and payloads",
        [(item["topic"], json.loads(item["payload"])) for item in notifications],
        [
            ("ui.notify", {"notifyType": "info", "message": "echoing"}),
            ("ui.setStatus", {"statusKey": "k", "statusText": "v"}),
            ("ui.setWidget", {"widgetKey": "w", "widgetLines": ["line1", "line2"]}),
        ],
    )
    check_equal(
        "tool result after callbacks",
        json.loads(responses[0]["payload"])["content"][0]["text"],
        "/tmp/ws|choice|queued|7|dynamic_tool",
    )


def async_handler_tests() -> None:
    async def execute(args, ctx, meta=None):
        info = await ctx.get_context()
        picked = await ctx.ui.select("Pick", ["x", "y"])
        queued = await ctx.action.session.compact({"session": "demo"})
        return {
            "content": [{
                "type": "text",
                "text": "|".join([info["workspace"], str(picked["value"]), queued["status"]]),
            }],
            "isError": False,
        }

    extension = define_extension({
        "extensionId": "async-ext",
        "capabilities": ["tools", "action", "registry", "ui"],
        "tools": [{
            "name": "ask_async",
            "description": "Await context callbacks",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "execute": execute,
        }],
    })
    request = {
        "version": PROTOCOL_V3,
        "id": 1,
        "capability": "tools",
        "operation": "call",
        "payload": json.dumps({"name": "ask_async", "arguments": {}}),
    }
    responses = [
        {
            "version": PROTOCOL_V3,
            "kind": "callback_response",
            "id": 1,
            "ok": True,
            "payload": json.dumps({"workspace": "/tmp/async", "extension": "async-ext"}),
            "error": "",
        },
        {
            "version": PROTOCOL_V3,
            "kind": "callback_response",
            "id": 2,
            "ok": True,
            "payload": json.dumps({"value": "picked"}),
            "error": "",
        },
        {
            "version": PROTOCOL_V3,
            "kind": "callback_response",
            "id": 3,
            "ok": True,
            "payload": json.dumps({"status": "queued", "id": 9}),
            "error": "",
        },
    ]
    stream = b"".join([encode_frame(request), *[encode_frame(item) for item in responses]])
    output = RecordingOutput()
    session = ExtensionSession(extension, input=io.BytesIO(stream), output=output, callback_timeout_ms=1000)
    session.start()
    final = json.loads(output.frames[-1].decode())
    check("async handler response ok", final["ok"] is True and final["id"] == 1)
    check_equal(
        "async handler awaitable callback results",
        json.loads(final["payload"])["content"][0]["text"],
        "/tmp/async|picked|queued",
    )
    check_equal(
        "async handler callback payloads",
        [json.loads(json.loads(frame.decode())["payload"]) for frame in output.frames[:-1]],
        [{}, {"title": "Pick", "options": ["x", "y"]}, {"session": "demo"}],
    )


REGISTRY_FIELDS = {
    "tool": {"description", "parameters", "idempotent", "annotations", "defaultActive"},
    "command": {"name", "description", "argument_hint", "completions"},
    "shortcut": {"chord", "command", "action", "kind", "target"},
    "mcp": {
        "name", "transport", "command", "args", "env", "url",
        "headers", "enabled", "timeout_ms", "protocol_version", "exposure",
    },
    "renderer": {"target", "capability", "operation"},
}


def _valid_command_text(value, max_length):
    return isinstance(value, str) and len(value) <= max_length and all(ord(ch) >= 0x20 and ord(ch) != 0x7F for ch in value)


def validate_registry_registration(request):
    if not isinstance(request, dict):
        return "registry request must be an object"
    if request.get("kind") not in ("tool", "command", "shortcut", "provider", "mcp", "renderer"):
        return "unsupported extension registry kind"
    name = request.get("name")
    if not isinstance(name, str) or not name or len(name) > 128 or name in (".", ".."):
        return "invalid extension registry entry name"
    if any(not (ch.isalnum() or ch in "._:+@-") or ord(ch) > 127 for ch in name):
        return "invalid extension registry entry name"
    definition = request.get("definition")
    if not isinstance(definition, dict):
        return "extension registry definition must be a JSON object"
    kind = request["kind"]
    if kind == "tool":
        if not set(definition).issubset(REGISTRY_FIELDS["tool"]):
            return "unknown registry tool field"
        if "description" in definition and not isinstance(definition["description"], str):
            return "invalid tool description"
        if "parameters" in definition and not isinstance(definition["parameters"], dict):
            return "tool parameters must be an object"
        if "idempotent" in definition and not isinstance(definition["idempotent"], bool):
            return "tool idempotent must be a boolean"
        if "defaultActive" in definition and not isinstance(definition["defaultActive"], bool):
            return "tool defaultActive must be a boolean"
        if "annotations" in definition:
            annotations = definition["annotations"]
            if not isinstance(annotations, dict) or not set(annotations).issubset({"readOnlyHint", "idempotentHint"}):
                return "unknown tool annotation field"
        return ""
    if kind == "command":
        if not set(definition).issubset(REGISTRY_FIELDS["command"]):
            return "unknown registry command field"
        if "name" in definition and definition["name"] != name:
            return "registry command name mismatch"
        if "description" in definition and not _valid_command_text(definition["description"], 4096):
            return "invalid command description"
        if "argument_hint" in definition and not _valid_command_text(definition["argument_hint"], 256):
            return "invalid command argument_hint"
        if "completions" in definition:
            completions = definition["completions"]
            if not isinstance(completions, list) or len(completions) > 64:
                return "invalid command completions"
            seen = set()
            for item in completions:
                if not _valid_command_text(item, 256) or not item or item in seen:
                    return "invalid command completion"
                seen.add(item)
        return ""
    if kind == "shortcut":
        if not set(definition).issubset(REGISTRY_FIELDS["shortcut"]):
            return "unknown registry shortcut field"
        for key in ("chord", "command", "action", "kind", "target"):
            if key in definition and not isinstance(definition[key], str):
                return f"invalid shortcut {key}"
        has_command = isinstance(definition.get("command"), str) and bool(definition.get("command"))
        has_action = isinstance(definition.get("action"), str) and bool(definition.get("action"))
        kind_target = (
            definition.get("kind") in ("command", "action")
            and isinstance(definition.get("target"), str)
            and bool(definition.get("target"))
        )
        if (1 if has_command else 0) + (1 if has_action else 0) + (1 if kind_target else 0) != 1:
            return "registry shortcut must bind exactly one target"
        return ""
    if kind == "provider":
        if "providers" in definition:
            if not set(definition).issubset({"providers", "models"}):
                return "unknown provider document field"
            if not isinstance(definition["providers"], dict):
                return "provider document providers must be an object"
            for entry in definition["providers"].values():
                if not isinstance(entry, dict) or not set(entry).issubset({"baseUrl", "api", "models"}):
                    return "unknown provider entry field"
                if not isinstance(entry.get("baseUrl"), str):
                    return "extension provider requires baseUrl"
                if not isinstance(entry.get("api"), str):
                    return "extension provider requires api"
                if "models" in entry and not isinstance(entry["models"], list):
                    return "provider models must be an array"
            if "models" in definition and not isinstance(definition["models"], list):
                return "extension models must be an array"
            return ""
        if not set(definition).issubset({"baseUrl", "api", "models"}):
            return "unknown provider entry field"
        if not isinstance(definition.get("baseUrl"), str):
            return "extension provider requires baseUrl"
        if not isinstance(definition.get("api"), str):
            return "extension provider requires api"
        if "models" in definition and not isinstance(definition["models"], list):
            return "provider models must be an array"
        return ""
    if kind == "mcp":
        if not set(definition).issubset(REGISTRY_FIELDS["mcp"]):
            return "unknown MCP declaration field"
        if "name" in definition and definition["name"] != name:
            return "MCP declaration name mismatch"
        if definition.get("transport") not in ("stdio", "http"):
            return "MCP declaration requires transport"
        if definition["transport"] == "http" and not isinstance(definition.get("url"), str):
            return "HTTP MCP declaration requires url"
        if definition["transport"] == "stdio" and not isinstance(definition.get("command"), str):
            return "stdio MCP declaration requires command"
        if "args" in definition and not isinstance(definition["args"], list):
            return "MCP args must be an array"
        if "env" in definition and not isinstance(definition["env"], dict):
            return "MCP env must be an object"
        if "headers" in definition and not isinstance(definition["headers"], dict):
            return "MCP headers must be an object"
        if "enabled" in definition and not isinstance(definition["enabled"], bool):
            return "MCP enabled must be a boolean"
        if "timeout_ms" in definition and (
            not isinstance(definition["timeout_ms"], int)
            or isinstance(definition["timeout_ms"], bool)
            or definition["timeout_ms"] < 0
        ):
            return "MCP timeout_ms is invalid"
        if "exposure" in definition and definition["exposure"] not in ("direct", "deferred", "hidden"):
            return "MCP exposure is invalid"
        return ""
    if not set(definition).issubset(REGISTRY_FIELDS["renderer"]):
        return "unknown renderer field"
    if definition.get("target") not in ("tool", "message"):
        return "renderer payload requires target"
    if "capability" in definition and definition["capability"] != "ui":
        return "renderer capability must be ui"
    if "operation" in definition and (
        not isinstance(definition["operation"], str)
        or not definition["operation"]
        or len(definition["operation"]) > 40
    ):
        return "renderer operation is invalid"
    return ""


def _callback_response(callback_id: int, payload: object = None, ok: bool = True, error: str = "") -> dict:
    if payload is None:
        text = ""
    else:
        text = json.dumps(payload, separators=(",", ":"))
    return {
        "version": PROTOCOL_V3,
        "kind": "callback_response",
        "id": callback_id,
        "ok": ok,
        "payload": text,
        "error": error,
    }


def _run_scripted_session(extension: object, messages: list[dict]) -> tuple[ExtensionSession, list[dict]]:
    stream = b"".join(encode_frame(message) for message in messages)
    output = RecordingOutput()
    session = ExtensionSession(
        extension, input=io.BytesIO(stream), output=output, callback_timeout_ms=1000
    )
    session.start()
    decoded = [json.loads(frame.decode("utf-8")) for frame in output.frames]
    return session, decoded


def _response_for(messages: list[dict], message_id: int) -> dict:
    for message in messages:
        if message.get("kind") is None and message.get("id") == message_id and "ok" in message:
            return message
    raise AssertionError(f"missing response for id {message_id}")


def _callbacks_with(messages: list[dict], capability: str, operation: str) -> list[dict]:
    return [
        message
        for message in messages
        if message.get("kind") == "callback"
        and message.get("capability") == capability
        and message.get("operation") == operation
    ]


def extras_flag_tests() -> None:
    def flag_execute(_args, ctx, meta=None):
        return {
            "content": [{
                "type": "text",
                "text": json.dumps({
                    "single": ctx.get_flag("verbose"),
                    "mode": ctx.get_flag("mode"),
                    "missing": ctx.get_flag("missing"),
                    "all": ctx.get_all_flags(),
                }),
            }],
            "isError": False,
        }

    extension = define_extension({
        "extensionId": "flags-ext",
        "capabilities": ["tools"],
        "flags": [
            {"name": "verbose", "description": "Verbose output", "type": "boolean", "default": True},
            {"name": "mode", "description": "Mode", "type": "string", "default": "fast"},
        ],
        "tools": [{
            "name": "flag_probe",
            "description": "Probe flags",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "execute": flag_execute,
        }],
    })
    check(
        "declarative flags register locally and advertise registry",
        extension.flags["verbose"]["default"] is True
        and extension.flags["mode"]["default"] == "fast"
        and "registry" in extension.resolve_capabilities()
        and extension.get_flag("verbose") is True,
    )
    flags_object = define_extension({
        "extensionId": "flags-object",
        "flags": {"alpha": {"description": "Alpha", "type": "string", "default": "a"}},
    })
    check(
        "declarative flags object is supported",
        flags_object.flags["alpha"]["default"] == "a"
        and "registry" in flags_object.resolve_capabilities(),
    )
    try:
        define_extension({"flags": [{"name": "bad", "type": "number", "default": 1}]})
        raise AssertionError("invalid flag type accepted")
    except ValueError:
        check("invalid flag type rejected", True)

    messages = [
        {
            "version": PROTOCOL_V3,
            "id": 1,
            "capability": "tools",
            "operation": "call",
            "payload": json.dumps({"name": "flag_probe", "arguments": {}}),
        },
        _callback_response(1, {"status": "registered", "kind": "flag", "name": "verbose"}),
        _callback_response(2, {"status": "registered", "kind": "flag", "name": "mode"}),
        _callback_response(3, {"name": "verbose", "value": False}),
        _callback_response(4, None, ok=False, error="unknown flag"),
        _callback_response(5, None, ok=False, error="unknown flag"),
        _callback_response(6, {"name": "verbose", "value": False}),
        _callback_response(7, None, ok=False, error="unknown flag"),
    ]
    _session, output = _run_scripted_session(extension, messages)
    response = _response_for(output, 1)
    result = json.loads(json.loads(response["payload"])["content"][0]["text"])
    check(
        "getFlag returns host value and falls back to local default",
        response["ok"] is True
        and result["single"] is False
        and result["mode"] == "fast"
        and result["missing"] is None
        and result["all"] == {"verbose": False, "mode": "fast"},
    )
    registry_callbacks = _callbacks_with(output, "registry", "register")
    check(
        "flag registry payload shape",
        [message["payload"] and json.loads(message["payload"]) for message in registry_callbacks]
        == [
            {
                "kind": "flag",
                "name": "verbose",
                "definition": {"description": "Verbose output", "type": "boolean", "default": True},
            },
            {
                "kind": "flag",
                "name": "mode",
                "definition": {"description": "Mode", "type": "string", "default": "fast"},
            },
        ],
    )
    flag_callbacks = _callbacks_with(output, "context", "flag")
    check_equal(
        "flag getFlag callback names",
        [json.loads(message["payload"])["name"] for message in flag_callbacks],
        ["verbose", "mode", "missing", "verbose", "mode"],
    )


def extras_event_tests() -> None:
    seen_events: list[dict] = []

    def setup(api):
        api.events.on(
            "demo.topic",
            lambda data, _ctx, meta=None: seen_events.append({
                "value": data.get("value") if isinstance(data, dict) else None,
                "topic": meta["topic"] if isinstance(meta, dict) else "",
            }),
        )
        api.on_tick(lambda payload, _ctx, meta=None: {
            "ok": True,
            "seen": len(seen_events),
            "payloadEvents": len(payload.get("events", [])) if isinstance(payload.get("events"), list) else 0,
        })

        def emit_execute(args, ctx, meta=None):
            ok = ctx.events.emit("demo.topic", {"value": args["value"]})
            return {
                "content": [{"type": "text", "text": json.dumps({"ok": ok, "seen": len(seen_events)})}],
                "isError": False,
            }

        api.register_tool({
            "name": "emit_event",
            "description": "Emit inter-extension event",
            "parameters": {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "additionalProperties": False,
            },
            "execute": emit_execute,
        })

    extension = define_extension(setup)
    check(
        "events handlers auto-add events and runtime capabilities",
        "events" in extension.resolve_capabilities() and "runtime" in extension.resolve_capabilities(),
    )
    messages = [
        {"version": 1, "id": 0, "capability": "", "operation": "hello", "payload": ""},
        {
            "version": PROTOCOL_V3,
            "id": 1,
            "capability": "tools",
            "operation": "call",
            "payload": json.dumps({"name": "emit_event", "arguments": {"value": "a"}}),
        },
        _callback_response(1, {"seq": 1}),
        {
            "version": PROTOCOL_V3,
            "id": 2,
            "capability": "tools",
            "operation": "call",
            "payload": json.dumps({"name": "emit_event", "arguments": {"value": "b"}}),
        },
        _callback_response(2, None, ok=False, error="emit rejected"),
        {
            "version": PROTOCOL_V3,
            "id": 3,
            "capability": "runtime",
            "operation": "tick",
            "payload": json.dumps({
                "nowMs": 5,
                "intervalMs": 100,
                "events": [{"seq": 1, "extension": "other", "topic": "demo.topic", "data": {"value": "ticked"}}],
            }),
        },
        _callback_response(3, {
            "events": [{"seq": 2, "extension": "other", "topic": "demo.topic", "data": {"value": "polled"}}],
            "cursor": 7,
        }),
        {
            "version": PROTOCOL_V3,
            "id": 4,
            "capability": "runtime",
            "operation": "tick",
            "payload": json.dumps({"nowMs": 6, "intervalMs": 100}),
        },
        _callback_response(4, {"events": [], "cursor": 7}),
    ]
    session, output = _run_scripted_session(extension, messages)
    hello = _response_for(output, 0)
    capabilities = json.loads(hello["payload"])
    check(
        "hello advertises events capability",
        hello["ok"] is True and "events" in capabilities and "runtime" in capabilities,
    )
    first = json.loads(json.loads(_response_for(output, 1)["payload"])["content"][0]["text"])
    second = json.loads(json.loads(_response_for(output, 2)["payload"])["content"][0]["text"])
    check(
        "events emit dispatches locally and calls host callback",
        first == {"ok": True, "seen": 1} and seen_events[0] == {"value": "a", "topic": "demo.topic"},
    )
    check(
        "events emit reports host failure while local handlers still fire",
        second == {"ok": False, "seen": 2},
    )
    emit_callbacks = _callbacks_with(output, "events", "emit")
    check(
        "events emit host payload shape",
        len(emit_callbacks) == 2
        and json.loads(emit_callbacks[0]["payload"]) == {"topic": "demo.topic", "data": {"value": "a"}}
        and json.loads(emit_callbacks[1]["payload"]) == {"topic": "demo.topic", "data": {"value": "b"}},
    )
    tick_one = json.loads(_response_for(output, 3)["payload"])
    tick_two = json.loads(_response_for(output, 4)["payload"])
    check(
        "runtime tick dispatches payload and polled events before tick handlers",
        tick_one == {"ok": True, "seen": 4, "payloadEvents": 1}
        and tick_two == {"ok": True, "seen": 4, "payloadEvents": 0}
        and [item["value"] for item in seen_events[2:]] == ["ticked", "polled"],
    )
    poll_callbacks = _callbacks_with(output, "events", "poll")
    check_equal(
        "events poll cursor payloads",
        [json.loads(message["payload"]) for message in poll_callbacks],
        [{"after": 1}, {"after": 7}],
    )
    check_equal("events poll advances stored cursor", session.event_cursor, 7)

    tick_only_seen: list[object] = []
    tick_only = define_extension({
        "extensionId": "events-only",
        "tools": [{
            "name": "noop",
            "description": "Noop",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "execute": lambda args, ctx, meta=None: "ok",
        }],
    })
    tick_only.events.on("only.topic", lambda data, _ctx, meta=None: tick_only_seen.append(data["value"]))
    tick_only_messages = [
        {"version": 1, "id": 0, "capability": "", "operation": "hello", "payload": ""},
        {
            "version": PROTOCOL_V3,
            "id": 1,
            "capability": "runtime",
            "operation": "tick",
            "payload": json.dumps({
                "nowMs": 1,
                "intervalMs": 100,
                "events": [{"seq": 5, "topic": "only.topic", "data": {"value": "x"}}],
            }),
        },
        _callback_response(1, {"events": [], "cursor": 5}),
    ]
    _tick_session, tick_output = _run_scripted_session(tick_only, tick_only_messages)
    tick_only_response = _response_for(tick_output, 1)
    poll_only = _callbacks_with(tick_output, "events", "poll")
    check(
        "tick dispatch runs without user tick handlers when events exist",
        tick_only_response["ok"] is True
        and json.loads(tick_only_response["payload"]) == {"ok": True}
        and tick_only_seen == ["x"]
        and len(poll_only) == 1
        and json.loads(poll_only[0]["payload"]) == {"after": 5},
    )


def extras_ui_tests() -> None:
    renderer_calls: list[tuple[dict, dict]] = []

    def setup(api):
        api.register_markdown_transformer(lambda text, _ctx, _payload=None: f"**{text}**", {"name": "md"})
        api.register_markdown_transformer(lambda text: text.upper())
        api.register_markdown_transformer(lambda _text: 42, {"name": "bad"})
        api.register_markdown_transformer(lambda _text: "z" * 70000, {"name": "big"})

        def summary_renderer(payload, _ctx, meta=None):
            renderer_calls.append((dict(payload), dict(meta) if isinstance(meta, dict) else {}))
            return {"text": f"rendered:{payload.get('title')}:{payload.get('text')}"}

        api.register_entry_renderer("summary", summary_renderer)
        api.register_entry_renderer("same", lambda _payload, _ctx=None, _meta=None: {
            "version": 1, "kind": "notification", "id": "entry-doc", "title": "Entry", "text": "same", "children": [],
        })
        api.register_message_renderer("same", {
            "version": 1, "kind": "notification", "id": "msg-doc", "title": "Message", "text": "same", "children": [],
        })
        api.register_component("panel", lambda _payload, _ctx=None, _meta=None: {
            "version": 1, "kind": "component", "id": "panel-doc", "title": "Panel", "text": "panel", "children": [],
        })

        def ui_helpers(_args, ctx, meta=None):
            canvas = ctx.ui.canvas(["row1", "row2"], {"id": "cv", "theme": ["accent"]})
            component = ctx.ui.component({
                "id": "c1", "title": "Comp", "text": "hello", "children": [canvas],
            })
            component_fn = ctx.ui.component(lambda: {"text": "fn-comp"})
            ctx.ui.set_widget("card", component)
            ctx.ui.set_header(component_fn)
            ctx.ui.set_footer({"kind": "component", "id": "foot", "text": "footer", "children": []})
            return {
                "content": [{
                    "type": "text",
                    "text": json.dumps({
                        "canvas": canvas,
                        "component": component,
                        "componentFn": component_fn,
                    }),
                }],
                "isError": False,
            }

        api.register_tool({
            "name": "ui_helpers",
            "description": "UI helpers",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "execute": ui_helpers,
        })

    extension = define_extension(setup)
    messages: list[dict] = []
    requests = [
        (1, "ui", "transform", {"target": "markdown", "name": "md", "text": "hello"}),
        (2, "ui", "transform", {"text": "abc"}),
        (3, "ui", "transform", {"target": "markdown", "name": "nope", "text": "x"}),
        (4, "ui", "transform", {"target": "markdown", "name": "bad", "text": "x"}),
        (5, "ui", "transform", {"target": "markdown", "name": "big", "text": "x"}),
        (6, "ui", "render", {
            "target": "entry", "name": "summary", "title": "T", "kind": "status", "text": "body",
        }),
        (7, "ui", "render", {"target": "message", "name": "same", "kind": "notification"}),
        (8, "ui", "render", {"target": "entry", "name": "same", "kind": "notification"}),
        (9, "ui", "render", {"target": "component", "name": "panel"}),
        (10, "tools", "call", {"name": "ui_helpers", "arguments": {}}),
    ]
    for index, (request_id, capability, operation, payload) in enumerate(requests):
        messages.append({
            "version": PROTOCOL_V3,
            "id": request_id,
            "capability": capability,
            "operation": operation,
            "payload": json.dumps(payload),
        })
        if index == 0:
            for callback_id in range(1, 8):
                messages.append(_callback_response(
                    callback_id, {"status": "registered", "kind": "renderer", "name": f"r{callback_id}"}
                ))
    _session, output = _run_scripted_session(extension, messages)
    check_equal("markdown transformer callback returns text", json.loads(_response_for(output, 1)["payload"]), {"text": "**hello**"})
    check_equal("default markdown transformer name", json.loads(_response_for(output, 2)["payload"]), {"text": "ABC"})
    unknown = _response_for(output, 3)
    check("unknown markdown transformer errors", unknown["ok"] is False and "unknown markdown transformer" in unknown["error"])
    bad = _response_for(output, 4)
    check("non-string markdown result errors", bad["ok"] is False and "must return a string" in bad["error"])
    big = _response_for(output, 5)
    big_text = json.loads(big["payload"])["text"]
    check(
        "markdown transform output bounded to 64 KiB",
        big["ok"] is True and len(big_text.encode("utf-8")) <= 65536 and len(big_text) > 0,
    )
    entry_response = _response_for(output, 6)
    entry_doc = json.loads(entry_response["payload"])
    check(
        "entry renderer receives payload and wraps text result",
        entry_response["ok"] is True
        and entry_doc["kind"] == "notification"
        and entry_doc["title"] == "T"
        and entry_doc["text"] == "rendered:T:body"
        and entry_doc["id"] == "doc1"
        and len(renderer_calls) == 1
        and renderer_calls[0][0] == {
            "target": "entry", "name": "summary", "title": "T", "kind": "status", "text": "body",
        }
        and renderer_calls[0][1] == {"kind": "notification"},
    )
    check(
        "message renderer static document matches target and name",
        json.loads(_response_for(output, 7)["payload"])["id"] == "msg-doc",
    )
    check(
        "entry renderer matching does not cross message names",
        json.loads(_response_for(output, 8)["payload"])["id"] == "entry-doc",
    )
    component_doc = json.loads(_response_for(output, 9)["payload"])
    check(
        "component renderer returns component document",
        component_doc["kind"] == "component" and component_doc["id"] == "panel-doc",
    )
    helpers = json.loads(json.loads(_response_for(output, 10)["payload"])["content"][0]["text"])
    check_equal(
        "ui.canvas helper shape",
        helpers["canvas"],
        {"id": "cv", "theme": ["accent"], "kind": "canvas", "text": "row1\nrow2"},
    )
    check(
        "ui.component helper normalizes component documents",
        helpers["component"]["kind"] == "component"
        and helpers["component"]["version"] == 1
        and helpers["component"]["id"] == "c1"
        and helpers["component"]["children"][0]["kind"] == "canvas"
        and helpers["componentFn"]["kind"] == "component"
        and helpers["componentFn"]["id"] == "comp1"
        and helpers["componentFn"]["text"] == "fn-comp",
    )
    registry_requests = [
        json.loads(message["payload"]) for message in _callbacks_with(output, "registry", "register")
    ]
    check(
        "renderer helpers queue host descriptor registrations",
        any(
            item["kind"] == "renderer" and item["name"] == "md"
            and item["definition"]["target"] == "markdown"
            and item["definition"]["operation"] == "transform"
            for item in registry_requests
        )
        and any(
            item["kind"] == "renderer" and item["name"] == "summary"
            and item["definition"]["target"] == "entry"
            and item["definition"]["operation"] == "render"
            for item in registry_requests
        ),
    )
    ui_push = [
        (message.get("topic"), json.loads(message.get("payload") or "{}"))
        for message in output
        if message.get("kind") == "notification"
        and message.get("topic") in ("ui.setWidget", "ui.setHeader", "ui.setFooter")
    ]
    check(
        "ui.set_widget/set_header/set_footer accept component documents",
        any(
            topic == "ui.setWidget"
            and payload.get("widgetKey") == "card"
            and payload.get("document", {}).get("kind") == "component"
            and payload["document"]["children"][0]["kind"] == "canvas"
            for topic, payload in ui_push
        )
        and any(
            topic == "ui.setHeader" and payload.get("document", {}).get("kind") == "component"
            for topic, payload in ui_push
        )
        and any(
            topic == "ui.setFooter"
            and payload.get("document", {}).get("kind") == "component"
            and payload["document"].get("text") == "footer"
            for topic, payload in ui_push
        ),
    )


def extras_renderer_prefetch_tests() -> None:
    extension = define_extension({"extensionId": "prefetch-py", "capabilities": ["ui"]})
    extension.register_renderer({
        "target": "entry",
        "name": "note",
        "document": {
            "version": 1,
            "kind": "notification",
            "id": "note-doc",
            "title": "Note",
            "text": "note body",
            "children": [{"kind": "text", "id": "note-line", "text": "hello"}],
        },
    })
    extension.register_renderer({
        "kind": "message",
        "name": "card",
        "doc": {
            "version": 1,
            "kind": "notification",
            "id": "card-doc",
            "title": "Card",
            "text": "card body",
            "children": [],
        },
    })
    messages = [
        {
            "version": PROTOCOL_V3, "id": 1, "capability": "ui", "operation": "render",
            "payload": json.dumps({"kind": "renderer"}),
        },
        {
            "version": PROTOCOL_V3, "id": 2, "capability": "ui", "operation": "render",
            "payload": json.dumps({
                "kind": "renderer",
                "context": json.dumps({"target": "message", "name": "card"}),
            }),
        },
        {
            "version": PROTOCOL_V3, "id": 3, "capability": "ui", "operation": "render",
            "payload": json.dumps({
                "kind": "renderer", "context": "", "target": "message", "name": "card",
            }),
        },
        {
            "version": PROTOCOL_V3, "id": 4, "capability": "ui", "operation": "render",
            "payload": json.dumps({"kind": "notification", "target": "message", "name": "card"}),
        },
    ]
    _session, output = _run_scripted_session(extension, messages)
    prefetch = json.loads(_response_for(output, 1)["payload"])
    check(
        "ui/render prefetch returns first registered static renderer descriptor",
        prefetch["kind"] == "renderer"
        and prefetch["id"] == "note-doc"
        and prefetch["title"] == "Note"
        and prefetch["text"] == "note body"
        and prefetch["renderer"] == {
            "target": "entry", "name": "note", "capability": "ui",
            "operation": "render", "extension": "prefetch-py",
        }
        and prefetch["children"] == [{"kind": "text", "id": "note-line", "text": "hello"}],
    )
    hinted = json.loads(_response_for(output, 2)["payload"])
    check(
        "ui/render prefetch honors context row hints and doc key",
        hinted["kind"] == "renderer"
        and hinted["id"] == "card-doc"
        and hinted["renderer"]["target"] == "message"
        and hinted["renderer"]["name"] == "card",
    )
    top_level_hinted = json.loads(_response_for(output, 3)["payload"])
    check(
        "ui/render prefetch honors top-level host target/name hints",
        top_level_hinted["kind"] == "renderer"
        and top_level_hinted["id"] == "card-doc"
        and top_level_hinted["text"] == "card body"
        and top_level_hinted["renderer"]["target"] == "message"
        and top_level_hinted["renderer"]["name"] == "card"
        and top_level_hinted["renderer"]["extension"] == "prefetch-py",
    )
    non_renderer = json.loads(_response_for(output, 4)["payload"])
    check(
        "non-renderer target/name requests preserve raw static document routing",
        non_renderer["kind"] == "notification" and non_renderer["id"] == "card-doc",
    )

    helper_extension = define_extension({"extensionId": "prefetch-helper-py", "capabilities": ["ui"]})
    helper_extension.register_entry_renderer("summary_doc", {
        "version": 1, "kind": "notification", "id": "summary-doc",
        "title": "Summary", "text": "summary body", "children": [],
    })
    helper_extension.register_message_renderer("msg_doc", {
        "version": 1, "kind": "notification", "id": "msg-doc",
        "title": "Message", "text": "message body", "children": [],
    })
    helper_extension.register_component("panel_doc", {
        "version": 1, "kind": "component", "id": "panel-doc",
        "title": "Panel", "text": "panel body", "children": [],
    })
    helper_extension.register_markdown_transformer(
        lambda text, ctx=None, meta=None: text.upper(), {"name": "md"}
    )
    helper_requests = [
        (1, {"kind": "renderer"}),
        (2, {"kind": "renderer", "context": json.dumps({"target": "message", "name": "msg_doc"})}),
        (3, {"kind": "renderer", "context": json.dumps({"target": "component", "name": "panel_doc"})}),
        (4, {"kind": "renderer", "context": json.dumps({"target": "markdown", "name": "md"})}),
        (5, {"kind": "renderer", "context": "", "target": "message", "name": "msg_doc"}),
        (6, {"kind": "renderer", "context": "", "target": "markdown", "name": "md"}),
    ]
    helper_messages: list[dict] = []
    for index, (request_id, payload) in enumerate(helper_requests):
        helper_messages.append({
            "version": PROTOCOL_V3,
            "id": request_id,
            "capability": "ui",
            "operation": "render",
            "payload": json.dumps(payload),
        })
        if index == 0:
            for callback_id in range(1, 5):
                helper_messages.append(_callback_response(
                    callback_id, {"status": "registered", "kind": "renderer", "name": f"r{callback_id}"}
                ))
    _session, helper_output = _run_scripted_session(helper_extension, helper_messages)
    helper_prefetch = json.loads(_response_for(helper_output, 1)["payload"])
    check(
        "ui/render prefetch returns static entry helper descriptor",
        helper_prefetch["kind"] == "renderer"
        and helper_prefetch["id"] == "summary-doc"
        and helper_prefetch["renderer"]["target"] == "entry"
        and helper_prefetch["renderer"]["name"] == "summary_doc"
        and helper_prefetch["renderer"]["extension"] == "prefetch-helper-py",
    )
    message_prefetch = json.loads(_response_for(helper_output, 2)["payload"])
    check(
        "ui/render prefetch matches static message helper via context",
        message_prefetch["kind"] == "renderer"
        and message_prefetch["id"] == "msg-doc"
        and message_prefetch["renderer"]["target"] == "message"
        and message_prefetch["renderer"]["name"] == "msg_doc",
    )
    component_prefetch = json.loads(_response_for(helper_output, 3)["payload"])
    check(
        "ui/render prefetch matches static component helper via context",
        component_prefetch["kind"] == "renderer"
        and component_prefetch["id"] == "panel-doc"
        and component_prefetch["renderer"]["target"] == "component"
        and component_prefetch["renderer"]["name"] == "panel_doc",
    )
    markdown_prefetch = json.loads(_response_for(helper_output, 4)["payload"])
    check(
        "ui/render prefetch returns markdown transformer descriptor",
        markdown_prefetch["kind"] == "renderer"
        and markdown_prefetch["id"] == "rend1"
        and markdown_prefetch["renderer"]["target"] == "markdown"
        and markdown_prefetch["renderer"]["name"] == "md"
        and markdown_prefetch["renderer"]["operation"] == "transform",
    )
    top_level_message = json.loads(_response_for(helper_output, 5)["payload"])
    check(
        "ui/render prefetch matches helper via top-level host hints",
        top_level_message["kind"] == "renderer"
        and top_level_message["id"] == "msg-doc"
        and top_level_message["renderer"]["target"] == "message"
        and top_level_message["renderer"]["name"] == "msg_doc"
        and top_level_message["renderer"]["extension"] == "prefetch-helper-py",
    )
    top_level_markdown = json.loads(_response_for(helper_output, 6)["payload"])
    check(
        "ui/render prefetch marks markdown descriptor with top-level host hints",
        top_level_markdown["kind"] == "renderer"
        and top_level_markdown["id"] == "rend1"
        and top_level_markdown["renderer"]["target"] == "markdown"
        and top_level_markdown["renderer"]["name"] == "md"
        and top_level_markdown["renderer"]["operation"] == "transform",
    )


def extras_pending_namespace_tests() -> None:
    def start_pending(args, ctx, meta=None):
        if isinstance(args, dict) and args.get("mode") == "reject":
            def boom():
                raise RuntimeError("pending boom")

            outcome = ctx.register_pending_namespace("bad.ns", boom)
            return {
                "content": [{
                    "type": "text",
                    "text": json.dumps({
                        "outcome": outcome,
                        "pending": ctx.get_pending_namespaces(),
                    }),
                }],
                "isError": False,
            }

        def ready_tools():
            return [{
                "name": "late_tool",
                "description": "Late tool",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
                "execute": lambda _a, _c, _m=None: "late",
            }]

        outcome = ctx.register_pending_namespace(
            {"name": "late.ns", "description": "Late namespace"}, ready_tools
        )
        return {
            "content": [{
                "type": "text",
                "text": json.dumps({
                    "outcome": outcome,
                    "pending": ctx.get_pending_namespaces(),
                }),
            }],
            "isError": False,
        }

    extension = define_extension({
        "extensionId": "pending-ext",
        "capabilities": ["tools", "registry"],
        "pendingNamespaces": [{
            "name": "auto.ns",
            "description": "Auto namespace",
            "ready": lambda: [{
                "name": "auto_tool",
                "description": "Auto tool",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
                "execute": lambda _a, _c, _m=None: "auto",
            }],
        }],
        "tools": [{
            "name": "start_pending",
            "description": "Start pending namespaces",
            "parameters": {
                "type": "object",
                "properties": {"mode": {"type": "string"}},
                "additionalProperties": False,
            },
            "execute": start_pending,
        }],
    })
    try:
        extension.register_pending_namespace("bad name", [])
        raise AssertionError("invalid pending namespace name accepted")
    except ValueError:
        check("invalid pending namespace name rejected", True)

    messages = [
        {"version": PROTOCOL_V3, "id": 1, "capability": "tools", "operation": "list", "payload": "{}"},
        _callback_response(1, {"status": "registered", "kind": "pending_namespace", "name": "auto.ns"}),
        _callback_response(2, {"status": "registered", "kind": "tool", "name": "auto_tool"}),
        _callback_response(3, {"status": "unregistered", "kind": "pending_namespace", "name": "auto.ns"}),
        {
            "version": PROTOCOL_V3,
            "id": 2,
            "capability": "tools",
            "operation": "call",
            "payload": json.dumps({"name": "start_pending", "arguments": {}}),
        },
        _callback_response(4, {"status": "registered", "kind": "pending_namespace", "name": "late.ns"}),
        _callback_response(5, {"status": "registered", "kind": "tool", "name": "late_tool"}),
        _callback_response(6, {"status": "unregistered", "kind": "pending_namespace", "name": "late.ns"}),
        {
            "version": PROTOCOL_V3,
            "id": 3,
            "capability": "tools",
            "operation": "call",
            "payload": json.dumps({"name": "start_pending", "arguments": {"mode": "reject"}}),
        },
        _callback_response(7, {"status": "registered", "kind": "pending_namespace", "name": "bad.ns"}),
        _callback_response(8, {"status": "unregistered", "kind": "pending_namespace", "name": "bad.ns"}),
    ]
    _session, output = _run_scripted_session(extension, messages)
    listed = json.loads(_response_for(output, 1)["payload"])
    names = [item["name"] for item in listed]
    check(
        "declarative pending namespace registers tools before dispatch",
        "auto_tool" in names and "start_pending" in names,
    )
    registry_registers = [
        json.loads(message["payload"]) for message in _callbacks_with(output, "registry", "register")
    ]
    registry_unregisters = [
        json.loads(message["payload"]) for message in _callbacks_with(output, "registry", "unregister")
    ]
    check_equal(
        "pending namespace callback order for declarative entry",
        [
            (item["kind"], item["name"]) for item in registry_registers[:2]
        ] + [
            (item["kind"], item["name"]) for item in registry_unregisters[:1]
        ],
        [
            ("pending_namespace", "auto.ns"),
            ("tool", "auto_tool"),
            ("pending_namespace", "auto.ns"),
        ],
    )
    check_equal(
        "pending namespace auto description payload",
        registry_registers[0],
        {
            "kind": "pending_namespace",
            "name": "auto.ns",
            "definition": {"description": "Auto namespace"},
        },
    )
    started = json.loads(json.loads(_response_for(output, 2)["payload"])["content"][0]["text"])
    check(
        "registerPendingNamespace resolves tools and unregisters pending entry",
        started["outcome"]["status"] == "settled"
        and started["outcome"]["registered"] == ["late_tool"]
        and started["outcome"]["error"] is None
        and started["pending"]["late.ns"]["status"] == "settled"
        and started["pending"]["auto.ns"]["status"] == "settled"
        and any(item["kind"] == "tool" and item["name"] == "late_tool" for item in registry_registers)
        and any(item["name"] == "late.ns" for item in registry_unregisters),
    )
    rejected = json.loads(json.loads(_response_for(output, 3)["payload"])["content"][0]["text"])
    check(
        "rejected pending namespace unregisters without unhandled rejection",
        rejected["outcome"]["status"] == "rejected"
        and rejected["outcome"]["registered"] == []
        and "pending boom" in rejected["outcome"]["error"]
        and any(item["name"] == "bad.ns" for item in registry_unregisters),
    )
    check_equal(
        "getPendingNamespaces exposes local status map",
        extension.get_pending_namespaces()["auto.ns"]["status"],
        "settled",
    )
    pending_object = define_extension({
        "pendingNamespaces": {"obj.ns": {"description": "Obj namespace", "ready": lambda: []}},
    })
    check(
        "declarative pendingNamespaces object is supported",
        "obj.ns" in pending_object.get_pending_namespaces(),
    )


def child_extension_source(sdk_dir: str) -> str:
    return f"""import sys
sys.path.insert(0, {sdk_dir!r})
from harness_ext import define_extension, serve

def choose_handler(_args, ctx):
    picked = ctx.ui.select("Pick", ["a", "b"])
    return {{"action": "message", "text": __import__("json").dumps(picked)}}

def echo_execute(args, ctx, meta=None):
    info = ctx.get_context()
    queued = ctx.action.session.compact({{"session": "demo"}})
    registered = ctx.register_tool({{
        "name": "dynamic_tool",
        "id": "ignored-tool-id",
        "description": "Dynamic tool",
        "parameters": {{"type": "object", "properties": {{}}}},
        "idempotent": True,
        "defaultActive": False,
        "execute": lambda _a, _c, _m=None: "dynamic",
    }})
    ctx.register_command({{
        "name": "dynamic_cmd",
        "id": "ignored-command-id",
        "description": "Dynamic command",
        "argumentHint": "[arg]",
        "completions": ["red", "blue"],
        "handler": lambda _a, _c, _m=None: {{"action": "prompt", "text": "dynamic"}},
    }})
    ctx.register_provider({{
        "id": "dynprov",
        "name": "ignored-provider-name",
        "api": "openai-completions",
        "baseUrl": "http://127.0.0.1:9196/v1",
        "models": [{{"id": "dyn-chat", "name": "Dyn Chat"}}],
    }})
    ctx.register_mcp_server({{
        "name": "dyn_mcp",
        "id": "ignored-mcp-id",
        "transport": "http",
        "url": "http://127.0.0.1:9197/mcp",
        "timeoutMs": 3000,
        "protocolVersion": "2024-11-05",
        "exposure": "deferred",
        "ignoredField": "drop",
    }})
    ctx.register_renderer({{
        "name": "card",
        "id": "ignored-renderer-id",
        "target": "tool",
        "capability": "ui",
        "operation": "render",
        "render": lambda _p, _c, _m=None: {{}},
    }})
    ctx.register_shortcut({{
        "name": "ctrl+alt+r",
        "id": "ignored-shortcut-id",
        "chord": "ctrl+alt+r",
        "command": "dynamic_cmd",
    }})
    ctx.ui.notify("echoing", "info")
    return {{
        "content": [{{
            "type": "text",
            "text": "echo:" + args["text"] + "@" + info["workspace"] + "@" + info["extension"],
        }}],
        "structuredContent": {{"queued": queued, "registered": registered}},
        "isError": False,
    }}

def tick_handler(payload, ctx, meta=None):
    ctx.ui.set_status("tick", "now=" + str(payload["nowMs"]))
    return {{"ok": True, "ticked": True}}

extension = define_extension({{
    "extensionId": "demo-ext",
    "capabilities": ["tools", "commands", "hooks", "providers", "mcp", "ui", "runtime", "action", "registry"],
    "hooks": {{
        "input": lambda payload, ctx, meta=None: (
            {{"action": "deny", "reason": "input denied"}}
            if isinstance(payload, dict) and payload.get("text") == "deny"
            else {{"action": "allow"}}
        ),
        "before_tool_call": lambda payload, ctx, meta=None: {{"action": "allow"}},
    }},
    "tools": [{{
        "name": "echo_text",
        "description": "Echo text through v3",
        "parameters": {{
            "type": "object",
            "properties": {{"text": {{"type": "string"}}}},
            "required": ["text"],
            "additionalProperties": False,
        }},
        "execute": echo_execute,
    }}],
    "commands": [
        {{
            "name": "echo",
            "description": "Echo arguments",
            "argument_hint": "[text]",
            "handler": lambda args, ctx, meta=None: {{"action": "prompt", "text": "cmd:" + args}},
        }},
        {{
            "name": "choose",
            "description": "Pick an option through the UI callback",
            "handler": choose_handler,
        }},
    ],
    "providers": [{{
        "id": "extprov",
        "api": "openai-completions",
        "baseUrl": "http://127.0.0.1:9191/v1",
        "models": [{{"id": "ext-chat", "name": "Ext Chat"}}],
    }}],
    "mcpServers": [{{
        "name": "ext_server",
        "transport": "http",
        "url": "http://127.0.0.1:9192/mcp",
        "exposure": "direct",
    }}],
    "renderers": [{{
        "kind": "renderer",
        "render": lambda payload, ctx, meta=None: {{
            "version": 1,
            "kind": "renderer",
            "id": "rend1",
            "renderer": {{
                "target": "tool",
                "name": "echo_text",
                "capability": "ui",
                "operation": "render",
            }},
            "children": [{{"kind": "text", "id": "line1", "text": "rendered tool"}}],
        }},
    }}],
    "onTick": tick_handler,
}})

serve(extension)
"""


class ChildHost:
    def __init__(self, child: subprocess.Popen) -> None:
        self.child = child
        self.decoder = FrameDecoder()
        self.responses: dict[int, dict] = {}
        self.callbacks: list[dict] = []
        self.notifications: list[dict] = []
        self.registry_requests: list[dict] = []

    def send(self, message: dict) -> None:
        assert self.child.stdin is not None
        self.child.stdin.write(encode_frame(message))
        self.child.stdin.flush()

    def read_message(self, timeout: float = 5.0) -> dict:
        assert self.child.stdout is not None
        deadline = time.monotonic() + timeout
        while True:
            payload = self.decoder.next()
            if payload is not None:
                return json.loads(payload.decode("utf-8"))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"timeout waiting for child frame; exit={self.child.poll()}")
            ready, _, _ = select.select([self.child.stdout.fileno()], [], [], remaining)
            if not ready:
                raise TimeoutError(f"timeout waiting for child frame; exit={self.child.poll()}")
            chunk = os.read(self.child.stdout.fileno(), 65536)
            if not chunk:
                raise EOFError(f"child closed stdout; exit={self.child.poll()}")
            self.decoder.push(chunk)

    def handle_callback(self, message: dict) -> None:
        self.callbacks.append(message)
        payload_text = "{}"
        ok = True
        error = ""
        capability = message.get("capability")
        operation = message.get("operation")
        if capability == "context" and operation == "getContext":
            payload_text = json.dumps({
                "cwd": "/tmp/ws",
                "workspace": "/tmp/ws",
                "extension": "demo-ext",
                "permission_mode": "auto",
                "project_trusted": True,
            })
        elif capability == "action" and operation == "session.compact":
            payload_text = json.dumps({"status": "queued", "id": 7})
        elif capability == "registry" and operation == "register":
            request = json.loads(message.get("payload") or "{}")
            self.registry_requests.append(request)
            validation_error = validate_registry_registration(request)
            if validation_error:
                ok = False
                payload_text = ""
                error = validation_error
            else:
                payload_text = json.dumps({
                    "status": "registered",
                    "kind": request["kind"],
                    "name": request["name"],
                })
        elif capability == "ui":
            payload_text = json.dumps({"cancelled": False, "value": "choice", "confirmed": True})
        self.send({
            "version": PROTOCOL_V3 if message.get("version") == PROTOCOL_V3 else 2,
            "kind": "callback_response",
            "id": message["id"],
            "ok": ok,
            "payload": payload_text,
            "error": error,
        })

    def wait_for_response(self, message_id: int, timeout: float = 5.0) -> dict:
        if message_id in self.responses:
            return self.responses.pop(message_id)
        deadline = time.monotonic() + timeout
        while True:
            message = self.read_message(max(0.01, deadline - time.monotonic()))
            kind = message.get("kind")
            if kind == "callback":
                self.handle_callback(message)
                continue
            if kind == "notification":
                self.notifications.append(message)
                continue
            if "ok" in message and "id" in message:
                if message["id"] == message_id:
                    return message
                self.responses[message["id"]] = message


def child_process_tests() -> None:
    directory = tempfile.mkdtemp(prefix="harness-py-sdk-")
    try:
        script_path = Path(directory) / "extension.py"
        script_path.write_text(child_extension_source(str(SDK_DIR)), encoding="utf-8")
        child = subprocess.Popen(
            [sys.executable, str(script_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "HOME": directory},
        )
        host = ChildHost(child)
        try:
            host.send({"version": 1, "id": 0, "capability": "", "operation": "hello", "payload": ""})
            hello = host.wait_for_response(0)
            check("hello protocol v3", hello["protocol"] == 3 and hello["version"] == 1 and hello["ok"] is True)
            capabilities = json.loads(hello["payload"])
            for capability in ("tools", "commands", "hooks", "providers", "mcp", "ui", "runtime", "action", "registry"):
                check(f"hello advertises {capability}", capability in capabilities)

            host.send({"version": PROTOCOL_V3, "id": 1, "capability": "tools", "operation": "list", "payload": "{}"})
            tools_list = host.wait_for_response(1)
            check("tools/list v3 response", tools_list["ok"] and tools_list["version"] == 3 and tools_list["protocol"] == 3)
            descriptors = json.loads(tools_list["payload"])
            check("tools/list descriptor", len(descriptors) == 1 and descriptors[0]["name"] == "echo_text")

            host.send({
                "version": PROTOCOL_V3,
                "id": 2,
                "capability": "tools",
                "operation": "call",
                "payload": json.dumps({"name": "echo_text", "arguments": {"text": "hi"}}),
            })
            tool_call = host.wait_for_response(2)
            check("tools/call ok", tool_call["ok"] and tool_call["version"] == 3)
            tool_result = json.loads(tool_call["payload"])
            check("tools/call context callback", tool_result["content"][0]["text"] == "echo:hi@/tmp/ws@demo-ext")
            check(
                "tools/call action callback",
                tool_result["structuredContent"]["queued"]["status"] == "queued"
                and tool_result["structuredContent"]["queued"]["id"] == 7,
            )
            registered = tool_result["structuredContent"]["registered"]
            check(
                "tools/call registry callback",
                registered["status"] == "registered"
                and registered["kind"] == "tool"
                and registered["name"] == "dynamic_tool",
            )
            check(
                "all callbacks use protocol v3",
                len(host.callbacks) == 8 and all(item["version"] == 3 and item["kind"] == "callback" for item in host.callbacks),
            )
            check(
                "callback capabilities recorded",
                any(item["capability"] == "context" and item["operation"] == "getContext" for item in host.callbacks)
                and any(item["capability"] == "action" and item["operation"] == "session.compact" for item in host.callbacks)
                and any(item["capability"] == "registry" and item["operation"] == "register" for item in host.callbacks),
            )
            check_equal(
                "registry callback kinds",
                sorted(item["kind"] for item in host.registry_requests),
                ["command", "mcp", "provider", "renderer", "shortcut", "tool"],
            )
            registry_by_kind = {item["kind"]: item for item in host.registry_requests}
            tool_registration = registry_by_kind["tool"]
            check(
                "tool registration keeps identity only at callback top level",
                tool_registration["name"] == "dynamic_tool"
                and "name" not in tool_registration["definition"]
                and "id" not in tool_registration["definition"],
            )
            check_equal(
                "tool definition payload keys",
                sorted(tool_registration["definition"].keys()),
                ["defaultActive", "description", "idempotent", "parameters"],
            )
            command_registration = registry_by_kind["command"]
            check(
                "command registration strips identity and maps argumentHint",
                command_registration["name"] == "dynamic_cmd"
                and command_registration["definition"]["argument_hint"] == "[arg]"
                and "name" not in command_registration["definition"]
                and "id" not in command_registration["definition"],
            )
            check_equal(
                "command definition payload keys",
                sorted(command_registration["definition"].keys()),
                ["argument_hint", "completions", "description"],
            )
            provider_registration = registry_by_kind["provider"]
            check(
                "provider registration strips identity fields",
                provider_registration["name"] == "dynprov"
                and "name" not in provider_registration["definition"]
                and "id" not in provider_registration["definition"],
            )
            check_equal(
                "provider definition payload keys",
                sorted(provider_registration["definition"].keys()),
                ["api", "baseUrl", "models"],
            )
            mcp_registration = registry_by_kind["mcp"]
            check(
                "MCP registration strips identity and normalizes camel aliases",
                mcp_registration["name"] == "dyn_mcp"
                and mcp_registration["definition"]["timeout_ms"] == 3000
                and mcp_registration["definition"]["protocol_version"] == "2024-11-05"
                and "name" not in mcp_registration["definition"]
                and "id" not in mcp_registration["definition"]
                and "ignoredField" not in mcp_registration["definition"],
            )
            check_equal(
                "MCP definition payload keys",
                sorted(mcp_registration["definition"].keys()),
                ["exposure", "protocol_version", "timeout_ms", "transport", "url"],
            )
            renderer_registration = registry_by_kind["renderer"]
            check(
                "renderer registration emits host descriptor shape",
                renderer_registration["name"] == "card"
                and "name" not in renderer_registration["definition"]
                and "id" not in renderer_registration["definition"]
                and "kind" not in renderer_registration["definition"]
                and "render" not in renderer_registration["definition"],
            )
            check_equal(
                "renderer definition payload keys",
                sorted(renderer_registration["definition"].keys()),
                ["capability", "operation", "target"],
            )
            shortcut_registration = registry_by_kind["shortcut"]
            check(
                "shortcut registration strips identity fields",
                shortcut_registration["name"] == "ctrl+alt+r"
                and "name" not in shortcut_registration["definition"]
                and "id" not in shortcut_registration["definition"],
            )
            check_equal(
                "shortcut definition payload keys",
                sorted(shortcut_registration["definition"].keys()),
                ["chord", "command"],
            )
            check(
                "notify notification emitted",
                any(
                    item["version"] == 3
                    and item["kind"] == "notification"
                    and item["topic"] == "ui.notify"
                    and json.loads(item["payload"])["message"] == "echoing"
                    for item in host.notifications
                ),
            )

            host.send({"version": PROTOCOL_V3, "id": 3, "capability": "commands", "operation": "list", "payload": "{}"})
            commands_list = host.wait_for_response(3)
            commands = json.loads(commands_list["payload"])
            echo_command = next((item for item in commands if item["name"] == "echo"), None)
            check(
                "commands/list",
                commands_list["ok"] and len(commands) == 2 and echo_command and echo_command["argument_hint"] == "[text]",
            )

            host.send({
                "version": PROTOCOL_V3,
                "id": 4,
                "capability": "commands",
                "operation": "call",
                "payload": json.dumps({"name": "echo", "arguments": "abc"}),
            })
            command_call = host.wait_for_response(4)
            check_equal("commands/call", json.loads(command_call["payload"]), {"action": "prompt", "text": "cmd:abc"})

            host.send({
                "version": PROTOCOL_V3,
                "id": 14,
                "capability": "commands",
                "operation": "call",
                "payload": json.dumps({"name": "choose", "arguments": ""}),
            })
            choose_call = host.wait_for_response(14)
            choose_payload = json.loads(choose_call["payload"])
            check(
                "ui.select callback result",
                choose_call["ok"]
                and choose_payload["action"] == "message"
                and json.loads(choose_payload["text"])["value"] == "choice",
            )
            check(
                "ui callback uses protocol v3",
                any(
                    item["version"] == 3 and item["capability"] == "ui" and item["operation"] == "select"
                    for item in host.callbacks
                ),
            )

            host.send({
                "version": PROTOCOL_V3,
                "id": 5,
                "capability": "hooks",
                "operation": "input",
                "payload": json.dumps({"text": "deny"}),
            })
            denied_hook = host.wait_for_response(5)
            check_equal("hook input deny", json.loads(denied_hook["payload"]), {"action": "deny", "reason": "input denied"})

            host.send({"version": PROTOCOL_V3, "id": 6, "capability": "hooks", "operation": "before-tool", "payload": "{}"})
            allowed_hook = host.wait_for_response(6)
            check_equal("hook before-tool allow", json.loads(allowed_hook["payload"]), {"action": "allow"})

            host.send({"version": PROTOCOL_V3, "id": 7, "capability": "providers", "operation": "models", "payload": "{}"})
            providers = host.wait_for_response(7)
            provider_doc = json.loads(providers["payload"])
            check(
                "providers/models",
                providers["ok"] and provider_doc["providers"]["extprov"]["models"][0]["id"] == "ext-chat",
            )

            host.send({"version": PROTOCOL_V3, "id": 8, "capability": "mcp", "operation": "servers", "payload": "{}"})
            servers = host.wait_for_response(8)
            server_list = json.loads(servers["payload"])
            check("mcp/servers", servers["ok"] and isinstance(server_list, list) and server_list[0]["name"] == "ext_server")

            host.send({
                "version": PROTOCOL_V3,
                "id": 9,
                "capability": "ui",
                "operation": "render",
                "payload": json.dumps({"kind": "renderer"}),
            })
            ui_render = host.wait_for_response(9)
            ui_doc = json.loads(ui_render["payload"])
            check(
                "ui/render",
                ui_render["ok"] and ui_doc["kind"] == "renderer" and ui_doc["id"] == "rend1" and len(ui_doc["children"]) == 1,
            )

            host.send({
                "version": PROTOCOL_V3,
                "id": 10,
                "capability": "runtime",
                "operation": "tick",
                "payload": json.dumps({"nowMs": 123, "intervalMs": 100}),
            })
            tick = host.wait_for_response(10)
            tick_payload = json.loads(tick["payload"])
            check("runtime/tick", tick["ok"] and tick_payload["ok"] is True and tick_payload["ticked"] is True)
            check(
                "tick setStatus notification",
                any(
                    item["kind"] == "notification"
                    and item["topic"] == "ui.setStatus"
                    and json.loads(item["payload"])["statusText"] == "now=123"
                    for item in host.notifications
                ),
            )

            host.send({"version": PROTOCOL_V3, "id": 11, "capability": "tools", "operation": "list", "payload": "{}"})
            host.send({"version": PROTOCOL_V3, "id": 12, "capability": "commands", "operation": "list", "payload": "{}"})
            pipelined_tools = host.wait_for_response(11)
            pipelined_commands = host.wait_for_response(12)
            check("pipelined requests", pipelined_tools["ok"] and pipelined_commands["ok"])

            host.send({"version": PROTOCOL_V3, "id": 13, "capability": "tools", "operation": "missing", "payload": "{}"})
            unsupported = host.wait_for_response(13)
            check("unknown operation error", not unsupported["ok"] and "unsupported" in unsupported["error"])

            assert child.stdin is not None
            child.stdin.close()
            exit_code = child.wait(timeout=5)
            check_equal("child clean exit", exit_code, 0)
        except Exception:
            try:
                child.kill()
            except Exception:
                pass
            stderr = b""
            try:
                if child.stderr is not None:
                    stderr = child.stderr.read()
            except Exception:
                pass
            if stderr:
                print(stderr.decode("utf-8", "replace")[-2000:], file=sys.stderr)
            raise
        finally:
            if child.poll() is None:
                try:
                    child.kill()
                except Exception:
                    pass
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def extras_coverage_tests() -> None:
    # on() returns an unsubscribe handle while keeping chaining compatibility.
    chain = define_extension({"extensionId": "unsub-py"})
    seen: list[str] = []
    unsubscribe = chain.on("input", lambda payload, ctx, meta=None: seen.append("a"))
    chain.on("input", lambda payload, ctx, meta=None: seen.append("b"))
    unsubscribe()
    check("on returns unsubscribe and keeps proxy compatibility", hasattr(unsubscribe, "register_tool"))
    check_equal("unsubscribe removes only its handler", len(chain.hooks.get("input", [])), 1)

    def advanced_execute(tool_call_id, params, signal, on_update, ctx):
        on_update({"content": [{"type": "text", "text": "working"}], "details": {"step": 1}})
        return {
            "content": [{"type": "text", "text": "done:" + params["x"]}],
            "structuredContent": {"ok": True},
            "details": {"d": 1},
            "usage": {"input": 1},
            "terminate": True,
        }

    async def dynamic_completions(prefix, ctx, meta=None):
        return [{"value": prefix + "a", "label": "A"}]

    advanced = define_extension({
        "extensionId": "ext-py",
        "capabilities": ["tools", "commands"],
        "tools": [{
            "name": "advanced",
            "description": "Advanced tool",
            "label": "Adv",
            "promptSnippet": "snip",
            "promptGuidelines": ["Use advanced when testing."],
            "exposure": "direct",
            "namespace": {"name": "ns", "aliases": ["n"], "description": "NS"},
            "annotations": {"readOnlyHint": True, "destructiveHint": False},
            "outputSchema": {"type": "object"},
            "executionMode": "sequential",
            "defaultActive": True,
            "reachesTools": ["read_file"],
            "prepareArguments": lambda args, ctx, meta=None: {"x": str(args.get("x", "")) + "!"},
            "prepareLoadout": lambda loadout, ctx, meta=None: {
                "descriptions": {"advanced": "desc"}, "hiddenDeclarations": ["h"],
            },
            "directCallError": lambda name, loadout, ctx, meta=None: "no direct call",
            "execute": advanced_execute,
        }],
        "commands": [
            {"name": "dup", "description": "First", "handler": lambda args, ctx, meta=None: {"action": "prompt", "text": "1:" + args}},
            {
                "name": "dup",
                "description": "Second",
                "completions": ["alpha", "beta"],
                "getArgumentCompletions": dynamic_completions,
                "handler": lambda args, ctx, meta=None: {"action": "prompt", "text": "2:" + args},
            },
        ],
    })
    check_equal("getCommands keeps duplicate names", [item["name"] for item in advanced.get_commands()], ["dup", "dup"])
    messages = [
        {"version": PROTOCOL_V3, "id": 1, "capability": "tools", "operation": "list", "payload": "{}"},
        {
            "version": PROTOCOL_V3, "id": 2, "capability": "tools", "operation": "call",
            "payload": json.dumps({"name": "advanced", "arguments": {"x": "a"}, "toolCallId": "call-9"}),
        },
        _callback_response(1, {"ok": True}),
        {
            "version": PROTOCOL_V3, "id": 3, "capability": "tools", "operation": "prepare_arguments",
            "payload": json.dumps({"tool": "advanced", "arguments": {"x": "a"}}),
        },
        {
            "version": PROTOCOL_V3, "id": 4, "capability": "tools", "operation": "prepare_loadout",
            "payload": json.dumps({"tool": "advanced", "loadout": {"declared": []}}),
        },
        {
            "version": PROTOCOL_V3, "id": 5, "capability": "tools", "operation": "reaches_tools",
            "payload": json.dumps({"tool": "advanced", "input": "read"}),
        },
        {
            "version": PROTOCOL_V3, "id": 6, "capability": "tools", "operation": "direct_call_error",
            "payload": json.dumps({"tool": "advanced", "name": "other", "loadout": {}}),
        },
        {"version": PROTOCOL_V3, "id": 7, "capability": "commands", "operation": "list", "payload": "{}"},
        {
            "version": PROTOCOL_V3, "id": 8, "capability": "commands", "operation": "argument_completions",
            "payload": json.dumps({"name": "dup:2", "prefix": "b"}),
        },
    ]
    _session, output = _run_scripted_session(advanced, messages)
    descriptor = json.loads(_response_for(output, 1)["payload"])[0]
    check(
        "tools/list emits full metadata",
        descriptor["label"] == "Adv" and descriptor["promptSnippet"] == "snip"
        and descriptor["promptGuidelines"] == ["Use advanced when testing."]
        and descriptor["exposure"] == "direct" and descriptor["namespace"]["name"] == "ns"
        and descriptor["annotations"]["readOnlyHint"] is True
        and descriptor["outputSchema"] == {"type": "object"}
        and descriptor["executionMode"] == "sequential" and descriptor["defaultActive"] is True
        and descriptor["reachesTools"] == ["read_file"],
    )
    updates = _callbacks_with(output, "tools", "update")
    check(
        "new execute signature receives call id, signal, onUpdate and ctx",
        len(updates) == 1
        and json.loads(updates[0]["payload"])["result"]["content"][0]["text"] == "working"
        and json.loads(updates[0]["payload"])["tool"] == "advanced",
    )
    result = json.loads(_response_for(output, 2)["payload"])
    check(
        "tool result metadata fields survive normalization",
        result["content"][0]["text"] == "done:a" and result["structuredContent"] == {"ok": True}
        and result["details"] == {"d": 1} and result["usage"] == {"input": 1}
        and result["terminate"] is True and result["isError"] is False,
    )
    check_equal("prepare_arguments dispatches", json.loads(_response_for(output, 3)["payload"]), {"arguments": {"x": "a!"}})
    check_equal(
        "prepare_loadout dispatches",
        json.loads(_response_for(output, 4)["payload"]),
        {"descriptions": {"advanced": "desc"}, "hiddenDeclarations": ["h"]},
    )
    check_equal("reaches_tools dispatches", json.loads(_response_for(output, 5)["payload"]), {"reaches": ["read_file"]})
    check_equal("direct_call_error dispatches", json.loads(_response_for(output, 6)["payload"]), {"error": "no direct call"})
    listed_commands = json.loads(_response_for(output, 7)["payload"])
    check(
        "commands/list preserves duplicate registration order",
        [item["name"] for item in listed_commands] == ["dup", "dup"]
        and [item["description"] for item in listed_commands] == ["First", "Second"],
    )
    check_equal(
        "async argument completions dispatch",
        json.loads(_response_for(output, 8)["payload"]),
        {"items": [{"value": "ba", "label": "A"}], "completions": [{"value": "ba", "label": "A"}]},
    )

    provider_extension = define_extension({
        "extensionId": "prov-py",
        "capabilities": ["providers", "mcp", "ui"],
        "providers": [{
            "id": "pv",
            "baseUrl": "http://127.0.0.1:9/v1",
            "api": "openai-completions",
            "apiKey": "literal",
            "models": [{"id": "m1", "name": "M1"}],
            "oauth": {"login": lambda ctx: {"status": "ok", "headers": "Authorization: Bearer tok\n"}},
            "streamSimple": lambda model, context, options: ["data: one\n\n", "data: [DONE]\n\n"],
        }],
        "mcpServers": [{"name": "srv", "transport": "http", "url": "http://127.0.0.1:2/mcp", "exposure": "direct"}],
    })
    provider_extension.register_virtual_model({"id": "vm", "provider": "pv", "name": "VM"})
    provider_extension.autocomplete_providers.append({"id": "a1", "provider": {
        "getSuggestions": lambda lines, line, col, ctx: {"prefix": "#", "items": [{"value": "#1", "label": "#1"}]},
        "applyCompletion": lambda lines, line, col, item, prefix, ctx: {"lines": ["#1"], "line": 0, "col": 2},
        "shouldTriggerFileCompletion": lambda lines, line, col, ctx: False,
    }})
    provider_extension.terminal_input_handlers.append(lambda data, ctx, meta=None: {"consume": data == "x"})
    provider_extension.register_tool_renderer(lambda tool_name, next_fn: (
        {"document": {"version": 1, "kind": "component", "id": "tr1", "title": "T", "text": tool_name, "children": []}}
        if tool_name == "my_tool" else next_fn()
    ))
    provider_messages = [
        {"version": PROTOCOL_V3, "id": 1, "capability": "providers", "operation": "models", "payload": "{}"},
        {"version": PROTOCOL_V3, "id": 2, "capability": "providers", "operation": "auth", "payload": json.dumps({"provider": "pv"})},
        {"version": PROTOCOL_V3, "id": 3, "capability": "providers", "operation": "login", "payload": json.dumps({"provider": "pv"})},
        {"version": PROTOCOL_V3, "id": 4, "capability": "providers", "operation": "stream", "payload": json.dumps({"provider": "pv", "model": "m1", "request": {"messages": []}})},
        {"version": PROTOCOL_V3, "id": 5, "capability": "mcp", "operation": "servers", "payload": "{}"},
        {"version": PROTOCOL_V3, "id": 6, "capability": "ui", "operation": "autocomplete", "payload": json.dumps({"lines": ["#"], "line": 0, "col": 1})},
        {"version": PROTOCOL_V3, "id": 7, "capability": "ui", "operation": "applyCompletion", "payload": json.dumps({"lines": ["#"], "line": 0, "col": 1, "item": {"value": "#1"}, "prefix": "#"})},
        {"version": PROTOCOL_V3, "id": 8, "capability": "ui", "operation": "shouldTriggerFileCompletion", "payload": json.dumps({"lines": ["#"], "line": 0, "col": 1})},
        {"version": PROTOCOL_V3, "id": 9, "capability": "ui", "operation": "terminal_input", "payload": json.dumps({"data": "x"})},
        {"version": PROTOCOL_V3, "id": 10, "capability": "ui", "operation": "terminal_input", "payload": json.dumps({"data": "y"})},
        {"version": PROTOCOL_V3, "id": 11, "capability": "ui", "operation": "custom", "payload": json.dumps({"document": {"kind": "component", "id": "c1", "title": "C", "children": []}})},
        {"version": PROTOCOL_V3, "id": 12, "capability": "ui", "operation": "render", "payload": json.dumps({"target": "tool", "name": "my_tool", "kind": "component"})},
    ]
    _provider_session, provider_output = _run_scripted_session(provider_extension, provider_messages)
    provider_doc = json.loads(_response_for(provider_output, 1)["payload"])
    check(
        "providers/models merges virtual models",
        [item["id"] for item in provider_doc["providers"]["pv"]["models"]] == ["m1", "vm"]
        and provider_doc["providers"]["pv"]["models"][1]["type"] == "virtual",
    )
    auth_doc = json.loads(_response_for(provider_output, 2)["payload"])
    check("providers/auth resolves apiKey", auth_doc["apiKey"] == "literal" and auth_doc["configured"] is True)
    login_doc = json.loads(_response_for(provider_output, 3)["payload"])
    check("providers/login dispatches oauth login", login_doc["status"] == "ok" and "Bearer tok" in login_doc["headers"])
    raw_frames = [
        frame for frame in provider_output
        if isinstance(frame, dict) and frame.get("kind") == "stream"
    ]
    check(
        "providers/stream emits ordered final stream frames",
        len(raw_frames) == 2 and raw_frames[0]["seq"] == 0 and raw_frames[0]["final"] is False
        and raw_frames[1]["seq"] == 1 and raw_frames[1]["final"] is True
        and "data: one" in raw_frames[0]["payload"],
    )
    mcp_doc = json.loads(_response_for(provider_output, 5)["payload"])
    check("mcp/servers emits declarations", mcp_doc[0]["name"] == "srv" and mcp_doc[0]["transport"] == "http")
    check_equal("ui/autocomplete dispatch", json.loads(_response_for(provider_output, 6)["payload"]), {"prefix": "#", "items": [{"value": "#1", "label": "#1"}]})
    check_equal("ui/applyCompletion dispatch", json.loads(_response_for(provider_output, 7)["payload"]), {"lines": ["#1"], "line": 0, "col": 2})
    check_equal("ui/shouldTriggerFileCompletion dispatch", json.loads(_response_for(provider_output, 8)["payload"]), {"bool": False})
    check_equal("ui/terminal_input consumes", json.loads(_response_for(provider_output, 9)["payload"]), {"consume": True})
    check_equal("ui/terminal_input passes through", json.loads(_response_for(provider_output, 10)["payload"]), {"consume": False})
    custom_doc = json.loads(_response_for(provider_output, 11)["payload"])
    check("ui/custom normalizes document", custom_doc["kind"] == "component" and custom_doc["id"] == "c1")
    tool_doc = json.loads(_response_for(provider_output, 12)["payload"])
    check("ui/render consults tool renderers", tool_doc["kind"] == "component" and tool_doc["id"] == "tr1")

    probe_extension = define_extension({"extensionId": "ctx-py", "capabilities": ["tools", "action", "ui"]})

    def ctx_probe(args, ctx, meta=None):
        api = probe_extension
        info = ctx.get_context()
        picked = ctx.ui.select("Pick", ["a"], {"timeout_ms": 500, "blocked_kind": "permission"})
        editor_text = ctx.ui.get_editor_text()
        expanded = ctx.ui.get_tools_expanded()
        ctx.ui.set_working_message("working")
        entries = ctx.session_manager.get_entries()
        auth = ctx.model_registry.get_provider_auth("pv")
        idle = ctx.is_idle()
        nested = ctx.execute_tool("nested_tool", {"a": 1}, {"on_update": lambda update, root=None: None})
        sent = api.send_message("hello")
        model_ok = api.set_model({"provider": "pv", "id": "m1"})
        waited = ctx.action("session.compact", {"session": "demo"}, 5000)
        theme = ctx.ui.get_theme("light")
        return {
            "content": [{"type": "text", "text": json.dumps({
                "mode": ctx.mode, "hasUI": ctx.has_ui, "trusted": bool(ctx.is_project_trusted),
                "thinking": ctx.thinking_level, "scoped": ctx.scoped_models,
                "picked": picked["value"], "editor": editor_text, "expanded": expanded,
                "entries": entries, "auth": auth, "idle": idle,
                "nested": nested["content"][0]["text"], "nestedCalls": nested.get("nestedCalls"),
                "sent": sent["status"], "modelOk": model_ok, "waited": waited["status"],
                "themeFg": theme.fg("accent", "x"),
            })}],
            "isError": False,
        }

    probe_extension.register_tool({"name": "ctx_probe", "description": "Probe", "execute": ctx_probe})
    probe_messages = [
        {"version": PROTOCOL_V3, "id": 1, "capability": "tools", "operation": "call", "payload": json.dumps({"name": "ctx_probe", "arguments": {}})},
        _callback_response(1, {
            "cwd": "/tmp/ws", "workspace": "/tmp/ws", "extension": "ctx-py", "mode": "tui",
            "hasUI": True, "project_trusted": True, "provider": "pv", "model": "m1",
            "thinking": "high", "scopedModelsJson": json.dumps([{"model": "m1"}]),
            "isIdle": False, "hasPendingMessages": True,
        }),
        _callback_response(2, {"cancelled": False, "value": "a"}),
        _callback_response(3, {"text": "hello"}),
        _callback_response(4, {"expanded": True}),
        _callback_response(5, {"ok": True}),
        _callback_response(6, [{"id": "e1"}]),
        _callback_response(7, {"provider": "pv", "methods": ["api_key"], "configured": True}),
        _callback_response(8, {"isIdle": True}),
        _callback_response(9, {"content": "nested", "isError": False, "details": {}, "nestedCalls": 1}),
        _callback_response(10, {"status": "queued", "id": 11}),
        _callback_response(11, {"status": "ok", "result": True}),
        _callback_response(12, {"status": "ok", "id": 12, "result": {"compacted": True}}),
        _callback_response(13, {"theme": {"name": "light", "colors": {"accent": "#ff0000"}}}),
    ]
    _probe_session, probe_output = _run_scripted_session(probe_extension, probe_messages)
    probe_result = json.loads(json.loads(_response_for(probe_output, 1)["payload"])["content"][0]["text"])
    check(
        "context fields and helpers mirror host callbacks",
        probe_result["mode"] == "tui" and probe_result["hasUI"] is True and probe_result["trusted"] is True
        and probe_result["thinking"] == "high" and probe_result["scoped"] == [{"model": "m1"}]
        and probe_result["picked"] == "a" and probe_result["editor"] == "hello"
        and probe_result["expanded"] is True and probe_result["entries"] == [{"id": "e1"}]
        and probe_result["auth"]["configured"] is True and probe_result["idle"] is True
        and probe_result["nested"] == "nested" and probe_result["nestedCalls"] == 1
        and probe_result["sent"] == "queued" and probe_result["modelOk"] is True
        and probe_result["waited"] == "ok" and probe_result["themeFg"].startswith("\x1b["),
    )
    select_callback = _callbacks_with(probe_output, "ui", "select")[0]
    check(
        "dialog options map timeout_ms and blocked_kind",
        json.loads(select_callback["payload"])["timeout_ms"] == 500
        and json.loads(select_callback["payload"])["blocked_kind"] == "permission",
    )
    compact_callback = _callbacks_with(probe_output, "action", "session.compact")[0]
    check("action wait_ms is forwarded", json.loads(compact_callback["payload"])["wait_ms"] == 5000)


def interactive_custom_tests() -> None:
    def setup(api):
        def probe(_args, ctx, meta=None):
            holder = {}

            def factory(event, _ctx=None, _opts=None):
                state = {"count": 0}
                event["requestRender"]()

                def handle_input(key, _event=None):
                    if key == "x":
                        state["count"] += 1
                    if key == "enter":
                        holder["handler"]["close"]({"action": "submit", "value": "done", "cancelled": False})

                handler = {
                    "update": lambda _event: None,
                    "invalidate": lambda: None,
                    "render": lambda width=80: {
                        "document": {
                            "version": 1, "kind": "component", "id": "int", "title": "",
                            "text": f"count:{state['count']}", "children": [],
                        }
                    },
                    "handleInput": handle_input,
                }
                holder["handler"] = handler
                return handler

            result = ctx.ui.custom(factory, {"interactive": True, "timeout_ms": 2000})
            renderer_result = ctx.ui.updateRenderer(
                "tool", "read_file",
                {"version": 1, "kind": "component", "id": "r-upd", "title": "", "text": "new tool", "children": []},
            )
            return {
                "content": [{"type": "text", "text": json.dumps({"result": result, "rendererOk": renderer_result.get("ok")})}],
                "isError": False,
            }

        api.register_tool({
            "name": "probe",
            "description": "Interactive custom probe",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "execute": probe,
        })

    extension = define_extension(setup)
    messages = [
        {"version": PROTOCOL_V3, "id": 1, "capability": "tools", "operation": "call", "payload": json.dumps({"name": "probe", "arguments": {}})},
        _callback_response(1, {"ok": True, "session": "sess-py"}),
        _callback_response(2, {"ok": True}),
        _callback_response(3, {"kind": "key", "key": "x", "focus": "in1"}),
        _callback_response(4, {"ok": True}),
        _callback_response(5, {"kind": "key", "key": "enter", "focus": "in1"}),
        _callback_response(6, {"ok": True}),
        _callback_response(7, {"ok": True}),
    ]
    _session, output = _run_scripted_session(extension, messages)
    result_text = json.loads(_response_for(output, 1)["payload"])["content"][0]["text"]
    result = json.loads(result_text)
    check(
        "interactive custom loop returns close result",
        result["result"]["action"] == "submit"
        and result["result"]["value"] == "done"
        and result["result"]["cancelled"] is False
        and result["rendererOk"] is True,
    )
    custom_calls = _callbacks_with(output, "ui", "custom")
    custom_payload = json.loads(custom_calls[0]["payload"])
    check(
        "interactive custom payload advertises interactive document",
        custom_payload.get("interactive") is True
        and custom_payload.get("document", {}).get("id") == "int"
        and custom_payload.get("timeout_ms") == 2000,
    )
    event_calls = [json.loads(item["payload"]) for item in _callbacks_with(output, "ui", "custom_event")]
    check(
        "interactive custom polls events with increasing seq",
        len(event_calls) == 2
        and event_calls[0]["session"] == "sess-py" and event_calls[0]["seq"] == 0
        and event_calls[1]["session"] == "sess-py" and event_calls[1]["seq"] == 1
        and event_calls[0]["timeout_ms"] == 200,
    )
    update_calls = [json.loads(item["payload"]) for item in _callbacks_with(output, "ui", "custom_update")]
    check(
        "interactive custom updates documents and closes with result",
        len(update_calls) == 3
        and update_calls[0]["session"] == "sess-py"
        and update_calls[0]["document"]["text"] == "count:0"
        and update_calls[1]["document"]["text"] == "count:1"
        and update_calls[2].get("close") is True
        and update_calls[2].get("result", {}).get("value") == "done",
    )
    renderer_calls = [json.loads(item["payload"]) for item in _callbacks_with(output, "ui", "renderer_update")]
    check(
        "updateRenderer forwards target name extension and document",
        len(renderer_calls) == 1
        and renderer_calls[0]["target"] == "tool"
        and renderer_calls[0]["name"] == "read_file"
        and renderer_calls[0]["document"]["id"] == "r-upd"
        and renderer_calls[0]["document"]["text"] == "new tool",
    )


def main() -> int:
    framing_tests()
    hook_alias_tests()
    protocol_limit_tests()
    extras_flag_tests()
    extras_event_tests()
    extras_ui_tests()
    extras_renderer_prefetch_tests()
    extras_pending_namespace_tests()
    extras_coverage_tests()
    in_process_callback_tests()
    async_handler_tests()
    interactive_custom_tests()
    child_process_tests()
    print(f"ok: {len(CHECKS)} Python SDK self-test checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
