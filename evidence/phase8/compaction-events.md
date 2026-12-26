# Compaction trigger and event evidence

Scope: `compaction.triggers` and `headless.jsonl-events` (compaction event
portion).

Implementation:

- Manual `/compact [instructions]` and RPC `compact` use `Agent.compact_now`.
- Automatic threshold compaction preserves full durable history, retains the
  latest-user suffix, retries a failed provider summary once, and emits
  `AgentEvent.Compaction { reason, summary_upto, changed }` before the next
  provider turn. Failed summaries emit `changed: false`.
- HTTP 400 provider responses trigger one compact-and-retry recovery:
  `compact_now` summarizes redacted history, decrements the provider turn for
  retry, and surfaces `Compaction { reason: "overflow", changed: true }`; a
  second 400 fails closed normally.
- Event consumers:
  - ask `--json` v1: `{"event":"compaction","reason":...,"summary_upto":...,"changed":...}`
  - JSONL v2 / RPC: `{"type":"compaction","reason":...,"summaryUpto":...,"changed":...}`
  - SDK: `event_name` returns `"compaction"`.
  - TUI: status row/notice (`context compacted (...)` or
    `context compaction failed (...)`), reason redacted.
  - ACP: accepted and ignored.
- RPC `compact` emits a `compaction` event with `reason: "manual"` on success.

Verification run on 2026-12-26:

```sh
blood test core/agent/agent_tests.blood app/ask_tests.blood \
  core/provider/provider_tests.blood --timeout 60
# passed

python3 tests/rpc_integration.py ./harness
# includes "compact command succeeds" and "compact emits compaction event"
```

Covered cases:

- automatic threshold compaction emits a changed event before the next turn;
- failed summary attempt emits `changed: false` (no durable corruption);
- HTTP 400 overflow compacts once with a summary and retries the provider to
  completion;
- manual RPC compact triggers summarization and surfaces a manual compaction
  event;
- manual compact/compact_now, bounded history retention, redaction before
  summarization, configurable reserve/keep thresholds, and active tool-pair
  preservation remain covered by existing agent/context tests.

Remaining scope: queue events in JSONL v2/RPC and branch summaries.
