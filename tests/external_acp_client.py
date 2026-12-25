#!/usr/bin/env python3
"""Verify the standalone external ACP client against direct and launcher paths."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROJECT = HERE.parent


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--harness", type=Path)
    parser.add_argument("--acp", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    harness = (args.harness or project / "harness").resolve()
    acp = (args.acp or project / "harness-acp").resolve()
    client = project / "examples/acp_client.py"
    checks = []
    runs = []

    def check(name, condition, detail=None):
        if not condition:
            raise AssertionError(f"{name}: {detail!r}")
        checks.append(name)

    room = Path(tempfile.mkdtemp(prefix="harness-external-acp-"))
    try:
        for name in ("home", "config", "state", "tmp", "workspace"):
            (room / name).mkdir()
        (room / "workspace/LICENSE").write_text("MIT\n")
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(room / "home"),
            "XDG_CONFIG_HOME": str(room / "config"),
            "XDG_STATE_HOME": str(room / "state"),
            "XDG_DATA_HOME": str(room / "data"),
            "XDG_CACHE_HOME": str(room / "cache"),
            "TMPDIR": str(room / "tmp"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        for label, binary in (("direct", acp), ("launcher", harness)):
            proc = subprocess.run(
                [sys.executable, str(client), "--harness", str(binary), "--workspace", str(room / "workspace"),
                 "--prompt", "inspect", "--fake"],
                cwd=str(room), env=env, capture_output=True, text=True, timeout=60,
            )
            runs.append({"driver": label, "binary": str(binary), "rc": proc.returncode, "stdout": proc.stdout[-1000:], "stderr": proc.stderr[-1000:]})
            check(f"{label}: client exits zero with empty stderr", proc.returncode == 0 and proc.stderr == "", (proc.returncode, proc.stderr))
            result = json.loads(proc.stdout)
            kinds = [row.get("sessionUpdate") for row in result["updates"]]
            check(f"{label}: protocol version and agent info", result["protocolVersion"] == 1 and result["agentInfo"] == {"name": "harness", "version": "0.1.0"}, result)
            check(f"{label}: prompt completes end_turn without TUI internals",
                  result["stopReason"] == "end_turn" and result["exitCode"] == 0
                  and "agent_message_chunk" in kinds and "tool_call_update" in kinds, kinds)
            tool_updates = [row for row in result["updates"] if row.get("sessionUpdate") == "tool_call_update"]
            check(f"{label}: tool result content is visible",
                  any(row.get("status") == "completed" and row.get("rawOutput") == "MIT\n" for row in tool_updates), tool_updates)

        report = {"ok": True, "checks": checks, "runs": runs}
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(f"ok: {len(checks)} external ACP client checks")
        return 0
    finally:
        shutil.rmtree(room, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        sys.exit(1)
