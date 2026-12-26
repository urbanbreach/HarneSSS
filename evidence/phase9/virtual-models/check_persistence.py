#!/usr/bin/env python3
"""Integration verification for virtual router state persistence in turn loops."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN_DIR = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/p9bin").resolve()
HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture_server.py"


def wait_port(proc: subprocess.Popen[str]) -> int:
    line = proc.stdout.readline().strip() if proc.stdout else ""
    if not line:
        raise RuntimeError("fixture did not print a port")
    return int(line)


def env_for(tmp: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "HOME": str(tmp / "home"),
        "XDG_CONFIG_HOME": str(tmp / "config"),
        "XDG_STATE_HOME": str(tmp / "state"),
        "HARNESS_MANAGER": str(BIN_DIR / "harness-manager"),
        "HARNESS_RUNTIME": str(BIN_DIR / "harness-runtime"),
        "HARNESS_RPC": str(BIN_DIR / "harness-rpc"),
        "HARNESS_ACP": str(BIN_DIR / "harness-acp"),
    })
    for name in ("HARNESS_PROVIDER", "HARNESS_MODEL", "HARNESS_ROUTER_CONTEXT", "HARNESS_ROUTER_STATE"):
        env.pop(name, None)
    return env


def setup(tmp: Path, port: int) -> Path:
    for rel in ("home", "config/harness", "state", "ws"):
        (tmp / rel).mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{port}/v1"
    models = {
        "providers": {
            "local": {
                "baseUrl": base, "api": "openai-completions", "apiKey": "k",
                "models": [
                    {"id": "local-a", "contextWindow": 8192, "maxTokens": 1024},
                    {"id": "local-b", "contextWindow": 8192, "maxTokens": 1024},
                ],
            },
            "router": {
                "baseUrl": base, "api": "openai-completions", "apiKey": "k",
                "models": [{
                    "id": "auto", "type": "virtual",
                    "router": {
                        "strategy": "round-robin",
                        "routes": [
                            {"provider": "local", "id": "local-a", "thinking": "off"},
                            {"provider": "local", "id": "local-b", "thinking": "off"},
                        ],
                    },
                }],
            },
        }
    }
    (tmp / "config/harness/models.json").write_text(json.dumps(models), encoding="utf-8")
    cfg = tmp / "config/harness/config.json"
    cfg.write_text(json.dumps({"provider": "router", "model": "auto"}), encoding="utf-8")
    cfg.chmod(0o600)
    return tmp / "ws"


def check(label: str, condition: bool, detail: object = "") -> None:
    if not condition:
        raise AssertionError(f"{label}: {detail!r}")
    print(f"ok: {label}")


def run_ask(env: dict[str, str], ws: Path, session: str, text: str, resume: bool) -> str:
    args = [str(BIN_DIR / "harness"), "ask", "--json", "--session", session]
    if resume:
        args.append("--resume")
    args.append(text)
    result = subprocess.run(args, cwd=ws, env=env, capture_output=True, text=True, timeout=30)
    check(f"ask session={session} resume={resume} exit", result.returncode == 0, result.stderr)
    events = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    return "".join(row.get("text", "") for row in events if row.get("event") == "done")


def main() -> int:
    proc = subprocess.Popen([sys.executable, str(FIXTURE)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        port = wait_port(proc)
        with tempfile.TemporaryDirectory(prefix="harness-vrouter-") as raw:
            tmp = Path(raw)
            ws = setup(tmp, port)
            env = env_for(tmp)

            # ask: each process turn advances and persists branch router state.
            check("ask first turn routes local-a", run_ask(env, ws, "s1", "hi", False) == "model:local-a")
            check("ask resumed turn routes local-b", run_ask(env, ws, "s1", "again", True) == "model:local-b")

            # json-v2: session turn loop persists state then resumes on local-b.
            j1 = subprocess.run(
                [str(BIN_DIR / "harness"), "--mode", "json-v2", "--session", "j1", "hi"],
                cwd=ws, env=env, capture_output=True, text=True, timeout=30,
            )
            check("json-v2 first turn exit", j1.returncode == 0, j1.stderr)
            check("json-v2 first turn routes local-a", "model:local-a" in j1.stdout, j1.stdout)
            j2 = subprocess.run(
                [str(BIN_DIR / "harness"), "--mode", "json-v2", "--session", "j1", "--resume", "again"],
                cwd=ws, env=env, capture_output=True, text=True, timeout=30,
            )
            check("json-v2 resumed turn exit", j2.returncode == 0, j2.stderr)
            check("json-v2 resumed turn routes local-b", "model:local-b" in j2.stdout, j2.stdout)

            # rpc: two prompts in one process advance state; resumed process continues.
            def rpc_session(args: list[str], prompts: list[str]) -> str:
                proc = subprocess.Popen(
                    [str(BIN_DIR / "harness"), "rpc", *args],
                    cwd=ws, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True,
                )
                assert proc.stdin and proc.stdout
                chunks: list[str] = []
                for index, text in enumerate(prompts, 1):
                    proc.stdin.write(json.dumps({"id": str(index), "type": "prompt", "message": text}) + "\n")
                    proc.stdin.flush()
                    while True:
                        line = proc.stdout.readline()
                        if not line:
                            raise RuntimeError("rpc closed")
                        chunks.append(line)
                        if '"type":"agent_settled"' in line:
                            break
                proc.stdin.write(json.dumps({"id": "99", "type": "shutdown"}) + "\n")
                proc.stdin.flush()
                proc.stdin.close()
                proc.wait(timeout=20)
                return "".join(chunks)
            rpc1_out = rpc_session(["--session", "r1"], ["hi", "again"])
            check("rpc first prompt routes local-a", "model:local-a" in rpc1_out, rpc1_out)
            check("rpc second prompt routes local-b", "model:local-b" in rpc1_out, rpc1_out)
            rpc2_out = rpc_session(["--session", "r1", "--resume"], ["third"])
            check("rpc resumed prompt routes local-a", "model:local-a" in rpc2_out, rpc2_out)

            # acp: two prompts in one session use persisted state per turn.
            acp = subprocess.Popen(
                [str(BIN_DIR / "harness-acp"), "acp"],
                cwd=ws, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
            )
            assert acp.stdin and acp.stdout
            def send(obj: dict) -> dict:
                acp.stdin.write(json.dumps(obj) + "\n")
                acp.stdin.flush()
                while True:
                    line = acp.stdout.readline()
                    if not line:
                        raise RuntimeError("acp closed")
                    msg = json.loads(line)
                    if msg.get("id") == obj.get("id"):
                        return msg
                    if msg.get("method") == "session/update":
                        if "model:" in line:
                            updates.append(line)
            updates: list[str] = []
            init = send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}})
            check("acp initialize", "result" in init, init)
            new = send({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": str(ws), "mcpServers": []}})
            session_id = new.get("result", {}).get("sessionId", "")
            check("acp session new", bool(session_id), new)
            for ident, text in ((3, "hi"), (4, "again")):
                res = send({"jsonrpc": "2.0", "id": ident, "method": "session/prompt",
                            "params": {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]}})
                check(f"acp prompt {ident} result", "result" in res, res)
            acp.stdin.close()
            acp.wait(timeout=10)
            joined = "\n".join(updates)
            check("acp first prompt routes local-a", "model:local-a" in joined, joined[:600])
            check("acp second prompt routes local-b", "model:local-b" in joined, joined[:600])
        print("virtual router persistence: all checks passed")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
