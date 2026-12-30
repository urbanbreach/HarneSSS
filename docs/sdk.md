# Blood SDK

HarneSSS is consumable as a Blood library in addition to its CLI, RPC, and ACP
boundaries. `harness.sdk` (`sdk/sdk.blood`) provides a high-level embedded
agent session plus the lower-level agent/app helpers used by the CLI itself.

## High-level session

`AgentSession` owns one in-process conversation: its provider config, model and
thinking selection, tools, resolved resources, event journal, queue state, and
optional persistent `SessionManager`.

```blood
provide { std.sys.Host, std.os.Libc } {
    let options = harness.sdk.AgentSessionOptions {
        workspace: workspace,
        config: .Some(config),                  // explicit provider config
        thinking: .Some("low"),
        resource_loader: .Some(harness.sdk.ResourceLoader.inline([])),
        include_tools: ["echo_custom"],
        custom_tools: [harness.sdk.CustomTool {
            name: "echo_custom",
            description: "Echo custom tool arguments",
            parameters: "{\"type\":\"object\",\"properties\":{\"text\":{\"type\":\"string\"}},\"required\":[\"text\"]}",
            handler: my_echo_handler,
        }],
        approve_all: true,
    }
    let .Some(session) = harness.sdk.AgentSession.create(move options) else { return }
    let subscription = session.subscribe(my_pure_listener)
    let run = session.prompt("use the echo tool")
    // run is a harness.sdk.SdkRun: status, text, error, turns, messages, tokens
    let _ = session.dispose()
}
```

`AgentSession.create` returns `Option<AgentSession>`. `AgentSession` owns its
live provider session and is consumed by `dispose`; callers must dispose it.

### Options

`AgentSessionOptions` fields (all defaulted except workspace/config when
needed):

| Field | Meaning |
|---|---|
| `workspace` | Workspace root; defaults to the process `PWD`. |
| `config` | Explicit `harness.provider.ProviderConfig`. When provided it wins over provider/model re-selection (model/thinking options still apply). |
| `model_runtime` | `ModelRuntime` wrapper carrying a config plus registry. |
| `registry` | Explicit `ModelRegistry`; otherwise loaded from the catalog. |
| `settings` | Optional `SettingsManager`; its runtime-mutable fields apply to the config. |
| `provider` / `model` / `thinking` | Model selection using the catalog (`resolve_model_choice`), or overrides when a config is supplied. Provider switching needs a catalog/built-in provider and saved/env/local credentials; explicit configs are never silently rebuilt. |
| `system_prompt` / `append_system_prompt` | Process-local system prompt replacement/append (`ProviderConfig.with_system_prompt` / `with_append_system_prompt`). |
| `resource_loader` | `ResourceLoader`; defaults to standard discovery. |
| `session_manager` | `SessionManager`; defaults to `SessionManager.in_memory`. |
| `include_tools` / `exclude_tools` / `no_tools` | Tool allow/deny filters, validated like the CLI/RPC filters, plus custom tool names. |
| `custom_tools` | In-process `CustomTool` list (see below). |
| `runtime_capabilities` | When true, replace `config.capabilities` with the workspace's runtime capabilities before adding custom tools. |
| `approve_all` | Automatic approval policy for `Permission` events in `prompt`; `step` leaves decisions to the caller. |
| `extension_hooks` | Default true: route non-custom hook events through `harness.app.extension_hook_decision`, which dispatches installed extension hooks. |
| `hook_override` | Optional pure `fn(str, str) -> str` returning a hook decision JSON string; replaces default extension dispatch when set. |
| `scoped_models` / `default_tools` / `mode` | `scoped_models` restricts selectable model ids; `default_tools` seeds the active tool filter; `mode` sets the host context mode string (default `"print"`). |

When `config` and `model_runtime` are absent, the session loads the workspace
provider through `harness.app.load_provider`. On resume, the session restores
the stored model and thinking level unless `model`/`thinking` options override
them.

### Session storage

`SessionManager` is authoritative for durable context:

- `SessionManager.in_memory(secrets)` — no files; session history/tree are
  derived from the live agent snapshot.
- `SessionManager.persistent(label, resume, session_dir, secrets)` — opens or
  creates a session under the session root or explicit `session_dir`. `resume`
  requires existing state. The manager owns the `SessionStore`, active leaf, and
  persisted tree.
