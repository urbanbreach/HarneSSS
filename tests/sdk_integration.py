#!/usr/bin/env python3
"""Smoke checks for the in-process Blood SDK example binary."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent / "harness-sdk-demo")).resolve()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-sdk-") as temporary:
        ws = Path(temporary)
        (ws / "LICENSE").write_text("MIT\n")
        env = os.environ.copy()
        env["PWD"] = str(ws)
        result = subprocess.run([str(BIN), "inspect"], cwd=ws, env=env, capture_output=True, timeout=30)
        assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
        row = json.loads(result.stdout)
        assert row["status"] == "done" and row["text"] == "Done" and row["messages"] >= 4, row
        assert result.stderr == b""
        env.pop("PWD")
        result = subprocess.run([str(BIN), "inspect"], cwd=ws, env={"PATH": os.environ.get("PATH", "")},
                                capture_output=True, timeout=30)
        assert result.returncode == 2 and b"usage:" in result.stderr, (result.returncode, result.stderr)
    print("ok: SDK integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
