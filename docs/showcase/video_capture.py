#!/usr/bin/env python3
"""Capture real HarneSSS CLI, TUI, plugin, and ACP behavior for the showcase video.

Every capture runs in an isolated HOME/XDG demo workspace under
/tmp/harnes-showcase-demo with the deterministic `--fake` provider and no
network access. The TUI frames are real tmux PTY pane captures (ANSI + plain);
the ACP rows are a compact projection of a real JSON-RPC stdio trace.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import select
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "harness"
DEMO_ROOT = Path("/tmp/harnes-showcase-demo")
TUI_COLS = 100
TUI_ROWS = 24

ANSI_RE = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])|\x1b(?:\([A-Za-z0-9]|.)")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


@dataclass
class CaptureBundle:
    cli: dict[str, str]
    tui: dict[str, dict]
    acp_rows: list[dict]
    acp_raw: list[dict]
    tui_cols: int = TUI_COLS
    tui_rows: int = TUI_ROWS


def _scaffold() -> tuple[Path, dict[str, str]]:
    if DEMO_ROOT.exists():
        shutil.rmtree(DEMO_ROOT)
    ws = DEMO_ROOT / "ws"
    ws.mkdir(parents=True)
    for name in ("home", "config", "state", "cache", "tmp"):
        (DEMO_ROOT / name).mkdir()
    (ws / "LICENSE").write_text("MIT\n")
    (ws / "README.md").write_text("# Demo project\n\nA small Blood project.\n")
    (ws / "greet.blood").write_text('pub fn greet() -> str { "hello" }\n')
    (ws / "old.blood").write_text('pub fn hello() -> str { "hello" }\n')
    (ws / "new.blood").write_text('pub fn hello() -> str { "hello, harness" }\n')
    (ws / "notes.md").write_text("# Notes\n\nShowcase workspace.\n")
    (ws / "data.json").write_text(
        '{"name":"harness","version":"0.1.0","features":["tui","acp","plugins"],"ok":true}\n'
    )
    (ws / "items").write_bytes(b"alpha\x00beta\x00alphabet\x00gamma\x00")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "HOME": str(DEMO_ROOT / "home"),
        "XDG_CONFIG_HOME": str(DEMO_ROOT / "config"),
        "XDG_STATE_HOME": str(DEMO_ROOT / "state"),
        "XDG_CACHE_HOME": str(DEMO_ROOT / "cache"),
        "TMPDIR": str(DEMO_ROOT / "tmp"),
        "HARNESS_THEME": "dark",
    }
    return ws, env


class Capture:
    def __init__(self) -> None:
        if not HARNESS.is_file():
            raise SystemExit(f"missing harness binary: {HARNESS}")
        self.ws, self.env = _scaffold()
        self.socket = f"harnes-showcase-video-{os.getpid()}"
        self.h = shlex.quote(str(HARNESS))
        self.cli: dict[str, str] = {}
        self.tui: dict[str, dict] = {}
        self.acp_rows: list[dict] = []
        self.acp_raw: list[dict] = []

    # ---- process helpers -------------------------------------------------

    def run(self, argv: list[str], timeout: float = 30.0) -> str:
        proc = subprocess.run(
            argv, cwd=self.ws, env=self.env, capture_output=True, text=True, timeout=timeout
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"command failed ({proc.returncode}): {argv!r}\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
            )
        return proc.stdout.rstrip("\n")

    def shell(self, command: str, timeout: float = 30.0) -> str:
        proc = subprocess.run(
            ["/bin/bash", "-c", command],
            cwd=self.ws,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"shell failed ({proc.returncode}): {command}\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
            )
        return proc.stdout.rstrip("\n")

    # ---- CLI captures ----------------------------------------------------

    def capture_cli(self) -> None:
        install_cmd = (
            f"{self.h} install --yes --json --profile recommended --plugin echo@1.0.0"
            " | jq -c '{ok, profile, plugin: (.plugins[0] | {id, version, status})}'"
        )
        self.cli["install"] = self.shell(install_cmd)
        parsed_install = json.loads(self.cli["install"])
        assert parsed_install["ok"] is True
        assert parsed_install["plugin"] == {"id": "echo", "version": "1.0.0", "status": "verified"}

        self.cli["doctor"] = self.run([str(HARNESS), "doctor"])
        assert self.cli["doctor"].startswith("doctor: ok\n")
        assert "extension lock/plugin health: ok" in self.cli["doctor"]

        self.cli["discover"] = self.run([str(HARNESS), "extension", "discover"])
        assert self.cli["discover"] == "echo@1.0.0 enabled=true trusted=true"

        search = f"{self.h} search --workspace \"$PWD\" --pattern 'fn greet' --backend native --yes --json"
        self.cli["search"] = self.shell(search + " | jq -c '.matches[] | {path, line, text}'")
        assert json.loads(self.cli["search"]) == {
            "path": "greet.blood",
            "line": 1,
            "text": 'pub fn greet() -> str { "hello" }',
        }

        diff = (
            f"{self.h} diff --workspace \"$PWD\" --old old.blood --new new.blood"
            " --backend native --yes --json"
        )
        self.cli["diff"] = self.shell(diff + " | jq -r '.operations[] | \"\\(.op) \\(.text)\"'")
        assert self.cli["diff"].splitlines() == [
            '- pub fn hello() -> str { "hello" }',
            '+ pub fn hello() -> str { "hello, harness" }',
        ]

        self.cli["pick"] = self.run(
            [
                str(HARNESS), "pick", "--workspace", str(self.ws), "--file", "items",
                "--query", "alp", "--backend", "native", "--yes", "--json",
            ]
        )
        assert json.loads(self.cli["pick"]) == {
            "items": [{"index": 0, "text": "alpha"}, {"index": 2, "text": "alphabet"}],
            "truncated": False,
        }

        self.cli["json"] = self.run(
            [
                str(HARNESS), "json", "--workspace", str(self.ws), "--file", "data.json",
                "--filter", ".name", "--backend", "native", "--yes", "--json",
            ]
        )
        assert json.loads(self.cli["json"]) == "harness"

        self.cli["ask"] = self.run(
            [
                str(HARNESS), "ask", "--json", "--fake", "--yes", "--session",
                "showcase", "inspect",
            ]
        )
        events = [json.loads(line) for line in self.cli["ask"].splitlines()]
        assert [event["event"] for event in events] == ["text", "tool_result", "text", "done"]
        assert events[1]["name"] == "read_file" and events[1]["content"] == "MIT\n"

        self.cli["sessions"] = self.shell('ls "$XDG_STATE_HOME/harness/sessions/showcase"')
        assert self.cli["sessions"].splitlines() == ["session.log", "snapshot.bin"]

        self.cli["call"] = self.run(
            [
                str(HARNESS), "extension", "call", "echo", "echo", "echo",
                "hello from HarneSSS", "--json",
            ]
        )
        assert json.loads(self.cli["call"]) == {
            "version": 1, "id": 1, "ok": True, "payload": "hello from HarneSSS", "error": "",
        }

        self.cli["disable"] = self.shell(
            f"{self.h} extension disable echo && {self.h} extension discover"
        )
        assert self.cli["disable"].splitlines() == [
            "disable echo", "echo@1.0.0 enabled=false trusted=true",
        ]

        self.cli["enable"] = self.shell(
            f"{self.h} extension enable echo && {self.h} extension discover"
        )
        assert self.cli["enable"].splitlines() == [
            "enable echo", "echo@1.0.0 enabled=true trusted=true",
        ]

        status_cmd = (
            f"{self.h} status --json | jq -c '.extensions | map({{id, enabled, capabilities}})'"
        )
        self.cli["status_ext"] = self.shell(status_cmd)
        assert json.loads(self.cli["status_ext"]) == [
            {"id": "echo", "enabled": True, "capabilities": ["echo"]}
        ]

    # ---- TUI PTY capture -------------------------------------------------

    def tmux(self, *args: str) -> str:
        proc = subprocess.run(
            ["tmux", "-L", self.socket, *args],
            capture_output=True,
            text=True,
            timeout=30,
            env=self.env,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"tmux {' '.join(args)} failed: {proc.stderr.strip()}")
        return proc.stdout

    def pane(self) -> dict:
        ansi = self.tmux("capture-pane", "-p", "-e", "-t", "tui")
        plain = strip_ansi(ansi)
        return {"ansi": ansi, "plain": plain, "hash": hashlib.sha256(plain.encode()).hexdigest()}

    def wait_for(self, predicate, timeout: float = 4.0) -> dict:
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self.pane()
            if predicate(last["plain"]):
                return last
            time.sleep(0.03)
        tail = "\n".join((last or {"plain": ""})["plain"].splitlines()[:12])
        raise RuntimeError(f"TUI wait timed out; current pane:\n{tail}")

    def send(self, text: str, literal: bool = True) -> None:
        if literal:
            self.tmux("send-keys", "-t", "tui", "-l", text)
        else:
            self.tmux("send-keys", "-t", "tui", text)

    def type_keys(self, text: str, prefix: str) -> None:
        for index, char in enumerate(text, start=1):
            self.send(char)
            time.sleep(0.045)
            self.tui[f"{prefix}_{index}"] = self.pane()

    def capture_tui(self) -> None:
        command = ["/usr/bin/env", "-i", *(f"{k}={v}" for k, v in self.env.items()),
                   str(HARNESS), "tui", "--fake"]
        self.tmux(
            "-f", "/dev/null", "new-session", "-d", "-s", "tui",
            "-x", str(TUI_COLS), "-y", str(TUI_ROWS),
            "-c", str(self.ws), *command,
        )
        try:
            self.wait_for(lambda plain: "HarneSSS" in plain)
            time.sleep(0.08)
            self.tui["initial"] = self.pane()

            self.type_keys("inspect", "type_inspect")
            self.send("Enter", literal=False)
            seen: set[str] = set()
            response_frames: list[dict] = []
            deadline = time.monotonic() + 1.6
            while time.monotonic() < deadline:
                frame = self.pane()
                if frame["hash"] not in seen:
                    seen.add(frame["hash"])
                    response_frames.append(frame)
                if "Done" in frame["plain"] and "MIT" in frame["plain"]:
                    time.sleep(0.12)
                    final = self.pane()
                    if final["hash"] not in seen:
                        response_frames.append(final)
                    break
                time.sleep(0.012)
            if not response_frames or "Done" not in response_frames[-1]["plain"]:
                raise RuntimeError("TUI inspect response did not complete")
            for index, frame in enumerate(response_frames):
                self.tui[f"inspect_resp_{index}"] = frame
            self.tui["inspect"] = response_frames[-1]
            self.tui["_inspect_response_count"] = {"count": len(response_frames)}

            self.type_keys("/help", "type_help")
            self.send("Enter", literal=False)
            self.tui["help"] = self.wait_for(
                lambda plain: plain.count("enter send") >= 2 and "pgup/pgdn scroll" in plain
            )
            time.sleep(0.05)
            self.tui["help"] = self.pane()

            self.type_keys("/plugins", "type_plugins")
            self.send("Enter", literal=False)
            self.wait_for(lambda plain: "echo@1.0.0 enabled=true trusted=true" in plain)
            time.sleep(0.05)
            self.tui["plugins"] = self.pane()

            self.type_keys("/pick", "type_pick")
            self.send("Enter", literal=False)
            self.wait_for(lambda plain: "workspace" in plain and "fuzzy query" in plain)
            time.sleep(0.05)
            self.tui["picker"] = self.pane()

            self.type_keys("gr", "type_gr")
            self.wait_for(lambda plain: "1 matches" in plain and "greet.blood" in plain)
            time.sleep(0.05)
            self.tui["picker_filtered"] = self.pane()
        finally:
            try:
                self.tmux("kill-session", "-t", "tui")
            except RuntimeError:
                pass

    # ---- ACP stdio capture -----------------------------------------------

    def capture_acp(self) -> None:
        proc = subprocess.Popen(
            [str(HARNESS), "acp", "--fake", "--yes"],
            cwd=self.ws,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        buffer = b""
        raw: list[dict] = []

        def send(message: dict) -> None:
            proc.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
            proc.stdin.flush()

        def recv(timeout: float = 10.0) -> dict:
            nonlocal buffer
            deadline = time.monotonic() + timeout
            fd = proc.stdout.fileno()
            while b"\n" not in buffer:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("ACP response timeout")
                ready, _, _ = select.select([fd], [], [], remaining)
                if not ready:
                    raise RuntimeError("ACP response timeout")
                chunk = os.read(fd, 65536)
                if not chunk:
                    raise RuntimeError("ACP server closed stdout")
                buffer += chunk
            line, _, buffer = buffer.partition(b"\n")
            message = json.loads(line)
            if message.get("jsonrpc") != "2.0":
                raise RuntimeError(f"non JSON-RPC ACP line: {line!r}")
            raw.append(message)
            return message

        try:
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
                {
                    "jsonrpc": "2.0", "id": 2, "method": "session/new",
                    "params": {"cwd": str(self.ws), "mcpServers": []},
                },
            ]
            send(requests[0])
            recv()
            send(requests[1])
            new_response = recv()
            session_id = new_response["result"]["sessionId"]
            prompt_request = {
                "jsonrpc": "2.0", "id": 3, "method": "session/prompt",
                "params": {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": "inspect"}],
                },
            }
            requests.append(prompt_request)
            send(prompt_request)
            while True:
                message = recv()
                if message.get("id") == 3:
                    break
        finally:
            proc.stdin.close()
            try:
                code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                code = proc.wait(timeout=5)
            stderr = proc.stderr.read().decode(errors="replace")
        if code != 0:
            raise RuntimeError(f"ACP exited {code}; stderr={stderr!r}")
        if stderr.strip():
            raise RuntimeError(f"ACP wrote unexpected stderr: {stderr!r}")

        self.acp_raw = raw
        self.acp_rows = self._project_acp(requests, raw)

    @staticmethod
    def _compact(value) -> str:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)

    def _project_acp(self, requests: list[dict], raw: list[dict]) -> list[dict]:
        by_id = {m["id"]: m for m in raw if "id" in m}
        updates = [m["params"]["update"] for m in raw if m.get("method") == "session/update"]
        assert set(by_id) == {1, 2, 3}, by_id.keys()

        init = by_id[1]["result"]
        assert init["protocolVersion"] == 1
        assert init["agentInfo"] == {"name": "harness", "version": "0.1.0"}
        assert init["agentCapabilities"]["loadSession"] is True
        session = by_id[2]["result"]
        assert session["sessionId"] == "acp-1"
        prompt_result = by_id[3]["result"]
        assert prompt_result == {"stopReason": "end_turn"}

        kinds = [update["sessionUpdate"] for update in updates]
        assert kinds == [
            "user_message_chunk", "agent_message_chunk", "tool_call",
            "tool_call_update", "agent_message_chunk",
        ], kinds
        chunk_texts = [
            update["content"]["text"] for update in updates
            if update["sessionUpdate"] == "agent_message_chunk"
        ]
        assert chunk_texts == ["Reading", "Done"], chunk_texts
        assert updates[0]["content"]["text"] == "inspect"

        tool_call = updates[2]
        assert tool_call["name"] == "read_file"
        tool_args = json.loads(tool_call["rawInput"])
        assert tool_args == {"path": "LICENSE"}
        tool_done = updates[3]
        assert tool_done["status"] == "completed"
        assert tool_done["rawOutput"] == "MIT\n"

        rows = [
            {
                "dir": "C→H", "method": "initialize", "tone": "req",
                "detail": self._compact(requests[0]["params"]),
            },
            {
                "dir": "H→C", "method": "initialize", "tone": "res",
                "detail": self._compact({
                    "protocolVersion": init["protocolVersion"],
                    "agentInfo": init["agentInfo"],
                    "loadSession": init["agentCapabilities"]["loadSession"],
                }),
            },
            {
                "dir": "C→H", "method": "session/new", "tone": "req",
                "detail": self._compact(requests[1]["params"]),
            },
            {
                "dir": "H→C", "method": "session/new", "tone": "res",
                "detail": self._compact(session),
            },
            {
                "dir": "C→H", "method": "session/prompt", "tone": "req",
                "detail": self._compact(requests[2]["params"]),
            },
        ]
        for update in updates:
            kind = update["sessionUpdate"]
            if kind in ("user_message_chunk", "agent_message_chunk"):
                detail = f"{kind}  {json.dumps(update['content']['text'], ensure_ascii=False)}"
            elif kind == "tool_call":
                detail = f"{kind}  {update['name']}  {self._compact(tool_args)}"
            else:
                detail = f"{kind}  {update['status']}  {json.dumps(update['rawOutput'], ensure_ascii=False)}"
            rows.append({"dir": "H→C", "method": "session/update", "tone": "note", "detail": detail})
        rows.append(
            {
                "dir": "H→C", "method": "session/prompt", "tone": "res",
                "detail": self._compact(prompt_result),
            }
        )
        assert len(rows) == 11
        return rows

    def cleanup(self) -> None:
        if os.environ.get("HARNESS_KEEP_DEMO") != "1":
            shutil.rmtree(DEMO_ROOT, ignore_errors=True)


def capture_all() -> CaptureBundle:
    capture = Capture()
    try:
        capture.capture_cli()
        capture.capture_tui()
        capture.capture_acp()
        return CaptureBundle(
            cli=capture.cli,
            tui=capture.tui,
            acp_rows=capture.acp_rows,
            acp_raw=capture.acp_raw,
        )
    finally:
        capture.cleanup()


def main() -> None:
    bundle = capture_all()
    print("CLI captures:")
    for key, value in bundle.cli.items():
        if key in ("doctor", "diff"):
            value = value.replace("\n", " ⏎ ")
        print(f"  {key:12s} {value}")
    print("TUI frames:", ", ".join(sorted(k for k in bundle.tui if not k.startswith("_"))))
    print(f"ACP trace: {len(bundle.acp_raw)} JSON-RPC messages, {len(bundle.acp_rows)} display rows")
    for row in bundle.acp_rows:
        print(f"  {row['dir']} {row['method']:15s} {row['detail']}")


if __name__ == "__main__":
    main()
