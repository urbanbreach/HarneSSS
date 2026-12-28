#!/usr/bin/env python3
"""Exercise long-lived JSONL RPC mode with the scripted fake provider."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from harness_support import check, run_process

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()


def rpc_env(home: Path, *, data=True, create=True) -> dict[str, str]:
    env = os.environ.copy()
    entries = (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
               ("XDG_STATE_HOME", "state"))
    if data:
        entries += (("XDG_DATA_HOME", "data"),)
    for key, sub in entries:
        env[key] = str(home / sub)
        if create:
            (home / sub).mkdir(parents=True, exist_ok=True)
    return env


def rpc_rows(stdout: bytes) -> list[dict]:
    return [json.loads(line) for line in stdout.decode().splitlines() if line.strip()]


def responses(rows: list[dict]) -> dict[str, dict]:
    return {row["id"]: row for row in rows if row.get("type") == "response" and row.get("id")}


def run_rpc(commands: list[str], ws: Path, home: Path, extra: list[str] | None = None) -> tuple[int, list[dict], str]:
    argv = [str(BIN), "rpc", *([] if extra is not None else ["--fake", "--yes", "--no-session"]), *(extra or [])]
    proc = run_process(argv, cwd=ws, env=rpc_env(home), input=("\n".join(commands) + "\n").encode(), timeout=30)
    return proc.returncode, rpc_rows(proc.stdout), proc.stderr.decode()


def install_ui_fixture(home: Path) -> None:
    """Install the deterministic API v2 UI fixture directly into a private lock."""
    fixture = Path(__file__).resolve().parent / "fixtures/extension_v2_plugin.py"
    entry_bytes = fixture.read_bytes()
    dest = home / "config/harness/extensions/v2ext/1.0.0/bin/v2ext"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(entry_bytes)
    dest.chmod(0o755)
    manifest = {
        "id": "v2ext", "version": "1.0.0", "api_version": 2,
        "entry_point": "bin/v2ext",
        "capabilities": ["tools", "hooks", "providers", "mcp", "ui"],
        "permissions": [], "dependencies": [],
        "sha256": hashlib.sha256(entry_bytes).hexdigest(),
        "config_schema": {"type": "object", "properties": {}},
        "commands": [], "shortcuts": [], "hooks": [],
        "renderers": [{"target": "tool", "name": "echo_text"}],
    }
    lock_dir = home / "config/harness/extensions"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock = lock_dir / "lock.json"
    lock.write_text(json.dumps({"format_version": 1, "extensions": [
        {"manifest": manifest, "enabled": True, "trusted": True},
    ]}, separators=(",", ":")))
    lock.chmod(0o600)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-rpc-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        ws.mkdir()
        (ws / "LICENSE").write_text("MIT\n")
        (ws / ".harness" / "prompts").mkdir(parents=True)
        (ws / ".harness" / "prompts" / "fix-tests.md").write_text(
            "---\ndescription: Fix failing tests\n---\nFix $1\n"
        )
        home = root / "env"
        trust_dir = home / "config/harness"
        trust_dir.mkdir(parents=True, exist_ok=True)
        trust_path = trust_dir / "trust.json"
        trust_path.write_text(json.dumps({"format_version": 1, "roots": [str(ws)]}, separators=(",", ":")))
        trust_path.chmod(0o600)
        commands = [
            json.dumps({"id": "s1", "type": "get_state"}),
            json.dumps({"id": "m1", "type": "get_messages"}),
            json.dumps({"id": "t1", "type": "get_available_thinking_levels"}),
            json.dumps({"id": "t2", "type": "set_thinking_level", "level": "low"}),
            json.dumps({"id": "t3", "type": "set_thinking_level", "level": "invalid"}),
            json.dumps({"id": "p1", "type": "prompt", "message": "first"}),
            json.dumps({"id": "p2", "type": "prompt", "message": "second"}),
            json.dumps({"id": "q1", "type": "get_last_assistant_text"}),
            json.dumps({"id": "q2", "type": "set_session_name", "name": "RPC Test"}),
            json.dumps({"id": "q3", "type": "clear_queue"}),
            json.dumps({"id": "q4", "type": "abort"}),
            json.dumps({"id": "q5", "type": "get_commands"}),
            json.dumps({"id": "sm1", "type": "set_steering_mode", "level": "all"}),
            json.dumps({"id": "sm2", "type": "set_follow_up_mode", "level": "bogus"}),
            json.dumps({"id": "ac1", "type": "set_auto_compaction", "enabled": False}),
            json.dumps({"id": "ar1", "type": "set_auto_retry", "enabled": True}),
            json.dumps({"id": "ab1", "type": "abort_retry"}),
            json.dumps({"id": "am1", "type": "get_available_models"}),
            json.dumps({"id": "cm1", "type": "cycle_model"}),
            json.dumps({"id": "ss1", "type": "get_session_stats"}),
            json.dumps({"id": "tr1", "type": "get_tree"}),
            json.dumps({"id": "cp1", "type": "compact", "instructions": "focus"}),
            json.dumps({"id": "gs2", "type": "get_state"}),
            json.dumps({"id": "bad", "type": "unknown_command"}),
            "{not json",
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(commands, ws, home)
        check("clean exit", code == 0 and stderr == "", (code, stderr))
        by_id = responses(rows)
        check("get_state response", by_id["s1"]["success"] and by_id["s1"]["data"]["thinkingLevel"] == "off"
              and by_id["s1"]["data"]["messageCount"] == 0)
        check("get_messages response", by_id["m1"]["success"] and by_id["m1"]["data"]["messages"] == [])
        check("thinking levels listed", by_id["t1"]["success"]
              and by_id["t1"]["data"]["levels"] == ["off", "minimal", "low", "medium", "high", "xhigh", "max"])
        check("thinking level changed event",
              any(row.get("type") == "thinking_level_changed" and row.get("level") == "low" for row in rows))
        check("invalid thinking rejected", not by_id["t3"]["success"])
        check("prompt responses immediate", by_id["p1"]["success"] and by_id["p1"]["data"]["disposition"] == "started"
              and by_id["p2"]["success"])
        events = [row.get("type") for row in rows]
        check("agent event lifecycle", events.count("agent_start") == 2 and events.count("agent_settled") == 2
              and events.count("turn_end") == 2)
        text_deltas = [row["assistantMessageEvent"]["delta"] for row in rows
                       if row.get("type") == "message_update"
                       and row["assistantMessageEvent"].get("type") == "text_delta"]
        check("streaming deltas observed", "Reading" in text_deltas and "Done" in text_deltas, text_deltas)
        check("tool execution event observed", any(row.get("type") == "tool_execution_end" for row in rows))
        check("last assistant text", by_id["q1"]["success"] and by_id["q1"]["data"]["text"] == "Done")
        check("clear_queue shape", by_id["q3"]["data"] == {"steering": [], "followUp": []})
        check("abort success", by_id["q4"]["success"])
        command_rows = by_id["q5"]["data"]["commands"] if by_id["q5"]["success"] else []
        check("commands listed", len(command_rows) >= 3
              and any(row.get("name") == "fix-tests" and row.get("source") == "prompt"
                      and row.get("description") == "Fix failing tests" for row in command_rows),
              command_rows)
        check("steering mode set", by_id["sm1"]["success"] and not by_id["sm2"]["success"])
        check("auto toggles accepted", by_id["ac1"]["success"] and by_id["ar1"]["success"] and by_id["ab1"]["success"])
        check("available models includes current", by_id["am1"]["success"]
              and by_id["am1"]["data"]["models"][0]["id"] == "fake")
        check("cycle_model returns null", by_id["cm1"]["success"] and by_id["cm1"]["data"] is None)
        check("session stats and tree", by_id["ss1"]["success"] and by_id["ss1"]["data"]["messageCount"] > 0
              and by_id["tr1"]["success"] and by_id["tr1"]["data"] == {"tree": []})
        check("session stats include usage and cost fields", "usage" in by_id["ss1"]["data"]
              and {"input", "output", "cacheRead", "cacheWrite", "reasoning"} <= set(by_id["ss1"]["data"]["usage"])
              and "costMicros" in by_id["ss1"]["data"] and "pricingKnown" in by_id["ss1"]["data"],
              by_id["ss1"]["data"])
        check("compact command succeeds", by_id["cp1"]["success"] and by_id["cp1"]["data"] == {"compacted": True},
              by_id.get("cp1"))
        check("compact emits compaction event", any(row.get("type") == "compaction"
              and row.get("reason") == "manual" and row.get("changed") is True for row in rows), rows)
        check("state reflects mode and toggle changes", by_id["gs2"]["data"]["steeringMode"] == "all"
              and by_id["gs2"]["data"]["followUpMode"] == "one-at-a-time"
              and by_id["gs2"]["data"]["autoCompactionEnabled"] is False
              and by_id["gs2"]["data"]["autoRetryEnabled"] is True)
        check("unknown command rejected", not by_id["bad"]["success"])
        parse = [row for row in rows if row.get("type") == "response" and row.get("command") == "parse"]
        check("malformed json parse response", len(parse) == 1 and not parse[0]["success"])
        check("shutdown response", by_id["x"]["success"])

        image_commands = [
            json.dumps({"id": "bad", "type": "prompt", "message": "x", "images": [{"type": "image", "data": "not-base64", "mimeType": "image/png"}]}),
            json.dumps({"id": "p1", "type": "prompt", "message": "look", "images": [{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}]}),
            json.dumps({"id": "m1", "type": "get_messages"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(image_commands, ws, root / "image-env")
        by_id = responses(rows)
        check("RPC image prompt run clean", code == 0 and stderr == "", (code, stderr))
        check("RPC invalid image rejected", not by_id["bad"]["success"] and "image" in by_id["bad"]["error"])
        check("RPC image prompt accepted", by_id["p1"]["success"])
        user_messages = [m for m in by_id["m1"]["data"]["messages"] if m.get("role") == "User"]
        check("RPC get_messages round-trips image block", len(user_messages) == 1
              and user_messages[0]["images"] == [{"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}],
              by_id["m1"])

        # Persistent session: two prompts in one process should accumulate messages.
        session_home = root / "session-env"
        commands = [
            json.dumps({"id": "p1", "type": "prompt", "message": "first"}),
            json.dumps({"id": "s1", "type": "get_state"}),
            json.dumps({"id": "p2", "type": "prompt", "message": "second"}),
            json.dumps({"id": "s2", "type": "get_state"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        extra = ["--fake", "--yes", "--session", "rpc-session", "--session-dir", str(root / "sessions"), "--name", "RPC Session"]
        code, rows, stderr = run_rpc(commands, ws, session_home, extra)
        check("session run clean", code == 0 and stderr == "", (code, stderr))
        by_id = responses(rows)
        check("session accumulates messages", by_id["s1"]["data"]["messageCount"] == len(by_id["s1"]["data"].get("messages", [])) or
              by_id["s1"]["data"]["messageCount"] > 0)
        check("second prompt increases messages", by_id["s2"]["data"]["messageCount"] > by_id["s1"]["data"]["messageCount"])
        meta = json.loads((root / "sessions" / "rpc-session" / "meta.json").read_text())
        check("session name metadata", meta["name"] == "RPC Session")
        # No-session run must not create session files.
        code, rows, stderr = run_rpc([json.dumps({"id": "x", "type": "shutdown"})], ws, root / "nostate",
                                     ["--fake", "--yes", "--no-session"])
        check("no-session run clean", code == 0 and stderr == "")
        code, rows, stderr = run_rpc(
            [json.dumps({"id": "s", "type": "get_state"}), json.dumps({"id": "x", "type": "shutdown"})],
            ws, root / "flags-env",
            ["--fake", "--yes", "--no-session", "--system-prompt", "RPC-SYSTEM",
             "--append-system-prompt=EXTRA", "--no-context-files"])
        by_id = responses(rows)
        check("RPC system prompt flags accepted", code == 0 and stderr == ""
              and by_id.get("s", {}).get("success") is True, (code, stderr, rows))
        proc = run_process([BIN, "rpc", "--fake", "--yes", "--no-session",
                            "--system-prompt", "one", "--system-prompt", "two"], cwd=ws,
                           env=rpc_env(home, data=False, create=False), input=b"", timeout=30)
        check("RPC duplicate system prompt rejected", proc.returncode == 2 and b"usage:" in proc.stderr, proc)
        # ---- tool controls --------------------------------------------------
        tool_commands = [
            json.dumps({"id": "t1", "type": "get_tools"}),
            json.dumps({"id": "t2", "type": "set_tools", "tools": ["read", "shell"], "excludeTools": ["bash"]}),
            json.dumps({"id": "t3", "type": "get_tools"}),
            json.dumps({"id": "t4", "type": "set_tools", "tools": ["bogus"]}),
            json.dumps({"id": "t5", "type": "set_tools", "reset": True}),
            json.dumps({"id": "t6", "type": "get_tools"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(tool_commands, ws, root / "tools-env")
        by_id = responses(rows)
        check("RPC get_tools lists baseline builtins", code == 0 and stderr == ""
              and {"read_file", "list_files", "write_file", "shell"} <= set(by_id["t1"]["data"]["tools"]), by_id.get("t1"))
        check("RPC set_tools validates aliases and deny wins",
              by_id["t2"]["success"] and by_id["t3"]["data"]["tools"] == ["read_file"]
              and not by_id["t4"]["success"] and by_id["t5"]["success"]
              and len(by_id["t6"]["data"]["tools"]) == 5 and "task" in by_id["t6"]["data"]["tools"],
              (by_id.get("t2"), by_id.get("t3"), by_id.get("t4"), by_id.get("t6")))
        code, rows, stderr = run_rpc([
            json.dumps({"id": "p", "type": "prompt", "message": "inspect"}),
            json.dumps({"id": "s", "type": "get_state"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ], ws, root / "tools-run-env", ["--fake", "--yes", "--no-session", "--exclude-tools", "read_file"])
        tool_results = [row for row in rows if row.get("type") == "tool_execution_end"]
        check("RPC tool filters disable excluded tools during a run",
              code == 0 and stderr == "" and tool_results
              and "invalid or disabled tool call" in json.dumps(tool_results), tool_results)
        mode_commands = [
            json.dumps({"id": "m0", "type": "get_permission_mode"}),
            json.dumps({"id": "m1", "type": "set_permission_mode", "mode": "auto-edit"}),
            json.dumps({"id": "m2", "type": "get_permission_mode"}),
            json.dumps({"id": "m3", "type": "set_permission_mode", "mode": "bogus"}),
            json.dumps({"id": "m4", "type": "set_permission_mode", "mode": "auto"}),
            json.dumps({"id": "mb", "type": "bash", "command": "printf mode-ok"}),
            json.dumps({"id": "m5", "type": "get_state"}),
            json.dumps({"id": "m6", "type": "set_permission_mode", "mode": "read-only"}),
            json.dumps({"id": "md", "type": "bash", "command": "printf denied"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(mode_commands, ws, root / "permission-env", ["--fake", "--no-session"])
        by_id = responses(rows)
        mode_events = [row.get("mode") for row in rows if row.get("type") == "permission_mode_changed"]
        check("RPC permission mode get/set validates and updates state",
              code == 0 and stderr == "" and by_id["m0"]["data"] == {"mode": "ask"}
              and by_id["m1"]["data"] == {"mode": "auto-edit"} and by_id["m2"]["data"] == {"mode": "auto-edit"}
              and not by_id["m3"]["success"] and by_id["m5"]["data"]["permissionMode"] == "auto"
              and mode_events == ["auto-edit", "auto", "read-only"], (code, stderr, by_id, mode_events))
        check("RPC permission modes govern bash approval",
              by_id["mb"]["success"] and by_id["mb"]["data"]["output"] == "mode-ok"
              and not by_id["md"]["success"] and "permission denied" in by_id["md"]["error"],
              (by_id.get("mb"), by_id.get("md")))

        # ---- extension UI subprotocol --------------------------------------
        ui_env = root / "ui-env"
        install_ui_fixture(ui_env)
        ui_commands = [
            json.dumps({"id": "u0", "type": "get_extension_ui"}),
            json.dumps({"id": "r1", "type": "extension_ui_render", "extension": "v2ext", "kind": "dialog"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-1", "value": "ok"}),
            json.dumps({"id": "r2", "type": "extension_ui_render", "extension": "v2ext", "kind": "widget"}),
            json.dumps({"id": "r3", "type": "extension_ui_render", "extension": "v2ext", "kind": "editor"}),
            json.dumps({"id": "r4", "type": "extension_ui_render", "extension": "v2ext", "kind": "picker"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-3", "value": "ack"}),
            json.dumps({"id": "r5", "type": "extension_ui_render", "extension": "v2ext", "kind": "dialog"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-4", "value": "ok", "bogus": True}),
            json.dumps({"id": "r6", "type": "extension_ui_render", "extension": "v2ext", "kind": "notification"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-5", "cancelled": True}),
            json.dumps({"id": "r7", "type": "extension_ui_render", "extension": "bad/id", "kind": "dialog"}),
            json.dumps({"id": "r8", "type": "extension_ui_render", "extension": "v2ext", "kind": "bogus"}),
            json.dumps({"id": "r9", "type": "extension_ui_render", "extension": "missing", "kind": "dialog"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(ui_commands, ws, ui_env)
        by_id = responses(rows)
        requests = [row for row in rows if row.get("type") == "extension_ui_request"]
        degraded = [row for row in rows if row.get("type") == "extension_ui_degraded"]
        check("RPC extension UI descriptors reuse trusted renderer rows",
              code == 0 and stderr == ""
              and by_id["u0"]["data"]["interactive"] is False
              and by_id["u0"]["data"]["descriptors"]["renderers"][0]["extension"] == "v2ext"
              and by_id["u0"]["data"]["descriptors"]["renderers"][0]["name"] == "echo_text", by_id.get("u0"))
        check("RPC extension UI dialog request-response succeeds with id",
              by_id["r1"]["success"] and by_id["r1"]["data"]["value"] == "ok"
              and requests and requests[0]["id"] == "ui-1" and requests[0]["method"] == "dialog", by_id.get("r1"))
        check("RPC extension UI degrades TUI-only widget outside interactive mode",
              by_id["r2"]["success"] and by_id["r2"]["data"]["degraded"] is True
              and degraded and degraded[0]["id"] == "ui-2" and degraded[0]["kind"] == "widget", (by_id.get("r2"), degraded))
        check("RPC extension UI rejects invalid document from extension",
              not by_id["r3"]["success"] and "invalid" in by_id["r3"]["error"], by_id.get("r3"))
        check("RPC extension UI picker accepts a documented option",
              by_id["r4"]["success"] and by_id["r4"]["data"]["value"] == "ack", by_id.get("r4"))
        check("RPC extension UI rejects replies with unknown fields",
              not by_id["r5"]["success"] and "malformed" in by_id["r5"]["error"], by_id.get("r5"))
        check("RPC extension UI notification cancellation is observable",
              by_id["r6"]["success"] and by_id["r6"]["data"]["cancelled"] is True, by_id.get("r6"))
        check("RPC extension UI render validates ids, kinds, and installed extensions",
              not by_id["r7"]["success"] and not by_id["r8"]["success"] and not by_id["r9"]["success"],
              (by_id.get("r7"), by_id.get("r8"), by_id.get("r9")))

        ui_commands2 = [
            json.dumps({"id": "i0", "type": "set_extension_ui_interactive", "interactive": True}),
            json.dumps({"id": "w1", "type": "extension_ui_render", "extension": "v2ext", "kind": "widget"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-1", "cancelled": True}),
            json.dumps({"id": "d1", "type": "extension_ui_render", "extension": "v2ext", "kind": "dialog"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-2", "value": "ok", "confirmed": True}),
            json.dumps({"id": "d2", "type": "extension_ui_render", "extension": "v2ext", "kind": "dialog"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-3"}),
            json.dumps({"id": "d3", "type": "extension_ui_render", "extension": "v2ext", "kind": "dialog"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-4", "value": "nope"}),
            json.dumps({"type": "extension_ui_response", "id": "orphan", "value": "ok"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(ui_commands2, ws, ui_env)
        by_id = responses(rows)
        requests = [row for row in rows if row.get("type") == "extension_ui_request"]
        errors = [row for row in rows if row.get("type") == "extension_ui_error"]
        check("RPC extension UI interactive mode emits TUI-only requests",
              code == 0 and stderr == "" and by_id["i0"]["data"]["interactive"] is True
              and any(row["id"] == "ui-1" and row["tuiOnly"] is True for row in requests)
              and by_id["w1"]["success"] and by_id["w1"]["data"]["cancelled"] is True, by_id.get("w1"))
        check("RPC extension UI rejects contradictory, empty, and unknown-option replies",
              not by_id["d1"]["success"] and not by_id["d2"]["success"] and not by_id["d3"]["success"]
              and "malformed" in by_id["d1"]["error"] and "malformed" in by_id["d2"]["error"]
              and "available option" in by_id["d3"]["error"], (by_id.get("d1"), by_id.get("d2"), by_id.get("d3")))
        check("RPC extension UI reports orphan responses without crashing",
              errors and "no pending extension UI request" in errors[0]["error"], errors)

        # ---- new command surface: thinking cycle, bash, entries -------------
        command_ws = root / "new-command-ws"
        command_ws.mkdir()
        (command_ws / "LICENSE").write_text("MIT\n")
        command_env = root / "new-command-env"
        command_lines = [
            json.dumps({"id": "ct1", "type": "cycle_thinking_level"}),
            json.dumps({"id": "ct2", "type": "get_state"}),
            json.dumps({"id": "ct3", "type": "cycle_thinking_level"}),
            json.dumps({"id": "b1", "type": "bash", "command": "printf hello"}),
            json.dumps({"id": "b2", "type": "bash", "command": "exit 3"}),
            json.dumps({"id": "b3", "type": "bash", "command": "sleep 5"}),
            json.dumps({"id": "ab1", "type": "abort_bash"}),
            json.dumps({"id": "b4", "type": "bash", "command": "echo after-abort"}),
            json.dumps({"id": "b5", "type": "bash", "command": "echo hidden", "excludeFromContext": True}),
            json.dumps({"id": "btrunc", "type": "bash", "command": "yes x | head -c 70000",
                        "excludeFromContext": True}),
            json.dumps({"id": "p1", "type": "prompt", "message": "after bash"}),
            json.dumps({"id": "gm1", "type": "get_messages"}),
            json.dumps({"id": "ge1", "type": "get_entries"}),
            json.dumps({"id": "gf1", "type": "get_fork_messages"}),
            json.dumps({"id": "last1", "type": "get_last_assistant_text"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(command_lines, command_ws, command_env)
        by_id = responses(rows)
        thinking_events = [row.get("level") for row in rows if row.get("type") == "thinking_level_changed"]
        bash_updates = [row for row in rows if row.get("type") == "bash_execution_update"]
        check("RPC new commands exit cleanly", code == 0 and stderr == "", (code, stderr))
        check("RPC cycle_thinking_level updates state and emits events",
              by_id["ct1"]["success"] and by_id["ct1"]["data"] == {"level": "minimal"}
              and by_id["ct2"]["data"]["thinkingLevel"] == "minimal"
              and by_id["ct3"]["data"] == {"level": "low"}
              and thinking_events == ["minimal", "low"], (by_id.get("ct1"), thinking_events))
        check("RPC bash executes and streams update events",
              by_id["b1"]["success"] and by_id["b1"]["data"] == {
                  "output": "hello", "exitCode": 0, "cancelled": False, "truncated": False}
              and any(row.get("id") == "b1" and row.get("delta") == "hello" for row in bash_updates),
              (by_id.get("b1"), bash_updates[:2]))
        check("RPC bash reports nonzero exit codes",
              by_id["b2"]["success"] and by_id["b2"]["data"]["exitCode"] == 3
              and by_id["b2"]["data"]["cancelled"] is False, by_id.get("b2"))
        check("RPC abort_bash cancels the running command",
              by_id["ab1"]["success"] and by_id["b3"]["success"] and by_id["b3"]["data"]["cancelled"] is True,
              (by_id.get("ab1"), by_id.get("b3")))
        check("RPC bash executes after abort and bounds truncated output",
              by_id["b4"]["data"]["output"] == "after-abort\n"
              and by_id["b5"]["data"]["output"] == "hidden\n"
              and by_id["btrunc"]["data"]["truncated"] is True
              and len(by_id["btrunc"]["data"]["output"].encode()) <= 65536
              and "fullOutputError" in by_id["btrunc"]["data"], by_id.get("btrunc"))
        user_contents = [message.get("content", "") for message in by_id["gm1"]["data"]["messages"]
                         if message.get("role") == "User"]
        check("RPC bash output joins conversation context",
              "Ran `printf hello`\n```\nhello\n```\n" in user_contents
              and "Ran `echo after-abort`\n```\nafter-abort\n```\n" in user_contents
              and "after bash" in user_contents
              and not any("hidden" in content for content in user_contents)
              and not any("xxxx" in content for content in user_contents), user_contents)
        entries_data = by_id["ge1"]["data"]
        check("RPC get_entries returns real message entries and leaf cursor",
              entries_data["entries"] and entries_data["leafId"] == entries_data["entries"][-1]["id"]
              and all(entry.get("type") == "message" for entry in entries_data["entries"])
              and entries_data["entries"][0]["parentId"] is None
              and any(entry["message"].get("role") == "User" for entry in entries_data["entries"]),
              entries_data["entries"][:2])
        check("RPC get_fork_messages returns active-branch user messages",
              by_id["gf1"]["success"] and any(item["text"] == "after bash"
                                              for item in by_id["gf1"]["data"]["messages"]),
              by_id.get("gf1"))
        check("RPC last assistant text after bash prompt",
              by_id["last1"]["success"] and by_id["last1"]["data"]["text"] == "Done", by_id.get("last1"))

        marker = command_ws / "bash-permission-marker"
        code, rows, stderr = run_rpc([
            json.dumps({"id": "deny", "type": "bash", "command": "echo bad > bash-permission-marker"}),
            json.dumps({"id": "empty", "type": "bash", "command": ""}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ], command_ws, root / "bash-deny-env", ["--fake", "--no-session"])
        by_id = responses(rows)
        check("RPC bash requires permission without --yes and fails closed",
              code == 0 and stderr == "" and not by_id["deny"]["success"]
              and "permission required" in by_id["deny"]["error"]
              and any(row.get("type") == "permission_request" for row in rows)
              and not marker.exists(), by_id.get("deny"))
        check("RPC bash rejects empty commands", "deny" in by_id and not by_id["empty"]["success"]
              and by_id["empty"]["error"], by_id.get("empty"))

        # ---- durable session commands: fork, clone, new, switch -------------
        sessions_root = root / "command-sessions"
        session_ws = root / "session-command-ws"
        session_ws.mkdir()
        (session_ws / "LICENSE").write_text("MIT\n")
        session_env = root / "session-command-env"
        seed_log = sessions_root / "seed" / "session.log"
        extra = ["--fake", "--yes", "--session", "seed", "--session-dir", str(sessions_root),
                 "--name", "Seed"]
        default_html = session_ws / "harness-session.html"
        explicit_html = root / "explicit-session.html"
        phase1 = [
            json.dumps({"id": "p1", "type": "prompt", "message": "first"}),
            json.dumps({"id": "p2", "type": "prompt", "message": "second"}),
            json.dumps({"id": "f1", "type": "get_fork_messages"}),
            json.dumps({"id": "e1", "type": "get_entries"}),
            json.dumps({"id": "ex_default", "type": "export_html"}),
            json.dumps({"id": "ex_explicit", "type": "export_html", "outputPath": str(explicit_html)}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(phase1, session_ws, session_env, extra)
        by_id = responses(rows)
        check("RPC session command phase one clean", code == 0 and stderr == "",
              (code, stderr))
        fork_msgs = by_id["f1"]["data"]["messages"]
        check("RPC get_fork_messages lists both session prompts",
              [item["text"] for item in fork_msgs] == ["first", "second"]
              and all(item["entryId"] for item in fork_msgs), fork_msgs)
        phase1_entries = by_id["e1"]["data"]["entries"]
        check("RPC get_entries returns durable append-order entries",
              len(phase1_entries) >= 7 and by_id["e1"]["data"]["leafId"] == phase1_entries[-1]["id"]
              and phase1_entries[0]["parentId"] is None
              and phase1_entries[1]["parentId"] == phase1_entries[0]["id"],
              phase1_entries[:2])
        default_ok = default_html.exists() and (default_html.stat().st_mode & 0o777) == 0o600
        explicit_ok = explicit_html.exists() and (explicit_html.stat().st_mode & 0o777) == 0o600
        check("RPC export_html writes real HTML at default and explicit paths",
              by_id["ex_default"]["success"] and by_id["ex_default"]["data"]["path"] == str(default_html)
              and by_id["ex_explicit"]["data"]["path"] == str(explicit_html)
              and default_ok and explicit_ok
              and default_html.read_text().startswith("<!doctype html>")
              and "first" in default_html.read_text() and "Done" in default_html.read_text(),
              (by_id.get("ex_default"), by_id.get("ex_explicit")))
        first_id = next(item["entryId"] for item in fork_msgs if item["text"] == "first")
        second_id = next(item["entryId"] for item in fork_msgs if item["text"] == "second")
        assistant_id = next(entry["id"] for entry in phase1_entries
                            if entry["message"].get("role") == "Assistant")

        resume_extra = ["--fake", "--yes", "--session", "seed",
                        "--session-dir", str(sessions_root), "--resume"]
        phase2 = [
            json.dumps({"id": "e_since", "type": "get_entries", "since": first_id}),
            json.dumps({"id": "e_bad", "type": "get_entries", "since": "missing-entry"}),
            json.dumps({"id": "fb_bad", "type": "fork", "entryId": "missing-entry"}),
            json.dumps({"id": "fb_role", "type": "fork", "entryId": assistant_id}),
            json.dumps({"id": "fb_first", "type": "fork", "entryId": first_id}),
            json.dumps({"id": "m_first", "type": "get_messages"}),
            json.dumps({"id": "st_first", "type": "get_state"}),
            json.dumps({"id": "sw_missing", "type": "switch_session",
                        "sessionPath": str(sessions_root / "missing" / "session.log")}),
            json.dumps({"id": "sw_back", "type": "switch_session", "sessionPath": str(seed_log)}),
            json.dumps({"id": "m_seed", "type": "get_messages"}),
            json.dumps({"id": "fork_second", "type": "fork", "entryId": second_id}),
            json.dumps({"id": "m_fork2", "type": "get_messages"}),
            json.dumps({"id": "st_fork2", "type": "get_state"}),
            json.dumps({"id": "sw_back2", "type": "switch_session", "sessionPath": str(seed_log)}),
            json.dumps({"id": "clone1", "type": "clone"}),
            json.dumps({"id": "m_clone", "type": "get_messages"}),
            json.dumps({"id": "st_clone", "type": "get_state"}),
            json.dumps({"id": "new_parent", "type": "new_session", "parentSession": str(seed_log)}),
            json.dumps({"id": "m_new", "type": "get_messages"}),
            json.dumps({"id": "e_new", "type": "get_entries"}),
            json.dumps({"id": "st_new", "type": "get_state"}),
            json.dumps({"id": "sw_after_new", "type": "switch_session", "sessionPath": str(seed_log)}),
            json.dumps({"id": "m_after_switch", "type": "get_messages"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(phase2, session_ws, session_env, resume_extra)
        by_id = responses(rows)
        check("RPC session command phase two clean", code == 0 and stderr == "",
              (code, stderr))
        since_entries = by_id["e_since"]["data"]["entries"]
        check("RPC get_entries honors since and rejects unknown cursors",
              by_id["e_since"]["success"]
              and all(entry["id"] != first_id for entry in since_entries)
              and any(entry["id"] == second_id for entry in since_entries)
              and not by_id["e_bad"]["success"] and "unknown" in by_id["e_bad"]["error"],
              (by_id.get("e_since"), by_id.get("e_bad")))
        check("RPC fork rejects unknown and non-user entries",
              not by_id["fb_bad"]["success"] and not by_id["fb_role"]["success"]
              and "user" in by_id["fb_role"]["error"], (by_id.get("fb_bad"), by_id.get("fb_role")))
        first_user = [m["content"] for m in by_id["m_first"]["data"]["messages"]
                      if m.get("role") == "User"]
        check("RPC fork before an earlier user message creates a new session",
              by_id["fb_first"]["success"] and by_id["fb_first"]["data"] == {
                  "text": "first", "cancelled": False}
              and "first" not in first_user and "second" not in first_user,
              (by_id.get("fb_first"), first_user))
        first_state = by_id["st_first"]["data"]
        first_file = Path(first_state["sessionFile"])
        first_branch = json.loads((first_file.parent / "branch.json").read_text())
        check("RPC fork switches to a durable linked session",
              first_state["sessionName"].startswith("fork-") and first_file.exists()
              and first_file != seed_log and first_branch["parent"] == "seed"
              and first_branch["kind"] == "fork", (first_state, first_branch))
        check("RPC switch_session rejects missing and loads existing sessions",
              not by_id["sw_missing"]["success"] and by_id["sw_back"]["success"]
              and by_id["sw_back"]["data"] == {"cancelled": False}, (by_id.get("sw_missing"), by_id.get("sw_back")))
        seed_users = [m["content"] for m in by_id["m_seed"]["data"]["messages"]
                      if m.get("role") == "User"]
        check("RPC switch_session restores the seed transcript",
              "first" in seed_users and "second" in seed_users, seed_users)
        fork2_users = [m["content"] for m in by_id["m_fork2"]["data"]["messages"]
                       if m.get("role") == "User"]
        check("RPC fork before a later message keeps earlier context only",
              by_id["fork_second"]["data"] == {"text": "second", "cancelled": False}
              and "first" in fork2_users and "second" not in fork2_users,
              (by_id.get("fork_second"), fork2_users))
        clone_users = [m["content"] for m in by_id["m_clone"]["data"]["messages"]
                       if m.get("role") == "User"]
        clone_state = by_id["st_clone"]["data"]
        clone_file = Path(clone_state["sessionFile"])
        clone_branch = json.loads((clone_file.parent / "branch.json").read_text())
        check("RPC clone duplicates the active branch into a linked session",
              by_id["clone1"]["success"] and by_id["clone1"]["data"] == {"cancelled": False}
              and clone_state["sessionName"].startswith("clone-") and clone_file.exists()
              and clone_file != seed_log and clone_users == seed_users
              and clone_branch["parent"] == "seed" and clone_branch["kind"] == "clone",
              (by_id.get("clone1"), clone_state, clone_users))
        new_state = by_id["st_new"]["data"]
        new_file = Path(new_state["sessionFile"])
        new_branch = json.loads((new_file.parent / "branch.json").read_text())
        check("RPC new_session starts a fresh durable session with parent metadata",
              by_id["new_parent"]["success"] and by_id["new_parent"]["data"] == {"cancelled": False}
              and new_state["sessionName"].startswith("session-") and new_file.exists()
              and by_id["m_new"]["data"]["messages"] == []
              and by_id["e_new"]["data"] == {"entries": [], "leafId": None}
              and new_branch["parent"] == str(seed_log) and new_branch["kind"] == "new",
              (by_id.get("new_parent"), new_state, new_branch))
        after_users = [m["content"] for m in by_id["m_after_switch"]["data"]["messages"]
                       if m.get("role") == "User"]
        check("RPC switch_session works after new_session",
              by_id["sw_after_new"]["success"] and "first" in after_users and "second" in after_users,
              after_users)

        # ---- reference-compatible extension UI method surface ---------------
        method_commands = [
            json.dumps({"id": "s1", "type": "select", "title": "Choose?", "options": ["Allow", "Block"]}),
            json.dumps({"type": "extension_ui_response", "id": "ui-1", "value": "Allow"}),
            json.dumps({"id": "c1", "type": "confirm", "title": "Proceed?", "message": "Again?"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-2", "confirmed": True}),
            json.dumps({"id": "c2", "type": "confirm", "title": "Proceed?", "message": "Again?"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-3", "confirmed": False}),
            json.dumps({"id": "i1", "type": "input", "title": "Name", "placeholder": "type"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-4", "value": ""}),
            json.dumps({"id": "e1", "type": "editor", "title": "Edit", "prefill": "abc"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-5", "value": "edited\ntext"}),
            json.dumps({"id": "n1", "type": "notify", "message": "notice", "notifyType": "warning"}),
            json.dumps({"id": "st1", "type": "setStatus", "statusKey": "k1", "statusText": "busy"}),
            json.dumps({"id": "st2", "type": "setStatus", "statusKey": "k1"}),
            json.dumps({"id": "w1", "type": "setWidget", "widgetKey": "w1",
                        "widgetLines": ["a", "b"], "widgetPlacement": "belowEditor"}),
            json.dumps({"id": "w2", "type": "setWidget", "widgetKey": "w1"}),
            json.dumps({"id": "t1", "type": "setTitle", "title": "Window Title"}),
            json.dumps({"id": "et1", "type": "set_editor_text", "text": "draft"}),
            json.dumps({"id": "mx1", "type": "select", "title": "Pick", "options": ["Allow", "Block"]}),
            json.dumps({"type": "extension_ui_response", "id": "ui-13", "value": "Nope"}),
            json.dumps({"id": "mx2", "type": "select", "title": "Pick", "options": ["Allow"]}),
            json.dumps({"type": "extension_ui_response", "id": "ui-14", "value": "Allow", "bogus": True}),
            json.dumps({"id": "mx3", "type": "confirm", "title": "Sure", "message": "m"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-15", "cancelled": True, "confirmed": True}),
            json.dumps({"id": "mx4", "type": "confirm", "title": "Sure", "message": "m"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-16", "value": "yes"}),
            json.dumps({"id": "mx5", "type": "input", "title": "Name"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-17", "confirmed": True}),
            json.dumps({"id": "mx6", "type": "input", "title": "Name"}),
            json.dumps({"type": "extension_ui_response", "id": "ui-18", "value": "bad\u001b"}),
            json.dumps({"id": "mx7", "type": "select", "title": "Pick", "options": ["Allow"]}),
            json.dumps({"type": "extension_ui_response", "id": "ui-999", "value": "Allow"}),
            json.dumps({"id": "mx8", "type": "select", "title": "Pick", "options": ["Allow"]}),
            json.dumps({"type": "extension_ui_response", "value": "Allow"}),
            json.dumps({"id": "bad1", "type": "select", "title": "Pick"}),
            json.dumps({"id": "bad2", "type": "select", "title": "Pick", "options": ["A", "A"]}),
            json.dumps({"id": "bad3", "type": "confirm", "title": "Sure", "message": "m", "timeout": 0}),
            json.dumps({"id": "bad4", "type": "notify", "message": "m", "notifyType": "loud"}),
            json.dumps({"id": "bad5", "type": "setStatus", "statusKey": "bad key"}),
            json.dumps({"id": "bad6", "type": "setWidget", "widgetKey": "w", "widgetPlacement": "side"}),
            json.dumps({"id": "bad7", "type": "input", "title": "Name", "bogus": True}),
            json.dumps({"id": "tx1", "type": "input", "title": "Timeout", "timeout": 20}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(method_commands, ws, root / "ui-method-env")
        by_id = responses(rows)
        request_by_id = {row["id"]: row for row in rows if row.get("type") == "extension_ui_request"}
        orphan_errors = [row for row in rows if row.get("type") == "extension_ui_error"]
        check("RPC UI method surface exits cleanly without orphans",
              code == 0 and stderr == "" and not orphan_errors, (code, stderr, orphan_errors))
        check("RPC select/confirm/input/editor dialog round trips",
              by_id["s1"]["success"] and by_id["s1"]["data"]["value"] == "Allow"
              and by_id["c1"]["success"] and by_id["c1"]["data"]["confirmed"] is True
              and by_id["c2"]["success"] and by_id["c2"]["data"]["confirmed"] is False
              and by_id["c2"]["data"]["cancelled"] is False
              and by_id["i1"]["success"] and by_id["i1"]["data"]["value"] == ""
              and by_id["e1"]["success"] and by_id["e1"]["data"]["value"] == "edited\ntext",
              (by_id.get("s1"), by_id.get("c1"), by_id.get("c2"), by_id.get("i1"), by_id.get("e1")))
        check("RPC reference UI requests carry reference fields",
              request_by_id["ui-1"].get("method") == "select"
              and request_by_id["ui-1"].get("title") == "Choose?"
              and request_by_id["ui-1"].get("options") == ["Allow", "Block"]
              and request_by_id["ui-2"].get("method") == "confirm"
              and request_by_id["ui-2"].get("title") == "Proceed?"
              and request_by_id["ui-2"].get("message") == "Again?"
              and request_by_id["ui-4"].get("method") == "input"
              and request_by_id["ui-4"].get("placeholder") == "type"
              and request_by_id["ui-5"].get("method") == "editor"
              and request_by_id["ui-5"].get("prefill") == "abc",
              (request_by_id.get("ui-1"), request_by_id.get("ui-2"),
               request_by_id.get("ui-4"), request_by_id.get("ui-5")))
        check("RPC fire-and-forget UI methods emit additive requests",
              by_id["n1"]["success"] and by_id["st1"]["success"] and by_id["st2"]["success"]
              and by_id["w1"]["success"] and by_id["w2"]["success"]
              and by_id["t1"]["success"] and by_id["et1"]["success"]
              and request_by_id["ui-6"].get("method") == "notify"
              and request_by_id["ui-6"].get("message") == "notice"
              and request_by_id["ui-6"].get("notifyType") == "warning"
              and request_by_id["ui-7"].get("statusKey") == "k1"
              and request_by_id["ui-7"].get("statusText") == "busy"
              and "statusText" not in request_by_id["ui-8"]
              and request_by_id["ui-9"].get("widgetLines") == ["a", "b"]
              and request_by_id["ui-9"].get("widgetPlacement") == "belowEditor"
              and "widgetLines" not in request_by_id["ui-10"]
              and request_by_id["ui-10"].get("widgetPlacement") == "aboveEditor"
              and request_by_id["ui-11"].get("method") == "setTitle"
              and request_by_id["ui-11"].get("title") == "Window Title"
              and request_by_id["ui-12"].get("method") == "set_editor_text"
              and request_by_id["ui-12"].get("text") == "draft",
              (request_by_id.get("ui-6"), request_by_id.get("ui-8"), request_by_id.get("ui-10")))
        check("RPC UI method replies fail closed on malformed responses",
              not by_id["mx1"]["success"] and "available option" in by_id["mx1"]["error"]
              and not by_id["mx2"]["success"] and "malformed" in by_id["mx2"]["error"]
              and not by_id["mx3"]["success"] and "malformed" in by_id["mx3"]["error"]
              and not by_id["mx4"]["success"] and "malformed" in by_id["mx4"]["error"]
              and not by_id["mx5"]["success"] and "malformed" in by_id["mx5"]["error"]
              and not by_id["mx6"]["success"] and "unsafe" in by_id["mx6"]["error"]
              and not by_id["mx7"]["success"] and "id mismatch" in by_id["mx7"]["error"]
              and not by_id["mx8"]["success"] and "missing id" in by_id["mx8"]["error"],
              {key: by_id.get(key) for key in ("mx1", "mx2", "mx3", "mx4", "mx5", "mx6", "mx7", "mx8")})
        check("RPC UI method requests validate strictly",
              all(not by_id[key]["success"] for key in ("bad1", "bad2", "bad3", "bad4", "bad5", "bad6", "bad7"))
              and "options" in by_id["bad1"]["error"]
              and "malformed extension UI request" in by_id["bad7"]["error"],
              {key: by_id.get(key) for key in ("bad1", "bad2", "bad3", "bad4", "bad5", "bad6", "bad7")})
        check("RPC timed UI dialogs auto-resolve with defaults",
              by_id["tx1"]["success"] and by_id["tx1"]["data"]["cancelled"] is True
              and request_by_id["ui-21"].get("timeout") == 20, (by_id.get("tx1"), request_by_id.get("ui-21")))

        # ---- strict LF framing, oversized lines, and EOF -------------------
        big = json.dumps({"id": "big", "type": "prompt", "message": "x" * (4 * 1024 * 1024 + 16)})
        code, rows, stderr = run_rpc([
            big,
            json.dumps({"id": "ok", "type": "get_state"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ], ws, root / "oversize-env")
        by_id = responses(rows)
        parse_errors = [row for row in rows if row.get("type") == "response" and row.get("command") == "parse"]
        check("RPC oversized lines fail closed and keep serving",
              code == 0 and stderr == "" and parse_errors and "4 MiB" in parse_errors[0]["error"]
              and by_id["ok"]["success"], parse_errors)
        code, rows, stderr = run_rpc([json.dumps({"id": "e1", "type": "get_state"})], ws, root / "eof-env")
        check("RPC EOF exits cleanly without requiring shutdown",
              code == 0 and stderr == "" and any(row.get("id") == "e1" and row.get("success") for row in rows), rows)

        # --mode rpc aliases both top-level and ask forms.
        alias_commands = "\n".join((json.dumps({"id": "s", "type": "get_state"}),
                                    json.dumps({"id": "x", "type": "shutdown"}))) + "\n"
        for env_prefix, label, prefixes in (
            ("mode-env-", "mode rpc alias", (["--mode", "rpc"], ["ask", "--mode", "rpc"])),
            ("inline-mode-env-", "inline mode rpc alias", (["--mode=rpc"], ["ask", "--mode=rpc"])),
        ):
            for prefix in prefixes:
                env = rpc_env(root / (env_prefix + prefix[0].replace("-", "").replace("=", "")))
                proc = run_process([BIN, *prefix, "--fake", "--yes", "--no-session"], cwd=ws, env=env,
                                   input=alias_commands.encode(), timeout=30)
                rows = rpc_rows(proc.stdout)
                check(f"{label} {prefix}", proc.returncode == 0 and proc.stderr == b""
                      and any(row.get("id") == "s" and row.get("success") for row in rows), (proc.returncode, proc.stderr, rows))
        proc = run_process([BIN, "rpc", "--mode", "rpc", "--help"], cwd=ws,
                           env=rpc_env(home, data=False, create=False), input=b"", timeout=30)
        check("RPC --help prints protocol usage on stdout", proc.returncode == 0 and proc.stderr == b""
              and b"extension_ui_request" in proc.stdout and b"extension_ui_response" in proc.stdout, proc)
        # ---- cooperative fleet command + events --------------------------------
        fleet_commands = [
            json.dumps({"id": "f1", "type": "fleet", "mode": "each", "prompt": "do {}",
                        "items": ["alpha", "beta"], "check": "true", "jobs": 2}),
            json.dumps({"id": "f2", "type": "fleet", "mode": "race", "prompt": "fix it",
                        "check": "true", "jobs": 2}),
            json.dumps({"id": "f3", "type": "fleet", "mode": "each", "prompt": "", "items": ["x"]}),
            json.dumps({"id": "f4", "type": "fleet", "mode": "bogus", "prompt": "x", "items": ["x"]}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ]
        code, rows, stderr = run_rpc(fleet_commands, ws, root / "fleet-env")
        by_id = responses(rows)
        fleet_starts = [row for row in rows if row.get("type") == "fleet_start"]
        fleet_results = [row for row in rows if row.get("type") == "fleet_result"]
        check("RPC fleet run exits cleanly", code == 0 and stderr == "", (code, stderr))
        check("RPC fleet each succeeds with rows", by_id.get("f1", {}).get("success") is True
              and by_id["f1"]["data"]["outcome"]["ok"] is True
              and len(by_id["f1"]["data"]["rows"]) == 2, by_id.get("f1"))
        check("RPC fleet race succeeds with rows", by_id.get("f2", {}).get("success") is True
              and by_id["f2"]["data"]["outcome"]["ok"] is True
              and len(by_id["f2"]["data"]["rows"]) == 2, by_id.get("f2"))
        check("RPC fleet emits start/result events", len(fleet_starts) == 2 and len(fleet_results) == 2
              and fleet_starts[0].get("mode") == "each" and fleet_starts[1].get("mode") == "race",
              (fleet_starts, fleet_results))
        check("RPC fleet rejects invalid requests without events",
              not by_id.get("f3", {}).get("success") and not by_id.get("f4", {}).get("success"),
              (by_id.get("f3"), by_id.get("f4")))
    print("ok: RPC integration checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