- Helpers: `is_persistent`, `storage`, `label`, `session_dir`, `resumed`,
  `initialized`, `log_path`, `snapshot_path`, `secrets`, `take_resume_state`,
  `tree`, `record`, `flush`, `initialize`, `select_leaf`, `append_entry`,
  `append_custom_message`, `custom_messages`, `set_label`, `set_session_name`,
  `open`, `continue_latest`, `list_all`, `list`, and `fork`.

The session path is flushed after every agent step (`record` + `flush`), with
forced snapshots on terminal, permission, and tool-result events. Transient
settings and provider configs are not written into persisted session files
beyond the snapshot fields owned by `AgentState`.

### Prompting and controls

All methods take a mutable session receiver (dot-call) and return typed values:

| Method | Behavior |
|---|---|
| `prompt(input) -> SdkRun` | Appends a user message, runs the agent loop through `Done`/`Error`/`Cancelled` including queued steering/follow-up turns, and returns the final `SdkRun`. |
| `prompt_with_images(input, images) -> SdkRun` | Same with image blocks. |
| `prompt_with_hooks(input, hooks) -> SdkRun` | Same, using a caller-supplied `(str, str) -> str` hook callback. |
| `begin_turn(input) -> bool` | Starts one user turn without running it; use with `step` for host-driven execution. |
| `step() -> SessionEvent` | Runs one `Agent.next_with_hooks` iteration, persists, emits events, and consumes at most one queued turn after `Done`. Returns the wrapped `.Agent { event }`. `step_with_hooks` supplies a custom callback. |
| `decide(approve) -> bool` | Answers a pending `Permission` event after `step` returned one. |
| `abort() -> bool` | Aborts the live provider session, cancels the agent, and marks the turn aborted; the next step/prompt emits `Cancelled`. |
| `compact(instructions) -> bool` | Runs `Agent.compact_now`; emits a manual `Compaction` event and persists the snapshot. |
| `set_model(model) -> bool` | Validates the model id, updates the config, re-resolves thinking effort/sampling, and flushes the snapshot. |
| `set_thinking_level(level) -> bool` | Validates a thinking level, resolves it for the active model, and flushes the snapshot. |
| `set_system_prompt` / `set_append_system_prompt` | Update the process-local prompt and refresh the system message. |
| `set_tools(include, exclude, no_tools) -> bool` | Update the active tool filter. |
| `reload_resources() -> bool` | Re-run the configured `ResourceLoader` and replace instruction blocks. |
| `steer(input)` / `follow_up(input)` | Queue a steering or follow-up turn (non-empty input), emitting `Queue`. Steering takes priority when a run finishes. |
| `steer_result(input)` / `follow_up_result(input) -> str` | Same, returning `"queued"` when a run is active or `"handled"` when idle (and emitting `Queue`/`QueueUpdate`). |
| `clear_queue` / `pending_queue` | Clear or inspect queued steering/follow-up inputs. |
| `is_idle() -> bool` | True when no turn/run/provider operation is active. |
| `wait_for_idle(timeout_ms?) -> bool` | Polls until idle or the timeout expires (0 returns immediately when busy). |
| `get_last_assistant_text() -> str` | Last non-empty assistant text, redacted with session secrets. |
| `set_session_name(name) -> bool` | Update the session label and persist it. |
| `shutdown() -> bool` | Abort the live provider and persist/close the session. |

State accessors: `workspace`, `config`, `model`, `provider`, `thinking_level`,
`available_thinking_levels`, `system_prompt`, `messages`, `state`
(`AgentState` from `Agent.snapshot`), `stats` (`SessionStats`), `tree`,
`leaf`, `session_tree`, `session_label`, `log_path`, `snapshot_path`,
`is_persistent`, `active_tool_names`, `registry`, `model_runtime`,
`resource_loader`, `loaded_resources`, `custom_tools`, `session_manager`.
`messages` includes the system message, matching `Agent.messages` and
`SdkRun.messages`.

### Typed events and subscriptions

`SessionEvent` variants:

- `SessionStart`, `SessionEnd`
- `AgentStart`, `AgentEnd { status }`, `Settled { status }`,
  `AgentSettled { status }`
- `UserMessage { text }`, `Queue { steering, follow_up }`,
  `QueueUpdate { steering, follow_up }`
- `MessageUpdate { delta }`, `ToolExecutionStart { name, arguments }`,
  `ToolExecutionUpdate { name, content }`, `ToolExecutionEnd { name,
  content }`, `Compaction { reason, summary_upto, changed }`, `Retry {
  attempt, message }`
