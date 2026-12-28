#!/usr/bin/env python3
"""ACP v1 stdio integration tests for harness-acp and the `harness acp` launcher hop.

Drives BOTH entry paths over newline-delimited JSON-RPC 2.0 subprocess pipes:
  * ./harness acp [--fake]     (launcher exec hop through the marker pair
    --harness-internal-acp-delegate / HARNESS_ACP_DELEGATING=1)
  * ./harness-acp acp [--fake] (direct unmarked invocation)

Every stdout line the server emits must parse as JSON with jsonrpc=="2.0"
(stdout hygiene); AcpClient.recv() enforces this on every single read, so any
stray non-JSON output fails the run immediately. Each client gets an isolated
tempfile HOME/XDG_CONFIG_HOME/XDG_STATE_HOME and its own workspace.

Permission, cancel, and session/load flows run against a scripted loopback
HTTP provider that reuses the tests/harness_integration.py ThreadingHTTPServer
pattern (SSE chat-completions keyed off the latest user message). The fake
provider only scripts two turns and the agent's provider_turn persists across
resume, so any flow needing a follow-up prompt after session/load uses the
scripted provider instead of --fake.

Trace equivalence: the identical scripted fake-provider session is run through
the CLI (`harness ask --json --fake` NDJSON) and through ACP session/update
notifications, and the normalized traces are asserted 1:1 (text Reading <->
agent_message_chunk Reading; tool_result read_file "MIT\\n" <-> tool_call_update
completed rawOutput "MIT\\n"; text Done <-> agent_message_chunk Done; done <->
stopReason end_turn). Worker/CLI trace identity itself is already proven by the
Blood test app/ui/run_tests.blood:26 ("worker and CLI emit the identical fake
NDJSON trace"), so it is referenced here rather than duplicated.
"""
import argparse
import json
import os
import re
import select
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from harness_support import check as support_check, clean_environment, isolated_env, run_process
from provider_support import (
    ProviderHandlerBase,
    openai_final,
    openai_tool_opening,
    prompt_of,
    sse,
    start_loopback,
)

parser = argparse.ArgumentParser()
parser.add_argument("launcher", type=Path)
parser.add_argument("acp", type=Path)
parser.add_argument("--output", type=Path)
args = parser.parse_args()
LAUNCHER = args.launcher.resolve()
ACP = args.acp.resolve()
CHECKS = []


check = lambda name, condition, detail=None: support_check(name, condition, detail, checks=CHECKS)


class RecvTimeout(Exception):
    pass


class AcpClient:
    """One ACP server over stdin/stdout pipes with strict stdout hygiene."""

    def __init__(self, argv, env, cwd):
        self.proc = subprocess.Popen([str(part) for part in argv], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=str(cwd), env=env)
        self.buf = b""

    def send(self, message):
        self.send_raw(json.dumps(message, separators=(",", ":")).encode() + b"\n")

    def send_raw(self, data):
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def recv(self, timeout=10.0):
        """Return (raw_line, message); every line must be JSON-RPC 2.0."""
        deadline = time.monotonic() + timeout
        fd = self.proc.stdout.fileno()
        while True:
            if b"\n" in self.buf:
                line, _, self.buf = self.buf.partition(b"\n")
                return line, self._parse(line)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RecvTimeout(f"no stdout line within {timeout}s")
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                raise RecvTimeout(f"no stdout line within {timeout}s")
            chunk = os.read(fd, 65536)
            if not chunk:
                raise AssertionError(f"server closed stdout unexpectedly; buffered={self.buf!r}")
            self.buf += chunk

    @staticmethod
    def _parse(line):
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            raise AssertionError(f"stdout line is not JSON: {line!r} ({error})")
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise AssertionError(f"stdout line is not JSON-RPC 2.0: {line!r}")
        return message

    def expect_silence(self, timeout=1.0):
        try:
            line, _ = self.recv(timeout=timeout)
        except RecvTimeout:
            return
        raise AssertionError(f"expected zero output, got {line!r}")

    def close(self):
        self.proc.stdin.close()
        code = self.proc.wait(timeout=10)
        err = self.proc.stderr.read()
        leftover = self.buf + self.proc.stdout.read()
        return code, err, leftover


# ---------- scripted loopback provider (tests/harness_integration.py pattern) ----------

READ_ARGUMENTS = json.dumps({"path": "LICENSE"}, separators=(",", ":"))
WRITE_ARGUMENTS = json.dumps({"path": "note", "content": "written"}, separators=(",", ":"))
READ_OPENING = sse({"content": "Reading"}) + openai_tool_opening("read_file", READ_ARGUMENTS)
WRITE_OPENING = openai_tool_opening("write_file", WRITE_ARGUMENTS)
FINAL = openai_final()
AGAIN = openai_final("Again")

