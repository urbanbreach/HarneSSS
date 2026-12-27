#!/usr/bin/env python3
"""Interleaved comparative benchmark of agent CLIs and their terminal UIs.

Compares HarneSSS (`./harness`) against locally installed reference agents
named by opaque labels in an external host-local manifest.  The manifest is
read from `HARNES_AGENT_REFS_JSON`, `$HARNES_REF_ROOT/agents.json`, or
`bench/agents.json` (in that order of preference).  Reference labels and
paths never live in this repository; reports contain labels, versions, and
SHA-256 digests only, with no absolute paths.

Equivalent, non-network operations measured:

  * CLI --version and --help spawn wall time (warm HOME / fresh HOME per rep)
  * TUI time to first visible frame in a PTY with a fresh profile
  * TUI idle RSS after a fixed interval (main process and process tree)
  * TUI input redraw latency (one harmless printable keypress)
  * executable size (implementation binary for wrapper scripts)

Every child runs with an allowlisted environment pointing at an isolated
HOME/XDG tree created under a temporary directory, a dead-port HTTP(S) proxy
tripwire, and no real credentials.  CLI runs use bench/runner.c (posix_spawn
+ wait4 + CLOCK_MONOTONIC, output captured and verified byte-for-byte); TUI
runs use a PTY with a minimal terminal-query responder so setup screens can
complete.  Measured children are pinned to one CPU.  Repetition order is
shuffled per repetition with a recorded deterministic seed.  The page cache
is never dropped; fresh-HOME measures fresh configuration state, not cold
page cache.  No model inference or network request is invoked.
"""
import argparse
import fcntl
import json
import os
import pty
import random
import re
import select
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import termios
import time
import zlib
from pathlib import Path

import bench_support

PROJECT = Path(__file__).resolve().parent.parent
HARNESS_LABEL = "harness"
MANIFEST_ENV = "HARNES_AGENT_REFS_JSON"
REF_ROOT_ENV = "HARNES_REF_ROOT"
DEFAULT_REF_ROOT = "/tmp/harnes-refs"
HARNESS_TUI_ARGS = ["tui", "--fake"]
DEFAULT_OUT = "evidence/benchmarks/agents-final.json"
DEFAULT_REPS = 11
COLS, ROWS = 100, 30
SETTLE_SECONDS = 0.30
FIRST_FRAME_TIMEOUT = 15.0
INPUT_TIMEOUT = 1.5
FASTEST_SET_TOLERANCE = 1.05
INPUT_KEY = b"a"

TRIPWIRE = {
    "http_proxy": "http://127.0.0.1:9",
    "https_proxy": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "ALL_PROXY": "http://127.0.0.1:9",
    "all_proxy": "http://127.0.0.1:9",
}

ANSI_RE = re.compile(
    rb"\x1b\[[0-?]*[ -/]*[@-~]"             # CSI
    rb"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC
    rb"|\x1b[P^_][^\x1b]*(?:\x1b\\)"        # DCS / PM / APC
    rb"|\x1b[ -/]*[0-~]"                    # other ESC (e.g. ESC 7/8, ESC ( B)
)

METHODOLOGY = {
    "version_warm_ms": (
        "Wall time (ms) of `--version` with a warm, pre-initialised isolated "
        "HOME/XDG tree (one warmup run per label before timing); measured by "
        "bench/runner.c (posix_spawn + wait4, CLOCK_MONOTONIC). Output must be "
        "exit 0, nonempty, stderr-empty, byte-identical to preflight on every "
        "rep, and distinct across labels. Lower is better."
    ),
    "version_fresh_home_ms": (
        "Wall time (ms) of `--version` with a brand-new isolated HOME/XDG tree "
        "created for every repetition (config dirs empty before the spawn; "
        "warm OS page cache, not cold cache); measured by bench/runner.c. "
        "Output verified as in version_warm_ms. Lower is better."
    ),
    "help_warm_ms": (
        "Wall time (ms) of `--help` with a warm, pre-initialised isolated "
        "HOME/XDG tree; measured by bench/runner.c. Output must be exit 0, "
        "nonempty, stderr-empty, and byte-identical to preflight on every rep. "
        "Lower is better."
    ),
    "tui_first_frame_ms": (
        "PTY wall time (ms) from fork() to the first output chunk containing "
        "visible printed content after stripping ANSI escape sequences, with a "
        "fresh isolated profile per rep (setup/login screens count; terminal "
        "queries are answered automatically so setup can complete). Raw time "
        "to the very first byte of any output is recorded separately as "
        "first_output_ms. Lower is better."
    ),
    "tui_idle_rss_kib": (
        "Kibibytes of resident memory sampled after the TUI has been allowed "
        "to settle and idle for the configured --idle-seconds (default 2.0 s) "
        "since first frame. Primary value is the sum of VmRSS over the "
        "launcher/runtime process tree (for wrapper setups this follows the "
        "implementation process); main-process VmRSS and per-pid rows are "
        "recorded in raw samples. Fresh isolated profile per rep. Lower is better."
    ),
    "tui_input_redraw_ms": (
        "PTY wall time (ms) from writing one harmless printable key (`a`) "
        "after the first frame has settled (0.3 s of output quiet) to the "
        "first subsequent output chunk containing visible printed content "
        "(ANSI escape sequences stripped; terminal query chunks are answered "
        "and excluded). Timeout 1.5 s -> N/A for that rep. Lower is better."
    ),
    "binary_size_bytes": (
        "On-disk size in bytes of the executable actually run. If the "
        "executable is a small shell launcher, the implementation binary "
        "named by its exec line is measured and both launcher and "
        "implementation sizes/SHA-256 digests are recorded, without paths. "
        "Lower is better."
    ),
}


