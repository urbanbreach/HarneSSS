#!/usr/bin/env python3
"""Reproducible P5.8 scorecard for HarneSSS against local reference harnesses.

The comparative section times only equivalent, non-network, non-model
operations (--version, --help) with isolated HOME/XDG directories and fixtures
from bench/compare.py. HarneSSS status is absolute. Features that have no
equivalent invocation across harnesses (search, parser, JSON, dispatch, session
resume, sidecar) are measured on HarneSSS alone and labelled absolute.

Every startup run is output-hash verified through bench/compare.py's C runner.
The page cache is never dropped: startup results are warm-page-cache numbers.
Cold page-cache measurement requires root (write to /proc/sys/vm/drop_caches)
and is recorded as skipped when unprivileged.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_compare(out: Path, runner: Path, harness: Path, ref_root: Path):
    os.environ["HARNES_RESULTS"] = str(out / "startup")
    os.environ["HARNES_RUNNER"] = str(runner)
    os.environ["HARNES_BIN"] = str(harness)
    os.environ["HARNES_REF_ROOT"] = str(ref_root)
    spec = importlib.util.spec_from_file_location("harnes_compare", BENCH / "compare.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_bench_module(name: str):
    spec = importlib.util.spec_from_file_location(f"harnes_{name}", BENCH / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ensure_runner(out: Path) -> Path:
    runner = out / "runner"
    source = BENCH / "runner.c"
    runner.parent.mkdir(parents=True, exist_ok=True)
    if not runner.exists() or runner.stat().st_mtime < source.stat().st_mtime:
        subprocess.run(
            ["cc", "-O2", "-Wall", "-Wextra", "-o", str(runner), str(source)],
            check=True,
        )
    return runner


def isolated_env(base: Path) -> dict:
    dirs = {
        "HOME": base / "home",
        "XDG_CONFIG_HOME": base / "xdg-config",
        "XDG_DATA_HOME": base / "xdg-data",
        "XDG_CACHE_HOME": base / "xdg-cache",
        "XDG_STATE_HOME": base / "xdg-state",
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "TZ": "UTC",
        "TMPDIR": str(base / "tmp"),
    }
    (base / "tmp").mkdir(parents=True, exist_ok=True)
    env.update({key: str(value) for key, value in dirs.items()})
    return env


def run_json_lines(cmd, env):
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"stderr={proc.stderr.strip()}\nstdout={proc.stdout[:400]}"
        )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def run_json(cmd, env):
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"stderr={proc.stderr.strip()}\nstdout={proc.stdout[:400]}"
        )
    return json.loads(proc.stdout)


def measure_dispatch(harness: Path, env: dict, reps: int = 5):
    rows = []
    for _ in range(reps):
        row = run_json([str(harness), "dispatch-bench"], env)
        if row["fixture"] != "native-read" or row["payload_bytes"] != 4 or row["checksum"] != 400:
            raise RuntimeError(f"dispatch-bench invariant broken: {row}")
        rows.append(row)
    medians = sorted(r["median_ns"] for r in rows)
    p95s = sorted(r["p95_ns"] for r in rows)
    return {
        "methodology": rows[0]["methodology"],
        "fixture": rows[0]["fixture"],
        "runs": reps,
        "iterations": rows[0]["iterations"],
        "checksum": rows[0]["checksum"],
        "payload_bytes": rows[0]["payload_bytes"],
        "median_ns": statistics.median(medians),
        "min_median_ns": medians[0],
        "max_median_ns": medians[-1],
        "p95_ns": statistics.median(p95s),
        "all_checksums_valid": True,
    }


def measure_session(harness: Path, env: dict, reps: int = 3):
    fixtures = {}
    for _ in range(reps):
        for row in run_json_lines([str(harness), "session-bench"], env):
            fixtures.setdefault(row["fixture"], []).append(row)
    out = {}
    for name, rows in sorted(fixtures.items()):
        medians = sorted(r["median_ns"] for r in rows)
        shapes = {
            (
                r["log_bytes"],
                r["log_offset"],
                r["log_bytes_read"],
                r["side_bytes_read"],
                r["tail_bytes"],
                r["payload_bytes"],
                r["checksum"],
            )
            for r in rows
        }
        if len(shapes) != 1:
            raise RuntimeError(f"session-bench shape/checksum changed for {name}")
        first = rows[0]
        out[name] = {
            "runs": len(rows),
            "iterations": first["iterations"],
            "log_bytes": first["log_bytes"],
            "log_bytes_read": first["log_bytes_read"],
            "side_bytes_read": first["side_bytes_read"],
            "payload_bytes": first["payload_bytes"],
            "checksum": first["checksum"],
            "median_ns": statistics.median(medians),
            "min_median_ns": medians[0],
            "max_median_ns": medians[-1],
        }
    return out


def measure_sidecar(out: Path, env: dict, reps: int):
    target = out / "sidecar.json"
    proc = subprocess.run(
        ["bash", str(BENCH / "run_sidecar.sh"), str(target), str(reps)],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"sidecar measurement failed: {proc.stderr[-400:]}")
    data = json.loads(target.read_text())
    return {
        "summary": data["summary"],
        "calls_per_repetition": data["calls_per_repetition"],
        "repetitions": data["repetitions"],
        "protocol_api_version": data["protocol_api_version"],
        "bench_sha256": data["bench_sha256"],
        "echo_sha256": data["echo_sha256"],
    }


def measure_microbench(out: Path, env: dict):
    target = out / "microbench.json"
    target.unlink(missing_ok=True)
    proc = subprocess.run(
        [
            "blood",
            "--json",
            "bench",
            "-k",
            "bench_",
            "--samples",
            "5",
            "--min-ms",
            "300",
            "--save",
            str(target),
        ],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=900,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"blood bench failed: {proc.stderr[-400:]}{proc.stdout[-400:]}")
    (out / "microbench.json.lock").unlink(missing_ok=True)
    # --save appends one JSON document per run; keep the newest document.
    lines = [line for line in target.read_text().splitlines() if line.strip()]
    data = json.loads(lines[-1])
    rows = []
    for row in data["rows"]:
        rows.append(
            {
                "name": row["name"],
                "iters_per_sample": row.get("ips"),
                "median_ns_per_iter": row.get("median_ns"),
                "p95_ns_per_iter": row.get("p95_ns"),
                "checksum": row.get("ck"),
                "allocs": row.get("allocs"),
                "heap_bytes": row.get("heap_bytes"),
                "buffer_copies": row.get("buffer_copies"),
            }
        )
    return {"rows": rows, "raw": "microbench.json"}


def classify_microbench(name: str) -> str:
    lowered = name.lower()
    for label in ("parser", "search", "json", "tui", "session", "redact", "frame"):
        if label in lowered:
            return label
    return "other"


def ensure_binary(entry: str, output: str) -> Path:
    path = ROOT / output
    if path.is_file():
        return path
    proc = subprocess.run(
        ["blood", "build", "--lto", "thin", "--opt", "3", entry, "-o", output],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"cannot build {output}: {proc.stderr[-400:]}{proc.stdout[-400:]}")
    return path


def measure_tool_benches(out: Path, env: dict, runs: int, harness: Path):
    native = ensure_binary("harness.native.main", "harness-native")
    json_native = ensure_binary("harness.json.main", "harness-json")
    json_jq = ensure_binary("harness.json_jq.main", "harness-json-jq")
    results = {}

    search_out = out / "search-benchmark.json"
    proc = subprocess.run(
        [
            "python3",
            str(BENCH / "search.py"),
            str(search_out),
            "--harness",
            str(harness),
            "--native",
            str(native),
            "--runs",
            str(runs),
        ],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"search benchmark failed: {proc.stderr[-400:]}{proc.stdout[-400:]}")
    search = json.loads(search_out.read_text())
    workloads = {}
    for name, workload in search["workloads"].items():
        workloads[name] = {
            "paths": {
                path: {"median_ns": data["median_ns"], "max_ns": data["max_ns"]}
                for path, data in workload["paths"].items()
            },
            "direct_fastest": workload["direct_comparison"]["fastest"],
            "delegated_fastest": workload["delegated_comparison"]["fastest"],
        }
    results["search"] = {
        "runs": search["runs"],
        "all_output_verified": search["all_output_verified"],
        "positions_balanced": search["positions_balanced"],
        "all_within_10_percent": search["all_within_10_percent"],
        "delegated_within_10_percent": search["delegated_within_10_percent"],
        "installed_native_over_ripgrep_geometric_mean": search[
            "installed_native_over_ripgrep_geometric_mean"
        ],
        "hard_gates": search["hard_gates"],
        "informational_gates": search["informational_gates"],
        "workloads": workloads,
        "raw": "search-benchmark.json",
    }

    json_out = out / "json-benchmark.json"
    proc = subprocess.run(
        [
            "python3",
            str(BENCH / "json_bench.py"),
            str(json_out),
            "--harness",
            str(harness),
            "--native",
            str(json_native),
            "--jq",
            str(json_jq),
            "--runs",
            str(runs),
        ],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"json benchmark failed: {proc.stderr[-400:]}{proc.stdout[-400:]}")
    json_data = json.loads(json_out.read_text())
    json_workloads = {}
    for name, workload in json_data["workloads"].items():
        json_workloads[name] = {
            "filter": workload["filter"],
            "fixture_bytes": workload["fixture_bytes"],
            "paths": {
                path: {"median_ns": data["median_ns"], "max_ns": data["max_ns"]}
                for path, data in workload["paths"].items()
            },
            "direct_fastest": workload["direct_comparison"]["fastest"],
            "delegated_fastest": workload["delegated_comparison"]["fastest"],
            "direct_ratio_to_fastest": {
                path: data["median_ratio_to_fastest"]
                for path, data in workload["direct_comparison"]["paths"].items()
            },
        }
    results["json"] = {
        "runs": json_data["runs"],
        "all_output_verified": json_data["all_output_verified"],
        "all_comparisons_equal": json_data["all_comparisons_equal"],
        "direct_within_10_percent": json_data["direct_within_10_percent"],
        "delegated_within_10_percent": json_data["delegated_within_10_percent"],
        "paths": json_data["paths"],
        "workloads": json_workloads,
        "raw": "json-benchmark.json",
    }
    return results


def binary_sizes(compare_mod, out: Path) -> dict:
    tools = {}
    for name, spec in compare_mod.TOOLS.items():
        path = Path(spec["path"])
        data = {"path": str(path), "version": spec["version_string"]}
        if path.is_file():
            size = path.stat().st_size
            data["bytes"] = size
            data["sha256"] = sha256_file(path)
            if size < 1024:
                data["note"] = "small launcher wrapper; not the full installed package size"
        tools[name] = data
    harness_bins = {}
    for name in ("harness", "harness-runtime", "harness-acp", "harness-manager", "harness-native"):
        path = ROOT / name
        if path.is_file():
            harness_bins[name] = {
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
    if "harness" in harness_bins:
        total = sum(entry["bytes"] for entry in harness_bins.values())
        harness_bins["total_bytes"] = total
    return {"tools": tools, "harness_binaries": harness_bins}


def render_markdown(score: dict) -> str:
    startup = score["startup"]["summary"]
    lines = []
    lines.append("# HarneSSS Reproducible Scorecard")
    lines.append("")
    lines.append("Generated by `bench/scorecard.py`; JSON at `scorecard.json`.")
    lines.append("")
    meta = score["metadata"]
    lines.append("## Environment and method")
    lines.append("")
    lines.append(f"- Host: `{meta['host']['platform']}` / `{meta['host']['machine']}` / {meta['host']['cpu_count']} CPUs")
    lines.append(f"- Blood: `{meta['blood_version']}`")
    lines.append(f"- Repetitions: {meta['repetitions']} per startup section; seeds `{meta['seeds']}`")
    lines.append(f"- Page cache: `{meta['page_cache']['state']}` — {meta['page_cache']['detail']}")
    if meta.get("cpu_pin") is not None:
        lines.append(f"- CPU pin: measured startup children pinned to CPU {meta['cpu_pin']} (single-CPU affinity).")
    lines.append(f"- System-wide cold page cache: {meta['cold_page_cache']['reason']}")
    file_scoped = meta.get("file_scoped_cold_cache", {})
    if file_scoped.get("measured"):
        lines.append(f"- File-scoped cold startup: {file_scoped['method']} (not a system-wide cold claim)")
    lines.append("- References are pinned by path, version string, and SHA-256 in `scorecard.json` (`binary_sizes.tools`).")
    lines.append("- No model inference is invoked; only local startup and deterministic local features are measured.")
    lines.append("")
    lines.append("## Comparative startup (equivalent operations only)")
    lines.append("")
    lines.append("RSS in this table is startup peak max RSS via wait4 ru_maxrss; interactive idle RSS "
                 "is reported separately below. Numbers are measured medians from this run; no "
                 "independent-reproduction or ‘fastest’ claim is made beyond the workloads shown.")
    lines.append("")
    lines.append("| tool | version med ms | version p95 ms | version stdev ms | startup peak RSS max KiB | help med ms | fresh-HOME version med ms |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    tool_keys = score.get("binary_sizes", {}).get("tools", {})
    ordered = ["harness"] + [name for name in sorted(tool_keys) if name != "harness"]
    for tool in ordered:
        v = startup["version"].get(tool)
        h = startup["help"].get(tool)
        f = startup["version_fresh_home"].get(tool)
        if not v or not h or not f:
            continue
        lines.append(
            f"| {tool} | {v['wall_ms']['median']:.3f} | {v['wall_ms']['p95']:.3f} | "
            f"{v['wall_ms']['stdev']:.3f} | {v['maxrss_kb']['max']:.0f} | "
            f"{h['wall_ms']['median']:.3f} | {f['wall_ms']['median']:.3f} |"
        )
    lines.append("")
    lines.append("HarneSSS `status --json` (absolute, populated private config/lock): "
                 f"median {startup['status_harness_absolute']['harness']['wall_ms']['median']:.3f} ms, "
                 f"p95 {startup['status_harness_absolute']['harness']['wall_ms']['p95']:.3f} ms.")
    lines.append("")
    lines.append("## HarneSSS startup gates")
    lines.append("")
    lines.append("| gate | median ms | p95 ms | max RSS KiB | verified runs | pass |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for gate in score["startup"]["gates"]["records"]:
        lines.append(
            f"| {gate['metric']} | {gate['median_ms']:.3f} | {gate['p95_ms']:.3f} | "
            f"{gate['max_rss_kib']:.0f} | {gate['output_verified_runs']} | "
            f"{'PASS' if gate['passed'] else 'FAIL'} |"
        )
    lines.append("")
    lines.append("## Binary size and RSS")
    lines.append("")
    lines.append("| tool / binary | bytes | startup peak RSS max KiB |")
    lines.append("|---|---:|---:|")
    for tool, entry in score["binary_sizes"]["tools"].items():
        rss = startup["version"].get(tool, {}).get("maxrss_kb", {}).get("max")
        rss_text = f"{rss:.0f}" if rss is not None else "n/a"
        size = entry.get("bytes")
        lines.append(f"| {tool} | {size if size is not None else 'n/a'} | {rss_text} |")
    for name, entry in score["binary_sizes"]["harness_binaries"].items():
        if name == "total_bytes":
            lines.append(f"| harness five-binary total | {entry} | — |")
        else:
            lines.append(f"| {name} | {entry['bytes']} | — |")
    for tool, entry in score["binary_sizes"]["tools"].items():
        if entry.get("note"):
            lines.append(f"- `{tool}` binary size note: {entry['note']} (`{entry['path']}`).")
    lines.append("")
    idle = score.get("idle_rss")
    if idle:
        lines.append("## Interactive idle RSS")
        lines.append("")
        lines.append(f"- Median **{idle['rss_kib']['median']:.0f} KiB**, p95 **{idle['rss_kib']['p95']:.0f} KiB**, "
                     f"min {idle['rss_kib']['min']} KiB, max {idle['rss_kib']['max']} KiB over {idle['reps']} runs "
                     f"(all `/quit` exits zero: {idle['all_exits_zero']}).")
        lines.append(f"- Method: {idle['methodology']}.")
        lines.append("")
    cold = score.get("cold_cache")
    if cold:
        lines.append("## Cold-start measurements")
        lines.append("")
        lines.append(f"- System-wide drop_caches: measured={cold['system_wide_cold']['measured']}; "
                     f"{cold['system_wide_cold']['reason']}.")
        lines.append(f"- File-scoped cold: {cold['file_scoped_cold']['version']['method']}.")
        lines.append("")
        lines.append("| metric | warm median ms | file-scoped cold median ms | system-wide cold median ms |")
        lines.append("|---|---:|---:|---:|")
        for metric in ("version", "help"):
            warm = cold["warm"][metric]["median_ms"]
            scoped = cold["file_scoped_cold"][metric]["median_ms"]
            system = cold["system_wide_cold"].get("metrics", {}).get(metric, {}).get("median_ms")
            system_text = f"{system:.3f}" if system is not None else "not measured"
            lines.append(f"| {metric} | {warm:.3f} | {scoped:.3f} | {system_text} |")
        lines.append("")
    lines.append("## Absolute HarneSSS feature measurements (no cross-harness equivalent)")
    lines.append("")
    if score.get("microbench"):
        lines.append("### Blood microbenchmarks (`blood bench -k bench_`)")
        lines.append("")
        lines.append("| benchmark | group | median ns/iter | p95 ns/iter | allocs/iter | heap B/iter | copies/iter | iters/sample | checksum |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
        for row in sorted(score["microbench"]["rows"], key=lambda r: r["name"]):
            median = row["median_ns_per_iter"]
            p95 = row["p95_ns_per_iter"]
            lines.append(
                f"| {row['name']} | {classify_microbench(row['name'])} | "
                f"{median:.2f} | {p95:.2f} | {row['allocs']:.1f} | "
                f"{row['heap_bytes']:.0f} | {row['buffer_copies']:.1f} | "
                f"{row['iters_per_sample']} | {row['checksum']} |"
            )
        lines.append("")
    if score.get("search"):
        s = score["search"]
        lines.append("### Search CLI benchmark (native vs ripgrep, output verified)")
        lines.append("")
        lines.append(f"- Runs per path: {s['runs']}; all outputs verified: {s['all_output_verified']}; "
                     f"positions balanced: {s['positions_balanced']}; "
                     f"installed native/ripgrep geometric mean: "
                     f"{s['installed_native_over_ripgrep_geometric_mean']:.3f}.")
        lines.append("")
        lines.append("| workload | path | median ns |")
        lines.append("|---|---|---:|")
        for workload in sorted(s["workloads"]):
            for path in sorted(s["workloads"][workload]["paths"]):
                median = s["workloads"][workload]["paths"][path]["median_ns"]
                lines.append(f"| {workload} | {path} | {median} |")
        lines.append("")
    if score.get("json"):
        j = score["json"]
        lines.append("### JSON conversion benchmark (native vs jq, output verified)")
        lines.append("")
        lines.append(f"- Runs per path: {j['runs']}; all outputs verified: {j['all_output_verified']}; "
                     f"all comparisons equal: {j['all_comparisons_equal']}.")
        lines.append("")
        lines.append("| workload | path | median ns | ratio to fastest direct |")
        lines.append("|---|---|---:|---:|")
        for workload in sorted(j["workloads"]):
            entry = j["workloads"][workload]
            for path in sorted(entry["paths"]):
                median = entry["paths"][path]["median_ns"]
                ratio = entry["direct_ratio_to_fastest"].get(path)
                ratio_text = f"{ratio:.3f}" if ratio is not None else "n/a"
                lines.append(f"| {workload} | {path} | {median} | {ratio_text} |")
        lines.append("")
    if score.get("dispatch"):
        d = score["dispatch"]
        lines.append(f"- Dispatch `{d['fixture']}`: median {d['median_ns'] / 1000:.3f} µs, "
                     f"p95 {d['p95_ns'] / 1000:.3f} µs across {d['iterations']} iterations "
                     f"({d['runs']} runs, checksum {d['checksum']}).")
    if score.get("session"):
        for name, row in score["session"].items():
            lines.append(f"- Session resume `{name}`: median {row['median_ns'] / 1000:.3f} µs, "
                         f"log_bytes_read {row['log_bytes_read']}, side_bytes_read {row['side_bytes_read']}.")
    if score.get("sidecar"):
        s = score["sidecar"]["summary"]
        lines.append(f"- Sidecar per-call: median {s['sidecar_ns_per_call']['median'] / 1000:.3f} µs, "
                     f"p95 {s['sidecar_ns_per_call']['p95'] / 1000:.3f} µs; "
                     f"in-process median {s['inprocess_ns_per_call']['median'] / 1000:.3f} µs; "
                     f"sidecar/in-process ratio {s['sidecar_over_inprocess_median']:.2f}x; "
                     f"gate passed: {s['gate_passed']}.")
    lines.append("")
    lines.append("## Reproduce")
    lines.append("")
    lines.append("```sh")
    lines.append("blood build --lto thin --opt 3 harness.app.main -o harness")
    lines.append("for spec in 'harness.app.main harness' 'harness.runtime.main harness-runtime' 'harness.acp.main harness-acp' 'harness.manager.main harness-manager' 'harness.native.main harness-native'; do")
    lines.append("  set -- $spec; blood build --lto thin --opt 3 \"$1\" -o \"$2\"")
    lines.append("done")
    lines.append(f"python3 bench/scorecard.py --out {score['output_dir']} --reps {meta['repetitions']} --idle-reps {meta.get('idle_reps', 30)} --cold-reps {meta.get('cold_reps', 30)}")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "evidence/phase5/p5-8-scorecard"))
    parser.add_argument("--harness", default=str(ROOT / "harness"))
    parser.add_argument("--ref-root", default=os.environ.get("HARNES_REF_ROOT", "/tmp/harnes-refs"))
    parser.add_argument("--reps", type=int, default=30)
    parser.add_argument("--sidecar-reps", type=int, default=10)
    parser.add_argument("--skip-microbench", action="store_true")
    parser.add_argument("--skip-sidecar", action="store_true")
    parser.add_argument("--skip-tool-benches", action="store_true")
    parser.add_argument("--tool-runs", type=int, default=15)
    parser.add_argument("--idle-reps", type=int, default=30)
    parser.add_argument("--cold-reps", type=int, default=30)
    parser.add_argument("--skip-idle-rss", action="store_true")
    parser.add_argument("--skip-cold-cache", action="store_true")
    args = parser.parse_args()
    if args.reps < 3:
        raise SystemExit("--reps must be at least 3")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    harness = Path(args.harness).resolve()
    if not harness.is_file():
        raise SystemExit(f"harness binary not found: {harness}")
    runner = ensure_runner(out)
    compare = load_compare(out, runner, harness, Path(args.ref_root))

    missing = [
        f"{name} ({spec['path']})"
        for name, spec in compare.TOOLS.items()
        if not Path(spec["path"]).is_file() or not os.access(spec["path"], os.X_OK)
    ]
    if missing:
        raise SystemExit("missing reference tool binaries: " + ", ".join(missing))

    status_fixture = compare.prepare_harness_status()
    preflight = {}
    for tool in compare.ALL:
        for cmd_name in ("version", "help", "status"):
            tool_args = compare.TOOLS[tool][cmd_name]
            if tool_args is None:
                continue
            proc = subprocess.run(
                [compare.TOOLS[tool]["path"]] + tool_args,
                env=compare.make_env(tool),
                cwd=compare.WORK,
                capture_output=True,
                timeout=60,
            )
            expected = compare.TOOLS[tool].get("expected", {}).get(cmd_name, 0)
            preflight[f"{tool}:{cmd_name}"] = {
                "exit_code": proc.returncode,
                "expected_exit_code": expected,
                "stdout_sha256": hashlib.sha256(proc.stdout).hexdigest(),
                "stdout_bytes": len(proc.stdout),
                "stderr_sha256": hashlib.sha256(proc.stderr).hexdigest(),
                "stderr_bytes": len(proc.stderr),
            }
    bad = {k: v for k, v in preflight.items() if v["exit_code"] != v["expected_exit_code"]}
    if bad:
        raise SystemExit(f"unexpected pre-flight exits: {bad}")
    (out / "startup").mkdir(parents=True, exist_ok=True)
    (out / "startup/preflight.json").write_text(json.dumps(preflight, indent=2) + "\n")

    summary = {}
    warm_sections = [
        ("version", "version", compare.SEEDS["version"]),
        ("help", "help", compare.SEEDS["help"]),
    ]
    for section, cmd_name, seed in warm_sections:
        runs = compare.bench_command(
            cmd_name, compare.ALL, reps=args.reps, warmup=3, fresh=False,
            seed=seed, preflight=preflight
        )
        summary[section] = {}
        for tool in compare.ALL:
            tool_runs = [r for r in runs if r["tool"] == tool]
            if tool_runs:
                summary[section][tool] = compare.summarize(tool_runs)
        with open(out / "startup" / f"raw-{section}.jsonl", "w") as handle:
            for run in runs:
                handle.write(json.dumps(run) + "\n")
    # HarneSSS status must run before fresh-home repetitions reset the
    # populated private config/lock state.
    runs = compare.bench_command(
        "status",
        ["harness"],
        reps=args.reps,
        warmup=3,
        fresh=False,
        seed=compare.SEEDS["status_harness_absolute"],
        preflight=preflight,
    )
    summary["status_harness_absolute"] = {"harness": compare.summarize(runs)}
    with open(out / "startup" / "raw-status_harness_absolute.jsonl", "w") as handle:
        for run in runs:
            handle.write(json.dumps(run) + "\n")
    runs = compare.bench_command(
        "version",
        compare.ALL,
        reps=args.reps,
        warmup=0,
        fresh=True,
        seed=compare.SEEDS["version_fresh_home"],
        preflight=preflight,
    )
    summary["version_fresh_home"] = {}
    for tool in compare.ALL:
        tool_runs = [r for r in runs if r["tool"] == tool]
        if tool_runs:
            summary["version_fresh_home"][tool] = compare.summarize(tool_runs)
    with open(out / "startup" / "raw-version_fresh_home.jsonl", "w") as handle:
        for run in runs:
            handle.write(json.dumps(run) + "\n")
    (out / "startup/summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    gates = {
        "records": [
            compare.startup_gate("version", summary["version"], args.reps),
            compare.startup_gate("help", summary["help"], args.reps),
            compare.startup_gate("status_populated", summary["status_harness_absolute"], args.reps),
            compare.startup_gate("version_fresh_home", summary["version_fresh_home"], args.reps),
        ]
    }
    gates["ok"] = all(record["passed"] for record in gates["records"])
    (out / "startup/gates.json").write_text(json.dumps(gates, indent=2) + "\n")

    work = Path(tempfile.mkdtemp(prefix="harnes-scorecard-"))
    try:
        env = isolated_env(work)
        # Sidecar builds and microbench need the caller's Blood package store
        # (XDG state) and PATH; isolate only TMPDIR.
        tool_env = dict(os.environ)
        tool_env["TMPDIR"] = env["TMPDIR"]
        feature = {
            "dispatch": measure_dispatch(harness, env),
            "session": measure_session(harness, env),
        }
        if not args.skip_sidecar:
            feature["sidecar"] = measure_sidecar(out, tool_env, args.sidecar_reps)
        if not args.skip_microbench:
            feature["microbench"] = measure_microbench(out, tool_env)
        if not args.skip_tool_benches:
            feature.update(measure_tool_benches(out, tool_env, args.tool_runs, harness))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    blood_version = subprocess.run(
        ["blood", "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    git_commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()
    git_status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.strip()
    idle = None
    if not args.skip_idle_rss:
        idle = load_bench_module("idle_rss").measure(harness, reps=args.idle_reps)
    cold_cache = None
    if not args.skip_cold_cache:
        cold_cache = load_bench_module("cold_cache").measure(harness, ROOT, reps=args.cold_reps)
    cold = {
        "measured": cold_cache["system_wide_cold"]["measured"] if cold_cache else False,
        "reason": (
            cold_cache["system_wide_cold"]["reason"]
            if cold_cache
            else "skipped by --skip-cold-cache; all startup numbers use the warm page cache"
        ),
    }
    meta = {
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
        },
        "blood_version": blood_version,
        "git_commit": git_commit,
        "git_dirty": bool(git_status),
        "repetitions": args.reps,
        "sidecar_reps": args.sidecar_reps,
        "idle_reps": args.idle_reps,
        "cold_reps": args.cold_reps,
        "seeds": compare.SEEDS,
        "page_cache": {"state": compare.PAGE_CACHE_STATE, "detail": compare.PAGE_CACHE_DETAIL},
        "cpu_pin": getattr(compare, "PIN_CPU", None),
        "cold_page_cache": cold,
        "file_scoped_cold_cache": {
            "measured": cold_cache is not None,
            "method": "posix_fadvise(POSIX_FADV_DONTNEED) on release binaries before each run",
        },
        "runner_sha256": sha256_file(runner),
        "runner_source_sha256": sha256_file(BENCH / "runner.c"),
        "status_fixture": status_fixture,
        "reference_root": str(Path(args.ref_root).resolve()),
        "harness_binaries": {
            name: {"bytes": (ROOT / name).stat().st_size, "sha256": sha256_file(ROOT / name)}
            for name in ("harness", "harness-runtime", "harness-acp", "harness-manager", "harness-native")
            if (ROOT / name).is_file()
        },
    }
    score = {
        "output_dir": os.path.relpath(out, ROOT),
        "metadata": meta,
        "startup": {"summary": summary, "gates": gates},
        "binary_sizes": binary_sizes(compare, out),
        "microbench": feature.get("microbench"),
        "search": feature.get("search"),
        "json": feature.get("json"),
        "dispatch": feature["dispatch"],
        "session": feature["session"],
        "sidecar": feature.get("sidecar"),
        "idle_rss": idle,
        "cold_cache": cold_cache,
    }
    (out / "scorecard.json").write_text(json.dumps(score, indent=2) + "\n")
    (out / "scorecard.md").write_text(render_markdown(score) + "\n")
    runner.unlink(missing_ok=True)
    print(f"wrote {out / 'scorecard.md'} and scorecard.json")
    print(f"startup gates: {'PASS' if gates['ok'] else 'FAIL'}")
    for record in gates["records"]:
        print(
            f"  {record['metric']}: median={record['median_ms']:.3f} ms "
            f"p95={record['p95_ms']:.3f} ms rss={record['max_rss_kib']:.0f} KiB "
            f"{'PASS' if record['passed'] else 'FAIL'}"
        )
    sidecar_ok = score["sidecar"]["summary"]["gate_passed"] if score["sidecar"] else None
    if sidecar_ok is False:
        raise SystemExit("sidecar overhead gate failed")
    if score.get("search") and not score["search"]["all_output_verified"]:
        raise SystemExit("search benchmark output verification failed")
    if score.get("json") and not (
        score["json"]["all_output_verified"] and score["json"]["all_comparisons_equal"]
    ):
        raise SystemExit("json benchmark output verification failed")
    return 0 if gates["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
