#!/usr/bin/env python3
"""Measure interactive idle RSS of the TUI in an isolated PTY.

Runs `harness tui --fake` with a clean HOME/XDG/state environment, waits for
the first rendered frame plus a settle interval, sums VmRSS over the launcher
and any delegated runtime process tree, then exits through `/quit` and checks
that the process exited cleanly. No credential or network path is exercised.
"""
import argparse
import fcntl
import json
import os
import pty
import select
import shutil
import signal
import statistics
import struct
import subprocess
import tempfile
import termios
import time
from pathlib import Path

import bench_support

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent
MAX_IDLE_RSS_KIB = 64 * 1024


def measure_once(harness: Path, settle_ms: int) -> tuple[int, list[dict], int]:
    root = Path(tempfile.mkdtemp(prefix="harness-idle-rss-"))
    master = slave = None
    proc = None
    try:
        for name in ("home", "config", "state", "data", "cache", "tmp", "workspace"):
            (root / name).mkdir()
        env = bench_support.isolated_env(
            root, tmpdir=root / "tmp", extra={"TERM": "xterm-256color", "COLORTERM": "truecolor"})
        master, slave = pty.openpty()
        winsize = struct.pack("HHHH", 30, 100, 0, 0)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, winsize)
        proc = subprocess.Popen(
            [str(harness), "tui", "--fake"],
            stdin=slave, stdout=slave, stderr=slave, cwd=str(root / "workspace"),
            env=env, start_new_session=True, close_fds=True,
        )
        os.close(slave)
        slave = None
        output = b""
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and len(output) < 256:
            ready, _, _ = select.select([master], [], [], 0.2)
            if not ready:
                continue
            try:
                chunk = os.read(master, 65536)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
        if len(output) < 32:
            raise RuntimeError(f"TUI produced no startup frame (rc={proc.poll()})")
        time.sleep(settle_ms / 1000.0)
        if proc.poll() is not None:
            raise RuntimeError(f"TUI exited before idle sample (rc={proc.returncode})")
        rss, rows = bench_support.tree_rss_kib(proc.pid)
        os.write(master, b"/quit\r")
        try:
            code = proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            raise RuntimeError("TUI did not exit after /quit")
        if code != 0:
            raise RuntimeError(f"TUI exited with rc={code} after /quit")
        # Drain the PTY so the child's final writes do not block anything.
        try:
            while select.select([master], [], [], 0.1)[0]:
                if not os.read(master, 65536):
                    break
        except OSError:
            pass
        return rss, rows, code
    finally:
        if slave is not None:
            os.close(slave)
        if master is not None:
            os.close(master)
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=5)
        shutil.rmtree(root, ignore_errors=True)


def measure(harness: Path, reps: int = 30, settle_ms: int = 500) -> dict:
    harness = harness.resolve()
    samples = []
    failures = []
    for index in range(reps):
        try:
            rss, rows, code = measure_once(harness, settle_ms)
            samples.append({"run": index + 1, "rss_kib": rss, "processes": rows, "exit_code": code})
        except Exception as error:  # noqa: BLE001 - recorded as measurement failure
            failures.append({"run": index + 1, "error": str(error)})
    if failures:
        raise RuntimeError(f"idle RSS measurement failed: {failures[:3]}")
    values = sorted(row["rss_kib"] for row in samples)
    median = statistics.median(values)
    if median > MAX_IDLE_RSS_KIB:
        raise RuntimeError(f"idle RSS median {median} KiB exceeds {MAX_IDLE_RSS_KIB} KiB bound")
    return {
        "methodology": (
            "harness tui --fake in an isolated PTY (100x30, truecolor, clean HOME/XDG/state), "
            "first frame + settle interval, sum of VmRSS over the launcher/runtime process tree, "
            "clean /quit exit; startup RSS is a separate scorecard metric"
        ),
        "harness": str(harness),
        "harness_bytes": harness.stat().st_size,
        "harness_sha256": bench_support.file_sha256(harness),
        "settle_ms": settle_ms,
        "reps": reps,
        "all_exits_zero": all(row["exit_code"] == 0 for row in samples),
        "bound_kib": MAX_IDLE_RSS_KIB,
        "rss_kib": {
            "min": values[0],
            "median": median,
            "p95": bench_support.nearest_rank_percentile(values, 95),
            "max": values[-1],
        },
        "samples": samples,
        "created_utc": bench_support.utc_now_z(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--harness", type=Path, default=DEFAULT_PROJECT / "harness")
    parser.add_argument("--reps", type=int, default=30)
    parser.add_argument("--settle-ms", type=int, default=500)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = measure(args.harness, reps=args.reps, settle_ms=args.settle_ms)
    if args.out:
        bench_support.write_json(args.out, result)
    print(json.dumps({"ok": True, "reps": result["reps"], "rss_kib": result["rss_kib"], "bound_kib": result["bound_kib"]}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    bench_support.cli_main(main)
