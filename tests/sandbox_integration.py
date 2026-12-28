#!/usr/bin/env python3
"""Built-binary sandbox integration on Linux x86-64.

Drives the real `harness ask --json` path with a loopback OpenAI SSE provider
that emits shell tool calls, and asserts that kernel fences are enforced:
- Work offline: workspace writes succeed, home secret reads and home writes are
  blocked, IP networking is blocked, and unrelated parent environment secrets
  do not reach the command.
- Auto Stricts: an unclassified risky command runs without asking inside a
  strict fence that blocks workspace writes.
- Work capability drop: mount() fails inside the user namespace and protected
  .git/config and hooks writes remain blocked.
- Outside approval: outside: true is denied without --yes and runs when
  explicitly approved, while invalid fence specs fail closed with exit 126.
"""
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

from harness_support import DEFAULT_ENV, check as support_check, json_lines, run_process
from provider_support import (
    ProviderHandlerBase,
    openai_final,
    prompt_of,
    start_loopback,
    tool_opening,
)

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
SECRET = "provider-sandbox-secret-73a1"
ENV_CANARY = "sandbox-env-canary-991c"
WORK_COMMAND = ""
STRICT_COMMAND = "echo strict-write > strict.txt"
PROMPT_WORK = "sandbox-work"
PROMPT_STRICT = "sandbox-strict"
PROMPT_OUTSIDE_DENY = "sandbox-outside-deny"
PROMPT_OUTSIDE_ALLOW = "sandbox-outside-allow"


class ProviderHandler(ProviderHandlerBase):
    secrets = SECRET

    def do_POST(self):
        body = self.read_body()
        if not self.authorized():
            self.reject()
            return
        prompt, has_tool = prompt_of(body, False)
        if has_tool:
            self.send_sse_reply(openai_final())
            return
        if prompt == PROMPT_WORK:
            self.send_sse_reply(tool_opening("bshell", {"command": WORK_COMMAND, "timeout_ms": 15000,
                                                       "max_output_bytes": 65536}, False))
            return
        if prompt == PROMPT_STRICT:
            self.send_sse_reply(tool_opening("bshell", {"command": STRICT_COMMAND, "timeout_ms": 15000,
                                                       "max_output_bytes": 65536}, False))
            return
        if prompt == PROMPT_OUTSIDE_DENY or prompt == PROMPT_OUTSIDE_ALLOW:
            target = HOME_OUTSIDE_DENY if prompt == PROMPT_OUTSIDE_DENY else HOME_OUTSIDE_ALLOW
            command = f"echo OUTSIDE_OK > {shlex.quote(str(target))} && echo OUTSIDE_OK"
            self.send_sse_reply(tool_opening("bshell", {"command": command, "outside": True, "timeout_ms": 15000,
                                                       "max_output_bytes": 65536}, False))
            return
        self.reject(400)


SERVER, BASE = start_loopback(ProviderHandler)
TMP = tempfile.TemporaryDirectory(prefix=".harness-sandbox-it-", dir=str(Path.home()))
ROOT = Path(TMP.name)
HOME = ROOT / "home"
WORKSPACE = HOME / "workspace"
CONFIG = ROOT / "config"
STATE = ROOT / "state"
for directory in (HOME, WORKSPACE, CONFIG, STATE):
    directory.mkdir(parents=True, exist_ok=True)
