# Phase 8 implementation and evidence (in progress)

This directory records the Phase 8 work on the shared agent loop, provider
streaming, compaction, sessions, and headless surfaces. The parity manifest
(`docs/parity.json`) remains the source of truth for row status; rows not listed
below are still pending.

## Implemented

- Multi-tool assistant turns: OpenAI tool-call indexes and multiple Anthropic
  `tool_use` blocks parse into an ordered queue; each call is permissioned and
  answered with its own tool result. Request encoders group consecutive
  assistant tool-call messages and tool results. See
  `core/provider/provider.blood`, `core/agent/agent.blood`, and new tests in
  `core/provider/provider_tests.blood` and `core/agent/agent_tests.blood`.
- Provider retry: bounded three-attempt exponential backoff (50/100/200 ms) for
  HTTP 429/5xx, timeout, transport exit, and incomplete responses without
  output; visible `retry` NDJSON events; no retry after emitted text, malformed
  streams, or length stops. Fake-provider failure injection keeps tests
  deterministic.
- Provider usage: OpenAI-compatible and Anthropic token usage (input, output,
  cache read, cache write) is parsed, emitted as `usage` events, accumulated on
  the agent, and displayed in the TUI when present (approximate counters remain
  as fallback).
- Summarizing compaction: provider-generated summaries with prior-summary
  carry-over and redaction before summarization, automatic threshold trigger,
  manual `/compact [instructions]`, and durable summary/boundary fields in
  session agent state with backward-compatible defaults. Full message history
  is never deleted.
- Thinking level: `off`/`minimal`/`low`/`medium`/`high`/`xhigh`/`max` in user
  config and `HARNESS_THINKING`; `--thinking` on headless ask/resume; live TUI
  command propagation; OpenAI-compatible `reasoning_effort` and Anthropic
  budgeted thinking parameters with clamping.
- Headless and session CLI: text print mode, `--mode text|json`, piped stdin,
  bounded `@file` text attachments, `--continue`/`-c` with cwd-preferred
  metadata, `--session`, `--session-id`, `--fork`, `--session-dir`,
  `--no-session`, and `--name`; session `meta.json` stores cwd/display name;
  top-level agent flags route through the same runtime ask implementation.
 - Headless session export: `harness export --session NAME|PATH
   [--format md|jsonl|html] --output FILE` reads the durable session through
   SessionStore and writes mode-0600 Markdown, JSONL (session header + every
   message), or standalone HTML; `tests/export_integration.py` covers all
   formats, path sessions, output replacement, and error exits.
- Headless JSONL v2 event stream: `harness --mode json-v2`, the `ask --mode
  json-v2` alias, and `harness json-v2` emit a version-2 session header followed
  by strict-LF session events (message, thinking/text deltas, usage, retry,
  tool, permission, end/settled) while keeping legacy `ask --json` v1 intact.
  Session persistence, metadata, resume validation, and secret redaction are
  covered by `tests/json_v2_integration.py`.
- Parallel tool ordering: independent calls in one assistant turn run
  concurrently through per-call sessions, while permissions stay sequential
  through the shared decision path, results emit in deterministic call order,
  and group/per-tool cancellation cleans up every child and records running
  uncertainty. See `evidence/phase8/parallel-tool-ordering.md`.
- Headless JSONL v2 queue updates: `--steer` / `--follow-up` headless inputs,
  initial and drain snapshots emit schema-conforming `queue_update` events with
  steering drained before follow-up one at a time. See
  `evidence/phase8/jsonl-v2-queues.md`.
- Contract v2 draft: `docs/contracts-v2.md`; v1 `docs/contracts.md` remains
  the historical frozen 0.1.0 contract.

## Verification run

```sh
blood check --all-errors
blood test --timeout 30
tests/ask_integration.sh ./harness
```

Observed on the enumeration host: `blood test --timeout 30` reported
`listed=0 picked=466 executed=328 passed=466 failed=0 skipped=0 refused=0
cached=138`; `blood lint` emitted advice only and exited successfully;
`tests/ask_integration.sh ./harness`, `tests/runtime_integration.py`,
`tests/harness_integration.py`, `tests/acp_integration.py`,
`tests/capability_tools_integration.py`, and `tests/installer_integration.py`
passed.

Built release sizes after these changes: `harness` 1,471,744 bytes,
`harness-runtime` 2,817,600 bytes (448 bytes below the 2,818,048-byte cap),
`harness-acp` 1,489,832 bytes, `harness-manager` 1,996,728 bytes; helpers
`harness-rpc` 1,475,024 bytes, `harness-tool` 874,472 bytes,
`harness-sdk-demo` 1,095,632 bytes and `harness-codemode` 4,422,064 bytes
(optional components outside the core launcher/runtime caps).

## Startup comparison (warm page cache, CPU-pinned, 30 measured runs)

Measured with `bench/runner.c` (posix_spawn + wait4) and
`bench/compare.py`; each run verified exit code and output hashes against the
pre-flight baseline. Reference manifest paths are held outside the repository
by policy; neutral labels identify the local reference binaries.

| Tool | `--version` median | `--help` median | max RSS (`--version`) | binary bytes |
|---|---:|---:|---:|---:|
| HarneSSS | 0.315 ms | 0.318 ms | 2,464 KiB | 1,471,744 |
| reference-a | 284.723 ms | 320.535 ms | 91,644 KiB | 123,738,288 |
| reference-b | 0.213 ms | 0.209 ms | 1,920 KiB | 18,405,032 |
| reference-c | 4.955 ms | 4.976 ms | 2,250 KiB | 298,425 |

HarneSSS startup gates passed (`version`, `help`, `status_populated`,
`version_fresh_home`; fresh-HOME `--version` median 0.323 ms); median
`status --json` was 0.333 ms with 3,224 KiB max RSS. Relative ordering is
unchanged: HarneSSS is second-fastest behind reference-b and far leaner than
reference-a; reference-c has the smallest binary.

## Live provider check (DeepSeek low)

Isolated HOME/XDG workspace, OpenAI-compatible endpoint, model
`deepseek/deepseek-v4.1-flash`, `--thinking low`, API key supplied only through
an ephemeral environment variable and removed with the temporary directory.
The `usage` events show provider-reported cached/input/output counts for both
turns; the tool result and final answer were correct. Sanitized transcript:
`live-provider/deepseek-low.ndjson`. The provider header file created under
the temporary config directory was mode 0600 and deleted with the workspace;
no credential value is present in this evidence directory.

Final live DeepSeek low check on the final launcher with the `deepseek`
catalog profile (custom Stencil Cloud base URL), model
`deepseek/deepseek-v4.1-flash`, `--thinking low`, and Blood `bread` tool:
exit 0, stdout `MIT` after reading `LICENSE`, empty stderr, protected header
mode 0600, no secret in artifacts. Thinking deltas were streamed for the low
level; usage was provider-reported on both turns (`689/53/689`, then
`758/3/689`, cache read/write included); the sanitized transcript is
`live-provider/deepseek-low.ndjson`.

## Still open for Phase 8

Cost/pricing and reasoning-token subsets, model-catalog population for context
windows, in-file session tree v2/export, middle-truncating tool outputs with
retained full payload paths, resume picker/path-or-id session lookup, remaining
compaction events in the JSONL v2 stream, and additional compaction recovery
events. Full-suite and integration verification must be repeated after those
changes.
