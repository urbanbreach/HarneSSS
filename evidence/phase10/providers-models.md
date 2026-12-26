# Extension providers, models, auth, and streaming (`extension.providers-models`, `provider.extension-seam`)

Built-in providers remain native Blood code in `core/provider/**`. Extensions
registered with the `providers` capability participate through the shared
extension runtime/resident path:

- `models` / `refresh-models`: existing model-catalog discovery and cache flow
  (`app/model_catalog.blood`, verified by `app/model_catalog_tests.blood` and
  `evidence/phase9/dynamic-discovery.md`) consumes credential-free provider and
  model documents, including virtual model router entries.
- `auth`: `app/extension_providers.blood` validates auth descriptors
  (`methods`: api_key/oauth_pkce/device_code/env, env names, login mode, auth
  URL) and exposes them through `harness extension provider auth`.
- `login`: network-equivalent and explicitly approved (`--yes`); supports
  `ok` (credential header lines stored mode 0600 via the private provider header
  store and never echoed), `redirect`, and `device` flows. Device/redirect URLs
  and codes are bounded and validated.
- `stream`: v2 streaming frames (`Resident.call_stream`) are reconstructed with
  the shared bounded client; payload bytes/chunks are bounded.
- Registry rows (`harness extension provider list --json`) combine enabled,
  trusted extension providers/models with counts and virtual-model type;
  built-in providers are never replaced.
- Seam helpers for the native provider/config owner (those files were not
  edited here by design): `app/extension_providers.blood` exposes
  `extension_stream_command(extension, approved)`, which verifies the locked,
  trust-enabled `providers` extension entry byte-for-byte against its manifest
  SHA-256 and returns the scrubbed argv (`/usr/bin/env -i PATH=... HOME=...
  <entry>`), and `extension_provider_config(provider, approved)`, which resolves
  a registered provider directly from the live registry (baseUrl/api/key) when
  the discovery cache is absent. Minimal native seam needed: in
  `app/config.blood` provider resolution, fall back to `extension_provider_config`
  when `custom_provider_config` returns none; when the chosen model entry's
  source starts with `extension:`, call `extension_stream_command` and pass the
  argv to `ProviderSession.start` (owned in `core/provider/provider.blood`),
  which should spawn that argv via `ExtensionClient.call_stream(capability=
  "providers", operation="stream", payload={"provider","model","request"})` and
  feed the returned SSE bytes into the existing native
  `StreamState`/`ProviderSession` parser. Network-permission providers stay on
  the native path unless the caller passes approval. Built-in providers remain
  native.

Fixtures: `tests/fixtures/extension_v2_plugin.py` (provider/model/virtual/auth/
login/stream; the `stream` operation emits native SSE completion chunks) and
`evidence/phase9/discovery/providers_fixture.py` (HNS1 discovery).

Verification:

```sh
blood test app/model_catalog_tests.blood
blood test app/extensions_tests.blood
python3 tests/extension_phase10_integration.py ./harness   # after parent root rebuild
```
