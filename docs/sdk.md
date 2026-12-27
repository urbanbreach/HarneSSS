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
- Helpers: `is_persistent`, `storage`, `label`, `resumed`, `initialized`,
  `log_path`, `snapshot_path`, `secrets`, `take_resume_state`, `tree`,
  `record`, `flush`, `initialize`, `select_leaf`.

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
| `clear_queue` / `pending_queue` | Clear or inspect queued steering/follow-up inputs. |
| `is_idle() -> bool` | True when no turn/run/provider operation is active. |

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
- `AgentStart`, `AgentEnd { status }`, `Settled { status }`
- `UserMessage { text }`, `Queue { steering, follow_up }`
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
`no_prompt_templates`, `no_extensions`, `no_themes`, `custom_blocks`.

- `ResourceLoader.default()` uses the manager/content resolution path
  (`harness.app.resolve_blocks_timeout_with_context`, `prompt_commands`,
  `list_content_rows`) and applies the same instruction filters as the CLI.
- `ResourceLoader.inline(blocks)` skips workspace discovery and uses only
  explicit `InstructionBlock`s (useful for deterministic tests and embedded
  hosts).
- `with_extra_block(loader, block)` appends a custom block.
- `load(loader, workspace) -> LoadedResources` returns `resolve_ok`, filtered
  `blocks`, `prompt_commands`, `content_rows`, and raw listing text/truncation.
  A failed resolution makes `AgentSession.create` return `None`.

### Settings, model runtime, and registry

- `SettingsManager.in_memory()` provides defaults; setters: `with_provider`,
  `with_base_url`, `with_model`, `with_thinking`, `with_timeout_ms`,
  `with_context_window`, `with_compaction`.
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

## Extension authoring helpers

`sdk/ext/` (`harness.sdk.ext`, depending only on `harness.frame` and
`harness.extension`) builds and validates the sidecar protocol shapes used by
Blood plugins so authors do not repeat framing or descriptor rules; the main
`harness.sdk` package adds `extension_manifest_json` plus the agent/app helpers:

- framing: `extension_request_frame`, `extension_response_frame`,
  `decode_extension_request_frame`, `decode_extension_response_frame`
- manifest: `extension_manifest_json` (returns canonical validated JSON)
- tools: `tool_descriptor`, `tools_list_payload`, `tool_call_payload`,
  `tool_result_text`
- commands/UI: `command_descriptor`, `ui_component_descriptor`
- conformance test harness: `ExtensionFixtureCase`, `conformance_fixtures`,
  `conformance_request_frame`, `conformance_matches`

The copyable starter is `templates/blood-plugin/` (buildable
`harness.plugin_template.main`, manifest skeleton, and README). Conformance
fixture data is recorded in `evidence/phase10/sdk-conformance.json`. The
template's manifest SHA-256 is a placeholder until you build the entry binary;
replace it with the exact lowercase hex SHA-256 before installing.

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

- The SDK links the runtime/agent library in process; it is not a stable ABI
  for non-Blood languages. Use ACP v1 (`harness acp`) or RPC mode
  (`harness rpc`) across language/process boundaries.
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
