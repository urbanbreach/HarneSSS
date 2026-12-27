#!/usr/bin/env python3
"""Stateful v2 extension fixture for persistent host tests."""
import json
import os
import struct
import sys
import zlib

CAPABILITIES = ["commands", "tools", "hooks", "ui", "runtime"]
STATE = {"bumps": 0, "ticks": 0, "asked": 0, "hooks": 0, "notified": False}
NEXT_CALLBACK = [100]


def crc32c(data):
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b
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
    length = struct.unpack("<Q", header[8:16])[0]
    payload = sys.stdin.buffer.read(length)
    if payload is None or len(payload) < length:
        return None
    return json.loads(payload)


def respond(request_id, payload="", ok=True, error="", version=2):
    send_json({"version": version, "id": request_id, "ok": ok, "payload": payload, "error": error, "protocol": version})


def ui_callback(operation, payload):
    NEXT_CALLBACK[0] += 1
    callback_id = NEXT_CALLBACK[0]
    send_json({"version": 2, "kind": "callback", "id": callback_id, "capability": "ui", "operation": operation, "payload": payload})
    while True:
        message = read_json()
        if message is None:
            return None
        if message.get("kind") == "callback_response" and message.get("id") == callback_id:
            return message
        # Host serializes calls; any request here is unexpected but preserve protocol by erroring.
        if "id" in message and "ok" not in message:
            respond(message["id"], "", ok=False, error="extension busy awaiting UI response")
        elif "id" in message:
            return None


def handle(request):
    request_id = request.get("id", 0)
    capability = request.get("capability", "")
    operation = request.get("operation", "")
    payload = request.get("payload", "")
    version = request.get("version", 2)
    if operation == "hello":
        send_json({"version": 1, "id": 0, "ok": True, "payload": json.dumps(CAPABILITIES, separators=(",", ":")), "error": "", "protocol": 2})
        return
    if capability == "runtime" and operation == "tick":
        STATE["ticks"] += 1
        if STATE["ticks"] == 2 and not STATE["notified"]:
            STATE["notified"] = True
            send_json({
                "version": 2,
                "kind": "notification",
                "id": 7,
                "topic": "ui.notify",
                "payload": json.dumps({"notifyType": "info", "message": "background tick 2"}, separators=(",", ":")),
            })
        respond(request_id, "{}", version=version)
        return
    if capability == "commands":
        try:
            root = json.loads(payload)
        except Exception:
            respond(request_id, "", ok=False, error="invalid command payload", version=version)
            return
        name = root.get("name", "")
        if name == "bump":
            STATE["bumps"] += 1
            text = "bump:{} pid:{} ticks:{} hooks:{}".format(STATE["bumps"], os.getpid(), STATE["ticks"], STATE["hooks"])
            respond(request_id, json.dumps({"action": "message", "text": text}, separators=(",", ":")), version=version)
            return
        if name == "ask":
            STATE["asked"] += 1
            answer = ui_callback("confirm", json.dumps({"title": "Background ask", "message": "Proceed?"}, separators=(",", ":")))
            if answer is None:
                respond(request_id, "", ok=False, error="callback failed", version=version)
                return
            body = json.loads(answer.get("payload", "{}") or "{}")
            text = "ask:{} confirmed:{} value:{}".format(STATE["asked"], str(body.get("confirmed", False)).lower(), body.get("value", ""))
            respond(request_id, json.dumps({"action": "message", "text": text}, separators=(",", ":")), version=version)
            return
        if name == "status":
            ok = STATE["bumps"] > 0
            respond(request_id, json.dumps({"action": "message", "text": "state:" + ("warm" if ok else "cold")}, separators=(",", ":")), version=version)
            return
        respond(request_id, "", ok=False, error="unknown command", version=version)
        return
    if capability == "tools":
        if operation == "list":
            tools = [{"name": "counter", "description": "Return persistent bump count", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}]
            respond(request_id, json.dumps(tools, separators=(",", ":")), version=version)
            return
        if operation == "call":
            result = {"content": [{"type": "text", "text": "counter:{} ticks:{} hooks:{}".format(STATE["bumps"], STATE["ticks"], STATE["hooks"])}], "isError": False}
            respond(request_id, json.dumps(result, separators=(",", ":")), version=version)
            return
    if capability == "hooks":
        STATE["hooks"] += 1
        respond(request_id, json.dumps({"action": "allow"}, separators=(",", ":")), version=version)
        return
    if capability == "ui":
        if operation == "render":
            respond(request_id, json.dumps({"version": 1, "kind": "notification", "id": "persist", "title": "Persistent", "text": "ok", "children": []}, separators=(",", ":")), version=version)
            return
    respond(request_id, "", ok=False, error="unsupported capability", version=version)


def main():
    while True:
        request = read_json()
        if request is None:
            return 0
        if request.get("kind") in ("callback_response", "cancel"):
            continue
        handle(request)


if __name__ == "__main__":
    sys.exit(main())
