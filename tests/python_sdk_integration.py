#!/usr/bin/env python3
"""End-to-end checks for a Python sidecar built with sdk/python."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
ROOT = Path(__file__).resolve().parent.parent
SDK_PYTHON = ROOT / "sdk/python"
SDK_ENTRY = SDK_PYTHON / "harness_ext.py"
PYTHON = Path("/usr/bin/python3")
CHECKS: list[str] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    if not condition:
        raise AssertionError(f"{name}: {detail!r}")
    CHECKS.append(name)
    print(f"ok: {name}")


SIDECAR_TEMPLATE = """#!/usr/bin/env python3
import json
import sys

sys.path.insert(0, {sdk_dir!r})

from harness_ext import define_extension, serve


def input_hook(payload, ctx, meta=None):
    text = payload.get("text") if isinstance(payload, dict) else ""
    if text == "deny":
        return {{"action": "deny", "reason": "denied by py sdk"}}
    if text == "hookmod":
        return {{"action": "modify", "payload": json.dumps({{"text": "hooked by py"}})}}
    return {{"action": "allow"}}


def tool_hook(payload, ctx, meta=None):
    arguments = payload.get("arguments") if isinstance(payload, dict) else {{}}
    if not isinstance(arguments, dict):
        arguments = {{}}
    text = arguments.get("text")
    if text == "deny":
        return {{"action": "deny", "reason": "tool denied by py sdk"}}
    if text == "hookmod":
        return {{"action": "modify", "arguments": {{"text": "py-modified"}}}}
    return {{"action": "allow"}}


def echo_execute(args, ctx, meta=None):
    info = ctx.get_context()
    return {{
        "content": [{{"type": "text", "text": "py:" + args["text"] + "@" + info["extension"]}}],
        "structuredContent": {{"workspace": info["workspace"]}},
        "isError": False,
    }}


py_events = []


def py_event(data, ctx=None, meta=None):
    py_events.append(data)


def py_card(payload, ctx=None, meta=None):
    title = payload.get("title", "") if isinstance(payload, dict) else ""
    text = payload.get("text", "") if isinstance(payload, dict) else ""
    return {{
        "version": 1,
        "kind": "notification",
        "id": "py-entry",
        "title": title if isinstance(title, str) else "",
        "text": "py-entry:" + (text if isinstance(text, str) else ""),
        "children": [],
    }}


def py_extras_handler(args, ctx, meta=None):
    flag = ctx.get_flag("py_verbose")
    emitted = ctx.events.emit("py.topic", {{"value": args}})

    def ready_tools():
        return [{{
            "name": "py_pending_tool",
            "description": "Pending Python tool",
            "parameters": {{"type": "object", "properties": {{}}, "additionalProperties": False}},
            "execute": lambda _a, _c, _m=None: "pending-py",
        }}]

    pending = ctx.register_pending_namespace(
        {{"name": "py.pending", "description": "Python pending namespace"}}, ready_tools
    )
    return {{
        "action": "message",
        "text": json.dumps({{
            "flag": flag,
            "emitted": emitted,
            "localEvents": len(py_events),
            "pending": pending,
        }}),
    }}


def tick_handler(payload, ctx, meta=None):
    values = []
    for item in py_events:
        values.append(item.get("value") if isinstance(item, dict) else None)
    return {{"ok": True, "events": values}}


extension = define_extension({{
    "extensionId": "py-v3",
    "capabilities": ["tools", "commands", "hooks", "registry", "ui", "events", "runtime"],
    "flags": [
        {{"name": "py_verbose", "description": "Python verbose flag", "type": "boolean", "default": True}},
    ],
    "hooks": {{
        "input": input_hook,
        "tool_call": tool_hook,
    }},
    "tools": [
        {{
            "name": "py_echo",
            "description": "Echo text through the Python SDK",
            "parameters": {{
                "type": "object",
                "properties": {{"text": {{"type": "string"}}}},
                "required": ["text"],
                "additionalProperties": False,
            }},
            "execute": echo_execute,
        }},
    ],
    "commands": [
        {{
            "name": "py-cmd",
            "description": "Python SDK command",
            "argument_hint": "[text]",
            "handler": lambda args, ctx: {{"action": "message", "text": "pycmd:" + args}},
        }},
        {{
            "name": "py-extras",
            "description": "Exercise Python SDK extras",
            "argument_hint": "",
            "handler": py_extras_handler,
        }},
    ],
    "onTick": tick_handler,
}})

