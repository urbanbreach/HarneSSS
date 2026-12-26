# Azure OpenAI provider

Implemented `azure-openai` as an OpenAI Chat Completions profile:

- `AZURE_OPENAI_RESOURCE` and `AZURE_OPENAI_API_KEY` drive the default
  `https://<resource>.openai.azure.com/openai` endpoint and `api-key` header.
- Explicit base URLs normalize to `.../openai`; the model maps to
  `/deployments/<model>` unless `/deployments/` is already present.
  `*.services.ai.azure.com` Foundry endpoints normalize to `/models`.
- `AZURE_OPENAI_API_VERSION` overrides the `2024-10-21` default and is appended
  as `?api-version=...`; deployment names and versions reject unsafe characters.
- The request keeps the model in the Chat Completions body and uses the Azure
  `api-key` header with no `Authorization` header.

Verified:

- `blood test app/config_tests.blood -k Azure` passes: resource expansion,
  default/explicit base normalization, existing deployment preservation,
  Foundry `/models`, `api-key` header mode/contents, version override, invalid
  deployment and invalid version fail-closed checks.
- `blood test core/provider/live_tests.blood -k Azure` passes against a loopback
  server: path `/openai/deployments/dep-4o/chat/completions?api-version=2024-10-21`,
  `api-key: azure-key`, empty `Authorization`.
