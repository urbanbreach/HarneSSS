# CI

CI is defined in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). GitHub-hosted runners are Ubuntu 24.04 x86-64; only **Linux x86-64-v3** is in the supported matrix. macOS arm64, Linux arm64, and Windows are unclaimed and have no CI jobs until built and tested.

## Jobs and steps

One job (`gate (linux-x86_64-v3)`) runs on every push, pull request, and `workflow_dispatch`. It has read-only repository permissions, a concurrency group per ref, and uploads `evidence/ci` as an artifact even on failure.

1. **Pinned Blood `0.0.23` and host tools.** The job installs host packages (`clang`, `curl`, `ca-certificates`, `ripgrep`, `jq`, `fzf`, `fd-find`, `python3`, `git`, and `tokei` via apt with a `cargo install --locked` fallback), downloads the official `v0.0.23` Linux x86-64 Blood release archive and `SHA256SUMS.txt`, verifies the archive checksum against both `SHA256SUMS.txt` and `toolchain.lock`, checks `blood --version` matches `0.0.23`, runs `blood pkg fetch` for the locked dependencies, and verifies `package.lock` did not change.
2. **Benchmark baseline.** For pull requests it builds `harness`, `harness-native`, and `harness-manager` from `github.event.pull_request.base.sha`; for pushes it uses `github.event.before`; if unavailable (initial history) it falls back to `HEAD^`/`HEAD`. The baseline is built in a detached worktree that fetches the locked dependencies into its own store (avoiding the workspace store's checkout-root binding), then passed via `HARNESS_SEARCH_BASELINE_DIR`, so the search A/B gate compares current vs base with the 1.05 budget and identical-output verification.
3. **Full release gate.** `TOKEI=$(command -v tokei) bash bench/gates.sh evidence/ci` with `HARNESS_LOC_LIMIT=46000` runs all 55 records: check/lint, debug + release tests (`test-release` with `--skip-tag vm`), optimized builds, binary caps/LOC (`harness`/`harness-acp` ≤ 2 MiB; `harness-runtime` ≤ 2,162,688 bytes), core reachability, all integrations, the clean temporary-HOME/XDG `tests/installer_integration.py` matrix, extension/web conformance, catalog checksums, search/find/json/pick/diff conformance/benchmarks, `bench/search_ab.py` A/B regression (1.05 budget), startup gates, the frozen-contract verification, and the clean-room proof (released artifacts only + black-box ACP repository test driver). See [conformance-testing.md](conformance-testing.md) and [contracts.md](contracts.md).
4. **Explicit extension conformance.** Runs `tests/extension_integration.py` with `HARNES_ECHO_PLUGIN=$PWD/harness-echo` and `tests/web_search_conformance.py` again under `evidence/ci/`.
5. **Clean-HOME installer smoke.** In a `mktemp` HOME/XDG/TMP environment calls `harness install --dry-run --json --profile recommended`, `harness install --yes --json --profile recommended`, `harness doctor --json`, and `harness status --json`, asserting the plan is ok, doctor is ok with config present, and status reports the recommended profile, `search=ripgrep`, and `web-search=off`. This complements the gate's clean-installer matrix.
6. **Artifact upload.** `evidence/ci` is uploaded with `if: always()`; missing evidence fails the upload step.

## Guarantees and limits

- The workflow **fails** on any gate failure; there are no `continue-on-error` permits for tests, size checks, or benchmarks.
- It does not use live model/web credentials; all provider/web tests use fake providers or loopback HTTP fixtures.
- It pins the Blood toolchain download by release checksum and `toolchain.lock` digest but does not vendor a store snapshot; source dependencies are pinned by `package.lock` (see M-4 in [security.md](security.md)).
- The local reproduction of the gate is:

```sh
TOKEI=$(command -v tokei) HARNESS_LOC_LIMIT=46000 \
  HARNESS_SEARCH_BASELINE_DIR=/path/to/baseline-binaries \
  bash bench/gates.sh evidence/ci
```

- The reference scorecard (`bench/scorecard.py`) needs local reference harness binaries (`/tmp/harnes-refs` plus `/usr/bin/R3`) and is run locally/on a dedicated benchmark host; CI enforces the absolute startup/tool gates and search A/B regression gate without downloading reference harnesses.
- Evidence for the local CI-equivalent gate run is under `evidence/phase5/p5-10-ci-docs/` (workflow validation, docs link audit, and the gate result referencing the unchanged source tree from P5.9).
