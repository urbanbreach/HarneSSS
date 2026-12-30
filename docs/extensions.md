# Extensions and plugin protocol

Installed extensions are immutable, versioned sidecar binaries under the
extension store, pinned by manifest and entry SHA-256 hashes and tracked in a
mode-0600 lock file. Manifests strictly declare id, version, API version,
entry point, capabilities, declarative permissions, dependencies, config schema,
commands, shortcuts, hooks, renderer descriptors, and hashes; unknown fields
fail closed. The framed `HNS1` protocol has bounded message sizes and
deadlines; child environments are scrubbed. Extension sidecars are wrapped in
a permission-derived Landlock + seccomp fence (`fs.read`, `fs.write`, and
`network` enforced; `process` remains declarative), fail closed when the fence
is unavailable, and support an optional publisher-signature trust anchor
(`publisher`, `key_id`, `signature`) verified against mode-0700
`extensions/trusted-publishers/<key_id>.pem` keys via fixed-host OpenSSL.

The manager CLI is exposed under `harness extension ...` (top-level aliases
exist for `list`, `update`, `remove`, and `config`):

```sh
harness extension discover|list [--json] [--rows] [--workspace DIR]
harness extension commands [--rows|--json] [--workspace DIR]
harness extension shortcuts [--rows|--json] [--workspace DIR]
harness extension install MANIFEST ENTRY [--json] [--project [--trust-project]] [--trust-publisher]
harness extension update MANIFEST ENTRY [--json] [--project [--trust-project]] [--trust-publisher]
harness extension enable|disable|remove ID [--json]
harness extension verify [ID] [--json] [--strict]
harness extension call ID CAPABILITY OPERATION PAYLOAD [--yes] [--json]
harness extension doctor [--json]
harness extension config ID [KEY=VALUE ...] [--schema|--json|--reset]
harness extension config-rows
harness extension config-cycle ID KEY
harness extension init [DIR] [--id ID] [--language ts|python|blood]
harness extension manifest --entry ENTRY --id ID [--version V] [--api-version 3]
  [--capabilities CSV] [--permissions CSV] [--dependencies CSV]
  [--commands CSV] [--commands-json JSON] [--hooks CSV] [--hooks-json JSON]
  [--shortcuts-json JSON] [--renderers-json JSON] [--config-schema-json JSON]
  [--entry-point PATH] [--out FILE]
harness extension dev DIR [--once] [--iterations N] [--interval-ms 250] [--seconds 30] [--json]
harness extension tools [--json] [--all] [--workspace DIR]
harness extension tools activate|deactivate|enable|disable EXT TOOL [--json] [--workspace DIR]
harness extension tools set-active EXT TOOL true|false|on|off|1|0 [--json] [--workspace DIR]
harness extension tool EXPOSED_NAME ARGUMENTS_JSON [--yes] [--json] [--workspace DIR]
harness extension hooks [--rows|--json]
harness extension hooks dispatch EVENT PAYLOAD [--yes] [--json]
harness extension provider list [--json] [--workspace DIR] [--yes]
harness extension provider auth ID PROVIDER [--yes] [--json]
harness extension provider login ID PROVIDER METHOD CREDENTIALS_JSON [--yes] [--json]
harness extension provider stream ID PROVIDER MODEL REQUEST_JSON|- [--yes] [--json]
harness extension mcp-rows [--json] [--session NAME] [--workspace DIR] [--legacy] [--no-refresh] [--yes]
harness extension mcp-register EXTENSION [DECLARATION_JSON|-] [--session NAME]
harness extension mcp-unregister EXTENSION SERVER [--session NAME]
harness extension ui descriptors [--json|--rows]
harness extension ui validate FILE|-
harness extension ui render EXTENSION KIND [--yes] [--json]
harness extension command-call COMMAND [--workspace DIR]   # raw args on stdin
```

`config` renders strict `config_schema` metadata and values; assignments are
validated fail-closed and stored mode-0600 under
`$XDG_CONFIG_HOME/harness/extension-config/`. The TUI settings panel shows
plugin config fields and constraints from the manager (`config-rows`) and cycles
boolean/enum fields through `config-cycle`; the runtime never links extension
lock or schema parsing. Manifest schemas use a strict JSON Schema subset:
`type: "object"`, `properties`, optional `required` and
`additionalProperties: false`; field types `string`, `integer`, and `boolean`
with optional `enum`, bounds, and bounded printable descriptions.

## Manifests, capabilities, and authoring

Manifests accept API version 1, 2, or 3 (`api_version`). API v2 adds the
`tools` capability (`list`/`call`), static slash-command declarations
(`commands`), keyboard shortcuts (`shortcuts`), hook declarations (`hooks`),
providers/MCP/UI capabilities, and the v2 control-frame protocol. API v3 adds
host action and dynamic registry callbacks, sidecar-free dynamic capability
publication, rich UI component documents, the TypeScript and Python SDKs, and the
`init`/`manifest`/`dev` authoring CLI. API version gates are fail-closed:
commands and shortcuts require API v2+, dynamic registry commands/shortcuts/
renderers require API v3, and the extension store validates the manifest again
on every install/update/enable/call.

Manifest fields (strict `deny_unknown_fields`, max 64 KiB):

- `id`, `version`: `[a-z0-9._-]`, 1-64 chars, not `.`/`..`.
- `api_version`: `1`, `2`, or `3`.
- `entry_point`: relative path only, no traversal or empty components, <=256
  chars. Installed under the immutable version directory and executed from the
  verified descriptor.
- `capabilities`: 1-64 unique tokens (`[a-z0-9._-]`, <=64 chars). Capabilities
  select which sidecar operations and manifest declarations are legal; the host
  checks that a call's capability is declared and that the extension is
  enabled and trusted. `tools`, `commands`, `hooks`, `providers`, `mcp`, `ui`,
  `runtime`, `events`, `web-search`, and `echo` are stateless/request
  capabilities; `action`, `registry`, and `events` authorize v3 callbacks
  (`events` gates inter-extension emit/poll callbacks).
- `permissions`: unique subset of `fs.read`, `fs.write`, `process`, `network`.
  `fs.read`/`fs.write` scope workspace access and `network` gates IP sockets in
  the sidecar Landlock + seccomp fence; `network` and `web-search` also require
  explicit `--yes` approval before spawn; `process` has no fence equivalent and
  remains declarative.
- `dependencies`: unique `id@version` pins; no self-dependency; enabled
  dependents protect updates/disable/remove.
- `sha256`: exactly 64 lowercase hex for the exact entry bytes; verified at
  install/update/doctor and every call.
- `publisher`, `key_id`, `signature` (optional, all three or none): `publisher`
  and `key_id` are slugs (<=64); `signature` is bounded base64 RSA PKCS#1 v1.5
  SHA-256 over the canonical manifest payload (all fields except `signature`).
  Signed installs require `--trust-publisher` and a mode-0600 public key at
  `$XDG_CONFIG_HOME/harness/extensions/trusted-publishers/<key_id>.pem` inside
  a mode-0700 directory; verification uses fixed-host `/usr/bin/openssl` and
  fails closed. Unsigned manifests retain SHA-256 integrity only; signing never
  makes an extension OS-trusted.
- `config_schema`: strict bounded object schema (at most 64 properties).
- `commands` (API v2+, requires `commands`): up to 64 static slash-command
  descriptors `{name, description, argument_hint, completions}`. Names use the
  prompt-ID alphabet; metadata is bounded and validated at install time.
- `shortcuts` (API v2+, requires `commands`): up to 32 entries
  `{chord, command}` or `{chord, action}`; exactly one target. Canonical
  lowercase chords, reserved built-in chords and reserved commands rejected,
  cross-extension chord conflicts rejected at install/update/enable.
- `hooks` (API v2+): up to 32 `{event, capability?, operation?}` declarations.
  `event` must be one of the 53 canonical hook events; `capability` defaults to
  `hooks` and must be declared; `operation` defaults to the normalized hook
  operation.
- `renderers` (API v2+, requires `ui`): up to 32
  `{target, name, capability?, operation?}` descriptors with `target` `tool`,
  `message`, `entry`, `markdown`, or `component`, capability `ui`, and bounded
  operation token (`render`; markdown transformers use `transform`).

### Dynamic extension flags

API v3 extensions may publish flags as registry entries of kind `flag` through
the `registry` callback. Flag rows require the owning extension to be
installed, enabled, trusted, API v3+, and declaring the `registry` capability
(stale/ineligible rows are ignored/filtered). The payload is a strict JSON
object
`{description, type: "boolean"|"string", default}`; boolean defaults must be
booleans, string defaults are bounded safe text (<=4,096 bytes), and unknown
fields are rejected. Registry state is sidecar-free under the shared
`extension-registry/<sha256(workspace)>.json` state file.

Normal run invocations capture extension flags from argv on `tui`, `ask`,
`resume`, and top-level run options; management/internal/diagnostic
subcommands and help/version/export/list-models forms skip capture and fall
back to registered flag defaults. Forms:

- Qualified `--ext.<extension>.<flag>[=VALUE]` works on first run before any
  registry or state exists (metadata-independent): no `=` means boolean
  `true`, `=true`/`=false` mean boolean, and any other value is a string. For
  a registered flag, a qualified override must match the registered type
  (`=true`/`=false` for boolean, any other value for string); mismatches fail
  with exit 2 before state is written.
- Once a flag is registered (and the unqualified name is unique across
  enabled/trusted extensions), `--<flag>` (boolean true, or a string flag
  taking the next argv item), `--<flag>=VALUE`, and boolean-only
  `--no-<flag>` are accepted. Ambiguous unqualified names and values invalid
  for the registered type fail with exit 2. Unrecognized options pass through;
  `--` ends extension-flag parsing (tokens after `--` are prompt text and are
  never parsed or stripped, and the flag-free startup fast path stops at `--`).
- Built-in options that take a value consume their following argv item before
  extension-flag scanning (including `--fork SOURCE`), so a built-in value is
  never mistaken for an extension flag or a `--no-*` negation.
