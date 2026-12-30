# Providers and authentication

`harness providers [--json]` is the authoritative list of built-in catalog
profiles, including OpenAI, Anthropic, DeepSeek, Stencil (OMP Pass), OpenRouter,
Groq, Cerebras, xAI, Mistral, Together, Fireworks, NVIDIA, Gemini-compatible,
Google Generative Language, Google Vertex, AWS Bedrock, Moonshot, MiniMax, ZAI,
Hugging Face, Baseten, AI Gateway, Zen, Radius, TypeSafe, Qwen, Kimi, Xiaomi,
Azure OpenAI, Cloudflare Workers AI, Cloudflare AI Gateway, and loopback
profiles for Ollama, LM Studio, llama.cpp, and vLLM, plus OAuth and
subscription presets. Each profile declares its native wire adapter (`openai`
Chat Completions, `anthropic` Messages, `responses` OpenAI Responses, `google`
Generative Language, `vertex` Vertex AI, or `bedrock` Bedrock Converse), default
endpoint when known, primary API-key environment variable, auth modes, and
local/loopback flag. The `zen` profile requires an explicit base URL;
`bedrock`/`amazon-bedrock` derive a regional endpoint from ambient AWS
configuration.

## Configuration and credential precedence

Provider settings come from user config (`$XDG_CONFIG_HOME/harness/config.json`,
mode 0600), project config (restricted keys, trusted workspaces only), and
environment variables (`HARNESS_PROVIDER`, `HARNESS_<PREFIX>_BASE_URL`,
`HARNESS_<PREFIX>_MODEL`, `HARNESS_<PREFIX>_API_KEY`, the catalog profile's
API-key env, `HARNESS_THINKING`, `HARNESS_CONTEXT_WINDOW`). The launcher's
`--provider`/`--model` flags resolve overrides through the effective provider's
environment slot before delegating to runtime/helper processes.
`load_provider` validates provider, model, URL, bounds, and permissions fail
closed. Credential headers live in mode-0600 files inside a mode-0700
`harness/providers` directory created component-wise with no-follow checks.
`api_key` values beginning with `!command` are resolved through `/bin/sh -c`
with bounded output and fail-closed diagnostics; the command text stays in
config, while only the resolved key is written to the private header file.

## Native wire adapters

The catalog selects one of six native wire adapters; `harness providers --json`
reports the wire for each profile.

- **OpenAI Chat Completions (`openai`)** — text/thinking streaming, multi-tool
  calls, usage/cache fields, finish-reason normalization (`stop`, `length`,
  `tool_calls`, `content_filter`, `error`, legacy `function_call`, and unknown
  values fail closed), image data-URL content arrays, retries, timeouts,
  cancellation, and request/response bounds. `compat` flags (developer role,
  strict tool schemas, reasoning effort, usage streaming, max-token field,
  thinking format, and `supportsFinishReason`) apply to request encoding and
  stream completion.
- **Anthropic Messages (`anthropic`)** — thinking blocks with signatures and
  redacted thinking replay, `tool_use`/`tool_result`, base64 image sources,
  cache read/write tokens, and stop-reason normalization.
- **OpenAI Responses (`responses`)** — input items, flat tools,
  namespace-preserving tool calls, reasoning effort, usage/cache tokens,
  deferred handles, incomplete-length mapping, and error taxonomy. Custom
  providers accept `openai-responses`/`azure-openai-responses`; the `azure` and
  `openai-subscription` profiles use this wire.
- **Google Generative Language (`google`)** and **Vertex AI (`vertex`)** —
  `:streamGenerateContent?alt=sse` requests with `x-goog-api-key` or Google
  ADC/service-account auth, tool round trips, thinking configuration, and SSE
  event/usage normalization. Vertex resolves project/location from ambient
  Google configuration and has dedicated `google-vertex`/`vertex` profiles.
- **AWS Bedrock Converse (`bedrock`)** — Converse streaming requests and the
  AWS binary event-stream decoder (system/text/image blocks,
  `toolUse`/`toolResult`, reasoning replay, usage/cache, stop reasons,
  exception/error frames, and SSE fallback). Ambient credential precedence is
  `AWS_BEARER_TOKEN_BEDROCK`, web-identity/IRSA, ECS/EKS container credentials,
  environment IAM keys, then shared credentials/config profiles; IAM and
  temporary keys use curl SigV4 through a mode-0600 signing config. Region and
  endpoint precedence are documented in `evidence/phase9/bedrock-converse.md`.

