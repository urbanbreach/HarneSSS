# RPC protocol

`harness rpc` (also `harness --mode rpc` and `harness ask --mode rpc`) is a
long-lived JSONL command server over stdin/stdout. Diagnostics and `--verbose`
startup lines stay on stderr. Every stdout line is one JSON object terminated
by a single LF byte.

## Framing, IDs, and responses

- Input is split on LF; a trailing CR is tolerated, invalid UTF-8 and lines over
  4 MiB fail closed with a parse response and the server keeps serving.
- Empty lines are ignored. Malformed JSON returns
  `{"type":"response","command":"parse","success":false,"error":"..."}` without
  an id.
- Each command may carry an `id`; every response repeats it and includes
  `command`, `success`, and either `data` or a redacted `error`.
- The reader runs in a bounded channel (64 lines) so a slow client sees
  backpressure; the main thread is the sole stdout writer.
- EOF exits cleanly with status 0. `shutdown` replies first and then exits;
  `abort` stops the active turn at the next provider poll boundary.

## Commands

Session and state: `prompt`, `steer`, `follow_up` (alias `followUp`), `abort`,
`clear_queue`, `get_state`, `get_messages`, `get_last_assistant_text`,
`get_session_stats`, `get_tree`, `set_session_name`, `get_commands`,
`get_available_thinking_levels`, `get_available_models`, `cycle_model`,
`set_steering_mode`, `set_follow_up_mode`, `set_auto_compaction`,
`set_auto_retry`, `abort_retry`, `set_permission_mode`, `get_permission_mode`,
`compact`, and `shutdown`.

Session management: `new_session {parentSession?}` starts a fresh durable
session (or clears in-memory state under `--no-session`) and replies
`{cancelled:bool}`; `parentSession` is recorded in `branch.json`.
`switch_session {sessionPath}` opens an existing durable session by name or
path and replies `{cancelled:bool}`. `fork {entryId}` creates a new session
containing the active branch before the selected user entry and replies
`{text,cancelled:false}`; `clone` duplicates the active branch into a new
session and replies `{cancelled:false}`. Both write `branch.json` lineage
(`parent`, `kind`) and switch the live runtime to the new session.
`get_fork_messages` returns active-branch user messages as
`{messages:[{entryId,text}]}`. `get_entries {since?}` returns append-order
message entries as `{entries:[{type:"message",id,parentId,timestamp,message}],
leafId}`; `parentId` and `leafId` are `null` where absent, and an unknown
`since` cursor fails the command. `export_html {outputPath?}` writes a real
theme-aware HTML export via atomic mode-0600 replacement (defaulting to
`$WORKSPACE/harness-session.html`) and replies `{path}`.

Bash: `bash {command, excludeFromContext?}` executes through the same bounded
shell action, permission gate, cwd pinning, and secret redaction as model shell
calls, governed by the active permission mode: `auto` runs without approval,
`read-only` returns `permission denied`, and `ask`/`auto-edit` require
`--yes` or `approve:true`; without approval `ask`/`auto-edit` emit
`permission_request` and fail closed with `permission required`. Output is bounded to 64 KiB by the
shell action; truncated results report `truncated:true` and
`fullOutputError`. Successful completions report `output`, `exitCode`,
`cancelled:false`, and `truncated`; non-zero exits keep their exit code.
`bash_execution_update` events repeat the originating command `id` and carry
redacted `delta` text. `abort_bash` (or `abort` while a bash command is active)
replies and cancels the running shell process, and the bash response reports
`cancelled:true`. Unless `excludeFromContext` is true, completed output enters
conversation context before the next prompt as a user message of the form
``Ran `command`\n```\noutput\n```\n``. Pipelined later commands stay ordered
behind the active bash command; only live `abort_bash`/`abort` controls preempt
it.

Model and thinking: `set_model {provider, modelId}` validates the model id;
`set_thinking_level {level}` accepts `off`, `minimal`, `low`, `medium`, `high`,
`xhigh`, `max` and emits `thinking_level_changed`. `cycle_thinking_level`
advances to the next level (wrapping after `max`), updates the active config,
emits `thinking_level_changed`, and replies `{level}`.

Permissions: `set_permission_mode {mode}` validates `ask`, `auto-edit`, `auto`,
or `read-only` (aliases accepted), updates the active config for subsequent
prompts and `bash` commands, emits `permission_mode_changed`, and replies
`{mode}`. `get_permission_mode` replies `{mode}`; `get_state` also includes
`permissionMode`. Invalid modes fail closed without changing state.

