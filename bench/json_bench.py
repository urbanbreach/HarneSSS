#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct and delegated JSON paths."""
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
import json_conformance as contract

PATHS = ("native-direct", "jq-direct", "native-delegated", "jq-delegated")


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
    parser.add_argument("--native", type=Path, default=Path("./harness-json"))
    parser.add_argument("--jq", type=Path, default=Path("./harness-json-jq"))
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be positive")
    harness, native, jq = args.harness.resolve(), args.native.resolve(), args.jq.resolve()

    with tempfile.TemporaryDirectory(prefix="harness-json-bench-") as temporary:
        root = Path(temporary)
        fixtures = {}
        tiny = '{"b":[{"z":1,"a":2}],"a":"é\\u0001","n":1.2300,"users":[{"name":"Ada","tags":["x",{"b":1,"a":2}]}]}'
        fixtures["tiny-identity"] = (tiny, ".")
        fixtures["tiny-filter"] = (tiny, ".users[0].tags[1]")
        medium_value = [{"index": index, "name": f"item-{index}", "nested": {"b": index, "a": index + 1}}
                        for index in range(1500)]
        medium = json.dumps(medium_value, separators=(",", ":"), ensure_ascii=False)
        fixtures["medium-identity"] = (medium, ".")
        fixtures["medium-filter"] = (medium, ".[1499].nested")
        large_value = [{"index": index, "text": "x" * 80, "ok": True, "value": index * 1000}
                       for index in range(5000)]
        large = json.dumps(large_value, separators=(",", ":"))
        fixtures["large-identity"] = (large, ".")
        fixtures["large-filter"] = (large, ".[4999]")
        unicode_source = '{"é":"𐀀","a":"\\u2028\\u0001","á":{"β":1,"a":2},"n":0.000001}'
        fixtures["unicode"] = (unicode_source, ".")

        report = {"harness": str(harness), "native": str(native), "jq": str(jq), "runs": args.runs,
                  "paths": list(PATHS), "cross_path_comparisons": 0, "workloads": {}}
        for name, (source, filter_text) in fixtures.items():
            path = root / f"{name}.json"
            path.write_text(source, encoding="utf-8")
            expected = contract.expected(source, filter_text)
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
                    backend = "native" if item.startswith("native-") else "jq"
                    binary = (native if backend == "native" else jq) if direct else harness
                    command = [str(binary)]
                    if not direct:
                        command.append("json")
                    command += ["--workspace", str(root), "--file", path.name, "--filter", filter_text,
                                "--backend", backend, "--yes", "--json"]
                    env = os.environ.copy()
                    for key in ("HARNESS_JSON_NATIVE", "HARNESS_JSON_JQ", "HARNESS_JSON_DELEGATING", "HARNESS_JSON_CORE"):
                        env.pop(key, None)
                    if item == "jq-delegated":
                        env["HARNESS_JSON_JQ"] = str(jq)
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
            direct = ratios(summary, ("native-direct", "jq-direct"))
            delegated = ratios(summary, ("native-delegated", "jq-delegated"))
            overhead = {backend: summary[f"{backend}-delegated"]["median_ns"] / summary[f"{backend}-direct"]["median_ns"]
                        for backend in ("native", "jq")}
            report["workloads"][name] = {
                "fixture": str(path), "fixture_bytes": len(source.encode("utf-8")),
                "filter": filter_text, "expected_bytes": len(expected), "expected_sha256": hashlib.sha256(expected).hexdigest(),
                "paths": summary, "direct_comparison": direct, "delegated_comparison": delegated,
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
        report["expectation_source"] = "tests/json_conformance.py independent Python parser/canonicalizer (shared with conformance, not Blood)"
        report["jq_timing_includes"] = "jq-1.8.2 runtime verification, bounded raw capture, and native render_json/apply_json_filter byte comparison"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        print(f"all_output_verified={report['all_output_verified']} comparisons={report['cross_path_comparisons']}/{report['expected_cross_path_comparisons']}")
        print(f"direct_within_10_percent={report['direct_within_10_percent']} delegated_within_10_percent={report['delegated_within_10_percent']}")
        return 0 if report["all_output_verified"] and report["all_comparisons_equal"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
