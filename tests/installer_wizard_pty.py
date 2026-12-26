#!/usr/bin/env python3
"""PTY check for the branded interactive installer questionnaire."""
from __future__ import annotations

import os
import pty
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()


def read_until(fd: int, needle: bytes, timeout: float = 10.0) -> bytes:
    data = b""
    deadline = time.monotonic() + timeout
    while needle not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"timed out waiting for {needle!r}; got {data[-400:]!r}")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        chunk = os.read(fd, 8192)
        if not chunk:
            raise AssertionError(f"EOF waiting for {needle!r}; got {data[-400:]!r}")
        data += chunk
    return data


def read_until_any(fd: int, needles: tuple[bytes, ...], timeout: float = 10.0) -> tuple[bytes, bytes]:
    data = b""
    deadline = time.monotonic() + timeout
    while True:
        for needle in needles:
            if needle in data:
                return data, needle
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"timed out waiting for {needles!r}; got {data[-400:]!r}")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        chunk = os.read(fd, 8192)
        if not chunk:
            raise AssertionError(f"EOF waiting for {needles!r}; got {data[-400:]!r}")
        data += chunk


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-wizard-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        ws.mkdir()
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(root / "home"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_STATE_HOME": str(root / "state"),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "TMPDIR": str(root / "tmp"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TERM": "xterm-256color",
        }
        for sub in ("home", "config", "state", "data", "cache", "tmp"):
            (root / sub).mkdir()
        master, slave = pty.openpty()
        proc = subprocess.Popen([str(BIN), "install"], cwd=ws, env=env, stdin=slave,
                                stdout=slave, stderr=slave, start_new_session=True)
        os.close(slave)
        captured = b""
        try:
            captured += read_until(master, b"Profile [2]: ")
            os.write(master, b"3\n")
            answered_optional = 0
            while answered_optional < 2:
                chunk, prompt = read_until_any(master, (b"): ", b"[y/N]: "))
                captured += chunk
                if prompt == b"): ":
                    os.write(master, b"\n")
                else:
                    os.write(master, b"n\n")
                    answered_optional += 1
            captured += read_until(master, b"[defer]: ")
            os.write(master, b"defer\n")
            captured += read_until(master, b"Selection summary")
            captured += read_until(master, b"apply this plan? [y/N]")
            os.write(master, b"n\n")
            while proc.poll() is None:
                ready, _, _ = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    captured += chunk
            proc.wait(timeout=10)
        finally:
            os.close(master)
            if proc.poll() is None:
                proc.kill()
        for needle in (b"HarneSSS Installer", b"full-parity", b"Purpose:", b"Selection summary",
                       b"footprint:", b"startup/RSS:", b"dependencies:", b"trust:",
                       b"provider setup: deferred"):
            assert needle in captured, (needle, captured[-1200:])
        assert proc.returncode != 0, proc.returncode
        assert not (root / "config" / "harness" / "installer.json").exists()
        assert not (root / "config" / "harness" / "extensions.lock").exists()
    print("ok: installer wizard PTY check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
