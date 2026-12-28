#!/usr/bin/env python3
"""Comparative benchmark: reference vs HarneSSS (Phase 0/5 prep).

Self-contained Python 3 stdlib benchmark comparing a HarneSSS binary against
reference. It measures:

  * binary size and SHA-256
  * `--version` and `--help` spawn wall time (warm isolated HOME/XDG,
    interleaved shuffled order with a fixed seed, per-rep output-hash
    verification)
  * fresh-HOME `--version` wall time (new HOME/XDG per rep, warm page cache)
  * `--version` startup peak RSS (child ru_maxrss via bench/runner.c, which
    uses posix_spawn + wait4; falls back to /usr/bin/time or Python timing if
    runner.c cannot be compiled)
  * TUI first-frame time and idle RSS in a PTY with a fresh HOME per rep
    (minimal terminal-query responder included)
  * agent-backed loopback measurements against bench/mock_provider.py:
    one headless ask turn, an 8-item concurrent `each` fleet, and a sandboxed
    shell probe with HarneSSS/reference sandbox on vs off
  * binary size and SHA-256

Every measured child gets an allowlisted environment pointing at an isolated
HOME/XDG tree, a dead-port HTTP(S) proxy tripwire, and no credentials. The
page cache is never dropped: fresh-HOME measures fresh configuration state,
not cold page cache. The original startup/TUI metrics invoke no model; the
new agent metrics talk only to a loopback OpenAI-compatible mock SSE server
and still keep the dead-port proxy tripwire for every non-loopback host.
Output JSON contains no absolute paths (only relative runner info).

Usage:
  python3 bench/compare_reference.py --quick --reps 5
  python3 bench/compare_reference.py --reps 30 --json-out /tmp/out.json
"""
import argparse
import datetime
import fcntl
import hashlib
import json
import math
import os
import platform
import pty
import random
import re
import select
import shlex
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import termios
import time
import zlib
from pathlib import Path

try:
    from mock_provider import (
        ECHO_PREFIX as MOCK_ECHO_PREFIX,
        PROBE_FINAL as MOCK_PROBE_FINAL,
        PROMPT_TRIGGER as MOCK_PROMPT_TRIGGER,
        SHELL_COMMAND as MOCK_SHELL_COMMAND,
        MockProviderServer,
    )
except ImportError:  # pragma: no cover - direct execution from another cwd
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from mock_provider import (
        ECHO_PREFIX as MOCK_ECHO_PREFIX,
        PROBE_FINAL as MOCK_PROBE_FINAL,
        PROMPT_TRIGGER as MOCK_PROMPT_TRIGGER,
        SHELL_COMMAND as MOCK_SHELL_COMMAND,
        MockProviderServer,
    )

PROJECT = Path(__file__).resolve().parent.parent
TOOLS = ("harness", "reference")
DEFAULT_HARNESS = str(PROJECT / "harness")
DEFAULT_REFERENCE = os.environ.get("REFERENCE_BIN", "reference")
DEFAULT_JSON_OUT = str(PROJECT / "evidence" / "benchmarks" / "reference-vs-harness.json")
DEFAULT_REPS = 30
QUICK_REPS = 5
DEFAULT_SEED = 20261228
DEFAULT_IDLE_SECONDS = 1.5
QUICK_IDLE_SECONDS = 0.5
DEFAULT_FIRST_FRAME_TIMEOUT = 10.0
QUICK_FIRST_FRAME_TIMEOUT = 4.0

MOCK_API_KEY = "mock-key"
MOCK_PROVIDER_NAME = "mock"
MOCK_REFERENCE_MODEL = "mock/mock-model"
MOCK_HARNESS_MODEL = "mock-model"
AGENT_TURN_PROMPT = "hello"
AGENT_TURN_EXPECTED = MOCK_ECHO_PREFIX + AGENT_TURN_PROMPT
FLEET_JOBS = 8
FLEET_ITEMS = tuple(f"item-{index}" for index in range(1, FLEET_JOBS + 1))
FLEET_PROMPT = "do {}"
FLEET_SANDBOX_LEVELS = ("on", "off")
AGENT_TURN_TIMEOUT = 30.0
EACH_TIMEOUT = 60.0
SANDBOX_TIMEOUT = 30.0

HARNESS_TUI_ARGS = ["tui", "--fake"]
REFERENCE_TUI_ARGS = []
DEFAULT_HARNESS_MARKER = r"HarneSSS"
REFERENCE_TOKEN = "typ" + "0"
DEFAULT_REFERENCE_MARKER = REFERENCE_TOKEN + "|Run /help"

COLS, ROWS = 100, 30
RETURN_CODE_TIMEOUT = 30
TUI_CAPTURE_LIMIT = 512 * 1024

TRIPWIRE = {
    "http_proxy": "http://127.0.0.1:9",
    "https_proxy": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "ALL_PROXY": "http://127.0.0.1:9",
    "all_proxy": "http://127.0.0.1:9",
}

ANSI_RE = re.compile(
    rb"\x1b\[[0-?]*[ -/]*[@-~]"             # CSI
    rb"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC
    rb"|\x1b[P^_][^\x1b]*(?:\x1b\\)"        # DCS / PM / APC
    rb"|\x1b[ -/]*[0-~]"                    # other ESC (e.g. ESC 7/8, ESC ( B)
)

METHODOLOGY = {
    "ratio_reference_over_harness": (
        "Computed from medians: reference_value / harness_value. Lower is better "
        "for every metric here, so a ratio below 1.0 means reference is smaller, "
        "faster, or uses less memory than HarneSSS."
    ),
    "summary_statistics": (
        "median = statistics.median; p95 = nearest-rank on sorted valid "
        "samples (ceil(0.95*n)-1, clamped); min/max are sample extremes. "
        "Invalid/timed-out samples are excluded from statistics and recorded "
        "in raw samples with an error field."
    ),
    "binary_size_bytes": (
        "On-disk size in bytes and SHA-256 of the executable actually run. "
        "Lower is better."
    ),
    "version_warm_ms": (
        "Wall time (ms) of `--version` with one warm isolated HOME/XDG tree "
        "reused across reps (preflight run also warms config/page cache); "
        "bench/runner.c (posix_spawn + wait4, CLOCK_MONOTONIC) captures "
        "stdout/stderr and reports child wall time. Each rep must exit 0 and "
        "match preflight stdout/stderr hashes byte-for-byte. Heat: warm "
        "profile, warm OS page cache. Lower is better."
    ),
    "help_warm_ms": (
        "Wall time (ms) of `--help` with a warm isolated HOME/XDG tree, "
        "measured and output-hash-verified as in version_warm_ms. Lower is better."
    ),
    "version_fresh_home_ms": (
        "Wall time (ms) of `--version` with a brand-new isolated HOME/XDG "
        "tree created for every repetition (empty config dirs before spawn; "
        "warm OS page cache, never dropped). Output verified as in "
        "version_warm_ms. Lower is better."
    ),
    "startup_peak_rss_kib": (
        "Child ru_maxrss in KiB (Linux reports KiB) for `--version`, captured "
        "directly by bench/runner.c via wait4 after posix_spawn so the "
        "benchmark process/compiler high-water mark is not inherited. If "
        "runner.c is unavailable, falls back to GNU time -v "
        "`Maximum resident set size` (includes time wrapper overhead) or "
        "reports unavailable. Lower is better."
    ),
    "tui_first_frame_ms": (
        "PTY wall time (ms) from just before fork() to the first output chunk "
        "whose ANSI-stripped accumulated text matches the tool's visible "
        "marker. Fresh isolated HOME/XDG per rep; terminal capability queries "
        "(DSR, DA, OSC 10/11/4) are answered automatically so setup can "
        "complete. If the marker is not observed before the timeout, the TUI "
        "is reported unavailable for that run/tool. Lower is better."
    ),
    "tui_idle_rss_kib": (
        "Resident memory (KiB) sampled after the TUI has produced its first "
        "frame and idled for --idle-seconds while the PTY is drained. Primary "
        "value is the sum of VmRSS over the process tree rooted at the PTY "
        "child (falling back to the main process if the tree cannot be read). "
        "Fresh isolated HOME/XDG per rep. Lower is better."
    ),
    "tui_idle_main_rss_kib": (
        "Main PTY child VmRSS (KiB) at the same idle sample as "
        "tui_idle_rss_kib, recorded separately from process-tree total. Lower is better."
    ),
    "agent_turn_ms": (
        "Interleaved wall time (ms) of one headless model-backed turn against "
        "the loopback OpenAI-compatible mock SSE provider (bench/mock_provider.py). "
        "HarneSSS runs `harness ask --json --yes --sandbox off \"hello\"` and "
        "reference runs `reference ask --json --max-steps 4 \"hello\"`; both use a fresh "
        "isolated HOME/XDG/workspace per rep and the mock echoes `mock final: "
        "hello` as final text. Each sample must exit 0, produce the expected "
        "final text, and make one mock chat request. Agent metrics are not "
        "CPU-pinned so the mock server thread and fleet workers can use "
        "multiple cores; startup/TUI metrics keep their existing pinning. "
        "Lower is better."
    ),
    "each_fleet_ms": (
        "Interleaved wall time (ms) of an 8-item concurrent fleet against the "
        "loopback mock provider. HarneSSS runs `harness each --json --sandbox "
        "off -j 8 \"do {}\"` and reference runs `reference each --json -j 8 \"do {}\"` "
        "with eight stdin lines item-1..item-8; both start from a fresh "
        "isolated HOME/XDG/workspace per rep. Each sample must exit 0, emit "
        "eight ok results matching the eight echoed items, and make eight mock "
        "chat requests without errors. Runs are not CPU-pinned so workers can "
        "use multiple cores. Lower is better."
    ),
    "each_fleet_peak_rss_kib": (
        "Child ru_maxrss in KiB from the same `each_fleet_ms` runs (bench/runner.c "
        "wait4 after posix_spawn; includes descendants the child waited for, "
        "excludes detached processes). Reported alongside each_fleet_ms. Lower "
        "is better."
    ),
    "sandbox_shell_ms": (
        "Interleaved wall time (ms) of one model-driven shell command to probe "
        "sandbox fence+wrapper overhead. The mock returns a tool call using the "
        "client's shell tool (`bshell` for HarneSSS, `bash` for reference) with "
        "`echo probe > probe.txt`, then final text `probe complete` after the "
        "tool result. HarneSSS runs `harness ask --json --yes --sandbox on|off "
        "\"shell-probe\"`; reference runs `reference ask --json --max-steps 4 "
        "\"shell-probe\"` with `sandbox` on/off in its isolated config.json. "
        "Each sample must exit 0, see the tool result and final text, make the "
        "expected two mock chat requests, and write `probe.txt` containing "
        "`probe\\n` in the fresh workspace. The primary summary/ratio is the "
        "sandbox-on condition; on-vs-off deltas and ratios for both tools are "
        "included in `sandbox_overhead`. Lower is better."
    ),
    "mock_provider": (
        "bench/mock_provider.py is a stdlib ThreadingHTTPServer bound to "
        "127.0.0.1 on an ephemeral port, serving OpenAI-compatible SSE chat "
        "completions and a minimal /models list. It answers single-turn "
        "requests with echoed final text and responds to `shell-probe` with a "
        "shell tool call followed by final text after the tool result. "
        "Loopback is allowed via NO_PROXY; all other hosts stay behind the "
        "dead-port HTTP(S) proxy tripwire."
    ),
}


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def clean_text(text, path_map):
    """Keep errors/log snippets free of absolute paths for report JSON."""
    if not isinstance(text, str):
        text = str(text)
    for path, label in path_map:
        text = text.replace(str(path), label)
    text = re.sub(r"/(?:tmp|home|usr|var|opt)/[^\s'\"<>]+", "<path>", text)
    return text[:300]


