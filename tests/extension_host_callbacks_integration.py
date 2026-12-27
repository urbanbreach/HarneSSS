#!/usr/bin/env python3
"""Extension host context callbacks over framed protocol v2."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
MAGIC = b"HNS1"


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def frame(payload: dict) -> bytes:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    header = MAGIC + bytes([1, 0, 0, 0]) + len(raw).to_bytes(8, "little") + crc32c(raw).to_bytes(4, "little")
    return header + raw


def read_frame(stream):
    header = stream.read(20)
    if len(header) < 20:
        return None
    assert header[:4] == MAGIC and header[4] == 1
    length = int.from_bytes(header[8:16], "little")
    body = stream.read(length)
    assert len(body) == length
    return json.loads(body.decode())


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-extension-host-") as td:
        root = Path(td)
        ws = root / "ws"
        ws.mkdir()
        env = os.environ.copy()
        env.update({
            "HOME": str(root / "home"), "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_STATE_HOME": str(root / "state"), "XDG_DATA_HOME": str(root / "data"),
        })
        for name in ("home", "config", "state", "data"):
            (root / name).mkdir()
        sidecar = root / "host-sidecar"
        sidecar.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            f"MAGIC = {MAGIC!r}\n"
            "DATA = sys.stdin.buffer\n"
            "OUT = sys.stdout.buffer\n"
            "def crc32c(data):\n"
            "    crc = 0xFFFFFFFF\n"
            "    for byte in data:\n"
            "        crc ^= byte\n"
            "        for _ in range(8):\n"
            "            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)\n"
            "    return crc ^ 0xFFFFFFFF\n"
            "def send(obj):\n"
            "    raw = json.dumps(obj, separators=(',', ':')).encode()\n"
            "    OUT.write(MAGIC + bytes([1,0,0,0]) + len(raw).to_bytes(8,'little') + crc32c(raw).to_bytes(4,'little') + raw)\n"
            "    OUT.flush()\n"
            "def read():\n"
            "    header = DATA.read(20)\n"
            "    if len(header) < 20: return None\n"
            "    length = int.from_bytes(header[8:16], 'little')\n"
            "    return json.loads(DATA.read(length).decode())\n"
            "while True:\n"
            "    req = read()\n"
            "    if req is None: break\n"
            "    if req.get('operation') == 'hello':\n"
            "        send({'version':1,'id':0,'ok':True,'payload':'[\"echo\"]','error':'','protocol':2})\n"
            "        continue\n"
            "    capability = req.get('capability')\n"
            "    op = req.get('operation')\n"
            "    payload = json.loads(req.get('payload') or '{}')\n"
            "    if capability == 'echo' and op in ('context', 'unknown', 'denied'):\n"
            "        host_cap = 'host'\n"
            "        host_op = op\n"
            "        if op == 'denied': host_cap = 'fs'\n"
            "        send({'version':2,'kind':'callback','id':5,'capability':host_cap,'operation':host_op,'payload':'{}'})\n"
            "        answer = read()\n"
            "        result = {'ok':answer.get('ok'),'payload':answer.get('payload',''),'error':answer.get('error','')}\n"
            "        send({'version':2,'id':req['id'],'ok':True,'payload':json.dumps(result,separators=(',',':')),'error':'','protocol':2})\n"
            "        continue\n"
            "    send({'version':2,'id':req['id'],'ok':False,'payload':'','error':'unsupported','protocol':2})\n"
        )
        sidecar.chmod(0o755)
        manifest = {
            "id": "host-test", "version": "1.0.0", "api_version": 2,
            "entry_point": "bin/host-sidecar", "capabilities": ["echo"],
            "permissions": [], "dependencies": [],
            "sha256": hashlib.sha256(sidecar.read_bytes()).hexdigest(),
            "config_schema": {"type": "object", "properties": {}},
        }
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest))

        def run(*args):
            return subprocess.run([str(BIN), *args], cwd=ws, env=env, capture_output=True, text=True, timeout=30)

        installed = run("extension", "install", str(manifest_path), str(sidecar), "--json")
        assert installed.returncode == 0, (installed.stdout, installed.stderr)
        payload = json.dumps({"workspace": "/ctx/workspace", "session": "sess-42", "provider": "test-provider", "model": "test-model", "thinking": "high"})
        called = run("extension", "call", "host-test", "echo", "context", payload, "--json")
        assert called.returncode == 0, (called.returncode, called.stdout, called.stderr)
        outer = json.loads(called.stdout)
        assert outer["ok"] is True, outer
        inner = json.loads(outer["payload"])
        assert inner["ok"] is True, inner
        ctx = json.loads(inner["payload"])
        assert ctx["workspace"] == "/ctx/workspace" and ctx["cwd"] == "/ctx/workspace", ctx
        assert ctx["sessionName"] == "sess-42" and ctx["provider"] == "test-provider", ctx
        assert ctx["model"] == "test-model" and ctx["thinking"] == "high" and ctx["hasUI"] is False, ctx
        unknown = run("extension", "call", "host-test", "echo", "unknown", payload, "--json")
        assert unknown.returncode == 0, (unknown.stdout, unknown.stderr)
        unknown_inner = json.loads(json.loads(unknown.stdout)["payload"])
        assert unknown_inner["ok"] is False and "unsupported" in unknown_inner["error"], unknown_inner
        denied = run("extension", "call", "host-test", "echo", "denied", payload, "--json")
        assert denied.returncode == 0, (denied.stdout, denied.stderr)
        denied_inner = json.loads(json.loads(denied.stdout)["payload"])
        assert denied_inner["ok"] is False and "not allowed" in denied_inner["error"], denied_inner
        print("ok: extension host callback checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
