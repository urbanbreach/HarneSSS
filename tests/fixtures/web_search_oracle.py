#!/usr/bin/env python3
"""Independent oracle for the web-search wire contract; no HarneSSS imports."""
import json
import struct
from pathlib import Path
from urllib.parse import urlsplit

MAX_QUERY = 512
MAX_LIMIT = 32
MAX_TITLE = 512
MAX_URL = 2048
MAX_SNIPPET = 1024
MAX_OUTPUT = 64 * 1024
MAX_REQUEST = 4096


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def nbytes(value):
    return len(value.encode("utf-8"))


def valid_url(value, base=False):
    if not isinstance(value, str) or not value or nbytes(value) > MAX_URL:
        return False
    if any(ord(c) < 33 or ord(c) > 126 for c in value) or "\\" in value:
        return False
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            return False
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            return False
        if base and (parsed.query or parsed.fragment):
            return False
        host = parsed.hostname
        port = parsed.port
        if not host or (port is not None and not 1 <= port <= 65535):
            return False
        if parsed.scheme == "http" and host.lower() not in ("127.0.0.1", "localhost", "::1"):
            return False
        return True
    except (ValueError, UnicodeError):
        return False


def validate_request(value, raw=None):
    if raw is not None and (not raw or len(raw) > MAX_REQUEST):
        raise AssertionError("request byte bound")
    if not isinstance(value, dict) or set(value) != {"query", "limit", "backend"}:
        raise AssertionError("request schema")
    if not isinstance(value["query"], str) or not 1 <= nbytes(value["query"]) <= MAX_QUERY or "\0" in value["query"]:
        raise AssertionError("query bound")
    if isinstance(value["limit"], bool) or not isinstance(value["limit"], int) or not 1 <= value["limit"] <= MAX_LIMIT:
        raise AssertionError("limit bound")
    if value["backend"] not in ("fake", "curl"):
        raise AssertionError("backend")
    return value


def validate_response(value, raw=None):
    if raw is not None and (not raw or len(raw) > MAX_OUTPUT):
        raise AssertionError("response byte bound")
    if not isinstance(value, dict) or set(value) != {"results", "truncated"} or not isinstance(value["truncated"], bool):
        raise AssertionError("response schema")
    results = value["results"]
    if not isinstance(results, list) or len(results) > MAX_LIMIT:
        raise AssertionError("result count")
    for result in results:
        if not isinstance(result, dict) or set(result) != {"title", "url", "snippet"}:
            raise AssertionError("result schema")
        if not isinstance(result["title"], str) or nbytes(result["title"]) > MAX_TITLE:
            raise AssertionError("title bound")
        if not isinstance(result["snippet"], str) or nbytes(result["snippet"]) > MAX_SNIPPET:
            raise AssertionError("snippet bound")
        if not isinstance(result["url"], str) or not valid_url(result["url"]):
            raise AssertionError("result URL")
    return value


def fake_response(limit):
    # Fake supply is three; truncation means supply exceeds emitted results.
    validate_request({"query": "oracle", "limit": limit, "backend": "fake"})
    results = [
        {"title": f"Fake result {i}", "url": f"https://example.invalid/result/{i}",
         "snippet": f"Deterministic fake snippet {i}"}
        for i in range(1, min(limit, 3) + 1)
    ]
    return validate_response({"results": results, "truncated": 3 > len(results)})


def crc32c(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def frame(payload):
    return b"HNS1" + bytes((1, 0, 0, 0)) + struct.pack("<Q", len(payload)) + struct.pack("<I", crc32c(payload)) + payload


def read_exact(stream, count):
    chunks = []
    while count:
        chunk = stream.read(count)
        if not chunk:
            raise AssertionError("truncated frame")
        chunks.append(chunk)
        count -= len(chunk)
    return b"".join(chunks)


def read_frame(stream, maximum=1024 * 1024 + 4096):
    header = read_exact(stream, 20)
    assert header[:4] == b"HNS1" and header[4] == 1 and header[5:8] == b"\0\0\0"
    length = struct.unpack("<Q", header[8:16])[0]
    assert length <= maximum
    payload = read_exact(stream, length)
    assert struct.unpack("<I", header[16:20])[0] == crc32c(payload)
    return payload


def request_frame(identifier, capability, operation, payload):
    return frame(compact({"version": 1, "id": identifier, "capability": capability,
                          "operation": operation, "payload": payload}))


def scan_files(root, secret, exclude=()):
    excluded = {Path(p).resolve() for p in exclude}
    leaks = []
    for path in Path(root).rglob("*"):
        if path.is_file() and path.resolve() not in excluded and secret.encode() in path.read_bytes():
            leaks.append(str(path))
    return leaks
