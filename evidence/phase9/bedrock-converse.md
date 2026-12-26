# AWS Bedrock Converse provider adapter

Scope: `provider.bedrock-converse`.

## Implementation

- Added native `bedrock` wire adapter in `core/provider/bedrock.blood`,
  `core/provider/cloud_auth.blood`, and `core/provider/provider.blood`:
  - Converse streaming endpoint
    `<base>/model/<encoded-model>/converse-stream`.
  - Request encoding for `system` blocks, alternating/grouped `user`/`assistant`
    messages, `text`, `image` (`png`/`jpeg`/`gif`/`webp` bytes), `toolUse` with
    JSON-object input, `toolResult` keyed by `toolUseId` (with `status=error` for
    `ERROR...` tool outputs), `toolConfig.toolSpec` schemas, `inferenceConfig`,
    and Claude `additionalModelRequestFields.thinking` budgets.
  - Assistant reasoning replay via `reasoningContent.reasoningText` (text and
    signature) and `redactedContent`.
  - AWS event-stream binary decoder (bounded frame lengths, header decoding,
    prelude/message parsing) for `messageStart`, `contentBlockStart` tool-use,
    `contentBlockDelta` text/toolUse/reasoningContent, `contentBlockStop`,
    `messageStop` stop reasons (`end_turn`/`stop_sequence`/`tool_use`/
    `max_tokens`/`model_context_window_exceeded`/`guardrail_intervened`/
    `content_filtered`), and `metadata.usage` (`inputTokens`, `outputTokens`,
    `cacheReadInputTokens`, `cacheWriteInputTokens`, `reasoningTokens`).
  - Exception/error frames and SSE error payloads fail closed as
    `Bedrock stream error: <clipped detail>`; unknown stop reasons and unknown
    stream events are rejected. SSE fallback payloads are accepted for tests and
    compatible loopback endpoints.
  - Uses the same `ModelEvent`/`ToolCall`/`Usage` normalization as OpenAI,
    Anthropic, Responses, and Google.
- Authentication via `core/provider/ambient.blood` and
  `core/provider/cloud_auth.blood`:
  - Precedence: `AWS_BEARER_TOKEN_BEDROCK` bearer token, IRSA/web identity
    (`AWS_WEB_IDENTITY_TOKEN_FILE` + `AWS_ROLE_ARN`, STS
    `AssumeRoleWithWebIdentity` with `AWS_STS_ENDPOINT`/`AWS_ENDPOINT_URL_STS`
    overrides), ECS/EKS container credentials
    (`AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`/`FULL_URI` and authorization token
    or token file), environment IAM keys with optional `AWS_SESSION_TOKEN`,
    then shared credentials/config profile keys.
  - Region precedence: `AWS_REGION`, `AWS_DEFAULT_REGION`, selected shared
    config profile `region`, then `us-east-1`; invalid explicit regions fail
    closed.
  - IAM and temporary keys use curl's built-in SigV4 (`aws:amz:<region>:bedrock`)
    through a mode-0600 signing config file; secrets never enter argv. Session
    tokens are sent/redacted via the private header file.
  - Endpoint override precedence: explicit provider base URL,
    `AWS_ENDPOINT_URL_BEDROCK_RUNTIME`, `AWS_ENDPOINT_URL`, then
    `https://bedrock-runtime.<region>.amazonaws.com`.
  - All token/signing HTTP calls use bounded reads, max-time timeouts, fixed-path
    `/usr/bin/curl`, no redirects, HTTPS or loopback/link-local HTTP only, and
    fail closed on malformed/partial credentials.
- Provider catalog adds `bedrock` and `amazon-bedrock` profiles with
  `wire=bedrock` and `auth_modes=bearer,profile,iam,ecs,irsa`; custom
  `models.json` providers accept `bedrock-converse`, `bedrock`, and
  `aws-bedrock` APIs. Model metadata aliases `amazon-bedrock` to `bedrock`.
- Startup (`app/config.blood`) derives the regional endpoint, resolves ambient
  credentials, writes private header/signing files, surfaces only non-secret
  source labels, and redacts `Authorization`, session tokens, access keys, and
  secret keys through `ProviderConfig.secrets()`.

## Verification

```sh
blood test core/provider/cloud_tests.blood core/provider/provider_tests.blood core/provider/ambient_tests.blood
blood test app/config_tests.blood app/model_catalog_tests.blood app/credentials_tests.blood
blood check --all-errors
python3 tests/provider_cloud_integration.py ./harness
```

Coverage in `core/provider/cloud_tests.blood` (loopback fixture
`tests/fixtures/provider_cloud_server.py`):

- Request encoding: system, images, reasoning replay, tool use/results, tool
  config, inference config, Claude thinking budgets.
- Event-stream normalization: tool-use delta reassembly, reasoningContent and
  signatures, usage/cache, stop reasons, exception frames, and SSE fallback.
- Live loopback tool round trip with bearer authentication: path, headers,
  usage, second request `toolResult`.
- SigV4 signing through setup/curl config: `Authorization` credential scope,
  region, signed session token header, and redaction list
  (`[session, access_key, secret_key]`).
- Ambient auth precedence and fail-closed cases: bearer, profile keys/session
  token, partial env pairs, ECS container credentials, IRSA STS exchange, region
  precedence/invalid region, explicit/direct bearer overrides.
- `app/config_tests.blood`: derived regional base URL, endpoint override,
  signing config contents/mode, missing/invalid credentials and region,
  custom `models.json` mapping, catalog profiles, and redaction.
- `tests/provider_cloud_integration.py`: built binary tool round trips for
  bearer and SigV4, ECS container credentials, thinking stream, missing
  credentials, stream errors, and invalid region.

## Remaining gaps

- Credentials are resolved at provider startup; long-lived sessions do not
  persist refreshed STS/ECS tokens or rotate expiring session tokens.
- Bedrock reasoning request fields are targeted at Claude models; other model
  families' provider-specific reasoning fields are not injected.
- Guardrail configuration and citation/delta metadata blocks beyond text,
  tool-use, and reasoning are not emitted or surfaced.
