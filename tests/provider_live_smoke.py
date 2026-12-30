#!/usr/bin/env python3
"""Deterministic loopback provider smoke plus optional Stencil live smoke.

Loopback mode starts ``bench/mock_provider.py`` and drives the real
``harness ask --json`` path through an isolated HOME/XDG/workspace profile: one
echo turn and one shell tool-call round trip.  Optional live mode runs the
same ask path against Stencil Cloud when ``HARNESS_LIVE_PROVIDER=stencil`` or
``--require-live`` is set; the bearer token is read from
``harness auth print-bearer-token`` in memory and passed to the isolated child
only through ``HARNESS_RUNTIME_API_KEY``.  Reports contain sanitized
mode/pass/skip/fail rows, binary SHA-256, and counters -- never host paths or
credentials.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
BENCH = PROJECT / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

from mock_provider import MockProviderServer

DEFAULT_OUT = PROJECT / "evidence" / "phase17" / "live-provider-smoke.json"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
LOOPBACK_PROMPT = "hello smoke"
TOOL_PROMPT = "shell-probe"
LIVE_PROMPT = "Reply with exactly OK"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_root():
    root = Path(tempfile.mkdtemp(prefix="provider-live-smoke-"))
    for name in ("home", "config", "data", "cache", "state", "runtime",
                 "tmp", "workspace"):
        (root / name).mkdir()
    return root


def isolated_env(root):
    return {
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
    }


def parse_events(stdout):
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(event, dict):
            return None
        events.append(event)
    return events


def done_text(events):
    text = None
    for event in events:
        if event.get("event") == "done" and isinstance(event.get("text"), str):
            text = event["text"]
    return text


def run_ask(binary, root, extra_env, prompt, extra_args=(), timeout=90):
    env = isolated_env(root)
    env.update(extra_env)
    command = [
        str(binary), "ask", "--json", "--yes", "--no-session",
        "--no-skills", "--no-prompts", "--no-extensions", "--no-themes",
        "--no-resources", *extra_args, prompt,
    ]
    try:
        completed = subprocess.run(
            command, cwd=str(root / "workspace"), env=env,
            capture_output=True, text=True, timeout=timeout,
        )
        return {
            "exit_code": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout.decode("utf-8", "replace") if isinstance(error.stdout, bytes) else (error.stdout or "")
        stderr = error.stderr.decode("utf-8", "replace") if isinstance(error.stderr, bytes) else (error.stderr or "")
        return {"exit_code": None, "stdout": stdout, "stderr": stderr,
                "timed_out": True}
    except OSError:
        return {"exit_code": None, "stdout": "", "stderr": "",
                "timed_out": False}


def check(name, ok):
    return {"name": name, "ok": bool(ok)}


def loopback_mode(binary, timeout):
    server = MockProviderServer("127.0.0.1", 0)
    server.start_background()
    before = server.state.snapshot()
    checks = []
    try:
        base_env = {
            "HARNESS_PROVIDER": "openai",
            "HARNESS_OPENAI_BASE_URL": server.base_url,
            "HARNESS_OPENAI_API_KEY": "loopback-smoke-key",
            "HARNESS_OPENAI_MODEL": "mock-model",
        }
        root = create_root()
        try:
            echo = run_ask(binary, root, base_env, LOOPBACK_PROMPT,
                           extra_args=("--no-tools",), timeout=timeout)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        events = parse_events(echo["stdout"]) if not echo["timed_out"] else None
        echo_text = done_text(events) if events is not None else None
        checks.extend([
            check("echo_exit_zero", echo["exit_code"] == 0),
            check("echo_valid_jsonl", events is not None and len(events) > 0),
            check("echo_text", echo_text == f"mock final: {LOOPBACK_PROMPT}"),
        ])

        root = create_root()
        try:
            tool = run_ask(binary, root, base_env, TOOL_PROMPT, timeout=timeout)
            probe_path = root / "workspace" / "probe.txt"
            probe_ok = probe_path.is_file() and probe_path.read_text(encoding="utf-8") == "probe\n"
        finally:
            shutil.rmtree(root, ignore_errors=True)
        tool_events = parse_events(tool["stdout"]) if not tool["timed_out"] else None
        tool_text = done_text(tool_events) if tool_events is not None else None
        checks.extend([
            check("tool_exit_zero", tool["exit_code"] == 0),
            check("tool_valid_jsonl", tool_events is not None and len(tool_events) > 0),
            check("tool_text", tool_text == "probe complete"),
            check("tool_workspace_write", probe_ok),
        ])
    finally:
        after = server.state.snapshot()
        server.stop_background()
    counters = {
        "chat_requests": after["chat_requests"] - before["chat_requests"],
        "tool_call_turns": after["tool_call_turns"] - before["tool_call_turns"],
        "final_turns": after["final_turns"] - before["final_turns"],
        "errors": len(after["errors"]),
    }
    checks.append(check("provider_no_errors", counters["errors"] == 0))
    checks.append(check("provider_chat_requests", counters["chat_requests"] >= 2))
    checks.append(check("provider_tool_call", counters["tool_call_turns"] >= 1))
    passed = all(item["ok"] for item in checks)
    return {
        "mode": "loopback",
        "status": "pass" if passed else "fail",
        "checks": checks,
        "provider": {"kind": "mock-openai-chat", **counters},
    }


def acquire_bearer_token(binary, model):
    env = os.environ.copy()
    env["HARNESS_PROVIDER"] = "stencil"
    env["HARNESS_STENCIL_MODEL"] = model
    try:
        completed = subprocess.run(
            [str(binary), "auth", "print-bearer-token"],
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


def live_mode(binary, model, require_live, timeout):
    requested = os.environ.get("HARNESS_LIVE_PROVIDER", "").strip().lower() == "stencil"
    if not requested and not require_live:
        return {
            "mode": "stencil",
            "status": "skip",
            "reason": "HARNESS_LIVE_PROVIDER is not stencil and --require-live was not passed",
        }
    token = acquire_bearer_token(binary, model)
    if token is None:
        return {
            "mode": "stencil",
            "status": "fail" if require_live else "skip",
            "reason": "credential unavailable from harness auth print-bearer-token",
            "checks": [check("credential_available", False)],
            "provider": "stencil",
            "model": model,
        }
    root = create_root()
    try:
        result = run_ask(
            binary, root,
            {
                "HARNESS_PROVIDER": "stencil",
                "HARNESS_STENCIL_MODEL": model,
                "HARNESS_RUNTIME_API_KEY": token,
            },
            LIVE_PROMPT,
            extra_args=("--no-tools",),
            timeout=timeout,
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)
    events = parse_events(result["stdout"]) if not result["timed_out"] else None
    text = done_text(events) if events is not None else None
    token_leaked = token in result["stdout"] or token in result["stderr"]
    checks = [
        check("credential_available", True),
        check("exit_zero", result["exit_code"] == 0),
        check("valid_jsonl", events is not None and len(events) > 0),
        check("done_text_present", bool(text)),
        check("response_ok", bool(text) and "OK" in text.upper()),
        check("no_token_in_output", not token_leaked),
    ]
    passed = all(item["ok"] for item in checks)
    entry = {
        "mode": "stencil",
        "status": "pass" if passed else "fail",
        "provider": "stencil",
        "model": model,
        "checks": checks,
    }
    if text is not None:
        entry["response_length"] = len(text)
        entry["response_sha256"] = sha256_bytes(text.encode("utf-8"))
    return entry


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", default=str(PROJECT / "harness"))
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--require-live", action="store_true",
                        help="fail unless the Stencil live smoke passes")
    parser.add_argument("--live-model", default=None)
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args(argv)

    binary = Path(args.binary).expanduser().resolve()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise SystemExit("harness binary is missing or not executable")
    model = (args.live_model
             or os.environ.get("HARNESS_LIVE_MODEL", "").strip()
             or os.environ.get("HARNESS_STENCIL_MODEL", "").strip()
             or DEFAULT_MODEL)
    modes = [
        loopback_mode(binary, args.timeout),
        live_mode(binary, model, args.require_live, args.timeout),
    ]
    summary = {"pass": 0, "skip": 0, "fail": 0}
    for mode in modes:
        summary[mode["status"]] += 1
    report = {
        "schema": "provider-live-smoke-v1",
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "binary_sha256": sha256_file(binary),
        "modes": modes,
        "summary": summary,
    }
    out_path = args.out if args.out.is_absolute() else (PROJECT / args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
    for mode in modes:
        print(f"{mode['mode']}: {mode['status']}")
    print(f"report: {out_path}")
    if summary["fail"] > 0:
        return 1
    if args.require_live and modes[1]["status"] != "pass":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
