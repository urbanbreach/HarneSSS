# Phase 8 error, truncation, and exit-class fixtures

Golden expectations are in `error-truncation-fixtures.json`. The CLI-level suite is `tests/error_semantics_integration.py`; it runs a loopback OpenAI-compatible stream fixture through the real `harness ask` binary and checks stdout/stderr, exit status, retry order, provider request count, bounded tool context, session persistence, and write suppression.

| Case | Observed behavior |
|---|---|
| Partial/malformed JSON | Exit `1`; JSON mode emits one `error` event containing `malformed provider JSON at byte ...`, no `done` event, stderr empty. |
| Stream cutoff | Exit `1`; provider is retried exactly 3 times (`attempt` 1, 2, 3; message `provider ended before a complete response`), four total requests, final `error` event, no `done` event. |
| Length stop | Exit `1`; text mode suppresses partial stdout, stderr contains `provider response exceeded its length limit`. |
| Tool truncation | Exit `0`; second provider turn receives a bounded tool result (`<= 16384` bytes) with `[tool output truncated: call=call_big ... crc32c=... session history]`; full 40 KiB payload remains in the session store; stderr empty. |
| Permission denial | Exit `3`; text mode prints `permission required: ...` on stderr, stdout empty, write is not executed. |
| Usage error | Exit `2`; stderr carries `usage: harness ask ...`. |
| Aborted turn | ACP `session/cancel` mid-turn ends with `stopReason: cancelled` (and no file write on cancelled permission outcome); see `tests/acp_integration.py`. Agent cancellation is also covered by `core/agent/agent_tests.blood` and TUI cancellation by `app/ui/run_tests.blood`. |

Unit coverage: `core/provider/provider_tests.blood` (malformed JSON, incomplete streams, Anthropic length/truncated blocks, invalid tool JSON) and `core/agent/agent_tests.blood` (no retry after emitted/malformed output, truncation markers and exact boundaries, active turns preserved, stored messages untouched, interruption recovery).

Verification commands:

```sh
python3 tests/error_semantics_integration.py ./harness
python3 tests/acp_integration.py ./harness ./harness-acp
blood test core/provider/provider_tests.blood
blood test core/agent/agent_tests.blood
```
