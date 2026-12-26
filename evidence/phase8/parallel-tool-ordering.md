# Parallel tool execution with deterministic ordering

## Scope

- `core/agent/agent.blood`
- `core/agent/agent_tests.blood`

## Behavior

An assistant response may queue several tool calls. The agent now dispatches
independent calls through one ordered `tool_queue` while each call owns its own
running session:

- Approved and non-approval calls are started without waiting for an earlier
  in-flight shell or capability call to finish, so independent long-running
  tools overlap in time.
- Permission requests still use the single shared `Agent.tool` decision path
  and remain sequential in call order. A decision for call `n+1` is requested
  only after call `n` was asked/decided; rejecting it appends the usual
  `ERROR permission denied` result without spawning the rejected child.
- Every started call records its result in an outcome buffer keyed by call id.
  `Agent.next` emits `.ToolResult` events only for the first remaining call in
  `tool_queue`, so results and events stay in the original call order even when
  a later call finishes first.
- Polling iterates every running shell/capability session on each `Agent.next`.
  Synchronous actions (read/list/write) complete through the same outcome
  buffer, preserving their existing behavior.
- Group cancellation (`Agent.cancel`) aborts every running session, including
  each capability's token-scoped descendant sweep, and pairs every queued call
  with an `ERROR cancelled` result in call order. Running calls are reported as
  uncertain; unstarted calls are not.
- Per-tool cancellation (`Agent.cancel_tool`) aborts that call's child only. If
  an earlier call is still active, its cancellation outcome is buffered so the
  final message order remains deterministic; completed calls are left intact.
- `Agent.close` aborts all live tool children before the agent is consumed.
- `Agent.follow_up` cancels queued/running work through the same ordered path
  before accepting replacement input.

## Focused tests added

`core/agent/agent_tests.blood`:

- `independent shell calls overlap while tool results stay in call order` — the
  first shell waits on a gate file created by the second shell; success proves
  overlap without timing flakiness, and both results are asserted in call order.
- `parallel permission rejection keeps call order and never starts the rejected call`
  — sequential permission decisions (approve then reject), ordered results, and
  no rejected-side-effect marker.
- `parallel group cancellation aborts every child and pairs ordered results` —
  two long-running shells, group cancellation, ordered `ERROR cancelled` results,
  two uncertain operations, and verified child exit.
- `individual parallel cancellation aborts one child and preserves result order`
  — cancels the second running shell while the first finishes; output order and
  descendant cleanup are verified.

## Verification

```sh
blood check core/agent/agent.blood
blood test core/agent/agent_tests.blood --timeout 30
```

Observed:

- `blood check core/agent/agent.blood` — `ok: check`.
- `blood test core/agent/agent_tests.blood --timeout 30` —
  `listed=0 picked=54 executed=53 passed=54 failed=0 skipped=0 refused=0 cached=1`.
