# Benchmark harness

Run from any directory:

```sh
bench/run_startup.sh evidence/phase0 30
```

The command runs the complete Blood test suite, builds HarneSSS with thin LTO and optimization level 3, compiles the small measurement runner, and compares `--version` and `--help` against every reference listed in the host-local manifest (`HARNES_REFS_JSON`, default `$HARNES_REF_ROOT/refs.json`). If the manifest is absent, only HarneSSS workloads run. It also times real HarneSSS `status --json` over a populated private installer config and two-extension lock, measures fresh-HOME `--version` startup for every tool, and enforces HarneSSS median/p95/RSS gates in `gates.json`.

## Measurement rules

- At least three measured repetitions are required; phase gates use 30.
- Tool order is shuffled per repetition with deterministic seeds; every seed is recorded in `run-metadata.json`.
- Measured child runs are pinned to one available CPU via the C runner (`sched_setaffinity`; `HARNES_CPU_PIN` override) and the pin variable is removed from the child environment; `run-metadata.json` records `cpu_pin`.
- Every tool receives isolated HOME and XDG directories and a minimal environment.
- Proxy variables point to a dead local port as a network tripwire. No model inference is invoked.
- Preflight checks exact expected exit codes and records stdout/stderr SHA-256 hashes and byte counts for every command. One reference's unauthenticated status check is expected to exit 1; unexpected exits fail the run. Reference commands are supplied by the host-local manifest and never committed to source.
- **Every measured run is verified, not just preflight.** The runner captures the child's stdout/stderr into per-run temporary files; `compare.py` then validates the child's exit code against the expected value and verifies SHA-256/byte equality of both streams against the preflight baseline. Warmup runs are verified too. Any mismatch aborts with a clear error, and capture files are removed after every run, including failures.
- `runner.c` uses `posix_spawn` and `wait4` around `CLOCK_MONOTONIC`. This excludes Python launcher overhead and avoids the inherited-RSS distortion produced by a Python fork launcher. It checks every `posix_spawn`/`wait4`/`clock_gettime`/file-action error, initializes `rusage` before `wait4`, retries `wait4` on `EINTR`, and exits nonzero with a stderr message on internal errors; `compare.py` turns any runner failure into a clear Python error.
- **Page-cache state is explicit: the page cache is never dropped.** Fresh-HOME runs use the same repetition count as the main benchmark (30 when reps=30) and measure *fresh-config startup with a warm page cache* — a new HOME/XDG per run changes configuration state only. This metric is labeled `version_fresh_home` and is never called a cold page cache.
- **Status is not compared across tools.** Reference status workloads are not equivalent, so reference status commands are validated in preflight but never timed, and a non-zero reference status exit is never timed as a successful equivalent command. Only HarneSSS `status --json` is timed, as an absolute, non-comparative measurement (`status_harness_absolute`). Phase 4+ uses populated private config/lock state and enforces the same 1.5 ms median, 2.0 ms p95, and 4096 KiB maximum-RSS ceilings as the other HarneSSS startup workloads. The Phase 0 hardcoded stub remains historical evidence only. `--version` and `--help` comparisons against all references are preserved.
- `run-metadata.json` records the exact build flags passed from `run_startup.sh` (test command, `blood build` flags, runner compiler and flags), all shuffle seeds, the explicit page-cache state, tool and runner SHA-256 hashes, exact commands, host details, and Blood version.
- Outputs include raw JSONL runs (with per-run output hashes, exit codes, and page-cache state), summary statistics, preflight hashes, enforced `gates.json`, and the metadata above. A missed HarneSSS gate exits nonzero after writing the evidence.

The Python orchestration and C measurement runner are development-only tools. They are not linked into or required by the HarneSSS runtime, installer, or plugins.

Reference versions, official archive URLs, published checksums, and acquisition commands are preserved in `evidence/phase0/reference-manifest.json`. Reference binaries are deliberately not committed.

## Reproducible scorecard

```sh
python3 bench/scorecard.py --out evidence/phase7/scorecard --reps 30 --sidecar-reps 10 --tool-runs 15 --idle-reps 30 --cold-reps 30
```

`bench/scorecard.py` imports the comparison methodology from `bench/compare.py` and produces a single reproducible scorecard: interleaved warm `--version`/`--help`, absolute HarneSSS `status --json`, fresh-HOME `--version`, startup peak RSS (`ru_maxrss`), interactive idle RSS (`bench/idle_rss.py`, 30 PTY `/quit` runs), binary sizes, four Blood microbenchmarks (median/p95, allocs/iter, heap bytes/iter, copies/iter), search CLI (`bench/search.py` native vs ripgrep), JSON conversion (`bench/json_bench.py` native vs jq), dispatch, session resume, sidecar overhead, warm startup and file-scoped cold startup (`bench/cold_cache.py`, `POSIX_FADV_DONTNEED` on release binaries before each run). Every startup and cold measurement is output-hash verified via the C runner; feature benchmarks verify their own output/checksums. It builds `harness-native`, `harness-json`, and `harness-json-jq` on demand if absent. A system-wide cold-page-cache run requires root to write `/proc/sys/vm/drop_caches`; when unprivileged the scorecard records the exact skip reason and reports only warm plus file-scoped cold numbers. Outputs `scorecard.md`, `scorecard.json`, raw JSONL under `startup/`, and per-feature raw JSON/logs. No "fastest" claim is made without independent reproduction.

## Microbenchmarks and source size

