#!/usr/bin/env python3
"""Run and independently verify the built-binary snapshot+tail resume benchmark."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
GATE_NS = 50_000_000
NAMES = ["small", "large", "side", "full"]
SHAPE_FIELDS = (
    "log_bytes",
    "log_offset",
    "log_bytes_read",
    "side_bytes_read",
    "tail_bytes",
    "payload_bytes",
)


def percentile(sorted_values, numerator):
    rank = (len(sorted_values) * numerator + 99) // 100
    return sorted_values[rank - 1]


def run(binary):
    completed = subprocess.run(
        [str(binary), "session-bench"], check=True, capture_output=True, text=True
    )
    assert not completed.stderr, completed.stderr
    rows = [json.loads(line) for line in completed.stdout.splitlines()]
    assert [row["fixture"] for row in rows] == NAMES
    for row in rows:
        validate(row)
    return completed.stdout, rows


def validate(row):
    durations = row["durations_ns"]
    assert row["iterations"] == len(durations) == 30
    assert all(value > 0 for value in durations)
    ordered = sorted(durations)
    assert row["median_ns"] == ordered[(len(ordered) - 1) // 2]
    assert row["p95_ns"] == percentile(ordered, 95)
    assert row["max_ns"] == ordered[-1]
    assert row["p95_ns"] <= GATE_NS, row
    assert 0 < row["log_offset"] < row["log_bytes"], row
    if row["fixture"] == "full":
        assert row["log_bytes_read"] == row["log_offset"] + row["tail_bytes"] == row["log_bytes"], row
    else:
        assert 0 < row["log_bytes_read"] < row["log_offset"] < row["log_bytes"], row
    if row["fixture"] == "side":
        assert row["side_bytes_read"] > 0, row
    else:
        assert row["side_bytes_read"] == 0, row
    assert row["tail_bytes"] > 0 and row["payload_bytes"] > 0
    assert row["checksum"] == 30 * (row["log_bytes_read"] + row["payload_bytes"])


def shape(row):
    return {key: row[key] for key in SHAPE_FIELDS}


def main():
    if len(sys.argv) > 3:
        raise SystemExit("usage: bench/session_resume.py [OUTPUT_DIR [BINARY]]")
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evidence/phase2/session"
    binary = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "harness"
    if not output.is_absolute():
        output = ROOT / output
    if not binary.is_absolute():
        binary = ROOT / binary
    output.mkdir(parents=True, exist_ok=True)
    raw, rows = run(binary)
    repeat_raw, repeat_rows = run(binary)
    comparisons = []
    for row, repeat in zip(rows, repeat_rows):
        assert row["fixture"] == repeat["fixture"]
        assert shape(row) == shape(repeat), (row, repeat)
        comparisons.append({"fixture": row["fixture"], **shape(row)})
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    repeat_evidence = {
        "binary_sha256": digest,
        "deterministic_shape": True,
        "fields": list(SHAPE_FIELDS),
        "fixtures": comparisons,
    }
    summary = {
        "binary": str(binary),
        "binary_size_bytes": binary.stat().st_size,
        "binary_sha256": digest,
        "command": [str(binary), "session-bench"],
        "gate": "p95 <= 50 ms; tail rows read less than the prefix; full row reads exactly offset+tail; side row reads a verified blob",
        "gate_ns": GATE_NS,
        "passed": True,
        "deterministic_repeat": True,
        "fixtures": rows,
    }
    repeat_dir = output / "repeat"
    repeat_dir.mkdir(parents=True, exist_ok=True)
    (output / "raw.jsonl").write_text(raw)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (repeat_dir / "raw.jsonl").write_text(repeat_raw)
    (repeat_dir / "shape-check.json").write_text(json.dumps(repeat_evidence, indent=2) + "\n")
    for row in rows:
        print(
            f"ok {row['fixture']}: median={row['median_ns']} ns "
            f"p95={row['p95_ns']} ns log={row['log_bytes']} "
            f"read={row['log_bytes_read']} offset={row['log_offset']}"
        )
    print(f"ok: independent resume gates and deterministic repeat passed; evidence in {output}")


if __name__ == "__main__":
    main()
