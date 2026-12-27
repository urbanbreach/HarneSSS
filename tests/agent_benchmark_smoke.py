#!/usr/bin/env python3
"""Self-contained smoke test for bench/compare_agents.py.

Builds a temporary external manifest and fake executable scripts (a direct
implementation and a shell launcher -> implementation pair), then runs the
benchmark with synthetic TUI output, validates the opaque report schema,
statistics, interleaving order, launcher detection, path-free output, and the
--tools / --skip-tui options. No real reference binaries or host config are
used and no absolute path is expected in the report.
"""
import json
import math
import os
import random
import stat
import statistics
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPARE = ROOT / "bench" / "compare_agents.py"
LABELS = ["harness", "reference-a", "reference-b", "reference-c"]
CLI_METRICS = ["version_warm_ms", "version_fresh_home_ms", "help_warm_ms"]
TUI_METRICS = ["tui_first_frame_ms", "tui_input_redraw_ms", "tui_idle_rss_kib"]
ALL_METRICS = CLI_METRICS + TUI_METRICS + ["binary_size_bytes"]
PATH_KEYS = {"path", "resolved_path", "implementation_path", "binary_paths",
             "project", "executable_path", "version_output",
             "input_visible_snippet"}

SCRIPT_TEMPLATE = '''#!/usr/bin/python3
import os
import sys

if "--version" in sys.argv[1:]:
    sys.stdout.write({version!r})
    raise SystemExit(0)
if "--help" in sys.argv[1:]:
    sys.stdout.write({help_text!r})
    raise SystemExit(0)
if {require_marker} and os.environ.get("FAKE_MARKER") != "present":
    sys.stderr.write("missing FAKE_MARKER env\\n")
    raise SystemExit(2)
os.write(1, b"\\x1b[2Jfake TUI ready\\r\\n")
while True:
    data = os.read(0, 1)
    if not data:
        break
    os.write(1, b"key:" + data)
'''

PRINT_EXIT_SCRIPT_TEMPLATE = '''#!/usr/bin/python3
import os
import sys

if "--version" in sys.argv[1:]:
    sys.stdout.write({version!r})
    raise SystemExit(0)
if "--help" in sys.argv[1:]:
    sys.stdout.write({help_text!r})
    raise SystemExit(0)
os.write(1, b"\\x1b[2Jfake TUI ready\\r\\n")
raise SystemExit(0)
'''

