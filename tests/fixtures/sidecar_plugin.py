#!/usr/bin/env python3
"""Controllable persistent sidecar for HarneSSS transport tests."""
import json
import os
import struct
import sys
import time

MAX_PAYLOAD = 64 * 1024 * 1024
mode = sys.argv[1] if len(sys.argv) > 1 else "echo"
PROTOCOL_MODES = {"protocol", "flaky", "wrong-id", "wrong-version", "malformed-call", "oversized-call", "stuck-call", "stuck-send", "bad-handshake"}


def crc32c(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def make_frame(payload):
    return b"HNS1" + bytes([1, 0, 0, 0]) + struct.pack("<Q", len(payload)) + struct.pack("<I", crc32c(payload)) + payload


def send_json(row):
    payload = json.dumps(row, separators=(",", ":")).encode()
    sys.stdout.buffer.write(make_frame(payload))
    sys.stdout.buffer.flush()


def read_exact(count):
    chunks = []
    remaining = count
    while remaining:
        chunk = sys.stdin.buffer.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


while True:
    header = read_exact(20)
    if header is None:
        sys.exit(0)
    payload_len = struct.unpack("<Q", header[8:16])[0]
    if payload_len > MAX_PAYLOAD:
        sys.exit(3)
    payload = read_exact(payload_len)
    if payload is None:
        sys.exit(4)
    frame = header + payload

    if mode in PROTOCOL_MODES:
        request = json.loads(payload)
        request_id = request["id"]
        if request["operation"] == "hello":
            version = 2 if mode == "bad-handshake" else 1
            send_json({"version": version, "id": 0, "ok": True,
                       "payload": json.dumps(["echo", "search"], separators=(",", ":")), "error": ""})
            if mode == "stuck-send":
                time.sleep(30)
                sys.exit(0)
            continue
        if mode == "flaky" and not os.path.exists(sys.argv[2]):
            open(sys.argv[2], "w").close()
            sys.exit(7)
        if mode == "stuck-call":
            time.sleep(30)
            sys.exit(0)
        if mode == "malformed-call":
            sys.stdout.buffer.write(make_frame(b"{"))
            sys.stdout.buffer.flush()
            continue
        if mode == "oversized-call":
            response = bytearray(make_frame(b""))
            response[8:16] = struct.pack("<Q", MAX_PAYLOAD + 1)
            sys.stdout.buffer.write(response)
            sys.stdout.buffer.flush()
            continue
        if request["operation"] == "remote-error":
            send_json({"version": 1, "id": request_id, "ok": False, "payload": "", "error": "denied"})
            continue
        if mode == "wrong-id":
            request_id += 1
        version = 2 if mode == "wrong-version" else 1
        send_json({"version": version, "id": request_id, "ok": True,
                   "payload": request["payload"], "error": ""})
        continue

    if mode == "exit":
        sys.exit(7)
    if mode == "stuck":
        time.sleep(30)
        sys.exit(0)
    if mode == "oversized":
        response = bytearray(header)
        response[8:16] = struct.pack("<Q", MAX_PAYLOAD + 1)
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.flush()
        continue
    if mode == "truncated":
        sys.stdout.buffer.write(header + b"xx")
        sys.stdout.buffer.flush()
        sys.exit(0)

    response = bytearray(frame)
    if mode == "bad-magic":
        response[0] ^= 1
    elif mode == "bad-version":
        response[4] ^= 1
    elif mode == "bad-checksum" and payload:
        response[-1] ^= 1

    if mode == "drip":
        for byte in response:
            sys.stdout.buffer.write(bytes([byte]))
            sys.stdout.buffer.flush()
            time.sleep(0.02)
        continue

    if mode == "double":
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.flush()
    elif mode == "partial":
        for byte in response:
            sys.stdout.buffer.write(bytes([byte]))
            sys.stdout.buffer.flush()
    else:
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.flush()
