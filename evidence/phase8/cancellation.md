# Tool cancellation evidence

Scope: `core.tool-cancellation`.

Implementation:

- Group cancellation: `Agent.cancel()` sets cancellation, aborts the active
  provider/shell/capability session, marks uncertain operations, produces
  `ERROR cancelled` results for queued calls, and terminates child process
  groups.
- Individual cancellation: `Agent.cancel_tool(call_id)` cancels one queued call
  (removed from the queue with a paired `ERROR cancelled` `ToolResult`) or the
  active front call (aborts child/tool state, records the pending operation as
  uncertain, emits `ERROR cancelled`, and leaves remaining queued calls ready).
- Tool results remain paired with assistant tool-call ids; turn increments only
  when the queue drains.
- Child cleanup uses the shared shell/capability abort path verified by existing
  process-group tests.

Verification run on 2026-12-26:

```sh
blood test core/agent/agent_tests.blood --timeout 60
# 46 passed, 0 failed

python3 tests/capability_tools_integration.py ./harness
# 146 capability integration checks, including TUI/capability/classic delegate
# process-tree cancellation and process-groups cleanup
```

New tests:

- `individual tool cancellation pairs a queued call with an aborted result`
  verifies queue removal, paired `ToolResult` id/content, and unknown-id no-op.
- `individual active tool cancellation aborts and records uncertainty` verifies
  active shell abort, `ERROR cancelled` result, uncertain operation record, and
  Ready status.
- Existing group cancellation tests cover every active state, shell/capability
  descendant cleanup, and idempotent terminal states.