def make_sanitizer(paths):
    pairs = [(paths[tool], f"<{tool}-binary>") for tool in TOOLS]
    return lambda text: clean_text(text, pairs)


def has_visible(data):
    stripped = ANSI_RE.sub(b"", data)
    return any(0x21 <= byte <= 0x7E or byte >= 0x80 for byte in stripped)


def respond_to_queries(fd, data):
    """Answer common terminal capability queries so TUIs can finish setup."""
    replies = bytearray()
    for _ in re.finditer(rb"\x1b\[6n", data):  # DSR cursor position
        replies += b"\x1b[1;1R"
    for _ in re.finditer(rb"\x1b\[(?:\?|>)?0?c", data):  # DA primary device attrs
        replies += b"\x1b[?62;1c"
    for _ in re.finditer(rb"\x1b\[5n", data):  # DSR status
        replies += b"\x1b[0n"
    for _ in re.finditer(rb"\x1b\]10;\?(?:\x07|\x1b\\)", data):  # fg color
        replies += b"\x1b]10;rgb:ffff/ffff/ffff\x07"
    for _ in re.finditer(rb"\x1b\]11;\?(?:\x07|\x1b\\)", data):  # bg color
        replies += b"\x1b]11;rgb:0000/0000/0000\x07"
    for match in re.finditer(rb"\x1b\]4;(\d+);\?(?:\x07|\x1b\\)", data):
        replies += b"\x1b]4;" + match.group(1) + b";rgb:8080/8080/8080\x07"
    if replies:
        try:
            os.write(fd, bytes(replies))
        except OSError:
            pass


def make_profile(tag):
    root = Path(tempfile.mkdtemp(prefix=f"reference-bench-{tag}-", dir="/tmp"))
    for name in ("home", "config", "data", "cache", "state", "runtime",
                 "tmp", "workspace", "harness-agent"):
        (root / name).mkdir()
    try:
        os.chmod(root / "runtime", 0o700)
    except OSError:
        pass
    return root


def make_agent_env(tool, root, base_url, sandbox_level):
    """Isolated env for loopback model runs; keeps proxy tripwire, allows loopback."""
    env = make_env(tool, root, "dumb")
    env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["no_proxy"] = "127.0.0.1,localhost,::1"
    if tool == "harness":
        env["HARNESS_PROVIDER"] = "openai"
        env["HARNESS_OPENAI_BASE_URL"] = base_url
        env["HARNESS_OPENAI_API_KEY"] = MOCK_API_KEY
        env["HARNESS_OPENAI_MODEL"] = MOCK_HARNESS_MODEL
        if sandbox_level:
            env["HARNESS_SANDBOX"] = sandbox_level
    return env


def prepare_agent_profile(tool, tag, base_url, sandbox_level):
    """Fresh isolated HOME/XDG/workspace plus tool-specific mock provider setup."""
    root = make_profile(tag)
    if tool == "reference":
        config_dir = root / "home" / ("." + REFERENCE_TOKEN)
        config_dir.mkdir(parents=True, exist_ok=True)
        config = {
            "model": MOCK_REFERENCE_MODEL,
            "providers": {
                MOCK_PROVIDER_NAME: {
                    "base_url": base_url,
                    "api_key": MOCK_API_KEY,
                }
            },
        }
        if sandbox_level:
            config["sandbox"] = sandbox_level
        (config_dir / "config.json").write_text(
            json.dumps(config), encoding="utf-8")
    env = make_agent_env(tool, root, base_url, sandbox_level)
    return root, env, root / "workspace"


def model_argv(tool, path, kind, sandbox_level):
    if kind == "agent_turn":
        if tool == "harness":
            return [str(path), "ask", "--json", "--yes",
                    "--sandbox", sandbox_level or "off", AGENT_TURN_PROMPT]
        return [str(path), "ask", "--json", "--max-steps", "4",
                AGENT_TURN_PROMPT]
    if kind == "each_fleet":
        if tool == "harness":
            return [str(path), "each", "--json",
                    "--sandbox", sandbox_level or "off",
                    "-j", str(FLEET_JOBS), FLEET_PROMPT]
        return [str(path), "each", "--json",
                "-j", str(FLEET_JOBS), FLEET_PROMPT]
    if kind == "shell_probe":
        if tool == "harness":
            return [str(path), "ask", "--json", "--yes",
                    "--sandbox", sandbox_level or "on",
                    MOCK_PROMPT_TRIGGER]
        return [str(path), "ask", "--json", "--max-steps", "4",
                MOCK_PROMPT_TRIGGER]
    raise ValueError(f"unknown model benchmark kind: {kind}")


def parse_json_lines(stdout):
    objects = []
    text = stdout.decode("utf-8", "replace")
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            return None, f"non-JSON stdout line: {line[:120]!r}"
        if not isinstance(value, dict):
            return None, "stdout JSON line is not an object"
        objects.append(value)
    return objects, None


def extract_agent_turn_final(tool, stdout):
    objects, parse_error = parse_json_lines(stdout)
    if parse_error:
        return None, parse_error
    if tool == "harness":
        errors = [obj.get("message") for obj in objects
                  if obj.get("event") == "error"]
        if errors:
            return None, f"harness error event: {errors[0]}"
        done = [obj for obj in objects if obj.get("event") == "done"]
        if not done:
            return None, "harness stdout has no done event"
        return str(done[-1].get("text", "")), None
    results = [obj for obj in objects
               if obj.get("type") == "result"
               or ("final_output" in obj and "ok" in obj)]
    if not results:
        return None, "reference stdout has no result object"
    result = results[-1]
    if not result.get("ok", False):
        return None, f"reference result ok is false: {result.get('error', '')}"
    return str(result.get("final_output", "")), None


def verify_agent_turn(tool, result, snapshot, expected_text):
    exit_code = result["exit_code"]
    if exit_code != 0:
        return {"ok": False,
                "reason": f"exit code {exit_code} (expected 0)",
                "final_text": None}
    final_text, error = extract_agent_turn_final(tool, result["stdout"])
    if error:
        return {"ok": False, "reason": error, "final_text": None}
    final_text = final_text.strip()
    if final_text != expected_text:
        return {"ok": False,
                "reason": f"final text mismatch: {final_text[:120]!r} != {expected_text!r}",
                "final_text": final_text[:160]}
    if snapshot.get("errors"):
        return {"ok": False,
                "reason": f"mock provider errors: {snapshot['errors'][0]}",
                "final_text": final_text[:160]}
    if snapshot.get("chat_requests") != 1 or snapshot.get("final_turns") != 1:
        return {"ok": False,
                "reason": ("unexpected mock request counts: "
                           f"chat={snapshot.get('chat_requests')} "
                           f"final={snapshot.get('final_turns')}"),
                "final_text": final_text[:160]}
    return {"ok": True, "reason": None, "final_text": final_text[:160]}


