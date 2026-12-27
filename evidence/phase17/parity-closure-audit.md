# Parity closure audit (Phase 17)

Current audit after the final extras/static-musl increment:

- **Manifest closure:** `docs/parity.json` has **129/136 rows `complete`** and
  **7 rows `external`** (0 `in_progress`, 0 `pending`). Every row has
  verification items and recorded notes/evidence. `docs/parity.md` mirrors the
  same rows and status counts.
- **External-only rows:** `platform.linux-arm64`, `platform.macos-arm64`,
  `platform.windows`, `platform.termux`, `platform.build-ci-matrix`,
  `release.artifacts-acceptance`, and `release.parity-closure`. All seven have
  locally testable implementation/evidence complete; they remain external only
  for unavailable hosts/runners/toolchain digests or registry publication.
- **Contracts:** `evidence/phase8/contract-freeze/verify-contracts-v2.py`
  passes with the frozen `docs/contracts-v2.md` digest and **136 parity rows**
  (0 failures), accepting the additive `external` status.
- **Executable parity inventory:** `tests/parity_surface_inventory.py` passes
  against `./harness`, pinning the 1,980-model reference catalog identity hash
  and type counts (chat 1,766, classifier 122, image 92) plus bundled provider
  coverage, CLI flags, slash commands, RPC commands, extension events,
  keybinding action IDs, settings keys, host callback operations, and RPC UI
  methods.
- **Audit automation:** `tests/parity_closure_audit.py --project . --output
  evidence/phase17/parity-closure-audit.json` → **18 checks, 0 failures**
  (regenerated against the canonical re-cut archive: `132b8e8e6d38e81b2453c70adb575d8f493ed8804e86b221faf4d8ecf8ad0865`,
  15,223,450 bytes).
- **Fresh post-increment full release gate:** the `evidence/phase17/release-gate/`
  artifacts record a fresh full-gate pass (**84/84 records passed** in
  `logs/gate-status.json`; check/lint, debug 1028/1028 with 732 executed and
  296 cached, release 1019/1019, optimized builds, binary caps, release bundle
  pin and bootstrap 74 checks, LOC 149,253/155,000, core reachability,
  integrations/conformance, search/find/json/pick/diff benchmarks, search A/B
  against the pre-patchset HEAD baseline within the 1.05 budget, startup gates,
  idle RSS, cold-cache, contract freeze, and clean-room 58 checks + 196 ACP
  checks). The fresh gate replaces the historical Phase 17 baseline records
  (60/60; baseline archive 13,157,699 bytes, SHA-256
  `7a84c1c9c1c830109b8e7f38cfc5842773f0b10598bbe080cee24caa99698ab7`).
  The TUI marker/Escape and stalled-refresh failures were fixed in transcript
  offset rendering, Ctrl-C pending cancellation, extension descriptor
  discovery, and test argv accounting; glibc-dynamic `harness-native` restored
  search A/B throughput.
- **Current final increment verification:** check/lint clean; debug blood tests
  1028/1028; release tests 1019/1019; focused flags/events/extras UI tests
  18/18; extension v3 integration 116 checks; TypeScript SDK self-test 232 and
  integration 39; Python SDK self-test 245 and integration 39; codemode pending
  integration, TUI live renderer tests, and agent benchmark smoke pass; naming
  audit clean; parity surface inventory passes. LOC **149,253** code lines over
  437 files (Blood 113,211, Python 34,754, Shell 1,025, C 263) under the
  **155,000** ceiling (5,747 headroom). Current canonical release
  archive/lock/packaging pin: SHA-256
  `132b8e8e6d38e81b2453c70adb575d8f493ed8804e86b221faf4d8ecf8ad0865`,
  15,223,450 bytes, with release reproducibility 303 checks and regenerated
  bootstrap integration 74 checks passing against the canonical archive and
  lock (`evidence/phase17/release-gate/bootstrap-integration.json`).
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
  `blood lint` exits 0 with 5,390 visible advisory findings and 0 warnings.
- **Naming audit:** all tracked text evidence, source, tests, and docs are now
  scanned with no path exclusions; `tests/naming_audit.py ./harness` passes over
  5,503 inputs with zero forbidden product/harness tokens.
