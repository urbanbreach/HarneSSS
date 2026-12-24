#!/usr/bin/env python3
"""Correctness-checked, interleaved benchmark for direct, delegated, and installed search paths."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

import cpu_state

PATHS = ("native-direct", "ripgrep-direct", "native-delegated", "ripgrep-delegated",
         "native-installed", "ripgrep-installed")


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


def installed_environment(base, root, harness, native, backend):
    config = root / f"config-{backend}"
    home = root / f"home-{backend}"
    state = root / f"state-{backend}"
    for directory in (config, home, state):
        directory.mkdir(parents=True)
    backends = {"search": backend, "find": "native", "json": "native",
                "pick": "native", "diff": "native", "web-search": "off"}
    selections = [{"capability": capability, "backend": selected}
                  for capability, selected in backends.items()]
    path = config / "harness" / "installer" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"format_version": 1, "profile": "recommended",
                                "selections": selections, "plugins": []}, separators=(",", ":")))
    path.chmod(0o600)
    env = base.copy()
    env.update({"HOME": str(home), "XDG_CONFIG_HOME": str(config), "XDG_STATE_HOME": str(state),
                "HARNESS_MANAGER": str(harness.parent / "harness-manager"),
                "HARNESS_NATIVE": str(native)})
    return env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    parser.add_argument("--native", type=Path, default=Path("./harness-native"))
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--default-backend", choices=("native", "ripgrep"), default="ripgrep")
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be positive")
    harness = args.harness.resolve()
    native = args.native.resolve()
    manager = harness.parent / "harness-manager"
    if not manager.is_file():
        raise SystemExit(f"installed-path benchmark requires {manager}")
    with tempfile.TemporaryDirectory(prefix="harness-search-bench-") as temporary, \
            tempfile.TemporaryDirectory(prefix="harness-search-installed-") as installed_temporary:
        root = Path(temporary)
        # 13,824,664 bytes, 128 files, deterministic content, eight rare matches and one regex workload.
        block = ("lorem ipsum dolor sit amet " * 1000) + "\n"
        for index in range(128):
            content = block * 4
            if index % 16 == 0:
                content += f"needle-{index} alpha123\n"
            (root / f"file-{index:03}.txt").write_text(content)
        file_count = sum(1 for path in root.iterdir() if path.is_file())
        cpu_before = cpu_state.snapshot(file_count=file_count)
        workloads = {
            "literal-rare": ("needle-", 8),
            "regex-rare": (r"alpha[0-9]+", 8),
            "literal-absent": ("not-present-anywhere", 0),
        }
        report = {
            "harness": str(harness),
            "native": str(native),
            "manager": str(manager),
            "runs": args.runs,
            "warmup_rounds": 1,
            "default_backend": args.default_backend,
            "output_comparison": "raw stdout bytes and parsed JSON across all six paths",
            "fixture_bytes": sum(p.stat().st_size for p in root.iterdir()),
            "expected_match_counts": {name: expected for name, (_, expected) in workloads.items()},
            "cross_path_comparisons": 0,
            "workloads": {},
        }
        installed_root = Path(installed_temporary)
        env = os.environ.copy()
        for marker in ("HARNESS_MANAGER_DELEGATING", "HARNESS_NATIVE_DELEGATING"):
            env.pop(marker, None)
        isolated_home = installed_root / "isolated-home"
        isolated_config = installed_root / "isolated-config"
        isolated_state = installed_root / "isolated-state"
        for directory in (isolated_home, isolated_config, isolated_state):
            directory.mkdir()
        env.update({"HOME": str(isolated_home), "XDG_CONFIG_HOME": str(isolated_config),
                    "XDG_STATE_HOME": str(isolated_state), "HARNESS_NATIVE": str(native),
                    "HARNESS_MANAGER": str(manager)})
        installed_envs = {backend: installed_environment(env, installed_root, harness, native, backend)
                          for backend in ("native", "ripgrep")}
        for name, (pattern, expected_count) in workloads.items():
            samples = {path: [] for path in PATHS}
            verification = {path: {"runs": 0, "matches": 0, "stdout_bytes": 0} for path in PATHS}
            positions = {path: [0] * len(PATHS) for path in PATHS}
            for round_index in range(args.runs + 1):
                warmup = round_index == 0
                rotation = 0 if warmup else (round_index - 1) % len(PATHS)
                order = PATHS[rotation:] + PATHS[:rotation]
                payloads = {}
                raw_payloads = {}
                for position, path in enumerate(order):
                    direct = path.endswith("-direct")
                    installed = path.endswith("-installed")
                    binary = native if direct else harness
                    backend = "native" if path.startswith("native-") else "ripgrep"
                    command = [str(binary), "search", "--workspace", str(root), "--pattern", pattern]
                    if not installed:
                        command.extend(["--backend", backend])
                    command.extend(["--yes", "--json", "--limit", "512"])
                    run_env = installed_envs[backend] if installed else env
                    started = time.perf_counter_ns()
                    completed = subprocess.run(command, capture_output=True, env=run_env, timeout=60)
                    elapsed = time.perf_counter_ns() - started
                    try:
                        payload = json.loads(completed.stdout)
                    except json.JSONDecodeError:
                        payload = None
                    if completed.returncode != 0 or completed.stderr or not isinstance(payload, dict) or set(payload) != {"matches", "truncated"}:
                        raise SystemExit(f"{name} {path} failed: code={completed.returncode} "
                                         f"stdout={completed.stdout[:500]!r} stderr={completed.stderr[:500]!r}")
                    matches = payload["matches"]
                    if len(matches) != expected_count or payload["truncated"] is not False:
                        raise SystemExit(f"{name} {path} returned incorrect results: expected {expected_count} "
                                         f"untruncated matches, got {len(matches)} truncated={payload['truncated']}")
                    payloads[path] = payload
                    raw_payloads[path] = completed.stdout
                    if not warmup:
                        positions[path][position] += 1
                        samples[path].append(elapsed)
                        verification[path]["runs"] += 1
                        verification[path]["matches"] += len(matches)
                        verification[path]["stdout_bytes"] += len(completed.stdout)
                reference = payloads[order[0]]
                if any(payloads[path] != reference for path in order[1:]):
                    raise SystemExit(f"{name} round {round_index} produced different JSON across execution paths")
                raw_reference = raw_payloads[order[0]]
                if any(raw_payloads[path] != raw_reference for path in order[1:]):
                    raise SystemExit(f"{name} round {round_index} produced different raw stdout across execution paths")
                if not warmup:
                    report["cross_path_comparisons"] += 1
            summary = {path: summarize(samples[path]) for path in PATHS}
            for path in PATHS:
                summary[path]["output_verification"] = verification[path]
            direct_comparison = ratio_summary(summary, ("native-direct", "ripgrep-direct"))
            delegated_comparison = ratio_summary(summary, ("native-delegated", "ripgrep-delegated"))
            installed_comparison = ratio_summary(summary, ("native-installed", "ripgrep-installed"))
            other_backend = "ripgrep" if args.default_backend == "native" else "native"
            default_not_slower = (summary[f"{args.default_backend}-installed"]["median_ns"]
                                  <= summary[f"{other_backend}-installed"]["median_ns"])
            delegate_overhead = {
                backend: summary[f"{backend}-delegated"]["median_ns"] / summary[f"{backend}-direct"]["median_ns"]
                for backend in ("native", "ripgrep")
            }
            report["workloads"][name] = {
                "paths": summary,
                "direct_comparison": direct_comparison,
                "delegated_comparison": delegated_comparison,
                "installed_comparison": installed_comparison,
                "installed_default_not_slower": default_not_slower,
                "position_counts": positions,
                "delegate_median_overhead_ratio": delegate_overhead,
            }
            print(name, {path: round(summary[path]["median_ns"] / 1e6, 3) for path in PATHS})
            for label, comparison in (("direct", direct_comparison), ("delegated", delegated_comparison),
                                      ("installed", installed_comparison)):
                print(f"  {label} ratios", {path: round(v["median_ratio_to_fastest"], 3)
                                            for path, v in comparison["paths"].items()})
            print("  delegate overhead", {path: round(value, 3) for path, value in delegate_overhead.items()})
        direct_comparisons = [workload["direct_comparison"] for workload in report["workloads"].values()]
        delegated_comparisons = [workload["delegated_comparison"] for workload in report["workloads"].values()]
        installed_comparisons = [workload["installed_comparison"] for workload in report["workloads"].values()]
        report["gate_scope"] = (
            "this script exits 0 only when all_output_verified and positions_balanced are true and no internal "
            "error occurs; cross-backend ordering metrics are informational. Overall hard gates: identical output, "
            "balanced positions, unchanged conformance suites, benchmark/installer default consistency, and "
            "per-backend interleaved A/B regression (bench/search_ab.py)."
        )
        report["hard_gates"] = [
            "all_output_verified",
            "positions_balanced",
            "conformance_suites",
            "benchmark_installer_default_consistency",
            "per_backend_ab_regression",
        ]
        report["informational_gates"] = [
            "all_within_10_percent",
            "delegated_within_10_percent",
            "installed_within_10_percent",
            "installed_default_not_slower",
            "installed_native_over_ripgrep_geometric_mean",
        ]
        report["all_within_10_percent"] = all(value["within_10_percent"] for comparison in direct_comparisons
                                               for value in comparison["paths"].values())
        report["installed_default_not_slower"] = all(workload["installed_default_not_slower"]
                                                      for workload in report["workloads"].values())
        report["installed_native_over_ripgrep_geometric_mean"] = statistics.geometric_mean(
            workload["paths"]["native-installed"]["median_ns"] / workload["paths"]["ripgrep-installed"]["median_ns"]
            for workload in report["workloads"].values())
        # A short smoke run cannot visit every rotation; require full coverage
        # only when there are at least as many measured rounds as positions.
        report["positions_balanced"] = all((args.runs < len(counts) or min(counts) >= 1)
                                           and max(counts) - min(counts) <= 1
                                            for workload in report["workloads"].values()
                                            for counts in workload["position_counts"].values())
        report["delegated_within_10_percent"] = all(value["within_10_percent"] for comparison in delegated_comparisons
                                                     for value in comparison["paths"].values())
        report["installed_within_10_percent"] = all(value["within_10_percent"] for comparison in installed_comparisons
                                                     for value in comparison["paths"].values())
        report["all_output_verified"] = all(
            verification["runs"] == args.runs and verification["matches"] == args.runs * report["expected_match_counts"][name]
            for name, workload in report["workloads"].items()
            for verification in [path["output_verification"] for path in workload["paths"].values()]
        )
        report["cpu_state"] = {"before": cpu_before, "after": cpu_state.snapshot(file_count=file_count)}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print(f"all_output_verified={report['all_output_verified']} cross_path_comparisons={report['cross_path_comparisons']}")
        print(f"all_within_10_percent={report['all_within_10_percent']} (informational direct backend ordering)")
        print(f"delegated_within_10_percent={report['delegated_within_10_percent']} (informational core-delegated comparison)")
        print(f"installed_within_10_percent={report['installed_within_10_percent']} (informational non-default parity)")
        print(f"installed_default_not_slower={report['installed_default_not_slower']} (informational backend={args.default_backend})")
        print(f"installed_native_over_ripgrep_geometric_mean={report['installed_native_over_ripgrep_geometric_mean']} (informational)")
        print(f"positions_balanced={report['positions_balanced']}")
        return 0 if (report["all_output_verified"] and report["positions_balanced"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