Custom provider `api` values map `openai-completions`/`mistral-conversations`
to `openai`, `anthropic-messages` to `anthropic`,
`openai-responses`/`azure-openai-responses` to `responses`,
`google-generative`/`google-generative-ai`/`google-genai`/`gemini`/
`google-interactions` to `google`, `google-vertex`/`vertex`/`vertex-ai` to
`vertex`, and `bedrock-converse`/`bedrock`/`aws-bedrock` to `bedrock`; other
wire values fail closed.

## Auth CLI

```sh
harness auth login PROVIDER MODEL [--base-url URL]  # API key on stdin only
harness auth logout
harness auth check
harness auth print-api-key
harness auth print-bearer-token
```

Login keys are read only from stdin, never argv; diagnostics never echo keys.
Logout removes stored key material and clears provider headers. `check` reports
provider wire and model without secrets.

OAuth accounts live in a strict mode-0600 `$XDG_CONFIG_HOME/harness/auth.json`
(`version: 1`, per-provider `active` account, up to 32 accounts/provider);
access/refresh tokens are never printed by `auth accounts` or errors. Commands:

```sh
harness auth oauth login PROVIDER [--issuer URL] [--client-id ID] [--scope S]
    [--redirect-uri URL] [--authorize-url URL] [--token-url URL]
    [--device-url URL] [--revoke-url URL] [--device] [--open-browser]
    [--account LABEL] [--json]
harness auth oauth refresh PROVIDER [--account LABEL] [--json]
harness auth oauth revoke PROVIDER [--account LABEL] [--json]
harness auth oauth accounts [--json]          # alias: harness auth accounts
harness auth oauth use PROVIDER ACCOUNT
harness auth oauth remove PROVIDER ACCOUNT
```

Issuer metadata discovery checks `/.well-known/oauth-authorization-server`
then `/.well-known/openid-configuration`; explicit endpoint flags override.
Authorization-code login uses PKCE S256, prints the authorize URL, accepts a
pasted redirect URL, validates `state` in constant time, and exchanges the code
through fixed-host curl with scrubbed env. Device login prints
verification URL/code and polls with bounded interval/deadline. Expired tokens
refresh automatically under an exclusive `auth.lock` (concurrent callers share
one refresh); failed refresh/revoked tokens fail closed. Revocation calls the
configured revocation endpoint and removes local credentials on success.

 The TUI exposes the same onboarding from inside `harness tui`: `/login` opens
 a provider chooser (`/login [PROVIDER [MODEL]]`), offering account sign-in for
 OAuth-capable presets or masked API-key entry, and `/model` selects a model
 from authenticated providers (persisting the provider/model selection when it
 switches providers or completes first-run setup). The TUI starts in a setup
 state when only the model or credential is missing; malformed or invalid
 configuration still fails closed.

 The built-in `stencil` preset signs in to OMP Pass (Stencil Cloud): it defaults
to issuer `https://auth.stencil.so`, public client `omp`, scopes
`openid profile email offline_access`, redirect URI
`http://127.0.0.1:54547/callback`, PKCE S256, and the `/oauth/*` endpoints.
`STENCIL_AUTH_URL`, `STENCIL_CLIENT_ID`, and `STENCIL_REDIRECT_URI` override
the defaults; explicit flags win. Sign-in prints the authorize URL and accepts
the pasted final redirect URL (the loopback listener is optional). When
`--account` is omitted, `/oauth/userinfo` supplies a valid
`email`/`preferred_username`/`sub` account label. Stencil tokens refresh five
minutes before expiry and rotated refresh tokens are persisted.

Select the `stencil` provider with a Stencil model id such as
`deepseek/deepseek-v4.1-flash` (the model for `HARNESS_PROVIDER=stencil
HARNESS_STENCIL_MODEL=deepseek/deepseek-v4.1-flash`, or in `config.json`).
Requests use `https://cloud.stencil.so/v1` with bearer auth on every wire:
`openai/*` models use Responses, `anthropic/*` models use Messages, and all
other prefixes use Chat Completions. `STENCIL_API_KEY` remains an API-key
alternative. The bundled catalog seeds the 17 Stencil chat models, each carrying its
supported `thinkingLevelMap` (for example DeepSeek V4.1 Flash exposes
`off` mapped to reasoning effort `none`, plus `low`, `high`, and `max`).

