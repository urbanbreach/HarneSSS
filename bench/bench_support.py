#!/usr/bin/env python3
"""Shared mechanics for the interleaved correctness-checked benchmark scripts."""
import argparse
import datetime
import hashlib
import importlib.util
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"
DEFAULT_LOCALE = "C.UTF-8"
SEARCH_FILE_COUNT = 128


def host_info():
    return {"platform": platform.platform(), "machine": platform.machine(),
            "processor": platform.processor(), "cpu_count": os.cpu_count()}


def bench_parser(backends=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--harness", type=Path, default=Path("./harness"))
    for flag, default in (backends or {}).items():
        parser.add_argument(f"--{flag}", type=Path, default=Path(default))
    parser.add_argument("--runs", type=int, default=30)
    return parser


def parse_interleaved(parser):
    args = parser.parse_args()
    if args.runs < 1:
        raise SystemExit("--runs must be positive")
    return args


def parse_evidence_args(default_output, root, argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) > 3:
        raise SystemExit(f"usage: bench/{Path(argv[0]).name} [OUTPUT_DIR [BINARY]]")
    output = Path(argv[1]) if len(argv) > 1 else default_output
    binary = Path(argv[2]) if len(argv) > 2 else root / "harness"
    if not output.is_absolute():
        output = root / output
    if not binary.is_absolute():
        binary = root / binary
    output.mkdir(parents=True, exist_ok=True)
    return output, binary


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def nearest_rank_percentile(sorted_values, percent):
    if not sorted_values:
        return None
    return sorted_values[max(0, math.ceil(percent / 100 * len(sorted_values)) - 1)]


def summarize_ms(values):
    ordered = sorted(values)
    return {
        "min_ms": ordered[0],
        "median_ms": statistics.median(ordered),
        "p95_ms": nearest_rank_percentile(ordered, 95),
        "max_ms": ordered[-1],
    }


def measurement_row(command, summary, repetitions):
    return {"command": [str(x) for x in command], "repetitions": repetitions,
            "median_ms": summary["median_ms"], "min_ms": summary["min_ms"],
            "max_ms": summary["max_ms"], "p95_ms": summary["p95_ms"]}


def summarize_ns(values, *, nearest_p95=False):
    ordered = sorted(values)
    p95 = nearest_rank_percentile(ordered, 95) if nearest_p95 else percentile(values, 0.95)
    return {"median_ns": statistics.median(values), "p95_ns": p95,
            "min_ns": ordered[0], "max_ns": ordered[-1], "samples_ns": values}


def check_duration_stats(row, iterations):
    durations = row["durations_ns"]
    assert row["iterations"] == len(durations) == iterations
    assert all(value > 0 for value in durations)
    ordered = sorted(durations)
    assert row["median_ns"] == ordered[(len(ordered) - 1) // 2]
    assert row["p95_ns"] == nearest_rank_percentile(ordered, 95)
    assert row["max_ns"] == ordered[-1]


def evidence_summary(binary, command, gate, gate_ns, digest, **fields):
    return {"binary": str(binary), "binary_size_bytes": binary.stat().st_size,
            "binary_sha256": digest, "command": [str(binary), command],
            "gate": gate, "gate_ns": gate_ns, "passed": True,
            "deterministic_repeat": True, **fields}


def ratio_summary(summary, paths):
    fastest = min(paths, key=lambda path: summary[path]["median_ns"])
    fastest_value = summary[fastest]["median_ns"]
    return {"fastest": fastest, "paths": {path: {
        "median_ratio_to_fastest": summary[path]["median_ns"] / fastest_value,
        "within_10_percent": summary[path]["median_ns"] / fastest_value <= 1.10,
    } for path in paths}}


def backend_comparisons(summary, backends):
    direct = ratio_summary(summary, tuple(f"{backend}-direct" for backend in backends))
    delegated = ratio_summary(summary, tuple(f"{backend}-delegated" for backend in backends))
    overhead = {backend: summary[f"{backend}-delegated"]["median_ns"]
                / summary[f"{backend}-direct"]["median_ns"] for backend in backends}
    return direct, delegated, overhead


def interleaved_order(paths, run_index):
    rotation = run_index % len(paths)
    order = paths[rotation:] + paths[:rotation]
    if run_index % 2:
        order = tuple(reversed(order))
    return order


def positions_balanced(position_counts, runs):
    return all(max(counts) - min(counts) <= 1
               and (runs < len(counts) or min(counts) >= 1)
               for counts in position_counts)


def timed_run(command, env, timeout=90):
    started = time.perf_counter_ns()
    completed = subprocess.run(command, capture_output=True, env=env, timeout=timeout)
    return time.perf_counter_ns() - started, completed


def record_output(verification, stdout):
    verification["runs"] += 1
    verification["stdout_bytes"] += len(stdout)
    verification["sha256"].add(bytes_sha256(stdout))


def require_equal_outputs(outputs, order, message):
    reference = outputs[order[0]]
    if any(outputs[item] != reference for item in order[1:]):
        raise SystemExit(message)


def require_verified_stdout(completed, expected, label):
    if completed.returncode != 0 or completed.stdout != expected or completed.stderr:
        raise SystemExit(f"{label} incorrect result: code={completed.returncode} "
                         f"expected={len(expected)} actual={len(completed.stdout)} "
                         f"stderr={completed.stderr[:500]!r}")


def finalize_verification(summary, verification, paths):
    for path in paths:
        verification[path]["sha256"] = sorted(verification[path]["sha256"])
        summary[path]["output_verification"] = verification[path]


def finalize_workload_report(report, runs, *, count_key="stdout_bytes", expected_key="expected_bytes"):
    report["all_output_verified"] = all(
        path["output_verification"]["runs"] == runs and
        path["output_verification"][count_key] == runs * workload[expected_key] and
        len(path["output_verification"]["sha256"]) == 1
        for workload in report["workloads"].values() for path in workload["paths"].values())
    report["expected_cross_path_comparisons"] = runs * len(report["workloads"])
    report["all_comparisons_equal"] = report["cross_path_comparisons"] == report["expected_cross_path_comparisons"]
    report["direct_within_10_percent"] = all(value["within_10_percent"] for workload in report["workloads"].values()
                                             for value in workload["direct_comparison"]["paths"].values())
    report["delegated_within_10_percent"] = all(value["within_10_percent"] for workload in report["workloads"].values()
                                                for value in workload["delegated_comparison"]["paths"].values())


def print_interleaved_workload(name, summary, paths, direct, delegated):
    print(name, {path: round(summary[path]["median_ns"] / 1e6, 3) for path in paths})
    print("  direct", direct["fastest"], {path: round(value["median_ratio_to_fastest"], 3)
                                          for path, value in direct["paths"].items()})
    print("  delegated", delegated["fastest"], {path: round(value["median_ratio_to_fastest"], 3)
                                                for path, value in delegated["paths"].items()})


def finish_interleaved_report(report):
    print(f"all_output_verified={report['all_output_verified']} comparisons={report['cross_path_comparisons']}/{report['expected_cross_path_comparisons']}")
    print(f"direct_within_10_percent={report['direct_within_10_percent']} delegated_within_10_percent={report['delegated_within_10_percent']}")
    return 0 if report["all_output_verified"] and report["all_comparisons_equal"] else 2


def bytes_sha256(data):
    return hashlib.sha256(data).hexdigest()


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_module(name, path, argv=None):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    if argv is not None:
        sys.argv = list(argv)
    spec.loader.exec_module(module)
    return module


def write_json(path, payload, *, indent=2, sort_keys=False, ensure_ascii=True, trailing_newline=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii)
    path.write_text(text + ("\n" if trailing_newline else ""))


def write_report(path, report, *, ensure_ascii):
    write_json(path, report, sort_keys=True, ensure_ascii=ensure_ascii)


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def clean_env(keys, base=None):
    env = (os.environ if base is None else base).copy()
    for key in keys:
        env.pop(key, None)
    return env


def isolated_env(root, *, dirs=None, path=DEFAULT_PATH, tmpdir=None, extra=None):
    root = Path(root)
    if dirs is None:
        dirs = {
            "HOME": root / "home",
            "XDG_CONFIG_HOME": root / "config",
            "XDG_DATA_HOME": root / "data",
            "XDG_CACHE_HOME": root / "cache",
            "XDG_STATE_HOME": root / "state",
        }
    env = {"PATH": path, "LANG": DEFAULT_LOCALE, "LC_ALL": DEFAULT_LOCALE}
    env.update({key: str(value) for key, value in dirs.items()})
    env["TMPDIR"] = str(root if tmpdir is None else tmpdir)
    if extra:
        env.update(extra)
    return env


def is_executable(path):
    path = Path(path)
    return path.is_file() and os.access(path, os.X_OK)


def missing_executables(tools):
    return [f"{name} ({spec['path']})" for name, spec in tools.items()
            if not is_executable(spec["path"])]


def capture_baseline(command, env, cwd, expected_exit, timeout=60):
    proc = subprocess.run(command, env=env, cwd=cwd, capture_output=True, timeout=timeout)
    return {
        "exit_code": proc.returncode,
        "expected_exit_code": expected_exit,
        "stdout_sha256": bytes_sha256(proc.stdout),
        "stdout_bytes": len(proc.stdout),
        "stderr_sha256": bytes_sha256(proc.stderr),
        "stderr_bytes": len(proc.stderr),
    }


def run_json(command, env, timeout=120):
    proc = subprocess.run(command, env=env, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(command)}\n"
            f"stderr={proc.stderr.strip()}\nstdout={proc.stdout[:400]}"
        )
    return json.loads(proc.stdout)


def run_json_lines(command, env, timeout=120):
    proc = subprocess.run(command, env=env, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(command)}\n"
            f"stderr={proc.stderr.strip()}\nstdout={proc.stdout[:400]}"
        )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def run_script(command, env, cwd, *, timeout, label):
    proc = subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"{label} failed: {proc.stderr[-400:]}{proc.stdout[-400:]}")
    return proc


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def utc_now_z():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def process_tree(pid):
    out = []
    stack = [pid]
    seen = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        out.append(current)
        try:
            children = Path(f"/proc/{current}/task/{current}/children").read_text().split()
        except OSError:
            children = []
        stack.extend(int(child) for child in children if child.isdigit())
    return out


