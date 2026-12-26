#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct and delegated find paths."""
import fnmatch
import json
import os
from pathlib import Path
import re
import tempfile

import bench_support

PATHS = ("native-direct", "fd-direct", "native-delegated", "fd-delegated")


def inventory(root, matcher, ignored):
    """Independent expected regular-file inventory; never follows symlinks."""
    expected = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [name for name in dirnames if not os.path.islink(os.path.join(directory, name))]
        for name in filenames:
            full = os.path.join(directory, name)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            components = rel.split("/")
            if any(component.startswith(".") for component in components):
                continue
            if ignored(rel, name):
                continue
            if matcher(name):
                expected.append({"path": rel, "kind": "file"})
    expected.sort(key=lambda item: (item["path"], item["kind"]))
    return expected


def main():
    parser = bench_support.bench_parser({"native": "./harness-find", "fd": "./harness-find-fd"})
    args = bench_support.parse_interleaved(parser)
    harness, native, fd = args.harness.resolve(), args.native.resolve(), args.fd.resolve()

    with tempfile.TemporaryDirectory(prefix="harness-find-bench-") as temporary:
        base = Path(temporary)
        fixtures = {}

        tiny = base / "tiny"
        tiny.mkdir()
        for index in range(16):
            (tiny / f"tiny-{index:02d}.txt").write_text("x")
        fixtures["tiny-all"] = (tiny, "", "regex", lambda name: True, lambda rel, name: False)

        wide = base / "wide"
        wide.mkdir()
        for index in range(2500):
            (wide / f"file-{index:04d}.txt").write_text("x")
        for index in range(100):
            (wide / f"document-{index:03d}.md").write_text("x")
        fixtures["wide-all"] = (wide, "", "regex", lambda name: True, lambda rel, name: False)
        fixtures["wide-rare"] = (wide, "file-2499.txt", "fixed", lambda name: name == "file-2499.txt",
                                 lambda rel, name: False)

        deep = base / "deep"
        deep.mkdir()
        for branch in range(20):
            directory = deep / f"branch-{branch:02d}"
            for depth in range(12):
                directory = directory / f"d{depth:02d}"
            directory.mkdir(parents=True)
            for index in range(50):
                (directory / f"deep-{index:02d}.txt").write_text("x")
        fixtures["deep-glob"] = (deep, "*.txt", "glob", lambda name: fnmatch.fnmatchcase(name, "*.txt"),
                                 lambda rel, name: False)

        repo = base / "repo-like"
        (repo / ".git").mkdir(parents=True)
        (repo / ".gitignore").write_text("git-ignored-*\nignored-dir/\n")
        (repo / ".ignore").write_text("dot-ignored-*\n")
        (repo / ".fdignore").write_text("fd-ignored-*\n")
        for directory in ("src", "docs", "ignored-dir", ".hidden"):
            (repo / directory).mkdir()
        for index in range(1200):
            (repo / "src" / f"source-{index:04d}.blood").write_text("pub fn main() -> u8 { 0u8 }\n")
        for index in range(500):
            (repo / "docs" / f"doc-{index:04d}.md").write_text("doc\n")
        for index in range(100):
            (repo / "src" / f"git-ignored-{index:03d}.blood").write_text("x")
            (repo / "src" / f"dot-ignored-{index:03d}.blood").write_text("x")
            (repo / "src" / f"fd-ignored-{index:03d}.blood").write_text("x")
            (repo / "ignored-dir" / f"inside-{index:03d}.blood").write_text("x")
            (repo / ".hidden" / f"hidden-{index:03d}.blood").write_text("x")

        def repo_ignored(rel, name):
            return (name.startswith(("git-ignored-", "dot-ignored-", "fd-ignored-")) or
                    rel.startswith("ignored-dir/"))
        fixtures["repo-fixed"] = (repo, ".blood", "fixed", lambda name: ".blood" in name, repo_ignored)
        fixtures["repo-regex"] = (repo, r"^source-[0-9]+\.blood$", "regex",
                                  lambda name: re.search(r"^source-[0-9]+\.blood$", name) is not None, repo_ignored)

        ignore = base / "ignore-heavy"
        (ignore / ".git").mkdir(parents=True)
        (ignore / ".gitignore").write_text("git-*\n")
        (ignore / ".ignore").write_text("dot-*\n")
        (ignore / ".fdignore").write_text("fd-*\n")
        for directory_index in range(80):
            directory = ignore / f"dir-{directory_index:02d}"
            directory.mkdir()
            (directory / ".gitignore").write_text("local-*\n")
            for file_index in range(60):
                kind = file_index % 6
                prefix = ("keep", "git-x", "dot-x", "fd-x", "local-x", "keep")[kind]
                (directory / f"{prefix}-{file_index:02d}.txt").write_text("x")

        def ignore_heavy(rel, name):
            return name.startswith(("git-", "dot-", "fd-", "local-"))
        fixtures["ignore-heavy"] = (ignore, "", "regex", lambda name: True, ignore_heavy)

        env = os.environ.copy()
        env["HARNESS_FIND_NATIVE"] = str(native)
        env["HARNESS_FIND_FD"] = str(fd)
        env.pop("HARNESS_FIND_DELEGATING", None)
        report = {"harness": str(harness), "native": str(native), "fd": str(fd), "runs": args.runs,
                  "paths": list(PATHS), "cross_path_comparisons": 0, "workloads": {}}

        for name, (root, pattern, kind, matcher, ignored) in fixtures.items():
            expected_all = inventory(root, matcher, ignored)
            expected = expected_all[:512]
            expected_truncated = len(expected_all) > 512
            expected_payload = {"files": expected, "truncated": expected_truncated}
            kind_flag = {"regex": "--regex", "glob": "--glob", "fixed": "--fixed-strings"}[kind]
            extra = ["--type", "f", "--limit", "512", "--case-sensitive", kind_flag]
            samples = {path: [] for path in PATHS}
            verification = {path: {"runs": 0, "files": 0, "stdout_bytes": 0, "sha256": set()} for path in PATHS}
            for run_index in range(args.runs):
                order = bench_support.interleaved_order(PATHS, run_index)
                payloads = {}
                for path in order:
                    direct = path.endswith("-direct")
                    backend = "native" if path.startswith("native-") else "fd"
                    binary = (native if backend == "native" else fd) if direct else harness
                    command = [str(binary)]
                    if not direct:
                        command.append("find")
                    command += ["--workspace", str(root), "--pattern", pattern, "--backend", backend,
                                "--yes", "--json", *extra]
                    elapsed, completed = bench_support.timed_run(command, env)
                    try:
                        payload = json.loads(completed.stdout)
                    except json.JSONDecodeError:
                        payload = None
                    if completed.returncode != 0 or payload != expected_payload:
                        raise SystemExit(f"{name} {path} incorrect result: code={completed.returncode} "
                                         f"expected files={len(expected)} truncated={expected_truncated} "
                                         f"actual={str(payload)[:500]!r} stderr={completed.stderr[:500]!r}")
                    payloads[path] = payload
                    samples[path].append(elapsed)
                    bench_support.record_output(verification[path], completed.stdout)
                    verification[path]["files"] += len(payload["files"])
                bench_support.require_equal_outputs(payloads, order, f"{name} run {run_index} produced different JSON across execution paths")
                report["cross_path_comparisons"] += 1
            summary = {path: bench_support.summarize_ns(samples[path]) for path in PATHS}
            bench_support.finalize_verification(summary, verification, PATHS)
            direct, delegated, overhead = bench_support.backend_comparisons(summary, ("native", "fd"))
            report["workloads"][name] = {
                "fixture": str(root), "fixture_files": sum(len(files) for _, _, files in os.walk(root)),
                "fixture_bytes": sum(path.stat().st_size for path in root.rglob("*") if path.is_file()),
                "expected_total_matches": len(expected_all), "expected_emitted": len(expected),
                "expected_truncated": expected_truncated, "paths": summary,
                "direct_comparison": direct, "delegated_comparison": delegated,
                "delegate_median_overhead_ratio": overhead,
            }
            bench_support.print_interleaved_workload(name, summary, PATHS, direct, delegated)
            print("  delegate overhead", {path: round(value, 3) for path, value in overhead.items()})

        bench_support.finalize_workload_report(
            report, args.runs, count_key="files", expected_key="expected_emitted")
        report["gate_scope"] = "correctness and output identity are gated; timing ratios select the production default and are reported without a parity claim"
        report["comparison_policy"] = "any mismatch raises SystemExit before a report is written; the counter records completed equal comparisons only"
        bench_support.write_report(args.output, report, ensure_ascii=True)
        return bench_support.finish_interleaved_report(report)


if __name__ == "__main__":
    raise SystemExit(main())
