# Parity closure audit (Phase 17)

Fresh audit after the final measured build and full release gate:

- **Manifest closure:** `docs/parity.json` has **130/130 rows `complete`**
  (0 `in_progress`, 0 `pending`); every row has verification items and
  recorded notes/evidence. `docs/parity.md` mirrors the same 130 rows and
  status counts.
- **Contracts:** `evidence/phase8/contract-freeze/verify-contracts-v2.py`
  passes with the frozen `docs/contracts-v2.md` digest and **130 parity rows**
  (0 failures); the Phase 7 v1 freeze remains historical and untouched.
- **Release gate:** `bench/gates.sh evidence/phase17/release-gate` passed
  **60/60 records**: `blood check --all-errors`, `blood lint` rc 0 (documented
  allowlist), debug **866/866**, release **857/857** (`--skip-tag vm`),
  optimized builds, release bundle/bootstrap, LOC **108,980 / 112,000**,
  core reachability, installer/capability/ACP/external-ACP/content suites,
  web/search/find/json/pick/diff conformance and benchmarks, startup/idle/cold
  gates, contracts-v2 verification, and clean-room proof **58 checks + 196 ACP
  checks**.
- **Performance/leanness audit:** `evidence/phase17/performance-audit.md`,
  final `performance/scorecard/scorecard.json` (30 reps; all four startup
  gates pass), `performance/loc.json`, and `performance/optional-components.json`
  (interleaved A/B shows absent optional binaries have identical outputs and
  no measurable startup/RSS burden).
- **Fresh reference-behavior audit:** every row's recorded verification was
  rechecked against the current tree/evidence, and the full suite of
  integration/conformance matrices above passed on the final binaries. No row
  remains partial.
- **Audit automation:** `tests/parity_closure_audit.py --project . --output
  evidence/phase17/parity-closure-audit.json` → **16 checks, 0 failures**.

## Intentional differences and external gaps

These are recorded rather than hidden; none leaves a parity row partial:

- **Hosted CI/platform runners:** local Linux x86-64-v3 gate and Linux arm64
  cross-build/QEMU tests are verified; hosted `ubuntu-24.04-arm`, `macos-15`,
  `windows-2025`, and self-hosted Termux runners are declared in the matrix and
  workflow but unavailable on this offline workstation. Exact gaps are in
  `evidence/phase16/platform-matrix.json` and `platform-and-update.md`.
- **Arm64 optional plugins:** the arm64 archive ships `catalog/catalog.json`
  with arm64 plugin/manifest pins because the embedded default catalog pins the
  baseline x86-64 plugin binaries; pass `--catalog catalog/catalog.json` for
  arm64 plugin install/doctor. Core/helper/optional binaries and clean-room
  install/tests are verified (`evidence/phase16/arm64-clean-room.json`).
- **PowerShell runtime:** `pwsh` is unavailable locally; `install.ps1` is
  statically reviewed/balanced-checked and `pwsh` runtime execution remains an
  external runner check.
- **Cold page cache:** system-wide `drop_caches` requires root and is
  explicitly unmeasured; warm and file-scoped cold numbers are labelled.
- **Release publication:** `release.yml` is prepared for tag-based publication;
  no GitHub release was created from this offline environment. The local
  verified archive and lock are in `evidence/phase17/release-gate/release/` and
  `release.lock`, with `release-acceptance.json` recording the exact gap.
- **Non-sandbox/non-signature boundaries:** documented in `docs/security.md`;
  HarneSSS is not a security sandbox and release checksums are not signatures.
- **Lint allowlist:** `blood lint --fix` removed 954 warnings; the remaining 193
  warnings are explicitly allowed in `blood-lint.json` with rationale recorded
  in `docs/decisions.md`. Advisory findings (2,738) remain visible.
