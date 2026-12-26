#!/usr/bin/env python3
"""CLI-level error, truncation, and exit-class semantics checks."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from harness_support import check, clean_environment, json_lines, run_process
from provider_support import (
    ProviderHandlerBase,
    openai_final,
    openai_tool_opening,
    prompt_of,
    provider_env,
    sse,
    start_loopback,
)

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()

FINAL = openai_final("done")

REQUESTS: list[dict] = []
REQUESTS_LOCK = threading.Lock()


class ErrorHandler(ProviderHandlerBase):
    protocol_version = "HTTP/1.1"

    def respond(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        request = self.read_body()
        with REQUESTS_LOCK:
            REQUESTS.append(request)
        prompt, has_tool = prompt_of(request, False)
        if has_tool:
            return self.respond(FINAL)
        if prompt == "malformed":
            return self.respond(b'data: {"choices":\n\n')
        if prompt == "cutoff":
            return self.respond(b"")
        if prompt == "length":
            return self.respond(sse({"content": "partial"}, "length") + b"data: [DONE]\n\n")
        if prompt == "tool-trunc":
            return self.respond(openai_tool_opening("read_file", {"path": "BIG.txt"}, call_id="call_big"))
        if prompt == "permission":
            return self.respond(openai_tool_opening(
                "write_file", {"path": "OUT.txt", "content": "blocked"}, call_id="call_write"))
        return self.respond(FINAL)


server, BASE = start_loopback(ErrorHandler)


def root_env(root: Path, *, provider: bool = True, extra_env: dict[str, str] | None = None,
             remove: tuple[str, ...] = ()) -> dict[str, str]:
    env = clean_environment("HARNESS_", overrides={
        "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"), "XDG_STATE_HOME": str(root / "state"),
        "XDG_DATA_HOME": str(root / "data"), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
    })
    if provider:
        env.update(provider_env("openai", BASE, "test-key"), HARNESS_PROVIDER="openai")
    for key in remove:
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return env


def run_raw(root: Path, argv: list[str], extra_env: dict[str, str] | None = None,
            remove: tuple[str, ...] = (), *, provider: bool = True) -> subprocess.CompletedProcess[bytes]:
    env = root_env(root, provider=provider, extra_env=extra_env, remove=remove)
    return run_process([BIN, *argv], cwd=root / "ws", env=env, timeout=30)


def run(root: Path, args: list[str], prompt: str) -> subprocess.CompletedProcess[bytes]:
    return run_raw(root, ["ask", *args, prompt])


def event_lines(proc: subprocess.CompletedProcess[bytes]) -> list[dict]:
    return json_lines(proc.stdout)


try:
    with tempfile.TemporaryDirectory(prefix="harness-error-semantics-") as raw:
        root = Path(raw)
        for name in ("ws", "home", "config", "state", "data"):
            (root / name).mkdir()
        big = "A" * 20_000 + "TAIL_MARKER_0123456789" + "B" * 20_000
        (root / "ws" / "BIG.txt").write_text(big)

        REQUESTS.clear()
        malformed = run(root, ["--json", "--yes", "--no-session"], "malformed")
        events = event_lines(malformed)
        check("malformed JSON exits 1", malformed.returncode == 1, malformed)
        check("malformed JSON emits error event", any(e.get("event") == "error" and "malformed provider JSON" in e.get("message", "") for e in events), events)
        check("malformed JSON emits no done event", not any(e.get("event") == "done" for e in events), events)
        check("malformed JSON keeps stderr clean", malformed.stderr == b"", malformed.stderr)

        REQUESTS.clear()
        cutoff = run(root, ["--json", "--yes", "--no-session"], "cutoff")
        events = event_lines(cutoff)
        retries = [e for e in events if e.get("event") == "retry"]
        check("stream cutoff exits 1", cutoff.returncode == 1, cutoff)
        check("stream cutoff retries three times in order",
              [(e.get("attempt"), e.get("message")) for e in retries] ==
              [(1, "provider ended before a complete response"),
               (2, "provider ended before a complete response"),
               (3, "provider ended before a complete response")], retries)
        check("stream cutoff makes four provider requests", len(REQUESTS) == 4, len(REQUESTS))
        check("stream cutoff fails with incomplete-response error",
              any(e.get("event") == "error" and "provider ended before a complete response" in e.get("message", "") for e in events), events)
        check("stream cutoff emits no done event", not any(e.get("event") == "done" for e in events), events)

        length = run(root, ["--yes", "--no-session"], "length")
        check("length stop exits 1", length.returncode == 1, length)
        check("length stop suppresses partial stdout", length.stdout == b"", length.stdout)
        check("length stop prints stderr diagnostic",
              b"provider response exceeded its length limit" in length.stderr, length.stderr)

        REQUESTS.clear()
        truncated = run(root, ["--json", "--yes", "--session", "trunc"], "tool-trunc")
        events = event_lines(truncated)
        check("tool truncation round trip exits 0", truncated.returncode == 0 and events[-1].get("event") == "done", (truncated, events))
        check("tool truncation has two provider turns", len(REQUESTS) == 2, len(REQUESTS))
        second = REQUESTS[-1]
        tool_messages = [row for row in second.get("messages", []) if row.get("role") == "tool"]
        check("second provider request carries tool result", len(tool_messages) == 1, tool_messages)
        trimmed = tool_messages[0].get("content", "")
        check("provider-bound tool result carries truncation marker",
              "[tool output truncated: call=call_big " in trimmed and "crc32c=" in trimmed and "session history" in trimmed, trimmed[:200])
        check("provider-bound tool result is bounded", len(trimmed.encode()) <= 16_384, len(trimmed.encode()))
        check("full tool payload remains in session history",
              any("TAIL_MARKER_0123456789" in path.read_text(errors="ignore") for path in (root / "state").rglob("*") if path.is_file()),
              list((root / "state").rglob("*")))
        check("tool truncation keeps stderr clean", truncated.stderr == b"", truncated.stderr)

        denied = run(root, ["--no-session"], "permission")
        check("permission denial exits 3", denied.returncode == 3, denied)
        check("permission denial warns on stderr", b"permission required:" in denied.stderr, denied.stderr)
        check("permission denial keeps stdout clean in text mode", denied.stdout == b"", denied.stdout)
        check("permission denial executes no write", not (root / "ws" / "OUT.txt").exists())

        usage = run_raw(root, ["ask", "--json"], provider=False)
        check("missing prompt exits 2 with usage on stderr", usage.returncode == 2 and b"usage: harness ask" in usage.stderr, usage)

        REQUESTS.clear()
        flagged = run_raw(root, ["ask", "--provider", "openai", "--model", "cli-model", "--json",
                                 "--yes", "--no-session", "probe"],
                          extra_env={"HARNESS_OPENAI_MODEL": "env-model"})
        check("ask --model overrides environment", flagged.returncode == 0
              and REQUESTS and REQUESTS[-1].get("model") == "cli-model", (flagged, REQUESTS[-1:]))
        REQUESTS.clear()
        top_level = run_raw(root, ["--provider=openai", "--model=cli-top-model", "--json",
                                   "--yes", "--no-session", "probe"])
        check("top-level --provider/--model flags", top_level.returncode == 0
              and event_lines(top_level)[-1].get("event") == "done"
              and REQUESTS and REQUESTS[-1].get("model") == "cli-top-model", (top_level, REQUESTS[-1:]))
        REQUESTS.clear()
        env_model = run_raw(root, ["ask", "--json", "--yes", "--no-session", "probe"],
                            extra_env={"HARNESS_OPENAI_MODEL": "env-model"})
        check("provider-specific env model works", env_model.returncode == 0
              and REQUESTS and REQUESTS[-1].get("model") == "env-model", (env_model, REQUESTS[-1:]))
        REQUESTS.clear()
        model_only = run_raw(root, ["ask", "--model", "model-only-flag", "--json", "--yes",
                                    "--no-session", "probe"])
        check("--model alone resolves effective provider", model_only.returncode == 0
              and REQUESTS and REQUESTS[-1].get("model") == "model-only-flag", (model_only, REQUESTS[-1:]))
        REQUESTS.clear()
        invalid_provider = run_raw(root, ["ask", "--provider", "bogus", "--model", "m", "--json",
                                          "--yes", "--no-session", "probe"])
        check("invalid --provider fails closed", invalid_provider.returncode == 1
              and invalid_provider.stdout == b"" and not REQUESTS, invalid_provider)
finally:
    server.shutdown()
    server.server_close()

print("error semantics integration checks passed")
