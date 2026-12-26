# Cloudflare endpoints evidence

Scope: `provider.cloudflare-endpoints` and custom provider header support for
`provider.custom-endpoints`.

Implementation:

- Added built-in profiles `cloudflare-workers-ai` and
  `cloudflare-ai-gateway` over the OpenAI-compatible wire.
- Base URL templates resolve environment placeholders at provider load:
  - Workers AI: `https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1`
  - AI Gateway: `https://gateway.ai.cloudflare.com/v1/{CLOUDFLARE_ACCOUNT_ID}/{CLOUDFLARE_GATEWAY_ID}/compatible`
  - Missing or invalid placeholder values fail closed.
- API keys resolve from `CLOUDFLARE_API_KEY` (primary) with fallback to
  `CLOUDFLARE_API_TOKEN`, plus existing config/env precedence.
- AI Gateway adds optional upstream authentication header
  `cf-aig-authorization: Bearer <CLOUDFLARE_AI_GATEWAY_TOKEN>` alongside the
  Authorization header.
- Added `models.json` provider `headers` map with `$NAME` / `${NAME}` /
  `!command` / escape interpolation; reserved auth/Content-Type/Host headers
  are rejected; multi-line headers are written atomically to mode-0600 files
  and all header values are included in redaction via `ProviderConfig.secrets`.

Verification run on 2026-12-26:

```sh
blood test app/config_tests.blood app/credentials_tests.blood --timeout 60
# 14 passed, 0 failed
```

Covered cases:

- missing Cloudflare account/gateway environment fails closed;
- Workers AI resolves account ID and token fallback;
- AI Gateway resolves account+gateway and writes both Authorization and
  cf-aig-authorization lines; both values are redacted;
- custom provider headers expand env values, preserve private mode, and are
  redacted;
- multi-header writer validates header names/values and line bounds.
