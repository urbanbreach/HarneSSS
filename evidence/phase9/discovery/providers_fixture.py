#!/usr/bin/python3
"""Deterministic HNS1 provider/model discovery extension fixture."""
import json
import struct
import sys


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def read_exact(size: int):
    buf = b""
    while len(buf) < size:
        chunk = sys.stdin.buffer.read(size - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send(message) -> None:
    payload = json.dumps(message, separators=(",", ":")).encode()
    header = (
        b"HNS1"
        + bytes([1, 0, 0, 0])
        + struct.pack("<Q", len(payload))
        + struct.pack("<I", crc32c(payload))
    )
    sys.stdout.buffer.write(header + payload)
    sys.stdout.buffer.flush()


def catalog(operation: str):
    models = [
        {
            "id": "ext-model",
            "name": "Ext Model",
            "contextWindow": 32000,
            "maxTokens": 4096,
        }
    ]
    if operation == "refresh-models":
        models.append(
            {
                "id": "refreshed-model",
                "name": "Refreshed Model",
                "contextWindow": 64000,
                "maxTokens": 8000,
            }
        )
    return {
        "providers": {
            "extprov": {
                "baseUrl": "http://127.0.0.1:9191/v1",
                "api": "openai-completions",
                "models": models,
            }
        }
    }


while True:
    header = read_exact(20)
    if header is None:
        break
    if header[:4] != b"HNS1":
        sys.exit(2)
    length = struct.unpack("<Q", header[8:16])[0]
    payload = read_exact(length)
    if payload is None:
        sys.exit(2)
    request = json.loads(payload.decode())
    request_id = request.get("id", 0)
    if request.get("operation") == "hello":
        send(
            {
                "version": 1,
                "id": 0,
                "ok": True,
                "payload": json.dumps(["providers"], separators=(",", ":")),
                "error": "",
            }
        )
    elif request.get("capability") == "providers" and request.get("operation") in (
        "models",
        "refresh-models",
    ):
        send(
            {
                "version": 1,
                "id": request_id,
                "ok": True,
                "payload": json.dumps(
                    catalog(request["operation"]), separators=(",", ":")
                ),
                "error": "",
            }
        )
    else:
        send(
            {
                "version": 1,
                "id": request_id,
                "ok": False,
                "payload": "",
                "error": "unsupported model discovery operation",
            }
        )
