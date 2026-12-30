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
import re
import select
import subprocess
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
    "define_tool",
    "defineTool",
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
MAX_ACTION_WAIT_MS = 30000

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
    "session.message",
    "session.setName",
    "session.setModel",
    "session.setThinking",
    "session.shutdown",
    "session.waitForIdle",
    "session.getContextUsage",
    "session.getSystemPrompt",
    "session.getSystemPromptOptions",
    "session.getMcpServers",
    "session.getCommands",
    "session.getSettings",
    "model.set",
    "thinking.set",
    "tools.setActive",
    "tools.execute",
    "tools.getActive",
    "tools.getAll",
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
TOOL_ANNOTATION_KEYS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
UI_DOCUMENT_KINDS = (
    "dialog", "picker", "notification", "widget", "component", "overlay",
    "header", "footer", "editor", "renderer",
)
_RESPONSE_HANDLED = object()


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


def _clone_json_safe(value: Any) -> Any:
    try:
        return _clone_json(value)
    except Exception:
        return None


def _normalize_tool_annotations(source: Any) -> Optional[dict]:
    if not isinstance(source, Mapping):
        return None
    normalized: dict[str, bool] = {}
    for key in TOOL_ANNOTATION_KEYS:
        if isinstance(source.get(key), bool):
            normalized[key] = source[key]
    return normalized if normalized else None


def _normalize_tool_namespace(source: Any) -> Any:
    if isinstance(source, str) and len(source) > 0:
        return source
    if not isinstance(source, Mapping):
        return None
    normalized: dict[str, Any] = {}
    if isinstance(source.get("name"), str) and len(source["name"]) > 0:
        normalized["name"] = source["name"]
    if isinstance(source.get("aliases"), (list, tuple)):
        normalized["aliases"] = [item for item in source["aliases"] if isinstance(item, str)]
    if isinstance(source.get("description"), str):
        normalized["description"] = source["description"]
    if isinstance(source.get("instructions"), str):
        normalized["instructions"] = source["instructions"]
    return normalized if normalized else None


def _tool_metadata_payload(source: Mapping[str, Any]) -> dict:
    payload: dict[str, Any] = {}
    if isinstance(source.get("idempotent"), bool):
        payload["idempotent"] = source["idempotent"]
    annotations = _normalize_tool_annotations(source.get("annotations"))
    if annotations is not None:
        payload["annotations"] = annotations
    namespace = _normalize_tool_namespace(source.get("namespace"))
    if namespace is not None:
        payload["namespace"] = namespace
    if isinstance(source.get("label"), str):
        payload["label"] = source["label"]
    prompt_snippet = _first_not_none(source, "promptSnippet", "prompt_snippet")
    if isinstance(prompt_snippet, str):
        payload["promptSnippet"] = prompt_snippet
    prompt_guidelines = _first_not_none(source, "promptGuidelines", "prompt_guidelines")
    if isinstance(prompt_guidelines, (list, tuple)):
        payload["promptGuidelines"] = [item for item in prompt_guidelines if isinstance(item, str)]
    if isinstance(source.get("exposure"), str) and len(source["exposure"]) > 0:
        payload["exposure"] = source["exposure"]
    output_schema = _first_not_none(source, "outputSchema", "output_schema")
    if isinstance(output_schema, Mapping):
        cloned = _clone_json_safe(output_schema)
        payload["outputSchema"] = cloned if isinstance(cloned, dict) else dict(output_schema)
    execution_mode = _first_not_none(source, "executionMode", "execution_mode")
    if isinstance(execution_mode, str) and len(execution_mode) > 0:
        payload["executionMode"] = execution_mode
    default_active = _first_not_none(source, "defaultActive", "default_active")
    if isinstance(default_active, bool):
        payload["defaultActive"] = default_active
    reaches = _first_not_none(source, "reachesTools", "reaches_tools")
    if reaches == "all":
        payload["reachesTools"] = "all"
    elif isinstance(reaches, (list, tuple)):
        payload["reachesTools"] = [item for item in reaches if isinstance(item, str)]
    constrained = _first_not_none(source, "constrainedSampling", "constrained_sampling")
    if isinstance(constrained, Mapping):
        cloned = _clone_json_safe(constrained)
        payload["constrainedSampling"] = cloned if isinstance(cloned, dict) else dict(constrained)
    return payload


def _registry_tool_payload(source: Mapping[str, Any]) -> dict:
    parameters = _first_not_none(source, "parameters", "inputSchema", "schema")
    payload: dict[str, Any] = {
        "description": source["description"] if isinstance(source.get("description"), str) else "",
        "parameters": dict(parameters) if isinstance(parameters, Mapping) else _default_tool_parameters(),
    }
    payload.update(_tool_metadata_payload(source))
    return payload


def _tool_descriptor_payload(tool: Mapping[str, Any]) -> dict:
    parameters = tool.get("parameters")
    payload: dict[str, Any] = {
        "name": tool["name"],
        "description": tool["description"] if isinstance(tool.get("description"), str) else "",
        "parameters": parameters if parameters is not None else _default_tool_parameters(),
    }
    payload.update(_tool_metadata_payload(tool))
    return payload


def _normalize_tool_definition(name_or_definition: Any, maybe_execute: Any = None) -> dict:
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
    return definition


def define_tool(name_or_definition: Any, maybe_execute: Any = None) -> dict:
    return _normalize_tool_definition(name_or_definition, maybe_execute)


defineTool = define_tool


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


def _normalize_tool_content_blocks(content: Any) -> Optional[list]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if len(content) > 0 else []
    if not isinstance(content, (list, tuple)):
        return None
    blocks = []
    for item in content:
        if isinstance(item, str):
            blocks.append({"type": "text", "text": item})
        elif isinstance(item, Mapping):
            blocks.append(dict(item))
    return blocks


def _normalize_tool_result(result: Any, allow_host_meta: bool = False) -> dict:
    if result is None:
        return {"content": [], "isError": False}
    if isinstance(result, str):
        return {
            "content": [{"type": "text", "text": result}] if len(result) > 0 else [],
            "isError": False,
        }
    if not isinstance(result, Mapping):
        return {"content": [{"type": "text", "text": _js_str(result)}], "isError": False}
    source = result
    blocks = None
    if "content" in source:
        blocks = _normalize_tool_content_blocks(source.get("content"))
    if blocks is None and isinstance(source.get("text"), str):
        blocks = _normalize_tool_content_blocks(source["text"])
    structured_fallback = None
    if blocks is None:
        structured_fallback = dict(source)
        try:
            text = _json_compact(source)
        except Exception:
            text = _js_str(source)
        blocks = [{"type": "text", "text": text}]
    envelope: dict[str, Any] = {"content": blocks, "isError": bool(source.get("isError"))}
    if "structuredContent" in source:
        envelope["structuredContent"] = source["structuredContent"]
    elif structured_fallback is not None:
        envelope["structuredContent"] = structured_fallback
    if "details" in source:
        envelope["details"] = source["details"]
    if "usage" in source:
        envelope["usage"] = source["usage"]
    if isinstance(source.get("terminate"), bool):
        envelope["terminate"] = source["terminate"]
    if allow_host_meta and "nestedCalls" in source:
        envelope["nestedCalls"] = source["nestedCalls"]
    return envelope


def _find_extension_tool(extension: "ExtensionState", name: Any) -> Optional[dict]:
    if not isinstance(name, str) or len(name) == 0:
        return None
    exact = extension.tools.get(name)
    if exact is not None:
        return exact
    for tool in extension.tools.values():
        if tool.get("name") == name:
            return tool
    for tool in extension.tools.values():
        tool_name = tool.get("name")
        if isinstance(tool_name, str) and (name.endswith(f"__{tool_name}") or name.endswith(f".{tool_name}")):
            return tool
    return None


def _find_extension_command(extension: "ExtensionState", name: Any) -> Optional[dict]:
    if not isinstance(name, str) or len(name) == 0:
        return None
    direct = extension.commands.get(name)
    if direct is not None:
        return direct
    for command in extension.command_list:
        if command.get("name") == name:
            return command
    match = re.match(r"^(.*?)(?:[:#~](\d+))$", name)
    if match:
        base = match.group(1)
        index = int(match.group(2))
        matches = [command for command in extension.command_list if command.get("name") == base]
        if matches:
            return matches[max(0, min(index - 1, len(matches) - 1))]
    return None


def _command_descriptor_payload(command: Mapping[str, Any]) -> dict:
    completions = command.get("completions")
    return {
        "name": command.get("name"),
        "description": command["description"] if isinstance(command.get("description"), str) else "",
        "argument_hint": command["argument_hint"] if isinstance(command.get("argument_hint"), str) else "",
        "completions": [str(item) for item in completions] if isinstance(completions, list) else [],
    }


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
# Shared helpers for the extension surface


def _required_positional_count(handler: Any) -> int:
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError):
        return 0
    count = 0
    for parameter in signature.parameters.values():
        if parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
            if parameter.default is inspect.Parameter.empty:
                count += 1
    return count


class _AbortSignal:
    def __init__(self) -> None:
        self.aborted = False
        self.reason: Any = None
        self.onabort: Any = None
        self._listeners: list = []

    def add_listener(self, listener: Any) -> None:
        if callable(listener) and listener not in self._listeners:
            self._listeners.append(listener)

    addListener = add_listener

    def add_event_listener(self, event_type: str, listener: Any) -> None:
        if event_type == "abort":
            self.add_listener(listener)

    addEventListener = add_event_listener

    def remove_listener(self, listener: Any) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    removeListener = remove_listener

    def remove_event_listener(self, event_type: str, listener: Any) -> None:
        if event_type == "abort":
            self.remove_listener(listener)

    removeEventListener = remove_event_listener

    def throw_if_aborted(self) -> None:
        if self.aborted:
            error = RuntimeError("The operation was aborted")
            error.name = "AbortError"
            raise error

    throwIfAborted = throw_if_aborted

    def dispatch_event(self, event: Any) -> bool:
        if not isinstance(event, Mapping) or event.get("type") != "abort":
            return True
        for listener in list(self._listeners):
            try:
                if callable(listener):
                    listener(event)
                elif callable(getattr(listener, "handleEvent", None)):
                    listener.handleEvent(event)
            except Exception:
                pass
        return True

    dispatchEvent = dispatch_event

    def abort(self, reason: Any = None) -> None:
        if self.aborted:
            return
        self.aborted = True
        self.reason = reason
        event = {"type": "abort", "target": self, "currentTarget": self}
        if callable(self.onabort):
            try:
                self.onabort(event)
            except Exception:
                pass
        self.dispatch_event(event)


def _create_abort_signal() -> _AbortSignal:
    return _AbortSignal()


def _abort_context_signal(context: Any, reason: Any) -> None:
    signal = getattr(context, "_abort_signal", None)
    if signal is not None and callable(getattr(signal, "abort", None)):
        try:
            signal.abort(reason)
        except Exception:
            pass


_ANSI_RESET = "\x1b[0m"
_ANSI_FG_NAMES = {
    "black": 30, "red": 31, "green": 32, "yellow": 33, "blue": 34, "magenta": 35,
    "cyan": 36, "white": 37, "gray": 90, "grey": 90, "brightblack": 90,
    "brightred": 91, "brightgreen": 92, "brightyellow": 93, "brightblue": 94,
    "brightmagenta": 95, "brightcyan": 96, "brightwhite": 97,
}
_ANSI_BG_NAMES = {
    "black": 40, "red": 41, "green": 42, "yellow": 43, "blue": 44, "magenta": 45,
    "cyan": 46, "white": 47, "gray": 100, "grey": 100, "brightblack": 100,
    "brightred": 101, "brightgreen": 102, "brightyellow": 103, "brightblue": 104,
    "brightmagenta": 105, "brightcyan": 106, "brightwhite": 107,
}


