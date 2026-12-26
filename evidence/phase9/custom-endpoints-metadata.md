# Custom endpoint model metadata

`models.json` model entries now validate and expose additional metadata through
`harness models --json`:

- `inputLimits` — allowed keys are `maxRequestBytes` and `images`; `images`
  allows `maxPerMessage`, `maxPerRequest`, and `resize` (`maxWidth`,
  `maxHeight`, `maxBytes`, `jpegQuality`) with strict numeric bounds.
- `promptCache` — `short` and `long` lifetimes in seconds (0..10,000,000).
- `compat` — bounded JSON object (<=16 KiB) with validated printable keys.
- `thinkingLevelMap`, `samplingParams`, and `samplingParamsByThinkingLevel`
  (covered by the thinking-level evidence).

All three are optional; omitted fields serialize as empty objects or zero
lifetimes. Invalid shapes, unknown keys, out-of-range values, and oversized
objects fail closed during `models.json` loading.

## Runtime enforcement

- `modelOverrides`, `imageModelOverrides`, and `classifierModelOverrides`
  merge object fields into matching built-in/custom entries (unknown ids are
  ignored; invalid shapes fail catalog loading closed).
- Provider and model `compat` objects merge into runtime flags: developer role,
  strict tool schemas, reasoning effort, usage streaming, max-token field, and
  thinking format. Model `maxTokens` maps to provider max-token fields;
  `promptCache` maps to Anthropic `cache_control.ttl` (`5m`/`1h`).
- Model-level `baseUrl`, `api`, and `headers` overlay provider endpoint
  metadata for OpenAI-compatible, Anthropic Messages, and Responses wires.
- Custom providers support `authHeader` and header-only authentication; API
  keys and headers resolve `$VAR`, `${VAR}` (including embedded forms), leading
  `!command`, and `$$`/`$!` escapes with fail-closed validation and mode-0600
  header files.

## Verification

```sh
blood test app/model_catalog_tests.blood --timeout 120   # 19 passed
blood test app/config_tests.blood --timeout 120          # 18 passed
python3 tests/models_integration.py ./harness            # all checks passed
python3 tests/provider_cloud_integration.py ./harness    # all checks passed
```

`tests/models_integration.py` verifies the JSON output for input limits, resize
profile, cache lifetimes, compatibility flags, custom provider startup, and
secret redaction. `app/config_tests.blood` verifies built-in provider
overrides, model endpoint/header overlays, header-only/authHeader behavior,
command key interpolation, compat/cache/max-token runtime mapping, and request
bodies.
