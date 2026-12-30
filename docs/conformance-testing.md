# Conformance and testing

HarneSSS ships a single sequential release gate plus focused suites. The gate verifies the whole tree; individual commands let you iterate quickly.

## Inner loop

```sh
blood check --all-errors
blood lint
blood test --timeout 20
blood test --release --timeout 20 --skip-tag vm
```

Blood 0.0.28 release/guard/sanitizer modes are native-only and refuse tape/VM tests, so the release command skips `@tag("vm")` tests; the debug suite runs everything including VM tape/fuzz roots. `@tag("budget")` tests run in debug/release gates; guard/sanitizer lanes skip `vm` and `budget` tags where allocator/mode differences apply.

Seed, fuzz, and sanitizer lanes for parsers and session/IPC frames:

```sh
blood test --seeds 0:64 --timeout 120
blood test <target> --seed 90220 --timeout 60
blood test <target> --fuzz 50 --timeout 120
blood test <target> --fuzz 30s --timeout 180
blood test --replay '<token>'
blood test --guard --timeout 60
blood test --guard=underflow --timeout 60
blood test --asan --timeout 120
blood test --ubsan --timeout 120
blood test --tsan --timeout 120
```

Fuzz failures print a `bt1_` replay token; replay it on the same source. ASan runs with `ASAN_OPTIONS=detect_leaks=0` in the recorded lanes for process-lifetime thread-pool slots; UBSan uses `halt_on_error=1`; native-only modes skip `@tag("vm")`.

## Full release gate

```sh
TOKEI=$(command -v tokei) HARNESS_LOC_LIMIT=200000 \
  HARNESS_SEARCH_BASELINE_DIR=/path/to/previous-release-binaries \
  bash bench/gates.sh evidence/phase7/gate
```

`bench/gates.sh` records the sequential gate steps and fails on the first failure. It first ensures the pinned musl `1.2.6` sysroot via `scripts/fetch_musl_sysroot.sh` (exporting `BLOOD_MUSL_SYSROOT`). It covers:

