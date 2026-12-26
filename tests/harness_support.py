"""Shared scaffolding for Python integration tests."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shlex
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

from pty_support import TuiProcess

DEFAULT_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
}


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def expect(result, code=0, *, formatter=None):
    codes = (code,) if isinstance(code, int) else tuple(code)
    if result.returncode not in codes:
        detail = (result.args, result.returncode, result.stdout, result.stderr)
        if formatter is not None:
            raise AssertionError(formatter(detail))
        raise AssertionError((result.args, result.returncode, result.stdout[:1000], result.stderr[:1000]))
    return result


def check(name, condition, detail=None, *, checks=None, formatter=repr, flush=False):
    if not condition:
        raise AssertionError(f"{name}: {formatter(detail)}")
    if checks is not None:
        checks.append(name)
    print(f"ok: {name}", flush=flush)


def run_process(argv, *, cwd=None, env=None, timeout=30, input=None, text=False):
    return subprocess.run([str(part) for part in argv], cwd=cwd, env=env, input=input,
                          capture_output=True, timeout=timeout, text=text)


def run_checked(argv, *, cwd=None, env=None, timeout=30, code=0, limit=1200):
    result = run_process(argv, cwd=cwd, env=env, timeout=timeout)
    if code is not None and result.returncode != code:
        raise AssertionError(
            f"{result.args}: expected exit {code}, got {result.returncode}\n"
            f"stdout={result.stdout[:limit]!r}\nstderr={result.stderr[:limit]!r}"
        )
    return result


def json_payload(stdout):
    if not stdout:
        return None
    try:
        return json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError):
        text = stdout if isinstance(stdout, str) else stdout.decode("utf-8", errors="replace")
        return {"invalid_stdout": text}


def canonical_json_bytes(payload, *, replace_del=False):
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if replace_del:
        text = text.replace("\x7f", "\\u007f")
    return (text + "\n").encode("utf-8")


def select_paths(paths, backend=None):
    if backend is None:
        return tuple(paths)
    return tuple(path for path in paths if path.startswith(backend + "-"))


def path_backend(path):
    return path.split("-", 1)[0]


def conformance_command(path, harness, subcommand=None, *, direct):
    if path.endswith("-direct"):
        return [str(direct[path_backend(path)])]
    return [str(harness)] + ([subcommand] if subcommand else [])


def error_payload(payload, *, forbid=()):
    return isinstance(payload, dict) and "error" in payload and not any(key in payload for key in forbid)


def timed_process(command, *, env=None, timeout=20, timeout_code=None):
    started = time.perf_counter_ns()
    try:
        completed = subprocess.run([str(part) for part in command], capture_output=True,
                                   env=env, timeout=timeout)
        code, stdout, stderr = completed.returncode, completed.stdout, completed.stderr
    except subprocess.TimeoutExpired as error:
        if timeout_code is None:
            raise
        code = timeout_code
        stdout = error.stdout or b""
        stderr = error.stderr or b""
    return code, stdout, stderr, time.perf_counter_ns() - started


def run_command(binary, *arguments, env=None, timeout=20, cwd=None, text=False):
    started = time.perf_counter_ns()
    completed = subprocess.run([str(binary), *map(str, arguments)], capture_output=True,
                               env=env, timeout=timeout, cwd=cwd, text=text)
    return completed, time.perf_counter_ns() - started


def run_json(binary, *arguments, env=None, timeout=20, cwd=None, text=False):
    completed, elapsed = run_command(binary, *arguments, env=env, timeout=timeout, cwd=cwd, text=text)
    return completed, json_payload(completed.stdout), elapsed


def invoke_json(command, *, env=None, timeout=30):
    completed = subprocess.run(command, capture_output=True, env=env, timeout=timeout)
    return {"code": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr,
            "payload": json_payload(completed.stdout), "command": command,
            "sha256": hashlib.sha256(completed.stdout).hexdigest()}


def json_lines(data):
    if isinstance(data, bytes):
        data = data.decode()
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def json_evidence(result):
    payload = result["payload"]
    if result["stdout"] and len(result["stdout"]) > 4096:
        payload = {"bytes": len(result["stdout"]), "sha256": result["sha256"]}
    return {"code": result["code"], "payload": payload,
            "stderr": result["stderr"].decode("utf-8", errors="replace")[:500],
            "stdout_bytes": len(result["stdout"]), "stdout_sha256": result["sha256"]}


def clean_environment(*prefixes, remove=(), overrides=None):
    env = os.environ.copy()
    for key in list(env):
        if key in remove or any(key.startswith(prefix) for prefix in prefixes):
            env.pop(key, None)
    if overrides:
        env.update(overrides)
    return env


def write_stub(directory, name, body, mode=0o755):
    path = Path(directory) / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(mode)
    return path


def write_report(path, report, *, sort_keys=True, ensure_ascii=True, mkdir=True):
    if not path:
        return
    if mkdir:
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=sort_keys, ensure_ascii=ensure_ascii) + "\n")


class CaseRecorder:
    def __init__(self, evidence):
        self.evidence = evidence
        self.records = []
        self.failures = []

    def record(self, name, results, ok, detail=None):
        item = {"case": name, "ok": bool(ok),
                "results": {path: self.evidence(result) for path, result in results.items()}}
        if detail is not None:
            item["detail"] = detail
        self.records.append(item)
        print(f"{'ok' if item['ok'] else 'FAIL'}: {name}")
        if not item["ok"]:
            self.failures.append(item)

    def success(self, name, results, wanted):
        good = all(result["code"] == 0 and result["stdout"] == wanted and not result["stderr"]
                   for result in results.values())
        good &= len({result["stdout"] for result in results.values()}) == 1
        self.record(name, results, good,
                    None if good else {path: self.evidence(result) for path, result in results.items()})


def record_check(checks, name, condition, detail):
    checks.append({"name": name, "ok": bool(condition), "detail": detail})
    print(f"{'ok' if condition else 'FAIL'}: {name}")


def isolated_env(root, *, home="home", config="config", state="state", base=None, extra=None):
    env = dict(DEFAULT_ENV if base is None else base)
    env.update({
        "HOME": str(Path(root) / home),
        "XDG_CONFIG_HOME": str(Path(root) / config),
        "XDG_STATE_HOME": str(Path(root) / state),
    })
    if extra:
        env.update(extra)
    return env


def save_evidence(directory, name, data):
    if not directory:
        return
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_bytes(data)


def sha256_hex(data):
    if isinstance(data, Path):
        return hashlib.sha256(data.read_bytes()).hexdigest()
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def write_release_lock(path, archive, digest, url, *, version="0.1.0",
                       platform="linux-x86_64-v3", channel="stable"):
    Path(path).write_text(
        f"version={version}\nplatform={platform}\nchannel={channel}\n"
        f"archive={archive}\nsha256={digest}\nurl={url}\n")
    return Path(path)


def snapshot_tree(root, exclude=()):
    root = Path(root)
    if not root.exists():
        return {}
    result = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if not path.is_file() or any(rel == item or rel.startswith(item + "/") for item in exclude):
            continue
        result[rel] = (path.stat().st_mode & 0o777, sha256_hex(path))
    return result


def start_http_server(handler_cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@contextmanager
def running_http_server(handler_cls):
    server = start_http_server(handler_cls)
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def pkce_challenge(verifier):
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


# ---- TUI/PTY and process helpers shared by integration suites ----

class TuiSession(TuiProcess):
    """PTY TUI wrapper with shared marker-wait, idle, submit, and proc helpers."""
    wait_timeout = 8.0
    wait_check_status = False

    def wait(self, marker, after=0, timeout=None):
        super().wait(marker, start=after,
                     timeout=self.wait_timeout if timeout is None else timeout,
                     check_status=self.wait_check_status)

    def wait_idle(self, after=0, quiet=0.08, timeout=6):
        self.settle(quiet, timeout, start=after, require_growth=True, raise_on_timeout=True)

    def submit(self, data, *markers):
        mark = len(self.out)
        self.send(data)
        for marker in markers:
            self.wait(marker, mark)
        return mark

    def quit_ok(self):
        self.send(b"/quit\r")
        return self.exit() == 0

    def descendant_environ(self):
        raw = bytearray()
        for child in self.descendant_pids()[1:]:
            try:
                raw.extend(Path(f"/proc/{child}/environ").read_bytes())
            except (FileNotFoundError, ProcessLookupError):
                pass
        return bytes(raw)


def ask_args(prompt, *, json_output=False, approve=False, session=None, resume=False,
             resume_subcommand=False):
    """Build the shared ask/resume argument tail (after the harness binary)."""
    args = ["resume" if resume_subcommand else "ask"]
    if json_output and not resume_subcommand:
        args.append("--json")
    if approve:
        args.append("--yes")
    if session is not None:
        args += ["--session", session]
    if resume:
        args.append("--resume")
    return args + [str(prompt)]


def pid_running(pid):
    try:
        text = Path(f"/proc/{int(pid)}/stat").read_text()
        return text.rsplit(") ", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError, ValueError, IndexError):
        return False


def proc_cmdline(pid):
    try:
        return [part.decode() for part in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if part]
    except (FileNotFoundError, ProcessLookupError, UnicodeDecodeError):
        return []


def proc_environ(pid):
    try:
        entries = {}
        for raw in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
            if raw:
                key, value = raw.split(b"=", 1)
                entries[key.decode()] = value.decode()
        return entries
    except (FileNotFoundError, ProcessLookupError, UnicodeDecodeError):
        return {}


# ---- frame helpers (mirror manager/content.blood and frame/frame.blood) ----

CRC_TABLE = []
for value in range(256):
    crc = value
    for _ in range(8):
        crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    CRC_TABLE.append(crc)


def crc32c(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc = CRC_TABLE[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def encode_frame(blocks):
    payload = b"".join(struct.pack("<BQ", kind, len(body)) + body for kind, body in blocks)
    return b"HNS1" + bytes([1, 0, 0, 0]) + struct.pack("<QI", len(payload), crc32c(payload)) + payload


def unpack_frame(data):
    require(len(data) >= 20, ("short frame", data))
    magic, version, reserved, payload_len, checksum = struct.unpack("<4sB3sQI", data[:20])
    require(magic == b"HNS1" and version == 1 and reserved == b"\0\0\0", "bad frame header")
    payload = data[20:]
    require(len(payload) == payload_len, ("trailing or truncated frame", len(payload), payload_len))
    require(crc32c(payload) == checksum, "frame checksum mismatch")
    return payload


def parse_frame(data):
    payload = unpack_frame(data)
    blocks = []
    offset = 0
    while offset < len(payload):
        require(offset + 9 <= len(payload), "truncated block header")
        kind = payload[offset]
        length = struct.unpack_from("<Q", payload, offset + 1)[0]
        offset += 9
        require(1 <= kind <= 8, ("bad block kind", kind))
        require(length <= 65536 and offset + length <= len(payload), ("bad block length", length))
        body = payload[offset:offset + length]
        offset += length
        body.decode("utf-8")
        require(b"\0" not in body, "NUL in frame body")
        blocks.append((kind, body))
    require(offset == len(payload), "trailing payload bytes")
    require(sum(len(body) for _, body in blocks) <= 262144, "aggregate body cap")
    require(sum(kind != 3 for kind, _ in blocks) <= 16, "content block cap")
    require(sum(kind == 3 for kind, _ in blocks) <= 32, "AGENTS block cap")
    return blocks


class ModularDelegateSuite:
    """Reachability and hostile-delegate checks shared by modular test suites."""

    def __init__(self, *, harness, dispatcher, leaf, native_root, suite_name, leaf_name,
                 backends, env_prefix, env_remove, subcommand, file_name, query_args,
                 outside_file, seed, good_output, invalid_cases, hostile_cases, secret,
                 check_reaped_child=False, before_backends=None, after_backends=None):
        self.harness = harness
        self.dispatcher = dispatcher
        self.leaf = leaf
        self.native_root = native_root
        self.suite_name = suite_name
        self.leaf_name = leaf_name
        self.backends = backends
        self.env_prefix = env_prefix
        self.env_remove = env_remove
        self.subcommand = subcommand
        self.file_name = file_name
        self.query_args = list(query_args)
        self.outside_file = outside_file
        self.seed = seed
        self.good_output = good_output
        self.good_payload = json.loads(good_output)
        self.invalid_cases = invalid_cases
        self.hostile_cases = hostile_cases
        self.secret = secret
        self.check_reaped_child = check_reaped_child
        self.before_backends = before_backends
        self.after_backends = after_backends
        self.checks = []

    def check(self, name, condition, detail):
        record_check(self.checks, name, condition, detail)

    def clean_env(self):
        return clean_environment(remove=self.env_remove)

    def override_env(self, backend, path):
        env = self.clean_env()
        env[self.env_prefix + backend.upper()] = str(path)
        return env

    def base(self, backend, *extra, core=True):
        command = [self.subcommand] if core else []
        command += ["--workspace", self.workspace, "--file", self.file_name, *self.query_args,
                    "--backend", backend, "--yes", "--json", *extra]
        return command

    def stub(self, name, body, mode=0o755):
        return write_stub(self.root, name, body, mode)

    def called(self, body):
        return f"printf called > {shlex.quote(str(self.marker))}\n" + body

    def good_stub(self, name):
        return self.stub(name, self.called(f"printf '%s\\n' {shlex.quote(self.good_output)}\n"))

    def report(self):
        return {"harness": str(self.harness), "dispatcher": str(self.dispatcher), self.leaf_name: str(self.leaf),
                "checks": self.checks, "passed": sum(item["ok"] for item in self.checks),
                "total": len(self.checks), "ok": all(item["ok"] for item in self.checks)}

    def run(self):
        for command in (("--version",), ("--help",), ("status", "--json")):
            core, _, _ = run_json(self.harness, *command, env=self.clean_env())
            direct, _, _ = run_json(self.native_root, *command, env=self.clean_env())
            self.check(f"non-{self.suite_name} identity {' '.join(command)}",
                       (core.returncode, core.stdout, core.stderr) == (direct.returncode, direct.stdout, direct.stderr),
                       {"core": [core.returncode, core.stdout.decode(), core.stderr.decode()],
                        "native": [direct.returncode, direct.stdout.decode(), direct.stderr.decode()]})
        with tempfile.TemporaryDirectory(prefix=f"harness modular {self.suite_name.lower()} ") as temporary:
            self.root = Path(temporary)
            self.workspace = self.root / "workspace with spaces"
            self.workspace.mkdir()
            self.seed(self.workspace, self.root)
            self.marker = self.root / "delegate-called"
            isolated = self.root / "core only"
            isolated.mkdir()
            self.core_only = isolated / "harness"
            shutil.copy2(self.harness, self.core_only)
            missing_dispatcher, payload, _ = run_json(self.core_only, *self.base("native"), env=self.clean_env())
            self.check("missing fixed dispatcher fails cleanly",
                       missing_dispatcher.returncode == 1 and error_payload(payload),
                       [missing_dispatcher.returncode, payload, missing_dispatcher.stderr.decode()])
            if self.before_backends:
                self.before_backends(self)
            for backend in self.backends:
                self.check_backend(backend)
            if self.after_backends:
                self.after_backends(self)
            self.check_direct_helper()
            self.check_bin_dir()
        return self.checks

    def check_backend(self, backend):
        direct_binary = self.dispatcher if backend == "native" else self.leaf
        core_result, core_payload, _ = run_json(self.harness, *self.base(backend), env=self.clean_env())
        direct_result, direct_payload, _ = run_json(direct_binary, *self.base(backend, core=False), env=self.clean_env())
        self.check(f"core and direct {backend} identity",
                   (core_result.returncode, core_result.stdout, core_result.stderr) ==
                   (direct_result.returncode, direct_result.stdout, direct_result.stderr) and core_payload == self.good_payload,
                   [core_result.returncode, core_payload, direct_result.returncode, direct_payload])

        missing_env = self.override_env(backend, self.root / f"missing {backend} helper")
        missing, payload, _ = run_json(self.harness, *self.base(backend), env=missing_env)
        self.check(f"missing {backend} delegate fails cleanly",
                   missing.returncode == 1 and error_payload(payload),
                   [missing.returncode, payload, missing.stderr.decode()])

        good = self.good_stub(f"good {backend} helper")
        relative_env = self.override_env(backend, os.path.relpath(good, Path.cwd()))
        self.marker.unlink(missing_ok=True)
        relative, payload, _ = run_json(self.harness, *self.base(backend), env=relative_env)
        self.check(f"relative {backend} override uses preflighted file",
                   relative.returncode == 0 and payload == self.good_payload and self.marker.exists(),
                   [relative.returncode, payload, relative.stderr.decode(), self.marker.exists()])

        spaced = self.root / f"helper with spaces {backend}"
        shutil.copy2(good, spaced)
        self.marker.unlink(missing_ok=True)
        spaced_result, payload, _ = run_json(self.harness, *self.base(backend), env=self.override_env(backend, spaced))
        self.check(f"{backend} override path containing spaces",
                   spaced_result.returncode == 0 and payload == self.good_payload and self.marker.exists(),
                   [spaced_result.returncode, payload, spaced_result.stderr.decode(), self.marker.exists()])

        equals = self.stub(f"real={backend}-helper", self.called(f"printf '%s\\n' {shlex.quote(self.good_output)}\n"))
        self.marker.unlink(missing_ok=True)
        equals_result, payload, _ = run_json(self.harness, *self.base(backend), env=self.override_env(backend, equals))
        self.check(f"{backend} resolved path containing equals is refused before spawn",
                   equals_result.returncode == 2 and not self.marker.exists() and error_payload(payload),
                   [equals_result.returncode, payload, equals_result.stderr.decode(), self.marker.exists()])

        for marker_value, expected_ok in (("0", True), ("true", True), ("1", False)):
            self.marker.unlink(missing_ok=True)
            env = self.override_env(backend, good)
            env[self.env_prefix + "DELEGATING"] = marker_value
            result, payload, _ = run_json(self.harness, *self.base(backend), env=env)
            self.check(f"{backend} delegation marker {marker_value!r}",
                       (result.returncode == 0 and self.marker.exists()) if expected_ok else
                       (result.returncode == 2 and not self.marker.exists() and error_payload(payload)),
                       [result.returncode, payload, result.stderr.decode(), self.marker.exists()])

        recursive = self.stub(f"recursive-{backend}",
                              f"exec {shlex.quote(str(self.harness))} {self.subcommand} \"$@\"\n")
        self.marker.unlink(missing_ok=True)
        recursive_result, payload, wall = run_json(self.harness, *self.base(backend, "--timeout-ms", "1000"),
                                                   env=self.override_env(backend, recursive))
        self.check(f"{backend} self-delegation is refused without a process chain",
                   recursive_result.returncode == 2 and wall < 2_000_000_000 and error_payload(payload),
                   [recursive_result.returncode, payload, recursive_result.stderr.decode(), wall])

        validation_cases = [
            ("permission", [self.subcommand, "--workspace", self.workspace, "--file", self.file_name,
                            *self.query_args, "--backend", backend, "--json"], 3),
            *[(name, self.base(backend, *args), expected) for name, args, expected in self.invalid_cases],
            ("zero timeout", self.base(backend, "--timeout-ms", "0"), 2),
            ("outside", [self.subcommand, "--workspace", self.workspace, "--file", self.outside_file,
                         *self.query_args, "--backend", backend, "--yes", "--json"], 3),
        ]
        for name, command, expected in validation_cases:
            self.marker.unlink(missing_ok=True)
            result, payload, _ = run_json(self.harness, *command, env=self.override_env(backend, good))
            self.check(f"{backend} validation precedes spawn: {name}",
                       result.returncode == expected and not self.marker.exists() and error_payload(payload),
                       [result.returncode, payload, result.stderr.decode(), self.marker.exists()])

        if self.check_reaped_child:
            pidfile = self.root / f"sleeping-{backend}.pid"
            sleeping = self.stub(f"sleeping-{backend}", self.called(
                f"printf '%s\\n' \"$$\" > {shlex.quote(str(pidfile))}\nexec sleep 5\n"))
            self.marker.unlink(missing_ok=True)
            pidfile.unlink(missing_ok=True)
        else:
            pidfile = None
            sleeping = self.stub(f"sleeping-{backend}", self.called("exec sleep 5\n"))
            self.marker.unlink(missing_ok=True)
        timed, payload, wall = run_json(self.harness, *self.base(backend, "--timeout-ms", "100"),
                                        env=self.override_env(backend, sleeping))
        if self.check_reaped_child:
            delegate_state = "missing-pid"
            if pidfile.exists():
                delegate_pid = int(pidfile.read_text().strip())
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    try:
                        delegate_state = Path(f"/proc/{delegate_pid}/stat").read_text().split()[2]
                    except FileNotFoundError:
                        delegate_state = "gone"
                        break
                    if delegate_state == "Z":
                        break
                    time.sleep(0.01)
            self.check(f"{backend} delegate timeout is end-to-end and reaps the child",
                       timed.returncode == 4 and wall < 3_000_000_000 and self.marker.exists() and delegate_state == "gone"
                       and error_payload(payload),
                       [timed.returncode, payload, timed.stderr.decode(), wall, self.marker.exists(), delegate_state])
        else:
            self.check(f"{backend} delegate timeout is end-to-end",
                       timed.returncode == 4 and wall < 3_000_000_000 and self.marker.exists() and error_payload(payload),
                       [timed.returncode, payload, timed.stderr.decode(), wall, self.marker.exists()])

        nonexecutable = self.stub(f"nonexecutable-{backend}",
                                  f"printf '%s\\n' {shlex.quote(self.good_output)}\n", 0o644)
        denied, payload, _ = run_json(self.harness, *self.base(backend), env=self.override_env(backend, nonexecutable))
        self.check(f"{backend} non-executable delegate is rejected",
                   denied.returncode == 2 and error_payload(payload),
                   [denied.returncode, payload, denied.stderr.decode()])
        directory, payload, _ = run_json(self.harness, *self.base(backend), env=self.override_env(backend, self.root))
        self.check(f"{backend} directory delegate is rejected",
                   directory.returncode == 2 and error_payload(payload),
                   [directory.returncode, payload, directory.stderr.decode()])

        for name, body in self.hostile_cases:
            path = self.stub(f"hostile-{backend}-{name.replace(' ', '-')}", body)
            result, payload, _ = run_json(self.harness, *self.base(backend), env=self.override_env(backend, path))
            expected_code = 1 if name == "nonzero fake success" else 2
            self.check(f"{backend} hostile delegate: {name}",
                       result.returncode == expected_code and error_payload(payload) and
                       (name != "garbage" or result.stdout != b"not-json\n"),
                       [result.returncode, payload, result.stderr.decode()[:300], len(result.stdout)])

        for status in (1, 2, 3, 4, 7):
            category = status if status in (2, 3, 4) else 1
            failing = self.stub(f"status-{backend}-{status}",
                                f"printf '%s\\n' {shlex.quote(self.good_output)}\nprintf secret >&2\nexit {status}\n")
            env = self.override_env(backend, failing)
            core_result, core_payload, _ = run_json(self.harness, *self.base(backend), env=env)
            direct_result, direct_payload, _ = run_json(self.dispatcher, *self.base(backend, core=False), env=env)
            self.check(f"{backend} nonzero status {status} preserves category without streams",
                       core_result.returncode == category and direct_result.returncode == category and
                       core_result.stdout == direct_result.stdout and core_payload == direct_payload and
                       error_payload(core_payload) and
                       b"secret" not in core_result.stdout + core_result.stderr and
                       core_result.stdout != (self.good_output + "\n").encode(),
                       [core_result.returncode, direct_result.returncode, core_payload, direct_payload,
                        core_result.stderr.decode()[:200], direct_result.stderr.decode()[:200]])

        secret = self.secret
        leaking = self.stub(f"secret-{backend}",
                            f"printf '%s' {shlex.quote(secret)} >&2\nprintf '%s\\n' {shlex.quote(self.good_output)}\nexit 7\n")
        env = self.override_env(backend, leaking)
        env["HARNESS_TEST_SECRET"] = secret
        result, payload, _ = run_json(self.harness, *self.base(backend), env=env)
        self.check(f"{backend} delegate diagnostics do not leak secrets",
                   secret.encode() not in result.stdout + result.stderr and result.returncode == 1 and
                   result.stdout != (self.good_output + "\n").encode(),
                   [result.returncode, payload, result.stderr.decode()[:300]])

        environment_marker = self.root / f"environment-{backend}"
        environment_probe = self.stub(f"environment-{backend}",
            f"printf '%s' \"${{HARNESS_TEST_SECRET:-unset}}\" > {shlex.quote(str(environment_marker))}\n"
            f"printf '%s\\n' {shlex.quote(self.good_output)}\n")
        env = self.override_env(backend, environment_probe)
        env["HARNESS_TEST_SECRET"] = secret
        result, _, _ = run_json(self.harness, *self.base(backend), env=env)
        self.check(f"{backend} secret is absent from delegate environment",
                   result.returncode == 0 and environment_marker.read_text() == "unset",
                   [result.returncode, environment_marker.read_text() if environment_marker.exists() else "missing"])

    def check_direct_helper(self):
        direct_leaf, payload, _ = run_json(self.leaf, *self.base(self.leaf_name, core=False),
                                           env=self.override_env(self.leaf_name, self.root / "missing"))
        self.check(f"direct {self.leaf_name} helper ignores dispatcher override",
                   direct_leaf.returncode == 0 and payload == self.good_payload,
                   [direct_leaf.returncode, payload, direct_leaf.stderr.decode()])
        wrong, payload, _ = run_json(self.leaf, *self.base("native", core=False), env=self.clean_env())
        self.check(f"direct {self.leaf_name} helper refuses native backend",
                   wrong.returncode == 2 and error_payload(payload),
                   [wrong.returncode, payload, wrong.stderr.decode()])

    def check_bin_dir(self):
        bin_dir = self.root / "bin with spaces"
        bin_dir.mkdir()
        for source, name in ((self.harness, "harness"),
                             (self.dispatcher, f"harness-{self.subcommand}"),
                             (self.leaf, f"harness-{self.subcommand}-{self.leaf_name}")):
            shutil.copy2(source, bin_dir / name)
        for backend in self.backends:
            result, payload, _ = run_json(bin_dir / "harness", *self.base(backend), env=self.clean_env())
            self.check(f"binary directory containing spaces: {backend}",
                       result.returncode == 0 and payload == self.good_payload,
                       [result.returncode, payload, result.stderr.decode()])
