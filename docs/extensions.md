# Extensions and plugin protocol

Installed extensions are immutable, versioned sidecar binaries under the
extension store, pinned by manifest and entry SHA-256 hashes and tracked in a
mode-0600 lock file. Manifests strictly declare id, version, API version,
entry point, capabilities, declarative permissions, dependencies, config schema,
and hashes; unknown fields fail closed. The framed `HNS1` protocol has bounded
message sizes and deadlines; child environments are scrubbed.

CLI surface:

```sh
harness extension discover|list [--json]   # or top-level: harness list [--json]
harness extension commands [--rows|--json]
harness extension shortcuts [--rows|--json]
harness extension install MANIFEST ENTRY [--json] [--project]
harness extension update MANIFEST ENTRY [--json] [--project]   # or top-level: harness update ...
harness extension enable|disable|remove ID [--json]   # remove/uninstall by top level too
harness extension call ID CAPABILITY PAYLOAD [--yes] [--json]
harness extension doctor [--json]
harness extension config ID [KEY=VALUE ...] [--schema|--json|--reset]   # or top-level: harness config ID ...
harness extension config-rows
harness extension config-cycle ID KEY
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

Manifests accept API version 1 and 2. API v2 adds a `tools` capability
(`list`/`call`) demonstrated by `plugin/tool_echo` and
`tests/extension_v2_integration.py`, plus static slash-command declarations
(`commands`) demonstrated by `plugin/command_echo` and
`tests/extension_commands_integration.py`, and keyboard shortcuts/keybinding
overrides (`shortcuts`) demonstrated by
`tests/extension_shortcuts_integration.py`. The Blood SDK wraps typed
manifest/config, command, and protocol helpers. Permissions are declarative
(trusted user executables, no OS sandbox); `--trust-project`/workspace trust
governs project-scoped content.

## Extension commands (API v2)

An API v2 manifest that declares the `commands` capability may include a
bounded `commands` array of `{name, description, argument_hint, completions}`
descriptors. Command names use the content prompt ID alphabet (1-64 lowercase
letters, digits, `.`, `_`, `-`); descriptions are at most 4096 bytes, argument
hints 256 bytes, and each command may declare up to 64 completion values of at
most 256 bytes. Control characters, duplicates, declarations without the
`commands` capability, and declarations on API v1 fail closed.

The metadata is static manifest data, so `harness extension commands` and TUI
completion never spawn sidecars. Enabled, trusted extensions are flattened in
deterministic command-name/extension-id order; the first extension for a
duplicate name supplies that command. Extension commands take precedence over
prompt templates with the same ID, while resumed prompt templates become
reachable again when the extension is disabled.

Invocation sends the framed `commands` capability `call` operation with
`{"name":NAME,"arguments":RAW_TEXT}` and expects
`{"action":"prompt"|"message","text":"..."}`. Both actions inject redacted
input into the new user turn (prompt-style expansion or direct message
injection); raw arguments travel to the manager on stdin, never in argv.
Existing permission rules apply: network-permission plugins are not
auto-approved for slash commands and fail closed without explicit approval.
The TUI completes command names and per-command argument values (Tab accepts
the selected value).

## Extension shortcuts and keybindings (API v2)

An API v2 manifest that declares the `commands` capability may include a
bounded `shortcuts` array of at most 32 entries. Each entry is
`{"chord": "alt+e", "command": "echo"}` or
`{"chord": "ctrl+alt+r", "action": "reload"}`; exactly one of `command` or
`action` is required.

- `chord` uses canonical lowercase syntax: modifiers in fixed
  `ctrl+`, `alt+`, `shift+` order followed by a single lowercase `a-z`/`0-9`,
  `f1`-`f12`, or a named key (`enter`, `escape`, `tab`, `backspace`, `delete`,
  `insert`, `left`, `right`, `up`, `down`, `home`, `end`, `pageup`,
  `pagedown`, `space`). Letter and digit chords require `ctrl` or `alt`, so
  shortcuts never hijack ordinary typing. Noncanonical order, uppercase
  modifiers, unknown keys, empty segments, control bytes, and oversized chords
  fail closed with an actionable diagnostic.
- `command` must name one of the same manifest's declared `commands` and must
  not be a reserved built-in command name. `action` must be an allowed local
  built-in action (`help`, `clear`, `pick`, `plugins`, `model`, `search`,
  `next`, `prev`, `copy`, `paste`, `content`, `settings`, `theme`, `thinking`,
  `hotkeys`, `session`, `reload`, `tree`, `scoped-models`, `trust`, `mcp`).
- Duplicate chords within one manifest are rejected. Chords reserved by the
  built-in TUI (`ctrl+c`, `ctrl+o`, `escape`, `shift+enter`, `alt+up`, the
  arrow/edit keys, and the other documented built-ins) are rejected; override
  semantics for reserved built-ins are intentionally not implemented so
  built-in shortcuts keep their behavior.
- Another enabled, trusted extension claiming the same chord fails closed at
  install, update, or enable with the conflicting extension id. If a
  hand-edited or legacy lock contains a conflict, manager rows still report it
  deterministically: rows are sorted by chord then extension id, the first
  active row wins, and later rows carry `"conflict": "conflicts with <id>"`.

The manager route `harness extension shortcuts [--rows|--json]` loads enabled,
trusted manifests and emits normalized rows
`{extension, chord, kind, target, active, conflict}` without reading config
values or secrets. `harness extension commands --rows` additively includes the
same `shortcuts` array so the size-constrained runtime never parses the lock.
The TUI refreshes commands and shortcuts on startup and `/reload`; active
shortcuts map key events to `/target` through the existing submission and
command path (an extension command or a built-in action). Built-in key handlers
run first, shortcuts stay inactive while a permission decision is pending, and
conflicts surface as a bounded notice pointing at
`harness extension shortcuts --rows`. Manager failure surfaces the
`extension shortcuts unavailable; run harness doctor` notice.

## Persistent session host

The TUI starts one detached `extension-host` daemon per enabled, trusted
extension at session start (`harness-manager extension-host start`) and stops
them on exit or `/reload`. A daemon owns one verified sidecar resident for the
entire session, so in-memory extension state survives across slash commands,
hooks, tool calls, provider calls, and UI renders. Intermediate processes
(manager delegation, tool subprocesses, hooks) find the session daemon by
walking their process ancestry to the TUI pid and connecting to the per-pid
Unix socket under the agent/state `ext/` directory; outside a TUI session the
same calls transparently fall back to the request-scoped resident path.

Each daemon also drives server-initiated background work. A sidecar that
advertises the `runtime` capability in its hello response receives serialized
`runtime` / `tick` requests (`{"nowMs":...,"intervalMs":...}`) while idle
(default 100 ms). During a tick or ordinary call the sidecar can issue v2
`callback` requests (including `ui` dialogs/confirm/input/editor and
fire-and-forget UI updates) and `notification` frames. The daemon routes `ui.*`
notifications to the TUI bridge (notify/status/widget/header/footer/title/
editor updates) and returns captured `ui.*`/`mcp.*` notifications to callers.
The TUI polls the bridge while idle whenever session hosts are active.

Blood extensions can implement stateful persistent handlers with
`harness.extension.Session` (`extension/session.blood`): `Session.start`
performs the v2 hello, `next_message` exposes each request (including
`runtime.tick`), `ok`/`error` reply, `notify` emits fire-and-forget updates,
`call_host` waits for a callback response, and `ui_*` helpers build validated
UI callback payloads. Existing stateless `serve_main` extensions continue to
work unchanged and are kept resident for the session; they simply do not
receive ticks unless they advertise `runtime` and handle it.

Network-permission extensions are not prewarmed before explicit approval; their
daemon starts the sidecar on the first approved request and begins ticks after
that. Each extension has its own daemon process, so a long-running call in one
extension does not pause timers or calls in another. Session daemons monitor
the owning TUI pid and shut down and abort their sidecars if the parent session
disappears.

## Hooks, host context, and protocol v2

Framed API v2 supports bidirectional host callbacks (`callback` /
`callback_response`), fire-and-forget notifications, sequenced streaming
responses, concurrent request IDs, cancellation frames, bounded message sizes,
and restart isolation with a verified entry descriptor. Hook manifests accept
53 canonical lifecycle/agent event names covering session, agent, turn,
message, model, provider-header/request/response, tool, user-shell, input,
compaction, resource-discovery, MCP, config, and reload events; modifiable
hooks can transform input/tool/model payloads and denying hooks fail closed.
Extensions also expose provider streams, MCP registrations, session-state
hooks, and bounded JSON tool/message renderer components.

The host-context callback surface (`host`, `context`, `session`, `model`, and
`tools` capabilities) answers bounded read-only operations: `context` /
`getContext`, `session` / `getSessionState`, `model` / `getModel`, `tools` /
`listTools`, and `cwd`. Payloads carry workspace, cwd, session name/file,
provider/model/thinking, `hasUI`, and exposed tool names; unknown or
unauthorized callback operations return a structured callback error rather
than terminating the resident sidecar. Extension UI components are host
mediated: extensions return bounded JSON dialogs/pickers/renderers and never
receive terminal handles; RPC mode implements `select`, `confirm`, `input`,
`editor`, `notify`, `setStatus`, `setWidget`, `setTitle`, and
`set_editor_text` request methods with timeout defaults.

Remaining platform-dependent or design-sensitive work (runtime model-schema
registration for extension tools, dynamic command/provider registration after
launch, extension-initiated session replacement/compaction control from inside
a TUI hook, and external platform runners) is tracked in `docs/parity.md`.
