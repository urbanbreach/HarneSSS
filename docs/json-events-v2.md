# JSON events v2 (frozen)

Headless `--mode json-v2`, ACP-side automation, the SDK, and RPC (additive `response` events) share the versioned JSON event stream. The contract is frozen in [`evidence/phase12/json-events-v2.schema.json`](../evidence/phase12/json-events-v2.schema.json) with golden LF-delimited fixtures under [`evidence/phase12/json-events/`](../evidence/phase12/json-events/).

## Framing

- UTF-8, one JSON object per line, LF terminated; no CR bytes and no blank lines.
- stdout is events only; diagnostics and fatal errors go to stderr.
- `session` is always first and carries `version: 2`; a v2 client rejects an unfamiliar wire version.
- Field naming is camelCase and additive within v2. Unknown event types or missing required fields fail closed in the conformance verifier.

## Event families

| Family | Events |
|---|---|
| Session lifecycle | `session`, `agent_start`, `turn_start`, `turn_end`, `agent_end`, `agent_settled` |
| Messages | `message_start`, `message_update`, `message_end` |
| Tools | `tool_execution_start`, `tool_execution_update`, `tool_execution_end` |
| Queue and model state | `queue_update`, `session_info_changed`, `thinking_level_changed`, `model_changed` |
| Recovery | `auto_retry_start`, `auto_retry_end`, `compaction_start`, `compaction_end` |
| Extension / MCP / Code Mode activity | `extension_activity`, `extension_error`, `mcp_activity`, `codemode_activity` |
| Failures and RPC envelopes | `error`, `response` |

`message_update` carries `assistantMessageEvent` with streaming phases (`thinking_start`/`thinking_delta`/`thinking_end`, `text_start`/`text_delta`/`text_end`, `toolcall_start`/`toolcall_delta`/`toolcall_end`, `start`, `done`, `error`) and optional accumulated `usage`. Tool events preserve `toolCallId`, `toolName`, arguments, partial results, final result, `isError`, and duration. Queue updates reflect steering and follow-up messages without merging their ordering.

`extension_activity`, `mcp_activity`, and `codemode_activity` are lifecycle pairs (`phase: "start" | "end"`) with outcome/duration/error fields; they never carry credentials, raw tool arguments, or untrusted HTML. `extension_error` reports a stack-free failure message with the offending event name.

## Compatibility and verification

- Additive fields are allowed; removals or type changes require a new wire version.
- [`tests/json_events_v2.py`](../tests/json_events_v2.py) validates framing, required fields/types, fixture coverage of every declared event, and live `harness --mode json-v2 --fake` output.
- The RPC transport wraps responses in `response` records while emitting the same lifecycle events on the event channel.

The schema is derived from HarneSSS's own contract; no external harness code or names are embedded in it.
