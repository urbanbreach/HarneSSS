#!/usr/bin/env python3
"""Interleaved startup benchmark for local-native coding-agent harnesses.

Each measured run executes the compiled C runner (posix_spawn + wait4), which
reports the child's wall time (CLOCK_MONOTONIC) and max RSS (ru_maxrss) as
JSON and captures the child's stdout/stderr into per-run temporary files;
Python-side spawn overhead is therefore excluded from reported timings.
Every measured run (warmups included) validates the child's exit code against
the expected value and verifies SHA-256/byte equality of both captured streams
against the pre-flight baseline; capture files are removed after every run and
any mismatch aborts with a clear error. Runner failures surface as clear
Python errors.

Only equivalent non-network commands are timed comparatively: --version and
--help against all references, with isolated HOME/XDG directories and
interleaved randomized repetition order. HarneSSS `status --json` is timed
solely as an absolute, non-comparative measurement over populated private
installer/lock state: reference status workloads are not equivalent and are
validated in pre-flight but never timed. HarneSSS median/p95/RSS gates are
enforced and written to gates.json.
Fresh-HOME repetitions use the same
repetition count as the main benchmark and measure fresh configuration state
with a warm page cache (the page cache is never dropped); they are not cold
page-cache measurements. No model inference is invoked.
"""
import datetime
import hashlib
import json
import math
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import zlib

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.environ.get("HARNES_REF_ROOT", "/tmp/harnes-refs")
RUNNER = os.environ.get("HARNES_RUNNER", os.path.join(ROOT, "runner"))
BENCH = os.path.join(ROOT, "isolated", "bench")
WORK = os.path.join(BENCH, "work")
RESULTS = os.path.abspath(os.environ.get("HARNES_RESULTS", os.path.join(PROJECT, "evidence", "startup")))

HARNESS_TOOL = {
    "path": os.environ.get("HARNES_BIN", os.path.join(PROJECT, "harness")),
    "version": ["--version"],
    "help": ["--help"],
    "status": ["status", "--json"],
    "version_string": "0.1.0",
}


def load_reference_specs():
    """Load external reference commands from a local JSON manifest.

    The manifest defaults to `$HARNES_REF_ROOT/refs.json` (overridable with
    `HARNES_REFS_JSON`) and contains a `refs` list of objects with `name`,
    `path`, `version`, `help`, `version_string`, and optionally `status`,
    `env`, and `expected`. Keeping the manifest outside the repository lets
    each host pin its own locally installed reference binaries.
    """
    path = os.environ.get("HARNES_REFS_JSON", os.path.join(ROOT, "refs.json"))
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    specs = {}
    for item in data.get("refs", []):
        name = item["name"]
        if not isinstance(name, str) or not name or name == "harness":
            raise SystemExit("reference manifest names must be nonempty and not 'harness'")
        if name in specs:
            raise SystemExit(f"duplicate reference name in manifest: {name}")
        specs[name] = {
            "path": item["path"],
            "version": item["version"],
            "help": item["help"],
            "status": item.get("status"),
            "version_string": item.get("version_string", ""),
            "env": item.get("env", {}),
            "expected": item.get("expected", {}),
        }
    return specs


TOOLS = {"harness": HARNESS_TOOL, **load_reference_specs()}
ALL = ["harness"] + [name for name in TOOLS if name != "harness"]


# Tripwire: force any env-proxy-respecting HTTP client to fail fast against a
# dead local port. Commands still succeed identically -> no proxied network.
TRIPWIRE = {
    "http_proxy": "http://127.0.0.1:9",
    "https_proxy": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "ALL_PROXY": "http://127.0.0.1:9",
    "all_proxy": "http://127.0.0.1:9",
}

# Deterministic shuffle seeds, one per benchmark section. All seeds are
# recorded in run-metadata.json so every section can be reproduced exactly.
SEEDS = {
    "version": zlib.crc32(b"main:version"),
    "help": zlib.crc32(b"main:help"),
    "status_harness_absolute": zlib.crc32(b"main:status-harness-absolute"),
    "version_fresh_home": zlib.crc32(b"fresh-home:version"),
}

