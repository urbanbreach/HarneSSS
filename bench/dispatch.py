#!/usr/bin/env python3
"""Run and independently verify the built-binary native dispatch benchmark."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
GATE_NS = 100_000


def percentile(sorted_values, numerator):
    rank = (len(sorted_values) * numerator + 99) // 100
    return sorted_values[rank - 1]


def run(binary):
    completed = subprocess.run([str(binary), "dispatch-bench"], check=True, capture_output=True, text=True)
    assert not completed.stderr, completed.stderr
    rows = [json.loads(line) for line in completed.stdout.splitlines()]
    assert len(rows) == 1
    validate(rows[0])
    return completed.stdout, rows[0]


def validate(row):
    durations = row["durations_ns"]
    assert row["fixture"] == "native-read"
    assert row["iterations"] == len(durations) == 100
    assert all(value > 0 for value in durations)
    ordered = sorted(durations)
    assert row["median_ns"] == ordered[(len(ordered) - 1) // 2]
    assert row["p95_ns"] == percentile(ordered, 95)
    assert row["max_ns"] == ordered[-1]
    assert row["p95_ns"] <= GATE_NS, row
    assert row["payload_bytes"] == 4
    assert row["checksum"] == row["iterations"] * row["payload_bytes"]
    assert "includes tool work and allocations" in row["methodology"]


def shape(row):
    return {key: row[key] for key in ("fixture", "iterations", "payload_bytes", "checksum", "methodology")}


def main():
    if len(sys.argv) > 3:
        raise SystemExit("usage: bench/dispatch.py [OUTPUT_DIR [BINARY]]")
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evidence/phase2/shell/dispatch"
    binary = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "harness"
    if not output.is_absolute():
        output = ROOT / output
    if not binary.is_absolute():
        binary = ROOT / binary
    output.mkdir(parents=True, exist_ok=True)
    raw, row = run(binary)
    repeat_raw, repeat = run(binary)
    assert shape(row) == shape(repeat)
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    summary = {
        "binary": str(binary),
        "binary_size_bytes": binary.stat().st_size,
        "binary_sha256": digest,
        "command": [str(binary), "dispatch-bench"],
        "gate": "p95 <= 100 us for the complete warm native read action, including tool work",
        "gate_ns": GATE_NS,
        "passed": True,
        "deterministic_repeat": True,
        "fixture": row,
    }
    (output / "raw.jsonl").write_text(raw)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (output / "repeat.jsonl").write_text(repeat_raw)
    print(f"ok native-read: median={row['median_ns']} ns p95={row['p95_ns']} ns max={row['max_ns']} ns")
    print(f"ok: independent dispatch gates and deterministic repeat passed; evidence in {output}")


if __name__ == "__main__":
    main()
