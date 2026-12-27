#!/usr/bin/env python3
"""Persistent extension host integration checks: daemon state, background UI, callbacks."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
MANAGER = Path(sys.argv[2] if len(sys.argv) > 2 else str(BIN.with_name("harness-manager"))).resolve()
ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests/fixtures/extension_persistent_plugin.py"


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def main():
    require(BIN.exists(), f"harness binary missing: {BIN}")
    require(MANAGER.exists(), f"manager binary missing: {MANAGER}")
    with tempfile.TemporaryDirectory(prefix="harness-ext-persist-") as td:
        root = Path(td)
        for name in ("home", "config", "state", "data", "agent", "ws", "bin"):
            (root / name).mkdir()
        bin_path = root / "bin/harness"
        manager_path = root / "bin/harness-manager"
        shutil.copy2(BIN, bin_path)
        shutil.copy2(MANAGER, manager_path)
        env = os.environ.copy()
        env.update({
            "HOME": str(root / "home"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_STATE_HOME": str(root / "state"),
            "XDG_DATA_HOME": str(root / "data"),
            "HARNESS_AGENT_DIR": str(root / "agent"),
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        })
        entry = root / "persist-entry"
        shutil.copy2(FIXTURE, entry)
        entry.chmod(0o755)
        manifest = {
            "id": "persist-ext",
            "version": "1.0.0",
            "api_version": 2,
            "entry_point": "bin/persist",
            "capabilities": ["commands", "tools", "hooks", "ui"],
            "permissions": [],
            "dependencies": [],
            "sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
            "config_schema": {"type": "object", "properties": {}},
        }
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest))

        def run(args, timeout=25):
            return subprocess.run([str(bin_path), *args], cwd=root / "ws", env=env, capture_output=True, timeout=timeout)

        result = run(["extension", "install", str(manifest_path), str(entry), "--json"])
        require(result.returncode == 0, (result.returncode, result.stdout, result.stderr))

        host_pid = os.getpid()
        bridge = root / "state/harness" / f"ui-bridge-{host_pid}"
        bridge.mkdir(parents=True, exist_ok=True)
        start = subprocess.run(
            [str(manager_path), "extension-host", "start", "--workspace", str(root / "ws"), "--host-pid", str(host_pid), "--bridge-root", str(bridge)],
            cwd=root / "ws", env=env, capture_output=True, timeout=25,
        )
        require(start.returncode == 0 and b"started 1" in start.stdout, (start.returncode, start.stdout, start.stderr))
        try:
            # Background timer: no client call in flight; tick notification reaches the bridge.
            notify_doc = None
            deadline = time.time() + 6.0
            while time.time() < deadline and notify_doc is None:
                for path in sorted(bridge.glob("req-*.json")):
                    try:
                        doc = json.loads(path.read_text())
                    except Exception:
                        continue
                    if doc.get("method") == "notify" and doc.get("document", {}).get("text") == "background tick 2":
                        notify_doc = (path, doc)
                        break
                if notify_doc is None:
                    time.sleep(0.02)
            require(notify_doc is not None, ("background tick notification missing", list(bridge.glob("*"))))
            notify_doc[0].unlink(missing_ok=True)

            # Persistent state across commands.
            first = run(["extension", "call", "persist-ext", "commands", "call", '{"name":"bump","arguments":""}'])
            require(first.returncode == 0, (first.returncode, first.stdout, first.stderr))
            first_payload = json.loads(first.stdout)
            first_text = first_payload["text"]
            require(first_text.startswith("bump:1 pid:"), first_text)
            pid_first = first_text.split(" pid:")[1].split(" ")[0]
            ticks_first = int(first_text.split(" ticks:")[1].split(" ")[0])
            require(ticks_first >= 2, first_text)
            hook = run(["extension", "hooks", "dispatch", "before_tool_call", "{}", "--json"])
            require(hook.returncode == 0 and b'"decision":"allow"' in hook.stdout, (hook.returncode, hook.stdout, hook.stderr))
            second = run(["extension", "call", "persist-ext", "commands", "call", '{"name":"bump","arguments":""}'])
            second_text = json.loads(second.stdout)["text"]
            require(second_text.startswith(f"bump:2 pid:{pid_first} ") and " hooks:1" in second_text, (first_text, second_text))

            # Same process serves tool calls too (shared resident across capabilities).
            tool = run(["extension", "tool", "ext__persist-ext__counter", "{}", "--yes", "--json"])
            require(tool.returncode == 0, (tool.returncode, tool.stdout, tool.stderr))
            require(json.loads(tool.stdout)["content"].startswith("counter:2 ticks:"), tool.stdout)

            # Blocking UI callback waits for the bridge response and returns to the sidecar.
            callback_result = {}

            def call_ask():
                callback_result["value"] = run(["extension", "call", "persist-ext", "commands", "call", '{"name":"ask","arguments":""}'])

            thread = threading.Thread(target=call_ask)
            thread.start()
            confirm = None
            deadline = time.time() + 6.0
            while time.time() < deadline and confirm is None:
                for path in sorted(bridge.glob("req-*.json")):
                    try:
                        doc = json.loads(path.read_text())
                    except Exception:
                        continue
                    if doc.get("method") == "confirm" and doc.get("document", {}).get("title") == "Background ask":
                        confirm = (path, doc)
                        break
                if confirm is None:
                    time.sleep(0.02)
            require(confirm is not None, ("confirm callback request missing", list(bridge.glob("*"))))
            confirm[0].unlink(missing_ok=True)
            (bridge / f"resp-{confirm[1]['id']}.json").write_text(json.dumps({"cancelled": False, "confirmed": True, "value": ""}))
            thread.join(timeout=15)
            ask_result = callback_result.get("value")
            require(ask_result is not None and ask_result.returncode == 0, ask_result and (ask_result.returncode, ask_result.stdout, ask_result.stderr))
            ask_text = json.loads(ask_result.stdout)["text"]
            require(ask_text == "ask:1 confirmed:true value:", ask_text)
        finally:
            stop = subprocess.run(
                [str(manager_path), "extension-host", "stop", "--workspace", str(root / "ws"), "--host-pid", str(host_pid)],
                cwd=root / "ws", env=env, capture_output=True, timeout=20,
            )
            require(stop.returncode == 0 and b"stopped" in stop.stdout, (stop.returncode, stop.stdout, stop.stderr))
        deadline = time.time() + 3.0
        sockets = root / "agent/ext"
        while time.time() < deadline and list(sockets.glob("*.sock")):
            time.sleep(0.05)
        require(not list(sockets.glob("*.sock")), ("daemon socket not removed", list(sockets.glob("*"))))

        # Without a daemon, the request-scoped fallback starts fresh.
        fallback = run(["extension", "call", "persist-ext", "commands", "call", '{"name":"bump","arguments":""}'])
        require(fallback.returncode == 0, (fallback.returncode, fallback.stdout, fallback.stderr))
        fallback_text = json.loads(fallback.stdout)["text"]
        require(fallback_text.startswith("bump:1 pid:") and "ticks:0" in fallback_text, fallback_text)
    print("ok: persistent extension host checks")


if __name__ == "__main__":
    main()
