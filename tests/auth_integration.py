#!/usr/bin/env python3
"""Headless auth CLI integration checks."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()


def check(label: str, condition: bool, detail: object = "") -> None:
    if not condition:
        raise AssertionError(f"{label}: {detail!r}")
    print(f"ok: {label}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-auth-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        ws.mkdir()
        env = os.environ.copy()
        for key, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                         ("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data")):
            env[key] = str(root / sub)
            (root / sub).mkdir()
        for key in list(env):
            if key.startswith("HARNESS_") or key.endswith("_API_KEY"):
                env.pop(key, None)

        def run(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
            return subprocess.run([str(BIN), "auth", *args], cwd=ws, env=env,
                                  input=None if stdin is None else stdin.encode(),
                                  capture_output=True, timeout=30)

        result = run("login", "deepseek", "deepseek-chat", stdin="sk-test-secret\n")
        check("login deepseek", result.returncode == 0 and b"logged in deepseek deepseek-chat" in result.stdout, result)
        config_path = root / "config" / "harness" / "config.json"
        header_path = root / "config" / "harness" / "providers" / "deepseek.header"
        check("config mode 0600", (config_path.stat().st_mode & 0o777) == 0o600)
        check("header mode 0600", (header_path.stat().st_mode & 0o777) == 0o600)
        providers_dir = root / "config" / "harness" / "providers"
        check("providers dir mode 0700", (providers_dir.stat().st_mode & 0o777) == 0o700)
        config = config_path.read_text()
        check("config provider/base", '"provider":"deepseek"' in config
              and '"base_url":"https://api.deepseek.com/v1"' in config)
        check("header content", header_path.read_text() == "Authorization: Bearer sk-test-secret\n")
        result = run("check")
        check("check", result.returncode == 0 and b"ok provider=openai model=deepseek-chat" in result.stdout, result)
        check("check does not print secret", b"sk-test-secret" not in result.stdout and b"sk-test-secret" not in result.stderr)
        result = run("print-api-key")
        check("print-api-key", result.returncode == 0 and result.stdout == b"sk-test-secret\n", result)
        result = run("print-bearer-token")
        check("print-bearer-token", result.returncode == 0 and result.stdout == b"sk-test-secret\n", result)
        config_path.write_text(json.dumps({"provider": "deepseek", "base_url": "https://api.deepseek.com/v1",
                                           "model": "deepseek-chat",
                                           "api_key": "!printf 'cmd-secret\\n'"}, separators=(",", ":")))
        os.chmod(config_path, 0o600)
        result = run("print-api-key")
        check("secret command resolves for auth CLI",
              result.returncode == 0 and result.stdout == b"cmd-secret\n"
              and "!printf" in config_path.read_text()
              and header_path.read_text() == "Authorization: Bearer cmd-secret\n", result)
        config_path.write_text(json.dumps({"provider": "deepseek", "base_url": "https://api.deepseek.com/v1",
                                           "model": "deepseek-chat", "api_key": "!exit 9"},
                                          separators=(",", ":")))
        os.chmod(config_path, 0o600)
        result = run("check")
        check("failed secret command reports actionable diagnostic and no secret",
              result.returncode == 1 and b"exited nonzero" in result.stderr
              and b"cmd-secret" not in result.stderr and result.stdout == b"", result)
        config_path.write_text(json.dumps({"provider": "deepseek", "base_url": "https://api.deepseek.com/v1",
                                           "model": "deepseek-chat",
                                           "api_key": "!printf 'sk-test-secret\\n'"},
                                          separators=(",", ":")))
        os.chmod(config_path, 0o600)
        result = run("login", "not-a-provider", "m", stdin="secret-key-123\n")
        check("unknown provider rejected", result.returncode == 1)
        check("failed login does not echo secret",
              b"secret-key-123" not in result.stdout and b"secret-key-123" not in result.stderr)
        result = run("login", "openai", "m", stdin="bad\nkey\n")
        check("two-line key rejected", result.returncode == 2)
        result = run("login", "anthropic", "claude-test", "--base-url", "https://proxy.example/v1", stdin="k2\n")
        check("anthropic login with base-url", result.returncode == 0, result)
        check("anthropic header", (root / "config" / "harness" / "providers" / "anthropic.header").read_text()
              == "x-api-key: k2\n")
        result = run("logout")
        check("logout", result.returncode == 0 and result.stdout == b"logged out\n", result)
        config = config_path.read_text()
        check("logout removes key", '"api_key"' not in config and "sk-test-secret" not in config)
        check("logout clears active header", header_path.read_text() == "removed\n")
        result = run("check")
        check("check after logout fails", result.returncode == 1)
        link_cfg = root / "linkcfg"
        (link_cfg / "harness").mkdir(parents=True)
        outside = root / "outside-credentials"
        outside.mkdir()
        (link_cfg / "harness" / "providers").symlink_to(outside, target_is_directory=True)
        link_env = dict(env)
        link_env["XDG_CONFIG_HOME"] = str(link_cfg)
        linked = subprocess.run([str(BIN), "auth", "login", "openai", "m"], cwd=ws,
                                env=link_env, input=b"secret\n", capture_output=True, timeout=30)
        check("symlinked providers dir rejected",
              linked.returncode == 1 and not (outside / "openai.header").exists()
              and not (link_cfg / "harness" / "config.json").exists(), linked)
        result = run("bogus")
        check("usage", result.returncode == 2)
    print("ok: auth integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
