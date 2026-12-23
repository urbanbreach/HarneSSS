#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct and delegated find paths."""
import argparse
import fnmatch
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import tempfile
import time

PATHS = ("native-direct", "fd-direct", "native-delegated", "fd-delegated")


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def summarize(values):
    return {"median_ns": statistics.median(values), "p95_ns": percentile(values, 0.95),
            "min_ns": min(values), "max_ns": max(values), "samples_ns": values}


def ratio_summary(summary, paths):
    fastest = min(paths, key=lambda path: summary[path]["median_ns"])
    fastest_value = summary[fastest]["median_ns"]
    return {"fastest": fastest, "paths": {path: {
        "median_ratio_to_fastest": summary[path]["median_ns"] / fastest_value,
        "within_10_percent": summary[path]["median_ns"] / fastest_value <= 1.10,
    } for path in paths}}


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
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--native", type=Path, default=Path("./harness-find"))
    parser.add_argument("--fd", type=Path, default=Path("./harness-find-fd"))
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be positive")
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
                rotation = run_index % len(PATHS)
                order = PATHS[rotation:] + PATHS[:rotation]
                if run_index % 2:
                    order = tuple(reversed(order))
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
                    started = time.perf_counter_ns()
                    completed = subprocess.run(command, capture_output=True, env=env, timeout=90)
                    elapsed = time.perf_counter_ns() - started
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
                    verification[path]["runs"] += 1
                    verification[path]["files"] += len(payload["files"])
                    verification[path]["stdout_bytes"] += len(completed.stdout)
                    import hashlib
                    verification[path]["sha256"].add(hashlib.sha256(completed.stdout).hexdigest())
                reference = payloads[order[0]]
                if any(payloads[path] != reference for path in order[1:]):
                    raise SystemExit(f"{name} run {run_index} produced different JSON across execution paths")
                report["cross_path_comparisons"] += 1
            summary = {path: summarize(samples[path]) for path in PATHS}
            for path in PATHS:
                verification[path]["sha256"] = sorted(verification[path]["sha256"])
                summary[path]["output_verification"] = verification[path]
            direct = ratio_summary(summary, ("native-direct", "fd-direct"))
            delegated = ratio_summary(summary, ("native-delegated", "fd-delegated"))
            overhead = {backend: summary[f"{backend}-delegated"]["median_ns"] / summary[f"{backend}-direct"]["median_ns"]
                        for backend in ("native", "fd")}
            report["workloads"][name] = {
                "fixture": str(root), "fixture_files": sum(len(files) for _, _, files in os.walk(root)),
                "fixture_bytes": sum(path.stat().st_size for path in root.rglob("*") if path.is_file()),
                "expected_total_matches": len(expected_all), "expected_emitted": len(expected),
                "expected_truncated": expected_truncated, "paths": summary,
                "direct_comparison": direct, "delegated_comparison": delegated,
                "delegate_median_overhead_ratio": overhead,
            }
            print(name, {path: round(summary[path]["median_ns"] / 1e6, 3) for path in PATHS})
            print("  direct", direct["fastest"], {path: round(value["median_ratio_to_fastest"], 3)
                                                   for path, value in direct["paths"].items()})
            print("  delegated", delegated["fastest"], {path: round(value["median_ratio_to_fastest"], 3)
                                                         for path, value in delegated["paths"].items()})
            print("  delegate overhead", {path: round(value, 3) for path, value in overhead.items()})

        report["all_output_verified"] = all(
            path["output_verification"]["runs"] == args.runs and
            path["output_verification"]["files"] == args.runs * workload["expected_emitted"] and
            len(path["output_verification"]["sha256"]) == 1
            for workload in report["workloads"].values() for path in workload["paths"].values())
        report["expected_cross_path_comparisons"] = args.runs * len(report["workloads"])
        report["all_comparisons_equal"] = report["cross_path_comparisons"] == report["expected_cross_path_comparisons"]
        report["direct_within_10_percent"] = all(value["within_10_percent"] for workload in report["workloads"].values()
                                                 for value in workload["direct_comparison"]["paths"].values())
        report["delegated_within_10_percent"] = all(value["within_10_percent"] for workload in report["workloads"].values()
                                                    for value in workload["delegated_comparison"]["paths"].values())
        report["gate_scope"] = "correctness and output identity are gated; timing ratios select the production default and are reported without a parity claim"
        report["comparison_policy"] = "any mismatch raises SystemExit before a report is written; the counter records completed equal comparisons only"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(f"all_output_verified={report['all_output_verified']} comparisons={report['cross_path_comparisons']}/{report['expected_cross_path_comparisons']}")
        print(f"direct_within_10_percent={report['direct_within_10_percent']} delegated_within_10_percent={report['delegated_within_10_percent']}")
        return 0 if report["all_output_verified"] and report["all_comparisons_equal"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
