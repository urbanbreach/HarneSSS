# Package source and bootstrap rules (`installer.package-source`)

Scope: `installer.package-source` in `docs/parity.json`. Package management is
available as a reusable manager capability for third-party packages and
official pinned component updates while the release bootstrap remains pinned to
`release.lock`.

## Implemented source policy

- `harness package install PATH|MANIFEST` reads local package sources with
  exact SHA-256 checks and no symlink/symlink-parent/unsafe-mode reads.
- `harness package install git+file:///ABS/REPO@REF|COMMIT` resolves and pins a
  local git ref/commit and rejects symlinks/submodules/unsafe paths.
- `harness package install --catalog PATH ID[@VERSION]` consumes a strict local
  package catalog whose entries pin `manifest_sha256` and `tree_sha256`.
  Catalogs reject network locations and network package sources; no network
  fetch or bootstrap path is enabled.
- `harness package update` uses the same source and pin verification;
  identical pins are a no-op and failed updates roll back payload, extensions,
  and trust grants.
- Official pinned artifacts can therefore be distributed through a verified
  local package catalog using the same command surface, without moving release
  bootstrap off its fixed pin.

## Bootstrap boundary preserved

- `release.lock` remains the single release bootstrap pin (`version=0.1.0`,
  `platform=linux-x86_64-v3`, `archive`, `sha256`, `url`).
- `bootstrap.sh` still downloads only the pinned release archive from
  `release.lock`, verifies SHA-256, extracts, and forwards installer flags; it
  was not routed through package catalogs or network package sources.
- `harness install` (installer) continues to consume its local default catalog
  and `--catalog PATH`; network catalog locations remain denied. `harness
  package` is a separate manager route, preserving extension/installer command
  semantics.

## Verification run

- `python3 tests/packages_integration.py ./harness` → 61 checks passed,
  including verified catalog install, manifest/tree pin mismatch rejection,
  source tamper rejection, network catalog denial, catalog network-source
  rejection, local path, git ref/commit, update/rollback, config, scope, modes,
  symlinks, and top-level route checks.
- `python3 tests/installer_integration.py ./harness` → 167 checks passed
  (curated default catalog pins, local `--catalog`, apply/rollback, installer
  routes).
- `blood check --all-errors` → `ok: check`.
- `python3 tests/naming_audit.py ./harness` → clean over 472 tracked
  inputs.

## Current gaps

- There is no bundled network/official package update feed; official package
  updates require an operator-supplied local verified catalog. Release
  bootstrap deliberately stays on the pinned release archive.
- Package dependencies require exact pre-installed pins; recursive catalog
  fetching is not implemented, which keeps offline resolution explicit and
  fail-closed.