Additional built-in presets supply defaults for `auth oauth login PROVIDER`:
`anthropic`, `openrouter`, `radius` (device flow requiring
`RADIUS_OAUTH_CLIENT_ID` or explicit `--client-id`, default `auto` share
destination), `kimi-coding` (device flow), `xai` (device flow with referrer),
`meta` (PKCE), `github-copilot` (device flow with Enterprise domain and
Copilot API token exchange), `google-ai-ultra` (PKCE with configured client
credentials), and `openai-subscription` (ChatGPT/subscription subscription PKCE with the
public subscription client, `https://auth.openai.com/oauth/authorize` and
`/oauth/token`, callback `http://localhost:1455/auth/callback`, scopes
`openid profile email offline_access`, and subscription flow query flags). The
`openai-subscription` login stores the account label from the `id_token` email when
present and derives the required `chatgpt-account-id` request header from the
access-token claims; subscription requests also send
`OpenAI-Beta: responses=experimental` and `originator: harness`. The shared
`OPENAI_API_KEY` environment variable is not treated as a subscription subscription
credential; authenticate with `/login openai-subscription` (or `harness auth oauth
login openai-subscription`) and then select a subscription model with `/model`.
Provider-specific environment overrides remain supported (`OPENAI_SUBSCRIPTION_AUTH_URL`,
`OPENAI_SUBSCRIPTION_AUTHORIZE_URL`, `OPENAI_SUBSCRIPTION_TOKEN_URL`,
`OPENAI_SUBSCRIPTION_CLIENT_ID`, `OPENAI_SUBSCRIPTION_REDIRECT_URI`,
`OPENAI_SUBSCRIPTION_AUTHORIZE_EXTRA`); explicit CLI flags win over preset defaults,
and unknown providers still require all OAuth endpoints explicitly.

Workload identity uses the same store with `auth oauth login PROVIDER --workload
--token-file /abs/path --audience AUD --token-url URL [--client-id ID]
[--scope S] [--account LABEL]`. The identity token file must be an absolute
regular non-symlink file of at most 64 KiB with no group/other write bits and a
single non-empty line. Login performs an RFC 8693 token exchange
(`grant_type=urn:ietf:params:oauth:grant-type:token-exchange`,
`subject_token_type=urn:ietf:params:oauth:token-type:jwt`); expired tokens
re-read the file and re-exchange on every refresh, so long-running sessions
pick up rotated identity tokens without a refresh token.

Credential precedence for a configured provider is: runtime
`HARNESS_RUNTIME_API_KEY` (env-only so secrets stay out of argv), active stored
auth.json account (refreshing if expired), custom-provider `models.json` apiKey,
then provider environment/config fallback. API-key login and logout clear
stored OAuth accounts.

## Cloud and ambient credentials

Google (`google`/`google-vertex`/`vertex`) credential precedence is
`GOOGLE_API_KEY` then `GEMINI_API_KEY` (or explicit provider config), sent as
`x-goog-api-key`, then Application Default Credentials:
`GOOGLE_APPLICATION_CREDENTIALS` or the gcloud ADC file (service-account
JWT-bearer exchange, authorized-user refresh, external-account token exchange),
with GCE metadata used only when `GCE_METADATA_HOST` or `GCE_METADATA_IP` is
configured. Bedrock uses the ambient AWS chain described above. All credential
files use bounded no-follow reads, reject multiline/oversized values, and
expose only non-secret source labels in diagnostics; resolvers live in
`core/provider/ambient.blood` and `core/provider/cloud_auth.blood`, covered by
`core/provider/ambient_tests.blood`, `core/provider/cloud_tests.blood`, and
`tests/provider_cloud_integration.py`.

Ambient cloud credentials are resolved when the provider loads at startup (see
residual limitations); OAuth account tokens in `auth.json`, including
workload-identity accounts, refresh automatically under `auth.lock`.

## Model catalog

