# Parity closure audit (Phase 17)

Current audit after the release-readiness increment and final release gate:

- **Manifest closure:** `docs/parity.json` has **132/139 rows `complete`** and
  **7 rows `external`** (0 `in_progress`, 0 `pending`). Every row has
  verification items and recorded notes/evidence. `docs/parity.md` mirrors the
  same rows and status counts.
- **External-only rows:** `platform.linux-arm64`, `platform.macos-arm64`,
  `platform.windows`, `platform.termux`, `platform.build-ci-matrix`,
  `release.artifacts-acceptance`, and `release.parity-closure`. All seven have
  locally testable implementation/evidence complete; they remain external only
  for unavailable hosts/runners/toolchain digests or registry publication.
- **Contracts:** `evidence/phase8/contract-freeze/verify-contracts-v2.py`
  passes with the frozen `docs/contracts-v2.md` digest and **139 parity rows**
  (0 failures), accepting the additive `external` status.
- **Executable parity inventory:** `tests/parity_surface_inventory.py` passes
  against `./harness`, pinning the 1,980-model reference catalog identity hash
  and type counts (chat 1,766, classifier 122, image 92) plus bundled provider
  coverage, CLI flags, slash commands, RPC commands, extension events,
  keybinding action IDs, settings keys, host callback operations, and RPC UI
  methods.
- **Audit automation:** `tests/parity_closure_audit.py --project . --output
  evidence/phase17/parity-closure-audit.json` → **20 checks, 0 failures**
  (regenerated against the final canonical archive:
  `ff32d7369dec1d7acdea72e642f55cd9830f373d4eb6e0a2f138fd83fd41e723`,
  19,744,485 bytes).
- **Final full release gate:** the `evidence/phase17/release-gate/`
  artifacts record the final full-gate pass (**96/96 records passed** in
  `logs/gate-status.json`; check/lint rc 0 with 8,447 visible advisories,
  debug 1242/1242 with 875 executed and 367 cached, release 1233/1233,
  optimized builds, binary caps, release bundle pin and bootstrap 74 checks,
  LOC 193,846/200,000 across 484 files, core reachability,
  integrations/conformance, MCP/provider/extension fence and TUI PTY suites,
  search/find/json/pick/diff benchmarks, search A/B within the 1.05 budget,
  startup gates, idle RSS, cold-cache, contract freeze, and clean-room 58
  checks + 206 ACP checks, sandbox integration 31 checks, fleet/subagent
  integration 12 checks). The final gate replaces all earlier records.
- **Current final increment verification:** check/lint rc 0 with 8,447 visible
  advisories; debug blood tests 1242/1242 (875 executed, 367 cached); release
  tests 1233/1233; focused flags/events/extras UI tests 18/18; extension v3
  integration 131 checks; extension fence integration 30 checks; TypeScript
  SDK self-test 307 and integration 39; Python SDK self-test 277 and
  integration 39; codemode integration/pending, TUI host/extension PTY tests,
  provider cloud integration, MCP integration, template/SDK packaging,
  coding benchmark smoke and mock coding-agent run, and live-provider smoke
  pass; naming audit clean; parity surface inventory passes. LOC **193,846**
  code lines over 484 files (Blood 146,965, Python 44,744, Shell 1,175, C 962;
  production 133,367, test 60,479) under the **200,000** ceiling (6,154
  headroom). Final binaries: `harness` 2,815,336 B `e1eb51fe…`,
  `harness-runtime` 6,620,904 B `09590a40…`, `harness-acp` 3,540,968 B
  `2220c0b3…` (static musl full-z), `harness-manager` 4,561,080 B `a648ce98…`
  and `harness-native` 3,451,272 B `2ad6f310…` (glibc dynamic). Current
  canonical release archive/lock/packaging pin: SHA-256
  `ff32d7369dec1d7acdea72e642f55cd9830f373d4eb6e0a2f138fd83fd41e723`,
  19,744,485 bytes, with release.lock SHA-256
  `a3530c608bc51402306555ce948f49d5e76b545d08a5eadc0718fcf3d080f03c`,
  release reproducibility 310 checks and regenerated bootstrap integration
  74 checks passing against the canonical archive and lock
  (`evidence/phase17/release-gate/bootstrap-integration.json`). The gated
  live Stencil DeepSeek smoke passed alongside the loopback provider smoke
  (`evidence/phase17/release-gate/live-provider-smoke.json`).

## Intentional differences and external gaps

- **Hosted CI/platform runners:** local Linux x86-64-v3 gate and Linux arm64
  cross-build/QEMU evidence exist; hosted `ubuntu-24.04-arm`, `macos-15`,
  `windows-2025`, and self-hosted Termux runners remain unavailable; the Linux
  GitHub-hosted workflow runs were queued awaiting runner assignment, so hosted
  CI and provenance attestation remain external. Exact gaps are in `evidence/phase16/platform-matrix.json`
  and `platform-and-update.md`.
- **Arm64 optional plugins:** the arm64 archive ships `catalog/catalog.json`
  with arm64 plugin/manifest pins because the embedded default catalog pins the
  baseline x86-64 plugin binaries. Core/helper/optional binaries and clean-room
  install/tests are verified (`evidence/phase16/arm64-clean-room.json`).
- **Release publication:** `v0.1.0` is published at
  `https://github.com/urbanbreach/HarneSSS/releases/tag/v0.1.0` with the pinned
  archive, `SHA256SUMS`, `release.lock`, `components.json`, and
  `release-bundle.json`; hosted workflow attestation remains an external
  runner-dependent step.
- **Non-sandbox/non-signature boundaries:** documented in `docs/security.md`;
  extension manifests support optional publisher signatures and sidecars use a
  permission-derived fence, while release checksums remain distinct from
  signatures.
- **Lint allowlist:** `blood-lint.json` records the 6 allowlisted rule classes;
  `blood lint` exits 0 with 8,447 visible advisory findings and 0 warnings.
- **Naming audit:** all tracked text evidence, source, tests, and docs are
  scanned with no path exclusions; `tests/naming_audit.py ./harness` passes with
  zero forbidden product/harness tokens.
