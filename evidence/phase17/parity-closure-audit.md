# Parity closure audit (Phase 17)

Current audit after the final locally testable parity patchset:

- **Manifest closure:** `docs/parity.json` has **123/130 rows `complete`** and
  **7 rows `external`** (0 `in_progress`, 0 `pending`). Every row has
  verification items and recorded notes/evidence. `docs/parity.md` mirrors the
  same rows and status counts.
- **External-only rows:** `platform.linux-arm64`, `platform.macos-arm64`,
  `platform.windows`, `platform.termux`, `platform.build-ci-matrix`,
  `release.artifacts-acceptance`, and `release.parity-closure`. All seven have
  locally testable implementation/evidence complete; they remain external only
  for unavailable hosts/runners/toolchain digests or registry publication.
- **Contracts:** `evidence/phase8/contract-freeze/verify-contracts-v2.py`
  passes with the frozen `docs/contracts-v2.md` digest and **130 parity rows**
  (0 failures), accepting the additive `external` status.
- **Executable parity inventory:** `tests/parity_surface_inventory.py` passes
  against `./harness`, pinning the 1,980-model reference catalog identity hash
  and type counts (chat 1,766, classifier 122, image 92) plus bundled provider
  coverage, CLI flags, slash commands, RPC commands, extension events,
  keybinding action IDs, settings keys, host callback operations, and RPC UI
  methods.
- **Audit automation:** `tests/parity_closure_audit.py --project . --output
  evidence/phase17/parity-closure-audit.json` → **18 checks, 0 failures**.
- **Focused verification after final edits:** `blood check --all-errors` ok;
  `blood lint` rc 0; `python3 tests/naming_audit.py ./harness` clean; debug
  Blood suites for explicit resources, content/client, prompt, ask, RPC, ACP,
  TUI, keybindings, settings, session import, catalog, extension host,
  extensions, packages, SDK, and protocol/hooks pass; Python integration suites
  for share, OAuth presets, explicit resources (49 checks), RPC, SDK, Code Mode
  model helpers, extension host callbacks, extension v2/commands/shortcuts/phase
  10, packages (103 + 7 checks), content (19 cases), models, auth, harness
  integration, and the Phase 12 CLI/RPC matrix (41 checks) pass on the final
  release binaries.
- **Full release gate:** `evidence/phase17/release-gate/` records the fresh
  post-patchset run: **60/60 records passed** (check/lint, 908 debug tests with
  638 executed and 270 cached, 899 release tests, optimized builds, release
  bundle pin and bootstrap 74 checks, LOC 120,501/125,000, core reachability,
  integrations/conformance, search/find/json/pick/diff benchmarks, search A/B
  vs pre-patchset HEAD within the 1.05 budget, startup gates, idle RSS, cold-cache,
  contract freeze, and clean-room 58 checks + 196 ACP checks). Deterministic
  release archive: 13,157,699 bytes, SHA-256
  `7a84c1c9c1c830109b8e7f38cfc5842773f0b10598bbe080cee24caa99698ab7`,
  matching `release.lock`, Homebrew, and AUR pins; reproducibility 303 checks.
  Performance/scorecard microbench snapshot remains pre-completion (see
  `evidence/phase17/performance-audit.md` note).

## Intentional differences and external gaps

- **Hosted CI/platform runners:** local Linux x86-64-v3 gate and Linux arm64
  cross-build/QEMU evidence exist; hosted `ubuntu-24.04-arm`, `macos-15`,
  `windows-2025`, and self-hosted Termux runners remain unavailable on this
  offline workstation. Exact gaps are in `evidence/phase16/platform-matrix.json`
  and `platform-and-update.md`.
- **Arm64 optional plugins:** the arm64 archive ships `catalog/catalog.json`
  with arm64 plugin/manifest pins because the embedded default catalog pins the
  baseline x86-64 plugin binaries. Core/helper/optional binaries and clean-room
  install/tests are verified (`evidence/phase16/arm64-clean-room.json`).
- **Release publication:** `release.yml` is prepared for tag-based publication;
  no GitHub release was created from this offline environment.
- **Non-sandbox/non-signature boundaries:** documented in `docs/security.md`;
  HarneSSS is not a security sandbox and release checksums are not signatures.
- **Lint allowlist:** `blood-lint.json` records the 6 allowlisted rule classes;
  `blood lint` exits 0 with 3,313 visible advisory findings.
- **Naming audit:** all tracked text evidence, source, tests, and docs are now
  scanned with no path exclusions; `tests/naming_audit.py ./harness` passes over
  5,450 inputs with zero forbidden product/harness tokens.
