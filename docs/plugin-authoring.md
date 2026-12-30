# Plugin authoring

Plugins (extensions) are separate sidecars installed under
`$XDG_CONFIG_HOME/harness/extensions/<id>/<version>/`. They speak a versioned
`HNS1` frame protocol over stdin/stdout with the manager-side resident host.
Installed plugins are **trusted user executables**, not sandboxed; see
[permissions.md](permissions.md) for the enforced vs declarative boundary.

Three copyable API version 3 starters live under `templates/`, all runnable as
shipped with real pinned SHA-256 manifests:

- `templates/blood-plugin/`: buildable `harness.plugin_template.main`
  (`main.blood`, `package.blood`, prebuilt `bin/template-plugin`, manifest,
  README). It uses `harness.extension.serve_main_v3` and the lightweight
  `harness.sdk.ext` (`sdk/ext/`) helpers for tool descriptors, result
  envelopes, and command results. For stateful handlers and v3 host callbacks,
  use `harness.extension.Session.start_v3` with
  `Session.action`/`Session.register` from `extension/session.blood`.
- `templates/ts-plugin/`: self-contained, dependency-free Node ESM starter
  (`index.mjs`, `package.json`, manifest, README) with inline HNS1 framing and
  no SDK import. The optional `sdk/typescript/index.js`
  (`@harness/extension-sdk`) package remains available for larger extensions.
- `templates/python-plugin/`: self-contained, dependency-free Python 3 starter
  (`index.py`, manifest, README) with inline HNS1 framing and no SDK import.
  `harness extension init --language python` scaffolds an equivalent starter.

Official Blood examples live in `plugin/echo/`, `plugin/tool_echo/`,
`plugin/command_echo/`, and `plugin/web_search/`. The main `harness.sdk` package
also builds and validates manifests, framed requests/responses, command/UI
descriptors, and conformance fixtures.

## Package layout and build

```text
plugin/echo/
  package.blood        # Package { name: "harness.plugin_echo", entry: "harness.plugin_echo.main" }
  main.blood           # protocol loop; runs with provide { std.sys.Host }
```

Build the entry exactly as installed:

```sh
blood build --lto full --opt z harness.plugin_echo.main -o echo-entry
```

The manifest's `sha256` must be the lowercase hex SHA-256 of the exact entry
binary bytes. Generate/refresh it with the authoring CLI:

```sh
harness extension manifest --entry echo-entry --id echo --api-version 3 \
  --capabilities echo --out manifest.json
# or: sha256sum echo-entry
```

The entry is later read from a no-follow descriptor, re-hashed with external
`/usr/bin/sha256sum`, and executed through `/proc/self/fd/N` while that
descriptor is held. Do not rely on pathname replacement or self-modification.

## Manifest (API versions 1-3)

`manifest.json` is a strict JSON object (`deny_unknown_fields`, max 64 KiB).
API version 2 adds tools/commands/shortcuts/hooks/providers/MCP/UI; API version
3 adds `action`/`registry` callbacks, dynamic registry kinds, rich UI documents,
the TypeScript SDK, and the `init`/`manifest`/`dev` authoring CLI.

```json
{
  "id": "echo",
  "version": "1.0.0",
  "api_version": 3,
  "entry_point": "bin/echo",
  "capabilities": ["tools", "commands", "hooks", "action", "registry"],
  "permissions": [],
  "dependencies": [],
  "sha256": "<64 lowercase hex chars for the exact entry bytes>",
  "config_schema": {"type": "object", "properties": {}},
  "commands": [
    {"name": "echo", "description": "Echo an argument", "argument_hint": "[text]", "completions": ["alpha", "beta"]}
  ],
  "shortcuts": [
    {"chord": "alt+e", "command": "echo"},
    {"chord": "ctrl+alt+r", "action": "reload"}
  ],
  "hooks": [
    {"event": "input"},
    {"event": "before_tool_call"}
  ],
  "renderers": [
    {"target": "tool", "name": "echo_text", "capability": "ui", "operation": "render"}
  ]
}
```

- `id`, `version`: `[a-z0-9._-]`, 1-64 chars, not `.`/`..`; `api_version` is
  `1`, `2`, or `3` (features are gated: commands/shortcuts require v2+, and
  dynamic command/shortcut/renderer registry rows require v3).
- `entry_point`: relative path only; no leading `/`, backslash, NUL, empty,
  `.` or `..` components; <=256 chars. Installed under the immutable version
  directory and executed from the verified descriptor.
- `capabilities`: 1-64 tokens (`[a-z0-9._-]`, <=64 chars, unique; encoded via
  `harness.extension.encode_capabilities`). Declare every capability the
  sidecar advertises and calls: `tools`, `commands`, `hooks`, `providers`,
  `mcp`, `ui`, `runtime`, `events`, `action`, `registry`, `web-search`,
  `echo`/custom. `events` authorizes v3 inter-extension `emit`/`poll`
  callbacks.
