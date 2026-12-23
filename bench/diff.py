#!/usr/bin/env python3
"""Output-verified interleaved benchmarks for direct and delegated diff paths."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import diff_conformance as contract

PATHS = contract.PATHS


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def summarize(values):
    return {"median_ns": statistics.median(values), "p95_ns": percentile(values, 0.95),
            "min_ns": min(values), "max_ns": max(values), "samples_ns": values}


def ratios(summary, paths):
    fastest = min(paths, key=lambda path: summary[path]["median_ns"])
    fastest_value = summary[fastest]["median_ns"]
    return {"fastest": fastest, "paths": {path: {
        "median_ratio_to_fastest": summary[path]["median_ns"] / fastest_value,
        "within_10_percent": summary[path]["median_ns"] / fastest_value <= 1.10,
    } for path in paths}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--diff", type=Path, default=Path("./harness-diff"))
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be positive")
    harness, diff = args.harness.resolve(), args.diff.resolve()
    command_count = 0

    with tempfile.TemporaryDirectory(prefix="harness-diff-bench-") as temporary:
        root = Path(temporary)
        medium_old = "".join(f"line-{index}\n" for index in range(200)).encode()
        medium_new = "".join(f"changed-{index}\n" if index % 10 == 0 else f"line-{index}\n"
                             for index in range(200)).encode()
        fixtures = {
            "tiny-replace": (b"a\nb\n", b"a\nx\nb\n"),
            "scattered": (b"a\nb\nc\nd\ne\nf\ng\nh\n", b"a\nB\nc\nd\nE\nf\ng\nH\n"),
            "unicode": ("é\n𐀀\n\u2028\n\x7f\n".encode(), "é\n𐀀\nchanged\n\x7f\n".encode()),
            "eof-crlf": (b"a\r\nb", b"a\nb\n"),
            "repetitive-dp": (b"a\n" * 30, b"a\n" * 15 + b"b\n" + b"a\n" * 14),
            "medium-dp": (medium_old, medium_new),
            "large-fallback": (b"a\n" * 1001, b"a\n" * 500 + b"b\n" + b"a\n" * 500),
        }
        report = {"harness": str(harness), "diff": str(diff), "runs": args.runs,
                  "paths": list(PATHS), "cross_path_comparisons": 0, "workloads": {}}
        for name, (old_data, new_data) in fixtures.items():
            old_path, new_path = root / f"{name} old.txt", root / f"{name} new.txt"
            old_path.write_bytes(old_data)
            new_path.write_bytes(new_data)
            expected = contract.expected(old_data, new_data)
            samples = {item: [] for item in PATHS}
            verification = {item: {"runs": 0, "stdout_bytes": 0, "sha256": set()} for item in PATHS}
            for run_index in range(args.runs):
                rotation = run_index % len(PATHS)
                order = PATHS[rotation:] + PATHS[:rotation]
                if run_index % 2:
                    order = tuple(reversed(order))
                outputs = {}
                for item in order:
                    direct = item.endswith("-direct")
                    backend = "native" if item.startswith("native-") else "git"
                    command = [str(diff if direct else harness)]
                    if not direct:
                        command.append("diff")
                    command += ["--workspace", str(root), "--old", old_path.name, "--new", new_path.name,
                                "--backend", backend, "--yes", "--json"]
                    started = time.perf_counter_ns()
                    completed = subprocess.run(command, capture_output=True, env=contract.clean_env(), timeout=90)
                    elapsed = time.perf_counter_ns() - started
                    command_count += 1
                    if completed.returncode != 0 or completed.stdout != expected or completed.stderr:
                        raise SystemExit(f"{name} {item} incorrect result: code={completed.returncode} "
                                         f"expected={len(expected)} actual={len(completed.stdout)} "
                                         f"stderr={completed.stderr[:500]!r}")
                    outputs[item] = completed.stdout
                    samples[item].append(elapsed)
                    verification[item]["runs"] += 1
                    verification[item]["stdout_bytes"] += len(completed.stdout)
                    verification[item]["sha256"].add(hashlib.sha256(completed.stdout).hexdigest())
                reference = outputs[order[0]]
                if any(outputs[item] != reference for item in order[1:]):
                    raise SystemExit(f"{name} run {run_index} produced different bytes across paths")
                report["cross_path_comparisons"] += 1
            summary = {item: summarize(samples[item]) for item in PATHS}
            for item in PATHS:
                verification[item]["sha256"] = sorted(verification[item]["sha256"])
                summary[item]["output_verification"] = verification[item]
            direct = ratios(summary, ("native-direct", "git-direct"))
            delegated = ratios(summary, ("native-delegated", "git-delegated"))
            overhead = {backend: summary[f"{backend}-delegated"]["median_ns"] / summary[f"{backend}-direct"]["median_ns"]
                        for backend in ("native", "git")}
            report["workloads"][name] = {
                "old_bytes": len(old_data), "new_bytes": len(new_data),
                "expected_bytes": len(expected), "expected_sha256": hashlib.sha256(expected).hexdigest(),
                "paths": summary, "direct_comparison": direct, "delegated_comparison": delegated,
                "delegate_median_overhead_ratio": overhead,
            }
            print(name, {item: round(summary[item]["median_ns"] / 1e6, 3) for item in PATHS})
            print("  direct", direct["fastest"], {item: round(value["median_ratio_to_fastest"], 3)
                                                   for item, value in direct["paths"].items()})
            print("  delegated", delegated["fastest"], {item: round(value["median_ratio_to_fastest"], 3)
                                                         for item, value in delegated["paths"].items()})

        report["commands"] = command_count
        report["all_output_verified"] = all(
            path["output_verification"]["runs"] == args.runs and
            path["output_verification"]["stdout_bytes"] == args.runs * workload["expected_bytes"] and
            len(path["output_verification"]["sha256"]) == 1
            for workload in report["workloads"].values() for path in workload["paths"].values())
        report["expected_cross_path_comparisons"] = args.runs * len(report["workloads"])
        report["all_comparisons_equal"] = report["cross_path_comparisons"] == report["expected_cross_path_comparisons"]
        report["direct_within_10_percent"] = all(value["within_10_percent"] for workload in report["workloads"].values()
                                                 for value in workload["direct_comparison"]["paths"].values())
        report["delegated_within_10_percent"] = all(value["within_10_percent"] for workload in report["workloads"].values()
                                                    for value in workload["delegated_comparison"]["paths"].values())
        report["gate_scope"] = "byte identity and independent expectations are gated; timing ratios are reported without a parity or fastest claim"
        report["expectation_source"] = "tests/diff_conformance.py independent Python split/DP-LCS/fallback/canonical oracle"
        report["git_timing_includes"] = "pinned version check, private scratch snapshots, bounded git capture, unified reconstruction, and native-canonical rendering"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        print(f"all_output_verified={report['all_output_verified']} comparisons={report['cross_path_comparisons']}/{report['expected_cross_path_comparisons']} commands={command_count}")
        print(f"direct_within_10_percent={report['direct_within_10_percent']} delegated_within_10_percent={report['delegated_within_10_percent']}")
        return 0 if report["all_output_verified"] and report["all_comparisons_equal"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
