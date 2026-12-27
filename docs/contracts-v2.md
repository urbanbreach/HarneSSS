# Contract v2 (Phase 8 draft)

This document records additive and versioned changes on top of the frozen v1
contracts in [contracts.md](contracts.md). Contract v1 remains the compatibility
baseline for 0.1.0; this draft defines the Phase 8 v2 surface while preserving
existing v1 clients and migrated 0.1.0 session files.

## Core agent v2

- An assistant turn may contain one or more tool calls. Tool calls are parsed
  into an ordered queue; each call receives its own permission decision and
  tool result. Results are emitted in call order. Provider streams accept
  repeated OpenAI tool-call indexes and multiple Anthropic `tool_use` content
  blocks. Request encoders group consecutive assistant tool-call messages and
  consecutive tool results into one provider message.
- Transient provider failures (HTTP 429/5xx, timeout, non-zero transport exit,
  or an incomplete response before output) retry up to three times with
  exponential bounded backoff. A visible `Retry` event is emitted for each
  retry and retries are suppressed after any text or tool output. Malformed
  provider data and length-stop responses are never retried.
- Provider usage fields are normalized into input, output, cache-read,
  cache-write, and reasoning token counts. A `Usage` event is emitted before
  the turn's tool or final event when usage is reported; cumulative usage and
  priced cost are available on the agent and persisted in session state.
  Sessions without usage fall back to marked approximate counters. RPC and
  JSONL v2 usage payloads include per-turn `costMicros` and `pricingKnown`;
  RPC `get_session_stats` includes session usage, `costMicros`, and
  `pricingKnown`.
- The provider-bound context is compacted with a provider-generated structured
  summary when durable context exceeds the compaction trigger, on manual
  `/compact [instructions]`, or on explicit `Agent.compact_now`. Full durable
  history remains intact. Summaries, the summarized message boundary, and their
  redaction are persisted in session agent state so resume preserves them.
- Thinking levels (`off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`)
  are validated configuration values and flow into provider requests:
  OpenAI-compatible requests use clamped `reasoning_effort`; Anthropic requests
  use `thinking.type=enabled` with a bounded token budget and adjusted
  `max_tokens`. Streamed reasoning remains display-only and redacted.
- A `Done` event may be preceded by `Usage`; consumers must handle `Retry` and
  `Usage` events in addition to the v1 event set. Unknown v1 events remain
  unchanged in meaning.

## Provider v2

- Provider configuration adds `thinking` and a fake-only compaction script hook;
  both default to v1-compatible behavior.
- OpenAI-compatible and Anthropic SSE parsers accept multiple tool calls,
  continue through usage-only chunks after `finish_reason`, parse token usage
  fields, and reject duplicate call identities and excessive call counts.
- Request builders preserve v1 behavior when thinking is `off`.

## RPC v2 (initial)

- `harness rpc` is a long-lived strict-LF JSONL command mode: stdin carries
  commands, stdout carries responses and session events, stderr carries
  diagnostics. Each command accepts an optional string `id`; every response
  repeats it. Malformed JSON returns a `parse` response without an id.
- Initial commands: `prompt`, `get_state`, `get_messages`,
  `set_thinking_level`, `set_model`, `set_session_name`,
  `get_last_assistant_text`, `clear_queue`, `abort`,
  `get_available_thinking_levels`, `get_commands`, and `shutdown`.
- Additive command surface: `cycle_thinking_level`, `bash {command,
  excludeFromContext?}`, `abort_bash`, `export_html {outputPath?}`,
  `new_session {parentSession?}`, `switch_session {sessionPath}`,
  `fork {entryId}`, `clone`, `get_fork_messages`, `get_entries {since?}`,
  `set_permission_mode {mode}`, and `get_permission_mode`.
  Bash uses the existing bounded shell action, permission, cwd-pinning, and
  redaction path (ignored output can be excluded from context), supports abort
  with `bash_execution_update` events carrying the command id, and injects
  completed output into the next prompt's conversation context. Session
  commands operate on the durable SessionStore and switch the live runtime;
  fork/clone/new persist real session files with bounded `branch.json` lineage.
  `get_entries` returns append-order tree entries and a `leafId` cursor with
  fail-closed `since` validation; `get_fork_messages` returns active-branch user
  entries. `export_html` writes theme-aware session HTML using mode-0600 atomic
  writes. `cycle_thinking_level` updates the active level and emits
  `thinking_level_changed`.
- Additive reference-compatible extension UI method commands: dialogs
  `select`, `confirm`, `input`, and `editor` emit `extension_ui_request` and
  strictly validate the matching `extension_ui_response` (value, confirmed,
  cancelled, option membership, id, unknown fields, contradictions, timeout
  default, and safe text all fail closed); fire-and-forget `notify`,
  `setStatus`, `setWidget`, `setTitle`, and `set_editor_text` emit requests and
  reply immediately with `{requestId}`. The existing `extension_ui_render`
  document/response path remains unchanged and additive.