Tool controls: `set_tools {tools|includeTools, excludeTools|exclude_tools,
reset}` and `get_tools`. Entries use the same canonical names and aliases as
the CLI (`read`/`read_file`, `list`, `write`, `shell`, `search`, `find`,
`json`, `pick`, `diff`, `web_search`, `codemode`, `tool_search`,
`mcp__<server>__<tool>`, `mcp`, `all`/`*`, `none`). Deny entries win over
include entries; unknown entries fail the command. `get_tools` returns the
currently exposed canonical tools plus the include/exclude lists. Tool filters
affect both advertised schemas and action parsing for subsequent prompts.

Prompt responses are immediate with `data.disposition == "started"`; a prompt
that blocks for permission under `ask`/`auto-edit` without `--yes` returns `permission_request` and a
later `prompt_run` failure. Events follow the v2 session lifecycle
(`agent_start`, `message_start`/`message_end`, `turn_start`/`turn_end`,
`message_update` deltas/usage, `tool_execution_end`, `auto_retry_start`,
`compaction`, `queue_update`, `agent_end`, `agent_settled`, and session/model
change events).

## Fleet execution (`fleet`)

`fleet` is an additive command that runs the cooperative fleet engine
(`harness.fleet.run`) with the current workspace, provider/config snapshot,
and session secrets. It does not modify the active session state.

Request params:

- `type` is `fleet`.
- `mode` is `each` (default) or `race`; any other value fails the command.
- `prompt` is a required non-empty string.
- `items` is an optional array of strings used by `each` (`race` ignores it).
- `check` is an optional shell check command (required by the engine for
  `race`; optional for `each`).
- `jobs` is an optional worker count; omitted or `0` selects the engine
  default: `8` for `each`, `3` for `race` (the engine rejects values over
  `300`).
- `isolated`, `smallest`, and `prove` are optional booleans (default `false`);
  `race` and `prove` imply isolation.
- `replayPatch` is an optional patch path string (default empty).
- `retries` is an optional repair-attempt count (default `1`; `0` disables).
- `maxTimeMs` and `maxCostMicros` are optional `u64` limits (default `0`,
  disabled). Per-attempt timeout stays at the fleet engine default of
  600,000 ms.

Semantic validation failures (missing/empty `prompt`, unsupported `mode`)
return a normal `response` with `command:"fleet"`, `success:false`, and a
redacted `error`, without emitting fleet events. Malformed JSON or wrong
field types fail with the normal `parse` response. Engine validation and run
failures (for example a missing `race` check or more than 300 jobs) complete
successfully at the RPC layer and are reported in `outcome.ok` / `outcome.code`
and the fleet exit code.

Events and response:

- Before execution, emit
  `{"type":"fleet_start","id"?,"mode":"each"|"race","prompt","items",
  "check","jobs","isolated","smallest","prove","replayPatch","retries",
  "maxTimeMs","maxCostMicros"}`. `id` is omitted when the command has no id;
  `isolated` reports effective isolation (`true` for `race`/`prove`).
  `prompt`, `items`, `check`, and `replayPatch` are redacted.
- After execution, emit
  `{"type":"fleet_result","id"?,"result":{"outcome":{...},"rows":[...]}}`.
  `outcome` has `ok`, `code`, `winner`, `winner_patch`, `message`, and `rows`
  (row count); `rows` is the array of worker objects with `item`, `ok`,
  `tries`, `steps`, `output`, `error`, `patch`, `files_changed`, `added`, and
  `removed`. All dynamic strings are redacted with the active session secrets.
- The command response is
  `{"type":"response","id":...,"command":"fleet","success":true,"data":{"outcome":{...},"rows":[...]}}`
  using the same redacted payload as `fleet_result.result`.

