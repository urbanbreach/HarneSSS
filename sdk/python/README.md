# HarneSSS extension SDK (Python 3)

Dependency-free, standard-library-only SDK for HarneSSS extension sidecars. It
implements the `HNS1` framed stdio transport and protocol v3 host callbacks so
a Python extension can be installed like any other sidecar. It mirrors
`sdk/typescript/` and requires Python 3.8+.

## Importing

Either add `sdk/python` to `sys.path` and import the module:

```python
import sys
sys.path.insert(0, "/path/to/HarneSSS/sdk/python")
from harness_ext import define_extension, serve
```

Or, with the repository root on `sys.path`, import the package:

```python
from sdk.python import define_extension, serve
```

A sidecar entry must be an executable file with a `#!/usr/bin/env python3`
shebang. The host launches sidecars with a scrubbed environment whose `PATH` is
`/usr/bin:/bin`, so `/usr/bin/python3` must exist.

## Framing

Each message is a 20-byte header followed by a UTF-8 JSON payload:

- bytes `0..4`: magic `HNS1`
- byte `4`: frame version `1`
- bytes `5..8`: reserved zeros
- bytes `8..16`: payload length as little-endian `u64`
- bytes `16..20`: CRC32C of the payload as little-endian `u32`

```python
from harness_ext import encode_frame, decode_frame, FrameDecoder, crc32c

frame = encode_frame({"version": 1, "id": 0, "capability": "", "operation": "hello", "payload": ""})
decoded = decode_frame(frame)  # DecodedFrame(payload=..., consumed=...), or None if incomplete
decoder = FrameDecoder()
decoder.push(chunk)            # returns one complete payload at a time via decoder.next()
```

## Defining an extension

Either declarative:

```python
#!/usr/bin/env python3
import json
import sys
sys.path.insert(0, "/path/to/HarneSSS/sdk/python")

from harness_ext import define_extension, serve

extension = define_extension({
    "extensionId": "demo-ext",
    "capabilities": ["tools", "commands", "hooks", "providers", "mcp", "ui", "runtime", "action", "registry"],
    "hooks": {
        "input": lambda payload, ctx, meta=None: (
            {"action": "deny", "reason": "denied"}
            if payload.get("text") == "deny"
            else {"action": "allow"}
        ),
        "before_tool_call": lambda payload, ctx, meta=None: (
            {"action": "deny", "reason": "denied"}
            if payload.get("arguments", {}).get("text") == "deny"
            else {"action": "allow"}
        ),
        "after_tool_call": lambda payload, ctx, meta=None: {"action": "allow"},
        "model_response": lambda payload, ctx, meta=None: {"action": "allow"},
    },
    "tools": [
        {
            "name": "echo_text",
            "description": "Echo text",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "execute": lambda args, ctx, meta=None: {
                "content": [{"type": "text", "text": "echo:" + args["text"]}],
                "isError": False,
            },
        },
    ],
    "commands": [
        {
            "name": "echo",
            "description": "Echo arguments as a message",
            "argument_hint": "[text]",
            "handler": lambda args, ctx, meta=None: {"action": "message", "text": args},
        },
    ],
    "providers": [
        {
            "id": "extprov",
            "api": "openai-completions",
            "baseUrl": "http://127.0.0.1:9191/v1",
            "models": [{"id": "ext-chat", "name": "Ext Chat", "contextWindow": 32000, "maxTokens": 4096}],
        },
    ],
    "mcpServers": [
        {"name": "ext_server", "transport": "http", "url": "http://127.0.0.1:9192/mcp", "exposure": "direct"},
    ],
    "renderers": [
        {
            "kind": "renderer",
            "render": lambda payload, ctx, meta=None: {
                "version": 1,
                "kind": "renderer",
                "id": "rend1",
                "renderer": {"target": "tool", "name": "echo_text", "capability": "ui", "operation": "render"},
                "children": [{"kind": "text", "id": "line1", "text": "rendered tool"}],
            },
        },
    ],
    "onTick": lambda payload, ctx, meta=None: {"ok": True},
})

serve(extension)
```

Or imperatively with a setup callback receiving the extension API:

```python
from harness_ext import define_extension, serve

def setup(api):
    api.on("input", lambda payload, ctx, meta=None: {"action": "allow"})

    def echo(args, ctx, meta=None):
        info = ctx.get_context()          # {"cwd", "workspace", "extension", ...}
        ctx.ui.notify("echoing", "info")
        return {
            "content": [{"type": "text", "text": f"echo:{args['text']}@{info['workspace']}"}],
            "isError": False,
        }

    api.register_tool({
        "name": "echo_text",
        "description": "Echo text through protocol v3",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
        "execute": echo,
    })
    api.register_command("echo", lambda args, ctx, meta=None: {"action": "prompt", "text": args})

extension = define_extension(setup)
serve(extension)
```