def _ansi_color_code(color: Any, colors: Mapping[str, Any], background: bool) -> str:
    value = colors.get(color, color) if isinstance(colors, Mapping) else color
    if callable(value):
        try:
            value = value()
        except Exception:
            value = None
    prefix = "48" if background else "38"
    fallback = "\x1b[49m" if background else "\x1b[39m"
    if isinstance(value, str):
        trimmed = value.strip()
        if trimmed.startswith("\x1b["):
            return trimmed
        match = re.match(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$", trimmed)
        if match:
            raw = match.group(1)
            if len(raw) == 3:
                raw = "".join(ch + ch for ch in raw)
            r = int(raw[0:2], 16)
            g = int(raw[2:4], 16)
            b = int(raw[4:6], 16)
            return f"\x1b[{prefix};2;{r};{g};{b}m"
        match = re.match(r"^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", trimmed, re.I)
        if match:
            r = max(0, min(255, int(match.group(1))))
            g = max(0, min(255, int(match.group(2))))
            b = max(0, min(255, int(match.group(3))))
            return f"\x1b[{prefix};2;{r};{g};{b}m"
        lower = trimmed.lower()
        names = _ANSI_BG_NAMES if background else _ANSI_FG_NAMES
        if lower in names:
            return f"\x1b[{names[lower]}m"
        if trimmed.isdigit():
            return f"\x1b[{prefix};5;{int(trimmed)}m"
        return fallback
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        number = int(value)
        if number > 255:
            r = (number >> 16) & 255
            g = (number >> 8) & 255
            b = number & 255
            return f"\x1b[{prefix};2;{r};{g};{b}m"
        return f"\x1b[{prefix};5;{number}m"
    return fallback


class _ThemeObject:
    def __init__(self, raw: Any = None) -> None:
        source = raw if isinstance(raw, Mapping) else {}
        colors = source.get("colors")
        self.colors = dict(colors) if isinstance(colors, Mapping) else {}
        self.name = source["name"] if isinstance(source.get("name"), str) else ""
        self.appearance = "light" if source.get("appearance") == "light" else "dark"
        self.reset = _ANSI_RESET

    def _wrap(self, open_code: str, close_code: str, text: Any = None) -> str:
        if text is None:
            return open_code
        return f"{open_code}{_js_str(text)}{close_code}"

    def fg(self, color: Any, text: Any = None) -> str:
        return self._wrap(_ansi_color_code(color, self.colors, False), _ANSI_RESET, text)

    def bg(self, color: Any, text: Any = None) -> str:
        return self._wrap(_ansi_color_code(color, self.colors, True), _ANSI_RESET, text)

    def bold(self, text: Any = None) -> str:
        return self._wrap("\x1b[1m", "\x1b[22m", text)

    def dim(self, text: Any = None) -> str:
        return self._wrap("\x1b[2m", "\x1b[22m", text)

    def italic(self, text: Any = None) -> str:
        return self._wrap("\x1b[3m", "\x1b[23m", text)

    def underline(self, text: Any = None) -> str:
        return self._wrap("\x1b[4m", "\x1b[24m", text)

    def strikethrough(self, text: Any = None) -> str:
        return self._wrap("\x1b[9m", "\x1b[29m", text)

    def reverse(self, text: Any = None) -> str:
        return self._wrap("\x1b[7m", "\x1b[27m", text)

    def style(self, styles: Any, text: Any = None) -> str:
        style_codes = {
            "bold": ("1", "22"), "dim": ("2", "22"), "italic": ("3", "23"),
            "underline": ("4", "24"), "blink": ("5", "25"), "reverse": ("7", "27"),
            "inverse": ("7", "27"), "hidden": ("8", "28"), "strikethrough": ("9", "29"),
        }
        if isinstance(styles, (list, tuple)):
            tokens = list(styles)
        elif isinstance(styles, str):
            tokens = [token for token in re.split(r"[\s,]+", styles) if token]
        elif isinstance(styles, Mapping):
            tokens = [key for key, enabled in styles.items() if enabled]
        else:
            tokens = []
        opens: list[str] = []
        closes: list[str] = []
        for token in tokens:
            if not isinstance(token, str) or len(token) == 0:
                continue
            lower = token.lower()
            if lower.startswith("fg:"):
                opens.append(_ansi_color_code(token[3:], self.colors, False))
                closes.append("\x1b[39m")
            elif lower.startswith("bg:"):
                opens.append(_ansi_color_code(token[3:], self.colors, True))
                closes.append("\x1b[49m")
            elif lower in style_codes:
                opens.append(f"\x1b[{style_codes[lower][0]}m")
                closes.append(f"\x1b[{style_codes[lower][1]}m")
        close_text = "".join(reversed(closes)) or _ANSI_RESET
        return self._wrap("".join(opens), close_text, text)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __await__(self):
        async def ready():
            return self

        return ready().__await__()


def _create_theme_object(raw: Any) -> _ThemeObject:
    return _ThemeObject(raw)


def _interpolate_secret_env(text: str) -> str:
    def replace_braced(match: re.Match) -> str:
        return os.environ.get(match.group(1), "")

    def replace_plain(match: re.Match) -> str:
        return os.environ.get(match.group(1), "")

    value = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", replace_braced, text)
    return re.sub(r"\$([A-Za-z_][A-Za-z0-9_]*)", replace_plain, value)


def _run_secret_command(command: str, timeout_ms: int = 10000) -> str:
    completed = subprocess.run(
        ["/bin/sh", "-c", command],
        capture_output=True,
        text=True,
        timeout=max(1, timeout_ms) / 1000.0,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError("secret command failed")
    lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    if len(lines) != 1 or len(lines[0]) == 0 or len(lines[0]) > 4096:
        raise RuntimeError("secret command must print one non-empty line")
    return lines[0]


def _resolve_secret_value(value: Any, context: Any, provider: Any) -> str:
    resolved = value
    if callable(resolved):
        resolved = _resolve_result(_invoke_handler(resolved, context, provider))
    if resolved is None:
        return ""
    if not isinstance(resolved, str):
        return _js_str(resolved)
    if resolved.startswith("!"):
        return _run_secret_command(resolved[1:])
    if "${" in resolved or re.search(r"\$[A-Za-z_]", resolved):
        return _interpolate_secret_env(resolved)
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", resolved) and resolved in os.environ:
        return os.environ[resolved]
    return resolved


def _provider_id_from_payload(root: Any) -> str:
    if not isinstance(root, Mapping):
        return ""
    for key in ("provider", "id", "name"):
        value = root.get(key)
        if isinstance(value, str) and len(value) > 0:
            return value
    provider = root.get("provider")
    if isinstance(provider, Mapping) and isinstance(provider.get("id"), str):
        return provider["id"]
    return ""


def _resolve_provider_auth(extension: "ExtensionState", provider_id: str, context: Any) -> Optional[dict]:
    definition = extension.providers.get(provider_id)
    if definition is None:
        return None
    source = definition if isinstance(definition, Mapping) else {}
    api_key_raw = _first_not_none(source, "apiKey", "api_key")
    api_key = _resolve_secret_value(api_key_raw, context, definition) if api_key_raw is not None else ""
    raw_headers = source.get("headers")
    headers: dict[str, str] = {}
    resolved_headers = raw_headers
    if callable(raw_headers):
        resolved_headers = _resolve_result(_invoke_handler(raw_headers, context, definition))
    if isinstance(resolved_headers, Mapping):
        for key, value in resolved_headers.items():
            headers[str(key)] = _resolve_secret_value(value, context, definition)
    auth_header_raw = _first_not_none(source, "authHeader", "auth_header")
    auth_header_enabled = auth_header_raw is True or (
        isinstance(auth_header_raw, str) and len(auth_header_raw) > 0 and auth_header_raw != "false"
    )
    if auth_header_enabled and len(api_key) > 0:
        lower_keys = [key.lower() for key in headers]
        if "authorization" not in lower_keys:
            lower = auth_header_raw.lower() if isinstance(auth_header_raw, str) else ""
            if lower and lower not in ("true", "bearer", "authorization"):
                headers[auth_header_raw] = api_key
            else:
                headers["Authorization"] = f"Bearer {api_key}"
    return {
        "provider": provider_id,
        "baseUrl": source["baseUrl"] if isinstance(source.get("baseUrl"), str) else "",
        "api": source["api"] if isinstance(source.get("api"), str) else "",
        "apiKey": api_key,
        "headers": headers,
        "authHeader": auth_header_enabled,
        "configured": len(api_key) > 0 or len(headers) > 0,
    }


def _build_providers_document(extension: "ExtensionState", context: Any) -> dict:
    providers: dict[str, dict] = {}
    top_models: list[dict] = []
    virtual_by_provider: dict[str, list] = {}
    for model in extension.virtual_models.values():
        provider = model.get("provider") if isinstance(model, Mapping) else None
        if not isinstance(provider, str):
            continue
        virtual_by_provider.setdefault(provider, []).append(model)
    for provider_id, definition in extension.providers.items():
        source = definition if isinstance(definition, Mapping) else {}
        raw_models = source.get("models")
        models = list(raw_models) if isinstance(raw_models, (list, tuple)) else []
        refresh = _first_not_none(source, "refreshModels", "refresh_models")
        if callable(refresh):
            try:
                refreshed = _resolve_result(_invoke_handler(
                    refresh,
                    {
                        "provider": provider_id,
                        "baseUrl": source.get("baseUrl"),
                        "api": source.get("api"),
                        "models": strip_functions(models),
                    },
                    context,
                ))
                if isinstance(refreshed, (list, tuple)):
                    models = list(refreshed)
                elif isinstance(refreshed, Mapping) and isinstance(refreshed.get("models"), (list, tuple)):
                    models = list(refreshed["models"])
            except Exception:
                pass
        merged: list[dict] = []
        seen: set[str] = set()
        for model in [*models, *virtual_by_provider.get(provider_id, [])]:
            if not isinstance(model, Mapping):
                continue
            model_id = model.get("id")
            key = model_id if isinstance(model_id, str) else _json_compact(strip_functions(dict(model)))
            if key in seen:
                continue
            seen.add(key)
            merged.append(strip_functions(dict(model)))
        entry: dict[str, Any] = {}
        if "baseUrl" in source:
            entry["baseUrl"] = source["baseUrl"]
        if "api" in source:
            entry["api"] = source["api"]
        entry["models"] = merged
        providers[provider_id] = entry
    for provider_id, models in virtual_by_provider.items():
        if provider_id in extension.providers:
            continue
        for model in models:
            top_models.append(strip_functions(dict(model)))
    document: dict[str, Any] = {"providers": providers}
    if top_models:
        document["models"] = top_models
    return document


def _run_provider_login(extension: "ExtensionState", context: Any, payload: Any) -> dict:
    root = payload if isinstance(payload, Mapping) else {}
    provider_id = _provider_id_from_payload(root)
    definition = extension.providers.get(provider_id)
    if definition is None:
        raise RuntimeError(f"unknown provider: {provider_id}")
    source = definition if isinstance(definition, Mapping) else {}
    oauth = source.get("oauth")
    handler = None
    if isinstance(oauth, Mapping) and callable(oauth.get("login")):
        handler = oauth["login"]
    elif callable(oauth):
        handler = oauth
    elif callable(source.get("login")):
        handler = source["login"]
    if not callable(handler):
        raise RuntimeError(f"provider {provider_id} does not support login")
    receiver = oauth if isinstance(oauth, Mapping) and oauth.get("login") is handler else definition
    required = _required_positional_count(handler)
    if required == 0:
        result = _resolve_result(handler())
    elif required == 1:
        result = _resolve_result(_invoke_handler(handler, context))
    else:
        result = _resolve_result(_invoke_handler(handler, root, context, {"provider": provider_id}))
    if result is None:
        return {"status": "ok", "provider": provider_id}
    if isinstance(result, str):
        return {"status": "ok", "provider": provider_id, "value": result}
    if isinstance(result, Mapping):
        output = {"provider": provider_id, **dict(result)}
        output.pop("ok", None)
        return output
    return {"status": "ok", "provider": provider_id, "value": result}


def _collect_stream_items(result: Any) -> list:
    if hasattr(result, "__aiter__"):
        async def collect() -> list:
            items = []
            async for item in result:
                items.append(item)
            return items
        return _resolve_result(collect())
    if hasattr(result, "__iter__"):
        return list(result)
    return [result]


def _stream_provider_response(session: "ExtensionSession", message: Mapping[str, Any], extension: "ExtensionState", payload: Any, context: Any) -> Any:
    root = payload if isinstance(payload, Mapping) else {}
    provider_id = _provider_id_from_payload(root)
    definition = extension.providers.get(provider_id)
    if definition is None:
        raise RuntimeError(f"unknown provider: {provider_id}")
    source = definition if isinstance(definition, Mapping) else {}
    handler = _first_not_none(source, "streamSimple", "stream_simple", "stream", "complete")
    if not callable(handler):
        raise RuntimeError(f"provider {provider_id} does not implement streamSimple")
    model_value = root.get("model") if root.get("model") is not None else root.get("modelId", "")
    if isinstance(model_value, Mapping):
        model = strip_functions(dict(model_value))
    else:
        model = {"id": _js_str(model_value), "name": _js_str(model_value), "provider": provider_id}
    request_context = root.get("context")
    if request_context is None:
        request_context = root.get("request")
    if request_context is None:
        request_context = {
            "messages": root.get("messages") if isinstance(root.get("messages"), (list, tuple)) else [],
            "system": root.get("system"),
            "tools": root.get("tools"),
        }
    options = root.get("options") if root.get("options") is not None else root
    result = _resolve_result(_invoke_handler(handler, model, request_context, options, context))
    if result is None:
        return ""
    if isinstance(result, (str, bytes, Mapping)):
        return result.decode("utf-8", "replace") if isinstance(result, bytes) else result
    is_iterable = hasattr(result, "__iter__") or hasattr(result, "__aiter__")
    if not is_iterable:
        return result
    items = _collect_stream_items(result)
    message_id = message.get("id")
    if not _is_int(message_id) or message_id <= 0:
        return ""
    seq = 0
    pending: Optional[str] = None
    for item in items:
        text = item if isinstance(item, str) else f"{_json_compact(item)}\n"
        if pending is not None:
            if not session.stream(message_id, seq, pending, False):
                return _RESPONSE_HANDLED
            seq += 1
            if seq >= MAX_STREAM_CHUNKS - 1:
                break
        pending = text
    session.stream(message_id, seq, "" if pending is None else pending, True)
    return _RESPONSE_HANDLED


def _dialog_options_payload(options: Any) -> dict:
    opts = options if isinstance(options, Mapping) else {}
    payload: dict[str, Any] = {}
    timeout = _first_not_none(opts, "timeout_ms", "timeout")
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and math.isfinite(timeout) and timeout >= 0:
        payload["timeout_ms"] = int(math.floor(timeout))
    blocked = _first_not_none(opts, "blocked_kind", "blockedKind")
    if isinstance(blocked, str) and len(blocked) > 0:
        payload["blocked_kind"] = blocked
    return payload


def _callback_timeout_option(options: Any) -> Optional[dict]:
    opts = options if isinstance(options, Mapping) else {}
    timeout = _first_not_none(opts, "timeout_ms", "timeout")
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
        return None
    return {"timeout_ms": max(30000, int(math.floor(timeout)) + 5000)}


def _abortable_ui_callback(session: "ExtensionSession", operation: str, payload: Any, options: Any, fallback: Any) -> Any:
    opts = options if isinstance(options, Mapping) else {}
    fallback_value = fallback() if callable(fallback) else fallback
    signal = opts.get("signal")
    if signal is not None and getattr(signal, "aborted", False):
        return _awaitable_value(fallback_value)
    response = session.callback("ui", operation, payload, _callback_timeout_option(opts))
    if signal is not None and getattr(signal, "aborted", False):
        return _awaitable_value(fallback_value)
    if not response.ok:
        raise RuntimeError(response.error or "extension UI callback failed")
    parsed = _parse_json_or(response.payload, None)
    return _awaitable_value(response.payload if parsed is None else parsed)


def _normalize_custom_ui_document(source: Any, extension: "ExtensionState", context: Any) -> Any:
    if callable(source):
        resolved = _resolve_result(_invoke_handler(source, context))
        return _normalize_custom_ui_document(resolved, extension, context)
    if isinstance(source, str):
        return _ensure_ui_document(source, "component", {}, extension)
    if isinstance(source, Mapping):
        try:
            doc = _clone_json(dict(source))
        except Exception:
            doc = strip_functions(dict(source))
        if not isinstance(doc, dict):
            doc = {}
        return _ensure_ui_document(doc, "component", {}, extension)
    return {"version": 1, "kind": "component", "id": "comp1", "title": "", "text": "", "children": []}


def _extract_custom_document_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        return {"document": value}
    if _is_ui_document_object(value):
        return {"document": value}
    if isinstance(value, Mapping) and "document" in value:
        out: dict[str, Any] = {"document": value.get("document")}
        if isinstance(value.get("focus"), str):
            out["focus"] = value["focus"]
        return out
    return None


def _has_interactive_component_methods(value: Any) -> bool:
    if not isinstance(value, Mapping) and not hasattr(value, "__dict__"):
        return False
    for name in ("handleInput", "handle_input", "render", "update", "invalidate", "close", "requestRender", "request_render"):
        member = value.get(name) if isinstance(value, Mapping) else getattr(value, name, None)
        if callable(member):
            return True
    return False


def _component_method(handler: Any, *names: str) -> Any:
    for name in names:
        member = handler.get(name) if isinstance(handler, Mapping) else getattr(handler, name, None)
        if callable(member):
            return member
    return None


def _set_component_method(handler: Any, name: str, function: Any) -> None:
    try:
        if isinstance(handler, Mapping):
            if not callable(handler.get(name)):
                handler[name] = function
        else:
            if not callable(getattr(handler, name, None)):
                setattr(handler, name, function)
    except Exception:
        pass


def _normalize_interactive_result(result: Any, fallback: Any) -> dict:
    if isinstance(result, Mapping):
        try:
            out = _clone_json(dict(result))
        except Exception:
            out = strip_functions(dict(result))
        if not isinstance(out, dict):
            out = {}
        if not isinstance(out.get("action"), str) or not out["action"]:
            out["action"] = "cancel" if out.get("cancelled") is True else "submit"
        if "cancelled" not in out:
            out["cancelled"] = out["action"] == "cancel"
        return out
    if isinstance(result, str):
        return {"action": "submit", "value": result, "cancelled": False}
    if result is True:
        return {"action": "submit", "value": "", "cancelled": False}
    if result is False:
        return {"action": "cancel", "value": "", "cancelled": True}
    return dict(fallback)


def _run_interactive_custom_ui(
    session: "ExtensionSession",
    ctx: Any,
    extension: "ExtensionState",
    source: Any,
    wrapper: dict,
    merged: dict,
) -> Any:
    state: dict[str, Any] = {"document": None, "focus": "", "width": 80}
    flags = {"session": "", "seq": 0, "closed": False, "result": None, "pending_render": False, "pending_close": False, "pending_close_result": None}
    timeout_value = _first_not_none(merged, "timeout_ms", "timeout")
    if timeout_value is None:
        timeout_value = _first_not_none(wrapper, "timeout_ms", "timeout")
    timeout_ms = int(math.floor(timeout_value)) if isinstance(timeout_value, (int, float)) and not isinstance(timeout_value, bool) and math.isfinite(timeout_value) and timeout_value > 0 else 0
    poll_value = _first_not_none(merged, "poll_ms", "pollMs")
    if poll_value is None:
        poll_value = _first_not_none(wrapper, "poll_ms", "pollMs")
    poll_ms = min(1000, max(1, int(math.floor(poll_value)))) if isinstance(poll_value, (int, float)) and not isinstance(poll_value, bool) and math.isfinite(poll_value) and poll_value > 0 else 200
    signal = merged.get("signal")
    callback_timeout = max(30000, poll_ms + 5000)
    handler: Any = None

    def aborted() -> bool:
        return bool(getattr(signal, "aborted", False)) if signal is not None else False

    def cancel_result() -> dict:
        return {"action": "cancel", "cancelled": True, "value": "", "focus": state["focus"] or ""}

    def resolve_document(extra: Any = None) -> dict:
        doc_source = extra.get("document") if isinstance(extra, Mapping) and "document" in extra else None
        focus = extra.get("focus") if isinstance(extra, Mapping) and isinstance(extra.get("focus"), str) else None
        if handler is not None:
            invalidate_fn = _component_method(handler, "invalidate")
            if invalidate_fn is not None:
                try:
                    _resolve_result(_invoke_handler(invalidate_fn))
                except Exception:
                    pass
            render_fn = _component_method(handler, "render")
            if render_fn is not None:
                rendered = _resolve_result(_invoke_handler(render_fn, state["width"]))
                extracted = _extract_custom_document_value(rendered)
                if extracted is not None:
                    doc_source = extracted.get("document")
                    if isinstance(extracted.get("focus"), str):
                        focus = extracted.get("focus")
                elif doc_source is None and rendered is not None:
                    doc_source = rendered
            if doc_source is None:
                handler_doc = handler.get("document") if isinstance(handler, Mapping) else getattr(handler, "document", None)
                if handler_doc is not None:
                    extracted = _extract_custom_document_value(handler_doc)
                    if extracted is not None:
                        doc_source = extracted.get("document")
                        if isinstance(extracted.get("focus"), str):
                            focus = extracted.get("focus")
        if doc_source is None:
            doc_source = state["document"]
        normalized = _normalize_custom_ui_document(doc_source, extension, ctx)
        state["document"] = normalized
        if isinstance(focus, str) and len(focus) > 0:
            state["focus"] = focus
        if isinstance(normalized, Mapping) and isinstance(normalized.get("bounds"), Mapping):
            width = normalized["bounds"].get("width")
            if isinstance(width, (int, float)) and not isinstance(width, bool) and width > 0:
                state["width"] = max(20, int(math.floor(width)))
        return {"document": normalized, "focus": state["focus"]}

    def send_update(payload: dict) -> bool:
        if not flags["session"]:
            return False
        try:
            session.callback("ui", "custom_update", payload, {"timeout_ms": callback_timeout})
            return True
        except Exception:
            return False

    def push_update(extra: Any = None) -> None:
        if flags["closed"] or not flags["session"]:
            return
        resolved = resolve_document(extra)
        if flags["closed"] or not flags["session"]:
            return
        payload: dict[str, Any] = {"session": flags["session"], "document": resolved["document"]}
        if isinstance(resolved.get("focus"), str) and len(resolved["focus"]) > 0:
            payload["focus"] = resolved["focus"]
        send_update(payload)

    def close(result: Any = None) -> None:
        if flags["closed"]:
            return
        flags["closed"] = True
        flags["result"] = _normalize_interactive_result(result, cancel_result())
        if not flags["session"]:
            flags["pending_close"] = True
            flags["pending_close_result"] = flags["result"]
            return
        send_update({"session": flags["session"], "close": True, "result": flags["result"]})

    def request_render() -> None:
        if flags["closed"]:
            return
        if not flags["session"]:
            flags["pending_render"] = True
            return
        try:
            push_update()
        except Exception:
            pass

    init_event = {
        "kind": "init",
        "document": None,
        "focus": "",
        "requestRender": request_render,
        "close": close,
    }
    result = source
    if callable(source):
        result = _resolve_result(_invoke_handler(source, init_event, ctx, merged))
    result = _resolve_result(result)
    result_wrapper: dict[str, Any] = {}
    if isinstance(result, Mapping) and not _is_ui_document_object(result) and (
        "document" in result or "overlay" in result or "overlay_options" in result or "overlayOptions" in result
    ):
        result_wrapper = dict(result)
        result = result.get("document") if "document" in result else None
    if _has_interactive_component_methods(result):
        handler = result
    elif _has_interactive_component_methods(result_wrapper):
        handler = result_wrapper
    initial_source: Any = None
    if _is_ui_document_object(result) or isinstance(result, str):
        initial_source = result
    elif handler is not None:
        handler_doc = handler.get("document") if isinstance(handler, Mapping) else getattr(handler, "document", None)
        if handler_doc is not None:
            extracted = _extract_custom_document_value(handler_doc)
            initial_source = extracted.get("document") if extracted is not None else handler_doc
        else:
            render_fn = _component_method(handler, "render")
            if render_fn is not None:
                rendered = _resolve_result(_invoke_handler(render_fn, state["width"]))
                extracted = _extract_custom_document_value(rendered)
                if extracted is not None:
                    initial_source = extracted.get("document")
                    if isinstance(extracted.get("focus"), str):
                        state["focus"] = extracted["focus"]
    if initial_source is None:
        initial_source = {"version": 1, "kind": "component", "id": "comp1", "title": "", "text": "", "children": []}
    initial_doc = _normalize_custom_ui_document(initial_source, extension, ctx)
    state["document"] = initial_doc
    if isinstance(initial_doc, Mapping) and isinstance(initial_doc.get("bounds"), Mapping):
        width = initial_doc["bounds"].get("width")
        if isinstance(width, (int, float)) and not isinstance(width, bool) and width > 0:
            state["width"] = max(20, int(math.floor(width)))
    if handler is not None:
        _set_component_method(handler, "requestRender", request_render)
        _set_component_method(handler, "close", close)
    overlay = merged.get("overlay")
    if overlay is None:
        overlay = wrapper.get("overlay")
    if overlay is None:
        overlay = result_wrapper.get("overlay")
    overlay_options = _first_not_none(merged, "overlay_options", "overlayOptions")
    if overlay_options is None:
        overlay_options = _first_not_none(wrapper, "overlay_options", "overlayOptions")
    if overlay_options is None:
        overlay_options = _first_not_none(result_wrapper, "overlay_options", "overlayOptions")
    payload: dict[str, Any] = {"document": initial_doc, "interactive": True}
    if overlay is not None:
        payload["overlay"] = overlay
    if overlay_options is not None:
        payload["overlay_options"] = overlay_options
    if timeout_ms > 0:
        payload["timeout_ms"] = timeout_ms
    blocked = _first_not_none(merged, "blocked_kind", "blockedKind")
    if blocked is None:
        blocked = _first_not_none(wrapper, "blocked_kind", "blockedKind")
    if isinstance(blocked, str) and len(blocked) > 0:
        payload["blocked_kind"] = blocked
    response = session.callback("ui", "custom", payload, _callback_timeout_option(merged))
    if not response.ok:
        raise RuntimeError(response.error or "extension UI callback failed")
    parsed = _parse_json_or(response.payload, None)
    if not (isinstance(parsed, Mapping) and isinstance(parsed.get("session"), str) and len(parsed["session"]) > 0):
        return _awaitable_value(response.payload if parsed is None else parsed)
    flags["session"] = parsed["session"]
    if flags["pending_close"]:
        send_update({"session": flags["session"], "close": True, "result": flags["pending_close_result"]})
        return _awaitable_value(flags["result"])
    if flags["pending_render"]:
        flags["pending_render"] = False
        push_update()

    def dispatch(event: Mapping) -> None:
        if isinstance(event.get("focus"), str) and len(event["focus"]) > 0:
            state["focus"] = event["focus"]
        if handler is not None:
            update_fn = _component_method(handler, "update")
            if update_fn is not None:
                _resolve_result(_invoke_handler(update_fn, event))
            input_fn = _component_method(handler, "handleInput", "handle_input")
            if input_fn is not None:
                key_text = str(event.get("key") if event.get("kind") != "paste" else (event.get("key") if event.get("key") is not None else event.get("text", "")))
                if event.get("key") is None:
                    key_text = ""
                handled = _resolve_result(_invoke_handler(input_fn, key_text, event))
                if isinstance(handled, Mapping):
                    if handled.get("close") is True or handled.get("done") is True:
                        close(handled.get("result") if "result" in handled else handled)
                        return
                    if isinstance(handled.get("action"), str) and ("cancelled" in handled or "value" in handled):
                        close(handled)
                        return
                    extracted = _extract_custom_document_value(handled)
                    if extracted is not None:
                        state["document"] = _normalize_custom_ui_document(extracted.get("document"), extension, ctx)
                        if isinstance(extracted.get("focus"), str) and len(extracted["focus"]) > 0:
                            state["focus"] = extracted["focus"]
            if flags["closed"]:
                return
            push_update()
            return
        if event.get("kind") == "key":
            key = event.get("key")
            if key == "escape":
                close(cancel_result())
                return
            if key == "enter":
                close({"action": "submit", "value": state["focus"] or "", "focus": state["focus"] or "", "cancelled": False})
                return

    deadline = time.monotonic() + timeout_ms / 1000.0 if timeout_ms > 0 else 0.0
    while not flags["closed"]:
        if aborted() or (deadline > 0 and time.monotonic() >= deadline):
            close(cancel_result())
            break
        try:
            event_response = session.callback(
                "ui",
                "custom_event",
                {"session": flags["session"], "seq": flags["seq"], "timeout_ms": poll_ms},
                {"timeout_ms": callback_timeout},
            )
        except Exception:
            close(cancel_result())
            break
        if not event_response.ok:
            close(cancel_result())
            break
        event = _parse_json_or(event_response.payload, {})
        if not isinstance(event, Mapping):
            event = {}
        if event.get("kind") == "timeout":
            continue
        flags["seq"] += 1
        if event.get("kind") in ("close", "cancelled"):
            flags["closed"] = True
            flags["result"] = _normalize_interactive_result(event.get("result"), cancel_result())
            break
        if event.get("kind") == "init":
            extracted = _extract_custom_document_value(event.get("document") if "document" in event else event)
            if extracted is not None:
                state["document"] = _normalize_custom_ui_document(extracted.get("document"), extension, ctx)
                if isinstance(extracted.get("focus"), str) and len(extracted["focus"]) > 0:
                    state["focus"] = extracted["focus"]
                push_update()
            continue
        dispatch(event)
    return _awaitable_value(flags["result"] if flags["result"] is not None else cancel_result())


def _wait_payload_from(options: Any) -> dict:
    opts = options if isinstance(options, Mapping) else {}
    wait = _first_not_none(opts, "wait_ms", "waitMs")
    if not isinstance(wait, (int, float)) or isinstance(wait, bool) or not math.isfinite(wait) or wait < 0:
        return {}
    return {"wait_ms": min(int(math.floor(wait)), MAX_ACTION_WAIT_MS)}


def _build_message_payload(message: Any, options: Any = None) -> dict:
    opts = options if isinstance(options, Mapping) else {}
    body: dict[str, Any] = {}
    if isinstance(message, str):
        body["content"] = message
    elif isinstance(message, (list, tuple)):
        body["content"] = list(message)
    elif isinstance(message, Mapping):
        body = dict(message)
        if "content" not in body and isinstance(body.get("text"), str):
            body["content"] = body["text"]
            body.pop("text", None)
    else:
        body["content"] = _string_or_empty(message)
    for key in ("deliverAs", "triggerTurn", "display", "details", "customType", "expandPromptTemplates", "images"):
        if key in opts and opts[key] is not None:
            body[key] = opts[key]
    wait = _wait_payload_from(opts)
    if "wait_ms" in wait:
        body["wait_ms"] = wait["wait_ms"]
    return body


def _require_extension_session(extension: "ExtensionState") -> "ExtensionSession":
    session = extension._session
    if session is None or getattr(session, "closed", False):
        raise RuntimeError("extension session is not active")
    return session


def _extension_action_invoke(extension: "ExtensionState", operation: str, payload: Any = None) -> Any:
    session = _require_extension_session(extension)
    return session.context.action.invoke(operation, payload if payload is not None else {})


def _action_succeeded(response: Any) -> bool:
    if not isinstance(response, Mapping):
        return False
    if response.get("status") == "ok":
        if response.get("result") is False:
            return False
        result = response.get("result")
        if isinstance(result, Mapping) and result.get("success") is False:
            return False
        return True
    if response.get("status") == "queued":
        return True
    return False


def _extension_exec(extension: "ExtensionState", command: Any, args: Any = None, options: Any = None) -> dict:
    session = _require_extension_session(extension)
    command_text = command
    arg_list = [] if args is None else args
    opts = {} if options is None else options
    if isinstance(command, (list, tuple)):
        command_text = command[0] if len(command) > 0 else ""
        arg_list = list(command[1:])
        if isinstance(args, Mapping):
            opts = args
    elif isinstance(args, Mapping):
        opts = args
        arg_list = []
    if isinstance(arg_list, str):
        arg_list = [arg_list]
    if not isinstance(arg_list, (list, tuple)):
        arg_list = []
    source = opts if isinstance(opts, Mapping) else {}
    payload: dict[str, Any] = {
        "command": _string_or_empty(command_text),
        "args": [str(item) for item in arg_list],
    }
    if isinstance(source.get("cwd"), str) and len(source["cwd"]) > 0:
        payload["cwd"] = source["cwd"]
    timeout = _first_not_none(source, "timeout_ms", "timeout")
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and math.isfinite(timeout) and timeout > 0:
        payload["timeout_ms"] = max(1, min(60000, int(math.floor(timeout))))
    max_buffer = _first_not_none(source, "max_buffer", "maxBuffer")
    if isinstance(max_buffer, (int, float)) and not isinstance(max_buffer, bool) and math.isfinite(max_buffer) and max_buffer > 0:
        payload["max_buffer"] = max(1, min(1048576, int(math.floor(max_buffer))))
    aborted_result = {"stdout": "", "stderr": "aborted", "code": 130, "killed": True, "truncated": False}
    signal = source.get("signal")
    if signal is not None and getattr(signal, "aborted", False):
        return _awaitable_value(aborted_result)
    call_options = _callback_timeout_option({"timeout_ms": payload["timeout_ms"]}) if "timeout_ms" in payload else None
    response = session.callback("context", "process.exec", payload, call_options)
    if signal is not None and getattr(signal, "aborted", False):
        return _awaitable_value(aborted_result)
    if not response.ok:
        raise RuntimeError(response.error or "process.exec failed")
    parsed = _parse_json_or(response.payload, {})
    result = parsed if isinstance(parsed, Mapping) else {}
    return _awaitable_value({
        "stdout": result["stdout"] if isinstance(result.get("stdout"), str) else "",
        "stderr": result["stderr"] if isinstance(result.get("stderr"), str) else "",
        "code": result["code"] if _is_int(result.get("code")) else 0,
        "killed": bool(result.get("killed")),
        "truncated": bool(result.get("truncated")),
    })


_MISSING = object()


def _callback_json(session: "ExtensionSession", capability: str, operation: str, payload: Any = None, options: Any = None) -> Any:
    response = session.callback(capability, operation, payload if payload is not None else {}, options)
    if not response.ok:
        raise RuntimeError(response.error or f"{capability}/{operation} failed")
    parsed = _parse_json_or(response.payload, _MISSING)
    return _awaitable_value(response.payload if parsed is _MISSING else parsed)


class _CallableBool:
    def __init__(self, value: bool, query: Any = None) -> None:
        self._value = bool(value)
        self._query = query

    def __bool__(self) -> bool:
        return self._value

    def __eq__(self, other: Any) -> bool:
        return self._value == other

    def __ne__(self, other: Any) -> bool:
        return self._value != other

    def __call__(self) -> bool:
        if callable(self._query):
            return bool(self._query())
        return self._value

    def __repr__(self) -> str:
        return repr(self._value)


def _model_request_payload(args: tuple) -> dict:
    if len(args) == 1 and isinstance(args[0], Mapping):
        return strip_functions(dict(args[0]))
    if len(args) == 0:
        return {}
    first = args[0]
    if isinstance(first, (str, int, float)) and not isinstance(first, bool):
        payload: dict[str, Any] = {"model": _js_str(first)}
        if len(args) > 1 and args[1] is not None:
            payload["messages"] = strip_functions(args[1])
        if len(args) > 2 and args[2] is not None:
            payload["options"] = strip_functions(args[2])
        return payload
    if isinstance(first, Mapping):
        payload = {"model": strip_functions(dict(first))}
        if len(args) > 1 and args[1] is not None:
            payload["messages"] = strip_functions(args[1])
        if len(args) > 2 and args[2] is not None:
            payload["options"] = strip_functions(args[2])
        return payload
    return {}


def _tool_renderer_result_to_document(result: Any, payload: Any, context: Any, meta: Any) -> Any:
    result = _resolve_result(result)
    if result is None:
        return None
    if callable(result):
        return _tool_renderer_result_to_document(_resolve_result(_invoke_handler(result, payload, context, meta)), payload, context, meta)
    if isinstance(result, str):
        return result
    if not isinstance(result, Mapping):
        return None
    handler = _first_not_none(result, "render", "handler", "execute")
    if callable(handler):
        return _resolve_result(_invoke_handler(handler, payload, context, meta))
    if "document" in result:
        cloned = _clone_json_safe(result["document"])
        return cloned if cloned is not None else result["document"]
    if "doc" in result:
        cloned = _clone_json_safe(result["doc"])
        return cloned if cloned is not None else result["doc"]
    if _is_ui_document_object(result):
        return result
    return None


def _resolve_tool_renderer(extension: "ExtensionState", tool_name: Any, payload: Any, context: Any, meta: Any) -> Any:
    if not extension.tool_renderers:
        return None
    def invoke(index: int, name: Any) -> Any:
        if index < 0:
            return None
        resolver = extension.tool_renderers[index]
        def next_resolver(next_name: Any = None) -> Any:
            chosen = next_name if isinstance(next_name, str) and len(next_name) > 0 else name
            return invoke(index - 1, chosen)
        try:
            return _resolve_result(_invoke_handler(resolver, name if isinstance(name, str) else tool_name, next_resolver))
        except Exception:
            return None
    result = invoke(len(extension.tool_renderers) - 1, tool_name)
    return _tool_renderer_result_to_document(result, payload, context, meta)


def _autocomplete_lines(payload: Mapping[str, Any]) -> list[str]:
    lines = payload.get("lines")
    if isinstance(lines, (list, tuple)):
        return [str(item) for item in lines]
    if isinstance(lines, str):
        return lines.split("\n")
    return []


def _autocomplete_cursor(payload: Mapping[str, Any]) -> tuple[list[str], int, int]:
    lines = _autocomplete_lines(payload)
    line = payload.get("line")
    if not _is_int(line):
        line = payload.get("cursorLine")
    if not _is_int(line):
        line = 0
    col = payload.get("col")
    if not _is_int(col):
        col = payload.get("cursorCol")
    if not _is_int(col):
        col = 0
    return lines, line, col


def _autocomplete_prefix(lines: list[str], line: int, col: int) -> str:
    text = lines[line] if 0 <= line < len(lines) and isinstance(lines[line], str) else ""
    return text[: max(0, min(col, len(text)))]


def _dispatch_autocomplete(extension: "ExtensionState", payload: Mapping[str, Any], context: Any) -> Any:
    lines, line, col = _autocomplete_cursor(payload)
    for entry in reversed(extension.autocomplete_providers):
        provider = entry.get("provider") if isinstance(entry, Mapping) else None
        if provider is None:
            continue
        if callable(provider) and not isinstance(provider, Mapping):
            handler = provider
            receiver = None
        elif isinstance(provider, Mapping):
            handler = _first_not_none(provider, "getSuggestions", "autocomplete", "getCompletions", "complete")
            receiver = provider
        else:
            handler = _first_not_none(provider, "getSuggestions", "autocomplete", "getCompletions", "complete")
            receiver = provider
        if not callable(handler):
            continue
        try:
            result = _resolve_result(_invoke_handler(handler, lines, line, col, context))
        except Exception:
            continue
        if result is None:
            continue
        items = None
        prefix = None
        if isinstance(result, (list, tuple)):
            items = list(result)
        elif isinstance(result, Mapping):
            if isinstance(result.get("items"), (list, tuple)):
                items = list(result["items"])
            elif isinstance(result.get("completions"), (list, tuple)):
                items = list(result["completions"])
            if isinstance(result.get("prefix"), str):
                prefix = result["prefix"]
        if not isinstance(items, list):
            continue
        return {"prefix": prefix if prefix is not None else _autocomplete_prefix(lines, line, col), "items": items}
    return None


def _dispatch_apply_completion(extension: "ExtensionState", payload: Mapping[str, Any], context: Any) -> dict:
    lines, line, col = _autocomplete_cursor(payload)
    item = payload.get("item")
    prefix = payload["prefix"] if isinstance(payload.get("prefix"), str) else ""
    for entry in reversed(extension.autocomplete_providers):
        provider = entry.get("provider") if isinstance(entry, Mapping) else None
        if provider is None:
            continue
        handler = _first_not_none(provider, "applyCompletion", "apply", "applyCompletionItem")
        if not callable(handler):
            continue
        try:
            result = _resolve_result(_invoke_handler(handler, lines, line, col, item, prefix, context))
        except Exception:
            continue
        if result is None:
            continue
        if isinstance(result, (list, tuple)) and len(result) >= 3:
            return {"lines": result[0], "line": result[1], "col": result[2]}
        if isinstance(result, Mapping) and isinstance(result.get("lines"), (list, tuple)):
            return {
                "lines": list(result["lines"]),
                "line": result["line"] if _is_int(result.get("line")) else line,
                "col": result["col"] if _is_int(result.get("col")) else col,
            }
        if isinstance(result, Mapping) and isinstance(result.get("text"), str):
            next_lines = list(lines)
            if 0 <= line < len(next_lines):
                next_lines[line] = result["text"]
            return {
                "lines": next_lines,
                "line": line,
                "col": result["col"] if _is_int(result.get("col")) else col,
            }
    return {"lines": lines, "line": line, "col": col}


def _dispatch_should_trigger_file_completion(extension: "ExtensionState", payload: Mapping[str, Any], context: Any) -> dict:
    lines, line, col = _autocomplete_cursor(payload)
    for entry in reversed(extension.autocomplete_providers):
        provider = entry.get("provider") if isinstance(entry, Mapping) else None
        if provider is None:
            continue
        handler = _first_not_none(provider, "shouldTriggerFileCompletion", "shouldTrigger")
        if not callable(handler):
            continue
        try:
            result = _resolve_result(_invoke_handler(handler, lines, line, col, context))
        except Exception:
            continue
        if isinstance(result, bool):
            return {"bool": result}
        if isinstance(result, Mapping):
            if isinstance(result.get("bool"), bool):
                return {"bool": result["bool"]}
            if isinstance(result.get("trigger"), bool):
                return {"bool": result["trigger"]}
    return {"bool": True}


def _mcp_declaration_payload(entry: Mapping[str, Any]) -> dict:
    payload = _registry_mcp_payload(entry)
    if isinstance(entry.get("name"), str):
        payload["name"] = entry["name"]
    return payload


# ---------------------------------------------------------------------------
# Extension definition state


class _Unsubscribe:
    def __init__(self, target: Any, remove: Any) -> None:
        self._target = target
        self._remove = remove
        self._active = True

    def __call__(self) -> bool:
        if self._active:
            self._active = False
            try:
                self._remove()
            except Exception:
                pass
        return True

    def unsubscribe(self) -> bool:
        return self()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target, name)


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
        self.command_list: list[dict] = []
        self.providers: dict[str, dict] = {}
        self.mcp_servers: list[dict] = []
        self.renderers: list[dict] = []
        self.tool_renderers: list = []
        self.shortcuts: list[dict] = []
        self.virtual_models: dict[str, dict] = {}
        self.autocomplete_providers: list[dict] = []
        self.terminal_input_handlers: list = []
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
    def commandList(self) -> list:
        return self.command_list

    @property
    def toolRenderers(self) -> list:
        return self.tool_renderers

    @property
    def virtualModels(self) -> dict:
        return self.virtual_models

    @property
    def autocompleteProviders(self) -> list:
        return self.autocomplete_providers

    @property
    def terminalInputHandlers(self) -> list:
        return self.terminal_input_handlers

    @property
    def __harnessExtension(self) -> bool:
        return True

    def on(self, event: Any, handler: Any) -> "_Unsubscribe":
        events = list(event) if isinstance(event, (list, tuple)) else [event]
        handlers = list(handler) if isinstance(handler, (list, tuple)) else [handler]
        if len(handlers) == 0 or any(not callable(item) for item in handlers):
            raise TypeError("extension event handler must be a function")
        registrations: list[tuple[str, Any]] = []
        for item in events:
            key = normalize_event_name(item)
            target = self.hooks.setdefault(key, [])
            for fn in handlers:
                target.append(fn)
                registrations.append((key, fn))

        def remove() -> None:
            for key, fn in registrations:
                target = self.hooks.get(key)
                if target is None:
                    continue
                for index, existing in enumerate(target):
                    if existing is fn:
                        del target[index]
                        break
                if not target:
                    self.hooks.pop(key, None)

        return _Unsubscribe(self, remove)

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
        definition = _normalize_tool_definition(name_or_definition, maybe_execute)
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
            argument_completions = definition.get("argumentCompletions")
            definition["completions"] = list(argument_completions) if isinstance(argument_completions, (list, tuple)) else []
        if not callable(definition.get("getArgumentCompletions")):
            alias = _first_not_none(definition, "get_argument_completions", "argumentCompletions")
            if callable(alias):
                definition["getArgumentCompletions"] = alias
        self.command_list.append(definition)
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

    def unregister_provider(self, name: Any) -> bool:
        if not _is_token(name, 128):
            raise ValueError("invalid extension provider id")
        self.providers.pop(name, None)
        session = self._session
        if session is None or getattr(session, "closed", False):
            return False
        try:
            response = session.callback("providers", "unregister", {"name": name})
            return bool(response.ok)
        except Exception:
            return False

    unregisterProvider = unregister_provider

    def register_virtual_model(self, definition_or_id: Any, maybe_definition: Any = None) -> "ExtensionState":
        if isinstance(definition_or_id, str):
            definition = {"id": definition_or_id, **(dict(maybe_definition) if isinstance(maybe_definition, Mapping) else {})}
        elif isinstance(definition_or_id, Mapping):
            definition = dict(definition_or_id)
        else:
            raise TypeError("invalid virtual model definition")
        model_id = _first_not_none(definition, "id", "model", "name")
        if not _is_token(model_id, 128):
            raise ValueError("invalid virtual model id")
        provider = _first_not_none(definition, "provider", "providerId", "provider_id") or self.extension_id or "virtual"
        if not _is_token(provider, 128):
            raise ValueError("invalid virtual model provider")
        model = {**strip_functions(definition), "id": model_id, "provider": provider, "type": "virtual"}
        if not isinstance(model.get("name"), str) or len(model["name"]) == 0:
            model["name"] = model_id
        self.virtual_models[f"{provider}:{model_id}"] = model
        provider_definition = self.providers.get(provider)
        if provider_definition is not None:
            models = provider_definition.get("models")
            if not isinstance(models, list):
                models = []
                provider_definition["models"] = models
            replaced = False
            for index, item in enumerate(models):
                if isinstance(item, Mapping) and (item.get("id") == model_id or item.get("model") == model_id):
                    models[index] = model
                    replaced = True
                    break
            if not replaced:
                models.append(model)
        return self

    registerVirtualModel = register_virtual_model

    def unregister_virtual_model(self, definition_or_id: Any, maybe_id: Any = None) -> bool:
        provider = None
        model_id = None
        if isinstance(definition_or_id, str):
            if isinstance(maybe_id, str):
                provider = definition_or_id
                model_id = maybe_id
            else:
                model_id = definition_or_id
        elif isinstance(definition_or_id, Mapping):
            provider = _first_not_none(definition_or_id, "provider", "providerId")
            model_id = _first_not_none(definition_or_id, "id", "model")
        if not isinstance(model_id, str) or len(model_id) == 0:
            return False
        removed = False
        for key, model in list(self.virtual_models.items()):
            if model.get("id") != model_id:
                continue
            if provider and model.get("provider") != provider:
                continue
            self.virtual_models.pop(key, None)
            removed = True
            provider_definition = self.providers.get(model.get("provider"))
            if provider_definition is not None and isinstance(provider_definition.get("models"), list):
                provider_definition["models"] = [
                    item for item in provider_definition["models"]
                    if not (isinstance(item, Mapping) and (item.get("id") == model_id or item.get("model") == model_id))
                ]
        return removed

    unregisterVirtualModel = unregister_virtual_model

    def register_mcp_server(self, definition: Any, maybe_definition: Any = None) -> "ExtensionState":
        if isinstance(definition, str):
            entry = {"name": definition, **(dict(maybe_definition) if isinstance(maybe_definition, Mapping) else {})}
        elif isinstance(definition, Mapping):
            entry = dict(definition)
        else:
            raise TypeError("invalid MCP server definition")
        if not _is_token(entry.get("name"), 128):
            raise ValueError("invalid MCP server name")
        replaced = False
        for index, server in enumerate(self.mcp_servers):
            if server.get("name") == entry.get("name"):
                self.mcp_servers[index] = entry
                replaced = True
                break
        if not replaced:
            self.mcp_servers.append(entry)
        session = self._session
        if session is not None and not getattr(session, "closed", False):
            session.notify("mcp.register", _mcp_declaration_payload(entry))
        return self

    registerMcpServer = register_mcp_server

    def unregister_mcp_server(self, name: Any) -> bool:
        if not _is_token(name, 128):
            raise ValueError("invalid MCP server name")
        before = len(self.mcp_servers)
        self.mcp_servers = [server for server in self.mcp_servers if server.get("name") != name]
        removed = len(self.mcp_servers) != before
        session = self._session
        if session is not None and not getattr(session, "closed", False):
            session.notify("mcp.unregister", {"name": name})
        return removed

    unregisterMcpServer = unregister_mcp_server

    def get_mcp_servers(self) -> Any:
        session = self._session
        if session is not None and not getattr(session, "closed", False):
            try:
                parsed = _callback_json(session, "mcp", "getMcpServers", {})
                if isinstance(parsed, (list, tuple)):
                    return _awaitable_value(list(parsed))
                if isinstance(parsed, Mapping) and isinstance(parsed.get("servers"), (list, tuple)):
                    return _awaitable_value(list(parsed["servers"]))
            except Exception:
                pass
        return _awaitable_value([strip_functions(dict(server)) for server in self.mcp_servers])

    getMcpServers = get_mcp_servers

    def register_renderer(self, definition: Any) -> "ExtensionState":
        if not isinstance(definition, Mapping):
            raise TypeError("invalid renderer definition")
        entry = dict(definition)
        if not isinstance(entry.get("kind"), str):
            entry["kind"] = entry["target"] if isinstance(entry.get("target"), str) else "renderer"
        self.renderers.append(entry)
        return self

    registerRenderer = register_renderer

    def register_tool_renderer(self, resolver: Any) -> "ExtensionState":
        if not callable(resolver):
            raise TypeError("tool renderer resolver must be a function")
        self.tool_renderers.append(resolver)
        return self

    registerToolRenderer = register_tool_renderer

    def register_shortcut(self, definition: Any, maybe_options: Any = None) -> "ExtensionState":
        if isinstance(definition, str):
            entry = {"chord": definition, **(dict(maybe_options) if isinstance(maybe_options, Mapping) else {})}
        elif isinstance(definition, Mapping):
            entry = dict(definition)
        else:
            raise TypeError("invalid shortcut definition")
        self.shortcuts.append(entry)
        name = _first_not_none(entry, "name", "id", "chord")
        if _is_token(name, 128):
            _queue_host_registration(self, "shortcut", name, _registry_shortcut_payload(entry))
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

    def get_commands(self) -> list[dict]:
        return [_command_descriptor_payload(command) for command in self.command_list]

    getCommands = get_commands

    def send_message(self, message: Any, options: Any = None) -> Any:
        return _extension_action_invoke(self, "session.message", _build_message_payload(message, options or {}))

    sendMessage = send_message

    def send_user_message(self, content: Any, options: Any = None) -> Any:
        opts = dict(options) if isinstance(options, Mapping) else {}
        if "expandPromptTemplates" not in opts:
            opts["expandPromptTemplates"] = False
        return _extension_action_invoke(self, "session.message", _build_message_payload(content, opts))

    sendUserMessage = send_user_message

    def append_entry(self, custom_type: Any, data: Any = None) -> Any:
        if isinstance(custom_type, Mapping) and data is None:
            payload = {
                "type": _first_not_none(custom_type, "type", "customType"),
                "data": custom_type.get("data"),
            }
        else:
            payload = {"type": _string_or_empty(custom_type), "data": data}
        return _extension_action_invoke(self, "session.appendEntry", payload)

    appendEntry = append_entry

    def append_usage(self, record: Any = None) -> Any:
        payload = dict(record) if isinstance(record, Mapping) else {}
        return _extension_action_invoke(self, "session.appendUsage", payload)

    appendUsage = append_usage

    def set_session_name(self, name: Any, options: Any = None) -> Any:
        payload = {"name": _string_or_empty(name), **_wait_payload_from(options or {})}
        return _extension_action_invoke(self, "session.setName", payload)

    setSessionName = set_session_name

    def get_session_name(self) -> Any:
        session = _require_extension_session(self)
        parsed = _callback_json(session, "session", "getSessionName", {})
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping):
            return _awaitable_value(parsed.get("sessionName") or parsed.get("name") or "")
        return _awaitable_value("")

    getSessionName = get_session_name

    def set_label(self, entry_id: Any, label: Any = None, options: Any = None) -> Any:
        if isinstance(entry_id, Mapping) and label is None:
            payload = dict(entry_id)
        else:
            payload = {"entry": _string_or_empty(entry_id)}
            if label is not None:
                payload["label"] = _string_or_empty(label)
            payload.update(_wait_payload_from(options or {}))
        return _extension_action_invoke(self, "session.label", payload)

    setLabel = set_label

    def exec(self, command: Any, args: Any = None, options: Any = None) -> Any:
        return _extension_exec(self, command, [] if args is None else args, {} if options is None else options)

    def get_active_tools(self) -> Any:
        session = _require_extension_session(self)
        parsed = _callback_json(session, "tools", "getActiveTools", {})
        if isinstance(parsed, (list, tuple)):
            return _awaitable_value(list(parsed))
        if isinstance(parsed, Mapping) and isinstance(parsed.get("tools"), (list, tuple)):
            return _awaitable_value(list(parsed["tools"]))
        return _awaitable_value([])

    getActiveTools = get_active_tools

    def get_all_tools(self) -> Any:
        session = _require_extension_session(self)
        parsed = _callback_json(session, "tools", "listTools", {})
        if isinstance(parsed, (list, tuple)):
            return _awaitable_value(list(parsed))
        if isinstance(parsed, Mapping) and isinstance(parsed.get("tools"), (list, tuple)):
            return _awaitable_value(list(parsed["tools"]))
        return _awaitable_value([])

    get_all_tools_alias = get_all_tools
    getTools = get_all_tools
    getAllTools = get_all_tools

    def set_active_tools(self, active_or_options: Any, inactive: Any = None, options: Any = None) -> Any:
        payload: dict[str, Any] = {}
        if isinstance(active_or_options, (list, tuple)):
            payload["active"] = [str(item) for item in active_or_options]
        elif isinstance(active_or_options, str):
            payload["active"] = [active_or_options]
        elif isinstance(active_or_options, Mapping):
            payload = dict(active_or_options)
            if isinstance(payload.get("active"), (list, tuple)):
                payload["active"] = [str(item) for item in payload["active"]]
            if isinstance(payload.get("inactive"), (list, tuple)):
                payload["inactive"] = [str(item) for item in payload["inactive"]]
        if isinstance(inactive, (list, tuple)):
            payload["inactive"] = [str(item) for item in inactive]
        elif isinstance(inactive, Mapping):
            payload.update(_wait_payload_from(inactive))
        payload.update(_wait_payload_from(options or {}))
        return _extension_action_invoke(self, "tools.setActive", payload)

    setActiveTools = set_active_tools

    def set_model(self, model: Any, options: Any = None) -> Any:
        payload: dict[str, Any] = {}
        if isinstance(model, str):
            payload["model"] = model
        elif isinstance(model, Mapping):
            provider = _first_not_none(model, "provider", "providerId", "provider_id")
            if isinstance(provider, str) and len(provider) > 0:
                payload["provider"] = provider
            model_id = _first_not_none(model, "model", "id", "name")
            if isinstance(model_id, str) and len(model_id) > 0:
                payload["model"] = model_id
        elif model is not None:
            payload["model"] = _js_str(model)
        payload.update(_wait_payload_from(options or {}))
        response = _extension_action_invoke(self, "model.set", payload)
        return _action_succeeded(response)

    setModel = set_model

    def get_thinking_level(self) -> Any:
        session = _require_extension_session(self)
        try:
            parsed = _callback_json(session, "model", "getThinkingLevel", {})
            if isinstance(parsed, str):
                level = parsed
            elif isinstance(parsed, Mapping):
                level = parsed.get("thinking") or parsed.get("level") or ""
            else:
                level = ""
            if isinstance(level, str) and len(level) > 0:
                session.context.thinking_level = level
            return _awaitable_value(level if isinstance(level, str) else "")
        except Exception:
            return _awaitable_value(getattr(session.context, "thinking_level", "") or "")

    getThinkingLevel = get_thinking_level

    def set_thinking_level(self, level: Any, options: Any = None) -> Any:
        payload = {"level": _string_or_empty(level), **_wait_payload_from(options or {})}
        response = _extension_action_invoke(self, "thinking.set", payload)
        return _action_succeeded(response)

    setThinkingLevel = set_thinking_level

    def get_settings(self) -> Any:
        session = _require_extension_session(self)
        response = session.callback("action", "settings.get", {})
        if not response.ok:
            raise RuntimeError(response.error or "settings.get failed")
        parsed = _parse_json_or(response.payload, {})
        return _awaitable_value(parsed if isinstance(parsed, dict) else {})

    getSettings = get_settings

    def reload(self, options: Any = None) -> Any:
        payload = dict(options) if isinstance(options, Mapping) else {}
        return _extension_action_invoke(self, "session.reload", payload)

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
        if self.markdown_transformers or self.tool_renderers:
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
        if self.providers or self.virtual_models:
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

    def _abortable(self, operation: str, payload: dict, options: Any, fallback: Any) -> Any:
        return _abortable_ui_callback(self._session, operation, payload, options, fallback)

    def select(self, title: Any, options: Any = None, dialog_options: Any = None) -> Any:
        opts = dict(dialog_options) if isinstance(dialog_options, Mapping) else {}
        if isinstance(options, Mapping) and not isinstance(options, (list, tuple)):
            opts = {**options, **opts}
            raw = _first_not_none(options, "options", "choices") or []
            values = [str(value) for value in raw] if isinstance(raw, (list, tuple)) else []
        else:
            values = [_js_str(value) for value in options] if isinstance(options, (list, tuple)) else []
        payload = {"title": _string_or_empty(title), "options": values, **_dialog_options_payload(opts)}
        return self._abortable("select", payload, opts, lambda: {"cancelled": True, "value": ""})

    def confirm(self, title: Any, message: Any = "", dialog_options: Any = None) -> Any:
        opts = dict(dialog_options) if isinstance(dialog_options, Mapping) else {}
        text = message
        if isinstance(message, Mapping):
            opts = {**message, **opts}
            text = ""
        payload = {"title": _string_or_empty(title), "message": _string_or_empty(text), **_dialog_options_payload(opts)}
        return self._abortable("confirm", payload, opts, lambda: {"cancelled": True, "confirmed": False})

    def input(self, title: Any, placeholder: Any = "", dialog_options: Any = None) -> Any:
        opts = dict(dialog_options) if isinstance(dialog_options, Mapping) else {}
        text = placeholder
        if isinstance(placeholder, Mapping):
            opts = {**placeholder, **opts}
            text = ""
        payload = {"title": _string_or_empty(title), "placeholder": _string_or_empty(text), **_dialog_options_payload(opts)}
        return self._abortable("input", payload, opts, lambda: {"cancelled": True, "value": ""})

    def editor(self, title: Any, prefill: Any = "", dialog_options: Any = None) -> Any:
        opts = dict(dialog_options) if isinstance(dialog_options, Mapping) else {}
        text = prefill
        if isinstance(prefill, Mapping):
            opts = {**prefill, **opts}
            text = ""
        payload = {"title": _string_or_empty(title), "prefill": _string_or_empty(text), **_dialog_options_payload(opts)}
        return self._abortable("editor", payload, opts, lambda: {"cancelled": True, "value": ""})

    def get_editor_text(self) -> Any:
        parsed = self._ui_result(self._session.callback("ui", "getEditorText", {}))
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping) and isinstance(parsed.get("text"), str):
            return parsed["text"]
        return ""

    getEditorText = get_editor_text

    def get_tools_expanded(self) -> bool:
        parsed = self._ui_result(self._session.callback("ui", "getToolsExpanded", {}))
        if isinstance(parsed, bool):
            return parsed
        if isinstance(parsed, Mapping):
            return bool(parsed.get("expanded"))
        return bool(parsed)

    getToolsExpanded = get_tools_expanded

    def set_tools_expanded(self, expanded: Any) -> Any:
        return self._ui_result(self._session.callback("ui", "setToolsExpanded", {"expanded": bool(expanded)}))

    setToolsExpanded = set_tools_expanded

    def set_working_message(self, text: Any = None) -> Any:
        return self._ui_result(self._session.callback("ui", "setWorkingMessage", {"text": _string_or_empty(text)}))

    setWorkingMessage = set_working_message

    def set_working_visible(self, visible: Any) -> Any:
        return self._ui_result(self._session.callback("ui", "setWorkingVisible", {"visible": bool(visible)}))

    setWorkingVisible = set_working_visible

    def set_working_indicator(self, frames: Any = None, interval_ms: Any = None) -> Any:
        values = frames
        interval = interval_ms
        if isinstance(frames, Mapping):
            values = frames.get("frames")
            interval = _first_not_none(frames, "interval_ms", "intervalMs")
            if interval is None:
                interval = interval_ms
        payload: dict[str, Any] = {"frames": [str(value) for value in values] if isinstance(values, (list, tuple)) else []}
        if isinstance(interval, (int, float)) and not isinstance(interval, bool) and math.isfinite(interval) and interval >= 0:
            payload["interval_ms"] = int(math.floor(interval))
        return self._ui_result(self._session.callback("ui", "setWorkingIndicator", payload))

    setWorkingIndicator = set_working_indicator

    def set_hidden_thinking_label(self, text: Any = None) -> Any:
        return self._ui_result(self._session.callback("ui", "setHiddenThinkingLabel", {"text": _string_or_empty(text)}))

    setHiddenThinkingLabel = set_hidden_thinking_label

    def get_all_themes(self) -> Any:
        parsed = self._ui_result(self._session.callback("ui", "getAllThemes", {}))
        if isinstance(parsed, (list, tuple)):
            items = list(parsed)
        elif isinstance(parsed, Mapping) and isinstance(parsed.get("themes"), (list, tuple)):
            items = list(parsed["themes"])
        else:
            items = []
        return _awaitable_value([_create_theme_object(item) for item in items])

    getAllThemes = get_all_themes

    def get_theme(self, name: Any = None) -> Any:
        payload = {"name": name if isinstance(name, str) else ""}
        parsed = self._ui_result(self._session.callback("ui", "getTheme", payload))
        source = parsed.get("theme") if isinstance(parsed, Mapping) and "theme" in parsed else parsed
        return _awaitable_value(_create_theme_object(source))

    getTheme = get_theme

    def set_theme(self, name: Any) -> Any:
        return self._ui_result(self._session.callback("ui", "setTheme", {"name": _string_or_empty(name)}))

    setTheme = set_theme

    def get_editor_component(self) -> Any:
        parsed = self._ui_result(self._session.callback("ui", "getEditorComponent", {}))
        if parsed is None or parsed == "" or parsed == "null":
            return None
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping) and "document" in parsed:
            return _awaitable_value(parsed.get("document"))
        if _is_ui_document_object(parsed):
            return _awaitable_value(parsed)
        return None

    getEditorComponent = get_editor_component

    def set_editor_component(self, component: Any = None) -> Any:
        payload: dict[str, Any] = {}
        if component is not None:
            doc = component
            if callable(doc):
                doc = _resolve_result(_invoke_handler(doc, self._ctx))
            payload["document"] = _normalize_component_document(doc, self._ctx)
        return self._ui_result(self._session.callback("ui", "setEditorComponent", payload))

    setEditorComponent = set_editor_component

    def add_autocomplete_provider(self, provider: Any, options: Any = None) -> Any:
        if not provider or (not isinstance(provider, Mapping) and not callable(provider)):
            raise TypeError("invalid autocomplete provider")
        opts = options if isinstance(options, Mapping) else {}
        provider_id = provider.get("id") if isinstance(provider, Mapping) else None
        if not isinstance(provider_id, str) or len(provider_id) == 0:
            provider_id = opts.get("id") if isinstance(opts.get("id"), str) and len(opts["id"]) > 0 else None
        if not isinstance(provider_id, str) or len(provider_id) == 0:
            provider_id = f"autocomplete-{len(self._ctx._extension.autocomplete_providers) + 1}"
        self._ctx._extension.autocomplete_providers.append({"id": provider_id, "provider": provider})
        return self._ui_result(self._session.callback("ui", "addAutocompleteProvider", {"id": provider_id}))

    addAutocompleteProvider = add_autocomplete_provider

    def custom(self, factory_or_options: Any, options: Any = None) -> Any:
        opts = dict(options) if isinstance(options, Mapping) else {}
        source = factory_or_options
        wrapper: dict[str, Any] = {}
        if isinstance(factory_or_options, Mapping):
            obj = factory_or_options
            looks_like_options = not _is_ui_document_object(obj) and (
                "document" in obj or callable(obj.get("factory")) or "overlay" in obj
                or "overlay_options" in obj or "overlayOptions" in obj
                or "timeout_ms" in obj or "timeout_ms" in obj or "timeout" in obj
            )
            if looks_like_options:
                wrapper = dict(obj)
                source = obj.get("document") if "document" in obj else obj.get("factory")
        merged = {**opts, **wrapper}
        if merged.get("interactive") is True:
            signal = merged.get("signal")
            if signal is not None and getattr(signal, "aborted", False):
                return _awaitable_value({"action": "cancel", "cancelled": True})
            return _run_interactive_custom_ui(
                self._session, self._ctx, self._ctx._extension, source, wrapper, merged
            )
        if callable(source):
            source = _resolve_result(_invoke_handler(source, self._ctx, merged))
        if isinstance(source, Mapping) and not _is_ui_document_object(source) and (
            "document" in source or "overlay" in source or "overlay_options" in source or "overlayOptions" in source
        ):
            wrapper = {**wrapper, **dict(source)}
            source = source.get("document")
        if source is None:
            document = {"version": 1, "kind": "component", "id": "comp1", "title": "", "text": "", "children": []}
        else:
            document = _normalize_custom_ui_document(source, self._ctx._extension, self._ctx)
        payload: dict[str, Any] = {"document": document}
        overlay = merged.get("overlay", wrapper.get("overlay"))
        if overlay is not None:
            payload["overlay"] = overlay
        overlay_options = _first_not_none(merged, "overlay_options", "overlayOptions")
        if overlay_options is None:
            overlay_options = _first_not_none(wrapper, "overlay_options", "overlayOptions")
        if overlay_options is not None:
            payload["overlay_options"] = overlay_options
        timeout = _first_not_none(merged, "timeout_ms", "timeout")
        if timeout is None:
            timeout = _first_not_none(wrapper, "timeout_ms", "timeout")
        if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and math.isfinite(timeout) and timeout >= 0:
            payload["timeout_ms"] = int(math.floor(timeout))
        blocked = _first_not_none(merged, "blocked_kind", "blockedKind")
        if blocked is None:
            blocked = _first_not_none(wrapper, "blocked_kind", "blockedKind")
        if isinstance(blocked, str) and len(blocked) > 0:
            payload["blocked_kind"] = blocked
        return self._abortable("custom", payload, merged, lambda: {"action": "cancel", "cancelled": True})

    def update_renderer(self, target: Any, name: Any, document_or_fn: Any) -> Any:
        source = document_or_fn
        if callable(source):
            source = _resolve_result(_invoke_handler(source, self._ctx))
        source = _resolve_result(source)
        if isinstance(source, Mapping) and "document" in source and not _is_ui_document_object(source):
            source = source.get("document")
        document = _normalize_custom_ui_document(source, self._ctx._extension, self._ctx)
        payload = {
            "target": _string_or_empty(target),
            "name": _string_or_empty(name),
            "extension": self._ctx._extension.extension_id or "",
            "document": document,
        }
        return self._ui_result(self._session.callback("ui", "renderer_update", payload))

    updateRenderer = update_renderer

    def on_terminal_input(self, handler: Any) -> Any:
        if not callable(handler):
            raise TypeError("terminal input handler must be a function")
        handlers = self._ctx._extension.terminal_input_handlers
        handlers.append(handler)

        def remove() -> None:
            for index, existing in enumerate(handlers):
                if existing is handler:
                    del handlers[index]
                    break

        return _Unsubscribe(self, remove)

    onTerminalInput = on_terminal_input
    terminal_input = on_terminal_input
    terminalInput = on_terminal_input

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

    def message(self, payload: Any = None) -> Any:
        return self._invoke("session.message", payload if payload is not None else {})

    send_message = message
    sendMessage = message

    def set_name(self, payload: Any = None) -> Any:
        return self._invoke("session.setName", payload if payload is not None else {})

    setName = set_name

    def set_model(self, payload: Any = None) -> Any:
        return self._invoke("session.setModel", payload if payload is not None else {})

    setModel = set_model

    def set_thinking(self, payload: Any = None) -> Any:
        return self._invoke("session.setThinking", payload if payload is not None else {})

    setThinking = set_thinking

    def shutdown(self, payload: Any = None) -> Any:
        return self._invoke("session.shutdown", payload if payload is not None else {})

    def wait_for_idle(self, payload: Any = None) -> Any:
        return self._invoke("session.waitForIdle", payload if payload is not None else {})

    waitForIdle = wait_for_idle

    def get_context_usage(self, payload: Any = None) -> Any:
        return self._invoke("session.getContextUsage", payload if payload is not None else {})

    getContextUsage = get_context_usage

    def get_system_prompt(self, payload: Any = None) -> Any:
        return self._invoke("session.getSystemPrompt", payload if payload is not None else {})

    getSystemPrompt = get_system_prompt

    def get_system_prompt_options(self, payload: Any = None) -> Any:
        return self._invoke("session.getSystemPromptOptions", payload if payload is not None else {})

    getSystemPromptOptions = get_system_prompt_options

    def get_mcp_servers(self, payload: Any = None) -> Any:
        return self._invoke("session.getMcpServers", payload if payload is not None else {})

    getMcpServers = get_mcp_servers

    def get_commands(self, payload: Any = None) -> Any:
        return self._invoke("session.getCommands", payload if payload is not None else {})

    getCommands = get_commands

    def get_settings(self, payload: Any = None) -> Any:
        return self._invoke("session.getSettings", payload if payload is not None else {})

    getSettings = get_settings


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

    def get_active(self, payload: Any = None) -> Any:
        return self._invoke("tools.getActive", payload if payload is not None else {})

    getActive = get_active

    def get_all(self, payload: Any = None) -> Any:
        return self._invoke("tools.getAll", payload if payload is not None else {})

    getAll = get_all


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

    def __call__(self, operation: str, payload: Any = None, wait_ms: Any = None) -> Any:
        return self.invoke(operation, payload, wait_ms)

    def invoke(self, operation: str, payload: Any = None, wait_ms: Any = None) -> Any:
        if operation != "settings.get" and operation not in ACTION_OPERATIONS:
            raise ValueError(f"unsupported action operation: {operation}")
        if not _printable_string(operation, 128):
            raise ValueError("invalid action operation")
        body = dict(payload) if isinstance(payload, Mapping) else {}
        if isinstance(wait_ms, (int, float)) and not isinstance(wait_ms, bool) and math.isfinite(wait_ms) and wait_ms >= 0:
            body["wait_ms"] = min(int(math.floor(wait_ms)), MAX_ACTION_WAIT_MS)
        wait = body.get("wait_ms")
        if not isinstance(wait, (int, float)) or isinstance(wait, bool) or not math.isfinite(wait):
            wait = 0
        wait = max(0, min(int(math.floor(wait)), MAX_ACTION_WAIT_MS))
        options = {"timeout_ms": max(30000, wait + 5000)} if wait > 0 else None
        response = self._session.callback("action", operation, body, options)
        if not response.ok:
            raise RuntimeError(response.error or f"action {operation} failed")
        parsed = _parse_json_or(response.payload, {"status": "ok"})
        return _awaitable_value({"status": "ok"} if parsed is None else parsed)

    def wait(self, operation: str, payload: Any = None, wait_ms: Any = MAX_ACTION_WAIT_MS) -> Any:
        return self.invoke(operation, payload, wait_ms)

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


