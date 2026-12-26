# MCP runtime exposure, permissions, lifecycle, and manager evidence

Scope: `mcp.permissions-results`, `mcp.transport-lifecycle`,
`mcp.tool-exposure-naming`, `mcp.protocol-negotiation`, and
`mcp.manager-cli-ui` (runtime/manager slice).

## Implemented

### Shared permission path, audit, results, retry, bounds

- Core tool layer (`core/tools/capability.blood`, `action.blood`, `schema.blood`,
  `capability_process.blood`): `Capabilities` now carries runtime MCP bindings;
  `mcp__<server>__<tool>` actions require `ask: true` and execute through the
  existing core `Capability` permission/decision path. Code Mode and model call
  identities propagate as `--parent-call` through `Action` ->
  `CapabilityRequest` -> `harness mcp call`.
- Manager (`manager/mcp.blood`): every `tools/call` and `resources/read` writes
  a bounded, redacted mode-0600 audit record at
  `$XDG_STATE_HOME/harness/mcp/audit.ndjson` (server, tool, parent_call,
  approved, elapsed_ms, status, result_bytes, truncated, uncertain) and a
  rotated redacted per-server log under `harness/mcp/logs/`.
- Oversized MCP results are middle-truncated with an omitted-byte count and a
  mode-0600 full-result temp-file path; `--full-result` bypasses middle
  truncation for Code Mode scripts, which keep their own bounded final-output
  path. Configured secret values are redacted from results, audit, logs, and
  full temp files.
- HTTP `resources/read` retries once on 408/429/5xx; `tools/call` never retries.
  Stdio writes `notifications/cancelled` on deadline, and `notifications/progress`
  resets the per-request deadline within a bounded reset budget. Stdio children
  use process groups and bounded stdin-close/abort cleanup; stderr tails are
  captured into the redacted log and exposed through `harness mcp logs SERVER`.

### Exposure, Code Mode, wait targets

- `manager/mcp.blood` adds `mcp runtime-tools` (bounded, deterministic,
  collision-safe `mcp__server__tool` declarations with exposure, annotation
  hint, description, and input schema), `mcp warm`, `mcp health`, and `mcp logs`.
- Runtime app (`app/capabilities.blood`, `app/tool_cli.blood`, `app/ask.blood`,
  `app/ui/run.blood`): direct tools are attached to the provider model schemas
  with a bounded 10s startup wait; deferred tools add the `tool_search`
  declaration; `tool_search` searches only deferred bindings; Code Mode and the
  tool catalog receive every non-hidden binding, and Code Mode maps
  `mcp__<server>__<tool>` to the `mcp.<server>` namespace. Hidden tools are
  never declared or callable. Annotation hints are descriptions only and never
  grant permission.
- `harness-tool list` / `harness-tool tool` fetch MCP declarations lazily with a
  bounded 60s wait; `--parent-call` and `--full-result` are accepted for Code
  Mode parent identity and complete script results.

### Protocol and lifecycle details

- Protocol version overrides now accept `auto`, `legacy` (`2024-11-05`), and
  `newest` (`2025-06-18`) as well as explicit version tokens, in stdio and HTTP
  initialize handshakes.
- Added persisted per-server reconnect backoff (cleared on success), progress
  timer reset, connection/stderr logging, and connection/health reporting.
- `manager/doctor.blood` now reports MCP configuration/auth/connection health
  notes via `mcp_health_lines`.

### Management CLI/TUI and installer

- `harness mcp auth|login|logout SERVER` aliases are wired to the existing
  OAuth command handler alongside `mcp oauth`.
- `/mcp` server rows open an action submenu with show tools/exposure, log tail,
  reconnect, enable/disable, OAuth sign-out, sign-in guidance, and back.
- Installer catalog/plan/defaults include the `mcp` capability (`native` /
  `off`; minimal/classic default off), gating runtime MCP exposure through the
  recorded installer selection.

## Verification run

