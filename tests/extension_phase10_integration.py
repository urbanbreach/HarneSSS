#!/usr/bin/env python3
"""Phase 10 extension platform integration checks (tools, hooks, providers, MCP, UI)."""
import hashlib
import json
import stat
import sys
import tempfile
from pathlib import Path

from harness_support import clean_environment, require, run_process

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else "./harness").resolve()
ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests/fixtures/extension_v2_plugin.py"
CHECKS = []


def check(name, condition, detail=""):
    require(condition, f"{name}: {detail}")
    CHECKS.append(name)


with tempfile.TemporaryDirectory(prefix="harness-ext-phase10-") as td:
    root = Path(td)
    home = root / "home"
    config = root / "config"
    state = root / "state"
    data = root / "data"
    ws = root / "ws"
    for p in (home, config, state, data, ws):
        p.mkdir(parents=True)
    env = clean_environment(overrides={
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(config),
        "XDG_STATE_HOME": str(state),
        "XDG_DATA_HOME": str(data),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    })

    def run(*args, cwd=ws, extra_env=None, input_bytes=None, timeout=30):
        e = env.copy()
        if extra_env:
            e.update(extra_env)
        return run_process([BIN, *args], cwd=cwd, env=e, input=input_bytes, timeout=timeout)

    def run_json(*args, default=None, **kwargs):
        result = run(*args, **kwargs)
        return result, json.loads(result.stdout) if result.returncode == 0 else default

    entry = root / "v2ext"
    entry.write_bytes(FIXTURE.read_bytes())
    entry.chmod(0o755)
    events = ["session_start", "session_end", "input", "before_tool_call", "after_tool_call",
              "tool_result", "model_request", "model_response", "compaction", "branch_switch",
              "session_switch", "reload", "config", "user_shell"]
    manifest = {
        "id": "v2ext",
        "version": "1.0.0",
        "api_version": 2,
        "entry_point": "bin/v2ext",
        "capabilities": ["tools", "hooks", "providers", "mcp", "ui"],
        "permissions": [],
        "dependencies": [],
        "sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
        "config_schema": {"type": "object", "properties": {}},
        "hooks": [{"event": ev} for ev in events],
        "renderers": [{"target": "tool", "name": "echo_text"}],
    }
    mf = root / "manifest.json"
    mf.write_text(json.dumps(manifest))
    r = run("extension", "install", str(mf), str(entry), "--json")
    check("fixture extension installs", r.returncode == 0, (r.returncode, r.stderr))

    # ---- tools ---------------------------------------------------------
    r, tools = run_json("extension", "tools", "--json", default=[])
    names = {t["name"] for t in tools}
    check("tool catalog exposes namespaced plugin tools",
          r.returncode == 0 and {"ext__v2ext__echo_text", "ext__v2ext__image_tool", "ext__v2ext__error_tool"} <= names, tools)
    r, result = run_json("extension", "tool", "ext__v2ext__echo_text", '{"text":"hi"}', "--yes", "--json", default={})
    structured = json.loads(result.get("structured", "{}")) if result.get("structured") else {}
    check("tool call returns structured and text content",
          r.returncode == 0 and result.get("content") == "echo:hi" and structured.get("echo") == "hi" and not result.get("is_error", True), (r.returncode, result, r.stderr))
    r, result = run_json("extension", "tool", "ext__v2ext__image_tool", "{}", "--yes", "--json", default={})
    images = result.get("images", [])
    check("tool call returns validated image blocks",
          r.returncode == 0 and len(images) == 1 and images[0]["mimeType"] == "image/png" and images[0]["data"], result)
    r = run("extension", "tool", "ext__v2ext__error_tool", "{}", "--yes", "--json")
    result = json.loads(r.stdout) if r.stdout else {}
    check("error tool results keep isError semantics", r.returncode == 1 and result.get("is_error") is True and result.get("content", "").startswith("ERROR"), (r.returncode, r.stdout, r.stderr))
    r = run("extension", "tool", "ext__v2ext__echo_text", '{"text":"hi"}', "--json")
    check("tool call requires explicit approval", r.returncode == 3, (r.returncode, r.stderr))
    r = run("tool", "ext__v2ext__echo_text", '{"text":"hi"}', "--yes", "--json")
    check("direct tool route exposes extension tools", r.returncode == 0 and b"echo:hi" in r.stdout, (r.returncode, r.stdout, r.stderr))
    r, direct_image = run_json("tool", "ext__v2ext__image_tool", "{}", "--yes", "--json", default={})
    check("direct extension tool preserves structured images",
          r.returncode == 0 and len(direct_image.get("images", [])) == 1
          and direct_image["images"][0].get("mimeType") == "image/png", (r.returncode, r.stdout, r.stderr))
    r, schemas = run_json("tool", "list", "--json", default=[])
    check("model tool catalog includes extension tool schemas",
          r.returncode == 0 and any(item.get("name") == "ext__v2ext__echo_text" for item in schemas), (r.returncode, r.stdout[:300]))

    # ---- hooks ---------------------------------------------------------
    r, rows = run_json("extension", "hooks", "--json", default=[])
    check("hook rows expose canonical operations", r.returncode == 0 and len(rows) == len(events) and any(x["event"] == "before_tool_call" and x["operation"] == "before-tool" for x in rows), rows)
    r, outcome = run_json("extension", "hooks", "dispatch", "input", json.dumps({"text": "hookmod"}), "--json", default={})
    check("input hook modifies payload", r.returncode == 0 and outcome.get("decision") == "modify" and "hooked input" in outcome.get("payload", "") and outcome.get("applied") == 1, outcome)
    r, outcome = run_json("extension", "hooks", "dispatch", "input", json.dumps({"text": "deny"}), "--json", default={})
    check("input hook deny short-circuits", r.returncode == 0 and outcome.get("decision") == "deny" and outcome.get("message") == "input denied", outcome)
    before_payload = {"workspace": str(ws), "tool": "ext__v2ext__echo_text", "arguments": {"text": "hookmod"}, "callId": "call-1", "idempotencyKey": ""}
    r, outcome = run_json("extension", "hooks", "dispatch", "before_tool_call", json.dumps(before_payload), "--json", default={})
    check("before-tool hook modifies arguments", r.returncode == 0 and outcome.get("decision") == "modify" and "modifed" in outcome.get("payload", ""), outcome)
    before_payload["arguments"]["text"] = "deny"
    r, outcome = run_json("extension", "hooks", "dispatch", "before_tool_call", json.dumps(before_payload), "--json", default={})
    check("before-tool hook deny has a reason", r.returncode == 0 and outcome.get("decision") == "deny" and outcome.get("message") == "denied by hook", outcome)
    after_payload = {"workspace": str(ws), "tool": "ext__v2ext__echo_text", "arguments": {"text": "x"}, "result": {"content": "aftermod result", "uncertain": False, "isError": False}, "callId": "call-2", "idempotencyKey": ""}
    r, outcome = run_json("extension", "hooks", "dispatch", "after_tool_call", json.dumps(after_payload), "--json", default={})
    check("after-tool hook modifies result content", r.returncode == 0 and outcome.get("decision") == "modify" and "hooked:aftermod result" in outcome.get("payload", ""), outcome)
    r, outcome = run_json("extension", "hooks", "dispatch", "user_shell", json.dumps({"command": "ls", "cwd": str(ws)}), "--json", default={})
    check("lifecycle user-shell hook dispatches", r.returncode == 0 and outcome.get("decision") == "allow", outcome)
    r = run("tool", "ext__v2ext__echo_text", '{"text":"hookmod"}', "--yes", "--json")
    check("direct tool route applies before/after hooks", r.returncode == 0 and b"echo:modifed" in r.stdout, (r.returncode, r.stdout, r.stderr))
    r = run("tool", "ext__v2ext__echo_text", '{"text":"deny"}', "--yes", "--json")
    check("direct tool route denies via before hook", r.returncode != 0 and b"denied by hook" in r.stdout + r.stderr, (r.returncode, r.stdout, r.stderr))
    r = run("ask", "--fake", "--yes", "--no-session", "deny")
    check("agent loop input hook denies before provider turn",
          r.returncode == 1 and b"input denied" in r.stderr, (r.returncode, r.stdout, r.stderr))
    r = run("ask", "--fake", "--yes", "--no-session", "hookmod")
    check("agent loop input hook allows modified turn", r.returncode == 0, (r.returncode, r.stdout, r.stderr))

    # ---- providers -----------------------------------------------------
    r, registry = run_json("extension", "provider", "list", "--json", default={})
    check("extension provider catalogue lists providers and virtual models",
          r.returncode == 0 and any(p["id"] == "extprov" and p["virtual_count"] == 1 for p in registry.get("providers", []))
          and any(m["id"] == "ext-auto" and m["model_type"] == "virtual" for m in registry.get("models", [])), registry)
    r, auth = run_json("extension", "provider", "auth", "v2ext", "extprov", "--json", default={})
    check("extension auth flow exposes methods without secrets",
          r.returncode == 0 and auth.get("methods") == ["api_key", "oauth_pkce"] and auth.get("env") == ["EXTPROV_API_KEY"], auth)
    r = run("extension", "provider", "login", "v2ext", "extprov", "api_key", '{"api_key":"secret"}', "--json")
    check("provider login requires explicit approval", r.returncode == 3, (r.returncode, r.stderr))
    r, login = run_json("extension", "provider", "login", "v2ext", "extprov", "api_key", '{"api_key":"secret"}', "--yes", "--json", default={})
    header_path = Path(login.get("stored_header_path", ""))
    check("provider login stores private headers without echoing secrets",
          r.returncode == 0 and login.get("status") == "ok" and b"secret-token" not in r.stdout
          and header_path.is_file() and "secret-token" in header_path.read_text()
          and stat.S_IMODE(header_path.stat().st_mode) == 0o600, (r.returncode, login, r.stderr))
    r, device = run_json("extension", "provider", "login", "v2ext", "extprov", "device_code", "{}", "--yes", "--json", default={})
    check("provider device login returns validation metadata", r.returncode == 0 and device.get("status") == "device" and device.get("user_code") == "ABCD", device)
    r, stream = run_json("extension", "provider", "stream", "v2ext", "extprov", "ext-chat", '{"messages":[]}', "--yes", "--json", default={})
    check("provider streaming handler frames reconstruct native SSE payload",
          r.returncode == 0 and "ext " in stream.get("payload", "") and "hello" in stream.get("payload", "")
          and "[DONE]" in stream.get("payload", "") and stream.get("chunks") == 3, stream)
    r = run("extension", "provider", "stream", "v2ext", "extprov", "ext-chat", '{"messages":[]}', "--json")
    check("provider stream requires explicit approval", r.returncode == 3, (r.returncode, r.stderr))
    r = run("models", "--discover", "--yes")
    check("extension model catalog discovery succeeds", r.returncode == 0, (r.returncode, r.stdout, r.stderr))
    config_path = config / "harness" / "config.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps({"provider": "extprov", "model": "ext-chat"}))
    config_path.chmod(0o600)
    r = run("ask", "--yes", "--no-session", "hi")
    check("native turn reaches extension streaming provider",
          r.returncode == 0 and b"ext hello" in r.stdout, (r.returncode, r.stdout, r.stderr))

    # ---- MCP registrations and /mcp rows -------------------------------
    user_mcp = config / "harness/mcp.json"
    user_mcp.parent.mkdir(parents=True, exist_ok=True)
    user_mcp.write_text(json.dumps({"format_version": 1, "servers": [
        {"name": "ext_server", "transport": "http", "url": "http://127.0.0.1:9999/mcp", "enabled": False},
        {"name": "file_server", "transport": "stdio", "command": "/bin/true", "args": []},
    ]}))
    user_mcp.chmod(0o600)
    project_mcp = ws / ".harness/mcp.json"
    project_mcp.parent.mkdir(parents=True, exist_ok=True)
    project_mcp.write_text(json.dumps({"format_version": 1, "servers": [
        {"name": "file_server", "transport": "stdio", "command": "/bin/true", "args": ["project"], "enabled": True},
    ]}))
    r, mcp = run_json("extension", "mcp-rows", "--session", "s1", "--workspace", str(ws), "--json", "--yes", default={})
    by_name = {s["name"]: s for s in mcp.get("servers", [])}
    check("extension MCP list and dynamic register/unregister merge by session",
          r.returncode == 0 and "dyn_server" in by_name and "ext_server" in by_name and "keep_server" not in by_name
          and by_name["dyn_server"]["source"] == "extension:v2ext", mcp)
    check("file-configured MCP servers take precedence with attribution",
          by_name.get("ext_server", {}).get("enabled") is False and by_name.get("ext_server", {}).get("source") == "file:user"
          and by_name.get("file_server", {}).get("source") == "file:project", by_name)
    r = run("extension", "mcp-rows", "--session", "s1", "--workspace", str(ws), "--yes")
    lines = [line for line in r.stdout.decode().splitlines() if line]
    check("default MCP rows include source column", r.returncode == 0 and any(len(line.split("\t")) == 7 and line.endswith("extension:v2ext") for line in lines), lines)
    r = run("extension", "mcp-rows", "--session", "s1", "--workspace", str(ws), "--no-refresh", "--legacy", "--yes")
    lines = [line for line in r.stdout.decode().splitlines() if line]
    check("legacy six-column MCP rows remain available", r.returncode == 0 and all(len(line.split("\t")) == 6 for line in lines), lines)
    declaration_text = json.dumps({"name": "manual_server", "transport": "stdio", "command": "/bin/echo", "args": ["manual"]})
    r = run("extension", "mcp-register", "v2ext", declaration_text, "--session", "s1")
    check("explicit session MCP registration succeeds", r.returncode == 0, (r.returncode, r.stderr))
    r, mcp = run_json("extension", "mcp-rows", "--session", "s1", "--workspace", str(ws), "--no-refresh", "--json", default={})
    check("explicit registration appears in rows", "manual_server" in {s["name"] for s in mcp.get("servers", [])}, mcp)
    r = run("extension", "mcp-unregister", "v2ext", "manual_server", "--session", "s1")
    check("explicit session MCP unregistration succeeds", r.returncode == 0, (r.returncode, r.stderr))
    r, mcp = run_json("extension", "mcp-rows", "--session", "s1", "--workspace", str(ws), "--no-refresh", "--json", default={})
    check("unregistered server disappears from rows", "manual_server" not in {s["name"] for s in mcp.get("servers", [])}, mcp)

    # ---- UI components -------------------------------------------------
    r, descriptors = run_json("extension", "ui", "descriptors", "--json", default={})
    check("renderer descriptors come from trusted manifests",
          r.returncode == 0 and descriptors.get("renderers") and descriptors["renderers"][0]["extension"] == "v2ext"
          and descriptors["renderers"][0]["target"] == "tool" and descriptors["renderers"][0]["name"] == "echo_text"
          and descriptors["renderers"][0]["active"] is True, descriptors)
    r, dialog = run_json("extension", "ui", "render", "v2ext", "dialog", "--json", default={})
    check("host renders validated dialog component document",
          r.returncode == 0 and dialog.get("version") == 1 and dialog.get("kind") == "dialog"
          and dialog.get("title") == "Confirm" and len(dialog.get("children", [])) == 2, dialog)
    doc_path = root / "dialog.json"
    doc_path.write_text(r.stdout.decode())
    r = run("extension", "ui", "validate", str(doc_path), "--json")
    check("document validation round trips", r.returncode == 0 and json.loads(r.stdout) == dialog, (r.returncode, r.stderr))
    bad_path = root / "unsafe.json"
    bad_path.write_text(json.dumps({"version": 1, "kind": "notification", "id": "n1", "text": "bad\u001b[31m"}))
    r = run("extension", "ui", "validate", str(bad_path), "--json")
    check("unsafe document validation fails closed", r.returncode == 1, (r.returncode, r.stderr))
    r = run("extension", "ui", "render", "v2ext", "editor", "--json")
    check("host rejects unsafe terminal control characters", r.returncode == 1 and b"invalid" in r.stderr, (r.returncode, r.stdout, r.stderr))
    r, renderer = run_json("extension", "ui", "render", "v2ext", "renderer", "--json", default={})
    check("custom tool renderer descriptor is host-validated",
          r.returncode == 0 and renderer.get("renderer", {}).get("target") == "tool" and renderer.get("renderer", {}).get("name") == "echo_text", renderer)

print(f"ok: {len(CHECKS)} extension phase 10 integration checks")
