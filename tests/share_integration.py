#!/usr/bin/env python3
"""Share CLI checks: local bundles, redaction, secret refusal, and approved uploads."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
SECRET = "super-secret-token-123"


class ShareHandler(BaseHTTPRequestHandler):
    requests: list[tuple[str, str, str, bytes]] = []
    status = 200

    def log_message(self, *_args) -> None:
        return

    def do_PUT(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        ShareHandler.requests.append((self.command, self.path,
                                      self.headers.get("Authorization", ""), body))
        self.send_response(self.status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


def run(args: list[str], ws: Path, env: dict[str, str], extra_env: dict[str, str] | None = None):
    full_env = env.copy()
    if extra_env:
        full_env.update(extra_env)
    return subprocess.run([str(BIN), *args], cwd=ws, env=full_env, capture_output=True, timeout=30)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-share-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        ws.mkdir()
        env = os.environ.copy()
        for key, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                         ("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data")):
            env[key] = str(root / sub)
            (root / sub).mkdir()
        env.pop("HARNESS_SHARE_TOKEN", None)
        config = root / "config" / "harness" / "config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"provider": "openai", "model": "gpt-5.2", "api_key": SECRET}))
        config.chmod(0o600)
        ask = run(["ask", "--json", "--fake", "--session", "demo",
                   f"remember {SECRET}"], ws, env)
        assert ask.returncode == 0, (ask.returncode, ask.stdout, ask.stderr)

        out = root / "out.md"
        shared = run(["share", "--session", "demo", "--output", str(out)], ws, env)
        assert shared.returncode == 0 and shared.stderr == b"", (shared.returncode, shared.stderr)
        assert "share bundle written to" in shared.stdout.decode()
        assert (out.stat().st_mode & 0o777) == 0o600
        text = out.read_text()
        assert "# HarneSSS session export" in text and "[REDACTED]" in text and SECRET not in text

        json_share = run(["share", "--session", "demo", "--format", "jsonl", "--output",
                          str(root / "out.jsonl"), "--json"], ws, env)
        assert json_share.returncode == 0, json_share.stderr
        summary = json.loads(json_share.stdout)
        assert summary["ok"] and summary["format"] == "jsonl" and summary["bytes"] > 0
        assert SECRET not in (root / "out.jsonl").read_text()

        default = run(["share", "--session", "demo"], ws, env)
        assert default.returncode == 0, default.stderr
        default_out = ws / "harness-share.md"
        assert default_out.exists() and (default_out.stat().st_mode & 0o777) == 0o600

        marker = run(["ask", "--json", "--fake", "--session", "marker",
                      "--", "-----BEGIN PRIVATE KEY-----"], ws, env)
        assert marker.returncode == 0, marker.stderr
        refused = run(["share", "--session", "marker", "--output", str(root / "bad.md")], ws, env)
        assert refused.returncode == 1 and b"secret material" in refused.stderr, (
            refused.returncode, refused.stdout, refused.stderr)
        assert not (root / "bad.md").exists()

        bad_args = run(["share", "--session", "demo", "--output", str(root / "x"),
                        "--destination", "https://example.invalid/upload"], ws, env)
        assert bad_args.returncode == 2
        bad_url = run(["share", "--session", "demo", "--destination", "file:///tmp/x", "--yes"], ws, env)
        assert bad_url.returncode == 1
        missing = run(["share", "--session", "missing", "--output", str(root / "x")], ws, env)
        assert missing.returncode == 1

        server = ThreadingHTTPServer(("127.0.0.1", 0), ShareHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/artifact"
            denied = run(["share", "--session", "demo", "--destination", url], ws, env)
            assert denied.returncode == 3 and b"requires --yes" in denied.stderr, denied
            assert ShareHandler.requests == []
            uploaded = run(["share", "--session", "demo", "--destination", url, "--yes"], ws, env,
                           {"HARNESS_SHARE_TOKEN": "share-upload-token"})
            assert uploaded.returncode == 0 and uploaded.stderr == b"", (uploaded.returncode, uploaded.stderr, uploaded.stdout, ShareHandler.requests)
            assert "shared to" in uploaded.stdout.decode()
            assert len(ShareHandler.requests) == 1
            method, path, auth, body = ShareHandler.requests[0]
            assert method == "PUT" and path == "/artifact" and auth == "Bearer share-upload-token"
            decoded = body.decode()
            assert "# HarneSSS session export" in decoded and "[REDACTED]" in decoded and SECRET not in decoded
            session_dir = root / "state" / "harness" / "sessions" / "demo"
            assert not any(session_dir.glob(".harness-share-*.tmp"))
            ShareHandler.status = 500
            failed = run(["share", "--session", "demo", "--destination", url, "--yes"], ws, env)
            assert failed.returncode == 1 and b"upload failed" in failed.stderr, failed
        finally:
            server.shutdown()
            server.server_close()
    print("ok: share integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
