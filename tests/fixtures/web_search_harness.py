#!/usr/bin/env python3
"""Built-binary setup helpers shared by the web-search Python suites."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).parent))
from web_search_oracle import compact, validate_response


class HarnessFixture:
    def __init__(self, root, harness, manager, sidecar):
        self.root = Path(root)
        self.harness = Path(harness).resolve()
        self.manager = Path(manager).resolve()
        self.sidecar = Path(sidecar).resolve()
        self.home = self.root / "clean home with spaces"
        self.config = self.root / "clean config with spaces"
        self.home.mkdir(parents=True, exist_ok=True)
        self.env = {
            "PATH": "/usr/bin:/bin", "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.config), "XDG_STATE_HOME": str(self.root / "state with spaces"),
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HARNESS_MANAGER": str(self.manager),
        }
        self.install(self.sidecar.read_bytes())

    def run(self, *args, env=None, binary=None, timeout=20):
        return subprocess.run([str(binary or self.harness), *map(str, args)], cwd=self.root,
                              env=self.env if env is None else env, capture_output=True, timeout=timeout)

    def install(self, content, identifier="web-search", version="1.0.0", permissions=None, capability="web-search"):
        source = self.root / f"{identifier} source with spaces" / version
        entry = source / "bin" / "plugin binary"
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_bytes(content)
        entry.chmod(0o700)
        row = {"id": identifier, "version": version, "api_version": 1,
               "entry_point": "bin/plugin binary", "capabilities": [capability],
               "permissions": ["network"] if permissions is None else permissions, "dependencies": [],
               "sha256": hashlib.sha256(content).hexdigest(),
               "config_schema": {"type": "object", "properties": {}}}
        manifest = source / "manifest.json"
        manifest.write_bytes(compact(row))
        result = self.run("extension", "install", manifest, entry, "--json")
        assert result.returncode == 0, (result.stdout, result.stderr)
        installed = json.loads(result.stdout)["extensions"][-1]["manifest"]
        assert installed["capabilities"] == row["capabilities"] and installed["permissions"] == row["permissions"]
        assert installed["api_version"] == 1 and installed["sha256"] == row["sha256"]
        return row, entry

    def call(self, payload, identifier="web-search", yes=True, json_output=True, env=None, binary=None, timeout=20, capability="web-search", operation="search"):
        if not isinstance(payload, str):
            payload = compact(payload).decode()
        args = ["extension", "call", identifier, capability, operation, payload] if binary is None or Path(binary) == self.harness else ["call", identifier, capability, operation, payload]
        if json_output:
            args.append("--json")
        if yes:
            args.append("--yes")
        return self.run(*args, env=env, binary=binary, timeout=timeout)

    def outer(self, result, code=0):
        assert result.returncode == code, (result.args, result.returncode, result.stdout, result.stderr)
        if code != 0:
            return None
        row = json.loads(result.stdout)
        assert set(row) in (
            {"version", "id", "ok", "payload", "error"},
            {"version", "id", "ok", "payload", "error", "protocol"},
        ) and row["version"] == 1 and row["ok"] is True and row.get("protocol", 1) == 1
        return row

    def canonical(self, result):
        row = self.outer(result)
        raw = row["payload"].encode()
        return validate_response(json.loads(raw), raw), row

    def auth(self, text="Authorization: Bearer test-secret-key\n", mode=0o600, name="auth header with spaces"):
        path = self.root / name
        path.write_text(text)
        path.chmod(mode)
        return path

    def backend_env(self, server=None, auth=None, timeout="2000", extra=None):
        env = dict(self.env)
        if server is not None:
            env["HARNESS_WEB_SEARCH_BASE_URL"] = server if isinstance(server, str) else server.url
        if auth is not None:
            env["HARNESS_WEB_SEARCH_AUTH_FILE"] = str(auth)
        if timeout is not None:
            env["HARNESS_WEB_SEARCH_TIMEOUT_MS"] = str(timeout)
        if extra:
            env.update(extra)
        return env