`harness models [--provider NAME] [--json]` lists bundled model metadata plus
cached catalog data from `$XDG_CONFIG_HOME/harness/models-cache.json` and custom
models from `$XDG_CONFIG_HOME/harness/models.json` (single JSON object, strict
validation, 256 KiB bound, symlink refusal). Precedence is bundled < cache <
user `models.json`. `harness models --refresh URL` and `--refresh-openrouter` are the online
update paths (HTTPS or exact loopback HTTP, bounded fixed-host curl, validated
before atomic mode-0600 replacement; failures keep the old cache); `harness
models --clear-cache` removes the cache. OpenRouter refresh sends the
`OPENROUTER_API_KEY` (or `HARNESS_OPENROUTER_API_KEY`) Authorization header
through a private temporary header file, maps key-scoped `/models` context,
output limits, reasoning parameters, image input modalities, and per-token
pricing into the validated catalog schema. `HARNESS_OPENROUTER_MODELS_URL`
overrides the default `https://openrouter.ai/api/v1/models` for loopback tests. Entries declare provider,
id, optional display name, `type` (`chat`, `image`, `classifier`),
`contextWindow`, `maxTokens`, `reasoning`, `input` modalities, and `cost`
(`input`, `output`, `cacheRead`, `cacheWrite` in USD per million tokens).
Optional `thinkingLevelMap` maps levels (`off`..`max`) to provider values or
`null` to hide them; `samplingParams` and `samplingParamsByThinkingLevel`
merge into OpenAI-compatible request bodies. Optional `inputLimits`
(`maxRequestBytes`, image counts, and resize bounds), `promptCache`
(`short`/`long` seconds), and `compat` objects validate strictly and are
exposed by `harness models --json`, text output, RPC `get_available_models`,
and the TUI `/model` picker (context/output, modalities, reasoning, pricing,
cache lifetimes, compatibility, request limit). `load_provider` carries the
entry's `maxRequestBytes`, `imageInput`, and `compat.supportsFinishReason`
capabilities; provider requests over `maxRequestBytes` fail closed before
spawning curl, image-bearing requests require `imageInput`, and streams omitting
`finish_reason` infer `stop`/`tool_calls` at EOF only when
`supportsFinishReason` is false (or when `[DONE]` arrives). OpenAI-compatible
finish reasons normalize `stop`/`length`/`tool_calls`/`content_filter`/`error`
(including legacy `function_call` and unknown values failing closed as error),
and tool/usage/cache, thinking, multi-tool, retry, timeout, cancellation, and
image data-URL requests are supported. Custom entries override bundled entries by
`(provider, id, type)`. Provider API keys in `models.json` are never exposed by
`harness models` or RPC.

Custom providers declared in `models.json` (`providers.<id>.baseUrl`, `api`,
`apiKey`) are selectable as `provider` in user config/env. `api` maps
`openai-completions`/`mistral-conversations` to the OpenAI wire,
`anthropic-messages` to the Anthropic wire,
`openai-responses`/`azure-openai-responses` to Responses,
`google-generative`/`google-generative-ai`/`google-genai`/`gemini`/
`google-interactions` to Google, `google-vertex`/`vertex`/`vertex-ai` to Vertex,
and `bedrock-converse`/`bedrock`/`aws-bedrock` to Bedrock; other wire values
fail closed. `apiKey` supports literal
values, `$NAME` / `${NAME}` environment interpolation, leading `!command`, and
`$$` / `$!` literal escapes. Optional custom provider `headers` values use the
same interpolation forms and are written with the auth line to a mode-0600
header file; `Authorization`, `x-api-key`, `Content-Type`, and `Host` are
reserved. Cloudflare profiles expand `{CLOUDFLARE_ACCOUNT_ID}` and
`{CLOUDFLARE_GATEWAY_ID}` from the environment (fail closed when missing);
`CLOUDFLARE_API_KEY` or `CLOUDFLARE_API_TOKEN` supplies the API key and
`CLOUDFLARE_AI_GATEWAY_TOKEN` adds `cf-aig-authorization: Bearer …` for AI
Gateway upstream authentication.

Azure OpenAI (`azure-openai`) uses the OpenAI Chat Completions wire with
`api-key` authentication. `AZURE_OPENAI_RESOURCE` builds the default
`https://<resource>.openai.azure.com/openai` endpoint; an explicit base URL is
normalized by appending `/openai` when absent, mapping the model to
`/deployments/<model>` unless a deployment path is already present, or using
`/models` for Foundry `*.services.ai.azure.com` endpoints. `AZURE_OPENAI_API_VERSION`
overrides the default `2024-10-21` and is sent as the `api-version` query
parameter. Deployment names are restricted to letters, digits, `-`, `_`, and `.`.

## Overrides, compatibility flags, and multimodal content

- **Catalog overrides:** `models.json` accepts top-level `modelOverrides`,
  `imageModelOverrides`, and `classifierModelOverrides` objects that merge
  fields into matching bundled/custom entries (unknown ids are ignored; invalid
  shapes fail catalog loading closed). Model entries may overlay `baseUrl`,
  `api`, and `headers`; custom providers support `authHeader` and header-only
  auth. `apiKey` and header values resolve literals, `$NAME`/`${NAME}` env
  interpolation, leading `!command` secret commands, and `$$`/`$!` escapes;
  `Authorization`, `x-api-key`, `Content-Type`, and `Host` are reserved.