LATE_EXIT_SCRIPT_TEMPLATE = '''#!/usr/bin/python3
import os
import sys

if "--version" in sys.argv[1:]:
    sys.stdout.write({version!r})
    raise SystemExit(0)
if "--help" in sys.argv[1:]:
    sys.stdout.write({help_text!r})
    raise SystemExit(0)
marker = os.environ["FAKE_EXIT_MARKER"]
if os.path.exists(marker):
    os.write(1, b"\\x1b[2Jfake TUI ready\\r\\n")
    raise SystemExit(0)
with open(marker, "w", encoding="utf-8") as handle:
    handle.write("preflight\\n")
os.write(1, b"\\x1b[2Jfake TUI ready\\r\\n")
while True:
    data = os.read(0, 1)
    if not data:
        break
    os.write(1, b"key:" + data)
'''


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def nearest_rank_p95(values):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def write_script(path, version, help_text, require_marker=False):
    path.write_text(SCRIPT_TEMPLATE.format(
        version=version, help_text=help_text, require_marker=repr(require_marker)),
        encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def write_custom_script(path, template, version, help_text):
    path.write_text(template.format(version=version, help_text=help_text),
                    encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def make_fixture(tmp):
    tools = tmp / "tools"
    tools.mkdir()
    harness = write_script(tools / "fake-harness", "harness 0.1.0\n",
                           "HarneSSS fake help text\n")
    ref_a = write_script(tools / "ref_a", "reference-a 1.0.0\n",
                         "help text for reference-a\n")
    ref_b_impl = write_script(tools / "ref_b_impl", "reference-b 2.0.0\n",
                              "help text for reference-b\n", require_marker=True)
    ref_b_launcher = tools / "ref_b_launcher"
    ref_b_launcher.write_text(
        f"#!/bin/sh\nexec {ref_b_impl} \"$@\"\n", encoding="utf-8")
    ref_b_launcher.chmod(0o755)
    ref_c = write_script(tools / "ref_c", "reference-c 3.0.0\n",
                         "help text for reference-c\n")
    manifest = tmp / "agents.json"
    manifest.write_text(json.dumps({"refs": [
        {"name": "reference-a", "path": str(ref_a), "version": "1.0.0",
         "tui_args": [], "env": {}},
        {"name": "reference-b", "path": str(ref_b_launcher), "version": "2.0.0",
         "tui_args": [], "env": {"FAKE_MARKER": "present"}},
        {"name": "reference-c", "path": str(ref_c), "version": "3.0.0",
         "tui_args": [], "env": {"FAKE_ISOLATION_DIR": "{root}/agent-config"}},
    ]}, indent=2) + "\n", encoding="utf-8")
    return {"manifest": manifest, "harness": harness, "ref_b_impl": ref_b_impl,
            "ref_b_launcher": ref_b_launcher, "tmp": tmp}


def run_compare(fixture, args, timeout=180):
    env = os.environ.copy()
    env["HARNES_AGENT_REFS_JSON"] = str(fixture["manifest"])
    for key in ("HARNES_CPU_PIN",):
        env.pop(key, None)
    proc = subprocess.run(
        [sys.executable, str(COMPARE), "--harness", str(fixture["harness"]), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=timeout, env=env,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"compare_agents.py failed rc={proc.returncode}\n"
            f"args={args}\nstdout={proc.stdout[-1500:]}\nstderr={proc.stderr[-1500:]}"
        )
    return proc


def check_path_free(value, where="report"):
    if isinstance(value, dict):
        for key, item in value.items():
            require(key not in PATH_KEYS, f"{where}: forbidden path key {key!r}")
            check_path_free(item, f"{where}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            check_path_free(item, f"{where}[{index}]")
    elif isinstance(value, str):
        require(not value.startswith("/"), f"{where}: absolute path-like string")
        require("/tmp/" not in value and "/usr/" not in value,
                f"{where}: temporary/system path string leaked")


def load_report(path):
    require(path.is_file(), f"report missing: {path}")
    report = json.loads(path.read_text(encoding="utf-8"))
    check_path_free(report)
    return report


def check_metric(metric_name, metric, active, reps):
    require(metric["winner"] in active, f"{metric_name}: bad winner {metric['winner']}")
    require(metric["fastest_set"], f"{metric_name}: empty fastest set")
    require(metric["winner"] in metric["fastest_set"],
            f"{metric_name}: winner absent from fastest set")
    require(metric["unit"] and metric["methodology"],
            f"{metric_name}: missing unit/methodology")
    if metric_name != "binary_size_bytes":
        require(len(metric["orders"]) == reps,
                f"{metric_name}: expected {reps} orders, got {len(metric['orders'])}")
        for order in metric["orders"]:
            require(sorted(order) == sorted(active),
                    f"{metric_name}: order {order} does not cover {active}")
        require("orders_meta" in metric, f"{metric_name}: missing orders_meta")
        meta = metric["orders_meta"]
        require(isinstance(meta.get("seed"), int),
                f"{metric_name}: missing orders seed")
        require(meta.get("label"), f"{metric_name}: missing orders seed label")
        require(meta["seed"] == zlib.crc32(meta["label"].encode()),
                f"{metric_name}: orders seed does not match label")
        rng = random.Random(meta["seed"])
        expected = []
        for _ in range(reps):
            order = list(active)
            rng.shuffle(order)
            expected.append(order)
        require(metric["orders"] == expected,
                f"{metric_name}: orders not reproducible from recorded seed")
    for tool in active:
        row = metric["tools"][tool]
        require(row["status"] in ("ok", "partial", "unavailable"),
                f"{metric_name}/{tool}: bad status {row['status']}")
        if row["status"] == "ok":
            require(not row.get("excluded"),
                    f"{metric_name}/{tool}: status ok despite excluded samples")
        if row["status"] != "unavailable":
            values = [value for value in row["samples"] if value is not None]
            require(values, f"{metric_name}/{tool}: no samples")
            require(all(value > 0 for value in values),
                    f"{metric_name}/{tool}: non-positive sample")
            require(row["n"] == len(values), f"{metric_name}/{tool}: n mismatch")
            require(row["median"] == statistics.median(values),
                    f"{metric_name}/{tool}: median mismatch")
            require(row["p95"] == nearest_rank_p95(values),
                    f"{metric_name}/{tool}: p95 mismatch")
            require(row["min"] == min(values) and row["max"] == max(values),
                    f"{metric_name}/{tool}: min/max mismatch")
            require(row["tool"]["label"] == tool
                    and row["tool"]["version"]
                    and len(row["tool"]["sha256"]) == 64,
                    f"{metric_name}/{tool}: missing label/version/sha256")
        else:
            require(row["median"] is None, f"{metric_name}/{tool}: unavailable with median")
    available = [metric["tools"][tool]["median"] for tool in active
                 if metric["tools"][tool]["median"] is not None]
    if available:
        best = min(available)
        require(metric["tools"][metric["winner"]]["median"] == best,
                f"{metric_name}: winner median is not the minimum")
        for tool in metric["fastest_set"]:
            require(metric["tools"][tool]["median"] <= best * 1.05 + 1e-9,
                    f"{metric_name}: {tool} outside 5% fastest set")


def check_report(report, fixture, active, reps):
    require(report["schema"] == "agent-benchmark-v1", "wrong schema")
    require(report["reps"] == reps, "wrong reps")
    require(report["labels"] == active, "wrong labels")
    require(report["manifest"]["reference_labels"]
            == [label for label in active if label != "harness"],
            "wrong manifest reference labels")
    require("cpu_pin" in report and report["cpu_pin_method"], "missing cpu pin info")
    require(report["environment"]["tripwire_proxies"], "missing tripwire")
    require(report["tui_config"]["cols"] == 100 and report["tui_config"]["rows"] == 30,
            "wrong TUI dimensions")
    require(report["summary"]["metric_winners"], "missing metric winners")
    for tool in active:
        meta = report["tools"][tool]
        require(meta["label"] == tool, f"{tool}: wrong metadata label")
        require(meta["version"], f"{tool}: empty version")
        require(len(meta["binary_sha256"]) == 64, f"{tool}: bad sha256")
        require(meta["binary_size_bytes"] > 0, f"{tool}: bad binary size")
        version_row = report["preflight"]["cli"][tool]["version"]
        require(version_row["exit_code"] == 0 and version_row["stdout_bytes"] > 0
                and version_row["stderr_bytes"] == 0,
                f"{tool}: preflight version not verified")
    if "reference-b" in active:
        meta = report["tools"]["reference-b"]
        require(meta["launcher_present"] is True, "launcher not detected")
        require(meta["binary_size_bytes"] == fixture["ref_b_impl"].stat().st_size,
                "implementation binary size mismatch")
        require(meta["launcher_size_bytes"] == fixture["ref_b_launcher"].stat().st_size,
                "launcher size mismatch")
        require(len(meta["launcher_sha256"]) == 64, "launcher sha256 missing")
    versions = [report["tools"][tool]["version"] for tool in active]
    require(all(value and value.strip() for value in versions),
            "empty version recorded")
    require(len(set(versions)) == len(versions), "recorded versions are not distinct")
    for name in CLI_METRICS:
        require(name in report["metrics"], f"missing metric {name}")
        check_metric(name, report["metrics"][name], active, reps)
        require(report["metrics"][name]["outputs_verified"],
                f"{name}: outputs_verified false")
        for tool in active:
            require(report["metrics"][name]["tools"][tool]["n"] == reps,
                    f"{name}/{tool}: expected {reps} verified samples")
    require(report["metrics"]["version_warm_ms"]["outputs_distinct"],
            "version outputs not marked distinct")


def check_tui(report, active, reps):
    for name in TUI_METRICS:
        require(name in report["metrics"], f"missing TUI metric {name}")
        check_metric(name, report["metrics"][name], active, reps)
        for tool in active:
            row = report["metrics"][name]["tools"][tool]
            require(row["status"] == "ok" and row["n"] == reps,
                    f"{name}/{tool}: expected {reps} usable samples")
    for tool in active:
        samples = report["tui_samples"][tool]
        require(len(samples) == reps, f"tui_samples/{tool}: wrong sample count")
        for sample in samples:
            require(sample["first_frame_ms"] is not None,
                    f"tui_samples/{tool}: missing first frame")
            require(sample["rss_kib"] is not None and sample["rss_kib"] > 0,
                    f"tui_samples/{tool}: missing idle RSS")
            require(sample["error"] is None, f"tui_samples/{tool}: error {sample['error']}")
            require(sample["input_ms"] is not None,
                    f"tui_samples/{tool}: missing input latency")


def main():
    require(COMPARE.is_file(), f"missing {COMPARE}")
    with tempfile.TemporaryDirectory(prefix="agent-bench-smoke-") as td:
        fixture = make_fixture(Path(td))

        # 1) Full synthetic run with TUI, reps=1, nested output path.
        full_out = fixture["tmp"] / "nested" / "full.json"
        run_compare(fixture, ["--reps", "1", "--idle-seconds", "0.1",
                              "--out", str(full_out)])
        full = load_report(full_out)
        check_report(full, fixture, LABELS, 1)
        check_tui(full, LABELS, 1)
        for name in ALL_METRICS:
            check_metric(name, full["metrics"][name], LABELS, 1)
        meta = full["tools"]["harness"]
        require(meta["launcher_present"] is False, "harness falsely detected as launcher")
        require(meta["binary_size_bytes"] == fixture["harness"].stat().st_size,
                "harness binary size mismatch")
        require(abs(full["metrics"]["tui_idle_rss_kib"]["tools"]["harness"]["median"]
                    - full["tui_samples"]["harness"][0]["rss_kib"]) < 1e-9,
                "TUI RSS metric does not match raw sample")

        # 2) Reps=2 subset: sample counts, statistics, and order coverage.
        reps_out = fixture["tmp"] / "reps2.json"
        run_compare(fixture, ["--reps", "2", "--tools", "harness,reference-a",
                              "--idle-seconds", "0.1", "--out", str(reps_out)])
        subset = load_report(reps_out)
        check_report(subset, fixture, ["harness", "reference-a"], 2)
        check_tui(subset, ["harness", "reference-a"], 2)
        for name in ALL_METRICS:
            check_metric(name, subset["metrics"][name], ["harness", "reference-a"], 2)
        require("reference-b" not in subset["tools"], "subset included unrequested label")

        # 3) --skip-tui: no TUI metrics; CLI, launcher metadata, and size remain.
        skip_out = fixture["tmp"] / "skip.json"
        run_compare(fixture, ["--reps", "1", "--tools", "harness,reference-b",
                              "--skip-tui", "--out", str(skip_out)])
        skipped = load_report(skip_out)
        check_report(skipped, fixture, ["harness", "reference-b"], 1)
        for name in CLI_METRICS + ["binary_size_bytes"]:
            require(name in skipped["metrics"], f"skip run missing {name}")
            check_metric(name, skipped["metrics"][name], ["harness", "reference-b"], 1)
        for name in TUI_METRICS:
            require(name not in skipped["metrics"],
                    f"skip run unexpectedly included {name}")
        require(skipped["preflight"]["tui"].get("skipped") is True,
                "skip run did not record skipped TUI preflight")

        # 4) TUI scripts that print a visible line and exit immediately must not
        # produce usable first-frame/input/RSS metrics or status "ok". The late
        # variant succeeds preflight, then exits immediately on the measured rep
        # so its raw sample keeps a non-None first_frame_ms alongside an error.
        exit_dir = fixture["tmp"] / "exitcase"
        exit_dir.mkdir()
        ref_exit = write_custom_script(
            exit_dir / "ref_exit", PRINT_EXIT_SCRIPT_TEMPLATE,
            "reference-exit 4.0.0\n", "help text for reference-exit\n")
        ref_drop = write_custom_script(
            exit_dir / "ref_drop", LATE_EXIT_SCRIPT_TEMPLATE,
            "reference-drop 5.0.0\n", "help text for reference-drop\n")
        marker = exit_dir / "late-exit.marker"
        exit_manifest = exit_dir / "agents.json"
        exit_manifest.write_text(json.dumps({"refs": [
            {"name": "reference-exit", "path": str(ref_exit),
             "version": "4.0.0", "tui_args": [], "env": {}},
            {"name": "reference-drop", "path": str(ref_drop),
             "version": "5.0.0", "tui_args": [],
             "env": {"FAKE_EXIT_MARKER": str(marker)}},
        ]}, indent=2) + "\n", encoding="utf-8")
        exit_fixture = {"manifest": exit_manifest, "harness": fixture["harness"],
                        "tmp": fixture["tmp"]}
        exit_out = fixture["tmp"] / "exit.json"
        exit_labels = ["harness", "reference-exit", "reference-drop"]
        run_compare(exit_fixture, ["--reps", "1", "--idle-seconds", "0.1",
                                   "--out", str(exit_out)])
        exited = load_report(exit_out)
        check_report(exited, exit_fixture, exit_labels, 1)
        for name in CLI_METRICS + ["binary_size_bytes"]:
            check_metric(name, exited["metrics"][name], exit_labels, 1)
        exit_preflight = exited["preflight"]["tui"]["reference-exit"]
        require(exit_preflight["first_frame_ms"] is not None,
                "print-and-exit preflight lost its raw first_frame_ms")
        require(exit_preflight["error"],
                "print-and-exit preflight recorded no error")
        drop_preflight = exited["preflight"]["tui"]["reference-drop"]
        require(drop_preflight["error"] is None,
                "late-exit preflight unexpectedly errored")
        for name in TUI_METRICS:
            metric = exited["metrics"][name]
            check_metric(name, metric, exit_labels, 1)
            require(metric["winner"] == "harness",
                    f"{name}: print-and-exit tool wrongly changed winner")
            for bad in ("reference-exit", "reference-drop"):
                row = metric["tools"][bad]
                require(row["status"] == "unavailable",
                        f"{name}/{bad}: status {row['status']} is not unavailable")
                require(row["n"] == 0 and row["median"] is None,
                        f"{name}/{bad}: excluded samples entered statistics")
                require(len(row["excluded"]) == 1
                        and row["excluded"][0]["rep"] == 0
                        and row["excluded"][0]["reason"],
                        f"{name}/{bad}: missing excluded sample record")
            drop_row = metric["tools"]["reference-drop"]
            raw_drop = exited["tui_samples"]["reference-drop"][0]
            require(raw_drop["first_frame_ms"] is not None
                    and raw_drop["error"] and raw_drop["rss_kib"] is None,
                    "late-exit raw sample did not retain frame plus error")
            if name == "tui_first_frame_ms":
                require(drop_row["excluded"][0]["value"] is not None,
                        "excluded raw first-frame value was not recorded")
                require(metric["tools"]["reference-exit"]["excluded"][0]["value"]
                        is None,
                        "preflight-unavailable sample unexpectedly has a value")
        for bad in ("reference-exit", "reference-drop"):
            samples = exited["tui_samples"][bad]
            require(len(samples) == 1 and samples[0].get("error"),
                    f"tui_samples/{bad}: missing recorded error")
    print("agent benchmark smoke test passed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
