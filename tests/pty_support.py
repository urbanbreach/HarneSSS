"""Shared PTY process wrapper for Python TUI integration tests."""
from __future__ import annotations

import fcntl
import os
import pty
import select
import signal
import struct
import termios
import time
from pathlib import Path


def process_tree_pids(root_pid: int) -> list[int]:
    pids = [root_pid]
    for parent in pids:
        try:
            tasks = list(Path(f"/proc/{parent}/task").iterdir())
        except (FileNotFoundError, ProcessLookupError):
            continue
        for task in tasks:
            try:
                children = (task / "children").read_text().split()
            except (FileNotFoundError, ProcessLookupError):
                continue
            pids.extend(int(child) for child in children)
    return pids


class TuiProcess:
    def __init__(self, argv: list[str], cwd: str | Path, env: dict, *, cols: int = 80,
                 rows: int = 24, kill_group: bool = False) -> None:
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            os.execve(argv[0], argv, env)
        self.out = bytearray()
        self.status: int | None = None
        self.kill_group = kill_group
        self.resize(cols, rows)
        os.set_blocking(self.fd, False)

    def resize(self, cols: int, rows: int) -> None:
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def read(self) -> None:
        while select.select([self.fd], [], [], 0)[0]:
            try:
                chunk = os.read(self.fd, 65536)
            except (BlockingIOError, OSError):
                return
            if not chunk:
                return
            self.out.extend(chunk)

    def send(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            try:
                wrote = os.write(self.fd, view)
                view = view[wrote:]
            except BlockingIOError:
                select.select([], [self.fd], [], 0.2)
            except OSError:
                return

    def wait(self, marker: bytes, start: int = 0, timeout: float = 8.0, *,
             tail: int = 1000, stop_on_status: bool = True, check_status: bool = False,
             interval: float = 0.01) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if marker in self.out[start:]:
                return
            self.read()
            if marker in self.out[start:]:
                return
            if stop_on_status and self.status is not None:
                break
            if check_status:
                done, status = os.waitpid(self.pid, os.WNOHANG)
                if done:
                    self.status = status
                    break
            time.sleep(interval)
        raise AssertionError(f"missing {marker!r}; tail={bytes(self.out[-tail:])!r}")

    def settle(self, quiet: float = 0.08, timeout: float = 6.0, *, start: int = 0,
               require_growth: bool = False, raise_on_timeout: bool = False,
               stop_on_status: bool = True) -> None:
        deadline = time.monotonic() + timeout
        last = len(self.out)
        since = time.monotonic()
        while time.monotonic() < deadline:
            self.read()
            now = time.monotonic()
            if len(self.out) != last:
                last = len(self.out)
                since = now
            elif now - since >= quiet and (not require_growth or last > start):
                return
            if stop_on_status and self.status is not None:
                return
            time.sleep(0.01)
        if raise_on_timeout:
            raise AssertionError(f"TUI did not settle; tail={bytes(self.out[-1000:])!r}")

    def exit(self, timeout: float = 8.0) -> int:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.read()
            done, status = os.waitpid(self.pid, os.WNOHANG)
            if done:
                self.status = status
                return os.waitstatus_to_exitcode(status)
            time.sleep(0.01)
        raise AssertionError("TUI did not exit")

    def descendant_pids(self) -> list[int]:
        return process_tree_pids(self.pid)

    def descendant_cmdlines(self) -> bytes:
        raw = bytearray()
        for child in self.descendant_pids()[1:]:
            try:
                raw.extend(Path(f"/proc/{child}/cmdline").read_bytes())
            except (FileNotFoundError, ProcessLookupError):
                pass
        return bytes(raw)

    def close(self, *, quit_text: bytes | None = None, timeout: float = 4.0) -> None:
        if quit_text is not None and self.status is None:
            self.send(quit_text)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self.read()
                try:
                    done, status = os.waitpid(self.pid, os.WNOHANG)
                except ChildProcessError:
                    break
                if done:
                    self.status = status
                    break
                time.sleep(0.01)
        if self.status is None:
            try:
                if self.kill_group:
                    os.killpg(self.pid, signal.SIGKILL)
                else:
                    os.kill(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                self.status = os.waitpid(self.pid, 0)[1]
            except ChildProcessError:
                pass
        try:
            os.close(self.fd)
        except OSError:
            pass
