#!/usr/bin/env python3
"""Self-contained smoke test for the offline coding benchmark.

Builds a temporary neutral external manifest with two fake agents (one solves
every task via ``--prompt`` arguments, one solves the first three via stdin and
exits nonzero for the rest), runs ``bench/compare_coding_agents.py`` in mock
mode against the real HarneSSS binary, and validates task scoring, manifest
handling, isolation, provider counters, and path/token-free reporting.  Also
checks a manifest that uses the reserved ``harness`` label is rejected and that
a harness-only run works without any external manifest.
"""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "bench"
RUNNER = BENCH / "compare_coding_agents.py"
HARNESS = ROOT / "harness"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from coding_tasks import TASKS

PATH_KEYS = {
    "path", "resolved_path", "implementation_path", "binary_paths",
    "project", "executable_path", "workspace", "root", "home",
    "xdg_config_home", "tmpdir",
}


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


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
        require("/tmp/" not in value and "/home/" not in value and "/usr/" not in value,
                f"{where}: host path leaked")
        require("sk-" not in value and "Bearer " not in value,
                f"{where}: credential-like string leaked")
        require("HARNESS_RUNTIME_API_KEY" not in value,
                f"{where}: runtime credential name leaked")


def task_file_map(task_ids):
    mapping = {}
    for task in TASKS:
        if task["id"] not in task_ids:
            continue
        mapping[task["id"]] = {
            action["arguments"]["path"]: action["arguments"]["content"]
            for action in task["mock_actions"]
            if action["tool"] == "bwrite"
        }
    return mapping


AGENT_TEMPLATE = '''#!{python}
import json
import os
import re
import sys

prompt = sys.argv[-1] if len(sys.argv) > 1 else sys.stdin.read()
if os.environ.get("CODING_BENCH_MODE") != "mock":
    sys.exit(4)
if os.environ.get("CODING_BENCH_MODEL") != "mock-coding-model":
    sys.exit(5)
if any(key.startswith("HARNESS_") or key.endswith("_API_KEY") for key in os.environ):
    sys.exit(6)
match = re.search(r"\\[task:([a-z0-9-]+)\\]", prompt)
task_id = match.group(1) if match else ""
if os.environ.get("CODING_BENCH_TASK_ID") != task_id:
    sys.exit(7)
files = json.loads({mapping!r})
if task_id not in files:
    sys.exit(2)
for relative, content in files[task_id].items():
    with open(relative, "w", encoding="utf-8") as handle:
        handle.write(content)
'''