Handlers receive `(payload, ctx, meta)`; shorter signatures such as
`(payload, ctx)` or `(payload)` are accepted. Sync and async handler functions
are supported. `serve(api)` accepts the object returned by `define_extension`
(or a raw declarative mapping / setup callback).

## Protocol v3

The sidecar answers `hello` with protocol `3` while keeping the v1 hello
envelope (`version: 1`, `payload` = JSON capability array, `protocol: 3`).
Requests are answered with the version of the incoming request; new hosts
negotiate `3`. Protocol messages carry a payload bounded by
`MAX_MESSAGE_BYTES` (1 MiB), separate from the 64 MiB frame encoder limit;
oversized outgoing responses become structured errors, while oversized
callbacks raise `FrameError` and oversized notifications/streams are dropped
before any frame is written.

Supported capability operations:

| capability | operations |
|---|---|
| `tools` | `list`, `call` |
| `commands` | `list`, `call` |
| `hooks` | `input`, `before-tool`, `after-tool`, `user-shell`, `user-bash`, `model-response`, etc. (handlers match the host's wire operations: `tool_call`/`before_tool_call` → `before-tool`, `after_tool_call` → `after-tool`, `user_bash` → `user-bash`, `user_shell` → `user-shell`, other canonical events replace `_` with `-`) |
| `providers` | `models` |
| `mcp` | `servers` |
| `ui` | `render`, `transform` |
| `runtime` | `tick` (also dispatches inter-extension `events`) |

Tools return a string or a tool-result envelope; commands return a string or
`{"action": "prompt" | "message", "text": ...}`; hooks return
`{"action": "allow" | "modify" | "deny", ...}`.

## Context

Every handler receives a context object:

- `ctx.cwd`, `ctx.workspace`, `ctx.extensionId` (also `extension_id`)
- `ctx.getContext()` — v3 host callback returning the full host context
- `ctx.ui.select(title, options)`, `ctx.ui.confirm(title, message)`,
  `ctx.ui.input(title, placeholder)`, `ctx.ui.editor(title, prefill)` — wait for
  the host's `callback_response` and return the parsed result
- `ctx.ui.notify(message, type)`, `ctx.ui.setStatus(key, text)`,
  `ctx.ui.setWidget(key, lines)` (also `setHeader`, `setFooter`, `setTitle`,
  `setEditorText`, `pasteToEditor`) — fire-and-forget v3 notifications
- `ctx.action.session.compact()/new()/switch()/fork()/navigateTree()/rename()/label()/appendEntry()/appendUsage()/abort()/reload()`,
  `ctx.action.model.set()`, `ctx.action.thinking.set()`,
  `ctx.action.tools.setActive()`, `ctx.action.tools.execute()`,
  `ctx.action.process.exec()` — enqueue a host action via an `action` callback
  and resolve with `{"status": "queued", "id": ...}`; `ctx.action.settings.get()`
  is the read-only immediate context read
- `ctx.registerTool/Command/Provider/McpServer/Renderer/Shortcut(...)` and
  `unregister*` helpers (snake_case and camelCase aliases, or
  `ctx.registry.register(kind, name_or_definition)` / `ctx.registry.unregister`)
  — dynamic registry callbacks to the host (`registry` capability)

All callback helpers are synchronous: they write the callback frame and block
until the matching `callback_response` arrives, matching the host's serialized
per-sidecar protocol. Dictionary/list/string callback results are also
awaitable, so async handlers may write either `ctx.get_context()` or
`await ctx.get_context()`. An extension manifest must declare `action` and/or
`registry` for those callbacks to be authorized; otherwise the host answers
with a callback error while keeping the sidecar alive. Dynamic registry
definitions are normalized to the same host-valid shapes as the TypeScript SDK
(identity fields are carried only at the callback top level).

## Extras

These helpers mirror the TypeScript SDK and use the same bounded wire payloads.

### Flags

```python
extension = define_extension({
    "flags": [
        {"name": "verbose", "description": "Verbose output", "type": "boolean", "default": False},
        {"name": "mode", "description": "Mode", "type": "string", "default": "fast"},
    ],
})
```

Declarative `flags` accepts a list or map; `api.register_flag(name, definition)`
(also `registerFlag`) stores the local default and registers registry entry
`kind: "flag"` with `{"description", "type", "default"}`.
`ctx.get_flag(name)` calls host callback `context`/`flag` with `{"name": name}`
(host answer `{"name", "value"}`) and falls back to the local default on host
error; `ctx.get_all_flags()` returns a dict of every registered value. The
manifest must declare `registry` for registration.

### Inter-extension events

```python
def setup(api):
    api.events.on("build.finished", lambda data, ctx, meta=None: print(meta["topic"], data))

    def tool(args, ctx, meta=None):
        delivered = ctx.events.emit("build.finished", {"ok": True})
        return {"action": "message", "text": str(delivered)}
```

Local handlers run synchronously with `(data, ctx, {"topic": topic})`. `emit`
then calls host callback `events`/`emit` with `{"topic", "data"}` and returns
whether the host accepted it (local-only emits return `True`). During
`runtime` `tick` requests, the SDK dispatches the payload's `events` array
before `tick` handlers, calls host callback `events`/`poll` with
`{"after": cursor}`, advances the stored cursor from the answer, and dispatches
returned events before tick handlers. Event handlers auto-add `events` and
`runtime` capabilities; the manifest must declare `events`.

### UI helpers, markdown, and renderers

```python
extension.register_entry_renderer("summary", lambda payload, ctx, meta=None: {"text": payload["text"]})
extension.register_message_renderer("card", {"version": 1, "kind": "widget", "id": "card1", "children": []})
extension.register_markdown_transformer(lambda text, ctx=None, meta=None: text.upper(), {"name": "md"})
extension.register_component("panel", lambda payload, ctx=None, meta=None: {"kind": "component", "children": []})

# in a handler:
canvas = ctx.ui.canvas(["row1", "row2"], {"id": "cv"})
component = ctx.ui.component({"id": "c1", "text": "hello", "children": [canvas]})
```

Entry/message/component renderers accept a function or static document and
queue a host renderer descriptor `{"target", "capability": "ui", "operation": "render"}`.
Host `ui`/`render` requests dispatch by target and name; the handler receives
the payload and may return a UI document or `{"text": ...}` (wrapped into a
document). `register_markdown_transformer` (default name `"markdown"`) handles
host `ui`/`transform` requests by calling `transformer(text, ctx, payload)` and
returning `{"text": ...}`; unknown names and non-string results error and
output is bounded to 64 KiB. `ctx.ui.component(document_or_fn)` normalizes UI
documents to kind `"component"`; `ctx.ui.canvas(rows, options)` returns
`{"kind": "canvas", "text": "\\n".join(rows), ...}` bounded to printable UTF-8.
Canvas nodes are host-mediated bounded visuals; host validation rejects
control characters, tabs, and bidi overrides. Passing a component document to
`ctx.ui.set_widget(key, doc)` / `ctx.ui.set_header(doc)` /
`ctx.ui.set_footer(doc)` sends a `ui.setWidget`/`ui.setHeader`/`ui.setFooter`
notification with `{"document": ..., "widgetKey"?: ...}` so the host retitles
and places it; `ctx.ui.document(doc)` sends a `ui.document` notification as-is.

### Pending namespaces

```python
outcome = ctx.register_pending_namespace(
    {"name": "demo.tools", "description": "Demo tools"},
    lambda: [{"name": "late_tool", "description": "Late tool", "execute": lambda a, c, m=None: "ok"}],
)
# {"name", "description", "status": "settled"|"rejected", "registered": [...], "error"}
```

`register_pending_namespace(namespace, ready, options)` (also
`registerPendingNamespace`) registers registry entry `pending_namespace` with
`{"description"}`, resolves `ready` (callable, value, awaitable, or Future),
registers any returned list of tool definitions with `registry`/`tool`, and
unregisters the pending entry afterwards. Rejections are recorded on the
outcome without raising and still unregister the pending entry. Names are
bounded tokens (<= 64 chars), at most 64 tools are handled, and
`get_pending_namespaces()` returns the local status map. Declarative
`pendingNamespaces` (list or map) is supported; work queued during
`define_extension` flushes at the first dispatched host request (never before
the `hello` answer).

## Full extension API support

The Python SDK mirrors the TypeScript extension contract. `define_tool(...)` /
`defineTool(...)` and `register_tool(...)` accept metadata fields (`label`,
`promptSnippet`, `promptGuidelines`, `exposure`, `namespace`, `annotations`,
`outputSchema`, `executionMode`, `defaultActive`, `reachesTools`,
`constrainedSampling`, `idempotent`) and tool hooks `prepareArguments`,
`prepareLoadout`, `reachesTools`, `directCallError`. Tool execution accepts the
new signature `(tool_call_id, params, signal, on_update, ctx)` or the legacy
`(args, ctx, meta)`; `on_update` emits a `tools`/`update` callback. Results may
carry `content`, `structuredContent`, `details`, `usage`, `terminate`, and
`isError`. `register_tool_renderer(resolver)` resolves tool UI documents.

`ExtensionState` / `ExtensionContext` also expose `on()` unsubscribe handles,
`send_message`/`sendMessage`, `send_user_message`/`sendUserMessage`,
`append_entry`/`appendEntry`, `append_usage`/`appendUsage`,
`set_session_name`/`get_session_name`, `set_label`, duplicate-preserving
`register_command` with sync/async `getArgumentCompletions`, `get_commands`,
`register_shortcut`, `register_flag`/`get_flag`, `exec(command, args, options)`,
`get_active_tools`/`get_all_tools`/`set_active_tools`, `set_model`,
`get_thinking_level`/`set_thinking_level`, `register_provider` /
`unregister_provider` (models, auth, login, streaming, `refreshModels`,
`oauth`), `register_virtual_model` / `unregister_virtual_model`,
`register_mcp_server` / `unregister_mcp_server` / `get_mcp_servers`,
`get_settings`, and `reload`.

Context fields include `mode`, `has_ui`/`hasUI`, `cwd`, `is_project_trusted`,
`provider`, `model`, `thinking_level`, `scoped_models`, and a signal-like
`signal`; `session_manager` (`getCwd`..`buildSessionProjection`, `is_idle`,
`has_pending_messages`, `get_context_usage`, `get_system_prompt`,
`get_system_prompt_options`, `wait_for_idle`, `get_mcp_servers`) and
`model_registry` (`get_model`, `get_provider`, `get_provider_auth`,
`get_thinking_level`, `get_scoped_models`, `stream_simple`/`complete` with
error fallbacks) mirror host callbacks. Command helpers include
`new_session`, `fork`, `navigate_tree`, `switch_session`, `reload`, and
`wait_for_idle`; tool context adds `ctx.tools` and `ctx.execute_tool()`.

UI helpers cover dialog options (`timeout`/`timeout_ms`, `blocked_kind`/
`blockedKind`, `signal`), `getEditorText`, `getToolsExpanded`/`setToolsExpanded`,
`setWorkingMessage`/`setWorkingVisible`/`setWorkingIndicator`,
`setHiddenThinkingLabel`, `getAllThemes`/`getTheme`/`setTheme` (theme objects
with ANSI `fg`/`bg`/style helpers), `getEditorComponent`/`setEditorComponent`,
stacked `addAutocompleteProvider`, `custom` documents/factories, and
`onTerminalInput`/`terminal_input`. Incoming host requests dispatch tools
`list`/`call`/`prepare_arguments`/`prepare_loadout`/`reaches_tools`/
`direct_call_error`/`update`, commands `list`/`call`/`argument_completions`,
providers `models`/`auth`/`login`/`stream`, MCP `servers`/`register`/
`unregister`/`get`, UI `render`/`transform`/`autocomplete`/`applyCompletion`/
`shouldTriggerFileCompletion`/`terminal_input`/`custom`, and runtime
`tick`/`events`. Action helpers forward optional `wait_ms` (clamped to 30000)
and return `{status:"ok"|"error"|"timeout", id, result?, error?}` or
`{status:"queued", id}`.

## Self-test and integration

```sh
/usr/bin/python3 sdk/python/self-test.py
/usr/bin/python3 tests/python_sdk_integration.py ./harness
```

The self-test verifies CRC32C/framing vectors, malformed frame rejection, hook
aliases for all 53 canonical events, protocol message bounds, in-process
callback/notification framing, extras coverage for flags, inter-extension
events, markdown/entry renderers, `ui.canvas`/`ui.component`, pending
namespaces, and full API coverage (metadata tools, prepare hooks, providers,
autocomplete/terminal/custom UI, context managers, action wait_ms), plus a
child-process v3 extension simulation covering hello, tools, commands, hooks,
providers, MCP, UI render, runtime ticks, UI/context/action/registry callbacks,
and clean EOF shutdown. The integration
suite builds a sidecar importing `sdk/python`, generates and installs its
manifest through the CLI, and exercises tools/commands/hooks and extras over
`./harness`.

A copyable starter lives in `templates/python-plugin/`.
