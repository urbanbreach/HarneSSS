#!/usr/bin/env python3
"""Built-binary capability/provider/installer integration on Linux x86-64.

All services are loopback fixtures. HOME, config, state, and workspace are
siblings so project-controlled configuration cannot silently disable tools.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from web_search_oracle import compact, fake_response, scan_files, validate_request, validate_response
from web_search_server import WebServer

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
OUTPUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
PREFIX = Path(BIN).parent
TMP = tempfile.TemporaryDirectory(prefix="harness capability integration ", dir="/tmp")
ROOT = Path(TMP.name)
WORKSPACE = ROOT / "workspace with spaces"
HOME = ROOT / "home with spaces"
CONFIG = ROOT / "config with spaces"
STATE = ROOT / "state with spaces"
for directory in (WORKSPACE, HOME, CONFIG, STATE):
    directory.mkdir(parents=True, exist_ok=True)
(WORKSPACE / "note.txt").write_text("alpha --backend\nbeta\n")
(WORKSPACE / "data.json").write_text('{"items":[1,true,null]}\n')
(WORKSPACE / "large.json").write_text("[" + ",".join(["0"] * 500_000) + "]")
(WORKSPACE / "candidates").write_bytes(b"alpha\0beta\0alphabet\0")
(WORKSPACE / "old.txt").write_text("one\ntwo\n")
(WORKSPACE / "new.txt").write_text("one\nthree\n")
(ROOT / "outside.txt").write_text("outside --backend\n")
AUTH = ROOT / "auth header with spaces"
WEB_SECRET = "web-canary-secret-7f3a"
AUTH.write_text(f"Authorization: Bearer {WEB_SECRET}\n")
AUTH.chmod(0o600)
PROVIDER_SECRET = "provider-canary-secret-91c"
ENV_CANARY = "environment-canary-64b"
BASE = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "TERM": "xterm-256color",
    "COLORTERM": "truecolor",
    "HOME": str(HOME),
    "XDG_CONFIG_HOME": str(CONFIG),
    "XDG_STATE_HOME": str(STATE),
    "HARNESS_WEB_SEARCH_TIMEOUT_MS": "2000",
    "HARNESS_WEB_SEARCH_AUTH_FILE": str(AUTH),
    "HARNESS_MANAGER": "/nonexistent/manager/must/be/scrubbed",
    "SECRET_CANARY": ENV_CANARY,
}
CONFIG_PATH = CONFIG / "harness" / "installer" / "config.json"
LOCK_PATH = CONFIG / "harness" / "extensions" / "lock.json"
PLUGIN_DIR = PREFIX / "catalog" / "plugins" / "web-search" / "1.0.0"
PLUGIN_MANIFEST = PLUGIN_DIR / "manifest.json"
PLUGIN_ENTRY = PLUGIN_DIR / "bin" / "harness-web-search"
CHECKS = []
CONTROLLED_PIDS = set()


def check(name, condition, detail=None):
    if not condition:
        raise AssertionError(f"{name}: {detail!r}")
    CHECKS.append(name)
    print(f"ok: {name}")


def save(name, data):
    if EVIDENCE:
        path = Path(EVIDENCE)
        path.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)


def environment(provider="openai", web_url=None):
    env = dict(BASE)
    if provider == "anthropic":
        env.update(HARNESS_PROVIDER="anthropic", HARNESS_ANTHROPIC_BASE_URL=PROVIDER_BASE,
                   HARNESS_ANTHROPIC_API_KEY=PROVIDER_SECRET, HARNESS_ANTHROPIC_MODEL="test-model")
    else:
        env.update(HARNESS_OPENAI_BASE_URL=PROVIDER_BASE, HARNESS_OPENAI_API_KEY=PROVIDER_SECRET,
                   HARNESS_OPENAI_MODEL="test-model")
    if web_url is not None:
        env["HARNESS_WEB_SEARCH_BASE_URL"] = web_url
    return env


def direct_environment(web_url=None):
    env = dict(BASE)
    env.pop("HARNESS_MANAGER", None)
    if web_url is not None:
        env["HARNESS_WEB_SEARCH_BASE_URL"] = web_url
    return env


def plugin_pin():
    manifest = json.loads(PLUGIN_MANIFEST.read_text())
    return {"id": "web-search", "version": "1.0.0",
            "sha256": hashlib.sha256(PLUGIN_ENTRY.read_bytes()).hexdigest(),
            "manifest_sha256": hashlib.sha256(PLUGIN_MANIFEST.read_bytes()).hexdigest()}


def write_config(search="native", web="curl", json="native"):
    selections = [{"capability": capability, "backend": backend}
                  for capability, backend in (("find", "native"), ("json", json), ("pick", "native"), ("diff", "native"))]
    selections.insert(0, {"capability": "search", "backend": search})
    selections.append({"capability": "web-search", "backend": web})
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_bytes(compact({"format_version": 1, "profile": "custom",
                                     "selections": selections, "plugins": [plugin_pin()]}))
    CONFIG_PATH.chmod(0o600)


def write_lock(trusted=True, enabled=True):
    row = json.loads(LOCK_PATH.read_text())
    row["extensions"][0]["trusted"] = trusted
    row["extensions"][0]["enabled"] = enabled
    LOCK_PATH.write_bytes(compact(row))
    LOCK_PATH.chmod(0o600)


def run_direct(arguments, web_url=None, timeout=15):
    return subprocess.run([BIN, *map(str, arguments)], cwd=WORKSPACE,
                          env=direct_environment(web_url), capture_output=True, timeout=timeout)


def install_web_plugin():
    result = run_direct(["extension", "install", PLUGIN_MANIFEST, PLUGIN_ENTRY, "--json"])
    check("curated web plugin installs into isolated lock", result.returncode == 0, (result.stdout, result.stderr))
    row = json.loads(result.stdout)
    check("curated web plugin is enabled and trusted",
          len(row["extensions"]) == 1 and row["extensions"][0]["enabled"] is True
          and row["extensions"][0]["trusted"] is True and LOCK_PATH.exists())


def sse(delta, finish=None):
    row = {"choices": [{"delta": delta, "finish_reason": finish}]}
    return b"data: " + compact(row) + b"\n\n"


def anth_event(row):
    return b"data: " + compact(row) + b"\n\n"


FINAL = sse({"content": "Done"}, "stop") + b"data: [DONE]\n\n"
ANTH_FINAL = anth_event({"type": "message_start", "message": {"id": "msg_final"}})
ANTH_FINAL += anth_event({"type": "content_block_start", "index": 0,
                          "content_block": {"type": "text", "text": "Done"}})
ANTH_FINAL += anth_event({"type": "content_block_stop", "index": 0})
ANTH_FINAL += anth_event({"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
ANTH_FINAL += anth_event({"type": "message_stop"})

SPECS = {
    "cap-search": ("search", {"pattern": "--backend", "limit": 10}),
    "cap-search-gated": ("search", {"pattern": "--backend", "limit": 10}),
    "cap-find": ("find", {"pattern": "note", "limit": 10}),
    "cap-json": ("json", {"file": "data.json", "filter": "."}),
    "cap-json-slow": ("json", {"file": "large.json", "filter": "."}),
    "cap-pick": ("pick", {"file": "candidates", "query": "alp", "limit": 2}),
    "cap-diff": ("diff", {"old": "old.txt", "new": "new.txt"}),
    "cap-web": ("web_search", {"query": "hello", "limit": 2}),
    "cap-outside": ("search", {"path": "..", "pattern": "outside"}),
}
PROVIDER_STATE = {"requests": [], "paths": [], "seen": threading.Event(), "release": threading.Event()}


def opening(name, arguments, anthropic):
    raw = json.dumps(arguments, separators=(",", ":"))
    if not anthropic:
        return sse({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                    "function": {"name": name, "arguments": raw}}]}, "tool_calls") + b"data: [DONE]\n\n"
    out = anth_event({"type": "message_start", "message": {"id": "msg_1"}})
    out += anth_event({"type": "content_block_start", "index": 0, "content_block": {
        "type": "tool_use", "id": "call_1", "name": name, "input": {}}})
    out += anth_event({"type": "content_block_delta", "index": 0, "delta": {
        "type": "input_json_delta", "partial_json": raw}})
    out += anth_event({"type": "content_block_stop", "index": 0})
    out += anth_event({"type": "message_delta", "delta": {"stop_reason": "tool_use"}})
    return out + anth_event({"type": "message_stop"})


class ProviderHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        PROVIDER_STATE["requests"].append(body)
        PROVIDER_STATE["paths"].append(self.path)
        PROVIDER_STATE["seen"].set()
        anthropic = self.path == "/v1/messages"
        authorized = ((anthropic and self.headers.get("x-api-key") == PROVIDER_SECRET
                       and self.headers.get("anthropic-version") == "2023-06-01")
                      or (not anthropic and self.path == "/v1/chat/completions"
                          and self.headers.get("Authorization") == "Bearer " + PROVIDER_SECRET))
        if not authorized:
            self.send_response(401); self.end_headers(); return
        messages = body["messages"]
        if anthropic:
            latest = max((i for i, message in enumerate(messages)
                          if message["role"] == "user" and isinstance(message.get("content"), str)), default=-1)
            prompt = messages[latest].get("content", "") if latest >= 0 else ""
            has_tool = latest >= 0 and any(message["role"] == "user" and isinstance(message.get("content"), list)
                           and any(block.get("type") == "tool_result" for block in message["content"])
                           for message in messages[latest + 1:])
        else:
            latest = max((i for i, message in enumerate(messages) if message["role"] == "user"), default=-1)
            prompt = messages[latest].get("content", "") if latest >= 0 else ""
            has_tool = latest >= 0 and any(message["role"] == "tool" for message in messages[latest + 1:])
        if prompt == "cap-search-gated" and not has_tool:
            if not PROVIDER_STATE["release"].wait(10):
                self.send_response(500); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            if has_tool:
                self.wfile.write(ANTH_FINAL if anthropic else FINAL)
            else:
                name, arguments = SPECS[prompt]
                self.wfile.write(opening(name, arguments, anthropic))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, KeyError):
            pass
        self.close_connection = True


PROVIDER_SERVER = ThreadingHTTPServer(("127.0.0.1", 0), ProviderHandler)
PROVIDER_SERVER.daemon_threads = True
PROVIDER_THREAD = threading.Thread(target=PROVIDER_SERVER.serve_forever, daemon=True)
PROVIDER_THREAD.start()
PROVIDER_BASE = f"http://127.0.0.1:{PROVIDER_SERVER.server_port}/v1"
WEB_SERVER = WebServer()


def ask(prompt, provider="openai", approve=False, env=None, session=None, timeout=15):
    args = [BIN, "ask", "--json"]
    if approve:
        args.append("--yes")
    if session is not None:
        args += ["--session", session]
    args.append(prompt)
    return subprocess.run(args, cwd=WORKSPACE, env=env or environment(provider, WEB_SERVER.url),
                          capture_output=True, timeout=timeout)


def rows(result):
    return [json.loads(line) for line in result.stdout.splitlines()]


def tool_content(result, name):
    found = [row["content"] for row in rows(result)
             if row.get("event") == "tool_result" and row.get("name") == name]
    check(f"exactly one {name} tool result", len(found) == 1, rows(result))
    return found[0]


def request_tool_names(request, anthropic=False):
    if anthropic:
        return {row["name"] for row in request["tools"]}
    return {row["function"]["name"] for row in request["tools"]}


def assert_done(result, name, expected, permission=False):
    check(f"{name} exits successfully", result.returncode == 0 and not result.stderr,
          (result.returncode, result.stdout, result.stderr))
    content = tool_content(result, name)
    check(f"{name} matches direct canonical output", content == expected, (content, expected))
    check(f"{name} reaches Done", rows(result)[-1] == {"event": "done", "text": "Done"}, rows(result))
    check(f"{name} permission row policy", any(row.get("event") == "permission" for row in rows(result)) == permission,
          rows(result))
    return content


def direct_expected(arguments, web_url=None):
    result = run_direct(arguments, web_url)
    check(f"direct oracle {' '.join(map(str, arguments[:1]))} succeeds",
          result.returncode == 0 and not result.stderr and result.stdout.endswith(b"\n"),
          (result.returncode, result.stdout, result.stderr))
    return result.stdout[:-1].decode()


def pid_running(pid):
    try:
        text = Path(f"/proc/{int(pid)}/stat").read_text()
        return text.rsplit(") ", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError, ValueError, IndexError):
        return False


def cmdline(pid):
    try:
        return [part.decode() for part in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if part]
    except (FileNotFoundError, ProcessLookupError, UnicodeDecodeError):
        return []


def environ(pid):
    try:
        entries = {}
        for raw in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
            if raw:
                key, value = raw.split(b"=", 1)
                entries[key.decode()] = value.decode()
        return entries
    except (FileNotFoundError, ProcessLookupError, UnicodeDecodeError):
        return {}


class Tui:
    def __init__(self, env):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(WORKSPACE)
            os.execve(BIN, [BIN, "tui"], env)
        self.out = bytearray()
        self.status = None
        self.resize(100, 30)
        os.set_blocking(self.fd, False)

    def read(self):
        while select.select([self.fd], [], [], 0)[0]:
            try:
                chunk = os.read(self.fd, 65536)
                if not chunk:
                    return
                self.out.extend(chunk)
            except (BlockingIOError, OSError):
                return

    def wait(self, marker, after=0, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if marker in self.out[after:]:
                return
            self.read()
            if marker in self.out[after:]:
                return
            if self.status is not None:
                break
            time.sleep(.01)
        raise AssertionError(f"missing {marker!r}; tail={bytes(self.out[-1000:])!r}")

    def wait_idle(self, after=0, quiet=0.08, timeout=6):
        deadline = time.monotonic() + timeout
        last = len(self.out)
        idle_since = time.monotonic()
        while time.monotonic() < deadline:
            self.read()
            if len(self.out) != last:
                last = len(self.out)
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since >= quiet and last > after:
                return
            if self.status is not None:
                return
            time.sleep(.01)
        raise AssertionError(f"TUI did not settle; tail={bytes(self.out[-1000:])!r}")

    def send(self, data):
        os.write(self.fd, data)

    def resize(self, cols, rows):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def descendants(self):
        pids = [self.pid]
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
                for child in children:
                    pids.append(int(child))
        return pids

    def exit(self, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.read()
            done, status = os.waitpid(self.pid, os.WNOHANG)
            if done:
                self.status = status
                return os.waitstatus_to_exitcode(status)
            time.sleep(.01)
        raise AssertionError("TUI did not exit")

    def close(self):
        if self.status is None:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                self.status = os.waitpid(self.pid, 0)[1]
            except ChildProcessError:
                pass
        os.close(self.fd)


EXPECTED_TOOLS = {"read_file", "list_files", "write_file", "shell", "search", "find", "json", "pick", "diff", "web_search"}
BASE_TOOLS = {"read_file", "list_files", "write_file", "shell"}
DIRECT = {
    "search": ["search", "--workspace", WORKSPACE, "--pattern", "--backend", "--limit", "10", "--yes", "--json"],
    "find": ["find", "--workspace", WORKSPACE, "--pattern", "note", "--limit", "10", "--yes", "--json"],
    "json": ["json", "--workspace", WORKSPACE, "--file", WORKSPACE / "data.json", "--filter", ".", "--yes", "--json"],
    "pick": ["pick", "--workspace", WORKSPACE, "--file", WORKSPACE / "candidates", "--query", "alp", "--limit", "2", "--yes", "--json"],
    "diff": ["diff", "--workspace", WORKSPACE, "--old", WORKSPACE / "old.txt", "--new", WORKSPACE / "new.txt", "--yes", "--json"],
}
PROMPTS = {"search": "cap-search", "find": "cap-find", "json": "cap-json", "pick": "cap-pick", "diff": "cap-diff"}
tui = None
try:
    install_web_plugin()
    write_config()
    WEB_SERVER.reset(body=compact(fake_response(2)))
    expected = {name: direct_expected(arguments) for name, arguments in DIRECT.items()}
    expected["web_search"] = direct_expected(["web-search", "--query", "hello", "--limit", "2", "--yes"], WEB_SERVER.url)
    check("web agent route uses raw payload oracle", set(json.loads(expected["web_search"])) == {"results", "truncated"})

    for provider in ("openai", "anthropic"):
        for name, prompt in PROMPTS.items():
            before = len(PROVIDER_STATE["requests"])
            result = ask(prompt, provider)
            assert_done(result, name, expected[name])
            first = PROVIDER_STATE["requests"][before]
            check(f"{provider} {name} advertises exactly the enabled schema set",
                  request_tool_names(first, provider == "anthropic") == EXPECTED_TOOLS)
            check(f"{provider} {name} uses two provider turns", len(PROVIDER_STATE["requests"]) == before + 2)
        before = len(PROVIDER_STATE["requests"])
        WEB_SERVER.reset(body=compact(fake_response(2)))
        result = ask("cap-web", provider, approve=True)
        content = assert_done(result, "web_search", expected["web_search"], permission=True)
        check(f"{provider} web result is not an extension envelope",
              not ({"version", "id", "ok", "payload", "error"} & set(json.loads(content))))
        check(f"{provider} web schemas and turns", request_tool_names(PROVIDER_STATE["requests"][before], provider == "anthropic") == EXPECTED_TOOLS
              and len(PROVIDER_STATE["requests"]) == before + 2)
        record = WEB_SERVER.records[-1]
        request = json.loads(record["body"])
        validate_request(request, record["body"])
        check(f"{provider} web backend receives canonical authenticated request",
              record["path"] == "/search" and request == {"query": "hello", "limit": 2, "backend": "curl"}
              and record["authorization"] == "Bearer " + WEB_SECRET)
        save(f"capability-{provider}.ndjson", result.stdout)

    write_config(search="off")
    before = len(PROVIDER_STATE["requests"])
    result = ask("cap-search")
    check("off selection disables execution but preserves provider turn",
          result.returncode == 0 and tool_content(result, "search") == "ERROR invalid or disabled tool call"
          and rows(result)[-1]["event"] == "done")
    check("off selection omits only search schema",
          request_tool_names(PROVIDER_STATE["requests"][before]) == EXPECTED_TOOLS - {"search"})

    write_config()
    CONFIG_PATH.chmod(0o644)
    before = len(PROVIDER_STATE["requests"])
    result = ask("cap-search")
    check("invalid config mode fails closed", tool_content(result, "search") == "ERROR invalid or disabled tool call"
          and request_tool_names(PROVIDER_STATE["requests"][before]) == BASE_TOOLS)
    CONFIG_PATH.chmod(0o600)
    hidden = CONFIG_PATH.with_suffix(".hidden")
    CONFIG_PATH.rename(hidden)
    before = len(PROVIDER_STATE["requests"])
    result = ask("cap-search")
    check("missing config fails closed", tool_content(result, "search") == "ERROR invalid or disabled tool call"
          and request_tool_names(PROVIDER_STATE["requests"][before]) == BASE_TOOLS)
    hidden.rename(CONFIG_PATH)

    write_lock(trusted=False)
    WEB_SERVER.reset(body=compact(fake_response(2)))
    before = len(PROVIDER_STATE["requests"])
    result = ask("cap-web", approve=True)
    check("untrusted web lock disables schema and execution",
          tool_content(result, "web_search") == "ERROR invalid or disabled tool call"
          and request_tool_names(PROVIDER_STATE["requests"][before]) == EXPECTED_TOOLS - {"web_search"}
          and not WEB_SERVER.records)
    write_lock()

    hostile_home = environment("openai", WEB_SERVER.url)
    hostile_home["HOME"] = str(WORKSPACE / "project-home")
    before = len(PROVIDER_STATE["requests"])
    result = ask("cap-search", env=hostile_home)
    check("workspace-controlled HOME fails closed before any provider request",
          result.returncode == 1 and len(PROVIDER_STATE["requests"]) == before
          and not any(row.get("event") == "tool_result" for row in rows(result)),
          (result.returncode, result.stdout, result.stderr))
    check("workspace-controlled HOME reports the stable content-resolution error",
          result.stderr == b"harness: content resolution failed; run harness doctor\n",
          result.stderr)

    WEB_SERVER.reset(body=compact(fake_response(2)))
    before = len(PROVIDER_STATE["requests"])
    denied = ask("cap-web")
    check("web approval denial exits 3 before network or follow-up",
          denied.returncode == 3 and [row.get("event") for row in rows(denied)] == ["permission"]
          and not WEB_SERVER.records and len(PROVIDER_STATE["requests"]) == before + 1)
    approved = ask("cap-web", approve=True)
    assert_done(approved, "web_search", expected["web_search"], permission=True)
    check("web approval permits exactly one backend request", len(WEB_SERVER.records) == 1)

    outside_expected = direct_expected(["search", "--workspace", ROOT, "--pattern", "outside", "--yes", "--json"])
    outside_denied = ask("cap-outside")
    check("outside search requires approval", outside_denied.returncode == 3
          and [row.get("event") for row in rows(outside_denied)] == ["permission"])
    outside_approved = ask("cap-outside", approve=True)
    assert_done(outside_approved, "search", outside_expected, permission=True)

    write_config()
    PROVIDER_STATE["seen"].clear(); PROVIDER_STATE["release"].clear()
    before = len(PROVIDER_STATE["requests"])
    process = subprocess.Popen([BIN, "ask", "--json", "cap-search-gated"], cwd=WORKSPACE,
                               env=environment("openai", WEB_SERVER.url),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        check("gated provider request arrives", PROVIDER_STATE["seen"].wait(5))
        write_config(search="off")
        PROVIDER_STATE["release"].set()
        stdout, stderr = process.communicate(timeout=15)
    finally:
        PROVIDER_STATE["release"].set()
        if process.poll() is None:
            process.kill()
            process.communicate()
    gated = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
    check("execution rereads off selection after provider authorization",
          gated.returncode == 0 and tool_content(gated, "search") == "ERROR permission denied"
          and request_tool_names(PROVIDER_STATE["requests"][before]) == EXPECTED_TOOLS,
          (gated.stdout, gated.stderr))
    write_config()

    WEB_SERVER.reset(mode="echo")
    echoed = ask("cap-web", approve=True, session="capability-web")
    echoed_content = tool_content(echoed, "web_search")
    check("web auth secrets are redacted from successful model output",
          echoed.returncode == 0 and "[redacted]" in echoed_content
          and WEB_SECRET not in echoed.stdout.decode() and WEB_SECRET not in echoed.stderr.decode())
    check("web auth secrets are redacted from provider history and sessions",
          WEB_SECRET not in json.dumps(PROVIDER_STATE["requests"])
          and not scan_files(STATE, WEB_SECRET))
    save("capability-web-redacted.ndjson", echoed.stdout)

    WEB_SERVER.reset(status=500, mode="error-secret")
    hostile = ask("cap-web", approve=True)
    check("hostile web failure is generic and secret-free",
          hostile.returncode == 0 and tool_content(hostile, "web_search") == "ERROR capability failed"
          and WEB_SECRET not in hostile.stdout.decode() and WEB_SECRET not in hostile.stderr.decode())
    WEB_SERVER.reset(body=b"{", status=200)
    malformed = ask("cap-web", approve=True)
    check("malformed web success maps to invalid arguments",
          malformed.returncode == 0 and tool_content(malformed, "web_search") == "ERROR invalid capability arguments")

    WEB_SERVER.reset(body=compact(fake_response(2)), delay=5)
    slow_env = environment("openai", WEB_SERVER.url)
    slow_env["HARNESS_WEB_SEARCH_TIMEOUT_MS"] = "300"
    started = time.monotonic()
    timed = ask("cap-web", approve=True, env=slow_env)
    elapsed = time.monotonic() - started
    check("web timeout is bounded and mapped", timed.returncode == 0 and elapsed < 3
          and tool_content(timed, "web_search") == "ERROR capability timeout", elapsed)

    WEB_SERVER.reset(body=compact(fake_response(2)), delay=30)
    tui_env = environment("openai", WEB_SERVER.url)
    tui_env["HARNESS_WEB_SEARCH_TIMEOUT_MS"] = "10000"
    tui = Tui(tui_env)
    tui.wait(b"HarneSSS")
    mark = len(tui.out); tui.send(b"cap-web\r")
    tui.wait(b"approval required", mark); tui.send(b"y")
    WEB_SERVER.wait_request(5)
    descendants = tui.descendants()
    commands = {pid: cmdline(pid) for pid in descendants}
    # P5.4 stage 3 minimal repair (flagged for reviewer): the fixed-sibling
    # capability launcher is now exec'd through its verified descriptor, so its
    # argv[0] is /proc/self/fd/N (the recorded residual) rather than the binary
    # path. Identify the child by its exact fixed argv tail and confirm the exec'd
    # inode is the fixed-sibling harness binary via /proc/<pid>/exe — strictly more
    # authoritative than the argv[0] text. The assertion is unchanged in intent:
    # exactly one live capability child running the harness binary with the fixed
    # argv; no check is deleted or weakened.
    expected_tail = ["web-search", "--query", "hello", "--limit", "2", "--yes"]

    def is_capability_child(pid, argv):
        if len(argv) != 1 + len(expected_tail) or argv[1:] != expected_tail:
            return False
        try:
            return os.readlink(f"/proc/{pid}/exe") == str(Path(BIN).resolve())
        except OSError:
            return False

    direct_pids = [pid for pid, argv in commands.items() if argv and is_capability_child(pid, argv)]
    check("live capability child has exact fixed argv", len(direct_pids) == 1, commands)
    direct_pid = direct_pids[0]
    actual_env = environ(direct_pid)
    capability_token = actual_env.pop("HARNESS_CAPABILITY_TOKEN", "")
    check("capability token is a random lowercase 128-bit identity",
          len(capability_token) == 32 and all(c in "0123456789abcdef" for c in capability_token), capability_token)
    expected_env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TZ": "UTC",
        "HOME": str(HOME), "XDG_CONFIG_HOME": str(CONFIG), "XDG_STATE_HOME": str(STATE),
        "HARNESS_WEB_SEARCH_BASE_URL": WEB_SERVER.url, "HARNESS_WEB_SEARCH_AUTH_FILE": str(AUTH),
        "HARNESS_WEB_SEARCH_TIMEOUT_MS": "10000",
    }
    check("live capability child environment is exact allowlist", actual_env == expected_env, actual_env)
    check("live capability child cwd is workspace", os.readlink(f"/proc/{direct_pid}/cwd") == str(WORKSPACE))
    descendant_env = b"".join(Path(f"/proc/{pid}/environ").read_bytes() for pid in descendants[1:]
                              if Path(f"/proc/{pid}/environ").exists())
    descendant_cmd = b"".join(Path(f"/proc/{pid}/cmdline").read_bytes() for pid in descendants[1:]
                              if Path(f"/proc/{pid}/cmdline").exists())
    check("no provider or canary secrets cross capability process tree",
          PROVIDER_SECRET.encode() not in descendant_env + descendant_cmd
          and ENV_CANARY.encode() not in descendant_env + descendant_cmd
          and WEB_SECRET.encode() not in descendant_env + descendant_cmd)
    curl_argv = [argv for argv in commands.values() if argv and Path(argv[0]).name == "curl"]
    check("curl uses fd snapshot rather than original auth pathname",
          bool(curl_argv) and all(str(AUTH) not in argv and WEB_SECRET not in argv for argv in curl_argv), curl_argv)
    captured = [pid for pid in descendants if pid != tui.pid]
    token_env = {pid: environ(pid).get("HARNESS_CAPABILITY_TOKEN") for pid in captured if cmdline(pid)}
    check("capability token survives every delegated scrub layer",
          bool(token_env) and all(value == capability_token for value in token_env.values()), token_env)
    mark = len(tui.out); tui.send(b"\x1b")
    tui.wait(b"cancelled", mark); tui.wait_idle(mark)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and any(pid_running(pid) for pid in captured):
        time.sleep(.01)
    check("TUI Escape kills the complete capability process tree",
          not any(pid_running(pid) for pid in captured), [(pid, cmdline(pid)) for pid in captured if pid_running(pid)])
    tui.send(b"\x03"); tui.send(b"\x03")
    check("TUI remains usable after capability cancellation", tui.exit() == 0)
    save("capability-cancellation.ansi", tui.out)
    tui.close(); tui = None

    write_config(json="jq")
    tui = Tui(environment("openai", WEB_SERVER.url))
    tui.wait(b"HarneSSS")
    mark = len(tui.out); tui.send(b"cap-json-slow\r")
    deadline = time.monotonic() + 8
    jq_pids = []
    descendants = []
    commands = {}
    while time.monotonic() < deadline:
        tui.read()
        descendants = tui.descendants()
        commands = {pid: cmdline(pid) for pid in descendants}
        jq_pids = [pid for pid, argv in commands.items()
                   if argv and Path(argv[0]).name == "jq"]
        if jq_pids:
            for pid in jq_pids:
                os.kill(pid, signal.SIGSTOP)
                CONTROLLED_PIDS.add(pid)
            break
    check("classic jq delegate is held for cancellation", len(jq_pids) == 1,
          (commands, bytes(tui.out[-2000:]), PROVIDER_STATE["paths"][-4:]))
    captured = [pid for pid in descendants if pid != tui.pid]
    token_values = {environ(pid).get("HARNESS_CAPABILITY_TOKEN") for pid in captured if cmdline(pid)}
    check("classic delegate tree shares one valid capability token",
          len(token_values) == 1 and None not in token_values
          and len(next(iter(token_values))) == 32
          and all(c in "0123456789abcdef" for c in next(iter(token_values))), token_values)
    mark = len(tui.out); tui.send(b"\x1b")
    tui.wait(b"cancelled", mark); tui.wait_idle(mark)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and any(pid_running(pid) for pid in captured):
        time.sleep(.01)
    check("TUI Escape kills timed classic delegate process groups",
          not any(pid_running(pid) for pid in captured), [(pid, cmdline(pid)) for pid in captured if pid_running(pid)])
    CONTROLLED_PIDS.clear()
    tui.send(b"\x03"); tui.send(b"\x03")
    check("TUI remains usable after classic delegate cancellation", tui.exit() == 0)
    save("capability-classic-cancellation.ansi", tui.out)
    tui.close(); tui = None
    write_config()

    check("all provider requests used expected wire routes",
          all(path in ("/v1/chat/completions", "/v1/messages") for path in PROVIDER_STATE["paths"]))
    result = {"ok": True, "checks": CHECKS, "provider_requests": len(PROVIDER_STATE["requests"]),
              "platform": "Linux x86-64", "network": "loopback only"}
    encoded = json.dumps(result, indent=2).encode() + b"\n"
    if OUTPUT:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_bytes(encoded)
    save("capability-tools-integration.json", encoded)
    print(f"ok: {len(CHECKS)} capability integration checks")
finally:
    if tui is not None:
        tui.close()
    for pid in CONTROLLED_PIDS:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    WEB_SERVER.close()
    PROVIDER_SERVER.shutdown()
    PROVIDER_SERVER.server_close()
    PROVIDER_THREAD.join(timeout=2)
    TMP.cleanup()