def write_agent(path, mapping):
    path.write_text(
        AGENT_TEMPLATE.format(python=sys.executable, mapping=json.dumps(mapping)),
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def clean_env():
    env = os.environ.copy()
    for key in list(env):
        if key in ("HARNESS_CODING_AGENTS_JSON", "HARNESS_REF_ROOT",
                   "HARNESS_LIVE_PROVIDER", "HARNESS_LIVE_MODEL"):
            env.pop(key, None)
    return env


def run_runner(args, timeout=180):
    return subprocess.run(
        [sys.executable, str(RUNNER), *args],
        cwd=ROOT, env=clean_env(), capture_output=True, text=True, timeout=timeout,
    )


def load_report(path):
    require(path.is_file(), f"report missing: {path}")
    report = json.loads(path.read_text(encoding="utf-8"))
    check_path_free(report)
    return report


def check_report(report, labels, expected_passed):
    require(report["schema"] == "coding-agents-v1", "wrong schema")
    require(report["mode"] == "mock", "wrong mode")
    require(report["model"] == "mock-coding-model", "wrong mock model")
    require(report["labels"] == labels, f"wrong labels: {report['labels']}")
    require(len(report["tasks"]) == len(TASKS), "wrong task count")
    require(report["claim_policy"], "missing claim policy")
    require(report["environment"]["isolation"], "missing isolation description")
    for label in labels:
        row = report["agents"][label]
        require(row["label"] == label, f"{label}: wrong label")
        require(len(row["binary_sha256"]) == 64, f"{label}: bad sha256")
        require(row["total"] == len(TASKS), f"{label}: wrong total")
        require(row["passed"] == expected_passed[label],
                f"{label}: passed {row['passed']} != {expected_passed[label]}")
        require(row["score"] == expected_passed[label] / len(TASKS),
                f"{label}: score mismatch")
        require(len(row["results"]) == len(TASKS), f"{label}: wrong result count")
        for result in row["results"]:
            require(result["task"] in {task["id"] for task in TASKS},
                    f"{label}: unknown task result")
            require(result["passed"] == all(check["ok"] for check in result["checks"]),
                    f"{label}: passed/checks mismatch")
    counters = report["provider_counters"]
    require(counters["errors"] == [], f"mock provider errors: {counters['errors']}")
    require(counters["unknown_tasks"] == 0, "mock provider saw unknown task")
    require(counters["chat_requests"] >= 6, "mock provider chat request count too low")
    require(counters["tool_call_turns"] >= 7, "mock provider tool call count too low")
    require(counters["final_turns"] >= 6, "mock provider final turn count too low")


def main():
    require(RUNNER.is_file(), "missing compare_coding_agents.py")
    require(HARNESS.is_file(), "missing harness binary")
    with tempfile.TemporaryDirectory(prefix="coding-bench-smoke-") as raw:
        tmp = Path(raw)
        full_map = task_file_map({task["id"] for task in TASKS})
        partial_map = task_file_map({task["id"] for task in TASKS[:3]})
        ref_a = write_agent(tmp / "ref_a", full_map)
        ref_b = write_agent(tmp / "ref_b", partial_map)
        manifest = tmp / "agents.json"
        manifest.write_text(json.dumps({"agents": [
            {"name": "reference-a", "path": str(ref_a), "version": "1.0.0",
             "args": ["--prompt", "{prompt}"], "env": {}},
            {"name": "reference-b", "path": str(ref_b), "version": "2.0.0",
             "args": [], "prompt_stdin": True,
             "env": {"FAKE_ISOLATION": "{root}/agent-config"}},
        ]}, indent=2) + "\n", encoding="utf-8")

        out = tmp / "nested" / "report.json"
        proc = run_runner(["--harness", str(HARNESS), "--manifest", str(manifest),
                           "--out", str(out)])
        if proc.returncode != 0:
            raise AssertionError(
                f"runner failed rc={proc.returncode}\nstdout={proc.stdout[-1500:]}\n"
                f"stderr={proc.stderr[-1500:]}"
            )
        report = load_report(out)
        labels = ["harness", "reference-a", "reference-b"]
        check_report(report, labels, {"harness": 6, "reference-a": 6, "reference-b": 3})
        require("configured (2 neutral" in report["external_manifest"],
                "manifest note missing count")
        ref_b_row = report["agents"]["reference-b"]
        failures = {row["task"]: row["failure"] for row in ref_b_row["results"]}
        require(failures[TASKS[3]["id"]] == "nonzero_exit",
                "reference-b partial task did not record nonzero_exit")
        require(failures[TASKS[5]["id"]] == "nonzero_exit",
                "reference-b last task did not record nonzero_exit")
        require(report["summary"]["leaders"] == ["harness", "reference-a"],
                f"unexpected leaders: {report['summary']['leaders']}")
        require(report["summary"]["best_passed"] == 6, "wrong best_passed")

        # Harness-only default run without an external manifest and with a task subset.
        single_out = tmp / "single.json"
        proc = run_runner(["--harness", str(HARNESS), "--tasks", TASKS[0]["id"],
                           "--out", str(single_out)])
        if proc.returncode != 0:
            raise AssertionError(f"harness-only run failed: {proc.stderr[-1000:]}")
        single = load_report(single_out)
        require(single["labels"] == ["harness"], "default run included external labels")
        require(single["external_manifest"] == "not configured",
                "default run claimed a manifest")
        require(single["agents"]["harness"]["passed"] == 1
                and single["agents"]["harness"]["total"] == 1,
                "harness-only subset score wrong")

        # Reserved 'harness' label must be rejected.
        bad_manifest = tmp / "bad.json"
        bad_manifest.write_text(json.dumps({"agents": [
            {"name": "harness", "path": str(ref_a), "args": ["{prompt}"]},
        ]}), encoding="utf-8")
        bad = run_runner(["--harness", str(HARNESS), "--manifest", str(bad_manifest),
                          "--out", str(tmp / "bad-report.json")])
        require(bad.returncode != 0, "reserved harness label was accepted")
        require(not (tmp / "bad-report.json").exists(), "bad manifest wrote a report")

        # Live mode without a configured provider fails closed without writing a report.
        live = run_runner(["--harness", str(HARNESS), "--mode", "live",
                           "--out", str(tmp / "live.json")])
        require(live.returncode != 0, "live mode without provider was accepted")
        require("live mode requires" in live.stderr, "live mode error is not actionable")
        require(not (tmp / "live.json").exists(), "failed live mode wrote a report")

    print("coding benchmark smoke test passed")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