- `permissions`: allowlist `fs.read`, `fs.write`, `process`, `network`; no
  duplicates. `network` (and any `web-search` capability) requires explicit
  `--yes` approval before spawn; fs/process permissions are declarative.
- `dependencies`: `id@version` pins; no self-dependency, duplicates, or empty
  parts. Enabled dependents protect updates/disable/remove.
- `sha256`: exactly 64 lowercase hex; verified at install/update/doctor and
  every call.
- `config_schema`: strict JSON object schema. Required shape:
  `{"type":"object","properties":{...}}` (at most 64 properties), optional
  `required` list, optional `additionalProperties: false`; no other root/
  property keys are accepted. Property types are `string` (optional
  `minLength`/`maxLength` up to 4096), `integer` (optional `minimum`/`maximum`),
  and `boolean`; properties may declare a bounded `enum` of matching scalar
  values and a printable `description` (<=256 chars). Unknown/duplicate
  properties, fractional bounds, invalid names, and schemas containing
  credential markers (`default`, `token`, `api_key`, `secret`, `password` in
  lowercased encoded text) are rejected.
- `commands` (optional, API v2+ + `commands` capability): up to 64 static
  slash-command descriptors `{name, description, argument_hint, completions}`.
  Names use the prompt-ID alphabet; descriptions are <=4096 printable bytes,
  hints <=256, completions <=64 unique values of <=256 bytes. Dynamic commands
  may also be registered at runtime via the `registry` callback (v3).
- `shortcuts` (optional, API v2+ + `commands` capability): up to 32 entries;
  exactly one of `command` or `action`. Canonical lowercase chords, reserved
  built-in chords/commands rejected; conflict detection runs at install/update/
  enable and rows report deterministic conflicts.
- `hooks` (optional, API v2+, require the referenced capability): up to 32
  `{event, capability?, operation?}` declarations. Events must be one of the 53
  canonical names in `extension/hooks.blood`. If `hooks` is omitted and the
  `hooks` capability is declared, the extension participates dynamically for
  all canonical events via normalized operations (`before_tool_call` ->
  `before-tool`).
- `renderers` (optional, API v2+ + `ui` capability): up to 32
  `{target: "tool"|"message"|"entry"|"markdown"|"component", name,
  capability?: "ui", operation?: "render"}` descriptors (markdown transformers
  use operation `transform`). Dynamic renderer rows can also be registered via
  `registry` (v3).

Plugin values are stored at `$XDG_CONFIG_HOME/harness/extension-config/<id>.json`
(private directory mode 0700, file mode 0600, atomic writes). Strings must be
printable and <=4096 bytes; unknown/duplicate keys, wrong types, out-of-range
values, symlinks, and wrong modes fail closed. Use the settings panel or CLI:

```sh
harness extension config ID                 # render key=value fields
harness extension config ID --schema [--json]
harness extension config ID KEY=VALUE ...   # validate + write (required fields enforced)
harness extension config ID --json
harness extension config ID --reset
```

Project-origin plugins require explicit trust (`--project --trust-project` or
`harness install --trust-project` with a trusted catalog/plan). Untrusted
projects are reported and never executed.

## Framed protocol and v3 negotiation

Frames use the `harness.frame` format (`frame/frame.blood`): 20-byte header +
payload.

| Field | Bytes | Value |
|---|---|---|
| Magic | 4 | `HNS1` |
| Version | 1 | `1` |
| Reserved | 3 | `0,0,0` |
| Payload length | 8 | little-endian `u64`, <= 1 MiB extension payload |
| CRC32C | 4 | little-endian `u32` over payload (accident detection, not authenticity) |
| Payload | N | UTF-8 JSON object |

The hello envelope stays v1-compatible while the response advertises the
negotiated protocol: `{"version":1,"id":0,"ok":true,"payload":"[\"tools\",...]",
"error":"","protocol":3}`. Subsequent requests/responses use the negotiated
version (`version: 3`, `protocol: 3` for v3). v1 sidecars omit `protocol` and
never see v2/v3 control frames; v2 adds `callback`, `callback_response`,
`notification`, `stream`, and `cancel` frames; v3 adds the `action` and
`registry` callback capabilities plus rich UI and registry kinds on top of the
same v2 control-frame shapes.

- Handshake: `{"version":1,"id":0,"capability":"","operation":"hello","payload":""}`.
  Response payload is a JSON array of capability tokens.
- Call: `id > 0`, nonempty capability and operation tokens (`operation`
  `[a-z0-9._-]` <=64 chars); payload is an arbitrary string <=1 MiB.
- Response: `{"version":<3>,"id":<same>,"ok":true|false,"payload":"<string>",
  "error":"<string>","protocol":<3>}`; successful responses have empty
  `error`; errors have empty `payload` and nonempty `error` (<=4096 bytes).