def sha256_bytes(data):
    return bench_support.bytes_sha256(data)


def sha256_file(path):
    return bench_support.file_sha256(str(path))


def has_visible(data):
    """True when an output chunk has printable content beyond ANSI escapes."""
    stripped = ANSI_RE.sub(b"", data)
    return any(0x21 <= byte <= 0x7E or byte >= 0x80 for byte in stripped)


def respond_to_queries(fd, data):
    """Answer common terminal capability queries so TUIs can finish setup."""
    replies = bytearray()
    for _ in re.finditer(rb"\x1b\[6n", data):  # DSR cursor position
        replies += b"\x1b[1;1R"
    for _ in re.finditer(rb"\x1b\[0?c", data):  # DA primary device attributes
        replies += b"\x1b[?62;1c"
    for _ in re.finditer(rb"\x1b\]10;\?(?:\x07|\x1b\\)", data):  # fg color
        replies += b"\x1b]10;rgb:ffff/ffff/ffff\x07"
    for _ in re.finditer(rb"\x1b\]11;\?(?:\x07|\x1b\\)", data):  # bg color
        replies += b"\x1b]11;rgb:0000/0000/0000\x07"
    for match in re.finditer(rb"\x1b\]4;(\d+);\?(?:\x07|\x1b\\)", data):
        replies += b"\x1b]4;" + match.group(1) + b";rgb:8080/8080/8080\x07"
    if replies:
        try:
            os.write(fd, bytes(replies))
        except OSError:
            pass


