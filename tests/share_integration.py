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
    posts: list[tuple[str, str, str, bytes]] = []
    status = 200

    def log_message(self, *_args) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        ShareHandler.posts.append((self.command, self.path,
                                   self.headers.get("Authorization", ""), body))
        payload = json.dumps({"artifact": {"canonical_url": self.server.viewer_url}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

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

        # Named destinations: Radius artifact upload and GitHub gist via gh.
        radius_server = ThreadingHTTPServer(("127.0.0.1", 0), ShareHandler)
        radius_base = f"http://127.0.0.1:{radius_server.server_address[1]}"
        radius_server.viewer_url = radius_base + "/viewer/art1"
        radius_thread = threading.Thread(target=radius_server.serve_forever, daemon=True)
        radius_thread.start()
        try:
            auth_path = root / "config" / "harness" / "auth.json"
            radius_env = env.copy()
            radius_env.update({
                "HARNESS_RADIUS_GATEWAY": radius_base + "/radius",
                "HARNESS_SHARE_VIEWER_URL": "https://viewer.example/session/",
            })
            ShareHandler.posts = []
            missing_radius = run(["share", "--session", "demo", "--destination", "radius", "--yes"], ws, radius_env)
            assert missing_radius.returncode == 1 and b"Radius authentication is not configured" in missing_radius.stderr, missing_radius
            auth_doc = {
                "version": 1,
                "providers": {
                    "radius": {
                        "active": "acct-1",
                        "accounts": [{
                            "id": "acct-1", "access_token": "radius-token-1",
                            "refresh_token": "", "token_type": "Bearer",
                            "expires_at": 4102444800, "issuer": "", "token_endpoint": "",
                            "revocation_endpoint": "", "client_id": "", "scope": "",
                            "identity_token_file": "", "audience": "",
                        }],
                    },
                },
            }
            auth_path.write_text(json.dumps(auth_doc))
            auth_path.chmod(0o600)
            denied_remote = run(["share", "--session", "demo", "--destination", "radius"], ws, radius_env)
            assert denied_remote.returncode == 3 and b"requires --yes" in denied_remote.stderr, denied_remote
            assert ShareHandler.posts == []
            radius = run(["share", "--session", "demo", "--destination", "radius", "--yes", "--json"], ws, radius_env)
            assert radius.returncode == 0 and radius.stderr == b"", (radius.returncode, radius.stdout, radius.stderr)
            summary = json.loads(radius.stdout)
            assert summary["ok"] and summary["url"] == radius_base + "/viewer/art1"
            assert len(ShareHandler.posts) == 1
            method, path, auth, body = ShareHandler.posts[0]
            assert method == "POST" and path.startswith("/radius/v1/artifacts?") and auth == "Bearer radius-token-1"
            assert "visibility=organization" in path and "title=HarneSSS%20session" in path
            decoded = body.decode()
            assert '"type":"message"' in decoded and "[REDACTED]" in decoded and SECRET not in decoded

            seen_gist = root / "seen-gist.html"
            gh_path = root / "fake-gh"
            gh_path.write_text(
                f"#!{sys.executable}\n"
                "import pathlib, sys\n"
                "if sys.argv[1:3] == ['auth', 'status']:\n"
                "    raise SystemExit(0)\n"
                "if sys.argv[1:4] == ['gist', 'create', '--public=false']:\n"
                f"    pathlib.Path({str(seen_gist)!r}).write_bytes(pathlib.Path(sys.argv[4]).read_bytes())\n"
                "    print('https://gist.github.com/test/gist123')\n"
                "    raise SystemExit(0)\n"
                "raise SystemExit(2)\n"
            )
            gh_path.chmod(0o755)
            gist_env = radius_env.copy()
            gist_env["HARNESS_SHARE_GH"] = str(gh_path)
            gist = run(["share", "--session", "demo", "--destination", "gist", "--yes", "--json"], ws, gist_env)
            assert gist.returncode == 0 and gist.stderr == b"", (gist.returncode, gist.stdout, gist.stderr)
            summary = json.loads(gist.stdout)
            assert summary["ok"] and summary["url"] == "https://viewer.example/session/#gist123"
            assert summary["gist"] == "https://gist.github.com/test/gist123"
            html = seen_gist.read_text()
            assert html.startswith("<!doctype html>") and "[REDACTED]" in html and SECRET not in html

            # auto prefers Radius when authenticated, and honors sessionShareDestination.
            auto = run(["share", "--session", "demo", "--destination", "auto", "--yes", "--json"], ws, gist_env)
            assert auto.returncode == 0, auto.stderr
            assert json.loads(auto.stdout)["url"] == radius_base + "/viewer/art1"
            config.write_text(json.dumps({"provider": "openai", "model": "gpt-5.2", "api_key": SECRET,
                                          "sessionShareDestination": "gist"}))
            config.chmod(0o600)
            forced = run(["share", "--session", "demo", "--destination", "auto", "--yes", "--json"], ws, gist_env)
            assert forced.returncode == 0, forced.stderr
            assert json.loads(forced.stdout)["gist"] == "https://gist.github.com/test/gist123"
            bad_gh = root / "bad-gh"
            bad_gh.write_text(f"#!{sys.executable}\nimport sys\nraise SystemExit(1)\n")
            bad_gh.chmod(0o755)
            denied_gh = dict(gist_env)
            denied_gh["HARNESS_SHARE_GH"] = str(bad_gh)
            failed_gist = run(["share", "--session", "demo", "--destination", "gist", "--yes"], ws, denied_gh)
            assert failed_gist.returncode == 1 and b"not logged in" in failed_gist.stderr, failed_gist
            session_dir = root / "state" / "harness" / "sessions" / "demo"
            assert not any(session_dir.glob(".harness-share-*"))
        finally:
            radius_server.shutdown()
            radius_server.server_close()
    print("ok: share integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