- Control frames (v2/v3): sidecar callbacks/notifications/streams and host
  callback responses/cancels. Callbacks per call <=64; stream chunks <=4096;
  notification topics and callback operations are bounded tokens.

Blood helpers: `harness.extension.serve_v3` / `serve_main_v3` (stateless v3) or
`harness.extension.Session.start_v3` (stateful). `Session.next_message` reads
requests (including `runtime`/`tick`), `ok`/`error` reply, `notify` emits UI
notifications, `call_host`/`action`/`registry` wait for host callback
responses, and `Session.register`/`unregister` build v3 registry frames.
`serve`/`serve_main`/`Session.start` remain v1/v2-compatible.

## Tool-provider protocol (API version 2+)

A plugin that declares the `tools` capability answers two operations:

- `operation: "list"`, payload `{}` or empty: payload is a JSON array of tool
  descriptors `{"name": "...", "description": "...", "parameters": <JSON Schema>}`
  plus optional metadata: `idempotent`, `annotations` (`readOnlyHint`,
  `destructiveHint`, `idempotentHint`, `openWorldHint`), `namespace` (string or
  `{name, aliases?, description?, instructions?}`), `label`, `promptSnippet`,
  `promptGuidelines`, `exposure` (`direct`, `model-only`, `codemode`,
  `deferred`, `hidden`), `outputSchema`, `executionMode` (`parallel` or
  `sequential`), `defaultActive`, `reachesTools` (`"all"` or names), and
  `constrainedSampling`. Descriptors are strict and bounded.
- `operation: "call"`, payload `{"name": "<tool>", "arguments": {<object>}}`:
  payload is a result envelope
  `{"content": [{"type": "text", "text": "..."} | {"type": "image", "data": "...", "mimeType": "..."}], "structuredContent"?: {...}, "details"?: {...}, "usage"?: {...}, "terminate"?: bool, "isError": false}`
  or a remote error. Before `call`, API v3+ sidecars may receive
  `tools`/`prepare_arguments` `{tool, arguments}` and return
  `{arguments: {...}}` to transform the arguments (5-second timeout; failures
  fall back to the original arguments).

`plugin/tool_echo/` is a minimal working Blood example:

```sh
blood build --lto full --opt z harness.plugin_tools.main -o harness-tool-echo
harness extension install manifest.json harness-tool-echo --json
harness extension call tool-echo tools list '{}' --json
harness extension call tool-echo tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
```

Extension tools are exposed to models as `ext__<extension>__<tool>` (a tool
named after a built-in tool overrides that built-in when active and non-hidden;
collisions fall back to `ext__` names or suffixes). They route through the
shared permission/capability path and are visible in `harness extension tools
--json` / `harness tool list --json` with the full metadata catalog. API v3
extensions may also register dynamic tools via the `registry` callback with
the same strict descriptor metadata. `defaultActive` defaults to true for
`direct`/`model-only` and false otherwise; `defaultActive: false` keeps a tool
out of model exposure until activated. Sidecars also answer `tools` operations
`update`, `prepare_loadout`, `reaches_tools`, and `direct_call_error` through
the SDK/Session helpers:

```sh
harness extension tools --json                  # active registered/exposed tools
harness extension tools --all --json            # include inactive registered tools
harness extension tools activate EXT TOOL --json
harness extension tools deactivate EXT TOOL --json
harness extension tools set-active EXT TOOL true --json
harness extension tool ext__EXT__TOOL '{"value":"x"}' --yes --json
```

Activation overrides persist per workspace in
`$XDG_STATE_HOME/harness/extension-registry/<sha256(workspace)>.tools.json`
(or under `$HARNESS_AGENT_DIR/extension-registry`).

## Command-provider protocol (API version 2+)

An API v2+ manifest declares static command metadata in `commands` and the
`commands` capability. The sidecar answers `commands` `call` requests with
payload `{"name": "<command>", "arguments": "<raw argument text>"}` and returns
exactly `{"action": "prompt"|"message", "text": "<injected text>"}` or a remote
error. Argument text is bounded to 65536 bytes with no NUL; injected text must
be non-empty and bounded the same way. The host validates exact object keys and
action before injecting; static metadata is read from the manifest, so
completion does not spawn the plugin. `plugin/command_echo/` is the reference
fixture and `harness.sdk.ext.command_descriptor_with_completions`,
`command_call_payload`, `command_prompt_result`, and `command_message_result`
build the manifest/call/result shapes.

Runtime v3 command rows can be registered with the `registry` callback
(`kind: "command"`, definition `{description, argument_hint?, completions?}`);
they merge with manifest commands and require the `commands` capability.

## Hooks (API version 2+)

