#!/usr/bin/env python3
"""Deterministic loopback fixture for Google Generative/Vertex and AWS Bedrock Converse."""
from __future__ import annotations

import json
import pathlib
import socketserver
import struct
import sys
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler

MODE = sys.argv[1] if len(sys.argv) > 1 else "success"
OUT = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else None
COUNT = 0
TOKEN_CALLS: dict[str, int] = {}


def next_token_call(name: str) -> int:
    TOKEN_CALLS[name] = TOKEN_CALLS.get(name, 0) + 1
    return TOKEN_CALLS[name]


def token_denied(mode: str, call: int) -> bool:
    return mode.endswith("tokenfail") or (mode == "refreshfail" and call > 1)


def sse(value: dict) -> bytes:
    return b"data: " + json.dumps(value, separators=(",", ":")).encode() + b"\n\n"


def aws_frame(event_type: str, payload: dict, message_type: str = "event", error_code: str = "", error_message: str = "") -> bytes:
    headers = b""
    entries = [
        (":message-type", message_type),
        (":event-type", event_type),
        (":content-type", "application/json"),
    ]
    if error_code:
        entries.append((":error-code", error_code))
    if error_message:
        entries.append((":error-message", error_message))
    for name, value in entries:
        nb = name.encode()
        vb = value.encode()
        headers += struct.pack(">B", len(nb)) + nb + b"\x07" + struct.pack(">H", len(vb)) + vb
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode()
    total = 12 + len(headers) + len(payload_bytes) + 4
    prelude = struct.pack(">II", total, len(headers))
    prelude += struct.pack(">I", zlib.crc32(prelude) & 0xFFFFFFFF)
    message = prelude + headers + payload_bytes
    message += struct.pack(">I", zlib.crc32(message) & 0xFFFFFFFF)
    return message


def google_tool_stream() -> bytes:
    out = b""
    out += sse({"candidates": [{"content": {"role": "model", "parts": [{"text": "Reading"}]}}]})
    out += sse({"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": "bread", "args": {"path": "LICENSE"}}}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 3, "cachedContentTokenCount": 2, "thoughtsTokenCount": 1}})
    return out


