# Thinking levels and sampling parameters

Model metadata now carries optional `thinkingLevelMap`, `samplingParams`, and
`samplingParamsByThinkingLevel` fields. Validation is strict and bounded:

- Map keys are limited to `off`, `minimal`, `low`, `medium`, `high`, `xhigh`,
  and `max`; duplicate keys are rejected.
- Map values must be printable ASCII strings (<=64 bytes) or `null` to hide the
  level.
- Sampling parameter objects must be JSON objects (<=8 KiB), reject duplicate
  keys, and may not override structural request keys (`model`, `stream`,
  `messages`, `tools`, `tool_choice`).

## Runtime behavior

`resolve_thinking_for(provider, model, level)` loads the active model entry and:

1. Clamps every non-off level to `off` when the model does not declare
   `reasoning: true`.
2. Clamps `xhigh`/`max` to `high` when no `thinkingLevelMap` is present, since
   they are opt-in.
3. Honors `thinkingLevelMap`: a string is used as the provider reasoning value
   (`reasoning_effort` for OpenAI-compatible requests), while `null` or an
   unmapped `xhigh`/`max` clamps to the nearest supported tier, searching
   upward first and then downward.
4. Merges `samplingParams` with the effective level's
   `samplingParamsByThinkingLevel` (`later values win per key`) and appends
   those fields to OpenAI-compatible request bodies.

Anthropic Messages keeps its per-level thinking budgets and `max_tokens`
adjustment, while `off` omits the thinking block.

## Verification

```sh
blood test app/model_catalog_tests.blood core/provider/provider_tests.blood app/config_tests.blood
python3 tests/models_integration.py ./harness
```

Covered cases include hidden `minimal`, mapped `xhigh`, hidden `max` clamping
to the next supported level, non-reasoning models clamping to `off`, sampling
base/level merge overrides, invalid map/sampling rejection, metadata display,
and OpenAI request encoding with custom effort and sampling fields.
