# CLI subcommands and update diagnostics

Scope: `cli.subcommands` and `update.diagnostics`.

## Implemented

- `harness version [--json]`, `-v`, and `harness changelog [--json]` agree with
  the `--version` marker, `status --json`, and `CHANGELOG.md`. Help forms keep
  usage on stdout with exit 0 and invalid forms exit 2 on stderr.
- `harness status` prints a text summary across version, agent directory,
  installer profile/capabilities, extensions, package count, and local release
  metadata; `status --json` keeps its frozen version-1 schema.
- `--agent-dir DIR` (and `HARNESS_AGENT_DIR`) is accepted before or after a
  subcommand, re-execs the launcher with the agent root environment, and
  isolates config, installer, extensions, packages, content, MCP, and session
  state under `DIR`. Config/state helpers, manager delegation environments,
  and the capability environment allowlist honor it; invalid or root paths
  exit 2 with stderr-only diagnostics.
- Top-level `install SOURCE` routes source-based installs to package
  management while installer flags (`--dry-run`, `--profile`, `--set`/
  `--feature`/`--tool`, `--plugin`, `--yes`) remain the installer wizard; mixed
  invocations fail closed with exit 2. `install --help` documents the split.
- Top-level `remove`/`uninstall` remove an installed package when the ID
  matches package state and otherwise preserve extension removal output and
  exit codes. `list --packages` reads package state while plain `list` and
  `config` keep extension aliases; `config --inspect [--json]` renders redacted
  user/project/installer/extension/package/MCP state.
- `harness update --self|self|--check|--force|--offline|--json` reads strict
  pinned `release.lock` metadata, reports the redacted release summary and
  component changes (`components`), reports up-to-date/available releases, and
  fails closed when a newer release lacks a verified pinned local archive.
  `--offline` marks local metadata mode and refuses the network-only `--models`
  refresh with stderr-only exit 1. `--extensions`, `--extension`,
  `--catalog PATH [ID[@VERSION]] [--version VERSION]`, and `--all` update
  installed packages from recorded local/git origins or verified catalog pins
  and emit one JSON document with `offline`, `updated`, `failures`, and
  `packages`. Bare `harness update` and `harness update MANIFEST ENTRY` preserve
  the extension update alias.
- `harness doctor --json` and text output include the redacted release summary
  alongside installer/extension/content/package/MCP checks; package payloads,
  manifests, and config schemas stay in `package_issues`. Release URL
  credentials never appear in doctor, status, config inspection, or update
  output.
- `harness config --inspect [--json]` includes the same redacted release
  summary (`present`, `version`, `platform`, `channel`, `archive`,
  `sha256_present`, `update_available`) with no URL field.

## Evidence

- `evidence/phase12/cli-subcommands-update-goldens.json`: captured
  version/changelog, `--agent-dir`, install separation, self-update, package
  update, doctor, status, and config-inspection outputs.
- `evidence/phase12/update-diagnostics-integration.json`: 48 passing checks.
- `tests/update_diagnostics_integration.py`: offline scoped test for the rows.
- Unit coverage: `app/main.blood` (version/help routes),
  `app/credentials_tests.blood` (agent-dir root), and
  `manager/diagnostics_tests.blood` (strict release metadata, managed-vs-legacy
  update targets, empty package doctor state).

## Verification run

```sh
blood check app/main.blood manager/diagnostics.blood --all-errors
blood test app/main.blood app/credentials_tests.blood manager/diagnostics_tests.blood
python3 tests/update_diagnostics_integration.py /tmp/harness-phase12-bin/harness
python3 tests/extension_integration.py /tmp/harness-phase12-bin/harness
python3 tests/packages_integration.py /tmp/harness-phase12-bin/harness
blood test app/ui/settings_tests.blood app/ui/theme_tests.blood app/extension_config_tests.blood app/model_catalog_tests.blood app/session_store_tests.blood app/extensions_tests.blood app/content_client_tests.blood manager/content_tests.blood manager/mcp_oauth_tests.blood
```

Observed: scoped check `ok: check`; scoped unit tests passed; 38/38 update
diagnostics checks passed; extension regression 15/15; package regression 61/61;
affected config/extension/session/content/MCP unit tests 109/109 passed.

## Residual gaps

- `status --json` keeps the frozen version-1 installer/extension schema;
  package and release state are exposed through text status, `config --inspect`,
  `list --packages`, doctor, and update JSON.
- `--models` delegates to the existing OpenRouter model-catalog refresh path;
  `--offline` refuses that network-only refresh before any request.
- Self-update archive replacement and rollback are owned by the transactional
  update module; diagnostics reports its release metadata and component changes
  and fails closed when no verified pinned local archive is available.
