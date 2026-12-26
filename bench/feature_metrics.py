#!/usr/bin/env python3
"""Feature latency scorecard for HarneSSS.

Measures reproducible, non-network, locally fixture-driven paths that are not
covered by the startup/dispatch microbenchmarks:

- provider streaming (built-in fake provider, JSON v1 stream)
- Code Mode execution (harness-codemode)
- MCP stdio handshake + tools/list (local fixture)
- extension discovery overhead (installed v2 fixture)
- package listing and installer plan/apply timing

Each measurement verifies its output invariant before recording timings.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import bench_support

ROOT = Path(__file__).resolve().parent.parent


def isolated_env(base: Path) -> dict:
    env = os.environ.copy()
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        path = base / key.lower()
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    env["LANG"] = "C.UTF-8"
    env["LC_ALL"] = "C.UTF-8"
    return env


def run_checked(cmd, env, invariant, timeout=30, cwd=None):
    completed = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if completed.returncode != 0:
        raise RuntimeError(f"{cmd}: exit {completed.returncode}: {completed.stderr[-300:]}")
    if not invariant(completed.stdout, completed.stderr):
        raise RuntimeError(f"{cmd}: output invariant failed: {completed.stdout[:300]!r} {completed.stderr[:200]!r}")
    return completed


def measure(cmd, env, invariant, reps, timeout=30, cwd=None):
    run_checked(cmd, env, invariant, timeout, cwd)
    times = []
    for _ in range(reps):
        started = time.perf_counter()
        run_checked(cmd, env, invariant, timeout, cwd)
        times.append((time.perf_counter() - started) * 1000.0)
    summary = bench_support.summarize_ms(times)
    return bench_support.measurement_row(cmd, summary, reps)


def prepare_extension(base: Path, env: dict, harness: Path):
    entry = base / "v2ext"
    fixture = ROOT / "tests/fixtures/extension_v2_plugin.py"
    entry.write_bytes(fixture.read_bytes())
    entry.chmod(0o755)
    manifest = {
        "id": "v2ext",
        "version": "1.0.0",
        "api_version": 2,
        "entry_point": "bin/v2ext",
        "capabilities": ["tools", "hooks", "providers", "mcp", "ui"],
        "permissions": [],
        "dependencies": [],
        "sha256": bench_support.file_sha256(entry),
        "config_schema": {"type": "object", "properties": {}},
        "hooks": [{"event": "session_start"}],
        "renderers": [{"target": "tool", "name": "echo_text"}],
    }
    manifest_path = base / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    completed = subprocess.run(
        [str(harness), "extension", "install", str(manifest_path), str(entry), "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"extension fixture install failed: {completed.stderr[-400:]}")


def prepare_mcp(base: Path, env: dict, harness: Path):
    fixture = ROOT / "tests/mcp_fixture.py"
    config_dir = base / "xdg_config_home" / "harness"
    config_dir.mkdir(parents=True, exist_ok=True)
    config = config_dir / "mcp.json"
    payload = {
        "format_version": 1,
        "servers": [{
            "name": "fixture",
            "transport": "stdio",
            "command": sys.executable,
            "args": ["-u", str(fixture)],
            "timeout_ms": 5000,
        }],
    }
    config.write_text(json.dumps(payload, separators=(",", ":")))
    config.chmod(0o600)


def main() -> int:
    harness = (ROOT / "harness").resolve()
    codemode = (ROOT / "harness-codemode").resolve()
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evidence/phase17/performance/features.json"
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    with tempfile.TemporaryDirectory(prefix="harness-feature-scorecard-") as temporary:
        base = Path(temporary)
        ws = base / "workspace"
        ws.mkdir()
        shutil.copy2(ROOT / "LICENSE", ws / "LICENSE")
        env = isolated_env(base)
        prepare_mcp(base, env, harness)
        prepare_extension(base, env, harness)

        features = {}
        features["provider_streaming"] = measure(
            [harness, "ask", "--fake", "--json", "--no-session", "--", "hello"],
            env,
            lambda out, err: not err and '"event":"done"' in out,
            reps,
            cwd=ws,
        )
        features["codemode"] = measure(
            [codemode, "--code", "return 42;", "--json", "--workspace", str(ws)],
            env,
            lambda out, err: not err and ("42" in out),
            reps,
            cwd=ws,
        )
        features["mcp_stdio_tools"] = measure(
            [harness, "mcp", "tools", "fixture", "--json"],
            env,
            lambda out, err: not err and '"name":"echo"' in out,
            reps,
            timeout=30,
            cwd=ws,
        )
        features["extension_discover"] = measure(
            [harness, "extension", "discover", "--json"],
            env,
            lambda out, err: not err and "v2ext" in out,
            reps,
            cwd=ws,
        )
        features["package_list"] = measure(
            [harness, "package", "list", "--json"],
            env,
            lambda out, err: not err and "format_version" in out,
            reps,
            cwd=ws,
        )
        features["installer_plan"] = measure(
            [harness, "install", "--dry-run", "--json", "--profile", "recommended"],
            env,
            lambda out, err: not err and '"ok":true' in out,
            reps,
            cwd=ws,
        )
        # Apply into a fresh environment once; repeated applies are idempotent
        # but the plan operation is the steady-state path.
        apply_base = Path(tempfile.mkdtemp(prefix="harness-installer-apply-"))
        try:
            apply_env = isolated_env(apply_base)
            apply_ws = apply_base / "workspace"
            apply_ws.mkdir()
            completed = subprocess.run(
                [str(harness), "install", "--yes", "--json", "--profile", "recommended"],
                cwd=apply_ws,
                env=apply_env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if completed.returncode != 0:
                raise RuntimeError(f"installer apply failed: {completed.stderr[-300:]}")
            apply_times = []
            for _ in range(min(3, reps)):
                started = time.perf_counter()
                completed = subprocess.run(
                    [str(harness), "install", "--yes", "--json", "--profile", "recommended"],
                    cwd=apply_ws,
                    env=apply_env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if completed.returncode != 0 or '"ok":true' not in completed.stdout:
                    raise RuntimeError(f"installer reapply failed: {completed.stderr[-300:]}")
                apply_times.append((time.perf_counter() - started) * 1000.0)
            apply_summary = bench_support.summarize_ms(apply_times)
            features["installer_apply"] = bench_support.measurement_row(
                [harness, "install", "--yes", "--json", "--profile", "recommended"], apply_summary, len(apply_times))
        finally:
            shutil.rmtree(apply_base, ignore_errors=True)

        report = {
            "format_version": 1,
            "harness_sha256": bench_support.file_sha256(harness),
            "codemode_sha256": bench_support.file_sha256(codemode),
            "features": features,
        }
    bench_support.write_json(out_path, report)
    for name, row in report["features"].items():
        print(f"{name}: median={row['median_ms']:.2f} ms p95={row['p95_ms']:.2f} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
