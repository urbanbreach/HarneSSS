#!/usr/bin/env python3
"""Local PTY performance measurements for the terminal UI.

Measures startup, first paint, input-to-paint, streaming completion, large
bracketed paste, resize repaint, and interactive idle RSS against the built
harness binary. No network, credentials, or external reference comparison.
"""
from __future__ import annotations

import argparse
import json
import os
import select
import shutil
import time
from pathlib import Path

from pty_support import TuiProcess

ROOT = Path(__file__).resolve().parent.parent


class Session(TuiProcess):
    def __init__(self, binary: Path, args, cwd: Path, env: dict):
        super().__init__([str(binary)] + list(args), cwd, env)
        self.buf = self.out

    def drain(self):
        TuiProcess.read(self)

    def wait(self, marker: bytes, start: int, timeout: float = 8.0) -> float:
        began = time.monotonic()
        deadline = began + timeout
        while time.monotonic() < deadline:
            self.drain()
            if marker in self.buf[start:]:
                return time.monotonic() - began
            time.sleep(0.002)
        raise AssertionError(f"timeout waiting for {marker!r}; tail={bytes(self.buf[-400:])!r}")

    def rss_kib(self) -> int:
        status = Path(f"/proc/{self.pid}/status").read_text()
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
        return 0

    def close(self):
        super().close(quit_text=b"/quit\r", timeout=3)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=ROOT / "harness")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("/tmp/harnes-tui-perf.json"))
    args = parser.parse_args()
    root = Path("/tmp/harnes-tui-perf-root")
    if root.exists():
        shutil.rmtree(root)
    (root / "workspace").mkdir(parents=True)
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
    })
    for key in ("TMUX", "ZELLIJ", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        env.pop(key, None)

    samples = []
    for rep in range(args.reps):
        started = time.monotonic()
        s = Session(args.binary.resolve(), ["tui", "--fake"], root / "workspace", env)
        first = s.wait(b"HarneSSS", 0, timeout=10.0)
        startup_seconds = time.monotonic() - started
        s.wait(b"Press ctrl+o", 0, timeout=5.0)
        time.sleep(0.15)
        s.drain()
        idle_rss = s.rss_kib()

        mark = len(s.buf)
        s.send(b"/help\r")
        help_latency = s.wait(b"up/down history", mark)

        mark = len(s.buf)
        s.send(b"inspect\r")
        stream_latency = s.wait(b"Done", mark, timeout=10.0)

        s.send(b"\x1b[200~" + b"x" * 65536 + b"\x1b[201~")
        paste_mark = len(s.buf)
        paste_started = time.monotonic()
        # The paste event triggers a redraw; wait for the next encoded frame.
        paste_latency = s.wait(b"\x1b[", paste_mark, timeout=5.0)
        s.send(b"\x03")  # clear oversized composer text
        time.sleep(0.05)
        s.drain()

        resize_mark = len(s.buf)
        s.resize(100, 30)
        resize_started = time.monotonic()
        resize_latency = s.wait(b"\x1b[", resize_mark, timeout=5.0)
        resize_wall = time.monotonic() - resize_started
        _ = resize_latency
        s.drain()

        samples.append({
            "startup_seconds": round(startup_seconds, 4),
            "first_marker_seconds": round(first, 4),
            "idle_rss_kib": idle_rss,
            "help_input_to_paint_seconds": round(help_latency, 4),
            "streaming_turn_seconds": round(stream_latency, 4),
            "large_paste_seconds": round(paste_latency, 4),
            "resize_repaint_seconds": round(resize_wall, 4),
            "paste_elapsed_before_redraw": round(time.monotonic() - paste_started, 4),
        })
        s.close()

    def median(key):
        values = sorted(row[key] for row in samples)
        return values[len(values) // 2]

    summary = {
        key: {"median": median(key), "samples": [row[key] for row in samples]}
        for key in samples[0]
    }
    report = {
        "measurement_label": "single-host PTY wall clock; no external reference comparison or gate",
        "binary": str(args.binary.resolve()),
        "reps": args.reps,
        "samples": samples,
        "summary": summary,
        "note": "paste uses a 64 KiB bracketed payload; the terminal decoder caps larger bracketed paste at 1 MiB",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