- Initial events: `agent_start`, `message_start`, `turn_start`,
  `message_update` (`text_delta`, `thinking_delta`, usage, error),
  `tool_execution_end`, `turn_end`, `message_end`, `agent_end`,
  `agent_settled`, `auto_retry_start`, `compaction`, `thinking_level_changed`,
  `permission_mode_changed`, `session_info_changed`, and `permission_request`
  when a gated action reaches `ask`/`auto-edit` approval without `--yes`.
- Prompt responses are emitted before the run (`disposition: started`); events
  stream after acceptance. The server currently executes one run at a time and
  handles the next command after that run settles; concurrent in-run steering
  and abort commands remain future work.
- Tool schema names are the Blood aliases (`bread`, `blist`, `bwrite`,
  `bshell`, `bgrep`, `bfind`, `bjson`, `bpick`, `bdiff`, `bweb`); legacy names
  (`read_file`, `list_files`, `write_file`, `shell`, `search`, `find`, `json`,
  `pick`, `diff`, `web_search`) remain accepted.

## Headless JSONL v2

- `harness --mode json-v2` (also `harness ask --mode json-v2` and
  `harness json-v2`) emits strict-LF JSONL on stdout and diagnostics on stderr.
  The first line is a session header:
  `{"type":"session","version":2,"id":...,"cwd":...}`. Legacy
  `ask --json` remains the v1 event stream behind its frozen contract.
- The stream emits `agent_start`, `message_start`, user `message_end`,
  `turn_start`, `message_update` (`text_delta`, `thinking_delta`, usage,
  error), `auto_retry_start`, `compaction`, `tool_execution_end`, assistant `message_end`,
  `turn_end`, `agent_end`, `agent_settled`, and `permission_request` before
  failing closed with exit 3 when `--yes` is absent. `compaction` events carry
  `reason`, `summaryUpto`, and `changed`; queue events remain part of the
  RPC/JSONL v2 follow-up surface.
- The frozen v2 event schema (26 event types including queue, model/session
  state, extension/MCP/Code Mode activity, errors, and RPC response envelopes)
  lives in `evidence/phase12/json-events-v2.schema.json` with golden fixtures
  under `evidence/phase12/json-events/` and is documented in
  `docs/json-events-v2.md`. Additive fields stay within v2; removals or type
  changes require a new wire version. `tests/json_events_v2.py` verifies
  framing, required fields/types, fixture coverage, and live output.
- Session, resume, `--session-dir`, `--continue`, `--name`, `--thinking`,
  `--fake`, and `--no-session` flags match the headless ask surface. Secret
  redaction is applied before encoding text fields.

## Session v2 (additive)

- Agent state adds optional `context_summary` and `summary_upto` fields with
  defaults for migrated files. Redaction applies to the summary text.
- Frame, snapshot, and side-file formats remain compatible with v1; existing
  sessions decode with empty summaries. Resume still fails closed on ambiguous
  corruption and never replays uncertain operations.
- Branch copies (`fork`/`clone`) retain `branch.json` lineage. `--fork` creates a
  new session directory from an existing one with bounded, mode-0600 files;
  `--session-dir` selects an alternate storage root; `--continue` selects the
  latest session in the selected root; `--no-session` uses an in-memory store;
  `--session-id` opens or creates the named session.

## CLI v2

- `harness ask` and `harness resume` accept `--json`, `--print`,
  `--mode text|json`, `--fake`, `--yes`, `--session NAME`, `--resume`,
  `--continue`/`-c`, `--session-id ID`, `--fork SOURCE`, `--session-dir DIR`,
  `--no-session`, and `--thinking LEVEL`. `--` ends option parsing.
- Text mode writes only the final assistant text (redacted) to stdout and
  diagnostics to stderr; JSON mode retains NDJSON and adds `retry`, `usage`,
  and `compaction` events. Piped stdin is prepended to the first prompt; `@path` arguments include
  bounded UTF-8 text files as `<file path="...">` blocks. Invalid attachments or
  usage errors exit 2.
- Top-level agent flags (for example `harness --print`, `harness --mode json`,
  `harness --continue`) route to the same runtime ask implementation.

## ACP v1 compatibility

- ACP v1 remains unchanged. Multi-tool turns use existing `tool_call` /
  `tool_call_update` updates; `Retry` and `Usage` events are accepted and
  ignored without breaking the ACP v1 JSON-RPC stream.

## ACP v2 (negotiated)

- `initialize.params.protocolVersion = 2` negotiates ACP v2 and returns
  `protocolVersion: 2`; version 1 (or any other offered value) keeps the exact
  v1 initialize response, method set, and event stream.
