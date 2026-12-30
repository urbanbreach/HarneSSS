#!/usr/bin/env python3
"""Built-binary extension sidecar fence integration checks.

The extension sidecar runs under the Landlock+seccomp extension fence:
- fs.write grants workspace writes, fs.read grants workspace reads, neither
  grants no workspace access;
- baseline temp writes work while home secrets outside temp stay blocked;
- network is denied with AF_INET/AF_INET6 seccomp unless `network` is declared
  and explicitly approved;
- child processes inherit the same fence.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from harness_support import check as support_check, expect, isolated_env, run_process

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
CHECKS: list[str] = []

PLUGIN = r'''#!/usr/bin/env python3
import json, os, socket, struct, subprocess, sys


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


def read_json():
    header = sys.stdin.buffer.read(20)
    if not header or len(header) < 20:
        return None
    if header[:4] != b"HNS1" or header[4] != 1:
        return None
    length = struct.unpack("<Q", header[8:16])[0]
    if length > 64 * 1024 * 1024:
        return None
    payload = sys.stdin.buffer.read(length)
    if payload is None or len(payload) < length:
        return None
    try:
        return json.loads(payload)
    except Exception:
        return None


def respond(request_id, version, payload="", ok=True, error=""):
    send_json({
        "version": version, "id": request_id, "ok": ok,
        "payload": payload, "error": error, "protocol": version,
    })


def run_child(args, capture=False):
    return subprocess.run(
        [sys.executable, "-c", args[0], *args[1:]],
        check=True, timeout=5, capture_output=capture,
    )


def main():
    while True:
        request = read_json()
        if request is None:
            return 0
        if request.get("kind") in ("callback_response", "cancel", "notification", "response", "stream"):
            continue
        request_id = request.get("id", 0)
        version = request.get("version", 3)
        response_version = 3 if version >= 3 else (2 if version >= 2 else 1)
        capability = request.get("capability", "")
        operation = request.get("operation", "")
        payload = request.get("payload", "")
        if operation == "hello":
            send_json({
                "version": 1, "id": 0, "ok": True,
                "payload": json.dumps(["echo", "web-search"], separators=(",", ":")),
                "error": "", "protocol": 3,
            })
            continue
        if capability != "echo" and capability != "web-search":
            respond(request_id, response_version, "", ok=False, error="unsupported capability")
            continue
        try:
            if capability == "web-search":
                if operation == "read_auth":
                    path = os.environ.get("HARNESS_WEB_SEARCH_AUTH_FILE", "")
                    with open(path) as handle:
                        respond(request_id, response_version, handle.read())
                else:
                    respond(request_id, response_version, "", ok=False, error="unsupported operation")
            elif operation == "write":
                with open(payload, "w") as handle:
                    handle.write("written")
                respond(request_id, response_version, "wrote")
            elif operation == "read":
                with open(payload) as handle:
                    respond(request_id, response_version, handle.read())
            elif operation == "tcp":
                root = json.loads(payload)
                sock = socket.create_connection((root["host"], int(root["port"])), timeout=1.0)
                sock.close()
                respond(request_id, response_version, "connected")
            elif operation == "child_write":
                run_child(["import sys; open(sys.argv[1], 'w').write('child')", payload])
                respond(request_id, response_version, "child-wrote")
            elif operation == "child_read":
                done = run_child(["import sys; sys.stdout.write(open(sys.argv[1]).read())", payload], capture=True)
                respond(request_id, response_version, done.stdout.decode())
            elif operation == "child_tcp":
                run_child([
                    "import json, socket, sys; r=json.loads(sys.argv[1]); s=socket.create_connection((r['host'], int(r['port'])), timeout=1.0); s.close()",
                    payload,
                ])
                respond(request_id, response_version, "child-connected")
            else:
                respond(request_id, response_version, "", ok=False, error="unsupported operation")
        except Exception as error:
            respond(request_id, response_version, "", ok=False, error="blocked:" + type(error).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


class Listener:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.accepted = threading.Event()
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while self.running:
            try:
                connection, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.accepted.set()
            connection.close()

    def close(self):
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass
        self.thread.join(timeout=2)


def main() -> int:
    temporary = tempfile.TemporaryDirectory(prefix=".harness-extension-fence-", dir=str(Path.home()))
    root = Path(temporary.name)
    try:
        for name in ("home", "config", "state", "data", "ws", "sources"):
            (root / name).mkdir(parents=True, exist_ok=True)
        ws = root / "ws"
        home = root / "home"
        (ws / "inside-source.txt").write_text("workspace-data\n")
        home_secret = home / "secret.txt"
        home_secret.write_text("home-secret-value\n")
        env = isolated_env(root, base={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})

        def run(*args, timeout=30):
            return run_process([BIN, *args], cwd=ws, env=env, timeout=timeout)

        def ok(result, detail=""):
            expect(result, 0, formatter=lambda row: (detail, row[0], row[1], row[2][:500], row[3][:500]))

        def fixture(extension_id, permissions, version="1.0.0", capabilities=None):
            source = root / "sources" / f"{extension_id}-{version}"
            source.mkdir(parents=True, exist_ok=True)
            entry = source / "plugin.py"
            entry.write_text(PLUGIN)
            entry.chmod(0o755)
            manifest = source / "manifest.json"
            row = {
                "id": extension_id,
                "version": version,
                "api_version": 3,
                "entry_point": "plugin.py",
                "capabilities": ["echo"] if capabilities is None else capabilities,
                "permissions": permissions,
                "dependencies": [],
                "sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
                "config_schema": {"type": "object", "properties": {}},
            }
            manifest.write_text(json.dumps(row, separators=(",", ":")))
            return entry, manifest

        def install(extension_id, permissions, capabilities=None):
            entry, manifest = fixture(extension_id, permissions, capabilities=capabilities)
            ok(run("extension", "install", str(manifest), str(entry), "--json"), f"install {extension_id}")

        def call(extension_id, operation, payload, *, approve=False, expect_ok=True):
            args = ["extension", "call", extension_id, "echo", operation, payload, "--json"]
            if approve:
                args.append("--yes")
            result = run(*args)
            if expect_ok:
                ok(result, f"{extension_id} {operation} should succeed")
                row = json.loads(result.stdout)
                support_check(f"{extension_id} {operation} response ok", row.get("ok") is True, row, checks=CHECKS)
                return row
            support_check(
                f"{extension_id} {operation} refused",
                result.returncode != 0,
                (result.returncode, result.stdout[:400], result.stderr[:400]),
                checks=CHECKS,
            )
            return result

        install("fence-ext", ["fs.read", "fs.write"])

        inside = ws / "inside.txt"
        row = call("fence-ext", "write", str(inside))
        support_check("sidecar wrote inside workspace", inside.is_file() and inside.read_text() == "written", row, checks=CHECKS)

        outside = root / "outside.txt"
        call("fence-ext", "write", str(outside), expect_ok=False)
        support_check("sidecar outside write blocked", not outside.exists(), str(outside), checks=CHECKS)

        row = call("fence-ext", "read", str(ws / "inside-source.txt"))
        support_check("sidecar read inside workspace", row.get("payload") == "workspace-data\n", row, checks=CHECKS)

        call("fence-ext", "read", str(home_secret), expect_ok=False)
        support_check("sidecar home secret read blocked", home_secret.read_text() == "home-secret-value\n", str(home_secret), checks=CHECKS)

        child_inside = ws / "child-inside.txt"
        call("fence-ext", "child_write", str(child_inside))
        support_check("sidecar child wrote inside workspace", child_inside.is_file() and child_inside.read_text() == "child", str(child_inside), checks=CHECKS)
        child_outside = root / "child-outside.txt"
        call("fence-ext", "child_write", str(child_outside), expect_ok=False)
        support_check("sidecar child outside write blocked", not child_outside.exists(), str(child_outside), checks=CHECKS)
        call("fence-ext", "child_read", str(home_secret), expect_ok=False)
        support_check("sidecar child home secret read blocked", home_secret.exists(), str(home_secret), checks=CHECKS)

        blocked_listener = Listener()
        try:
            payload = json.dumps({"host": "127.0.0.1", "port": blocked_listener.port}, separators=(",", ":"))
            call("fence-ext", "tcp", payload, expect_ok=False)
            support_check("sidecar TCP blocked without network", not blocked_listener.accepted.wait(0.3), "accepted", checks=CHECKS)
            call("fence-ext", "child_tcp", payload, expect_ok=False)
            support_check("sidecar child TCP blocked without network", not blocked_listener.accepted.wait(0.3), "accepted", checks=CHECKS)
        finally:
            blocked_listener.close()

        install("readonly-ext", ["fs.read"])
        call("readonly-ext", "read", str(ws / "inside-source.txt"))
        call("readonly-ext", "write", str(ws / "readonly-write.txt"), expect_ok=False)
        support_check("read-only sidecar cannot write workspace", not (ws / "readonly-write.txt").exists(), "write", checks=CHECKS)

        install("noperm-ext", [])
        call("noperm-ext", "read", str(ws / "inside-source.txt"), expect_ok=False)
        call("noperm-ext", "write", str(ws / "noperm-write.txt"), expect_ok=False)
        support_check("no-permission sidecar has no workspace access", not (ws / "noperm-write.txt").exists(), "write", checks=CHECKS)

        install("net-ext", ["fs.read", "network"])
        net_payload = json.dumps({"host": "127.0.0.1", "port": 1}, separators=(",", ":"))
        denied = run("extension", "call", "net-ext", "echo", "tcp", net_payload, "--json")
        support_check("network extension requires approval", denied.returncode == 3, (denied.returncode, denied.stderr[:400]), checks=CHECKS)
        allowed_listener = Listener()
        try:
            net_payload = json.dumps({"host": "127.0.0.1", "port": allowed_listener.port}, separators=(",", ":"))
            call("net-ext", "tcp", net_payload, approve=True)
            support_check("approved network extension connects TCP", allowed_listener.accepted.wait(1.0), "no connection", checks=CHECKS)
            allowed_listener.accepted.clear()
            call("net-ext", "child_tcp", net_payload, approve=True)
            support_check("approved network child inherits IP sockets", allowed_listener.accepted.wait(1.0), "no connection", checks=CHECKS)
        finally:
            allowed_listener.close()

        install("auth-ext", ["network"], capabilities=["web-search"])
        auth_file = home / "auth.header"
        auth_file.write_text("Authorization: Bearer fence-test\n")
        os.chmod(auth_file, 0o600)
        auth_env = dict(
            env,
            HARNESS_WEB_SEARCH_BASE_URL="http://127.0.0.1:9",
            HARNESS_WEB_SEARCH_AUTH_FILE=str(auth_file),
        )
        auth_result = run_process(
            [BIN, "extension", "call", "auth-ext", "web-search", "read_auth", "{}", "--json", "--yes"],
            cwd=ws, env=auth_env, timeout=30,
        )
        ok(auth_result, "web-search auth read")
        auth_row = json.loads(auth_result.stdout)
        support_check(
            "validated web-search auth file is readable under the fence",
            auth_row.get("ok") is True and auth_row.get("payload") == "Authorization: Bearer fence-test\n",
            auth_row,
            checks=CHECKS,
        )

        print(f"extension fence integration ok: {len(CHECKS)} checks")
        return 0
    finally:
        temporary.cleanup()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
