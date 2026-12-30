# Code Mode (Psychoscript)

Code Mode is an optional pure-Blood helper `harness-codemode` built from the
vendored `vendor/psychoscript` core (no FFI, no external JS runtime). It is built
separately and absent from the core launcher/runtime startup path.

```sh
harness-codemode --code 'return text({ok:true});' --workspace "$PWD" --json
harness-codemode --script script.js --workspace "$PWD" --runtime ./harness-tool --yes
```

Flags: `--script FILE` or `--code TEXT`, `--workspace DIR` (required absolute),
`--runtime PATH`, `--store-dir DIR`, `--branch NAME` (or
`HARNESS_SESSION_BRANCH`, default `default`), `--session NAME`,
`--resume NAME`, `--parent-call ID`, `--timeout-ms N` (1–600,000, default
30,000), `--max-steps N` (default 2,000,000), `--max-tool-calls N` (default
100,000), `--max-value-depth N` (default 64), `--yes`, and `--json`. Script
source is bounded to 1 MiB. A first line of the form
`// @options {"timeout_ms":N,"max_output_tokens":N}` overrides the timeout
(1–600,000 ms) and the output limit (capped at 16,777,216).

Host functions available to scripts: `tool(name, args)` (string result, throws
on errors), `toolResult(name, args)` (structured result), `api(name[, args])`
(descriptor, search, or call), `api({query, limit?, namespace?})`,
`searchTools(query, opts?)`, `describeTool(name)`, `describeNamespace(name)`,
`store(key, value)` / `load(key)` for branch-scoped JSON session entries,
`image(source, mimeType?)`, `text(value)`, and `log(value)` (immediate
`[codemode]` line on stderr). `console.log`/`info`/`debug`/`warn`/`error` and
the other Psychoscript console methods are captured into the run `logs` array.
`exit(code)` (installed only when the script references `exit`) ends the script
successfully with a null value and preserves captured logs. `ALL_TOOLS` is an
array of callable full tool descriptors when the script references it, and the
`models` namespace exposes classifier/image helpers (see below).

## Catalog, namespaces, and tool metadata

The catalog is fetched from `harness tool list --workspace DIR --json`. Each
entry carries `name`, `description`, `parameters`, `idempotent`, `exposure`
(`direct`, `model-only`, `codemode`, `deferred`, `hidden`), `active`,
`pending`/`status`, namespace metadata (`namespace`, `namespaceName`,
`namespaceAliases`, `namespaceDescription`, `namespaceInstructions`),
`promptSnippet`, `promptGuidelines`, `outputSchema`, and `reachesTools`.
Inactive and `hidden` tools are omitted. A tool is callable when it is not
pending, active, and exposed as `direct`, `codemode`, or `deferred`; `deferred`
tools remain discoverable through `tool_search`. Schemas are bounded and the
catalog is capped at 1,024 entries.

Scripts receive lazy `tools`, `mcp`, and `ext` namespace objects plus callable
extension globals when the extension lock exists. Namespace leaves are callable
through their exposed names and through identifier-safe lowercased/compact
aliases (`-`/`.`/other non-identifier characters become `_`, leading digits are
prefixed with `_`, collisions get `_2` suffixes). Namespace aliases and
descriptions/instructions from tool metadata are honored, and pending
namespaces expose a callable stub with `.namespace`, `.pending = true`, and
`.status`.

`api(name)` returns a tool or namespace descriptor (or pending state);
`api(name, args)` calls a tool; `api({query, limit?, namespace?})` and
`api(name, {query, ...})` search the catalog. `searchTools(query, {limit?,
namespace?})` ranks name/namespace/description/prompt-snippet matches (default
limit 8, max 100; namespace filters match namespace names and aliases), and
`describeTool`/`describeNamespace` return metadata with `parameters`,
`signature`, `outputSchema`, `reachesTools`, prompt fields, and pending status.
`tool()` returns `structuredContent` when present (otherwise the content
string) and throws on failure/error; `toolResult()` returns a structured object
`{ok, content: [{type: "text", text}], isError, uncertain, error,
structuredContent?, details?, usage?, terminate?}`.

## Pending extension namespaces

An extension can register a registry entry of kind `pending_namespace` with
payload `{description}` while its tools are still connecting; rows are honored
only for installed, enabled, trusted API v3+ extensions declaring `registry`.
The `harness tool list` catalog merges a synthetic descriptor
`{name, description, parameters: "{}", exposure: "codemode", pending: true}`
for each pending namespace unless a real tool or namespace shadows it (real
tools and MCP/extension namespaces always win, including `mcp__<ns>__` /
`mcp.<ns>__` and `ext__<ns>__` / `ext.<ns>__` forms).

Code Mode surfaces pending namespaces as connecting: `searchTools` returns
them with `pending: true`/`status: "connecting"`, `describeNamespace` returns
`{name, description, pending: true, status, tools: []}` (plus `error` when
failed), and `describeTool` reports pending state. Pending rows are excluded
from `ALL_TOOLS`. The script prelude exposes a callable stub
`tools.<namespace>` (with `.namespace`, `.pending = true`, `.status`) unless
shadowed by a real namespace. Invoking the stub, `tool`, `toolResult`, or `api`
for a pending namespace waits up to 60 seconds (capped by the run deadline),
polling the catalog while the namespace is `connecting`; it resolves once real
tools appear and returns `resolved`, `failed`, `absent`, or the retryable error
`pending namespace <name> is connecting; retry after extension tools
register` without touching the tool runtime. Durable
`toolAsync`/`toolResultAsync` calls suspend and resume into the same retryable
`HostFailure`. Pending catalogs are strictly validated (name/description
bounds); invalid rows fall back to an empty catalog.

