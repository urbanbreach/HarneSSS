# Google Generative and Vertex provider adapter

Scope: `provider.google-generative-vertex`.

## Implementation

- Added native `google` and `vertex` wire adapters in
  `core/provider/google.blood`, `core/provider/cloud_auth.blood`, and
  `core/provider/provider.blood`:
  - Generative Language SSE endpoint
    `<base>/models/<model>:streamGenerateContent?alt=sse` with
    `x-goog-api-key` authentication.
  - Vertex SSE endpoint
    `<base>/projects/<project>/locations/<location>/publishers/google/models/<model>:streamGenerateContent?alt=sse`
    (and the express API-key publisher path when no project is configured).
  - Request encoding for system instructions, user/assistant contents, `inlineData`
    images, function declarations, thought parts with `thoughtSignature`, tool
    calls as `functionCall` with JSON-object arguments, and tool results as
    `functionResponse` keyed by recovered tool name/id.
  - `generationConfig.maxOutputTokens` and `thinkingConfig` budgets mapped from
    thinking levels or numeric model thinking-map values.
  - SSE normalization for text, thought deltas and thought signatures, function
    calls with synthesized deterministic call ids when absent, usage tokens
    (`promptTokenCount`, `candidatesTokenCount`, `cachedContentTokenCount`,
    `thoughtsTokenCount`), `STOP`/`MAX_TOKENS`/safety finish reasons mapped to
    `stop`, `length`, `content_filter`, and prompt block reasons mapped to
    `content_filter`.
  - Stream error events fail closed with `Google stream error: <clipped detail>`;
    unknown finish reasons are rejected; HTTP status failures remain visible as
    provider HTTP status errors.
- Ambient authentication via `core/provider/ambient.blood` and
  `core/provider/cloud_auth.blood`:
  - API keys from `GOOGLE_API_KEY` then `GEMINI_API_KEY` (or explicit provider
    config), sent as `x-goog-api-key`.
  - Application Default Credentials: service-account JWT-bearer exchange (RS256
    signing through fixed-path `openssl`, private key written only to a mode-0600
    temporary file and removed after use), authorized-user refresh tokens,
    external-account token exchange, and GCE metadata server tokens (restricted
    to loopback, metadata host, and link-local metadata addresses).
  - Runtime/OAuth tokens use `Authorization: Bearer`.
- Provider catalog maps `google` to the native `google` wire and adds
  `google-vertex`/`vertex` (`wire=vertex`) with `api_key,adc,service_account`
  auth modes; the legacy `gemini` OpenAI-compatible profile remains available.
  Custom `models.json` providers accept `google-generative`, `google-generative-ai`,
  `google-genai`, `gemini`, `google-vertex`, `vertex`, and `vertex-ai` APIs.
  Model metadata aliases `google-vertex`/`vertex` to the bundled `google` rows
  without switching the configured Vertex provider.
- Startup (`app/config.blood`) resolves credentials fail closed, writes private
  header and (when needed) signing files, records project/location, and keeps
  secret values out of diagnostics; `ProviderConfig.secrets()` redacts bearer,
  API-key, and signing-config values.

## Verification

```sh
blood test core/provider/cloud_tests.blood core/provider/provider_tests.blood core/provider/ambient_tests.blood
blood test app/config_tests.blood app/model_catalog_tests.blood app/credentials_tests.blood
blood check --all-errors
python3 tests/provider_cloud_integration.py ./harness
```

Coverage in `core/provider/cloud_tests.blood` (loopback fixture
`tests/fixtures/provider_cloud_server.py`):

- Google request encoding (system, images, thinking, tools, tool results).
- Fake SSE streams: text, thoughts/signatures, function calls, usage/cache,
  safety/prompt block reasons, stream errors, unknown finish reasons.
- Live loopback tool round trip: path, `x-goog-api-key`, request body, usage,
  second request `functionResponse`.
- ADC service-account token exchange (JWT assertion shape, no private key in
  form body), authorized-user, external-account and metadata tokens, API-key
  precedence, and malformed explicit keys failing closed.
- Stream error and HTTP 401 fixture failures.
- Vertex startup defaults/project/location, native catalog profile, custom
  `models.json` mapping, fail-closed missing/malformed credentials, and secret
  redaction in `app/config_tests.blood`.

`tests/provider_cloud_integration.py` exercises the built `harness` binary:
`providers --json`, Google tool round trip, Google ADC service-account startup
and token exchange, thinking stream, missing-credential rejection, stream errors,
and HTTP auth failure preservation.

## Remaining gaps

- OAuth token caching/refresh across long-running sessions is not persisted;
  credentials are resolved at provider startup.
- Vertex Express API-key routing relies on explicit base URL or no configured
  project; dedicated Vertex model metadata is available through `models.json`
  or the `google` alias.