Built dev binaries under `/tmp/mcp-dev` (no existing release binaries
overwritten) with the documented commands, then:

```sh
python3 tests/mcp_integration.py /tmp/mcp-dev/harness
# ok: MCP integration checks (all existing + new permission/audit/truncation/
# progress/logs/retry/protocol-alias/runtime/codemode checks)

python3 tests/codemode_integration.py /tmp/mcp-dev/harness-codemode /tmp/mcp-dev/harness-tool
# ok: codemode integration checks

HARNESS_BINARY=/tmp/mcp-dev/harness python3 tests/mcp_oauth_integration.py --blood blood
# ok: pure blood tests passed; 5 integration tests passed; CLI OAuth checks passed

blood test core/tools/capability_tests.blood
blood test core/tools/capability_tests.blood -k "MCP runtime"
blood test core/provider/provider_tests.blood -k "capability schemas"
blood test app/capabilities_tests.blood
blood test app/ui/run_tests.blood -k "mcp"
blood test manager/catalog.blood -k "default catalog"
blood check manager/mcp.blood core/tools/action.blood core/provider/provider.blood \
  app/capabilities.blood app/tool_cli.blood app/ui/run.blood app/ui/menus.blood \
  manager/doctor.blood manager/catalog.blood manager/plan.blood
```

Note: workspace-wide `blood test` for unrelated files is currently affected by
other agents' in-progress files (`core/agent/agent_tests.blood`/`read_file_tests`
`std.bytes.of_vec` and `manager/install_tests.blood` wizard assertions); scoped
MCP/codemode and Blood checks above pass. `manager/diagnostics.blood` parse
error seen mid-run was fixed by its owner.

## Row status

- `mcp.permissions-results`: **ready complete** for the stated runtime/manager
  contract (permission path, audit/parent identity, truncation/temp file,
  script-complete mode, resource-only retry, bounds/cleanup).
- `mcp.tool-exposure-naming`: **ready complete** (naming, exposure precedence,
  runtime direct/deferred/codemode/hidden, `tool_search`, Code Mode namespaces,
  annotation hints, bounded wait targets).
- `mcp.protocol-negotiation`: **still partial** — classic/stateless fallback,
  protocol aliases, roots, sampling/elicitation fail-closed headless, list
  changes, and SSE resume are covered; interactive **TUI elicitation** forms/URL
  prompts are not wired through the runtime UI loop.
- `mcp.transport-lifecycle`: **ready complete for manager/non-UI scope** —
  bounded framing/timeouts, progress reset, cancellation, process-group cleanup,
  rotated redacted logs, stderr tails, reconnect backoff, startup bounded
  connect, lazy waits, **detached background resident daemon** (`mcp daemon
  start|stop|status|serve`) with a mode-0600 Unix socket, shared persistent
  stdio server children across CLI invocations, automatic one-shot reconnect on
  child death, bounded resident count, idle-timeout cleanup, and socket/child
  teardown on stop/idle are implemented and fixture-tested. UI hook that remains
  (outside this slice): the TUI may call `harness mcp daemon start` at session
  start if it wants resident warm-up; `mcp_exchange` already routes through the
  daemon whenever it is running.
- `mcp.manager-cli-ui`: **ready complete for manager/non-UI scope** — CLI
  commands/aliases and doctor/catalog/plan health remain; added manager stepwise
  OAuth APIs (`mcp auth begin|complete|cancel` with mode-0600 bounded pending
  state, 10-minute expiry, state/PKCE verification, issuer/resource drift
  refusal, secret-free JSON output) and exposure mutation APIs
  (`mcp get-exposure SERVER --json`, `mcp set-exposure SERVER MODE
  [--tool-override PATTERN=MODE]... [--clear-overrides]`). UI hooks that remain
  (outside this slice): TUI menus must call `mcp auth begin` -> show URL/prompt
  paste -> `mcp auth complete`, and call `get-exposure`/`set-exposure` for
  interactive exposure changes; `/mcp` menu wiring is owned by TuiParity.

