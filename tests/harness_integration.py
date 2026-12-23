#!/usr/bin/env python3
import fcntl, json, os, pty, select, signal, stat, struct, subprocess, sys, tempfile, termios, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "harness")
EVIDENCE = os.environ.get("HARNESS_EVIDENCE_DIR")
TMP = tempfile.TemporaryDirectory(prefix="harnes-integration-", dir="/tmp")
ROOT = Path(TMP.name)
(ROOT / "LICENSE").write_text("MIT\n")


def environment(base=None, provider="openai"):
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "TERM": "xterm-256color",
           "COLORTERM": "truecolor", "PWD": "/not-the-workspace", "HOME": str(ROOT / "home"),
           "XDG_CONFIG_HOME": str(ROOT / "xdg-config"), "XDG_DATA_HOME": str(ROOT / "xdg-data"),
           "XDG_CACHE_HOME": str(ROOT / "xdg-cache"), "XDG_STATE_HOME": str(ROOT / "xdg-state")}
    if base and provider == "anthropic":
        env.update(HARNESS_PROVIDER="anthropic", HARNESS_ANTHROPIC_BASE_URL=base,
                   HARNESS_ANTHROPIC_API_KEY="test-key", HARNESS_ANTHROPIC_MODEL="test-model")
    elif base:
        env.update(HARNESS_OPENAI_BASE_URL=base, HARNESS_OPENAI_API_KEY="test-key", HARNESS_OPENAI_MODEL="test-model")
    return env


def sse(delta, finish=None):
    row = {"choices": [{"delta": delta, "finish_reason": finish}]}
    return b"data: " + json.dumps(row, separators=(",", ":")).encode() + b"\n\n"


TOOL = sse({"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {
    "name": "read_file", "arguments": "{\"path\":\"LICENSE\"}"}}]}, "tool_calls") + b"data: [DONE]\n\n"
FINAL = sse({"content": "Done"}, "stop") + b"data: [DONE]\n\n"
WRITE_ARGUMENTS = json.dumps({"path": "note", "content": "written"}, separators=(",", ":"))
WRITE_TOOL = sse({"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {
    "name": "write_file", "arguments": WRITE_ARGUMENTS}}]}, "tool_calls") + b"data: [DONE]\n\n"


def anth_event(row):
    return b"data: " + json.dumps(row, separators=(",", ":")).encode() + b"\n\n"


ANTH_READING = anth_event({"type": "message_start", "message": {"id": "msg_1"}})
ANTH_READING += anth_event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "Reading"}})
ANTH_TOOL = ANTH_READING + anth_event({"type": "content_block_stop", "index": 0})
ANTH_TOOL += anth_event({"type": "content_block_start", "index": 1, "content_block": {
    "type": "tool_use", "id": "call_1", "name": "read_file", "input": {}}})
ANTH_TOOL += anth_event({"type": "content_block_delta", "index": 1, "delta": {
    "type": "input_json_delta", "partial_json": "{\"path\":\"LICENSE\"}"}})
ANTH_TOOL += anth_event({"type": "content_block_stop", "index": 1})
ANTH_TOOL += anth_event({"type": "message_delta", "delta": {"stop_reason": "tool_use"}})
ANTH_TOOL += anth_event({"type": "message_stop"})
ANTH_WRITE_TOOL = anth_event({"type": "message_start", "message": {"id": "msg_1"}})
ANTH_WRITE_TOOL += anth_event({"type": "content_block_start", "index": 0, "content_block": {
    "type": "tool_use", "id": "call_1", "name": "write_file", "input": {}}})
ANTH_WRITE_TOOL += anth_event({"type": "content_block_delta", "index": 0, "delta": {
    "type": "input_json_delta", "partial_json": WRITE_ARGUMENTS}})
