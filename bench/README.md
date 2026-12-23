# Benchmark harness

Run from any directory:

```sh
bench/run_startup.sh evidence/phase0 30
```

The command runs the complete Blood test suite, builds HarneSSS with thin LTO and optimization level 3, compiles the small measurement runner, and compares `--version` and `--help` against R1, R2, R3, R4, R5, and R6. It also times real HarneSSS `status --json` over a populated private installer config and two-extension lock, measures fresh-HOME `--version` startup for every tool, and enforces HarneSSS median/p95/RSS gates in `gates.json`.

## Measurement rules

- At least three measured repetitions are required; phase gates use 30.
- Tool order is shuffled per repetition with deterministic seeds; every seed is recorded in `run-metadata.json`.
- Every tool receives isolated HOME and XDG directories and a minimal environment.
- Proxy variables point to a dead local port as a network tripwire. No model inference is invoked.
- Preflight checks exact expected exit codes and records stdout/stderr SHA-256 hashes and byte counts for every command. R3's unauthenticated status check is expected to exit 1; unexpected exits fail the run.
- **Every measured run is verified, not just preflight.** The runner captures the child's stdout/stderr into per-run temporary files; `compare.py` then validates the child's exit code against the expected value and verifies SHA-256/byte equality of both streams against the preflight baseline. Warmup runs are verified too. Any mismatch aborts with a clear error, and capture files are removed after every run, including failures.
- `runner.c` uses `posix_spawn` and `wait4` around `CLOCK_MONOTONIC`. This excludes Python launcher overhead and avoids the inherited-RSS distortion produced by a Python fork launcher. It checks every `posix_spawn`/`wait4`/`clock_gettime`/file-action error, initializes `rusage` before `wait4`, retries `wait4` on `EINTR`, and exits nonzero with a stderr message on internal errors; `compare.py` turns any runner failure into a clear Python error.
- **Page-cache state is explicit: the page cache is never dropped.** Fresh-HOME runs use the same repetition count as the main benchmark (30 when reps=30) and measure *fresh-config startup with a warm page cache* — a new HOME/XDG per run changes configuration state only. This metric is labeled `version_fresh_home` and is never called a cold page cache.
- **Status is not compared across tools.** Reference status workloads are not equivalent (R3's unauthenticated check exits 1 by design), so reference status commands are validated in preflight but never timed, and R3's exit-1 is never timed as a successful equivalent command. Only HarneSSS `status --json` is timed, as an absolute, non-comparative measurement (`status_harness_absolute`). Phase 4+ uses populated private config/lock state and enforces the same 1.5 ms median, 2.0 ms p95, and 4096 KiB maximum-RSS ceilings as the other HarneSSS startup workloads. The Phase 0 hardcoded stub remains historical evidence only. `--version` and `--help` comparisons against all references are preserved.
- `run-metadata.json` records the exact build flags passed from `run_startup.sh` (test command, `blood build` flags, runner compiler and flags), all shuffle seeds, the explicit page-cache state, tool and runner SHA-256 hashes, exact commands, host details, and Blood version.
- Outputs include raw JSONL runs (with per-run output hashes, exit codes, and page-cache state), summary statistics, preflight hashes, enforced `gates.json`, and the metadata above. A missed HarneSSS gate exits nonzero after writing the evidence.

The Python orchestration and C measurement runner are development-only tools. They are not linked into or required by the HarneSSS runtime, installer, or plugins.

Reference versions, official archive URLs, published checksums, and acquisition commands are preserved in `evidence/phase0/reference-manifest.json`. Reference binaries are deliberately not committed.

## Microbenchmarks and source size

```sh
blood --json bench -k roundtrip --samples 5
blood --json bench -k bench_tui --samples 5
TOKEI=/path/to/tokei python3 bench/loc.py --output evidence/phase1/loc-current.json
bench/gates.sh evidence/phase1
python3 bench/reference_loc.py evidence/phase0/reference-loc.json
```

`bench/gates.sh` is the sequential final gate: check, lint, debug/release tests, optimized builds and binary identity, independent 2 MiB launcher and runtime ceilings, positive/negative raw launcher/runtime marker audits (explicitly not call-graph proof), automated LOC ceiling (`HARNESS_LOC_LIMIT`, default 38000 for Phase 4), shell/Python/C syntax, built-binary integration drivers (including exec/PID/argv/environment/status checks), extension/backend conformance, installer/web matrices, output-verified benchmarks, and the enforced comparative startup/status gate. Search uses 90 balanced measured rounds plus one warmup because a preserved 30-round preliminary report crossed the direct-parity boundary; the 10% threshold itself is unchanged. `bench/reference_loc.py` verifies clean reference clones and reproduces all-tracked totals while proving every counted path is tracked. The Phase 1 `bench_tui` benchmarks exercise the real hosted UI model; the Phase 0 generic row-demo result is historical and its original no-op variant is invalid.

The capability-aware agent integration can also be run directly:

```sh
python3 tests/capability_tools_integration.py ./harness /tmp/capability-tools-integration.json
```

Its 146 checks exercise every optional model capability through the real launcher → manager → CLI chains, both provider wire formats, installer/lock fail-closed cases, approval and post-approval path replacement, exact argv/environment/cwd and secret scrubbing, canonical web payloads, hostile output, timeouts, and TUI Escape cancellation of direct and nested process trees. `bench/gates.sh` runs the same driver with an evidence-directory override and records it as `capability_tools_integration`; the JSON report and log are retained with the other gate artifacts. Blood commands in the full gate remain sequential.

Do not use `blood bench` `peak_rss_bytes` for process comparisons: the benchmark child can inherit the compiler's high-water mark. Use current RSS, the external runner, and the reported per-iteration allocation counters.

Tokei 15 has no Blood language definition. `bench/loc.py` therefore uses tokei for C/Python/Shell and counts Blood blank, `//` comment, and code lines itself, keeping triple-quoted block-string lines as code. The output states this methodology and includes per-file Blood reports.
