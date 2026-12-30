#!/usr/bin/env python3
"""Minimal deterministic protocol v3 echo sidecar for signed-publisher tests."""
import json
import struct
import sys

CAPABILITIES = ["echo"]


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


def respond(request_id, version, payload="", ok=True, error=""):
    send_json({
        "version": version, "id": request_id, "ok": ok,
        "payload": payload, "error": error, "protocol": version,
    })


def main():
    while True:
        request = read_json()
        if request is None:
            return 0
        if request.get("kind") in ("callback_response", "cancel", "notification", "response", "stream"):
            continue
        request_id = request.get("id", 0)
        version = request.get("version", 3)
        response_version = 3 if version >= 3 else (2 if version >= 2 else 1)
        capability = request.get("capability", "")
        operation = request.get("operation", "")
        payload = request.get("payload", "")
        if operation == "hello":
            send_json({
                "version": 1, "id": 0, "ok": True,
                "payload": json.dumps(CAPABILITIES, separators=(",", ":")),
                "error": "", "protocol": 3,
            })
            continue
        if capability == "echo" and operation == "echo":
            respond(request_id, response_version, payload if isinstance(payload, str) else "")
            continue
        respond(request_id, response_version, "", ok=False, error="unsupported operation")


if __name__ == "__main__":
    sys.exit(main())
