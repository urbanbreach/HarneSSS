# Responses-style provider adapter

Scope: `provider.responses` in `docs/parity.json`.

- Wire kind: `Responses` (`ProviderConfig.openai_responses`), selected from
  `models.json` custom providers with `"api": "openai-responses"`. Requests
  post to `<baseUrl>/responses` with the managed Bearer authorization header.
- Request encoding (`encode_responses_request_for_thinking_parts`) maps:
  system messages -> `instructions`; user messages -> `input_text` message
  items; assistant text -> `output_text` message items; assistant tool history
  -> `function_call` items with `call_id`/`name`/quoted JSON arguments; tool
  results -> `function_call_output` items; tools -> flat
  `{type:"function", name, description, parameters}` declarations; thinking
  levels -> `reasoning.effort`; optional `max_output_tokens` and merged
  sampling parameters.
- Streaming parser (`push_responses`) handles text deltas
  (`response.output_text.delta`), refusal deltas, reasoning summary/text
  deltas, `response.output_item.added`/`done` (including `namespace` preserved
  on `ToolCall.tool_namespace`), function-call argument deltas and `done`
  fallbacks, `[DONE]`, `response.completed`, `response.incomplete`
  (`max_output_tokens` -> `length`, `content_filter`), `response.failed`, and
  `error` events failing closed.
- Usage normalization reads `input_tokens`, `output_tokens`,
  `input_tokens_details.cached_tokens`, and
  `output_tokens_details.reasoning_tokens`.
- Fixtures: `request.fixture.json`, `stream-tool.sse`,
  `stream-incomplete.sse`, `stream-error.sse`.
- **Reasoning items and deferred handles:** stream parsing captures reasoning
  item ids, summary/content text, and `encrypted_content`, emits thinking/text
  events once across delta and completed-output paths, and replays full
  reasoning items in subsequent `input[]` before assistant/function-call items.
  `DeferredHandle` fields (`provider`, `modelId`, `api`, `id`, optional
  `expiresAt`/`pollAfterMs`/`data`) serialize/deserialize with validation;
  `response.created`/`in_progress` captures ids, `background`/completion window
  and `previous_response_id` encode into requests, and
  `fetch_deferred_response` polls `GET /responses/{id}` over the bounded fixed
  host transport, returning status, events, tools, usage, and reasoning fields.
  Fixture: `deferred_server.py`.
- Verification: `blood test core/provider/provider_tests.blood` (37 passed;
  request encoding, tool namespace preservation, reasoning/tool/text stream
  reassembly, reasoning item round-trip, deferred handle serialization,
  loopback deferred fetch, usage, incomplete length, refusal, error fail-closed)
  and `blood test app/config_tests.blood` (`openai-responses` custom provider
  load/header). `python3 tests/models_integration.py ./harness` and
  `python3 tests/provider_cloud_integration.py ./harness` pass.
