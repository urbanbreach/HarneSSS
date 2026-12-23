#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct and delegated search paths."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

PATHS = ("native-direct", "ripgrep-direct", "native-delegated", "ripgrep-delegated")


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def summarize(values):
    return {
        "median_ns": statistics.median(values),
        "p95_ns": percentile(values, 0.95),
        "min_ns": min(values),
        "max_ns": max(values),
        "samples_ns": values,
    }


def ratio_summary(summary, paths):
    fastest = min(summary[path]["median_ns"] for path in paths)
    ratios = {}
    for path in paths:
        ratio = summary[path]["median_ns"] / fastest
        ratios[path] = {"median_ratio_to_fastest": ratio, "within_10_percent": ratio <= 1.10}
    return {"fastest": min(paths, key=lambda path: summary[path]["median_ns"]), "paths": ratios}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--native", type=Path, default=Path("./harness-native"))
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be positive")
    harness = args.harness.resolve()
    native = args.native.resolve()
    with tempfile.TemporaryDirectory(prefix="harness-search-bench-") as temporary:
        root = Path(temporary)
        # 13,824,664 bytes, 128 files, deterministic content, eight rare matches and one regex workload.
        block = ("lorem ipsum dolor sit amet " * 1000) + "\n"
        for index in range(128):
            content = block * 4
            if index % 16 == 0:
                content += f"needle-{index} alpha123\n"
            (root / f"file-{index:03}.txt").write_text(content)
        workloads = {
            "literal-rare": ("needle-", 8),
            "regex-rare": (r"alpha[0-9]+", 8),
            "literal-absent": ("not-present-anywhere", 0),
        }
        report = {
            "harness": str(harness),
            "native": str(native),
            "runs": args.runs,
            "fixture_bytes": sum(p.stat().st_size for p in root.iterdir()),
            "expected_match_counts": {name: expected for name, (_, expected) in workloads.items()},
            "cross_path_comparisons": 0,
            "workloads": {},
        }
        env = os.environ.copy()
        env["HARNESS_NATIVE"] = str(native)
        for name, (pattern, expected_count) in workloads.items():
            samples = {path: [] for path in PATHS}
            verification = {path: {"runs": 0, "matches": 0, "stdout_bytes": 0} for path in PATHS}
            for run_index in range(args.runs):
                rotation = run_index % len(PATHS)
                order = PATHS[rotation:] + PATHS[:rotation]
                if run_index % 2:
                    order = tuple(reversed(order))
                payloads = {}
                for path in order:
                    direct = path.endswith("-direct")
                    binary = native if direct else harness
                    backend = "native" if path.startswith("native-") else "ripgrep"
                    command = [str(binary), "search", "--workspace", str(root), "--pattern", pattern,
                               "--backend", backend, "--yes", "--json", "--limit", "512"]
                    started = time.perf_counter_ns()
                    completed = subprocess.run(command, capture_output=True, env=env, timeout=60)
                    elapsed = time.perf_counter_ns() - started
                    try:
                        payload = json.loads(completed.stdout)
                    except json.JSONDecodeError:
                        payload = None
                    if completed.returncode != 0 or not isinstance(payload, dict) or set(payload) != {"matches", "truncated"}:
                        raise SystemExit(f"{name} {path} failed: code={completed.returncode} "
                                         f"stdout={completed.stdout[:500]!r} stderr={completed.stderr[:500]!r}")
                    matches = payload["matches"]
                    if len(matches) != expected_count or payload["truncated"] is not False:
                        raise SystemExit(f"{name} {path} returned incorrect results: expected {expected_count} "
                                         f"untruncated matches, got {len(matches)} truncated={payload['truncated']}")
                    payloads[path] = payload
                    samples[path].append(elapsed)
                    verification[path]["runs"] += 1
                    verification[path]["matches"] += len(matches)
                    verification[path]["stdout_bytes"] += len(completed.stdout)
                reference = payloads[order[0]]
                if any(payloads[path] != reference for path in order[1:]):
                    raise SystemExit(f"{name} run {run_index} produced different JSON across execution paths")
                report["cross_path_comparisons"] += 1
            summary = {path: summarize(samples[path]) for path in PATHS}
            for path in PATHS:
                summary[path]["output_verification"] = verification[path]
            direct_comparison = ratio_summary(summary, ("native-direct", "ripgrep-direct"))
            delegated_comparison = ratio_summary(summary, ("native-delegated", "ripgrep-delegated"))
            delegate_overhead = {
                backend: summary[f"{backend}-delegated"]["median_ns"] / summary[f"{backend}-direct"]["median_ns"]
                for backend in ("native", "ripgrep")
            }
            report["workloads"][name] = {
                "paths": summary,
                "direct_comparison": direct_comparison,
                "delegated_comparison": delegated_comparison,
                "delegate_median_overhead_ratio": delegate_overhead,
            }
            print(name, {path: round(summary[path]["median_ns"] / 1e6, 3) for path in PATHS})
            print("  direct ratios", {path: round(v["median_ratio_to_fastest"], 3)
                                      for path, v in direct_comparison["paths"].items()})
            print("  delegated ratios", {path: round(v["median_ratio_to_fastest"], 3)
                                         for path, v in delegated_comparison["paths"].items()})
            print("  delegate overhead", {path: round(value, 3) for path, value in delegate_overhead.items()})
        direct_comparisons = [workload["direct_comparison"] for workload in report["workloads"].values()]
        delegated_comparisons = [workload["delegated_comparison"] for workload in report["workloads"].values()]
        report["gate_scope"] = "direct native versus direct ripgrep; core-delegated overhead is reported separately"
        report["all_within_10_percent"] = all(value["within_10_percent"] for comparison in direct_comparisons
                                               for value in comparison["paths"].values())
        report["delegated_within_10_percent"] = all(value["within_10_percent"] for comparison in delegated_comparisons
                                                     for value in comparison["paths"].values())
        report["all_output_verified"] = all(
            verification["runs"] == args.runs and verification["matches"] == args.runs * report["expected_match_counts"][name]
            for name, workload in report["workloads"].items()
            for verification in [path["output_verification"] for path in workload["paths"].values()]
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(f"all_output_verified={report['all_output_verified']} cross_path_comparisons={report['cross_path_comparisons']}")
        print(f"all_within_10_percent={report['all_within_10_percent']} (direct backends)")
        print(f"delegated_within_10_percent={report['delegated_within_10_percent']} (informational sidecar comparison)")
        return 0 if report["all_within_10_percent"] and report["all_output_verified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
