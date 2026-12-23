#!/usr/bin/python3
"""Minimal self-contained non-web extension for compatibility testing."""
import json
import struct
import sys


def crc32c(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def frame(payload):
    return b"HNS1" + bytes((1, 0, 0, 0)) + struct.pack("<Q", len(payload)) + struct.pack("<I", crc32c(payload)) + payload


def read_exact(count):
    chunks = []
    while count:
        chunk = sys.stdin.buffer.read(count)
        if not chunk:
            return None
        chunks.append(chunk)
        count -= len(chunk)
    return b"".join(chunks)


while True:
    header = read_exact(20)
    if header is None:
        break
    length = struct.unpack("<Q", header[8:16])[0]
    payload = read_exact(length)
    if payload is None:
        break
    request = json.loads(payload)
    if request["operation"] == "hello":
        response = {"version": 1, "id": 0, "ok": True,
                    "payload": json.dumps(["echo"], separators=(",", ":")), "error": ""}
    else:
        response = {"version": 1, "id": request["id"], "ok": True,
                    "payload": request["payload"], "error": ""}
    encoded = json.dumps(response, separators=(",", ":")).encode()
    sys.stdout.buffer.write(frame(encoded))
    sys.stdout.buffer.flush()
