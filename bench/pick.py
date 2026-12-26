#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct and delegated pick paths."""
from pathlib import Path
import sys
import tempfile

import bench_support

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import pick_conformance as contract

PATHS = ("native-direct", "fzf-direct", "native-delegated", "fzf-delegated")


def main():
    parser = bench_support.bench_parser({"native": "./harness-pick", "fzf": "./harness-pick-fzf"})
    args = bench_support.parse_interleaved(parser)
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
                order = bench_support.interleaved_order(PATHS, run_index)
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
                    env = bench_support.clean_env(
                        ("HARNESS_PICK_NATIVE", "HARNESS_PICK_FZF", "HARNESS_PICK_DELEGATING", "HARNESS_PICK_CORE",
                         "HARNESS_PICK_DEADLINE_NS", "HARNESS_PICK_SNAPSHOT_STDIN"))
                    if item == "fzf-delegated":
                        env["HARNESS_PICK_FZF"] = str(fzf)
                    elapsed, completed = bench_support.timed_run(command, env)
                    bench_support.require_verified_stdout(completed, expected, f"{name} {item}")
                    outputs[item] = completed.stdout
                    samples[item].append(elapsed)
                    bench_support.record_output(verification[item], completed.stdout)
                bench_support.require_equal_outputs(outputs, order, f"{name} run {run_index} produced different bytes across paths")
                report["cross_path_comparisons"] += 1
            summary = {item: bench_support.summarize_ns(samples[item]) for item in PATHS}
            bench_support.finalize_verification(summary, verification, PATHS)
            direct, delegated, overhead = bench_support.backend_comparisons(summary, ("native", "fzf"))
            report["workloads"][name] = {
                "fixture": str(path), "fixture_bytes": len(raw), "query": query, "case": case,
                "exact": exact, "limit": limit, "expected_bytes": len(expected),
                "expected_sha256": bench_support.bytes_sha256(expected), "paths": summary,
                "direct_comparison": direct, "delegated_comparison": delegated,
                "delegate_median_overhead_ratio": overhead,
            }
            bench_support.print_interleaved_workload(name, summary, PATHS, direct, delegated)

        bench_support.finalize_workload_report(report, args.runs)
        report["gate_scope"] = "byte identity and independent expectations are gated; timing ratios select backends and are reported without a parity claim"
        report["expectation_source"] = "tests/pick_conformance.py independent Python matcher/canonicalizer (shared with conformance, not Blood)"
        report["fzf_timing_includes"] = "fzf 0.75.0 runtime verification, fixed-width ASCII scalar encoding, bounded raw capture, and ordered native-reference record inclusion"
        bench_support.write_report(args.output, report, ensure_ascii=False)
        return bench_support.finish_interleaved_report(report)


if __name__ == "__main__":
    raise SystemExit(main())
