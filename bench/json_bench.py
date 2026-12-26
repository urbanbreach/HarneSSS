#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct and delegated JSON paths."""
import json
from pathlib import Path
import sys
import tempfile

import bench_support

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import json_conformance as contract

PATHS = ("native-direct", "jq-direct", "native-delegated", "jq-delegated")


def main():
    parser = bench_support.bench_parser({"native": "./harness-json", "jq": "./harness-json-jq"})
    args = bench_support.parse_interleaved(parser)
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
                order = bench_support.interleaved_order(PATHS, run_index)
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
                    env = bench_support.clean_env(
                        ("HARNESS_JSON_NATIVE", "HARNESS_JSON_JQ", "HARNESS_JSON_DELEGATING", "HARNESS_JSON_CORE"))
                    if item == "jq-delegated":
                        env["HARNESS_JSON_JQ"] = str(jq)
                    elapsed, completed = bench_support.timed_run(command, env)
                    bench_support.require_verified_stdout(completed, expected, f"{name} {item}")
                    outputs[item] = completed.stdout
                    samples[item].append(elapsed)
                    bench_support.record_output(verification[item], completed.stdout)
                bench_support.require_equal_outputs(outputs, order, f"{name} run {run_index} produced different bytes across paths")
                report["cross_path_comparisons"] += 1
            summary = {item: bench_support.summarize_ns(samples[item]) for item in PATHS}
            bench_support.finalize_verification(summary, verification, PATHS)
            direct, delegated, overhead = bench_support.backend_comparisons(summary, ("native", "jq"))
            report["workloads"][name] = {
                "fixture": str(path), "fixture_bytes": len(source.encode("utf-8")),
                "filter": filter_text, "expected_bytes": len(expected), "expected_sha256": bench_support.bytes_sha256(expected),
                "paths": summary, "direct_comparison": direct, "delegated_comparison": delegated,
                "delegate_median_overhead_ratio": overhead,
            }
            bench_support.print_interleaved_workload(name, summary, PATHS, direct, delegated)

        bench_support.finalize_workload_report(report, args.runs)
        report["gate_scope"] = "byte identity and independent expectations are gated; timing ratios select backends and are reported without a parity claim"
        report["expectation_source"] = "tests/json_conformance.py independent Python parser/canonicalizer (shared with conformance, not Blood)"
        report["jq_timing_includes"] = "jq-1.8.2 runtime verification, bounded raw capture, and native render_json/apply_json_filter byte comparison"
        bench_support.write_report(args.output, report, ensure_ascii=False)
        return bench_support.finish_interleaved_report(report)


if __name__ == "__main__":
    raise SystemExit(main())
