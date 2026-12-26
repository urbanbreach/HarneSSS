# OpenRouter catalog refresh

`harness models --refresh-openrouter` performs a key-scoped model listing:

- Requires `OPENROUTER_API_KEY` or `HARNESS_OPENROUTER_API_KEY`; key material is
  written only to a mode-0600 temporary header file in the harness config
  directory, passed to fixed-host `/usr/bin/curl` via `--header @file`, and
  removed on exit.
- Fetches `https://openrouter.ai/api/v1/models` by default (HTTPS or exact
  loopback HTTP; `HARNESS_OPENROUTER_MODELS_URL` is a loopback test override),
  with scrubbed env, redirects disabled, 20 s deadline, and 1 MiB response cap.
- Maps `id`, `name`, `context_length` (fallback `top_provider.context_length`),
  `top_provider.max_completion_tokens`, supported reasoning parameters,
  architecture image modality, and per-token pricing (`prompt`, `completion`,
  `input_cache_read`/`cache_read`, `input_cache_write`/`cache_write`) into the
  validated `models-cache.json` schema; malformed entries are skipped and an
  empty result fails closed.
- Validation uses the same strict catalog parser and atomic mode-0600 write as
  generic refresh, preserving the previous cache on any failure.

Verified by `python3 tests/models_integration.py ./harness`:
- loopback server receives `Authorization: Bearer or-secret-key` and `/openrouter/models` path;
- context/max/reasoning/image/pricing metadata round-trips through `models --provider openrouter --json`;
- missing key, malformed response, and conflicting flags fail closed while retaining cache;
- temporary header file is removed and the secret never appears in output.