# The page cache is never dropped during this benchmark. Fresh-HOME runs
# measure fresh configuration state with a warm page cache, not cold-cache
# startup; this state is recorded explicitly in metadata and per-run records.
PAGE_CACHE_STATE = "warm"
PAGE_CACHE_DETAIL = (
    "The page cache is never dropped during this benchmark. Fresh-HOME runs "
    "measure fresh configuration state with a warm page cache; they are not "
    "cold page-cache measurements."
)

# Exact build flags, passed through from run_startup.sh so run-metadata.json
# records precisely what was built. The defaults mirror run_startup.sh.
TEST_CMD = os.environ.get("HARNES_TEST_CMD", "blood test")
HARNESS_BUILD_FLAGS = os.environ.get("HARNES_HARNESS_BUILD_FLAGS", "--lto thin --opt 3")
RUNNER_CC = os.environ.get("HARNES_RUNNER_CC", "cc")
RUNNER_CFLAGS = os.environ.get("HARNES_RUNNER_CFLAGS", "-O2 -Wall -Wextra")


def tool_dirs(tool, fresh=False):
    base = os.path.join(BENCH, tool)
    if fresh and os.path.exists(base):
        shutil.rmtree(base)
    dirs = {
        "HOME": os.path.join(base, "home"),
        "XDG_CONFIG_HOME": os.path.join(base, "xdg-config"),
        "XDG_DATA_HOME": os.path.join(base, "xdg-data"),
        "XDG_CACHE_HOME": os.path.join(base, "xdg-cache"),
        "XDG_STATE_HOME": os.path.join(base, "xdg-state"),
    }
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    return dirs


def choose_cpu_pin():
    """Choose one available CPU for measured child runs.

    Pinning removes CPU migration/SMT/frequency-scale noise from sub-millisecond
    startup measurements; every tool in the comparison runs under the same pin.
    HARNES_CPU_PIN overrides the automatic lowest-available-CPU choice.
    """
    override = os.environ.get("HARNES_CPU_PIN", "").strip()
    available = None
    try:
        available = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        available = None
    if override:
        try:
            cpu = int(override)
        except ValueError as error:
            raise SystemExit(f"HARNES_CPU_PIN must be an integer: {override!r}") from error
        if available is not None and cpu not in available:
            raise SystemExit(f"HARNES_CPU_PIN={cpu} is not in the process affinity set")
        if cpu < 0:
            raise SystemExit(f"HARNES_CPU_PIN must be non-negative: {cpu}")
        return cpu
    if available:
        return available[0]
    return None


PIN_CPU = choose_cpu_pin()


def make_env(tool, fresh=False):
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "TZ": "UTC",
    }
    env.update(tool_dirs(tool, fresh=fresh))
    env.update(TRIPWIRE)
    env.update(TOOLS[tool].get("env", {}))
    return env


def write_private_json(path, row):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as output:
        json.dump(row, output, separators=(",", ":"))
    os.chmod(path, 0o600)


def prepare_harness_status():
    """Populate real status state; fresh-HOME version runs deliberately remove it."""
    dirs = tool_dirs("harness")
    config_root = os.path.join(dirs["XDG_CONFIG_HOME"], "harness")
    selections = [
        {"capability": capability, "backend": backend}
        for capability, backend in [
            ("web-search", "off"), ("search", "ripgrep"), ("pick", "native"),
            ("json", "native"), ("find", "native"), ("diff", "native"),
        ]
    ]
    write_private_json(
        os.path.join(config_root, "installer", "config.json"),
        {"format_version": 1, "profile": "custom", "selections": selections, "plugins": []},
    )
    extensions = []
    for plugin in ("web-search", "echo"):
        manifest = os.path.join(PROJECT, "catalog", "plugins", plugin, "1.0.0", "manifest.json")
        with open(manifest, encoding="utf-8") as source:
            row = json.load(source)
        extensions.append({"manifest": row, "enabled": plugin == "echo", "trusted": False})
    write_private_json(
        os.path.join(config_root, "extensions", "lock.json"),
        {"format_version": 1, "extensions": extensions},
    )
    return {
        "state": "populated private installer config and two-extension lock",
        "config_sha256": file_sha256(os.path.join(config_root, "installer", "config.json")),
        "lock_sha256": file_sha256(os.path.join(config_root, "extensions", "lock.json")),
    }


