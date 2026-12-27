#!/usr/bin/env python3
"""Dependency-free Python SDK for HarneSSS extension sidecars.

The SDK speaks the ``HNS1`` framed stdio transport and protocol v3 (the v1
hello envelope with a v3 ``protocol`` marker). It uses only the Python standard
library and mirrors the behaviour of ``sdk/typescript/index.js``.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import math
import os
import select
import sys
import time
from typing import Any, Iterable, Mapping, Optional

__all__ = [
    "API_VERSION",
    "PROTOCOL_V2",
    "PROTOCOL_V3",
    "FRAME_MAGIC",
    "FRAME_VERSION",
    "FRAME_HEADER_BYTES",
    "MAX_FRAME_PAYLOAD",
    "MAX_MESSAGE_BYTES",
    "MAX_CONTROL_BYTES",
    "MAX_STREAM_CHUNKS",
    "ACTION_OPERATIONS",
    "REGISTRY_KINDS",
    "FrameError",
    "DecodedFrame",
    "FrameDecoder",
    "CallbackResponse",
    "ExtensionState",
    "ExtensionContext",
    "ExtensionSession",
    "crc32c",
    "encode_frame",
    "decode_frame",
    "encodeFrame",
    "decodeFrame",
    "define_extension",
    "create_extension_state",
    "create_context",
    "create_extension_server",
    "serve",
    "serve_extension",
    "serveExtension",
    "createExtensionState",
    "createExtensionServer",
    "as_extension",
    "asExtension",
    "normalize_event_name",
    "normalizeEventName",
    "strip_functions",
]

API_VERSION = 1
PROTOCOL_V2 = 2
PROTOCOL_V3 = 3
FRAME_MAGIC = "HNS1"
FRAME_VERSION = 1
FRAME_HEADER_BYTES = 20
MAX_FRAME_PAYLOAD = 64 * 1024 * 1024
MAX_MESSAGE_BYTES = 1024 * 1024
MAX_CONTROL_BYTES = 65536
MAX_MESSAGE_ERROR_BYTES = 4096
MAX_MESSAGE_FRAME_BYTES = MAX_MESSAGE_BYTES + 4096
MAX_STREAM_CHUNKS = 4096

ACTION_OPERATIONS = (
    "session.compact",
    "session.new",
    "session.switch",
    "session.fork",
    "session.navigateTree",
    "session.rename",
    "session.label",
    "session.appendEntry",
    "session.appendUsage",
    "session.abort",
    "session.reload",
    "model.set",
    "thinking.set",
    "tools.setActive",
    "tools.execute",
    "process.exec",
)

REGISTRY_KINDS = (
    "tool",
    "command",
    "shortcut",
    "provider",
    "mcp",
    "renderer",
    "flag",
    "pending_namespace",
)

MAX_UI_CANVAS_BYTES = 8192
MAX_FLAG_TEXT_BYTES = 4096
MAX_MARKDOWN_OUTPUT_BYTES = MAX_CONTROL_BYTES
MAX_EVENT_BATCH = 64
MAX_PENDING_NAMESPACE_TOOLS = 64
RENDERER_TARGETS = ("tool", "message", "entry", "markdown", "component")
UI_DOCUMENT_KINDS = (
    "dialog", "picker", "notification", "widget", "component", "overlay",
    "header", "footer", "editor", "renderer",
)


# ---------------------------------------------------------------------------
# Framing


class FrameError(Exception):
    """Raised when an HNS1 frame or protocol message is malformed."""

    def __init__(self, message: str, code: str = "INVALID") -> None:
        super().__init__(message)
        self.name = "FrameError"
        self.code = code


_CRC32C_TABLE = []
for _index in range(256):
    _crc = _index
    for _bit in range(8):
        _crc = (_crc >> 1) ^ 0x82F63B78 if (_crc & 1) else (_crc >> 1)
    _CRC32C_TABLE.append(_crc & 0xFFFFFFFF)


def crc32c(data: Any) -> int:
    """Return the CRC32C (Castagnoli) checksum of ``data``."""
    if isinstance(data, str):
        buffer = data.encode("utf-8")
    elif isinstance(data, (bytes, bytearray, memoryview)):
        buffer = bytes(data)
    else:
        buffer = bytes(data)
    crc = 0xFFFFFFFF
    for byte in buffer:
        crc = _CRC32C_TABLE[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def _option_max_payload(options: Any, explicit: Optional[int], default: int) -> int:
    value = explicit
    if value is None and isinstance(options, int) and not isinstance(options, bool):
        value = options
    elif value is None and isinstance(options, Mapping):
        if "maxPayload" in options:
            value = options["maxPayload"]
        elif "max_payload" in options:
            value = options["max_payload"]
    if value is None:
        return default
    return int(value)


def encode_frame(value: Any, options: Any = None, *, max_payload: Optional[int] = None) -> bytes:
    """Encode a payload (bytes, text, or a JSON-serialisable value) as HNS1."""
    limit = _option_max_payload(options, max_payload, MAX_FRAME_PAYLOAD)
    if isinstance(value, str):
        payload = value.encode("utf-8")
    elif isinstance(value, (bytes, bytearray, memoryview)):
        payload = bytes(value)
    else:
        try:
            payload = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        except Exception as error:
            raise FrameError("frame payload is not serializable", "INVALID") from error
    if len(payload) > limit:
        raise FrameError(f"frame payload exceeds {limit} bytes", "TOO_LARGE")
    header = bytearray(FRAME_HEADER_BYTES)
    header[0:4] = FRAME_MAGIC.encode("ascii")
    header[4] = FRAME_VERSION
    header[5] = 0
    header[6] = 0
    header[7] = 0
    header[8:16] = int(len(payload)).to_bytes(8, "little", signed=False)
    header[16:20] = int(crc32c(payload)).to_bytes(4, "little", signed=False)
    return bytes(header) + payload


class DecodedFrame:
    """One decoded HNS1 frame, with ``payload`` and ``consumed`` fields."""

    __slots__ = ("payload", "consumed")

    def __init__(self, payload: bytes, consumed: int) -> None:
        self.payload = payload
        self.consumed = consumed

    def __repr__(self) -> str:
        return f"DecodedFrame(payload={self.payload!r}, consumed={self.consumed!r})"

    def __iter__(self):
        yield self.payload
        yield self.consumed

    def __len__(self) -> int:
        return 2

    def __getitem__(self, key: Any) -> Any:
        if key in ("payload", 0):
            return self.payload
        if key in ("consumed", 1):
            return self.consumed
        raise KeyError(key) if isinstance(key, str) else IndexError(key)

    def get(self, key: str, default: Any = None) -> Any:
        if key in ("payload", "consumed"):
            return getattr(self, key)
        return default

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, DecodedFrame):
            return self.payload == other.payload and self.consumed == other.consumed
        if isinstance(other, tuple):
            return (self.payload, self.consumed) == other
        return NotImplemented


def decode_frame(buffer: Any, options: Any = None, *, max_payload: Optional[int] = None) -> Optional[DecodedFrame]:
    """Decode one HNS1 frame from the start of ``buffer``.

    Returns ``None`` when more bytes are needed.
    """
    if isinstance(buffer, str):
        data = buffer.encode("utf-8")
    elif isinstance(buffer, (bytes, bytearray, memoryview)):
        data = bytes(buffer)
    else:
        data = bytes(buffer)
    if len(data) < FRAME_HEADER_BYTES:
        return None
    if data[0:4] != FRAME_MAGIC.encode("ascii"):
        raise FrameError("bad frame magic", "BAD_MAGIC")
    if data[4] != FRAME_VERSION:
        raise FrameError("unsupported frame version", "BAD_VERSION")
    if data[5] != 0 or data[6] != 0 or data[7] != 0:
        raise FrameError("reserved frame header bytes must be zero", "BAD_HEADER")
    raw_length = int.from_bytes(data[8:16], "little", signed=False)
    limit = _option_max_payload(options, max_payload, MAX_FRAME_PAYLOAD)
    if raw_length > limit:
        raise FrameError("frame payload too large", "TOO_LARGE")
    total = FRAME_HEADER_BYTES + raw_length
    if len(data) < total:
        return None
    expected = int.from_bytes(data[16:20], "little", signed=False)
    payload = data[FRAME_HEADER_BYTES:total]
    if crc32c(payload) != expected:
        raise FrameError("frame checksum mismatch", "CHECKSUM")
    return DecodedFrame(payload, total)


class FrameDecoder:
    """Incremental HNS1 frame decoder with a bounded payload size."""

    def __init__(self, options: Any = None, *, max_payload: Optional[int] = None) -> None:
        self.max_payload = _option_max_payload(options, max_payload, MAX_FRAME_PAYLOAD)
        self.buffer = bytearray()

    def push(self, chunk: Any) -> None:
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        elif not isinstance(chunk, (bytes, bytearray, memoryview)):
            chunk = bytes(chunk)
        self.buffer.extend(chunk)

    def next(self) -> Optional[bytes]:
        if not self.buffer:
            return None
        decoded = decode_frame(self.buffer, max_payload=self.max_payload)
        if decoded is None:
            return None
        del self.buffer[: decoded.consumed]
        return decoded.payload


# ---------------------------------------------------------------------------
# Validation and JSON helpers


def _utf8_len(value: str) -> int:
    return len(value.encode("utf-8"))


def _json_compact(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_token(value: Any, max_length: int = 64) -> bool:
    if not isinstance(value, str) or not value or len(value) > max_length:
        return False
    for char in value:
        if not (("A" <= char <= "Z") or ("a" <= char <= "z") or ("0" <= char <= "9") or char in "._-"):
            return False
    return True


def _is_event_topic(value: Any) -> bool:
    if not isinstance(value, str) or not value or len(value) > 128:
        return False
    for char in value:
        if not (
            ("A" <= char <= "Z")
            or ("a" <= char <= "z")
            or ("0" <= char <= "9")
            or char in "._:-"
        ):
            return False
    return True


def _is_registry_name(value: Any) -> bool:
    if not isinstance(value, str) or not value or len(value) > 128:
        return False
    if value in (".", ".."):
        return False
    for char in value:
        if not (
            ("A" <= char <= "Z")
            or ("a" <= char <= "z")
            or ("0" <= char <= "9")
            or char in "._:+@-"
        ):
            return False
    return True


def _parse_json_or(value: Any, fallback: Any = None) -> Any:
    if not isinstance(value, str) or len(value) == 0:
        return fallback
    try:
        return json.loads(value)
    except Exception:
        return fallback


def _printable_string(value: Any, max_length: int = 256) -> bool:
    if not isinstance(value, str) or not value or len(value) > max_length:
        return False
    for char in value:
        code = ord(char)
        if code < 0x20 or code == 0x7F:
            return False
    return True


def _js_str(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return value
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _string_or_empty(value: Any) -> str:
    if value is None:
        return ""
    return _js_str(value)


def _first_not_none(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _clone_json(value: Any) -> Any:
    return json.loads(_json_compact(value))


def _json_safe(value: Any, depth: int = 0) -> Any:
    if depth > 64:
        raise TypeError("value exceeds JSON nesting bound")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        output = {}
        for key, item in value.items():
            if callable(item):
                continue
            output[str(key)] = _json_safe(item, depth + 1)
        return output
    if isinstance(value, (list, tuple)):
        output = []
        for item in value:
            output.append(None if callable(item) else _json_safe(item, depth + 1))
        return output
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", "replace")
    raise TypeError("value is not JSON serializable")


def strip_functions(value: Any) -> Any:
    """Return a JSON-safe clone with callables removed, like JSON.stringify."""
    if value is None:
        return {}
    try:
        return _json_safe(value)
    except Exception:
        return {}


def _bounded_error_message(value: Any, max_bytes: int = MAX_MESSAGE_ERROR_BYTES) -> str:
    text = "" if value is None else str(value)
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", "ignore")


def _bound_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", "ignore")


def _safe_ui_text(value: Any, max_bytes: int, fallback: str = "") -> str:
    source = value if isinstance(value, str) else ("" if value is None else _js_str(value))
    chars = []
    for char in source:
        if char in ("\n", "\t"):
            chars.append(char)
            continue
        code = ord(char)
        if code < 0x20 or code == 0x7F:
            continue
        if 0x80 <= code <= 0x9F:
            continue
        if 0x202A <= code <= 0x202E:
            continue
        if 0x2066 <= code <= 0x2069:
            continue
        if code in (0x200E, 0x200F):
            continue
        chars.append(char)
    bounded = _bound_utf8("".join(chars), max_bytes)
    if not bounded.strip():
        bounded = _bound_utf8(fallback, max_bytes)
    return bounded


def _normalize_flag_definition(name: Any, definition: Any) -> dict:
    if not _is_token(name):
        raise ValueError("invalid flag name")
    source = dict(definition) if isinstance(definition, Mapping) else {}
    kind = source.get("type")
    if kind not in ("boolean", "string"):
        raise ValueError("flag type must be 'boolean' or 'string'")
    if kind == "boolean":
        default_value = source.get("default", False)
        if not isinstance(default_value, bool):
            raise TypeError("boolean flag default must be a boolean")
    else:
        default_value = source.get("default", "")
        if not isinstance(default_value, str):
            raise TypeError("string flag default must be a string")
        default_value = _safe_ui_text(default_value, MAX_FLAG_TEXT_BYTES, "")
    description = _safe_ui_text(source.get("description"), MAX_FLAG_TEXT_BYTES, f"Flag {name}")
    return {"name": name, "description": description, "type": kind, "default": default_value}


def _flag_definition_payload(flag: Mapping[str, Any]) -> dict:
    return {"description": flag["description"], "type": flag["type"], "default": flag["default"]}


def _registry_flag_payload(name: str, source: Any) -> dict:
    return _flag_definition_payload(_normalize_flag_definition(name, source))


# ---------------------------------------------------------------------------
# Declarative registry normalisation


def _default_tool_parameters() -> dict:
    return {"type": "object", "properties": {}, "additionalProperties": False}


def _registry_identity(kind: str, definition: Any) -> Optional[str]:
    if not isinstance(definition, Mapping):
        return None

    def pick(*keys: str) -> Optional[str]:
        for key in keys:
            value = definition.get(key)
            if isinstance(value, str) and len(value) > 0:
                return value
        return None

    if kind == "provider":
        return pick("id", "name", "provider")
    if kind == "shortcut":
        return pick("name", "id", "chord")
    if kind == "command":
        return pick("name", "id", "command")
    if kind == "mcp":
        return pick("name", "id")
    return pick("name", "id")


def _registry_tool_payload(source: Mapping[str, Any]) -> dict:
    parameters = _first_not_none(source, "parameters", "inputSchema", "schema")
    payload: dict[str, Any] = {
        "description": source["description"] if isinstance(source.get("description"), str) else "",
        "parameters": dict(parameters) if isinstance(parameters, Mapping) else _default_tool_parameters(),
    }
    if isinstance(source.get("idempotent"), bool):
        payload["idempotent"] = source["idempotent"]
    annotations = source.get("annotations")
    if isinstance(annotations, Mapping):
        normalized = {}
        if isinstance(annotations.get("readOnlyHint"), bool):
            normalized["readOnlyHint"] = annotations["readOnlyHint"]
        if isinstance(annotations.get("idempotentHint"), bool):
            normalized["idempotentHint"] = annotations["idempotentHint"]
        if normalized:
            payload["annotations"] = normalized
    if isinstance(source.get("defaultActive"), bool):
        payload["defaultActive"] = source["defaultActive"]
    return payload


def _command_text_valid(value: Any, max_length: int) -> bool:
    if not isinstance(value, str) or len(value) > max_length:
        return False
    for char in value:
        code = ord(char)
        if code < 0x20 or code == 0x7F:
            return False
    return True


def _registry_command_payload(source: Mapping[str, Any]) -> dict:
    description = source["description"] if isinstance(source.get("description"), str) else ""
    hint = _first_not_none(source, "argument_hint", "argumentHint")
    argument_hint = hint if isinstance(hint, str) else ""
    completions: list[str] = []
    raw_completions = source.get("completions")
    if isinstance(raw_completions, (list, tuple)):
        for item in raw_completions:
            if len(completions) >= 64:
                break
            if not isinstance(item, str) or len(item) == 0 or not _command_text_valid(item, 256):
                continue
            if item not in completions:
                completions.append(item)
    return {"description": description, "argument_hint": argument_hint, "completions": completions}


def _registry_shortcut_payload(source: Mapping[str, Any]) -> dict:
    payload: dict[str, Any] = {}
    for key in ("chord", "command", "action", "kind", "target"):
        value = source.get(key)
        if isinstance(value, str) and len(value) > 0:
            payload[key] = value
    return payload


def _registry_provider_entry_payload(source: Mapping[str, Any]) -> dict:
    payload: dict[str, Any] = {}
    if isinstance(source.get("baseUrl"), str):
        payload["baseUrl"] = source["baseUrl"]
    if isinstance(source.get("api"), str):
        payload["api"] = source["api"]
    if isinstance(source.get("models"), (list, tuple)):
        payload["models"] = list(source["models"])
    return payload


def _registry_provider_payload(source: Mapping[str, Any]) -> dict:
    providers = source.get("providers")
    if isinstance(providers, Mapping):
        normalized = {}
        for provider_id, entry in providers.items():
            if isinstance(entry, Mapping):
                normalized[str(provider_id)] = _registry_provider_entry_payload(entry)
        payload: dict[str, Any] = {"providers": normalized}
        if isinstance(source.get("models"), (list, tuple)):
            payload["models"] = list(source["models"])
        return payload
    return _registry_provider_entry_payload(source)


def _registry_mcp_payload(source: Mapping[str, Any]) -> dict:
    payload: dict[str, Any] = {}
    for key in ("transport", "command", "url", "exposure"):
        value = source.get(key)
        if isinstance(value, str):
            payload[key] = value
    if isinstance(source.get("args"), (list, tuple)):
        payload["args"] = [item for item in source["args"] if isinstance(item, str)]
    env = source.get("env")
    if isinstance(env, Mapping):
        payload["env"] = dict(env)
    headers = source.get("headers")
    if isinstance(headers, Mapping):
        payload["headers"] = dict(headers)
    if isinstance(source.get("enabled"), bool):
        payload["enabled"] = source["enabled"]
    timeout = _first_not_none(source, "timeout_ms", "timeoutMs")
    if _is_int(timeout) and timeout >= 0:
        payload["timeout_ms"] = timeout
    protocol = _first_not_none(source, "protocol_version", "protocolVersion")
    if isinstance(protocol, str):
        payload["protocol_version"] = protocol
    return payload


def _registry_renderer_payload(name: str, source: Mapping[str, Any]) -> dict:
    renderer = source.get("renderer")
    target = source.get("target") if isinstance(source.get("target"), str) else ""
    if target not in RENDERER_TARGETS and isinstance(renderer, Mapping) and isinstance(renderer.get("target"), str):
        target = renderer["target"]
    if target not in RENDERER_TARGETS and source.get("kind") in RENDERER_TARGETS:
        target = source["kind"]
    if target not in RENDERER_TARGETS:
        raise ValueError(f"renderer {name} requires target 'tool', 'message', 'entry', 'markdown', or 'component'")
    if "capability" in source and source.get("capability") != "ui":
        raise ValueError(f"renderer {name} capability must be 'ui'")
    operation = source.get("operation")
    if not isinstance(operation, str) or not operation or len(operation) > 64:
        operation = "transform" if target == "markdown" else "render"
    return {"target": target, "capability": "ui", "operation": operation}


def _registry_definition_payload(kind: str, name: str, source: Any) -> dict:
    raw = source if isinstance(source, Mapping) else {}
    definition = strip_functions(raw)
    if not isinstance(definition, dict):
        definition = {}
    if kind == "tool":
        return _registry_tool_payload(definition)
    if kind == "command":
        return _registry_command_payload(definition)
    if kind == "shortcut":
        return _registry_shortcut_payload(definition)
    if kind == "provider":
        return _registry_provider_payload(definition)
    if kind == "mcp":
        return _registry_mcp_payload(definition)
    if kind == "renderer":
        return _registry_renderer_payload(name, definition)
    if kind == "flag":
        return _registry_flag_payload(name, definition)
    if kind == "pending_namespace":
        return {
            "description": _safe_ui_text(
                definition.get("description"), MAX_FLAG_TEXT_BYTES, f"Pending namespace {name}"
            )
        }
    return {}


# ---------------------------------------------------------------------------
# Hook event names


_EVENT_ALIASES = {
    "input": "input",
    "tool_call": "before-tool",
    "before_tool_call": "before-tool",
    "before-tool-call": "before-tool",
    "before-tool": "before-tool",
    "before_tool": "before-tool",
    "after_tool_call": "after-tool",
    "after-tool-call": "after-tool",
    "after-tool": "after-tool",
    "after_tool": "after-tool",
    "user_bash": "user-bash",
    "user-bash": "user-bash",
    "user_shell": "user-shell",
    "user-shell": "user-shell",
    "model_response": "model-response",
    "model-response": "model-response",
    "model_response_end": "model-response",
    "runtime_tick": "tick",
    "runtime.tick": "tick",
    "tick": "tick",
}


def normalize_event_name(event: Any) -> str:
    """Normalize a hook event name to its host wire operation.

    Mirrors ``extension/hooks.blood``'s ``hook_operation``:
    ``tool_call``/``before_tool_call`` -> ``before-tool``,
    ``after_tool_call`` -> ``after-tool``, and every other canonical event
    replaces ``_`` with ``-``.
    """
    raw = "" if event is None else str(event).strip()
    if raw in _EVENT_ALIASES:
        return _EVENT_ALIASES[raw]
    if "." in raw:
        tail = raw[raw.rfind(".") + 1 :]
        if tail in _EVENT_ALIASES:
            return _EVENT_ALIASES[tail]
    normalized = raw.replace("_", "-")
    if normalized in _EVENT_ALIASES:
        return _EVENT_ALIASES[normalized]
    return normalized


# ---------------------------------------------------------------------------
# Result and UI document normalisation


def _normalize_tool_result(result: Any) -> dict:
    if result is None:
        return {"content": [], "isError": False}
    if isinstance(result, str):
        return {"content": [{"type": "text", "text": result}], "isError": False}
    if isinstance(result, (dict, list)):
        if isinstance(result, dict):
            if isinstance(result.get("content"), list):
                envelope = dict(result)
                if not isinstance(envelope.get("isError"), bool):
                    envelope["isError"] = False
                return envelope
            if isinstance(result.get("text"), str):
                return {
                    "content": [{"type": "text", "text": result["text"]}],
                    "isError": bool(result.get("isError")),
                }
        return {
            "content": [{"type": "text", "text": _json_compact(result)}],
            "structuredContent": result,
            "isError": False,
        }
    return {"content": [{"type": "text", "text": _js_str(result)}], "isError": False}


def _normalize_command_result(result: Any) -> dict:
    if result is None:
        return {"action": "message", "text": ""}
    if isinstance(result, str):
        return {"action": "message", "text": result}
    if isinstance(result, dict):
        action = "prompt" if result.get("action") == "prompt" else "message"
        if isinstance(result.get("text"), str):
            return {"action": action, "text": result["text"]}
        return {"action": action, "text": _json_compact(result)}
    return {"action": "message", "text": _js_str(result)}


def _default_ui_document(kind: str, payload: Mapping[str, Any], extension: "ExtensionState") -> dict:
    def safe_text(value: Any, fallback: str, maximum: int = 2048) -> str:
        text = value if isinstance(value, str) else fallback
        return text[:maximum] if len(text) > maximum else text

    if kind == "dialog":
        return {
            "version": 1,
            "kind": kind,
            "id": "dlg1",
            "title": safe_text(payload.get("title"), "Dialog", 256),
            "text": safe_text(payload.get("text"), ""),
            "children": [
                {"kind": "button", "id": "ok", "text": "OK", "focusable": True},
                {"kind": "button", "id": "cancel", "text": "Cancel", "focusable": True},
            ],
        }
    if kind == "picker":
        return {
            "version": 1,
            "kind": kind,
            "id": "pick1",
            "title": safe_text(payload.get("title"), "Pick", 256),
            "text": safe_text(payload.get("text"), ""),
            "children": [],
        }
    if kind == "renderer":
        renderer = payload.get("renderer")
        if isinstance(renderer, Mapping):
            renderer_payload = _clone_json(renderer)
        else:
            renderer_payload = {
                "target": "tool",
                "name": payload["name"] if isinstance(payload.get("name"), str) else "tool",
                "capability": "ui",
                "operation": "render",
                "extension": extension.extension_id,
            }
        return {
            "version": 1,
            "kind": kind,
            "id": "rend1",
            "renderer": renderer_payload,
            "children": [],
            "title": "",
            "text": "",
        }
    if kind == "editor":
        return {
            "version": 1,
            "kind": kind,
            "id": "edit1",
            "title": safe_text(payload.get("title"), "Editor", 256),
            "text": safe_text(payload.get("text"), ""),
            "children": [],
        }
    return {
        "version": 1,
        "kind": kind,
        "id": "x1",
        "title": safe_text(payload.get("title"), "Notice", 256),
        "text": safe_text(payload.get("text"), ""),
        "children": [],
    }


def _ensure_ui_document(document: Any, kind: str, payload: Mapping[str, Any], extension: "ExtensionState") -> dict:
    if isinstance(document, str):
        return {
            "version": 1,
            "kind": kind,
            "id": "doc1",
            "title": _safe_ui_text(payload.get("title"), 256, "") if isinstance(payload.get("title"), str) else "",
            "text": _safe_ui_text(document, MAX_UI_CANVAS_BYTES, ""),
            "children": [],
        }
    if not isinstance(document, dict):
        return _default_ui_document(kind, payload, extension)
    doc = dict(document)
    text_reply = (
        "kind" not in document
        and "version" not in document
        and "id" not in document
        and "children" not in document
        and isinstance(document.get("text"), str)
    )
    if "version" not in doc:
        doc["version"] = 1
    if not isinstance(doc.get("kind"), str) or not doc["kind"]:
        doc["kind"] = kind
    if not isinstance(doc.get("id"), str) or not doc["id"]:
        doc["id"] = "doc1"
    if "children" not in doc:
        doc["children"] = []
    if text_reply:
        doc["text"] = _safe_ui_text(doc.get("text"), MAX_UI_CANVAS_BYTES, "")
    if "title" not in doc and isinstance(payload.get("title"), str):
        doc["title"] = _safe_ui_text(payload.get("title"), 256, "")
    if "text" not in doc and isinstance(payload.get("text"), str):
        doc["text"] = _safe_ui_text(payload.get("text"), MAX_UI_CANVAS_BYTES, "")
    return doc


def _error_message(error: Any) -> str:
    return "" if error is None else str(error)


def _start_host_registration(session: "ExtensionSession", entry: dict) -> bool:
    if entry.get("sent"):
        return bool(entry.get("result"))
    entry["sent"] = True
    try:
        session.context.registry_register(entry["kind"], entry["name"], entry["definition"])
        entry["result"] = True
    except Exception:
        entry["result"] = False
    return bool(entry.get("result"))


def _queue_host_registration(extension: "ExtensionState", kind: str, name: str, definition: dict) -> dict:
    key = f"{kind}:{name}"
    entry = extension.host_registrations.get(key)
    if entry is None:
        entry = {"kind": kind, "name": name, "definition": definition, "sent": False, "result": None}
        extension.host_registrations[key] = entry
    else:
        entry["definition"] = definition
    session = extension._session
    if not entry.get("sent") and session is not None and not session.closed:
        _start_host_registration(session, entry)
    return entry


def _mark_host_registration_sent(extension: "ExtensionState", kind: str, name: str, result: bool) -> None:
    key = f"{kind}:{name}"
    entry = extension.host_registrations.get(key)
    if entry is None:
        entry = {"kind": kind, "name": name, "definition": {}, "sent": True, "result": bool(result)}
        extension.host_registrations[key] = entry
    entry["sent"] = True
    entry["result"] = bool(result)


def _flush_host_registrations(extension: "ExtensionState", session: "ExtensionSession") -> None:
    for entry in extension.host_registrations.values():
        if not entry.get("sent"):
            _start_host_registration(session, entry)


def _get_extension_flag(extension: "ExtensionState", session: Optional["ExtensionSession"], name: Any) -> Any:
    local = extension.flags.get(name) if isinstance(name, str) else None
    fallback = local["default"] if local is not None else None
    if not isinstance(name, str) or not _is_token(name):
        return _awaitable_value(fallback)
    if session is None or session.closed:
        return _awaitable_value(fallback)
    try:
        response = session.callback("context", "flag", {"name": name})
        if not response.ok:
            return _awaitable_value(fallback)
        parsed = _parse_json_or(response.payload, None)
        if isinstance(parsed, dict) and "value" in parsed:
            return _awaitable_value(parsed["value"])
        return _awaitable_value(fallback)
    except Exception:
        return _awaitable_value(fallback)


def _get_all_extension_flags(extension: "ExtensionState", session: Optional["ExtensionSession"]) -> Any:
    output = {}
    for name in extension.flags:
        output[name] = _get_extension_flag(extension, session, name)
    return _awaitable_value(output)


def _build_renderer_registration(target: str, name: Any, renderer: Any) -> dict:
    if not _is_token(name):
        raise ValueError(f"invalid {target} renderer name")
    if callable(renderer):
        entry = {"kind": target, "target": target, "name": name, "render": renderer}
    elif isinstance(renderer, Mapping):
        source = dict(renderer)
        has_handler = any(callable(source.get(key)) for key in ("render", "handler", "execute"))
        has_static = "document" in source or "doc" in source
        if has_handler or has_static:
            entry = {**source, "kind": target, "target": target, "name": name}
        else:
            static = strip_functions(source)
            entry = {
                "kind": target,
                "target": target,
                "name": name,
                "document": static if isinstance(static, dict) else {},
            }
    else:
        raise TypeError(f"invalid {target} renderer")
    return {
        "entry": entry,
        "host_definition": {
            "target": target,
            "capability": "ui",
            "operation": "transform" if target == "markdown" else "render",
        },
    }


def _register_typed_renderer_local(extension: "ExtensionState", target: str, name: Any, renderer: Any) -> dict:
    built = _build_renderer_registration(target, name, renderer)
    extension.register_renderer(built["entry"])
    return built


def _parse_transformer_registration(options: Any, transformer: Any) -> tuple[str, dict]:
    name = "markdown"
    raw_options: dict = {}
    explicit = False
    if isinstance(options, str) and options:
        name = options
        explicit = True
    elif isinstance(options, Mapping):
        raw_options = dict(options)
        if isinstance(options.get("name"), str) and options.get("name"):
            name = options["name"]
            explicit = True
    if not explicit and isinstance(transformer, Mapping):
        candidate = transformer.get("name")
        if isinstance(candidate, str) and candidate:
            name = candidate
    if not _is_token(name):
        raise ValueError("invalid markdown transformer name")
    return name, raw_options


def _register_markdown_transformer_local(extension: "ExtensionState", transformer: Any, options: Any = None) -> dict:
    if not callable(transformer):
        if not isinstance(transformer, Mapping):
            raise TypeError("markdown transformer must be a function or renderer object")
        if not any(callable(transformer.get(key)) for key in ("transform", "render", "handler", "execute")):
            raise TypeError("markdown transformer object requires a transform function")
    name, normalized_options = _parse_transformer_registration(options, transformer)
    extension.markdown_transformers[name] = {
        "name": name,
        "transformer": transformer,
        "options": normalized_options,
    }
    return {
        "name": name,
        "host_definition": {"target": "markdown", "capability": "ui", "operation": "transform"},
    }


def _emit_extension_event(
    extension: "ExtensionState",
    topic: Any,
    data: Any = None,
    session: Optional["ExtensionSession"] = None,
) -> bool:
    if not _is_event_topic(topic):
        return False
    if session is None:
        session = extension._session
    context = session.context if session is not None else None
    for handler in extension.event_handlers.get(topic, []):
        try:
            _resolve_result(_invoke_handler(handler, data, context, {"topic": topic}))
        except Exception:
            pass
    if session is None:
        return True
    if session.closed:
        return False
    try:
        response = session.callback("events", "emit", {"topic": topic, "data": data})
        return bool(response.ok)
    except Exception:
        return False


def _dispatch_local_event(extension: "ExtensionState", topic: str, data: Any, context: Any) -> int:
    handlers = extension.event_handlers.get(topic) or []
    if not handlers:
        return 0
    for handler in handlers:
        try:
            _resolve_result(_invoke_handler(handler, data, context, {"topic": topic}))
        except Exception:
            pass
    return len(handlers)


def _pending_namespace_snapshot(entry: Mapping[str, Any]) -> dict:
    return {
        "name": entry["name"],
        "description": entry["description"],
        "status": entry["status"],
        "registered": list(entry["registered"]),
        "error": entry["error"],
    }


def _sync_pending_outcome(entry: dict) -> dict:
    outcome = entry.get("outcome")
    if outcome is None:
        outcome = _AwaitableDict(_pending_namespace_snapshot(entry))
        entry["outcome"] = outcome
    else:
        outcome["description"] = entry["description"]
        outcome["status"] = entry["status"]
        outcome["registered"] = list(entry["registered"])
        outcome["error"] = entry["error"]
    return outcome


def _parse_pending_namespace(namespace: Any, ready: Any, options: Any) -> dict:
    name = ""
    description = ""
    ready_value = ready
    if isinstance(namespace, str):
        name = namespace
    elif isinstance(namespace, Mapping):
        if isinstance(namespace.get("name"), str):
            name = namespace["name"]
        if isinstance(namespace.get("description"), str):
            description = namespace["description"]
        if ready_value is None and "ready" in namespace:
            ready_value = namespace.get("ready")
    else:
        raise TypeError("pending namespace requires a name or definition object")
    opts = options if isinstance(options, Mapping) else {}
    if isinstance(opts.get("description"), str):
        description = opts["description"]
    if not _is_token(name, 64):
        raise ValueError("invalid pending namespace name")
    return {
        "name": name,
        "description": _safe_ui_text(description, MAX_FLAG_TEXT_BYTES, f"Pending namespace {name}"),
        "ready": ready_value,
    }


def _resolve_ready_value(ready: Any) -> Any:
    value = ready() if callable(ready) else ready
    if _is_awaitable_value(value):
        return _resolve_result(value)
    if hasattr(value, "result") and callable(getattr(value, "result")):
        try:
            return value.result(timeout=30)
        except TypeError:
            return value.result()
    return value


def _settle_pending_namespace(extension: "ExtensionState", session: "ExtensionSession", entry: dict) -> dict:
    if entry.get("task") is not None:
        return entry["outcome"]
    entry["started"] = True
    try:
        session.context.registry_register(
            "pending_namespace", entry["name"], {"description": entry["description"]}
        )
    except Exception as error:
        if not entry["error"]:
            entry["error"] = _error_message(error)
    try:
        resolved = _resolve_ready_value(entry["ready"])
    except Exception as error:
        entry["status"] = "rejected"
        entry["error"] = _error_message(error)
        try:
            session.context.registry_unregister("pending_namespace", entry["name"])
        except Exception:
            pass
        entry["task"] = True
        return _sync_pending_outcome(entry)
    if isinstance(resolved, (list, tuple)):
        for tool in list(resolved)[:MAX_PENDING_NAMESPACE_TOOLS]:
            if not isinstance(tool, Mapping) or not _is_token(tool.get("name")):
                if not entry["error"]:
                    entry["error"] = "invalid pending namespace tool definition"
                continue
            try:
                extension.register_tool(tool)
                session.context.registry_register("tool", tool["name"], tool)
                if tool["name"] not in entry["registered"]:
                    entry["registered"].append(tool["name"])
            except Exception as error:
                entry["error"] = _error_message(error)
    try:
        session.context.registry_unregister("pending_namespace", entry["name"])
    except Exception as error:
        if not entry["error"]:
            entry["error"] = _error_message(error)
    entry["status"] = "settled"
    entry["task"] = True
    return _sync_pending_outcome(entry)


def _register_pending_namespace_local(
    extension: "ExtensionState",
    namespace: Any,
    ready: Any = None,
    options: Any = None,
    session: Optional["ExtensionSession"] = None,
) -> dict:
    parsed = _parse_pending_namespace(namespace, ready, options)
    entry = extension.pending_namespaces.get(parsed["name"])
    if entry is None:
        entry = {
            "name": parsed["name"],
            "description": parsed["description"],
            "ready": parsed["ready"],
            "status": "pending",
            "registered": [],
            "error": None,
            "started": False,
            "task": None,
        }
        extension.pending_namespaces[parsed["name"]] = entry
        entry["outcome"] = _AwaitableDict(_pending_namespace_snapshot(entry))
    else:
        entry["description"] = parsed["description"]
        entry["ready"] = parsed["ready"]
        entry["status"] = "pending"
        entry["registered"] = []
        entry["error"] = None
        entry["started"] = False
        entry["task"] = None
        _sync_pending_outcome(entry)
    if session is None:
        session = extension._session
    if session is not None and not session.closed:
        return _settle_pending_namespace(extension, session, entry)
    return entry["outcome"]


def _flush_pending_namespaces(extension: "ExtensionState", session: "ExtensionSession") -> None:
    for entry in extension.pending_namespaces.values():
        if entry["status"] == "pending" and not entry.get("started"):
            _settle_pending_namespace(extension, session, entry)


def _get_pending_namespaces_snapshot(extension: "ExtensionState") -> Any:
    output = {}
    for name, entry in extension.pending_namespaces.items():
        output[name] = _pending_namespace_snapshot(entry)
    return output


def _normalize_component_document(value: Any, context: Any = None) -> dict:
    source = _invoke_handler(value, context) if callable(value) else value
    if _is_awaitable_value(source):
        source = _resolve_result(source)
    if isinstance(source, str):
        return {
            "version": 1,
            "kind": "component",
            "id": "comp1",
            "title": "",
            "text": _safe_ui_text(source, MAX_UI_CANVAS_BYTES, ""),
            "children": [],
        }
    if isinstance(source, Mapping):
        try:
            doc = _clone_json(dict(source))
        except Exception:
            static = strip_functions(source)
            doc = dict(static) if isinstance(static, dict) else {}
    else:
        doc = {}
    doc["version"] = 1
    doc["kind"] = "component"
    if not _is_token(doc.get("id"), 64):
        doc["id"] = "comp1"
    doc["title"] = _safe_ui_text(doc.get("title"), 256, "") if isinstance(doc.get("title"), str) else ""
    doc["text"] = _safe_ui_text(doc.get("text"), MAX_UI_CANVAS_BYTES, "") if isinstance(doc.get("text"), str) else ""
    if not isinstance(doc.get("children"), list):
        doc["children"] = []
    return doc


def _is_ui_document_object(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    if isinstance(value.get("children"), (list, tuple)):
        return True
    return isinstance(value.get("kind"), str) and bool(value.get("kind"))


def _ui_document_for_notification(value: Any, slot: str, key: Any = None) -> dict:
    source = value() if callable(value) else value
    if _is_awaitable_value(source):
        source = _resolve_result(source)
    if isinstance(source, Mapping):
        try:
            base = _clone_json(dict(source))
        except Exception:
            static = strip_functions(source)
            base = dict(static) if isinstance(static, dict) else {}
    else:
        base = {}
    doc = dict(base)
    doc["version"] = 1
    if not isinstance(doc.get("kind"), str) or not doc.get("kind"):
        doc["kind"] = "component"
    if doc["kind"] == "component":
        doc["title"] = _safe_ui_text(doc.get("title"), 256, "") if isinstance(doc.get("title"), str) else ""
        doc["text"] = _safe_ui_text(doc.get("text"), MAX_UI_CANVAS_BYTES, "") if isinstance(doc.get("text"), str) else ""
    if not isinstance(doc.get("children"), list):
        doc["children"] = []
    if not _is_token(doc.get("id"), 64):
        doc["id"] = key if _is_token(key, 64) else (
            slot if slot in ("widget", "header", "footer") else "component"
        )
    if slot == "widget" and _is_token(key, 64):
        doc["id"] = key
    return doc


def _canvas_node(rows: Any, options: Any = None) -> dict:
    if isinstance(rows, (list, tuple)):
        text = "\n".join("" if row is None else _js_str(row) for row in rows)
    else:
        text = "" if rows is None else _js_str(rows)
    chars = []
    for char in text:
        if char == "\n":
            chars.append(char)
            continue
        code = ord(char)
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            chars.append(" ")
            continue
        if 0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069 or code in (0x200E, 0x200F):
            chars.append(" ")
            continue
        chars.append(char)
    doc = dict(options) if isinstance(options, Mapping) else {}
    doc["kind"] = "canvas"
    doc["text"] = _bound_utf8("".join(chars), MAX_UI_CANVAS_BYTES)
    doc.pop("children", None)
    if doc.get("focusable") is True:
        doc["focusable"] = False
    return doc


def _renderer_match_score(candidate: Mapping[str, Any], payload: Mapping[str, Any]) -> int:
    target = payload.get("target") if isinstance(payload.get("target"), str) and payload.get("target") else None
    name = payload.get("name") if isinstance(payload.get("name"), str) and payload.get("name") else None
    kind = payload.get("kind") if isinstance(payload.get("kind"), str) and payload.get("kind") else None
    score = 0
    if name and isinstance(candidate.get("name"), str):
        if candidate.get("name") != name:
            return 0
        score += 4
    if target and isinstance(candidate.get("target"), str):
        if candidate.get("target") != target:
            return 0
        score += 2
    if kind and isinstance(candidate.get("kind"), str) and candidate.get("kind") == kind:
        score += 1
    return score
def _renderer_handler(candidate: Any) -> Any:
    if not isinstance(candidate, Mapping):
        return None
    handler = _first_not_none(candidate, "render", "handler", "execute")
    return handler if callable(handler) else None


def _renderer_target(candidate: Any) -> Optional[str]:
    if not isinstance(candidate, Mapping):
        return None
    target = candidate.get("target")
    if isinstance(target, str) and target in RENDERER_TARGETS:
        return target
    kind = candidate.get("kind")
    if isinstance(kind, str) and kind in RENDERER_TARGETS:
        return kind
    return None


def _renderer_name(candidate: Any) -> Optional[str]:
    if not isinstance(candidate, Mapping):
        return None
    name = candidate.get("name")
    return name if isinstance(name, str) and _is_token(name, 64) else None


def _renderer_static_document(candidate: Any) -> Optional[dict]:
    if not isinstance(candidate, Mapping):
        return None
    raw = candidate.get("document") if "document" in candidate else candidate.get("doc")
    if not isinstance(raw, Mapping):
        return None
    try:
        cloned = _clone_json(raw)
        return dict(cloned) if isinstance(cloned, Mapping) else None
    except Exception:
        static = strip_functions(raw)
        return dict(static) if isinstance(static, Mapping) else None


def _renderer_descriptor(candidate: Any, extension: "ExtensionState") -> Optional[dict]:
    target = _renderer_target(candidate)
    name = _renderer_name(candidate)
    if not target or not name:
        return None
    capability = candidate.get("capability")
    if not isinstance(capability, str) or not capability or len(capability) > 64:
        capability = "ui"
    operation = candidate.get("operation")
    if not isinstance(operation, str) or not operation or len(operation) > 64:
        operation = "transform" if target == "markdown" else "render"
    extension_id = extension.extension_id if isinstance(extension.extension_id, str) else ""
    return {
        "target": target,
        "name": name,
        "capability": capability,
        "operation": operation,
        "extension": extension_id,
    }


def _renderer_prefetch_document(
    candidate: Any, extension: "ExtensionState", static_doc: Mapping[str, Any]
) -> Optional[dict]:
    descriptor = _renderer_descriptor(candidate, extension)
    if descriptor is None:
        return None
    doc = dict(static_doc)
    doc["version"] = 1
    doc["kind"] = "renderer"
    doc["renderer"] = descriptor
    if not _is_token(doc.get("id"), 64):
        doc["id"] = "rend1"
    if not isinstance(doc.get("title"), str):
        doc["title"] = ""
    if not isinstance(doc.get("text"), str):
        doc["text"] = ""
    if not isinstance(doc.get("children"), list):
        doc["children"] = []
    return doc


def _markdown_prefetch_document(name: Any, extension: "ExtensionState") -> Optional[dict]:
    if not _is_token(name, 64):
        return None
    extension_id = extension.extension_id if isinstance(extension.extension_id, str) else ""
    return {
        "version": 1,
        "kind": "renderer",
        "id": "rend1",
        "title": "",
        "text": "",
        "children": [],
        "renderer": {
            "target": "markdown",
            "name": name,
            "capability": "ui",
            "operation": "transform",
            "extension": extension_id,
        },
    }


def _renderer_prefetch_hints(payload: Mapping[str, Any]) -> dict:
    context = payload.get("context")
    if isinstance(context, str) and context:
        context = _parse_json_or(context, None)
    source = context if isinstance(context, Mapping) else {}
    target = payload.get("target")
    if not (isinstance(target, str) and target):
        target = source.get("target")
    name = payload.get("name")
    if not (isinstance(name, str) and name):
        name = source.get("name")
    return {
        "target": target if isinstance(target, str) and target else None,
        "name": name if isinstance(name, str) and name else None,
    }


def _select_prefetch_renderer(extension: "ExtensionState", payload: Mapping[str, Any]) -> Optional[dict]:
    hints = _renderer_prefetch_hints(payload)
    has_hints = bool(hints["target"] or hints["name"])
    static_choice = None
    generic_choice = None
    for candidate in extension.renderers:
        if not isinstance(candidate, Mapping):
            continue
        target = _renderer_target(candidate)
        name = _renderer_name(candidate)
        if has_hints:
            if hints["target"] and target != hints["target"]:
                continue
            if hints["name"] and name != hints["name"]:
                continue
        static_doc = _renderer_static_document(candidate)
        if static_doc is not None and _renderer_descriptor(candidate, extension) is not None:
            if static_choice is None:
                static_choice = {"renderer": candidate, "static_document": static_doc}
            if not has_hints:
                break
            continue
        if candidate.get("kind") == "renderer" and _renderer_handler(candidate) is not None:
            if generic_choice is None:
                generic_choice = candidate
    if static_choice is not None:
        return static_choice
    if generic_choice is not None:
        return {"renderer": generic_choice}
    if not has_hints or hints["target"] == "markdown":
        for entry in extension.markdown_transformers.values():
            if not isinstance(entry, Mapping):
                continue
            entry_name = entry.get("name")
            if hints["name"] and entry_name != hints["name"]:
                continue
            if not _is_token(entry_name, 64):
                continue
            return {"markdown_name": entry_name}
    return None


# ---------------------------------------------------------------------------
# Extension definition state


class _ExtensionEvents:
    def __init__(self, extension: "ExtensionState") -> None:
        self._extension = extension

    def on(self, topic: Any, handler: Any) -> "_ExtensionEvents":
        if not _is_event_topic(topic):
            raise ValueError("invalid event topic")
        handlers = list(handler) if isinstance(handler, (list, tuple)) else [handler]
        if not handlers or any(not callable(item) for item in handlers):
            raise TypeError("event handler must be a function")
        self._extension.event_handlers.setdefault(topic, []).extend(handlers)
        return self

    def emit(self, topic: Any, data: Any = None) -> bool:
        return _emit_extension_event(self._extension, topic, data)


class ExtensionState:
    """Mutable extension definition returned by :func:`define_extension`."""

    def __init__(self) -> None:
        self.__harness_extension__ = True
        self.extension_id = ""
        self.capabilities: list[str] = []
        self.explicit_capabilities = False
        self.tools: dict[str, dict] = {}
        self.commands: dict[str, dict] = {}
        self.providers: dict[str, dict] = {}
        self.mcp_servers: list[dict] = []
        self.renderers: list[dict] = []
        self.shortcuts: list[dict] = []
        self.hooks: dict[str, list] = {}
        self.tick_handlers: list = []
        self.custom_handlers: dict[str, Any] = {}
        self.flags: dict[str, dict] = {}
        self.event_handlers: dict[str, list] = {}
        self.markdown_transformers: dict[str, dict] = {}
        self.pending_namespaces: dict[str, dict] = {}
        self.host_registrations: dict[str, dict] = {}
        self._session: Optional["ExtensionSession"] = None
        self.events = _ExtensionEvents(self)

    # camelCase compatibility properties
    @property
    def extensionId(self) -> str:
        return self.extension_id

    @extensionId.setter
    def extensionId(self, value: str) -> None:
        self.extension_id = value

    @property
    def mcpServers(self) -> list[dict]:
        return self.mcp_servers

    @property
    def tickHandlers(self) -> list:
        return self.tick_handlers

    @property
    def customHandlers(self) -> dict:
        return self.custom_handlers

    @property
    def eventHandlers(self) -> dict:
        return self.event_handlers

    @property
    def markdownTransformers(self) -> dict:
        return self.markdown_transformers

    @property
    def pendingNamespaces(self) -> dict:
        return self.pending_namespaces

    @property
    def hostRegistrations(self) -> dict:
        return self.host_registrations

    @property
    def explicitCapabilities(self) -> bool:
        return self.explicit_capabilities

    @explicitCapabilities.setter
    def explicitCapabilities(self, value: bool) -> None:
        self.explicit_capabilities = value

    @property
    def __harnessExtension(self) -> bool:
        return True

    def on(self, event: Any, handler: Any) -> "ExtensionState":
        if isinstance(event, (list, tuple)):
            for item in event:
                self.on(item, handler)
            return self
        handlers = list(handler) if isinstance(handler, (list, tuple)) else [handler]
        if len(handlers) == 0 or any(not callable(item) for item in handlers):
            raise TypeError("extension event handler must be a function")
        key = normalize_event_name(event)
        self.hooks.setdefault(key, []).extend(handlers)
        return self

    def on_tick(self, handler: Any) -> "ExtensionState":
        if not callable(handler):
            raise TypeError("tick handler must be a function")
        self.tick_handlers.append(handler)
        return self

    onTick = on_tick

    def handle(self, route: Any, handler: Any) -> "ExtensionState":
        if not isinstance(route, str) or not callable(handler):
            raise TypeError("custom handler requires a route string and function")
        key = route if "/" in route else route.replace(".", "/")
        self.custom_handlers[key] = handler
        return self

    def register_tool(self, name_or_definition: Any, maybe_execute: Any = None) -> "ExtensionState":
        if isinstance(name_or_definition, str):
            if callable(maybe_execute):
                definition = {"name": name_or_definition, "execute": maybe_execute}
            elif isinstance(maybe_execute, Mapping):
                definition = {"name": name_or_definition, **maybe_execute}
            else:
                definition = {"name": name_or_definition}
        elif isinstance(name_or_definition, Mapping):
            definition = dict(name_or_definition)
        else:
            raise TypeError("invalid tool definition")
        if not _is_token(definition.get("name")):
            raise ValueError("invalid extension tool name")
        if not isinstance(definition.get("description"), str):
            definition["description"] = ""
        parameters = _first_not_none(definition, "parameters", "inputSchema", "schema")
        definition["parameters"] = dict(parameters) if isinstance(parameters, Mapping) else _default_tool_parameters()
        self.tools[definition["name"]] = definition
        return self

    registerTool = register_tool

    def register_command(self, name_or_definition: Any, maybe_definition: Any = None) -> "ExtensionState":
        if isinstance(name_or_definition, str):
            if callable(maybe_definition):
                definition = {"name": name_or_definition, "handler": maybe_definition}
            elif isinstance(maybe_definition, Mapping):
                definition = {"name": name_or_definition, **maybe_definition}
            else:
                definition = {"name": name_or_definition}
        elif isinstance(name_or_definition, Mapping):
            definition = dict(name_or_definition)
        else:
            raise TypeError("invalid command definition")
        name = _first_not_none(definition, "name", "command")
        if not _is_token(name):
            raise ValueError("invalid extension command name")
        definition["name"] = name
        if not isinstance(definition.get("description"), str):
            definition["description"] = ""
        if "argument_hint" not in definition and "argumentHint" in definition:
            definition["argument_hint"] = definition["argumentHint"]
        if not isinstance(definition.get("argument_hint"), str):
            definition["argument_hint"] = ""
        if not isinstance(definition.get("completions"), list):
            definition["completions"] = []
        self.commands[name] = definition
        return self

    registerCommand = register_command

    def register_provider(self, id_or_definition: Any, maybe_definition: Any = None) -> "ExtensionState":
        if isinstance(id_or_definition, str):
            provider_id = id_or_definition
            definition = dict(maybe_definition) if isinstance(maybe_definition, Mapping) else {}
        elif isinstance(id_or_definition, Mapping):
            definition = dict(id_or_definition)
            provider_id = _first_not_none(definition, "id", "name", "provider")
        else:
            raise TypeError("invalid provider definition")
        if not _is_token(provider_id, 128):
            raise ValueError("invalid extension provider id")
        self.providers[provider_id] = definition
        return self

    registerProvider = register_provider

    def register_mcp_server(self, definition: Any) -> "ExtensionState":
        if not isinstance(definition, Mapping):
            raise TypeError("invalid MCP server definition")
        entry = dict(definition)
        if not _is_token(entry.get("name"), 128):
            raise ValueError("invalid MCP server name")
        self.mcp_servers.append(entry)
        return self

    registerMcpServer = register_mcp_server

    def register_renderer(self, definition: Any) -> "ExtensionState":
        if not isinstance(definition, Mapping):
            raise TypeError("invalid renderer definition")
        entry = dict(definition)
        if not isinstance(entry.get("kind"), str):
            entry["kind"] = entry["target"] if isinstance(entry.get("target"), str) else "renderer"
        self.renderers.append(entry)
        return self

    registerRenderer = register_renderer

    def register_shortcut(self, definition: Any) -> "ExtensionState":
        if not isinstance(definition, Mapping):
            raise TypeError("invalid shortcut definition")
        self.shortcuts.append(dict(definition))
        return self

    registerShortcut = register_shortcut

    def register_flag(self, name: Any, definition: Any) -> "ExtensionState":
        flag = _normalize_flag_definition(name, definition)
        payload = _flag_definition_payload(flag)
        self.flags[flag["name"]] = flag
        _queue_host_registration(self, "flag", flag["name"], payload)
        return self

    registerFlag = register_flag

    def get_flag(self, name: Any) -> Any:
        return _get_extension_flag(self, self._session, name)

    getFlag = get_flag

    def get_all_flags(self) -> Any:
        return _get_all_extension_flags(self, self._session)

    getAllFlags = get_all_flags

    def register_message_renderer(self, custom_type: Any, renderer: Any) -> "ExtensionState":
        built = _register_typed_renderer_local(self, "message", custom_type, renderer)
        _queue_host_registration(self, "renderer", custom_type, built["host_definition"])
        return self

    registerMessageRenderer = register_message_renderer

    def register_entry_renderer(self, custom_type: Any, renderer: Any) -> "ExtensionState":
        built = _register_typed_renderer_local(self, "entry", custom_type, renderer)
        _queue_host_registration(self, "renderer", custom_type, built["host_definition"])
        return self

    registerEntryRenderer = register_entry_renderer

    def register_component(self, name: Any, renderer: Any) -> "ExtensionState":
        built = _register_typed_renderer_local(self, "component", name, renderer)
        _queue_host_registration(self, "renderer", name, built["host_definition"])
        return self

    registerComponent = register_component

    def register_markdown_transformer(self, transformer: Any, options: Any = None) -> "ExtensionState":
        registered = _register_markdown_transformer_local(self, transformer, options)
        _queue_host_registration(self, "renderer", registered["name"], registered["host_definition"])
        return self

    registerMarkdownTransformer = register_markdown_transformer

    def register_pending_namespace(self, namespace: Any, ready: Any = None, options: Any = None) -> dict:
        return _register_pending_namespace_local(self, namespace, ready, options)

    registerPendingNamespace = register_pending_namespace

    def get_pending_namespaces(self) -> dict:
        return _get_pending_namespaces_snapshot(self)

    getPendingNamespaces = get_pending_namespaces

    def resolve_capabilities(self) -> list[str]:
        caps = _normalize_capabilities(self.capabilities)

        def add(capability: str) -> None:
            if _is_token(capability) and capability not in caps:
                caps.append(capability)

        if self.event_handlers:
            add("events")
            add("runtime")
        if self.flags or self.pending_namespaces:
            add("registry")
        if self.markdown_transformers:
            add("ui")
        if self.explicit_capabilities:
            self.capabilities = caps
            return self.capabilities
        if self.tools:
            add("tools")
        if self.commands:
            add("commands")
        if self.hooks:
            add("hooks")
        if self.providers:
            add("providers")
        if self.mcp_servers:
            add("mcp")
        if self.renderers:
            add("ui")
        if self.tick_handlers:
            add("runtime")
        self.capabilities = caps
        return self.capabilities

    resolveCapabilities = resolve_capabilities


def _normalize_capabilities(values: Any) -> list[str]:
    output: list[str] = []
    if not isinstance(values, (list, tuple)):
        return output
    for value in values:
        if not _is_token(value):
            continue
        if value not in output:
            output.append(value)
    return output


def create_extension_state() -> ExtensionState:
    return ExtensionState()


createExtensionState = create_extension_state


def _apply_declarative_spec(extension: ExtensionState, spec: Mapping[str, Any]) -> None:
    if isinstance(spec.get("capabilities"), (list, tuple)):
        extension.explicit_capabilities = True
        extension.capabilities = _normalize_capabilities(spec["capabilities"])
    for key in ("extensionId", "extension_id", "id"):
        if isinstance(spec.get(key), str):
            extension.extension_id = spec[key]
            break

    events = spec.get("events")
    if events is None and isinstance(spec.get("on"), Mapping):
        events = spec["on"]
    if isinstance(events, Mapping):
        for event, handler in events.items():
            extension.on(event, handler)
    hooks = spec.get("hooks")
    if isinstance(hooks, Mapping):
        for event, handler in hooks.items():
            extension.on(event, handler)

    tools = spec.get("tools")
    if isinstance(tools, (list, tuple)):
        for tool in tools:
            extension.register_tool(tool)
    elif isinstance(tools, Mapping):
        for name, tool in tools.items():
            if callable(tool):
                extension.register_tool({"name": name, "execute": tool})
            else:
                extension.register_tool({"name": name, **(dict(tool) if isinstance(tool, Mapping) else {})})

    commands = spec.get("commands")
    if isinstance(commands, (list, tuple)):
        for command in commands:
            extension.register_command(command)
    elif isinstance(commands, Mapping):
        for name, command in commands.items():
            if callable(command):
                extension.register_command({"name": name, "handler": command})
            else:
                extension.register_command({"name": name, **(dict(command) if isinstance(command, Mapping) else {})})

    flags = spec.get("flags")
    if isinstance(flags, (list, tuple)):
        for flag in flags:
            if isinstance(flag, Mapping) and isinstance(flag.get("name"), str):
                extension.register_flag(flag["name"], flag)
    elif isinstance(flags, Mapping):
        for name, definition in flags.items():
            extension.register_flag(name, dict(definition) if isinstance(definition, Mapping) else {})

    pending_namespaces = spec.get("pendingNamespaces")
    if isinstance(pending_namespaces, (list, tuple)):
        for entry in pending_namespaces:
            if isinstance(entry, str):
                extension.register_pending_namespace(entry, [])
            elif isinstance(entry, Mapping):
                extension.register_pending_namespace(entry, entry.get("ready"), entry)
    elif isinstance(pending_namespaces, Mapping):
        for name, value in pending_namespaces.items():
            if isinstance(value, Mapping):
                extension.register_pending_namespace({**dict(value), "name": name}, value.get("ready"), value)
            else:
                extension.register_pending_namespace(name, value)

    providers = spec.get("providers")
    if isinstance(providers, (list, tuple)):
        for provider in providers:
            extension.register_provider(provider)
    elif isinstance(providers, Mapping):
        for provider_id, provider in providers.items():
            extension.register_provider(provider_id, dict(provider) if isinstance(provider, Mapping) else {})

    servers = _first_not_none(spec, "mcpServers", "mcp_servers", "mcp")
    if isinstance(servers, (list, tuple)):
        for server in servers:
            extension.register_mcp_server(server)
    elif isinstance(servers, Mapping):
        for name, server in servers.items():
            extension.register_mcp_server({"name": name, **(dict(server) if isinstance(server, Mapping) else {})})

    renderers = spec.get("renderers")
    if isinstance(renderers, (list, tuple)):
        for renderer in renderers:
            extension.register_renderer(renderer)
    elif isinstance(renderers, Mapping):
        for name, renderer in renderers.items():
            extension.register_renderer({"name": name, **(dict(renderer) if isinstance(renderer, Mapping) else {})})

    shortcuts = spec.get("shortcuts")
    if isinstance(shortcuts, (list, tuple)):
        for shortcut in shortcuts:
            extension.register_shortcut(shortcut)
    elif isinstance(shortcuts, Mapping):
        for name, shortcut in shortcuts.items():
            extension.register_shortcut({"name": name, **(dict(shortcut) if isinstance(shortcut, Mapping) else {})})

    handlers = spec.get("handlers")
    if isinstance(handlers, Mapping):
        for route, handler in handlers.items():
            extension.handle(route, handler)

    if callable(spec.get("tick")):
        extension.on_tick(spec["tick"])
    spec_on_tick = spec.get("onTick")
    if callable(spec_on_tick) and spec_on_tick is not extension.on_tick:
        extension.on_tick(spec_on_tick)
    if callable(spec.get("setup")):
        spec["setup"](extension)
    if callable(spec.get("activate")):
        spec["activate"](extension)


def define_extension(spec: Any = None, **kwargs: Any) -> ExtensionState:
    """Define an extension from a declarative mapping or setup callable."""
    extension = create_extension_state()
    if callable(spec):
        spec(extension)
        if kwargs:
            _apply_declarative_spec(extension, kwargs)
    else:
        merged: dict[str, Any] = {}
        if isinstance(spec, Mapping):
            merged.update(spec)
        elif spec is not None:
            raise TypeError("extension definition must be a mapping or setup function")
        merged.update(kwargs)
        _apply_declarative_spec(extension, merged)
    extension.resolve_capabilities()
    return extension


# ---------------------------------------------------------------------------
# Handler context


class _AwaitableDict(dict):
    """Dictionary callback result that also supports ``await``."""

    def __await__(self):
        async def ready():
            return self

        return ready().__await__()


class _AwaitableList(list):
    """List callback result that also supports ``await``."""

    def __await__(self):
        async def ready():
            return self

        return ready().__await__()


class _AwaitableStr(str):
    """String callback result that also supports ``await``."""

    def __await__(self):
        async def ready():
            return self

        return ready().__await__()


def _awaitable_value(value: Any) -> Any:
    if isinstance(value, dict) and not isinstance(value, _AwaitableDict):
        return _AwaitableDict(value)
    if isinstance(value, list) and not isinstance(value, _AwaitableList):
        return _AwaitableList(value)
    if isinstance(value, str) and not isinstance(value, _AwaitableStr):
        return _AwaitableStr(value)
    return value


def _is_awaitable_value(value: Any) -> bool:
    if isinstance(value, (_AwaitableDict, _AwaitableList, _AwaitableStr)):
        return False
    return inspect.isawaitable(value)


class _UiNamespace:
    def __init__(self, context: "ExtensionContext") -> None:
        self._ctx = context
        self._session = context._session

    def _ui_result(self, response: "CallbackResponse") -> Any:
        if not response.ok:
            raise RuntimeError(response.error or "extension UI callback failed")
        parsed = _parse_json_or(response.payload, None)
        return _awaitable_value(response.payload if parsed is None else parsed)

    def select(self, title: Any, options: Any = None) -> Any:
        if isinstance(options, (list, tuple)):
            values = [_js_str(value) for value in options]
        else:
            values = []
        response = self._session.callback("ui", "select", {"title": _string_or_empty(title), "options": values})
        return self._ui_result(response)

    def confirm(self, title: Any, message: Any = "") -> Any:
        response = self._session.callback(
            "ui", "confirm", {"title": _string_or_empty(title), "message": _string_or_empty(message)}
        )
        return self._ui_result(response)

    def input(self, title: Any, placeholder: Any = "") -> Any:
        response = self._session.callback(
            "ui", "input", {"title": _string_or_empty(title), "placeholder": _string_or_empty(placeholder)}
        )
        return self._ui_result(response)

    def editor(self, title: Any, prefill: Any = "") -> Any:
        response = self._session.callback(
            "ui", "editor", {"title": _string_or_empty(title), "prefill": _string_or_empty(prefill)}
        )
        return self._ui_result(response)

    def notify(self, message: Any, notify_type: Any = "info") -> bool:
        kind = notify_type if isinstance(notify_type, str) and len(notify_type) > 0 else "info"
        return self._session.notify(
            "ui.notify", {"notifyType": kind, "message": _string_or_empty(message)}
        )

    def set_status(self, key: Any, text: Any) -> bool:
        return self._session.notify(
            "ui.setStatus", {"statusKey": _string_or_empty(key), "statusText": _string_or_empty(text)}
        )

    setStatus = set_status

    def set_widget(self, key: Any, lines: Any) -> bool:
        if isinstance(lines, (list, tuple)) and len(lines) == 1 and _is_ui_document_object(lines[0]):
            lines = lines[0]
        if _is_ui_document_object(lines):
            return self._session.notify(
                "ui.setWidget",
                {
                    "widgetKey": _string_or_empty(key),
                    "document": _ui_document_for_notification(lines, "widget", key),
                },
            )
        if isinstance(lines, (list, tuple)):
            values = [_js_str(line) for line in lines]
        else:
            values = [_string_or_empty(lines)]
        return self._session.notify(
            "ui.setWidget", {"widgetKey": _string_or_empty(key), "widgetLines": values}
        )

    setWidget = set_widget

    def set_header(self, lines: Any) -> bool:
        if isinstance(lines, (list, tuple)) and len(lines) == 1 and _is_ui_document_object(lines[0]):
            lines = lines[0]
        if _is_ui_document_object(lines):
            return self._session.notify(
                "ui.setHeader", {"document": _ui_document_for_notification(lines, "header")}
            )
        values = [_js_str(line) for line in lines] if isinstance(lines, (list, tuple)) else [_string_or_empty(lines)]
        return self._session.notify("ui.setHeader", {"lines": values})

    setHeader = set_header

    def set_footer(self, lines: Any) -> bool:
        if isinstance(lines, (list, tuple)) and len(lines) == 1 and _is_ui_document_object(lines[0]):
            lines = lines[0]
        if _is_ui_document_object(lines):
            return self._session.notify(
                "ui.setFooter", {"document": _ui_document_for_notification(lines, "footer")}
            )
        values = [_js_str(line) for line in lines] if isinstance(lines, (list, tuple)) else [_string_or_empty(lines)]
        return self._session.notify("ui.setFooter", {"lines": values})

    setFooter = set_footer

    def document(self, document_or_fn: Any) -> bool:
        return self._session.notify(
            "ui.document", _ui_document_for_notification(document_or_fn, "component")
        )

    def set_title(self, title: Any) -> bool:
        return self._session.notify("ui.setTitle", {"title": _string_or_empty(title)})

    setTitle = set_title

    def set_editor_text(self, text: Any) -> bool:
        return self._session.notify("ui.set_editor_text", {"text": _string_or_empty(text)})

    setEditorText = set_editor_text

    def paste_to_editor(self, text: Any) -> bool:
        return self._session.notify("ui.pasteToEditor", {"text": _string_or_empty(text)})

    pasteToEditor = paste_to_editor

    def component(self, document_or_fn: Any) -> Any:
        return _awaitable_value(_normalize_component_document(document_or_fn, self._ctx))

    def canvas(self, rows: Any, options: Any = None) -> Any:
        return _awaitable_value(_canvas_node(rows, options))

    def get_context(self) -> dict:
        return self._ctx.get_context()

    getContext = get_context


class _ActionSession:
    def __init__(self, invoke) -> None:
        self._invoke = invoke

    def compact(self, payload: Any = None) -> Any:
        return self._invoke("session.compact", payload if payload is not None else {})

    def new(self, payload: Any = None) -> Any:
        return self._invoke("session.new", payload if payload is not None else {})

    def switch(self, payload: Any = None) -> Any:
        return self._invoke("session.switch", payload if payload is not None else {})

    def fork(self, payload: Any = None) -> Any:
        return self._invoke("session.fork", payload if payload is not None else {})

    def navigate_tree(self, payload: Any = None) -> Any:
        return self._invoke("session.navigateTree", payload if payload is not None else {})

    navigateTree = navigate_tree

    def rename(self, payload: Any = None) -> Any:
        return self._invoke("session.rename", payload if payload is not None else {})

    def label(self, payload: Any = None) -> Any:
        return self._invoke("session.label", payload if payload is not None else {})

    def append_entry(self, payload: Any = None) -> Any:
        return self._invoke("session.appendEntry", payload if payload is not None else {})

    appendEntry = append_entry

    def append_usage(self, payload: Any = None) -> Any:
        return self._invoke("session.appendUsage", payload if payload is not None else {})

    appendUsage = append_usage

    def abort(self, payload: Any = None) -> Any:
        return self._invoke("session.abort", payload if payload is not None else {})

    def reload(self, payload: Any = None) -> Any:
        return self._invoke("session.reload", payload if payload is not None else {})


class _ActionModel:
    def __init__(self, invoke) -> None:
        self._invoke = invoke

    def set(self, payload: Any = None) -> Any:
        return self._invoke("model.set", payload if payload is not None else {})


class _ActionThinking:
    def __init__(self, invoke) -> None:
        self._invoke = invoke

    def set(self, payload: Any = None) -> Any:
        return self._invoke("thinking.set", payload if payload is not None else {})


class _ActionTools:
    def __init__(self, invoke) -> None:
        self._invoke = invoke

    def set_active(self, payload: Any = None) -> Any:
        return self._invoke("tools.setActive", payload if payload is not None else {})

    setActive = set_active

    def execute(self, payload: Any = None) -> Any:
        return self._invoke("tools.execute", payload if payload is not None else {})


class _ActionProcess:
    def __init__(self, invoke) -> None:
        self._invoke = invoke

    def exec(self, payload: Any = None) -> Any:
        return self._invoke("process.exec", payload if payload is not None else {})


class _ActionSettings:
    def __init__(self, invoke) -> None:
        self._invoke = invoke

    def get(self) -> Any:
        return self._invoke("settings.get", {})


class ActionContext:
    """Host action callbacks (manifest must declare ``action``)."""

    def __init__(self, session: "ExtensionSession") -> None:
        self._session = session
        self.session = _ActionSession(self.invoke)
        self.model = _ActionModel(self.invoke)
        self.thinking = _ActionThinking(self.invoke)
        self.tools = _ActionTools(self.invoke)
        self.process = _ActionProcess(self.invoke)
        self.settings = _ActionSettings(self.invoke)

    def __call__(self, operation: str, payload: Any = None) -> Any:
        return self.invoke(operation, payload)

    def invoke(self, operation: str, payload: Any = None) -> Any:
        if operation != "settings.get" and operation not in ACTION_OPERATIONS:
            raise ValueError(f"unsupported action operation: {operation}")
        if not _printable_string(operation, 128):
            raise ValueError("invalid action operation")
        body = dict(payload) if isinstance(payload, Mapping) else {}
        response = self._session.callback("action", operation, body)
        if not response.ok:
            raise RuntimeError(response.error or f"action {operation} failed")
        parsed = _parse_json_or(response.payload, {"status": "ok"})
        return _awaitable_value({"status": "ok"} if parsed is None else parsed)

    def get_settings(self) -> Any:
        return self.settings.get()

    getSettings = get_settings


class _RegistryNamespace:
    def __init__(self, context: "ExtensionContext") -> None:
        self._ctx = context

    def register(self, kind: str, name_or_definition: Any, definition: Any = None) -> Any:
        return self._ctx.registry_register(kind, name_or_definition, definition)

    def unregister(self, kind: str, name: str) -> Any:
        return self._ctx.registry_unregister(kind, name)


class _ContextEvents:
    def __init__(self, extension: ExtensionState, session: "ExtensionSession") -> None:
        self._extension = extension
        self._session = session

    def on(self, topic: Any, handler: Any) -> "_ExtensionEvents":
        return self._extension.events.on(topic, handler)

    def emit(self, topic: Any, data: Any = None) -> bool:
        return _emit_extension_event(self._extension, topic, data, self._session)


class ExtensionContext:
    """Per-session context passed to tools, commands, hooks, and ticks."""

    def __init__(self, extension: ExtensionState, session: "ExtensionSession") -> None:
        self._extension = extension
        self._session = session
        cwd = os.getcwd()
        self.cwd = cwd
        self.workspace = cwd
        self.extension_id = extension.extension_id or ""
        self.permission_mode = ""
        self.project_trusted = False
        self.ui = _UiNamespace(self)
        self.events = _ContextEvents(extension, session)
        self.action = ActionContext(session)
        self.registry = _RegistryNamespace(self)

    @property
    def extensionId(self) -> str:
        return self.extension_id

    @extensionId.setter
    def extensionId(self, value: str) -> None:
        self.extension_id = value

    @property
    def permissionMode(self) -> str:
        return self.permission_mode

    @permissionMode.setter
    def permissionMode(self, value: str) -> None:
        self.permission_mode = value

    @property
    def projectTrusted(self) -> bool:
        return self.project_trusted

    @projectTrusted.setter
    def projectTrusted(self, value: bool) -> None:
        self.project_trusted = value

    def get_context(self) -> dict:
        response = self._session.callback("context", "getContext", {})
        if not response.ok:
            raise RuntimeError(response.error or "context callback failed")
        parsed = _parse_json_or(response.payload, {})
        if parsed is None:
            parsed = {}
        if not isinstance(parsed, dict):
            parsed = {}
        if isinstance(parsed.get("cwd"), str) and parsed["cwd"]:
            self.cwd = parsed["cwd"]
        if isinstance(parsed.get("workspace"), str) and parsed["workspace"]:
            self.workspace = parsed["workspace"]
        extension_id = _first_not_none(parsed, "extension", "extensionId")
        if isinstance(extension_id, str) and extension_id:
            self.extension_id = extension_id
            self._extension.extension_id = extension_id
        if isinstance(parsed.get("permission_mode"), str):
            self.permission_mode = parsed["permission_mode"]
        if isinstance(parsed.get("project_trusted"), bool):
            self.project_trusted = parsed["project_trusted"]
        return _awaitable_value(parsed)

    getContext = get_context

    def registry_register(self, kind: str, name_or_definition: Any, definition: Any = None) -> Any:
        if kind not in REGISTRY_KINDS:
            raise ValueError(f"unsupported registry kind: {kind}")
        if isinstance(name_or_definition, str):
            name = name_or_definition
            source = dict(definition) if isinstance(definition, Mapping) else {}
        elif isinstance(name_or_definition, Mapping):
            source = dict(definition) if isinstance(definition, Mapping) else dict(name_or_definition)
            name = _registry_identity(kind, name_or_definition) or _registry_identity(kind, source)
        else:
            raise ValueError("registry registration requires a name or definition object")
        if not _is_registry_name(name):
            raise ValueError("invalid registry name")
        payload_definition = _registry_definition_payload(kind, name, source)
        response = self._session.callback(
            "registry",
            "register",
            {"kind": kind, "name": name, "definition": payload_definition},
        )
        if not response.ok:
            raise RuntimeError(response.error or "registry register failed")
        fallback = {"status": "registered", "kind": kind, "name": name}
        parsed = _parse_json_or(response.payload, fallback)
        return _awaitable_value(fallback if parsed is None else parsed)

    registryRegister = registry_register

    def registry_unregister(self, kind: str, name: str) -> Any:
        if kind not in REGISTRY_KINDS:
            raise ValueError(f"unsupported registry kind: {kind}")
        if not _is_registry_name(name):
            raise ValueError("invalid registry name")
        response = self._session.callback("registry", "unregister", {"kind": kind, "name": name})
        if not response.ok:
            raise RuntimeError(response.error or "registry unregister failed")
        fallback = {"status": "unregistered", "kind": kind, "name": name}
        parsed = _parse_json_or(response.payload, fallback)
        return _awaitable_value(fallback if parsed is None else parsed)

    registryUnregister = registry_unregister

    def register_tool(self, name_or_definition: Any, definition: Any = None) -> Any:
        return self.registry_register("tool", name_or_definition, definition)

    def register_command(self, name_or_definition: Any, definition: Any = None) -> Any:
        return self.registry_register("command", name_or_definition, definition)

    def register_shortcut(self, name_or_definition: Any, definition: Any = None) -> Any:
        return self.registry_register("shortcut", name_or_definition, definition)

    def register_provider(self, name_or_definition: Any, definition: Any = None) -> Any:
        return self.registry_register("provider", name_or_definition, definition)

    def register_mcp_server(self, name_or_definition: Any, definition: Any = None) -> Any:
        return self.registry_register("mcp", name_or_definition, definition)

    def register_renderer(self, name_or_definition: Any, definition: Any = None) -> Any:
        return self.registry_register("renderer", name_or_definition, definition)

    def unregister_tool(self, name: str) -> Any:
        return self.registry_unregister("tool", name)

    def unregister_command(self, name: str) -> Any:
        return self.registry_unregister("command", name)

    def unregister_shortcut(self, name: str) -> Any:
        return self.registry_unregister("shortcut", name)

    def unregister_provider(self, name: str) -> Any:
        return self.registry_unregister("provider", name)

    def unregister_mcp_server(self, name: str) -> Any:
        return self.registry_unregister("mcp", name)

    def unregister_renderer(self, name: str) -> Any:
        return self.registry_unregister("renderer", name)

    def get_flag(self, name: Any) -> Any:
        return _get_extension_flag(self._extension, self._session, name)

    getFlag = get_flag

    def get_all_flags(self) -> Any:
        return _get_all_extension_flags(self._extension, self._session)

    getAllFlags = get_all_flags

    def register_flag(self, name: Any, definition: Any) -> Any:
        flag = _normalize_flag_definition(name, definition)
        payload = _flag_definition_payload(flag)
        self._extension.flags[flag["name"]] = flag
        try:
            result = self.registry_register("flag", flag["name"], payload)
            _mark_host_registration_sent(self._extension, "flag", flag["name"], True)
            return result
        except Exception:
            _mark_host_registration_sent(self._extension, "flag", flag["name"], False)
            raise

    registerFlag = register_flag

    def _register_typed_host_renderer(self, target: str, name: Any, renderer: Any) -> Any:
        built = _register_typed_renderer_local(self._extension, target, name, renderer)
        try:
            result = self.registry_register("renderer", name, built["host_definition"])
            _mark_host_registration_sent(self._extension, "renderer", name, True)
            return result
        except Exception:
            _mark_host_registration_sent(self._extension, "renderer", name, False)
            raise

    def register_message_renderer(self, custom_type: Any, renderer: Any) -> Any:
        return self._register_typed_host_renderer("message", custom_type, renderer)

    registerMessageRenderer = register_message_renderer

    def register_entry_renderer(self, custom_type: Any, renderer: Any) -> Any:
        return self._register_typed_host_renderer("entry", custom_type, renderer)

    registerEntryRenderer = register_entry_renderer

    def register_component(self, name: Any, renderer: Any) -> Any:
        return self._register_typed_host_renderer("component", name, renderer)

    registerComponent = register_component

    def register_markdown_transformer(self, transformer: Any, options: Any = None) -> Any:
        registered = _register_markdown_transformer_local(self._extension, transformer, options)
        try:
            result = self.registry_register("renderer", registered["name"], registered["host_definition"])
            _mark_host_registration_sent(self._extension, "renderer", registered["name"], True)
            return result
        except Exception:
            _mark_host_registration_sent(self._extension, "renderer", registered["name"], False)
            raise

    registerMarkdownTransformer = register_markdown_transformer

    def register_pending_namespace(self, namespace: Any, ready: Any = None, options: Any = None) -> dict:
        return _register_pending_namespace_local(
            self._extension, namespace, ready, options, self._session
        )

    registerPendingNamespace = register_pending_namespace

    def get_pending_namespaces(self) -> dict:
        return _get_pending_namespaces_snapshot(self._extension)

    getPendingNamespaces = get_pending_namespaces

    registerTool = register_tool
    registerCommand = register_command
    registerShortcut = register_shortcut
    registerProvider = register_provider
    registerMcpServer = register_mcp_server
    registerRenderer = register_renderer
    unregisterTool = unregister_tool
    unregisterCommand = unregister_command
    unregisterShortcut = unregister_shortcut
    unregisterProvider = unregister_provider
    unregisterMcpServer = unregister_mcp_server
    unregisterRenderer = unregister_renderer


def create_context(extension: ExtensionState, session: "ExtensionSession") -> ExtensionContext:
    return ExtensionContext(extension, session)


# ---------------------------------------------------------------------------
# Protocol message encoding


def _encode_protocol_message(message: Any, label: str = "extension message") -> bytes:
    if not isinstance(message, Mapping):
        raise FrameError("invalid extension message", "INVALID")
    payload = ""
    if "payload" in message:
        if not isinstance(message["payload"], str):
            raise FrameError(f"{label} payload must be a string", "INVALID")
        payload = message["payload"]
        if _utf8_len(payload) > MAX_MESSAGE_BYTES:
            raise FrameError(f"{label} payload exceeds {MAX_MESSAGE_BYTES} bytes", "TOO_LARGE")
    error = message.get("error")
    if isinstance(error, str) and _utf8_len(error) > MAX_MESSAGE_ERROR_BYTES:
        raise FrameError(f"{label} error exceeds {MAX_MESSAGE_ERROR_BYTES} bytes", "TOO_LARGE")
    if message.get("kind") == "stream":
        seq = message.get("seq")
        if not _is_int(seq) or seq < 0 or seq >= MAX_STREAM_CHUNKS:
            raise FrameError("extension stream sequence is invalid or exceeds its bound", "INVALID")
        if isinstance(error, str) and len(error) > 0:
            if len(payload) > 0 or message.get("final") is not True:
                raise FrameError("invalid extension stream error frame", "INVALID")
    try:
        encoded = _json_compact(message)
    except Exception as error_value:
        raise FrameError(f"{label} is not serializable", "INVALID") from error_value
    data = encoded.encode("utf-8")
    if len(data) > MAX_MESSAGE_FRAME_BYTES:
        raise FrameError(f"{label} exceeds {MAX_MESSAGE_FRAME_BYTES} bytes", "TOO_LARGE")
    return encode_frame(data)


class CallbackResponse:
    """Host answer to a sidecar callback, with attribute and mapping access."""

    __slots__ = ("version", "kind", "id", "ok", "payload", "error", "raw")

    def __init__(self, raw: Mapping[str, Any]) -> None:
        self.raw = dict(raw)
        self.version = raw.get("version")
        self.kind = raw.get("kind", "callback_response")
        self.id = raw.get("id")
        self.ok = bool(raw.get("ok"))
        self.payload = raw.get("payload") if isinstance(raw.get("payload"), str) else ""
        self.error = raw.get("error") if isinstance(raw.get("error"), str) else ""

    def __getitem__(self, key: str) -> Any:
        if key in ("version", "kind", "id", "ok", "payload", "error"):
            return getattr(self, key)
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key: object) -> bool:
        return key in ("version", "kind", "id", "ok", "payload", "error")

    def __repr__(self) -> str:
        return (
            f"CallbackResponse(id={self.id!r}, ok={self.ok!r}, "
            f"payload={self.payload!r}, error={self.error!r})"
        )

    def __await__(self):
        async def ready():
            return self

        return ready().__await__()


def _invoke_handler(handler: Any, *args: Any) -> Any:
    """Invoke a handler with at most the positional arguments it accepts.

    Mirrors the JavaScript SDK's tolerance of shorter handler signatures, so
    Python handlers may declare ``(payload)``, ``(payload, ctx)``, or
    ``(payload, ctx, meta)``.
    """
    call_args = args
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError):
        return handler(*call_args)
    count = 0
    variadic = False
    for parameter in signature.parameters.values():
        if parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
            count += 1
        elif parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            variadic = True
    if not variadic and len(call_args) > count:
        call_args = call_args[:count]
    return handler(*call_args)


def _resolve_result(value: Any) -> Any:
    if inspect.isawaitable(value):
        try:
            return asyncio.run(value)
        except RuntimeError as error:
            if "asyncio.run() cannot be called from a running event loop" not in str(error):
                raise
            import threading

            outcome: dict[str, Any] = {}

            def runner() -> None:
                try:
                    outcome["value"] = asyncio.run(value)
                except BaseException as failure:  # pragma: no cover - worker path
                    outcome["error"] = failure

            thread = threading.Thread(target=runner, daemon=True)
            thread.start()
            thread.join()
            if "error" in outcome:
                raise outcome["error"]
            return outcome.get("value")
    return value


class ExtensionSession:
    """Stateful protocol v3 sidecar session over the HNS1 framed transport."""

    def __init__(
        self,
        extension: Any,
        options: Any = None,
        *,
        input: Any = None,
        output: Any = None,
        callback_timeout_ms: Optional[int] = None,
        max_frame_payload: Optional[int] = None,
        **kwargs: Any,
    ) -> None:
        if isinstance(options, Mapping):
            input = options.get("input", input)
            output = options.get("output", output)
            if callback_timeout_ms is None:
                callback_timeout_ms = options.get("callbackTimeoutMs", options.get("callback_timeout_ms"))
            if max_frame_payload is None:
                max_frame_payload = options.get("maxFramePayload", options.get("max_frame_payload"))
        if callback_timeout_ms is None:
            callback_timeout_ms = kwargs.get("callbackTimeoutMs", 30000)
        if max_frame_payload is None:
            max_frame_payload = kwargs.get("maxFramePayload", MAX_MESSAGE_FRAME_BYTES)
        self.extension = as_extension(extension)
        self.extension.resolve_capabilities()
        if input is None:
            input = getattr(sys.stdin, "buffer", sys.stdin)
        if output is None:
            output = getattr(sys.stdout, "buffer", sys.stdout)
        self.input = input
        self.output = output
        self.callback_timeout_ms = int(callback_timeout_ms)
        self.decoder = FrameDecoder(max_payload=int(max_frame_payload))
        self.next_callback_id = 1
        self.next_notification_id = 1
        self.closed = False
        self.fail_error: Optional[BaseException] = None
        self._deferred: list[Mapping[str, Any]] = []
        self.event_cursor = 0
        self.extension._session = self
        self.context = create_context(self.extension, self)

    # -- low-level stream helpers -----------------------------------------

    def _input_fd(self) -> Optional[int]:
        try:
            fd = self.input.fileno()
        except Exception:
            return None
        if _is_int(fd) and fd >= 0:
            return fd
        return None

    def _wait_readable(self, timeout: Optional[float]) -> bool:
        fd = self._input_fd()
        if fd is None or timeout is None:
            return True
        try:
            ready, _, _ = select.select([fd], [], [], timeout)
        except (OSError, ValueError):
            return True
        return bool(ready)

    def _read_chunk(self, timeout: Optional[float] = None) -> bytes:
        if timeout is not None and not self._wait_readable(timeout):
            raise TimeoutError("extension input timed out")
        reader = getattr(self.input, "read1", None)
        if not callable(reader):
            reader = getattr(self.input, "read", None)
        if not callable(reader):
            reader = getattr(self.input, "recv", None)
        if not callable(reader):
            return b""
        try:
            data = reader(65536)
        except (OSError, ValueError):
            return b""
        if data is None:
            return b""
        if isinstance(data, str):
            return data.encode("utf-8")
        return bytes(data)

    def _next_payload(self, deadline: Optional[float] = None) -> Optional[bytes]:
        while True:
            payload = self.decoder.next()
            if payload is not None:
                return payload
            wait: Optional[float] = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("extension input timed out")
                wait = remaining
            chunk = self._read_chunk(wait)
            if not chunk:
                return None
            self.decoder.push(chunk)

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> "ExtensionSession":
        if self.closed:
            return self
        try:
            while not self.closed:
                payload = self._next_payload()
                if payload is None:
                    self._handle_end()
                    break
                self._handle_payload(payload)
                while self._deferred and not self.closed:
                    message = self._deferred.pop(0)
                    self._handle_request(message)
        except FrameError as error:
            self._fail(error)
        except Exception as error:  # noqa: BLE001 - surface session failure state
            self._fail(error)
        return self

    def stop(self) -> None:
        if self.closed:
            return
        self.closed = True

    def handshake(self) -> bool:
        """Read and answer one v3 hello request; returns ``False`` otherwise."""
        try:
            payload = self._next_payload()
        except Exception:
            return False
        if payload is None:
            return False
        try:
            message = json.loads(payload.decode("utf-8"))
        except Exception:
            return False
        if not isinstance(message, dict):
            return False
        if message.get("operation") != "hello" or message.get("id") != 0:
            return False
        self._handle_hello()
        return True

    def _handle_end(self) -> None:
        if not self.closed:
            self.closed = True

    def _fail(self, error: BaseException) -> None:
        self.fail_error = error
        self.closed = True

    # -- writing -----------------------------------------------------------

    def write_frame(self, frame: bytes) -> bool:
        if self.closed:
            return False
        try:
            self.output.write(frame)
            flush = getattr(self.output, "flush", None)
            if callable(flush):
                flush()
        except Exception:
            return False
        return True

    def write_message(self, message: Any) -> bool:
        if self.closed:
            return False
        try:
            frame = _encode_protocol_message(message)
        except Exception:
            return False
        return self.write_frame(frame)

    def notify(self, topic: str, payload: Any) -> bool:
        if self.closed:
            return False
        if not _is_token(topic, 128):
            return False
        try:
            body = payload if isinstance(payload, str) else _json_compact(payload if payload is not None else {})
        except Exception:
            return False
        if not isinstance(body, str):
            return False
        message = {
            "version": PROTOCOL_V3,
            "kind": "notification",
            "id": self.next_notification_id,
            "topic": topic,
            "payload": body,
        }
        try:
            frame = _encode_protocol_message(message, "extension notification")
        except Exception:
            return False
        self.next_notification_id += 1
        return self.write_frame(frame)

    def stream(self, id: int, seq: int, payload: Any = "", final: bool = False, error: Any = "") -> bool:
        if self.closed:
            return False
        if not _is_int(id) or id <= 0:
            return False
        try:
            if isinstance(payload, str):
                body = payload
            else:
                body = _json_compact(payload if payload is not None else "")
        except Exception:
            return False
        if not isinstance(body, str):
            return False
        message = {
            "version": PROTOCOL_V3,
            "kind": "stream",
            "id": id,
            "seq": seq,
            "payload": body,
            "final": bool(final),
            "error": error if isinstance(error, str) else "",
        }
        try:
            frame = _encode_protocol_message(message, "extension stream")
        except Exception:
            return False
        return self.write_frame(frame)

    def callback(self, capability: str, operation: str, payload: Any = None) -> CallbackResponse:
        if self.closed:
            raise RuntimeError("extension session is closed")
        callback_id = self.next_callback_id
        try:
            if isinstance(payload, str):
                body = payload
            else:
                body = _json_compact(payload if payload is not None else {})
            if not isinstance(body, str):
                raise FrameError("extension callback payload is not serializable", "INVALID")
            message = {
                "version": PROTOCOL_V3,
                "kind": "callback",
                "id": callback_id,
                "capability": capability,
                "operation": operation,
                "payload": body,
            }
            frame = _encode_protocol_message(message, "extension callback")
        except FrameError:
            raise
        except Exception as error:
            raise FrameError("extension callback payload is not serializable", "INVALID") from error
        self.next_callback_id += 1
        if not self.write_frame(frame):
            raise RuntimeError("extension session is closed")
        deadline = time.monotonic() + max(0, self.callback_timeout_ms) / 1000.0
        while True:
            try:
                payload_bytes = self._next_payload(deadline)
            except TimeoutError as error:
                raise TimeoutError(f"extension callback {capability}.{operation} timed out") from error
            if payload_bytes is None:
                self.closed = True
                raise RuntimeError("extension input closed")
            try:
                message = json.loads(payload_bytes.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(message, dict):
                continue
            kind = message.get("kind")
            if kind == "callback_response":
                if message.get("id") != callback_id:
                    continue
                return CallbackResponse(message)
            if kind in ("cancel", "notification", "response", "stream"):
                continue
            if isinstance(message.get("operation"), str):
                request_id = message.get("id")
                if _is_int(request_id) and request_id >= 0:
                    version = message.get("version")
                    request_version = (
                        version
                        if _is_int(version) and version in (1, 2, 3)
                        else 1
                    )
                    self._send_response(
                        request_version, request_id, False, "", "extension busy awaiting callback response"
                    )
                continue

    # -- request handling --------------------------------------------------

    def _handle_payload(self, payload: bytes) -> None:
        try:
            message = json.loads(payload.decode("utf-8"))
        except Exception:
            return
        if not isinstance(message, dict):
            return
        kind = message.get("kind")
        if kind in ("callback_response", "cancel", "notification", "response", "stream"):
            return
        if not isinstance(message.get("operation"), str):
            return
        self._handle_request(message)

    def _handle_hello(self) -> None:
        capabilities = self.extension.resolve_capabilities()
        self.write_message(
            {
                "version": API_VERSION,
                "id": 0,
                "ok": True,
                "payload": _json_compact(capabilities),
                "error": "",
                "protocol": PROTOCOL_V3,
            }
        )

    def _handle_request(self, message: Mapping[str, Any]) -> None:
        raw_version = message.get("version")
        request_version = (
            raw_version if _is_int(raw_version) and raw_version in (1, 2, 3) else 1
        )
        message_id = message.get("id")
        if not _is_int(message_id) or message_id < 0:
            return
        if message.get("operation") == "hello":
            if message_id != 0:
                self._send_response(request_version, message_id, False, "", "invalid extension handshake")
                return
            self._handle_hello()
            return
        try:
            result = self._dispatch(message)
            if (
                isinstance(result, dict)
                and isinstance(result.get("ok"), bool)
                and ("payload" in result or "error" in result)
            ):
                self._send_response(
                    request_version,
                    message_id,
                    result["ok"],
                    self._payload_text(result.get("payload")),
                    "" if result["ok"] else str(result.get("error") or ""),
                )
                return
            self._send_response(request_version, message_id, True, self._payload_text(result), "")
        except Exception as error:  # noqa: BLE001 - convert handler failures to responses
            self._send_response(request_version, message_id, False, "", str(error))

    def _payload_text(self, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value
        return _json_compact(value)

    def _send_response(self, version: int, message_id: int, ok: bool, payload: str, error: str) -> None:
        if ok and len(error) > 0:
            error = ""
        if not ok and len(payload) > 0:
            payload = ""
        message = {
            "version": version,
            "id": message_id,
            "ok": ok,
            "payload": payload,
            "error": error,
            "protocol": version,
        }
        try:
            frame = _encode_protocol_message(message, "extension response")
        except Exception:
            fallback = {
                "version": version,
                "id": message_id,
                "ok": False,
                "payload": "",
                "error": (
                    "extension response exceeds its payload bound"
                    if ok
                    else _bounded_error_message(error or "extension response exceeds its bound")
                ),
                "protocol": version,
            }
            try:
                frame = _encode_protocol_message(fallback, "extension response")
            except Exception:
                return
        self.write_frame(frame)

    def _dispatch_tick_events(self, events: Any) -> None:
        if not isinstance(events, (list, tuple)):
            return
        max_seq: Optional[int] = None
        count = 0
        for event in events:
            if count >= MAX_EVENT_BATCH:
                break
            if not isinstance(event, Mapping):
                continue
            topic = event.get("topic") if isinstance(event.get("topic"), str) else ""
            if not _is_event_topic(topic):
                continue
            seq = event.get("seq")
            if _is_int(seq) and seq >= 0:
                max_seq = seq if max_seq is None else max(max_seq, seq)
            _dispatch_local_event(self.extension, topic, event.get("data"), self.context)
            count += 1
        if max_seq is not None and (not _is_int(self.event_cursor) or max_seq > self.event_cursor):
            self.event_cursor = max_seq

    def _poll_host_events(self) -> None:
        if self.closed:
            return
        try:
            response = self.callback("events", "poll", {"after": self.event_cursor})
        except Exception:
            return
        if not response.ok:
            return
        parsed = _parse_json_or(response.payload, None)
        if not isinstance(parsed, dict):
            return
        cursor = parsed.get("cursor")
        if (_is_int(cursor) and cursor >= 0) or isinstance(cursor, str):
            self.event_cursor = cursor
        raw_events = parsed.get("events")
        if isinstance(raw_events, list):
            max_seq: Optional[int] = None
            count = 0
            for event in raw_events:
                if count >= MAX_EVENT_BATCH:
                    break
                if not isinstance(event, Mapping):
                    continue
                topic = event.get("topic") if isinstance(event.get("topic"), str) else ""
                if not _is_event_topic(topic):
                    continue
                seq = event.get("seq")
                if _is_int(seq) and seq >= 0:
                    max_seq = seq if max_seq is None else max(max_seq, seq)
                _dispatch_local_event(self.extension, topic, event.get("data"), self.context)
                count += 1
            if not ((_is_int(cursor) and cursor >= 0) or isinstance(cursor, str)) and max_seq is not None:
                self.event_cursor = max_seq

    def _dispatch(self, message: Mapping[str, Any]) -> Any:
        capability = message.get("capability") if isinstance(message.get("capability"), str) else ""
        operation = message.get("operation") if isinstance(message.get("operation"), str) else ""
        payload_text = message.get("payload") if isinstance(message.get("payload"), str) else ""
        if _utf8_len(payload_text) > MAX_MESSAGE_BYTES:
            return {"ok": False, "payload": "", "error": "extension request payload exceeds its bound"}

        _flush_host_registrations(self.extension, self)
        _flush_pending_namespaces(self.extension, self)

        custom = self.extension.custom_handlers.get(f"{capability}/{operation}")
        if custom is not None:
            parsed = _parse_json_or(payload_text, payload_text)
            result = _resolve_result(_invoke_handler(custom, parsed, self.context, message))
            return "" if result is None else result

        if capability == "tools":
            if operation == "list":
                descriptors = []
                for tool in self.extension.tools.values():
                    descriptors.append(
                        {
                            "name": tool["name"],
                            "description": tool["description"] if isinstance(tool.get("description"), str) else "",
                            "parameters": (
                                tool["parameters"]
                                if tool.get("parameters") is not None
                                else _default_tool_parameters()
                            ),
                        }
                    )
                return descriptors
            if operation == "call":
                root = _parse_json_or(payload_text, None)
                if not isinstance(root, dict):
                    return {"ok": False, "payload": "", "error": "invalid tools/call payload"}
                name = root.get("name")
                if not _is_token(name):
                    return {"ok": False, "payload": "", "error": "unknown tool"}
                tool = self.extension.tools.get(name)
                if tool is None:
                    return {"ok": False, "payload": "", "error": "unknown tool"}
                handler = _first_not_none(tool, "execute", "handler", "run", "call")
                if not callable(handler):
                    return {"ok": False, "payload": "", "error": "tool is not executable"}
                arguments = root.get("arguments")
                args = arguments if isinstance(arguments, dict) else {}
                meta = {"name": name, "requestId": message.get("id")}
                try:
                    result = _resolve_result(_invoke_handler(handler, args, self.context, meta))
                except Exception as error:  # noqa: BLE001 - tool failures become results
                    result = {
                        "content": [{"type": "text", "text": str(error)}],
                        "isError": True,
                    }
                return _normalize_tool_result(result)
            return {"ok": False, "payload": "", "error": "unsupported tools operation"}

        if capability == "commands":
            if operation == "list":
                commands = []
                for command in self.extension.commands.values():
                    completions = command.get("completions")
                    commands.append(
                        {
                            "name": command["name"],
                            "description": command["description"] if isinstance(command.get("description"), str) else "",
                            "argument_hint": (
                                command["argument_hint"] if isinstance(command.get("argument_hint"), str) else ""
                            ),
                            "completions": [str(item) for item in completions] if isinstance(completions, list) else [],
                        }
                    )
                return commands
            if operation == "call":
                root = _parse_json_or(payload_text, None)
                if not isinstance(root, dict):
                    return {"ok": False, "payload": "", "error": "invalid commands/call payload"}
                name = root.get("name")
                if not _is_token(name):
                    return {"ok": False, "payload": "", "error": "unknown command"}
                command = self.extension.commands.get(name)
                if command is None:
                    return {"ok": False, "payload": "", "error": "unknown command"}
                if callable(command):
                    handler = command
                else:
                    handler = _first_not_none(command, "handler", "execute", "run")
                if not callable(handler):
                    return {"ok": False, "payload": "", "error": "command is not executable"}
                raw_arguments = root.get("arguments")
                arguments = raw_arguments if isinstance(raw_arguments, str) else _string_or_empty(raw_arguments)
                meta = {"name": name, "requestId": message.get("id")}
                result = _resolve_result(_invoke_handler(handler, arguments, self.context, meta))
                return _normalize_command_result(result)
            return {"ok": False, "payload": "", "error": "unsupported commands operation"}

        if capability == "hooks":
            key = normalize_event_name(operation)
            handlers = self.extension.hooks.get(key)
            if handlers is None:
                handlers = self.extension.hooks.get(operation, [])
            if not handlers:
                return {"action": "allow"}
            parsed = _parse_json_or(payload_text, payload_text)
            decision: Any = {"action": "allow"}
            for handler in handlers:
                result = _resolve_result(_invoke_handler(handler, parsed, self.context, {"operation": operation}))
                if isinstance(result, dict):
                    action = result.get("action")
                    if isinstance(action, str) and action != "allow":
                        return result
                    if isinstance(action, str):
                        decision = result
                        continue
                    if len(result.keys()) > 0:
                        decision = result
            return decision

        if capability == "providers":
            if operation == "models":
                providers = {}
                for provider_id, definition in self.extension.providers.items():
                    entry = {}
                    for key_name in ("baseUrl", "api"):
                        if key_name in definition and definition[key_name] is not None:
                            entry[key_name] = definition[key_name]
                    if "models" in definition and definition["models"] is not None:
                        entry["models"] = strip_functions(definition["models"])
                    providers[provider_id] = entry
                return {"providers": providers}
            return {"ok": False, "payload": "", "error": "unsupported providers operation"}

        if capability == "mcp":
            if operation == "servers":
                return [strip_functions(server) for server in self.extension.mcp_servers]
            return {"ok": False, "payload": "", "error": "unsupported mcp operation"}

        if capability == "ui":
            if operation == "transform":
                raw_payload = _parse_json_or(payload_text, None)
                if not isinstance(raw_payload, dict):
                    return {"ok": False, "payload": "", "error": "invalid ui/transform payload"}
                payload = raw_payload
                target = (
                    payload.get("target")
                    if isinstance(payload.get("target"), str) and payload.get("target")
                    else "markdown"
                )
                if target != "markdown":
                    return {"ok": False, "payload": "", "error": f"unsupported ui transform target: {target}"}
                name = (
                    payload.get("name")
                    if isinstance(payload.get("name"), str) and payload.get("name")
                    else "markdown"
                )
                entry = self.extension.markdown_transformers.get(name)
                if entry is None:
                    return {"ok": False, "payload": "", "error": f"unknown markdown transformer: {name}"}
                transformer = entry.get("transformer")
                if isinstance(transformer, Mapping):
                    transformer = _first_not_none(transformer, "transform", "render", "handler", "execute")
                if not callable(transformer):
                    return {"ok": False, "payload": "", "error": f"markdown transformer {name} is not executable"}
                raw_text = payload.get("text")
                input_text = raw_text if isinstance(raw_text, str) else ("" if raw_text is None else _js_str(raw_text))
                try:
                    transformed = _resolve_result(_invoke_handler(transformer, input_text, self.context, payload))
                except Exception as error:
                    return {"ok": False, "payload": "", "error": _error_message(error)}
                if not isinstance(transformed, str):
                    return {
                        "ok": False,
                        "payload": "",
                        "error": f"markdown transformer {name} must return a string",
                    }
                return {"text": _bound_utf8(transformed, MAX_MARKDOWN_OUTPUT_BYTES)}
            if operation == "render":
                raw_payload = _parse_json_or(payload_text, {})
                payload = raw_payload if isinstance(raw_payload, dict) else {}
                payload_kind = (
                    payload.get("kind") if isinstance(payload.get("kind"), str) and payload.get("kind") else None
                )
                kind = payload_kind if payload_kind in UI_DOCUMENT_KINDS else (
                    "component" if payload.get("target") == "component" else "notification"
                )
                prefetch_request = payload_kind == "renderer"
                renderer = None
                document = None
                if prefetch_request:
                    choice = _select_prefetch_renderer(self.extension, payload)
                    if choice is not None and "static_document" in choice:
                        document = _renderer_prefetch_document(
                            choice["renderer"], self.extension, choice["static_document"]
                        )
                    elif choice is not None and "markdown_name" in choice:
                        document = _markdown_prefetch_document(choice["markdown_name"], self.extension)
                    elif choice is not None and "renderer" in choice:
                        renderer = choice["renderer"]
                else:
                    best_score = 0
                    for candidate in self.extension.renderers:
                        score = _renderer_match_score(candidate, payload)
                        if score > best_score:
                            renderer = candidate
                            best_score = score
                if renderer is not None and document is None:
                    handler = _first_not_none(renderer, "render", "handler", "execute")
                    if callable(handler):
                        document = _resolve_result(_invoke_handler(handler, payload, self.context, {"kind": kind}))
                    elif "document" in renderer:
                        document = _clone_json(renderer["document"])
                    elif "doc" in renderer:
                        document = _clone_json(renderer["doc"])
                return _ensure_ui_document(document, kind, payload, self.extension)
            return {"ok": False, "payload": "", "error": "unsupported ui operation"}

        if capability == "runtime":
            if operation == "tick":
                raw_payload = _parse_json_or(payload_text, {})
                payload = raw_payload if isinstance(raw_payload, dict) else {}
                self._dispatch_tick_events(payload.get("events"))
                if self.extension.event_handlers or "events" in self.extension.capabilities:
                    self._poll_host_events()
                last = None
                for handler in self.extension.tick_handlers:
                    last = _resolve_result(_invoke_handler(handler, payload, self.context, {"requestId": message.get("id")}))
                return {"ok": True} if last is None else last
            return {"ok": False, "payload": "", "error": "unsupported runtime operation"}

        if not capability:
            return {"ok": False, "payload": "", "error": "unsupported capability"}
        return {"ok": False, "payload": "", "error": "unsupported capability"}


# ---------------------------------------------------------------------------
# Convenience entry points and aliases


def as_extension(api: Any) -> ExtensionState:
    if getattr(api, "__harness_extension__", False) is True:
        return api
    return define_extension(api if api is not None else {})


asExtension = as_extension


def create_extension_server(api: Any, options: Any = None, **kwargs: Any) -> ExtensionSession:
    extension = as_extension(api)
    return ExtensionSession(extension, options, **kwargs).start()


createExtensionServer = create_extension_server


def serve(api: Any, options: Any = None, **kwargs: Any) -> ExtensionSession:
    return create_extension_server(api, options, **kwargs)


def serve_extension(api: Any, options: Any = None, **kwargs: Any) -> ExtensionSession:
    return create_extension_server(api, options, **kwargs)


serveExtension = serve_extension
encodeFrame = encode_frame
decodeFrame = decode_frame
normalizeEventName = normalize_event_name
