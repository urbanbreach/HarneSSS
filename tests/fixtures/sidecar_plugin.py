#!/usr/bin/env python3
"""Controllable persistent sidecar for HarneSSS transport tests."""
import struct
import sys
import time

MAX_PAYLOAD = 64 * 1024 * 1024
mode = sys.argv[1] if len(sys.argv) > 1 else "echo"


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
