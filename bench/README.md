# Benchmark harness

Run from any directory:

```sh
bench/run_startup.sh evidence/phase0 30
```

The command runs the complete Blood test suite, ensures the pinned musl sysroot via `scripts/fetch_musl_sysroot.sh` when `BLOOD_MUSL_SYSROOT` is unset, builds HarneSSS with `--target x86_64-unknown-linux-musl --lto full --opt z`, compiles the small measurement runner, and compares `--version` and `--help` against every reference listed in the host-local manifest (`HARNES_REFS_JSON`, default `$HARNES_REF_ROOT/refs.json`). If the manifest is absent, only HarneSSS workloads run. It also times real HarneSSS `status --json` over a populated private installer config and two-extension lock, measures fresh-HOME `--version` startup for every tool, and enforces HarneSSS median/p95/RSS gates in `gates.json`. Release-gate binaries are built statically with musl using `scripts/fetch_musl_sysroot.sh` and `BLOOD_MUSL_SYSROOT=<root> blood build --target x86_64-unknown-linux-musl --lto full --opt z`; `harness-manager` intentionally remains glibc dynamic `--lto full --opt z` for the `extension_integration` `LD_PRELOAD` swap interposer.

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

`bench/gates.sh` is the sequential final gate: it first ensures the pinned musl 1.2.6 sysroot via `scripts/fetch_musl_sysroot.sh` (exporting `BLOOD_MUSL_SYSROOT`), then runs check, lint, debug/release tests, focused extension flags/events/extras UI blood tests, static-musl `--target x86_64-unknown-linux-musl --lto full --opt z` builds for every entry except the glibc dynamic `harness-manager` and `harness-native` (`--lto full --opt z`), binary identity, launcher 2.75 MiB, ACP 3.5 MiB, and runtime 6.5 MiB ceilings (Blood 0.0.28 toolchain re-baseline, see docs/decisions.md; only those three are capped, manager/native are recorded uncapped), duplicate-instantiation and reachability audits for increments that grow the runtime, positive/negative raw launcher/runtime marker audits (explicitly not call-graph proof), automated LOC ceiling (`HARNESS_LOC_LIMIT`, default 200,000 with 3,791 lines headroom at 193,846 code lines across 484 files under Blood 0.0.28: Blood 146,965, Python 44,744, Shell 1,175, C 1,116; production 133,367, tests 60,479; see `docs/decisions.md`), shell/Python/C syntax, release archive bundle pin (`release.lock` re-cut, sha256 `ff32d7369dec1d7acdea72e642f55cd9830f373d4eb6e0a2f138fd83fd41e723`, 19,744,485 bytes, matching packaging pins; release_reproducibility 310 checks and bootstrap 74 checks pass) and bootstrap integration, built-binary integration drivers and the extension v2/v3/TypeScript-SDK/Python-SDK conformance suites, Code Mode plus pending-namespace integration, the self-contained `tests/agent_benchmark_smoke.py`, plus rgv/environment/status checks), extension/backend conformance, installer/web matrices, output-verified benchmarks, idle RSS, warm/file-scoped cold startup, and the enforced comparative startup/status gate. Search uses 90 balanced measured rounds plus one warmup. Identical output, balanced positions, conformance suites, installer/benchmark default consistency, and the per-backend A/B regression gate are hard; cross-backend ordering and the retained 10% metrics are informational. Every search report discloses CPU state before and after measurement. `bench/reference_loc.py` verifies clean reference clones and reproduces all-tracked totals while proving every counted path is tracked. The Phase 1 `bench_tui` benchmarks exercise the real hosted UI model; the Phase 0 generic row-demo result is historical and its original no-op variant is invalid.