class _SessionManager:
    def __init__(self, context: "ExtensionContext") -> None:
        self._ctx = context
        self._session = context._session

    def _call(self, operation: str, payload: Any = None, options: Any = None) -> Any:
        return _callback_json(self._session, "session", operation, payload if payload is not None else {}, options)

    def get_cwd(self) -> Any:
        parsed = self._call("getCwd", {})
        if isinstance(parsed, str):
            return parsed
        return _awaitable_value(parsed.get("cwd", "") if isinstance(parsed, Mapping) else "")

    getCwd = get_cwd

    def get_session_dir(self) -> Any:
        parsed = self._call("getSessionDir", {})
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping):
            return _awaitable_value(_first_not_none(parsed, "sessionDir", "session_dir", "dir") or "")
        return _awaitable_value("")

    getSessionDir = get_session_dir

    def get_session_id(self) -> Any:
        parsed = self._call("getSessionId", {})
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping):
            return _awaitable_value(_first_not_none(parsed, "sessionId", "session_id", "id") or "")
        return _awaitable_value("")

    getSessionId = get_session_id

    def get_session_file(self) -> Any:
        parsed = self._call("getSessionFile", {})
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping):
            return _awaitable_value(_first_not_none(parsed, "sessionFile", "session_file") or "")
        return _awaitable_value("")

    getSessionFile = get_session_file

    def get_session_name(self) -> Any:
        parsed = self._call("getSessionName", {})
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping):
            return _awaitable_value(_first_not_none(parsed, "sessionName", "session_name", "name") or "")
        return _awaitable_value("")

    getSessionName = get_session_name

    def get_header(self) -> Any:
        return self._call("getHeader", {})

    getHeader = get_header

    def get_entries(self) -> Any:
        parsed = self._call("getEntries", {})
        if isinstance(parsed, (list, tuple)):
            return _awaitable_value(list(parsed))
        if isinstance(parsed, Mapping) and isinstance(parsed.get("entries"), (list, tuple)):
            return _awaitable_value(list(parsed["entries"]))
        return _awaitable_value([])

    getEntries = get_entries

    def get_entry(self, entry_id: Any) -> Any:
        parsed = self._call("getEntry", {"id": _string_or_empty(entry_id)})
        if parsed is None:
            return None
        return parsed

    getEntry = get_entry

    def get_branch(self, leaf: Any = None) -> Any:
        payload = {} if leaf is None else {"leaf": _string_or_empty(leaf)}
        parsed = self._call("getBranch", payload)
        if isinstance(parsed, (list, tuple)):
            return _awaitable_value(list(parsed))
        if isinstance(parsed, Mapping) and isinstance(parsed.get("entries"), (list, tuple)):
            return _awaitable_value(list(parsed["entries"]))
        return _awaitable_value([])

    getBranch = get_branch

    def get_tree(self) -> Any:
        return self._call("getTree", {})

    getTree = get_tree

    def get_leaf_id(self) -> Any:
        parsed = self._call("getLeafId", {})
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, Mapping):
            return _awaitable_value(_first_not_none(parsed, "leafId", "leaf") or "")
        return _awaitable_value("")

    getLeafId = get_leaf_id

    def get_leaf_entry(self) -> Any:
        parsed = self._call("getLeafEntry", {})
        if parsed is None:
            return None
        return parsed

    getLeafEntry = get_leaf_entry

    def get_label(self, target: Any = None) -> Any:
        payload = {} if target is None else {"target": _string_or_empty(target)}
        parsed = self._call("getLabel", payload)
        if isinstance(parsed, (list, tuple)):
            return _awaitable_value(list(parsed))
        if isinstance(parsed, Mapping) and isinstance(parsed.get("labels"), (list, tuple)):
            return _awaitable_value(list(parsed["labels"]))
        return _awaitable_value([])

    getLabel = get_label

    def build_context_entries(self) -> Any:
        parsed = self._call("buildContextEntries", {})
        if isinstance(parsed, (list, tuple)):
            return _awaitable_value(list(parsed))
        if isinstance(parsed, Mapping) and isinstance(parsed.get("entries"), (list, tuple)):
            return _awaitable_value(list(parsed["entries"]))
        return _awaitable_value([])

    buildContextEntries = build_context_entries

    def build_session_projection(self) -> Any:
        return self._call("buildSessionProjection", {})

    buildSessionProjection = build_session_projection

    def get_session_state(self) -> Any:
        return self._call("state", {})

    getSessionState = get_session_state
    state = get_session_state

    def is_idle(self) -> bool:
        try:
            parsed = self._call("isIdle", {})
            idle = parsed if isinstance(parsed, bool) else bool(
                parsed.get("isIdle", parsed.get("idle")) if isinstance(parsed, Mapping) else parsed
            )
            self._ctx._is_idle = idle
            return idle
        except Exception:
            return self._ctx._is_idle

    isIdle = is_idle

    def has_pending_messages(self) -> bool:
        try:
            parsed = self._call("hasPendingMessages", {})
            pending = parsed if isinstance(parsed, bool) else bool(
                parsed.get("hasPendingMessages", parsed.get("pending")) if isinstance(parsed, Mapping) else parsed
            )
            self._ctx._has_pending_messages = pending
            return pending
        except Exception:
            return self._ctx._has_pending_messages

    hasPendingMessages = has_pending_messages

    def get_context_usage(self) -> Any:
        try:
            parsed = self._call("getContextUsage", {})
            return parsed if isinstance(parsed, Mapping) else _awaitable_value({})
        except Exception:
            return _awaitable_value({})

    getContextUsage = get_context_usage

    def get_system_prompt(self) -> Any:
        try:
            parsed = self._call("getSystemPrompt", {})
            if isinstance(parsed, str):
                return parsed
            if isinstance(parsed, Mapping) and isinstance(parsed.get("systemPrompt"), str):
                return parsed["systemPrompt"]
            return ""
        except Exception:
            return ""

    getSystemPrompt = get_system_prompt

    def get_system_prompt_options(self) -> Any:
        try:
            parsed = self._call("getSystemPromptOptions", {})
            return parsed if isinstance(parsed, Mapping) else _awaitable_value({})
        except Exception:
            return _awaitable_value({})

    getSystemPromptOptions = get_system_prompt_options

    def wait_for_idle(self, options: Any = None) -> Any:
        timeout = options if isinstance(options, (int, float)) and not isinstance(options, bool) else None
        if isinstance(options, Mapping):
            timeout = _first_not_none(options, "timeout_ms", "timeout")
        payload: dict[str, Any] = {}
        if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and math.isfinite(timeout) and timeout >= 0:
            payload["timeout_ms"] = min(int(math.floor(timeout)), MAX_ACTION_WAIT_MS)
        call_options = _callback_timeout_option({"timeout_ms": payload["timeout_ms"]}) if "timeout_ms" in payload else None
        try:
            parsed = self._call("waitForIdle", payload, call_options)
            if isinstance(parsed, Mapping):
                if isinstance(parsed.get("isIdle"), bool):
                    self._ctx._is_idle = parsed["isIdle"]
                return parsed
            return _awaitable_value({"isIdle": self._ctx._is_idle, "waitedMs": 0})
        except Exception:
            return _awaitable_value({"isIdle": self._ctx._is_idle, "waitedMs": 0})

    waitForIdle = wait_for_idle

    def get_mcp_servers(self) -> Any:
        return self._call("getMcpServers", {})

    getMcpServers = get_mcp_servers