def tree_rss_kib(pid):
    rows = []
    total = 0
    for current in process_tree(pid):
        try:
            text = Path(f"/proc/{current}/status").read_text()
        except OSError:
            continue
        rss = 0
        for line in text.splitlines():
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1])
                break
        total += rss
        rows.append({"pid": current, "rss_kib": rss})
    return total, rows


def choose_cpu_pin(error_type=RuntimeError, *, strict=False):
    override = os.environ.get("HARNES_CPU_PIN", "").strip()
    try:
        available = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        available = None
    if override:
        try:
            cpu = int(override)
        except ValueError as error:
            if strict:
                raise SystemExit(f"HARNES_CPU_PIN must be an integer: {override!r}") from error
            raise
        if available is not None and cpu not in available:
            raise error_type(f"HARNES_CPU_PIN={cpu} is not in the process affinity set")
        if strict and cpu < 0:
            raise SystemExit(f"HARNES_CPU_PIN must be non-negative: {cpu}")
        return cpu
    return available[0] if available else None


def search_fixture_files(root, file_count=SEARCH_FILE_COUNT):
    root = Path(root)
    block = ("lorem ipsum dolor sit amet " * 1000) + "\n"
    for index in range(file_count):
        content = block * 4
        if index % 16 == 0:
            content += f"needle-{index} alpha123\n"
        (root / f"file-{index:03}.txt").write_text(content)
    return [path for path in root.iterdir() if path.is_file()]


def installed_search_environment(base, root, harness, native, backend):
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


def search_environment_set(base, root, harness, native, manager):
    env = clean_env(("HARNESS_MANAGER_DELEGATING", "HARNESS_NATIVE_DELEGATING"), base=base)
    for name in ("isolated-home", "isolated-config", "isolated-state"):
        (root / name).mkdir()
    env.update({"HOME": str(root / "isolated-home"), "XDG_CONFIG_HOME": str(root / "isolated-config"),
                "XDG_STATE_HOME": str(root / "isolated-state"), "HARNESS_NATIVE": str(native),
                "HARNESS_MANAGER": str(manager)})
    installed = {backend: installed_search_environment(env, root, harness, native, backend)
                 for backend in ("native", "ripgrep")}
    return env, installed


def build_runner(source, output, *, cc="cc", cflags=("-O2", "-Wall", "-Wextra"), force=False):
    source, output = Path(source), Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if force or not output.exists() or output.stat().st_mtime < source.stat().st_mtime:
        subprocess.run([cc, *cflags, "-o", str(output), str(source)], check=True)
    return output


def cli_main(main):
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001 - CLI failure report
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
