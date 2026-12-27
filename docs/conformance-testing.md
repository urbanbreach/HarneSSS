# Conformance and testing

HarneSSS ships a single sequential release gate plus focused suites. The gate verifies the whole tree; individual commands let you iterate quickly.

## Inner loop

```sh
blood check --all-errors
blood lint
blood test --timeout 20
blood test --release --timeout 20 --skip-tag vm
```

Blood 0.0.24 release/guard/sanitizer modes are native-only and refuse tape/VM tests, so the release command skips `@tag("vm")` tests; the debug suite runs everything including VM tape/fuzz roots. `@tag("budget")` tests run in debug/release gates; guard/sanitizer lanes skip `vm` and `budget` tags where allocator/mode differences apply.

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
TOKEI=$(command -v tokei) HARNESS_LOC_LIMIT=125000 \
  HARNESS_SEARCH_BASELINE_DIR=/path/to/previous-release-binaries \
  bash bench/gates.sh evidence/phase7/gate
```

`bench/gates.sh` records **60 sequential records** and fails on the first failure. It covers:

- `blood check --all-errors`, `blood lint`, full debug `blood test --timeout 20`, release `blood test --release --timeout 20 --skip-tag vm`.
- `blood build --lto thin --opt 3` for the five release binaries (`harness`, `harness-runtime`, `harness-manager`, `harness-acp`, `harness-native`) and helper/plugin binaries (`harness-find`, `harness-find-fd`, `harness-json`, `harness-json-jq`, `harness-pick`, `harness-pick-fzf`, `harness-diff`, `harness-web-search`, `harness-echo`).
- Binary size/SHA-256 records for `harness`, `harness-runtime` (3,489,792 cap), `harness-acp` (2,097,152 cap), helpers/plugins; `bench/loc.py --max-code ${HARNESS_LOC_LIMIT}` with Blood-specific counting (tokei for C/Python/Shell; blank/`//`/code for Blood, triple-quoted block lines counted as code).
- Release artifact pinning: deterministic `bench/release_bundle.sh` archive must match `release.lock` SHA-256, and `tests/bootstrap_integration.py` verifies the bootstrap's loopback download, strict loopback URL/userinfo rejection, fixed-tool checksum rejection, absolute/parent-traversal/symlink/hardlink/special archive rejection, trailing-slash prefix normalization, clean-HOME install, idempotence, and content/mode-preserving installer-failure prefix rollback.
- Core reachability/marker audit (`tests/core_reachability.py`).
- Integration/conformance: `ask_integration.sh`, `runtime_integration.py`, `harness_integration.py`, `capability_tools_integration.py`, `echo` plugin build, `extension_integration.py`, curated catalog `sha256sum -c` + `cmp`, `installer_integration.py` (clean temporary HOME/XDG matrix), `content_integration.py`, `content_runtime_integration.py`, `acp_integration.py`, standalone `examples/acp_client.py` via `tests/external_acp_client.py`, web conformance/modular/benchmark, search/find/json/pick/diff conformance + modular + benchmarks, JSON sweep, sidecar integration.
- Benchmark gates: `bench/search_ab.py` against the supplied baseline directory (150 runs, paired median ratio, 1.05 budget), `bench/run_startup.sh` startup gates (warm version/help/fresh-HOME/status 30 runs each with output verification, size/RSS caps), and per-backend search A/B comparisons. With an empty `HARNESS_SEARCH_BASELINE_DIR`, the A/B record reports `identical-binaries` without a timing comparison — supply a real earlier-release baseline for a true regression gate.
- Contract/clean-room gates: `evidence/phase7/contract-freeze/verify-contracts.py` verifies the frozen v1 contract hashes/version markers, expanded TUI command/event documentation, bootstrap presence, and CLI/status/ACP handshake; `evidence/phase7/clean-room/clean-room-proof.py` copies only released binaries/helpers and catalog into a fresh room and runs install → doctor → loopback coding task → resume → plugin install/switch/remove → in-place upgrade rejection → failed config-commit rollback → extension update success/failed-update rollback → black-box ACP repository test driver → standalone external ACP client → every installer profile in fresh isolated rooms.
- Live provider validation is a separate manual matrix (not part of CI): Stencil Cloud `deepseek/deepseek-v4.1-flash` over fixed host `/usr/bin/curl`, covering headless ask/tool/resume and TUI streaming/permission/quit/resume; sanitized evidence is under `evidence/phase7/live-stencil/`.