ANTH_WRITE_TOOL += anth_event({"type": "content_block_stop", "index": 0})
ANTH_WRITE_TOOL += anth_event({"type": "message_delta", "delta": {"stop_reason": "tool_use"}})
ANTH_WRITE_TOOL += anth_event({"type": "message_stop"})
ANTH_FINAL = anth_event({"type": "message_start", "message": {"id": "msg_2"}})
ANTH_FINAL += anth_event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "Done"}})
ANTH_FINAL += anth_event({"type": "content_block_stop", "index": 0})
ANTH_FINAL += anth_event({"type": "message_delta", "delta": {"stop_reason": "end_turn"}})
ANTH_FINAL += anth_event({"type": "message_stop"})
STATE = {"requests": [], "paths": [], "release": threading.Event()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        STATE["requests"].append(body)
        STATE["paths"].append(self.path)
        anthropic = self.path == "/v1/messages"
        authorized = ((anthropic and self.headers.get("x-api-key") == "test-key"
                       and self.headers.get("anthropic-version") == "2023-06-01")
                      or (not anthropic and self.path == "/v1/chat/completions"
                          and self.headers.get("Authorization") == "Bearer test-key"))
        if not authorized:
            self.send_response(401); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if anthropic:
            prompt = next((m.get("content", "") for m in body["messages"]
                           if m["role"] == "user" and isinstance(m.get("content"), str)), "")
            has_tool = any(m["role"] == "user" and isinstance(m.get("content"), list)
                           and any(block.get("type") == "tool_result" for block in m["content"])
                           for m in body["messages"])
            reading, final, opening = ANTH_READING, ANTH_FINAL, ANTH_TOOL
        else:
            prompt = next((m.get("content", "") for m in body["messages"] if m["role"] == "user"), "")
            has_tool = any(m["role"] == "tool" for m in body["messages"])
            reading, final, opening = sse({"content": "Reading"}), FINAL, sse({"content": "Reading"}) + TOOL
        if prompt == "write" and not has_tool:
            opening = ANTH_WRITE_TOOL if anthropic else WRITE_TOOL
        try:
            if prompt == "hold" and not has_tool:
                self.wfile.write(reading); self.wfile.flush()
                STATE["release"].wait(5)
                self.wfile.write(final); self.wfile.flush()
            elif has_tool:
                self.wfile.write(final); self.wfile.flush()
            else:
                self.wfile.write(opening); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True


class Tui:
    def __init__(self, args, env):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(ROOT)
            os.execve(BIN, [BIN] + args, env)
        self.out = bytearray()
        self.status = None
        self.resize(80, 24)
        os.set_blocking(self.fd, False)

    def read(self):
        while select.select([self.fd], [], [], 0)[0]:
            try:
                chunk = os.read(self.fd, 65536)
                if not chunk: return
                self.out.extend(chunk)
            except BlockingIOError:
                return
            except OSError:
                return

    def wait(self, marker, after=0, timeout=6):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if marker in self.out[after:]: return
            self.read()
            if marker in self.out[after:]: return
            if self.status is not None: break
            time.sleep(.01)
        raise AssertionError(f"missing {marker!r}; tail={bytes(self.out[-800:])!r}")

    def send(self, data):
        os.write(self.fd, data)

    def resize(self, cols, rows):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def exit(self, timeout=6):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.read()
            done, status = os.waitpid(self.pid, os.WNOHANG)
            if done:
                self.status = status
                return os.waitstatus_to_exitcode(status)
            time.sleep(.01)
        raise AssertionError("TUI did not exit")

    def descendant_cmdlines(self):
        pids = [self.pid]
        raw = bytearray()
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
                    try:
                        raw.extend(Path(f"/proc/{child}/cmdline").read_bytes())
                    except (FileNotFoundError, ProcessLookupError):
                        pass
        return bytes(raw)

    def close(self):
        if self.status is None:
            try: os.kill(self.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            try: self.status = os.waitpid(self.pid, 0)[1]
            except ChildProcessError: pass
        os.close(self.fd)


def save(name, data):
    if EVIDENCE:
        path = Path(EVIDENCE); path.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
base = f"http://127.0.0.1:{server.server_port}/v1"
checks = []
fake = live = None
try:
    asked = subprocess.run([BIN, "ask", "--json", "inspect"], cwd=ROOT, env=environment(base),
                           capture_output=True, timeout=10)
    assert asked.returncode == 0, asked.stderr
    rows = [json.loads(line) for line in asked.stdout.splitlines()]
    assert rows == [{"event": "text", "delta": "Reading"},
                    {"event": "tool_result", "name": "read_file", "content": "MIT\n"},
                    {"event": "text", "delta": "Done"}, {"event": "done", "text": "Done"}], rows
    assert len(STATE["requests"]) == 2 and STATE["requests"][1]["messages"][-1]["role"] == "tool"
    save("ask-live.ndjson", asked.stdout)
    checks.append("built-binary OpenAI ask tool round trip")

    anth_asked = subprocess.run([BIN, "ask", "--json", "inspect"], cwd=ROOT,
                                env=environment(base, "anthropic"), capture_output=True, timeout=10)
    assert anth_asked.returncode == 0, anth_asked.stderr
    anth_rows = [json.loads(line) for line in anth_asked.stdout.splitlines()]
    assert anth_rows == rows, anth_rows
    assert len(STATE["requests"]) == 4 and STATE["paths"][-2:] == ["/v1/messages"] * 2
    anth_first, anth_second = STATE["requests"][-2:]
    assert anth_first["model"] == "test-model" and anth_first["max_tokens"] == 4096
    assert anth_first["stream"] is True and anth_first["system"].startswith("You are HarneSSS")
    assert all(message["role"] != "system" for message in anth_first["messages"])
    tool_use = anth_second["messages"][-2]["content"][-1]
    assert tool_use["type"] == "tool_use" and tool_use["input"] == {"path": "LICENSE"}
    assert isinstance(tool_use["input"], dict)
    tool_result = anth_second["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "call_1"
    assert tool_result["content"] == "MIT\n"
    save("ask-anthropic.ndjson", anth_asked.stdout)
    checks.append("built-binary Anthropic ask tool round trip and raw request structure")

    note = ROOT / "note"
    note.unlink(missing_ok=True)
    denied = subprocess.run([BIN, "ask", "--json", "write"], cwd=ROOT, env=environment(base),
                            capture_output=True, timeout=10)
    assert denied.returncode == 3, (denied.returncode, denied.stdout, denied.stderr)
    denied_rows = [json.loads(line) for line in denied.stdout.splitlines()]
    assert len(denied_rows) == 1 and denied_rows[0]["event"] == "permission"
    assert denied_rows[0]["id"] == "call_1" and "write_file" in denied_rows[0]["action"]
    assert "written" in denied_rows[0]["action"] and not note.exists()
    save("ask-write-denied.ndjson", denied.stdout)
    checks.append("headless write is denied by default with exact permission NDJSON and no file effect")

    approved = subprocess.run([BIN, "ask", "--json", "--yes", "write"], cwd=ROOT, env=environment(base),
                              capture_output=True, timeout=10)
    assert approved.returncode == 0, approved.stderr
    approved_rows = [json.loads(line) for line in approved.stdout.splitlines()]
    assert [row["event"] for row in approved_rows] == ["permission", "tool_result", "text", "done"]
    assert approved_rows[1]["name"] == "write_file" and note.read_text() == "written"
    save("ask-write-approved.ndjson", approved.stdout)
    checks.append("explicit headless --yes logs and executes one approved write")

    note.unlink()
    anth_approved = subprocess.run([BIN, "ask", "--json", "--yes", "write"], cwd=ROOT,
                                   env=environment(base, "anthropic"), capture_output=True, timeout=10)
    assert anth_approved.returncode == 0, anth_approved.stderr
    assert note.read_text() == "written"
    anth_write_second = STATE["requests"][-1]
    anth_write_use = anth_write_second["messages"][-2]["content"][-1]
    assert anth_write_use["input"] == {"path": "note", "content": "written"}
    assert isinstance(anth_write_use["input"], dict)
    save("ask-anthropic-write-approved.ndjson", anth_approved.stdout)
    checks.append("Anthropic headless approval preserves raw write input and one file effect")

    fake = Tui(["tui", "--fake"], environment())
    fake.wait(b"HarneSSS")
    mark = len(fake.out); fake.send(b"inspect\r")
    for marker in (b"Reading", b"read_file", b"MIT", b"Done"): fake.wait(marker, mark)
    mark = len(fake.out); fake.send(b"\x1b[200~line one\nline two\x1b[201~")
    fake.wait(b"line one", mark); fake.wait(b"line two", mark); fake.send(b"\x1b"); time.sleep(.1)
    mark = len(fake.out); fake.send(b"/help\r"); fake.wait(b"up/down history", mark)
    mark = len(fake.out); fake.send(b"\x1b[A"); fake.wait(b"/help", mark); fake.send(b"\x1b"); time.sleep(.1)
    mark = len(fake.out); fake.resize(100, 30); time.sleep(.2); fake.read(); assert len(fake.out) > mark
    fake.send(b"/quit\r")
    assert fake.exit() == 0
    assert b"\x1b[?1049l" in fake.out and b"\x1b[?2004l" in fake.out
    save("tui-fake.ansi", fake.out)
    checks.append("PTY fake stream, multiline paste, help, history, resize, slash quit and cleanup")
    fake.close(); fake = None

    live = Tui(["tui"], environment(base))
    live.wait(b"HarneSSS")
    mark = len(live.out); live.send(b"hold\r"); live.wait(b"Reading", mark)
    header = ROOT / "xdg-config" / "harness" / "providers" / "openai.header"
    assert stat.S_IMODE(header.stat().st_mode) == 0o600
    cmdlines = live.descendant_cmdlines()
    assert b"test-key" not in cmdlines and b"hold" not in cmdlines
    assert b"@-" in cmdlines and str(header).encode() in cmdlines
    live.send(b"\x1b"); live.wait(b"cancelled", mark); live.wait(b"ready |", mark)
    mark = len(live.out); live.send(b"inspect\r")
    for marker in (b"read_file", b"MIT", b"Done"): live.wait(marker, mark)
    live.wait(b"ready |", mark)
    live.send(b"\x03")
    assert live.exit() == 0
    save("tui-live.ansi", live.out)
    checks.append("PTY OpenAI cancellation, ready recovery, second tool round trip and Ctrl-C quit")
    live.close(); live = None

    live = Tui(["tui"], environment(base, "anthropic"))
    live.wait(b"HarneSSS")
    mark = len(live.out); live.send(b"hold\r"); live.wait(b"Reading", mark)
    header = ROOT / "xdg-config" / "harness" / "providers" / "anthropic.header"
    assert stat.S_IMODE(header.stat().st_mode) == 0o600
    cmdlines = live.descendant_cmdlines()
    assert b"test-key" not in cmdlines and b"hold" not in cmdlines
    assert b"@-" in cmdlines and str(header).encode() in cmdlines
    live.send(b"\x1b"); live.wait(b"cancelled", mark); live.wait(b"ready |", mark)
    mark = len(live.out); live.send(b"inspect\r")
    for marker in (b"read_file", b"MIT", b"Done"): live.wait(marker, mark)
    live.wait(b"ready |", mark)
    live.send(b"\x03")
    assert live.exit() == 0
    save("tui-anthropic.ansi", live.out)
    checks.append("PTY Anthropic cancellation, credential argv protection, tool round trip and Ctrl-C quit")
    live.close(); live = None

    note.unlink(missing_ok=True)
    live = Tui(["tui"], environment(base))
    live.wait(b"HarneSSS")
    mark = len(live.out); live.send(b"write\r")
    live.wait(b"permission", mark); live.wait(b"written", mark)
    assert not note.exists()
    live.send(b"y")
    live.wait(b"wrote ", mark); live.wait(b"Done", mark); live.wait(b"ready |", mark)
    assert note.read_text() == "written"
    note.write_text("one")
    mark = len(live.out); live.send(b"write\r")
    live.wait(b"permission", mark); live.wait(b"written", mark)
    assert note.read_text() == "one"
    live.send(b"n")
    live.wait(b"ERROR permission denied", mark); live.wait(b"Done", mark); live.wait(b"ready |", mark)
    assert note.read_text() == "one"
    live.send(b"\x03")
    assert live.exit() == 0
    save("tui-permissions.ansi", live.out)
    checks.append("PTY exact-action y approval and n rejection with independent file verification")
    live.close(); live = None
    assert len(STATE["requests"]) == 19, len(STATE["requests"])
    save("integration.json", json.dumps({"ok": True, "checks": checks,
        "provider_requests": len(STATE["requests"]), "provider_paths": STATE["paths"]}, indent=2).encode() + b"\n")
    print("ok: " + "; ".join(checks))
finally:
    STATE["release"].set()
    if fake: fake.close()
    if live: live.close()
    server.shutdown(); server.server_close(); thread.join(timeout=2)
    TMP.cleanup()