- Each capture resets registered flags to defaults, applies this invocation's
  overrides, and writes per-workspace state at
  `extension-flags/<sha256(workspace)>.json` (mode 0600, <=64 KiB, <=256 flags,
  values <=4,096 printable bytes, format_version 1; under
  `HARNESS_AGENT_DIR`, then XDG state, then HOME state root). Malformed or
  oversized state fails closed as unset; a flag-free invocation with no
  registry or state does not read state, and a capture with no effective
  values removes stale state. When state is absent, registered defaults
  resolve for management surfaces.

Before capture, flag state resolves its workspace from the effective session
surface: `--resume`/`-r`, `--continue`/`-c`, an existing `--session` on
auto-resume surfaces (non-TUI), and `--fork SOURCE` use that session's saved
cwd override (looked up under `--session-dir` when supplied); `--no-session`
returns the invocation workspace, as does `--fork` combined with
`--resume`/`--continue`, and TUI `--session` without `--resume` does not
auto-resume. Without session options, no session or state is read. `--fork`
is both a reserved built-in and a value-taking option; its reserved status
prevents an unqualified extension flag from shadowing it.

Reserved built-in CLI options are never consumed by unqualified extension
flags, and both positive and `--no-*` spellings are reserved so an extension
cannot shadow a built-in negation. Use `--ext.<extension>.<name>` for flag
names that collide with built-ins. Built-ins considered: `help`, `h`,
`version`, `v`, `agent-dir`, `mode`, `print`, `json`, `format`, `theme`,
`output`, `export`, `list-models`, `search`, `session`, `session-id`,
`session-dir`, `name`, `thinking`, `fork`, `no-session`, `resume`, `continue`,
`r`, `workspace`, `cwd`, `model`, `models`, `provider`, `api-key`, `base-url`,
`api-version`, `max-tokens`, `temperature`, `tools`, `include-tools`,
`exclude-tools`, `deny-tools`, `no-tools`, `no-builtin-tools`, `extension`,
`extensions`, `no-extensions`, `no-approve`, `approve`, `yes`, `yolo`, `fake`,
`offline`, `verbose`, `permission-mode`, `code`, `runtime`, `script`,
`prompt-template`, `skill`, `no-skills`, `no-prompts`, `no-prompt-templates`,
`no-themes`, `no-resources`, `no-context-files`, `no-mcp`, `system-prompt`,
`append-system-prompt`, `use-theme`, `tui-mode`, `regular`, `inline`,
`fullscreen`, `all`, `self`, `packages`, `catalog`, `check`, `force`,
`project`, `trust-project`, `profile`, `available`, `exposed`, `inspect`,
`lines`, `rows`, `show`, `destination`, `dry-run` (plus `--no-<name>` forms
for these).

The sidecar reads effective values through capability `context` or `host`,
operation `flag`, payload `{name}`; the host answers `{name, value}` with the
typed JSON value (state override first, else registered default) and returns a
structured callback error for unknown, invalid, or unset flags.

### Extension commands (API v2 and dynamic v3)

Static command metadata lives in the manifest so `harness extension commands`
and TUI completion never spawn sidecars. Enabled, trusted extensions are
flattened deterministically by command name then extension id; the first
extension for a duplicate name supplies the command. Extension commands take
precedence over prompt templates with the same ID; disabling the extension
restores prompt template expansion.

API v3 extensions may also register commands dynamically through the `registry`
capability; those rows are merged with manifest declarations before the same
sort/dedupe pass. Invocation sends `commands` `call` with
`{"name":NAME,"arguments":RAW_TEXT}` and expects exactly
`{"action":"prompt"|"message","text":"..."}`. Both actions inject redacted
input into the new user turn; raw arguments travel to the manager on stdin,
never in argv. Existing permission rules apply: network-permission plugins are
not auto-approved for slash commands.

### Extension shortcuts and keybindings

Shortcut entries must use canonical lowercase syntax: modifiers in fixed
`ctrl+`, `alt+`, `shift+` order followed by a single lowercase `a-z`/`0-9`,
`f1`-`f12`, or a named key (`enter`, `escape`, `tab`, `backspace`, `delete`,
`insert`, `left`, `right`, `up`, `down`, `home`, `end`, `pageup`,
`pagedown`, `space`). Letter and digit chords require `ctrl` or `alt`.
Reserved built-in chords and reserved command names are rejected; overrides of
reserved built-ins are intentionally not implemented.

`command` targets must be declared in the manifest (or, for API v3 registry
shortcuts, declared or registered by the same extension); `action` targets
must be in the built-in action allowlist (`help`, `clear`, `pick`, `plugins`,
`model`, `search`, `next`, `prev`, `copy`, `paste`, `content`, `settings`,
`theme`, `thinking`, `permissions`, `hotkeys`, `session`, `reload`, `tree`,
`scoped-models`, `trust`, `mcp`). Rows are sorted by chord then extension id;
the first active row wins and later conflicts carry
`"conflict": "conflicts with <id>"`. `harness extension shortcuts [--rows|--json]`
emits `{extension, chord, kind, target, active, conflict}` without reading
config values or secrets. TUI refreshes commands/shortcuts on startup and
`/reload`; built-in key handlers run first and shortcuts stay inactive while a
permission decision is pending.

## Framed protocol and version negotiation

Frames use `harness.frame` (`frame/frame.blood`): 20-byte header + payload.

| Field | Bytes | Value |
|---|---|---|
| Magic | 4 | `HNS1` |
| Version | 1 | `1` |
| Reserved | 3 | `0,0,0` |
| Payload length | 8 | little-endian `u64`, <= 1 MiB extension payload |
| CRC32C | 4 | little-endian `u32` over payload (accident detection, not authenticity) |
| Payload | N | UTF-8 JSON object |

Wire JSON shapes:

- Request: `{version, id, capability, operation, payload}`. `hello` uses
  `id: 0`, empty capability and empty payload; calls use `id > 0` and nonempty
  capability/operation tokens. `payload` is a string <=1 MiB.
- Response: `{version, id, ok, payload, error, protocol}`. Successful responses
  have empty `error`; failures have empty `payload` and nonempty `error`
  (<=4096 bytes). `protocol` defaults to 1 when absent for v1 compatibility.
- Callback request (`sidecar -> host`): `{version: 2|3, kind: "callback", id,
  capability, operation, payload}`; host answers with
  `{version, kind: "callback_response", id, ok, payload, error}`.
- Notification (`sidecar -> host`, fire-and-forget):
  `{version: 2|3, kind: "notification", id, topic, payload}`.
- Stream chunk (`sidecar -> host`): `{version: 2|3, kind: "stream", id, seq,
  payload, final, error}`; `seq < 4096`.
- Cancel (`host -> sidecar`): `{version: 2|3, kind: "cancel", id}`.

Protocol versions are negotiated through the hello response `protocol` field
while keeping the v1 hello envelope (`version: 1`, `id: 0`, `payload` is the
JSON capability array). `API_VERSION = 1`, `PROTOCOL_V2 = 2`, `PROTOCOL_V3 = 3`.
A v1 sidecar omits `protocol` (defaults to 1) and never receives v2/v3 control
frames. A v2 sidecar advertises `protocol: 2`; a v3 sidecar advertises
`protocol: 3` (and keeps response requests/responses in the negotiated version,
so v3 responses use `version: 3, protocol: 3`). Host clients clamp the
advertised protocol and reject mismatched response versions/ids. Handshake
decoding accepts the v1 hello envelope while validating that `version` is 1 or
equals the advertised `protocol`.

Bounds and control limits: message/control payloads are capped (extension
payload <=1 MiB, control payload <=64 KiB), callbacks per call <=64, stream
chunks <=4096, notifications <=64. Sidecar callback/notification operations
are bounded tokens; unknown kinds/oversized frames fail closed and abort the
resident call.

Blood helpers in `extension/`:

- `harness.extension.serve` / `serve_main` serve protocol v1; `serve_v3` /
  `serve_main_v3` advertise protocol 3 and normalize responses to v3.
- `harness.extension.Session.start_v3` performs the v3 hello; `Session.start`
  performs v2. `next_message`, `ok`, `error`, `notify`, `call_host`, `action`,
  `registry`, `register`, `unregister`, and the `ui_*` helpers expose framed
  stateful handlers. `Session.start`/`start_v3` return `None` on malformed
  framing, non-hello first frame, or write errors.
- Capability operations: `tools` (`list`/`call`), `commands` (`list`/`call`),
  `hooks` (event operations such as `input`, `before-tool`, `after-tool`,
  `model-response`), `providers` (`models`/`auth`/`login`/`stream`), `mcp`
  (`servers`), `ui` (`render`/`transform`), `runtime` (`tick`), and custom capability
  tokens such as `echo`.
- Tool results are bounded JSON: `{content: [{"type":"text","text":"..."} |
  {"type":"image","data":"<base64>","mimeType":"..."}], structuredContent?:
  object, isError?: bool}`. Model-facing names are `ext__<extension>__<tool>`
  with sanitized identifiers and suffix disambiguation.

`harness extension call ID CAPABILITY OPERATION PAYLOAD [--json]` prints the
response payload (or the complete response JSON with `--json`). `--yes`
authorizes network/web-search permissions; non-network plugins still run with
a fixed scrubbed environment.

## Protocol v3 callbacks: host context, actions, registry, and dynamic capabilities

### Host context and UI calls

Every resident call receives a bounded `ExtensionHostContext`:
`cwd`, `workspace`, `sessionName`, `sessionFile`, `provider`, `model`,
`thinking`, `hasUI`, `tools`, `extension`, `permission_mode`,
`project_trusted`, `mode`, `sessionDir`, `sessionId`, `isIdle`,
`hasPendingMessages`, `contextUsageJson`, `systemPrompt`,
`systemPromptOptionsJson`, and `scopedModelsJson`. The host accepts v2/v3
callback capabilities `host`, `context`, `session`, `model`, `tools`, `mcp`,
`providers`, `events`, `action`, `registry`, and `ui` and answers read-only
operations:

