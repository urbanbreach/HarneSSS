#!/usr/bin/env python3
"""Measure cold startup as far as the host permits.

A true system-wide cold-page-cache run requires root to write
/proc/sys/vm/drop_caches. When that is unavailable, this script records the
skip explicitly and measures a clearly-labeled file-scoped cold variant:
POSIX_FADV_DONTNEED on the release binaries before each run. Results are
separate: warm, file-scoped cold, and (when possible) system-wide cold.
All timings use the repository's posix_spawn C runner so wall time excludes
Python subprocess overhead.
"""
import argparse
import ctypes
import json
import os
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path

import bench_support

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent
BINARIES = (
    "harness",
    "harness-runtime",
    "harness-manager",
    "harness-acp",
    "harness-native",
    "harness-find",
    "harness-find-fd",
    "harness-json",
    "harness-json-jq",
    "harness-pick",
    "harness-pick-fzf",
    "harness-diff",
    "harness-web-search",
    "harness-echo",
)
POSIX_FADV_DONTNEED = 4


def fadvise_dontneed(path: Path) -> bool:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        return libc.posix_fadvise(fd, ctypes.c_long(0), ctypes.c_long(0), int(POSIX_FADV_DONTNEED)) == 0
    finally:
        os.close(fd)


def system_drop_available() -> tuple[bool, str]:
    target = Path("/proc/sys/vm/drop_caches")
    try:
        with target.open("w") as handle:
            handle.write("3\n")
        return True, "wrote 3 to /proc/sys/vm/drop_caches"
    except OSError as error:
        return False, f"cannot drop system page cache: {error}"


def ensure_runner(project: Path, work: Path) -> Path:
    return bench_support.build_runner(
        project / "bench/runner.c", work / "runner",
        cflags=("-O2", "-Wall", "-Wextra", "-Werror"), force=True,
    )