def run_once(tool, cmd_name, fresh=False, baseline=None):
    """Execute one measured run via the C runner and verify its output.

    The runner captures the child's stdout/stderr into files inside a per-run
    temporary directory (passed as HARNES_CAPTURE_DIR, which the runner unsets
    before spawning so the child environment is unchanged). This function
    turns any runner failure into a clear error, validates the child's exit
    code against the expected value, and verifies SHA-256/byte equality of
    both captured streams against the pre-flight baseline. The temporary
    directory is removed on every path, including failures.
    """
    args = TOOLS[tool][cmd_name]
    env = make_env(tool, fresh=fresh)
    capdir = tempfile.mkdtemp(prefix="harnes-capture-")
    env["HARNES_CAPTURE_DIR"] = capdir
    if PIN_CPU is not None:
        env["HARNES_CPU_PIN"] = str(PIN_CPU)
    cmd = [RUNNER, TOOLS[tool]["path"]] + args
    t0 = time.perf_counter_ns()
    try:
        try:
            p = subprocess.run(cmd, env=env, cwd=WORK, capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(
                f"runner timed out after 120s for {tool}:{cmd_name} ({cmd})") from e
        except OSError as e:
            raise RuntimeError(
                f"cannot execute runner {RUNNER!r} for {tool}:{cmd_name}: {e}") from e
        t1 = time.perf_counter_ns()
        if p.returncode != 0:
            raise RuntimeError(
                f"runner failed for {tool}:{cmd_name} (runner exit {p.returncode}): "
                f"stderr={p.stderr.decode(errors='replace').strip()!r} "
                f"stdout={p.stdout.decode(errors='replace').strip()!r}")
        try:
            line = p.stdout.decode().strip().splitlines()[-1]
            m = json.loads(line)
        except (IndexError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise RuntimeError(
                f"unparseable runner output for {tool}:{cmd_name}: {p.stdout!r}") from e
        required = ("wall_ns", "maxrss_kb", "cpu_us", "exit_code",
                    "stdout_path", "stdout_bytes", "stderr_path", "stderr_bytes")
        missing = [key for key in required if key not in m]
        if missing:
            raise RuntimeError(
                f"runner output for {tool}:{cmd_name} missing fields {missing}: {m!r}")
        for key in ("stdout_path", "stderr_path"):
            if os.path.dirname(m[key]) != capdir:
                raise RuntimeError(
                    f"runner reported capture path outside {capdir} for "
                    f"{tool}:{cmd_name}: {m[key]!r}")
        with open(m["stdout_path"], "rb") as f:
            out_data = f.read()
        with open(m["stderr_path"], "rb") as f:
            err_data = f.read()
    finally:
        shutil.rmtree(capdir, ignore_errors=True)

    if len(out_data) != m["stdout_bytes"] or len(err_data) != m["stderr_bytes"]:
        raise RuntimeError(
            f"capture size mismatch for {tool}:{cmd_name}: runner reported "
            f"stdout={m['stdout_bytes']}B stderr={m['stderr_bytes']}B but read "
            f"stdout={len(out_data)}B stderr={len(err_data)}B")
    out_sha = hashlib.sha256(out_data).hexdigest()
    err_sha = hashlib.sha256(err_data).hexdigest()

    expected_exit = TOOLS[tool].get("expected", {}).get(cmd_name, 0)
    if m["exit_code"] != expected_exit:
        raise RuntimeError(
            f"unexpected exit code for {tool}:{cmd_name}: got {m['exit_code']}, "
            f"expected {expected_exit}")
    if baseline is not None:
        mismatches = []
        if out_sha != baseline["stdout_sha256"] or len(out_data) != baseline["stdout_bytes"]:
            mismatches.append(
                f"stdout sha256={out_sha} bytes={len(out_data)} vs baseline "
                f"sha256={baseline['stdout_sha256']} bytes={baseline['stdout_bytes']}")
        if err_sha != baseline["stderr_sha256"] or len(err_data) != baseline["stderr_bytes"]:
            mismatches.append(
                f"stderr sha256={err_sha} bytes={len(err_data)} vs baseline "
                f"sha256={baseline['stderr_sha256']} bytes={baseline['stderr_bytes']}")
        if mismatches:
            raise RuntimeError(
                f"output verification failed for {tool}:{cmd_name}: "
                + "; ".join(mismatches))

    return {
        "tool": tool,
        "args": args,
        "command": cmd_name,
        "wall_ns": m["wall_ns"],
        "wall_ms": m["wall_ns"] / 1e6,
        "maxrss_kb": m["maxrss_kb"],
        "cpu_ms": m["cpu_us"] / 1000.0,
        "exit_code": m["exit_code"],
        "fresh_home": fresh,
        "page_cache_state": PAGE_CACHE_STATE,
        "stdout_sha256": out_sha,
        "stdout_bytes": len(out_data),
        "stderr_sha256": err_sha,
        "stderr_bytes": len(err_data),
        "output_verified": baseline is not None,
        "py_overhead_ms": (t1 - t0) / 1e6 - m["wall_ns"] / 1e6,
    }


def percentile(sorted_vals, p):
    """Nearest-rank percentile: ceil(p/100 * n) - 1."""
    if not sorted_vals:
        return None
    k = max(0, math.ceil(p / 100.0 * len(sorted_vals)) - 1)
    return sorted_vals[k]


def summarize(runs):
    walls = sorted(r["wall_ms"] for r in runs)
    rss = sorted(r["maxrss_kb"] for r in runs)
    cpus = sorted(r["cpu_ms"] for r in runs)
    n = len(walls)
    return {
        "n": n,
        "wall_ms": {
            "min": walls[0],
            "median": statistics.median(walls),
            "p95": percentile(walls, 95),
            "mean": statistics.mean(walls),
            "max": walls[-1],
            "stdev": statistics.stdev(walls) if n > 1 else 0.0,
        },
        "cpu_ms": {
            "median": statistics.median(cpus),
            "p95": percentile(cpus, 95),
        },
        "maxrss_kb": {
            "min": rss[0],
            "median": statistics.median(rss),
            "max": rss[-1],
        },
        "exit_codes": sorted(set(r["exit_code"] for r in runs)),
        "output_verified_runs": sum(1 for r in runs if r.get("output_verified")),
        "page_cache_state": runs[0]["page_cache_state"] if runs else None,
        "fresh_home": runs[0]["fresh_home"] if runs else None,
    }


def startup_gate(name, tools_summary, reps):
    summary = tools_summary["harness"]
    wall = summary["wall_ms"]
    rss_max = summary["maxrss_kb"]["max"]
    checks = {
        "repetition_count": summary["n"] == reps,
        "output_verified": summary["output_verified_runs"] == reps,
        "successful_exit": summary["exit_codes"] == [0],
        "median_ms": wall["median"] <= 1.5,
        "p95_ms": wall["p95"] <= 2.0,
        "max_rss_kib": rss_max <= 4096,
    }
    return {
        "metric": name,
        "median_ms": wall["median"],
        "p95_ms": wall["p95"],
        "max_rss_kib": rss_max,
        "output_verified_runs": summary["output_verified_runs"],
        "thresholds": {"median_ms": 1.5, "p95_ms": 2.0, "max_rss_kib": 4096, "runs": reps},
        "checks": checks,
        "passed": all(checks.values()),
    }


def bench_command(cmd_name, tools, reps, warmup, fresh=False, seed=0, preflight=None):
    rng = random.Random(seed)

    def baseline_for(tool):
        if preflight is None:
            return None
        return preflight[f"{tool}:{cmd_name}"]

    for _ in range(warmup):
        order = tools[:]
        rng.shuffle(order)
        for tool in order:
            if TOOLS[tool][cmd_name] is not None:
                run_once(tool, cmd_name, fresh=fresh, baseline=baseline_for(tool))
    runs = []
    for rep in range(reps):
        order = tools[:]
        rng.shuffle(order)
        for tool in order:
            if TOOLS[tool][cmd_name] is None:
                continue
            r = run_once(tool, cmd_name, fresh=fresh, baseline=baseline_for(tool))
            r["rep"] = rep
            runs.append(r)
    return runs


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(RESULTS, exist_ok=True)
    reps = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    if reps < 3:
        raise SystemExit("at least 3 repetitions are required")
    if not os.path.isfile(RUNNER) or not os.access(RUNNER, os.X_OK):
        raise SystemExit(
            f"runner not found or not executable: {RUNNER}; build it via "
            f"bench/run_startup.sh or set HARNES_RUNNER")
    missing_tools = [
        f"{name} ({spec['path']})" for name, spec in TOOLS.items()
        if not os.path.isfile(spec["path"]) or not os.access(spec["path"], os.X_OK)
    ]
    if missing_tools:
        raise SystemExit(
            "missing or non-executable tool binaries: " + ", ".join(missing_tools))
    status_fixture = prepare_harness_status()
    print(f"reps={reps}", flush=True)
    metadata = {
        "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
        },
        "blood_version": subprocess.check_output(["blood", "--version"], text=True).strip(),
        "reference_root": ROOT,
        "runner": RUNNER,
        "runner_sha256": file_sha256(RUNNER),
        "results": RESULTS,
        "repetitions": reps,
        "fresh_home_repetitions": reps,
        "build": {
            "test_command": TEST_CMD,
            "harness": {
                "command": f"blood build {HARNESS_BUILD_FLAGS} -o harness",
                "flags": HARNESS_BUILD_FLAGS,
            },
            "runner": {
                "command": f"{RUNNER_CC} {RUNNER_CFLAGS} -o {RUNNER} "
                           f"{os.path.join(PROJECT, 'bench', 'runner.c')}",
                "cc": RUNNER_CC,
                "flags": RUNNER_CFLAGS,
                "source": os.path.join(PROJECT, "bench", "runner.c"),
            },
        },
        "page_cache": {
            "state": PAGE_CACHE_STATE,
            "detail": PAGE_CACHE_DETAIL,
        },
        "cpu_pin": PIN_CPU,
        "cpu_pin_method": "measured child runs are pinned to one available CPU via runner sched_setaffinity; the pin variable is removed from the child environment",
        "seeds": SEEDS,
        "metrics": {
            "version": "comparative across all references; warm config (reused HOME/XDG); warm page cache; single-CPU pinned",
            "help": "comparative across all references; warm config (reused HOME/XDG); warm page cache; single-CPU pinned",
            "status_harness_absolute": "absolute HarneSSS-only measurement over populated private config/lock state; reference status workloads are not equivalent and are not timed; single-CPU pinned",
            "status_fixture": status_fixture,
            "version_fresh_home": "fresh-config (new HOME/XDG per run) with warm page cache across all references; single-CPU pinned; not a cold page-cache measurement",
        },
        "tools": {
            name: {
                "path": spec["path"],
                "version": spec["version_string"],
                "sha256": file_sha256(spec["path"]),
                "commands": {key: spec[key] for key in ("version", "help", "status")},
            }
            for name, spec in TOOLS.items()
        },
    }
    with open(os.path.join(RESULTS, "run-metadata.json"), "w") as f:
        json.dump(metadata, f, indent=2)

    # Pre-flight: expected exit codes + output hashes with tripwire proxies set.
    # These hashes are the baseline that every measured run is verified against.
    print("pre-flight...", flush=True)
    preflight = {}
    for tool in ALL:
        for cmd_name in ("version", "help", "status"):
            args = TOOLS[tool][cmd_name]
            if args is None:
                continue
            env = make_env(tool)
            try:
                p = subprocess.run(
                    [TOOLS[tool]["path"]] + args, env=env, cwd=WORK,
                    capture_output=True, timeout=60,
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                raise SystemExit(
                    f"pre-flight failed to execute {tool}:{cmd_name} "
                    f"({TOOLS[tool]['path']}): {e}")
            expected = TOOLS[tool].get("expected", {}).get(cmd_name, 0)
            preflight[f"{tool}:{cmd_name}"] = {
                "exit_code": p.returncode,
                "expected_exit_code": expected,
                "stdout_sha256": hashlib.sha256(p.stdout).hexdigest(),
                "stdout_bytes": len(p.stdout),
                "stderr_sha256": hashlib.sha256(p.stderr).hexdigest(),
                "stderr_bytes": len(p.stderr),
            }
    with open(os.path.join(RESULTS, "preflight.json"), "w") as f:
        json.dump(preflight, f, indent=2)
    bad = {
        key: value for key, value in preflight.items()
        if value["exit_code"] != value["expected_exit_code"]
    }
    if bad:
        raise SystemExit(f"unexpected pre-flight exits: {bad}")
    print("pre-flight exits and output hashes recorded", flush=True)

    summary = {}
    for cmd_name in ("version", "help"):
        print(f"benchmarking {cmd_name} across {ALL}...", flush=True)
        runs = bench_command(cmd_name, ALL, reps=reps, warmup=3, fresh=False,
                             seed=SEEDS[cmd_name], preflight=preflight)
        summary[cmd_name] = {}
        for tool in ALL:
            truns = [r for r in runs if r["tool"] == tool]
            if truns:
                summary[cmd_name][tool] = summarize(truns)
        with open(os.path.join(RESULTS, f"raw-{cmd_name}.jsonl"), "w") as f:
            for r in runs:
                f.write(json.dumps(r) + "\n")

    # HarneSSS status is timed only as an absolute measurement. Reference
    # status workloads are not equivalent, so they are validated in pre-flight
    # but never timed, and non-zero status exits are never treated as successful
    # equivalent commands.
    print("benchmarking harness status (absolute, non-comparative)...", flush=True)
    runs = bench_command("status", ["harness"], reps=reps, warmup=3, fresh=False,
                         seed=SEEDS["status_harness_absolute"], preflight=preflight)
    summary["status_harness_absolute"] = {"harness": summarize(runs)}
    with open(os.path.join(RESULTS, "raw-status_harness_absolute.jsonl"), "w") as f:
        for r in runs:
            f.write(json.dumps(r) + "\n")

    # Fresh-HOME repetitions use the same count as the main benchmark (30 when
    # reps=30). Each run gets a brand-new HOME/XDG: this measures fresh-config
    # startup with a warm page cache, not a cold page cache.
    print(f"benchmarking version with fresh HOME per run (reps={reps}; "
          f"fresh-config, warm page cache)...", flush=True)
    runs = bench_command("version", ALL, reps=reps, warmup=0, fresh=True,
                         seed=SEEDS["version_fresh_home"], preflight=preflight)
    summary["version_fresh_home"] = {}
    for tool in ALL:
        truns = [r for r in runs if r["tool"] == tool]
        summary["version_fresh_home"][tool] = summarize(truns)
    with open(os.path.join(RESULTS, "raw-version_fresh_home.jsonl"), "w") as f:
        for r in runs:
            f.write(json.dumps(r) + "\n")

    with open(os.path.join(RESULTS, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)

    gate_records = [
        startup_gate("version", summary["version"], reps),
        startup_gate("help", summary["help"], reps),
        startup_gate("status_populated", summary["status_harness_absolute"], reps),
        startup_gate("version_fresh_home", summary["version_fresh_home"], reps),
    ]
    gate_report = {
        "ok": all(record["passed"] for record in gate_records),
        "method": "C runner wall clock and child max RSS; every run matched pre-flight exit/stdout/stderr; warm page cache",
        "records": gate_records,
    }
    with open(os.path.join(RESULTS, "gates.json"), "w") as f:
        json.dump(gate_report, f, indent=2)

    for cmd_name, tools_summary in summary.items():
        print(f"\n== {cmd_name} ==")
        print(f"{'tool':10} {'n':>3} {'med_ms':>9} {'p95_ms':>9} {'mean_ms':>9} {'min_ms':>9} {'max_ms':>9} {'rss_med_kb':>11} {'rss_max_kb':>11} {'cpu_med_ms':>11}")
        for tool, s in tools_summary.items():
            w = s["wall_ms"]
            print(f"{tool:10} {s['n']:>3} {w['median']:9.3f} {w['p95']:9.3f} {w['mean']:9.3f} {w['min']:9.3f} {w['max']:9.3f} {s['maxrss_kb']['median']:11.0f} {s['maxrss_kb']['max']:11.0f} {s['cpu_ms']['median']:11.3f}")
    print("\nnote: status_harness_absolute is an absolute HarneSSS-only measurement;")
    print("reference status workloads are not equivalent and are not timed.")
    print("version_fresh_home is fresh-config startup with a warm page cache")
    print("(the page cache is never dropped), not a cold page-cache measurement.")
    print("\n== enforced HarneSSS gates ==")
    for record in gate_records:
        print(f"{record['metric']:24} {'PASS' if record['passed'] else 'FAIL'} "
              f"median={record['median_ms']:.3f} ms p95={record['p95_ms']:.3f} ms "
              f"maxRSS={record['max_rss_kib']:.0f} KiB")
    if not gate_report["ok"]:
        raise SystemExit(f"startup gates failed; see {os.path.join(RESULTS, 'gates.json')}")
    print("\nDONE", flush=True)


if __name__ == "__main__":
    main()
