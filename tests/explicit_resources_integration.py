#!/usr/bin/env python3
"""Integration checks for explicit --skill and --prompt-template resources.

Usage: python3 tests/explicit_resources_integration.py ./harness
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from harness_support import (
    TuiSession,
    check,
    expect,
    isolated_env,
    run_process,
)
from provider_support import (
    ProviderHandlerBase,
    openai_final,
    provider_env,
    start_loopback,
)

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "harness").resolve()
ACP = BIN.with_name(BIN.name + "-acp")
TMP = tempfile.TemporaryDirectory(prefix="harness-explicit-resources-", dir="/tmp")
ROOT = Path(TMP.name)
CHECKS = []

SECRET = "explicit-resource-secret-73b"
REQUESTS = []


class ProviderHandler(ProviderHandlerBase):
    secrets = {SECRET}

    def do_POST(self):
        body = self.read_body()
        REQUESTS.append(body)
        if not self.authorized():
            self.reject()
            return
        self.send_sse_reply(openai_final())


SERVER, BASE = start_loopback(ProviderHandler)


def check_it(name, condition, detail=None):
    check(name, condition, detail, checks=CHECKS, flush=True)


def make_env(root: Path) -> dict:
    env = isolated_env(root, config="config home", state="state")
    env.update(provider_env("openai", BASE, SECRET))
    env["TZ"] = "UTC"
    env["TERM"] = "xterm-256color"
    return env


def last_request():
    if not REQUESTS:
        raise AssertionError("no provider request captured")
    return REQUESTS[-1]


def user_contents(body):
    return [message.get("content", "") for message in body.get("messages", [])
            if message.get("role") == "user"]


def system_text(body):
    return "\n".join(str(message.get("content", ""))
                     for message in body.get("messages", [])
                     if message.get("role") == "system")


def main() -> int:
    root = ROOT / "case with spaces"
    workspace = root / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "LICENSE").write_text("MIT\n")
    config = root / "config home"
    home = root / "home"
    explicit = root / "explicit resources"
    skill_dir = explicit / "alpha-skill"
    skill_dir.mkdir(parents=True)
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        "---\nname: alpha\ndescription: Explicit alpha skill\nargument-hint: <topic>\n"
        "---\nALPHA_BODY $ARGUMENTS\n"
    )
    prompt_file = explicit / "review.md"
    prompt_file.write_text(
        "---\ndescription: Explicit review\nargument-hint: \"[focus]\"\n---\n"
        "REVIEW_BODY $1 ${2:-fallback}\n"
    )
    env = make_env(root)

    # Discovered user resources remain available when discovery is enabled.
    user_prompts = config / "harness/prompts"
    user_prompts.mkdir(parents=True)
    (user_prompts / "disc.md").write_text("DISC_PROMPT\n")
    user_skill = home / ".agents/skills/disc"
    user_skill.mkdir(parents=True)
    (user_skill / "SKILL.md").write_text(
        "---\nname: disc\ndescription: Discovered user skill\n---\nDISC_BODY $ARGUMENTS\n"
    )

    def ask(*flags, prompt, code=0):
        before = len(REQUESTS)
        result = run_process(
            [BIN, "ask", "--json", "--yes", "--no-session", *flags, prompt],
            cwd=workspace, env=env, timeout=30,
        )
        expect(result, code)
        if code == 0:
            check_it("ask performs one provider request", len(REQUESTS) == before + 1,
                     (before, len(REQUESTS), result.stderr))
        else:
            check_it("failed ask performs no provider request", len(REQUESTS) == before,
                     (before, len(REQUESTS), result.stderr))
        return result

    # ---- prompt template expansion and discovery interaction ----------------
    ask("--prompt-template", str(prompt_file), prompt="/review one")
    check_it("explicit prompt template expands before provider intake",
             user_contents(last_request()) == ["REVIEW_BODY one fallback\n"], user_contents(last_request()))
    ask("--no-prompt-templates", "--prompt-template", str(prompt_file), prompt="/review two")
    check_it("explicit prompt template expands with --no-prompt-templates",
             user_contents(last_request()) == ["REVIEW_BODY two fallback\n"], user_contents(last_request()))
    ask("--no-prompt-templates", "--prompt-template", str(prompt_file), prompt="/disc")
    check_it("--no-prompt-templates disables discovered prompt expansion while explicit stays loaded",
             user_contents(last_request()) == ["/disc"], user_contents(last_request()))
    ask("--prompt-template", str(prompt_file), prompt="/disc")
    check_it("discovered prompt still expands alongside an explicit prompt template",
             user_contents(last_request()) == ["DISC_PROMPT\n"], user_contents(last_request()))
    ask(prompt="/disc")
    check_it("discovered prompt expands without explicit flags",
             user_contents(last_request()) == ["DISC_PROMPT\n"], user_contents(last_request()))

    # ---- explicit skill loading, index injection, and invocation -------------
    ask("--no-skills", "--skill", str(skill_dir), prompt="hello explicit skill")
    systems = system_text(last_request())
    check_it("explicit skill directory loads into the skill index with --no-skills",
             '"alpha"' in systems and "Explicit alpha skill" in systems
             and str(skill_file) in systems, systems)
    check_it("--no-skills hides discovered skills from the index",
             '"disc"' not in systems and "Discovered user skill" not in systems, systems)
    ask("--skill", str(skill_dir), prompt="hello both skills")
    systems = system_text(last_request())
    check_it("discovery and explicit skill load together when enabled",
             '"alpha"' in systems and '"disc"' in systems, systems)
    ask("--no-skills", "--skill", str(skill_dir), prompt="/skill:alpha topic")
    check_it("explicit skill expands through /skill with --no-skills",
             user_contents(last_request()) == ["ALPHA_BODY topic\n"], user_contents(last_request()))
    ask("--no-skills", "--skill", str(skill_file), prompt="/skill:alpha file")
    check_it("explicit SKILL.md file path is accepted",
             user_contents(last_request()) == ["ALPHA_BODY file\n"], user_contents(last_request()))
    ask("--no-skills", prompt="/skill:disc")
    check_it("--no-skills leaves a discovered skill literal",
             user_contents(last_request()) == ["/skill:disc"], user_contents(last_request()))
    ask(prompt="/skill:disc topic")
    check_it("discovered skill still expands when enabled",
             user_contents(last_request()) == ["DISC_BODY topic\n"], user_contents(last_request()))

    # ---- explicit prompt/skill listing through RPC ---------------------------
    before = len(REQUESTS)
    rpc_commands = [
        {"id": "c1", "type": "get_commands"},
        {"id": "p1", "type": "prompt", "message": "/review rpc"},
        {"id": "shutdown", "type": "shutdown"},
    ]
    rpc = run_process(
        [BIN, "rpc", "--yes", "--no-session", "--no-prompt-templates", "--no-skills",
         "--prompt-template", str(prompt_file), "--skill", str(skill_dir)],
        cwd=workspace, env=env,
        input=("\n".join(json.dumps(row) for row in rpc_commands) + "\n").encode(),
        timeout=30,
    )
    expect(rpc, 0)
    rows = [json.loads(line) for line in rpc.stdout.decode().splitlines() if line.strip()]
    by_id = {row.get("id"): row for row in rows if row.get("id")}
    commands = by_id["c1"]["data"]["commands"] if by_id.get("c1", {}).get("success") else []
    names = {row["name"]: row for row in commands}
    check_it("RPC get_commands lists explicit prompt and skill despite disabled discovery",
             names.get("review", {}).get("source") == "prompt"
             and names.get("skill:alpha", {}).get("source") == "skill"
             and "disc" not in names and "skill:disc" not in names,
             commands)
    rpc_users = [row["message"]["content"] for row in rows
                 if row.get("type") == "message_end"
                 and row.get("message", {}).get("role") == "user"]
    check_it("RPC prompt expands explicit prompt template",
             rpc_users == ["REVIEW_BODY rpc fallback\n"],
             (rpc_users, rows))

    # ---- invalid paths fail closed with actionable diagnostics ---------------
    missing = root / "missing-skill"
    missing_prompt = root / "missing.md"
    empty_skill_dir = root / "empty-skill"
    empty_skill_dir.mkdir()
    bad_prompt = root / "bad.md"
    bad_prompt.write_text("---\ndescription: one\ndescription: two\n---\nbad\n")
    symlink_prompt = root / "link.md"
    symlink_prompt.symlink_to(prompt_file)
    oversized_prompt = root / "oversized.md"
    oversized_prompt.write_text("a" * 65_537)
    long_path = "/" + "a" * 4096
    bad_cases = [
        (["--skill", str(missing)], "--skill"),
        (["--skill", str(empty_skill_dir)], "--skill"),
        (["--skill=" + long_path], "--skill"),
        (["--prompt-template", str(missing_prompt)], "--prompt-template"),
        (["--prompt-template", str(bad_prompt)], "--prompt-template"),
        (["--prompt-template", str(symlink_prompt)], "--prompt-template"),
        (["--prompt-template", str(oversized_prompt)], "--prompt-template"),
        (["--prompt-template="], "--prompt-template"),
    ]
    for flags, flag in bad_cases:
        result = ask(*flags, prompt="invalid explicit resource", code=1)
        check_it(f"invalid explicit {flag} path fails closed: {flags[-1][:40]}",
                 flag.encode() in result.stderr and result.stdout == b"",
                 (result.returncode, result.stdout, result.stderr))
    for mode, argv in (
        ("rpc", [BIN, "rpc", "--yes", "--no-session", "--skill", str(missing)]),
        ("tui", [BIN, "tui", "--skill", str(missing)]),
        ("acp", [ACP, "acp", "--fake", "--skill", str(missing)]),
    ):
        result = run_process(argv, cwd=workspace, env=env, input=b"", timeout=30)
        check_it(f"{mode} rejects invalid explicit skill path",
                 result.returncode == 1 and b"--skill" in result.stderr and result.stdout == b"",
                 (result.returncode, result.stdout, result.stderr))

    # ---- explicit ACP prompt expansion ---------------------------------------
    acp = run_process(
        [ACP, "acp", "--fake", "--prompt-template", str(prompt_file)],
        cwd=workspace, env=env, input=b"",
        timeout=30,
    )
    # The empty stdin run exits cleanly after EOF; below drives a real session.
    expect(acp, 0)
    proc = subprocess.Popen(
        [str(ACP), "acp", "--fake", "--prompt-template", str(prompt_file)],
        cwd=workspace, env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    )
    try:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                     "params": {"protocolVersion": 1, "clientCapabilities": {}}}) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "session/new",
                                     "params": {"cwd": str(workspace), "mcpServers": []}}) + "\n")
        proc.stdin.flush()
        initialize = json.loads(proc.stdout.readline())
        created = json.loads(proc.stdout.readline())
        check_it("ACP initializes and creates a session",
                 initialize.get("id") == 1 and created.get("id") == 2 and "sessionId" in created.get("result", {}),
                 (initialize, created))
        session_id = created["result"]["sessionId"]
        proc.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": 3, "method": "session/prompt",
            "params": {"sessionId": session_id,
                       "prompt": [{"type": "text", "text": "/review acp"}]},
        }) + "\n")
        proc.stdin.flush()
        prompt_updates = []
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            message = json.loads(line)
            if message.get("method") == "session/update":
                update = message["params"]["update"]
                if update.get("sessionUpdate") == "user_message_chunk":
                    prompt_updates.append(update["content"]["text"])
            if message.get("id") == 3:
                break
        check_it("ACP expands explicit prompt template before agent intake",
                 prompt_updates == ["REVIEW_BODY acp fallback\n"], prompt_updates)
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 4, "method": "shutdown"}) + "\n")
        proc.stdin.flush()
    finally:
        proc.kill()
        proc.wait(timeout=5)

    # ---- explicit TUI prompt expansion --------------------------------------
    tui = TuiSession(
        [str(BIN), "tui", "--no-skills", "--skill", str(skill_dir),
         "--no-prompt-templates", "--prompt-template", str(prompt_file)],
        workspace, env, cols=120, rows=40,
    )
    try:
        tui.wait(b"HarneSSS")
        tui.wait(b"ctrl+o to show full startup help")
        tui.wait_idle()
        before = len(REQUESTS)
        mark = tui.submit(b"/review tui\r")
        tui.wait(b"Done", after=mark)
        tui.wait_idle(after=mark)
        check_it("TUI expands explicit prompt template",
                 len(REQUESTS) == before + 1
                 and user_contents(last_request()) == ["REVIEW_BODY tui fallback\n"],
                 user_contents(last_request()) if len(REQUESTS) > before else tui.out[-500:])
        check_it("TUI quits cleanly", tui.quit_ok())
    finally:
        tui.close()

    # ---- explicit resources never touch the persistent content store --------
    check_it("explicit resources leave the persistent content store untouched",
             not (config / "harness/content").exists()
             and not (config / "harness/trust.json").exists(),
             sorted(path.name for path in (config / "harness").iterdir()) if (config / "harness").exists() else [])

    print(f"ok: {len(CHECKS)} explicit resource integration checks")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        SERVER.shutdown()
        SERVER.server_close()
        TMP.cleanup()
