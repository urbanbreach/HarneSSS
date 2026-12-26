#!/usr/bin/env python3
"""Output-verified interleaved benchmarks for direct and delegated diff paths."""
from pathlib import Path
import sys
import tempfile

import bench_support

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import diff_conformance as contract

PATHS = contract.PATHS


def main():
    parser = bench_support.bench_parser({"diff": "./harness-diff"})
    args = bench_support.parse_interleaved(parser)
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
                order = bench_support.interleaved_order(PATHS, run_index)
                outputs = {}
                for item in order:
                    direct = item.endswith("-direct")
                    backend = "native" if item.startswith("native-") else "git"
                    command = [str(diff if direct else harness)]
                    if not direct:
                        command.append("diff")
                    command += ["--workspace", str(root), "--old", old_path.name, "--new", new_path.name,
                                "--backend", backend, "--yes", "--json"]
                    elapsed, completed = bench_support.timed_run(command, contract.clean_env(), timeout=90)
                    command_count += 1
                    bench_support.require_verified_stdout(completed, expected, f"{name} {item}")
                    outputs[item] = completed.stdout
                    samples[item].append(elapsed)
                    bench_support.record_output(verification[item], completed.stdout)
                bench_support.require_equal_outputs(outputs, order, f"{name} run {run_index} produced different bytes across paths")
                report["cross_path_comparisons"] += 1
            summary = {item: bench_support.summarize_ns(samples[item]) for item in PATHS}
            bench_support.finalize_verification(summary, verification, PATHS)
            direct, delegated, overhead = bench_support.backend_comparisons(summary, ("native", "git"))
            report["workloads"][name] = {
                "old_bytes": len(old_data), "new_bytes": len(new_data),
                "expected_bytes": len(expected), "expected_sha256": bench_support.bytes_sha256(expected),
                "paths": summary, "direct_comparison": direct, "delegated_comparison": delegated,
                "delegate_median_overhead_ratio": overhead,
            }
            bench_support.print_interleaved_workload(name, summary, PATHS, direct, delegated)

        report["commands"] = command_count
        bench_support.finalize_workload_report(report, args.runs)
        report["gate_scope"] = "byte identity and independent expectations are gated; timing ratios are reported without a parity or fastest claim"
        report["expectation_source"] = "tests/diff_conformance.py independent Python split/DP-LCS/fallback/canonical oracle"
        report["git_timing_includes"] = "pinned version check, private scratch snapshots, bounded git capture, unified reconstruction, and native-canonical rendering"
        bench_support.write_report(args.output, report, ensure_ascii=False)
        print(f"all_output_verified={report['all_output_verified']} comparisons={report['cross_path_comparisons']}/{report['expected_cross_path_comparisons']} commands={command_count}")
        return bench_support.finish_interleaved_report(report)


if __name__ == "__main__":
    raise SystemExit(main())
