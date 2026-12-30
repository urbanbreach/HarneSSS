# Phase 9 implementation evidence

Phase 9 delivered the provider profile catalog, API-key and OAuth/workload
authentication, six native wire adapters, ambient cloud credentials, the model
catalog and overrides, multimodal image handling, and supporting tests. The
initial catalog/auth and Responses slices below are historical records; the
linked evidence files cover the completed work, and the residual limitations
section is the current status.

## Initial catalog and auth slice (historical)

Implemented provider profile catalog (`app/provider_catalog.blood`) and
`harness providers [--json]`: profiles covering OpenAI-compatible hosted
endpoints, Anthropic Messages, native Google/Vertex/Bedrock profiles, and
local loopback OpenAI-compatible servers (Ollama, LM Studio, llama.cpp, vLLM).
The initial slice seeded 29 legacy profiles; `harness providers --json` is now
the authoritative list (bundled catalog profiles plus built-in profiles).

`app/config.blood` resolves provider wire/default base/key environment from
the catalog, supports standard provider API-key environment variables as a
fallback, allows local loopback providers without a key (placeholder local
credential), and writes credentials through the existing 0600 atomic store.
`app/auth_cli.blood` adds `harness auth login|logout|check|print-api-key|
print-bearer-token` with keys read only from stdin, never argv.

Verified:

```sh
blood test app/config_tests.blood
python3 tests/auth_integration.py ./harness
./harness providers --json
```

`app/config_tests.blood` covers catalog defaults, local endpoint credential
choice, and unknown-provider rejection. `tests/auth_integration.py` covers
private config/header modes, catalog login (DeepSeek), custom base URL,
credential checks/printing, logout purging, and usage errors.

## Responses-style adapter

`evidence/phase9/responses/` documents the native Responses wire kind
(`openai-responses` custom provider API), request input items, flat tools,
reasoning effort, namespace-preserving tool calls, usage/cache tokens,
incomplete length mapping, and error taxonomy fixtures. Covered by
`blood test core/provider/provider_tests.blood` and
`blood test app/config_tests.blood`.

## Completed Phase 9 evidence

- **Native wires:** `evidence/phase9/chat-completions.md` (OpenAI-compatible
  chat completions), `messages-adapter.md` (Anthropic Messages thinking replay),
  `responses/README.md` (OpenAI Responses), `google-vertex.md` (Google
  Generative Language and Vertex AI), and `bedrock-converse.md` (AWS Bedrock
  Converse with event-stream decoding and SigV4/ambient auth).
- **Authentication:** `oauth/README.md` (authorization-code PKCE, device flow,
  refresh/revocation, multi-account store), `oauth/workload-identity.md`
  (RFC 8693 token exchange), `ambient-cloud-credentials.md` (Bedrock and Google
  ADC resolvers), `secret-commands.md` (`!command` API-key resolution).
- **Cloud/catalog/provider specifics:** `azure/README.md`, `cloudflare/README.md`,
  `openrouter/README.md`, `llama/README.md`, `provider-catalog-data.md`,
  `custom-endpoints-metadata.md`, `capabilities-metadata.md`, `model-catalog.md`,
  `thinking-levels.md`, `virtual-models.md`, `dynamic-discovery.md`,
  `selection-flags.md`, `decision-models.md`, `image-models.md`,
  `discovery/fixtures.json`, and `virtual-models/check_persistence.py`.
- **Multimodal:** `multimodal-content-blocks.md`,
  `multimodal-image-input-resize.md` (`bimg` resize/compression), and
  `multimodal-tool-image-results.md`.
- **Crypto helpers:** `crypto/README.md` and `crypto/security-review.md`
  (`core/crypto/crypto.blood` uses unaudited `std.crypto` SHA-256/HMAC and
  bounded `/dev/urandom` for non-transport helpers; TLS remains host curl).

Representative verification commands (see each evidence file for the full
slice-specific commands):

```sh
blood test core/provider/provider_tests.blood core/provider/cloud_tests.blood core/provider/ambient_tests.blood
python3 tests/provider_cloud_integration.py ./harness
python3 tests/oauth_integration.py ./harness
python3 tests/models_integration.py ./harness
python3 tests/provider_live_smoke.py ./harness
```

## Residual limitations

- **Ambient cloud token refresh at startup:** Google ADC/Vertex and Bedrock
  ambient credentials are resolved when the provider loads. Long-lived
  sessions do not persist refreshed STS/ECS tokens or rotate expiring ambient
  session tokens, and Google ADC exchange is not re-run in process; a new
  provider load is required. OAuth account credentials in `auth.json`
  (including workload-identity accounts) refresh automatically under
  `auth.lock` and are a separate path.
- **Bedrock coverage limits:** Claude `additionalModelRequestFields.thinking`
  budgets are the only provider-specific reasoning request fields injected;
  other model families' reasoning fields are not sent. Guardrail configuration
  and citation/delta metadata blocks beyond text, tool-use, and reasoning are
  not emitted or surfaced.
- **Live validation scope:** automated coverage uses loopback/fake servers and
  fixtures for every wire. Manual live validation exercised Stencil Cloud
  DeepSeek Chat Completions in Phase 7, and `tests/provider_live_smoke.py`
  provides a deterministic loopback OpenAI-compatible smoke plus an optional
  Stencil live smoke (report: `evidence/phase17/live-provider-smoke.json`).
  Native Anthropic Messages, Responses, Google/Vertex, and Bedrock endpoints
  and the rest of the catalog are covered by loopback fixtures/unit tests, not
  live conformance runs. TLS verification remains the host curl/OpenSSL
  default with no independent TLS audit.
- **Multimodal UI entry:** headless `ask`/JSON v2 image attachments and
  `read_file` raster images are implemented; TUI clipboard paste/drag image
  entry remains outside Phase 9 evidence.
- Older per-slice notes (for example the last paragraph of `model-catalog.md`)
  describe the state at the time of that slice; `docs/providers-auth.md` and
  this README reflect the current implemented scope.