- `blood check --all-errors`, `blood lint`, full debug `blood test --timeout 20`, release `blood test --release --timeout 20 --skip-tag vm`, plus focused `app/extension_flags_tests.blood`, `app/extension_events_tests.blood`, and `app/ui/extension_extras_tests.blood` runs.
- `blood build --target x86_64-unknown-linux-musl --lto full --opt z` for all static release binaries (`harness`, `harness-runtime`, `harness-acp`, `harness-bimg`, `harness-rpc`, `harness-codemode`, `harness-tool`, `harness-tool-echo`, `harness-command-echo`, `harness-sdk-demo`) and helper/plugin binaries (`harness-find`, `harness-find-fd`, `harness-json`, `harness-json-jq`, `harness-pick`, `harness-pick-fzf`, `harness-diff`, `harness-web-search`, `harness-echo`); `harness-manager` and `harness-native` are intentionally built `--lto full --opt z` glibc dynamic for the `extension_integration` `LD_PRELOAD` swap interposer and search A/B throughput respectively.
- Binary size/SHA-256 records for `harness` (2,883,584 cap), `harness-runtime` (6,815,744 cap), `harness-acp` (3,670,016 cap), uncapped `harness-manager` (final 4,564,712 B glibc dynamic `3d1a6b14…`) and `harness-native` (3,453,080 B glibc dynamic `d7fbfc29…`), helpers/plugins; `bench/loc.py --max-code ${HARNESS_LOC_LIMIT}` (default 200,000 with 4,533 lines headroom at 193,845 code lines across 484 files: Blood 146,964, Python 44,744, Shell 1,175, C 962; production 133,371, tests 60,474) with Blood-specific counting (tokei for C/Python/Shell; blank/`//`/code for Blood, triple-quoted block lines counted as code).
- Release artifact pinning: deterministic `bench/release_bundle.sh` archive must match `release.lock` SHA-256 (current re-cut pin `35b039c330774d0d57dd0683df8c0151021c76e68e0ea24a4c319ebc8c5ad958`, 19,753,458 bytes, `release.lock` file SHA-256 `61d65be1a670f771c91100f399a84ef09f349d3f457c2cac134f9b8b3ecc09c6`, matching Homebrew/AUR pins; `tests/release_reproducibility.py` passes 303 checks), and `tests/bootstrap_integration.py` verifies the bootstrap's loopback download, strict loopback URL/userinfo rejection, fixed-tool checksum rejection, absolute/parent-traversal/symlink/hardlink/special archive rejection, trailing-slash prefix normalization, clean-HOME install, idempotence, and content/mode-preserving installer-failure prefix rollback (74 checks pass).
- Core reachability/marker audit (`tests/core_reachability.py`).
- Integration/conformance: `ask_integration.sh`, `runtime_integration.py`, `harness_integration.py`, `capability_tools_integration.py`, `echo` plugin build, `extension_integration.py`, extension v2/commands/shortcuts/phase10/host-callback/persistent/v3 suites, TypeScript/Python SDK self-tests and integration suites, `codemode_integration.py`, `codemode_pending_integration.py`, `agent_benchmark_smoke.py`, curated catalog `sha256sum -c` + `cmp`, `installer_integration.py` (clean temporary HOME/XDG matrix), `content_integration.py`, `content_runtime_integration.py`, `acp_integration.py`, standalone `examples/acp_client.py` via `tests/external_acp_client.py`, web conformance/modular/benchmark, search/find/json/pick/diff conformance + modular + benchmarks, JSON sweep, sidecar integration.
- Benchmark gates: `bench/search_ab.py` against the supplied baseline directory (150 runs, paired median ratio, 1.05 budget), `bench/run_startup.sh` startup gates (warm version/help/fresh-HOME/status 30 runs each with output verification, size/RSS caps), and per-backend search A/B comparisons. With an empty `HARNESS_SEARCH_BASELINE_DIR`, the A/B record reports `identical-binaries` without a timing comparison — supply a real earlier-release baseline for a true regression gate. The comparative agent benchmark (`bench/compare_agents.py`) requires an external opaque-label manifest and is run on a benchmark host; the gate runs `tests/agent_benchmark_smoke.py` with a self-contained synthetic manifest.
- Contract/clean-room gates: `evidence/phase8/contract-freeze/verify-contracts-v2.py` verifies the frozen v2 contract digest/markers and `evidence/phase7/contract-freeze/verify-contracts.py` verifies the frozen v1 contract hashes/version markers, expanded TUI command/event documentation, bootstrap presence, and CLI/status/ACP handshake; `evidence/phase7/clean-room/clean-room-proof.py` copies only released binaries/helpers and catalog into a fresh room and runs install → doctor → loopback coding task → resume → plugin install/switch/remove → in-place upgrade rejection → failed config-commit rollback → extension update success/failed-update rollback → black-box ACP repository test driver → standalone external ACP client → every installer profile in fresh isolated rooms.
- Live provider validation is a separate manual matrix (not part of CI): Stencil Cloud `deepseek/deepseek-v4.1-flash` over fixed host `/usr/bin/curl`, covering headless ask/tool/resume and TUI streaming/permission/quit/resume; sanitized evidence is under `evidence/phase7/live-stencil/`.

Evidence logs/JSON are written under the supplied evidence directory; `logs/gate-status.json` records every gate step. The fresh final gate passed all **96/96 records** under Blood 0.0.28: check/lint rc 0 with 8,447 visible advisories, debug tests **1242/1242** (845 executed, 358 cached), release tests **1233/1233**, release reproducibility 303 checks, bootstrap 74 checks, and clean-room **58 checks + 206 ACP checks**. The historical Phase 7 gate additionally recorded `idle-rss` (`bench/idle_rss.py`: interactive PTY idle RSS) and `cold-cache` (`bench/cold_cache.py`: warm + file-scoped cold, with system-wide cold only when root can write `/proc/sys/vm/drop_caches`).

## Focused suites

| Area | Commands |
|---|---|
| Search/find/json/pick/diff | `tests/search_conformance.py`, `tests/search_modular.py`, `tests/find_conformance.py`, `tests/find_modular.py`, `tests/json_conformance.py`, `tests/json_modular.py`, `tests/json_sweep.py`, `tests/pick_conformance.py`, `tests/pick_modular.py`, `tests/diff_conformance.py`, `tests/diff_modular.py` (plus `bench/*.py` for measurements) |
| Extensions/plugins | `blood test app/extensions_tests.blood`, `app/extension_registry_tests.blood`, `app/extension_host_tests.blood`, `app/extension_ui_tests.blood`, `app/extension_flags_tests.blood`, `app/extension_events_tests.blood`, `app/ui/extension_extras_tests.blood`, `tests/extension_integration.py`, `tests/extension_v3_integration.py`, `tests/typescript_sdk_integration.py`, `tests/python_sdk_integration.py`, `tests/web_search_conformance.py`, `tests/web_search_modular.py`, `tests/sidecar_integration.sh` |
| Code Mode / benchmarks | `tests/codemode_integration.py ./harness-codemode ./harness-tool`, `tests/codemode_pending_integration.py ./harness-codemode`, `tests/agent_benchmark_smoke.py`, `bench/compare_agents.py` (external manifest, opaque labels) |
| Installer/doctor/content | `tests/installer_integration.py`, `tests/content_integration.py`, `tests/content_runtime_integration.py`, `tests/bootstrap_integration.py` |
| Agent/provider/ACP | `blood test core/agent/agent_tests.blood core/provider/provider_tests.blood core/provider/live_tests.blood`, `tests/ask_integration.sh`, `tests/harness_integration.py`, `tests/acp_integration.py`, `tests/external_acp_client.py`, `tests/capability_tools_integration.py` |
| Sessions | `blood test app/session_store_tests.blood core/session/session_tests.blood`; seeded property/fuzz roots in `core/session/*_tests.blood` |
| PTY/TUI | `blood test --all-reaching` or `blood test app/ui/run_tests.blood` (test-only `pty` package), `tests/ask_integration.sh`, TUI integration scripts in gate logs |
| Kernel differentials | `core/tools/read_file_tests.blood`, `manager/content_tests.blood` scalar/reference + randomized differential tests; `native/search_tests.blood`; `core/provider/live_tests.blood` |