- `host`/`context`: `context`/`getContext`/`get_context`, `cwd`/`getCwd`,
  `getMode`/`mode`, `isProjectTrusted`/`getProjectTrusted`, `flag` (payload
  `{name}` -> `{name, value}` as described above), `settings.get` (redacted
  user/project settings merged with the encoded host context; keys containing
  `key`, `token`, `secret`, `password`, `credential`, `header`, or `auth` are
  omitted), and synchronous `process.exec` (`{command, args?, cwd?,
  timeout_ms?, max_buffer?}`; direct command + args with no shell, scrubbed
  environment, cwd confined to the workspace, timeout 1–60,000 ms default
  30,000, buffer <=1 MiB; requires declared `process` permission).
- `session`: `getCwd`, `getSessionDir`, `getSessionFile`, `getSessionName`,
  `getSessionId`, `getEntries`, `getTree`, `getLeafId`, `getLeafEntry`,
  `getEntry` (`id`/`entry`), `getBranch` (`leaf?`), `getLabel` (`target?`),
  `waitForIdle` (`timeout_ms` <=30,000), `buildContextEntries`,
  `buildSessionProjection`, `isIdle`, `hasPendingMessages`,
  `getContextUsage`, `getSystemPrompt`, `getSystemPromptOptions`,
  `getHeader`/`session`/`getSession`/`getSessionState`/`state`, and
  `getMcpServers`/`mcpServers`.
- `model`: `model`/`getModel`, `getProvider`/`provider`,
  `getThinkingLevel`/`getThinking`, `getScopedModels`, and `getProviderAuth`
  (reports configured provider and methods without exposing secrets);
  `stream`/`complete`/`generate`/`chat` return structured "model streaming is
  not available through host callbacks" errors.
- `tools`: `tools`/`listTools`/`getTools` (full metadata catalog),
  `getActiveTools`, and nested `execute`/`executeTool`/`tools.execute`
  (`{tool, arguments, parent_call_id?, timeout_ms?}`; depth <=4, no
  `tools.execute`/recursive calls, call id `nested/1` or `<parent>/1`,
  permission-mode gated, runs tool hooks, returns `{content, isError,
  structuredContent?, details, usage?, nestedCalls}`).
- `mcp`: `getMcpServers`/`servers`/`list`; `providers`: `models`/`list`/
  `refresh` (live sidecar-free registry rebuild) and `unregister` (`{name}`).
  Provider metadata is sidecar-free, while actual provider auth/login/stream
  sidecar spawns and network-permission registry rows require explicit
  approval (`--yes` or Auto permission mode; switching to Ask/ReadOnly clears
  the provider-stream approval flag). Network-permission extension MCP rows
  are likewise hidden/denied until approved.

Unknown or unauthorized callback capabilities return a structured callback
error rather than terminating the resident sidecar.

The extension identity (`extension`) is authoritative host state pinned from
the installed call path (`extension_host_context_with_extension`); a sidecar
cannot choose another extension's identity for callbacks. The persistent host
daemon overrides the context with its own `state.extension` on every request.

UI callbacks (`ui.select/confirm/input/editor` or structured render requests)
are host mediated: extensions return bounded JSON dialogs/pickers/renderers and
never receive terminal handles. Dialog payloads accept `timeout_ms`
(1–300,000; default 300,000) and `blocked_kind` (`""`, `permission`,
`question`, or `auth`), carried on the validated `UiDocument.blocked_kind`.
RPC mode exposes `extension_ui_render`, `extension_ui_response`, and the
reference-compatible request methods `select`, `confirm`, `input`, `editor`,
`notify`, `setStatus`, `setWidget`, `setTitle`, and `set_editor_text`;
TUI-only widgets/header/footer/renderers degrade outside interactive mode
unless the client enables `set_extension_ui_interactive`.

### Host action queue (protocol v3)

A sidecar requests a host action through a callback with capability `action`
and one of 30 whitelisted operations. The host validates the extension is
installed, enabled, trusted, API v3+, and that its manifest declares the exact
`action` capability; payloads must be one JSON object <=64 KiB with bounded
printable token fields (`session`, `name`, `provider`, `model`, `thinking`,
`id`, `tool`, `entry`, `target`, `mode`, `label`, `command`, `path`, `cwd`).
Per-operation payloads are strictly validated (for example `session.setName`
requires `name`, `session.setModel` accepts `provider`/`model`/`name`,
`session.setThinking` accepts `thinking`/`level`, `session.message` validates
content text/image blocks and delivery fields, and read-only getters take
`{}`).

`settings.get` is a special read-only action callback that immediately returns
the redacted settings/context payload (no queue entry). Every other operation
is appended to a durable per-workspace queue and acknowledged with
`{"status":"queued","id":N}`. The acknowledgement means the request was
accepted for deferred host application, not that it has executed yet. If the
payload includes `wait_ms` (0–30,000; stripped before enqueue), the callback
instead waits for a host surface to call
`extension_action_complete(workspace, id, ok, payload, error)` and answers
`{"status":"ok","id":N,"result":...}`, `{"status":"error","id":N,"error":"..."}`,
or `{"status":"timeout","id":N}`. `extension_action_wait` polls the bounded
result file (<=64 KiB payload, <=4 KiB error, <=30 s); hosts that do not call
`extension_action_complete` leave waiters to time out. Queue records are
validated fail-closed:

- Queue location: `$HARNESS_AGENT_DIR/extension-actions/<sha256(workspace)>.json`
  when `HARNESS_AGENT_DIR` is an absolute path, else
  `$XDG_STATE_HOME/harness/extension-actions/<sha256(workspace)>.json`, else
  `$HOME/.local/state/harness/extension-actions/<sha256(workspace)>.json`.
- File JSON: `{format_version: 1, next_id, actions: [...]}`; each record has
  `{id, extension, workspace, operation, payload, created_ms}`. Files and
  records are bounded (1 MiB file, 64 KiB payload, 256 queued actions), private
  mode 0600, and guarded by an exclusive lock file. Invalid ids, tokens,
  workspaces, operations, or payloads are dropped fail-closed; a malformed
  queue file rejects enqueue and drains as empty. `next_id` stays monotonic
  across drains, including recovery from partial/malformed state.
- Drain: `harness.app.extension_action_drain(workspace)` returns the valid
  queued requests in order and rewrites the queue empty while preserving
  `next_id`. The RPC server drains at idle safe points (before/after commands
  and after prompt/tool turns); TUI and SDK/headless hosts drain at their safe
  points and apply the supported subset. Actions are workspace-keyed and are
  only applied by a host/session for the same workspace.

Whitelisted operations and payload keys:

| Operation | Payload keys / behavior |
|---|---|
| `session.compact` | `instructions?` — compact the active session. |
| `session.new`, `session.switch`, `session.fork` | `name`/`target`, `entry?`, `resume?`. |
| `session.navigateTree` | Target/entry selection for the session tree. |
| `session.rename` | `name`/`session`/`target`/`newName` — rename the active session. |
| `session.label` | `entry`/`id`/`target`, `label`. |
| `session.appendEntry` | `type`/`kind`, `id?`/`entry?`, `data` — branch-scoped custom entry. |
| `session.appendUsage` | Usage/cost record fields to append. |
| `session.abort` | Abort active work. |
| `session.reload` | Reload session/resources. |
| `session.message` | `content` (text or text/image blocks), `customType?`, `display?`, `details?`, `deliverAs?` (`steer`/`followUp`/`nextTurn`), `triggerTurn?`, `expandPromptTemplates?`, `images?`. |
| `session.setName` | `{name}` — set the session name. |
| `session.setModel` | `{provider?, model|name}` — select configured model. |
| `session.setThinking` | `{thinking|level}` — select thinking level. |
| `session.shutdown` | `{reason?}` — shut down the session. |
| `session.waitForIdle` | `{timeout_ms?}` <=30,000 — wait for idle. |
| `session.getContextUsage` | `{}` — return context usage JSON. |
| `session.getSystemPrompt` | `{}` — return the system prompt. |
| `session.getSystemPromptOptions` | `{}` — return system prompt options JSON. |
| `session.getMcpServers` | `{session?, extension?, approved?, refresh?}` — MCP server rows. |
| `session.getCommands` | `{}` — prompt/skill command rows. |
| `session.getSettings` | `{}` — redacted settings/context JSON. |
| `model.set` | `provider?`, `model` — select configured model. |
| `thinking.set` | `level` or `thinking` — select thinking level. |
| `tools.setActive` | `active: [...]`, `inactive: [...]` — set extension tool activation. |
| `tools.execute` | `tool`, `arguments` — invoke a tool through host routing. |
| `tools.getActive` | `{}` — active tool rows. |
| `tools.getAll` | `{}` — all tool rows. |
| `process.exec` | `command`, `args?`, `cwd?`, `timeout_ms?`, `max_buffer?` — bounded host process execution. |

 Unsupported operations, non-object payloads, or unauthorized extensions return
 a callback error and leave the queue untouched. `session.appendEntry` appends
 a branch-scoped custom entry (`type`/`kind`, `data` <=16 KiB); the TUI also
 surfaces a visible `Status` row titled with the `customType`, and other
 session surfaces record the entry through their append path. RPC, ask, and
 ACP drain the queue at their idle safe points and complete each drained action
 through `rpc_action_complete`/`extension_action_complete`; unsupported
 operations are explicitly rejected and completed with an error rather than
 left pending. `extension_action_take_abort(workspace)` removes queued
 `session.abort` actions under the queue lock while preserving monotonic ids.

### Registry callbacks and dynamic capabilities

A sidecar may publish capabilities out-of-band without staying resident by
sending a `registry` callback (requires manifest `registry` capability and an
enabled, trusted extension). Operations:

- `register`: payload `{kind, name, definition}` where `definition` is a JSON
  object. The host stores/replaces the entry keyed by
  `(extension, workspace, kind, name)` and answers
  `{"status":"registered","kind":...,"name":...}`.