def google_final_stream() -> bytes:
    return sse({"candidates": [{"content": {"role": "model", "parts": [{"text": "Done"}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 2}})


def google_thinking_stream() -> bytes:
    out = b""
    out += sse({"candidates": [{"content": {"role": "model", "parts": [{"text": "plan ", "thought": True}, {"text": "Answer", "thoughtSignature": "sig-1"}]}}]})
    out += sse({"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 4, "thoughtsTokenCount": 3}})
    return out


def bedrock_tool_stream() -> bytes:
    out = b""
    out += aws_frame("messageStart", {"role": "assistant"})
    out += aws_frame("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "Reading"}})
    out += aws_frame("contentBlockStart", {"contentBlockIndex": 1, "start": {"toolUse": {"toolUseId": "call_1", "name": "bread"}}})
    out += aws_frame("contentBlockDelta", {"contentBlockIndex": 1, "delta": {"toolUse": {"input": "{\"path\":"}}})
    out += aws_frame("contentBlockDelta", {"contentBlockIndex": 1, "delta": {"toolUse": {"input": "\"LICENSE\"}"}}})
    out += aws_frame("contentBlockStop", {"contentBlockIndex": 1})
    out += aws_frame("messageStop", {"stopReason": "tool_use"})
    out += aws_frame("metadata", {"usage": {"inputTokens": 10, "outputTokens": 4, "cacheReadInputTokens": 2, "cacheWriteInputTokens": 1}})
    return out


def bedrock_final_stream() -> bytes:
    out = b""
    out += aws_frame("messageStart", {"role": "assistant"})
    out += aws_frame("contentBlockStart", {"contentBlockIndex": 0, "start": {}})
    out += aws_frame("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "Done"}})
    out += aws_frame("contentBlockStop", {"contentBlockIndex": 0})
    out += aws_frame("messageStop", {"stopReason": "end_turn"})
    out += aws_frame("metadata", {"usage": {"inputTokens": 8, "outputTokens": 2}})
    return out


def bedrock_thinking_stream() -> bytes:
    out = b""
    out += aws_frame("messageStart", {"role": "assistant"})
    out += aws_frame("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"reasoningContent": {"text": "plan ", "signature": "sig-1"}}})
    out += aws_frame("contentBlockDelta", {"contentBlockIndex": 1, "delta": {"text": "Answer"}})
    out += aws_frame("messageStop", {"stopReason": "end_turn"})
    out += aws_frame("metadata", {"usage": {"inputTokens": 5, "outputTokens": 4, "reasoningTokens": 3}})
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def record(self, body: bytes) -> None:
        global COUNT
        COUNT += 1
        if OUT is None:
            return
        OUT.mkdir(parents=True, exist_ok=True)
        row = {
            "method": self.command,
            "path": self.path,
            "headers": {
                "authorization": self.headers.get("Authorization", ""),
                "x_api_key": self.headers.get("x-api-key", ""),
                "x_goog_api_key": self.headers.get("x-goog-api-key", ""),
                "x_amz_security_token": self.headers.get("x-amz-security-token", ""),
                "content_type": self.headers.get("Content-Type", ""),
                "host": self.headers.get("Host", ""),
            },
            "body": body.decode("utf-8", "replace"),
        }
        (OUT / f"req{COUNT}.json").write_text(json.dumps(row, indent=1))

    def send_json(self, status: int, value: dict) -> None:
        body = json.dumps(value, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_stream(self, payload: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        self.record(b"")
        if self.path == "/computeMetadata/v1/instance/service-accounts/default/token":
            call = next_token_call("metadata")
            if token_denied(MODE, call) or self.headers.get("Metadata-Flavor", "") != "Google":
                self.send_json(401, {"error": "metadata denied"})
                return
            if MODE == "rotating":
                self.send_json(200, {"access_token": f"ya29.metadata-token-{call}", "expires_in": 60, "token_type": "Bearer"})
            else:
                expires_in = 60 if MODE == "refreshfail" else 3600
                self.send_json(200, {"access_token": "ya29.metadata-token", "expires_in": expires_in, "token_type": "Bearer"})
            return
        if self.path == "/creds":
            call = next_token_call("creds")
            expected = self.headers.get("Authorization", "")
            accepted = expected in ("container-token", "Bearer container-token")
            if token_denied(MODE, call) or not accepted:
                self.send_json(401, {"message": "container auth failed"})
                return
            if MODE == "rotating":
                self.send_json(200, {"AccessKeyId": f"ASIAECS{call}", "SecretAccessKey": "ecs-secret", "Token": f"ecs-session-token-{call}", "Expiration": "2000-01-01T00:00:00Z"})
            else:
                expiration = "2000-01-01T00:00:00Z" if MODE == "refreshfail" else "2030-01-01T00:00:00Z"
                self.send_json(200, {"AccessKeyId": "ASIAECS", "SecretAccessKey": "ecs-secret", "Token": "ecs-session-token", "Expiration": expiration})
            return
        self.send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.record(body)
        if self.path == "/token":
            call = next_token_call("token")
            form = urllib.parse.parse_qs(body.decode())
            if token_denied(MODE, call) or "assertion" not in form and "refresh_token" not in form and "subject_token" not in form:
                self.send_json(401, {"error": "invalid_grant"})
                return
            if MODE == "rotating":
                self.send_json(200, {"access_token": f"ya29.test-token-{call}", "expires_in": 60, "token_type": "Bearer"})
            else:
                expires_in = 60 if MODE == "refreshfail" else 3600
                self.send_json(200, {"access_token": "ya29.test-token", "expires_in": expires_in, "token_type": "Bearer"})
            return
        if self.path == "/sts":
            call = next_token_call("sts")
            form = urllib.parse.parse_qs(body.decode())
            if token_denied(MODE, call) or form.get("Action") != ["AssumeRoleWithWebIdentity"] or not form.get("WebIdentityToken"):
                self.send_json(401, {"error": "sts denied"})
                return
            access_key = f"ASIASTS{call}" if MODE == "rotating" else "ASIASTS"
            session_token = f"sts-session-token-{call}" if MODE == "rotating" else "sts-session-token"
            expiration = "2000-01-01T00:00:00Z" if MODE == "rotating" or MODE == "refreshfail" else "2030-01-01T00:00:00Z"
            xml = (
                "<AssumeRoleWithWebIdentityResponse><AssumeRoleWithWebIdentityResult><Credentials>"
                f"<AccessKeyId>{access_key}</AccessKeyId><SecretAccessKey>sts-secret</SecretAccessKey>"
                f"<SessionToken>{session_token}</SessionToken><Expiration>{expiration}</Expiration>"
                "</Credentials></AssumeRoleWithWebIdentityResult></AssumeRoleWithWebIdentityResponse>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/xml")
            self.send_header("Content-Length", str(len(xml)))
            self.end_headers()
            self.wfile.write(xml)
            return
        if ":streamGenerateContent" in self.path:
            if MODE.endswith("authfail"):
                self.send_json(401, {"error": {"code": 401, "message": "unauthorized", "status": "UNAUTHENTICATED"}})
                return
            if MODE.endswith("streamerror"):
                self.send_stream(sse({"candidates": [{"content": {"role": "model", "parts": [{"text": "partial"}]}}]}) + sse({"error": {"code": 500, "message": "fixture exploded", "status": "INTERNAL"}}), "text/event-stream")
                return
            if MODE.endswith("thinking"):
                self.send_stream(google_thinking_stream(), "text/event-stream")
                return
            if "/second/" in self.path:
                self.send_stream(google_final_stream(), "text/event-stream")
                return
            req_text = body.decode("utf-8", "replace")
            if '"functionResponse"' in req_text:
                self.send_stream(google_final_stream(), "text/event-stream")
            else:
                self.send_stream(google_tool_stream(), "text/event-stream")
            return
        if "/converse-stream" in self.path:
            if MODE.endswith("authfail"):
                self.send_json(401, {"message": "unauthorized"})
                return
            if MODE.endswith("streamerror"):
                payload = aws_frame("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "partial"}})
                payload += aws_frame("messageStop", {"stopReason": "end_turn"}, message_type="exception", error_code="ValidationException", error_message="fixture exploded")
                self.send_stream(payload, "application/vnd.amazon.eventstream")
                return
            if MODE.endswith("thinking"):
                self.send_stream(bedrock_thinking_stream(), "application/vnd.amazon.eventstream")
                return
            req_text = body.decode("utf-8", "replace")
            if '"toolResult"' in req_text:
                self.send_stream(bedrock_final_stream(), "application/vnd.amazon.eventstream")
            else:
                self.send_stream(bedrock_tool_stream(), "application/vnd.amazon.eventstream")
            return
        self.send_json(404, {"error": "not found"})

    def log_message(self, *args) -> None:
        pass


with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
    server.allow_reuse_address = True
    print(server.server_address[1], flush=True)
    while True:
        server.handle_request()
