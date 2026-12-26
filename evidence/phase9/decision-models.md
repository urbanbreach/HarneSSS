# Classifier (decision) models

Implemented in `core/provider/model_tasks.blood` with catalog-aware wrappers in
`app/model_catalog.blood`:

- **Request contract:** strict JSON `kind` (`choice` | `bool` | `score`),
  `question`, required JSON `state` (accepted as a JSON string or inline JSON
  value, bounded at 64 KiB and exactly one JSON value), `choices` (2..64 unique
  non-empty strings for `choice`), `min`/`max` finite increasing bounds for
  `score` (default 0..1), and optional validated `images` (existing canonical
  image block limits). Unknown/duplicate fields, invalid kinds, malformed state,
  duplicate/oversized choices, invalid bounds, and invalid images fail closed.
- **Answers:** strict typed JSON output:
  - choice: `{"choice":"x","probabilities":{"x":0.7,...}}` with all choices
    covered, probabilities in 0..1, sum within 0.99..1.01, selected choice
    declared;
  - bool: `{"value":true|false,"probability"?:0..1}`;
  - score: `{"score":number,"probability"?:0..1}` within declared `min..max`.
- **Execution:** `run_decision` runs one completion through the provider
  adapter with tool capabilities disabled, collects bounded text only, rejects
  tool calls, incomplete turns, non-`stop` finish reasons, and provider errors;
  returns `DecisionResult` with typed answer, probability/probabilities,
  normalized `Usage`, and catalog-priced `cost_micros`. Fake-provider tests
  exercise usage and micro-cent costing.
- **Catalog integration:** `catalog_decision_question` requires a known
  `classifier` model entry and enforces its `imageInput` capability before
  returning a validated question; `run_catalog_decision` combines that lookup
  with execution. Unknown classifier models and image-bearing questions on
  text-only models fail closed with actionable diagnostics.

Fixtures: `evidence/phase9/decision-models/fixtures.json`.

Verified:

```sh
blood test core/provider/provider_tests.blood --timeout 80   # 34 passed, includes decision parsing/execution/cost tests
blood test app/model_catalog_tests.blood --timeout 80        # 17 passed, includes catalog classifier capability/type tests
```

Residual boundary: classifiers use the existing chat-completions/provider
adapter with a strict JSON answer prompt; dedicated provider-native classifier
endpoints are not added.