New behavior needs focused tests; private allocation-sensitive wrappers use `@budget(max_heap_allocs: N)` with a measured count; optimized kernels need an independent scalar/reference or randomized differential test; hostile input/error paths should fail closed. Do not weaken or delete existing coverage to fit budgets.

## Clean installer and clean-room tests

`tests/installer_integration.py` exercises every profile, backend choice, tool detection/missing tools, dry-run, unattended `--yes`, rollback after failure, tamper/hash rejection, permission-denied writes, spaces in paths, and clean temporary HOME/XDG state. `tests/bootstrap_integration.py` exercises the pinned release archive download, checksum/traversal rejection, clean-HOME install through `bootstrap.sh`, idempotence, and prefix rollback. The Phase 7 clean-room proof (`evidence/phase7/clean-room/clean-room-proof.py`, wired as the `clean-room` gate record) copies only released binaries/helpers and catalog into a fresh room with no source tree/.git/.blood and drives install → doctor → coding task → resume → plugin install/switch/remove → in-place upgrade rejection → failed config-commit rollback → extension update and failed-update rollback → black-box ACP repository test driver (`tests/acp_integration.py`) → standalone stdlib-only external client (`examples/acp_client.py` via `tests/external_acp_client.py`) → every installer profile in fresh isolated rooms. See [contracts.md](contracts.md) and [ci.md](ci.md).

<!-- release-metrics:start -->
**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):

- Release: `0.1.0` (`stable`, `linux-x86_64-v3`); archive `harness-0.1.0-linux-x86_64-v3.tar.gz` — 19,753,458 bytes, SHA-256 `35b039c330774d0d57dd0683df8c0151021c76e68e0ea24a4c319ebc8c5ad958`; `release.lock` SHA-256 `61d65be1a670f771c91100f399a84ef09f349d3f457c2cac134f9b8b3ecc09c6`
- Caps: `harness` ≤ 2,883,584 B, `harness-acp` ≤ 3,670,016 B, `harness-runtime` ≤ 6,815,744 B, LOC ≤ 200,000 code lines
- Binaries: `harness` 2,817,128 B (`224c78610549bfb79b8e9c687971576c21240cb7a868cde4698bcdf88240f3fb`), `harness-runtime` 6,621,608 B (`b7525ac8f1c7385f070eb2cc8b2adbd09d90c6505254cf5a0d53243097d1fc7d`), `harness-acp` 3,543,976 B (`7899bad9c9f3e87ef4cae5b83d038ed02e359b9f860bee8b9b4e8bcc75a88af1`), `harness-manager` 4,564,712 B (`3d1a6b1489f0f220d0901333fe7b2076b9931df5e399926816bf7b947c376058`), `harness-native` 3,453,080 B (`d7fbfc29143a3de8540b5e16334c75caa9d219762c0c6a1ef3cb53b87a6be2ee`)
- LOC: 193,845 code lines across 484 files (production 133,371, tests 60,474; Blood 146,964, Python 44,744, Shell 1,175, C 962); LOC ceiling 200,000 code lines
- Gate: 96/96 records passed; debug tests 1,242/1,242 (875 executed, 367 cached); release tests 1,233/1,233; lint rc 0, 8,447 visible advisories
- Checks: reproducibility 310; bootstrap integration 74; parity 139 rows (132 complete, 7 external); closure audit 20 checks/0 failures; platform matrix 32
<!-- release-metrics:end -->
