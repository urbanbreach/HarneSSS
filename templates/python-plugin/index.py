#!/usr/bin/env python3
# HarneSSS extension template: dependency-free Python 3 (standard library only,
# no SDK imports) speaking protocol v3 with an API version 3 manifest.
import json
import struct
import sys

CAPABILITIES = ["tools", "commands", "hooks"]
PROTOCOL_V3 = 3
MAX_PAYLOAD = 64 * 1024 * 1024


def crc32c(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def make_frame(payload):
    header = b"HNS1" + bytes([1, 0, 0, 0]) + struct.pack("<Q", len(payload)) + struct.pack("<I", crc32c(payload))
    return header + payload


def send(row):
    sys.stdout.buffer.write(make_frame(json.dumps(row, separators=(",", ":")).encode("utf-8")))
    sys.stdout.buffer.flush()


def respond(request_id, payload, ok=True, error=""):
    send({"version": PROTOCOL_V3, "id": request_id, "ok": ok, "payload": payload, "error": error, "protocol": PROTOCOL_V3})


def echo_tool():
    return {
        "name": "echo_text",
        "label": "Echo Text",
        "description": "Echo text from the Python template plugin",
        "promptSnippet": "Echo text through the template plugin",
        "annotations": {"readOnlyHint": True},
        "exposure": "direct",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1}},
            "required": ["text"],
            "additionalProperties": False,
        },
    }


def parse_payload(text):
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def handle(request):
    if not isinstance(request, dict):
        return
    if isinstance(request.get("kind"), str) and request.get("kind") != "request":
        return
    operation = request.get("operation")
    if not isinstance(operation, str):
        return
    request_id = request.get("id") or 0
    if operation == "hello":
        if request_id != 0:
            respond(0, "", False, "invalid extension handshake")
            return
        send({"version": 1, "id": 0, "ok": True, "payload": json.dumps(CAPABILITIES, separators=(",", ":")), "error": "", "protocol": PROTOCOL_V3})
        return
    capability = request.get("capability")
    if capability == "tools":
        if operation == "list":
            respond(request_id, json.dumps([echo_tool()], separators=(",", ":")))
            return
        if operation == "call":
            root = parse_payload(request.get("payload") or "{}")
            if not root or root.get("name") != "echo_text":
                respond(request_id, "", False, "unknown tool")
                return
            arguments = root.get("arguments")
            if not isinstance(arguments, dict) or not isinstance(arguments.get("text"), str) or not arguments["text"]:
                respond(request_id, "", False, "text is required")
                return
            result = {
                "content": [{"type": "text", "text": "template:" + arguments["text"]}],
                "isError": False,
            }
            respond(request_id, json.dumps(result, separators=(",", ":")))
            return
        respond(request_id, "", False, "unsupported tools operation")
        return
    if capability == "commands":
        if operation != "call":
            respond(request_id, "", False, "unsupported commands operation")
            return
        root = parse_payload(request.get("payload") or "{}")
        if not root or root.get("name") != "echo":
            respond(request_id, "", False, "unknown command")
            return
        arguments = root.get("arguments")
        if not isinstance(arguments, str):
            arguments = ""
        respond(request_id, json.dumps({"action": "prompt", "text": "template prompt: " + arguments}, separators=(",", ":")))
        return
    if capability == "hooks":
        payload = parse_payload(request.get("payload") or "{}")
        if payload and payload.get("text") == "deny":
            respond(request_id, json.dumps({"action": "deny", "reason": "denied by py-plugin-template"}, separators=(",", ":")))
        else:
            respond(request_id, json.dumps({"action": "allow"}, separators=(",", ":")))
        return
    respond(request_id, "", False, "unsupported capability")


def read_exact(count):
    chunks = []
    remaining = count
    while remaining > 0:
        chunk = sys.stdin.buffer.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def main():
    while True:
        header = read_exact(20)
        if header is None:
            return 0
        if header[0:4] != b"HNS1" or header[4] != 1:
            return 2
        length = struct.unpack("<Q", header[8:16])[0]
        if length > MAX_PAYLOAD:
            return 2
        payload = read_exact(length)
        if payload is None:
            return 2
        if crc32c(payload) != struct.unpack("<I", header[16:20])[0]:
            return 2
        try:
            request = json.loads(payload.decode("utf-8"))
        except ValueError:
            return 2
        handle(request)


if __name__ == "__main__":
    sys.exit(main())
