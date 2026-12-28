# Parity closure audit (Phase 17)

Current audit after the final release-gate increment (including verifier-driven fixes):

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
  evidence/phase17/parity-closure-audit.json` → **18 checks, 0 failures**
  (regenerated against the final canonical archive:
  `94c12ad26cdbd592e480646617fc78cdbf9fa2ce7768d069093d8370b5c9e8d2`,
  15,850,840 bytes).
- **Final full release gate:** the `evidence/phase17/release-gate/`
  artifacts record the final full-gate pass (**87/87 records passed** in
  `logs/gate-status.json`; check/lint rc 0 with 5,673 visible advisories,
  debug 1107/1107 with 1,038 executed and 69 cached, release 1098/1098,
  optimized builds, binary caps, release bundle pin and bootstrap 74 checks,
  LOC 163,066/175,000 across 455 files, core reachability,
  integrations/conformance, search/find/json/pick/diff benchmarks, search A/B
  against the pre-patchset HEAD baseline within the 1.05 budget, startup gates,
  idle RSS, cold-cache, contract freeze, and clean-room 58 checks + 206 ACP
  checks, sandbox integration 31 checks, fleet/subagent integration 12
  checks). The final gate replaces all earlier records, including the
  historical Phase 17 baseline (60/60; baseline archive 13,157,699 bytes,
  SHA-256
  `7a84c1c9c1c830109b8e7f38cfc5842773f0b10598bbe080cee24caa99698ab7`)
  and the prior 15,847,846-byte `7129d9ce…` re-cut. The TUI marker/Escape and
  stalled-refresh failures were fixed in transcript offset rendering, Ctrl-C
  pending cancellation, extension descriptor discovery, and test argv
  accounting; glibc-dynamic `harness-native` restored search A/B throughput.
  Verifier-driven fixes added the launcher resolved-path return via
  `/proc/self/fd` with parent-symlink test, fail-closed malformed/unreadable
  catalog sources, retryable ClosedSession native HTTP framing/EOF errors
  sharing one timeout deadline, fail-closed late extension lock during
  extension-free ask steps, and a curl fallback credential protection
  regression test.
- **Current final increment verification:** check/lint rc 0 with 5,673 visible
  advisories; debug blood tests 1107/1107 (1,038 executed, 69 cached); release
  tests 1098/1098; focused flags/events/extras UI tests 18/18; extension v3
  integration 116 checks; TypeScript SDK self-test 232 and integration 39;
  Python SDK self-test 245 and integration 39; codemode pending integration,
  TUI live renderer tests, and agent benchmark smoke pass; naming audit clean;
  parity surface inventory passes. LOC **163,066** code lines over 455 files
  (Blood 123,545, Python 37,520, Shell 1,039, C 962; production 109,118,
  test 53,948) under the **175,000** ceiling (11,934 headroom). Final binaries:
  `harness` 2,059,016 B `f857a22d…`, `harness-runtime` 4,950,312 B
  `62c73e47…`, `harness-acp` 2,600,328 B `fbad39b9…` (static musl full-z),
  `harness-manager` 3,694,592 B `f1d91a81…` and `harness-native` 2,692,064 B
  `919e8ea3…` (glibc dynamic). Current canonical release
  archive/lock/packaging pin: SHA-256
  `94c12ad26cdbd592e480646617fc78cdbf9fa2ce7768d069093d8370b5c9e8d2`,
  15,850,840 bytes, with release.lock SHA-256
  `d8906f46af79b4a89ca61d1aa84be577d721a2c9c108881968889fe200d7ce66`,
  release reproducibility 303 checks and regenerated bootstrap integration
  74 checks passing against the canonical archive and lock
  (`evidence/phase17/release-gate/bootstrap-integration.json`).
  Final 15-rep hillclimb (`evidence/benchmarks/reference-vs-harness.json`) against reference
  300,897 B `e4ac04ef…`: version warm 0.139 vs 4.848 ms (34.975× faster),
  help 0.130 vs 4.804 ms (36.924×), fresh-HOME 0.132 vs 4.948 ms (37.514×),
  TUI first frame 7.412 vs 12.159 ms (1.641× faster), TUI idle RSS 5008 vs
  3116 KiB (ratio 0.622, honest loss), agent turn 4.129 vs 11.165 ms
  (2.704× faster), fleet `each` 11.402 vs 47.151 ms (4.135× faster; peak RSS
  4608 vs 9724 KiB), sandbox shell 10.143 vs 19.617 ms (1.934× faster);
  startup peak RSS 1692 vs 2568 KiB; sandbox overhead 0.243 ms ratio 1.025
  vs 5.045 ms ratio 1.346 (noise caveat). Historical 11-rep
  `agents-final.json` (2,007,024 B harness) and 5-rep `reference-vs-harness`
  quick run are superseded and not final. Performance/scorecard microbench
  snapshot remains pre-completion (see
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
  `blood lint` exits 0 with 5,673 visible advisory findings and 0 warnings.
- **Naming audit:** all tracked text evidence, source, tests, and docs are now
  scanned with no path exclusions; `tests/naming_audit.py ./harness` passes over
  5,503 inputs with zero forbidden product/harness tokens.
