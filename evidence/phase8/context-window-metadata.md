# Context window metadata evidence

Scope: `core.context-window-metadata` in `docs/parity.json`.

Implementation:

- `app/model_catalog.blood` exposes model metadata including `contextWindow`
  for bundled models and `models.json` entries.
- `app/config.blood` tracks whether `context_window` was explicitly configured
  (user config or `HARNESS_CONTEXT_WINDOW`). When not explicit, `load_provider`
  resolves the active `(provider, model)` from the catalog and sets
  `ProviderConfig.context_window` to the model's window; explicit config always
  wins. Unknown models keep the configured/default window.
- TUI footer/status and compaction thresholds already consume
  `ProviderConfig.context_window`.

Verification run on 2026-12-26:

```sh
blood test app/config_tests.blood app/model_catalog_tests.blood --timeout 60
# 14 passed

blood test app/ui/run_tests.blood core/provider/provider_tests.blood --timeout 60
# 51 passed
```

Covered cases:

- custom `models.json` model with `contextWindow: 32768` resolves to
  `ProviderConfig.context_window == 32768` when config omits `context_window`;
- explicit config `context_window: 64000` overrides the catalog value;
- TUI footer/status and provider config tests keep explicit windows intact.
