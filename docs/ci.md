# CI

CI is defined in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). The default `gate` job runs on Ubuntu 24.04 x86-64 and validates the **Linux x86-64-v3** baseline, including the platform probe and matrix metadata check. Declared lanes for Linux arm64 (`ubuntu-24.04-arm`), macOS arm64 (`macos-15`), Windows x64 (`windows-2025`), and Termux aarch64 (`self-hosted-termux`) live in the separate `platform-lanes` job and are gated by the repository variable `HARNESS_PLATFORM_MATRIX=true`; they remain unexecuted until an operator supplies each lane's pinned Blood toolchain digest and runner. See [platforms.md](platforms.md).

## Jobs and steps

One job (`gate (linux-x86_64-v3)`) runs on every push, pull request, and `workflow_dispatch`. It has read-only repository permissions, a concurrency group per ref, and uploads `evidence/ci` as an artifact even on failure.

1. **Pinned Blood `0.0.24` and host tools.** The job installs host packages (`clang`, `build-essential`, `curl`, `ca-certificates`, `ripgrep`, `jq`, `fzf`, `fd-find`, `python3`, `git`, `nodejs` for the TypeScript SDK sidecar suite, and `tokei` via apt with a `cargo install --locked` fallback), downloads the official `v0.0.24` Linux x86-64 Blood release archive and `SHA256SUMS.txt`, verifies the archive checksum against both `SHA256SUMS.txt` and `toolchain.lock`, checks `blood --version` matches `0.0.24`, runs `blood pkg fetch` for the locked dependencies, and verifies `package.lock` did not change. It then builds/fetches the pinned musl `1.2.6` sysroot with `sh scripts/fetch_musl_sysroot.sh` and exports `BLOOD_MUSL_SYSROOT` for the gate's static builds (`bench/gates.sh` also ensures the sysroot itself).
2. **Benchmark baseline.** For pull requests it builds `harness`, `harness-native`, and `harness-manager` from `github.event.pull_request.base.sha`; for pushes it uses `github.event.before`; if unavailable (initial history) it falls back to `HEAD^`/`HEAD`. The baseline is built in a detached worktree that fetches the locked dependencies into its own store (avoiding the workspace store's checkout-root binding), then passed via `HARNESS_SEARCH_BASELINE_DIR`, so the search A/B gate compares current vs base with the 1.05 budget and identical-output verification.
3. **Full release gate.** `TOKEI=$(command -v tokei) bash bench/gates.sh evidence/ci` with `HARNESS_LOC_LIMIT=175000` runs the full release records: check/lint, debug + release tests (`test-release` with `--skip-tag vm`), focused extension flags/events/extras UI blood tests, optimized builds (`--target x86_64-unknown-linux-musl --lto full --opt z` for all static binaries; `harness-manager` and `harness-native` intentionally glibc dynamic `--lto full --opt z` for the extension_integration LD_PRELOAD swap interposer and search A/B throughput), binary caps/LOC (`harness` ≤ 2,097,152 B; `harness-acp` ≤ 2,621,440 B; `harness-runtime` ≤ 5,242,880 B; final measured harness 2,059,016 B, runtime 4,950,312 B, ACP 2,600,328 B, manager 3,694,592 B glibc dynamic, native 2,692,064 B glibc dynamic uncapped; LOC ≤ 175,000, 11,934 lines headroom at 163,066 code lines across 455 files), core reachability, release archive bundle pin (`release.lock` re-cut to sha256 `94c12ad26cdbd592e480646617fc78cdbf9fa2ce7768d069093d8370b5c9e8d2` for the 15,850,840-byte archive, with Homebrew/AUR pins and reproducibility/bootstrap checks passing), bootstrap integration, all integrations including the extension v2/v3/TypeScript-SDK/Python-SDK/host-callback/persistent suites, Code Mode and pending-namespace integration, the self-contained agent benchmark smoke test, the clean temporary-HOME/XDG `tests/installer_integration.py` matrix, extension/web conformance, catalog checksums and static-musl plugin binary comparisons, search/find/json/pick/diff conformance/benchmarks, `bench/search_ab.py` A/B regression (1.05 budget), startup gates, interactive idle RSS, warm/file-scoped cold startup, the frozen-contract verification (Phase 7 manifest), and the Phase 7 clean-room proof (released artifacts only, each profile in a fresh room, extension update/rollback, black-box ACP repository test driver, and standalone external ACP client). The fresh final gate passed all **87/87 records** with lint rc 0 and 5,673 visible advisories, debug tests **1107/1107** (1,038 executed, 69 cached), release tests **1098/1098**, release reproducibility 303 checks, bootstrap 74 checks, and clean-room **58 checks + 206 ACP checks**. See [conformance-testing.md](conformance-testing.md) for the complete list.
4. **Explicit extension conformance.** Re-runs `tests/extension_integration.py` with `HARNES_ECHO_PLUGIN=$PWD/harness-echo` and `tests/web_search_conformance.py` under `evidence/ci/`; the full release gate already runs the extension v2/commands/shortcuts/phase10/host-callback/persistent/v3 suites (including flags, events, markdown/entry renderers, and pending namespaces), Code Mode/pending-namespace integration, `tests/agent_benchmark_smoke.py`, and the TypeScript/Python SDK self-tests and integration suites. The TypeScript SDK suites require Node.js (`/usr/bin/node`); the CI setup installs `nodejs` and the local workstation gate provides it.
5. **Clean-HOME installer smoke.** In a `mktemp` HOME/XDG/TMP environment calls `harness install --dry-run --json --profile recommended`, `harness install --yes --json --profile recommended`, `harness doctor --json`, and `harness status --json`, asserting the plan is ok, doctor is ok with config present, and status reports the recommended profile, `search=ripgrep`, and `web-search=off`. This complements the gate's clean-installer matrix.
6. **Artifact upload.** `evidence/ci` is uploaded with `if: always()`; missing evidence fails the upload step.

## Guarantees and limits

- The workflow **fails** on any gate failure; there are no `continue-on-error` permits for tests, size checks, or benchmarks.
- It does not use live model/web credentials; all provider/web tests use fake providers or loopback HTTP fixtures.
- It pins the Blood toolchain download by release checksum and `toolchain.lock` digest but does not vendor a store snapshot; source dependencies are pinned by `package.lock` (see M-4 in [security.md](security.md)).
- The local reproduction of the gate is:

```sh
TOKEI=$(command -v tokei) HARNESS_LOC_LIMIT=175000 \
  HARNESS_SEARCH_BASELINE_DIR=/path/to/baseline-binaries \
  bash bench/gates.sh evidence/ci
```

- The reference scorecard (`bench/scorecard.py`) needs a host-local reference manifest (`$HARNES_REF_ROOT/refs.json` or `HARNES_REFS_JSON`) pointing at locally installed reference binaries and is run locally/on a dedicated benchmark host; CI enforces the absolute startup/tool gates and search A/B regression gate without downloading reference harnesses. Likewise `bench/compare_agents.py` reads an external host-local manifest (`HARNES_AGENT_REFS_JSON`, `$HARNES_REF_ROOT/agents.json`, or `bench/agents.json`) with opaque labels; CI runs the self-contained `tests/agent_benchmark_smoke.py` instead of requiring reference binaries.
- The workflow is validated locally (YAML/step syntax and the full gate run in this environment); **GitHub-hosted runner execution was not available from this offline workstation** and remains an external operator step after pushing the release commit. The fresh local release evidence is under `evidence/phase17/release-gate/`; historical Phase 7 evidence remains under `evidence/phase7/gate/`, and P5.10/Phase 6 workflow evidence remains under `evidence/phase5/p5-10-ci-docs/` and `evidence/phase6/gate/`.
- The release bootstrap (`release.lock` + `bootstrap.sh`) and standalone external ACP client (`examples/acp_client.py`) are exercised by the Phase 7 gate; see [installation.md](installation.md) and [contracts.md](contracts.md).
- `tests/release_reproducibility.py` rebuilds the deterministic release archive twice, verifies byte equality and the `release.lock` digest (current re-cut pin `94c12ad26cdbd592e480646617fc78cdbf9fa2ce7768d069093d8370b5c9e8d2` for the 15,850,840-byte archive, matching Homebrew/AUR pins), validates `components.json` against every archived file, and statically checks `install.ps1`, the packaging templates under `scripts/packaging/`, and the release workflow; 303 checks pass. `tests/bootstrap_integration.py` additionally covers local `--archive`, lock-adjacent `--offline`, local-catalog plugin installation, non-stable channel rejection, missing/mismatched manifest rejection, and confirms local/offline modes make no HTTP request (74 checks pass). Curated catalog checksum/binary comparisons pass after the static-musl plugin rebuild.

## Published releases

[`.github/workflows/release.yml`](../.github/workflows/release.yml) publishes tagged releases (`v*`, currently `v0.1.0` on the `stable` channel, `linux-x86_64-v3` only):

1. **Lock/tag check.** Fails unless `release.lock` pins `version`, `platform=linux-x86_64-v3`, `channel=stable`, the conventional `harness-<version>-<platform>.tar.gz` archive name, and a tag `v<version>` when run from a tag ref.
2. **Pinned toolchain and full release gate.** Uses the same pinned Blood `0.0.24` setup, builds the pinned musl sysroot (`BLOOD_MUSL_SYSROOT`), and runs `bench/gates.sh evidence/release` with static-musl full-z builds (glibc dynamic manager and native search exceptions), including the archive/lock digest check and bootstrap integration. The release archive/lock and packaging pins were re-cut for this release (15,850,840-byte archive SHA-256 `94c12ad26cdbd592e480646617fc78cdbf9fa2ce7768d069093d8370b5c9e8d2`, `release.lock` file SHA-256 `d8906f46af79b4a89ca61d1aa84be577d721a2c9c108881968889fe200d7ce66`; reproducibility 303 checks and bootstrap 74 checks pass) and must be re-cut again if binary bytes change.
3. **Reproducible artifact checks.** Runs `tests/release_reproducibility.py` (two byte-identical rebuilds, archive layout/manifest validation, static installer/packaging checks) and an explicit `tests/bootstrap_integration.py` run against the gate-built pinned archive.
4. **Staged assets.** Copies the archive, `release.lock`, `release-bundle.json`, and extracted `components.json` into `dist/`, writes `SHA256SUMS`, verifies it with `sha256sum -c`, and asserts the archive digest equals `release.lock`.
5. **Naming audit and publication.** Runs `tests/naming_audit.py ./harness`; on a tag push (or manual dispatch with `publish=true` on a tag ref) publishes a GitHub release with the staged assets via `gh release create`/`gh release upload`. Checksums are not signatures; no code signing is claimed.

The workflow file is validated locally for YAML/step syntax and the underlying commands run locally on this workstation; **GitHub-hosted runner execution and an actual GitHub release publication were not available from this offline environment** and remain an external operator step. Evidence for the local distribution checks is under `evidence/phase16/`; see [installation.md](installation.md) for offline, PowerShell, channel, manifest, and package-manager details.

## Platform CI matrix

- Metadata: `scripts/packaging/platform-matrix.json` pins Blood `0.0.24`,
  runner labels, expected archive names, probe expectations, scoped test lists,
  and explicit limitations for every declared platform lane.
- Setup: `scripts/packaging/platform_toolchain.py` downloads/extracts the lane
  archive only after verifying a non-empty pinned SHA-256 from the matrix or the
  lane's `BLOOD_SHA256_*` repository variable; a missing digest fails closed.
- Lane execution: `scripts/packaging/platform-lane.py` runs `blood check
  --all-errors`, the lane's platform/process/PTY/manager tests, records the
  host platform/arch/Termux facts against the lane expectations, builds `harness` and `harness-manager`, and runs a clean-HOME
  installer/doctor smoke.
- Validation: `tests/platform_matrix_integration.py` checks matrix/workflow
  consistency, script compilation, fail-closed missing-digest behavior, and the
  local host; the default `gate` job runs it and uploads
  `evidence/ci/platform-tests.txt` and `evidence/ci/platform-matrix.json`.
- Only the Linux x86-64-v3 lane has a pinned toolchain digest on this
  workstation. The other lanes were not executed locally; their exact gaps are
  recorded in `evidence/phase16/platform-matrix.json`.

