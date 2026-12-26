# Phase 9 implementation evidence

Implemented provider profile catalog (`app/provider_catalog.blood`) and
`harness providers [--json]`: 29 profiles covering OpenAI-compatible hosted
endpoints (DeepSeek, OpenRouter, Groq, Cerebras, xAI, Mistral, Together,
Fireworks, NVIDIA, Gemini OpenAI-compatible endpoint, Moonshot/MiniMax/ZAI,
Hugging Face, Baseten, AI Gateway, Zen, Radius, TypeSafe, Qwen, Kimi,
Xiaomi), Anthropic Messages, and local loopback OpenAI-compatible servers
(Ollama, LM Studio, llama.cpp, vLLM).

`app/config.blood` now resolves provider wire/default base/key environment from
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

Open work remains: live conformance fixtures per provider, OAuth/subscription
and device flows, ambient cloud credentials (Bedrock/Vertex), native Google
and Bedrock wire adapters, Azure normalization, OpenRouter key-scoped model
catalog refresh, model pricing/context metadata, and multimodal content blocks.