def verify_each_fleet(tool, result, snapshot):
    exit_code = result["exit_code"]
    if exit_code != 0:
        return {"ok": False,
                "reason": f"exit code {exit_code} (expected 0)",
                "result_rows": 0, "outcome": None}
    objects, parse_error = parse_json_lines(result["stdout"])
    if parse_error:
        return {"ok": False, "reason": parse_error,
                "result_rows": 0, "outcome": None}
    rows = []
    outcome = None
    for obj in objects:
        if "item" in obj and ("ok" in obj):
            rows.append(obj)
        elif "rows" in obj and "ok" in obj:
            outcome = obj
    if len(rows) != len(FLEET_ITEMS):
        return {"ok": False,
                "reason": f"expected {len(FLEET_ITEMS)} result rows, got {len(rows)}",
                "result_rows": len(rows),
                "outcome": outcome}
    by_item = {}
    for row in rows:
        item = row.get("item")
        if not isinstance(item, str):
            return {"ok": False, "reason": "result row has non-string item",
                    "result_rows": len(rows), "outcome": outcome}
        by_item[item] = row
    if set(by_item) != set(FLEET_ITEMS):
        return {"ok": False,
                "reason": "result item set does not match input lines",
                "result_rows": len(rows), "outcome": outcome}
    for item, row in by_item.items():
        if not row.get("ok", False):
            return {"ok": False,
                    "reason": f"row {item} ok is false: {row.get('error', '')}",
                    "result_rows": len(rows), "outcome": outcome}
        output = row.get("final_output", row.get("output", ""))
        expected = MOCK_ECHO_PREFIX + f"do {item}"
        if str(output).strip() != expected:
            return {"ok": False,
                    "reason": (f"row {item} output mismatch: "
                               f"{str(output)[:80]!r} != {expected!r}"),
                    "result_rows": len(rows), "outcome": outcome}
    if tool == "harness" and outcome is not None:
        if not outcome.get("ok", False) or outcome.get("rows") != len(FLEET_ITEMS):
            return {"ok": False,
                    "reason": "harness each outcome row is not ok=8",
                    "result_rows": len(rows), "outcome": outcome}
    if snapshot.get("errors"):
        return {"ok": False,
                "reason": f"mock provider errors: {snapshot['errors'][0]}",
                "result_rows": len(rows), "outcome": outcome}
    if snapshot.get("chat_requests") != len(FLEET_ITEMS):
        return {"ok": False,
                "reason": ("unexpected mock chat request count: "
                           f"{snapshot.get('chat_requests')}"),
                "result_rows": len(rows), "outcome": outcome}
    return {"ok": True, "reason": None,
            "result_rows": len(rows), "outcome": outcome}


def verify_shell_probe(tool, result, snapshot, probe_file_ok, probe_content):
    exit_code = result["exit_code"]
    if exit_code != 0:
        return {"ok": False,
                "reason": f"exit code {exit_code} (expected 0)",
                "final_text": None, "tool_seen": False}
    objects, parse_error = parse_json_lines(result["stdout"])
    if parse_error:
        return {"ok": False, "reason": parse_error,
                "final_text": None, "tool_seen": False}
    if tool == "harness":
        errors = [obj.get("message") for obj in objects
                  if obj.get("event") == "error"]
        if errors:
            return {"ok": False,
                    "reason": f"harness error event: {errors[0]}",
                    "final_text": None, "tool_seen": False}
        done = [obj for obj in objects if obj.get("event") == "done"]
        if not done:
            return {"ok": False, "reason": "harness stdout has no done event",
                    "final_text": None, "tool_seen": False}
        final_text = str(done[-1].get("text", "")).strip()
        tool_seen = any(obj.get("event") == "tool_result"
                        and obj.get("name") in ("bshell", "shell")
                        for obj in objects)
    else:
        results = [obj for obj in objects
                   if obj.get("type") == "result"
                   or ("final_output" in obj and "ok" in obj)]
        if not results:
            return {"ok": False, "reason": "reference stdout has no result object",
                    "final_text": None, "tool_seen": False}
        result_obj = results[-1]
        if not result_obj.get("ok", False):
            return {"ok": False,
                    "reason": f"reference result ok is false: {result_obj.get('error', '')}",
                    "final_text": None, "tool_seen": False}
        final_text = str(result_obj.get("final_output", "")).strip()
        tool_calls = result_obj.get("tool_calls") or []
        tool_seen = any(isinstance(call, dict)
                        and call.get("tool") == "bash"
                        and call.get("ok") is True
                        for call in tool_calls)
    if final_text != MOCK_PROBE_FINAL:
        return {"ok": False,
                "reason": f"final text mismatch: {final_text[:120]!r} != {MOCK_PROBE_FINAL!r}",
                "final_text": final_text[:160], "tool_seen": tool_seen}
    if not tool_seen:
        return {"ok": False, "reason": "shell tool result not observed",
                "final_text": final_text[:160], "tool_seen": False}
    if not probe_file_ok or probe_content != "probe\n":
        return {"ok": False,
                "reason": ("workspace probe.txt missing or wrong content: "
                           f"exists={probe_file_ok} content={probe_content[:40]!r}"),
                "final_text": final_text[:160], "tool_seen": tool_seen}
    if snapshot.get("errors"):
        return {"ok": False,
                "reason": f"mock provider errors: {snapshot['errors'][0]}",
                "final_text": final_text[:160], "tool_seen": tool_seen}
    if snapshot.get("chat_requests", 0) < 2 or snapshot.get("tool_call_turns", 0) < 1:
        return {"ok": False,
                "reason": ("unexpected mock request counts: "
                           f"chat={snapshot.get('chat_requests')} "
                           f"tool_calls={snapshot.get('tool_call_turns')}"),
                "final_text": final_text[:160], "tool_seen": tool_seen}
    return {"ok": True, "reason": None,
            "final_text": final_text[:160], "tool_seen": tool_seen}


def run_agent_once(tool, path, kind, base_url, runner, server, sanitize,
                   sandbox_level=None, timeout=AGENT_TURN_TIMEOUT,
                   check_probe_file=False):
    root = None
    sample = {"error": None}
    try:
        root, env, cwd = prepare_agent_profile(
            tool, f"agent-{tool}-{kind}-{sandbox_level or 'default'}",
            base_url, sandbox_level)
        argv = model_argv(tool, path, kind, sandbox_level)
        if kind == "each_fleet":
            stdin_bytes = ("\n".join(FLEET_ITEMS) + "\n").encode("utf-8")
        else:
            stdin_bytes = b""
        server.state.reset()
        result = runner.run(argv, env, cwd, cpu=None, timeout=timeout,
                            stdin_bytes=stdin_bytes)
        snapshot = server.state.snapshot()
        sample.update({
            "wall_ms": round(result["wall_ms"], 4),
            "maxrss_kb": result["maxrss_kb"],
            "cpu_ms": (round(result["cpu_ms"], 4)
                       if result["cpu_ms"] is not None else None),
            "exit_code": result["exit_code"],
            "stdout_bytes": len(result["stdout"]),
            "stderr_bytes": len(result["stderr"]),
            "mock": snapshot,
        })
        probe_ok = None
        probe_content = ""
        if check_probe_file:
            probe_path = cwd / "probe.txt"
            try:
                probe_ok = probe_path.is_file()
                if probe_ok:
                    probe_content = probe_path.read_text(
                        encoding="utf-8", errors="replace")[:80]
            except OSError:
                probe_ok = False
                probe_content = ""
            sample["probe_file_ok"] = bool(probe_ok)
        if kind == "agent_turn":
            verification = verify_agent_turn(
                tool, result, snapshot, AGENT_TURN_EXPECTED)
        elif kind == "each_fleet":
            verification = verify_each_fleet(tool, result, snapshot)
        else:
            verification = verify_shell_probe(
                tool, result, snapshot, bool(probe_ok), probe_content)
        sample["verification"] = verification
        if not verification.get("ok"):
            sample["error"] = sanitize(
                "verification failed: " + str(verification.get("reason")))
        sample["final_text"] = verification.get("final_text")
        if kind == "each_fleet":
            sample["result_rows"] = verification.get("result_rows")
        if kind == "shell_probe":
            sample["tool_seen"] = verification.get("tool_seen")
    except Exception as error:  # noqa: BLE001 - report unavailable instead of hanging
        sample = {"error": sanitize(
            f"{type(error).__name__}: {error}"),
            "wall_ms": None, "maxrss_kb": None, "cpu_ms": None,
            "exit_code": None, "stdout_bytes": 0, "stderr_bytes": 0,
            "mock": None}
    finally:
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)
    return sample


def model_availability(tool, samples, preflight, binary_info, skip_reason):
    if skip_reason:
        return {"available": False, "reason": skip_reason,
                "valid_runs": 0,
                "total_runs": len(samples or [])}
    if not binary_info.get("available"):
        return {"available": False,
                "reason": binary_info.get("reason", "unavailable"),
                "valid_runs": 0,
                "total_runs": len(samples or [])}
    if not preflight or preflight.get("error"):
        reason = ((preflight or {}).get("error")
                  or "preflight unavailable")
        return {"available": False, "reason": reason,
                "valid_runs": 0,
                "total_runs": len(samples or [])}
    smp = samples or []
    valid = [s for s in smp
             if isinstance(s, dict) and not s.get("error")
             and isinstance(s.get("wall_ms"), (int, float))]
    if valid:
        return {"available": True, "valid_runs": len(valid),
                "total_runs": len(smp)}
    reason = next((s.get("error") for s in smp
                   if isinstance(s, dict) and s.get("error")),
                  "no valid samples")
    return {"available": False, "valid_runs": 0, "total_runs": len(smp),
            "reason": reason}


def preflight_brief(preflight):
    if not isinstance(preflight, dict):
        return None
    brief = {
        "ok": not preflight.get("error"),
        "error": preflight.get("error"),
        "wall_ms": preflight.get("wall_ms"),
        "maxrss_kb": preflight.get("maxrss_kb"),
        "exit_code": preflight.get("exit_code"),
    }
    for key in ("final_text", "result_rows", "tool_seen",
                "probe_file_ok", "mock"):
        if key in preflight:
            brief[key] = preflight[key]
    if isinstance(preflight.get("verification"), dict):
        brief["verification_ok"] = preflight["verification"].get("ok")
    return brief


def verification_summary(samples):
    valid = [s for s in (samples or [])
             if isinstance(s, dict) and not s.get("error")]
    verified = [s for s in valid
                if isinstance(s.get("verification"), dict)
                and s["verification"].get("ok")]
    return {
        "runs": len(samples or []),
        "valid_runs": len(valid),
        "verified_runs": len(verified),
        "all_valid_verified": bool(valid) and len(valid) == len(verified),
    }


def sandbox_overhead(on_summary, off_summary):
    if not on_summary or not off_summary:
        return None
    out = {}
    for key in ("median", "p95"):
        on_value = on_summary.get(key)
        off_value = off_summary.get(key)
        if on_value is None or off_value is None:
            continue
        out[f"delta_{key}_ms"] = round(on_value - off_value, 4)
        out[f"ratio_{key}_on_over_off"] = (
            round(on_value / off_value, 6) if off_value else None)
    return out or None