- `unregister`: payload `{kind, name}`; answers
  `{"status":"unregistered",...}`. Removing a missing entry is an error.

 Kinds are `tool`, `command`, `shortcut`, `provider`, `mcp`, `renderer`, `flag`,
 and `pending_namespace`. Registration and decode validate every kind strictly
 (tool descriptors through `validate_extension_tool_descriptor_payload`,
 strict command/shortcut/provider/MCP/renderer payloads, exact
 `{description, type, default}` flags, and exact `{description}` pending
 namespaces); malformed rows are rejected/ignored fail-closed.
Names are bounded printable tokens (1-128; `.`/`..` rejected; no whitespace or
path control). Registry state lives under the same state root as the action
queue at `extension-registry/<sha256(workspace)>.json` with
`{format_version: 1, workspace, entries: [{extension, workspace, kind, name,
payload, updated_ms}]}`, private mode 0600, max 256 entries/1 MiB, max 64 KiB
per payload. Malformed/oversized state loads as empty and refuses mutations
until repaired. Registry rows are consumed sidecar-free, so dynamic
capabilities work even if the sidecar is not currently running.

- **Dynamic tools:** payload accepts the same strict descriptor metadata as
  `tools/list` (`description`, `parameters`, `idempotent`, `annotations`,
  `namespace`, `label`, `promptSnippet`, `promptGuidelines`, `exposure`,
  `outputSchema`, `executionMode`, `defaultActive`, `reachesTools`,
  `constrainedSampling`). `defaultActive` defaults to true for `direct` and
  `model-only` exposure and false otherwise; `defaultActive: false` keeps the
  tool out of model exposure until activated. Activation overrides live in
  `extension-registry/<sha256(workspace)>.tools.json` (`{format_version,
  workspace, tools: [{extension, tool, active}]}`) and are managed by
  `harness extension tools activate|deactivate|set-active EXT TOOL ...`.
  `harness extension tools` lists only active registered/exposed tools;
  `--all` lists every tool. Tool calls still route through `tools/call` on the
  owning sidecar (`ext__<extension>__<tool>`); manifest `tools` or `registry`
  capability is required for registry tools.
- **Dynamic commands:** payload accepts `{description, argument_hint?,
  completions?}` (optional `name` must match the entry name). Requires API v3,
  enabled/trusted, and the `commands` capability. Reserved command names are
  rejected; rows merge with manifest commands under the same deterministic
  sort/dedupe/cap.
- **Dynamic shortcuts:** payload accepts `{command}` or `{action}` (or
  `{kind, target}`), with the entry name used as the chord unless `chord` is
  present. Requires API v3 and the `commands` capability; chord validation,
  reserved chords, and conflict reporting match manifest shortcuts. Command
  targets must be declared in the manifest or registered dynamically by the
  same extension. Shortcut payloads allow only `chord`, `command`, `action`,
  `kind`, and `target` (strict fields; exactly one target; canonical chord,
  reserved chord/command, and action allowlist validation).
- **Dynamic providers:** payload is either a full provider document
  (`{providers:{id:{baseUrl, api, models}}, models?}`) or a single provider
  entry (`{baseUrl, api, models?}`) keyed by the entry name. Manifest
  `providers` capability is required. Registry entries are merged after the
  sidecar's `providers/models` document in `harness extension provider list`
  and model catalog resolution; built-in providers remain native Blood code.
  Registry provider metadata is sidecar-free; network-permission extension
  provider rows are hidden/denied unless approved, and actual sidecar spawns
  and `provider auth/login/stream` remain approval-gated (explicit `--yes` or
  Auto permission mode; switching to Ask/ReadOnly clears the provider-stream
  approval flag). Network-permission MCP registry rows are likewise hidden
  unless approved because they can spawn or connect to MCP servers.
- **Dynamic MCP servers:** payload is an MCP declaration `{name?, transport?,
  command?, args?, env?, url?, headers?, enabled?, timeout_ms?,
  protocol_version?, exposure?}`; if `name` is present it must match the entry
  name. Manifest `mcp` capability is required. Registry rows merge after the
  sidecar's `mcp/servers` document and `mcp.register`/`mcp.unregister`
  notifications; file-configured MCP servers still win by name, and
  `harness extension mcp-rows` reports source attribution
  (`extension:<id>`). `harness extension mcp-register`/`mcp-unregister` persists
  explicit per-session overrides.
- **Dynamic renderers:** the registry callback's `definition` must be a JSON
  object `{target: "tool"|"message"|"entry"|"markdown"|"component",
  capability?: "ui", operation?: "render"}` (markdown transformers register
  with operation `transform`);
  the entry `name` is supplied by the callback's top-level `name` field.
  Bare string definitions such as `"tool"` or `"message"` are rejected.
  Requires API v3, enabled/trusted, and the `ui` capability. Renderer rows
  merge with manifest renderers, sort by target/name/extension, and the first
  active row per target/name wins; `harness extension ui descriptors` renders
  the rows deterministically.
- **Dynamic flags:** payload must be a strict `{description, type, default}`
  object as described under dynamic extension flags; malformed payloads are
  rejected fail-closed. Rows are honored only for installed, enabled, trusted
  API v3+ extensions declaring `registry`; flag rows are consumed by CLI
  capture and the host `flag` read callback without spawning the sidecar.
- **Pending Code Mode namespaces:** payload is exactly `{description}` with a
  bounded non-empty description. The row advertises a namespace whose tools
  are still connecting; `harness tool list --json` merges synthetic entries
  `{name, description, parameters: "{}", exposure: "codemode", pending: true}`
  for pending namespaces not shadowed by real tools/namespaces (including
  `mcp__<ns>__`/`mcp.<ns>__` and `ext__<ns>__`/`ext.<ns>__` forms), and Code
  Mode exposes connecting metadata with retryable call errors. Rows require
  installed, enabled, trusted API v3+ extensions declaring `registry`. The
  owning extension unregisters the row after its tools register (or on
  failure).

### Inter-extension events (API v3)

Extensions declaring the `events` capability can exchange bounded JSON events
through the host callback capability `events` (an enabled, trusted API v3
extension with the exact declared capability is required):

- `emit`: payload `{topic, data}` (one JSON object <=64 KiB; bounded printable
  topic; `data` JSON <=16 KiB) appends one event and answers `{seq}` with the
  workspace's monotonic sequence number.
- `poll`: payload `{after}` (optional non-negative integer cursor) returns
  `{events, cursor}` containing at most 64 events newer than `after` emitted by
  other extensions; the caller's own events are excluded and `cursor` is the
  highest sequence scanned so callers can advance past their own events
  without skipping undelivered ones. Missing or malformed bus state returns an
  empty batch at `after`.

The durable workspace ring lives at
`extension-events/<sha256(workspace)>.json` under the extension state root
(mode 0600, exclusive lock, <=256 events, <=128 KiB file, newest kept when
trimmed). Malformed or oversized state fails closed and is never replaced.
Persistent host daemons include the next event batch in the `runtime`/`tick`
payload (`{nowMs, intervalMs, events}`, with `nowMs` wall-clock milliseconds
and `intervalMs` the tick interval in milliseconds) and advance a per-daemon
cursor; an extension is tickable when it advertises `runtime` or `events`
(`extension_tickable`). Older sidecars that ignore `events` remain compatible.

### Extension tool metadata, exposure, and orchestration

Both `tools/list` descriptors and registry `tool` definitions accept the strict
tool descriptor surface validated by `validate_extension_tool_descriptor_payload`
(used by registry decode/registration and tool loading): `description`,
`parameters` (object JSON Schema), `idempotent`, `annotations`
(`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`),
`namespace` (string or `{name, aliases?, description?, instructions?}` with
bounded identifiers/safe text), `label`, `promptSnippet`, `promptGuidelines`
(<=32 lines), `exposure` (`direct`, `model-only`, `codemode`, `deferred`,
`hidden`), `outputSchema`, `executionMode` (`parallel` or `sequential`),
`defaultActive`, `reachesTools` (`"all"` or <=64 tool names), and
`constrainedSampling`. Unknown/duplicate fields fail closed.

Exposure controls model/call visibility: `direct` is declared to the model and
directly callable; `model-only` is declared but not directly callable;
`codemode` is callable from nested/Code Mode calls; `deferred` is discovered
through `tool_search` (which searches both deferred MCP and extension tools,
returns schemas, and exposes matched names for direct calls); `hidden` is
omitted everywhere. `defaultActive` defaults to true for `direct`/`model-only`
and false otherwise; persisted activation overrides are managed by `harness
extension tools`. A tool whose name matches a built-in tool (`read_file`,
`list_files`, `write_file`, `shell`, `search`, `find`, `json`, `pick`, `diff`,
`web_search`, `codemode`, `tool_search`, `task`) is a built-in override: the
first active, non-hidden override supplies the built-in name and replaces its
schema/dispatch; later collisions fall back to `ext__<extension>__<tool>` or a
numeric suffix. Metadata catalog output (`harness extension tools --json` and
`harness tool list --json`) includes `name`, `description`, `parameters`,
`idempotent`, `label`, `exposure`, `namespace`, `annotations`,
`promptSnippet`, `promptGuidelines`, `outputSchema`, `executionMode`,
`defaultActive`, `reachesTools`, `constrainedSampling`, `builtinOverride`/
`builtin_override`, and `source`.

Before a `tools/call`, the host invokes the API v3+ sidecar hook
`tools`/`prepare_arguments` with `{tool, arguments}` (5-second timeout); a
`{arguments: object}` reply replaces the call arguments, and failures fall back
to the original arguments. Sidecars also implement `tools` operations
`update` (partial result notification), `prepare_loadout`,
`reaches_tools`, and `direct_call_error` through the SDKs/Session helpers.
Tool result envelopes accept `content` (text and image blocks),
`structuredContent`, `details`, `terminate`, `usage`, and `isError`; malformed
or oversized results fail closed.

## Hooks: events, mutation, and deny semantics