- `Agent { event: harness.agent.AgentEvent }` — every agent event (`Pending`,
  `Thinking`, `Text`, `Retry`, `Usage`, `Compaction`, `Permission`,
  `ToolResult`, `Done`, `Error`, `Cancelled`)

Helpers: `session_event_name`, `session_event_terminal`, `session_event_agent`.

- `subscribe(listener: fn(SessionEvent) -> ()) -> u64` registers a stored
  listener id (1-based index) and returns it.
- `unsubscribe(id) -> bool` removes it; ids after it shift.
- `listener_deliveries()` counts listener invocations.
- `events() -> [SessionEvent]` reads the append-only journal; `take_events()`
  drains it; `event_count()` counts it.

Blood closures can only be passed inline, so stored subscribers are pure
function pointers (`fn(SessionEvent) -> ()`), useful for assertions and
observers. Effectful streaming hosts should consume `events()`/`take_events()`,
drive `step`/`step_with_hooks`, or use the RPC/ACP boundaries.

### Custom tools and hook dispatch

`CustomTool { name, description, parameters, handler }` registers an in-process
tool whose schema is exposed to the provider through
`Capabilities.extension_tools` and whose execution is carried out through the
`Agent.next_with_hooks` seam:

- `before_tool_call` for a registered, enabled custom tool returns a scoped
  denial marker so the core agent does not route it to an external capability.
- `after_tool_call` recognizes that marker, invokes
  `handler(workspace, arguments_json) -> CustomToolResult`, and returns a hook
  modification with the result content/uncertainty. The host callback then
  sees the synthetic `after_tool_call` event, and `tool_result` extension hooks
  still observe/modify the final result.

Rules and boundaries:

- Names: 1..64 ASCII letters/digits/`_`/`-`; rejected if they are reserved
  built-ins or start with `ext__`/`mcp__`.
- `parameters` must be a JSON object, <= 64 KiB.
- Handler type is a pure function pointer `fn(str, str) -> CustomToolResult`
  (Blood stored callbacks cannot declare effects). Handlers receive the
  workspace and canonical JSON arguments. Use built-in tools, capability
  extensions, or a host hook callback via `prompt_with_hooks` for host effects.
- Tool filters accept custom tool names in addition to the built-in and
  `ext__`/`mcp__` names.
- `CustomToolResult` helpers: `ok(content)`, `err(content)`,
  `uncertain(content)`.

Extension hooks seam:

- Default sessions call `harness.app.extension_hook_decision` for every hook
  event, preserving existing extension plugin hook dispatch and approvals.
- Set `extension_hooks: false` to run without extension hooks, or
  `hook_override` to provide a pure decision function (`hook_allow_decision()`
  returns the allow JSON).
- `prompt_with_hooks` and `step_with_hooks` accept a full Blood callback
  `(event, payload) -> decision_json`, which can combine custom policy with
  `harness.app.extension_hook_decision(event, payload, approved)`.

### Resource loading

`ResourceLoader` fields: `discover`, `include_context_files`, `no_skills`,
`no_prompt_templates`, `no_extensions`, `no_themes`, `custom_blocks`, plus
`extension_factories`, `inline_extensions`, `additional_extension_paths`,
`builtin_extensions`, `replaceable`, and `builtin`.

- `ResourceLoader.default()` / `default_resource_loader()` /
  `DefaultResourceLoader.new()` use the manager/content resolution path
  (`harness.app.resolve_blocks_timeout_with_context`, `prompt_commands`,
  `list_content_rows`) and apply the same instruction filters as the CLI.
- `ResourceLoader.inline(blocks)` skips workspace discovery and uses only
  explicit `InstructionBlock`s (useful for deterministic tests and embedded
  hosts).
- `with_extra_block(loader, block)` appends a custom block;
  `with_extension_factory`, `with_inline_extension`, `with_extension_path`,
  `with_builtin_extension`, `with_replaceable`, and `with_builtin` add
  extension/resource loader configuration.
- Built-in extension factories: `create_codemode_extension()`,
  `create_tool_search_extension()`, and `create_mcp_extension()` return
  `InlineExtension` descriptors (`name`, `kind`, `source`, `path`, `tools`,
  `commands`, `flags`, `active`, `builtin`, `replaceable`,
  `connects_on_start`).
- `load(loader, workspace) -> LoadedResources` returns `resolve_ok`, filtered
  `blocks`, `prompt_commands`, `content_rows`, and raw listing text/truncation.
  A failed resolution makes `AgentSession.create` return `None`.

