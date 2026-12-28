#!/usr/bin/env python3
"""Built-binary capability/provider/installer integration on Linux x86-64.

All services are loopback fixtures. HOME, config, state, and workspace are
siblings so project-controlled configuration cannot silently disable tools.
"""
import hashlib
import json
import os
from functools import partial
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time

from harness_support import (
    DEFAULT_ENV,
    TuiSession,
    ask_args,
    check as support_check,
    json_lines,
    pid_running,
    proc_cmdline,
    proc_environ,
    run_process,
    save_evidence,
)
from provider_support import (
    ProviderHandlerBase,
    anthropic_final,
    openai_final,
    prompt_of,
    provider_env,
    start_loopback,
    tool_opening,
)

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
    **DEFAULT_ENV,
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
save = partial(save_evidence, EVIDENCE)


check = partial(support_check, checks=CHECKS)


def environment(provider="openai", web_url=None):
    env = dict(BASE)
    env.update(provider_env(provider, PROVIDER_BASE, PROVIDER_SECRET))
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
    return run_process([BIN, *arguments], cwd=WORKSPACE, env=direct_environment(web_url), timeout=timeout)


def install_web_plugin():
    result = run_direct(["extension", "install", PLUGIN_MANIFEST, PLUGIN_ENTRY, "--json"])
    check("curated web plugin installs into isolated lock", result.returncode == 0, (result.stdout, result.stderr))
    row = json.loads(result.stdout)
    check("curated web plugin is enabled and trusted",
          len(row["extensions"]) == 1 and row["extensions"][0]["enabled"] is True
          and row["extensions"][0]["trusted"] is True and LOCK_PATH.exists())


FINAL = openai_final()
ANTH_FINAL = anthropic_final()

SPECS = {
    "cap-search": ("bgrep", {"pattern": "--backend", "limit": 10}),
    "cap-search-gated": ("bgrep", {"pattern": "--backend", "limit": 10}),
    "cap-find": ("bfind", {"pattern": "note", "limit": 10}),
    "cap-json": ("bjson", {"file": "data.json", "filter": "."}),
    "cap-json-slow": ("bjson", {"file": "large.json", "filter": "."}),
    "cap-pick": ("bpick", {"file": "candidates", "query": "alp", "limit": 2}),
    "cap-diff": ("bdiff", {"old": "old.txt", "new": "new.txt"}),
    "cap-web": ("bweb", {"query": "hello", "limit": 2}),
    "cap-outside": ("bgrep", {"path": "..", "pattern": "outside"}),
}
PROVIDER_STATE = {"requests": [], "paths": [], "seen": threading.Event(), "release": threading.Event()}


class ProviderHandler(ProviderHandlerBase):
    secrets = PROVIDER_SECRET
    require_anthropic_version = True

    def do_POST(self):
        body = self.read_body()
        PROVIDER_STATE["requests"].append(body)
        PROVIDER_STATE["paths"].append(self.path)
        PROVIDER_STATE["seen"].set()
        anthropic = self.anthropic()
        if not self.authorized():
            self.reject(); return
        prompt, has_tool = prompt_of(body, anthropic)
        if prompt == "cap-search-gated" and not has_tool:
            if not PROVIDER_STATE["release"].wait(10):
                self.reject(500); return
        try:
            payload = ANTH_FINAL if anthropic else FINAL
            if not has_tool:
                name, arguments = SPECS[prompt]
                payload = tool_opening(name, arguments, anthropic)
        except KeyError:
            payload = b""
        self.send_sse_reply(payload)


PROVIDER_SERVER, PROVIDER_BASE = start_loopback(ProviderHandler)
WEB_SERVER = WebServer()


def ask(prompt, provider="openai", approve=False, env=None, session=None, timeout=15):
    args = [BIN, *ask_args(prompt, json_output=True, approve=approve, session=session)]
    return run_process(args, cwd=WORKSPACE, env=env or environment(provider, WEB_SERVER.url), timeout=timeout)


def rows(result):
    return json_lines(result.stdout)


def ask_counted(prompt, **kwargs):
    before = len(PROVIDER_STATE["requests"])
    return before, ask(prompt, **kwargs)


BLOOD_TOOL_NAMES = {"search": "bgrep", "find": "bfind", "json": "bjson", "pick": "bpick",
                    "diff": "bdiff", "web_search": "bweb"}


def tool_content(result, name):
    name = BLOOD_TOOL_NAMES.get(name, name)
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


def cancel_and_close_tui(tui, captured, kill_label, usable_label, artifact, *, clear_controlled=False):
    mark = len(tui.out)
    tui.send(b"\x1b")
    tui.wait(b"cancelled", mark)
    tui.wait_idle(mark)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and any(pid_running(pid) for pid in captured):
        time.sleep(.01)
    check(kill_label, not any(pid_running(pid) for pid in captured),
          [(pid, proc_cmdline(pid)) for pid in captured if pid_running(pid)])
    if clear_controlled:
        CONTROLLED_PIDS.clear()
    tui.send(b"\x03"); tui.send(b"\x03")
    check(usable_label, tui.exit() == 0)
    save(artifact, tui.out)
    tui.close()