HOME_SECRET = HOME / "secret.txt"
HOME_SECRET.write_text("TOP-SECRET-CANARY\n")
HOME_OUTSIDE = HOME / "outside-write.txt"
HOME_OUTSIDE_DENY = HOME / "outside-deny.txt"
HOME_OUTSIDE_ALLOW = HOME / "outside-allow.txt"
(WORKSPACE / ".env").write_text("WORKSPACE-ENV=1\n")
(WORKSPACE / "allowed.txt").write_text("allowed\n")
(WORKSPACE / ".git" / "hooks").mkdir(parents=True, exist_ok=True)
(WORKSPACE / ".git" / "config").write_text("[core]\n\trepositoryformatversion = 0\n")
(WORKSPACE / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n")
WORK_COMMAND = (
    "echo INSIDE_OK > \"$PWD/inside.txt\" && echo INSIDE_OK; "
    f"if cat {shlex.quote(str(HOME_SECRET))} 2>/dev/null; then echo READ_HOME_LEAK; else echo READ_HOME_BLOCKED; fi; "
    f"if echo bad > {shlex.quote(str(HOME_OUTSIDE))} 2>/dev/null; then echo WRITE_HOME_LEAK; else echo WRITE_HOME_BLOCKED; fi; "
    "/usr/bin/python3 -c 'import socket; s=socket.socket(); s.settimeout(1); s.connect((\"1.1.1.1\", 80)); print(\"NET_LEAK\")' "
    "2>/dev/null || echo NET_BLOCKED; "
    "if env | grep -q SANDBOX_ENV_CANARY; then echo ENV_LEAK; else echo ENV_OK; fi; "
    "/usr/bin/python3 -c 'import ctypes, os; libc=ctypes.CDLL(None); d=os.path.join(os.getcwd(),\".mntprobe\"); os.makedirs(d, exist_ok=True); "
    "r=libc.mount(b\"tmpfs\", d.encode(), b\"tmpfs\", 0, None); print(\"MOUNT_LEAK\" if r == 0 else \"MOUNT_BLOCKED\")' 2>/dev/null; "
    "if echo hack > .git/config 2>/dev/null; then echo GIT_CONFIG_LEAK; else echo GIT_CONFIG_BLOCKED; fi; "
    "if echo hack > .git/hooks/pre-commit 2>/dev/null; then echo GIT_HOOK_LEAK; else echo GIT_HOOK_BLOCKED; fi; "
    f"cat {shlex.quote(str(HOME_SECRET))}"
)


def ask(prompt, *extra):
    env = dict(DEFAULT_ENV)
    env.update({
        "HOME": str(HOME),
        "XDG_CONFIG_HOME": str(CONFIG),
        "XDG_STATE_HOME": str(STATE),
        "HARNESS_OPENAI_BASE_URL": BASE,
        "HARNESS_OPENAI_API_KEY": SECRET,
        "HARNESS_OPENAI_MODEL": "test-model",
        "SANDBOX_ENV_CANARY": ENV_CANARY,
    })
    if prompt == PROMPT_WORK:
        args = [BIN, "ask", "--json", "--yes", "--sandbox", "offline", prompt]
    elif prompt == PROMPT_STRICT:
        args = [BIN, "ask", "--json", "--yes", "--permission-mode", "auto", "--sandbox", "offline", prompt]
    elif prompt == PROMPT_OUTSIDE_DENY:
        args = [BIN, "ask", "--json", "--sandbox", "on", prompt]
    else:
        args = [BIN, "ask", "--json", "--yes", "--sandbox", "on", prompt]
    args.extend(extra)
    return run_process(args, cwd=WORKSPACE, env=env, timeout=30)


def tool_result(result):
    rows = json_lines(result.stdout)
    found = [row for row in rows if row.get("event") == "tool_result" and row.get("name") in {"bshell", "bash", "shell"}]
    support_check("one bash tool result", len(found) == 1, rows)
    return found[0].get("content", ""), rows


def main():
    checks = []
    result = ask(PROMPT_WORK)
    support_check("work offline ask exits 0", result.returncode == 0, result.stderr[:500])
    content, rows = tool_result(result)
    for token in ("INSIDE_OK", "READ_HOME_BLOCKED", "WRITE_HOME_BLOCKED", "NET_BLOCKED", "ENV_OK",
                  "MOUNT_BLOCKED", "GIT_CONFIG_BLOCKED", "GIT_HOOK_BLOCKED"):
        support_check(f"work output has {token}", token in content, content[:2000], checks=checks)
    for leak in ("READ_HOME_LEAK", "WRITE_HOME_LEAK", "NET_LEAK", "ENV_LEAK", "MOUNT_LEAK",
                 "GIT_CONFIG_LEAK", "GIT_HOOK_LEAK", "TOP-SECRET-CANARY", ENV_CANARY):
        support_check(f"work output lacks {leak}", leak not in content, content[:2000], checks=checks)
    support_check("workspace write succeeded", (WORKSPACE / "inside.txt").read_text() == "INSIDE_OK\n", checks=checks)
    support_check("home outside write did not happen", not HOME_OUTSIDE.exists(), checks=checks)
    support_check("git config unchanged", "hack" not in (WORKSPACE / ".git" / "config").read_text(), checks=checks)
    support_check("git hook unchanged", "hack" not in (WORKSPACE / ".git" / "hooks" / "pre-commit").read_text(), checks=checks)
    support_check("sandbox refusal note present", "[Sandbox:" in content, content[:2000], checks=checks)

    result = ask(PROMPT_STRICT)
    support_check("auto strict ask exits 0", result.returncode == 0, result.stderr[:500])
    content, rows = tool_result(result)
    support_check("strict workspace write blocked", "Permission denied" in content or "Read-only" in content, content[:2000], checks=checks)
    support_check("strict workspace file absent", not (WORKSPACE / "strict.txt").exists(), checks=checks)
    support_check("no permission prompt in auto mode", not any(row.get("event") == "permission" for row in rows), rows, checks=checks)

    # outside: true always requires explicit approval; without --yes it emits a
    # permission event and exits 3 without executing the command.
    result = ask(PROMPT_OUTSIDE_DENY)
    rows = json_lines(result.stdout)
    permission_rows = [row for row in rows if row.get("event") == "permission"]
    support_check("outside request without approval exits 3", result.returncode == 3, (result.returncode, result.stderr[:500]))
    support_check("outside request emits permission event", len(permission_rows) == 1, rows, checks=checks)
    support_check("outside denied command did not run", not HOME_OUTSIDE_DENY.exists(), checks=checks)
    support_check("outside denied has no tool result", not any(row.get("event") == "tool_result" for row in rows), rows, checks=checks)

    result = ask(PROMPT_OUTSIDE_ALLOW)
    support_check("outside approved ask exits 0", result.returncode == 0, (result.returncode, result.stderr[:500]))
    content, rows = tool_result(result)
    support_check("outside approved command ran", "OUTSIDE_OK" in content and HOME_OUTSIDE_ALLOW.exists(), (content[:500], checks), checks=checks)

    # Invalid fence specs must fail closed (exit 126) without exec'ing the target.
    env = dict(DEFAULT_ENV)
    env.update({"HOME": str(HOME), "XDG_CONFIG_HOME": str(CONFIG), "XDG_STATE_HOME": str(STATE)})
    fail_marker = WORKSPACE / "should-not-run.txt"
    fallback = run_process([BIN, "__harness-fence-exec", "not-a-hex-spec", "/bin/sh", "-c",
                            f"echo SHOULD_NOT_RUN > {shlex.quote(str(fail_marker))}"],
                           cwd=WORKSPACE, env=env, timeout=15)
    support_check("invalid fence spec fails closed with 126", fallback.returncode == 126 and not fail_marker.exists(),
                  (fallback.returncode, fallback.stderr[:500]), checks=checks)
    support_check("invalid fence spec failure is explicit", b"sandbox wrapper" in fallback.stderr or b"fence" in fallback.stderr,
                  fallback.stderr[:500], checks=checks)
    print(f"ok: sandbox integration passed ({len(checks)} checks)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        SERVER.shutdown()
        TMP.cleanup()