## Follow-up verification (daemon, exposure mutation, stepwise OAuth)

Added fixture-backed checks in `tests/mcp_integration.py` and
`tests/mcp_oauth_integration.py`:
- detached daemon start/status/stop; shared persistent stdio child PID across
  separate CLI calls; resident count; kill-child reconnect with new PID;
  resident event logs; socket removal and child cleanup on stop; bounded idle
  timeout cleanup (`--idle-ms 500`);
- `set-exposure`/`get-exposure` persistence, effective `tools --exposed`
  changes, `--clear-overrides`, and invalid-input refusal;
- `mcp auth begin` JSON + mode-0600 pending state, fixture authorize URL,
  `mcp auth complete` state/PKCE exchange, authenticated status, pending removal,
  secret redaction, and `mcp auth cancel`.

Run results:
- `python3 tests/mcp_integration.py /tmp/mcp-dev/harness` — **passed**, includes
  all daemon/exposure checks.
- `HARNESS_BINARY=/tmp/mcp-dev/harness python3 tests/mcp_oauth_integration.py --blood blood`
  — **passed**, including stepwise OAuth begin/complete/cancel checks.
- `blood check manager/mcp.blood` — **ok** in isolated workspace copy because
  concurrent agents' in-progress files (`core/provider/*`, `app/tool_cli.blood`,
  `app/model_catalog.blood`, `app/ui/extui.blood`, `codemode/main.blood`)
  temporarily prevented whole-workspace load in the shared checkout.

## Follow-up verification (extension session MCP registrations)

`manager/mcp.blood` now consumes `harness.app.mcp_session_rows`:
- `McpServerConfig` carries `source` attribution (`file:user`, `file:project`,
  `extension:<id>`); project override-only rows retain the effective source.
- Non-mutation manager commands merge extension registrations from the
  HARNESS_SESSION_NAME session registry (or `default`) after file config, so
  file user/project entries always win by name and first extension wins on
  duplicate names. Runtime `tools`/`call`/`runtime-tools` and the resident
  daemon consume full stored declarations (including env/headers) by parsing
  each declaration through the strict manager config parser; malformed
  declarations are skipped fail-closed. Mutation commands still operate on the
  user file only.
- `mcp rows` emits the legacy six columns plus `\t<source>` as column 7 when
  source is present; `mcp list --json` adds `"source"` and includes
  extension-only servers; plain `mcp list` includes `source=...`.

Fixture-backed checks added in `tests/mcp_integration.py`:
- section 7-column rows for user, project-only, project-override-only, and
  extension registrations; file-over-extension precedence for duplicate names;
  list JSON source attribution and extension servers; runtime `tools`/`call`
  against an extension-registered server; session unregister removal.

Run results:
- `blood check manager/mcp.blood` — **ok**.
- `blood build harness.manager.main -o /tmp/mcp-dev/harness-manager` — **ok**.
- `python3 tests/mcp_integration.py /tmp/mcp-dev/harness-manager` — **passed**
  (all existing + daemon/exposure/extension source checks).
- `HARNESS_BINARY=/tmp/mcp-dev/harness-manager python3 tests/mcp_oauth_integration.py --blood blood`
  — **passed**.

## Residual gaps

- TUI-native MCP elicitation remains UI-loop work (headless/ACP fail-closed is
  implemented).
- TUI `/mcp` row parser (`app/ui/menus.blood`) currently accepts exactly six tab
  columns; it must accept six or seven columns (and may display the source)
  after the manager row contract gains column 7. Owned by TuiParity.
- TUI menus still need to call the new manager APIs (`mcp auth begin|complete`,
  `mcp get-exposure`, `mcp set-exposure`, optional `mcp daemon start`); manager
  APIs/state/actions are complete and tested.
- Release binary size audit should be re-run by parent after concurrent agents
  finish; dev `harness` measured 3,819,600 bytes during parallel work and MCP
  runtime attach is not reachable from launcher config paths.
