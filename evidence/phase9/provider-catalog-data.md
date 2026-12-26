# Pinned provider and model catalog data

The bundled catalog is a compressed snapshot pinned on 2026-12-26:

- **Providers:** 36 catalog providers plus legacy/local aliases (51 usable
  profiles), each with wire mapping, default endpoint, environment key,
  local flag, and `auth_modes` (`api_key`, `oauth`, `subscription`,
  `workload_identity` where applicable).
- **Models:** 1,427 validated chat entries with provider, ID, display name,
  context/output limits, reasoning flag, text/image input modalities, pricing
  (USD per million token fields converted to micros), thinking level map,
  sampling parameters and per-level overrides, input limits, prompt-cache
  lifetimes, and compatibility metadata.
- **Custom types:** `models.json` fixtures cover chat, image, and classifier
  model types, overrides, limits, cache lifetimes, and pricing without exposing
  API keys.
- **Storage:** 36.6 KiB zlib / 48.9 KiB base64 in
  `app/bundled_catalog.blood`; provider payload is 984 bytes compressed. Full
  model payload is validated at 4 MiB, and decode failures fall back to the
  four primary models.
- **Runtime cap:** runtime ceiling re-baselined to 3,489,792 B with 54,280 B
  headroom; `--version`/`--help`/`status --json` do not decode the catalog.

## Verification

- `blood test app/model_catalog_tests.blood app/config_tests.blood --timeout 60`
- `blood test --timeout 60`
- `python3 tests/models_integration.py ./harness`
- `python3 tests/naming_audit.py ./harness`