PROVIDER = {"release": threading.Event()}


class ProviderHandler(ProviderHandlerBase):
    """Scripts SSE responses off the latest user message; write_file always asks."""

    def do_POST(self):
        body = self.read_body()
        prompt, has_tool = prompt_of(body, False)
        self.begin_sse()
        if has_tool:
            self.write_sse(FINAL)
        elif prompt == "write":
            self.write_sse(WRITE_OPENING)
        elif prompt == "hold":
            if self.write_sse(sse({"content": "Reading"})):
                PROVIDER["release"].wait(10)
                self.write_sse(FINAL)
        elif prompt == "follow-up":
            self.write_sse(AGAIN)
        else:
            self.write_sse(READ_OPENING)
        self.end_sse()


provider_server, PROVIDER_BASE = start_loopback(ProviderHandler)


# ---------- isolated fixtures and shared helpers ----------

def isolated_environment(root, provider=False):
    extra = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    if provider:
        extra.update({"HARNESS_OPENAI_BASE_URL": PROVIDER_BASE,
                      "HARNESS_OPENAI_API_KEY": "test-key",
                      "HARNESS_OPENAI_MODEL": "test-model"})
    return isolated_env(root, base=clean_environment("HARNESS_"), extra=extra)


class Fixture:
    """Isolated tempfile HOME/XDG_CONFIG_HOME/XDG_STATE_HOME plus a workspace."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="harness-acp-integration-")
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "LICENSE").write_text("MIT\n")
        for name in ("home", "config", "state"):
            (self.root / name).mkdir()

    def client(self, argv, fake=False, provider=False):
        return AcpClient([*argv] + (["--fake"] if fake else []),
                         isolated_environment(self.root, provider=provider), self.workspace)

    def session(self, argv, *, fake=False, provider=False):
        client = self.client(argv, fake=fake, provider=provider)
        initialize(client)
        return client, open_session(client, self)

    def session_log(self, session_id):
        return self.root / "state" / "harness" / "sessions" / session_id / "session.log"


DRIVERS = (("launcher", [str(LAUNCHER), "acp"]), ("direct", [str(ACP), "acp"]))

INITIALIZE_RESULT = {
    "protocolVersion": 1,
    "agentCapabilities": {"loadSession": True,
                          "promptCapabilities": {"image": True, "audio": False, "embeddedContext": False},
                          "mcpCapabilities": {"http": False, "sse": False}},
    "authMethods": [],
    "agentInfo": {"name": "harness", "version": "0.1.0"},
}
INITIALIZE_LINE = (b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":1,'
                   b'"agentCapabilities":{"loadSession":true,"promptCapabilities":{"image":true,'
                   b'"audio":false,"embeddedContext":false},"mcpCapabilities":{"http":false,"sse":false}},'
                   b'"authMethods":[],"agentInfo":{"name":"harness","version":"0.1.0"}}}')
EXPECTED_OPTIONS = [
    {"optionId": "allow-once", "name": "Allow once", "kind": "allow_once"},
    {"optionId": "reject-once", "name": "Reject", "kind": "reject_once"},
    {"optionId": "allow-always", "name": "Always allow for this session", "kind": "allow_always"},
    {"optionId": "reject-always", "name": "Always reject for this session", "kind": "reject_always"},
]


_ANY = object()


def send_request(client, ident, method, params=None):
    message = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        message["params"] = params
    client.send(message)


def send_notification(client, method, params=None):
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    client.send(message)


def recv_until(client, ident):
    frames = []
    while True:
        _, message = client.recv()
        if message.get("id") == ident and "method" not in message:
            return frames, message
        frames.append(message)


def is_error(message, code, ident=_ANY):
    return ((ident is _ANY or message.get("id") == ident)
            and message.get("error", {}).get("code") == code)


def session_params(fixture, **extra):
    return {"cwd": str(fixture.workspace), "mcpServers": [], **extra}


def initialize(client, ident=1, version=1):
    send_request(client, ident, "initialize", {"protocolVersion": version})
    return client.recv()


def session_new(client, params, ident=2):
    send_request(client, ident, "session/new", params)
    return client.recv()


def prompt(client, session_id, text, ident=3):
    send_request(client, ident, "session/prompt",
                 {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]})


def select_option(option):
    return lambda message: {"outcome": {"outcome": "selected", "optionId": option}}


def update_of(message):
    return message["params"]["update"]


def run_prompt(client, session_id, text, ident, decide=None, timeout=15.0):
    """Drive one prompt turn; answer permission requests via decide(message)->result.

    Returns (updates, permission_requests, others, response) where updates are
    (sessionId, update) tuples and others are interleaved frames with other ids.
    """
    prompt(client, session_id, text, ident)
    updates, requests, others = [], [], []
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RecvTimeout(f"prompt id {ident!r} did not finish")
        _, message = client.recv(timeout=remaining)
        method = message.get("method")
        if method == "session/update":
            updates.append((message["params"]["sessionId"], update_of(message)))
        elif method == "session/request_permission":
            requests.append(message)
            if decide is not None:
                client.send({"jsonrpc": "2.0", "id": message["id"], "result": decide(message)})
        elif message.get("id") == ident:
            return updates, requests, others, message
        else:
            others.append(message)


def close_clean(client, driver, label):
    code, err, leftover = client.close()
    check(f"{driver}: {label} exits 0 with empty stderr and no trailing stdout bytes",
          code == 0 and err == b"" and leftover == b"", (code, err, leftover))


def open_session(client, fixture, ident=2):
    _, message = session_new(client, session_params(fixture), ident=ident)
    return message["result"]["sessionId"]


# ---------- fake-provider protocol suite (runs against both drivers) ----------

def test_initialize_negotiation(driver, argv):
    fixture = Fixture()
    client = fixture.client(argv, fake=True)
    line, message = initialize(client, ident=1, version=1)
    check(f"{driver}: initialize answers the exact agentCapabilities/authMethods/agentInfo",
          message.get("id") == 1 and message.get("result") == INITIALIZE_RESULT, message)
    check(f"{driver}: initialize frame is byte-exact compact JSON", line == INITIALIZE_LINE, line)
    _, message = initialize(client, ident=2, version=1)
    check(f"{driver}: duplicate initialize is -32600", is_error(message, -32600, 2), message)
    close_clean(client, driver, "initialize client")
    fresh = fixture.client(argv, fake=True)
    send_request(fresh, 5, "initialize", {})
    _, message = fresh.recv()
    check(f"{driver}: initialize without protocolVersion is -32602", is_error(message, -32602, 5), message)
    close_clean(fresh, driver, "initialize params client")

    other = Fixture()
    client = other.client(argv, fake=True)
    _, message = initialize(client, ident=1, version=99)
    check(f"{driver}: initialize offering protocolVersion 99 still answers 1 in-band",
          message.get("result") == INITIALIZE_RESULT, message)
    close_clean(client, driver, "version-99 client")


def test_pre_initialize_refused(driver, argv):
    fixture = Fixture()
    client = fixture.client(argv, fake=True)
    _, message = session_new(client, session_params(fixture), ident=1)
    check(f"{driver}: session/new before initialize is -32600", is_error(message, -32600, 1), message)
    prompt(client, "acp-1", "inspect", ident=2)
    _, message = client.recv()
    check(f"{driver}: session/prompt before initialize is -32600", is_error(message, -32600, 2), message)
    _, message = initialize(client, ident=3)
    check(f"{driver}: server accepts initialize after pre-initialize refusals",
          message.get("result") == INITIALIZE_RESULT, message)
    close_clean(client, driver, "pre-initialize client")


def test_malformed_and_batch(driver, argv):
    fixture = Fixture()
    client = fixture.client(argv, fake=True)
    client.send_raw(b"not json\n")
    line, message = client.recv()
    check(f"{driver}: malformed JSON is -32700 with id null",
          line == b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}', line)
    client.send_raw(b'[{"jsonrpc":"2.0","id":1,"method":"initialize"}]\n')
    line, message = client.recv()
    check(f"{driver}: batch array is -32600 with id null",
          line == b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid Request"}}', line)
    client.send_raw(b'{"jsonrpc":"2.0","id":1,"method":"initialize"} trailing\n')
    _, message = client.recv()
    check(f"{driver}: trailing garbage after one JSON value is -32700",
          is_error(message, -32700, None), message)
    client.send_raw(b'{"jsonrpc":"1.0","id":1,"method":"initialize"}\n')
    _, message = client.recv()
    check(f"{driver}: wrong jsonrpc version is -32600", is_error(message, -32600, None), message)
    _, message = initialize(client, ident=5)
    check(f"{driver}: server still initializes after malformed input",
          message.get("result") == INITIALIZE_RESULT, message)
    close_clean(client, driver, "malformed client")


def test_unknown_method_and_notification_silence(driver, argv):
    fixture = Fixture()
    client = fixture.client(argv, fake=True)
    initialize(client)
    send_request(client, 4, "no/such", {})
    _, message = client.recv()
    check(f"{driver}: unknown method is -32601", is_error(message, -32601, 4), message)
    send_notification(client, "initialized")
    send_notification(client, "no/such")
    send_notification(client, "session/cancel", {"sessionId": "acp-1"})
    client.expect_silence()
    check(f"{driver}: unknown notifications and idle session/cancel produce zero output", True)
    send_request(client, 5, "no/such", {})
    _, message = client.recv()
    check(f"{driver}: server still answers after silent notifications", is_error(message, -32601, 5), message)
    close_clean(client, driver, "notification client")


def test_oversized_line(driver, argv):
    fixture = Fixture()
    client = fixture.client(argv, fake=True)
    initialize(client)
    client.send_raw(b"x" * (1_048_576 + 16) + b"\n")
    line, message = client.recv()
    check(f"{driver}: line over 1 MiB is -32600 with id null",
          line == b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid Request"}}', line)
    send_request(client, 9, "no/such", {})
    _, message = client.recv()
    check(f"{driver}: server stays responsive after an oversized line", is_error(message, -32601, 9), message)
    close_clean(client, driver, "oversized client")


def test_session_new_validation(driver, argv):
    fixture = Fixture()
    client = fixture.client(argv, fake=True)
    initialize(client)
    base = session_params(fixture)
    line, message = session_new(client, base, ident=7)
    first = message["result"]["sessionId"]
    check(f"{driver}: session/new returns sessionId matching ^acp-\\d+$",
          re.fullmatch(r"acp-\d+", first) is not None, first)
    check(f"{driver}: integer id echo is byte-exact", b'"id":7,' in line, line)
    line, message = session_new(client, base, ident="abc")
    second = message["result"]["sessionId"]
    check(f"{driver}: string id echo is byte-exact", b'"id":"abc",' in line, line)
    check(f"{driver}: session ids are distinct per session/new",
          re.fullmatch(r"acp-\d+", second) is not None and second != first, (first, second))
    for label, params in [
        ("non-empty mcpServers", {**base, "mcpServers": [{"name": "x"}]}),
        ("missing mcpServers", {"cwd": base["cwd"]}),
        ("systemPrompt", {**base, "systemPrompt": "x"}),
        ("additionalDirectories", {**base, "additionalDirectories": []}),
        ("configOptions", {**base, "configOptions": []}),
        ("relative cwd", {**base, "cwd": "relative"}),
    ]:
        _, message = session_new(client, params, ident=label)
        check(f"{driver}: session/new with {label} is -32602", is_error(message, -32602), message)
    close_clean(client, driver, "session/new validation client")


def test_prompt_param_validation(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, fake=True)
    send_request(client, 3, "session/prompt",
                 {"sessionId": sid, "prompt": [{"type": "image", "data": "x"}]})
    _, message = client.recv()
    check(f"{driver}: image prompt block is -32602", is_error(message, -32602, 3), message)
    send_request(client, 4, "session/prompt",
                 {"sessionId": sid, "prompt": [{"type": "text", "text": ""}]})
    _, message = client.recv()
    check(f"{driver}: empty text prompt block is -32602", is_error(message, -32602, 4), message)
    prompt(client, "acp-9", "hi", ident=5)
    _, message = client.recv()
    check(f"{driver}: prompt on unknown session is -32002 with data.sessionId echoed",
          is_error(message, -32002) and message.get("error", {}).get("data") == {"sessionId": "acp-9"}, message)
    send_request(client, 6, "session/load", {"sessionId": "acp-9", **session_params(fixture)})
    _, message = client.recv()
    check(f"{driver}: load of unknown session is -32002 with data.sessionId echoed",
          is_error(message, -32002) and message.get("error", {}).get("data") == {"sessionId": "acp-9"}, message)
    prompt(client, "../x", "hi", ident=7)
    _, message = client.recv()
    check(f"{driver}: prompt with invalid session id format is -32602", is_error(message, -32602, 7), message)
    send_request(client, 8, "session/load", {"sessionId": "../x", **session_params(fixture)})
    _, message = client.recv()
    check(f"{driver}: load with invalid session id format is -32602", is_error(message, -32602, 8), message)
    close_clean(client, driver, "prompt validation client")


def test_fake_prompt_streaming_order(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, fake=True)
    updates, requests, others, response = run_prompt(client, sid, "inspect", 3)
    expected = [
        {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "inspect"}},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Reading"}},
        {"sessionUpdate": "tool_call", "toolCallId": "call_1", "title": "read_file", "name": "read_file",
         "kind": "read", "status": "pending", "rawInput": "{\"path\":\"LICENSE\"}"},
        {"sessionUpdate": "tool_call_update", "toolCallId": "call_1", "status": "completed",
         "rawOutput": "MIT\n"},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done"}},
    ]
    check(f"{driver}: fake prompt streams the exact update sequence",
          [update for _, update in updates] == expected, updates)
    check(f"{driver}: fake prompt updates all target the new session",
          all(session == sid for session, _ in updates), updates)
    check(f"{driver}: fake prompt needs no permission and no stray frames",
          not requests and not others, (requests, others))
    check(f"{driver}: fake prompt result is stopReason end_turn",
          response.get("id") == 3 and response.get("result") == {"stopReason": "end_turn"}, response)
    close_clean(client, driver, "fake streaming client")


def test_fake_prompt_image_blocks(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, fake=True)
    send_request(client, 7, "session/prompt", {
        "sessionId": sid, "prompt": [
            {"type": "text", "text": "look"},
            {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"},
        ],
    })
    updates, others, response = [], [], None
    deadline = time.monotonic() + 15.0
    while response is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RecvTimeout("image prompt did not finish")
        _, message = client.recv(timeout=remaining)
        if message.get("method") == "session/update":
            updates.append(update_of(message))
        elif message.get("id") == 7:
            response = message
        else:
            others.append(message)
    check(f"{driver}: image prompt streams user text, image block, and assistant response",
          updates[:3] == [
              {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "look"}},
              {"sessionUpdate": "user_message_chunk",
               "content": {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}},
              {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Reading"}},
          ] and not others and response.get("result") == {"stopReason": "end_turn"},
          (updates, others, response))
    close_clean(client, driver, "image prompt client")


def test_cancel_request_form(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, fake=True)
    send_request(client, 5, "session/cancel", {"sessionId": sid})
    _, message = client.recv()
    check(f"{driver}: session/cancel sent as a request is -32600", is_error(message, -32600, 5), message)
    close_clean(client, driver, "cancel-request client")


# ---------- scripted-provider suite (runs against both drivers) ----------

def test_permission_allow_once(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, provider=True)
    updates, requests, others, response = run_prompt(client, sid, "write", 3, decide=select_option("allow-once"))
    check(f"{driver}: allow_once asks exactly one session/request_permission",
          len(requests) == 1 and re.fullmatch(r"acp-s-\d+", str(requests[0].get("id"))) is not None,
          requests)
    params = requests[0]["params"] if requests else {}
    check(f"{driver}: permission request carries the exact toolCall and four options",
          params.get("sessionId") == sid
          and params.get("toolCall") == {"toolCallId": "call_1", "title": "write_file", "status": "pending"}
          and params.get("options") == EXPECTED_OPTIONS, params)
    kinds = [update["sessionUpdate"] for _, update in updates]
    check(f"{driver}: allow_once executes and completes the write_file call",
          kinds == ["user_message_chunk", "tool_call", "tool_call_update", "agent_message_chunk"]
          and updates[1][1].get("kind") == "edit" and updates[1][1].get("rawInput") == WRITE_ARGUMENTS
          and updates[2][1].get("status") == "completed"
          and re.fullmatch(r"wrote .*/note \(7 bytes\)", updates[2][1].get("rawOutput", "")) is not None
          and str(fixture.workspace) in updates[2][1].get("rawOutput", ""), updates)
    check(f"{driver}: allow_once writes the file and ends the turn",
          (fixture.workspace / "note").read_text() == "written"
          and response.get("result") == {"stopReason": "end_turn"} and not others,
          (response, others))
    close_clean(client, driver, "allow_once client")


def test_permission_reject_once(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, provider=True)
    updates, requests, others, response = run_prompt(client, sid, "write", 3, decide=select_option("reject-once"))
    # Core tool failures carry the fixed "ERROR " prefix and ACP reports them as
    # failed (app/acp.blood tool_result_frame); a denial is not a completed call.
    denied = [update for _, update in updates if update["sessionUpdate"] == "tool_call_update"]
    check(f"{driver}: reject_once yields one permission request and a failed tool_call_update",
          len(requests) == 1 and len(denied) == 1
          and denied[0].get("toolCallId") == "call_1" and denied[0].get("status") == "failed"
          and denied[0].get("rawOutput") == "ERROR permission denied", (requests, updates))
    check(f"{driver}: reject_once does not write the file and still ends the turn",
          not (fixture.workspace / "note").exists()
          and response.get("result") == {"stopReason": "end_turn"} and not others,
          (response, others))
    log = fixture.session_log(sid)
    check(f"{driver}: reject_once persists ERROR permission denied in session.log",
          log.exists() and b"ERROR permission denied" in log.read_bytes(), log)
    close_clean(client, driver, "reject_once client")
    client = fixture.client(argv, provider=True)
    initialize(client)
    send_request(client, 2, "session/load", {"sessionId": sid, **session_params(fixture)})
    frames, _ = recv_until(client, 2)
    replay = [update_of(message) for message in frames if message.get("method") == "session/update"]
    denied_replay = [update for update in replay if update["sessionUpdate"] == "tool_call_update"]
    check(f"{driver}: session/load replays the denied call as failed before the result",
          len(denied_replay) == 1 and denied_replay[0].get("status") == "failed"
          and denied_replay[0].get("rawOutput") == "ERROR permission denied", replay)
    close_clean(client, driver, "reject_once replay client")


def test_permission_flat_outcome_rejected(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, provider=True)
    updates, requests, others, response = run_prompt(
        client, sid, "write", 3,
        decide=lambda message: {"outcome": "selected", "optionId": "allow-once"})
    denied = [update for _, update in updates if update["sessionUpdate"] == "tool_call_update"]
    check(f"{driver}: schema-invalid flat permission outcome fails closed",
          len(requests) == 1 and len(denied) == 1 and denied[0].get("status") == "failed"
          and denied[0].get("rawOutput") == "ERROR permission denied"
          and not (fixture.workspace / "note").exists()
          and response.get("result") == {"stopReason": "end_turn"}, (requests, updates, response))
    close_clean(client, driver, "flat-outcome client")


def test_permission_allow_always(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, provider=True)
    _, requests, _, response = run_prompt(client, sid, "write", 3, decide=select_option("allow-always"))
    check(f"{driver}: allow_always asks once and completes the first write",
          len(requests) == 1 and response.get("result") == {"stopReason": "end_turn"},
          (requests, response))
    updates, requests, others, response = run_prompt(client, sid, "write", 4, decide=select_option("allow-once"))
    completed = [update for _, update in updates if update["sessionUpdate"] == "tool_call_update"]
    check(f"{driver}: identical second write_file produces NO second session/request_permission",
          not requests and not others and len(completed) == 1
          and completed[0].get("status") == "completed"
          and re.fullmatch(r"wrote .*/note \(7 bytes\)", completed[0].get("rawOutput", "")) is not None
          and response.get("result") == {"stopReason": "end_turn"}, (requests, updates, response))
    close_clean(client, driver, "allow_always client")


def test_permission_outcome_cancelled(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, provider=True)
    updates, requests, others, response = run_prompt(
        client, sid, "write", 3, decide=lambda message: {"outcome": {"outcome": "cancelled"}})
    kinds = [update["sessionUpdate"] for _, update in updates]
    check(f"{driver}: permission outcome cancelled ends the turn cancelled",
          len(requests) == 1 and not others
          and kinds == ["user_message_chunk", "tool_call", "tool_call_update"]
          and updates[2][1].get("rawOutput") == "ERROR cancelled"
          and response.get("result") == {"stopReason": "cancelled"}, (updates, response))
    check(f"{driver}: outcome cancelled does not write the file",
          not (fixture.workspace / "note").exists())
    close_clean(client, driver, "outcome-cancelled client")


def test_cancel_mid_turn(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, provider=True)
    PROVIDER["release"].clear()
    prompt(client, sid, "hold", ident=3)
    _, message = client.recv()
    check(f"{driver}: slow turn starts with the user_message_chunk",
          message.get("method") == "session/update"
          and update_of(message)["sessionUpdate"] == "user_message_chunk", message)
    _, message = client.recv()
    check(f"{driver}: slow provider streams Reading while the turn is active",
          update_of(message) == {"sessionUpdate": "agent_message_chunk",
                                 "content": {"type": "text", "text": "Reading"}}, message)
    send_notification(client, "session/cancel", {"sessionId": sid})
    _, message = recv_until(client, 3)
    check(f"{driver}: session/cancel mid-turn answers stopReason cancelled",
          message.get("result") == {"stopReason": "cancelled"}, message)
    PROVIDER["release"].set()
    close_clean(client, driver, "cancel mid-turn client")


def test_busy_prompt_during_turn(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, provider=True)
    PROVIDER["release"].clear()
    prompt(client, sid, "hold", ident=3)
    client.recv()
    prompt(client, sid, "write", ident=99)
    _, message = recv_until(client, 99)
    check(f"{driver}: second session/prompt during an active turn is -32602",
          is_error(message, -32602), message)
    send_request(client, 98, "harness/fleet",
                 {"sessionId": sid, "mode": "each", "prompt": "x", "items": ["x"]})
    _, message = recv_until(client, 98)
    check(f"{driver}: harness/fleet during an active turn is -32602",
          is_error(message, -32602), message)
    send_notification(client, "session/cancel", {"sessionId": sid})
    _, message = recv_until(client, 3)
    check(f"{driver}: the busy turn still ends cancelled after the refusal",
          message.get("result") == {"stopReason": "cancelled"}, message)
    PROVIDER["release"].set()
    close_clean(client, driver, "busy-turn client")


def test_session_load_replay_and_follow_up(driver, argv):
    fixture = Fixture()
    first, sid = fixture.session(argv, provider=True)
    _, requests, _, response = run_prompt(first, sid, "inspect", 3)
    check(f"{driver}: pre-restart prompt completes without permissions",
          not requests and response.get("result") == {"stopReason": "end_turn"}, response)
    close_clean(first, driver, "pre-restart server")

    # Restart against the SAME temp XDG_STATE_HOME and load the persisted session.
    second = fixture.client(argv, provider=True)
    initialize(second, ident=10)
    send_request(second, 11, "session/load", {"sessionId": sid, **session_params(fixture)})
    frames, load_result = recv_until(second, 11)
    expected_replay = [
        {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "inspect"}},
        {"sessionUpdate": "tool_call", "toolCallId": "call_1", "title": "read_file", "name": "read_file",
         "kind": "read", "status": "pending", "rawInput": "{\"path\":\"LICENSE\"}"},
        {"sessionUpdate": "tool_call_update", "toolCallId": "call_1", "status": "completed",
         "rawOutput": "MIT\n"},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done"}},
    ]
    check(f"{driver}: session/load replays history as updates BEFORE the load result",
          [update_of(message) for message in frames] == expected_replay
          and all(message.get("method") == "session/update"
                  and message["params"]["sessionId"] == sid for message in frames), frames)
    check(f"{driver}: session/load result is an empty object after the replay",
          load_result.get("result") == {}, load_result)
    updates, requests, others, response = run_prompt(second, sid, "follow-up", 12)
    check(f"{driver}: a working follow-up prompt runs after load",
          not requests and not others
          and [update for _, update in updates] == [
              {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "follow-up"}},
              {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Again"}}]
          and response.get("result") == {"stopReason": "end_turn"}, (updates, response))
    close_clean(second, driver, "restarted server")


# ---------- trace equivalence (PLAN.md requirement) ----------

def test_trace_equivalence(driver, argv):
    fixture = Fixture()
    env = isolated_environment(fixture.root)
    cli = run_process([LAUNCHER, "ask", "--json", "--fake", "inspect"],
                      cwd=str(fixture.workspace), env=env, timeout=20)
    rows = [json.loads(line) for line in cli.stdout.splitlines()]
    check(f"{driver}: CLI ask --json --fake emits the reference NDJSON trace",
          cli.returncode == 0 and not cli.stderr and rows == [
              {"event": "text", "delta": "Reading"},
              {"event": "tool_result", "name": "read_file", "content": "MIT\n"},
              {"event": "text", "delta": "Done"},
              {"event": "done", "text": "Done"},
          ], (cli.returncode, cli.stdout, cli.stderr))

    client, sid = fixture.session(argv, fake=True)
    updates, requests, others, response = run_prompt(client, sid, "inspect", 3)

    def normalize_cli(rows):
        trace = []
        for row in rows:
            if row["event"] == "text":
                trace.append(("text", row["delta"]))
            elif row["event"] == "tool_result":
                trace.append(("tool_result", row["name"], row["content"]))
            elif row["event"] == "done":
                trace.append(("done",))
        return trace

    def normalize_acp(updates, response):
        trace, names = [], {}
        for _, update in updates:
            kind = update["sessionUpdate"]
            if kind == "agent_message_chunk":
                trace.append(("text", update["content"]["text"]))
            elif kind == "tool_call":
                names[update["toolCallId"]] = update["name"]
            elif kind == "tool_call_update" and update.get("status") == "completed":
                trace.append(("tool_result", names.get(update["toolCallId"]), update["rawOutput"]))
        if response.get("result", {}).get("stopReason") == "end_turn":
            trace.append(("done",))
        return trace

    cli_trace = normalize_cli(rows)
    acp_trace = normalize_acp(updates, response)
    check(f"{driver}: ACP session/update trace corresponds 1:1 with the CLI NDJSON trace",
          acp_trace == cli_trace and not requests and not others, (acp_trace, cli_trace))
    check(f"{driver}: the shared trace is the scripted Reading/MIT/Done/end_turn sequence",
          cli_trace == [("text", "Reading"), ("tool_result", "read_file", "MIT\n"),
                        ("text", "Done"), ("done",)], cli_trace)
    close_clean(client, driver, "trace-equivalence client")


def test_v2_negotiation_tree_history(driver, argv):
    fixture = Fixture()
    client = fixture.client(argv, fake=True)
    _, message = initialize(client, ident=1, version=2)
    result = message.get("result", {})
    caps = result.get("agentCapabilities", {})
    check(f"{driver}: initialize v2 negotiates protocolVersion 2 and honest capabilities",
          result.get("protocolVersion") == 2
          and caps.get("promptCapabilities", {}).get("image") is True
          and caps.get("promptCapabilities", {}).get("audio") is False
          and caps.get("sessionCapabilities") == {"tree": True, "history": True}
          and caps.get("permissionSources") == ["mcp", "extension"], message)
    sid = open_session(client, fixture, ident=2)
    updates, requests, others, response = run_prompt(client, sid, "inspect", 3)
    check(f"{driver}: v2 prompt keeps v1 update sequence and result",
          response.get("result") == {"stopReason": "end_turn"} and not requests and not others
          and updates[0][1].get("sessionUpdate") == "user_message_chunk", (response, updates))
    send_request(client, 10, "session/tree", {"sessionId": sid})
    _, tree_msg = client.recv()
    tree = tree_msg.get("result", {})
    nodes = tree.get("nodes", [])
    check(f"{driver}: session/tree returns leaf and structured tree nodes",
          isinstance(tree.get("leaf"), str) and bool(tree.get("leaf"))
          and isinstance(nodes, list) and len(nodes) >= 2
          and all({"id", "parent", "role", "preview", "images"} <= set(node) for node in nodes)
          and {"user", "assistant"} <= {node["role"] for node in nodes}, tree_msg)
    send_request(client, 11, "session/history", {"sessionId": sid})
    _, history_msg = client.recv()
    history = history_msg.get("result", {}).get("messages", [])
    check(f"{driver}: session/history returns redacted structured history",
          isinstance(history, list) and any(row.get("role") == "user" and row.get("text") == "inspect" for row in history)
          and any(row.get("role") == "assistant" and isinstance(row.get("text"), str) for row in history), history_msg)
    send_request(client, 12, "session/tree", {"sessionId": "acp-999"})
    _, missing = client.recv()
    check(f"{driver}: v2 session/tree unknown id is -32002", is_error(missing, -32002), missing)
    close_clean(client, driver, "v2 tree/history client")

    v1_fixture = Fixture()
    v1, v1_sid = v1_fixture.session(argv, fake=True)
    send_request(v1, 3, "session/tree", {"sessionId": v1_sid})
    _, v1_msg = v1.recv()
    check(f"{driver}: v1 clients keep Method not found for session/tree",
          is_error(v1_msg, -32601), v1_msg)
    close_clean(v1, driver, "v1 tree compatibility client")


def test_fleet_method(driver, argv):
    fixture = Fixture()
    client, sid = fixture.session(argv, fake=True)
    send_request(client, 20, "harness/fleet",
                 {"sessionId": sid, "mode": "each", "prompt": "do {}",
                  "items": ["alpha", "beta"], "check": "true", "jobs": 2})
    _, message = client.recv()
    result = message.get("result", {})
    check(f"{driver}: ACP harness/fleet returns outcome and rows",
          message.get("id") == 20 and result.get("outcome", {}).get("ok") is True
          and len(result.get("rows", [])) == 2, message)
    send_request(client, 21, "harness/fleet",
                 {"sessionId": sid, "mode": "each", "prompt": "", "items": ["x"]})
    _, message = client.recv()
    check(f"{driver}: ACP harness/fleet rejects invalid params",
          is_error(message, -32602, 21), message)
    send_request(client, 22, "harness/fleet",
                 {"sessionId": "acp-99", "mode": "each", "prompt": "x", "items": ["x"]})
    _, message = client.recv()
    check(f"{driver}: ACP harness/fleet unknown session is -32002",
          is_error(message, -32002, 22), message)
    close_clean(client, driver, "fleet client")


def test_system_prompt_flags_argv(label, argv):
    proc = run_process([*argv, "--fake", "--system-prompt", "ACP-SYSTEM",
                        "--append-system-prompt=EXTRA", "--no-context-files"],
                       input=b"", timeout=10)
    check(f"{label}: ACP system prompt flags accepted",
          proc.returncode == 0 and proc.stdout == b"" and proc.stderr == b"",
          (proc.returncode, proc.stdout, proc.stderr))
    duplicate = run_process([*argv, "--fake", "--system-prompt", "one", "--system-prompt", "two"],
                            input=b"", timeout=10)
    check(f"{label}: ACP duplicate system prompt rejected",
          duplicate.returncode == 2 and b"usage:" in duplicate.stderr, duplicate)


def main():
    fake_tests = [
        test_initialize_negotiation,
        test_pre_initialize_refused,
        test_malformed_and_batch,
        test_unknown_method_and_notification_silence,
        test_oversized_line,
        test_session_new_validation,
        test_prompt_param_validation,
        test_fake_prompt_streaming_order,
        test_fake_prompt_image_blocks,
        test_v2_negotiation_tree_history,
        test_cancel_request_form,
        test_fleet_method,
    ]
    provider_tests = [
        test_permission_allow_once,
        test_permission_reject_once,
        test_permission_flat_outcome_rejected,
        test_permission_allow_always,
        test_permission_outcome_cancelled,
        test_cancel_mid_turn,
        test_busy_prompt_during_turn,
        test_session_load_replay_and_follow_up,
    ]
    for label, argv in DRIVERS:
        test_system_prompt_flags_argv(label, argv)
        for test in fake_tests:
            test(label, argv)
        for test in provider_tests:
            test(label, argv)
        test_trace_equivalence(label, argv)
    report = {"ok": True, "checks": CHECKS}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"ok: {len(CHECKS)} ACP integration checks")


if __name__ == "__main__":
    main()