extension.events.on("py.topic", py_event)
extension.register_entry_renderer("py_card", py_card)
extension.register_markdown_transformer(lambda text, ctx=None, meta=None: "py-md:" + text, {{"name": "py_md"}})
extension.register_message_renderer("py_note", {{
    "version": 1,
    "kind": "notification",
    "id": "py-note",
    "title": "Py note",
    "text": "py static note",
    "children": [],
}})

serve(extension)
"""


def main() -> int:
    check("Python 3 runtime is available", PYTHON.is_file(), str(PYTHON))
    check("Python SDK entry exists", SDK_ENTRY.is_file(), str(SDK_ENTRY))
    probe = subprocess.run([str(PYTHON), "--version"], capture_output=True, timeout=10)
    check("Python 3 runs", probe.returncode == 0 and probe.stdout.startswith(b"Python 3"), probe.stderr)

    with tempfile.TemporaryDirectory(prefix="harness-py-sdk-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        for name in ("home", "config", "state", "data", "ws"):
            (root / name).mkdir()
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(root / "home"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_STATE_HOME": str(root / "state"),
            "XDG_DATA_HOME": str(root / "data"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PWD": str(ws),
            "HARNESS_WORKSPACE": str(ws),
        }

        def run(*args, input_bytes=None, timeout=30):
            return subprocess.run(
                [str(BIN), *map(str, args)],
                cwd=ws, env=env, input=input_bytes, capture_output=True, timeout=timeout,
            )

        def run_json(*args, input_bytes=None, timeout=30):
            result = run(*args, input_bytes=input_bytes, timeout=timeout)
            check(
                f"{args[0]} {args[1] if len(args) > 1 else ''} succeeds",
                result.returncode == 0,
                (result.returncode, result.stdout[-400:], result.stderr[-400:]),
            )
            try:
                return json.loads(result.stdout.decode())
            except Exception as error:  # pragma: no cover - diagnostic path
                raise AssertionError(f"invalid JSON from {args}: {error}: {result.stdout[:400]!r}") from error

        installed_sdk = root / "config" / "harness" / "extensions" / "py-v3" / "1.0.0" / "sdk" / "python"
        installed_sdk.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(SDK_PYTHON, installed_sdk)
        entry = root / "py_entry.py"
        entry.write_text(SIDECAR_TEMPLATE.format(sdk_dir=str(installed_sdk)))
        entry.chmod(0o755)
        manifest_path = root / "manifest.json"
        generated = run(
            "extension", "manifest",
            "--entry", str(entry), "--id", "py-v3", "--version", "1.0.0",
            "--api-version", "3",
            "--capabilities", "tools,commands,hooks,registry,ui,events,runtime",
            "--commands", "py-cmd",
            "--hooks", "input,before_tool_call,tool_call",
            "--out", str(manifest_path),
        )
        check(
            "manifest CLI generates Python sidecar manifest",
            generated.returncode == 0,
            (generated.returncode, generated.stderr[-400:]),
        )
        manifest = json.loads(manifest_path.read_text())
        check(
            "manifest pins python entry hash and v3 fields",
            manifest["api_version"] == 3
            and manifest["entry_point"] == entry.name
            and manifest["sha256"] == hashlib.sha256(entry.read_bytes()).hexdigest()
            and [row["name"] for row in manifest["commands"]] == ["py-cmd"]
            and [row["event"] for row in manifest["hooks"]] == ["input", "before_tool_call", "tool_call"],
            manifest,
        )
        installed = run_json("extension", "install", str(manifest_path), str(entry), "--json")
        check(
            "Python sidecar installs",
            any(item["manifest"]["id"] == "py-v3" for item in installed.get("extensions", [])),
            installed,
        )

        listed = run_json("extension", "call", "py-v3", "tools", "list", "{}", "--json")
        descriptors = json.loads(listed["payload"])
        check(
            "Python SDK answers v3 tools/list",
            listed["ok"] is True
            and listed["version"] == 3
            and listed["protocol"] == 3
            and [tool["name"] for tool in descriptors] == ["py_echo"],
            listed,
        )

        called = run_json(
            "extension", "call", "py-v3", "tools", "call",
            json.dumps({"name": "py_echo", "arguments": {"text": "hi"}}), "--json",
        )
        result = json.loads(called["payload"])
        check(
            "Python SDK answers v3 tools/call with context callback",
            called["ok"] is True
            and called["version"] == 3
            and result["content"][0]["text"] == "py:hi@py-v3"
            and result["structuredContent"]["workspace"] == str(ws)
            and result["isError"] is False,
            called,
        )

        command = run_json(
            "extension", "call", "py-v3", "commands", "call",
            json.dumps({"name": "py-cmd", "arguments": "abc"}), "--json",
        )
        check(
            "Python SDK answers v3 commands/call",
            command["ok"] is True
            and command["version"] == 3
            and json.loads(command["payload"]) == {"action": "message", "text": "pycmd:abc"},
            command,
        )

        deny = run_json(
            "extension", "hooks", "dispatch", "input",
            json.dumps({"text": "deny"}), "--json",
        )
        check(
            "Python SDK hook deny is enforced",
            deny["decision"] == "deny"
            and deny["message"] == "denied by py sdk"
            and deny["denied_by"] == "py-v3",
            deny,
        )
        modify = run_json(
            "extension", "hooks", "dispatch", "input",
            json.dumps({"text": "hookmod"}), "--json",
        )
        check(
            "Python SDK hook modify returns canonical payload",
            modify["decision"] == "modify"
            and json.loads(modify["payload"]) == {"text": "hooked by py"},
            modify,
        )
        allow = run_json(
            "extension", "hooks", "dispatch", "input",
            json.dumps({"text": "plain"}), "--json",
        )
        check("Python SDK hook allow passes through", allow["decision"] == "allow", allow)

        tool_event = {"workspace": str(ws), "tool": "py_echo", "arguments": {"text": "hookmod"}, "callId": "c1"}
        tool_modify = run_json(
            "extension", "hooks", "dispatch", "before_tool_call",
            json.dumps(tool_event), "--json",
        )
        tool_payload = json.loads(tool_modify["payload"])
        check(
            "Python SDK tool_call alias handles before_tool_call modify",
            tool_modify["decision"] == "modify"
            and tool_payload["arguments"] == {"text": "py-modified"}
            and tool_payload["tool"] == "py_echo",
            tool_modify,
        )
        tool_deny = run_json(
            "extension", "hooks", "dispatch", "before_tool_call",
            json.dumps({**tool_event, "arguments": {"text": "deny"}}), "--json",
        )
        check(
            "Python SDK tool_call alias handles before_tool_call deny",
            tool_deny["decision"] == "deny" and tool_deny["message"] == "tool denied by py sdk",
            tool_deny,
        )
        direct_tool_modify = run_json(
            "extension", "hooks", "dispatch", "tool_call",
            json.dumps(tool_event), "--json",
        )
        direct_tool_payload = json.loads(direct_tool_modify["payload"])
        check(
            "Python SDK tool_call event dispatches to before-tool handler",
            direct_tool_modify["decision"] == "modify"
            and direct_tool_payload["arguments"] == {"text": "py-modified"},
            direct_tool_modify,
        )

        extras = run_json(
            "extension", "call", "py-v3", "commands", "call",
            json.dumps({"name": "py-extras", "arguments": "x"}), "--json",
        )
        extras_payload = json.loads(extras["payload"])
        extras_result = json.loads(extras_payload["text"])
        check(
            "Python SDK extras command gets flag, emits event, settles pending namespace",
            extras["ok"] is True
            and extras_result["flag"] is True
            and extras_result["emitted"] is True
            and extras_result["localEvents"] == 1
            and extras_result["pending"]["status"] == "settled"
            and extras_result["pending"]["registered"] == ["py_pending_tool"],
            extras,
        )

        registry_path = root / "state/harness/extension-registry" / (
            hashlib.sha256(str(ws).encode()).hexdigest() + ".json")
        registry = json.loads(registry_path.read_text()) if registry_path.is_file() else {"entries": []}
        registry_entries = {(item["kind"], item["name"]): item for item in registry["entries"]}
        flag_entry = registry_entries.get(("flag", "py_verbose"))
        check(
            "Python SDK registers flag and renderer descriptors",
            flag_entry is not None
            and flag_entry["extension"] == "py-v3"
            and json.loads(flag_entry["payload"]) == {
                "description": "Python verbose flag", "type": "boolean", "default": True,
            }
            and ("renderer", "py_card") in registry_entries
            and ("renderer", "py_md") in registry_entries,
            sorted(registry_entries),
        )
        check(
            "Python SDK pending namespace unregisters after tool registration",
            ("tool", "py_pending_tool") in registry_entries
            and ("pending_namespace", "py.pending") not in registry_entries,
            sorted(registry_entries),
        )

        transform = run_json(
            "extension", "call", "py-v3", "ui", "transform",
            json.dumps({"target": "markdown", "name": "py_md", "text": "hello"}), "--json",
        )
        check(
            "Python SDK ui transform callback returns text",
            transform["ok"] is True
            and json.loads(transform["payload"]) == {"text": "py-md:hello"},
            transform,
        )
        entry_render = run_json(
            "extension", "call", "py-v3", "ui", "render",
            json.dumps({
                "target": "entry", "name": "py_card", "title": "T",
                "kind": "notification", "text": "body",
            }), "--json",
        )
        entry_doc = json.loads(entry_render["payload"])
        check(
            "Python SDK entry renderer callback returns a document",
            entry_render["ok"] is True
            and entry_doc["id"] == "py-entry"
            and entry_doc["title"] == "T"
            and entry_doc["text"] == "py-entry:body",
            entry_render,
        )

        renderer_prefetch = run_json("extension", "ui", "render", "py-v3", "renderer", "--json")
        check(
            "Python SDK ui/render prefetch returns registered static renderer descriptor",
            renderer_prefetch["kind"] == "renderer"
            and renderer_prefetch["id"] == "py-note"
            and renderer_prefetch["title"] == "Py note"
            and renderer_prefetch["text"] == "py static note"
            and renderer_prefetch["renderer"]["target"] == "message"
            and renderer_prefetch["renderer"]["name"] == "py_note"
            and renderer_prefetch["renderer"]["capability"] == "ui"
            and renderer_prefetch["renderer"]["operation"] == "render"
            and renderer_prefetch["renderer"]["extension"] == "py-v3",
            renderer_prefetch,
        )

        hinted_prefetch = run_json(
            "extension", "ui", "render", "py-v3", "renderer",
            "--target", "message", "--name", "py_note", "--json",
        )
        check(
            "Python SDK ui/render prefetch honors host row hints",
            hinted_prefetch["kind"] == "renderer"
            and hinted_prefetch["id"] == "py-note"
            and hinted_prefetch["text"] == "py static note"
            and hinted_prefetch["renderer"]["target"] == "message"
            and hinted_prefetch["renderer"]["name"] == "py_note"
            and hinted_prefetch["renderer"]["extension"] == "py-v3",
            hinted_prefetch,
        )

        tick = run_json(
            "extension", "call", "py-v3", "runtime", "tick",
            json.dumps({
                "nowMs": 1, "intervalMs": 100,
                "events": [{"seq": 1, "extension": "other", "topic": "py.topic", "data": {"value": "tick"}}],
            }), "--json",
        )
        tick_payload = json.loads(tick["payload"])
        check(
            "Python SDK runtime tick dispatches events before tick handlers",
            tick["ok"] is True and tick_payload.get("ok") is True
            and tick_payload.get("events") == ["tick"],
            tick_payload,
        )

    print(f"ok: {len(CHECKS)} Python SDK integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