The same gate also builds the ACP adapter (`acp-build`: `blood build --target x86_64-unknown-linux-musl --lto full --opt z harness.acp.main -o harness-acp`), records its size/SHA-256 in `acp-binary.json`, and enforces the 3,670,016-byte ceiling (the runtime ceiling is 6,815,744 bytes and the launcher ceiling is 2,883,584 bytes under the recorded Blood 0.0.28 toolchain re-baseline; see docs/decisions.md). The `acp-integration` record runs `tests/acp_integration.py`, which drives both `harness acp` (launcher exec hop) and direct unmarked `harness-acp acp` over newline-delimited JSON-RPC with strict stdout hygiene: initialize negotiation, error codes, fake-provider streaming order, permission flows against a scripted loopback provider, session/load replay across a restart, and CLI trace equivalence. `tests/core_reachability.py --acp ./harness-acp` audits the adapter's required/forbidden raw markers under the 2.75 MiB ACP limit (two placement-decision spellings are hidden by thin-LTO inlining/string pooling and are covered transitively; see the comment in that file).

For every `bench/gates.sh` run, copy the last accepted `harness`, `harness-native`, and `harness-manager` into a baseline directory, set `HARNESS_SEARCH_BASELINE_DIR` to that directory, and retain the resulting `search-ab.json` and `search-ab.log` in the increment evidence. The `search-ab` record runs immediately after `search-benchmark` with 150 runs and an a priori 1.05 budget: for every workload and path, baseline and current are measured in the same round and the gate fails only when the 95% bootstrap lower bound (500 resamples, seed 12345) of the paired per-round median ratio exceeds 1.05, so heavy-tailed paths cannot fail on two unlucky medians. All 12 version/path entries rotate through every position, and baseline/current pair order swaps every 12-round block so neither version always runs second; points, intervals, and samples are disclosed. An unset or incomplete baseline fails closed, while three identical binary pairs are reported as `identical-binaries` without timing. Baseline binaries are built from the recorded source commit in a separate git worktree; Blood release binaries are not byte-reproducible across build directories, so the report discloses both hash pairs and any build-layout effect is included in the comparison.

The capability-aware agent integration can also be run directly:

```sh
python3 tests/capability_tools_integration.py ./harness /tmp/capability-tools-integration.json
```

Its 146 checks exercise every optional model capability through the real launcher → manager → CLI chains, both provider wire formats, installer/lock fail-closed cases, approval and post-approval path replacement, exact argv/environment/cwd and secret scrubbing, canonical web payloads, hostile output, timeouts, and TUI Escape cancellation of direct and nested process trees. `bench/gates.sh` runs the same driver with an evidence-directory override and records it as `capability_tools_integration`; the JSON report and log are retained with the other gate artifacts. Blood commands in the full gate remain sequential.

## Comparative agent benchmark

```sh
python3 bench/compare_agents.py --reps 11 --out evidence/benchmarks/agents-final.json
python3 tests/agent_benchmark_smoke.py
```

`bench/compare_agents.py` measures equivalent non-network operations against
locally installed reference agents supplied only through an external host-local
manifest (`HARNES_AGENT_REFS_JSON`, `$HARNES_REF_ROOT/agents.json`, or
`bench/agents.json`) with opaque labels such as `reference-a`, `reference-b`,
and `reference-c`. The manifest schema is
`{"refs":[{"name":"reference-a","path":"/abs/path","version":"x.y.z","tui_args":[],"env":{}}]}`;
paths/names are never committed and reports are path-free (labels, versions,
digests only). Metrics: warm/fresh-HOME `--version`, `--help`, TUI first frame,
TUI input redraw, idle process-tree RSS, and implementation binary size
(launcher scripts resolve to the implementation). CLI children use
`bench/runner.c` with output verification; TUI children use a 100x30
`xterm-256color` PTY with a terminal-query responder; order is shuffled per
repetition with a deterministic per-metric seed serialized in the report
(`orders_meta`: label, `zlib.crc32` seed, seed algorithm, shuffle rule; `orders`
holds each label sequence), children are CPU-pinned and isolated, proxy env
points at a dead local port, page cache is never dropped, and no model/network
call is made. TUI repetitions with errors or incomplete samples are excluded
and listed per row (`excluded`); such rows are never marked `ok`.
`tests/agent_benchmark_smoke.py` builds a synthetic external manifest and fake
scripts to validate the schema/statistics/options without host references.

