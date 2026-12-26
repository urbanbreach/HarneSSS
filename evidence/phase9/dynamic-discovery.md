# Dynamic model discovery

Implemented in `app/model_catalog.blood`:

- **Provider model lists from installed packages.** User-installed packages under
  `$XDG_CONFIG_HOME/harness/packages/<pkg>/providers/*.json` and
  `models/*.json` are scanned (regular non-symlink files only, 256 KiB per file,
  bounded files/packages/models) and merged into the catalog with source
  `package`. Package provider/model data must not embed `apiKey` or `headers`;
  violating files fail the catalog closed.
- **Extension `models`/`refreshModels` discovery.** Enabled, trusted extensions
  that negotiate the `providers` capability (or `models` fallback) support:
  - operation `models`: static/provider model list;
  - operation `refresh-models`: explicit `refreshModels` refresh hook.
  Discovery payloads use the strict `models.json` catalog schema
  (`{"providers":{...},"models":[...]}`), are bounded at 256 KiB, reject
  credential/header material, and are validated before any cache write.
  Successful payloads are stored atomically mode 0600 under
  `$XDG_CONFIG_HOME/harness/extension-models/<extension>.json`; stale entries are
  removed after a successful complete discovery. `--clear-cache` removes both
  the remote catalog cache and discovered extension model files.
- **CLI:** `harness models --discover [--yes]` and
  `harness models --refresh-extensions [--yes]` run discovery; `--yes` is only
  accepted for network-permission extension approval. `harness models` merges
  precedence `bundled < cache < package < extension < models.json`.
- **Fail-closed diagnostics:** invalid JSON/oversized payloads/duplicates fail
  discovery and leave the previous cache intact; `--provider UNKNOWN` exits 1
  with an actionable message naming valid provider sources; unknown virtual
  route targets name the route index and target model; providers discovered
  from packages/extensions participate in `custom_provider_config`,
  `load_provider`, model selection, and `--provider` filtering without exposing
  secrets.

Fixtures: `evidence/phase9/discovery/providers_fixture.py` (HNS1 extension
fixture implementing `hello`, `models`, and `refresh-models`) and
`evidence/phase9/discovery/fixtures.json`.

Verified:

```sh
blood test app/model_catalog_tests.blood --timeout 80
# 17 passed (includes end-to-end HNS1 extension discovery, refresh, package
# model loading, credential rejection, malformed cache rejection, CLI fail-closed)
```

Residual boundary: extension discovery payloads are intentionally
credential-free; secret provider credentials remain in `models.json`
`apiKey`/environment interpolation or provider environment variables.
Workspace-scoped package provider/model data is not scanned (only user packages
under the config root).
