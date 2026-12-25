# Benchmarking and performance gates

All benchmark tooling is development-only. Measurements must verify output/checksums, disclose page-cache state and variance, and avoid unsubstantiated "fastest" claims.

## Startup and reference scorecard

```sh
# Interleaved startup comparison against local reference binaries
bench/run_startup.sh evidence/startup 30

# Reproducible single-command scorecard (startup + RSS + binaries + features)
python3 bench/scorecard.py --out evidence/p5-8-scorecard --reps 30 --sidecar-reps 10 --tool-runs 15
```

- `bench/compare.py`/`run_startup.sh` and `bench/scorecard.py` use the C runner (`posix_spawn` + `wait4`, `CLOCK_MONOTONIC`) to isolate wall time and `ru_maxrss`. Every measured run must match preflight exit code and stdout/stderr SHA-256/bytes.
- Only equivalent, non-network commands are compared across tools: `--version`, `--help`, and fresh-HOME `--version`. HarneSSS `status --json` is absolute over populated private config/lock state; reference status commands are not equivalent and are not timed.
- **Page cache:** the page cache is never dropped. Fresh-HOME measures fresh config state with a warm page cache, not cold startup. A true cold-page-cache run requires a supported clean environment (`/proc/sys/vm/drop_caches` as root); it is recorded as skipped when unprivileged. RSS is startup peak `ru_maxrss` via wait4, not interactive idle RSS.
- `scorecard.py` also records binary sizes, four `blood bench` microbenchmarks (median/p95, iters/sample, allocs/iter, heap bytes/iter, buffer copies/iter), search CLI vs ripgrep (`bench/search.py`), JSON conversion vs jq (`bench/json_bench.py`), dispatch, session resume, and sidecar overhead. Feature measurements verify their own output/checksums and are labeled absolute where no cross-harness equivalent exists.
- Reference paths, versions, and SHA-256 hashes are pinned in `scorecard.json`. Local reference binaries are not committed; `/usr/bin/R3` is a launcher wrapper (not full package size), recorded as a note.
- **Claim policy:** report measured medians and variance; a "fastest" claim requires the workload actually won and independently reproduced. Recent reproducible artifacts are under `evidence/phase5/p5-8-scorecard/`; P5.7 profiling/optimization evidence is under `evidence/phase5/p5-7-profiling/`.

## Feature benchmarks and regression gates

```sh
python3 bench/dispatch.py evidence/dispatch ./harness
python3 bench/session_resume.py evidence/resume ./harness
bench/run_sidecar.sh evidence/sidecar.json 30
python3 bench/search.py evidence/search.json --harness ./harness --native ./harness-native --runs 90
python3 bench/find.py evidence/find.json --harness ./harness --native ./harness-find --fd ./harness-find-fd --runs 30
python3 bench/json_bench.py evidence/json.json --harness ./harness --native ./harness-json --jq ./harness-json-jq --runs 30
python3 bench/pick.py evidence/pick.json --harness ./harness --native ./harness-pick --fzf ./harness-pick-fzf --runs 30
python3 bench/diff.py evidence/diff.json --harness ./harness --diff ./harness-diff --runs 30
python3 bench/search_ab.py evidence/search-ab.json --baseline-dir /path/to/older/binaries --current-dir . --runs 150 --budget 1.05
```

- **Regression budget:** search A/B uses interleaved same-session baseline/current runs, rotated positions, output verification, and rejects when the 95% bootstrap lower bound of the paired median ratio exceeds 1.05. The baseline must be built from an earlier commit (a baseline copied from current binaries reports `identical-binaries` without timing).
- **Startup gates:** `bench/run_startup.sh` enforces HarneSSS median ≤ 1.5 ms, p95 ≤ 2.0 ms, max RSS ≤ 4,096 KiB for version/help/status/fresh-HOME, with 30/30 verified runs. These are absolute gates, not comparisons against reference speed.
- **Binary size/LOC gates:** gate records enforce `harness` ≤ 2 MiB, `harness-acp` ≤ 2 MiB, `harness-runtime` ≤ 2,162,688 bytes, and `bench/loc.py --max-code` (use `HARNESS_LOC_LIMIT=46000` for the release ceiling; Blood is counted by `loc.py`, C/Python/Shell by `tokei`). Check headroom before adding code.
- Dispatch/session/sidecar tests verify fixed invariants (checksum 400/payload 4, byte-read shapes, sidecar payload checksums and persistent PIDs) and p95 ceilings (100 µs dispatch, 50 ms resume, 5 ms sidecar). `blood bench` checksum fields include time-based calibration batches and can vary across reruns; use saved runs carefully (see P5.7 M-1).
- `web_search_benchmark.py` compares fake vs loopback curl outputs; it requires no live web credentials.

## Blood profiling and microbenchmarks

```sh
blood bench -k bench_ --samples 5 --min-ms 300
blood --json bench -k bench_ --samples 5 --min-ms 300 --save evidence/bench.json
blood bench -k bench_ --compare evidence/previous-bench.json
blood profile --bin ./harness --alloc --runs 3 -- search --workspace /tmp/ws --pattern x --backend native --yes --json
blood profile --bin ./harness --alloc --heap-live --runs 3 -- dispatch-bench
blood profile harness.app.main --release --asm --fn encode_search_result
```

- `blood profile --bin` measures allocations, heap-live bytes, and function-level sites on existing binaries; `--asm` requires an entry and `--fn`. `--lines` is unavailable on this host (no `perf`; SIGPROF line sampling unsupported); record that limitation when profiling.
- PGO was trialed and **rejected** for release (1134 live functions unprofiled across 60/74 units; inconclusive duels; profile archived under `evidence/phase5/p5-7-profiling/pgo/`). SIMD and root-fd caching were not taken (allocation/copy bottleneck; mount-namespace risk).
- Microbenchmarks (`app/bench/micro.blood`): frame roundtrip, TUI first frame, TUI frame, TUI input. Report allocs/iter, heap bytes/iter, and copies/iter alongside timing; do not use `peak_rss_bytes` from `blood bench` for process comparisons (it can inherit the compiler high-water mark).
- Benchmark commands and evidence rules are also summarized in `bench/README.md`.
