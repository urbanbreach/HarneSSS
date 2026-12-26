# Usage, reasoning, and cost evidence

Scope: `core.usage-cost` in `docs/parity.json`.

Implementation:

- `harness.provider.Usage` tracks `input`, `output`, `cache_read`,
  `cache_write`, and `reasoning` tokens. OpenAI-compatible streams parse
  `reasoning_tokens`, `completion_tokens_details.reasoning_tokens`,
  `output_tokens_details.reasoning_tokens`, and `thinking_tokens`; Anthropic
  usage blocks parse the same reasoning fields.
- `Agent` accumulates usage and per-turn cost in micro-dollars using catalog
  pricing loaded into `ProviderConfig` (`pricing_known`,
  input/output/cache-read/cache-write rates). `Agent.cost_micros()` returns the
  session cost or `None` when pricing is unknown.
- Session state persists `usage_input/output/cache_read/cache_write/reasoning`
  and `cost_micros` with zero defaults for v1/v2 migration; `Agent.resume`
  restores both usage and cost.
- TUI accumulates actual provider usage and cost; the footer shows approximate
  counters with a leading `~` only when provider usage is absent, and shows
  `$dollars.ffff` when pricing is known.
- RPC `get_session_stats` returns usage fields, `costMicros`, and
  `pricingKnown`; RPC and JSONL v2 `message_update` usage payloads include
  per-turn `costMicros` and `pricingKnown`.
- `model_cost_micros` / `model_cost_for` remain available for catalog pricing
  callers.

Verification run on 2026-12-26:

```sh
blood test --timeout 60
# 505 passed, 0 failed

python3 tests/rpc_integration.py ./harness
# includes session stats usage/cost field and compact event checks

python3 tests/json_v2_integration.py ./harness
# checks=26 failures=0
```

Covered cases: OpenAI/Anthropic usage and reasoning parsing, agent usage/cost
accumulation, snapshot/resume usage and cost persistence, TUI footer cost and
approximate marker, RPC usage/cost stats and per-turn cost fields, JSONL v2
per-turn cost fields, pricing unknown returning `None`, and missing pricing
handling.
