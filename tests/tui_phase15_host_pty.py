#!/usr/bin/env python3
"""PTY tests for host-mediated extension UI components and MCP management.

Runs a built harness binary in an isolated temp root with a stub manager that
intercepts `extension ui ...` and `mcp ...` routes and delegates every other
manager call to a real manager binary. Verifies component loading/rendering,
focus selection and cancel, unsafe document rejection, custom tool renderer
replacement, MCP rows/source display, exposure mutation, log tail, OAuth status,
OAuth begin/complete/cancel guidance, and resident daemon warm-up.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import time
from pathlib import Path

from pty_support import TuiProcess

ROOT = Path(__file__).resolve().parent.parent
ANSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>]")

STUB_MANAGER = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
log_path = Path(os.environ["TUI_TEST_MANAGER_LOG"])
state_path = Path(os.environ["TUI_TEST_MCP_STATE"])
real = Path(__file__).resolve().parent / "harness-manager-real"

def log(args, extra=""):
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"args": args, "extra": extra}) + "\n")

def emit(text):
    sys.stdout.write(text)
    sys.stdout.flush()

def state():
    if state_path.exists():
        try:
            return json.loads(state_path.read_text())
        except Exception:
            pass
    return {"exposure": "direct", "overrides": {}}

def doc(kind):
    if kind == "header":
        return {"version": 1, "kind": "header", "id": "hdr1", "title": "DEMO HEADER", "text": "custom host header"}
    if kind == "footer":
        return {"version": 1, "kind": "footer", "id": "ftr1", "title": "DEMO FOOTER", "text": "custom footer"}
    if kind == "editor":
        return {"version": 1, "kind": "editor", "id": "ed1", "title": "DEMO EDITOR", "text": "replacement editor"}
    if kind == "dialog":
        return {"version": 1, "kind": "dialog", "id": "dlg1", "title": "DEMO DIALOG", "children": [
            {"kind": "text", "id": "t1", "text": "Choose an action"},
            {"kind": "list_item", "id": "a", "text": "First", "value": "first", "focusable": True, "selected": True},
            {"kind": "list_item", "id": "b", "text": "Second", "value": "second", "focusable": True},
            {"kind": "button", "id": "go", "text": "Run", "value": "run", "focusable": True},
        ]}
    if kind == "picker":
        return {"version": 1, "kind": "picker", "id": "pk1", "title": "DEMO PICKER", "children": [
            {"kind": "list_item", "id": "p1", "text": "Option One", "value": "one", "focusable": True},
        ]}
    if kind == "notification":
        return {"version": 1, "kind": "notification", "id": "nt1", "title": "DEMO NOTICE", "text": "body text", "bounds": {"width": 30, "height": 3}}
    if kind == "widget":
        return {"version": 1, "kind": "widget", "id": "wg1", "title": "DEMO WIDGET", "text": "widget body", "bounds": {"width": 30, "height": 3}}
    if kind == "renderer":
        return {"version": 1, "kind": "renderer", "id": "rd1", "renderer": {"target": "tool", "name": "read_file", "capability": "ui", "operation": "render", "extension": "demo.ext"}, "children": [{"kind": "text", "text": "DEMO TOOL RENDERER read_file"}]}
    return None

if args[:3] == ["extension", "ui", "descriptors"]:
    log(args)
    emit(json.dumps({"renderers": [{"extension": "demo.ext", "target": "tool", "name": "read_file", "capability": "ui", "operation": "render", "active": True, "conflict": ""}]}) + "\n")
    sys.exit(0)
if args[:3] == ["extension", "ui", "render"] and len(args) >= 5:
    ext, kind = args[3], args[4]
    log(args)
    if ext == "evil.ext":
        emit(json.dumps({"version": 1, "kind": "dialog", "id": "evil", "title": "HACKED\u001b]2;bad\u0007", "children": []}) + "\n")
        sys.exit(0)
    d = doc(kind)
    if d is None:
        emit("invalid kind\n")
        sys.exit(1)
    emit(json.dumps(d) + "\n")
    sys.exit(0)
if args[:2] == ["mcp", "rows"]:
    log(args)
    emit("alpha\tstdio\t1\tdirect\t30000\tdefault\tuser\n")
    sys.exit(0)
if args[:2] == ["mcp", "daemon"]:
    log(args)
    if len(args) >= 3 and args[2] == "start":
        emit("daemon started\n")
        sys.exit(0)
    if len(args) >= 3 and args[2] == "status":
        emit("daemon running\n")
        sys.exit(0)
    emit("daemon stopped\n")
    sys.exit(0)
if args[:2] == ["mcp", "get-exposure"] and len(args) >= 3:
    log(args)
    st = state()
    emit(json.dumps({"server": args[2], "exposure": st["exposure"], "toolOverrides": st["overrides"]}) + "\n")
    sys.exit(0)
if args[:2] == ["mcp", "set-exposure"] and len(args) >= 4:
    log(args)
    st = state()
    st["exposure"] = args[3]
    state_path.write_text(json.dumps(st))
    emit(f"exposure {args[2]} {args[3]}\n")
    sys.exit(0)
if args[:2] == ["mcp", "logs"]:
    log(args)
    emit("log line safe: started alpha\n")
    sys.exit(0)
if args[:3] == ["mcp", "oauth", "status"]:
    log(args)
    emit(f"authenticated {args[3]} issuer=https://issuer.example resource=https://mcp.example scope=read expires_at=1700000100\n")
    sys.exit(0)
if args[:3] == ["mcp", "auth", "begin"]:
    log(args)
    emit(json.dumps({"ok": True, "server": args[3], "authorization_url": "https://auth.example/authorize?state=abc&code_challenge=xyz", "redirect_uri": "http://127.0.0.1:8912/callback", "state": "abc", "expires_at": 1700000000}) + "\n")
    sys.exit(0)
if args[:3] == ["mcp", "auth", "complete"]:
    redirect = ""
    if "--redirect" in args:
        idx = args.index("--redirect")
        if idx + 1 < len(args):
            redirect = args[idx + 1]
    log(args, redirect)
    emit(json.dumps({"ok": True, "server": args[3], "status": "authenticated", "scope": "read", "expires_at": 1700000100}) + "\n")
    sys.exit(0)
if args[:3] == ["mcp", "auth", "cancel"]:
    log(args)
    emit(f"cancelled {args[3]}\n")
    sys.exit(0)
if args[:2] == ["mcp", "tools"]:
    log(args)
    emit("mcp__alpha__read_file direct\n")
    sys.exit(0)
if args[:2] == ["mcp", "reconnect"] or args[:2] == ["mcp", "enable"] or args[:2] == ["mcp", "disable"] or args[:2] == ["mcp", "logout"]:
    log(args)
    emit("ok\n")
    sys.exit(0)
log(args, "delegated")
os.execv(str(real), [str(real)] + args)
'''


class Tui(TuiProcess):
    def __init__(self, binary: Path, args, cwd: Path, env: dict):
        super().__init__([str(binary)] + list(args), cwd, env, cols=100, rows=30)

    def wait(self, marker: bytes, start: int = 0, timeout: float = 8.0):
        super().wait(marker, start=start, timeout=timeout, tail=900, stop_on_status=False,
                     interval=0.005)

    def settle(self, quiet: float = 0.15, timeout: float = 4.0):
        super().settle(quiet, timeout, stop_on_status=False)

    def wait_idle(self, mark: int = 0, timeout: float = 6.0):
        self.settle(0.25, timeout, start=mark, require_growth=True)

    def close(self, timeout: float = 4.0):
        self.send(b"\x1b")
        time.sleep(0.2)
        super().close(quit_text=b"/quit\r", timeout=timeout)


def plain(raw: bytes) -> str:
    return ANSI.sub(b"", raw).decode("utf-8", "replace")


def manager_log(path: Path):
    entries = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except Exception:
                pass
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=ROOT / "harness")
    parser.add_argument("--manager", type=Path, default=ROOT / "harness-manager")
    parser.add_argument("--runtime", type=Path, default=ROOT / "harness-runtime")
    parser.add_argument("--out", type=Path, default=ROOT / "evidence/phase15/tui-host-frames")
    args = parser.parse_args()
    if not args.binary.exists() or not args.manager.exists():
        raise SystemExit("binary or manager missing; build a dev harness first")
    root = Path("/tmp/harnes-tui-host-pty")
    if root.exists():
        shutil.rmtree(root)
    (root / "workspace").mkdir(parents=True)
    (root / "workspace" / "LICENSE").write_text("MIT\n")
    for sub in ("home", "config", "state", "data", "runtime", "bin"):
        (root / sub).mkdir()
    binary = root / "bin" / "harness"
    shutil.copy2(args.binary.resolve(), binary)
    shutil.copy2(args.manager.resolve(), root / "bin" / "harness-manager-real")
    if args.runtime.exists():
        shutil.copy2(args.runtime.resolve(), root / "bin" / "harness-runtime")
    log_path = root / "manager.log"
    state_path = root / "mcp-state.json"
    # The manager stub supplies extension UI and MCP rows; create the presence
    # markers the runtime checks before invoking those manager routes.
    (root / "agent" / "extensions").mkdir(parents=True, exist_ok=True)
    zero_hash = "0" * 64
    (root / "agent" / "extensions" / "lock.json").write_text(json.dumps({
        "format_version": 1,
        "extensions": [{
            "manifest": {
                "id": "demo.ext", "version": "1.0.0", "api_version": 1,
                "entry_point": "entry", "capabilities": ["ui", "registry"],
                "permissions": [], "dependencies": [], "sha256": zero_hash,
                "config_schema": {"type": "object", "properties": {}},
                "commands": [], "shortcuts": [], "hooks": [], "renderers": [],
                "publisher": "", "key_id": "", "signature": "",
            },
            "enabled": True, "trusted": True,
            "publisher": "", "key_id": "", "signature_verified": False,
        }],
    }), encoding="utf-8")
    (root / "agent" / "mcp.json").write_text(json.dumps({
        "format_version": 1,
        "servers": [{"name": "alpha", "transport": "stdio", "command": "true"}],
    }), encoding="utf-8")
    stub_path = root / "bin" / "harness-manager"
    stub_source = STUB_MANAGER.replace('Path(os.environ["TUI_TEST_MANAGER_LOG"])', "Path(" + repr(str(log_path)) + ")").replace('Path(os.environ["TUI_TEST_MCP_STATE"])', "Path(" + repr(str(state_path)) + ")")
    stub_path.write_text(stub_source, encoding="utf-8")
    stub_path.chmod(0o755)
    state_path.write_text(json.dumps({"exposure": "direct", "overrides": {}}))
    env = os.environ.copy()
    env.update({
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_RUNTIME_DIR": str(root / "runtime"),
        "HARNESS_AGENT_DIR": str(root / "agent"),
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "TUI_TEST_MANAGER_LOG": str(log_path),
        "TUI_TEST_MCP_STATE": str(state_path),
    })
    for key in ("TMUX", "ZELLIJ", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "TERM_PROGRAM", "DISPLAY", "WAYLAND_DISPLAY"):
        env.pop(key, None)

    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tui = Tui(binary, ["tui", "--fake"], root / "workspace", env)
    scenes = []
    mark = 0

    def capture(name: str, marker: bytes | None, must: list[str] | None = None, must_not: list[str] | None = None):
        nonlocal mark
        if marker is not None:
            tui.wait(marker, mark)
        tui.settle()
        raw = bytes(tui.out[mark:])
        mark = len(tui.out)
        text = plain(raw)
        (out_dir / f"{name}.ansi").write_bytes(raw)
        (out_dir / f"{name}.txt").write_text(text, encoding="utf-8")
        for item in must or []:
            if item not in text:
                raise AssertionError(f"{name}: missing {item!r}; tail={text[-1200:]!r}")
        for item in must_not or []:
            if item in text:
                raise AssertionError(f"{name}: unexpected {item!r}")
        scenes.append({"scene": name, "marker": (marker or b"").decode("utf-8", "replace"), "bytes": len(raw), "plain_chars": len(text)})

    def send_command(command: bytes):
        tui.send(command + b"\r")

    try:
        tui.wait(b"HarneSSS")
        tui.wait(b"Press alt+t")
        tui.settle()
        entries = manager_log(log_path)
        flat = [" ".join(e["args"]) for e in entries]
        assert any(a.startswith("mcp rows") for a in flat), flat
        assert any(a.startswith("mcp daemon start") for a in flat), flat
        assert any(a.startswith("extension ui descriptors") for a in flat), flat
        assert any(a.startswith("extension ui render demo.ext renderer") for a in flat), flat
        capture("01-startup", None, ["HarneSSS"])

        send_command(b"inspect")
        capture("02-custom-tool-renderer", b"DEMO TOOL RENDERER read_file", ["DEMO TOOL RENDERER read_file", "Done"])

        send_command(b"/extui demo.ext header")
        capture("03-header-replacement", b"DEMO HEADER", ["DEMO HEADER", "custom host header"])
        send_command(b"/extui demo.ext footer")
        capture("04-footer-replacement", b"DEMO FOOTER", ["DEMO FOOTER", "custom footer"])
        send_command(b"/extui demo.ext editor")
        capture("05-editor-replacement", b"DEMO EDITOR", ["DEMO EDITOR", "replacement editor"])
        send_command(b"/extui demo.ext dialog")
        capture("06-dialog", b"Choose an action", ["DIALOG", "Choose an action", "First", "Second", "tab focus"])
        tui.send(b"\r")
        capture("07-dialog-select", b"extension ui select:", ["extension ui select: a=first"])
        send_command(b"/extui demo.ext picker")
        capture("08-picker", b"Option One", ["PICK", "Option One"])
        tui.send(b"\x1b")
        time.sleep(0.25)
        capture("09-picker-cancel", b"extension ui cancel:", ["extension ui cancel: p1"])
        send_command(b"/extui demo.ext notification")
        capture("10-notification", b"body text", ["NOTICE", "body text"])
        send_command(b"/extui demo.ext widget")
        capture("11-widget", b"widget body", ["WIDGET", "widget body"])
        send_command(b"/extui evil.ext dialog")
        capture("12-unsafe-rejected", b"invalid component document", ["invalid component document"], ["HACKED"])

        send_command(b"/mcp")
        capture("13-mcp-rows", b"MCP alpha", ["MCP alpha", "source=user", "direct"])
        tui.send(b"\r")
        tui.wait(b"Change exposure", mark)
        tui.settle()
        entries = manager_log(log_path)
        assert any(e["args"][:2] == ["mcp", "get-exposure"] for e in entries), entries
        capture("14-mcp-server-menu", None, ["Change exposure", "Sign in (OAuth)", "OAuth status"])
        # Move to Change exposure -> codemode
        tui.send(b"\x1b[B\x1b[B\r")
        capture("15-mcp-exposure-menu", b"[x] direct", ["direct", "deferred", "codemode", "hidden"])
        tui.send(b"\x1b[B\x1b[B\r")
        capture("16-mcp-exposure-set", b"codemode", ["Change exposure", "codemode"])
        entries = manager_log(log_path)
        assert any(e["args"][:4] == ["mcp", "set-exposure", "alpha", "codemode"] for e in entries), entries
        # Server menu reopens at index 0; logs is index 1
        tui.send(b"\x1b[B\r")
        capture("17-mcp-logs", b"log line safe: started alpha", ["log line safe: started alpha"])
        entries = manager_log(log_path)
        assert any(e["args"][:2] == ["mcp", "logs"] for e in entries), entries

        send_command(b"/mcp")
        tui.wait(b"MCP alpha", mark)
        tui.settle()
        tui.send(b"\r")
        tui.wait(b"Change exposure", mark)
        tui.settle()
        tui.send(b"\x1b[B" * 6 + b"\r")
        capture("18-mcp-oauth-status", b"authenticated alpha", ["authenticated alpha", "scope=read"])
        entries = manager_log(log_path)
        assert any(e["args"][:3] == ["mcp", "oauth", "status"] for e in entries), entries

        send_command(b"/mcp")
        tui.wait(b"MCP alpha", mark)
        tui.settle()
        tui.send(b"\r")
        tui.wait(b"Change exposure", mark)
        tui.settle()
        tui.send(b"\x1b[B" * 8 + b"\r")
        capture("19-mcp-oauth-begin", b"MCP OAuth sign-in", ["MCP OAuth sign-in", "https://auth.example/authorize", "http://127.0.0.1:8912/callback", "paste the final redirect URL"])
        tui.send(b"\x1b[200~http://127.0.0.1:8912/callback?code=abc&state=xyz\x1b[201~")
        capture("20-mcp-oauth-paste", b"state=xyz", ["code=abc"])
        tui.send(b"\r")
        capture("21-mcp-oauth-complete", b"MCP OAuth authenticated: alpha", ["MCP OAuth authenticated: alpha", "scope=read"])
        entries = manager_log(log_path)
        completed = [e for e in entries if e["args"][:3] == ["mcp", "auth", "complete"]]
        assert completed and "code=abc" in completed[-1]["extra"], completed
        # Begin again, then cancel with escape.
        send_command(b"/mcp")
        tui.wait(b"MCP alpha", mark)
        tui.settle()
        tui.send(b"\r")
        tui.wait(b"Change exposure", mark)
        tui.settle()
        tui.send(b"\x1b[B" * 8 + b"\r")
        tui.wait(b"MCP OAuth sign-in", mark)
        tui.settle()
        tui.send(b"\x1b")
        time.sleep(0.25)
        capture("22-mcp-oauth-cancel", b"MCP OAuth sign-in cancelled: alpha", ["MCP OAuth sign-in cancelled: alpha"])
        entries = manager_log(log_path)
        assert any(e["args"][:3] == ["mcp", "auth", "cancel"] for e in entries), entries

        send_command(b"/mcp")
        tui.wait(b"MCP alpha", mark)
        tui.settle()
        tui.send(b"\r")
        tui.wait(b"Change exposure", mark)
        tui.settle()
        tui.send(b"\x1b[B" * 8 + b"\r")
        tui.wait(b"MCP OAuth sign-in", mark)
        tui.settle()
        with socket.create_connection(("127.0.0.1", 8912), timeout=2.0) as conn:
            conn.sendall(b"GET /callback?code=abc&state=abc HTTP/1.1\r\nHost: 127.0.0.1:8912\r\nConnection: close\r\n\r\n")
            response = conn.recv(4096)
        assert b"200 OK" in response, response
        capture("23-mcp-oauth-loopback", b"MCP OAuth authenticated: alpha", ["MCP OAuth authenticated: alpha", "scope=read"])
        entries = manager_log(log_path)
        completed = [e for e in entries if e["args"][:3] == ["mcp", "auth", "complete"]]
        assert completed and "state=abc" in completed[-1]["extra"] and "code=abc" in completed[-1]["extra"], completed

        tui.send(b"/quit\r")
        tui.close()
    finally:
        try:
            tui.close()
        except Exception:
            pass
    summary = {"binary": str(args.binary.resolve()), "scenes": scenes, "manager_calls": len(manager_log(log_path))}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"scenes": len(scenes), "out": str(out_dir), "manager_calls": summary["manager_calls"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