Hooks are manifest declarations (`hooks: [{event, capability?, operation?}]`)
or dynamic participation through a declared `hooks` capability when no static
hook list is present (all canonical events are dispatched with the normalized
hyphen operation). Up to 32 hooks per manifest/event dispatch bound; hook
payloads default to 256 KiB, with message lifecycle events allowing 2 MiB +
64 KiB, and each hook invocation has a 2-second per-binding timeout, a
10-second total dispatch timeout, and a 32-modification cap
(`MAX_HOOKS_PER_EVENT`); exceeding a bound fails closed for deniable events.
Dispatch order is deterministic by extension id then capability, modifications
chain in order, and a deny short-circuits immediately. Transport/protocol
errors fail closed (deny) for deniable events and fail open (allow with
recorded error) for observational events. `project_trust` decisions of
`yes`/`no` short-circuit further bindings, `user_bash` interception results
short-circuit, and `handled`/`cancel` stop the chain.

**Fleet and subagent hook boundary:** `harness each`, `harness race`, and
`task` subagent workers are driven cooperatively through `Agent.poll`, which
uses a no-op hook path: no extension hook is dispatched for those worker runs,
and hook-based modify/deny decisions do not apply to them. Single-agent
`ask`/`resume`/`tui`/`rpc`/`json-v2`/`acp` runs continue to dispatch hooks as
documented with the active approval flag; a parent session still dispatches
hooks around a `task` tool call, while the child workers themselves do not.
Extension trust, enabled/capability checks, verified entries, and permissions
are unchanged; sidecars still run under their own permission-derived Landlock +
seccomp fence (not the shell command profile), with `process` declarative.

The 53 canonical events (`HOOK_EVENT_NAMES`):

`session_start`, `session_end`, `session_shutdown`, `session_switch`,
`session_before_switch`, `session_before_fork`, `session_info_changed`,
`branch_switch`, `session_before_compact`, `session_compact`,
`session_compact_failed`, `session_before_tree`, `session_tree`, `input`,
`before_agent_start`, `agent_start`, `agent_end`, `agent_before_settle`,
`agent_settled`, `turn_start`, `turn_end`, `context`, `context_with_system`,
`message_start`, `message_update`, `message_end`, `model_request`,
`model_response`, `model_select`, `thinking_level_select`,
`before_provider_headers`, `before_provider_request`, `after_provider_response`,
`provider_stream_event`, `compaction`, `tools`, `tool_call`,
`tool_execution_start`, `tool_execution_update`, `tool_execution_end`,
`before_tool_call`, `after_tool_call`, `tool_result`, `user_shell`,
`user_bash`, `resources_discover`, `project_trust`, `mcp_servers_change`,
`cache_warming_decision`, `ui_prompt_start`, `ui_prompt_end`, `config`, `reload`.

Modifiable events (accept `modify`):

`input`, `before_tool_call`, `tool_call`, `after_tool_call`, `tool_result`,
`model_request`, `model_response`, `compaction`, `context`,
`context_with_system`, `before_provider_request`, `before_provider_headers`,
`model_select`, `thinking_level_select`, `message_update`, `tools`,
`session_before_switch`, `session_before_fork`, `session_before_compact`,
`session_before_tree`, `project_trust`, `cache_warming_decision`.

Deniable events (accept `deny`; malformed decisions deny):

`input`, `session_start`, `session_end`, `session_shutdown`,
`session_before_switch`, `session_before_fork`, `session_before_compact`,
`session_before_tree`, `project_trust`, `before_tool_call`, `tool_call`,
`after_tool_call`, `model_request`, `model_response`, `compaction`,
`user_shell`, `user_bash`.

Decision JSON is `{action: "allow"|"deny"|"modify", ...}`; `HookDecision` also
carries optional `payload`, `message`, `result`, `handled`, `continue_run`
(alias `continue`), `cancel`, `trusted`, `remember`, and `terminate` flags:

- `allow`: no change; empty payload/message. Optional flags are still honored.
- `deny`: requires a printable `message` or `reason` of 1-512 bytes; returns
  `decision: "deny"`, empty payload, and the reason as message. Deny on a
  non-deniable event is ignored as allow. A failed/malformed decision fails
  closed (deny) for deniable events and is treated as allow for observational
  events.
- `modify`: only valid for modifiable events. Canonical form
  `{action: "modify", payload: "<full replacement payload JSON>"}` validates
  the replacement payload against the event's payload schema. Direct
  shorthand shapes are accepted (including with `action: "modify"`):
  - `input`: `{text?, images?}` (validated `HookInput`);
  - `context`/`context_with_system`: `{messages?, system_prompt?}` (bounded
    `HookMessage` list; `context` forbids system messages, `context_with_system`
    requires a system first message when non-empty);
  - `message_end`: `{message: HookMessage}` (role must match the original);
  - `turn_end`/`agent_before_settle`: `{entries?, continue?/continue_run?}`;
  - `after_tool_call`/`tool_result`: partial result patches `{content?,
    uncertain?, isError?, details?, structuredContent?, usage?}` (a content
    patch clears structuredContent unless supplied; `isError` prefixes
    `ERROR`); `before_tool_call`/`tool_call`: `{arguments|input}` object;
  - `session_before_switch`/`session_before_fork`/`session_before_tree`:
    `{cancel?, skipConversationRestore?, label?}` (`cancel: true` denies;
    canonical payload replacement may change `to`);
  - `session_before_compact`: `{cancel?, summary?, compaction?,
    customInstructions?, replaceInstructions?, label?}`;
  - `project_trust`: `{trusted: "yes"|"no"|"undecided", remember?, reason?}`;
  - `resources_discover`: `{skillPaths?, promptPaths?, themePaths?}`;
  - `cache_warming_decision`: `{action: "warm"|"stop", warm?, warmCost?,
    missCost?, continuationProbability?}`;
  - `model_select`/`thinking_level_select`: `{model?, previousModel?,
    source?, thinking_level?}` / `{level?, previousLevel?}`;
  - `message_update`: `{delta?, content?}`;
  - `user_bash`: `{operations?}` or `{result?: {output?, exitCode?,
    cancelled?}}` (also `block`/`reason` denial shorthand for
    `tool_call`/`user_shell`/`user_bash`);
  - `before_agent_start`: `{message?: HookCustomMessage, systemPrompt?}`;
  - `before_provider_headers`: `{headers: {name: value,...}|"Name: value"
    lines}` (validated header names/values, <=32 headers) or a direct header
    map; `before_provider_request`: any valid non-null JSON value (non-object
    responses are accepted directly as the replacement request body, bounded
    by the hook payload limit).
  Modified payloads are validated and bounded before being applied.

Common payload structs (`extension/hooks.blood`): `HookInput {text, source,
streamingBehavior, images}`; `HookImage {type, data, mimeType}`;
`HookMessage {role, content, images, id, name, arguments, thinking,
thinkingSignature, redactedThinking}` with 1 MiB text bounds
(`MAX_HOOK_MESSAGE_TEXT_BYTES`); tool pre-events `HookToolEvent {workspace,
tool, toolName, arguments, input, callId, toolCallId, parentToolCallId,
idempotencyKey}`; tool post-events `HookToolResultEvent {..., result: {content,
uncertain, isError}, content?, details?, structuredContent?, isError?, usage?}`;
model/context `HookModelRequest {turn, model, message_count, system_prompt,
messages}`; `HookModelResponse {turn, content}`; `HookCompaction {reason,
summary, customInstructions, replaceInstructions, label, compactionSummary,
firstKeptEntryId, tokensBefore, usage}`; `HookSwitch {from, to, cancel,
skipConversationRestore, label}`; `HookTurnResult {entries, continue}`;
`HookBeforeAgentStart {messageType, prompt, images, message, systemPrompt,
systemPromptOptions}`; `HookSession {session, workspace, reason,
previousSessionFile, targetSessionFile}`; `HookSessionInfo {session, name,
workspace}`; `HookProjectTrust {cwd, workspace, trusted, decision, reason,
remember}`; `HookResourcesDiscover {cwd, workspace, reason, resources,
skillPaths, promptPaths, themePaths}`; `HookMcpServers {servers}`;
`HookUserShell {command, cwd, excludeFromContext}`; `HookProviderHeaders
{turn, provider, model, headers}`; `HookProviderStreamEvent {turn, index, kind,
delta, provider, api, model, data}`; `HookProviderResponse {status, headers}`;
`HookCacheWarming {turn, warm, model, reason, action, warmCost, missCost,
continuationProbability}`; `HookAgentSettle {status, turn, message, aborted,
entries, continue_run}`; `HookTools {turn, names, capabilities}`;
`HookToolExecutionUpdate {workspace, tool, toolName, callId, toolCallId,
parentToolCallId, args, status, delta, partialResult, result, isError,
elapsed_ms, durationMs}`; `HookModelSelect`/`HookThinkingLevelSelect`;
`HookMessageEvent {turn, index, role, content, delta, final}`;
`HookUiPrompt {reason, prompt, kind, title, result}`; `HookConfig {key,
value}`; `HookReload {reason}`.

The manager exposes `harness extension hooks [--rows|--json]` (declared
bindings) and `harness extension hooks dispatch EVENT PAYLOAD [--yes] [--json]`
for direct dispatch. Blood APIs: `run_extension_hooks(event, payload, approved)
-> HookDispatch` and `extension_hook_decision(event, payload, approved) -> str`.
`HookDispatch` carries `decision`, `payload`, `message`, `applied`,
`denied_by`, `error`, `elapsed_ns`, `result_json`, `handled`, `continue_run`,
`cancel`, `trusted`, `remember`, `resources_json`, and `skip_restore`, with
helpers `hook_dispatch_trusted`, `hook_dispatch_remember`,
`hook_dispatch_resources`, `hook_dispatch_continue`, `hook_dispatch_result`,
and `hook_dispatch_handled`.

**Agent/provider wiring:** `Agent.next_with_hooks` and provider sessions
(`ProviderSession.start_with_hooks`, `next_with_hooks`, `poll_with_hooks`,
`close_with_hooks`) dispatch hooks across the agent loop and provider stream.
Provider hooks apply validated `before_provider_headers` operations and
`before_provider_request` replacements before sending, and dispatch
`provider_stream_event` and `after_provider_response`; the agent loop
dispatches session/input/agent/message/turn/context/model/tool/settlement/
compaction events with payload limits and fail-closed semantics. Surfaces
(`ask`, RPC, ACP, TUI, SDK) enrich hook payloads with host context fields and
handle session-before, trust, resources, shell interception, and info-change
events as described below.

