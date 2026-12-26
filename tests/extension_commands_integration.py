#!/usr/bin/env python3
"""End-to-end checks for extension slash commands (metadata, completion, call)."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile

from harness_support import check as support_check, expect, isolated_env, run_process

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
ENTRY = Path(sys.argv[2] if len(sys.argv) > 2 else "./harness-command-echo").resolve()
MANAGER = BIN.with_name(BIN.name + "-manager")

CHECKS = []


def check(name, condition, detail=""):
    support_check(name, condition, detail, checks=CHECKS, formatter=str)


with tempfile.TemporaryDirectory(prefix="harnes-ext-commands-") as tmp:
    root = Path(tmp)
    ws = root / "ws"
    ws.mkdir()
    (ws / "LICENSE").write_text("MIT\n")
    for name in ("home", "config", "state", "data"):
        (root / name).mkdir()
    env = isolated_env(root, extra={"XDG_DATA_HOME": str(root / "data")})

    def run(*args, code=0, cwd=ws, binary=BIN):
        return expect(run_process([binary, *args], cwd=cwd, env=env, timeout=30), code)

    def manifest(commands, *, capabilities=None, permissions=None):
        return {
            "id": "cmd-echo",
            "version": "1.0.0",
            "api_version": 2,
            "entry_point": "bin/cmd-echo",
            "capabilities": ["commands"] if capabilities is None else capabilities,
            "permissions": [] if permissions is None else permissions,
            "dependencies": [],
            "sha256": hashlib.sha256(ENTRY.read_bytes()).hexdigest(),
            "config_schema": {"type": "object", "properties": {}},
            "commands": commands,
        }

    command_rows = [
        {"name": "echo", "description": "Echo an argument", "argument_hint": "[text]", "completions": ["alpha", "beta"]},
        {"name": "notify", "description": "Inject a message"},
    ]
    mf = root / "manifest.json"
    mf.write_text(json.dumps(manifest(command_rows)))
    run("extension", "install", mf, ENTRY, "--json")
    rows = json.loads(run("extension", "commands", "--rows").stdout)
    check("rows list declared commands sorted", [row["name"] for row in rows["commands"]] == ["echo", "notify"], rows)
    echo_row = rows["commands"][0]
    check("rows include metadata and extension", echo_row["extension"] == "cmd-echo"
          and echo_row["argument_hint"] == "[text]" and echo_row["completions"] == ["alpha", "beta"], echo_row)
    plain = run("extension", "commands").stdout.decode()
    check("plain commands render hints", "/echo [text] (cmd-echo) - Echo an argument" in plain, plain)

    # Install and select a prompt template with the same ID: extension command
    # must win while enabled, and the prompt becomes reachable after disable.
    content_root = root / "content-source"
    content_root.mkdir()
    prompt_body = b"PROMPT-TEMPLATE:$1\n"
    (content_root / "body.txt").write_bytes(prompt_body)
    content_manifest = {
        "id": "echo", "version": "1.0.0", "api_version": 1, "kind": "prompt",
        "name": "Prompt echo", "description": "Prompt collision", "entry_point": "body.txt",
        "sha256": hashlib.sha256(prompt_body).hexdigest(),
    }
    (content_root / "content.json").write_text(json.dumps(content_manifest))
    run("content", "install", content_root / "content.json", content_root / "body.txt")
    run("content", "select", "echo")

    def user_input(prompt):
        result = run("--mode", "json-v2", "--fake", "--yes", "--no-session", prompt)
        events = [json.loads(line) for line in result.stdout.decode().splitlines()]
        user = [event for event in events if event.get("type") == "message_end"
                and event.get("message", {}).get("role") == "user"]
        return user[0]["message"]["content"] if user else ""

    check("prompt action expands and injects user input", user_input("/echo hello world") == "Extension prompt: hello world")
    check("message action injects user input", user_input("/notify boom") == "Extension message: boom")

    run("extension", "disable", "cmd-echo", "--json")
    disabled_rows = json.loads(run("extension", "commands", "--rows").stdout)
    check("disabled extension commands are hidden", disabled_rows["commands"] == [], disabled_rows)
    check("disabled extension falls back to prompt template", user_input("/echo hi") == "PROMPT-TEMPLATE:hi\n", repr(user_input("/echo hi")))

    run("extension", "enable", "cmd-echo", "--json")
    check("re-enabled extension regains precedence", user_input("/echo hi") == "Extension prompt: hi")

    # Invalid declarations fail closed at install time.
    bad = manifest([{"name": "bad"}], capabilities=["echo"])
    bad_path = root / "bad-manifest.json"
    bad_path.write_text(json.dumps(bad))
    rejected = run("extension", "install", bad_path, ENTRY, code=1)
    check("command capability is required", b"invalid extension manifest" in rejected.stderr, rejected.stderr)
    bad2 = manifest([{"name": "echo"}, {"name": "echo"}])
    bad2_path = root / "bad2-manifest.json"
    bad2_path.write_text(json.dumps(bad2))
    rejected2 = run("extension", "install", bad2_path, ENTRY, code=1)
    check("duplicate command names are rejected", b"invalid extension manifest" in rejected2.stderr, rejected2.stderr)

    # Direct protocol call returns the same structured action envelope.
    direct = run("extension", "call", "cmd-echo", "commands", "call",
                 json.dumps({"name": "echo", "arguments": "direct"}), "--json")
    response = json.loads(direct.stdout)
    payload = json.loads(response["payload"])
    check("direct commands capability call", payload == {"action": "prompt", "text": "Extension prompt: direct"}, payload)

    print(f"ok: {len(CHECKS)} extension command checks")
