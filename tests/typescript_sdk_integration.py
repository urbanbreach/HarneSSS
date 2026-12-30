#!/usr/bin/env python3
"""End-to-end checks for a Node sidecar built with sdk/typescript."""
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
SDK_INDEX = ROOT / "sdk/typescript/index.js"
NODE = Path("/usr/bin/node")
CHECKS: list[str] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    if not condition:
        raise AssertionError(f"{name}: {detail!r}")
    CHECKS.append(name)
    print(f"ok: {name}")


SIDECAR_TEMPLATE = """#!/usr/bin/env node
import {{ defineExtension, serveExtension }} from {index_url};

const tsEvents = [];
const extension = defineExtension({{
  extensionId: "ts-v3",
  capabilities: ["tools", "commands", "hooks", "registry", "ui", "events", "runtime"],
  flags: [
    {{ name: "ts_verbose", description: "TypeScript verbose flag", type: "boolean", default: true }},
  ],
  hooks: {{
    input: (payload) => {{
      const text = payload && typeof payload.text === "string" ? payload.text : "";
      if (text === "deny") return {{ action: "deny", reason: "denied by ts sdk" }};
      if (text === "hookmod") return {{ action: "modify", payload: JSON.stringify({{ text: "hooked by ts" }}) }};
      return {{ action: "allow" }};
    }},
    tool_call: (payload) => {{
      const args = payload && payload.arguments && typeof payload.arguments === "object" ? payload.arguments : {{}};
      if (args.text === "deny") return {{ action: "deny", reason: "tool denied by ts sdk" }};
      if (args.text === "hookmod") return {{ action: "modify", arguments: {{ text: "ts-modified" }} }};
      return {{ action: "allow" }};
    }},
  }},
  tools: [
    {{
      name: "ts_echo",
      description: "Echo text through the TypeScript SDK",
      parameters: {{
        type: "object",
        properties: {{ text: {{ type: "string" }} }},
        required: ["text"],
        additionalProperties: false,
      }},
      async execute(args, ctx) {{
        const info = await ctx.getContext();
        return {{
          content: [{{ type: "text", text: `ts:${{args.text}}@${{info.extension}}` }}],
          structuredContent: {{ workspace: info.workspace }},
          isError: false,
        }};
      }},
    }},
  ],
  commands: [
    {{
      name: "ts-cmd",
      description: "TypeScript SDK command",
      argument_hint: "[text]",
      handler: (args) => ({{ action: "message", text: "tscmd:" + args }}),
    }},
    {{
      name: "ts-extras",
      description: "Exercise SDK extras",
      argument_hint: "",
      async handler(args, ctx) {{
        const flag = await ctx.getFlag("ts_verbose");
        const emitted = await ctx.events.emit("ts.topic", {{ value: args }});
        const pending = await ctx.registerPendingNamespace(
          {{ name: "ts.pending", description: "TypeScript pending namespace" }},
          async () => [{{
            name: "ts_pending_tool",
            description: "Pending TypeScript tool",
            parameters: {{ type: "object", properties: {{}}, additionalProperties: false }},
            execute: () => "pending-ts",
          }}],
        );
        return {{
          action: "message",
          text: JSON.stringify({{
            flag,
            emitted,
            localEvents: tsEvents.length,
            pending,
          }}),
        }};
      }},
    }},
  ],
  onTick(payload) {{
    return {{
      ok: true,
      events: tsEvents.map((item) => (item && typeof item === "object" ? item.value : item)),
    }};
  }},
}});

extension.events.on("ts.topic", (data) => {{
  tsEvents.push(data);
}});
extension.registerEntryRenderer("ts_card", (payload) => ({{
  version: 1,
  kind: "notification",
  id: "ts-entry",
  title: payload && typeof payload.title === "string" ? payload.title : "",
  text: "ts-entry:" + (payload && typeof payload.text === "string" ? payload.text : ""),
  children: [],
}}));
extension.registerMarkdownTransformer((text) => "ts-md:" + text, {{ name: "ts_md" }});
extension.registerMessageRenderer("ts_note", {{
  version: 1,
  kind: "notification",
  id: "ts-note",
  title: "TS note",
  text: "ts static note",
  children: [],
}});

serveExtension(extension);
"""


