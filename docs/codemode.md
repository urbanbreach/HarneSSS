# Code Mode (Psychoscript)

Code Mode is an optional pure-Blood helper `harness-codemode` built from the
vendored `vendor/psychoscript` core (no FFI, no external JS runtime). It is built
separately and absent from the core launcher/runtime startup path.

```sh
harness-codemode --code 'return text({ok:true});' --workspace "$PWD" --json
harness-codemode --script script.js --workspace "$PWD" --runtime ./harness-tool --yes
```

Host functions available to scripts: `tool(name, args)` (string result, throws
on errors), `toolResult(name, args)` (structured `ok/content/isError/uncertain/
error`), `api(name[, args])` (descriptor or structured result),
`searchTools(query, opts?)`, `describeTool(name)`, `describeNamespace(name)`,
`store(key, value)` / `load(key)` for branch-scoped JSON session entries,
`image(source, mimeType?)`, `text(value)`, and `log(value)`. `ALL_TOOLS` is an
array of full tool descriptors when the script references it. Console capture
is surfaced in JSON `logs` and non-JSON stderr. Tool calls bridge to
`harness-tool` with workspace and explicit `--yes` approval; permission denials
return structured errors.

Branch store entries live under `<workspace>/.harness/codemode-store/<branch>.json`
(or `--store-dir DIR`); the branch comes from `--branch` or
`HARNESS_SESSION_BRANCH` and defaults to `default`. `store` stages writes in a
per-run pending file and commits only when the script succeeds; `store(key,
undefined)` deletes the key; `load(key)` returns `undefined` when absent and
observes pending writes within the same run. Store files are mode `0600`,
read with no-follow file checks, and corrupt or symlinked stores fail closed.
Keys are 1–256 printable bytes, values up to 262,144 characters, at most 2,048
pending entries, and at most 1,048,576 characters total per branch.

Limits: timeout (enforced across blocking host tool calls), step budget
(`--max-steps`), heap, source/output bytes, array/object/string/value-depth/result
caps, and per-run tool-call count (`--max-tool-calls`, default 64, counter
cleaned up). Non-JSON output over 64 KiB is head/tail truncated with a full
output file path under `<workspace>/.harness/`. Host tool calls append mode-0600
JSONL audit records to `<workspace>/.harness/codemode-audit.ndjson` with redacted
argument previews, status, elapsed time, result size, and uncertainty. Tool
output and previews redact secret-like environment values through the shared
session redactor. The helper resolves its runtime as an explicit validated path
or fixed sibling (never PATH); timeout/abort freezes/kills descendant process
trees and sweeps inherited capability tokens before aborting the child handle.

## Model tool

The installer catalog includes a `codemode` capability (`native` or `off`).
When selected as `native`, the runtime advertises a `codemode` tool whose schema
takes `code` (up to 65,536 bytes) and optional `timeout_ms` (1–60,000 ms,
default 30,000). The tool always requires approval; after approval it spawns
the fixed `harness-codemode` sibling, passes the workspace and `--yes --json`,
and returns the helper JSON result to the model. When the capability is `off`
or absent, the schema is absent and calls fail closed without spawning the
helper. Measured latency/RSS and absent-component checks are recorded in
`evidence/phase13/component-budget.md`.

## Current boundaries

Extension/MCP namespace catalogs, model classifier/image APIs,
extension-provided host functions, durable suspension/resumption, and
extension hooks remain parity work tracked in `docs/parity.md`.
