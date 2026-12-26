# JSONL v2 queue updates

## Scope

- `app/json_v2.blood`
- `tests/json_v2_integration.py`

## Behavior

`harness --mode json-v2` (and the `ask --mode json-v2` / `json-v2` aliases)
now emits schema-conforming `queue_update` events:

```json
{"type":"queue_update","steering":["..."],"followUp":["..."]}
```

- After the `session` header, the stream emits an initial queue snapshot for both
  queues (empty arrays when no prompts were queued).
- Repeatable `--steer TEXT` and `--follow-up TEXT` flags accept queued prompts
  in both `--flag value` and `--flag=value` forms. The combined queue is bounded
  to 16 prompts (matching the TUI `MAX_QUEUED_PROMPTS` bound); empty, oversized,
  NUL-containing, missing, or overflowing inputs fail closed with usage exit 2.
- Queued prompts are redacted through the same `jv2_text` path as every other
  stream field before they appear in `queue_update` arrays.
- After a turn completes (`Done`), the deterministic headless drain matches the
  TUI defaults: steering is drained first, one prompt at a time, then follow-up
  one at a time. Each change emits a fresh `queue_update` snapshot, then the
  next prompt is applied through `Agent.follow_up` with user `message_start` /
  `message_end` records and a new `turn_start`.
- `agent_end` and `agent_settled` are emitted once after both queues are empty.
  Provider errors and cancellation keep their existing fail-closed terminal
  events and do not drain remaining queue entries.

## Tests added

`tests/json_v2_integration.py`:

- Assert the initial queue snapshot follows the session header with empty
  `steering` and `followUp` arrays.
- Run with `--steer` and `--follow-up` inputs and assert the full sequence of
  queue snapshots: initial both-queued, steering one-at-a-time drain, follow-up
  drain, final empty snapshot.
- Assert the corresponding user prompt `message_end` content order.
- Assert missing `--steer` values and queues over the bound exit with usage 2.

## Verification

Rebuilt the JSON-v2 helper with
`blood build --lto thin --opt 3 harness.rpcbox.main -o harness-rpc`
(2,468,032 bytes) because the launcher delegates `--mode json-v2` to
`harness-rpc`.

```sh
python3 tests/json_v2_integration.py ./harness
python3 tests/json_events_v2.py ./harness
```

Observed:

- `python3 tests/json_v2_integration.py ./harness` —
  `checks=35 failures=0`, including `initial queue_update shape`,
  `queue updates reflect steering-before-follow-up drain`,
  `queued user prompts preserve order`, `queued run settles cleanly`,
  `json-v2 missing steer value rejected`, and `json-v2 bounded queue rejected`.
- `python3 tests/json_events_v2.py ./harness` —
  `ok: json events v2: 26 event types, 4 fixture files, 37 fixture lines, 13 live lines`.