### Settings, model runtime, and registry

- `SettingsManager.in_memory()` provides defaults; getters/setters include
  `with_provider`, `with_base_url`, `with_model`, `with_thinking`,
  `with_permission_mode`, `with_timeout_ms`, `with_context_window`,
  `with_compaction`, `theme`/`with_theme`, `scoped_models`/`with_scoped_models`
  /`with_scoped_model`, `default_tools`/`with_default_tools`,
  `enable_skill_commands`/`with_enable_skill_commands`,
  `packages`/`with_packages`, `extensions`/`with_extensions`, and
  `sandbox`/`with_sandbox`.
- `SettingsManager.disk(workspace)` builds a redacted view from the user and
  workspace config snapshots (secrets stay with provider credentials).
- `SettingsManager.apply(config)` applies model, thinking, timeout, context
  window, and compaction thresholds to a config.
- `ModelRegistry`: `model_registry()` snapshot of bundled/loaded entries and
  provider profiles; `lookup(provider, id)`, `resolve(pattern, provider_hint)`,
  `thinking(provider, id, level)`; `thinking_levels()` returns
  `["off", "minimal", "low", "medium", "high", "xhigh", "max"]`.
- `ModelRuntime`: `from_config(config, registry)`, `load(workspace)` (via
  `harness.app.load_provider`), `provider`, `model`, `thinking`,
  `with_model`, `available_thinking_levels`. Passed via
  `AgentSessionOptions.model_runtime` or obtained from `session.model_runtime()`.

### Session runtime wrapper

`AgentSessionRuntime` wraps one `AgentSession` for embedded hosts that switch
conversations: `AgentSessionRuntime.new(session)` constructs it,
`session()`/`active_session()`/`into_session()`/`take_session()` access the
inner session, and `new_session(name?, resume?)`, `switch_session(target,
resume?)`, `fork(name?, entry?)`, and `import_from_jsonl(path)` return an
updated runtime after applying the transition (errors are emitted as session
action errors). Pass-through helpers mirror the session surface: workspace,
config, model, provider, thinking level, messages, state, stats, system
prompt, idle/events, session manager, loaded resources, extensions, scoped
models, `get_last_assistant_text`, `wait_for_idle`, prompt/step, steering/
follow-up result helpers, abort, compact, model/thinking setters, and
`dispose`.

### Hook context population

SDK hook callbacks receive payloads enriched with `mode`, `sessionDir`,
`sessionId`, `isIdle`, `hasPendingMessages`, `contextUsageJson`,
`systemPrompt`, `systemPromptOptionsJson`, `scopedModelsJson`, plus workspace/
cwd/provider/model/thinking/tools/permission mode fields; existing payload
fields are preserved. Custom-tool and extension-hook dispatch share the same
enriched context and fail-closed parsing.

## Existing low-level helpers

The original helpers remain available over the public core/app API:

| Concern | Public API |
|---|---|
| Agent loop | `harness.agent.Agent.new`, `Agent.resume`, `Agent.next`, `Agent.next_with_hooks`, `Agent.decide`, `Agent.follow_up`, `Agent.cancel`, `Agent.with_model`, `Agent.with_thinking`, `Agent.with_instructions`, `Agent.compact_now`, `Agent.snapshot`, `Agent.close` |
| Events | `harness.agent.AgentEvent` (`Pending`, `Thinking`, `Text`, `Retry`, `Usage`, `Permission`, `ToolResult`, `Done`, `Error`, `Cancelled`) |
| Provider config | `harness.provider.ProviderConfig.openai`, `.anthropic`, `.fake`, `.with_model`, `.with_thinking`, `.secrets`, `.valid_model` |
| Tools | `harness.tools.schemas_for`, `parse_action_for`, `start_action_for`, `Capabilities`, `CapabilitySpawn` |
| Durable sessions | `harness.app.SessionStore.open`, `.initialize`, `.record`, `.flush`, `.disabled_with_secrets`; `harness.session.AgentState`, `redact_agent_state` |
| Convenience | `SdkRun`, `SdkProvider`, `SdkToolOutcome`, `run_prompt`, `provider_catalog`, `open_session_state`, `flush_session`, `resolve_resources`, `instruction_blocks`, `tool_names`, `run_tool`, `event_name`, `event_terminal`, `event_json`, `set_model`, `set_thinking`, `snapshot` |

