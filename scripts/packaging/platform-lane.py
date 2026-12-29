#!/usr/bin/env python3
"""Run one pinned platform lane: toolchain check, platform tests, core binary
builds, and clean-home installer smoke.

This script is intentionally host-agnostic Python so the same steps run on
Linux, macOS, Windows, and a self-hosted Termux runner. It writes only to
--out-dir and a temporary clean-home tree; it does not modify the repository
binaries.
"""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def load_lane(project: Path, name: str) -> dict:
    data = json.loads((project / "scripts/packaging/platform-matrix.json").read_text())
    for lane in data["lanes"]:
        if lane["name"] == name:
            return {"version": data["toolchain_version"], "source": data["source"], "lane": lane}
    raise SystemExit(f"unknown platform lane: {name}")


def normalize_arch(value: str) -> str:
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(value.lower(), value.lower())


def host_matches(lane: dict) -> bool:
    machine = normalize_arch(platform.machine())
    arch_ok = normalize_arch(lane["runtime_arch"]) == machine
    termux = bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", "")
    return platform.system().lower() == lane["runtime_os"] and arch_ok and termux == bool(lane["termux"])


def run(argv, cwd: Path, env=None, timeout=600, capture=True):
    print("+", " ".join(str(part) for part in argv), flush=True)
    result = subprocess.run(
        [str(part) for part in argv],
        cwd=str(cwd),
        env=env,
        capture_output=capture,
        text=True,
        timeout=timeout,
    )
    if result.returncode != 0:
        if capture:
            print(result.stdout[-3000:], file=sys.stderr)
            print(result.stderr[-3000:], file=sys.stderr)
        raise AssertionError(f"{argv[0]} exited {result.returncode}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--lane", required=True)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--skip-host-check", action="store_true")
    args = parser.parse_args()
    project = args.project.resolve()
    resolved = load_lane(project, args.lane)
    lane = resolved["lane"]
    if not args.skip_host_check and not host_matches(lane):
        raise SystemExit(
            f"lane {lane['name']} expects {lane['runtime_os']}/{lane['runtime_arch']}"
            f"{'/termux' if lane['termux'] else ''}, got {platform.system()}/{platform.machine()}"
        )
    out = args.out_dir.resolve() if args.out_dir else Path(tempfile.mkdtemp(prefix="harness-lane-"))
    out.mkdir(parents=True, exist_ok=True)
    checks = []

    def record(name, condition, detail=None):
        if not condition:
            raise AssertionError(f"{name}: {detail!r}")
        checks.append(name)
        print(f"ok: {name}", flush=True)

    version = run(["blood", "--version"], project).stdout.strip()
    record("pinned Blood version matches lane", resolved["version"] in version, version)
    check = run(["blood", "check", "--all-errors"], project, timeout=900)
    record("blood check --all-errors passes", check.returncode == 0)
    tests = [str(project / item) for item in lane["tests"]]
    run(["blood", "test", *tests, "--timeout", "60"], project, timeout=900)
    record("lane platform/pty/shell/manager tests pass", True)
    host = {
        "system": platform.system(),
        "machine": platform.machine(),
        "release": platform.release(),
        "termux": bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", ""),
        "expected_probe": {
            "platform": lane["probe_platform"],
            "shell": lane["probe_shell"],
            "pty": lane["probe_pty"],
            "process_cleanup": lane["probe_cleanup"],
        },
    }
    (out / "platform-host.json").write_text(json.dumps(host, indent=2) + "\n")

    exe_suffix = ".exe" if os.name == "nt" else ""
    bin_dir = out / "bin"
    bin_dir.mkdir(exist_ok=True)
    harness_bin = bin_dir / f"harness{exe_suffix}"
    manager_bin = bin_dir / f"harness-manager{exe_suffix}"
    for entry, target in (
        ("harness.app.main", harness_bin),
        ("harness.manager.main", manager_bin),
    ):
        run(["blood", "build", "--lto", "thin", "--opt", "3", entry, "-o", target], project, timeout=900)
    version_out = run([harness_bin, "--version"], project).stdout.strip()
    record("built harness reports version", version_out == "harness 0.1.0", version_out)

    clean = Path(tempfile.mkdtemp(prefix="harness-lane-home-"))
    try:
        home = clean / "home"
        config = clean / "config"
        state = clean / "state"
        tmp = clean / "tmp"
        for directory in (home, config, state, tmp):
            directory.mkdir(parents=True)
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(config),
            "XDG_STATE_HOME": str(state),
            "TMPDIR": str(tmp),
            "TEMP": str(tmp),
            "TMP": str(tmp),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "HARNESS_MANAGER": str(manager_bin),
        }
        install = run([harness_bin, "install", "--yes", "--json", "--profile", "minimal"], project, env=env, timeout=300)
        plan = json.loads(install.stdout)
        record("clean-home installer apply succeeds", plan.get("ok") is True and plan.get("profile") == "minimal", plan)
        doctor = run([harness_bin, "doctor", "--json"], project, env=env, timeout=180)
        report = json.loads(doctor.stdout)
        record("clean-home doctor passes", report.get("ok") is True, report)
    finally:
        shutil.rmtree(clean, ignore_errors=True)

    result = {
        "ok": True,
        "lane": lane["name"],
        "host": f"{platform.system()}/{platform.machine()}",
        "status": lane["status"],
        "checks": checks,
        "host_probe_expectation": host,
    }
    (out / "platform-lane.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"ok: {len(checks)} {lane['name']} lane checks")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