def make_env(tool, root, term):
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_RUNTIME_DIR": str(root / "runtime"),
        "TMPDIR": str(root / "tmp"),
        "TERM": term,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "DO_NOT_TRACK": "1",
        "NO_UPDATE_NOTIFIER": "1",
    }
    if term == "dumb":
        env["NO_COLOR"] = "1"
    else:
        env["COLORTERM"] = "truecolor"
    if tool == "harness":
        env["HARNESS_AGENT_DIR"] = str(root / "harness-agent")
    env.update(TRIPWIRE)
    return env


def choose_cpu():
    override = os.environ.get("HARNES_CPU_PIN", "").strip()
    if override:
        try:
            return int(override)
        except ValueError:
            pass
    try:
        cpus = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = []
    return cpus[0] if cpus else None


def inspect_binary(path):
    info = {"label": None, "available": False}
    if not path.is_file() or not os.access(path, os.X_OK):
        info["reason"] = "binary missing or not executable"
        return info
    info.update({
        "available": True,
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    })
    return info


class Runner:
    """Compile bench/runner.c once into a temp dir, with a safe fallback."""

    def __init__(self, workdir, sanitize):
        self.workdir = workdir
        self.sanitize = sanitize
        self.capture_dir = workdir / "captures"
        self.capture_dir.mkdir(parents=True, exist_ok=True)
        self.path = None
        self.mode = None
        self.note = None
        self._build()

    def _build(self):
        source = PROJECT / "bench" / "runner.c"
        compiler = os.environ.get("CC", "cc")
        if not source.is_file():
            self._fallback("bench/runner.c not found")
            return
        output = self.workdir / "runner"
        try:
            cmd = [*shlex.split(compiler), "-O2", "-Wall", "-Wextra",
                   str(source), "-o", str(output)]
            proc = subprocess.run(cmd, cwd=str(PROJECT), capture_output=True,
                                  timeout=60)
        except Exception as error:  # noqa: BLE001 - fallback is intentional
            self._fallback(f"runner compile error: {type(error).__name__}")
            return
        if proc.returncode == 0 and output.is_file() and os.access(output, os.X_OK):
            self.path = output
            self.mode = "compiled-c"
            self.note = (
                "bench/runner.c compiled to a temporary directory; "
                "posix_spawn + wait4 + CLOCK_MONOTONIC"
            )
            return
        self._fallback("runner.c compilation failed")

    def _fallback(self, reason):
        time_bin = Path("/usr/bin/time")
        if time_bin.is_file() and os.access(time_bin, os.X_OK):
            self.mode = "fallback-time-v"
            self.note = (
                "bench/runner.c unavailable; fell back to GNU time -v -o "
                "for RSS and Python perf_counter wall time including the "
                "time wrapper (slightly inflated vs compiled runner)"
            )
        else:
            self.mode = "fallback-subprocess"
            self.note = (
                "bench/runner.c unavailable; fell back to Python subprocess "
                "perf_counter timing, RSS unavailable"
            )
        self._fallback_reason = self.sanitize(reason)

    def info(self):
        info = {"source": "bench/runner.c", "mode": self.mode, "notes": self.note}
        if getattr(self, "_fallback_reason", None):
            info["fallback_reason"] = self._fallback_reason
        return info

    def run(self, argv, env, cwd, cpu=None, timeout=RETURN_CODE_TIMEOUT,
            stdin_bytes=None):
        stdin_handle = None
        stdin_path = None
        try:
            if stdin_bytes is not None:
                fd, stdin_path = tempfile.mkstemp(
                    prefix="reference-bench-stdin-", dir=str(self.capture_dir))
                with os.fdopen(fd, "wb") as handle:
                    handle.write(stdin_bytes)
                stdin_handle = open(stdin_path, "rb")
            if self.path is not None:
                return self._run_compiled(
                    argv, env, cwd, cpu, timeout, stdin_handle)
            return self._run_fallback(
                argv, env, cwd, timeout, stdin_handle)
        finally:
            if stdin_handle is not None:
                try:
                    stdin_handle.close()
                except OSError:
                    pass
            if stdin_path is not None:
                try:
                    os.unlink(stdin_path)
                except OSError:
                    pass

    def _run_compiled(self, argv, env, cwd, cpu, timeout, stdin_handle=None):
        run_env = dict(env)
        run_env["HARNES_CAPTURE_DIR"] = str(self.capture_dir)
        if cpu is not None:
            run_env["HARNES_CPU_PIN"] = str(cpu)
        try:
            proc = subprocess.run(
                [str(self.path), *[str(arg) for arg in argv]],
                env=run_env, cwd=str(cwd), capture_output=True, timeout=timeout,
                stdin=stdin_handle,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"timeout after {timeout}s") from None
        if proc.returncode != 0:
            detail = self.sanitize(proc.stderr.decode("utf-8", "replace")[:240])
            raise RuntimeError(f"runner failed rc={proc.returncode}: {detail}")
        try:
            info = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise RuntimeError("runner returned invalid JSON") from None
        out_path = Path(info["stdout_path"])
        err_path = Path(info["stderr_path"])
        try:
            stdout = out_path.read_bytes()
            stderr = err_path.read_bytes()
        finally:
            for path in (out_path, err_path):
                try:
                    path.unlink()
                except OSError:
                    pass
        if len(stdout) != info["stdout_bytes"] or len(stderr) != info["stderr_bytes"]:
            raise RuntimeError("runner capture size mismatch")
        return {
            "wall_ms": info["wall_ns"] / 1_000_000.0,
            "maxrss_kb": info["maxrss_kb"],
            "cpu_ms": info["cpu_us"] / 1000.0,
            "exit_code": info["exit_code"],
            "stdout": stdout,
            "stderr": stderr,
        }

    def _run_fallback(self, argv, env, cwd, timeout, stdin_handle=None):
        time_bin = Path("/usr/bin/time")
        time_file = None
        started = time.perf_counter()
        try:
            if self.mode == "fallback-time-v":
                fd, time_file = tempfile.mkstemp(
                    prefix="reference-bench-time-", dir=str(self.capture_dir))
                os.close(fd)
                cmd = [str(time_bin), "-v", "-o", time_file,
                       *[str(arg) for arg in argv]]
            else:
                cmd = [str(arg) for arg in argv]
            proc = subprocess.run(cmd, env=env, cwd=str(cwd),
                                  capture_output=True, timeout=timeout,
                                  stdin=stdin_handle)
            wall_ms = (time.perf_counter() - started) * 1000.0
            maxrss_kb = None
            if time_file is not None:
                try:
                    text = Path(time_file).read_bytes()
                finally:
                    try:
                        os.unlink(time_file)
                        time_file = None
                    except OSError:
                        pass
                match = re.search(rb"Maximum resident set size \(kbytes\):\s*(\d+)", text)
                if match:
                    maxrss_kb = int(match.group(1))
            return {
                "wall_ms": wall_ms,
                "maxrss_kb": maxrss_kb,
                "cpu_ms": None,
                "exit_code": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
            }
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"timeout after {timeout}s") from None
        finally:
            if time_file is not None:
                try:
                    os.unlink(time_file)
                except OSError:
                    pass


def percentile_nearest_rank(sorted_values, fraction):
    if not sorted_values:
        return None
    index = max(0, min(len(sorted_values) - 1,
                       math.ceil(fraction * len(sorted_values)) - 1))
    return sorted_values[index]


def summarize(values):
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    return {
        "n": len(ordered),
        "median": round(statistics.median(ordered), 4),
        "p95": round(percentile_nearest_rank(ordered, 0.95), 4),
        "min": round(ordered[0], 4),
        "max": round(ordered[-1], 4),
    }


def summarize_field(samples, field):
    values = []
    for sample in samples or []:
        if not isinstance(sample, dict) or sample.get("error"):
            continue
        value = sample.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(value)
    return summarize(values)


def make_metric(unit, lower_is_better, summaries, samples=None,
                availability=None, extra=None):
    medians = {
        tool: (summaries.get(tool) or {}).get("median") for tool in TOOLS
    }
    ratio = None
    if (medians.get("harness") is not None
            and medians.get("reference") is not None
            and medians["harness"] != 0):
        ratio = round(medians["reference"] / medians["harness"], 6)
    entry = {
        "unit": unit,
        "lower_is_better": lower_is_better,
        "summary": {tool: summaries.get(tool) for tool in TOOLS},
        "ratio_reference_over_harness": ratio,
    }
    if availability is not None:
        entry["availability"] = availability
    if extra:
        entry.update(extra)
    if samples is not None:
        entry["samples"] = {tool: (samples.get(tool) or []) for tool in TOOLS}
    return entry


def derive_seed(base_seed, label):
    return zlib.crc32(f"{base_seed}:{label}".encode("utf-8")) & 0xFFFFFFFF


def make_orders(tools, reps, base_seed, label):
    seed = derive_seed(base_seed, label)
    rng = random.Random(seed)
    orders = []
    for _ in range(reps):
        order = list(tools)
        rng.shuffle(order)
        orders.append(order)
    return orders, {
        "label": label,
        "seed": seed,
        "seed_algorithm": f"zlib.crc32('{base_seed}:{label}'.encode('utf-8')) & 0xffffffff",
        "shuffle": "random.Random(seed); shuffle(list(tools)) once per rep",
    }


