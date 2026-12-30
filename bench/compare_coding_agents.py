#!/usr/bin/env python3
"""Offline apples-to-apples coding benchmark for HarneSSS and external agents.

Mock mode (default) starts the scripted loopback provider in
``bench/mock_coding_provider.py`` and runs every agent against six
deterministic tasks in ``bench/coding_tasks`` with a fresh isolated
HOME/XDG/workspace per agent and task.  Live mode (``--mode live``) runs the
same tasks against a configured provider/model, obtaining the bearer token
from ``harness auth print-bearer-token`` in memory and passing it only through
``HARNESS_RUNTIME_API_KEY`` in the child environment.

External agents are named by opaque labels in a host-local manifest read from
``HARNESS_CODING_AGENTS_JSON``, ``$HARNESS_REF_ROOT/coding-agents.json``, or
``bench/coding-agents.json`` (in that order).  Manifest schema:

  {"agents": [
    {"name": "reference-a", "path": "/abs/path", "args": ["{prompt}"],
     "prompt_stdin": false, "version": "x.y.z",
     "env": {"KEY": "value"}}
  ]}

``args`` supports ``{prompt}``, ``{workspace}``, ``{root}``, ``{model}``, and
``{provider}`` placeholders; when ``args`` has no ``{prompt}`` and
``prompt_stdin`` is false the prompt is appended.  Reports never contain host
paths or credentials: only labels, task outcomes, digests, and counters.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
BENCH = Path(__file__).resolve().parent
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from coding_tasks import TASKS, fixture_dir, verifier_path
from mock_coding_provider import MockCodingProviderServer

DEFAULT_OUT = PROJECT / "evidence" / "benchmarks" / "coding-agents.json"
DEFAULT_HARNESS = PROJECT / "harness"
DEFAULT_MOCK_MODEL = "mock-coding-model"
DEFAULT_STENCIL_MODEL = "deepseek/deepseek-v4.1-flash"
HARNESS_LABEL = "harness"
MANIFEST_ENV = "HARNESS_CODING_AGENTS_JSON"
REF_ROOT_ENV = "HARNESS_REF_ROOT"
PROTECTED_ENV = {
    "PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "TZ",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
}
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
CLAIM_POLICY = (
    "Mock mode measures protocol and tool-loop task completion against "
    "scripted provider responses; it is a harness/protocol score, not model "
    "coding quality and not a general capability claim. Live mode compares "
    "agents on the same tasks and model; results apply only to the recorded "
    "model, tasks, host, and configuration."
)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def provider_prefix(provider):
    return provider.upper().replace("-", "_")


def resolve_manifest(explicit):
    if explicit is not None:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise SystemExit(f"coding agent manifest not found: {path}")
        return path
    env_path = os.environ.get(MANIFEST_ENV, "").strip()
    if env_path:
        path = Path(env_path).expanduser()
        if not path.is_file():
            raise SystemExit(f"coding agent manifest not found: {path}")
        return path
    ref_root = os.environ.get(REF_ROOT_ENV, "").strip()
    candidates = []
    if ref_root:
        candidates.append(Path(ref_root).expanduser() / "coding-agents.json")
    candidates.append(PROJECT / "bench" / "coding-agents.json")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_manifest(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(f"invalid coding agent manifest: {type(error).__name__}") from error
    rows = data.get("agents") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise SystemExit("coding agent manifest must contain a non-empty 'agents' list")
    specs = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise SystemExit("coding agent manifest entries must be objects")
        name = row.get("name")
        if not isinstance(name, str) or not LABEL_RE.match(name) or name == HARNESS_LABEL:
            raise SystemExit("coding agent manifest label must be a neutral identifier")
        if name in seen:
            raise SystemExit(f"duplicate coding agent label: {name}")
        seen.add(name)
        exe = row.get("path")
        if not isinstance(exe, str) or not exe:
            raise SystemExit(f"coding agent {name}: missing path")
        exe_path = Path(exe).expanduser()
        if not exe_path.is_absolute():
            exe_path = (path.parent / exe_path).resolve()
        args = row.get("args", [])
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            raise SystemExit(f"coding agent {name}: args must be a list of strings")
        env = row.get("env", {})
        if not isinstance(env, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in env.items()):
            raise SystemExit(f"coding agent {name}: env must map strings to strings")
        for key in env:
            if key in PROTECTED_ENV:
                raise SystemExit(f"coding agent {name}: env may not override {key}")
        prompt_stdin = row.get("prompt_stdin", False)
        if not isinstance(prompt_stdin, bool):
            raise SystemExit(f"coding agent {name}: prompt_stdin must be a boolean")
        version = row.get("version", "")
        if not isinstance(version, str):
            raise SystemExit(f"coding agent {name}: version must be a string")
        specs.append({
            "label": name,
            "kind": "external",
            "path": exe_path,
            "args": list(args),
            "env": dict(env),
            "prompt_stdin": prompt_stdin,
            "version": version,
        })
    return specs


def create_profile(task):
    root = Path(tempfile.mkdtemp(prefix="coding-bench-"))
    for name in ("home", "config", "data", "cache", "state", "runtime",
                 "tmp", "workspace"):
        (root / name).mkdir()
    workspace = root / "workspace"
    shutil.copytree(fixture_dir(task), workspace, dirs_exist_ok=True)
    return root, workspace


def base_env(root, workspace, mode, model, provider, base_url, task_id):
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_RUNTIME_DIR": str(root / "runtime"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "NO_COLOR": "1",
        "DO_NOT_TRACK": "1",
        "NO_UPDATE_NOTIFIER": "1",
        "CODING_BENCH_MODE": mode,
        "CODING_BENCH_MODEL": model,
        "CODING_BENCH_TASK_ID": task_id,
    }
    if provider:
        env["CODING_BENCH_PROVIDER"] = provider
    if base_url:
        env["CODING_BENCH_BASE_URL"] = base_url
    return env


def expand_placeholders(value, root, workspace, model, provider, base_url):
    return (value
            .replace("{root}", str(root))
            .replace("{workspace}", str(workspace))
            .replace("{model}", model)
            .replace("{provider}", provider or "")
            .replace("{base_url}", base_url or ""))


def harness_command(harness, prompt):
    return [
        str(harness), "ask", "--json", "--yes", "--no-session",
        "--no-skills", "--no-prompts", "--no-extensions", "--no-themes",
        "--no-resources", prompt,
    ]


def external_command(spec, prompt, root, workspace, model, provider, base_url):
    expanded = [
        expand_placeholders(arg, root, workspace, model, provider, base_url)
        .replace("{prompt}", prompt)
        for arg in spec["args"]
    ]
    stdin_text = None
    if spec["prompt_stdin"]:
        stdin_text = prompt
    elif not any("{prompt}" in arg for arg in spec["args"]):
        expanded.append(prompt)
    return [str(spec["path"]), *expanded], stdin_text


def run_process(command, cwd, env, stdin_text, timeout):
    try:
        completed = subprocess.run(
            command, cwd=str(cwd), env=env,
            input=stdin_text, capture_output=True, text=True, timeout=timeout,
        )
        return {"exit_code": completed.returncode, "timed_out": False,
                "spawn_failed": False}
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "timed_out": True, "spawn_failed": False}
    except OSError:
        return {"exit_code": None, "timed_out": False, "spawn_failed": True}


def run_verifier(task, workspace, root):
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(root / "home"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    try:
        completed = subprocess.run(
            [sys.executable, str(verifier_path(task))],
            cwd=str(workspace), env=env, capture_output=True, text=True,
            timeout=20,
        )
        return {"ok": completed.returncode == 0, "exit_code": completed.returncode}
    except subprocess.TimeoutExpired:
        return {"ok": False, "exit_code": None}
    except OSError:
        return {"ok": False, "exit_code": None}


def run_task(agent, task, mode, harness, model, provider, base_url, timeout):
    root, workspace = create_profile(task)
    try:
        env = base_env(root, workspace, mode, model, provider, base_url, task["id"])
        if agent["kind"] == "harness":
            command = harness_command(harness, task["prompt"])
            stdin_text = None
            if mode == "mock":
                env.update({
                    "HARNESS_PROVIDER": "openai",
                    "HARNESS_OPENAI_BASE_URL": base_url,
                    "HARNESS_OPENAI_API_KEY": "mock-coding-key",
                    "HARNESS_OPENAI_MODEL": model,
                })
            else:
                prefix = provider_prefix(provider)
                env.update({
                    "HARNESS_PROVIDER": provider,
                    f"HARNESS_{prefix}_MODEL": model,
                    "HARNESS_RUNTIME_API_KEY": agent["runtime_api_key"],
                })
                if base_url:
                    env[f"HARNESS_{prefix}_BASE_URL"] = base_url
        else:
            command, stdin_text = external_command(
                agent, task["prompt"], root, workspace, model, provider, base_url)
            for key, value in agent["env"].items():
                env[key] = expand_placeholders(
                    value, root, workspace, model, provider, base_url)
        started = time.perf_counter()
        run_info = run_process(command, workspace, env, stdin_text, timeout)
        duration_ms = (time.perf_counter() - started) * 1000.0
        if run_info["timed_out"]:
            return {
                "task": task["id"],
                "passed": False,
                "exit_code": None,
                "duration_ms": round(duration_ms, 3),
                "failure": "timeout",
                "checks": [
                    {"name": "exit_zero", "ok": False},
                    {"name": "verifier", "ok": False},
                ],
            }
        if run_info["spawn_failed"]:
            return {
                "task": task["id"],
                "passed": False,
                "exit_code": None,
                "duration_ms": round(duration_ms, 3),
                "failure": "spawn_failed",
                "checks": [
                    {"name": "exit_zero", "ok": False},
                    {"name": "verifier", "ok": False},
                ],
            }
        exit_ok = run_info["exit_code"] == 0
        verify_info = run_verifier(task, workspace, root)
        passed = exit_ok and verify_info["ok"]
        failure = None
        if not exit_ok:
            failure = "nonzero_exit"
        elif not verify_info["ok"]:
            failure = "verification_failed"
        return {
            "task": task["id"],
            "passed": passed,
            "exit_code": run_info["exit_code"],
            "verifier_exit_code": verify_info["exit_code"],
            "duration_ms": round(duration_ms, 3),
            "failure": failure,
            "checks": [
                {"name": "exit_zero", "ok": exit_ok},
                {"name": "verifier", "ok": verify_info["ok"]},
            ],
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


def acquire_live_token(harness, provider, model, base_url):
    env = os.environ.copy()
    env["HARNESS_PROVIDER"] = provider
    prefix = provider_prefix(provider)
    env[f"HARNESS_{prefix}_MODEL"] = model
    if base_url:
        env[f"HARNESS_{prefix}_BASE_URL"] = base_url
    try:
        completed = subprocess.run(
            [str(harness), "auth", "print-bearer-token"],
            env=env, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    raw = completed.stdout.rstrip(b"\r\n")
    if not raw or b"\n" in raw or b"\r" in raw or b"\x00" in raw:
        return None
    try:
        token = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return token or None


def select_tasks(raw):
    if not raw:
        return list(TASKS)
    wanted = [part.strip() for part in raw.split(",") if part.strip()]
    by_id = {task["id"]: task for task in TASKS}
    unknown = [task_id for task_id in wanted if task_id not in by_id]
    if unknown:
        raise SystemExit(f"unknown coding task(s): {', '.join(unknown)}")
    return [by_id[task_id] for task_id in wanted]


def build_report(mode, model, provider, tasks, agents, results, manifest_note,
                 provider_snapshot):
    agent_rows = {}
    for agent in agents:
        label = agent["label"]
        rows = results[label]
        passed = sum(1 for row in rows if row["passed"])
        total = len(rows)
        row = {
            "label": label,
            "kind": agent["kind"],
            "binary_sha256": agent["binary_sha256"],
            "passed": passed,
            "total": total,
            "score": (passed / total) if total else 0.0,
            "results": rows,
        }
        if agent.get("version"):
            row["version"] = agent["version"]
        agent_rows[label] = row
    leaderboard = [
        {"label": row["label"], "passed": row["passed"],
         "total": row["total"], "score": row["score"]}
        for row in agent_rows.values()
    ]
    leaderboard.sort(key=lambda item: (-item["passed"], item["label"]))
    best = leaderboard[0]["passed"] if leaderboard else 0
    leaders = [item["label"] for item in leaderboard if item["passed"] == best]
    report = {
        "schema": "coding-agents-v1",
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "model": model,
        "provider": provider if mode == "live" else "mock-openai-chat",
        "claim_policy": CLAIM_POLICY,
        "tasks": [{"id": task["id"], "title": task["title"]} for task in tasks],
        "labels": [agent["label"] for agent in agents],
        "external_manifest": manifest_note,
        "agents": agent_rows,
        "summary": {
            "leaderboard": leaderboard,
            "best_passed": best,
            "leaders": leaders,
        },
        "environment": {
            "isolation": (
                "Fresh temporary HOME/XDG/workspace per agent and task; "
                "allowlisted environment; no ambient credentials."
            ),
            "network": (
                "Loopback scripted OpenAI-compatible mock provider only."
                if mode == "mock" else
                "Configured live provider endpoint; token passed only via env."
            ),
            "verification": (
                "Hidden per-task verifier scripts run after the agent exits; "
                "both agent exit 0 and verifier success are required."
            ),
        },
    }
    if mode == "mock":
        report["provider_counters"] = provider_snapshot
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", type=Path, default=DEFAULT_HARNESS)
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--tasks", default=None,
                        help="comma-separated task ids (default: all six)")
    parser.add_argument("--provider", default=None,
                        help="live mode provider (or HARNESS_LIVE_PROVIDER)")
    parser.add_argument("--model", default=None,
                        help="live/mock model (default mock-coding-model)")
    parser.add_argument("--live-base-url", default=None)
    args = parser.parse_args(argv)

    harness = args.harness.expanduser().resolve()
    if not harness.is_file() or not os.access(harness, os.X_OK):
        raise SystemExit("harness binary is missing or not executable")
    tasks = select_tasks(args.tasks)

    manifest = resolve_manifest(args.manifest)
    external = load_manifest(manifest) if manifest is not None else []
    manifest_note = (
        f"configured ({len(external)} neutral external label(s))"
        if external else "not configured"
    )
    for spec in external:
        if not spec["path"].is_file() or not os.access(spec["path"], os.X_OK):
            raise SystemExit(f"external agent {spec['label']} is missing or not executable")

    agents = [{
        "label": HARNESS_LABEL,
        "kind": "harness",
        "path": harness,
        "binary_sha256": sha256_file(harness),
        "version": "",
        "args": [],
        "env": {},
        "prompt_stdin": False,
    }]
    for spec in external:
        entry = dict(spec)
        entry["binary_sha256"] = sha256_file(spec["path"])
        agents.append(entry)

    server = None
    base_url = None
    provider = None
    runtime_token = None
    if args.mode == "mock":
        model = args.model or DEFAULT_MOCK_MODEL
        server = MockCodingProviderServer("127.0.0.1", 0)
        server.start_background()
        base_url = server.base_url
    else:
        provider = (args.provider or os.environ.get("HARNESS_LIVE_PROVIDER", "")).strip()
        if not provider:
            raise SystemExit("live mode requires --provider or HARNESS_LIVE_PROVIDER")
        model = (args.model
                 or os.environ.get("HARNESS_LIVE_MODEL", "").strip()
                 or os.environ.get(f"HARNESS_{provider_prefix(provider)}_MODEL", "").strip())
        if not model and provider == "stencil":
            model = DEFAULT_STENCIL_MODEL
        if not model:
            raise SystemExit("live mode requires --model or HARNESS_LIVE_MODEL")
        base_url = args.live_base_url
        runtime_token = acquire_live_token(harness, provider, model, base_url)
        if not runtime_token:
            raise SystemExit("live credential unavailable from harness auth print-bearer-token")
        agents[0]["runtime_api_key"] = runtime_token

    before = server.state.snapshot() if server is not None else None
    results = {agent["label"]: [] for agent in agents}
    try:
        for agent in agents:
            for task in tasks:
                results[agent["label"]].append(
                    run_task(agent, task, args.mode, harness, model, provider,
                             base_url, args.timeout))
    finally:
        if server is not None:
            after = server.state.snapshot()
            server.stop_background()
        else:
            after = None
    provider_snapshot = None
    if before is not None and after is not None:
        provider_snapshot = {
            "requests": after["requests"] - before["requests"],
            "chat_requests": after["chat_requests"] - before["chat_requests"],
            "model_requests": after["model_requests"] - before["model_requests"],
            "tool_call_turns": after["tool_call_turns"] - before["tool_call_turns"],
            "final_turns": after["final_turns"] - before["final_turns"],
            "unknown_tasks": after["unknown_tasks"] - before["unknown_tasks"],
            "errors": list(after["errors"]),
        }

    report = build_report(args.mode, model, provider, tasks, agents, results,
                          manifest_note, provider_snapshot)
    out_path = args.out if args.out.is_absolute() else (PROJECT / args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
    for item in report["summary"]["leaderboard"]:
        print(f"{item['label']}: {item['passed']}/{item['total']} tasks")
    print(f"report: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
