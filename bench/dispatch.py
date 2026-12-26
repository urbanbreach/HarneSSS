#!/usr/bin/env python3
"""Run and independently verify the built-binary native dispatch benchmark."""

import json
from pathlib import Path
import subprocess

import bench_support

ROOT = Path(__file__).resolve().parent.parent
GATE_NS = 100_000


def run(binary):
    completed = subprocess.run([str(binary), "dispatch-bench"], check=True, capture_output=True, text=True)
    assert not completed.stderr, completed.stderr
    rows = [json.loads(line) for line in completed.stdout.splitlines()]
    assert len(rows) == 1
    validate(rows[0])
    return completed.stdout, rows[0]


def validate(row):
    assert row["fixture"] == "native-read"
    bench_support.check_duration_stats(row, 100)
    assert row["p95_ns"] <= GATE_NS, row
    assert row["payload_bytes"] == 4
    assert row["checksum"] == row["iterations"] * row["payload_bytes"]
    assert "includes tool work and allocations" in row["methodology"]


def shape(row):
    return {key: row[key] for key in ("fixture", "iterations", "payload_bytes", "checksum", "methodology")}


def main():
    output, binary = bench_support.parse_evidence_args(ROOT / "evidence/phase2/shell/dispatch", ROOT)
    raw, row = run(binary)
    repeat_raw, repeat = run(binary)
    assert shape(row) == shape(repeat)
    digest = bench_support.file_sha256(binary)
    summary = bench_support.evidence_summary(
        binary, "dispatch-bench", "p95 <= 100 us for the complete warm native read action, including tool work",
        GATE_NS, digest, fixture=row)
    (output / "raw.jsonl").write_text(raw)
    bench_support.write_json(output / "summary.json", summary)
    (output / "repeat.jsonl").write_text(repeat_raw)
    print(f"ok native-read: median={row['median_ns']} ns p95={row['p95_ns']} ns max={row['max_ns']} ns")
    print(f"ok: independent dispatch gates and deterministic repeat passed; evidence in {output}")


if __name__ == "__main__":
    main()
