#!/usr/bin/env python3
"""Installed-plugin fixture: answer hello, mark a call, then wait for release or a kill."""
import json
import os
from pathlib import Path
import struct
import sys
import time

MAX_PAYLOAD = 64 * 1024 * 1024
TEST_MARKER = ""
TEST_RELEASE = ""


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
    request = json.loads(payload)
    if request["operation"] == "hello":
        send_json({"version": 1, "id": 0, "ok": True,
                   "payload": json.dumps(["echo"], separators=(",", ":")), "error": ""})
        continue
    marker = TEST_MARKER or os.environ.get("HARNESS_TEST_MARKER", "")
    if marker:
        Path(marker).write_text(request["payload"])
    release = TEST_RELEASE or os.environ.get("HARNESS_TEST_RELEASE", "")
    if release:
        deadline = time.monotonic() + 30
        while not Path(release).exists():
            if time.monotonic() >= deadline:
                sys.exit(9)
            time.sleep(0.01)
    else:
        time.sleep(30)
    send_json({"version": 1, "id": request["id"], "ok": True,
               "payload": request["payload"], "error": ""})