## Rich host-mediated UI

Extensions return validated JSON component documents for kinds `dialog`,
`picker`, `notification`, `widget`, `component`, `overlay`, `header`, `footer`,
`editor`, and `renderer`. The host validates and lays them out; sidecars never
write terminal bytes or escape sequences, and HarneSSS never hands extensions
raw terminal handles or in-process TUI objects.

Document schema (`deny_unknown_fields`):

- `version: 1`; `kind` in the allowed list; `id` token <=64 chars; `title`
  <=256 safe bytes; `text` <=8192 safe bytes; `action` <=64 safe bytes;
  optional `focus` (must name a focusable node id); optional `theme` (<=16
  unique tokens from `bg`, `fg`, `accent`, `muted`, `error`, `warning`,
  `success`, `border`, `selection`); optional `bounds {width, height}` (1-4096
  each); `children` (<=64).
- `renderer` is required only for `kind: "renderer"` and otherwise rejected:
  `{target: "tool"|"message"|"entry"|"markdown"|"component",
  name: token <=64, capability?: "ui", operation?: "render"|"transform",
  extension?: token <=64}`.
- Node kinds: `text`, `box`, `row`, `column`, `list`, `list_item`, `input`,
  `button`, `spacer`, `divider`, `table`, `table_row`, `cell`, `progress`,
  `tabs`, `tab`, `section`, `badge`, `scroll`, and `canvas`.
- `canvas` is a host-mediated arbitrary visual surface: `text` is newline
  separated rows of printable UTF-8 (no ESC, CR, tab, C0/C1 controls, DEL, or
  bidi overrides; <=8 KiB), with optional `max_width`, `percent` (<=100),
  `style`, and `theme`. Canvas nodes cannot be focusable and cannot have
  children. The host clips each row to the container/max_width/percent width
  and the layout row bound and owns all terminal styling; raw escape
  sequences never reach the output.
- Node fields: `id` (unique token <=64, not equal to document id; required
  when `focusable`), `text`/`value` <=8192 safe bytes, `label`/`placeholder`
  <=256, `focusable`/`selected`/`disabled`/`wrap`/`expanded` booleans,
  `theme` tokens, `style` in `bold`, `dim`, `underline`, `italic`, `reverse`,
  `accent`, `success`, `warning`, `error`, `muted`, `fg`, `bg`, `border`,
  `selection`, `align` in `left`/`right`/`center`, `max_width` <=4096,
  `scroll` <=1024, `percent` <=100, `children` <=64.
- Limits: total document <=65,536 bytes, <=256 nodes, depth <=12, <=64
  children per container. Safe text rejects NUL/C0 (except newline/tab), DEL
  and C1 controls, ESC, and bidi controls (`U+202A..U+202E`, `U+2066..U+2069`,
  `U+200E`, `U+200F`). Styling is semantic; hosts map tokens through the
  active theme palette.

Layout/focus routing is deterministic: focus order is depth-first through
`focusable` nodes with ids. `ui_route_key(document, focus, key)` handles
`escape` -> `cancel`; `pageup`/`pagedown` -> `scroll` on the active/first
scroll node by +/-10 clamped to 1024; `home`/`end` -> first/last focusable;
`left`/`right` on a `tab` -> tab cycling; `up`/`down`/`tab`/`backtab`/arrows ->
focus cycling with wrap; `enter` -> `select` on `list_item`, `submit` on other
nodes (using the node `value`); printable characters/space on an `input` ->
`input` action; unhandled keys report `handled: false`. `ui_layout` renders
bounded frames (CLI `ui validate`/`render` use 80x24).

CLI/API: `harness extension ui validate FILE|- [--json]` validates a document
and prints either layout lines or the normalized JSON;
`harness extension ui render EXTENSION KIND [--yes] [--json]` calls the
sidecar's `ui/render` capability and prints the validated document/layout;
`ui descriptors` lists manifest and dynamic renderer rows. Live TUI hosts route
`ui.notify`, `ui.setStatus`, `ui.setWidget`, `ui.setHeader`, `ui.setFooter`,
`ui.setTitle`, `ui.set_editor_text`/`setEditorText`, and `ui.pasteToEditor`
notifications through the UI bridge, with pending dialogs answerable from the
host.

### UI bridge operations and host context

`UiBridgeRequest` carries `id`, `method`, `timeout_ms` (default 300,000),
optional `document`, raw `payload` JSON, initiating `extension` identity, and
`expect_reply`; `UiBridgeReply` carries `cancelled`, `confirmed`, `value`, and
a JSON `payload` for query/custom replies. Dialog methods validate payload
`timeout_ms` (1–300,000) and `blocked_kind` (`""`, `permission`, `question`,
`auth`) and return `{cancelled, value}` / `{cancelled, confirmed}` or
`{action, cancelled}` for `custom`.

Bridge operations (camelCase and snake_case aliases accepted): `select`,
`confirm`, `input`, `editor`, `notify`, `setStatus`, `setWidget`, `setHeader`,
`setFooter`, `setTitle`, `set_editor_text`/`setEditorText`, `pasteToEditor`,
`getEditorText` -> `{text}`, `getToolsExpanded` -> `{expanded}`,
`setToolsExpanded` `{expanded: bool}` -> `{ok: true}`,
`setWorkingMessage` `{text}` / `setWorkingVisible` `{visible: bool}` /
`setWorkingIndicator` `{frames: [str] (<=16), interval_ms? (1–60,000)}`,
`setHiddenThinkingLabel` `{text <=256}`, `getAllThemes` -> `{themes:[{name}]}`,
`getTheme` `{name?}` -> theme definition (`name`, `appearance`, `colors`),
`setTheme` `{name}` -> `{success, error?}`, `getEditorComponent` ->
`{document?}`, `setEditorComponent` `{document?: UiDocument|null}` ->
`{ok, error?}`, `addAutocompleteProvider` `{id?}` -> `{ok: true}`,
`onTerminalInput`/`terminal_input` -> `{ok: true}` subscription, `custom`
(`{document, overlay?, overlay_options? <=4 KiB, timeout_ms?, interactive?}`),
`custom_event` (extension-side event poll returning key/mouse/paste/focus/document
or timeout), `custom_update` (validated interactive document replacement with
optional close/result), `renderer_update` (replace a live renderer document),
and `document`/`render`. Interactive `custom` returns `{ok: true, session}`
immediately; the TUI polls and forwards key/mouse events, applies updates, and
closes on timeout or result. Non-interactive custom keeps the one-shot reply.

Host-to-sidecar `ui` calls use bounded payloads and timeouts:
`autocomplete` `{lines, line, col}` -> `{prefix, items:[{value, label,
trigger?}]}` or `null` (providers stack newest-first and fall through on
null/error), `applyCompletion` `{lines, line, col, item, prefix}` ->
`{lines, line, col}`, `shouldTriggerFileCompletion` `{lines, line, col}` ->
boolean/object, and `terminal_input` `{data}` -> `{consume: bool}` (first
consuming subscription consumes the key; 150 ms timeout). The TUI host context
pins `mode: "tui"`, workspace/cwd, session name/file/dir/id, provider/model/
thinking, `hasUI`, permission mode, idle/pending flags, context usage JSON,
system prompt/options JSON, and scoped models JSON.

### Renderers, markdown transformers, entries, and components

Renderer targets are `tool`, `message`, `entry`, `markdown`, and `component`.
Manifest renderer descriptors and dynamic `renderer` registry rows merge
sidecar-free. Static renderer documents are prefetched through `ui` `render`
of kind `renderer` and applied to matching rows: `tool` matches tool rows by
title, `message` matches row kind (`message`/`all` accepted), `entry` matches
a row's title/first line (reserved name `all` matches any status/notice row),
and `component` matches rows whose title equals the descriptor name and renders
inline as a bounded block. `markdown` is served through transform callbacks
rather than a static document replacement.

Before drawing, the TUI `prepare_extension_ui_render` pass invokes dynamic
`ui` callbacks only when entry or markdown renderers are active: `ui.render`
for `entry` (payload includes `target`, `name`, `title`, `kind`, `text`,
`workspace`, `extension`) and `ui.transform` for `markdown` (`target`, `name`,
`text`, ...). Each call uses a 1 s timeout, a <=64 KiB payload and response,
and a bounded 16-entry/256 KiB cache cleared when renderer/registry state
changes. Entry handlers return a UiDocument or `{text}` (wrapped into a
document); markdown transformers return `{text}`; unknown names, invalid
payloads, oversize responses, or timeout fall back to the original row.

Static renderer prefetch (`ui.render` of kind `renderer`) sends optional
`target` and `name` hints in the request payload so one extension can serve
multiple static renderers; the host validates hints and requires the returned
renderer descriptor to match requested target/name. `renderer_update` replaces
a settled renderer document and clears cached transforms. Streaming markdown
renderers re-invoke on growth (>=16 bytes and >=250 ms throttle, forced on
finalization); static tool renderers defer while a row is streaming so the
dynamic `ui.render` path sees partial output.

Component and overlay documents use the same validation/layout rules and can
be delivered through UI bridge callbacks/notifications (`ui.document`,
`ui.render`, component/overlay) or loaded with `harness extension ui render`.
`setWidget`/`setHeader`/`setFooter` accept a component document directly or
under a `document` field as well as the older line-array fields; the host
retitles/re-kinds the validated document to `widget`/`header`/`footer` and
places it. The host loop bounds widget/header/footer/modal state to 8
documents.

## Surface integration (RPC, ask, ACP, TUI)

- **Action drain:** RPC drains the workspace action queue at idle safe points
  (before/after commands and after prompt/tool turns), and ask/ACP drain at
  their safe points; each drained action is applied or explicitly rejected and
  completed through `extension_action_complete` so `wait_ms` callers observe
  `ok`/`error`/`timeout`. Supported operations include session
  rename/message/entry/usage/compact/new/switch/fork/tree/label/abort/reload/
  model/thinking/settings/commands/MCP reads, tool activation/execution/reads,
  and bounded `process.exec`; unsupported operations are completed with an
  explicit error.
