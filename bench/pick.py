#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct and delegated pick paths."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import pick_conformance as contract

PATHS = ("native-direct", "fzf-direct", "native-delegated", "fzf-delegated")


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
    parser.add_argument("--native", type=Path, default=Path("./harness-pick"))
    parser.add_argument("--fzf", type=Path, default=Path("./harness-pick-fzf"))
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be positive")
    harness, native, fzf = args.harness.resolve(), args.native.resolve(), args.fzf.resolve()

    with tempfile.TemporaryDirectory(prefix="harness-pick-bench-") as temporary:
        root = Path(temporary)
        tiny = ["alpha", "beta", "alphabet", "fooBar", "foo_bar", "gamma", "aa", "src/foo/bar_baz-qux.py"]
        wide = [f"src/module_{index}/fooBar_{index}.py" for index in range(5000)]
        rare = [f"src/module_{index}/other_{index}.py" for index in range(5000)]
        rare[17] = "src/module_17/needle.py"
        rare[3000] = "src/module_3000/needle.py"
        long_lines = [f"{'a' * 2500}needle{'b' * 2500}-{index}" for index in range(100)]
        unicode_items = ["Kelvin", "kelvin", "ſtop", "stop", "Éclair", "éclair", "Alpha", "alpha"]
        duplicates = ["alpha", "alpha", "beta", "alphabet", "alpha"]
        fixtures = {
            "tiny-fuzzy": (tiny, "ap", "smart", False, 32),
            "tiny-exact": (tiny, "alpha", "smart", True, 32),
            "wide-fuzzy": (wide, "fb", "smart", False, 32),
            "wide-rare": (rare, "needle", "smart", False, 32),
            "long-lines": (long_lines, "ab", "smart", False, 8),
            "unicode": (unicode_items, "k", "insensitive", False, 32),
            "unicode-dotted-I": (["İ", "i", "İax", "iax", "x"], "İ", "insensitive", False, 32),
            "unicode-ascii-literal": (["cafe", "café", "e", "éclair"], "cafe", "sensitive", True, 32),
            "empty-query": (wide[:1000], "", "smart", False, 32),
            "no-match": (wide, "absent-needle", "smart", False, 32),
            "duplicates": (duplicates, "alpha", "smart", True, 32),
        }

        report = {"harness": str(harness), "native": str(native), "fzf": str(fzf), "runs": args.runs,
                  "paths": list(PATHS), "cross_path_comparisons": 0, "workloads": {}}
        for name, (candidates, query, case, exact, limit) in fixtures.items():
            path = root / f"{name}.items"
            raw = b"".join(item.encode() + b"\0" for item in candidates)
            path.write_bytes(raw)
            expected = contract.success(candidates, query, case, exact, limit)[1]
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
                    backend = "native" if item.startswith("native-") else "fzf"
                    binary = (native if backend == "native" else fzf) if direct else harness
                    command = [str(binary)]
                    if not direct:
                        command.append("pick")
                    command += ["--workspace", str(root), "--file", path.name, "--query", query,
                                "--backend", backend, "--case", case, "--limit", str(limit), "--yes", "--json"]
                    if exact:
                        command.append("--exact")
                    env = os.environ.copy()
                    for key in ("HARNESS_PICK_NATIVE", "HARNESS_PICK_FZF", "HARNESS_PICK_DELEGATING", "HARNESS_PICK_CORE", "HARNESS_PICK_DEADLINE_NS", "HARNESS_PICK_SNAPSHOT_STDIN"):
                        env.pop(key, None)
                    if item == "fzf-delegated":
                        env["HARNESS_PICK_FZF"] = str(fzf)
                    started = time.perf_counter_ns()
                    completed = subprocess.run(command, capture_output=True, env=env, timeout=90)
                    elapsed = time.perf_counter_ns() - started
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
            direct = ratios(summary, ("native-direct", "fzf-direct"))
            delegated = ratios(summary, ("native-delegated", "fzf-delegated"))
            overhead = {backend: summary[f"{backend}-delegated"]["median_ns"] / summary[f"{backend}-direct"]["median_ns"]
                        for backend in ("native", "fzf")}
            report["workloads"][name] = {
                "fixture": str(path), "fixture_bytes": len(raw), "query": query, "case": case,
                "exact": exact, "limit": limit, "expected_bytes": len(expected),
                "expected_sha256": hashlib.sha256(expected).hexdigest(), "paths": summary,
                "direct_comparison": direct, "delegated_comparison": delegated,
                "delegate_median_overhead_ratio": overhead,
            }
            print(name, {item: round(summary[item]["median_ns"] / 1e6, 3) for item in PATHS})
            print("  direct", direct["fastest"], {item: round(value["median_ratio_to_fastest"], 3)
                                                   for item, value in direct["paths"].items()})
            print("  delegated", delegated["fastest"], {item: round(value["median_ratio_to_fastest"], 3)
                                                         for item, value in delegated["paths"].items()})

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
        report["gate_scope"] = "byte identity and independent expectations are gated; timing ratios select backends and are reported without a parity claim"
        report["expectation_source"] = "tests/pick_conformance.py independent Python matcher/canonicalizer (shared with conformance, not Blood)"
        report["fzf_timing_includes"] = "fzf 0.75.0 runtime verification, fixed-width ASCII scalar encoding, bounded raw capture, and ordered native-reference record inclusion"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        print(f"all_output_verified={report['all_output_verified']} comparisons={report['cross_path_comparisons']}/{report['expected_cross_path_comparisons']}")
        print(f"direct_within_10_percent={report['direct_within_10_percent']} delegated_within_10_percent={report['delegated_within_10_percent']}")
        return 0 if report["all_output_verified"] and report["all_comparisons_equal"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