class _ModelRegistry:
    def __init__(self, context: "ExtensionContext") -> None:
        self._ctx = context
        self._session = context._session

    def _update_context(self, parsed: Any) -> None:
        if not isinstance(parsed, Mapping):
            return
        if isinstance(parsed.get("provider"), str):
            self._ctx.provider = parsed["provider"]
        if isinstance(parsed.get("model"), str):
            self._ctx.model = parsed["model"]
        if isinstance(parsed.get("thinking"), str):
            self._ctx.thinking_level = parsed["thinking"]
        if isinstance(parsed.get("mode"), str):
            self._ctx.mode = parsed["mode"]

    def get_model(self) -> Any:
        try:
            parsed = _callback_json(self._session, "model", "getModel", {})
            self._update_context(parsed)
            return parsed
        except Exception as error:
            return _awaitable_value({
                "ok": False, "error": _error_message(error),
                "provider": self._ctx.provider, "model": self._ctx.model,
                "thinking": self._ctx.thinking_level, "mode": self._ctx.mode,
            })

    getModel = get_model

    def get_provider(self, provider: Any = None) -> Any:
        payload = {"provider": provider} if isinstance(provider, str) and provider else {}
        try:
            return _callback_json(self._session, "model", "getProvider", payload)
        except Exception as error:
            return _awaitable_value({
                "ok": False, "error": _error_message(error),
                "provider": self._ctx.provider, "model": self._ctx.model,
                "configured": bool(self._ctx.provider),
            })

    getProvider = get_provider

    def get_thinking_level(self) -> Any:
        try:
            parsed = _callback_json(self._session, "model", "getThinkingLevel", {})
            if isinstance(parsed, str):
                level = parsed
            elif isinstance(parsed, Mapping):
                level = parsed.get("thinking") or parsed.get("level") or ""
            else:
                level = ""
            if isinstance(level, str) and len(level) > 0:
                self._ctx.thinking_level = level
            return level if isinstance(level, str) else ""
        except Exception:
            return self._ctx.thinking_level

    getThinkingLevel = get_thinking_level

    def get_scoped_models(self) -> Any:
        try:
            parsed = _callback_json(self._session, "model", "getScopedModels", {})
            if isinstance(parsed, (list, tuple)):
                models = list(parsed)
            elif isinstance(parsed, Mapping) and isinstance(parsed.get("models"), (list, tuple)):
                models = list(parsed["models"])
            elif isinstance(parsed, Mapping) and isinstance(parsed.get("scopedModels"), (list, tuple)):
                models = list(parsed["scopedModels"])
            else:
                models = []
            self._ctx.scoped_models = models
            return _awaitable_value(models)
        except Exception:
            return _awaitable_value(list(self._ctx.scoped_models))

    getScopedModels = get_scoped_models

    def get_provider_auth(self, provider: Any = None) -> Any:
        payload = {"provider": provider} if isinstance(provider, str) and provider else {}
        try:
            return _callback_json(self._session, "model", "getProviderAuth", payload)
        except Exception as error:
            return _awaitable_value({
                "provider": provider if isinstance(provider, str) else self._ctx.provider,
                "methods": [], "configured": False, "error": _error_message(error),
            })

    getProviderAuth = get_provider_auth

    def _request(self, operation: str, *args: Any) -> Any:
        payload = _model_request_payload(args)
        model_value = payload.get("model")
        if isinstance(model_value, str):
            model_id = model_value
        elif isinstance(model_value, Mapping):
            model_id = model_value.get("id") or model_value.get("name") or ""
        else:
            model_id = ""
        try:
            response = self._session.callback("model", operation, payload)
            if not response.ok:
                return _awaitable_value({
                    "ok": False, "error": response.error or f"model/{operation} failed",
                    "provider": self._ctx.provider, "model": model_id,
                })
            parsed = _parse_json_or(response.payload, _MISSING)
            return _awaitable_value(response.payload if parsed is _MISSING else parsed)
        except Exception as error:
            return _awaitable_value({
                "ok": False, "error": _error_message(error),
                "provider": self._ctx.provider, "model": model_id,
            })

    def stream_simple(self, *args: Any) -> Any:
        return self._request("stream", *args)

    streamSimple = stream_simple

    def complete(self, *args: Any) -> Any:
        return self._request("complete", *args)

    def stream(self, *args: Any) -> Any:
        return self._request("stream", *args)


