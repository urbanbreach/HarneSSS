# Providers and authentication

`harness providers [--json]` lists the built-in catalog profiles (OpenAI,
Anthropic, DeepSeek, Stencil (OMP Pass), OpenRouter, Groq, Cerebras, xAI,
Mistral, Together, Fireworks, NVIDIA, Gemini-compatible, Moonshot, MiniMax,
ZAI, Hugging Face, Baseten, AI Gateway, Zen, Radius, TypeSafe, Qwen, Kimi,
Xiaomi, Azure OpenAI, Cloudflare Workers AI, Cloudflare AI Gateway, and
loopback profiles for Ollama, LM Studio, llama.cpp, and vLLM). Each profile
declares its wire adapter (`openai` or `anthropic`), default endpoint when
known, primary API-key environment variable, and local/loopback flag. The `zen`
profile requires an explicit base URL.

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
`apiKey`) are selectable as `provider` in user config/env. `api` currently maps
`openai-completions` to the OpenAI wire and `anthropic-messages` to the
Anthropic wire; other wire values fail closed. `apiKey` supports literal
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
parameter. Deployment names are restricted to letters, digits, `-`, `_`, and
`.`.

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

## Current boundaries

OAuth/subscription/device flows, workload identity,
multi-account selection, native Responses/Google/Bedrock adapters, full
parity-provider catalog coverage, multimodal image blocks, request-time compatibility flags/image resize enforcement, and model overrides
remain parity work tracked in `docs/parity.md`.
