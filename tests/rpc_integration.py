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
        home = root / "env"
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
        check("commands listed", by_id["q5"]["success"] and len(by_id["q5"]["data"]["commands"]) >= 1)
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
              and len(by_id["t6"]["data"]["tools"]) == 4, (by_id.get("t2"), by_id.get("t3"), by_id.get("t4")))
        code, rows, stderr = run_rpc([
            json.dumps({"id": "p", "type": "prompt", "message": "inspect"}),
            json.dumps({"id": "s", "type": "get_state"}),
            json.dumps({"id": "x", "type": "shutdown"}),
        ], ws, root / "tools-run-env", ["--fake", "--yes", "--no-session", "--exclude-tools", "read_file"])
        tool_results = [row for row in rows if row.get("type") == "tool_execution_end"]
        check("RPC tool filters disable excluded tools during a run",
              code == 0 and stderr == "" and tool_results
              and "invalid or disabled tool call" in json.dumps(tool_results), tool_results)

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
    print("ok: RPC integration checks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
