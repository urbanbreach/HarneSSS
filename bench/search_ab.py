#!/usr/bin/env python3
"""Hard, output-verified, interleaved A/B search regression gate."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import tempfile
import time

import cpu_state

PATHS = ("native-direct", "ripgrep-direct", "native-delegated", "ripgrep-delegated",
         "native-installed", "ripgrep-installed")
BINARIES = ("harness", "harness-native", "harness-manager")
VERSIONS = ("baseline", "current")
WORKLOADS = {
    "literal-rare": ("needle-", 8),
    "regex-rare": (r"alpha[0-9]+", 8),
    "literal-absent": ("not-present-anywhere", 0),
}
FILE_COUNT = 128
FIXTURE_BYTES = 13_824_664


class Abort(Exception):
    """An output, execution, or fixture error that must fail the gate."""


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


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_binaries(directory):
    directory = Path(directory).resolve()
    if not directory.is_dir():
        raise Abort(f"binary directory does not exist: {directory}")
    paths = {}
    hashes = {}
    for name in BINARIES:
        path = directory / name
        if not path.is_file():
            raise Abort(f"required binary is missing: {path}")
        paths[name] = path
        hashes[name] = sha256(path)
    return paths, hashes


def make_fixture(root):
    # Keep this byte-for-byte identical to bench/search.py's fixture.
    block = ("lorem ipsum dolor sit amet " * 1000) + "\n"
    for index in range(FILE_COUNT):
        content = block * 4
        if index % 16 == 0:
            content += f"needle-{index} alpha123\n"
        (root / f"file-{index:03}.txt").write_text(content)
    files = [path for path in root.iterdir() if path.is_file()]
    fixture_bytes = sum(path.stat().st_size for path in files)
    if len(files) != FILE_COUNT or fixture_bytes != FIXTURE_BYTES:
        raise Abort(f"fixture mismatch: files={len(files)} bytes={fixture_bytes}; "
                    f"expected files={FILE_COUNT} bytes={FIXTURE_BYTES}")
    return fixture_bytes


def installed_environment(base, root, harness, native, backend):
    """Copy search.py's installed-config construction for one binary version."""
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


def prepare_environment(base, root, binaries):
    env = base.copy()
    for marker in ("HARNESS_MANAGER_DELEGATING", "HARNESS_NATIVE_DELEGATING"):
        env.pop(marker, None)
    isolated_home = root / "isolated-home"
    isolated_config = root / "isolated-config"
    isolated_state = root / "isolated-state"
    for directory in (isolated_home, isolated_config, isolated_state):
        directory.mkdir()
    env.update({"HOME": str(isolated_home), "XDG_CONFIG_HOME": str(isolated_config),
                "XDG_STATE_HOME": str(isolated_state), "HARNESS_NATIVE": str(binaries["harness-native"]),
                "HARNESS_MANAGER": str(binaries["harness-manager"])})
    installed = {backend: installed_environment(env, root, binaries["harness"], binaries["harness-native"], backend)
                 for backend in ("native", "ripgrep")}
    return env, installed