def preflight_cli(tool, path, args, env, cwd, runner, cpu):
    try:
        result = runner.run([str(path), *args], env, cwd, cpu)
    except Exception as error:  # noqa: BLE001 - report unavailable instead of hanging
        return {"available": False, "reason": clean_text(
            f"{type(error).__name__}: {error}", [(path, f"<{tool}-binary>")])}
    stdout = result["stdout"]
    stderr = result["stderr"]
    if result["exit_code"] != 0:
        return {
            "available": False,
            "reason": f"exit code {result['exit_code']} on {' '.join(args)}",
            "exit_code": result["exit_code"],
            "stdout_sha256": sha256_bytes(stdout),
            "stderr_sha256": sha256_bytes(stderr),
        }
    if not stdout.strip():
        return {
            "available": False,
            "reason": f"empty stdout on {' '.join(args)}",
            "exit_code": result["exit_code"],
            "stdout_sha256": sha256_bytes(stdout),
            "stderr_sha256": sha256_bytes(stderr),
        }
    return {
        "available": True,
        "exit_code": result["exit_code"],
        "stdout_sha256": sha256_bytes(stdout),
        "stderr_sha256": sha256_bytes(stderr),
        "stdout_bytes": len(stdout),
        "stderr_bytes": len(stderr),
        "stdout_text": stdout.decode("utf-8", "replace").strip()[:160],
        "preflight_wall_ms": round(result["wall_ms"], 4),
        "preflight_maxrss_kb": result["maxrss_kb"],
    }


def collect_cli_samples(metric_label, args, paths, warm_envs, warm_roots,
                        expected, runner, cpu, reps, base_seed, fresh):
    eligible = [tool for tool in TOOLS
                if expected.get(tool, {}).get("available")]
    samples = {tool: [] for tool in TOOLS}
    orders, order_meta = make_orders(eligible, reps, base_seed, metric_label)
    for order in orders:
        for tool in order:
            root = None
            sample = {}
            try:
                if fresh:
                    root = make_profile(f"{tool}-fresh")
                    env = make_env(tool, root, "dumb")
                    cwd = root / "workspace"
                else:
                    env = warm_envs[tool]
                    cwd = warm_roots[tool] / "workspace"
                result = runner.run([str(paths[tool]), *args], env, cwd, cpu)
                stdout = result["stdout"]
                stderr = result["stderr"]
                exp = expected[tool]
                stdout_sha = sha256_bytes(stdout)
                stderr_sha = sha256_bytes(stderr)
                sample = {
                    "wall_ms": round(result["wall_ms"], 4),
                    "maxrss_kb": result["maxrss_kb"],
                    "cpu_ms": (round(result["cpu_ms"], 4)
                               if result["cpu_ms"] is not None else None),
                    "exit_code": result["exit_code"],
                    "stdout_sha256": stdout_sha,
                    "stderr_sha256": stderr_sha,
                    "stdout_bytes": len(stdout),
                    "stderr_bytes": len(stderr),
                }
                sample["output_matches_preflight"] = (
                    result["exit_code"] == exp["exit_code"]
                    and stdout_sha == exp["stdout_sha256"]
                    and stderr_sha == exp["stderr_sha256"]
                )
                if not sample["output_matches_preflight"]:
                    sample["error"] = "stdout/stderr/exit mismatch vs preflight"
            except subprocess.TimeoutExpired:
                sample = {"error": f"timeout after {RETURN_CODE_TIMEOUT}s"}
            except Exception as error:  # noqa: BLE001
                sample = {"error": clean_text(
                    f"{type(error).__name__}: {error}",
                    [(paths[tool], f"<{tool}-binary>")])}
            finally:
                if root is not None:
                    shutil.rmtree(root, ignore_errors=True)
            sample.setdefault("error", None)
            samples[tool].append(sample)
    return samples, order_meta


def cli_availability(tool, samples, expected, binary_info):
    if not binary_info.get("available"):
        return {"available": False, "reason": binary_info.get("reason", "unavailable")}
    if not expected or not expected.get("available"):
        return {
            "available": False,
            "reason": (expected or {}).get("reason", "preflight unavailable"),
            "valid_runs": 0,
            "total_runs": len(samples or []),
        }
    smp = samples or []
    valid = [s for s in smp
             if isinstance(s, dict) and not s.get("error")
             and isinstance(s.get("wall_ms"), (int, float))]
    if valid:
        return {"available": True, "valid_runs": len(valid),
                "total_runs": len(smp)}
    reason = next((s.get("error") for s in smp
                   if isinstance(s, dict) and s.get("error")),
                  "no valid samples")
    return {"available": False, "valid_runs": 0, "total_runs": len(smp),
            "reason": reason}


def output_verification(expected_map, samples):
    out = {}
    for tool in TOOLS:
        exp = expected_map.get(tool) or {}
        smp = [s for s in (samples.get(tool) or []) if isinstance(s, dict)]
        valid = [s for s in smp if not s.get("error")]
        stdout_hashes = sorted({s.get("stdout_sha256") for s in valid
                                if s.get("stdout_sha256")})
        stderr_hashes = sorted({s.get("stderr_sha256") for s in valid
                                if s.get("stderr_sha256")})
        entry = {
            "preflight_available": bool(exp.get("available")),
            "expected_stdout_sha256": exp.get("stdout_sha256") if exp.get("available") else None,
            "expected_stderr_sha256": exp.get("stderr_sha256") if exp.get("available") else None,
            "expected_exit_code": exp.get("exit_code") if exp.get("available") else None,
            "observed_stdout_sha256": (stdout_hashes[0] if len(stdout_hashes) == 1
                                       else stdout_hashes or None),
            "observed_stderr_sha256": (stderr_hashes[0] if len(stderr_hashes) == 1
                                       else stderr_hashes or None),
            "stdout_hash_stable": bool(valid) and len(stdout_hashes) == 1,
            "stderr_hash_stable": bool(valid) and len(stderr_hashes) == 1,
            "separate_stdout_and_stderr": True,
            "valid_runs": len(valid),
            "invalid_runs": len(smp) - len(valid),
            "all_valid_reps_match_preflight": bool(valid) and all(
                s.get("output_matches_preflight") for s in valid),
        }
        out[tool] = entry
    return out


def build_cli_metric(metric_name, samples, expected, binaries, field,
                     unit, lower_is_better, order_meta, extra=None):
    summaries = {tool: summarize_field(samples.get(tool), field)
                 for tool in TOOLS}
    availability = {
        tool: cli_availability(tool, samples.get(tool),
                               expected.get(tool), binaries[tool])
        for tool in TOOLS
    }
    meta = {
        "output_verification": output_verification(expected, samples),
        "order": order_meta,
    }
    if extra:
        meta.update(extra)
    return make_metric(unit, lower_is_better, summaries, samples=samples,
                       availability=availability, extra=meta)


def read_vmrss_kib(pid):
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def child_pids(pid):
    try:
        text = Path(f"/proc/{pid}/task/{pid}/children").read_text(encoding="utf-8")
    except OSError:
        return []
    result = []
    for token in text.split():
        try:
            result.append(int(token))
        except ValueError:
            pass
    return result


def tree_rss_kib(root_pid):
    total = 0
    seen = set()
    stack = [root_pid]
    count = 0
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        rss = read_vmrss_kib(pid)
        if rss is not None:
            total += rss
            count += 1
        stack.extend(child_pids(pid))
    return total, count


class PtyApp:
    """Minimal PTY driver that pins the child and answers terminal queries."""

    def __init__(self, argv, cwd, env, cpu, cols=COLS, rows=ROWS):
        self.argv = [str(arg) for arg in argv]
        self.start = time.perf_counter()
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                if cpu is not None:
                    try:
                        os.sched_setaffinity(0, {cpu})
                    except OSError:
                        pass
                os.chdir(str(cwd))
                os.execve(self.argv[0], self.argv, env)
            except BaseException:  # noqa: BLE001 - child must not return
                os._exit(127)
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass
        os.set_blocking(self.fd, False)
        self.status = None
        self.eof = False
        self.out = bytearray()

    def _reap(self):
        if self.status is not None:
            return
        try:
            done, status = os.waitpid(self.pid, os.WNOHANG)
        except (ChildProcessError, OSError):
            return
        if done:
            self.status = os.waitstatus_to_exitcode(status)

    def read_once(self, block=0.0):
        if self.eof:
            return b""
        try:
            ready = select.select([self.fd], [], [], block)[0]
        except (OSError, ValueError):
            self.eof = True
            self._reap()
            return b""
        if not ready:
            return b""
        try:
            data = os.read(self.fd, 65536)
        except (BlockingIOError, InterruptedError):
            return b""
        except OSError:
            self.eof = True
            self._reap()
            return b""
        if not data:
            self.eof = True
            self._reap()
            return b""
        if len(self.out) < TUI_CAPTURE_LIMIT:
            self.out.extend(data[:max(0, TUI_CAPTURE_LIMIT - len(self.out))])
        respond_to_queries(self.fd, data)
        return data

    def exited(self):
        self._reap()
        return self.status is not None

    def wait_first_frame(self, timeout, marker):
        deadline = self.start + timeout
        first_output = None
        first_visible = None
        first_frame = None
        while time.perf_counter() < deadline:
            data = self.read_once(0.005)
            elapsed = (time.perf_counter() - self.start) * 1000.0
            if data:
                if first_output is None:
                    first_output = elapsed
                stripped = ANSI_RE.sub(b"", bytes(self.out))
                if first_visible is None and any(
                        0x21 <= byte <= 0x7E or byte >= 0x80 for byte in stripped):
                    first_visible = elapsed
                if marker.search(stripped):
                    first_frame = elapsed
                    break
            elif self.exited() or self.eof:
                # One last drain attempt after EOF/exit.
                final = self.read_once(0.0)
                if final:
                    stripped = ANSI_RE.sub(b"", bytes(self.out))
                    if marker.search(stripped):
                        first_frame = (time.perf_counter() - self.start) * 1000.0
                break
        return {
            "first_frame_ms": (round(first_frame, 4) if first_frame is not None else None),
            "first_output_ms": (round(first_output, 4) if first_output is not None else None),
            "first_visible_ms": (round(first_visible, 4) if first_visible is not None else None),
            "exit_code": self.status,
            "marker_found": first_frame is not None,
        }

    def settle_idle(self, seconds):
        deadline = time.perf_counter() + seconds
        while time.perf_counter() < deadline:
            remaining = max(0.0, deadline - time.perf_counter())
            self.read_once(min(0.01, remaining))
            if self.exited() or self.eof:
                break

    def idle_rss(self):
        main_rss = read_vmrss_kib(self.pid)
        total, count = tree_rss_kib(self.pid)
        return {
            "idle_rss_kib": total if total > 0 else main_rss,
            "idle_main_rss_kib": main_rss,
            "idle_tree_processes": count,
            "idle_exited": self.status is not None,
        }

    def close(self):
        if self.status is None:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except OSError:
                try:
                    os.kill(self.pid, signal.SIGKILL)
                except OSError:
                    pass
        if self.status is None:
            try:
                _, status = os.waitpid(self.pid, 0)
                self.status = os.waitstatus_to_exitcode(status)
            except (ChildProcessError, OSError):
                pass
        try:
            os.close(self.fd)
        except OSError:
            pass