- **Request compatibility:** model `compat` fields merge into runtime flags
  for developer role, strict tool schemas, reasoning effort, usage streaming,
  max-token field, thinking format, and missing finish-reason inference;
  `maxTokens` maps to the provider field and `promptCache` maps to Anthropic
  `cache_control.ttl`. `inputLimits.maxRequestBytes` fails closed before
  transport when the encoded body is too large.
- **Multimodal images:** `ImageBlock`/`Message.images` validate canonical
  base64, PNG/JPEG/GIF/WebP MIME, 16 images per message, 6 MB per image, and
  12 MB aggregate per message. OpenAI Chat Completions uses data-URL content
  arrays, Anthropic uses base64 image sources, Responses uses `input_image`,
  and Google/Bedrock encode native image blocks. Live starts reject image
  requests when model metadata has `imageInput=false`. `inputLimits.images`
  enforces per-message/per-request counts and resize bounds through the
  first-party `bimg` package (20 MiB source cap, 32M pixel cap,
  `maxWidth`/`maxHeight`/`maxBytes`/`jpegQuality`), retrying tighter resize
  when the body exceeds `maxRequestBytes`; headless `ask`, JSON v2 `@file`
  attachments, and `read_file` raster reads use the same path. TUI clipboard
  paste/drag image entry is not part of this implementation.

## Dynamic discovery, virtual models, and task models

`harness models --discover [--yes]` and
`harness models --refresh-extensions [--yes]` scan enabled, trusted extensions
that provide the `providers` capability (`models` and `refresh-models`
operations) and cache validated, credential-free provider/model payloads under
`$XDG_CONFIG_HOME/harness/extension-models/` (mode 0600). User package
`providers/*.json` and `models/*.json` resources add models with source
`package`. Precedence is bundled < cache < package < extension < user
`models.json`; invalid JSON, duplicates, oversized payloads, or embedded
provider credentials fail closed. `--provider UNKNOWN` exits 1 with an
actionable diagnostic.

Model entries may declare `type: "virtual"` with a strict `router` object
(`strategy`: `priority` | `sticky` | `round-robin`; `routes` with optional
`provider`, `id`, `thinking`, and scalar `when` match rules). `harness models
--route MODEL [--provider P] [--context JSON] [--router-state JSON]
[--thinking LEVEL] [--json]` resolves the physical target, thinking level, and
updated JSON router state; `load_provider` resolves virtual selections and
core session branches persist validated JSON router state per leaf.

Classifier (`type: "classifier"`) and image (`type: "image"`) models use strict
bounded contracts: classifier choice/bool/score questions over JSON state with
optional images, probabilities, usage, and cost; image requests with prompt,
size/aspect-ratio options, optional input images, output format/count, and
validated image-block responses with usage and cost. Catalog wrappers enforce
model type and `imageInput` capability and fail closed for unknown models or
unsupported image input.

## Residual limitations

- **Ambient cloud token refresh:** Google ADC/Vertex and Bedrock ambient
  credentials are re-resolved before each provider request when their recorded
  expiry is within 300 seconds (or after a 401/403 single refresh retry);
  rotated Google access tokens and Bedrock STS/ECS session credentials are
  written to fresh private files and the previous files are removed. Static
  API keys, IAM key pairs, and explicit bearer tokens are not refreshable and
  report expiry zero. Stored OAuth accounts in `auth.json` refresh separately
  under `auth.lock`; long-lived sessions still rely on that stored-token path
  for subscription/OAuth providers.
- **Bedrock coverage limits:** Claude `additionalModelRequestFields.thinking`
  budgets and Nova `reasoningConfig` are injected; other model families omit
  reasoning request fields. Guardrail configuration is emitted when
  `HARNESS_BEDROCK_GUARDRAIL_ID` (and optional
  `HARNESS_BEDROCK_GUARDRAIL_VERSION`) is set; citation/delta metadata blocks
  beyond text, tool-use, and reasoning are not surfaced.
- **Live validation scope:** automated coverage uses loopback/fake servers and
  fixtures for every wire; manual live validation has exercised Stencil Cloud
  DeepSeek Chat Completions and, via `tests/provider_live_smoke.py`, a
  deterministic loopback smoke plus optional Stencil live smoke (see
  `evidence/phase17/live-provider-smoke.json`). Native Anthropic Messages,
  Responses, Google/Vertex, and Bedrock endpoints and the rest of the catalog
  are covered by loopback fixtures/unit tests rather than live conformance
  runs, and TLS verification is the host curl/OpenSSL default with no
  independent TLS audit.
- **Multimodal UI entry:** headless and tool image paths are implemented, but
  TUI clipboard paste/drag image entry remains outside Phase 9 evidence.
