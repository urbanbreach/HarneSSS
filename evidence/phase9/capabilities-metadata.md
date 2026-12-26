# Model capability metadata

- JSON catalog and `harness models` text output expose context/output limits,
  reasoning/image modalities, pricing micros per million, prompt cache lifetimes,
  compat objects, and inputLimits.
- RPC `get_available_models` now uses the effective provider id (including custom
  providers) and returns source, maxRequestBytes, pricingMicrosPerMillion,
  promptCache, compat, and inputLimits alongside context/max/reasoning/image.
- TUI `model_menu_description` displays context/output, reasoning/image flags,
  pricing, cache lifetimes, compat, request byte limit, and auth hint.
- `load_provider` copies `inputLimits.maxRequestBytes` and image input capability
  into ProviderConfig; `ProviderSession.start` fails closed before spawning curl
  when the encoded request body exceeds `max_request_bytes`.
- Verified by `tests/models_integration.py`, `app/config_tests.blood`,
  `core/provider/provider_tests.blood`, and `app/ui/run_tests.blood`.