Historical 11-rep result on this host (superseded by the final 15-rep
reference comparison above; binary 2,007,024 B is historical; `agents-final.json`, 2026-12-27T21:43:06Z,
warm page cache, pinned CPU): metric winners are HarneSSS 5, `reference-a` 1
(`version_warm_ms` 0.187 ms vs HarneSSS 0.189 ms, within the 5% fastest set),
`reference-b` 1 (binary size), and `reference-c` 0; fastest-set counts are
HarneSSS 6, `reference-a` 1, `reference-b` 1, `reference-c` 0. HarneSSS
medians: version warm 0.189 ms (p95 0.234), fresh home 0.184 ms (p95 0.228),
help 0.174 ms (p95 0.200), TUI first frame 4.367 ms (p95 4.565), input
redraw 0.671 ms (p95 0.999), idle RSS 4,716 KiB (p95 4,716). Binary size is
2,007,024 B versus `reference-a` 18,405,032 B, `reference-b` 300,897 B, and
`reference-c` 123,738,288 B; `reference-b` wins binary size only. All agents'
absolute timings are lower in this host-frequency run; relative wins are
unchanged. See [docs/benchmarking.md](../docs/benchmarking.md) for
methodology and claim policy.

## Coding agent benchmark

```sh
python3 bench/compare_coding_agents.py --mode mock --out evidence/benchmarks/coding-agents.json
python3 tests/coding_benchmark_smoke.py
```

`bench/coding_tasks/` contains six deterministic tasks with fixtures and
hidden verifiers; `bench/mock_coding_provider.py` serves scripted loopback
tool calls for mock mode. `bench/compare_coding_agents.py` runs each agent in
a fresh isolated HOME/XDG/workspace per task and scores a task only when the
agent exits 0 and the verifier passes. External agents come only from a
host-local neutral manifest (`HARNESS_CODING_AGENTS_JSON`,
`$HARNESS_REF_ROOT/coding-agents.json`, or `bench/coding-agents.json`) with
opaque labels; reports are path- and token-free (labels, task outcomes,
digests, counters). Live mode (`--mode live --provider ... --model ...`) uses
`harness auth print-bearer-token` in memory and the same tasks/model. Claim
policy: mock mode is a protocol/tool-loop score, not model coding quality;
live mode applies only to the recorded agents, tasks, model, host, and
configuration (see [docs/benchmarking.md](../docs/benchmarking.md)).

Do not use `blood bench` `peak_rss_bytes` for process comparisons: the benchmark child can inherit the compiler's high-water mark. Use current RSS, the external runner, and the reported per-iteration allocation counters.

Tokei 15 has no Blood language definition. `bench/loc.py` therefore uses tokei for C/Python/Shell and counts Blood blank, `//` comment, and code lines itself, keeping triple-quoted block-string lines as code. The output states this methodology and includes per-file Blood reports.

The A/B gate trusts the operator to supply a genuine earlier baseline directory: a baseline copied from the current binaries reports `identical-binaries` without timing. Every report records both directories and all SHA-256 pairs, so that misconfiguration is detectable in the increment evidence; the workflow above (build the baseline from the recorded earlier commit in a separate worktree) is the accepted way to produce it.

Release-mode test invocation: Blood 0.0.28 release mode is native-only and refuses tape/VM tests, so `bench/gates.sh` runs `test-debug` over the full suite and `test-release` with `--skip-tag vm` (native tests only). VM-only root-tape fuzz/property tests carry `@tag("vm")` and are exercised by the debug suite, `--seeds` sweeps, and `--fuzz` lanes; allocation-budget tests carry `@tag("budget")` and run in both debug and release gate suites.

## Reference harness comparison