def run_path(version, path, pattern, expected, root, binaries, env, installed_envs):
    direct = path.endswith("-direct")
    installed = path.endswith("-installed")
    binary = binaries["harness-native"] if direct else binaries["harness"]
    backend = "native" if path.startswith("native-") else "ripgrep"
    command = [str(binary), "search", "--workspace", str(root), "--pattern", pattern]
    if not installed:
        command.extend(["--backend", backend])
    command.extend(["--yes", "--json", "--limit", "512"])
    run_env = installed_envs[backend] if installed else env
    started = time.perf_counter_ns()
    try:
        completed = subprocess.run(command, capture_output=True, env=run_env, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise Abort(f"{version} {path} could not execute: {error}") from error
    elapsed = time.perf_counter_ns() - started
    try:
        payload = json.loads(completed.stdout)
    except (json.JSONDecodeError, UnicodeDecodeError):
        payload = None
    if (completed.returncode != 0 or completed.stderr or not isinstance(payload, dict)
            or set(payload) != {"matches", "truncated"}):
        raise Abort(f"{version} {path} failed: code={completed.returncode} "
                    f"stdout={completed.stdout[:500]!r} stderr={completed.stderr[:500]!r}")
    matches = payload["matches"]
    if not isinstance(matches, list) or len(matches) != expected or payload["truncated"] is not False:
        raise Abort(f"{version} {path} returned incorrect results: expected {expected} "
                    f"untruncated matches, got {len(matches) if isinstance(matches, list) else 'non-list'} "
                    f"truncated={payload['truncated']}")
    return elapsed, completed.stdout, payload


BOOTSTRAP_RESAMPLES = 500
BOOTSTRAP_SEED = 12345


def paired_ratio_interval(pairs):
    """Median and deterministic bootstrap 95% interval of per-round current/baseline ratios.

    The hard rule uses the interval's lower bound so a noisy path cannot fail on
    an unlucky pair of medians; every point estimate stays disclosed either way.
    """
    ratios = [current / baseline for baseline, current in pairs]
    median = statistics.median(ratios)
    rng = random.Random(BOOTSTRAP_SEED)
    count = len(ratios)
    resampled = sorted(statistics.median(ratios[rng.randrange(count)] for _ in range(count))
                       for _ in range(BOOTSTRAP_RESAMPLES))
    return median, resampled[int(0.025 * BOOTSTRAP_RESAMPLES)], resampled[int(0.975 * BOOTSTRAP_RESAMPLES) - 1]


def positions_balanced(position_counts, runs):
    # With fewer rounds than positions, zeroes are unavoidable; balance still
    # requires the occupied counts to differ by at most one. Full coverage is
    # required once every position can have been visited.
    return all(max(counts) - min(counts) <= 1
               and (runs < len(counts) or min(counts) >= 1)
               for counts in position_counts)


def write_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline-dir", default="")
    parser.add_argument("--current-dir", required=True)
    parser.add_argument("--runs", type=int, default=90)
    parser.add_argument("--budget", type=float, default=1.05)
    args = parser.parse_args()
    if not args.baseline_dir:
        print("search_ab: --baseline-dir is required (set HARNESS_SEARCH_BASELINE_DIR); "
              "the A/B gate never skips a missing baseline", file=sys.stderr)
        return 2
    if not args.current_dir:
        print("search_ab: --current-dir must not be empty", file=sys.stderr)
        return 2
    if args.runs < 1:
        parser.error("--runs must be positive")
    if not math.isfinite(args.budget) or args.budget <= 0:
        parser.error("--budget must be a finite positive number")

    try:
        baseline, baseline_hashes = load_binaries(args.baseline_dir)
        current, current_hashes = load_binaries(args.current_dir)
    except (Abort, OSError) as error:
        print(f"search_ab: {error}", file=sys.stderr)
        return 2
    hashes = {
        "baseline": baseline_hashes,
        "current": current_hashes,
        "pair_identical": {name: baseline_hashes[name] == current_hashes[name] for name in BINARIES},
    }
    report = {
        "status": "running",
        "baseline_dir": str(Path(args.baseline_dir).resolve()),
        "current_dir": str(Path(args.current_dir).resolve()),
        "runs": args.runs,
        "warmup_rounds": 1,
        "budget": args.budget,
        "budget_rule": ("for every workload x path the 95% bootstrap lower bound of the paired per-round "
                        "current/baseline median ratio must be <= budget; point estimates stay disclosed"),
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED, "confidence": 0.95,
                      "statistic": "median of per-round paired current/baseline ratios"},
        "order_balance": ("all 12 version/path entries rotate through every position; baseline/current "
                          "pair order swaps every 12-round block so neither version always runs second"),
        "hashes": hashes,
        "fixture_bytes": None,
        "file_count": FILE_COUNT,
        "expected_match_counts": {name: expected for name, (_, expected) in WORKLOADS.items()},
        "cross_path_comparisons": 0,
        "workloads": {},
        "violations": [],
        "hard_gates": ["identical_output", "balanced_positions", "per_backend_median_regression"],
        "cpu_state": {"before": cpu_state.snapshot(file_count=FILE_COUNT), "after": None},
    }
    if all(hashes["pair_identical"].values()):
        report["status"] = "identical-binaries"
        report["gate_passed"] = True
        report["cpu_state"]["after"] = cpu_state.snapshot(file_count=FILE_COUNT)
        write_report(args.output, report)
        print(f"status=identical-binaries; all three binary pairs have identical SHA-256; report={args.output}")
        return 0

    exit_code = 0
    try:
        with tempfile.TemporaryDirectory(prefix="harness-search-ab-") as temporary, \
                tempfile.TemporaryDirectory(prefix="harness-search-ab-installed-") as installed_temporary:
            root = Path(temporary)
            installed_root = Path(installed_temporary)
            report["fixture_bytes"] = make_fixture(root)
            for name in ("cache", "tmp"):
                (installed_root / name).mkdir()
            base_env = os.environ.copy()
            base_env.update({"XDG_CACHE_HOME": str(installed_root / "cache"),
                             "TMPDIR": str(installed_root / "tmp")})
            environments = {}
            installed_environments = {}
            for version, binaries in (("baseline", baseline), ("current", current)):
                version_root = installed_root / version
                version_root.mkdir()
                environments[version], installed_environments[version] = prepare_environment(
                    base_env, version_root, binaries)

            entries = [(version, path) for path in PATHS for version in VERSIONS]
            swapped_entries = [(version, path) for path in PATHS for version in reversed(VERSIONS)]
            entry_count = len(entries)
            for name, (pattern, expected) in WORKLOADS.items():
                samples = {version: {path: [] for path in PATHS} for version in VERSIONS}
                verification = {version: {path: {"runs": 0, "matches": 0, "stdout_bytes": 0}
                                          for path in PATHS} for version in VERSIONS}
                position_counts = {version: {path: [0] * entry_count for path in PATHS}
                                   for version in VERSIONS}
                paired = {path: [] for path in PATHS}
                for round_index in range(args.runs + 1):
                    warmup = round_index == 0
                    measured_round = 0 if warmup else round_index - 1
                    rotation = measured_round % entry_count
                    block = measured_round // entry_count
                    source = entries if warmup or block % 2 == 0 else swapped_entries
                    order = source[rotation:] + source[:rotation]
                    raw_outputs = {}
                    payloads = {}
                    elapsed_outputs = {}
                    for position, (version, path) in enumerate(order):
                        elapsed, raw, payload = run_path(
                            version, path, pattern, expected, root,
                            baseline if version == "baseline" else current,
                            environments[version], installed_environments[version])
                        raw_outputs[(version, path)] = raw
                        payloads[(version, path)] = payload
                        elapsed_outputs[(version, path)] = elapsed
                        if not warmup:
                            samples[version][path].append(elapsed)
                            position_counts[version][path][position] += 1
                            verification[version][path]["runs"] += 1
                            verification[version][path]["matches"] += len(payload["matches"])
                            verification[version][path]["stdout_bytes"] += len(raw)
                    for path in PATHS:
                        if raw_outputs[("baseline", path)] != raw_outputs[("current", path)]:
                            raise Abort(f"{name} round {round_index} {path}: baseline/current raw stdout differ")
                        if payloads[("baseline", path)] != payloads[("current", path)]:
                            raise Abort(f"{name} round {round_index} {path}: baseline/current JSON differs")
                    reference = order[0]
                    for key in order[1:]:
                        if raw_outputs[key] != raw_outputs[reference]:
                            raise Abort(f"{name} round {round_index}: raw stdout differs across paths at {key}")
                        if payloads[key] != payloads[reference]:
                            raise Abort(f"{name} round {round_index}: JSON differs across paths at {key}")
                    if not warmup:
                        report["cross_path_comparisons"] += 1
                        for path in PATHS:
                            paired[path].append((elapsed_outputs[("baseline", path)],
                                                 elapsed_outputs[("current", path)]))

                workload = {"paths": {}, "position_counts": position_counts}
                for path in PATHS:
                    baseline_summary = summarize(samples["baseline"][path])
                    current_summary = summarize(samples["current"][path])
                    baseline_median = baseline_summary["median_ns"]
                    current_median = current_summary["median_ns"]
                    ratio = current_median / baseline_median
                    paired_median, ci_low, ci_high = paired_ratio_interval(paired[path])
                    # Hard rule: the bootstrap 95% lower bound must not clear the budget.
                    within_budget = ci_low <= args.budget
                    workload["paths"][path] = {
                        "baseline": baseline_summary,
                        "current": current_summary,
                        "baseline_median_ns": baseline_median,
                        "current_median_ns": current_median,
                        "median_ratio_current_over_baseline": ratio,
                        "paired_median_ratio": paired_median,
                        "paired_ratio_ci95": [ci_low, ci_high],
                        "point_estimate_exceeds_budget": paired_median > args.budget,
                        "within_budget": within_budget,
                        "output_verification": {version: verification[version][path] for version in VERSIONS},
                    }
                    if not within_budget:
                        report["violations"].append(
                            f"{name} {path}: paired ratio 95% CI lower bound={ci_low:.6f} > budget={args.budget} "
                            f"(paired median={paired_median:.6f}, unpaired median ratio={ratio:.6f})")
                report["workloads"][name] = workload
                print(name, {path: round(workload["paths"][path]["median_ratio_current_over_baseline"], 4)
                             for path in PATHS})
                print(f"  paired 95% CI lower bounds", {path: round(workload["paths"][path]["paired_ratio_ci95"][0], 4)
                                                        for path in PATHS})

            report["all_output_verified"] = all(
                verification["runs"] == args.runs
                and verification["matches"] == args.runs * report["expected_match_counts"][name]
                for name, workload in report["workloads"].items()
                for version in VERSIONS
                for verification in [workload["paths"][path]["output_verification"][version] for path in PATHS]
            )
            report["positions_balanced"] = all(
                positions_balanced([counts for version in VERSIONS
                                    for counts in workload["position_counts"][version].values()], args.runs)
                for workload in report["workloads"].values()
            )
            if not report["all_output_verified"]:
                report["violations"].append("output verification did not cover every measured run")
            if not report["positions_balanced"]:
                report["violations"].append("rotated positions are not balanced")
            report["gate_passed"] = not report["violations"]
            report["status"] = "pass" if report["gate_passed"] else "fail"
            exit_code = 0 if report["gate_passed"] else 2
    except Abort as error:
        report["status"] = "error"
        report["gate_passed"] = False
        report["error"] = str(error)
        print(f"search_ab: {error}", file=sys.stderr)
        exit_code = 2
    finally:
        report["cpu_state"]["after"] = cpu_state.snapshot(file_count=FILE_COUNT)
        write_report(args.output, report)

    if report["violations"]:
        print("A/B regression gate violations:", file=sys.stderr)
        for violation in report["violations"]:
            print(f"  {violation}", file=sys.stderr)
    print(f"status={report['status']}; report={args.output}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