## Result contract, console, and output

With `--json`, a completed run writes one JSON line
`{"ok":true,"value":...,"logs":[...],"usage":...,"nestedCalls":N,
"duration_ms":N}`. A suspended run writes
`{"ok":true,"suspended":true,"session":NAME,"pending":[...],"logs":[...]}`;
a failed run writes `{"ok":false,"error":"...","line":N,"column":N,"usage":...,
"nestedCalls":N,"duration_ms":N}` to stderr and exits 1.

Without `--json`, completion prints `Script completed in Nms`, captured console
logs inside `<console_output>` / `</console_output>` markers (each line
prefixed `[codemode]`), and a `==> text SHOWN/TOTAL <==` header before the
result text or JSON value. Non-JSON output is bounded to 64 KiB with a head/tail
marker and the path to the full output file under `<workspace>/.harness/`
(32 KiB head + 8 KiB tail). `text()` stringifies values, `image()` emits
structured image markers, and `log()` writes an immediate `[codemode]` line.

## Branch store and model helpers

Branch store entries live under `<workspace>/.harness/codemode-store/<branch>.json`
(or `--store-dir DIR`); the branch comes from `--branch` or
`HARNESS_SESSION_BRANCH` and defaults to `default`. `store` stages writes in a
per-run pending file and commits only when the script succeeds; `store(key,
undefined)` deletes the key; `load(key)` returns `undefined` when absent and
observes pending writes within the same run. Store files are mode `0600`,
read with no-follow file checks, and corrupt or symlinked stores fail closed.
Keys are 1–256 printable bytes, values up to 262,144 characters, at most 2,048
pending entries, and at most 1,048,576 characters total per branch.

The `models` namespace exposes classifier and image helpers:
`getModelsOfType`/`getAvailableOfType`/`getModelOfType` (aliases `getModels`,
`getAvailable`, `getModel`), `generateImages`/`generateImage` (with
`decide`/`decision` and `image`/`generate` aliases), and
`classify(model, {questions, state?, images?})` supporting `choice`, `bool`,
and `score` questions. Results include `provider`, `model`, `stopReason`, and
optional `usage`/`cost`; helper failures return
`{stopReason: "error", errorMessage: "..."}` (or `stopReason: "error"` with
`errorMessage` for classification) instead of throwing.

## Nested calls, usage, and limits

Tool calls run through `harness-tool` with the workspace and explicit `--yes`
approval; permission denials return structured errors. Each call gets a call ID
`<parent>/<n>` where the parent is `--parent-call`, `codemode-<session>`, or
`codemode-<timestamp>`; the ID, parent, and an idempotency key are passed to
the helper, and nested call counts plus aggregated usage (`input`, `output`,
`totalTokens`, `cost.total`, optional cache/reasoning counters) are included in
the run JSON. Host tool calls append mode-0600 JSONL audit records to
`<workspace>/.harness/codemode-audit.ndjson` with redacted argument previews,
status, elapsed time, result size, and uncertainty. Tool output and previews
redact secret-like environment values through the shared session redactor. The
helper resolves its runtime as an explicit validated path or fixed sibling
(never PATH); timeout/abort freezes/kills descendant process trees and sweeps
inherited capability tokens before aborting the child handle.

Limits: timeout (enforced across blocking host tool calls), step budget
(`--max-steps`, default 2,000,000), heap, source/output bytes, array/object/
string/value-depth/result caps, async call cap (100,000), and per-run tool-call
count (`--max-tool-calls`, default 100,000, counter cleaned up). Store bounds
and output bounds are listed above. Timeout/abort cleanup failures are marked
uncertain.

## Model tool and Code Mode settings

The installer catalog includes a `codemode` capability (`native` or `off`).
When selected as `native`, the runtime advertises a `codemode` tool whose schema
takes `code` (1–65,536 bytes) and optional `timeout_ms` (1–60,000 ms, default
30,000). The tool always requires approval; after approval it spawns the fixed
`harness-codemode` sibling, passes the workspace and `--yes --json`, and
returns the helper JSON result to the model. When the capability is `off` or
absent, the schema is absent and calls fail closed without spawning the helper.
Measured latency/RSS and absent-component checks are recorded in
`evidence/phase13/component-budget.md`.

Compatible settings accept `codemode.mode` (or `codemode_mode`) with values
`on` (default) and `only`, and `codemode.inlineBudget` (or
`codemode_inline_budget`) in the range 1–16,777,216. `on` keeps direct tool
declarations available alongside `codemode`; `only` hides direct declarations
and exposes only the `codemode` tool for every tool call.
`harness.tools.codemode_prompt_section(caps)` emits the bounded (8 KiB) prompt
guidance for the active mode and namespaces; `codemode_mode_setting(workspace)`
and `codemode_inline_budget_setting(workspace)` expose the configured values
(the latter returns `0` when unset).

## Current boundaries

Extension/MCP namespace catalogs and pending extension namespaces are
implemented and covered by `tests/codemode_integration.py`,
`tests/codemode_pending_integration.py`, and
`tests/codemode_models_integration.py`; Code Mode remains an optional separate
helper absent from the core launcher/runtime startup path. Remaining external
platform/release publication work is tracked in `docs/parity.md`.