`bench/compare_reference.py` benchmarks `./harness` against a separately built
reference binary (`--reference PATH`) over `bench/mock_provider.py`: startup
(warm/fresh HOME), peak/idle RSS, TUI first frame, one ask turn, an 8-item
`each` fleet, and sandboxed shell probe on/off. Output labels are neutral
(`harness`/`reference`) and JSON output is sanitized; run with:

```sh
python3 bench/compare_reference.py --harness ./harness \
  --reference /path/to/reference-harness --reps 15 --agent-reps 15 \
  --json-out evidence/benchmarks/reference-vs-harness.json
```

Final 15-rep/agent-reps results recorded under Blood 0.0.24 are in
[reference-vs-harness.json](../evidence/benchmarks/reference-vs-harness.json)
(methodology in [docs/benchmarking.md](../docs/benchmarking.md)). The recorded run
compared the 2,059,016 B HarneSSS launcher against the 300,897 B reference
v0.2.2 (sha256 `e4ac04ef…`; warm page cache, CPU-pinned startup/TUI,
honest losses on binary size and TUI idle RSS 5,008 vs 3,116 KiB, ratio 0.622):
startup wins on warm `--version` (0.139 vs 4.848 ms, 34.975x), `--help` (0.130
vs 4.804 ms, 36.924x), and fresh HOME (0.132 vs 4.948 ms, 37.514x), with
startup peak RSS 1,692 vs 2,568 KiB; TUI first frame 7.412 vs 12.159 ms
(1.641x); agent turn 4.129 vs 11.165 ms (2.704x); 8-item `each` fleet 11.402
vs 47.151 ms (4.135x; peak RSS 4,608 vs 9,724 KiB); and sandbox shell 10.143
vs 19.617 ms (1.934x). Sandbox overhead was 0.243 ms (ratio 1.025) for
HarneSSS vs 5.045 ms (ratio 1.346) for the reference, a noise-level
difference. No "fastest" claim is made without independent reproduction.

<!-- release-metrics:start -->
**Release metrics** (generated by `scripts/regen_release_metrics.py`; do not edit):

- Release: `0.1.0` (`stable`, `linux-x86_64-v3`); archive `harness-0.1.0-linux-x86_64-v3.tar.gz` — 19,744,485 bytes, SHA-256 `ff32d7369dec1d7acdea72e642f55cd9830f373d4eb6e0a2f138fd83fd41e723`; `release.lock` SHA-256 `a3530c608bc51402306555ce948f49d5e76b545d08a5eadc0718fcf3d080f03c`
- Caps: `harness` ≤ 2,883,584 B, `harness-acp` ≤ 3,670,016 B, `harness-runtime` ≤ 6,815,744 B, LOC ≤ 200,000 code lines
- Binaries: `harness` 2,815,336 B (`e1eb51fe78e36460122386e20504624cfe4abea4584e801cfd8f016ffb952a11`), `harness-runtime` 6,620,904 B (`09590a40ecfc051529a68fb6d6e98059f8ca727ff58c8175e31841a45dde129a`), `harness-acp` 3,540,968 B (`2220c0b3edaf8ba8889fc47942113a1ffd87055a674d992318c65a35a149fecb`), `harness-manager` 4,561,080 B (`a648ce98f9f59e31da2ee1a22b4cb49c12b71433283bee46a4bb7bf317a2d3e0`), `harness-native` 3,451,272 B (`2ad6f310e38d742d42d3242ff58fe1267253c9ff35afc7c6500de451367c9fa9`)
- LOC: 193,846 code lines across 484 files (production 133,367, tests 60,479; Blood 146,965, Python 44,744, Shell 1,175, C 962); LOC ceiling 200,000 code lines
- Gate: 96/96 records passed; debug tests 1,242/1,242 (875 executed, 367 cached); release tests 1,233/1,233; lint rc 0, 8,447 visible advisories
- Checks: reproducibility 310; bootstrap integration 74; parity 139 rows (132 complete, 7 external); closure audit 20 checks/0 failures; platform matrix 32
<!-- release-metrics:end -->
