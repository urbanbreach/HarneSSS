# Package management evidence (`packages.management`)

Scope: `packages.management` in `docs/parity.json`. Package operations are
implemented by `manager/packages.blood` behind `harness package
install|remove|uninstall|list|update|config`, routed from
`app/main.blood` → `app/extension_delegate.blood` → `manager/main.blood`.
Legacy top-level `install`, `remove`, `uninstall`, `list`, `update`, and
`config` aliases remain installer/extension aliases; `extension ...` routes
are unchanged.

## Covered behavior

- **Strict manifest and source verification.** `harness-package.json` (or a
  direct manifest file) is decoded with unknown/duplicate key rejection and
  validated for format/API version, identity, exact extension/resource pins,
  path containment, skill/prompt frontmatter, theme JSON, provider/model
  non-secret JSON, and config schema. Every input is read once as a bounded
  no-follow regular-file snapshot, rejecting symlinks, symlink parents,
  group/other-writable or special mode bits, and pathname replacement during
  the read.
- **Sources.** Local directories/manifests, local
  `git+file:///ABS/REPO@REF` refs or exact 40-hex commits, and verified local
  catalogs pinned by `manifest_sha256` + canonical `tree_sha256`. Git uses a
  fixed `/usr/bin/git` environment, resolves refs to commits, reads blobs with
  `ls-tree`/`cat-file blob`, and rejects symlinks, submodules, and unsafe
  paths without invoking working-tree filters or hooks. Network git/catalog
  locations are default-denied.
- **Install/update/remove transactions.** Staged private payload under
  `package-staging`, immutable destination payload, extension pin reuse through
  `install_extension_bytes`/`remove_extension`, atomic mode-0600 lock commit,
  and reverse rollback of payload, owned extension entries, and newly granted
  project trust on failure. Plain `remove` and `uninstall` aliases remove the
  package payload, owned extensions, config, and lock row.
- **Dependencies and conflicts.** Exact `(id, version, tree_sha256)` dependency
  pins must already be installed. Missing or mismatched dependencies fail
  before mutation; reverse dependencies block incompatible removal/update;
  installed differing versions reject `install` with an explicit `update`
  diagnostic.
- **Config.** Strict object-schema subset (`string`/`integer`/`boolean`, enums,
  bounds/lengths, required fields) stored as mode-0600 JSON under
  `$XDG_CONFIG_HOME/harness/package-config/<id>.json` with `--json`, `--schema`,
  and `--reset`. Unsafe config modes/symlinks and schemas with embedded
  credentials/defaults fail closed.
- **Bundled runtime content and extensions.** Skills (`SKILL.md` plus bundled
  references), prompts, and themes materialize in the existing package
  discovery layout and are exercised end-to-end through manager content runtime
  snapshot/skill/prompt commands. Bundled extension bytes install through the
  extension lock and are callable through `harness extension call`.
- **Scopes.** User packages install under `$XDG_CONFIG_HOME/harness/packages`;
  `--project WORKSPACE --trust-project` packages install under
  `<workspace>/.harness/packages` and grant the exact normalized workspace in
  `harness/trust.json`. Project packages are trusted and advertised; removal
  deletes the workspace payload. A package id cannot span scopes.
- **Provider/model data.** Strict non-secret provider/model JSON is verified,
  stored under `providers/`/`models/` with pinned hashes, and reported by
  `package list`/`package config`.

## Verification run

- `blood check --all-errors` → `ok: check`
- `python3 tests/packages_integration.py ./harness` → `61 package management
  checks` passed (local, git, verified catalog/hash, install/update/remove/
  uninstall/list/config, dependency conflicts, rollback on failed extension
  update, project scope/trust, symlink/mode/unknown-key/duplicate-key/secret
  rejection, bundled skill/prompt/theme/extension runtime behavior, top-level
  CLI route preservation).
- `python3 tests/extension_integration.py ./harness` → `15 extension CLI
  checks` passed.
- `python3 tests/installer_integration.py ./harness` → `167 installer checks`
  passed.
- `python3 tests/skills_integration.py ./harness` → `63 checks` passed.
- `python3 tests/content_integration.py ./harness` → 19 isolated cases passed.
- `python3 tests/naming_audit.py ./harness` → clean over 472 tracked
  text/commit/CLI inputs.
- Full `blood test`: `ok picked=762 executed=550 passed=762 failed=0 skipped=0
  refused=0 cached=212`.
- Rebuilt `harness-manager` (`blood build manager/main.blood --release -o
  harness-manager`) and `harness` (`blood build --lto thin --opt 3
  harness.app.main -o harness`).

## Catalog auto-fetch and runtime model-catalog merge (phase 10 completion)

- **Catalog auto-fetch.** `manager/packages.blood` loads configured local
  catalogs in precedence order: `--catalog PATH` when present,
  `HARNESS_PACKAGE_CATALOG` (absolute local path),
  `$XDG_CONFIG_HOME/harness/package-catalog.json`, and
  `<workspace>/.harness/package-catalog.json`. `package install ID[@VERSION]`
  without a local source and `package update ID` without a source/catalog use
  those catalogs automatically, pick the highest version when no version is
  given, verify manifest/tree pins, and fetch missing exact dependency pins
  recursively from the same catalog set before installing the parent. Partial
  dependency prefetch rolls back newly installed dependencies on failure;
  cycles and missing/wrong-pin dependencies fail closed before the parent is
  mutated. Explicit `--catalog` installs/updates also auto-fetch missing
  dependencies from that catalog.
- **Runtime model-catalog merge.** Installed package provider/model resources
  live under the existing package discovery layout
  (`packages/<id>/providers/*.json`, `models/*.json`) and are merged into the
  runtime model catalog with source `package` by `app/model_catalog.blood`
  (verified by `app/model_catalog_tests.blood` and
  `tests/packages_phase10_integration.py` via `harness models --provider acme
  --json`).
- Verification: `blood check manager/packages.blood`; `blood test
  app/model_catalog_tests.blood`; `python3 tests/packages_phase10_integration.py
  ./harness` (7 checks passed against temporary dev builds of `harness` and
  `harness-manager`; the root binaries still need the parent's rebuild).

## Remaining boundaries

- Package writers are serialized by the package guard; extension install/remove
  still uses the extension guard per operation, so concurrent rollback safety
  across package and extension writers is not claimed.
- `tests/core_reachability.py` marker checks pass for `harness`,
  `harness-runtime`, and `harness-acp` (no missing required or linked forbidden
  markers), but the size gate currently fails for `harness` (2,374,400 bytes)
  and `harness-acp` (2,426,928 bytes) versus the 2,097,152 cap because the full
  working tree includes concurrent app/ACP edits outside this package scope.
  The package route adds only a delegate branch and help line to `harness`.