Hook events cover 53 canonical lifecycle/agent events (see
[extensions.md](extensions.md#hooks-events-mutation-and-deny-semantics)).
Depending on the event, hooks return:

- `{"action":"allow"}`
- `{"action":"deny","reason":"..."}` (or `message`) on deniable events
- `{"action":"modify","payload":"<full replacement payload>"}` or the direct
  shorthand shapes on modifiable events: `{arguments|input}` for
  before-tool, `{content, uncertain, isError, details, structuredContent,
  usage}` partial patches for after-tool/tool_result, `{delta, content}` for
  message_update, `{text, images}` for input, `{messages, system_prompt}` for
  context/context_with_system, `{message}` for message_end, `{entries,
  continue}` for turn_end/agent_before_settle, `{cancel,
  skipConversationRestore, label}` for session-before switch/fork/tree,
  `{trusted, remember, reason}` for project_trust, `{skillPaths, promptPaths,
  themePaths}` for resources_discover, `{action/warm/warmCost/missCost/
  continuationProbability}` for cache_warming_decision, `{model,
  previousModel, source, thinking_level}` / `{level, previousLevel}` for
  model/thinking selection, `{operations|result}` for user_bash, `{message,
  systemPrompt}` for before_agent_start, header maps for
  before_provider_headers, and any valid non-null JSON value for
  before_provider_request. Decisions also carry optional `result`, `handled`,
  `continue_run`/`continue`, `cancel`, `trusted`, `remember`, and `terminate`.

Malformed decisions fail closed (deny) for deniable events and are ignored for
observational events; each hook has a 2-second timeout with a 10-second total
dispatch timeout and 32-modification cap, and modifications chain
deterministically in extension order (trust/user_bash results short-circuit).
Exercise hooks without a session:

```sh
harness extension hooks --json
harness extension hooks dispatch input '{"text":"hookmod"}' --json
harness extension hooks dispatch before_tool_call \
  '{"workspace":"/ws","tool":"echo_text","arguments":{"text":"hookmod"},"callId":"c1"}' --json
```

## Protocol v3 callbacks: host context, actions, registry, rich UI

Sidecars may issue callbacks only while a call is in flight. The host answers
with `callback_response` carrying the same id; unknown/unauthorized callbacks
return structured errors without killing the resident sidecar.

- **Host context:** capabilities `host`/`context`/`session`/`model`/`tools`/
  `mcp`/`providers` answer context (`cwd`, `workspace`, session name/file/dir/
  id, provider/model/thinking, `mode`, `hasUI`, permission mode, trust, idle/
  pending flags, context usage, system prompt/options, scoped models), session
  read helpers (`getEntries`, `getTree`, `getEntry`, `getBranch`, `getLabel`,
  `getLeafId`, `getLeafEntry`, `buildContextEntries`, `buildSessionProjection`,
  `waitForIdle`, `getMcpServers`), model reads, tool catalog/active reads and
  nested `tools.execute`, `settings.get`, `flag` (`{name}` -> `{name, value}`,
  state override else registered default), and `process.exec`
  (`{command, args?, cwd?, timeout_ms?, max_buffer?}`; no shell, workspace-
  confined cwd, declared `process` permission). Provider `models`/`list`/
  `refresh` and `unregister` are available; network-permission provider/MCP
  rows and sidecar spawns require approval.
- **Host actions:** callback capability `action` accepts 30 whitelisted
  operations (`session.compact`, `session.new`, `session.switch`,
  `session.fork`, `session.navigateTree`, `session.rename`, `session.label`,
  `session.appendEntry`, `session.appendUsage`, `session.abort`,
  `session.reload`, `session.message`, `session.setName`, `session.setModel`,
  `session.setThinking`, `session.shutdown`, `session.waitForIdle`,
  `session.getContextUsage`, `session.getSystemPrompt`,
  `session.getSystemPromptOptions`, `session.getMcpServers`,
  `session.getCommands`, `session.getSettings`, `model.set`, `thinking.set`,
  `tools.setActive`, `tools.execute`, `tools.getActive`, `tools.getAll`,
  `process.exec`), payload one JSON object <=64 KiB with per-operation strict
  validation. The host durably enqueues the request per workspace and
  acknowledges `{"status":"queued","id":N}`; adding `wait_ms` (<=30,000) waits
  for host completion and returns `{status: "ok"|"error"|"timeout", id,
  result?|error?}`. The host/session layer drains and applies actions at safe
  points (`settings.get` is a read-only immediate redacted settings/context
  read). The manifest must declare `action`; extension identity is pinned by
  the host.
- **Dynamic registry:** callback capability `registry`, operations `register`
  (`{kind, name, definition}`) and `unregister` (`{kind, name}`) for kinds
  `tool`, `command`, `shortcut`, `provider`, `mcp`, `renderer`, `flag`,
  `pending_namespace`. Requires the manifest `registry` capability. Dynamic
  tool/command/shortcut/provider/MCP/renderer/flag/pending rows are published
  sidecar-free under
  `$XDG_STATE_HOME/harness/extension-registry/` (or
  `$HARNESS_AGENT_DIR/extension-registry/`) and appear in the respective CLI
  rows (`tools`, `commands`, `shortcuts`, `provider list`, `mcp-rows`,
  `ui descriptors`, `tool list --json`, and flag capture).
- **UI:** callbacks/notifications and `ui` `render` return bounded component
  documents (`dialog`, `picker`, `notification`, `widget`, `component`,
  `overlay`, `header`, `footer`, `editor`, `renderer`) with safe text, theme
  tokens, rich nodes including host-clipped `canvas`, and focus routing.
  Dialog payloads accept `timeout_ms` (1–300,000) and `blocked_kind`
  (`permission`, `question`, `auth`, or empty). The bridge also supports
  `getEditorText`, `getToolsExpanded`/`setToolsExpanded`, working-message/
  visible/indicator and hidden-thinking-label setters, theme listing/selection,
  editor component get/set, stacked autocomplete providers
  (`addAutocompleteProvider`, host `autocomplete`/`applyCompletion`/
  `shouldTriggerFileCompletion` calls), `custom` documents/overlays, and
  `onTerminalInput`/`terminal_input` subscriptions. Validate/render with
  `harness extension ui validate` and `harness extension ui render`.
- **Events:** callback capability `events` (requires manifest `events` + API
  v3), operations `emit` (`{topic, data}` -> `{seq}`) and `poll`
  (`{after}` -> `{events, cursor}`), bounded to 64 events per poll, 256 events
  /128 KiB ring per workspace and 16 KiB data.

### Flags, events, renderers, components, and pending namespaces

**Flags.** Publish a registry entry of kind `flag` with payload
`{description, type: "boolean"|"string", default}` (strict fields; string
defaults <=4096 safe bytes); rows require an installed, enabled, trusted API
v3+ extension declaring `registry` (stale rows are ignored). `--ext.<id>.<name>[=VALUE]`
works on first run before any registry/state exists (bare/`=true`/`=false`
boolean, other values string); once registered and unique, `--<name>`,
`--<name>=VALUE`, and boolean `--no-<name>` work and are stripped from run
argv. A qualified override of a registered flag must match its registered
boolean/string type (mismatches fail exit 2 before state write). Reserved
built-in CLI option names are never consumed by unqualified flags (both
positive and `--no-*` forms; full list in [extensions.md](extensions.md)) —
use `--ext.<id>.<name>` for collisions. Built-in value-taking options
(including `--fork`) consume their value before scanning, and parsing stops at
`--`; flag state resolves the active workspace from resumed/continued/existing
sessions or `--fork SOURCE` (saved session cwd, scoped by `--session-dir`;
`--no-session` and `--fork`+`--resume`/`--continue` fall back to the
invocation workspace). Capture applies only to normal run
surfaces (`tui`/`ask`/`resume`/top-level options); management subcommands skip
it and read registered defaults. State is persisted per workspace at
`extension-flags/<sha256(workspace)>.json` (0600, <=64 KiB), and absent state
falls back to the registered default. The host answers `context`/`host`
operation `flag` with `{name, value}`; SDKs expose
`registerFlag`/`getFlag`/`getAllFlags` (TS) and
`register_flag`/`get_flag`/`get_all_flags` (Python), with declarative `flags`.

**Inter-extension events.** Declare `events` in the manifest and use callback
`events`/`emit` with `{topic, data}` or `poll` with `{after}`. Emit returns the
workspace monotonic `seq`; poll returns other extensions' events newer than
`after` with a `cursor` that advances past scanned events (own events are
excluded; invalid/missing state returns an empty batch). Persistent daemons
deliver the next event batch in each `runtime`/`tick` payload (`nowMs` and
`intervalMs` are milliseconds) and advance a per-daemon cursor; extensions
advertising `runtime` or `events` are tickable.
SDKs expose `events.on`/`events.emit`/`ctx.events.emit` and dispatch tick
payload events plus polled events before tick handlers; handlers auto-add
`events` and `runtime` capabilities.

**Renderers and transformers.** Register entry/message/component renderers and
markdown transformers through manifest `renderers` or the `registry` callback
(targets `tool`, `message`, `entry`, `markdown`, `component`; markdown uses
operation `transform`). Static renderer documents are fetched with `ui`/
`render` kind `renderer`; `entry` matches row title/first line (`all` matches
any status row), `component` matches row title, and `markdown` runs as a
transformer. The TUI calls entry `ui.render` and markdown `ui.transform`
before drawing with a 1 s timeout, <=64 KiB payload/response, and a
16-entry/256 KiB cache. Entry handlers return a UiDocument or `{text}`;
transformers return `{text}`; callbacks degrade to the original row on
timeout/invalid/unknown responses. Static renderer prefetch sends optional
`target`/`name` hints so one extension can serve multiple renderers; returned
descriptors must match the hints. TS/Python helpers:
`registerEntryRenderer`/`registerMessageRenderer`/`registerComponent`/
`registerMarkdownTransformer` and snake_case equivalents (default markdown
transformer name `markdown`; unknown names error).

**Components and canvas.** Documents may have kind `component` or `overlay`;
nodes include `canvas`, a bounded visual surface whose `text` is printable
UTF-8 rows separated by `\n` (no ESC/CR/tab/C0/C1/DEL/bidi, <=8 KiB, no
focusable/children). The host clips rows to `max_width`/`percent`/container
width and owns styling; extensions never get raw terminal handles or
in-process TUI objects. SDK `ui.canvas(rows, options)` and `ui.component(doc)`
normalize these; `setWidget`/`setHeader`/`setFooter` accept a component
document directly or under `{document}` (host re-kinds/places it), and
`ui.document` sends a component/overlay doc as-is. `session.appendEntry` also
adds a visible Status row titled with `customType` in the TUI (data <=16 KiB).

**Pending Code Mode namespaces.** While extension tools are still registering,
register `pending_namespace` with `{description}`; rows require an installed,
enabled, trusted API v3+ extension declaring `registry`. `harness tool list
--json` merges a synthetic `{name, description, parameters: "{}", exposure:
"codemode", pending: true}` row unless a real tool/namespace shadows it
(including `mcp__<ns>__`/`mcp.<ns>__` and `ext__<ns>__`/`ext.<ns>__`); Code
Mode exposes `status: "connecting"`, excludes it from `ALL_TOOLS`, and returns
the retryable error `pending namespace <name> is connecting; retry after
extension tools register` on calls. Unregister the row after tools register
(and on failure). SDK helpers:
`registerPendingNamespace`/`getPendingNamespaces` (TS) and
`register_pending_namespace`/`get_pending_namespaces` (Python), with
declarative `pendingNamespaces`; resolved tool arrays auto-register and the
pending entry is removed afterwards.

The TypeScript and Python SDKs wrap all of these: `ctx.getContext()`,
`ctx.ui.*`, `ctx.action.*`, `ctx.registerTool/Command/Shortcut/Provider/
McpServer/Renderer(...)` and unregister helpers. See
`sdk/typescript/README.md` and `sdk/python/README.md`.

## TypeScript plugin authoring

The Node ESM SDK is dependency-free (`node >= 18`):

```js
#!/usr/bin/env node
import { defineExtension, serveExtension } from "../../sdk/typescript/index.js";

const extension = defineExtension({
  extensionId: "ts-demo",
  capabilities: ["tools", "commands", "hooks"],
  hooks: {
    input: (payload) => payload?.text === "deny"
      ? { action: "deny", reason: "denied by ts-demo" }
      : { action: "allow" },
  },
  tools: [{
    name: "echo_text",
    description: "Echo text through protocol v3",
    parameters: {
      type: "object",
      properties: { text: { type: "string" } },
      required: ["text"],
      additionalProperties: false,
    },
    async execute(args, ctx) {
      const info = await ctx.getContext();
      return {
        content: [{ type: "text", text: `echo:${args.text}@${info.extension}` }],
        isError: false,
      };
    },
  }],
  commands: [{
    name: "echo",
    description: "Echo arguments",
    argument_hint: "[text]",
    handler: (args) => ({ action: "prompt", text: `echo:${args}` }),
  }],
});

serveExtension(extension);
```

Generate the manifest, install, and exercise it (the host runs sidecars with a
scrubbed environment where Node must be available at `/usr/bin/node`):

```sh
harness extension manifest --entry index.mjs --id ts-demo --api-version 3 \
  --capabilities tools,commands,hooks --commands echo --hooks input \
  --out manifest.json
harness extension install manifest.json index.mjs --json
harness extension call ts-demo tools list '{}' --json
harness extension call ts-demo tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
harness extension call ts-demo commands call '{"name":"echo","arguments":"hi"}' --json
harness extension hooks dispatch input '{"text":"deny"}' --json
```

`sdk/typescript/index.js` exposes framing (`encodeFrame`, `decodeFrame`,
`FrameDecoder`, `crc32c`), `defineExtension`, `defineTool`,
`serveExtension`, `ExtensionSession`, `createExtensionServer`,
`normalizeEventName`, and the `ctx.action`/`ctx.ui`/`ctx.registry` helpers;
declarations are in `index.d.ts`. The SDK implements the full context,
provider/auth/login/stream/refresh, virtual-model, MCP register/unregister,
tool metadata/prepare/update/loadout/reaches/direct-call, UI
dialog-options/themes/editor/autocomplete/terminal-input/custom, renderer
resolver, action `wait_ms`, unsubscribe-returning `on`, and event APIs; see
`sdk/typescript/README.md`. The self-test is
`/usr/bin/node sdk/typescript/self-test.mjs`; the CLI integration suite is
`tests/typescript_sdk_integration.py`.

## Python plugin authoring

The Python SDK is standard-library only (`python3 >= 3.8`). Add `sdk/python` to
`sys.path` (or use the repository-relative path when running from a checkout)
and keep an executable entry with a `#!/usr/bin/env python3` shebang:

```python
#!/usr/bin/env python3
import json
import sys
sys.path.insert(0, "/path/to/HarneSSS/sdk/python")

from harness_ext import define_extension, serve

def input_hook(payload, ctx, meta=None):
    if isinstance(payload, dict) and payload.get("text") == "deny":
        return {"action": "deny", "reason": "denied by py-demo"}
    if isinstance(payload, dict) and payload.get("text") == "hookmod":
        return {"action": "modify", "payload": json.dumps({"text": "hooked by py-demo"})}
    return {"action": "allow"}

def echo_execute(args, ctx, meta=None):
    info = ctx.get_context()
    return {
        "content": [{
            "type": "text",
            "text": f"echo:{args['text']}@{info['extension']}",
        }],
        "isError": False,
    }

extension = define_extension({
    "extensionId": "py-demo",
    "capabilities": ["tools", "commands", "hooks"],
    "hooks": {
        "input": input_hook,
        "tool_call": lambda payload, ctx, meta=None: {"action": "allow"},
    },
    "tools": [{
        "name": "echo_text",
        "description": "Echo text through protocol v3",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
        "execute": echo_execute,
    }],
    "commands": [{
        "name": "echo",
        "description": "Echo arguments",
        "argument_hint": "[text]",
        "handler": lambda args, ctx, meta=None: {"action": "prompt", "text": f"echo:{args}"},
    }],
})

serve(extension)
```

Generate the manifest, install, and exercise it (the host runs sidecars with a
scrubbed environment where Python must be available at `/usr/bin/python3`,
and the entry must be copied or installed with its SDK import path intact):

```sh
chmod +x index.py
harness extension manifest --entry index.py --id py-demo --api-version 3 \
  --capabilities tools,commands,hooks --commands echo --hooks input \
  --out manifest.json
harness extension install manifest.json index.py --json
harness extension call py-demo tools list '{}' --json
harness extension call py-demo tools call '{"name":"echo_text","arguments":{"text":"hi"}}' --json
harness extension call py-demo commands call '{"name":"echo","arguments":"hi"}' --json
harness extension hooks dispatch input '{"text":"deny"}' --json
```

`sdk/python/harness_ext.py` exposes framing (`encode_frame`, `decode_frame`,
`FrameDecoder`, `crc32c`), `define_extension`, `define_tool`/`defineTool`,
`serve`, `serve_extension`, `ExtensionSession`, `create_extension_server`,
`normalize_event_name`, and the `ctx.action`/`ctx.ui`/`ctx.registry` helpers
with snake_case and camelCase aliases. It mirrors the full TypeScript context,
provider/MCP/virtual-model, tool metadata/hooks, UI bridge, renderer, action
`wait_ms`, and event APIs; see `sdk/python/README.md`.
`templates/python-plugin/` is a copyable self-contained starter (no SDK import),
and `harness extension init --language python` scaffolds the same shape. The
self-test is `/usr/bin/python3 sdk/python/self-test.py`; the CLI integration
suite is `tests/python_sdk_integration.py`; template/packaging checks live in
`tests/template_manifests.py`.

## Authoring and development workflow

```sh
# Scaffold a v3 starter (languages: ts, python, blood)
harness extension init ./my-ext --id my-ext --language ts
harness extension init ./my-python-ext --id my-python-ext --language python
harness extension init ./my-blood-ext --id my-blood-ext --language blood

# Regenerate a manifest pinned to the exact entry bytes
harness extension manifest --entry ./my-ext/index.mjs --id my-ext --api-version 3 \
  --capabilities tools,commands,hooks --commands echo --hooks input --out ./my-ext/manifest.json

# Watch a package and install/update on manifest/entry changes
harness extension dev ./my-ext --once --json
harness extension dev ./my-ext --iterations 4 --interval-ms 100 --json

# Discover, install, trust, and exercise
harness extension discover --json
harness extension install manifest.json entry-binary --json
harness extension install manifest.json entry-binary --project --trust-project --json
harness extension update manifest.json entry-binary --json
harness extension enable ID
harness extension disable ID
harness extension remove ID
harness extension call ID CAPABILITY OPERATION PAYLOAD [--yes] [--json]
harness extension doctor --json
```

- `extension init` refuses non-empty directories; generated manifests use API
  version 3, capabilities `tools,commands,hooks,registry`, an `echo` command,
  and an `input` hook. TS starters are executable inline-framed Node scripts;
  Python starters are executable self-contained standard-library entries with
  no SDK import; Blood starters use `serve_main_v3` and include `package.blood`
  with deps relative to the nearest checkout root containing
  `frame/package.blood`, `extension/package.blood`, and `sdk/ext/package.blood`
  (failing clearly when no checkout root is found). `extension manifest` keeps
  the CSV shorthand flags and adds `--dependencies`, `--commands-json`,
  `--hooks-json`, `--shortcuts-json`, `--renderers-json`,
  `--config-schema-json`, and `--entry-point`, auto-adding the required
  capabilities before strict validation.
- `extension dev` recomputes the entry SHA-256, validates the effective
  manifest, installs/updates when the content changes, and retries after a
  failed update by removing and re-installing. Defaults are 30 seconds at
  250 ms intervals (`--once`, `--iterations`, `--interval-ms`, `--seconds`,
  `--json`).
- Mutations take an exclusive flock on the stable `guard.lock`; calls hold a
  shared lock and recheck lock/enable/trust/capability and the entry descriptor
  before exec. Mutations wait for active calls; a concurrent mutation after a
  call started does not retroactively invalidate the held entry fd.
- Identical reinstall is idempotent; immutable version content rejects differing
  bytes; interrupted writes heal only the missing counterpart. Updates/
  replacements that would break an enabled dependent are rejected.
- `--yes` authorizes network/web-search approval; non-network plugins still run
  with a fixed minimal environment. `HARNESS_CAPABILITY_TOKEN` is validated and
  passed only through the trusted web-search path; do not rely on inherited
  environment variables.
- Web-search configuration (`HARNESS_WEB_SEARCH_BASE_URL`,
  `HARNESS_WEB_SEARCH_AUTH_FILE`, `HARNESS_WEB_SEARCH_TIMEOUT_MS`) is validated
  in the app/runtime gate and inside the sidecar; see `plugin/web_search/` for a
  production network plugin (snapshotted auth fd, URL/auth/timeout bounds,
  loopback HTTP or HTTPS).
- Plugins can be listed read-only in the TUI with `/plugins`; extension-declared
  and dynamic commands appear in slash completion (with argument completion)
  and take precedence over prompt templates. Malformed locks report an
  unavailable state and `harness doctor` diagnoses them.

## Testing a plugin

Focused suites:

- `python3 tests/extension_v3_integration.py ./harness` — protocol v3 fixture:
  authored manifest/install, echo/v3 framing, action queue + RPC drain, dynamic
  registry kinds, tool activation, commands/shortcuts, hooks, providers, MCP,
  rich UI, flags, events, markdown/entry renderers, pending namespaces.
- `python3 tests/typescript_sdk_integration.py ./harness` — Node SDK sidecar:
  generated manifest/install, tools/commands/hooks via CLI, v3 callbacks.
- `python3 tests/python_sdk_integration.py ./harness` — Python SDK sidecar:
  generated manifest/install, tools/commands/hooks via CLI, v3 callbacks.
- `python3 tests/extension_phase10_integration.py ./harness`,
  `tests/extension_commands_integration.py`, `tests/extension_shortcuts_integration.py`,
  `tests/extension_persistent_integration.py`,
  `tests/extension_host_callbacks_integration.py`,
  `tests/extension_integration.py`, `tests/extension_v2_integration.py`.
- Blood tests: `blood test app/extensions_tests.blood`,
  `app/extension_registry_tests.blood`, `app/extension_host_tests.blood`,
  `app/extension_hooks_tests.blood`, `app/extension_ui_tests.blood`,
  `app/extension_flags_tests.blood`, `app/extension_events_tests.blood`,
  `app/extension_mcp_tests.blood`, `app/ui/extension_extras_tests.blood`,
  `app/ui/extension_v3_tests.blood`,
  `app/ui/tui_extension_renderer_tests.blood`,
  `app/ui/tui_extension_network_tests.blood`, `app/rpc_tests.blood`,
  `extension/hooks_tests.blood`, `extension/protocol_tests.blood`,
  `extension/session_tests.blood`, `sdk/ext/ext_tests.blood`,
  `sdk/sdk_tests.blood`.
- `python3 tests/codemode_pending_integration.py ./harness-codemode` —
  pending namespace catalog/prelude/routing checks;
  `python3 tests/codemode_models_integration.py ./harness-codemode` — model
  helper wrappers.
- `python3 tests/agent_benchmark_smoke.py` — self-contained comparative
  benchmark smoke test (external manifest schema, opaque labels, fake tools).
- Fixtures: `tests/fixtures/extension_v3_plugin.py`,
  `extension_v2_plugin.py`, `extension_persistent_plugin.py`.

Add focused unit tests for protocol validation and any parser you add; keep
host crypto out of production paths (use external `sha256sum` for SHA-256).
See [extensions.md](extensions.md) for the full event list, action whitelist,
dynamic registry rules, rich UI schema, and parity references.
