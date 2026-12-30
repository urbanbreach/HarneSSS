#!/usr/bin/env python3
"""End-to-end protocol v3 extension integration checks.

Covers authoring CLI (`manifest`/`install`), v3 hello/call framing, host action
queueing plus RPC drain, dynamic registry callbacks for every kind, dynamic
tool/command/shortcut/activation rows, hooks decisions, provider/MCP documents,
and rich host-mediated UI documents.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests/fixtures/extension_v3_plugin.py"
PUBLISHER = ROOT / "tests/fixtures/publisher"
CHECKS: list[str] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    if not condition:
        raise AssertionError(f"{name}: {detail!r}")
    CHECKS.append(name)
    print(f"ok: {name}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="harness-ext-v3-") as temporary:
        root = Path(temporary)
        ws = root / "ws"
        for name in ("home", "config", "state", "data", "ws"):
            (root / name).mkdir()
        (ws / "LICENSE").write_text("MIT\n")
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
            check(f"{args[0]} {args[1] if len(args) > 1 else ''} succeeds",
                  result.returncode == 0,
                  (result.returncode, result.stdout[-400:], result.stderr[-400:]))
            try:
                return json.loads(result.stdout.decode())
            except Exception as error:  # pragma: no cover - diagnostic path
                raise AssertionError(f"invalid JSON from {args}: {error}: {result.stdout[:400]!r}") from error

        def call_ok(capability, operation, payload="{}"):
            response = run_json("extension", "call", "v3ext", capability, operation, payload, "--json")
            check(f"extension call {capability}/{operation} ok", response.get("ok") is True, response)
            return response

        entry = root / "v3ext"
        entry.write_bytes(FIXTURE.read_bytes())
        entry.chmod(0o755)
        manifest_path = root / "manifest.json"
        manifest_cmd = run(
            "extension", "manifest",
            "--entry", str(entry), "--id", "v3ext", "--version", "1.0.0",
            "--api-version", "3",
            "--capabilities", "tools,commands,hooks,action,registry,ui,providers,mcp,runtime,echo,events",
            "--commands", "echo,notify,register-dynamic,queue-actions",
            "--out", str(manifest_path),
        )
        check("extension manifest generates v3 manifest", manifest_cmd.returncode == 0,
              (manifest_cmd.returncode, manifest_cmd.stderr[-400:]))
        manifest = json.loads(manifest_path.read_text())
        check("manifest pins v3 identity and entry hash",
              manifest["api_version"] == 3
              and manifest["id"] == "v3ext"
              and manifest["entry_point"] == "v3ext"
              and manifest["sha256"] == hashlib.sha256(entry.read_bytes()).hexdigest()
              and {"tools", "commands", "hooks", "action", "registry", "ui", "providers", "mcp", "runtime", "echo"}
              <= set(manifest["capabilities"])
              and [row["name"] for row in manifest["commands"]] == ["echo", "notify", "register-dynamic", "queue-actions"],
              manifest)

        installed = run_json("extension", "install", str(manifest_path), str(entry), "--json")
        check("fixture installs against generated manifest",
              any(item["manifest"]["id"] == "v3ext" for item in installed.get("extensions", [])), installed)

        # ---- protocol v3 hello/echo and static capabilities -----------------
        echo = call_ok("echo", "echo", '{"ping":"v3"}')
        check("v3 request/response envelope uses protocol 3",
              echo["version"] == 3 and echo["protocol"] == 3 and echo["payload"] == '{"ping":"v3"}', echo)

        listed = json.loads(call_ok("tools", "list", "{}")["payload"])
        check("static tools list advertises v3 descriptors",
              [tool["name"] for tool in listed] == ["echo_text", "action_tool"]
              and listed[0]["parameters"]["required"] == ["text"], listed)
        echoed = json.loads(call_ok("tools", "call", json.dumps({"name": "echo_text", "arguments": {"text": "hi"}}))["payload"])
        check("static tool call returns structured result",
              echoed["content"][0]["text"] == "echo:hi" and echoed["structuredContent"] == {"echo": "hi"}
              and echoed["isError"] is False, echoed)
        notify = json.loads(call_ok("commands", "call", json.dumps({"name": "notify", "arguments": "ping"}))["payload"])
        check("static message command returns action envelope",
              notify == {"action": "message", "text": "Extension v3 message: ping"}, notify)
        tick = json.loads(call_ok("runtime", "tick", json.dumps({"nowMs": 1, "intervalMs": 100}))["payload"])
        check("runtime tick is handled", tick.get("ok") is True, tick)

        # ---- host action queue + deferred ack --------------------------------
        action_result = json.loads(call_ok(
            "tools", "call", json.dumps({"name": "action_tool", "arguments": {}}))["payload"])
        check("action_tool queues session.rename/model.set/thinking.set",
              action_result["content"][0]["text"] == "queued:1,2,3"
              and [item["operation"] for item in action_result["structuredContent"]["actions"]]
              == ["session.rename", "model.set", "thinking.set"]
              and all(item["status"] == "queued" for item in action_result["structuredContent"]["actions"]),
              action_result)
        queue_name = hashlib.sha256(str(ws).encode()).hexdigest() + ".json"
        queue_path = root / "state/harness/extension-actions" / queue_name
        check("action queue file exists privately", queue_path.is_file() and (queue_path.stat().st_mode & 0o077) == 0,
              str(queue_path))
        queued_file = json.loads(queue_path.read_text())
        check("action queue stores bounded ordered records",
              queued_file["format_version"] == 1 and queued_file["next_id"] == 4
              and [item["operation"] for item in queued_file["actions"]]
              == ["session.rename", "model.set", "thinking.set"]
              and [item["id"] for item in queued_file["actions"]] == [1, 2, 3]
              and all(item["extension"] == "v3ext" and item["workspace"] == str(ws) for item in queued_file["actions"])
              and json.loads(queued_file["actions"][0]["payload"]) == {"name": "V3 Renamed"}
              and json.loads(queued_file["actions"][1]["payload"]) == {"provider": "fake", "model": "fake-v3"}
              and json.loads(queued_file["actions"][2]["payload"]) == {"level": "low"},
              queued_file)

        # ---- RPC drains queued actions at safe points ------------------------
        rpc_commands = [
            {"id": "s0", "type": "get_state"},
            {"id": "p1", "type": "prompt", "message": "drain queued actions"},
            {"id": "s1", "type": "get_state"},
            {"id": "x", "type": "shutdown"},
        ]
        rpc_input = ("\n".join(json.dumps(item) for item in rpc_commands) + "\n").encode()
        rpc = run(
            "rpc", "--fake", "--yes", "--session", "v3-rpc",
            "--session-dir", str(root / "sessions"), "--name", "Before Rename",
            input_bytes=rpc_input, timeout=30,
        )
        check("rpc drain run exits cleanly", rpc.returncode == 0, (rpc.returncode, rpc.stderr[-400:]))
        rows = [json.loads(line) for line in rpc.stdout.decode().splitlines() if line.strip()]
        responses = {row["id"]: row for row in rows if row.get("type") == "response" and row.get("id")}
        states = [responses[key]["data"] for key in ("s0", "s1")
                  if key in responses and responses[key].get("success")]
        rename_events = [row for row in rows
                         if row.get("type") == "session_info_changed" and row.get("name") == "V3 Renamed"]
        meta_path = root / "sessions/v3-rpc/meta.json"
        meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
        check("RPC applies queued model.set/thinking.set actions",
              any(state.get("model", {}).get("id") == "fake-v3"
                  and state.get("thinkingLevel") == "low" for state in states)
              and responses.get("p1", {}).get("success") is True
              and responses.get("x", {}).get("success") is True,
              (states, responses.get("p1"), responses.get("x")))
        check("RPC applies queued session.rename via event and session metadata",
              len(rename_events) >= 1 and meta.get("name") == "V3 Renamed",
              (rename_events, meta, meta_path))
        drained = json.loads(queue_path.read_text())
        check("RPC drain empties queue while preserving monotonic ids",
              drained["actions"] == [] and drained["next_id"] == 4, drained)

        # ---- dynamic registry callbacks for every kind -----------------------
        registered = json.loads(call_ok(
            "commands", "call", json.dumps({"name": "register-dynamic", "arguments": ""}))["payload"])
        check("register-dynamic returns message without undocumented fields",
              set(registered.keys()) == {"action", "text"}
              and registered["action"] == "message"
              and "registered:tool=dynamic_tool" in registered["text"]
              and "renderer=card" in registered["text"], registered)
        registry_name = hashlib.sha256(str(ws).encode()).hexdigest() + ".json"
        registry_path = root / "state/harness/extension-registry" / registry_name
        check("registry file exists privately", registry_path.is_file() and (registry_path.stat().st_mode & 0o077) == 0,
              str(registry_path))
        registry = json.loads(registry_path.read_text())
        registry_entries = {(item["kind"], item["name"]): item for item in registry["entries"]}
        check("registry stores one v3 entry for every kind",
              registry["format_version"] == 1 and registry["workspace"] == str(ws)
              and set(registry_entries) == {
                  ("tool", "dynamic_tool"), ("command", "dynamic-cmd"), ("shortcut", "alt+v"),
                  ("provider", "dynprov"), ("mcp", "dyn_mcp"), ("renderer", "card"),
              }
              and all(item["extension"] == "v3ext" for item in registry["entries"]), registry)

        command_rows = run_json("extension", "commands", "--rows")
        commands = {row["name"]: row for row in command_rows["commands"]}
        check("dynamic command is published alongside manifest commands",
              {"echo", "notify", "register-dynamic", "queue-actions", "dynamic-cmd"} <= set(commands)
              and commands["dynamic-cmd"]["extension"] == "v3ext"
              and commands["dynamic-cmd"]["description"] == "Dynamic v3 command"
              and commands["dynamic-cmd"]["argument_hint"] == "[arg]"
              and commands["dynamic-cmd"]["completions"] == ["red", "blue"], commands)
        shortcuts = {row["chord"]: row for row in command_rows["shortcuts"]}
        check("dynamic shortcut targets the registered command",
              shortcuts.get("alt+v") == {
                  "extension": "v3ext", "chord": "alt+v", "kind": "command",
                  "target": "dynamic-cmd", "active": True, "conflict": "",
              }, shortcuts)
        shortcut_rows = run_json("extension", "shortcuts", "--json")
        check("shortcuts CLI mirrors dynamic rows", shortcut_rows["shortcuts"] == command_rows["shortcuts"], shortcut_rows)
        dynamic_call = run(
            "extension", "command-call", "dynamic-cmd", "--workspace", str(ws), input_bytes=b"hello")
        check("dynamic command invocation returns prompt payload",
              dynamic_call.returncode == 0
              and json.loads(dynamic_call.stdout.decode()) == {"action": "prompt", "text": "Dynamic command: hello"},
              (dynamic_call.returncode, dynamic_call.stdout, dynamic_call.stderr))

        active_tools = run_json("extension", "tools", "--json")
        all_tools = run_json("extension", "tools", "--all", "--json")
        active_names = {tool["name"] for tool in active_tools}
        all_by_name = {tool["name"]: tool for tool in all_tools}
        dynamic_exposed = "ext__v3ext__dynamic_tool"
        check("dynamic tool defaults inactive and is excluded from model exposure",
              "ext__v3ext__echo_text" in active_names
              and "ext__v3ext__action_tool" in active_names
              and dynamic_exposed not in active_names
              and dynamic_exposed in all_by_name
              and all_by_name[dynamic_exposed]["description"] == "Dynamic v3 tool"
              and all_by_name[dynamic_exposed]["idempotent"] is True
              and all_by_name[dynamic_exposed]["parameters"]["properties"]["value"]["type"] == "string",
              (sorted(active_names), sorted(all_by_name)))
        activated = run_json("extension", "tools", "activate", "v3ext", "dynamic_tool", "--json")
        check("tool activation CLI persists state",
              activated == {"extension": "v3ext", "tool": "dynamic_tool", "active": True}, activated)
        active_names_after = {tool["name"] for tool in run_json("extension", "tools", "--json")}
        check("activated registry tool enters active catalog", dynamic_exposed in active_names_after, active_names_after)
        dynamic_result = run_json(
            "extension", "tool", dynamic_exposed, json.dumps({"value": "x"}), "--yes", "--json")
        check("activated registry tool routes to sidecar handler",
              dynamic_result["content"] == "dynamic:x" and dynamic_result["is_error"] is False, dynamic_result)
        deactivated = run_json("extension", "tools", "deactivate", "v3ext", "dynamic_tool", "--json")
        check("tool deactivation CLI persists state",
              deactivated == {"extension": "v3ext", "tool": "dynamic_tool", "active": False}, deactivated)
        active_names_final = {tool["name"] for tool in run_json("extension", "tools", "--json")}
        check("deactivated tool leaves active catalog", dynamic_exposed not in active_names_final, active_names_final)

        # ---- providers, MCP, UI documents and descriptors --------------------
        providers = run_json("extension", "provider", "list", "--json")
        provider_ids = {row["id"] for row in providers["providers"]}
        model_keys = {(row["provider"], row["id"]) for row in providers["models"]}
        check("static and dynamic providers merge in provider catalog",
              {"v3prov", "dynprov"} <= provider_ids
              and {("v3prov", "v3-chat"), ("v3prov", "v3-auto"), ("dynprov", "dyn-chat")} <= model_keys
              and any(row["id"] == "dynprov" and row["extension"] == "v3ext" for row in providers["providers"]),
              providers)
        mcp = run_json("extension", "mcp-rows", "--json", "--workspace", str(ws), "--session", "v3test")
        mcp_rows = {row["name"]: row for row in mcp["servers"]}
        check("static and dynamic MCP servers publish with source attribution",
              "v3_static_server" in mcp_rows and "dyn_mcp" in mcp_rows
              and all(row["source"] == "extension:v3ext" for row in mcp_rows.values())
              and mcp_rows["dyn_mcp"]["transport"] == "http"
              and mcp_rows["dyn_mcp"]["exposure"] == "deferred",
              mcp)
        descriptors = run_json("extension", "ui", "descriptors", "--json")
        renderers = descriptors["renderers"]
        check("dynamic renderer descriptor is published",
              any(row == {
                  "extension": "v3ext", "target": "tool", "name": "card",
                  "capability": "ui", "operation": "render", "active": True, "conflict": "",
              } for row in renderers), descriptors)
        widget = run_json("extension", "ui", "render", "v3ext", "widget", "--json")
        kinds: set[str] = set()

        def collect(nodes):
            for node in nodes:
                kinds.add(node["kind"])
                collect(node.get("children", []))

        collect(widget["children"])
        check("ui render returns validated rich node document",
              widget["version"] == 1 and widget["kind"] == "widget" and widget["id"] == "v3-widget"
              and widget["focus"] == "tab1" and widget["theme"] == ["accent"]
              and {"section", "table", "table_row", "cell", "tabs", "tab", "box", "row",
                   "badge", "progress", "list", "list_item", "divider", "spacer",
                   "input", "button", "scroll", "text"} <= kinds, widget)
        validated = run_json("extension", "ui", "validate", "-", "--json",
                             input_bytes=json.dumps(widget).encode())
        check("ui validate accepts the fixture document", validated == widget, validated)
        renderer_doc = run_json("extension", "ui", "render", "v3ext", "renderer", "--json")
        check("ui render supports custom renderer descriptor documents",
              renderer_doc["kind"] == "renderer"
              and renderer_doc["renderer"]["target"] == "tool"
              and renderer_doc["renderer"]["name"] == "echo_text", renderer_doc)

        # ---- hooks: allow, modify, deny across event groups ------------------
        hook_rows = run_json("extension", "hooks", "--json")
        check("dynamic hooks capability is listed for the extension",
              any(row["extension"] == "v3ext" and row["capability"] == "hooks" for row in hook_rows), hook_rows)

        def dispatch(event, payload):
            result = run_json("extension", "hooks", "dispatch", event, json.dumps(payload), "--json")
            return result

        mod_input = dispatch("input", {"text": "hookmod"})
        check("input hook modify chains canonical payload",
              mod_input["decision"] == "modify" and mod_input["applied"] == 1
              and json.loads(mod_input["payload"]) == {"text": "hooked input"}, mod_input)
        deny_input = dispatch("input", {"text": "deny"})
        check("input hook deny fails closed with message",
              deny_input["decision"] == "deny" and deny_input["payload"] == ""
              and deny_input["message"] == "input denied" and deny_input["denied_by"] == "v3ext", deny_input)
        allow_input = dispatch("input", {"text": "normal"})
        check("input hook allow reports allow", allow_input["decision"] == "allow" and allow_input["applied"] == 0,
              allow_input)
        tool_event = {"workspace": str(ws), "tool": "echo_text", "arguments": {"text": "hookmod"}, "callId": "c1"}
        mod_tool = dispatch("before_tool_call", tool_event)
        mod_tool_payload = json.loads(mod_tool["payload"])
        check("before_tool_call modify rewrites arguments while preserving identity",
              mod_tool["decision"] == "modify" and mod_tool_payload["arguments"] == {"text": "modified"}
              and mod_tool_payload["workspace"] == str(ws) and mod_tool_payload["tool"] == "echo_text"
              and mod_tool_payload["callId"] == "c1", mod_tool)
        deny_tool = dispatch("before_tool_call", {**tool_event, "arguments": {"text": "deny"}})
        check("before_tool_call deny returns bounded reason",
              deny_tool["decision"] == "deny" and deny_tool["message"] == "denied by hook", deny_tool)
        after_event = {
            "workspace": str(ws), "tool": "echo_text", "arguments": {}, "callId": "c2",
            "result": {"content": "aftermod", "uncertain": False, "isError": False},
        }
        mod_after = dispatch("after_tool_call", after_event)
        mod_after_payload = json.loads(mod_after["payload"])
        check("after_tool_call modify transforms result content",
              mod_after["decision"] == "modify"
              and mod_after_payload["result"]["content"] == "hooked:aftermod"
              and mod_after_payload["result"]["uncertain"] is False, mod_after)
        allow_after = dispatch("after_tool_call", {**after_event, "result": {"content": "plain", "uncertain": False, "isError": False}})
        check("after_tool_call allow reports allow", allow_after["decision"] == "allow", allow_after)
        lifecycle = dispatch("session_start", {"session": "v3", "workspace": str(ws)})
        check("observational hook events allow by default",
              lifecycle["decision"] == "allow" and lifecycle["applied"] == 0, lifecycle)
        direct_event = call_ok("hooks", "user-shell", json.dumps({"command": "echo", "cwd": str(ws)}))
        check("direct hooks capability answers arbitrary event operations",
              json.loads(direct_event["payload"]) == {"action": "allow"}, direct_event)

        # ---- extras: flags, events, markdown/entry UI, pending namespaces ----
        flag_registered = json.loads(call_ok(
            "commands", "call", json.dumps({"name": "flag-register", "arguments": ""}))["payload"])
        check("flag-register command registers a flag through host callback",
              flag_registered["action"] == "message"
              and flag_registered["text"] == 'flag-registered:{"kind":"flag","name":"v3_verbose","status":"registered"}',
              flag_registered)
        registry_with_flag = json.loads(registry_path.read_text())
        flag_entries = [item for item in registry_with_flag["entries"]
                        if item["kind"] == "flag" and item["name"] == "v3_verbose"]
        check("flag registry entry stores bounded definition",
              len(flag_entries) == 1
              and flag_entries[0]["extension"] == "v3ext"
              and json.loads(flag_entries[0]["payload"]) == {
                  "description": "V3 verbose flag", "type": "boolean", "default": True,
              }, flag_entries)
        flag_probe = json.loads(call_ok(
            "commands", "call", json.dumps({"name": "flag-probe", "arguments": ""}))["payload"])
        check("getFlag callback returns registered default value",
              flag_probe["action"] == "message"
              and flag_probe["text"] == 'flag:{"name":"v3_verbose","value":true}',
              flag_probe)

        events_emitted = json.loads(call_ok(
            "commands", "call", json.dumps({"name": "events-emit", "arguments": ""}))["payload"])
        events_seq = (
            json.loads(events_emitted["text"][len("emitted:"):]).get("seq")
            if events_emitted.get("text", "").startswith("emitted:")
            else None
        )
        check("events emit host callback succeeds with sequence",
              events_emitted["action"] == "message"
              and isinstance(events_seq, int) and events_seq >= 1,
              events_emitted)
        tick_with_events = json.loads(call_ok(
            "runtime", "tick",
            json.dumps({
                "nowMs": 1, "intervalMs": 100,
                "events": [{"seq": 1, "extension": "other", "topic": "v3.topic", "data": {"n": 2}}],
            }))["payload"])
        check("runtime tick delivers payload events to the sidecar",
              tick_with_events.get("ok") is True and tick_with_events.get("events") == ["v3.topic"],
              tick_with_events)

        markdown = call_ok("ui", "transform", json.dumps({"target": "markdown", "name": "md", "text": "hello"}))
        check("ui transform invokes markdown transformer callback",
              json.loads(markdown["payload"]) == {"text": "**hello**"}, markdown)
        default_markdown = call_ok("ui", "transform", json.dumps({"text": "hello"}))
        check("ui transform defaults markdown transformer name",
              json.loads(default_markdown["payload"]) == {"text": "HELLO"}, default_markdown)
        bad_markdown = run(
            "extension", "call", "v3ext", "ui", "transform",
            json.dumps({"target": "markdown", "name": "missing", "text": "x"}), "--json",
        )
        check("ui transform rejects unknown markdown transformer",
              bad_markdown.returncode != 0 and b"unknown markdown transformer" in bad_markdown.stderr,
              (bad_markdown.returncode, bad_markdown.stdout, bad_markdown.stderr))
        entry_render = call_ok("ui", "render", json.dumps({
            "target": "entry", "name": "summary", "title": "Entry Title",
            "kind": "notification", "text": "Entry body",
        }))
        entry_doc = json.loads(entry_render["payload"])
        check("ui render dispatches entry target renderer callback",
              entry_doc["id"] == "v3-entry" and entry_doc["title"] == "Entry Title"
              and entry_doc["kind"] == "notification"
              and entry_doc["text"] == "entry:summary:Entry body", entry_doc)

        pending_registered = json.loads(call_ok(
            "commands", "call", json.dumps({"name": "pending-register", "arguments": ""}))["payload"])
        check("pending namespace registration callback succeeds",
              pending_registered == {"action": "message", "text": "pending-registered"},
              pending_registered)
        registry_with_pending = json.loads(registry_path.read_text())
        pending_entries = [item for item in registry_with_pending["entries"]
                           if item["kind"] == "pending_namespace"]
        check("pending namespace is stored in registry while registering",
              len(pending_entries) == 1
              and pending_entries[0]["name"] == "v3.pending"
              and pending_entries[0]["extension"] == "v3ext"
              and json.loads(pending_entries[0]["payload"]) == {"description": "Pending v3 namespace"},
              pending_entries)
        pending_unregistered = json.loads(call_ok(
            "commands", "call", json.dumps({"name": "pending-unregister", "arguments": ""}))["payload"])
        check("pending namespace unregistration callback succeeds",
              pending_unregistered == {"action": "message", "text": "pending-unregistered"},
              pending_unregistered)
        registry_after_pending = json.loads(registry_path.read_text())
        check("pending namespace is removed from registry after settlement",
              not any(item["kind"] == "pending_namespace" for item in registry_after_pending["entries"]),
              registry_after_pending["entries"])

        # ---- signed publisher install, verify, doctor -------------------------
        signed_manifest = PUBLISHER / "manifest.json"
        signed_entry = PUBLISHER / "entry.py"
        untrusted = run("extension", "install", str(signed_manifest), str(signed_entry), "--json")
        check("signed install requires explicit --trust-publisher",
              untrusted.returncode != 0 and b"trust-publisher" in untrusted.stderr, (untrusted.returncode, untrusted.stderr))
        unsigned_trust = run("extension", "install", str(manifest_path), str(entry), "--trust-publisher", "--json")
        check("unsigned install rejects --trust-publisher",
              unsigned_trust.returncode != 0 and b"unsigned" in unsigned_trust.stderr, (unsigned_trust.returncode, unsigned_trust.stderr))
        trusted_dir = root / "config/harness/extensions/trusted-publishers"
        trusted_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(trusted_dir, 0o700)
        key_path = trusted_dir / "acme-2026.pem"
        key_path.write_bytes((PUBLISHER / "public.pem").read_bytes())
        os.chmod(key_path, 0o600)
        signed_install = run_json("extension", "install", str(signed_manifest), str(signed_entry), "--trust-publisher", "--json")
        signed_row = next(item for item in signed_install["extensions"] if item["manifest"]["id"] == "signed-echo")
        check("signed install records verified publisher binding",
              signed_row["publisher"] == "acme" and signed_row["key_id"] == "acme-2026"
              and signed_row["signature_verified"] is True
              and signed_row["manifest"]["publisher"] == "acme"
              and signed_row["manifest"]["key_id"] == "acme-2026", signed_row)
        signed_call = run_json("extension", "call", "signed-echo", "echo", "echo", '{"signed":true}', "--json")
        check("signed extension sidecar runs", signed_call["ok"] is True and signed_call["payload"] == '{"signed":true}', signed_call)
        verified = run_json("extension", "verify", "signed-echo", "--json")
        check("extension verify reports signed publisher",
              verified["ok"] is True and verified["extensions"][0]["signed"] is True
              and verified["extensions"][0]["signature_verified"] is True
              and verified["extensions"][0]["publisher"] == "acme", verified)
        verified_strict = run_json("extension", "verify", "signed-echo", "--strict", "--json")
        check("extension verify --strict accepts signed extension", verified_strict["ok"] is True, verified_strict)
        strict_unsigned = run("extension", "verify", "v3ext", "--strict", "--json")
        strict_row = json.loads(strict_unsigned.stdout.decode()) if strict_unsigned.stdout else {}
        check("extension verify --strict rejects unsigned extension",
              strict_unsigned.returncode == 1 and strict_row.get("ok") is False
              and any("not signed" in issue for issue in strict_row.get("extensions", [{}])[0].get("issues", [])),
              (strict_unsigned.returncode, strict_row))
        os.chmod(key_path, 0o644)
        bad_key = run("extension", "verify", "signed-echo", "--json")
        bad_key_row = json.loads(bad_key.stdout.decode()) if bad_key.stdout else {}
        check("untrusted key permissions fail verification closed",
              bad_key.returncode == 1 and bad_key_row.get("ok") is False, (bad_key.returncode, bad_key_row))
        doctor_bad = run("extension", "doctor", "--json")
        check("doctor reports signed verification failure for unsafe key",
              doctor_bad.returncode == 1 and b"signature" in doctor_bad.stdout, (doctor_bad.returncode, doctor_bad.stdout))
        os.chmod(key_path, 0o600)
        doctor = run_json("extension", "doctor", "--json")
        check("doctor accepts verified signed extension", doctor == {"ok": True, "issues": []}, doctor)

    print(f"ok: {len(CHECKS)} extension v3 integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
