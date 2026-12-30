#!/usr/bin/env python3
"""PTY checks for persistent extension hosts in the TUI: idle background UI,
cross-command state, and interactive callbacks."""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from pty_support import TuiProcess

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests/fixtures/extension_persistent_plugin.py"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=ROOT / "harness")
    parser.add_argument("--runtime", type=Path, default=ROOT / "harness-runtime")
    parser.add_argument("--manager", type=Path, default=ROOT / "harness-manager")
    args = parser.parse_args()
    for path in (args.binary, args.runtime, args.manager):
        if not path.exists():
            raise SystemExit(f"missing binary: {path}")
    root = Path("/tmp/harnes-tui-extension-host-pty")
    if root.exists():
        shutil.rmtree(root)
    for sub in ("home", "config", "state", "data", "agent", "workspace", "bin"):
        (root / sub).mkdir(parents=True)
    (root / "workspace" / "LICENSE").write_text("MIT\n")
    bin_dir = root / "bin"
    shutil.copy2(args.binary.resolve(), bin_dir / "harness")
    shutil.copy2(args.runtime.resolve(), bin_dir / "harness-runtime")
    shutil.copy2(args.manager.resolve(), bin_dir / "harness-manager")
    entry = root / "persist-entry"
    shutil.copy2(FIXTURE, entry)
    entry.chmod(0o755)
    manifest = {
        "id": "persist-ext",
        "version": "1.0.0",
        "api_version": 2,
        "entry_point": "bin/persist",
        "capabilities": ["commands", "tools", "hooks", "ui"],
        "permissions": [],
        "dependencies": [],
        "sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
        "config_schema": {"type": "object", "properties": {}},
        "commands": [
            {"name": "bump", "description": "Bump persistent counter"},
            {"name": "ask", "description": "Ask via extension UI"},
            {"name": "interactive", "description": "Interactive custom extension UI"},
        ],
    }
    manifest_path = root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    env = os.environ.copy()
    env.update({
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_DATA_HOME": str(root / "data"),
        "HARNESS_AGENT_DIR": str(root / "agent"),
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
    })
    for key in ("TMUX", "ZELLIJ", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TERM_PROGRAM", "DISPLAY", "WAYLAND_DISPLAY"):
        env.pop(key, None)
    import subprocess
    result = subprocess.run([str(bin_dir / "harness"), "extension", "install", str(manifest_path), str(entry), "--json"], cwd=root / "workspace", env=env, capture_output=True, timeout=25)
    if result.returncode != 0:
        raise SystemExit(f"install failed: {result.returncode} {result.stdout!r} {result.stderr!r}")

    tui = TuiProcess([str(bin_dir / "harness"), "tui", "--fake"], root / "workspace", env, cols=100, rows=30)
    try:
        # Idle background timer notification must reach the TUI without input.
        tui.wait(b"HarneSSS", timeout=10)
        tui.wait(b"background tick 2", timeout=10, tail=900, stop_on_status=False, interval=0.02)
        mark = len(tui.out)
        tui.send(b"/bump\r")
        tui.wait(b"bump:1 pid:", start=mark, timeout=10, tail=1200, stop_on_status=False, interval=0.02)
        first_text = tui.out[mark:].decode("utf-8", "replace")
        marker = "bump:1 pid:"
        at = first_text.rfind(marker)
        pid1 = first_text[at + len(marker):].split(" ")[0].split("\x1b")[0]
        mark = len(tui.out)
        tui.send(b"/bump\r")
        tui.wait(b"bump:2 pid:", start=mark, timeout=10, tail=1200, stop_on_status=False, interval=0.02)
        second_text = tui.out[mark:].decode("utf-8", "replace")
        require(f"bump:2 pid:{pid1} " in second_text, ("persistent pid mismatch", pid1, second_text[-600:]))
        # Interactive confirm callback from the persistent sidecar.
        mark = len(tui.out)
        tui.send(b"/ask\r")
        tui.wait(b"Background ask", start=mark, timeout=10, tail=1200, stop_on_status=False, interval=0.02)
        tui.send(b"\r")
        tui.wait(b"ask:1 confirmed:true value:", start=mark, timeout=10, tail=1600, stop_on_status=False, interval=0.02)
        # Interactive custom modal: host key/paste/mouse events update the document live.
        mark = len(tui.out)
        tui.send(b"/interactive\r")
        tui.wait(b"INTERACTIVE 0", start=mark, timeout=10, tail=1600, stop_on_status=False, interval=0.02)
        mark = len(tui.out)
        tui.send(b"x")
        tui.wait(b"1 key:x focus:item1", start=mark, timeout=10, tail=1600, stop_on_status=False, interval=0.02)
        mark = len(tui.out)
        tui.send(b"\x1b[<0;1;3M\x1b[<0;1;3m")
        tui.wait(b"enter focus:item2", start=mark, timeout=10, tail=1600, stop_on_status=False, interval=0.02)
        mark = len(tui.out)
        tui.send(b"\x1b")
        tui.wait(b"interactive:3 key:escape focus:item2", start=mark, timeout=10, tail=1600, stop_on_status=False, interval=0.02)
    finally:
        try:
            tui.close()
        except Exception:
            pass
    # TUI exit stops session daemons and cleans sockets.
    deadline = time.time() + 4.0
    sockets_dir = root / "agent/ext"
    while time.time() < deadline and sockets_dir.exists() and list(sockets_dir.glob("*.sock")):
        time.sleep(0.05)
    if sockets_dir.exists() and list(sockets_dir.glob("*.sock")):
        raise AssertionError(("extension host sockets left after TUI exit", list(sockets_dir.glob("*"))))
    print("ok: TUI persistent extension host checks")
    return 0


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


if __name__ == "__main__":
    raise SystemExit(main())
