#!/usr/bin/env python3
"""Validate the platform CI matrix metadata, workflow lanes, and local probe.

Usage:
  python3 tests/platform_matrix_integration.py --project . --output evidence/phase16/platform-matrix.json
"""
import argparse
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--probe", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    checks = []
    gaps = []

    def check(name, condition, detail=None):
        if not condition:
            raise AssertionError(f"{name}: {detail!r}")
        checks.append(name)

    matrix_path = project / "scripts/packaging/platform-matrix.json"
    matrix = json.loads(matrix_path.read_text())
    check("platform matrix format_version is 1", matrix.get("format_version") == 1, matrix)
    check("platform matrix pins Blood 0.0.28", matrix.get("toolchain_version") == "0.0.28", matrix)
    version = matrix["toolchain_version"]
    lanes = {lane["name"]: lane for lane in matrix["lanes"]}
    expected = ("linux-x86_64-v3", "linux-arm64", "macos-arm64", "windows-x86_64", "termux-aarch64")
    check("platform matrix defines every claimed lane", tuple(lanes) == expected, tuple(lanes))

    lock = {}
    for line in (project / "toolchain.lock").read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            lock[key] = value
    workspace = (project / "workspace.blood").read_text()
    workspace_match = re.search(r'toolchain:\s*"([^"]+)"', workspace)
    workspace_version = workspace_match.group(1) if workspace_match else None
    check("workspace pins the platform matrix Blood version", workspace_version == version, workspace_version)
    check("toolchain.lock pins the platform matrix Blood version", lock.get("blood_version") == version, lock)
    expected_archive = f"blood-{version}-linux-x86_64.tar.gz"
    check("toolchain.lock archive/source/digest are internally consistent",
          lock.get("platform") == "linux-x86_64"
          and lock.get("archive") == expected_archive
          and lock.get("source") == f"https://github.com/anomalyco/blood/releases/download/v{version}/{expected_archive}"
          and re.fullmatch(r"[0-9a-f]{64}", lock.get("sha256", "")) is not None,
          lock)
    check("platform matrix source matches the pinned Blood version",
          matrix.get("source") == f"https://github.com/anomalyco/blood/releases/download/v{version}", matrix.get("source"))
    for name, lane in lanes.items():
        archive = lane.get("toolchain_archive", "")
        if archive:
            check(f"{name} archive matches pinned Blood version", f"-{version}-" in archive, archive)
    for workflow_name in ("ci.yml", "release.yml"):
        workflow_text = (project / ".github/workflows" / workflow_name).read_text()
        check(f"{workflow_name} pins BLOOD_VERSION {version}", f"BLOOD_VERSION: {version}" in workflow_text, workflow_name)
    package_lock = (project / "package.lock").read_text()
    refs = set(re.findall(r'ref:\s*"([^"]+)"', package_lock))
    commits = set(re.findall(r'commit:\s*"([^"]+)"', package_lock))
    check("package.lock refs match the pinned Blood version", refs == {f"refs/tags/v{version}"}, refs)
    check("package.lock commits are consistent 40-hex SHAs",
          len(commits) == 1 and all(re.fullmatch(r"[0-9a-f]{40}", commit) for commit in commits),
          commits)
    for name, lane in lanes.items():
        check(f"{name} lane records runner and archive metadata",
              bool(lane.get("runner")) and bool(lane.get("runtime_os")) and bool(lane.get("runtime_arch"))
              and bool(lane.get("probe_platform")) and bool(lane.get("status")), lane)
        if lane["status"] != "local-verified":
            gaps.append({"lane": name, "status": lane["status"], "limitation": lane["limitation"]})
    baseline = lanes["linux-x86_64-v3"]
    check("baseline lane has a pinned toolchain digest and local verification",
          len(baseline["toolchain_sha256"]) == 64 and baseline["status"] == "local-verified", baseline)
    check("baseline lane matches toolchain.lock archive and digest",
          baseline["toolchain_archive"] == lock.get("archive")
          and baseline["toolchain_sha256"] == lock.get("sha256"), baseline)
    for name in ("linux-arm64", "macos-arm64", "windows-x86_64"):
        check(f"{name} lane requires an external pinned digest variable",
              bool(lanes[name]["toolchain_sha256_env"]) and lanes[name]["toolchain_sha256"] == "",
              lanes[name])

    workflow = (project / ".github/workflows/ci.yml").read_text()
    for token in (
        "platform-lanes",
        "HARNESS_PLATFORM_MATRIX",
        "scripts/packaging/platform_toolchain.py",
        "scripts/packaging/platform-lane.py",
        "scripts/packaging/platform-matrix.json",
        "ubuntu-24.04-arm",
        "macos-15",
        "windows-2025",
        "self-hosted-termux",
        "platform_matrix_integration.py",
    ):
        check(f"CI workflow contains platform matrix token {token}", token in workflow, token)
    for name in expected:
        check(f"CI workflow names lane {name}", f"name: {name}" in workflow, name)

    for script in ("scripts/packaging/platform_toolchain.py", "scripts/packaging/platform-lane.py"):
        result = subprocess.run([sys.executable, "-m", "py_compile", str(project / script)], capture_output=True, text=True)
        check(f"{script} compiles", result.returncode == 0, result.stderr)

    plan = subprocess.run(
        [sys.executable, str(project / "scripts/packaging/platform_toolchain.py"),
         "--project", str(project), "--lane", "linux-x86_64-v3", "--print-plan"],
        capture_output=True, text=True,
    )
    check("toolchain planner prints baseline plan", plan.returncode == 0
          and json.loads(plan.stdout)["pinned_sha256"] is True, plan.stderr)
    missing = subprocess.run(
        [sys.executable, str(project / "scripts/packaging/platform_toolchain.py"),
         "--project", str(project), "--lane", "linux-arm64"],
        capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    check("toolchain installer refuses a lane without a pinned digest",
          missing.returncode != 0 and "SILENT" not in missing.stderr and "pinned toolchain SHA-256 is missing" in missing.stderr,
          missing.stderr)

    host = {
        "system": platform.system(),
        "machine": platform.machine(),
        "release": platform.release(),
        "termux": bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", ""),
    }
    expected_platform = {
        "Linux": "linux-x64",
        "Darwin": "macos-arm64",
        "Windows": "windows-x64",
    }.get(host["system"], "other")
    check("local matrix probe maps the running host to a declared probe platform",
          expected_platform != "other" or host["machine"] not in ("x86_64", "AMD64", "arm64", "aarch64"),
          host)
    probe = None
    if args.probe:
        probe = json.loads(args.probe.read_text())
        check("local probe reports the running platform", probe["platform"] == expected_platform, probe)
        check("local probe reports required capability groups",
              all(key in probe for key in ("path", "shell", "process_cleanup", "pty", "clipboard", "terminal_image")),
              probe)
        check("local probe clipboard images are explicitly unsupported",
              probe["clipboard"]["image"] is False, probe["clipboard"])

    report = {
        "ok": True,
        "checks": checks,
        "toolchain_version": matrix["toolchain_version"],
        "lanes": [
            {
                "name": lane["name"],
                "runner": lane["runner"],
                "status": lane["status"],
                "pinned_toolchain": bool(lane["toolchain_sha256"]),
                "limitation": lane["limitation"],
            }
            for lane in matrix["lanes"]
        ],
        "host": host,
        "probe": probe,
        "external_runner_gaps": gaps,
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"ok: {len(checks)} platform matrix checks")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