class Tui(TuiSession):
    def __init__(self, env):
        super().__init__([BIN, "tui"], WORKSPACE, env, cols=100, rows=30, kill_group=True)


EXPECTED_TOOLS = {"bread", "blist", "bwrite", "bshell", "task", "bgrep", "bfind", "bjson", "bpick", "bdiff", "bweb"}
BASE_TOOLS = {"bread", "blist", "bwrite", "bshell", "task"}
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
            before, result = ask_counted(prompt, provider=provider)
            assert_done(result, name, expected[name])
            first = PROVIDER_STATE["requests"][before]
            check(f"{provider} {name} advertises exactly the enabled schema set",
                  request_tool_names(first, provider == "anthropic") == EXPECTED_TOOLS)
            check(f"{provider} {name} uses two provider turns", len(PROVIDER_STATE["requests"]) == before + 2)
        WEB_SERVER.reset(body=compact(fake_response(2)))
        before, result = ask_counted("cap-web", provider=provider, approve=True)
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
    before, result = ask_counted("cap-search")
    check("off selection disables execution but preserves provider turn",
          result.returncode == 0 and tool_content(result, "search") == "ERROR invalid or disabled tool call"
          and rows(result)[-1]["event"] == "done")
    check("off selection omits only search schema",
          request_tool_names(PROVIDER_STATE["requests"][before]) == EXPECTED_TOOLS - {"bgrep"})

    write_config()
    CONFIG_PATH.chmod(0o644)
    before, result = ask_counted("cap-search")
    check("invalid config mode fails closed", tool_content(result, "search") == "ERROR invalid or disabled tool call"
          and request_tool_names(PROVIDER_STATE["requests"][before]) == BASE_TOOLS)
    CONFIG_PATH.chmod(0o600)
    hidden = CONFIG_PATH.with_suffix(".hidden")
    CONFIG_PATH.rename(hidden)
    before, result = ask_counted("cap-search")
    check("missing config fails closed", tool_content(result, "search") == "ERROR invalid or disabled tool call"
          and request_tool_names(PROVIDER_STATE["requests"][before]) == BASE_TOOLS)
    hidden.rename(CONFIG_PATH)

    write_lock(trusted=False)
    WEB_SERVER.reset(body=compact(fake_response(2)))
    before, result = ask_counted("cap-web", approve=True)
    check("untrusted web lock disables schema and execution",
          tool_content(result, "web_search") == "ERROR invalid or disabled tool call"
          and request_tool_names(PROVIDER_STATE["requests"][before]) == EXPECTED_TOOLS - {"bweb"}
          and not WEB_SERVER.records)
    write_lock()

    hostile_home = environment("openai", WEB_SERVER.url)
    hostile_home["HOME"] = str(WORKSPACE / "project-home")
    before, result = ask_counted("cap-search", env=hostile_home)
    check("workspace-controlled HOME fails closed before any provider request",
          result.returncode == 1 and len(PROVIDER_STATE["requests"]) == before
          and not any(row.get("event") == "tool_result" for row in rows(result)),
          (result.returncode, result.stdout, result.stderr))
    check("workspace-controlled HOME reports the stable content-resolution error",
          result.stderr == b"harness: content resolution failed; run harness doctor\n",
          result.stderr)

    WEB_SERVER.reset(body=compact(fake_response(2)))
    before, denied = ask_counted("cap-web")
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
    descendants = tui.descendant_pids()
    commands = {pid: proc_cmdline(pid) for pid in descendants}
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
    actual_env = proc_environ(direct_pid)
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
    token_env = {pid: proc_environ(pid).get("HARNESS_CAPABILITY_TOKEN") for pid in captured if proc_cmdline(pid)}
    check("capability token survives every delegated scrub layer",
          bool(token_env) and all(value == capability_token for value in token_env.values()), token_env)
    cancel_and_close_tui(tui, captured, "TUI Escape kills the complete capability process tree",
                         "TUI remains usable after capability cancellation", "capability-cancellation.ansi")
    tui = None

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
        descendants = tui.descendant_pids()
        commands = {pid: proc_cmdline(pid) for pid in descendants}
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
    token_values = {proc_environ(pid).get("HARNESS_CAPABILITY_TOKEN") for pid in captured if proc_cmdline(pid)}
    check("classic delegate tree shares one valid capability token",
          len(token_values) == 1 and None not in token_values
          and len(next(iter(token_values))) == 32
          and all(c in "0123456789abcdef" for c in next(iter(token_values))), token_values)
    cancel_and_close_tui(tui, captured, "TUI Escape kills timed classic delegate process groups",
                         "TUI remains usable after classic delegate cancellation",
                         "capability-classic-cancellation.ansi", clear_controlled=True)
    tui = None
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
    TMP.cleanup()