```sh
blood --json bench -k roundtrip --samples 5
blood --json bench -k bench_tui --samples 5
TOKEI=/path/to/tokei python3 bench/loc.py --output evidence/phase1/loc-current.json
bench/gates.sh evidence/phase1
python3 bench/reference_loc.py evidence/phase0/reference-loc.json
```

`bench/gates.sh` is the sequential final gate (60 records in Phase 7): check, lint, debug/release tests, optimized builds and binary identity, independent 2.25 MiB launcher and ACP ceilings plus the runtime ceiling re-baselined to 3,489,792 bytes by the recorded measured decisions in docs/decisions.md, with a duplicate-instantiation and reachability audit for every increment that grows the runtime, positive/negative raw launcher/runtime marker audits (explicitly not call-graph proof), automated LOC ceiling (`HARNESS_LOC_LIMIT`, default 125,000 after the parity completion re-baseline; see `docs/decisions.md`), shell/Python/C syntax, release archive bundle pin (`release.lock`) and bootstrap integration, built-binary integration drivers (including exec/PID/argv/environment/status checks), extension/backend conformance, installer/web matrices, output-verified benchmarks, idle RSS, warm/file-scoped cold startup, and the enforced comparative startup/status gate. Search uses 90 balanced measured rounds plus one warmup. Identical output, balanced positions, conformance suites, installer/benchmark default consistency, and the per-backend A/B regression gate are hard; cross-backend ordering and the retained 10% metrics are informational. Every search report discloses CPU state before and after measurement. `bench/reference_loc.py` verifies clean reference clones and reproduces all-tracked totals while proving every counted path is tracked. The Phase 1 `bench_tui` benchmarks exercise the real hosted UI model; the Phase 0 generic row-demo result is historical and its original no-op variant is invalid.

The same gate also builds the ACP adapter (`acp-build`: `blood build --lto full --opt z harness.acp.main -o harness-acp`), records its size/SHA-256 in `acp-binary.json`, and enforces the same 2,097,152-byte ceiling as the launcher (the runtime ceiling is 3,489,792 bytes under the recorded measured decisions). The `acp-integration` record runs `tests/acp_integration.py`, which drives both `harness acp` (launcher exec hop) and direct unmarked `harness-acp acp` over newline-delimited JSON-RPC with strict stdout hygiene: initialize negotiation, error codes, fake-provider streaming order, permission flows against a scripted loopback provider, session/load replay across a restart, and CLI trace equivalence. `tests/core_reachability.py --acp ./harness-acp` audits the adapter's required/forbidden raw markers under the same 2 MiB limit (two placement-decision spellings are hidden by thin-LTO inlining/string pooling and are covered transitively; see the comment in that file).

For every `bench/gates.sh` run, copy the last accepted `harness`, `harness-native`, and `harness-manager` into a baseline directory, set `HARNESS_SEARCH_BASELINE_DIR` to that directory, and retain the resulting `search-ab.json` and `search-ab.log` in the increment evidence. The `search-ab` record runs immediately after `search-benchmark` with 150 runs and an a priori 1.05 budget: for every workload and path, baseline and current are measured in the same round and the gate fails only when the 95% bootstrap lower bound (500 resamples, seed 12345) of the paired per-round median ratio exceeds 1.05, so heavy-tailed paths cannot fail on two unlucky medians. All 12 version/path entries rotate through every position, and baseline/current pair order swaps every 12-round block so neither version always runs second; points, intervals, and samples are disclosed. An unset or incomplete baseline fails closed, while three identical binary pairs are reported as `identical-binaries` without timing. Baseline binaries are built from the recorded source commit in a separate git worktree; Blood release binaries are not byte-reproducible across build directories, so the report discloses both hash pairs and any build-layout effect is included in the comparison.

The capability-aware agent integration can also be run directly:

```sh
python3 tests/capability_tools_integration.py ./harness /tmp/capability-tools-integration.json
```

Its 146 checks exercise every optional model capability through the real launcher → manager → CLI chains, both provider wire formats, installer/lock fail-closed cases, approval and post-approval path replacement, exact argv/environment/cwd and secret scrubbing, canonical web payloads, hostile output, timeouts, and TUI Escape cancellation of direct and nested process trees. `bench/gates.sh` runs the same driver with an evidence-directory override and records it as `capability_tools_integration`; the JSON report and log are retained with the other gate artifacts. Blood commands in the full gate remain sequential.

Do not use `blood bench` `peak_rss_bytes` for process comparisons: the benchmark child can inherit the compiler's high-water mark. Use current RSS, the external runner, and the reported per-iteration allocation counters.

Tokei 15 has no Blood language definition. `bench/loc.py` therefore uses tokei for C/Python/Shell and counts Blood blank, `//` comment, and code lines itself, keeping triple-quoted block-string lines as code. The output states this methodology and includes per-file Blood reports.

The A/B gate trusts the operator to supply a genuine earlier baseline directory: a baseline copied from the current binaries reports `identical-binaries` without timing. Every report records both directories and all SHA-256 pairs, so that misconfiguration is detectable in the increment evidence; the workflow above (build the baseline from the recorded earlier commit in a separate worktree) is the accepted way to produce it.

Release-mode test invocation: Blood 0.0.24 release mode is native-only and refuses tape/VM tests, so `bench/gates.sh` runs `test-debug` over the full suite and `test-release` with `--skip-tag vm` (native tests only). VM-only root-tape fuzz/property tests carry `@tag("vm")` and are exercised by the debug suite, `--seeds` sweeps, and `--fuzz` lanes; allocation-budget tests carry `@tag("budget")` and run in both debug and release gate suites.