`run_prompt` remains a single-shot helper over `Agent.next_with_hooks` for
hosts that only need one prompt with an explicit approval policy.

## Extension authoring helpers (Blood)

`sdk/ext/` (`harness.sdk.ext`, depending only on `harness.frame` and
`harness.extension`) builds and validates the sidecar protocol shapes used by
Blood plugins so authors do not repeat framing or descriptor rules; the main
`harness.sdk` package adds `extension_manifest_json` plus the agent/app helpers:

- framing: `extension_request_frame`/`_for`/`_v3_frame`,
  `extension_response_frame`/`_for`/`_v3_frame`,
  `extension_callback_request_frame`/`_v3_frame`,
  `extension_callback_response_frame`, and matching decoders
- manifest: `extension_manifest_json` (returns canonical validated JSON)
- tools: `tool_descriptor`, `tool_descriptor_with_metadata`,
  `tools_list_payload`, `tool_call_payload`, `tool_result_text`,
  `tool_result_with_metadata`, `tool_result_text_with_metadata`,
  `tool_callback_operation_allowed`, `tools_update_descriptor`,
  `tools_update_callback_frame`
- commands/UI: `command_descriptor`, `command_descriptor_with_completions`,
  `command_call_payload`, `command_prompt_result`, `command_message_result`,
  `ui_component_descriptor`, `ui_operation_allowed`, `ui_payload_descriptor`,
  `ui_callback_frame`, `ui_notification_payload`
- v3 callbacks: `action_operations`, `action_operation_allowed`,
  `action_payload_descriptor`, `action_queued_response`,
  `action_callback_frame`, `action_wait_descriptor`,
  `action_wait_callback_frame`, `registry_kind_allowed`, `registry_name_valid`,
  `registry_register_descriptor`, `registry_register_callback_frame`,
  `registry_unregister_descriptor`, `registry_unregister_callback_frame`,
  `host_capability_allowed`, `host_callback_frame`,
  `settings_get_callback_frame`, `flag_callback_frame`,
  `process_exec_callback_frame`, `events_emit_callback_frame`,
  `events_poll_callback_frame`, `mcp_servers_callback_frame`,
  `provider_models_callback_frame`, `provider_unregister_callback_frame`
- conformance test harness: `ExtensionFixtureCase`, `conformance_fixtures`,
  `conformance_request_frame`, `conformance_v3_fixtures`,
  `conformance_v3_request_frame`, `conformance_matches`

The protocol itself (`extension/protocol.blood`, `extension/serve.blood`,
`extension/session.blood`) exposes `serve_v2`/`serve_v3` and
`Session.start_v3`, plus `Session.action`/`action_wait`/`action_with_wait`,
`Session.registry`/`register`/`unregister`, `Session.context`/`session`/
`model`/`tools`/`tools_execute`/`settings_get`/`flag`/`process_exec`,
`Session.events_emit`/`events_poll`, `Session.providers_*`/
`virtual_model_*`/`mcp_*`, `Session.tools_update` and tool callback responses
(`prepare_arguments`, `loadout`, `reaches`, `direct_call_error`), and
dialog/UI helpers (`ui_select_with_options` and siblings, `ui_get_editor_text`,
`ui_get_tools_expanded`/`set_tools_expanded`, working-row/hidden-thinking
setters, `ui_get_all_themes`/`get_theme`/`set_theme`, editor component
get/set, `ui_add_autocomplete_provider`, `ui_on_terminal_input`, `ui_custom`).
`registry_kind_allowed` accepts all eight registry kinds. `serve_main` and
`Session.start` remain v1/v2-compatible; `serve_main_v3` is the protocol v3
entry-point wrapper. The authoring CLI (`harness extension init`, `manifest`,
`dev`) scaffolds and validates API version 3 packages (`init` supports `ts`,
`python`, and `blood`); see [plugin-authoring.md](plugin-authoring.md) and
[extensions.md](extensions.md) for the full v3 wire contract, action whitelist,
dynamic registry kinds, hook semantics, and rich UI schema.

Copyable starters (runnable as shipped, with real pinned SHA-256 manifests):

- `templates/blood-plugin/` — buildable `harness.plugin_template.main` plus
  prebuilt `bin/template-plugin` (`serve_main_v3`, tools/commands/hooks,
  manifest, README).
- `templates/ts-plugin/` — self-contained inline-framing Node ESM starter (no
  SDK import; the TypeScript SDK remains available for custom entries).
