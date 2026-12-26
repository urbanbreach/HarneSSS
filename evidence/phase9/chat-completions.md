# OpenAI-compatible chat completions

The primary OpenAI-compatible provider now covers the remaining parity gaps:

- **Images:** user image blocks encode as `content` arrays containing text and
  `image_url` data URLs; live models without `imageInput` reject image-bearing
  requests before spawn.
- **Finish-reason taxonomy:** `stop`, `length`, `tool_calls`, `content_filter`,
  `error`, legacy `function_call`, and unknown values normalize fail-closed
  (`error` remains incomplete). `content_filter` ends the agent turn with an
  explicit failure.
- **Missing finish reasons:** `compat.supportsFinishReason=false` from
  `models.json` infers `stop` or `tool_calls` at stream EOF; `[DONE]` infers
  the same when no finish reason arrived. Streams that end without either
  remain incomplete and retryable.
- **Existing coverage retained:** text/thinking streaming, multi-tool calls,
  usage/cache fields, retries, timeouts, cancellation, and request/response
  bounds.

Verification: `core/provider/provider_tests.blood` finish-reason and image
tests, `app/model_catalog_tests.blood` compat parser test,
`app/config_tests.blood` custom-provider compat loading test, plus the full
provider/config suites.