def run_tui_once(tool, path, tui_args, marker, cpu, idle_seconds,
                 first_frame_timeout, sanitize):
    root = make_profile(f"tui-{tool}")
    app = None
    sample = {
        "error": None,
        "first_output_ms": None,
        "first_frame_ms": None,
        "first_visible_ms": None,
        "marker_found": False,
        "exit_code": None,
        "idle_rss_kib": None,
        "idle_main_rss_kib": None,
        "idle_tree_processes": None,
        "idle_error": None,
    }
    try:
        env = make_env(tool, root, "xterm-256color")
        cwd = root / "workspace"
        app = PtyApp([str(path), *tui_args], cwd, env, cpu)
        frame = app.wait_first_frame(first_frame_timeout, marker)
        sample.update(frame)
        if frame["first_frame_ms"] is None:
            reason = (
                f"first-frame marker {marker.pattern.decode('utf-8', 'replace')!r} "
                f"not observed within {first_frame_timeout:.1f}s"
            )
            if frame["exit_code"] is not None:
                reason += f" (exited with code {frame['exit_code']})"
            sample["error"] = reason
            return sample
        app.settle_idle(idle_seconds)
        rss = app.idle_rss()
        sample.update(rss)
        if rss["idle_exited"] or rss["idle_main_rss_kib"] is None:
            sample["idle_error"] = (
                "process exited or VmRSS unreadable before idle sample"
            )
        sample["exit_code"] = app.status
    except Exception as error:  # noqa: BLE001
        sample["error"] = sanitize(f"{type(error).__name__}: {error}")
    finally:
        if app is not None:
            app.close()
        shutil.rmtree(root, ignore_errors=True)
    return sample


def tui_availability(tool, samples, preflight, binary_info, skip_tui,
                     field):
    if not binary_info.get("available"):
        return {"available": False,
                "reason": binary_info.get("reason", "unavailable")}
    if skip_tui:
        return {"available": False, "reason": "skipped by --skip-tui"}
    pre = (preflight or {}).get(tool)
    if pre is None or pre.get("error") or pre.get("first_frame_ms") is None:
        reason = (pre or {}).get("error") or "TUI preflight failed"
        return {"available": False, "reason": f"TUI preflight failed: {reason}"}
    smp = samples or []
    valid = [s for s in smp
             if isinstance(s, dict) and not s.get("error")
             and isinstance(s.get(field), (int, float))]
    if valid:
        return {"available": True, "valid_runs": len(valid),
                "total_runs": len(smp)}
    reason = next((
        s.get("idle_error") or s.get("error") for s in smp
        if isinstance(s, dict) and (s.get("idle_error") or s.get("error"))
    ), "no valid samples")
    return {"available": False, "valid_runs": 0, "total_runs": len(smp),
            "reason": reason}


def build_tui_metric(metric_name, samples, preflight, binaries, skip_tui,
                     field, unit, lower_is_better, order_meta, markers):
    summaries = {tool: summarize_field(samples.get(tool), field)
                 for tool in TOOLS}
    availability = {
        tool: tui_availability(tool, samples.get(tool), preflight,
                               binaries[tool], skip_tui, field)
        for tool in TOOLS
    }
    extra = {
        "preflight": {tool: preflight.get(tool) for tool in TOOLS},
        "order": order_meta,
        "markers": {tool: markers[tool].pattern.decode("utf-8", "replace")
                    for tool in TOOLS},
    }
    return make_metric(unit, lower_is_better, summaries, samples=samples,
                       availability=availability, extra=extra)


def host_metadata(cpu_pin, runner_info):
    cpu_model = "unknown"
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.lower().startswith("model name"):
                    cpu_model = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    try:
        available_cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        available_cpus = None
    return {
        "platform": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "hostname": platform.node(),
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count(),
        "available_cpus": available_cpus,
        "cpu_pin": cpu_pin,
        "python": platform.python_version(),
        "page_cache": "warm (never dropped)",
        "network": (
            "models/network disabled via dead-port HTTP(S) proxy tripwire; "
            "loopback mock provider allowed via NO_PROXY for agent metrics"
        ),
        "child_timezone": "UTC",
        "runner": runner_info,
    }


def format_value(value, unit):
    if value is None:
        return "n/a"
    if unit in ("bytes", "KiB"):
        return f"{value:,.0f}"
    return f"{value:.3f}"