- **Hook context enrichment:** RPC/ask/ACP/TUI hook payloads are merged with
  host context fields (`mode`, `hasUI`, `workspace`, `cwd`, `session`,
  `sessionName`, `sessionFile`, `sessionDir`, `sessionId`, `provider`, `model`,
  `thinking`, `permission_mode`, `tools`, `isIdle`, `hasPendingMessages`,
  `contextUsageJson`, `systemPrompt`, `systemPromptOptionsJson`,
  `scopedModelsJson`) without overwriting fields already present.
  `session_start`/`session_end`/`session_shutdown` carry session reason and
  previous/target session files; `session_before_compact` adds usage/label when
  absent.
- **Session-before outcomes:** `session_before_switch`/`fork`/`tree` denials
  abort the transition; modifications may change `to`, set `cancel`, request
  `skipConversationRestore` (surfaces clear restored messages/last text), and
  apply a `label`. `model_select`/`thinking_level_select` include `previous`
  plus `previousModel`/`previousLevel` and can modify the target model/level.
- **User shell interception:** `user_shell` then `user_bash` receive
  `HookUserShell {command, cwd, excludeFromContext}`; a denial blocks the
  command, and a `user_bash` `result`/`operations` modification intercepts it
  with supplied output/exit status or queued operations.
- **Resources and info:** `resources_discover` modifications merge absolute
  skill/prompt/theme paths into startup/reload resolution (bounded paths and
  list sizes; missing paths fail closed). `session_info_changed` is emitted on
  session rename/name changes; `project_trust` decisions return
  `trusted`/`remember` for trust flows.

## Persistent session hosts and daemon contexts

The TUI starts one detached `extension-host` daemon per enabled, trusted
extension at session start (`harness-manager extension-host start`) and stops
them on exit or `/reload`. Each daemon owns one verified sidecar resident for
the entire session so in-memory extension state and callbacks survive across
slash commands, hooks, tool calls, provider calls, and UI renders. Intermediate
processes find the session daemon by walking process ancestry to the TUI pid
and connecting to the per-pid Unix socket under the agent/state `ext/`
directory; outside a TUI session calls fall back to the request-scoped resident
path. Each daemon has its own process so long-running calls in one extension do
not pause timers or calls in another, monitors the owning TUI pid, and aborts
its sidecar if the parent session disappears.

A sidecar advertising `runtime` receives serialized `runtime`/`tick` requests
(`{nowMs, intervalMs, events}`) while idle (default 100 ms; daemon bounds
20-5000 ms), where `nowMs` is wall-clock milliseconds, `intervalMs` is the
tick interval in milliseconds, and `events` is the next batch from the
inter-extension bus.
During a tick or ordinary call the sidecar can issue v2/v3 callbacks and
notifications. The daemon forwards UI notifications to the TUI bridge and
returns captured `ui.*`/`mcp.*` notifications to callers. Network-permission
extensions are not prewarmed before explicit approval; their daemon starts the
sidecar on the first approved request and begins ticks after that. Prewarming
skips network-permission extensions and picks the first declared safe
capability.

The daemon pins authoritative context on every call: `state.extension` always
overwrites any sidecar-supplied extension field, `hasUI` reflects the presence
of a live bridge root, and workspace/cwd/session/model context comes from the
host request context. `extension_host_context_from_payload` parses optional
caller metadata for request-scoped calls, `extension_host_context_with_extension`
pins identity for CLI/runtime callbacks, and `ExtensionHostContext` handles
legacy payloads without new fields by defaulting them. Stateful Blood
extensions use `Session.start_v3`/`Session.start` (`extension/session.blood`);
stateless `serve_main`/`serve_main_v3`/`serve_v3` extensions remain supported.

## TypeScript SDK

`sdk/typescript/` (`@harness/extension-sdk`) is a dependency-free Node ESM SDK
for sidecars (`node >= 18`). It implements HNS1 framing, schema validation
helpers, protocol v3 hello negotiation, callbacks, notifications, streaming,
and declarative/imperative extension definitions:

- framing: `encodeFrame`, `decodeFrame`, `FrameDecoder`, `crc32c`, `FrameError`
- extension definition: `defineExtension`, `createExtensionState`,
  `createExtensionServer`, `serveExtension`, `asExtension`,
  `normalizeEventName`
- session: `ExtensionSession` (`writeFrame`, `writeMessage`, `notify`,
  `callback`, `start`, `stop`)
- context `(payload, ctx, meta)`: `ctx.cwd`, `ctx.workspace`,
  `ctx.extensionId`, `ctx.getContext()`, `ctx.ui.*`, `ctx.action.*`
  (`session.*`, `model.set`, `thinking.set`, `tools.*`, `process.exec`,
  `settings.get`), and `ctx.registerTool/Command/Provider/McpServer/Renderer/
  Shortcut` plus unregister helpers. `action` and `registry` callbacks require
  the manifest to declare those capabilities.
- capability dispatch: `tools` list/call, `commands` list/call, `hooks` with
  normalized event names (`input`, `before-tool`, `after-tool`, `user-shell`,
  `user-bash`, `model-response`, and arbitrary canonical events; `tool_call` /
  `before_tool_call` map to `before-tool`, `user_bash` to `user-bash`, and
  `user_shell` to `user-shell`), `providers` models,
  `mcp` servers, `ui` render/transform, `runtime` tick (dispatching payload
  `events` and polling `events`/`poll` with a cursor), and `events` emit/poll.
  Tool results accept strings or envelopes; commands return strings or
  `{action: "prompt"|"message", text}`.

Example:

```js
import { defineExtension, serveExtension } from "@harness/extension-sdk";

const ext = defineExtension({
  extensionId: "demo-ext",
  capabilities: ["tools", "commands", "hooks", "action", "registry"],
  hooks: {
    input: (payload) => payload?.text === "deny"
      ? { action: "deny", reason: "denied by demo" }
      : { action: "allow" },
  },
  tools: [{
    name: "echo_text",
    description: "Echo text through protocol v3",
    parameters: { type: "object", properties: { text: { type: "string" } }, required: ["text"] },
    async execute(args, ctx) {
      const context = await ctx.getContext();
      const queued = await ctx.action.session.rename({ name: "Renamed by demo" });
      return { content: [{ type: "text", text: `echo:${args.text}@${context.extension}` }], structuredContent: { queued }, isError: false };
    },
  }],
  commands: [{ name: "echo", description: "Echo", handler: (args) => ({ action: "prompt", text: args }) }],
});

serveExtension(ext);
```

The SDK self-test is `/usr/bin/node sdk/typescript/self-test.mjs`; the copyable
starter is `templates/ts-plugin/` (a self-contained inline-framing entry with no
SDK import, runnable as shipped), and the end-to-end CLI integration suite is
`tests/typescript_sdk_integration.py`. TypeScript declarations live in
`sdk/typescript/index.d.ts`; the runtime is plain Node ESM, so no build step is
required. `sdk/typescript/package.json` carries `publishConfig`, repository,
and packed-files metadata; `npm pack --dry-run` is checked by
`tests/template_manifests.py`. Hosted CI lanes need Node.js at `/usr/bin/node`
to run the TypeScript integration suite.

The SDK also implements the full protocol-v3 API: unsubscribe-returning
`on`/`events.on` handlers, `defineTool` and complete tool metadata,
`prepareArguments`/`prepareLoadout`/`reachesTools`/`directCallError` hooks,
`execute(toolCallId, params, signal, onUpdate, ctx)` with best-effort
`tools/update` and result `content`/`structuredContent`/`details`/`usage`/
`terminate`/`isError` normalization, `ctx.action` (all 30 operations plus
`wait_ms`/`wait`), `ctx.sessionManager`, `ctx.modelRegistry`, `ctx.tools`/
`executeTool`, `ctx.ui` dialogs with options and `getEditorText`/
`getToolsExpanded`/`setToolsExpanded`/working-row/theme/editor-component/
autocomplete/terminal-input/custom helpers, provider auth/login/stream/refresh
and virtual models, MCP register/unregister/notifications, renderer resolver
chains, flags (`registerFlag`/`getFlag`/`getAllFlags`, declarative `flags`),
inter-extension events (`events.on`/`events.emit`, `ctx.events.emit`, runtime
tick dispatch and poll cursor), `ui.canvas`/`ui.component`, component documents
for `setWidget`/`setHeader`/`setFooter`, and pending namespaces
(`registerPendingNamespace`/`getPendingNamespaces`, declarative
`pendingNamespaces`). The self-test and CLI integration suite cover these; see
`sdk/typescript/README.md`.

## Python SDK

`sdk/python/` (`harness_ext`, standard library only, Python 3.8+) mirrors the
TypeScript SDK for Python sidecars. It implements HNS1 framing, protocol v3
hello negotiation, callbacks, notifications, streaming, and
declarative/imperative extension definitions:

- framing: `encode_frame`/`encodeFrame`, `decode_frame`/`decodeFrame`,
  `FrameDecoder`, `crc32c`, `FrameError`
- extension definition: `define_extension`, `create_extension_state`,
  `create_extension_server`, `serve`, `serve_extension`/`serveExtension`,
  `as_extension`, `normalize_event_name`/`normalizeEventName`
- session: `ExtensionSession` (`write_frame`, `write_message`, `notify`,
  `stream`, `callback`, `handshake`, `start`, `stop`)
- context `(payload, ctx, meta)`: `ctx.cwd`, `ctx.workspace`,
  `ctx.extensionId`, `ctx.getContext()`, `ctx.ui.*` (`select/confirm/input/
  editor`, `notify/setStatus/setWidget/setHeader/setFooter/setTitle/
  setEditorText/pasteToEditor`), `ctx.action.*` (`session.*`, `model.set`,
  `thinking.set`, `tools.*`, `process.exec`, `settings.get`), and
  `ctx.register_tool/command/provider/mcp_server/renderer/shortcut` plus
  unregister helpers (camelCase aliases and `ctx.registry.register/unregister`).
  `action` and `registry` callbacks require the manifest to declare those
  capabilities.
