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

if mode == "crash-marker":
    sys.stderr.buffer.write(b"crash-marker: \x1b[31mboom\x1b[0m\x00\n")
    sys.stderr.buffer.flush()
    sys.exit(7)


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


pair_pending_id = None
pair_payload = ""
cancel_pending_id = None
callback_pending_id = None


def send_v2_response(request_id, payload, ok=True, error=""):
    send_json({"version": 2, "id": request_id, "ok": ok, "payload": payload, "error": error, "protocol": 2})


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

    if mode == "v2":
        message = json.loads(payload)
        kind = message.get("kind", "request")
        if kind == "cancel":
            if cancel_pending_id is not None:
                send_v2_response(cancel_pending_id, "", ok=False, error="cancelled")
                cancel_pending_id = None
            continue
        if kind == "callback_response":
            if callback_pending_id is not None:
                send_v2_response(callback_pending_id, "cb:" + message.get("payload", ""))
                callback_pending_id = None
            continue
        if kind != "request":
            continue
        request_id = message["id"]
        operation = message["operation"]
        if operation == "hello":
            send_json({"version": 1, "id": 0, "ok": True,
                       "payload": json.dumps(["echo", "pair", "notify", "callback", "stream", "cancelable"], separators=(",", ":")),
                       "error": "", "protocol": 2})
            continue
        if pair_pending_id is not None:
            send_v2_response(request_id, message.get("payload", ""))
            send_v2_response(pair_pending_id, "pair:" + pair_payload)
            pair_pending_id = None
            continue
        if operation == "pair":
            pair_pending_id = request_id
            pair_payload = message.get("payload", "")
            continue
        if operation == "echo":
            send_v2_response(request_id, message.get("payload", ""))
            continue
        if operation == "notify":
            send_json({"version": 2, "kind": "notification", "id": 1, "topic": "event.tick", "payload": "tick"})
            send_v2_response(request_id, message.get("payload", ""))
            continue
        if operation == "callback":
            callback_pending_id = request_id
            send_json({"version": 2, "kind": "callback", "id": 77, "capability": "host",
                       "operation": "echo", "payload": message.get("payload", "")})
            continue
        if operation == "stream":
            for seq, part in enumerate(["hello ", "streamed ", "world"]):
                send_json({"version": 2, "kind": "stream", "id": request_id, "seq": seq,
                           "payload": part, "final": seq == 2, "error": ""})
            continue
        if operation == "stream-error":
            send_json({"version": 2, "kind": "stream", "id": request_id, "seq": 0,
                       "payload": "", "final": True, "error": "stream denied"})
            continue
        if operation == "cancelable":
            cancel_pending_id = request_id
            continue
        if operation == "crash":
            sys.exit(9)
        send_v2_response(request_id, "", ok=False, error="unsupported operation")
        continue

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