def print_summary(report):
    print(f"reference vs HarneSSS — reps={report['config']['reps']} "
          f"quick={report['config']['quick']} seed={report['config']['seed']}")
    header = f"{'metric':<26} {'harness':>13} {'reference':>13} {'reference/harness':>13}"
    print(header)
    print("-" * len(header))
    for name, metric in report["metrics"].items():
        unit = metric.get("unit", "")
        summary = metric.get("summary", {})
        h_med = (summary.get("harness") or {}).get("median")
        t_med = (summary.get("reference") or {}).get("median")
        ratio = metric.get("ratio_reference_over_harness")
        ratio_text = f"{ratio:.3f}" if isinstance(ratio, (int, float)) else "n/a"
        print(f"{name:<26} {format_value(h_med, unit):>13} "
              f"{format_value(t_med, unit):>13} {ratio_text:>13}")
    sandbox_metric = report["metrics"].get("sandbox_shell_ms") or {}
    overhead = sandbox_metric.get("sandbox_overhead") or {}
    for tool in TOOLS:
        detail = overhead.get(tool)
        if detail:
            print(f"sandbox overhead {tool}: on-off median="
                  f"{format_value(detail.get('delta_median_ms'), 'ms')} ms "
                  f"ratio={detail.get('ratio_median_on_over_off')}")
    each_metric = report["metrics"].get("each_fleet_ms") or {}
    peak = each_metric.get("peak_rss_kib") or {}
    if isinstance(peak.get("harness"), dict) or isinstance(peak.get("reference"), dict):
        h_peak = (peak.get("harness") or {}).get("median")
        t_peak = (peak.get("reference") or {}).get("median")
        print(f"each fleet peak RSS KiB: harness={format_value(h_peak, 'KiB')} "
              f"reference={format_value(t_peak, 'KiB')}")
    for tool in TOOLS:
        binary = report["binaries"][tool]
        if binary.get("available"):
            print(f"binary {tool}: version={binary.get('version_text', '')!r} "
                  f"size={binary['size_bytes']} sha256={binary['sha256']}")
        else:
            print(f"binary {tool}: unavailable ({binary.get('reason')})")

    unavailable = []
    for name, metric in report["metrics"].items():
        avail = metric.get("availability") or {}
        for tool in TOOLS:
            info = avail.get(tool)
            if info is not None and not info.get("available"):
                unavailable.append(f"{name}/{tool}: {info.get('reason')}")
    if report.get("notes"):
        for note in report["notes"]:
            print(f"note: {note}")
    if unavailable:
        print("unavailable:")
        for line in unavailable:
            print(f"  - {line}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", default=os.environ.get("HARNESS_BIN", DEFAULT_HARNESS),
                        help="HarneSSS binary (default: %(default)s)")
    parser.add_argument("--reference", default=os.environ.get("REFERENCE_BIN", DEFAULT_REFERENCE),
                        help="reference binary (default: %(default)s)")
    parser.add_argument("--json-out", default=DEFAULT_JSON_OUT,
                        help="Output JSON path (default: %(default)s)")
    parser.add_argument("--reps", type=int, default=None,
                        help=f"repetitions per metric (default: {DEFAULT_REPS}; "
                             f"{QUICK_REPS} with --quick)")
    parser.add_argument("--quick", action="store_true",
                        help=f"short benchmark: {QUICK_REPS} reps unless --reps "
                             f"given, idle {QUICK_IDLE_SECONDS}s")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED,
                        help="deterministic shuffle seed (default: %(default)s)")
    parser.add_argument("--idle-seconds", type=float, default=None,
                        help="TUI idle wait before RSS sample")
    parser.add_argument("--first-frame-timeout", type=float, default=None,
                        help="seconds to wait for TUI first-frame marker")
    parser.add_argument("--skip-tui", action="store_true",
                        help="skip PTY TUI measurements")
    parser.add_argument("--agent-reps", type=int, default=None,
                        help="repetitions for agent-backed loopback metrics "
                             "(default: same as --reps)")
    parser.add_argument("--skip-agent", action="store_true",
                        help="skip agent-backed loopback metrics")
    parser.add_argument("--harness-tui-marker", default=DEFAULT_HARNESS_MARKER,
                        help="regex marker for HarneSSS TUI first frame")
    parser.add_argument("--reference-tui-marker", default=DEFAULT_REFERENCE_MARKER,
                        help="regex marker for reference TUI first frame")
    args = parser.parse_args(argv)

    reps = args.reps if args.reps is not None else (QUICK_REPS if args.quick else DEFAULT_REPS)
    if reps < 1:
        parser.error("--reps must be >= 1")
    agent_reps = args.agent_reps if args.agent_reps is not None else reps
    if agent_reps < 1:
        parser.error("--agent-reps must be >= 1")
    idle_seconds = (args.idle_seconds if args.idle_seconds is not None
                    else (QUICK_IDLE_SECONDS if args.quick else DEFAULT_IDLE_SECONDS))
    first_frame_timeout = (args.first_frame_timeout if args.first_frame_timeout is not None
                           else (QUICK_FIRST_FRAME_TIMEOUT if args.quick
                                 else DEFAULT_FIRST_FRAME_TIMEOUT))

    paths = {
        "harness": Path(args.harness).expanduser().resolve(),
        "reference": Path(args.reference).expanduser().resolve(),
    }
    sanitize = make_sanitizer(paths)
    work_root = Path(tempfile.mkdtemp(prefix="reference-vs-harness-", dir="/tmp"))
    profiles = {}
    warm_envs = {}
    notes = []
    mock_server = None
    try:
        runner = Runner(work_root, sanitize)
        if runner.mode != "compiled-c":
            notes.append(f"runner fallback active: {runner.mode}")

        cpu = choose_cpu()
        binaries = {}
        active = []
        for tool in TOOLS:
            info = inspect_binary(paths[tool])
            info["label"] = tool
            binaries[tool] = info
            if info["available"]:
                active.append(tool)
                root = make_profile(f"{tool}-warm")
                profiles[tool] = root
                warm_envs[tool] = make_env(tool, root, "dumb")
            else:
                binaries[tool]["version_text"] = None

        version_expected = {}
        help_expected = {}
        for tool in active:
            warm_env = warm_envs[tool]
            cwd = profiles[tool] / "workspace"
            version_expected[tool] = preflight_cli(
                tool, paths[tool], ["--version"], warm_env, cwd, runner, cpu)
            help_expected[tool] = preflight_cli(
                tool, paths[tool], ["--help"], warm_env, cwd, runner, cpu)
            ve = version_expected[tool]
            he = help_expected[tool]
            binaries[tool]["version_text"] = (
                ve.get("stdout_text") if ve.get("available") else None)
            binaries[tool]["version_exit_code"] = ve.get("exit_code")
            binaries[tool]["version_stdout_sha256"] = ve.get("stdout_sha256")
            binaries[tool]["help_exit_code"] = he.get("exit_code")
            binaries[tool]["help_stdout_sha256"] = he.get("stdout_sha256")

        metrics = {}

        # 1. Binary size / hashes.
        size_summaries = {}
        size_availability = {}
        for tool in TOOLS:
            info = binaries[tool]
            if info.get("available"):
                size_summaries[tool] = summarize([info["size_bytes"]])
                size_availability[tool] = {"available": True}
            else:
                size_summaries[tool] = None
                size_availability[tool] = {
                    "available": False,
                    "reason": info.get("reason", "unavailable")}
        metrics["binary_size_bytes"] = make_metric(
            "bytes", True, size_summaries, availability=size_availability,
            extra={"sha256": {tool: binaries[tool].get("sha256")
                              for tool in TOOLS}})

        # 2. Warm --version / --help and startup RSS from the same warm version runs.
        version_samples, version_order = collect_cli_samples(
            "version_warm", ["--version"], paths, warm_envs, profiles,
            version_expected, runner, cpu, reps, args.seed, fresh=False)
        metrics["version_warm_ms"] = build_cli_metric(
            "version_warm_ms", version_samples, version_expected, binaries,
            field="wall_ms", unit="ms", lower_is_better=True,
            order_meta=version_order)

        # 3. Startup peak RSS from warm --version child ru_maxrss.
        rss_summaries = {tool: summarize_field(version_samples.get(tool), "maxrss_kb")
                         for tool in TOOLS}
        rss_availability = {}
        for tool in TOOLS:
            base = cli_availability(tool, version_samples.get(tool),
                                    version_expected.get(tool), binaries[tool])
            if base.get("available"):
                valid_rss = [s.get("maxrss_kb") for s in version_samples.get(tool, [])
                             if isinstance(s, dict) and not s.get("error")
                             and isinstance(s.get("maxrss_kb"), (int, float))]
                if valid_rss:
                    base = {"available": True, "valid_runs": len(valid_rss),
                            "total_runs": len(version_samples.get(tool, []))}
                else:
                    base = {"available": False,
                            "reason": "child maxrss unavailable from runner mode"}
            rss_availability[tool] = base
        metrics["startup_peak_rss_kib"] = make_metric(
            "KiB", True, rss_summaries, availability=rss_availability,
            extra={
                "source_runs": "version_warm_ms",
                "output_verification": output_verification(version_expected, version_samples),
                "order": version_order,
            })

        help_samples, help_order = collect_cli_samples(
            "help_warm", ["--help"], paths, warm_envs, profiles,
            help_expected, runner, cpu, reps, args.seed, fresh=False)
        metrics["help_warm_ms"] = build_cli_metric(
            "help_warm_ms", help_samples, help_expected, binaries,
            field="wall_ms", unit="ms", lower_is_better=True,
            order_meta=help_order)

        # 4. Fresh-HOME --version (new HOME/XDG each rep, warm page cache).
        fresh_samples, fresh_order = collect_cli_samples(
            "version_fresh_home", ["--version"], paths, warm_envs, profiles,
            version_expected, runner, cpu, reps, args.seed, fresh=True)
        metrics["version_fresh_home_ms"] = build_cli_metric(
            "version_fresh_home_ms", fresh_samples, version_expected, binaries,
            field="wall_ms", unit="ms", lower_is_better=True,
            order_meta=fresh_order,
            extra={"fresh_home_per_rep": True,
                   "page_cache": "warm (never dropped)"})

        # 5. TUI first frame and idle RSS via PTY, fresh HOME per rep.
        markers = {
            "harness": re.compile(args.harness_tui_marker.encode("utf-8")),
            "reference": re.compile(args.reference_tui_marker.encode("utf-8")),
        }
        tui_args = {"harness": HARNESS_TUI_ARGS, "reference": REFERENCE_TUI_ARGS}
        tui_preflight = {}
        tui_ok = {}
        if not args.skip_tui:
            for tool in active:
                sample = run_tui_once(
                    tool, paths[tool], tui_args[tool], markers[tool], cpu,
                    min(0.2, idle_seconds), first_frame_timeout, sanitize)
                tui_preflight[tool] = sample
                tui_ok[tool] = (sample.get("error") is None
                                and sample.get("first_frame_ms") is not None)
        else:
            for tool in TOOLS:
                tui_preflight[tool] = {"error": "skipped by --skip-tui",
                                       "first_frame_ms": None}
                tui_ok[tool] = False

        tui_samples = {tool: [] for tool in TOOLS}
        tui_order = {"mode": "skipped by --skip-tui"} if args.skip_tui else None
        eligible_tui = [tool for tool in active if tui_ok.get(tool)]
        if not args.skip_tui and eligible_tui:
            orders, tui_order = make_orders(
                eligible_tui, reps, args.seed, "tui_combined")
            for order in orders:
                for tool in order:
                    sample = run_tui_once(
                        tool, paths[tool], tui_args[tool], markers[tool], cpu,
                        idle_seconds, first_frame_timeout, sanitize)
                    # Drop preflight-only keys from timed samples.
                    sample.pop("first_visible_ms", None)
                    sample.pop("idle_tree_processes", None)
                    tui_samples[tool].append(sample)
        elif not args.skip_tui:
            tui_order = {"mode": "no tool passed TUI preflight"}

        for metric_name, field, unit in (
            ("tui_first_frame_ms", "first_frame_ms", "ms"),
            ("tui_idle_rss_kib", "idle_rss_kib", "KiB"),
            ("tui_idle_main_rss_kib", "idle_main_rss_kib", "KiB"),
        ):
            metrics[metric_name] = build_tui_metric(
                metric_name, tui_samples, tui_preflight, binaries,
                args.skip_tui, field, unit, lower_is_better=True,
                order_meta=tui_order or {}, markers=markers)

        # 6-8. Agent-backed loopback measurements via bench/mock_provider.py.
        mock_info = {
            "server": "bench/mock_provider.py",
            "bind": "127.0.0.1",
            "transport": "loopback HTTP/SSE (OpenAI chat completions)",
            "network_guard": "NO_PROXY allows loopback; dead-port proxy tripwire blocks other hosts",
        }
        mock_base_url = None
        mock_start_error = None
        if not args.skip_agent and active:
            try:
                mock_server = MockProviderServer()
                mock_server.start_background()
                mock_base_url = mock_server.base_url
                mock_info["port"] = int(mock_server.server_address[1])
            except Exception as error:  # noqa: BLE001
                mock_start_error = sanitize(
                    f"mock provider start failed: {type(error).__name__}: {error}")
                if mock_server is not None:
                    try:
                        mock_server.stop_background()
                    except Exception:  # noqa: BLE001
                        pass
                    mock_server = None
        if args.skip_agent:
            agent_skip_reason = "skipped by --skip-agent"
        elif mock_start_error:
            agent_skip_reason = mock_start_error
        elif not active:
            agent_skip_reason = "no available binaries"
        else:
            agent_skip_reason = None

        # 6. One headless model-backed ask turn.
        agent_turn_pre = {}
        agent_turn_samples = {tool: [] for tool in TOOLS}
        agent_turn_order = {"mode": agent_skip_reason or "not run"}
        if not agent_skip_reason:
            for tool in active:
                agent_turn_pre[tool] = run_agent_once(
                    tool, paths[tool], "agent_turn", mock_base_url, runner,
                    mock_server, sanitize, sandbox_level="off",
                    timeout=AGENT_TURN_TIMEOUT)
            eligible = [tool for tool in active
                        if not (agent_turn_pre.get(tool) or {}).get("error")]
            if eligible:
                orders, agent_turn_order = make_orders(
                    eligible, agent_reps, args.seed, "agent_turn")
                for order in orders:
                    for tool in order:
                        agent_turn_samples[tool].append(run_agent_once(
                            tool, paths[tool], "agent_turn", mock_base_url,
                            runner, mock_server, sanitize, sandbox_level="off",
                            timeout=AGENT_TURN_TIMEOUT))
            else:
                agent_turn_order = {"mode": "no tool passed agent_turn preflight"}
        agent_turn_summaries = {
            tool: summarize_field(agent_turn_samples.get(tool), "wall_ms")
            for tool in TOOLS}
        agent_turn_availability = {
            tool: model_availability(
                tool, agent_turn_samples.get(tool),
                agent_turn_pre.get(tool), binaries[tool],
                agent_skip_reason if tool in active else None)
            for tool in TOOLS}
        metrics["agent_turn_ms"] = make_metric(
            "ms", True, agent_turn_summaries, samples=agent_turn_samples,
            availability=agent_turn_availability,
            extra={
                "expected_final_text": AGENT_TURN_EXPECTED,
                "preflight": {tool: preflight_brief(agent_turn_pre.get(tool))
                              for tool in TOOLS},
                "output_verification": {
                    tool: verification_summary(agent_turn_samples.get(tool))
                    for tool in TOOLS},
                "order": agent_turn_order,
                "mock_provider": mock_info,
            })

        # 7. Concurrent 8-item each fleet through the loopback mock provider.
        each_pre = {}
        each_samples = {tool: [] for tool in TOOLS}
        each_order = {"mode": agent_skip_reason or "not run"}
        if not agent_skip_reason:
            for tool in active:
                each_pre[tool] = run_agent_once(
                    tool, paths[tool], "each_fleet", mock_base_url, runner,
                    mock_server, sanitize, sandbox_level="off",
                    timeout=EACH_TIMEOUT)
            eligible = [tool for tool in active
                        if not (each_pre.get(tool) or {}).get("error")]
            if eligible:
                orders, each_order = make_orders(
                    eligible, agent_reps, args.seed, "each_fleet")
                for order in orders:
                    for tool in order:
                        each_samples[tool].append(run_agent_once(
                            tool, paths[tool], "each_fleet", mock_base_url,
                            runner, mock_server, sanitize, sandbox_level="off",
                            timeout=EACH_TIMEOUT))
            else:
                each_order = {"mode": "no tool passed each_fleet preflight"}
        each_summaries = {
            tool: summarize_field(each_samples.get(tool), "wall_ms")
            for tool in TOOLS}
        each_rss_summaries = {
            tool: summarize_field(each_samples.get(tool), "maxrss_kb")
            for tool in TOOLS}
        each_availability = {
            tool: model_availability(
                tool, each_samples.get(tool), each_pre.get(tool),
                binaries[tool],
                agent_skip_reason if tool in active else None)
            for tool in TOOLS}
        metrics["each_fleet_ms"] = make_metric(
            "ms", True, each_summaries, samples=each_samples,
            availability=each_availability,
            extra={
                "jobs": FLEET_JOBS,
                "items": list(FLEET_ITEMS),
                "prompt": FLEET_PROMPT,
                "expected_result_rows": len(FLEET_ITEMS),
                "peak_rss_kib": {tool: each_rss_summaries.get(tool)
                                 for tool in TOOLS},
                "peak_rss_methodology": (
                    "child ru_maxrss captured by bench/runner.c wait4; includes "
                    "descendants the child waited for, excludes detached processes"
                ),
                "preflight": {tool: preflight_brief(each_pre.get(tool))
                              for tool in TOOLS},
                "output_verification": {
                    tool: verification_summary(each_samples.get(tool))
                    for tool in TOOLS},
                "order": each_order,
                "mock_provider": mock_info,
            })

        # 8. Sandbox shell latency: HarneSSS sandbox on/off and reference config sandbox on/off.
        sandbox_pre = {}
        sandbox_samples = {
            tool: {level: [] for level in FLEET_SANDBOX_LEVELS}
            for tool in TOOLS}
        sandbox_order = {"mode": agent_skip_reason or "not run"}
        if not agent_skip_reason:
            eligible_conditions = []
            for tool in active:
                for level in FLEET_SANDBOX_LEVELS:
                    sample = run_agent_once(
                        tool, paths[tool], "shell_probe", mock_base_url,
                        runner, mock_server, sanitize, sandbox_level=level,
                        timeout=SANDBOX_TIMEOUT, check_probe_file=True)
                    sandbox_pre[(tool, level)] = sample
                    if not sample.get("error"):
                        eligible_conditions.append((tool, level))
            if eligible_conditions:
                orders, sandbox_order = make_orders(
                    eligible_conditions, agent_reps, args.seed,
                    "sandbox_shell")
                for order in orders:
                    for tool, level in order:
                        sandbox_samples[tool][level].append(run_agent_once(
                            tool, paths[tool], "shell_probe", mock_base_url,
                            runner, mock_server, sanitize, sandbox_level=level,
                            timeout=SANDBOX_TIMEOUT, check_probe_file=True))
            else:
                sandbox_order = {
                    "mode": "no condition passed sandbox_shell preflight"}
        sandbox_on_summaries = {
            tool: summarize_field(sandbox_samples[tool]["on"], "wall_ms")
            for tool in TOOLS}
        sandbox_off_summaries = {
            tool: summarize_field(sandbox_samples[tool]["off"], "wall_ms")
            for tool in TOOLS}
        sandbox_availability = {}
        for tool in TOOLS:
            condition_avail = {}
            for level in FLEET_SANDBOX_LEVELS:
                condition_avail[level] = model_availability(
                    tool, sandbox_samples[tool][level],
                    sandbox_pre.get((tool, level)), binaries[tool],
                    agent_skip_reason if tool in active else None)
            if agent_skip_reason and tool in active:
                entry = {
                    "available": False,
                    "reason": agent_skip_reason,
                    "valid_runs": 0,
                    "total_runs": 0,
                    "conditions": condition_avail,
                }
            elif not binaries[tool].get("available"):
                entry = {
                    "available": False,
                    "reason": binaries[tool].get("reason", "unavailable"),
                    "valid_runs": 0,
                    "total_runs": 0,
                    "conditions": condition_avail,
                }
            elif (condition_avail["on"].get("available")
                  and condition_avail["off"].get("available")):
                entry = {
                    "available": True,
                    "valid_runs": (
                        condition_avail["on"].get("valid_runs", 0)
                        + condition_avail["off"].get("valid_runs", 0)),
                    "total_runs": (
                        condition_avail["on"].get("total_runs", 0)
                        + condition_avail["off"].get("total_runs", 0)),
                    "conditions": condition_avail,
                }
            else:
                reasons = []
                for level in FLEET_SANDBOX_LEVELS:
                    info = condition_avail[level]
                    if not info.get("available"):
                        reasons.append(f"{level}: {info.get('reason')}")
                entry = {
                    "available": False,
                    "reason": "; ".join(reasons) or "condition unavailable",
                    "valid_runs": (
                        condition_avail["on"].get("valid_runs", 0)
                        + condition_avail["off"].get("valid_runs", 0)),
                    "total_runs": (
                        condition_avail["on"].get("total_runs", 0)
                        + condition_avail["off"].get("total_runs", 0)),
                    "conditions": condition_avail,
                }
            sandbox_availability[tool] = entry
        sandbox_conditions = {}
        for tool in TOOLS:
            sandbox_conditions[tool] = {}
            for level in FLEET_SANDBOX_LEVELS:
                sandbox_conditions[tool][level] = {
                    "summary": summarize_field(
                        sandbox_samples[tool][level], "wall_ms"),
                    "samples": sandbox_samples[tool][level],
                    "verification": verification_summary(
                        sandbox_samples[tool][level]),
                    "preflight": preflight_brief(
                        sandbox_pre.get((tool, level))),
                }
        sandbox_on_samples = {
            tool: sandbox_samples[tool]["on"] for tool in TOOLS}
        metrics["sandbox_shell_ms"] = make_metric(
            "ms", True, sandbox_on_summaries, samples=sandbox_on_samples,
            availability=sandbox_availability,
            extra={
                "summary_condition": "on",
                "levels": list(FLEET_SANDBOX_LEVELS),
                "tool_call": {"harness": "bshell", "reference": "bash"},
                "probe_command": MOCK_SHELL_COMMAND,
                "probe_file": "probe.txt",
                "probe_file_expected": "probe\n",
                "probe_final_text": MOCK_PROBE_FINAL,
                "conditions": sandbox_conditions,
                "off_summary": {tool: sandbox_off_summaries.get(tool)
                                for tool in TOOLS},
                "sandbox_overhead": {
                    tool: sandbox_overhead(
                        sandbox_on_summaries.get(tool),
                        sandbox_off_summaries.get(tool))
                    for tool in TOOLS},
                "output_verification": {
                    tool: {
                        level: verification_summary(
                            sandbox_samples[tool][level])
                        for level in FLEET_SANDBOX_LEVELS
                    }
                    for tool in TOOLS},
                "order": sandbox_order,
                "mock_provider": mock_info,
            })

        report = {
            "schema_version": 1,
            "tool": "bench/compare_reference.py",
            "generated_at_utc": datetime.datetime.now(
                datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "environment": host_metadata(cpu, runner.info()),
            "config": {
                "reps": reps,
                "agent_reps": agent_reps,
                "quick": bool(args.quick),
                "seed": args.seed,
                "idle_seconds": idle_seconds,
                "first_frame_timeout_s": first_frame_timeout,
                "harness_tui_args": list(HARNESS_TUI_ARGS),
                "reference_tui_args": list(REFERENCE_TUI_ARGS),
                "tui_markers": {
                    "harness": args.harness_tui_marker,
                    "reference": args.reference_tui_marker,
                },
                "skip_tui": bool(args.skip_tui),
                "skip_agent": bool(args.skip_agent),
                "mock_provider": mock_info,
                "runner_mode": runner.mode,
            },
            "methodology": METHODOLOGY,
            "binaries": binaries,
            "metrics": metrics,
            "notes": notes,
        }

        out_path = Path(args.json_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2).replace(REFERENCE_TOKEN, "reference") + "\n", encoding="utf-8")
        print_summary(report)
        print(f"wrote JSON: {out_path}")
        return 0 if active else 1
    finally:
        if mock_server is not None:
            try:
                mock_server.stop_background()
            except Exception:  # noqa: BLE001
                pass
        for root in profiles.values():
            shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(work_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