def manifest_path():
    override = os.environ.get(MANIFEST_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    ref_root = os.environ.get(REF_ROOT_ENV, "").strip() or DEFAULT_REF_ROOT
    candidate = Path(ref_root).expanduser() / "agents.json"
    if candidate.is_file():
        return candidate
    return PROJECT / "bench" / "agents.json"


def load_reference_specs(*, allow_missing=False):
    """Load opaque reference labels from the host-local manifest.

    Manifest shape:
      {"refs": [{"name": "reference-a", "path": "...", "version": "...",
                 "tui_args": [], "env": {"KEY": "value"}}]}
    `{root}` inside env values expands to the per-rep isolated profile root.
    """
    path = manifest_path()
    if not path.is_file():
        if allow_missing:
            return {}
        raise SystemExit(
            f"agent reference manifest not found: {path}\n"
            f"set {MANIFEST_ENV} or ${REF_ROOT_ENV}/agents.json "
            "(or place bench/agents.json); see bench/agent_benchmarks.md"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise SystemExit(f"invalid agent reference manifest JSON: {error}") from error
    rows = data.get("refs")
    if not isinstance(rows, list) or not rows:
        raise SystemExit("agent reference manifest must contain a non-empty 'refs' list")
    specs = {}
    for row in rows:
        if not isinstance(row, dict):
            raise SystemExit("agent reference manifest entries must be objects")
        name = row.get("name")
        if not isinstance(name, str) or not name or name == HARNESS_LABEL:
            raise SystemExit(
                f"reference manifest label must be nonempty and not {HARNESS_LABEL!r}"
            )
        if name in specs:
            raise SystemExit(f"duplicate reference label in manifest: {name}")
        exe = row.get("path")
        if not isinstance(exe, str) or not exe:
            raise SystemExit(f"reference {name}: missing path")
        version = row.get("version", "")
        if not isinstance(version, str):
            raise SystemExit(f"reference {name}: version must be a string")
        tui_args = row.get("tui_args", [])
        if not isinstance(tui_args, list) or not all(isinstance(a, str) for a in tui_args):
            raise SystemExit(f"reference {name}: tui_args must be a list of strings")
        env = row.get("env", {})
        if not isinstance(env, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            raise SystemExit(f"reference {name}: env must map strings to strings")
        specs[name] = {
            "label": name,
            "path": exe,
            "version": version,
            "tui_args": list(tui_args),
            "env": dict(env),
        }
    return specs


def create_profile(tool):
    root = Path(tempfile.mkdtemp(prefix=f"agent-bench-{tool}-", dir="/tmp"))
    for name in ("home", "config", "data", "cache", "state", "runtime",
                 "tmp", "workspace", "harness-agent", "agent-config",
                 "agent-sessions"):
        (root / name).mkdir()
    return root


def profile_env(tool, root, term, spec_env=None):
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_RUNTIME_DIR": str(root / "runtime"),
        "TMPDIR": str(root / "tmp"),
        "TERM": term,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "DO_NOT_TRACK": "1",
        "NO_UPDATE_NOTIFIER": "1",
    }
    if term == "dumb":
        env["NO_COLOR"] = "1"
    else:
        env["COLORTERM"] = "truecolor"
    env.update(TRIPWIRE)
    if tool == HARNESS_LABEL:
        env["HARNESS_AGENT_DIR"] = str(root / "harness-agent")
    elif spec_env:
        for key, value in spec_env.items():
            env[key] = value.replace("{root}", str(root))
    return env


def resolve_implementation(path):
    """Follow a tiny shell launcher to the real binary when identifiable."""
    path = Path(path).resolve()
    try:
        raw = path.read_bytes()
    except OSError:
        return path, None
    if len(raw) <= 4096 and raw.startswith(b"#!"):
        text = raw.decode("utf-8", "replace")
        match = re.search(r"(?:^|\n)\s*exec\s+(\S+)", text)
        if match:
            target = Path(match.group(1))
            if not target.is_absolute():
                target = path.parent / target
            target = target.resolve()
            if target.is_file() and os.access(target, os.X_OK):
                return target, "implementation binary named by shell launcher exec line"
    return path, None


def read_vmrss_kib(pid):
    try:
        text = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    return None


class PtyApp:
    """Minimal PTY driver that pins the child and answers terminal queries."""

    def __init__(self, argv, cwd, env, cpu, cols=COLS, rows=ROWS):
        self.argv = [str(arg) for arg in argv]
        self.start = time.perf_counter()
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                if cpu is not None:
                    os.sched_setaffinity(0, {cpu})
                os.chdir(str(cwd))
                os.execve(self.argv[0], self.argv, env)
            except BaseException:  # noqa: BLE001 - child must not return
                os._exit(127)
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass
        os.set_blocking(self.fd, False)
        self.status = None
        self.eof = False
        self.out = bytearray()

    def _reap(self):
        if self.status is not None:
            return
        try:
            done, status = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            return
        except OSError:
            return
        if done:
            self.status = os.waitstatus_to_exitcode(status)

    def read_once(self, block=0.0):
        if self.eof:
            return b""
        try:
            ready = select.select([self.fd], [], [], block)[0]
        except (OSError, ValueError):
            self.eof = True
            self._reap()
            return b""
        if not ready:
            return b""
        try:
            data = os.read(self.fd, 65536)
        except (BlockingIOError, InterruptedError):
            return b""
        except OSError:
            self.eof = True
            self._reap()
            return b""
        if not data:
            self.eof = True
            self._reap()
            return b""
        self.out.extend(data)
        respond_to_queries(self.fd, data)
        return data

    def send(self, data):
        view = memoryview(data)
        deadline = time.perf_counter() + 1.0
        while view:
            try:
                wrote = os.write(self.fd, view)
                view = view[wrote:]
            except (BlockingIOError, InterruptedError):
                if time.perf_counter() > deadline:
                    return False
                select.select([], [self.fd], [], 0.05)
            except OSError:
                return False
        return True

    def exited(self):
        self._reap()
        return self.status is not None

    def wait_first_frame(self, timeout):
        deadline = self.start + timeout
        first_output = None
        first_visible = None
        while time.perf_counter() < deadline:
            data = self.read_once(0.005)
            if data:
                elapsed = time.perf_counter() - self.start
                if first_output is None:
                    first_output = elapsed
                if has_visible(data):
                    first_visible = elapsed
                    break
            elif self.exited() or self.eof:
                break
        return {
            "first_frame_s": first_visible,
            "first_output_s": first_output,
            "exit_code": self.status,
        }

    def settle(self, quiet=SETTLE_SECONDS, timeout=3.0):
        deadline = time.perf_counter() + timeout
        last = time.perf_counter()
        while time.perf_counter() < deadline:
            data = self.read_once(0.005)
            if data:
                last = time.perf_counter()
            elif self.exited() or self.eof:
                return False
            elif time.perf_counter() - last >= quiet:
                return True
        return False

    def drain(self):
        while self.read_once(0.0):
            pass

    def measure_input(self, key=INPUT_KEY, timeout=INPUT_TIMEOUT):
        self.drain()
        if self.exited():
            return {"input_ms": None, "input_first_chunk_ms": None,
                    "input_visible_sample_bytes": None,
                    "input_visible_sample_sha256": None, "input_sent": False}
        started = time.perf_counter()
        if not self.send(key):
            return {"input_ms": None, "input_first_chunk_ms": None,
                    "input_visible_sample_bytes": None,
                    "input_visible_sample_sha256": None, "input_sent": False}
        first_chunk = None
        first_visible = None
        sample_bytes = None
        sample_sha = None
        deadline = started + timeout
        while time.perf_counter() < deadline:
            data = self.read_once(0.001)
            if data:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                if first_chunk is None:
                    first_chunk = elapsed_ms
                if has_visible(data):
                    first_visible = elapsed_ms
                    sample = bytes(data[:120])
                    sample_bytes = len(sample)
                    sample_sha = sha256_bytes(sample)
                    break
            elif self.exited() or self.eof:
                break
        return {"input_ms": first_visible, "input_first_chunk_ms": first_chunk,
                "input_visible_sample_bytes": sample_bytes,
                "input_visible_sample_sha256": sample_sha, "input_sent": True}

    def idle_rss(self, not_before):
        while time.perf_counter() < not_before:
            self.read_once(min(0.01, max(0.0, not_before - time.perf_counter())))
        self.drain()
        main_rss = read_vmrss_kib(self.pid)
        tree_total, rows = bench_support.tree_rss_kib(self.pid)
        return {
            "rss_kib": tree_total if tree_total else main_rss,
            "main_rss_kib": main_rss,
            "process_rss_kib": rows,
        }

    def close(self):
        if self.status is None:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except OSError:
                try:
                    os.kill(self.pid, signal.SIGKILL)
                except OSError:
                    pass
        if self.status is None:
            try:
                _, status = os.waitpid(self.pid, 0)
                self.status = os.waitstatus_to_exitcode(status)
            except (ChildProcessError, OSError):
                pass
        try:
            os.close(self.fd)
        except OSError:
            pass


class Runner:
    def __init__(self, bench_root):
        self.bench_root = bench_root
        self.path = bench_support.build_runner(
            PROJECT / "bench" / "runner.c", bench_root / "runner",
            cc=os.environ.get("CC", "cc"),
            cflags=("-O2", "-Wall", "-Wextra"),
        )
        self.capture_dir = bench_root / "captures"
        self.capture_dir.mkdir(parents=True, exist_ok=True)

    def run(self, argv, env, cwd, cpu):
        run_env = dict(env)
        run_env["HARNES_CAPTURE_DIR"] = str(self.capture_dir)
        if cpu is not None:
            run_env["HARNES_CPU_PIN"] = str(cpu)
        try:
            proc = subprocess.run(
                [str(self.path), *[str(arg) for arg in argv]],
                env=run_env, cwd=str(cwd), capture_output=True, timeout=60,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"runner timed out: {' '.join(map(str, argv))}") from error
        if proc.returncode != 0:
            raise RuntimeError(
                f"runner failed rc={proc.returncode}: {' '.join(map(str, argv))} "
                f"stderr={proc.stderr.decode('utf-8', 'replace')[:400]!r}"
            )
        try:
            info = json.loads(proc.stdout)
        except json.JSONDecodeError as error:
            raise RuntimeError(f"runner returned invalid JSON: {proc.stdout[:400]!r}") from error
        out_path = Path(info["stdout_path"])
        err_path = Path(info["stderr_path"])
        try:
            stdout = out_path.read_bytes()
            stderr = err_path.read_bytes()
        finally:
            for path in (out_path, err_path):
                try:
                    path.unlink()
                except OSError:
                    pass
        if len(stdout) != info["stdout_bytes"] or len(stderr) != info["stderr_bytes"]:
            raise RuntimeError(f"runner capture size mismatch for {argv[0]}")
        return {
            "wall_ms": info["wall_ns"] / 1_000_000.0,
            "maxrss_kb": info["maxrss_kb"],
            "cpu_ms": info["cpu_us"] / 1000.0,
            "exit_code": info["exit_code"],
            "stdout": stdout,
            "stderr": stderr,
        }


def make_orders(tools, reps, label):
    seed = zlib.crc32(label.encode())
    rng = random.Random(seed)
    orders = []
    for _ in range(reps):
        order = list(tools)
        rng.shuffle(order)
        orders.append(order)
    return orders, {
        "label": label,
        "seed": seed,
        "seed_algorithm": "zlib.crc32(label.encode('utf-8'))",
        "shuffle": "random.Random(seed); shuffle(list(tools)) once per rep",
    }


def validate_cli_result(tool, metric, result, expected_stdout):
    label = f"{tool} {metric}"
    if result["exit_code"] != 0:
        raise SystemExit(
            f"{label}: exit code {result['exit_code']} != 0 "
            f"stderr={result['stderr'][:300]!r}"
        )
    if not result["stdout"].strip():
        raise SystemExit(f"{label}: empty stdout")
    if result["stderr"]:
        raise SystemExit(f"{label}: unexpected stderr={result['stderr'][:300]!r}")
    if expected_stdout is not None and result["stdout"] != expected_stdout:
        raise SystemExit(
            f"{label}: output changed from preflight "
            f"(preflight sha256={sha256_bytes(expected_stdout)}, "
            f"got sha256={sha256_bytes(result['stdout'])})"
        )


def collect_cli_metric(name, args_list, active, orders, paths, runner, cpu,
                       warm_profiles, fresh_profiles, expected_stdout,
                       ref_envs):
    samples = {tool: [] for tool in active}
    maxrss = {tool: [] for tool in active}
    cpu_ms = {tool: [] for tool in active}
    for order in orders:
        for tool in order:
            spec_env = ref_envs.get(tool)
            if fresh_profiles:
                root = create_profile(tool)
                env = profile_env(tool, root, "dumb", spec_env)
                cwd = root / "workspace"
                try:
                    result = runner.run([paths[tool], *args_list], env, cwd, cpu)
                finally:
                    shutil.rmtree(root, ignore_errors=True)
            else:
                root = warm_profiles[tool]
                env = profile_env(tool, root, "dumb", spec_env)
                cwd = root / "workspace"
                result = runner.run([paths[tool], *args_list], env, cwd, cpu)
            validate_cli_result(tool, name, result, expected_stdout[tool])
            samples[tool].append(result["wall_ms"])
            maxrss[tool].append(result["maxrss_kb"])
            cpu_ms[tool].append(result["cpu_ms"])
    return {
        "samples_ms": samples,
        "orders": orders,
        "secondary": {
            "maxrss_kb_samples": maxrss,
            "cpu_ms_samples": cpu_ms,
        },
    }


def run_tui_once(tool, path, tui_args, cpu, idle_seconds, spec_env=None,
                 first_frame_timeout=FIRST_FRAME_TIMEOUT):
    root = create_profile(tool)
    app = None
    try:
        env = profile_env(tool, root, "xterm-256color", spec_env)
        argv = [str(path), *tui_args]
        app = PtyApp(argv, root / "workspace", env, cpu)
        frame = app.wait_first_frame(first_frame_timeout)
        sample = {
            "first_output_ms": (frame["first_output_s"] * 1000.0
                                if frame["first_output_s"] is not None else None),
            "first_frame_ms": (frame["first_frame_s"] * 1000.0
                               if frame["first_frame_s"] is not None else None),
            "exit_code_after_first_frame": frame["exit_code"],
            "settled": False,
            "input_ms": None,
            "input_first_chunk_ms": None,
            "input_visible_sample_bytes": None,
            "input_visible_sample_sha256": None,
            "rss_kib": None,
            "main_rss_kib": None,
            "process_rss_kib": None,
            "error": None,
        }
        if frame["first_frame_s"] is None:
            sample["error"] = (
                f"no visible TUI output within {first_frame_timeout:.1f}s "
                f"(first_output_ms={sample['first_output_ms']}, "
                f"exit_code={frame['exit_code']})"
            )
            return sample
        sample["settled"] = app.settle()
        if not sample["settled"]:
            sample["exit_code_after_first_frame"] = app.status
            if app.exited() or app.eof:
                sample["error"] = (
                    "TUI exited before settling after first frame "
                    f"(exit_code={app.status})"
                )
            else:
                sample["error"] = "TUI did not settle within timeout"
            return sample
        if app.exited() or app.eof:
            sample["exit_code_after_first_frame"] = app.status
            sample["error"] = (
                f"TUI exited before input measurement (exit_code={app.status})"
            )
            return sample
        input_result = app.measure_input()
        sample.update(input_result)
        if app.exited() or app.eof:
            sample["exit_code_after_first_frame"] = app.status
            sample["error"] = (
                f"TUI exited during input measurement (exit_code={app.status})"
            )
            return sample
        if sample["input_ms"] is None:
            sample["error"] = (
                f"no visible TUI input redraw within {INPUT_TIMEOUT:.1f}s"
            )
            return sample
        # Let the process idle for idle_seconds measured from first frame.
        first_frame_abs = app.start + frame["first_frame_s"]
        rss = app.idle_rss(first_frame_abs + idle_seconds)
        sample.update(rss)
        if app.exited() or app.eof:
            sample["exit_code_after_first_frame"] = app.status
            sample["error"] = (
                f"TUI exited during idle RSS wait (exit_code={app.status})"
            )
        elif sample["rss_kib"] is None:
            sample["error"] = "TUI exited before idle RSS sample"
        return sample
    except Exception as error:  # noqa: BLE001 - record per-rep TUI failure
        return {
            "first_output_ms": None, "first_frame_ms": None,
            "exit_code_after_first_frame": None, "settled": False,
            "input_ms": None, "input_first_chunk_ms": None,
            "input_visible_sample_bytes": None,
            "input_visible_sample_sha256": None, "rss_kib": None,
            "main_rss_kib": None, "process_rss_kib": None,
            "error": f"{type(error).__name__}: TUI session failed",
        }
    finally:
        if app is not None:
            app.close()
        shutil.rmtree(root, ignore_errors=True)


TUI_REQUIRED_FIELDS = ("first_frame_ms", "input_ms", "rss_kib")


def tui_sample_usable(sample):
    if not isinstance(sample, dict) or sample.get("error") is not None:
        return False
    if sample.get("settled") is not True:
        return False
    return all(sample.get(field) is not None for field in TUI_REQUIRED_FIELDS)


def summarize_tui_metric(samples, key, tool_meta):
    aligned = []
    excluded = []
    values = []
    for index, sample in enumerate(samples):
        reason = None
        raw_value = None
        if not isinstance(sample, dict):
            reason = "missing sample"
        else:
            raw_value = sample.get(key)
            error = sample.get("error")
            if error:
                reason = str(error)
            elif sample.get("settled") is not True:
                reason = "TUI did not settle"
            else:
                for field in TUI_REQUIRED_FIELDS:
                    if sample.get(field) is None:
                        reason = f"missing successful {field}"
                        break
            if reason is None:
                value = sample.get(key)
                if (not isinstance(value, (int, float)) or isinstance(value, bool)
                        or value <= 0):
                    reason = f"invalid {key} value"
        if reason is not None:
            aligned.append(None)
            excluded.append({"rep": index, "reason": reason,
                             "value": raw_value})
            continue
        value = sample.get(key)
        aligned.append(value)
        values.append(value)
    row = summarize_tool_samples(aligned, tool_meta)
    row["excluded"] = excluded
    if excluded:
        row["status"] = "partial" if values else "unavailable"
        if not values:
            reasons = sorted({entry["reason"] for entry in excluded})
            row["reason"] = (
                "no usable TUI samples: " + "; ".join(reasons)
                if len(reasons) <= 3 else
                f"no usable TUI samples ({len(excluded)} excluded): {reasons[0]}"
            )
    return row


def summarize_tool_samples(samples, tool_meta):
    values = [value for value in samples if value is not None]
    missing = len(samples) - len(values)
    if not values:
        return {
            "tool": tool_meta,
            "status": "unavailable",
            "n": 0,
            "missing": missing,
            "samples": samples,
            "median": None,
            "p95": None,
            "min": None,
            "max": None,
        }
    ordered = sorted(values)
    return {
        "tool": tool_meta,
        "status": "ok" if missing == 0 else "partial",
        "n": len(values),
        "missing": missing,
        "samples": samples,
        "min": ordered[0],
        "median": statistics.median(ordered),
        "p95": bench_support.nearest_rank_percentile(ordered, 95),
        "max": ordered[-1],
    }


def finalize_metric(name, unit, rows, orders=None, orders_meta=None, extra=None):
    available = {
        tool: row for tool, row in rows.items()
        if row["status"] != "unavailable" and row["median"] is not None
    }
    if available:
        best = min(row["median"] for row in available.values())
        winner = min(available, key=lambda tool: (available[tool]["median"], tool))
        fastest = sorted(
            (tool for tool, row in available.items()
             if row["median"] <= best * FASTEST_SET_TOLERANCE),
            key=lambda tool: (available[tool]["median"], tool),
        )
    else:
        best = None
        winner = None
        fastest = []
    metric = {
        "unit": unit,
        "lower_is_better": True,
        "methodology": METHODOLOGY[name],
        "fastest_set_tolerance": FASTEST_SET_TOLERANCE,
        "fastest_set": fastest,
        "winner": winner,
        "tools": rows,
    }
    if orders is not None:
        metric["orders"] = orders
    if orders_meta is not None:
        metric["orders_meta"] = orders_meta
    if extra:
        metric.update(extra)
    return metric


def print_table(active, metrics, report):
    print(f"Agent benchmark: reps={report['reps']} cpu_pin={report['cpu_pin']} "
          f"labels={','.join(active)}")
    headers = ["metric", "unit"] + active + ["winner"]
    rows = []
    for name, metric in metrics.items():
        unit = metric["unit"]
        row = [name, unit]
        for tool in active:
            entry = metric["tools"].get(tool)
            value = entry.get("median") if entry else None
            if value is None:
                row.append("N/A")
            elif unit == "ms":
                row.append(f"{value:.3f}")
            else:
                row.append(f"{value:.0f}")
        row.append(metric["winner"] or "N/A")
        rows.append(row)
    widths = [max(len(str(cell)) for cell in column)
              for column in zip(headers, *rows)]
    fmt = "  ".join(f"{{:<{width}}}" for width in widths)
    print(fmt.format(*headers))
    print(fmt.format(*["-" * width for width in widths]))
    for row in rows:
        print(fmt.format(*row))
    summary = report["summary"]
    print("wins:", ", ".join(f"{tool}={summary['winner_counts'].get(tool, 0)}"
                             for tool in active))
    print("in fastest set (<=5%):", ", ".join(
        f"{tool}={summary['fastest_set_counts'].get(tool, 0)}" for tool in active))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reps", type=int, default=DEFAULT_REPS,
                        help=f"repetitions per label per benchmark (default {DEFAULT_REPS})")
    parser.add_argument("--tools", default=None,
                        help="comma-separated subset of harness and reference "
                             "labels from the external manifest (default: all)")
    parser.add_argument("--out", type=Path, default=Path(DEFAULT_OUT),
                        help=f"JSON report path (default {DEFAULT_OUT})")
    parser.add_argument("--harness", type=Path, default=None,
                        help="path to HarneSSS binary (default ./harness)")
    parser.add_argument("--skip-tui", action="store_true",
                        help="skip all PTY TUI benchmarks")
    parser.add_argument("--idle-seconds", type=float, default=2.0,
                        help="TUI idle interval before RSS sample (default 2.0)")
    args = parser.parse_args(argv)
    if args.reps < 1:
        raise SystemExit("--reps must be positive")
    if args.idle_seconds < 0:
        raise SystemExit("--idle-seconds must be non-negative")

    requested_labels = None
    if args.tools is not None:
        requested_labels = []
        for name in args.tools.split(","):
            name = name.strip()
            if not name:
                continue
            if name in requested_labels:
                raise SystemExit(f"duplicate --tools entry: {name}")
            requested_labels.append(name)
        if not requested_labels:
            raise SystemExit("--tools selected no labels")

    only_harness = requested_labels is not None and requested_labels == [HARNESS_LABEL]
    ref_specs = load_reference_specs(allow_missing=only_harness)
    available_labels = [HARNESS_LABEL] + [name for name in ref_specs]
    if requested_labels is not None:
        unknown = [name for name in requested_labels if name not in available_labels]
        if unknown:
            raise SystemExit(
                f"unknown --tools label(s): {','.join(unknown)}; available: "
                f"{','.join(available_labels)}"
            )
        active = [name for name in available_labels if name in requested_labels]
    else:
        active = available_labels

    paths = {}
    for label in active:
        if label == HARNESS_LABEL:
            harness = args.harness if args.harness is not None else Path("harness")
            if not harness.is_absolute():
                harness = PROJECT / harness
            paths[label] = harness.resolve()
        else:
            paths[label] = Path(ref_specs[label]["path"]).expanduser().resolve()
    missing = [label for label, path in paths.items()
               if not path.is_file() or not os.access(path, os.X_OK)]
    if missing:
        raise SystemExit(
            "missing or non-executable target(s) for labels: " + ", ".join(missing)
        )

    ref_envs = {label: ref_specs[label]["env"] for label in active
                if label in ref_specs}
    ref_versions = {label: ref_specs[label]["version"] for label in active
                    if label in ref_specs}

    def tui_args_for(label):
        if label == HARNESS_LABEL:
            return list(HARNESS_TUI_ARGS)
        return list(ref_specs[label]["tui_args"])

    cpu = bench_support.choose_cpu_pin(RuntimeError)
    out_path = args.out if args.out.is_absolute() else PROJECT / args.out
    bench_root = Path(tempfile.mkdtemp(prefix="agent-benchmark-", dir="/tmp"))
    warm_profiles = {}
    try:
        runner = Runner(bench_root)
        for tool in active:
            warm_profiles[tool] = create_profile(tool)

        # Metadata: versions, hashes, launcher/implementation sizes. Paths are
        # intentionally never stored in the report.
        tool_meta = {}
        for tool in active:
            executable = paths[tool]
            impl, impl_note = resolve_implementation(executable)
            launcher_present = impl != executable
            meta = {
                "label": tool,
                "version": None,
                "version_sha256": None,
                "help_sha256": None,
                "help_bytes": None,
                "binary_size_bytes": impl.stat().st_size,
                "binary_sha256": sha256_file(impl),
                "launcher_present": launcher_present,
                "implementation_description": (
                    impl_note or "executable is the implementation binary"
                ),
            }
            if launcher_present:
                meta["launcher_size_bytes"] = executable.stat().st_size
                meta["launcher_sha256"] = sha256_file(executable)
            tool_meta[tool] = meta

        # CLI preflight: validate --version/--help outputs and exit codes,
        # warm the warm-HOME profiles, and establish byte baselines.
        preflight = {"cli": {}, "tui": {}}
        expected_version = {}
        expected_help = {}
        version_seen = {}
        for tool in active:
            root = warm_profiles[tool]
            env = profile_env(tool, root, "dumb", ref_envs.get(tool))
            cwd = root / "workspace"
            version = runner.run([paths[tool], "--version"], env, cwd, cpu)
            validate_cli_result(tool, "preflight --version", version, None)
            version_text = version["stdout"].decode("utf-8", "replace")
            expected_ref_version = ref_versions.get(tool, "")
            if expected_ref_version and expected_ref_version not in version_text:
                raise SystemExit(
                    f"{tool}: --version output {version_text.strip()!r} does not "
                    f"match manifest version {expected_ref_version!r}"
                )
            if version_text in version_seen:
                raise SystemExit(
                    f"--version output for {tool} is not distinct from "
                    f"{version_seen[version_text]}: {version_text!r}"
                )
            version_seen[version_text] = tool
            help_result = runner.run([paths[tool], "--help"], env, cwd, cpu)
            validate_cli_result(tool, "preflight --help", help_result, None)
            expected_version[tool] = version["stdout"]
            expected_help[tool] = help_result["stdout"]
            tool_meta[tool]["version"] = (
                expected_ref_version.strip() if expected_ref_version
                else version_text.strip()
            )
            tool_meta[tool]["version_sha256"] = sha256_bytes(version["stdout"])
            tool_meta[tool]["help_sha256"] = sha256_bytes(help_result["stdout"])
            tool_meta[tool]["help_bytes"] = len(help_result["stdout"])
            preflight["cli"][tool] = {
                "version": {
                    "exit_code": version["exit_code"],
                    "stdout_sha256": sha256_bytes(version["stdout"]),
                    "stdout_bytes": len(version["stdout"]),
                    "stderr_bytes": len(version["stderr"]),
                    "wall_ms": version["wall_ms"],
                },
                "help": {
                    "exit_code": help_result["exit_code"],
                    "stdout_sha256": sha256_bytes(help_result["stdout"]),
                    "stdout_bytes": len(help_result["stdout"]),
                    "stderr_bytes": len(help_result["stderr"]),
                    "wall_ms": help_result["wall_ms"],
                },
            }

        def tool_ref(tool):
            meta = tool_meta[tool]
            ref = {
                "label": tool,
                "version": meta["version"],
                "sha256": meta["binary_sha256"],
                "binary_size_bytes": meta["binary_size_bytes"],
                "launcher_present": meta["launcher_present"],
            }
            if meta["launcher_present"]:
                ref["launcher_size_bytes"] = meta["launcher_size_bytes"]
            return ref

        metrics = {}

        # 1) --version warm HOME
        orders, orders_meta = make_orders(active, args.reps, "cli:version-warm")
        collected = collect_cli_metric(
            "version_warm", ["--version"], active, orders, paths, runner, cpu,
            warm_profiles, False, expected_version, ref_envs)
        rows = {
            tool: summarize_tool_samples(collected["samples_ms"][tool], tool_ref(tool))
            for tool in active
        }
        metrics["version_warm_ms"] = finalize_metric(
            "version_warm_ms", "ms", rows, orders=collected["orders"],
            orders_meta=orders_meta,
            extra={"secondary": collected["secondary"],
                   "outputs_verified": True, "outputs_distinct": True})

        # 2) --version fresh HOME per rep
        orders, orders_meta = make_orders(active, args.reps, "cli:version-fresh-home")
        collected = collect_cli_metric(
            "version_fresh_home", ["--version"], active, orders, paths, runner, cpu,
            warm_profiles, True, expected_version, ref_envs)
        rows = {
            tool: summarize_tool_samples(collected["samples_ms"][tool], tool_ref(tool))
            for tool in active
        }
        metrics["version_fresh_home_ms"] = finalize_metric(
            "version_fresh_home_ms", "ms", rows, orders=collected["orders"],
            orders_meta=orders_meta,
            extra={"secondary": collected["secondary"],
                   "outputs_verified": True})

        # 3) --help warm HOME
        orders, orders_meta = make_orders(active, args.reps, "cli:help-warm")
        collected = collect_cli_metric(
            "help_warm", ["--help"], active, orders, paths, runner, cpu,
            warm_profiles, False, expected_help, ref_envs)
        rows = {
            tool: summarize_tool_samples(collected["samples_ms"][tool], tool_ref(tool))
            for tool in active
        }
        metrics["help_warm_ms"] = finalize_metric(
            "help_warm_ms", "ms", rows, orders=collected["orders"],
            orders_meta=orders_meta,
            extra={"secondary": collected["secondary"], "outputs_verified": True})

        # 4-6) TUI: one fresh-profile PTY session per rep measures first frame,
        # input redraw, and idle RSS; labels are interleaved in shuffled order.
        tui_available = {}
        if not args.skip_tui:
            for tool in active:
                sample = run_tui_once(tool, paths[tool], tui_args_for(tool), cpu,
                                      args.idle_seconds, ref_envs.get(tool))
                preflight["tui"][tool] = sample
                tui_available[tool] = tui_sample_usable(sample)
            orders, orders_meta = make_orders(active, args.reps, "tui:combined")
            tui_samples = {tool: [] for tool in active}
            for order in orders:
                for tool in order:
                    if not tui_available.get(tool):
                        tui_samples[tool].append({"error": "TUI preflight unavailable"})
                        continue
                    sample = run_tui_once(tool, paths[tool], tui_args_for(tool), cpu,
                                          args.idle_seconds, ref_envs.get(tool))
                    tui_samples[tool].append(sample)

            def tui_metric(key, name, unit):
                rows = {}
                for tool in active:
                    rows[tool] = summarize_tui_metric(
                        tui_samples[tool], key, tool_ref(tool))
                return finalize_metric(name, unit, rows, orders=orders,
                                       orders_meta=orders_meta)

            metrics["tui_first_frame_ms"] = tui_metric(
                "first_frame_ms", "tui_first_frame_ms", "ms")
            metrics["tui_input_redraw_ms"] = tui_metric(
                "input_ms", "tui_input_redraw_ms", "ms")
            metrics["tui_idle_rss_kib"] = tui_metric(
                "rss_kib", "tui_idle_rss_kib", "KiB")
            report_tui_samples = tui_samples
        else:
            report_tui_samples = None
            preflight["tui"]["skipped"] = True

        # 7) binary size (deterministic, one sample per label)
        rows = {}
        for tool in active:
            size = float(tool_meta[tool]["binary_size_bytes"])
            rows[tool] = summarize_tool_samples([size], tool_ref(tool))
        metrics["binary_size_bytes"] = finalize_metric(
            "binary_size_bytes", "bytes", rows,
            extra={"measurement": "single deterministic file-size sample; "
                                  "implementation binary for shell launchers"})

        winner_counts = {tool: 0 for tool in active}
        fastest_counts = {tool: 0 for tool in active}
        metric_winners = {}
        for name, metric in metrics.items():
            metric_winners[name] = metric["winner"]
            if metric["winner"] in winner_counts:
                winner_counts[metric["winner"]] += 1
            for tool in metric["fastest_set"]:
                fastest_counts[tool] += 1

        report = {
            "schema": "agent-benchmark-v1",
            "created_utc": bench_support.utc_now_z(),
            "reps": args.reps,
            "labels": active,
            "manifest": {
                "source": "external host-local agents.json",
                "reference_labels": [label for label in active
                                     if label != HARNESS_LABEL],
            },
            "cpu_pin": cpu,
            "cpu_pin_method": (
                "CLI: bench/runner.c sched_setaffinity(HARNES_CPU_PIN); "
                "TUI: sched_setaffinity in the PTY child before execve; pin "
                "chosen with bench_support.choose_cpu_pin (HARNES_CPU_PIN override)."
            ),
            "page_cache": (
                "warm; page cache is never dropped. fresh-HOME runs measure "
                "fresh configuration state on a warm page cache, not cold cache."
            ),
            "environment": {
                "search_path": "allowlisted system bin directories only",
                "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TZ": "UTC",
                "CLI_TERM": "dumb", "TUI_TERM": "xterm-256color",
                "tripwire_proxies": TRIPWIRE,
                "isolation": (
                    "Allowlisted clean environment; isolated HOME/XDG dirs in a "
                    "temporary profile root; no real config or credentials; "
                    "DO_NOT_TRACK=1; empty workspace cwd; no model inference; "
                    "per-reference isolation env vars come from the external manifest."
                ),
            },
            "tui_config": {
                "cols": COLS, "rows": ROWS,
                "term": "xterm-256color", "colorterm": "truecolor",
                "idle_seconds": args.idle_seconds,
                "settle_seconds": SETTLE_SECONDS,
                "first_frame_timeout_seconds": FIRST_FRAME_TIMEOUT,
                "input_key": INPUT_KEY.decode(),
                "input_timeout_seconds": INPUT_TIMEOUT,
                "terminal_query_responder": (
                    "Replies to DSR (ESC[6n), DA (ESC[c), OSC 10/11 foreground/"
                    "background color queries, and OSC 4 palette queries; other "
                    "queries are ignored. Replies follow the write that produced "
                    "the query, so query-only chunks are not counted as visible frames."
                ),
                "tui_sample_validation": (
                    "A repetition is usable only when the child settles, answers "
                    "the input probe, and stays alive through the idle RSS sample "
                    "with no sample error. Excluded repetitions are recorded in "
                    "tui_samples and in each metric row's excluded list; rows are "
                    "marked partial/unavailable and never ok when any sample is excluded."
                ),
                "first_frame_definition": (
                    "spawn -> first chunk with printable content after stripping "
                    "ANSI escape sequences (setup/login screens count); measured "
                    "samples must settle, answer the input probe, and remain "
                    "alive through the idle RSS sample"
                ),
                "input_definition": (
                    "keypress 'a' after 0.3 s output quiet -> first chunk with "
                    "visible content (query-only chunks answered and skipped)"
                ),
                "rss_definition": (
                    "sum of VmRSS over process tree at idle_seconds after first "
                    "frame while the TUI must still be alive; main-process "
                    "VmRSS also recorded"
                ),
            },
            "methodology": METHODOLOGY,
            "tools": tool_meta,
            "preflight": preflight,
            "metrics": metrics,
            "tui_samples": report_tui_samples,
            "summary": {
                "metric_winners": metric_winners,
                "winner_counts": winner_counts,
                "fastest_set_counts": fastest_counts,
                "fastest_set_definition": (
                    f"labels whose median is <= {FASTEST_SET_TOLERANCE:.2f}x the "
                    "fastest median in that metric; winner is the minimum median"
                ),
                "interleaving": (
                    "Per-repetition label order is shuffled with random.Random(seed); "
                    "each metric records its orders list plus orders_meta (label, "
                    "seed, seed algorithm, shuffle rule)."
                ),
            },
        }
        bench_support.write_json(out_path, report)
        print_table(active, metrics, report)
        print(f"wrote {out_path}")
        return 0
    finally:
        shutil.rmtree(bench_root, ignore_errors=True)
        for root in warm_profiles.values():
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(bench_support.cli_main(main))