- `templates/python-plugin/` — self-contained inline-framing Python 3 starter
  (no SDK import; `extension init --language python` scaffolds it).

Conformance fixture data is recorded in `evidence/phase10/sdk-conformance.json`.
Template manifests pin the exact shipped entry bytes; regenerate a manifest
after editing or rebuilding an entry with
`harness extension manifest --entry ... --id ...`. `tests/template_manifests.py`
checks zero-hash rejection, hash matches, self-contained runnability markers,
live v3 exchanges, and SDK packaging (`npm pack --dry-run`, wheel/import
surface).

## TypeScript / Node extension SDK

`sdk/typescript/` (`@harness/extension-sdk`, dependency-free Node ESM,
`node >= 18`) is the sidecar SDK for non-Blood languages. It implements the
HNS1 framed transport (CRC32C header encode/decode and incremental
`FrameDecoder`), protocol v3 hello negotiation, callback/notification/stream
handling, and a declarative or imperative extension model:

```js
import { defineExtension, serveExtension } from "@harness/extension-sdk";

const extension = defineExtension({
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
      const info = await ctx.getContext();
      const queued = await ctx.action.session.compact({ session: "demo" });
      return {
        content: [{ type: "text", text: `echo:${args.text}@${info.workspace}` }],
        structuredContent: { queued },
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

Handler context (`ctx`) provides `getContext()`, session/model/tool reads
(`sessionManager`, `modelRegistry`, `tools`, `executeTool`), host-mediated UI
dialogs with `{timeout?, timeout_ms?, signal?, blockedKind?, blocked_kind?}`
plus `getEditorText`/`getToolsExpanded`/`setToolsExpanded`/working-row/
hidden-thinking/theme/editor-component/autocomplete/terminal-input/custom
helpers and fire-and-forget notifications, `action.*` wrappers for all 30
whitelisted host actions with `wait_ms`/`wait` and `action.settings.get()`,
`exec`/`sendMessage`/`appendEntry`/`appendUsage`/session controls, and
`registerTool/Command/Shortcut/Provider/McpServer/Renderer` / unregister
helpers. `defineTool` normalizes full tool metadata; tool hooks
(`prepareArguments`, `prepareLoadout`, `reachesTools`, `directCallError`),
new-signature `execute(toolCallId, params, signal, onUpdate, ctx)`, result
fields (`structuredContent`, `details`, `usage`, `terminate`, `isError`),
unsubscribe-returning `on`, provider auth/login/stream/refresh, virtual
models, MCP register/unregister/notifications, and renderer resolvers are
supported. Hooks are normalized from snake_case to protocol operations
(`before_tool_call` -> `before-tool`). Manifest declarations must include
`action` and/or `registry` for those callbacks to be authorized. See
`sdk/typescript/README.md`.

Exports include `encodeFrame`, `decodeFrame`, `FrameDecoder`, `crc32c`,
`FrameError`, `defineExtension`, `createExtensionState`,
`createExtensionServer`, `serveExtension`, `ExtensionSession`,
`normalizeEventName`, `ACTION_OPERATIONS`, and `REGISTRY_KINDS`; TypeScript
declarations are in `sdk/typescript/index.d.ts`. The SDK self-test is
`/usr/bin/node sdk/typescript/self-test.mjs`, the end-to-end CLI suite is
`tests/typescript_sdk_integration.py`, and `templates/ts-plugin/` is the
self-contained copyable starter. `sdk/typescript/package.json` declares
`publishConfig`, repository metadata, and the packed `files` list (excluding
the self-test); `tests/template_manifests.py` runs `npm pack --dry-run` when
npm is available.

Extras APIs (same wire contract as the Python SDK; see
`sdk/typescript/README.md`):

- **Flags:** declarative `flags` (array or map) or
  `ext.registerFlag(name, {description, type: "boolean"|"string", default})`;
  `await ext.getFlag(name)` calls host `context`/`flag` and falls back to the
  local default on error/absence; `await ext.getAllFlags()` returns every
  flag's effective value. Registration queues a `registry` `flag` entry
  (host requires enabled/trusted API v3+ with declared `registry`); host-side
  reserved built-ins and registered-type override checks apply.
- **Events:** `ext.events.on(topic, handler)` / `ext.events.emit(topic, data)`
  (and `ctx.events.emit`); handlers run locally first with
  `(data, ctx, {topic})`. During `runtime` `tick` the SDK dispatches payload
  `events`, polls host `events`/`poll` with the stored cursor, advances the
  cursor, and dispatches returned events before tick handlers. Event handlers
  auto-add `events` and `runtime` capabilities.
- **Renderers/transforms/components:** `ext.registerEntryRenderer(name, fn)`,
  `registerMessageRenderer`, `registerComponent`,
  `registerMarkdownTransformer(fn, {name?})`; `ctx.ui.component(doc)` and
  `ctx.ui.canvas(rows, options)`; component docs passed directly or as
  `{document}` to `ctx.ui.setWidget`/`setHeader`/`setFooter` (host re-kinds
  and places them); `ctx.ui.document(doc)` for component/overlay docs;
  static renderer prefetch sends `target`/`name` hints.
- **Pending namespaces:**
  `await ctx.registerPendingNamespace({name, description}, ready, options?)`
  (or `ext.registerPendingNamespace`) returns `{name, description, status:
  "settled"|"rejected", registered, error}`; it registers `pending_namespace`,
  awaits `ready` (or resolved value), registers returned tools via
  `registry`/`tool`, and unregisters the pending row afterwards (including
  rejections). `ext.getPendingNamespaces()` returns local status; declarative
  `pendingNamespaces` flushes at the first host request. Host shadowing includes
  `mcp__<ns>__`/`mcp.<ns>__` and `ext__<ns>__`/`ext.<ns>__`; rows require an
  enabled/trusted API v3+ extension declaring `registry`.

## Python extension SDK

`sdk/python/` (`harness_ext`, standard library only, Python 3.8+) mirrors the
TypeScript SDK capability set: HNS1 framing (`encode_frame`, `decode_frame`,
`FrameDecoder`, `crc32c`, `FrameError`), protocol v3 hello negotiation,
`ExtensionSession` with callback request/response, notifications and streams,
and declarative or imperative extension definition through
`define_extension(spec_or_setup)` / `serve(api)`:

```python
#!/usr/bin/env python3
import sys
sys.path.insert(0, "/path/to/HarneSSS/sdk/python")
from harness_ext import define_extension, serve