- v2 advertises `image: true`, `audio: false`, `embeddedContext: false`,
  `loadSession: true`, `sessionCapabilities: {tree: true, history: true}`, and
  `permissionSources: [mcp, extension]`. Capabilities are reported only when
  implemented; unsupported audio remains false.
- v1 methods (`session/new`, `session/load`, `session/prompt`, `session/cancel`
  notification, `session/request_permission`) remain unchanged. v2 clients may
  also call `session/tree` (returns `{leaf, nodes:[{id,parent,role,preview,
  images,toolName?}]}` from the durable session tree, redacted) and
  `session/history` (returns `{messages:[{role,text,images,toolName?,
  toolCallId?,arguments?}]}`, redacted). Both new requests return `-32002` for
  unknown sessions and `-32601` to v1 clients.
- All tool calls, including MCP and extension-provided tools, use the existing
  `session/request_permission` path; cancellation remains the v1
  `session/cancel` notification; stdout remains strict JSON-RPC frames with no
  diagnostics.

## Tools v2

- Model tool schemas use the Blood aliases (`bread`, `blist`, `bwrite`,
  `bshell`, `bgrep`, `bfind`, `bjson`, `bpick`, `bdiff`, `bweb`); legacy names
  remain accepted as input aliases and normalize to the same permissioned tool
  actions. CLI invocations accept both names for the corresponding helpers.
- Tool results are redacted before events, sessions, and headless streams.
  Tool-call permission decisions are expressed through the existing single
  permission path; disabled or missing optional components fail closed.

## Extension v2 and Code Mode

- Extension manifests accept API versions 1 and 2. Version 2 adds a framed
  `tools` capability (`list` and `call`) over the existing bounded sidecar
  transport with v1 deadlines and scrubbed environments, plus static
  `commands` metadata and framed `commands` `call` prompt/message injection.
  Enabled extension commands precede prompt templates in shared new-input
  expansion; raw arguments reach the manager over stdin, not argv.
- Manifests validate a strict `config_schema` subset (`type:"object"`,
  `properties`, optional `required`/`additionalProperties:false`; bounded
  string/integer/boolean properties with enum/bounds/lengths/description).
  Plugin values are stored as mode-0600 JSON in a mode-0700 per-plugin directory;
  CLI `extension config` renders/validates/resets values, `extension config-rows`
  feeds the settings UI, and `extension config-cycle` handles boolean/enum
  cycling without linking extension lock or schema parsing into the runtime.
- Code Mode is an optional pure-Blood Psychoscript helper
  (`harness-codemode`) that bridges `tool(name, args)` through the runtime tool
  CLI and never becomes a core dependency.

## MCP v2

- MCP configuration remains strict JSON (`format_version` 1), with user and
  trusted-project scopes, stdio and Streamable HTTP transports, explicit
  `protocol_version` and HTTP-only `stateless` overrides, and fail-closed
  validation. MCP CLI commands cover list/tools/call/resources/templates/
  prompts/read-resource/add/remove/enable/disable. Project entries may be
  override-only (`name`, `enabled`, `timeout_ms`) against a user server and
  fail closed when the target is absent or extra fields are supplied. User and
  trusted-project values interpolate `${env:NAME}` and `${cmd:COMMAND}` at
  launch without rewriting stored templates; missing variables, failed
  commands, or over-cap command output fail closed.

## Migration from v1 (0.1.0)

- **Core/session:** v1 session frames and snapshots decode unchanged; v2 adds
  optional `context_summary`, `summary_upto`, `model`, `thinking`, and `cwd`
  fields with defaults. Resume still fails closed on corruption and uncertain
  operations are never replayed.
- **Provider:** v1 request behavior is preserved when `thinking` is `off`;
  v2 adds optional usage/thinking metadata and multi-tool messages. Unknown
  provider profiles remain rejected.
- **CLI/headless:** v1 `ask --json` remains the frozen event stream. v2 adds
  `--mode json-v2`/`json-v2`, print mode, session flags, export, RPC, and SDK
  surfaces without changing v1 defaults.
- **Tools/installer:** v1 legacy tool names and profile/selector flags remain
  accepted; v2 adds Blood aliases, interactive TTY selection, and optional
  helper binaries gated by selection.
- **Extensions/MCP:** v1 framed extensions remain loadable; v2 manifests and
  MCP configuration are opt-in. v1 ACP clients see no breaking changes.
- **Phase mapping:** Phase 8 (core/provider/headless/session v2), Phase 9
  (provider catalog/auth v2), Phase 10 (extension/content v2), Phase 11
  (tools/installer), Phase 12 (RPC/SDK), Phase 13 (Code Mode), Phase 14 (MCP),
  and Phases 15-17 (TUI/platform/release) are additive v2 records; any future
  breaking change requires a new contract version and migration note.
