# Platform capability probes, CI matrix, and self-update (Phase 16)

## Measured local host

- Host: Linux `7.3.10-6-omarchy`, `x86_64` (not Termux).
- Blood: `blood 0.0.23 (#304e45c1, store vintage #ce5d0f30)`.
- Clang: 23.1.5 (x86_64-pc-linux-gnu).
- Real-worktree scoped Blood tests passed (`blood test core/platform/platform_tests.blood
  manager/update_tests.blood manager/diagnostics_tests.blood manager/install_tests.blood
  --timeout 60` → `ok listed=0 picked=19 executed=17 passed=19 failed=0 skipped=0 refused=0 cached=2`;
  `blood lint core/platform/platform.blood` → `ok: 0 lint findings`).
- CLI integration tests were run against a manager built from byte-identical
  owned files in an isolated copy because the shared worktree was concurrently
  receiving edits to unrelated slices while the temporary manager build ran.

## Platform capability probes

`core/platform/platform.blood` + `core/platform/platform_tests.blood` cover
pure classification/configuration for Linux x64, Linux arm64, macOS arm64,
Windows x64, and Termux/Android:

- path flavor join/normalize/absolute helpers, case sensitivity, Windows
  reserved names and leaf validation, reparse-point flag;
- POSIX `/bin/sh -c`, Windows PowerShell (`pwsh -NoLogo -NoProfile
  -NonInteractive -Command`), and WSL mode detection;
- POSIX process groups, Windows Job Objects, ConPTY, Termux PTY;
- internal/OSC 52 clipboard gating, native text command candidates, Termux
  storage locations, Termux API clipboard text commands, explicit clipboard
  image refusal;
- terminal graphics protocol discovery (inline-image escape, sixel, graphics
  command escape) with multiplexer passthrough requirement.

Observed command/output:

```sh
blood test core/platform/platform_tests.blood --timeout 60
# ok listed=0 picked=7 executed=7 passed=7 failed=0 skipped=0 refused=0
blood lint core/platform/platform.blood
# ok: 0 lint findings
```

### Linux arm64 cross-build, clean-room install, and tests

With a local aarch64 sysroot and `CC` wrapper (`clang --target=aarch64-linux-gnu
-static --sysroot=/tmp/arm64-root/usr/aarch64-linux-gnu -fuse-ld=lld`), Blood
0.0.23 cross-built all 21 release binaries with `--target
aarch64-unknown-linux-gnu --lto full --opt z`. A deterministic
`harness-0.1.0-linux-arm64.tar.gz` (20,774,210 bytes, sha256
`68b7cfe5835a0f3d7cf74953358e2964f3ed039d345409479bb422cabb6d3b54`) was built
with arm64 plugin artifacts, matching arm64 manifests/`catalog/SHA256SUMS`, and
`catalog/catalog.json` carrying arm64 plugin pins. The archive lock metadata is
in `evidence/phase16/arm64-release.lock`; binary sizes/hashes and results are in
`evidence/phase16/arm64-clean-room.json`.

Clean-room execution under `qemu-aarch64-static` (binfmt; `QEMU_LD_PREFIX`
unset) from the extracted archive:

```sh
tar -xzf /tmp/harness-0.1.0-linux-arm64.tar.gz -C /tmp/arm64-archive-room/prefix
/tmp/arm64-archive-room/prefix/harness --version                  # harness 0.1.0
/tmp/arm64-archive-room/prefix/harness install --yes --json --profile custom   --set search=native --set find=native --set json=native --set pick=native   --set diff=native --set web-search=off --plugin echo@1.0.0   --catalog /tmp/arm64-archive-room/prefix/catalog/catalog.json  # ok, 8 items
/tmp/arm64-archive-room/prefix/harness doctor --json   --catalog /tmp/arm64-archive-room/prefix/catalog/catalog.json  # ok true, issues []
```

Integration suites executed against the arm64 binaries all passed:
`runtime_integration.py` (44), `harness_integration.py`,
`error_semantics_integration.py`, `models_integration.py`,
`installer_integration.py` (167), `acp_integration.py` (196),
`rpc_integration.py`, `mcp_integration.py`, and `codemode_integration.py`.
`doctor --json` also passed on the clean-room install without an external
catalog; plugin installation on arm64 uses the archive's `catalog/catalog.json`
because the embedded default catalog pins the baseline x86-64 plugin bytes.

### Remaining cross-target limitations (external runner gaps)

