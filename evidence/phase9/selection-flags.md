# Phase 9 model selection flags

Implemented and verified by `tests/error_semantics_integration.py` via the real
launcher/runtime/provider loopback path:

- `harness ask --provider openai --model cli-model ...` overrides
  `HARNESS_OPENAI_MODEL` environment and sends `model=cli-model` to the provider.
- `harness --provider=openai --model=cli-top-model ...` top-level flags route to
  the ask surface and send the selected model.
- `--model` without `--provider` resolves the effective provider (environment or
  user config, default `openai`) and sets that provider's model env slot.
- `--provider bogus` fails closed before any provider request.
- Existing `--thinking LEVEL` flag parsing/validation and session metadata tests
  cover thinking selection.
- `--list-models` routes top-level and `ask`/`resume`/`rpc`/`json-v2` launcher
  invocations through the model catalog CLI, preserving `--provider` and
  `--json`; `tests/models_integration.py` covers JSON, provider filtering, and
  text output.
- The `/model` picker lists provider-catalog chat models plus current/scoped
  models with context/output limits, reasoning/image capabilities, and a
  non-secret auth source hint (`env`, `saved`, `config`, `unconfigured`);
  `app/ui/run_tests.blood` and `app/credentials_tests.blood` cover these paths.
- Model selection accepts exact IDs or names, fuzzy ID/name matches,
  `provider/id` prefixes, and `:thinking` suffixes in `load_provider` and
  `/model`; configured-provider preference and ambiguous-selection fail-closed
  behavior are covered by `app/model_catalog_tests.blood`,
  `app/config_tests.blood`, and `app/ui/run_tests.blood`.
 - `--list-models [SEARCH]` forwards fuzzy search filtering to `harness models
   --search`; `tests/models_integration.py` covers matching and empty results.
- `--models PATTERNS` (and `/scoped-models add|remove PATTERN`) resolves
  comma-separated exact/fuzzy IDs or names, case-insensitive globs, optional
  `provider/` prefixes, and optional `:thinking` suffixes to concrete cycling
  entries; startup scope applies in the TUI and Ctrl+P cycles them.
  `app/model_catalog_tests.blood` and `app/ui/run_tests.blood` cover resolution,
  deduplication, provider filtering, suffix application, and TUI menu mutation.

The launcher strips provider/model flags from the option prefix (stopping at
the first prompt or `--`) and passes overrides only through the child exec
environment; values never enter provider request headers or argv.

Live check on the current launcher/runtime: isolated `deepseek` auth config,
then `harness --provider deepseek --model deepseek/deepseek-v4.1-flash
--thinking low --yes --json --no-session "Reply with exactly MIT"` returned
exit 0, `done` text `MIT`, one usage event, empty stderr, and no secret
material in captured artifacts.

All `models.selection-flags` verification items pass.