Evidence logs/JSON are written under the supplied evidence directory; `logs/gate-status.json` records all 60 records. The Phase 7 gate additionally records `idle-rss` (`bench/idle_rss.py`: interactive PTY idle RSS) and `cold-cache` (`bench/cold_cache.py`: warm + file-scoped cold, with system-wide cold only when root can write `/proc/sys/vm/drop_caches`).

## Focused suites

| Area | Commands |
|---|---|
| Search/find/json/pick/diff | `tests/search_conformance.py`, `tests/search_modular.py`, `tests/find_conformance.py`, `tests/find_modular.py`, `tests/json_conformance.py`, `tests/json_modular.py`, `tests/json_sweep.py`, `tests/pick_conformance.py`, `tests/pick_modular.py`, `tests/diff_conformance.py`, `tests/diff_modular.py` (plus `bench/*.py` for measurements) |
| Extensions/plugins | `blood test app/extensions_tests.blood`, `app/extension_runtime.blood`, `tests/extension_integration.py`, `tests/web_search_conformance.py`, `tests/web_search_modular.py`, `tests/sidecar_integration.sh` |
| Installer/doctor/content | `tests/installer_integration.py`, `tests/content_integration.py`, `tests/content_runtime_integration.py`, `tests/bootstrap_integration.py` |
| Agent/provider/ACP | `blood test core/agent/agent_tests.blood core/provider/provider_tests.blood core/provider/live_tests.blood`, `tests/ask_integration.sh`, `tests/harness_integration.py`, `tests/acp_integration.py`, `tests/external_acp_client.py`, `tests/capability_tools_integration.py` |
| Sessions | `blood test app/session_store_tests.blood core/session/session_tests.blood`; seeded property/fuzz roots in `core/session/*_tests.blood` |
| PTY/TUI | `blood test --all-reaching` or `blood test app/ui/run_tests.blood` (test-only `pty` package), `tests/ask_integration.sh`, TUI integration scripts in gate logs |
| Kernel differentials | `core/tools/read_file_tests.blood`, `manager/content_tests.blood` scalar/reference + randomized differential tests; `native/search_tests.blood`; `core/provider/live_tests.blood` |

New behavior needs focused tests; private allocation-sensitive wrappers use `@budget(max_heap_allocs: N)` with a measured count; optimized kernels need an independent scalar/reference or randomized differential test; hostile input/error paths should fail closed. Do not weaken or delete existing coverage to fit budgets.

## Clean installer and clean-room tests

`tests/installer_integration.py` exercises every profile, backend choice, tool detection/missing tools, dry-run, unattended `--yes`, rollback after failure, tamper/hash rejection, permission-denied writes, spaces in paths, and clean temporary HOME/XDG state. `tests/bootstrap_integration.py` exercises the pinned release archive download, checksum/traversal rejection, clean-HOME install through `bootstrap.sh`, idempotence, and prefix rollback. The Phase 7 clean-room proof (`evidence/phase7/clean-room/clean-room-proof.py`, wired as the `clean-room` gate record) copies only released binaries/helpers and catalog into a fresh room with no source tree/.git/.blood and drives install → doctor → coding task → resume → plugin install/switch/remove → in-place upgrade rejection → failed config-commit rollback → extension update and failed-update rollback → black-box ACP repository test driver (`tests/acp_integration.py`) → standalone stdlib-only external client (`examples/acp_client.py` via `tests/external_acp_client.py`) → every installer profile in fresh isolated rooms. See [contracts.md](contracts.md) and [ci.md](ci.md).
