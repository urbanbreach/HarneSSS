# Model catalog and `models.json` evidence

Scope: Phase 9 model catalog metadata, custom model definitions, and custom
provider startup (`provider.catalog-data`, `models.catalog-refresh-offline`,
`provider.custom-endpoints` notes).

Implementation:

- `app/model_catalog.blood` provides a compact bundled catalog (three primary
  model entries) plus custom metadata from `$XDG_CONFIG_HOME/harness/models.json`
  with strict, fail-closed validation (single JSON object, provider/model
  identifier bounds, context and output token bounds, modality/type allowlists,
  duplicate rejection, symlink refusal, 256 KiB bound).
- Custom entries merge with bundled entries by `(provider, id, type)`;
  provider API keys in `models.json` are never serialized by catalog output.
- Cost metadata is parsed from `models.json` (`input`, `output`, `cacheRead`,
  `cacheWrite` USD per million tokens) and exposed as integer micros per
  million tokens.
- `harness models [--provider NAME] [--json]` lists bundled + cached + custom
  metadata, with precedence bundled < cache < user `models.json`.
- `harness models --refresh URL` performs the explicit online catalog refresh
  through fixed `/usr/bin/env` + `/usr/bin/curl` with a 20s timeout and 256 KiB
  bound, validates the downloaded catalog document before writing, and
  atomically replaces `$XDG_CONFIG_HOME/harness/models-cache.json` at mode
  0600. Network/validation/write failures leave the previous cache untouched;
  `harness models --clear-cache` invalidates it. Cached metadata stays usable
  offline for `models`, runtime context resolution, and RPC listings.
- RPC `get_available_models` includes catalog entries for the active built-in
  provider and always includes the current model.
- Custom providers declared in `models.json` (`baseUrl`, `api`, `apiKey`) are
  selectable as the configured provider: `openai-completions` and
  `anthropic-messages` map to the native wires; `$NAME`/`${NAME}`,
  `!command`, and `$$`/`$!` key forms resolve fail-closed; provider headers
  remain mode-0600 private files.

Verification run on 2026-12-26:

```sh
blood test app/config_tests.blood app/model_catalog_tests.blood --timeout 60
# custom provider startup and apiKey template tests pass

python3 tests/models_integration.py ./harness
# 22 checks passed (JSON/text output, provider filter, custom override,
# pricing, image type, no secret exposure, bad JSON and symlink refusal,
# custom-provider RPC startup and private header, explicit refresh, private
# cache, invalid-refresh preservation, offline cache use, user precedence, and
# cache clearing)
```

Remaining work is tracked in `docs/parity.json`: full catalog coverage of the
parity provider/model matrix, native wire adapters beyond current OpenAi and
Anthropic paths, and custom provider headers/compat/cache/thinking-map fields.
