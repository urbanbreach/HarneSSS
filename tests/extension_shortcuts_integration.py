#!/usr/bin/env python3
"""End-to-end checks for extension keyboard shortcuts and keybinding overrides."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from harness_support import check as support_check, expect, isolated_env, run_process
from pty_support import TuiProcess

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
ENTRY = Path(sys.argv[2] if len(sys.argv) > 2 else "./harness-command-echo").resolve()
CHECKS = []


def check(name, condition, detail=""):
    support_check(name, condition, detail, checks=CHECKS, formatter=str)


def prepare(root):
    ws = root / "ws"
    ws.mkdir(parents=True)
    (ws / "LICENSE").write_text("MIT\n")
    for name in ("home", "config", "state", "data"):
        (root / name).mkdir()
    return ws, isolated_env(root, extra={"XDG_DATA_HOME": str(root / "data")})


with tempfile.TemporaryDirectory(prefix="harnes-ext-shortcuts-") as tmp:
    root = Path(tmp)
    ws, env = prepare(root)
    entry_hash = hashlib.sha256(ENTRY.read_bytes()).hexdigest()

    def run(*args, code=0, cwd=ws, env=env):
        return expect(run_process([BIN, *args], cwd=cwd, env=env, timeout=30), code)

    def manifest(extension_id, shortcuts, *, commands=None, api_version=2,
                 capabilities=None, schema=None):
        return {
            "id": extension_id,
            "version": "1.0.0",
            "api_version": api_version,
            "entry_point": "bin/ext",
            "capabilities": ["commands"] if capabilities is None else capabilities,
            "permissions": [],
            "dependencies": [],
            "sha256": entry_hash,
            "config_schema": schema or {"type": "object", "properties": {}},
            "commands": [{"name": "echo"}, {"name": "notify"}] if commands is None else commands,
            "shortcuts": shortcuts,
        }

    def write_manifest(name, row):
        path = root / name
        path.write_text(json.dumps(row, separators=(",", ":")))
        return path

    schema = {"type": "object", "properties": {"query": {"type": "string"}}}
    shortcut_rows = [
        {"chord": "ctrl+alt+r", "action": "reload"},
        {"chord": "alt+e", "command": "echo"},
    ]
    mf = write_manifest("cmd-echo.json", manifest("cmd-echo", shortcut_rows, schema=schema))
    run("extension", "install", mf, ENTRY, "--json")
    run("extension", "config", "cmd-echo", "query=canary-secret")
    rows = json.loads(run("extension", "shortcuts", "--rows").stdout)
    expected = [
        {"extension": "cmd-echo", "chord": "alt+e", "kind": "command", "target": "echo", "active": True, "conflict": ""},
        {"extension": "cmd-echo", "chord": "ctrl+alt+r", "kind": "action", "target": "reload", "active": True, "conflict": ""},
    ]
    check("shortcut rows are normalized and sorted", rows["shortcuts"] == expected, rows)
    check("shortcut rows expose no config secrets", "canary-secret" not in json.dumps(rows), rows)
    check("shortcuts --json matches --rows", json.loads(run("extension", "shortcuts", "--json").stdout) == rows)
    plain = run("extension", "shortcuts").stdout.decode()
    check("plain shortcuts render chord extension and binding",
          "alt+e\tcmd-echo\tcommand:echo\n" in plain
          and "ctrl+alt+r\tcmd-echo\taction:reload\n" in plain, plain)
    combined = json.loads(run("extension", "commands", "--rows").stdout)
    check("commands --rows carries additive shortcut rows",
          [row["name"] for row in combined["commands"]] == ["echo", "notify"]
          and combined["shortcuts"] == expected, combined)

    run("extension", "disable", "cmd-echo", "--json")
    disabled = json.loads(run("extension", "shortcuts", "--rows").stdout)
    check("disabled extension shortcuts are hidden", disabled["shortcuts"] == [], disabled)
    run("extension", "enable", "cmd-echo", "--json")
    restored = json.loads(run("extension", "shortcuts", "--rows").stdout)
    check("re-enabled extension shortcuts return", restored["shortcuts"] == expected, restored)

    invalid_cases = [
        ("reserved chord", manifest("bad-reserved", [{"chord": "ctrl+o", "command": "echo"}]), "reserved by the TUI"),
        ("duplicate shortcut", manifest("bad-duplicate", [
            {"chord": "alt+e", "command": "echo"},
            {"chord": "alt+e", "action": "reload"},
        ]), "duplicate extension shortcut chord"),
        ("undeclared command", manifest("bad-command", [{"chord": "alt+e", "command": "missing"}]), "undeclared extension command"),
        ("bad action", manifest("bad-action", [{"chord": "alt+e", "action": "quit"}]), "unsupported extension shortcut action"),
        ("both target kinds", manifest("bad-both", [{"chord": "alt+e", "command": "echo", "action": "reload"}]), "not both"),
        ("no target", manifest("bad-empty", [{"chord": "alt+e"}]), "must bind a command or action"),
        ("noncanonical chord", manifest("bad-chord", [{"chord": "Alt+E", "command": "echo"}]), "modifiers must be ctrl, alt, shift"),
        ("typing chord", manifest("bad-typing", [{"chord": "a", "command": "echo"}]), "require ctrl or alt"),
        ("api v1 shortcut", manifest(
            "bad-v1", [{"chord": "alt+e", "command": "echo"}], commands=[], api_version=1,
        ), "shortcuts require API version 2"),
        ("missing commands capability", manifest(
            "bad-capability", [{"chord": "alt+e", "action": "reload"}], commands=[], capabilities=["echo"],
        ), "require the commands capability"),
    ]
    too_many = []
    for index in range(33):
        suffix = chr(ord("a") + index) if index < 26 else str(index - 26)
        too_many.append({"chord": f"alt+{suffix}", "command": "echo"})
    invalid_cases.append(("too many shortcuts", manifest("bad-many", too_many), "too many extension shortcuts"))
    for label, row, needle in invalid_cases:
        path = write_manifest(f"{row['id']}.json", row)
        rejected = run("extension", "install", path, ENTRY, code=1)
        check(f"invalid shortcut manifest rejected: {label}",
              needle.encode() in rejected.stderr and row["id"].encode() not in Path(
                  root / "config/harness/extensions/lock.json").read_bytes(),
              rejected.stderr)

    conflict_manifest = manifest("other-cmd", [{"chord": "alt+e", "command": "echo"}])
    conflict_path = write_manifest("other-cmd.json", conflict_manifest)
    rejected = run("extension", "install", conflict_path, ENTRY, code=1)
    check("conflicting shortcut install is rejected with actionable diagnostic",
          b"conflicts with cmd-echo" in rejected.stderr, rejected.stderr)
    lock_path = root / "config/harness/extensions/lock.json"
    lock_doc = json.loads(lock_path.read_text())
    check("rejected conflict leaves lock unchanged",
          [row["manifest"]["id"] for row in lock_doc["extensions"]] == ["cmd-echo"], lock_doc)

    run("extension", "disable", "cmd-echo", "--json")
    run("extension", "install", conflict_path, ENTRY, "--json")
    enable_conflict = run("extension", "enable", "cmd-echo", code=1)
    check("enabling a conflicting extension is rejected with actionable diagnostic",
          b"conflicts with other-cmd" in enable_conflict.stderr, enable_conflict.stderr)
    lock_doc = json.loads(lock_path.read_text())
    cmd_entry = next(row for row in lock_doc["extensions"] if row["manifest"]["id"] == "cmd-echo")
    check("conflicting enable leaves extension disabled", cmd_entry["enabled"] is False, cmd_entry)

    # Craft a lock containing both enabled extensions to exercise additive
    # conflict reporting without trusting conflicting manifests from install.
    cmd_entry["enabled"] = True
    lock_path.write_text(json.dumps(lock_doc, separators=(",", ":")))
    os.chmod(lock_path, 0o600)
    conflict_rows = json.loads(run("extension", "shortcuts", "--rows").stdout)["shortcuts"]
    matching = [row for row in conflict_rows if row["chord"] == "alt+e"]
    check("manager rows report the conflict and deterministic winner",
          [row["extension"] for row in matching] == ["cmd-echo", "other-cmd"]
          and matching[0]["active"] is True and matching[0]["conflict"] == ""
          and matching[1]["active"] is False and matching[1]["conflict"] == "conflicts with cmd-echo",
          conflict_rows)
    conflict_plain = run("extension", "shortcuts").stdout.decode()
    check("plain rows include conflict detail",
          "alt+e\tother-cmd\tcommand:echo\tconflict: conflicts with cmd-echo\n" in conflict_plain,
          conflict_plain)

    runtime = Path(os.environ.get("HARNESS_RUNTIME", str(BIN.with_name("harness-runtime"))))
    if runtime.exists():
        tui_root = root / "tui-hot-reload"
        tui_ws, tui_env = prepare(tui_root)

        def tui_manifest(version, chord):
            return manifest("tui-cmd", [{"chord": chord, "command": "echo"}]) | {"version": version}

        tui_manifest_path = tui_root / "tui-manifest.json"
        tui_manifest_path.write_text(json.dumps(tui_manifest("1.0.0", "alt+e")))
        run("extension", "install", tui_manifest_path, ENTRY, "--json", cwd=tui_ws, env=tui_env)

        session = TuiProcess([str(runtime), "tui", "--fake"], tui_ws, tui_env, cols=120, rows=40)

        def wait(marker, timeout=8, after=0):
            try:
                session.wait(marker, after, timeout, stop_on_status=False, interval=0.02)
                return True
            except AssertionError:
                return False

        try:
            if not wait(b"HarneSSS"):
                raise AssertionError(f"TUI did not start: {bytes(session.out[-800:])!r}")
            session.read()
            mark = len(session.out)
            session.send(b"\x1be")
            check("TUI maps an extension shortcut to its command submission",
                  wait(b"Extension prompt:", timeout=6, after=mark),
                  bytes(session.out[mark:][-400:]))
            tui_manifest_path.write_text(json.dumps(tui_manifest("1.0.1", "alt+x")))
            run("extension", "update", tui_manifest_path, ENTRY, "--json", cwd=tui_ws, env=tui_env)
            mark = len(session.out)
            session.send(b"/reload\r")
            if not wait(b"reloaded", timeout=6, after=mark):
                raise AssertionError(f"TUI reload did not surface status: {bytes(session.out[mark:][-400:])!r}")
            time.sleep(0.25)
            session.read()
            mark = len(session.out)
            session.send(b"\x1be")
            time.sleep(0.35)
            session.read()
            check("TUI reload removes a stale extension shortcut",
                  b"Extension prompt:" not in session.out[mark:], bytes(session.out[mark:][-300:]))
            mark = len(session.out)
            session.send(b"\x1bx")
            check("TUI reload activates the updated extension shortcut",
                  wait(b"Extension prompt:", timeout=6, after=mark),
                  bytes(session.out[mark:][-300:]))
            session.send(b"/quit\r")
            time.sleep(0.25)
        finally:
            session.close()
    else:
        print("skip: harness-runtime unavailable for TUI shortcut checks")

    print(f"ok: {len(CHECKS)} extension shortcut checks")