- capability dispatch: `tools` list/call, `commands` list/call, `hooks` with
  normalized event names (`input`, `before-tool`, `after-tool`, `user-shell`,
  `user-bash`, `model-response`, and all 53 canonical events; `tool_call` /
  `before_tool_call` map to `before-tool`, `after_tool_call` to `after-tool`,
  `user_bash` to `user-bash`, `user_shell` to `user-shell`), `providers`
  models, `mcp` servers, `ui` render, `runtime` tick. Protocol messages stay
  within the 1 MiB bound; oversized responses become structured errors.
  Tool results accept strings or envelopes; commands return strings or
  `{"action": "prompt"|"message", "text": ...}`.

Example:

```python
#!/usr/bin/env python3
import sys
sys.path.insert(0, "/path/to/HarneSSS/sdk/python")
from harness_ext import define_extension, serve

ext = define_extension({
    "extensionId": "demo-ext",
    "capabilities": ["tools", "commands", "hooks", "action", "registry"],
    "hooks": {
        "input": lambda payload, ctx, meta=None: (
            {"action": "deny", "reason": "denied by demo"}
            if payload.get("text") == "deny"
            else {"action": "allow"}
        ),
    },
    "tools": [{
        "name": "echo_text",
        "description": "Echo text through protocol v3",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        "execute": lambda args, ctx, meta=None: {
            "content": [{
                "type": "text",
                "text": "echo:" + args["text"] + "@" + ctx.get_context().get("extension", ""),
            }],
            "isError": False,
        },
    }],
    "commands": [{
        "name": "echo",
        "description": "Echo",
        "handler": lambda args, ctx, meta=None: {"action": "prompt", "text": args},
    }],
})

serve(ext)
```

Handlers may be sync or async and accept `(payload, ctx, meta)` with shorter
signatures tolerated. The self-test is `/usr/bin/python3 sdk/python/self-test.py`;
the copyable starter is `templates/python-plugin/` (a self-contained
inline-framing entry with no SDK import, runnable as shipped), and the
end-to-end CLI integration suite is `tests/python_sdk_integration.py`.
`harness extension init --language python` scaffolds the same starter. Entries
need a `#!/usr/bin/env python3` shebang and executable mode; the sidecar
environment's `PATH=/usr/bin:/bin` resolves Python through `/usr/bin/python3`.
The Python package metadata and wheel import surface are checked by
`tests/template_manifests.py`.

The Python SDK mirrors the full TypeScript contract with snake_case and
camelCase aliases: `define_tool`/`defineTool`, tool metadata and
`prepareArguments`/`prepareLoadout`/`reachesTools`/`directCallError` hooks,
new-signature execution with `on_update`, result normalization, `ctx.action`
with `wait_ms`, `ctx.sessionManager`, `ctx.modelRegistry`, `ctx.tools`/
`execute_tool`, UI dialog options/themes/editor/autocomplete/terminal-input/
custom helpers, provider auth/login/stream/refresh and virtual models, MCP
register/unregister/notifications, renderer resolvers, flags
(`register_flag`/`get_flag`/`get_all_flags`), `events.on`/`emit` plus
`ctx.events.emit` and runtime tick polling, `ctx.ui.canvas`/`ctx.ui.component`,
component documents for `set_widget`/`set_header`/`set_footer`, and
`register_pending_namespace`/`get_pending_namespaces` (declarative
`pendingNamespaces`). The self-test and CLI integration suite cover these; see
`sdk/python/README.md`.

## Authoring CLI and development loop

- `harness extension init [DIR] [--id ID] [--language ts|python|blood]` creates
  a starter directory (refusing to overwrite a non-empty directory): `index.mjs`
  (dependency-free executable Node ESM, mode 0755, runnable with plain Node
  >=18, protocol v3 handshake), `index.py` (self-contained standard-library
  Python 3, mode 0755, protocol v3, no SDK import), or `main.blood` (using
  `harness.extension.serve_main_v3`), `manifest.json` (API v3, capabilities
  `tools,commands,hooks,registry`, `echo` command, `input` hook, real entry
  SHA-256), `README.md`, and `package.blood` for Blood. Blood starters resolve
  `frame`, `extension`, and `sdk/ext` deps relative to the nearest checkout root
  containing all three `package.blood` markers and fail clearly when no such
  root exists. Default id derives from the directory name; invalid ids fail
  closed.
- `harness extension manifest --entry ENTRY --id ID [--version 1.0.0]
  [--api-version 3] [--capabilities CSV] [--permissions CSV]
  [--dependencies CSV] [--commands CSV] [--commands-json JSON] [--hooks CSV]
  [--hooks-json JSON] [--shortcuts-json JSON] [--renderers-json JSON]
  [--config-schema-json JSON] [--entry-point PATH] [--out FILE]` computes the
  entry SHA-256, uses `--entry-point` or the entry basename as `entry_point`,
  auto-adds required capabilities (`commands` for commands/shortcuts, `hooks`
  and each hook's capability for hooks, each renderer's capability for
  renderers), validates the manifest with the same strict decoder used by
  install, prints canonical JSON, and optionally writes it mode-0600. JSON
  flags decode typed command/hook/shortcut/renderer specs and a config-schema
  object; malformed JSON fails closed with a clear diagnostic.
- `harness extension dev DIR [--once] [--iterations N] [--interval-ms 250]
  [--seconds 30] [--json]` watches a package directory: it validates
  `manifest.json`, hashes the entry, installs or updates when the effective
  manifest hash changes (only the immutable same-version content-mismatch case
  removes and restores the prior snapshot on failed replacement), and
  reports actions as text or JSON. Defaults to 30 seconds at 250 ms intervals.
- `harness extension discover [--json] [--rows]` lists installed lock entries
  (`--rows` bounded read-only rows for the runtime `/plugins` consumer) and
  workspace `.harness/extensions/*/manifest.json` project rows with install/
  trust state. `install --project --trust-project` and workspace trust govern
  project-scoped content.
- `harness extension tools ...` lists active/all tools and persists activation
  overrides; `hooks ...` lists/dispatches hooks; `provider ...` queries
  models/auth/login/stream; `mcp-*` manages per-session server declarations;
  `ui ...` validates/renders/descriptors; `command-call` invokes extension
  commands with raw stdin arguments.
- Template starters, all runnable as shipped with real pinned SHA-256
  manifests: `templates/blood-plugin/` (buildable
  `harness.plugin_template.main` plus prebuilt `bin/template-plugin`, API v3
  manifest, `serve_main_v3`, commands/hooks), `templates/ts-plugin/`
  (dependency-free inline-framing Node ESM starter, no SDK import), and
  `templates/python-plugin/` (dependency-free inline-framing Python 3 starter,
  no SDK import; `extension init --language python` scaffolds it). The optional
  SDK packages remain available for custom entries.

## Verification and boundaries

Focused tests for the extension platform:

- `python3 tests/extension_v3_integration.py ./harness` — fixture manifest/
  install, v3 hello/echo, action queue and RPC drain, dynamic registry rows,
  tool activation, commands/shortcuts, hooks, providers, MCP, rich UI, flags,
  events, renderers, and pending namespaces.
- `python3 tests/template_manifests.py` — template zero-hash rejection, pinned
  SHA-256 matches, self-contained runnability markers and live v3 exchanges,
  plus npm pack dry-run and Python wheel/import-surface packaging checks.
- `python3 tests/typescript_sdk_integration.py ./harness` — Node SDK sidecar
  generated manifest/install, tools/commands/hooks via CLI, v3 framing.
- `python3 tests/python_sdk_integration.py ./harness` — Python SDK sidecar
  generated manifest/install, tools/commands/hooks via CLI, v3 callbacks.
- `python3 tests/extension_phase10_integration.py ./harness` — tools, hooks,
  providers, MCP, UI.
- `python3 tests/extension_commands_integration.py`, `tests/extension_shortcuts_integration.py`,
  `tests/extension_persistent_integration.py`, `tests/extension_host_callbacks_integration.py`,
  `tests/extension_integration.py`, `tests/extension_v2_integration.py`.
- `blood test app/extensions_tests.blood`, `app/extension_registry_tests.blood`,
  `app/extension_host_tests.blood`, `app/extension_hooks_tests.blood`,
  `app/extension_ui_tests.blood`, `app/extension_flags_tests.blood`,
  `app/extension_events_tests.blood`, `app/extension_mcp_tests.blood`,
  `app/ui/extension_extras_tests.blood`, `app/ui/extension_v3_tests.blood`,
  `app/ui/tui_extension_renderer_tests.blood`,
  `app/ui/tui_extension_network_tests.blood`, `app/rpc_tests.blood`,
  `extension/hooks_tests.blood`, `extension/protocol_tests.blood`,
  `extension/session_tests.blood`, `sdk/ext/ext_tests.blood`,
  `sdk/sdk_tests.blood`.
- `python3 tests/codemode_pending_integration.py ./harness-codemode` —
  pending namespace catalog/prelude/routing and retryable errors;
  `python3 tests/codemode_models_integration.py ./harness-codemode` — model
  helper wrappers; `blood test codemode/engine_tests.blood
  codemode/host_support_tests.blood` — Code Mode bounds/audit helpers.

Network and web-search permissions still require explicit approval before
spawning or streaming; project-origin plugins require trust. Extension
sidecars use their own permission-derived Landlock + seccomp fence (filesystem
and IP-network permissions enforced, process spawn declarative, fail closed if
unavailable), and fleet/race/subagent worker runs skip hook dispatch as noted
under Hooks. Remaining
external platform-runner work is tracked in [docs/parity.md](parity.md) (CI and
release workflows install Node.js for the TypeScript SDK suites), while the
extension rows for protocol
v3, host actions, dynamic registry, rich UI, TypeScript and Python SDKs, and authoring CLI
are recorded there with their verification suites.

Extensions never receive raw terminal handles or in-process TUI objects:
component, overlay, canvas, widget, and renderer output is validated and
laid out by the host, which clips rows and owns terminal styling.
