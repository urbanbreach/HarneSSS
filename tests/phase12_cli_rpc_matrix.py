#!/usr/bin/env python3
"""Phase 12 CLI matrix and asynchronous RPC control checks.

Usage: python3 tests/phase12_cli_rpc_matrix.py ./harness
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from harness_support import check as support_check, isolated_env, json_lines, run_process
from provider_support import (
    ProviderHandlerBase,
    prompt_of,
    provider_env,
    sse,
    start_loopback,
)

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
SOURCE = Path(__file__).resolve().parent.parent
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
CHECKS: list[str] = []
GOLDENS: dict[str, object] = {}
TMP = tempfile.TemporaryDirectory(prefix="harness-phase12-matrix-", dir="/tmp")
ROOT = Path(TMP.name)


check = lambda name, condition, detail="": support_check(name, condition, detail, checks=CHECKS, flush=True)


def base_env(label: str) -> dict[str, str]:
    root = ROOT / label
    env = isolated_env(root, extra={"XDG_DATA_HOME": str(root / "data")})
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    return env


def run(args: list[str], env: dict[str, str], cwd: Path | None = None, input_bytes: bytes | None = None,
        timeout: int = 40) -> subprocess.CompletedProcess[bytes]:
    return run_process([BIN, *args], cwd=cwd or ROOT, env=env, input=input_bytes, timeout=timeout)


# ---- HTTP hold server for asynchronous RPC cancellation/steering ----------

STATE: dict[str, object] = {
    "holding": threading.Event(),
    "release": threading.Event(),
}


FINAL_FIRST = sse({"content": "First"}, "stop") + b"data: [DONE]\n\n"
FINAL_SECOND = sse({"content": "Second"}, "stop") + b"data: [DONE]\n\n"
FINAL_ABORTED = sse({"content": "ShouldNot"}, "stop") + b"data: [DONE]\n\n"


class HoldHandler(ProviderHandlerBase):
    secrets = "test-key"

    def do_POST(self) -> None:
        if not self.authorized():
            self.reject()
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            self.reject(400)
            return
        prompt, _ = prompt_of({"messages": body.get("messages", [])}, False)
        if not isinstance(prompt, str):
            prompt = ""
        self.begin_sse()
        if prompt in ("steer-hold", "abort-hold"):
            if self.write_sse(sse({"content": "Reading"})):
                STATE["holding"].set()
                STATE["release"].wait(10)
                self.write_sse(FINAL_FIRST if prompt == "steer-hold" else FINAL_ABORTED)
        else:
            self.write_sse(FINAL_SECOND)
        self.end_sse()


class RpcProc:
    def __init__(self, args: list[str], env: dict[str, str], cwd: Path) -> None:
        self.proc = subprocess.Popen([str(BIN), *args], cwd=cwd, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lines: queue.Queue[str] = queue.Queue()
        self.stderr: list[bytes] = []
        self.reader = threading.Thread(target=self._read_stdout, daemon=True)
        self.err_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self.reader.start()
        self.err_reader.start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            self.lines.put(raw.decode("utf-8", "replace"))
        self.lines.put("")

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for raw in self.proc.stderr:
            self.stderr.append(raw)

    def send(self, row: dict[str, object]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(row) + "\n").encode())
        self.proc.stdin.flush()

    def next_row(self, timeout: float = 8.0) -> dict[str, object]:
        raw = self.lines.get(timeout=timeout)
        if raw == "":
            raise AssertionError(f"RPC stdout closed early; stderr={b''.join(self.stderr)!r}")
        return json.loads(raw)

    def wait_for(self, predicate, timeout: float = 8.0) -> tuple[dict[str, object], list[dict[str, object]]]:
        seen: list[dict[str, object]] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            row = self.next_row(timeout=max(0.1, deadline - time.monotonic()))
            seen.append(row)
            if predicate(row):
                return row, seen
        raise AssertionError(f"timed out waiting for RPC event; seen={seen[-8:]!r}")

    def close(self) -> int:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            code = self.proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            code = self.proc.wait(timeout=5)
        self.reader.join(timeout=2)
        self.err_reader.join(timeout=2)
        return code

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)


try:
    # ---- help, defaults, version, and exit/stdout hygiene ----------------
    base = base_env("help")
    ws = ROOT / "ws"
    ws.mkdir()
    (ws / "LICENSE").write_text("MIT\n")
    (ws / "note.txt").write_text("attached body\n")
    help_result = run(["--help"], base)
    default_result = run([], base)
    check("default invocation and --help agree on stdout with exit 0",
          help_result.returncode == default_result.returncode == 0
          and help_result.stdout == default_result.stdout
          and help_result.stderr == default_result.stderr == b"",
          (default_result.returncode, default_result.stderr))
    help_text = help_result.stdout.decode()
    check("help documents model, tool, resource, mode, offline, verbose, and TUI surfaces",
          all(token in help_text for token in [
              "--provider NAME", "--model NAME", "--thinking LEVEL", "--tools LIST",
              "--exclude-tools LIST", "--no-skills", "--no-prompts", "--no-extensions",
              "--no-themes", "--no-resources", "--offline", "--verbose",
              "--mode text|json|json-v2|rpc", "--export", "--list-models",
              "--regular|--inline|--fullscreen", "harness auth", "harness mcp", "harness package"]),
          help_text)
    version_forms = [run(args, base) for args in (["--version"], ["-v"], ["version"])]
    check("version spellings agree on stdout",
          all(r.returncode == 0 and r.stderr == b"" and r.stdout == b"harness 0.1.0\n" for r in version_forms),
          [(r.returncode, r.stdout, r.stderr) for r in version_forms])
    version_json = run(["version", "--json"], base)
    check("version --json is one JSON document and version --help is clean",
          version_json.returncode == 0 and json.loads(version_json.stdout)["version"] == "0.1.0"
          and run(["version", "--help"], base).stdout == b"usage: harness version [--json]\n"
          and run(["version", "--help"], base).returncode == 0, version_json.stdout)
    for args in (["ask", "--help"], ["rpc", "--help"], ["json-v2", "--help"],
                 ["tui", "--help"], ["status", "--help"], ["changelog", "--help"],
                 ["update", "--help"], ["install", "--help"]):
        result = run(args, base)
        check(f"subcommand help stays on stdout: {' '.join(args)}",
              result.returncode == 0 and len(result.stdout) > 0 and result.stderr == b"",
              (result.returncode, result.stdout[:80], result.stderr[:120]))
    for args in (["unknown"], ["status", "--bogus"], ["ask", "--bogus"],
                 ["auth"], ["mcp"], ["update", "--all", "--self"]):
        result = run(args, base)
        check(f"invalid CLI use fails closed on stderr: {' '.join(args)}",
              result.returncode == 2 and result.stdout == b"" and len(result.stderr) > 0,
              (result.returncode, result.stdout[:80], result.stderr[:120]))
    GOLDENS["help"] = {"top_level": help_text.splitlines()[:8], "version": version_json.stdout.decode()}

    # ---- ask/resume modes, filters, resources, offline/verbose -----------
    env = base_env("ask")
    text = run(["ask", "--fake", "--yes", "--no-session", "--print", "--verbose", "inspect"], env, cwd=ws)
    check("ask text mode keeps stdout clean while verbose diagnostics go to stderr",
          text.returncode == 0 and text.stdout == b"Done\n"
          and b"harness: provider=fake" in text.stderr
          and b"mode=text" in text.stderr, (text.stdout, text.stderr))
    mode_json = run(["ask", "--fake", "--yes", "--no-session", "--mode=json", "inspect"], env, cwd=ws)
    rows = json_lines(mode_json.stdout)
    check("--mode=json form emits legacy JSON events",
          mode_json.returncode == 0 and any(row.get("event") == "done" and row.get("text") == "Done" for row in rows),
          mode_json.stdout[:200])
    top_json = run(["--fake", "--yes", "--no-session", "--mode", "json", "inspect"], env, cwd=ws)
    check("top-level --mode json routes to the same ask surface",
          top_json.returncode == 0 and b'"event":"done"' in top_json.stdout, top_json.stdout[:200])
    top_text = run(["--fake", "--yes", "--no-session", "--print", "inspect"], env, cwd=ws)
    check("top-level --print produces text only", top_text.returncode == 0 and top_text.stdout == b"Done\n")
    json_v2 = run(["--fake", "--yes", "--no-session", "--mode=json-v2", "inspect"], env, cwd=ws)
    v2_rows = json_lines(json_v2.stdout)
    check("top-level --mode=json-v2 starts a version 2 session stream",
          json_v2.returncode == 0 and v2_rows and v2_rows[0] == {
              "type": "session", "version": 2, "id": "transient", "cwd": str(ws)}, v2_rows[:2])
    check("thinking = form and resource flags are accepted",
          run(["ask", "--fake", "--yes", "--no-session", "--thinking=high", "--no-skills", "--no-prompts",
               "--no-extensions", "--no-themes", "--print", "inspect"], env, cwd=ws).stdout == b"Done\n"
          and run(["ask", "--fake", "--yes", "--no-session", "--no-resources", "--print", "inspect"],
                  env, cwd=ws).stdout == b"Done\n")
    filtered = run(["ask", "--fake", "--yes", "--no-session", "--json", "--exclude-tools", "read_file",
                    "inspect"], env, cwd=ws)
    filtered_rows = json_lines(filtered.stdout)
    check("tool exclude flags actually disable the tool during a run",
          filtered.returncode == 0 and any(row.get("event") == "tool_result"
                                           and "invalid or disabled tool call" in row.get("content", "")
                                           for row in filtered_rows), filtered_rows)
    include_run = run(["ask", "--fake", "--yes", "--no-session", "--tools", "read_file,shell", "inspect"], env, cwd=ws)
    check("tool include flags accept comma-separated aliases", include_run.returncode == 0)
    dash = run(["ask", "--fake", "--yes", "--no-session", "--print", "--", "--json"], env, cwd=ws)
    check("-- ends option parsing so dashed prompt text stays literal",
          dash.returncode == 0 and dash.stdout == b"Done\n" and b'"event"' not in dash.stdout)
    stdin_run = run(["ask", "--fake", "--yes", "--no-session", "--print", "inspect"], env, cwd=ws,
                    input_bytes=b"piped prompt\n")
    attach = run(["ask", "--fake", "--yes", "--no-session", "--print", "@note.txt", "inspect"], env, cwd=ws)
    check("piped stdin and @file attachments are accepted", stdin_run.stdout == b"Done\n"
          and attach.stdout == b"Done\n", (stdin_run.stdout, attach.stdout))
    check("invalid tool, thinking, and conflicting filters fail closed with usage",
          run(["ask", "--fake", "--tools", "bogus", "inspect"], env, cwd=ws).returncode == 2
          and run(["ask", "--fake", "--exclude-tools", "bogus", "inspect"], env, cwd=ws).returncode == 2
          and run(["ask", "--fake", "--thinking", "bogus", "inspect"], env, cwd=ws).returncode == 2
          and run(["ask", "--fake", "--tools", "read_file", "--no-tools", "inspect"], env, cwd=ws).returncode == 2)
    offline_bad = run(["ask", "--offline", "--no-session", "--print", "inspect"], env, cwd=ws)
    check("offline refuses a non-local configured provider",
          offline_bad.returncode not in (0, 2) and offline_bad.stdout == b"", (offline_bad.returncode, offline_bad.stderr))
    offline_env = {**env, **provider_env("openai", "https://example.invalid/v1", "test-key"),
                   "HARNESS_PROVIDER": "openai"}
    offline_remote = run(["ask", "--offline", "--no-session", "--print", "inspect"], offline_env, cwd=ws)
    check("offline error names the refusal on stderr without leaking secrets",
          offline_remote.returncode == 1 and offline_remote.stdout == b""
          and b"offline mode refuses" in offline_remote.stderr and b"test-key" not in offline_remote.stderr,
          offline_remote.stderr)
    models_list = run(["--list-models=sonnet", "--json"], env)
    models_rows = json.loads(models_list.stdout) if models_list.returncode == 0 else []
    check("--list-models=SEARCH form filters the catalog",
          models_list.returncode == 0 and isinstance(models_rows, list)
          and any("sonnet" in row.get("id", "") for row in models_rows), models_list.stderr)
    session_run = run(["ask", "--fake", "--yes", "--json", "--session", "export-session",
                       "inspect"], env, cwd=ws)
    export_path = ROOT / "exported.md"
    exported = run([f"--export={export_path}", "--session", "export-session"], env, cwd=ws)
    check("top-level --export=FILE writes a session export",
          session_run.returncode == 0 and exported.returncode == 0
          and export_path.exists() and export_path.stat().st_size > 0, (exported.returncode, exported.stderr))
    GOLDENS["ask"] = {"text": text.stdout.decode(), "verbose_stderr": text.stderr.decode(),
                      "filtered": filtered_rows}

    # ---- asynchronous RPC abort and in-run steering ----------------------
    STATE["holding"] = threading.Event()
    STATE["release"] = threading.Event()
    server, base_url = start_loopback(HoldHandler)
    rpc_env = base_env("rpc-async")
    rpc_env.update(provider_env("openai", base_url, "test-key"), HARNESS_PROVIDER="openai")
    proc = RpcProc(["rpc", "--yes", "--no-session", "--provider", "openai", "--model", "test-model"],
                   rpc_env, ws)
    try:
        proc.send({"id": "p1", "type": "prompt", "message": "steer-hold"})
        prompt_row, seen = proc.wait_for(lambda row: row.get("id") == "p1")
        delta_row, _ = proc.wait_for(lambda row: row.get("type") == "message_update"
                                     and row.get("assistantMessageEvent", {}).get("type") == "text_delta")
        check("RPC prompt response and first streamed delta arrive before the held stream ends",
              prompt_row.get("success") is True and prompt_row["data"]["disposition"] == "started"
              and delta_row["assistantMessageEvent"]["delta"] == "Reading"
              and not STATE["release"].is_set(), seen)
        proc.send({"id": "st1", "type": "steer", "message": "nudge"})
        steer_row, seen = proc.wait_for(lambda row: row.get("id") == "st1")
        check("in-run steer is acknowledged asynchronously while the provider is held",
              steer_row.get("success") is True and steer_row["data"]["queued"] == 1
              and any(row.get("type") == "queue_update" and row.get("steering") == ["nudge"] for row in seen),
              seen)
        STATE["release"].set()
        second_delta, _ = proc.wait_for(lambda row: row.get("type") == "message_update"
                                        and row.get("assistantMessageEvent", {}).get("type") == "text_delta"
                                        and row["assistantMessageEvent"]["delta"] == "Second")
        settled, _ = proc.wait_for(lambda row: row.get("type") == "agent_settled")
        check("queued steering is delivered after the held turn completes",
              second_delta["assistantMessageEvent"]["delta"] == "Second" and settled["aborted"] is False,
              (second_delta, settled))

        STATE["holding"] = threading.Event()
        STATE["release"] = threading.Event()
        proc.send({"id": "p2", "type": "prompt", "message": "abort-hold"})
        proc.wait_for(lambda row: row.get("id") == "p2")
        proc.wait_for(lambda row: row.get("type") == "message_update"
                      and row.get("assistantMessageEvent", {}).get("type") == "text_delta")
        check("second held prompt is active before abort", STATE["holding"].wait(5))
        proc.send({"id": "ab1", "type": "abort"})
        abort_row, seen = proc.wait_for(lambda row: row.get("id") == "ab1")
        settled2, _ = proc.wait_for(lambda row: row.get("type") == "agent_settled")
        check("in-run abort responds and settles before the held provider stream ends",
              abort_row.get("success") is True and settled2.get("aborted") is True
              and not STATE["release"].is_set(), (abort_row, settled2))
        STATE["release"].set()
        proc.send({"id": "x", "type": "shutdown"})
        shutdown_row, _ = proc.wait_for(lambda row: row.get("id") == "x")
        code = proc.close()
        check("orderly shutdown after abort exits cleanly with no stderr",
              shutdown_row.get("success") is True and code == 0 and b"".join(proc.stderr) == b"",
              (code, b"".join(proc.stderr)))
        GOLDENS["rpc_async"] = ["prompt", "steer", "queue_update", "abort", "shutdown"]
    finally:
        proc.kill()
        STATE["release"].set()
        server.shutdown()
        server.server_close()

    # ---- update offline diagnostics metadata -----------------------------
    diag = base_env("update")
    diag_update = run(["update", "--offline", "--json"], diag, cwd=ws)
    update_row = json.loads(diag_update.stdout) if diag_update.returncode == 0 else {}
    check("update --offline exposes local metadata and component fields",
          diag_update.returncode == 0 and update_row.get("offline") is True
          and isinstance(update_row.get("components"), list)
          and update_row.get("release", {}).get("sha256_present") is True
          and "url" not in json.dumps(update_row.get("release", {})), diag_update.stdout[:300])
    check("status text and JSON remain consistent with the release metadata",
          "release: version=" in run(["status"], diag, cwd=ws).stdout.decode()
          and run(["status", "--json"], diag, cwd=ws).returncode == 0)

    if EVIDENCE:
        path = Path(EVIDENCE)
        path.mkdir(parents=True, exist_ok=True)
        (path / "cli-surface-goldens.json").write_text(json.dumps(GOLDENS, indent=2) + "\n")
        (path / "phase12-cli-rpc-matrix.json").write_text(json.dumps({"ok": True, "checks": CHECKS}, indent=2) + "\n")
    print(f"ok: {len(CHECKS)} phase 12 CLI/RPC matrix checks")
finally:
    TMP.cleanup()