def run_once(runner: Path, harness: Path, args: list[str], root: Path, label: str, pin_cpu: int | None) -> tuple[float, str]:
    env = bench_support.isolated_env(root, tmpdir=root / "tmp")
    (root / "workspace").mkdir(exist_ok=True)
    capdir = root / "capture"
    capdir.mkdir(exist_ok=True)
    env["HARNES_CAPTURE_DIR"] = str(capdir)
    if pin_cpu is not None:
        env["HARNES_CPU_PIN"] = str(pin_cpu)
    proc = subprocess.run(
        [str(runner), str(harness), *args], cwd=str(root / "workspace"), env=env,
        capture_output=True, text=True, timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{label} runner failed rc={proc.returncode} stderr={proc.stderr[:300]!r}")
    try:
        measured = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as error:
        raise RuntimeError(f"{label} runner output invalid: {proc.stdout[:300]!r}") from error
    stdout_path = Path(measured["stdout_path"])
    stderr_path = Path(measured["stderr_path"])
    try:
        stdout_bytes = stdout_path.read_bytes()
        stderr_bytes = stderr_path.read_bytes()
    finally:
        stdout_path.unlink(missing_ok=True)
        stderr_path.unlink(missing_ok=True)
    if measured["exit_code"] != 0 or stderr_bytes:
        raise RuntimeError(f"{label} failed rc={measured['exit_code']} stderr={stderr_bytes[:200]!r}")
    return measured["wall_ns"] / 1_000_000, stdout_bytes.decode("utf-8", "replace")


def summarize(values: list[float]) -> dict:
    return {**bench_support.summarize_ms(values),
            "stdev_ms": statistics.pstdev(values) if len(values) > 1 else 0.0}


def measure(harness: Path, project: Path, reps: int = 30) -> dict:
    harness = harness.resolve()
    project = project.resolve()
    binary_paths = [project / name for name in BINARIES if (project / name).is_file()]
    if harness not in binary_paths:
        binary_paths.insert(0, harness)
    results = {"warm": {}, "file_scoped_cold": {}}
    system_available, system_reason = system_drop_available()
    pin_cpu = bench_support.choose_cpu_pin(RuntimeError)
    results["cpu_pin"] = pin_cpu
    root = Path(tempfile.mkdtemp(prefix="harness-cold-cache-"))
    try:
        for name in ("home", "config", "state", "data", "cache", "tmp", "workspace", "capture"):
            (root / name).mkdir()
        runner = ensure_runner(project, root)
        for metric, args in (("version", ["--version"]), ("help", ["--help"])):
            warmup_ms, expected = run_once(runner, harness, args, root, f"warm {metric}", pin_cpu)
            warm = []
            outputs_ok = True
            for _ in range(reps):
                elapsed, output = run_once(runner, harness, args, root, f"warm {metric}", pin_cpu)
                warm.append(elapsed)
                outputs_ok = outputs_ok and output == expected
            results["warm"][metric] = {
                **summarize(warm),
                "output_verified": outputs_ok,
                "warmup_ms": warmup_ms,
                "output_sha256": bench_support.bytes_sha256(expected.encode()),
            }
            cold = []
            evictions = 0
            for _ in range(reps):
                for path in binary_paths:
                    if fadvise_dontneed(path):
                        evictions += 1
                elapsed, output = run_once(runner, harness, args, root, f"file-scoped cold {metric}", pin_cpu)
                cold.append(elapsed)
                outputs_ok = outputs_ok and output == expected
            results["file_scoped_cold"][metric] = {
                **summarize(cold),
                "output_verified": outputs_ok,
                "evictions": evictions,
                "evicted_paths": [str(p.relative_to(project)) for p in binary_paths],
                "method": "posix_fadvise(POSIX_FADV_DONTNEED) on release binaries before each run",
            }
    finally:
        shutil.rmtree(root, ignore_errors=True)

    system_wide = {"measured": False, "available": system_available, "reason": system_reason}
    if system_available:
        system_wide["metrics"] = {}
        system_root = Path(tempfile.mkdtemp(prefix="harness-system-cold-"))
        try:
            for name in ("home", "config", "state", "data", "cache", "tmp", "workspace", "capture"):
                (system_root / name).mkdir()
            runner = ensure_runner(project, system_root)
            for metric, args in (("version", ["--version"]), ("help", ["--help"])):
                expected = run_once(runner, harness, args, system_root, f"system-wide warm {metric}", pin_cpu)[1]
                samples = []
                outputs_ok = True
                for _ in range(reps):
                    ok, why = system_drop_available()
                    if not ok:
                        raise RuntimeError(why)
                    elapsed, output = run_once(runner, harness, args, system_root, f"system-wide cold {metric}", pin_cpu)
                    samples.append(elapsed)
                    outputs_ok = outputs_ok and output == expected
                system_wide["metrics"][metric] = {
                    **summarize(samples),
                    "output_verified": outputs_ok,
                    "method": "write 3 to /proc/sys/vm/drop_caches before each run",
                }
            system_wide["measured"] = True
        finally:
            shutil.rmtree(system_root, ignore_errors=True)
    results["system_wide_cold"] = system_wide
    unverified = []
    for group in ("warm", "file_scoped_cold"):
        for metric, row in results[group].items():
            if not row.get("output_verified"):
                unverified.append(f"{group}.{metric}")
    if system_wide.get("measured"):
        for metric, row in system_wide.get("metrics", {}).items():
            if not row.get("output_verified"):
                unverified.append(f"system_wide_cold.{metric}")
    if unverified:
        raise RuntimeError(f"cold-cache output verification failed: {unverified}")
    results["methodology"] = (
        "C posix_spawn runner wall timings with verified stdout and empty stderr; warm and "
        "file-scoped-cold (per-binary POSIX_FADV_DONTNEED before each run) are reported "
        "separately; system-wide cold-cache is reported only when a supported environment "
        "can write /proc/sys/vm/drop_caches and is never inferred from fresh HOME or "
        "file-scoped eviction; measured children are pinned to one CPU via runner "
        "sched_setaffinity to remove migration/frequency noise."
    )
    results["harness"] = str(harness)
    results["harness_sha256"] = bench_support.file_sha256(harness)
    results["reps"] = reps
    results["created_utc"] = bench_support.utc_now_z()
    results["uid"] = os.geteuid()
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", type=Path, default=DEFAULT_PROJECT / "harness")
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--reps", type=int, default=30)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = measure(args.harness, args.project, reps=args.reps)
    if args.out:
        bench_support.write_json(args.out, result)
    print(json.dumps({
        "ok": True,
        "warm": {key: row["median_ms"] for key, row in result["warm"].items()},
        "file_scoped_cold": {key: row["median_ms"] for key, row in result["file_scoped_cold"].items()},
        "system_wide_cold": result["system_wide_cold"],
    }, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    bench_support.cli_main(main)
