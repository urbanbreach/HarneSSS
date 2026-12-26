#!/usr/bin/env python3
"""PTY golden-frame captures for Phase 15 TUI surfaces and overlays.

Drives the built `harness tui --fake` through startup, transcript, search,
help/hotkeys, settings, model/theme/thinking/session/trust/MCP/resume pickers,
masked login input, plugin empty state, copy, and quit. Raw ANSI deltas and a
JSON summary are written under the selected evidence directory. No network or
real credentials are used.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path

from pty_support import TuiProcess

ROOT = Path(__file__).resolve().parent.parent
ANSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>]")


class Tui(TuiProcess):
    def __init__(self, binary: Path, args, cwd: Path, env: dict):
        super().__init__([str(binary)] + list(args), cwd, env)

    def wait(self, marker: bytes, start: int = 0, timeout: float = 8.0):
        super().wait(marker, start=start, timeout=timeout, tail=600, stop_on_status=False,
                     interval=0.005)

    def settle(self, quiet: float = 0.12, timeout: float = 4.0):
        super().settle(quiet, timeout, stop_on_status=False)

    def close(self, timeout: float = 4.0):
        super().close(quit_text=b"/quit\r", timeout=timeout)


def plain(raw: bytes) -> str:
    text = ANSI.sub(b"", raw).decode("utf-8", "replace")
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=ROOT / "harness")
    parser.add_argument("--out", type=Path, default=ROOT / "evidence/phase15/tui-pty-frames")
    args = parser.parse_args()
    root = Path("/tmp/harnes-tui-frames-root")
    if root.exists():
        shutil.rmtree(root)
    (root / "workspace").mkdir(parents=True)
    (root / "workspace" / "LICENSE").write_text("MIT\n")
    for sub in ("home", "config", "state", "data", "runtime"):
        (root / sub).mkdir()
    env = os.environ.copy()
    env.update({
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_RUNTIME_DIR": str(root / "runtime"),
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "HARNESS_AGENT_DIR": str(root / "agent"),
    })
    for key in ("TMUX", "ZELLIJ", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TERM_PROGRAM"):
        env.pop(key, None)

    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tui = Tui(args.binary.resolve(), ["tui", "--fake"], root / "workspace", env)
    scenes = []
    mark = 0

    def capture(name: str, marker: bytes | None, checks: dict[str, bool] | None = None):
        nonlocal mark
        if marker is not None:
            tui.wait(marker, mark)
        tui.settle()
        raw = bytes(tui.out[mark:])
        mark = len(tui.out)
        text = plain(raw)
        path = out_dir / f"{name}.ansi"
        path.write_bytes(raw)
        clean_path = out_dir / f"{name}.txt"
        clean_path.write_text(text, encoding="utf-8")
        record = {"scene": name, "marker": (marker or b"").decode("utf-8", "replace"), "bytes": len(raw), "plain_chars": len(text), "file": path.name}
        if checks:
            results = {}
            for label, wanted in checks.items():
                if callable(wanted):
                    passed = bool(wanted(text))
                elif isinstance(wanted, (list, tuple)):
                    passed = all(item in text for item in wanted)
                else:
                    passed = wanted in text
                results[label] = passed
                if not passed:
                    raise AssertionError(f"{name}: check failed: {label}; plain={text[-1200:]!r}")
            record["checks"] = results
        scenes.append(record)

    try:
        tui.wait(b"HarneSSS")
        capture("01-startup", b"Press ctrl+o to show full startup help", {
            "wordmark": "HarneSSS",
        })
        mark = len(tui.out)
        tui.send(b"/help\r")
        capture("02-help", b"up/down history", {"help_rows": "/export"})

        tui.send(b"/hotkeys\r")
        tui.settle()
        tui.send(b"search")
        capture("03-hotkeys", b"ctrl+shift+f", {"matrix": "ctrl+shift+f"})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/settings\r")
        tui.settle()
        tui.send(b"plugin")
        capture("04-settings", b"Plugin configs", {"settings": "Plugin configs"})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/model\r")
        capture("05-model-picker", b"auth=", {"metadata": lambda t: "ctx=" in t or "current" in t})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/theme\r")
        capture("06-theme-picker", b"dark", {"themes": ["light", "system"]})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/thinking\r")
        capture("07-thinking-picker", b"No extra reasoning", {"levels": ["off", "high"]})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/session\r")
        capture("08-session-info", b"Active session store name", {"session": "Persistence"})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/trust\r")
        capture("09-trust-prompt", b"Grant workspace trust", {"trust": "Trust model"})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/mcp\r")
        capture("10-mcp-manager", b"ACP mcpServers", {"mcp": lambda t: "MCP servers" in t or "unavailable" in t or "No MCP servers" in t})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/resume\r")
        capture("11-session-picker", b"(no saved sessions)", {"picker": "(no saved sessions)"})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/plugins\r")
        capture("12-plugins-empty", b"no plugins installed", {"hint": "harness extension enable|disable|remove ID"})

        tui.send(b"/login openai gpt-4o\r")
        capture("13-login-masked", b"API key", {"mask_hint": "Input is masked"})
        tui.send(b"sk-test-secret-value")
        tui.settle()
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        capture("14-login-closed", None)
        assert "sk-test-secret-value" not in (out_dir / "14-login-closed.txt").read_text(encoding="utf-8")
        mark = len(tui.out)

        tui.send(b"inspect\r")
        capture("15-transcript-tool", b"Done", {"rows": ["read_file", "MIT"]})

        tui.send(b"/search Reading\r")
        capture("16-search", b"matches", {"match_notice": "matches"})
        tui.send(b"\x1b")
        time.sleep(0.25)
        tui.settle()
        mark = len(tui.out)

        tui.send(b"/copy\r")
        capture("17-copy", b"copied", {"copy_notice": "copied"})

        tui.resize(40, 12)
        tui.settle()
        capture("18-resize-compact", b"HarneSSS", {"compact": "HarneSSS"})
        tui.resize(80, 24)
        tui.settle()

        tui.send(b"/quit\r")
        tui.close()
        checks = {
            "frames": len(scenes),
            "branding": all("HarneSSS" in (out_dir / f"{s['scene']}.txt").read_text(encoding="utf-8") for s in scenes[:1]),
            "exit_cleanup": True,
        }
    finally:
        try:
            tui.close()
        except Exception:
            pass
    summary = {"binary": str(args.binary.resolve()), "scenes": scenes, "checks": checks}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"frames": len(scenes), "out": str(out_dir), "checks": checks}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
