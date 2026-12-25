#!/usr/bin/env python3
"""Standalone black-box Agent Client Protocol v1 client.

This client uses only the Python standard library and speaks newline-delimited
JSON-RPC 2.0 over the server's stdio. It does not import or inspect HarneSSS
source or TUI internals. It initializes the server, opens one session, sends a
prompt, answers permission requests with allow-once, and prints a JSON summary.

Example:
  python3 examples/acp_client.py --harness ./harness-acp --fake \
      --workspace . --prompt inspect
"""
import argparse
import json
import os
import select
import subprocess
import sys
import time


class AcpClientError(RuntimeError):
    pass


class Client:
    def __init__(self, argv, cwd, env):
        self.proc = subprocess.Popen(
            [str(part) for part in argv],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd),
            env=env,
        )
        self.buffer = b""

    def send(self, message):
        self.proc.stdin.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        self.proc.stdin.flush()

    def recv(self, timeout=20.0):
        deadline = time.monotonic() + timeout
        fd = self.proc.stdout.fileno()
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AcpClientError("timed out waiting for an ACP stdout line")
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                raise AcpClientError("timed out waiting for an ACP stdout line")
            chunk = os.read(fd, 65536)
            if not chunk:
                raise AcpClientError("ACP server closed stdout unexpectedly")
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\n")
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            raise AcpClientError(f"stdout line is not JSON: {line[:200]!r}: {error}") from error
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise AcpClientError(f"stdout line is not JSON-RPC 2.0: {line[:200]!r}")
        return message

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            code = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise AcpClientError("ACP server did not exit after stdin close")
        stderr = self.proc.stderr.read()
        leftover = self.buffer + self.proc.stdout.read()
        if leftover:
            raise AcpClientError(f"trailing stdout bytes: {leftover[:200]!r}")
        if stderr:
            raise AcpClientError(f"unexpected stderr from ACP server: {stderr[:300]!r}")
        return code


def run_client(harness, workspace, prompt, fake=False, timeout=30.0, answer_permission="allow-once", env=None):
    argv = [str(harness), "acp"]
    if fake:
        argv.append("--fake")
    child_env = dict(os.environ if env is None else env)
    client = Client(argv, workspace, child_env)
    try:
        client.send({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": 1, "clientCapabilities": {}},
        })
        init = client.recv(timeout)
        if "error" in init:
            raise AcpClientError(f"initialize failed: {init['error']}")
        protocol = init.get("result", {}).get("protocolVersion")
        if protocol != 1:
            raise AcpClientError(f"server returned protocolVersion {protocol!r}, expected 1")
        client.send({"jsonrpc": "2.0", "method": "initialized"})

        client.send({
            "jsonrpc": "2.0", "id": 2, "method": "session/new",
            "params": {"cwd": str(workspace), "mcpServers": []},
        })
        new = client.recv(timeout)
        if "error" in new:
            raise AcpClientError(f"session/new failed: {new['error']}")
        session_id = new["result"]["sessionId"]

        client.send({
            "jsonrpc": "2.0", "id": 3, "method": "session/prompt",
            "params": {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
        })
        updates = []
        permissions = []
        response = None
        deadline = time.monotonic() + timeout
        while response is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AcpClientError("timed out waiting for session/prompt response")
            message = client.recv(remaining)
            method = message.get("method")
            if method == "session/update":
                updates.append(message["params"]["update"])
            elif method == "session/request_permission":
                permissions.append(message)
                client.send({
                    "jsonrpc": "2.0", "id": message["id"],
                    "result": {"outcome": {"outcome": "selected", "optionId": answer_permission}},
                })
            elif message.get("id") == 3:
                response = message
            else:
                raise AcpClientError(f"unexpected frame while waiting for prompt result: {message}")
        if "error" in response:
            raise AcpClientError(f"session/prompt failed: {response['error']}")
        code = client.close()
        if code != 0:
            raise AcpClientError(f"ACP server exited with status {code}")
        return {
            "protocolVersion": protocol,
            "agentInfo": init.get("result", {}).get("agentInfo"),
            "sessionId": session_id,
            "updates": updates,
            "permissionRequests": len(permissions),
            "stopReason": response.get("result", {}).get("stopReason"),
            "exitCode": code,
        }
    finally:
        if client.proc.poll() is None:
            try:
                client.proc.kill()
            except OSError:
                pass
            client.proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", default="./harness-acp", help="ACP server binary (harness-acp or launcher harness)")
    parser.add_argument("--workspace", default=".", help="absolute or relative session cwd")
    parser.add_argument("--prompt", default="inspect", help="text prompt to send")
    parser.add_argument("--fake", action="store_true", help="pass --fake to the server (no network)")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--answer-permission", default="allow-once")
    args = parser.parse_args()
    workspace = os.path.abspath(args.workspace)
    try:
        result = run_client(
            os.path.abspath(args.harness), workspace, args.prompt,
            fake=args.fake, timeout=args.timeout, answer_permission=args.answer_permission,
        )
    except AcpClientError as error:
        print(f"acp_client: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **result}, separators=(",", ":")))
    return 0 if result["stopReason"] == "end_turn" else 1


if __name__ == "__main__":
    sys.exit(main())