Boundaries: `fleet` is handled only by the idle command loop. Because it is
not a live control, a `fleet` command received while a prompt turn is active
is queued in arrival order behind the active prompt (like other non-live
commands) and runs once the turn settles; it never runs concurrently with a
prompt turn. The fleet engine runs synchronously to completion on the server
loop, so later stdin commands (including `abort`) are not processed until it
returns; the bounded reader buffers up to 64 lines. Fleet workers never prompt
for permissions and do not dispatch extension hooks; see
[cli.md](cli.md#cooperative-fleets-each-and-race). Only `fleet_start` and
`fleet_result` are emitted (no per-row streaming events).

## ACP custom request: `harness/fleet`

ACP exposes the same fleet operation as an additive JSON-RPC 2.0 request
method `harness/fleet`, available after `initialize` to both v1 and v2
clients. Standard ACP methods and notifications are unchanged.

Request params are `sessionId` (required; an existing session id) plus the
same fleet fields and defaults as RPC: `mode`, `prompt` (required non-empty),
`items`, `check`, `jobs`, `isolated`, `smallest`, `prove`, `replayPatch`,
`retries`, `maxTimeMs`, and `maxCostMicros`. The session supplies its `cwd`,
its provider config (for loaded sessions whose `config` slot is empty, the
active agent's config is used), and its secrets for redaction.

The result is
`{"jsonrpc":"2.0","id":...,"result":{"outcome":{...},"rows":[...]}}` with the
same redacted outcome/rows shape as the RPC response. No separate
`harness/fleet_result` notification is emitted; the response carries the
result. Engine validation/run failures are returned as an outcome with
`ok:false` inside the result, not as a JSON-RPC error.

Errors: `-32600` before `initialize` (existing rule), `-32602` for missing or
invalid params (`sessionId`, `prompt`, `mode`, wrong field types) and for a
`harness/fleet` request received while a prompt turn is active, `-32002` for
an unknown session, and `-32603` when the session has neither a config nor an
active agent config. During an active prompt turn the request is refused
deterministically with `-32602` (the same busy refusal as the existing known
session requests). Fleet execution is synchronous on the idle server loop and
blocks later inbound processing until it returns; the reader channel buffers
up to 64 lines.

## Asynchronous control, steering, and cancellation

While a prompt is streaming, the turn loop drains the input channel at each
provider poll boundary (~50 ms for live streams). Control commands are handled
in the active run when no earlier command is waiting ahead of them:

- `abort` replies immediately, persists the current snapshot, emits
  `agent_settled {aborted:true}`, and cancels the provider session.
- `steer` and `follow_up` enqueue at most 16 messages each, emit
  `queue_update`, and reply with `{queued:N}`. On `Done`, steering messages run
  before follow-ups through `Agent.follow_up` in the same prompt lifecycle;
  `queue_update` records the remaining queue.
- `clear_queue` clears both queues and emits an empty `queue_update`; its
  response keeps `{"steering":[],"followUp":[]}`.
- `shutdown` replies, cancels the active turn, persists the snapshot, and exits
  cleanly.

Commands that are not live controls (including a later `prompt`, inspection
commands, and model/thinking/permission changes) are queued behind the active prompt in
arrival order, so multiple pipelined prompts execute one at a time and produce
one `agent_start`/`agent_settled` lifecycle each. `get_state` reports
`pendingMessageCount` from the steering/follow-up queues between runs.

## Extension UI request-response subprotocol

RPC reuses the host-mediated extension UI documents from
`app/extension_ui.blood`: trusted renderer descriptors (`ui_renderer_rows`) and
validated component documents (`render_extension_ui` /
`parse_ui_document`), never raw terminal bytes.

- `get_extension_ui` returns
  `{interactive, kinds, descriptors:{renderers:[{extension,target,name,
  capability,operation,active,conflict}]}}`.
- `set_extension_ui_interactive {interactive}` toggles whether TUI-only kinds
  emit requests (default false for non-TUI clients).
- `extension_ui_render {extension, kind, approve?}` validates the extension id
  and allowed kind (`dialog`, `picker`, `notification`, `widget`, `header`,
  `footer`, `editor`, `renderer`), renders through the extension's `ui`
  capability with approval (`--yes` or `approve:true`), validates the returned
  document and kind match, then assigns a unique request id `ui-<n>`.
  - Interactive kinds emit
    `{"type":"extension_ui_request","id":"ui-n","method":"dialog|picker|notify|editor","kind":...,"tuiOnly":false,"document":{...}}`
    and wait for the matching reply.
  - TUI-only kinds (`widget`, `header`, `footer`, `renderer`) emit
    `{"type":"extension_ui_degraded","id":"ui-n","kind":...,"reason":"tui-only component degraded outside interactive mode"}`
    and reply `{requestId, kind, degraded:true}` unless interactive mode is on.
    In interactive mode they emit a request with `tuiOnly:true`.
- The client answers with a strict `extension_ui_response` object:
  `{"type":"extension_ui_response","id":"ui-n","value":"..."}`,
  `{"...","confirmed":true|false}`, or `{"...","cancelled":true}`.
  Unknown fields, missing ids, mismatched ids, contradictory combinations
  (`cancelled` with `value`/`confirmed`, `confirmed` with `value`), unsafe
  text, or dialog/picker values that do not match a documented node id, value,
  or label fail the original `extension_ui_render` command closed. A response
  received with no pending request emits
  `{"type":"extension_ui_error",...,"error":"no pending extension UI request"}`
  without terminating the server.
- `extension_ui_render` response data is
  `{"requestId":"ui-n","cancelled":bool,"confirmed"?:bool,"value"?:string}`.

### Reference-compatible extension UI methods

Additive commands match the reference request method names while keeping the
document-based `extension_ui_render` path above unchanged. Each assigns a
unique `ui-<n>` request id and emits a reference-shaped
`extension_ui_request`:

- Dialog methods `select {title, options, timeout?}`,
  `confirm {title, message, timeout?}`, `input {title, placeholder?,
  timeout?}`, and `editor {title, prefill?, timeout?}` emit
  `{type:"extension_ui_request",id,method,title,...}` and wait for the matching
  `extension_ui_response` (a queued non-response command is not consumed out of
  order). `select` requires 1..=64 unique non-empty options; `confirm` replies
  `{requestId,cancelled:false,confirmed:bool}`; `select`/`input`/`editor`
  reply `{requestId,cancelled:false,value}` (empty `input`/`editor` values are
  preserved). `cancelled:true` is accepted for any dialog. A positive `timeout`
  (milliseconds, at most 3,600,000) auto-resolves select/input/editor as
  cancelled and confirm as `confirmed:false` when no reply arrives.
- Fire-and-forget methods emit a request and immediately reply
  `{requestId}`: `notify {message, notifyType?}` (`notifyType` is `info`,
  `warning`, or `error`, default `info`), `setStatus {statusKey,
  statusText?}` (omitting `statusText` clears the entry),
  `setWidget {widgetKey, widgetLines?, widgetPlacement?}` (`widgetPlacement`
  defaults to `aboveEditor`; `belowEditor` is the other allowed value;
  omitting `widgetLines` clears the widget), `setTitle {title}`, and
  `set_editor_text {text}`.
- Requests are decoded with strict unknown-field rejection and bounded safe
  text: title 256 bytes, message/status/widget lines 2048 bytes, editor text
  65536 bytes, and token keys `[A-Za-z0-9._-]{1,64}`. Unsafe control or bidi
  characters, duplicate/empty select options, invalid notify types, invalid
  widget placements, and unsupported fields fail closed before any request is
  emitted.
- Dialog replies are decoded strictly: unknown fields, missing/mismatched ids,
  explicit `cancelled:false`, contradictory `cancelled` with `value`/
  `confirmed`, `confirmed` on select/input/editor, `value` on confirm, values
  not present in the select options, or unsafe control text fail the command
  closed. `confirm` accepts only `confirmed:true|false` or `cancelled:true`.
  The same strict reply rules and id checks apply to `extension_ui_render`.

### Exact TUI hook

`app/ui/extui.blood` already consumes the same host route for the TUI:
`refresh_extension_ui` loads `extension ui descriptors --json` and prefetches
renderer documents through `extension ui render EXTENSION renderer --json`;
`load_component_document` renders requested kinds; validated documents enter
`ExtensionUiState.set_document`, focus/input uses `harness.app.ui_route_key`,
and drawing uses `harness.app.ui_layout` plus the theme palette. RPC-originated
requests can be surfaced by the TUI using the same state methods: dispatch a
received `extension_ui_request.document` through `set_document`, route keys via
`ui_route_key`, and translate the resulting action/id/value into an
`extension_ui_response` line. No new terminal surface is required outside that
hook.

## Fixtures and verification

- `evidence/phase12/rpc-extension-ui.json`: request/response/degrade exchange
  fixture for dialog, picker, notification, widget degrade, and fail-closed
  malformed replies.
- `evidence/phase12/rpc-conformance.jsonl`: line-oriented conformance fixture
  for tool controls, steering/queue, abort, and error envelopes.
- `tests/rpc_integration.py`: framing, commands, thinking cycling, bash and
  abort/truncation/permission paths, durable session fork/clone/new/switch,
  entry cursors, HTML export, strict extension UI methods, tool filters,
  extension UI document subprotocol, oversized lines, EOF, and aliases.
- `tests/phase12_cli_rpc_matrix.py`: CLI matrix plus live held-stream
  `steer`/`abort`/`shutdown` ordering and offline update metadata.
