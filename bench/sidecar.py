#!/usr/bin/env python3
"""Repeated persistent-sidecar versus in-process framing benchmark."""
import argparse
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import time

PAYLOAD = b"benchmark-payload"


def percentile(values, percent):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def summarize(values):
    return {
        "n": len(values),
        "min": min(values),
        "median": statistics.median(values),
        "p95": percentile(values, 95),
        "mean": statistics.mean(values),
        "max": max(values),
        "stdev": statistics.stdev(values) if len(values) > 1 else 0.0,
    }


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--echo", required=True)
    parser.add_argument("--bench", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--repetitions", type=int, default=30)
    parser.add_argument("--calls", type=int, default=1000)
    args = parser.parse_args()
    if args.repetitions < 3 or args.calls < 1:
        raise SystemExit("repetitions must be >= 3 and calls must be positive")

    runs = []
    for repetition in range(args.repetitions):
        started = time.perf_counter_ns()
        completed = subprocess.run(
            [args.bench, args.echo, str(args.calls)],
            capture_output=True,
            timeout=120,
        )
        wall_ns = time.perf_counter_ns() - started
        if completed.returncode != 0:
            raise RuntimeError(f"sidecar benchmark failed: {completed.stderr.decode()!r}")
        report = json.loads(completed.stdout.decode().strip().splitlines()[-1])
        expected = args.calls * len(PAYLOAD)
        if report["calls"] != args.calls or report["checksum"] != expected or report["local_checksum"] != expected:
            raise RuntimeError(f"payload checksum mismatch: {report}")
        if report.get("pid_reused") is not True:
            raise RuntimeError(f"sidecar process was not persistent: {report}")
        runs.append({
            "repetition": repetition,
            "wall_ns": wall_ns,
            "sidecar_elapsed_ns": report["sidecar_elapsed_ns"],
            "inprocess_elapsed_ns": report["inprocess_elapsed_ns"],
            "sidecar_ns_per_call": report["sidecar_ns_per_call"],
            "inprocess_ns_per_call": report["inprocess_ns_per_call"],
            "checksum": report["checksum"],
        })

    sidecar = [run["sidecar_ns_per_call"] for run in runs]
    inprocess = [run["inprocess_ns_per_call"] for run in runs]
    summary = {
        "sidecar_ns_per_call": summarize(sidecar),
        "inprocess_ns_per_call": summarize(inprocess),
        "wall_ns": summarize([run["wall_ns"] for run in runs]),
        "sidecar_over_inprocess_median": statistics.median(sidecar) / statistics.median(inprocess),
        "payload_checksum_verified_runs": len(runs),
        "persistent_pid_verified_runs": len(runs),
        "gate_ns_per_call_p95": 5_000_000,
        "gate_passed": percentile(sidecar, 95) <= 5_000_000,
    }
    if not summary["gate_passed"]:
        raise RuntimeError(f"sidecar p95 gate failed: {summary['sidecar_ns_per_call']}")
    result = {
        "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "host": {"platform": platform.platform(), "machine": platform.machine(), "cpu_count": os.cpu_count()},
        "build_flags": "blood build --lto thin --opt 3",
        "protocol_api_version": 1,
        "methodology": "Persistent Blood sidecar frame+protocol calls versus equivalent in-process frame+protocol round trips; 10 warmup calls excluded; every payload and PID reuse verified",
        "echo_sha256": sha256(args.echo),
        "bench_sha256": sha256(args.bench),
        "calls_per_repetition": args.calls,
        "repetitions": args.repetitions,
        "summary": summary,
        "runs": runs,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
