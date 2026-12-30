#!/usr/bin/env python3
"""Integration checks for MCP OAuth (protected-resource path-inserted and root
fallback discovery, authorization-server metadata discovery, issuer validation,
metadata override, PKCE S256, Client ID Metadata Documents, dynamic/pre-registered
clients, loopback and paste flows, refresh, scope escalation, revocation/logout,
mode-0600 storage, redaction, and bearer/opt-out decisions).

Runs the loopback mock authorization/resource server from
`tests/mcp_oauth_fixture.py` and drives the Blood integration-tagged tests in
`manager/mcp_oauth_tests.blood` against it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from mcp_oauth_fixture import start_fixture  # noqa: E402

SECRET_PATTERN = re.compile(r"(access-\d+|refresh-\d+|dynamic-secret-\d+|s3cr3t-value)")


def run_blood(blood: str, args: list[str], env: dict[str, str], timeout: int = 240) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [blood, "test", "manager/mcp_oauth_tests.blood", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", nargs="?", help="optional built harness binary (unused; presence kept for script parity)")
    parser.add_argument("--blood", default=os.environ.get("BLOOD", "blood"))
    args = parser.parse_args()
    _ = args.binary

    with tempfile.TemporaryDirectory(prefix="harness-mcp-oauth-") as temporary:
        root = Path(temporary)
        config_home = root / "config"
        config_home.mkdir()
        tmpdir = root / "tmp"
        tmpdir.mkdir()
        server, base, state = start_fixture()
        env = os.environ.copy()
        env.update({
            "XDG_CONFIG_HOME": str(config_home),
            "HOME": str(root / "home"),
            "TMPDIR": str(tmpdir),
            "HARNESS_MCP_OAUTH_FIXTURE": base,
            "BLOOD_NO_VERDICT_CACHE": "1",
            "BLOOD_TEST_TIMEOUT_MS": "120000",
        })

        pure = run_blood(args.blood, ["--skip-tag", "integration"], env)
        if pure.returncode != 0:
            sys.stdout.write(pure.stdout)
            sys.stderr.write(pure.stderr)
            raise SystemExit("pure mcp_oauth Blood tests failed")

        live = run_blood(args.blood, ["--tag", "integration"], env)
        combined = live.stdout + live.stderr
        if live.returncode != 0:
            sys.stdout.write(live.stdout)
            sys.stderr.write(live.stderr)
            sys.stderr.write(f"fixture state: {state.summary()}\n")
            raise SystemExit("integration mcp_oauth Blood tests failed")
        if "failed=0" not in live.stdout:
            sys.stdout.write(live.stdout)
            raise SystemExit("integration run did not report failed=0")
        match = re.search(r"passed=(\d+)", live.stdout)
        passed = int(match.group(1)) if match else 0
        if passed < 5:
            sys.stdout.write(live.stdout)
            raise SystemExit(f"expected at least 5 integration tests, got {passed}")
        if SECRET_PATTERN.search(combined):
            raise SystemExit("secret token appeared in test output")

        leftovers = [p.name for p in tmpdir.glob("harness-mcp-oauth-*")]
        if leftovers:
            raise SystemExit(f"OAuth temp files were not cleaned up: {leftovers}")

        summary = state.summary()
        assert summary["authorize_calls"] >= 6, summary
        assert summary["token_calls"] >= 8, summary
        assert summary["register_calls"] >= 1, summary
        assert summary["revocation_calls"] >= 5, summary
        assert summary["pkce_failures"] == 0, summary
        assert summary["auth_failures"] == 0, summary
        assert "dynamic-client-1" in summary["clients"], summary
        assert summary["challenges"] >= 6, summary
        assert summary["prm_root_mode"] == "origin", summary
        assert summary["prm_root_fallback_404s"] >= 1, summary
        assert summary["prm_root_mismatch_served"] >= 1, summary

        credential_dir = config_home / "harness" / "mcp-oauth"
        if credential_dir.exists():
            assert (credential_dir.stat().st_mode & 0o777) == 0o700, oct(credential_dir.stat().st_mode)
            for path in credential_dir.iterdir():
                assert (path.stat().st_mode & 0o777) == 0o600, (path, oct(path.stat().st_mode))

        print(f"ok: pure blood tests passed")
        print(f"ok: {passed} integration tests passed against {base}")
        print(f"ok: fixture counters {summary}")
        print("ok: no secrets in output; temp files cleaned; credential modes 0600")

        binary = Path(os.environ.get("HARNESS_BINARY", str(ROOT / "harness"))).resolve()
        cli_env = env.copy()
        cli_env.pop("BLOOD_NO_VERDICT_CACHE", None)
        cli_env.pop("BLOOD_TEST_TIMEOUT_MS", None)
        cli_env.pop("HARNESS_MCP_OAUTH_FIXTURE", None)
        cli_root = root / "cli"
        cli_config = cli_root / "config" / "harness"
        cli_config.mkdir(parents=True)
        mcp_config = cli_config / "mcp.json"
        mcp_config.write_text(json.dumps({"format_version": 1, "servers": [{
            "name": "oauth-fixture", "transport": "http", "url": base + "/mcp",
            "enabled": True, "timeout_ms": 5000, "oauth": True,
            "oauth_client_mode": "dynamic", "oauth_paste": True,
            "oauth_redirect_uri": "http://127.0.0.1:8976/callback", "oauth_scope": "read",
        }]}))
        mcp_config.chmod(0o600)
        cli_env["XDG_CONFIG_HOME"] = str(cli_root / "config")
        cli_env["HOME"] = str(cli_root / "home")
        (cli_root / "home").mkdir()
        proc = subprocess.Popen([str(binary), "mcp", "oauth", "login", "oauth-fixture"],
                                env=cli_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        auth_url = ""
        deadline = time.time() + 30
        stderr_lines: list[str] = []
        while time.time() < deadline:
            line = proc.stderr.readline()
            if not line:
                break
            stderr_lines.append(line)
            if line.startswith("Open "):
                auth_url = line[5:].strip()
            if "Paste the redirect URL" in line:
                break
        if not auth_url:
            proc.kill()
            raise SystemExit(f"OAuth login did not print authorization URL: {stderr_lines}")
        parsed_auth = urllib.parse.urlsplit(auth_url)
        query = urllib.parse.parse_qs(parsed_auth.query)
        state = query.get("state", [""])[0]
        assert state and parsed_auth.path == "/authorize", auth_url
        with urllib.request.urlopen(auth_url, timeout=10) as response:
            assert response.status == 200
        redirect_url = f"http://127.0.0.1:8976/callback?code=code-{state}&state={state}"
        stdout, stderr = proc.communicate(redirect_url + "\n", timeout=30)
        if proc.returncode != 0:
            raise SystemExit(f"OAuth CLI login failed: {proc.returncode} {stdout} {stderr}")
        if SECRET_PATTERN.search(stdout + stderr):
            raise SystemExit("OAuth CLI leaked a secret")
        status = subprocess.run([str(binary), "mcp", "oauth", "status", "oauth-fixture"],
                                env=cli_env, capture_output=True, text=True, timeout=30)
        if status.returncode != 0 or "authenticated oauth-fixture" not in status.stdout or SECRET_PATTERN.search(status.stdout):
            raise SystemExit(f"OAuth status failed: {status.returncode} {status.stdout} {status.stderr}")
        auth_alias = subprocess.run([str(binary), "mcp", "auth", "status", "oauth-fixture"],
                                    env=cli_env, capture_output=True, text=True, timeout=30)
        if auth_alias.returncode != 0 or "authenticated oauth-fixture" not in auth_alias.stdout or SECRET_PATTERN.search(auth_alias.stdout):
            raise SystemExit(f"OAuth auth alias failed: {auth_alias.returncode} {auth_alias.stdout} {auth_alias.stderr}")
        cli_env["XDG_STATE_HOME"] = str(cli_root / "state")
        pending_dir = cli_root / "state" / "harness" / "mcp" / "pending"
        begin = subprocess.run([str(binary), "mcp", "auth", "begin", "oauth-fixture", "--scope", "read", "--json"],
                               env=cli_env, capture_output=True, text=True, timeout=30)
        if begin.returncode != 0 or SECRET_PATTERN.search(begin.stdout + begin.stderr):
            raise SystemExit(f"OAuth auth begin failed: {begin.returncode} {begin.stdout} {begin.stderr}")
        begin_data = json.loads(begin.stdout)
        step_url = begin_data.get("authorization_url", "")
        step_state = begin_data.get("state", "")
        pending_files = sorted(pending_dir.glob("*.json")) if pending_dir.exists() else []
        if not step_url or not step_state or len(pending_files) != 1 or (pending_files[0].stat().st_mode & 0o777) != 0o600:
            raise SystemExit(f"OAuth auth begin state invalid: {begin.stdout} {pending_files}")
        with urllib.request.urlopen(step_url, timeout=10) as response:
            assert response.status == 200
        step_redirect = f"http://127.0.0.1:8976/callback?code=code-{step_state}&state={step_state}"
        complete = subprocess.run([str(binary), "mcp", "auth", "complete", "oauth-fixture", step_redirect, "--json"],
                                  env=cli_env, capture_output=True, text=True, timeout=30)
        if complete.returncode != 0 or SECRET_PATTERN.search(complete.stdout + complete.stderr):
            raise SystemExit(f"OAuth auth complete failed: {complete.returncode} {complete.stdout} {complete.stderr}")
        complete_data = json.loads(complete.stdout)
        if complete_data.get("status") != "authenticated" or list(pending_dir.glob("*.json")) != []:
            raise SystemExit(f"OAuth auth complete state invalid: {complete.stdout}")
        step_status = subprocess.run([str(binary), "mcp", "auth", "status", "oauth-fixture"],
                                     env=cli_env, capture_output=True, text=True, timeout=30)
        if step_status.returncode != 0 or "authenticated oauth-fixture" not in step_status.stdout:
            raise SystemExit(f"OAuth stepwise status failed: {step_status.returncode} {step_status.stdout} {step_status.stderr}")
        begin_cancel = subprocess.run([str(binary), "mcp", "auth", "begin", "oauth-fixture", "--json"],
                                      env=cli_env, capture_output=True, text=True, timeout=30)
        cancel = subprocess.run([str(binary), "mcp", "auth", "cancel", "oauth-fixture"],
                                env=cli_env, capture_output=True, text=True, timeout=30)
        if begin_cancel.returncode != 0 or cancel.returncode != 0 or list(pending_dir.glob("*.json")) != []:
            raise SystemExit(f"OAuth auth cancel failed: {begin_cancel.returncode} {cancel.returncode}")
        tools = subprocess.run([str(binary), "mcp", "tools", "oauth-fixture"],
                               env=cli_env, capture_output=True, text=True, timeout=30)
        if tools.returncode != 0 or '"name":"oauth_echo"' not in tools.stdout:
            raise SystemExit(f"runtime OAuth bearer injection failed: {tools.returncode} {tools.stdout} {tools.stderr}")
        refresh = subprocess.run([str(binary), "mcp", "oauth", "refresh", "oauth-fixture"],
                                 env=cli_env, capture_output=True, text=True, timeout=30)
        if refresh.returncode != 0 or "refreshed oauth-fixture" not in refresh.stdout:
            raise SystemExit(f"OAuth refresh failed: {refresh.returncode} {refresh.stdout} {refresh.stderr}")
        escalate = subprocess.run([str(binary), "mcp", "oauth", "escalate", "oauth-fixture", "--scope", "read write"],
                                  env=cli_env, capture_output=True, text=True, timeout=30)
        if escalate.returncode != 0 or "escalated oauth-fixture" not in escalate.stdout:
            raise SystemExit(f"OAuth escalate failed: {escalate.returncode} {escalate.stdout} {escalate.stderr}")
        logout = subprocess.run([str(binary), "mcp", "logout", "oauth-fixture"],
                                env=cli_env, capture_output=True, text=True, timeout=30)
        if logout.returncode != 0 or "logged out oauth-fixture" not in logout.stdout:
            raise SystemExit(f"OAuth logout failed: {logout.returncode} {logout.stdout} {logout.stderr}")
        tools_after = subprocess.run([str(binary), "mcp", "tools", "oauth-fixture"],
                                     env=cli_env, capture_output=True, text=True, timeout=30)
        if tools_after.returncode == 0:
            raise SystemExit("OAuth logout left runtime bearer usable")
        print("ok: CLI OAuth login/status/runtime bearer/refresh/escalate/logout checks passed")
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
