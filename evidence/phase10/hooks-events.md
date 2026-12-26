# Lifecycle and agent hooks (`extension.hooks-events`)

Wire contract (capability `hooks`, aligned with `app/tool_cli.blood`):

| Event | Operation | Payload |
|---|---|---|
| `session_start` / `session_end` | `session-start` / `session-end` | `HookSession { session, workspace }` |
| `input` | `input` | `HookInput { text }` |
| `before_tool_call` | `before-tool` | `{ workspace, tool, arguments: <object>, callId, idempotencyKey }` |
| `after_tool_call` / `tool_result` | `after-tool` / `tool-result` | `{ workspace, tool, arguments: <object>, result: { content, uncertain, isError }, callId, idempotencyKey }` |
| `model_request` / `model_response` | `model-request` / `model-response` | `HookModelRequest` / `HookModelResponse` |
| `compaction` | `compaction` | `HookCompaction { reason, summary }` |
| `branch_switch` / `session_switch` / `reload` / `config` / `user_shell` | kebab-case event operation | typed JSON payload (`HookSwitch`, `HookReload`, `HookConfig`, `HookUserShell`) |

Responses are allow/modify/deny; aggregate host dispatch reports `deny` on
short-circuit, `modify` when at least one hook changed the payload, otherwise
`allow`:

- `{"action":"allow"}` continues.
- `{"action":"deny","reason":"..."}` (or `message`) fails closed with a bounded
  control-free message; denial is honored only on deniable events.
- `{"action":"modify", ...}` supports the canonical full-payload form
  `{"action":"modify","payload":"<modified event JSON>"}` and the direct tool
  protocol forms `arguments` (before-tool) and `content`/`uncertain`/`isError`
  (after-tool/tool-result). Modification is rejected on non-modifiable events;
  invalid/oversized responses fail closed for pre-events and are ignored for
  observational events.

Manifests may declare `hooks: [{event, capability = "hooks", operation = ""}]`
(API v2, capability must be declared, max 32, unique). An extension with the
`hooks` capability but no declarations participates dynamically for every event.

Host and agent integration:

- `app/extension_hooks.blood`: deterministic extension-id ordering, shared
  permission/scrub resident path, per-event timeout (2 s default), chain limit
  32, `hooks`/`hooks dispatch EVENT PAYLOAD` CLI, and `HookDispatch` latency
  recording (`elapsed_ns`).
- `core/agent/agent.blood`: `Agent.next_with_hooks` invokes `session_start`,
  `input`, `model_request`, `model_response`, `before_tool_call`,
  `after_tool_call`, `tool_result`, `compaction`, and `session_end`; existing
  `Agent.next` keeps the no-op allow path. Input/system/tool content
  modifications are bounded and ID-checked; denials produce failed agents,
  denied tool results, or bounded error messages.
- `app/tool_cli.blood` direct tool route invokes `before-tool`/`after-tool`
  using the shared payload shape.
- Runtime loops call `Agent.next_with_hooks(...)` with
  `extension_hook_decision` in `app/ask.blood`, `app/json_v2.blood`,
  `app/rpc.blood`, `app/acp.blood`, `app/ui/run.blood`, and `sdk/sdk.blood`
  (using `approve_all` in ask/RPC/json-v2/SDK, `yes` in ACP, and fail-closed
  `false` in TUI unless the session is auto-approved). This wires
  `session_start`, `input`, `model_request`, `model_response`,
  `before_tool_call`, `after_tool_call`, `tool_result`, `compaction`, and
  `session_end` during turns.
- TUI lifecycle commands call `run_extension_hooks` and fail closed on deny:
  `session_switch` in `request_session_switch`, `branch_switch` in `/tree`
  leaf selection, `reload` in `/reload`, `config` in `persist_tui_settings`,
  and `user_shell` in worker shell handling before execution.
- The direct `hooks dispatch` CLI remains available for scripting/tests.

Hook latency: see `evidence/phase10/hook-latency.json` and the `elapsed_ns`
field emitted by `harness extension hooks dispatch ... --json`.

Verification:

```sh
blood test extension/hooks_tests.blood
blood test app/extensions_tests.blood
blood test core/agent/agent_tests.blood -k "extension hooks"
python3 tests/extension_phase10_integration.py ./harness   # after parent root rebuild
```