def main() -> int:
    check("Node.js runtime is available", NODE.is_file(), str(NODE))
    check("TypeScript SDK entry exists", SDK_INDEX.is_file(), str(SDK_INDEX))
    probe = subprocess.run([str(NODE), "--version"], capture_output=True, timeout=10)
    check("Node.js runs", probe.returncode == 0 and probe.stdout.startswith(b"v"), probe.stderr)

    with tempfile.TemporaryDirectory(prefix="harness-ts-sdk-") as temporary:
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
            check(f"{args[0]} {args[1] if len(args) > 1 else ''} succeeds",
                  result.returncode == 0,
                  (result.returncode, result.stdout[-400:], result.stderr[-400:]))
            try:
                return json.loads(result.stdout.decode())
            except Exception as error:  # pragma: no cover - diagnostic path
                raise AssertionError(f"invalid JSON from {args}: {error}: {result.stdout[:400]!r}") from error

        installed_sdk = root / "config" / "harness" / "extensions" / "ts-v3" / "1.0.0" / "sdk"
        installed_sdk.mkdir(parents=True, exist_ok=True)
        for name in ("index.js", "index.d.ts", "package.json"):
            shutil.copy2(SDK_INDEX.parent / name, installed_sdk / name)
        entry = root / "ts_entry.mjs"
        entry.write_text(SIDECAR_TEMPLATE.format(index_url=json.dumps((installed_sdk / "index.js").as_uri())))
        entry.chmod(0o755)
        manifest_path = root / "manifest.json"
        generated = run(
            "extension", "manifest",
            "--entry", str(entry), "--id", "ts-v3", "--version", "1.0.0",
            "--api-version", "3",
            "--capabilities", "tools,commands,hooks,registry,ui,events,runtime",
            "--commands", "ts-cmd",
            "--hooks", "input,before_tool_call,tool_call",
            "--out", str(manifest_path),
        )
        check("manifest CLI generates Node sidecar manifest", generated.returncode == 0,
              (generated.returncode, generated.stderr[-400:]))
        manifest = json.loads(manifest_path.read_text())
        check("manifest pins node entry hash and v3 fields",
              manifest["api_version"] == 3
              and manifest["entry_point"] == entry.name
              and manifest["sha256"] == hashlib.sha256(entry.read_bytes()).hexdigest()
              and [row["name"] for row in manifest["commands"]] == ["ts-cmd"]
              and [row["event"] for row in manifest["hooks"]] == ["input", "before_tool_call", "tool_call"],
              manifest)
        installed = run_json("extension", "install", str(manifest_path), str(entry), "--json")
        check("Node sidecar installs", any(item["manifest"]["id"] == "ts-v3" for item in installed.get("extensions", [])),
              installed)

        listed = run_json("extension", "call", "ts-v3", "tools", "list", "{}", "--json")
        descriptors = json.loads(listed["payload"])
        check("TypeScript SDK answers v3 tools/list",
              listed["ok"] is True and listed["version"] == 3 and listed["protocol"] == 3
              and [tool["name"] for tool in descriptors] == ["ts_echo"], listed)

        called = run_json(
            "extension", "call", "ts-v3", "tools", "call",
            json.dumps({"name": "ts_echo", "arguments": {"text": "hi"}}), "--json")
        result = json.loads(called["payload"])
        check("TypeScript SDK answers v3 tools/call with context callback",
              called["ok"] is True and called["version"] == 3
              and result["content"][0]["text"] == "ts:hi@ts-v3"
              and result["structuredContent"]["workspace"] == str(ws)
              and result["isError"] is False, called)

        command = run_json(
            "extension", "call", "ts-v3", "commands", "call",
            json.dumps({"name": "ts-cmd", "arguments": "abc"}), "--json")
        check("TypeScript SDK answers v3 commands/call",
              command["ok"] is True and command["version"] == 3
              and json.loads(command["payload"]) == {"action": "message", "text": "tscmd:abc"}, command)

        deny = run_json("extension", "hooks", "dispatch", "input",
                        json.dumps({"text": "deny"}), "--json")
        check("TypeScript SDK hook deny is enforced",
              deny["decision"] == "deny" and deny["message"] == "denied by ts sdk"
              and deny["denied_by"] == "ts-v3", deny)
        modify = run_json("extension", "hooks", "dispatch", "input",
                          json.dumps({"text": "hookmod"}), "--json")
        check("TypeScript SDK hook modify returns canonical payload",
              modify["decision"] == "modify"
              and json.loads(modify["payload"]) == {"text": "hooked by ts"}, modify)
        allow = run_json("extension", "hooks", "dispatch", "input",
                         json.dumps({"text": "plain"}), "--json")
        check("TypeScript SDK hook allow passes through", allow["decision"] == "allow", allow)

        tool_event = {"workspace": str(ws), "tool": "ts_echo", "arguments": {"text": "hookmod"}, "callId": "c1"}
        tool_modify = run_json("extension", "hooks", "dispatch", "before_tool_call",
                               json.dumps(tool_event), "--json")
        tool_payload = json.loads(tool_modify["payload"])
        check("TypeScript SDK tool_call alias handles before_tool_call modify",
              tool_modify["decision"] == "modify"
              and tool_payload["arguments"] == {"text": "ts-modified"}
              and tool_payload["tool"] == "ts_echo", tool_modify)
        tool_deny = run_json(
            "extension", "hooks", "dispatch", "before_tool_call",
            json.dumps({**tool_event, "arguments": {"text": "deny"}}), "--json")
        check("TypeScript SDK tool_call alias handles before_tool_call deny",
              tool_deny["decision"] == "deny" and tool_deny["message"] == "tool denied by ts sdk", tool_deny)
        direct_tool_modify = run_json("extension", "hooks", "dispatch", "tool_call",
                                      json.dumps(tool_event), "--json")
        direct_tool_payload = json.loads(direct_tool_modify["payload"])
        check("TypeScript SDK tool_call event dispatches to before-tool handler",
              direct_tool_modify["decision"] == "modify"
              and direct_tool_payload["arguments"] == {"text": "ts-modified"}, direct_tool_modify)

        extras = run_json(
            "extension", "call", "ts-v3", "commands", "call",
            json.dumps({"name": "ts-extras", "arguments": "x"}), "--json")
        extras_payload = json.loads(extras["payload"])
        extras_result = json.loads(extras_payload["text"])
        check("TypeScript SDK extras command gets flag, emits event, settles pending namespace",
              extras["ok"] is True
              and extras_result["flag"] is True
              and extras_result["emitted"] is True
              and extras_result["localEvents"] == 1
              and extras_result["pending"]["status"] == "settled"
              and extras_result["pending"]["registered"] == ["ts_pending_tool"],
              extras)

        registry_path = root / "state/harness/extension-registry" / (
            hashlib.sha256(str(ws).encode()).hexdigest() + ".json")
        registry = json.loads(registry_path.read_text()) if registry_path.is_file() else {"entries": []}
        registry_entries = {(item["kind"], item["name"]): item for item in registry["entries"]}
        flag_entry = registry_entries.get(("flag", "ts_verbose"))
        check("TypeScript SDK registers flag and renderer descriptors",
              flag_entry is not None
              and flag_entry["extension"] == "ts-v3"
              and json.loads(flag_entry["payload"]) == {
                  "description": "TypeScript verbose flag", "type": "boolean", "default": True,
              }
              and ("renderer", "ts_card") in registry_entries
              and ("renderer", "ts_md") in registry_entries,
              sorted(registry_entries))
        check("TypeScript SDK pending namespace unregisters after tool registration",
              ("tool", "ts_pending_tool") in registry_entries
              and ("pending_namespace", "ts.pending") not in registry_entries,
              sorted(registry_entries))

        transform = run_json(
            "extension", "call", "ts-v3", "ui", "transform",
            json.dumps({"target": "markdown", "name": "ts_md", "text": "hello"}), "--json")
        check("TypeScript SDK ui transform callback returns text",
              transform["ok"] is True
              and json.loads(transform["payload"]) == {"text": "ts-md:hello"}, transform)
        entry_render = run_json(
            "extension", "call", "ts-v3", "ui", "render",
            json.dumps({
                "target": "entry", "name": "ts_card", "title": "T",
                "kind": "notification", "text": "body",
            }), "--json")
        entry_doc = json.loads(entry_render["payload"])
        check("TypeScript SDK entry renderer callback returns a document",
              entry_render["ok"] is True
              and entry_doc["id"] == "ts-entry"
              and entry_doc["title"] == "T"
              and entry_doc["text"] == "ts-entry:body", entry_render)

        renderer_prefetch = run_json("extension", "ui", "render", "ts-v3", "renderer", "--json")
        check("TypeScript SDK ui/render prefetch returns registered static renderer descriptor",
              renderer_prefetch["kind"] == "renderer"
              and renderer_prefetch["id"] == "ts-note"
              and renderer_prefetch["title"] == "TS note"
              and renderer_prefetch["text"] == "ts static note"
              and renderer_prefetch["renderer"]["target"] == "message"
              and renderer_prefetch["renderer"]["name"] == "ts_note"
              and renderer_prefetch["renderer"]["capability"] == "ui"
              and renderer_prefetch["renderer"]["operation"] == "render"
              and renderer_prefetch["renderer"]["extension"] == "ts-v3",
              renderer_prefetch)

        hinted_prefetch = run_json(
            "extension", "ui", "render", "ts-v3", "renderer",
            "--target", "message", "--name", "ts_note", "--json")
        check("TypeScript SDK ui/render prefetch honors host row hints",
              hinted_prefetch["kind"] == "renderer"
              and hinted_prefetch["id"] == "ts-note"
              and hinted_prefetch["text"] == "ts static note"
              and hinted_prefetch["renderer"]["target"] == "message"
              and hinted_prefetch["renderer"]["name"] == "ts_note"
              and hinted_prefetch["renderer"]["extension"] == "ts-v3",
              hinted_prefetch)

        tick = run_json(
            "extension", "call", "ts-v3", "runtime", "tick",
            json.dumps({
                "nowMs": 1, "intervalMs": 100,
                "events": [{"seq": 1, "extension": "other", "topic": "ts.topic", "data": {"value": "tick"}}],
            }), "--json")
        tick_payload = json.loads(tick["payload"])
        check("TypeScript SDK runtime tick dispatches events before tick handlers",
              tick["ok"] is True and tick_payload.get("ok") is True
              and tick_payload.get("events") == ["tick"], tick_payload)

    print(f"ok: {len(CHECKS)} TypeScript SDK integration checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