- `arm64-apple-darwin` — link fails locally: `/usr/bin/ld` does not recognise
  emulation `llvm`; no Darwin linker/SDK is available, and no hosted macOS lane
  ran. Darwin build/PTY/terminal/path/clean-room suites require the `macos-15`
  runner and `BLOOD_SHA256_MACOS_ARM64`.
- `x86_64-pc-windows-msvc` — no Windows SDK/MSVC libraries, so no Windows
  binary or PTY/clean-room run was produced locally. Windows capability probes,
  PowerShell installer static review, and the `windows-2025` lane declaration
  pass; native execution requires that runner and `BLOOD_SHA256_WINDOWS_X64`.
- Termux/Android — no Termux runner is available; classification, storage,
  clipboard text, and clipboard-image refusal probes pass, and the
  `self-hosted-termux` lane is declared. Real Termux install/execution requires
  that runner and `BLOOD_SHA256_TERMUX_AARCH64`.
- `linux-arm64` hosted lane — local cross-build/QEMU evidence is recorded above;
  the pinned arm64 toolchain digest and `ubuntu-24.04-arm` runner remain an
  external CI gap in `platform-matrix.json`.

## CI matrix metadata

`scripts/packaging/platform-matrix.json` declares five lanes with pinned Blood
`0.0.23`, runner labels, archive names, probe expectations, test lists, and
limitations. Only Linux x86-64-v3 has a pinned digest
(`22bc7b4896607dfc0d69dab91db54416b94367b81646e77d12054f682866ec9a`); the
other lanes require an operator-supplied `BLOOD_SHA256_*` digest and runner.

```sh
python3 tests/platform_matrix_integration.py --project . \
  --output evidence/phase16/platform-matrix.json
# ok: 32 platform matrix checks
```

`platform-matrix.json` records the host facts, lane statuses, and four
external-runner gaps. The workflow remains YAML-valid with jobs
`gate`, `platform-lanes`; extra lanes are gated on repository variable
`HARNESS_PLATFORM_MATRIX=true`. GitHub-hosted Linux arm64/macOS/Windows and a
self-hosted Termux runner were not available from this offline workstation.

## Self-update transaction

`manager/update_transaction.blood` implements the self-update transaction and
`manager/diagnostics.blood` wires it into `harness update --self`; installer
apply shares the same lock path. The end-to-end Blood test creates a real tar
archive and calls `perform_self_update`, proving archive/manifest/catalog
verification, component change reporting, prefix swap, rollback helper, state
preservation, and offline failure modes without replacing root binaries.

Observed in the real worktree:

```sh
blood test core/platform/platform_tests.blood manager/update_tests.blood manager/diagnostics_tests.blood manager/install_tests.blood --timeout 60
# ok listed=0 picked=19 executed=17 passed=19 failed=0 skipped=0 refused=0 cached=2
```

The Python CLI integration harness `tests/update_rollback_integration.py` adds
archive traversal/symlink rejection, stale stage/backup cleanup, failed swap
rollback, `--check`, and component report assertions. Against a manager built
from the same owned files in the isolated worktree copy:

```sh
python3 tests/update_rollback_integration.py /tmp/p16verify/harness-manager
# ok: 18 update rollback checks
python3 tests/update_diagnostics_integration.py ./harness
# ok: 38 update diagnostics checks
python3 tests/installer_integration.py ./harness
# ok: 167 installer checks
```

The final root binaries were not rebuilt here; see `update-rollback.json` and
`update-rollback-integration.json` for exact coverage and limitations.

## Rows ready vs blocked

- **Ready for parent closure/evidence:** `distribution.self-update-rollback`
  (pending final manager build + `tests/update_rollback_integration.py` run and
  the existing update diagnostics suite), and `platform.build-ci-matrix` only
  for metadata/workflow/local Linux lane; full matrix execution is blocked.
- **Blocked on terminal image rendering (owned by UI layer):**
  `platform.linux-x64` — the platform probe now detects image protocols and
  multiplexer passthrough, but `app/ui` does not emit inline images and the
  pinned `terminal` package has no image encoder.
- **Blocked on external OS runners/toolchains and platform wiring:**
  `platform.linux-arm64`, `platform.macos-arm64`, `platform.windows`,
  `platform.termux`. Exact reasons are in `platform-matrix.json`: no arm64/
  macOS/Windows/Termux runners, no pinned toolchain digests for those lanes,
  PowerShell/job-object/Windows path wiring is probe-only, Termux shared
  storage and Termux:API clipboard commands are documented/probe-only, and
  non-Linux release packaging is absent.