class _ToolsContext:
    def __init__(self, context: "ExtensionContext") -> None:
        self._ctx = context

    def __call__(self) -> Any:
        return self._ctx.get_all_tools()

    def list(self) -> Any:
        return self._ctx.get_all_tools()

    def get_tools(self) -> Any:
        return self._ctx.get_all_tools()

    getTools = get_tools
    get_all = get_tools
    getAll = get_tools

    def get_active(self) -> Any:
        return self._ctx.get_active_tools()

    getActive = get_active
    getActiveTools = get_active

    def execute(self, name: Any, args: Any = None, options: Any = None) -> Any:
        return self._ctx.execute_tool(name, args, options)

    def set_active(self, active: Any, inactive: Any = None, options: Any = None) -> Any:
        return self._ctx.set_active_tools(active, inactive, options)

    setActive = set_active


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
        self.mode = ""
        self.has_ui = False
        self.provider = ""
        self.model = ""
        self.thinking_level = ""
        self.scoped_models: list = []
        self._abort_signal = _create_abort_signal()
        self.signal = self._abort_signal
        self._is_idle = True
        self._has_pending_messages = False
        self.ui = _UiNamespace(self)
        self.events = _ContextEvents(extension, session)
        self.action = ActionContext(session)
        self.registry = _RegistryNamespace(self)
        self._session_manager = _SessionManager(self)
        self._model_registry = _ModelRegistry(self)
        self.tools = _ToolsContext(self)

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

    @property
    def hasUI(self) -> bool:
        return self.has_ui

    @hasUI.setter
    def hasUI(self, value: bool) -> None:
        self.has_ui = bool(value)

    @property
    def thinkingLevel(self) -> str:
        return self.thinking_level

    @thinkingLevel.setter
    def thinkingLevel(self, value: str) -> None:
        self.thinking_level = value if isinstance(value, str) else ""

    @property
    def scopedModels(self) -> list:
        return self.scoped_models

    @scopedModels.setter
    def scopedModels(self, value: Any) -> None:
        self.scoped_models = list(value) if isinstance(value, (list, tuple)) else []

    @property
    def session_manager(self) -> _SessionManager:
        return self._session_manager

    sessionManager = session_manager

    @property
    def model_registry(self) -> _ModelRegistry:
        return self._model_registry

    modelRegistry = model_registry

    @property
    def is_project_trusted(self) -> _CallableBool:
        return _CallableBool(self.project_trusted, self._query_project_trusted)

    def _query_project_trusted(self) -> bool:
        try:
            parsed = _callback_json(self._session, "context", "isProjectTrusted", {})
            if isinstance(parsed, bool):
                trusted = parsed
            elif isinstance(parsed, Mapping):
                trusted = bool(_first_not_none(parsed, "projectTrusted", "project_trusted"))
            else:
                trusted = bool(parsed)
            self.project_trusted = trusted
            return trusted
        except Exception:
            return self.project_trusted

    def isProjectTrusted(self) -> bool:
        return self._query_project_trusted()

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
        if isinstance(parsed.get("mode"), str):
            self.mode = parsed["mode"]
        if isinstance(parsed.get("project_trusted"), bool):
            self.project_trusted = parsed["project_trusted"]
        if isinstance(parsed.get("projectTrusted"), bool):
            self.project_trusted = parsed["projectTrusted"]
        if isinstance(parsed.get("hasUI"), bool):
            self.has_ui = parsed["hasUI"]
        elif isinstance(parsed.get("has_ui"), bool):
            self.has_ui = parsed["has_ui"]
        if isinstance(parsed.get("provider"), str):
            self.provider = parsed["provider"]
        if isinstance(parsed.get("model"), str):
            self.model = parsed["model"]
        if isinstance(parsed.get("thinking"), str):
            self.thinking_level = parsed["thinking"]
        if isinstance(parsed.get("scopedModels"), (list, tuple)):
            self.scoped_models = list(parsed["scopedModels"])
        elif isinstance(parsed.get("scopedModelsJson"), str):
            scoped = _parse_json_or(parsed["scopedModelsJson"], None)
            if isinstance(scoped, (list, tuple)):
                self.scoped_models = list(scoped)
        if isinstance(parsed.get("isIdle"), bool):
            self._is_idle = parsed["isIdle"]
        if isinstance(parsed.get("hasPendingMessages"), bool):
            self._has_pending_messages = parsed["hasPendingMessages"]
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

    def is_idle(self) -> bool:
        try:
            parsed = _callback_json(self._session, "session", "isIdle", {})
            idle = parsed if isinstance(parsed, bool) else bool(
                parsed.get("isIdle", parsed.get("idle")) if isinstance(parsed, Mapping) else parsed
            )
            self._is_idle = idle
            return idle
        except Exception:
            return self._is_idle

    isIdle = is_idle

    def abort(self, options: Any = None) -> Any:
        payload = dict(options) if isinstance(options, Mapping) else {}
        return _extension_action_invoke(self._extension, "session.abort", payload)

    def has_pending_messages(self) -> bool:
        try:
            parsed = _callback_json(self._session, "session", "hasPendingMessages", {})
            pending = parsed if isinstance(parsed, bool) else bool(
                parsed.get("hasPendingMessages", parsed.get("pending")) if isinstance(parsed, Mapping) else parsed
            )
            self._has_pending_messages = pending
            return pending
        except Exception:
            return self._has_pending_messages

    hasPendingMessages = has_pending_messages

    def shutdown(self, options: Any = None) -> Any:
        payload: dict[str, Any] = {}
        if isinstance(options, str):
            payload["reason"] = options
        elif isinstance(options, Mapping):
            if isinstance(options.get("reason"), str):
                payload["reason"] = options["reason"]
            payload.update(_wait_payload_from(options))
        return _extension_action_invoke(self._extension, "session.shutdown", payload)

    def get_context_usage(self) -> Any:
        try:
            parsed = _callback_json(self._session, "session", "getContextUsage", {})
            return parsed if isinstance(parsed, Mapping) else _awaitable_value({})
        except Exception:
            return _awaitable_value({})

    getContextUsage = get_context_usage

    def compact(self, options: Any = None) -> Any:
        payload: dict[str, Any] = {}
        if isinstance(options, str):
            payload["instructions"] = options
        elif isinstance(options, Mapping):
            payload = dict(options)
        return _extension_action_invoke(self._extension, "session.compact", payload)

    def get_system_prompt(self) -> Any:
        try:
            parsed = _callback_json(self._session, "session", "getSystemPrompt", {})
            if isinstance(parsed, str):
                return parsed
            if isinstance(parsed, Mapping) and isinstance(parsed.get("systemPrompt"), str):
                return parsed["systemPrompt"]
            return ""
        except Exception:
            return ""

    getSystemPrompt = get_system_prompt

    def get_system_prompt_options(self) -> Any:
        try:
            parsed = _callback_json(self._session, "session", "getSystemPromptOptions", {})
            return parsed if isinstance(parsed, Mapping) else _awaitable_value({})
        except Exception:
            return _awaitable_value({})

    getSystemPromptOptions = get_system_prompt_options

    def wait_for_idle(self, options: Any = None) -> Any:
        return self._session_manager.wait_for_idle(options)

    waitForIdle = wait_for_idle

    def new_session(self, options: Any = None) -> Any:
        if isinstance(options, str):
            payload = {"name": options}
        elif isinstance(options, Mapping):
            payload = dict(options)
        else:
            payload = {}
        return _extension_action_invoke(self._extension, "session.new", payload)

    newSession = new_session

    def fork(self, entry_id: Any = None, options: Any = None) -> Any:
        opts = dict(options) if isinstance(options, Mapping) else {}
        if isinstance(entry_id, Mapping) and not opts:
            payload = dict(entry_id)
        else:
            payload = {"entry": _string_or_empty(entry_id), **opts}
        return _extension_action_invoke(self._extension, "session.fork", payload)

    def navigate_tree(self, target_id: Any = None, options: Any = None) -> Any:
        opts = dict(options) if isinstance(options, Mapping) else {}
        if isinstance(target_id, Mapping) and not opts:
            payload = dict(target_id)
        else:
            payload = {"target": _string_or_empty(target_id), **opts}
        return _extension_action_invoke(self._extension, "session.navigateTree", payload)

    navigateTree = navigate_tree

    def switch_session(self, session_path: Any = None, options: Any = None) -> Any:
        opts = dict(options) if isinstance(options, Mapping) else {}
        if isinstance(session_path, Mapping) and not opts:
            payload = dict(session_path)
        else:
            payload = {"path": _string_or_empty(session_path), **opts}
        return _extension_action_invoke(self._extension, "session.switch", payload)

    switchSession = switch_session

    def reload(self, options: Any = None) -> Any:
        payload = dict(options) if isinstance(options, Mapping) else {}
        return _extension_action_invoke(self._extension, "session.reload", payload)

    def execute_tool(self, name: Any, args: Any = None, options: Any = None) -> Any:
        tool_name = name if isinstance(name, str) and len(name) > 0 else ""
        if len(tool_name) == 0:
            return _awaitable_value({"content": [{"type": "text", "text": "invalid tool name"}], "isError": True})
        opts = options if isinstance(options, Mapping) else {}
        signal = opts.get("signal")
        if signal is not None and getattr(signal, "aborted", False):
            return _awaitable_value({"content": [{"type": "text", "text": "aborted"}], "isError": True})
        payload: dict[str, Any] = {
            "tool": tool_name,
            "arguments": dict(args) if isinstance(args, Mapping) else {},
        }
        parent = _first_not_none(opts, "parent_call_id", "parentCallId")
        if isinstance(parent, str) and len(parent) > 0:
            payload["parent_call_id"] = parent
        timeout = _first_not_none(opts, "timeout_ms", "timeoutMs")
        if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and math.isfinite(timeout) and timeout > 0:
            payload["timeout_ms"] = max(1, min(60000, int(math.floor(timeout))))
        listener = _first_not_none(opts, "onUpdate", "on_update")
        if not callable(listener):
            listener = None
        listeners = None
        if listener is not None:
            listeners = self._session.tool_update_listeners.setdefault(tool_name, set())
            listeners.add(listener)
        try:
            call_options = _callback_timeout_option({"timeout_ms": payload["timeout_ms"]}) if "timeout_ms" in payload else None
            response = self._session.callback("tools", "execute", payload, call_options)
            if signal is not None and getattr(signal, "aborted", False):
                return _awaitable_value({"content": [{"type": "text", "text": "aborted"}], "isError": True})
            if not response.ok:
                return _awaitable_value({
                    "content": [{"type": "text", "text": response.error or "tool execution failed"}],
                    "isError": True,
                })
            parsed = _parse_json_or(response.payload, _MISSING)
            if parsed is _MISSING:
                return _awaitable_value(_normalize_tool_result(response.payload, allow_host_meta=True))
            return _awaitable_value(_normalize_tool_result(parsed, allow_host_meta=True))
        except Exception as error:
            return _awaitable_value({"content": [{"type": "text", "text": _error_message(error)}], "isError": True})
        finally:
            if listener is not None and listeners is not None:
                listeners.discard(listener)
                if not listeners:
                    self._session.tool_update_listeners.pop(tool_name, None)

    executeTool = execute_tool

    def get_settings(self) -> Any:
        return self._extension.get_settings()

    getSettings = get_settings

    def get_mcp_servers(self) -> Any:
        return self._extension.get_mcp_servers()

    getMcpServers = get_mcp_servers

    def send_message(self, message: Any, options: Any = None) -> Any:
        return self._extension.send_message(message, options)

    sendMessage = send_message

    def send_user_message(self, content: Any, options: Any = None) -> Any:
        return self._extension.send_user_message(content, options)

    sendUserMessage = send_user_message

    def append_entry(self, custom_type: Any, data: Any = None) -> Any:
        return self._extension.append_entry(custom_type, data)

    appendEntry = append_entry

    def append_usage(self, record: Any = None) -> Any:
        return self._extension.append_usage(record)

    appendUsage = append_usage

    def set_session_name(self, name: Any, options: Any = None) -> Any:
        return self._extension.set_session_name(name, options)

    setSessionName = set_session_name

    def get_session_name(self) -> Any:
        return self._extension.get_session_name()

    getSessionName = get_session_name

    def set_label(self, entry_id: Any, label: Any = None, options: Any = None) -> Any:
        return self._extension.set_label(entry_id, label, options)

    setLabel = set_label

    def exec(self, command: Any, args: Any = None, options: Any = None) -> Any:
        return self._extension.exec(command, args, options)

    def set_model(self, model: Any, options: Any = None) -> Any:
        return self._extension.set_model(model, options)

    setModel = set_model

    def get_thinking_level(self) -> Any:
        return self._extension.get_thinking_level()

    getThinkingLevel = get_thinking_level

    def set_thinking_level(self, level: Any, options: Any = None) -> Any:
        return self._extension.set_thinking_level(level, options)

    setThinkingLevel = set_thinking_level

    def get_active_tools(self) -> Any:
        return self._extension.get_active_tools()

    getActiveTools = get_active_tools

    def get_all_tools(self) -> Any:
        return self._extension.get_all_tools()

    get_all_tools_alias = get_all_tools
    getTools = get_all_tools
    getAllTools = get_all_tools

    def set_active_tools(self, active: Any, inactive: Any = None, options: Any = None) -> Any:
        return self._extension.set_active_tools(active, inactive, options)

    setActiveTools = set_active_tools

    def get_commands(self) -> list[dict]:
        return self._extension.get_commands()

    getCommands = get_commands

    def register_tool_renderer(self, resolver: Any) -> Any:
        return self._extension.register_tool_renderer(resolver)

    registerToolRenderer = register_tool_renderer

    def register_virtual_model(self, definition: Any, maybe: Any = None) -> Any:
        return self._extension.register_virtual_model(definition, maybe)

    registerVirtualModel = register_virtual_model

    def unregister_virtual_model(self, definition: Any, maybe: Any = None) -> bool:
        return self._extension.unregister_virtual_model(definition, maybe)

    unregisterVirtualModel = unregister_virtual_model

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
        self.tool_update_listeners: dict[str, set] = {}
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
        _abort_context_signal(self.context, RuntimeError("extension session stopped"))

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
            _abort_context_signal(self.context, RuntimeError("extension input closed"))

    def _fail(self, error: BaseException) -> None:
        self.fail_error = error
        self.closed = True
        _abort_context_signal(self.context, error)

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

    def callback(self, capability: str, operation: str, payload: Any = None, options: Any = None) -> CallbackResponse:
        if self.closed:
            raise RuntimeError("extension session is closed")
        timeout_ms = self.callback_timeout_ms
        if isinstance(options, Mapping):
            override = _first_not_none(options, "timeoutMs", "timeout_ms")
            if isinstance(override, (int, float)) and not isinstance(override, bool) and override > 0:
                timeout_ms = int(override)
        elif isinstance(options, (int, float)) and not isinstance(options, bool) and options > 0:
            timeout_ms = int(options)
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
        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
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
                    if message.get("capability") == "tools" and message.get("operation") == "update":
                        try:
                            result = self._dispatch(message)
                            self._send_dispatch_result(request_version, request_id, result)
                        except Exception as error:  # noqa: BLE001
                            self._send_response(request_version, request_id, False, "", str(error))
                    else:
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
            if result is _RESPONSE_HANDLED:
                return
            self._send_dispatch_result(request_version, message_id, result)
        except Exception as error:  # noqa: BLE001 - convert handler failures to responses
            self._send_response(request_version, message_id, False, "", str(error))

    def _send_dispatch_result(self, request_version: int, message_id: int, result: Any) -> None:
        if result is _RESPONSE_HANDLED:
            return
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
                return [_tool_descriptor_payload(tool) for tool in self.extension.tools.values()]
            if operation == "call":
                root = _parse_json_or(payload_text, None)
                if not isinstance(root, Mapping):
                    return {"ok": False, "payload": "", "error": "invalid tools/call payload"}
                name = root.get("name")
                if not _is_token(name):
                    return {"ok": False, "payload": "", "error": "unknown tool"}
                tool = _find_extension_tool(self.extension, name)
                if tool is None:
                    return {"ok": False, "payload": "", "error": "unknown tool"}
                handler = _first_not_none(tool, "execute", "handler", "run", "call")
                if not callable(handler):
                    return {"ok": False, "payload": "", "error": "tool is not executable"}
                arguments = root.get("arguments")
                args = dict(arguments) if isinstance(arguments, Mapping) else {}
                tool_call_id = root.get("toolCallId")
                if not isinstance(tool_call_id, str):
                    tool_call_id = root.get("id")
                if not isinstance(tool_call_id, str):
                    tool_call_id = root.get("callId")
                if not isinstance(tool_call_id, str):
                    tool_call_id = root.get("tool_call_id")
                if not isinstance(tool_call_id, str):
                    tool_call_id = str(message.get("id", ""))
                signal = self.context.signal

                def on_update(update: Any) -> None:
                    try:
                        self.callback(
                            "tools", "update",
                            {"tool": name, "result": _normalize_tool_result(update)},
                        )
                    except Exception:
                        pass

                use_new_signature = (
                    _required_positional_count(handler) >= 4
                    or tool.get("executeSignature") in ("v2", "new")
                    or tool.get("signature") in ("v2", "new")
                )
                try:
                    if use_new_signature:
                        result = _resolve_result(
                            _invoke_handler(handler, tool_call_id, args, signal, on_update, self.context)
                        )
                    else:
                        result = _resolve_result(_invoke_handler(
                            handler,
                            args,
                            self.context,
                            {
                                "name": name,
                                "requestId": message.get("id"),
                                "toolCallId": tool_call_id,
                                "signal": signal,
                                "onUpdate": on_update,
                            },
                        ))
                except Exception as error:  # noqa: BLE001 - tool failures become results
                    result = {
                        "content": [{"type": "text", "text": _error_message(error)}],
                        "isError": True,
                    }
                return _normalize_tool_result(result)
            if operation == "prepare_arguments":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                tool_name = root["tool"] if isinstance(root.get("tool"), str) else (
                    root["name"] if isinstance(root.get("name"), str) else ""
                )
                original = root.get("arguments")
                original = dict(original) if isinstance(original, Mapping) else {}
                tool = _find_extension_tool(self.extension, tool_name)
                handler = _first_not_none(tool, "prepareArguments", "prepare_arguments") if tool else None
                if tool is None or not callable(handler):
                    return {"arguments": original}
                prepared = _resolve_result(_invoke_handler(handler, original, self.context, {"name": tool["name"], "tool": tool}))
                if isinstance(prepared, str):
                    parsed_prepared = _parse_json_or(prepared, _MISSING)
                    if parsed_prepared is _MISSING:
                        raise RuntimeError("prepared arguments are invalid")
                    prepared = parsed_prepared
                if prepared is None:
                    prepared = original
                if not isinstance(prepared, Mapping):
                    raise RuntimeError("prepared arguments must be an object")
                return {"arguments": dict(prepared)}
            if operation == "prepare_loadout":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                tool_name = root["tool"] if isinstance(root.get("tool"), str) else (
                    root["name"] if isinstance(root.get("name"), str) else ""
                )
                loadout = root.get("loadout") if root.get("loadout") is not None else {}
                tool = _find_extension_tool(self.extension, tool_name)
                handler = _first_not_none(tool, "prepareLoadout", "prepare_loadout") if tool else None
                if tool is None or not callable(handler):
                    return {"descriptions": {}, "hiddenDeclarations": []}
                result = _resolve_result(_invoke_handler(handler, loadout, self.context, {"name": tool["name"], "tool": tool}))
                if result is None:
                    return {"descriptions": {}, "hiddenDeclarations": []}
                if isinstance(result, str):
                    return {"descriptions": {tool["name"]: result}, "hiddenDeclarations": []}
                if isinstance(result, Mapping):
                    descriptions = _first_not_none(result, "descriptions", "descriptionsByTool")
                    hidden = _first_not_none(result, "hiddenDeclarations", "hidden_declarations")
                    return {
                        "descriptions": dict(descriptions) if isinstance(descriptions, Mapping) else {},
                        "hiddenDeclarations": list(hidden) if isinstance(hidden, (list, tuple)) else [],
                    }
                return {"descriptions": {}, "hiddenDeclarations": []}
            if operation == "reaches_tools":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                tool_name = root["tool"] if isinstance(root.get("tool"), str) else (
                    root["name"] if isinstance(root.get("name"), str) else ""
                )
                tool_input = root.get("input")
                tool = _find_extension_tool(self.extension, tool_name)
                reaches: Any = None
                if tool is not None:
                    handler = _first_not_none(tool, "reachesTools", "reaches_tools")
                    if callable(handler):
                        reaches = _resolve_result(_invoke_handler(handler, tool_input, self.context, {"name": tool["name"], "tool": tool}))
                    elif handler == "all":
                        reaches = "all"
                    elif isinstance(handler, (list, tuple)):
                        reaches = list(handler)
                    elif tool.get("reachesToolsAll") is True or tool.get("reaches_tools_all") is True:
                        reaches = "all"
                    elif tool.get("reaches") == "all" or tool.get("reachesTools") == "all" or tool.get("reaches_tools") == "all":
                        reaches = "all"
                if reaches == "all" or reaches is True:
                    return {"reaches": "all"}
                if isinstance(reaches, (list, tuple)):
                    return {"reaches": [item for item in reaches if isinstance(item, str)]}
                return {"reaches": []}
            if operation == "direct_call_error":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                tool_name = root["tool"] if isinstance(root.get("tool"), str) else (
                    root["name"] if isinstance(root.get("name"), str) else ""
                )
                call_name = root["name"] if isinstance(root.get("name"), str) else (
                    root["callName"] if isinstance(root.get("callName"), str) else ""
                )
                loadout = root.get("loadout") if root.get("loadout") is not None else {}
                tool = _find_extension_tool(self.extension, tool_name)
                handler = _first_not_none(tool, "directCallError", "direct_call_error") if tool else None
                if not callable(handler):
                    return {}
                result = _resolve_result(_invoke_handler(
                    handler, call_name, loadout, self.context,
                    {"name": tool["name"], "tool": tool, "payload": root},
                ))
                if isinstance(result, str):
                    return {"error": result} if len(result) > 0 else {}
                if isinstance(result, Mapping):
                    message_text = _first_not_none(result, "error", "message")
                    if isinstance(message_text, str) and len(message_text) > 0:
                        return {"error": message_text}
                    return dict(result) if len(result) > 0 else {}
                if result is True:
                    return {"error": "direct call is not allowed"}
                return {}
            if operation == "update":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                tool_name = root["tool"] if isinstance(root.get("tool"), str) else (
                    root["name"] if isinstance(root.get("name"), str) else ""
                )
                update = root["result"] if "result" in root else (root["update"] if "update" in root else root)
                listeners = self.tool_update_listeners.get(tool_name)
                if listeners:
                    for listener in list(listeners):
                        try:
                            _resolve_result(_invoke_handler(listener, update, root))
                        except Exception:
                            pass
                return {"ok": True}
            return {"ok": False, "payload": "", "error": "unsupported tools operation"}

        if capability == "commands":
            if operation == "list":
                return [_command_descriptor_payload(command) for command in self.extension.command_list]
            if operation == "call":
                root = _parse_json_or(payload_text, None)
                if not isinstance(root, Mapping):
                    return {"ok": False, "payload": "", "error": "invalid commands/call payload"}
                name = root.get("name")
                if not isinstance(name, str) or len(name) == 0:
                    return {"ok": False, "payload": "", "error": "unknown command"}
                command = _find_extension_command(self.extension, name)
                if command is None:
                    return {"ok": False, "payload": "", "error": "unknown command"}
                handler = _first_not_none(command, "handler", "execute", "run")
                if not callable(handler):
                    return {"ok": False, "payload": "", "error": "command is not executable"}
                raw_arguments = root.get("arguments")
                arguments = raw_arguments if isinstance(raw_arguments, str) else _string_or_empty(raw_arguments)
                meta = {"name": command.get("name") or name, "requestId": message.get("id")}
                result = _resolve_result(_invoke_handler(handler, arguments, self.context, meta))
                return _normalize_command_result(result)
            if operation in ("argument_completions", "argumentCompletions", "getArgumentCompletions", "completions", "complete"):
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                name = root["name"] if isinstance(root.get("name"), str) else (
                    root["command"] if isinstance(root.get("command"), str) else ""
                )
                command = _find_extension_command(self.extension, name)
                if command is None:
                    return {"items": [], "completions": []}
                arguments = ""
                for key in ("arguments", "args", "prefix", "text"):
                    if isinstance(root.get(key), str):
                        arguments = root[key]
                        break
                handler = _first_not_none(command, "getArgumentCompletions", "get_argument_completions")
                result: Any = None
                if callable(handler):
                    result = _resolve_result(_invoke_handler(handler, arguments, self.context, root))
                elif isinstance(command.get("completions"), list):
                    prefix = arguments.strip().lower()
                    result = [
                        item for item in command["completions"]
                        if isinstance(item, str) and (len(prefix) == 0 or item.lower().startswith(prefix))
                    ]
                items: list = []
                if isinstance(result, (list, tuple)):
                    items = list(result)
                elif isinstance(result, str):
                    items = [result]
                elif isinstance(result, Mapping):
                    if isinstance(result.get("items"), (list, tuple)):
                        items = list(result["items"])
                    elif isinstance(result.get("completions"), (list, tuple)):
                        items = list(result["completions"])
                return {"items": items, "completions": items}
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
            if operation in ("models", "list", "refresh"):
                return _build_providers_document(self.extension, self.context)
            if operation == "auth":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                provider_id = _provider_id_from_payload(root)
                auth = _resolve_provider_auth(self.extension, provider_id, self.context)
                if auth is None:
                    raise RuntimeError(f"unknown provider: {provider_id}")
                return auth
            if operation == "login":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                return _run_provider_login(self.extension, self.context, root)
            if operation in ("stream", "complete"):
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                return _stream_provider_response(self, message, self.extension, root, self.context)
            if operation == "unregister":
                root = _parse_json_or(payload_text, {})
                root = root if isinstance(root, Mapping) else {}
                provider_id = _provider_id_from_payload(root)
                if not _is_token(provider_id, 128):
                    raise RuntimeError("invalid provider name")
                self.extension.providers.pop(provider_id, None)
                return {"status": "unregistered", "kind": "provider", "name": provider_id}
            return {"ok": False, "payload": "", "error": "unsupported providers operation"}

        if capability == "mcp":
            if operation in ("servers", "list", "getMcpServers", "get"):
                if operation == "get":
                    root = _parse_json_or(payload_text, {})
                    if isinstance(root, Mapping) and isinstance(root.get("name"), str) and root["name"]:
                        for server in self.extension.mcp_servers:
                            if server.get("name") == root["name"]:
                                return _mcp_declaration_payload(server)
                        return None
                return [_mcp_declaration_payload(server) for server in self.extension.mcp_servers]
            if operation == "register":
                root = _parse_json_or(payload_text, {})
                if not isinstance(root, Mapping):
                    raise RuntimeError("invalid MCP server definition")
                entry = dict(root)
                if not _is_token(entry.get("name"), 128):
                    raise RuntimeError("invalid MCP server name")
                replaced = False
                for index, server in enumerate(self.extension.mcp_servers):
                    if server.get("name") == entry.get("name"):
                        self.extension.mcp_servers[index] = entry
                        replaced = True
                        break
                if not replaced:
                    self.extension.mcp_servers.append(entry)
                return {"status": "registered", "name": entry["name"]}
            if operation == "unregister":
                root = _parse_json_or(payload_text, {})
                name = root if isinstance(root, str) else (
                    root.get("name") if isinstance(root, Mapping) and isinstance(root.get("name"), str) else ""
                )
                if not _is_token(name, 128):
                    raise RuntimeError("invalid MCP server name")
                self.extension.mcp_servers = [
                    server for server in self.extension.mcp_servers if server.get("name") != name
                ]
                return {"status": "unregistered", "name": name}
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
                options = entry.get("options") if isinstance(entry.get("options"), Mapping) else {}
                message_types = _first_not_none(options, "messageTypes", "message_types")
                if isinstance(message_types, (list, tuple)) and len(message_types) > 0:
                    message_type = _first_not_none(payload, "messageType", "message_type", "type", "role")
                    if isinstance(message_type, str) and len(message_type) > 0 and message_type not in message_types:
                        return {"text": input_text}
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
                requested_target = payload.get("target") if isinstance(payload.get("target"), str) else ""
                requested_name = payload.get("name") if isinstance(payload.get("name"), str) else ""
                tool_renderer_requested = (
                    requested_target == "tool" or payload_kind == "tool"
                    or (isinstance(payload.get("tool"), str) and not requested_target)
                )
                if tool_renderer_requested and self.extension.tool_renderers:
                    tool_name = payload.get("tool") if isinstance(payload.get("tool"), str) else requested_name
                    resolved = _resolve_tool_renderer(
                        self.extension, tool_name, payload, self.context, {"kind": kind, "tool": tool_name}
                    )
                    if resolved is not None:
                        if prefetch_request:
                            base = resolved if isinstance(resolved, Mapping) else {}
                            doc = dict(base)
                            doc["version"] = 1
                            doc["kind"] = "renderer"
                            doc["renderer"] = {
                                "target": "tool", "name": tool_name, "capability": "ui",
                                "operation": "render", "extension": self.extension.extension_id or "",
                            }
                            if not _is_token(doc.get("id"), 64):
                                doc["id"] = "rend1"
                            if not isinstance(doc.get("title"), str):
                                doc["title"] = ""
                            if not isinstance(doc.get("text"), str):
                                doc["text"] = ""
                            if not isinstance(doc.get("children"), list):
                                doc["children"] = []
                            return doc
                        return _ensure_ui_document(resolved, kind, payload, self.extension)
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
            if operation == "autocomplete":
                payload = _parse_json_or(payload_text, {})
                payload = payload if isinstance(payload, Mapping) else {}
                result = _dispatch_autocomplete(self.extension, payload, self.context)
                return "null" if result is None else result
            if operation == "applyCompletion":
                payload = _parse_json_or(payload_text, {})
                payload = payload if isinstance(payload, Mapping) else {}
                return _dispatch_apply_completion(self.extension, payload, self.context)
            if operation == "shouldTriggerFileCompletion":
                payload = _parse_json_or(payload_text, {})
                payload = payload if isinstance(payload, Mapping) else {}
                return _dispatch_should_trigger_file_completion(self.extension, payload, self.context)
            if operation == "terminal_input":
                payload = _parse_json_or(payload_text, {})
                payload = payload if isinstance(payload, Mapping) else {}
                data = payload["data"] if isinstance(payload.get("data"), str) else (
                    payload["input"] if isinstance(payload.get("input"), str) else ""
                )
                consume = False
                for handler in list(self.extension.terminal_input_handlers):
                    try:
                        result = _resolve_result(_invoke_handler(handler, data, self.context, {**payload, "data": data}))
                    except Exception:
                        continue
                    if result is True:
                        consume = True
                        break
                    if isinstance(result, Mapping):
                        if result.get("consume") is True:
                            consume = True
                            break
                        if result.get("stop") is True:
                            break
                return {"consume": consume}
            if operation == "custom":
                payload = _parse_json_or(payload_text, {})
                payload = payload if isinstance(payload, Mapping) else {}
                source = payload.get("document") if "document" in payload else payload
                return _normalize_custom_ui_document(source, self.extension, self.context)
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
            if operation in ("events", "poll"):
                self._poll_host_events()
                return {"ok": True}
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