extension = define_extension({
    "extensionId": "demo-ext",
    "capabilities": ["tools", "commands", "hooks", "action", "registry"],
    "hooks": {
        "tool_call": lambda payload, ctx, meta=None: {
            "action": "deny", "reason": "denied by demo",
        } if payload.get("arguments", {}).get("text") == "deny" else {"action": "allow"},
    },
    "tools": [{
        "name": "echo_text",
        "description": "Echo text through protocol v3",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        "execute": lambda args, ctx, meta=None: {
            "content": [{
                "type": "text",
                "text": f"echo:{args['text']}@{ctx.get_context()['workspace']}",
            }],
            "isError": False,
        },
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

Handlers receive `(payload, ctx, meta)` (shorter signatures are accepted; async
handlers are resolved too). Context helpers provide `ctx.getContext()`, session/
model/tool reads and `ctx.execute_tool()`, host `ctx.ui.select/confirm/input/
editor` callbacks with dialog options, `getEditorText`/`getToolsExpanded`/
`setToolsExpanded`/working-row/hidden-thinking/theme/editor-component/
autocomplete/terminal-input/custom helpers and fire-and-forget notifications,
`ctx.action.*` queued callbacks for all 30 host actions with `wait_ms` plus
`ctx.action.settings.get()`, `ctx.exec`/`send_message`/`append_entry`/
`append_usage`/session controls, and `ctx.register_tool/command/shortcut/
provider/mcp_server/renderer` / unregister helpers (snake_case and camelCase
aliases). `define_tool`/`defineTool` accept full tool metadata, tool hooks,
new-signature execution with `on_update`, and result normalization; provider
auth/login/stream/refresh, virtual models, MCP register/unregister/
notifications, renderer resolvers, and unsubscribe-returning `on` are
mirrored. See `sdk/python/README.md`.
Hooks match the same wire operations as the TypeScript SDK
(`before_tool_call`/`tool_call` -> `before-tool`, `after_tool_call` ->
`after-tool`, `user_shell` -> `user-shell`, `user_bash` -> `user-bash`, other
canonical events replace `_` with `-`), and manifests must declare `action`
and/or `registry` for those callbacks to be authorized. Sidecars need an
executable entry with a `#!/usr/bin/env python3` shebang; the host's scrubbed
`PATH=/usr/bin:/bin` resolves `/usr/bin/python3`.

The Python SDK self-test is `/usr/bin/python3 sdk/python/self-test.py`, the
end-to-end CLI suite is `python3 tests/python_sdk_integration.py ./harness`,
and `templates/python-plugin/` is the self-contained copyable starter;
`harness extension init --language python` scaffolds the same shape.
`sdk/python/pyproject.toml` carries build metadata for the `harness_ext`
module, and `tests/template_manifests.py` checks the pyproject metadata, wheel
build, and installed/repository import surfaces when pip is available.

Extras APIs (snake_case with camelCase aliases; see
`sdk/python/README.md`):

- **Flags:** declarative `flags` or
  `ext.register_flag(name, {"description", "type", "default"})`;
  `ext.get_flag(name)`/`getFlag` calls host `context`/`flag` with local
  default fallback; `ext.get_all_flags()` returns effective values.
- **Events:** `ext.events.on(topic, handler)` / `ext.events.emit(topic, data)`
  and `ctx.events.emit`; local handlers run first with `(data, ctx,
  {"topic"})`. Runtime ticks dispatch payload `events`, poll
  `events`/`poll` with the stored cursor, and dispatch returned events before
  tick handlers; event handlers auto-add `events` and `runtime` capabilities.
- **Renderers/transforms/components:** `register_entry_renderer`,
  `register_message_renderer`, `register_component`,
  `register_markdown_transformer(fn, {"name": ...})`; `ctx.ui.canvas(rows,
  options)` and `ctx.ui.component(doc)`; component docs passed directly or as
  `{"document": ...}` to `ctx.ui.set_widget`/`set_header`/`set_footer` (host
  re-kinds and places them); `ctx.ui.document(doc)` for component/overlay docs;
  static renderer prefetch sends `target`/`name` hints.
- **Pending namespaces:** `ctx.register_pending_namespace(namespace, ready,
  options)` returns `{"name", "description", "status": "settled"|"rejected",
  "registered", "error"}`, registers `pending_namespace`, resolves `ready`
  (callable/value/awaitable/Future), registers returned tools, and unregisters
  the pending row afterwards (rejections recorded without raising);
  `get_pending_namespaces()` returns local status; declarative
  `pendingNamespaces` flushes at the first host request. Host shadowing includes
  `mcp__<ns>__`/`mcp.<ns>__` and `ext__<ns>__`/`ext.<ns>__`; rows require an
  enabled/trusted API v3+ extension declaring `registry`.

## Example binary

`examples/sdk/main.blood` (`harness.sdk_demo.main`) creates an in-memory
`AgentSession` with the scripted fake provider, prompts once, disposes, and
prints the `SdkRun` JSON:

```sh
blood build harness.sdk_demo.main -o harness-sdk-demo
cd /path/to/workspace          # contains LICENSE for the scripted fixture
PWD="$PWD" /path/to/harness-sdk-demo inspect
# {"status":"done","text":"Done","error":"","turns":1,"messages":5,...}
```

## Boundaries

- The Blood SDK links the runtime/agent library in process; it is not a stable
  ABI for non-Blood languages. Cross-language sidecars use the framed extension
  protocol (v3) with the TypeScript/Node SDK, while hosts use ACP v1
  (`harness acp`) or RPC mode (`harness rpc`) across process boundaries.
- Extension UI is host mediated: extensions return bounded JSON documents
  (including `canvas`/component/overlay) and never receive terminal handles or
  in-process TUI objects; the host clips rows and owns terminal styling.
- Tools still pass through `parse_action_for` and `start_action_for`
  (`approved` argument); the host owns approval policy and secrets redaction
  (`SessionStore` applies redaction when recording/flushing).
- Stored event listeners and custom tool handlers are pure function pointers;
  effectful host integration should use the event journal, `step` driving,
  hook callbacks, or extension plugins.
- Steering/follow-up inputs are consumed at assistant-run boundaries (`Done`);
  the current agent API executes tool rounds inside `Agent.next`, so queueing
  does not interrupt an in-flight provider turn.
- Provider/model switching from catalog selection supports built-in profiles
  with saved, environment, OAuth, or local credentials for OpenAI-compatible,
  Anthropic, Responses, and Google wires. Cloud signing (Vertex/Bedrock) and
  custom provider construction should supply an explicit `ProviderConfig`.
- `SessionManager.select_leaf` updates the stored tree/leaf cursor; the SDK does
  not yet rebuild a live agent from a newly selected branch.
